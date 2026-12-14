package dev.ohmyhermes.omher.mobile

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.StatFs
import android.provider.Settings
import android.util.AtomicFile
import androidx.core.content.FileProvider
import androidx.core.content.pm.PackageInfoCompat
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.Executors

@InvokeArg
internal class UpdateArgs {
    lateinit var action: String
}

@TauriPlugin
class AppUpdater(private val hostActivity: Activity) : Plugin(hostActivity) {
    private val appContext: Context = hostActivity.applicationContext
    private val updatesDir = File(appContext.filesDir, "updates")
    private val stagedApk = File(updatesDir, "omher-update.apk")
    private val stagedMeta = AtomicFile(File(updatesDir, "staged.json"))
    private val pendingPart = File(updatesDir, "pending.apk.part")
    private val prefs = appContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    private val worker = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "omher-app-updater").apply { isDaemon = true }
    }
    private val stateLock = Any()
    private val workerLock = Any()
    private var initialized = false
    private var inFlight = false
    private val inFlightWaiters = mutableListOf<Invoke>()

    @Volatile
    private var currentState = UpdateState(kind = "idle", current = installedVersionName())

    private data class UpdateManifest(
        val version: String,
        val versionCode: Long,
        val sha256: String,
        val bytes: Long,
        val certSha256: String,
        val url: String,
    )

    private data class StagedInfo(
        val version: String,
        val versionCode: Long,
        val bytes: Long,
        val sha256: String,
    )

    private data class UpdateState(
        val kind: String,
        val current: String,
        val checkedAt: Long? = null,
        val version: String? = null,
        val bytes: Long? = null,
        val percent: Int? = null,
        val reason: String? = null,
    ) {
        fun toJSObject(): JSObject = JSObject().apply {
            put("kind", kind)
            put("current", current)
            if (checkedAt != null) put("checkedAt", checkedAt)
            if (version != null) put("version", version)
            if (bytes != null) put("bytes", bytes)
            if (percent != null) put("percent", percent)
            if (reason != null) put("reason", reason)
        }
    }

    private fun installedPackageInfo(flags: Int = 0): PackageInfo? = try {
        val pm = appContext.packageManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.getPackageInfo(appContext.packageName, PackageManager.PackageInfoFlags.of(flags.toLong()))
        } else {
            @Suppress("DEPRECATION")
            pm.getPackageInfo(appContext.packageName, flags)
        }
    } catch (_: Exception) {
        null
    }

    private fun archivePackageInfo(path: String, flags: Int): PackageInfo? = try {
        val pm = appContext.packageManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.getPackageArchiveInfo(path, PackageManager.PackageInfoFlags.of(flags.toLong()))
        } else {
            @Suppress("DEPRECATION")
            pm.getPackageArchiveInfo(path, flags)
        }
    } catch (_: Exception) {
        null
    }

    private fun installedVersionName(): String =
        installedPackageInfo()?.versionName?.takeIf { it.isNotBlank() } ?: "0.1.0"

    private fun installedVersionCode(): Long =
        installedPackageInfo()?.let { PackageInfoCompat.getLongVersionCode(it) } ?: 0L

    private fun canInstallPackages(): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.O || appContext.packageManager.canRequestPackageInstalls()

    private fun savedCheckedAt(): Long? =
        prefs.getLong(KEY_CHECKED_AT, -1L).takeIf { it > 0L }

    private fun saveCheckedAt(ts: Long) {
        prefs.edit().putLong(KEY_CHECKED_AT, ts).apply()
    }

    private fun readStagedMeta(): StagedInfo? {
        if (!stagedMeta.baseFile.isFile || !stagedApk.isFile) return null
        return try {
            val raw = stagedMeta.openRead().use { it.readBytes().toString(Charsets.UTF_8) }
            val obj = JSONObjectHelper.parse(raw) ?: return null
            val version = obj.optString("version", "")
            val versionCode = obj.optLong("versionCode", -1L)
            val bytes = obj.optLong("bytes", -1L)
            val sha256 = obj.optString("sha256", "")
            if (version.isBlank() || versionCode <= 0L || bytes !in 1L..MAX_APK_BYTES || !SHA256_REGEX.matches(sha256)) {
                null
            } else {
                StagedInfo(version, versionCode, bytes, sha256)
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun writeStagedMeta(info: StagedInfo) {
        updatesDir.mkdirs()
        val json = JSObject()
            .put("version", info.version)
            .put("versionCode", info.versionCode)
            .put("bytes", info.bytes)
            .put("sha256", info.sha256)
            .toString()
            .toByteArray(Charsets.UTF_8)
        val stream = stagedMeta.startWrite()
        try {
            stream.write(json)
            stagedMeta.finishWrite(stream)
        } catch (err: Exception) {
            stagedMeta.failWrite(stream)
            throw err
        }
    }

    private fun clearStagedFiles() {
        runCatching { pendingPart.delete() }
        runCatching { stagedApk.delete() }
        runCatching { stagedMeta.delete() }
    }

    private fun ensureInitialized() {
        synchronized(stateLock) {
            if (initialized) return
            initialized = true
            runCatching { pendingPart.delete() }
            val curName = installedVersionName()
            val curCode = installedVersionCode()
            val staged = readStagedMeta()
            if (staged != null && staged.versionCode > curCode && verifyApkFile(stagedApk, staged)) {
                currentState = UpdateState(kind = "ready", current = curName, version = staged.version, bytes = staged.bytes)
            } else {
                clearStagedFiles()
                currentState = UpdateState(kind = "idle", current = curName, checkedAt = savedCheckedAt())
            }
        }
    }

    private fun reconcileState(): UpdateState {
        ensureInitialized()
        synchronized(stateLock) {
            val st = currentState
            val curName = installedVersionName()
            val curCode = installedVersionCode()
            if (st.kind == "ready" || st.kind == "needsPermission") {
                val staged = readStagedMeta()
                if (staged == null || staged.versionCode <= curCode || !stagedApk.isFile) {
                    clearStagedFiles()
                    val idle = UpdateState(kind = "idle", current = curName, checkedAt = savedCheckedAt())
                    currentState = idle
                    return idle
                }
                val nextKind = if (st.kind == "needsPermission" && canInstallPackages()) "ready" else st.kind
                if (nextKind != st.kind) {
                    val updated = st.copy(kind = nextKind, current = curName)
                    currentState = updated
                    return updated
                }
            }
            return currentState
        }
    }

    @Command
    fun runUpdate(invoke: Invoke) {
        val action = try {
            invoke.parseArgs(UpdateArgs::class.java).action
        } catch (_: Exception) {
            invoke.reject("Invalid update request")
            return
        }
        ensureInitialized()
        when (action) {
            "state" -> invoke.resolve(reconcileState().toJSObject())
            "auto" -> handleCheckOrAuto(invoke, force = false)
            "check" -> handleCheckOrAuto(invoke, force = true)
            "install" -> handleInstall(invoke)
            "settings" -> handleSettings(invoke)
            else -> invoke.reject("Unknown update action")
        }
    }

    private fun handleCheckOrAuto(invoke: Invoke, force: Boolean) {
        synchronized(workerLock) {
            if (inFlight) {
                inFlightWaiters.add(invoke)
                return
            }
            val reconciled = reconcileState()
            if (!force) {
                val checkedAt = savedCheckedAt()
                if (checkedAt != null && System.currentTimeMillis() - checkedAt < AUTO_INTERVAL_MS) {
                    invoke.resolve(reconciled.toJSObject())
                    return
                }
            }
            inFlight = true
            inFlightWaiters.add(invoke)
        }

        worker.execute {
            val result = try {
                performCheckAndDownload(force = force)
            } catch (_: Exception) {
                val cur = installedVersionName()
                UpdateState(kind = "failed", current = cur, reason = "network").also { currentState = it }
            }
            val waiters: List<Invoke>
            synchronized(workerLock) {
                waiters = inFlightWaiters.toList()
                inFlightWaiters.clear()
                inFlight = false
            }
            for (waiter in waiters) {
                waiter.resolve(result.toJSObject())
            }
        }
    }

    private fun performCheckAndDownload(force: Boolean): UpdateState {
        val curName = installedVersionName()
        val curCode = installedVersionCode()
        val existingStaged = readStagedMeta()
        val priorNeedsPerm = currentState.kind == "needsPermission"
        val hadReadyStaged = existingStaged != null && existingStaged.versionCode > curCode && stagedApk.isFile

        currentState = UpdateState(kind = "checking", current = curName)

        val manifest = when (val fetched = fetchManifest()) {
            is FetchResult.Ok -> fetched.manifest
            is FetchResult.Err -> {
                if (!force && hadReadyStaged && verifyApkFile(stagedApk, existingStaged!!)) {
                    val ready = UpdateState(
                        kind = if (priorNeedsPerm && !canInstallPackages()) "needsPermission" else "ready",
                        current = curName,
                        version = existingStaged.version,
                        bytes = existingStaged.bytes,
                    )
                    currentState = ready
                    return ready
                }
                if (hadReadyStaged && !verifyApkFile(stagedApk, existingStaged!!)) {
                    clearStagedFiles()
                }
                val failed = UpdateState(kind = "failed", current = curName, reason = fetched.reason)
                currentState = failed
                return failed
            }
        }

        val now = System.currentTimeMillis()
        saveCheckedAt(now)

        if (manifest.versionCode <= curCode) {
            clearStagedFiles()
            val idle = UpdateState(kind = "idle", current = curName, checkedAt = now)
            currentState = idle
            return idle
        }

        if (existingStaged != null &&
            existingStaged.versionCode == manifest.versionCode &&
            existingStaged.version == manifest.version &&
            existingStaged.bytes == manifest.bytes &&
            existingStaged.sha256 == manifest.sha256 &&
            stagedApk.isFile
        ) {
            if (verifyApkFile(stagedApk, existingStaged)) {
                val ready = UpdateState(
                    kind = "ready",
                    current = curName,
                    version = manifest.version,
                    bytes = manifest.bytes,
                )
                currentState = ready
                return ready
            }
            clearStagedFiles()
        } else if (existingStaged != null) {
            clearStagedFiles()
        }

        if (!updatesDir.exists() && !updatesDir.mkdirs()) {
            val failed = UpdateState(kind = "failed", current = curName, reason = "storage")
            currentState = failed
            return failed
        }

        val freeBytes = runCatching { StatFs(updatesDir.absolutePath).availableBytes }.getOrDefault(0L)
        if (freeBytes < manifest.bytes + MIN_FREE_HEADROOM_BYTES) {
            val failed = UpdateState(kind = "failed", current = curName, reason = "storage")
            currentState = failed
            return failed
        }

        currentState = UpdateState(kind = "downloading", current = curName, version = manifest.version, percent = 0)
        val downloadReason = downloadAndVerify(manifest, curName)
        if (downloadReason != null) {
            runCatching { pendingPart.delete() }
            val failed = UpdateState(kind = "failed", current = curName, reason = downloadReason)
            currentState = failed
            return failed
        }

        val ready = UpdateState(
            kind = "ready",
            current = curName,
            version = manifest.version,
            bytes = manifest.bytes,
        )
        currentState = ready
        return ready
    }

    private sealed class FetchResult {
        data class Ok(val manifest: UpdateManifest) : FetchResult()
        data class Err(val reason: String) : FetchResult()
    }

    private fun fetchManifest(): FetchResult {
        val raw = try {
            openAllowedHttps(URI(MANIFEST_URL), readTimeoutMs = 30_000) { conn ->
                val out = ByteArrayOutputStream()
                val buf = ByteArray(8192)
                var total = 0
                conn.inputStream.use { input ->
                    while (true) {
                        val n = input.read(buf)
                        if (n <= 0) break
                        total += n
                        if (total > MAX_MANIFEST_BYTES) {
                            throw VerifyException("Manifest exceeds size limit")
                        }
                        out.write(buf, 0, n)
                    }
                }
                out.toString(Charsets.UTF_8.name())
            }
        } catch (_: VerifyException) {
            return FetchResult.Err("verify")
        } catch (_: Exception) {
            return FetchResult.Err("network")
        }

        val json = JSONObjectHelper.parse(raw) ?: return FetchResult.Err("verify")
        val version = json.optString("version", "").trim()
        val versionCode = json.optLong("versionCode", -1L)
        val sha256 = json.optString("sha256", "").lowercase(Locale.US)
        val bytes = json.optLong("bytes", -1L)
        val certSha256 = json.optString("certSha256", "").lowercase(Locale.US)
        val url = json.optString("url", "")

        if (version.isEmpty() || version.length > 64 || version.any { it.isISOControl() }) {
            return FetchResult.Err("verify")
        }
        if (versionCode <= 0L || bytes !in 1L..MAX_APK_BYTES) {
            return FetchResult.Err("verify")
        }
        if (!SHA256_REGEX.matches(sha256) || certSha256 != PINNED_CERT_SHA256) {
            return FetchResult.Err("verify")
        }
        if (!isValidManifestApkUrl(url)) {
            return FetchResult.Err("verify")
        }
        return FetchResult.Ok(UpdateManifest(version, versionCode, sha256, bytes, certSha256, url))
    }

    private fun downloadAndVerify(manifest: UpdateManifest, curName: String): String? {
        runCatching { pendingPart.delete() }
        val digest = MessageDigest.getInstance("SHA-256")
        var written = 0L

        try {
            openAllowedHttps(URI(manifest.url), readTimeoutMs = 60_000) { conn ->
                val contentLength = conn.contentLengthLong
                if (contentLength > 0L && contentLength != manifest.bytes) {
                    throw VerifyException("Unexpected APK size")
                }
                val buf = ByteArray(32 * 1024)
                var lastPct = 0
                conn.inputStream.use { input ->
                    FileOutputStream(pendingPart).use { output ->
                        while (true) {
                            val n = input.read(buf)
                            if (n <= 0) break
                            written += n
                            if (written > manifest.bytes || written > MAX_APK_BYTES) {
                                throw VerifyException("APK exceeds declared size")
                            }
                            output.write(buf, 0, n)
                            digest.update(buf, 0, n)
                            val pct = ((written * 100L) / manifest.bytes).toInt().coerceIn(0, 100)
                            if (pct != lastPct) {
                                lastPct = pct
                                currentState = UpdateState(
                                    kind = "downloading",
                                    current = curName,
                                    version = manifest.version,
                                    percent = pct,
                                )
                            }
                        }
                        output.fd.sync()
                    }
                }
            }
        } catch (_: VerifyException) {
            runCatching { pendingPart.delete() }
            return "verify"
        } catch (err: IOException) {
            runCatching { pendingPart.delete() }
            val msg = err.message.orEmpty().lowercase(Locale.US)
            return if (msg.contains("enospc") || msg.contains("no space left")) "storage" else "network"
        } catch (_: Exception) {
            runCatching { pendingPart.delete() }
            return "network"
        }

        if (written != manifest.bytes) {
            runCatching { pendingPart.delete() }
            return "verify"
        }
        val actualSha = digest.digest().toHex()
        if (actualSha != manifest.sha256) {
            runCatching { pendingPart.delete() }
            return "verify"
        }

        val info = StagedInfo(manifest.version, manifest.versionCode, manifest.bytes, manifest.sha256)
        if (!verifyApkArchive(pendingPart, info)) {
            runCatching { pendingPart.delete() }
            return "verify"
        }

        if (stagedApk.exists() && !stagedApk.delete()) {
            runCatching { pendingPart.delete() }
            return "storage"
        }
        if (!pendingPart.renameTo(stagedApk)) {
            runCatching { pendingPart.delete() }
            return "storage"
        }
        return try {
            writeStagedMeta(info)
            null
        } catch (_: Exception) {
            clearStagedFiles()
            "storage"
        }
    }

    private fun verifyApkFile(file: File, expected: StagedInfo): Boolean {
        if (!file.isFile || file.length() != expected.bytes) return false
        val actualSha = try {
            val digest = MessageDigest.getInstance("SHA-256")
            val buf = ByteArray(32 * 1024)
            FileInputStream(file).use { input ->
                while (true) {
                    val n = input.read(buf)
                    if (n <= 0) break
                    digest.update(buf, 0, n)
                }
            }
            digest.digest().toHex()
        } catch (_: Exception) {
            return false
        }
        if (actualSha != expected.sha256) return false
        return verifyApkArchive(file, expected)
    }

    private fun verifyApkArchive(file: File, expected: StagedInfo): Boolean {
        val certFlags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            PackageManager.GET_SIGNING_CERTIFICATES
        } else {
            @Suppress("DEPRECATION")
            PackageManager.GET_SIGNATURES
        }
        val archiveInfo = archivePackageInfo(file.absolutePath, certFlags) ?: return false
        if (archiveInfo.packageName != appContext.packageName) return false
        val archiveCode = PackageInfoCompat.getLongVersionCode(archiveInfo)
        if (archiveCode != expected.versionCode || archiveCode <= installedVersionCode()) return false
        if (archiveInfo.versionName != expected.version) return false

        val archiveCert = singleSignerSha256(archiveInfo) ?: return false
        if (archiveCert != PINNED_CERT_SHA256) return false

        val installedCert = installedPackageInfo(certFlags)?.let(::singleSignerSha256) ?: return false
        return archiveCert == installedCert
    }

    private fun singleSignerSha256(info: PackageInfo): String? {
        val certBytes: ByteArray = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            val signingInfo = info.signingInfo ?: return null
            if (signingInfo.hasMultipleSigners()) return null
            val signers = signingInfo.apkContentsSigners ?: return null
            if (signers.size != 1) return null
            signers[0].toByteArray()
        } else {
            @Suppress("DEPRECATION")
            val sigs = info.signatures ?: return null
            if (sigs.size != 1) return null
            sigs[0].toByteArray()
        }
        return MessageDigest.getInstance("SHA-256").digest(certBytes).toHex()
    }

    private fun handleInstall(invoke: Invoke) {
        synchronized(workerLock) {
            if (inFlight) {
                invoke.resolve(currentState.toJSObject())
                return
            }
        }
        worker.execute {
            val curName = installedVersionName()
            val staged = readStagedMeta()
            if (staged == null || !verifyApkFile(stagedApk, staged)) {
                clearStagedFiles()
                val failed = UpdateState(kind = "failed", current = curName, reason = "verify")
                currentState = failed
                invoke.resolve(failed.toJSObject())
                return@execute
            }

            if (!canInstallPackages()) {
                val perm = UpdateState(kind = "needsPermission", current = curName, version = staged.version)
                currentState = perm
                invoke.resolve(perm.toJSObject())
                return@execute
            }

            hostActivity.runOnUiThread {
                try {
                    val uri = FileProvider.getUriForFile(
                        appContext,
                        "${appContext.packageName}.updateprovider",
                        stagedApk,
                    )
                    val intent = Intent(Intent.ACTION_VIEW).apply {
                        setDataAndType(uri, "application/vnd.android.package-archive")
                        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
                    }
                    hostActivity.startActivity(intent)
                    val ready = UpdateState(
                        kind = "ready",
                        current = curName,
                        version = staged.version,
                        bytes = staged.bytes,
                    )
                    currentState = ready
                    invoke.resolve(ready.toJSObject())
                } catch (_: Exception) {
                    val failed = UpdateState(kind = "failed", current = curName, reason = "verify")
                    currentState = failed
                    invoke.resolve(failed.toJSObject())
                }
            }
        }
    }

    private fun handleSettings(invoke: Invoke) {
        val state = reconcileState()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            hostActivity.runOnUiThread {
                runCatching {
                    val intent = Intent(
                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:${appContext.packageName}"),
                    ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    hostActivity.startActivity(intent)
                }
                invoke.resolve(reconcileState().toJSObject())
            }
        } else {
            invoke.resolve(state.toJSObject())
        }
    }

    private fun <T> openAllowedHttps(
        initialUri: URI,
        readTimeoutMs: Int,
        reader: (HttpURLConnection) -> T,
    ): T {
        var uri = initialUri
        for (hop in 0..MAX_REDIRECTS) {
            if (!isAllowedDownloadUri(uri)) {
                throw VerifyException("Disallowed download URI")
            }
            val conn = (URL(uri.toASCIIString()).openConnection() as HttpURLConnection)
            try {
                conn.instanceFollowRedirects = false
                conn.requestMethod = "GET"
                conn.connectTimeout = 15_000
                conn.readTimeout = readTimeoutMs
                conn.setRequestProperty("User-Agent", "omher-mobile")
                conn.setRequestProperty("Cache-Control", "no-cache")
                val code = conn.responseCode
                if (code in listOf(301, 302, 303, 307, 308)) {
                    val location = conn.getHeaderField("Location")
                        ?: throw IOException("Redirect without location")
                    uri = uri.resolve(location)
                    continue
                }
                if (code != HttpURLConnection.HTTP_OK) {
                    throw IOException("HTTP $code")
                }
                return reader(conn)
            } finally {
                conn.disconnect()
            }
        }
        throw IOException("Too many redirects")
    }

    private fun isAllowedDownloadUri(uri: URI): Boolean {
        if (!"https".equals(uri.scheme, ignoreCase = true)) return false
        if (uri.userInfo != null) return false
        val host = uri.host?.lowercase(Locale.US)?.trimEnd('.') ?: return false
        if (host.isEmpty() || host.startsWith(".") || host.any { it.isWhitespace() || it.isISOControl() }) {
            return false
        }
        return host == "github.com" || host.endsWith(".githubusercontent.com")
    }

    private fun isValidManifestApkUrl(rawUrl: String): Boolean {
        if (rawUrl.isEmpty() || rawUrl.any { it.isWhitespace() || it.isISOControl() }) return false
        if (!rawUrl.startsWith(APK_URL_PREFIX) || !rawUrl.endsWith(".apk")) return false
        if (rawUrl.contains("..") || rawUrl.contains('?') || rawUrl.contains('#')) return false
        val uri = runCatching { URI(rawUrl) }.getOrNull() ?: return false
        return isAllowedDownloadUri(uri)
    }

    private fun ByteArray.toHex(): String =
        joinToString("") { b -> "%02x".format(b.toInt() and 0xff) }

    private class VerifyException(message: String) : Exception(message)

    private object JSONObjectHelper {
        fun parse(raw: String): org.json.JSONObject? = try {
            org.json.JSONObject(raw)
        } catch (_: Exception) {
            null
        }
    }

    private companion object {
        const val MANIFEST_URL =
            "https://github.com/winstar0070/oh-my-hermes/releases/download/omher-fork-latest/android-latest.json"
        const val APK_URL_PREFIX =
            "https://github.com/winstar0070/oh-my-hermes/releases/download/omher-build-"
        const val PINNED_CERT_SHA256 =
            "5779bed62b137a85be1bda5f947dada55108b0e8227bf4ddd0e9a0c5bd4357ef"
        const val AUTO_INTERVAL_MS = 6L * 60 * 60 * 1000
        const val MAX_MANIFEST_BYTES = 64 * 1024
        const val MAX_APK_BYTES = 300L * 1024 * 1024
        const val MIN_FREE_HEADROOM_BYTES = 32L * 1024 * 1024
        const val MAX_REDIRECTS = 5
        const val PREFS_NAME = "omher_updates"
        const val KEY_CHECKED_AT = "checked_at"
        val SHA256_REGEX = Regex("^[0-9a-f]{64}$")
    }
}
