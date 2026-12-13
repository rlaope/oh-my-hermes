package dev.ohmyhermes.omher.mobile

import android.Manifest
import android.app.Activity
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import app.tauri.PermissionState
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.Permission
import app.tauri.annotation.PermissionCallback
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.io.File
import java.io.FileNotFoundException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

@InvokeArg
internal class StoreIdentityArgs {
    lateinit var privateKey: String
}

@TauriPlugin(permissions = [
    Permission(alias = "ssh-lan", strings = [Manifest.permission.ACCESS_LOCAL_NETWORK]),
])
class SshIdentity(activity: Activity) : Plugin(activity) {
    private val encryptedFile = AtomicFile(File(activity.noBackupFilesDir, "ssh_identity.enc"))

    @Command
    fun needsLocalNetwork(invoke: Invoke) {
        val needed = Build.VERSION.SDK_INT >= 37 &&
            getPermissionState("ssh-lan") != PermissionState.GRANTED
        invoke.resolve(JSObject().put("needed", needed))
    }

    @Command
    fun permitLocalNetwork(invoke: Invoke) {
        if (Build.VERSION.SDK_INT < 37 || getPermissionState("ssh-lan") == PermissionState.GRANTED) {
            invoke.resolve(JSObject().put("granted", true))
            return
        }
        requestPermissionForAlias("ssh-lan", invoke, "afterLocalNetworkPermission")
    }

    @PermissionCallback
    fun afterLocalNetworkPermission(invoke: Invoke) {
        invoke.resolve(JSObject().put("granted", getPermissionState("ssh-lan") == PermissionState.GRANTED))
    }

    private fun keystore() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun existingKey(store: KeyStore): SecretKey? = store.getKey(KEY_ALIAS, null) as? SecretKey

    private fun createKey(): SecretKey {
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        val params = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
        )
            .setKeySize(256)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .build()
        generator.init(params)
        return generator.generateKey()
    }

    @Command
    fun readIdentity(invoke: Invoke) {
        try {
            val encrypted = try {
                encryptedFile.openRead().use { stream ->
                    require(stream.channel.size() in (IV_BYTES + TAG_BYTES + 1L)..MAX_BYTES.toLong())
                    stream.readBytes()
                }
            } catch (_: FileNotFoundException) {
                invoke.resolve(JSObject())
                return
            }
            val key = checkNotNull(existingKey(keystore()))
            val cipher = Cipher.getInstance(TRANSFORM)
            cipher.init(
                Cipher.DECRYPT_MODE,
                key,
                GCMParameterSpec(TAG_BYTES * 8, encrypted, 0, IV_BYTES),
            )
            val plaintext = cipher.doFinal(encrypted, IV_BYTES, encrypted.size - IV_BYTES)
            try {
                invoke.resolve(JSObject().put("privateKey", plaintext.toString(Charsets.UTF_8)))
            } finally {
                plaintext.fill(0)
            }
        } catch (_: Exception) {
            invoke.reject("Could not read the SSH identity from Android Keystore")
        }
    }

    @Command
    fun storeIdentity(invoke: Invoke) {
        try {
            val plaintext = invoke.parseArgs(StoreIdentityArgs::class.java)
                .privateKey.toByteArray(Charsets.UTF_8)
            val encrypted = try {
                require(plaintext.size in 1..(MAX_BYTES - IV_BYTES - TAG_BYTES))
                val cipher = Cipher.getInstance(TRANSFORM)
                cipher.init(Cipher.ENCRYPT_MODE, existingKey(keystore()) ?: createKey())
                check(cipher.iv.size == IV_BYTES)
                cipher.iv + cipher.doFinal(plaintext)
            } finally {
                plaintext.fill(0)
            }
            val stream = encryptedFile.startWrite()
            try {
                stream.write(encrypted)
                encryptedFile.finishWrite(stream)
            } catch (error: Exception) {
                encryptedFile.failWrite(stream)
                throw error
            }
            invoke.resolve(JSObject())
        } catch (_: Exception) {
            invoke.reject("Could not save the SSH identity using Android Keystore")
        }
    }

    private companion object {
        const val KEY_ALIAS = "omher.ssh.identity.v1"
        const val TRANSFORM = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
        const val TAG_BYTES = 16
        const val MAX_BYTES = 8192
    }
}
