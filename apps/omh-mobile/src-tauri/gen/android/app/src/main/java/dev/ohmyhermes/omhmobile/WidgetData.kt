package dev.ohmyhermes.omhmobile

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone

/*
 * What every home-screen widget shares: the snapshot file the app writes (src-tauri/src/widget.rs), its JSON reading,
 * and the tap that opens the app. The widgets themselves are OmhWidget (status meters), OmhFetchWidget (neofetch-style
 * facts), the OmhArtWidget family (the launch splash's arts), the OmhListWidget family (todo, DAG runs, sessions,
 * gauges) and OmhActionsWidget (buttons).
 */

internal const val SNAPSHOT_SCHEMA = "omh_mobile_widget_snapshot/v1"
internal const val DASH = "—"

/** The last good snapshot, or null when there is none or it is not one this build reads. */
internal fun readSnapshot(context: Context): JSONObject? = try {
    val f = File(context.applicationInfo.dataDir, OmhWidget.SNAPSHOT_FILE)
    if (!f.isFile) null else JSONObject(f.readText()).takeIf { it.optString("schema_version") == SNAPSHOT_SCHEMA }
} catch (e: Exception) {
    null
}

/** Re-draw every placed widget of every kind from the file now. */
internal fun refreshAllWidgets(context: Context) {
    OmhWidget.refresh(context)
    OmhFetchWidget.refresh(context)
    OmhArtWidget.refreshAll(context)
    OmhListWidget.refreshAll(context)
    OmhActionsWidget.refresh(context)
}

/** "omh @ kami": the link's label, else the computer's own name. */
internal fun computerName(snap: JSONObject?): String? =
    snap?.obj("link")?.str("label") ?: snap?.obj("status")?.obj("host")?.str("name")

/**
 * Tapping opens the app; with a snapshot (a linked computer) it opens straight into the terminal on `target` (omh's
 * session, or OmhWidget.OPEN_HERMES for the Hermes Agent TUI), and an art widget names its art so the splash opens on
 * it. One request code per target and art, or the intents would replace each other.
 */
internal fun openIntent(context: Context, terminal: Boolean, art: String? = null, target: String = OmhWidget.OPEN_TERMINAL): PendingIntent =
    if (terminal) launchIntent(context, target, art) else appIntent(context)

/** The app as the launcher opens it: on the screen it was on, or its first one. */
internal fun appIntent(context: Context): PendingIntent {
    val intent = Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    return PendingIntent.getActivity(context, 0, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
}

/**
 * The app on `target` (OmhWidget.OPEN_TERMINAL, OPEN_HERMES or OPEN_HOME), with the widget's token; `art` names the
 * splash's art. Each target and art has its own request code, or the intents would replace each other: the omh
 * terminal 1 to 8, home 100, the Hermes TUI 201 to 208.
 */
internal fun launchIntent(context: Context, target: String, art: String? = null): PendingIntent {
    val intent = Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        .putExtra(OmhWidget.EXTRA_OPEN, target).putExtra(OmhWidget.EXTRA_TOKEN, OmhWidget.launchToken(context))
    if (art != null) intent.putExtra(OmhWidget.EXTRA_ART, art)
    val code = when (target) {
        OmhWidget.OPEN_HOME -> 100
        OmhWidget.OPEN_HERMES -> 201 + (OmhArtWidget.Art.entries.indexOfFirst { it.splash == art } + 1)
        else -> 1 + (OmhArtWidget.Art.entries.indexOfFirst { it.splash == art } + 1)
    }
    return PendingIntent.getActivity(context, code, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
}

/** used / total in 0..1, or null when either is unknown or the total is not positive. */
internal fun ratio(o: JSONObject?): Double? {
    val used = o?.num("used_bytes")
    val total = o?.num("total_bytes")
    return if (used == null || total == null || total <= 0) null else (used / total).coerceIn(0.0, 1.0)
}

internal fun parseUtc(s: String?): Long? = try {
    s?.let { SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US).apply { timeZone = TimeZone.getTimeZone("UTC") }.parse(it)?.time }
} catch (e: Exception) {
    null
}

internal fun JSONObject.obj(k: String): JSONObject? = if (isNull(k)) null else optJSONObject(k)
internal fun JSONObject.str(k: String): String? = if (isNull(k)) null else optString(k).ifEmpty { null }
internal fun JSONObject.num(k: String): Double? = if (isNull(k)) null else optDouble(k).takeUnless { it.isNaN() }
internal fun JSONObject.bool(k: String): Boolean? = if (isNull(k)) null else (opt(k) as? Boolean)
