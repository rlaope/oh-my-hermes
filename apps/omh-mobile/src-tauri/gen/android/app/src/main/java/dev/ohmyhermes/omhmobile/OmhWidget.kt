package dev.ohmyhermes.omhmobile

import android.app.AlarmManager
import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.os.Bundle
import android.os.SystemClock
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.view.View
import android.widget.RemoteViews
import org.json.JSONObject
import java.io.File
import java.security.SecureRandom
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone
import kotlin.math.roundToInt

/**
 * The home-screen widget. It cannot hold an SSH connection open, so it draws `widget-snapshot.json`, the last good
 * `omh_mobile_status/v1` payload the app saved in its data folder (src-tauri/src/widget.rs; on Android Tauri's app
 * data folder is the app's `dataDir`). It follows the app's Home screen (src/screens/Home.tsx): segmented meters,
 * colour only when a value is concerning, and a null drawn as "—" with an empty meter, never as 0.
 *
 * Refresh: the app re-draws the widget each time it writes the file (MainActivity's file watch), and Android asks for
 * an update every 30 minutes (res/xml/omh_widget_info.xml), the shortest period it allows. The age line is a
 * Chronometer, so it keeps counting between updates; its wording and colour change at fixed ages, so each draw also
 * sets one inexact, non-waking alarm for the next of those ages (see scheduleRedraw).
 */
class OmhWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        draw(context, manager, ids)
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) {
        draw(context, manager, intArrayOf(id))
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == ACTION_REDRAW) refresh(context) else super.onReceive(context, intent)
    }

    /** The last widget is gone: nothing left to re-draw. */
    override fun onDisabled(context: Context) {
        context.getSystemService(AlarmManager::class.java)?.cancel(redrawIntent(context))
    }

    private enum class Tone { WARN, BAD }

    companion object {
        const val SNAPSHOT_FILE = "widget-snapshot.json"
        /** Intent extra naming the screen the app opens on; the page reads it through `omhAndroid.takeLaunchTarget()`. */
        const val EXTRA_OPEN = "dev.ohmyhermes.omhmobile.OPEN"
        const val OPEN_TERMINAL = "terminal"
        /** Intent extra carrying launchToken(): MainActivity opens the terminal only when it matches. */
        const val EXTRA_TOKEN = "dev.ohmyhermes.omhmobile.OPEN_TOKEN"
        private const val PREFS = "omh_widget"
        private const val PREF_TOKEN = "launch_token"
        /** The widget's own broadcast (the receiver is not exported) that re-draws it when the age crosses a step. */
        private const val ACTION_REDRAW = "dev.ohmyhermes.omhmobile.WIDGET_REDRAW"
        /** How late that re-draw may come. Android 12+ widens a short window (measured on API 35: ~1.5 min for the 2-minute step, ~9 min for the 15-minute one). */
        private const val REDRAW_WINDOW_MS = 60_000L
        private const val SNAPSHOT_SCHEMA = "omh_mobile_widget_snapshot/v1"
        private const val DASH = "—"
        /** The app polls every 10 s while it is in front, so the file is often minutes old: that alone is no concern.
         *  Under FRESH_MS the age reads "updated … ago", after it "last update … ago": quiet until STALE_MS, amber
         *  until OLD_MS, red past it. */
        private const val FRESH_MS = 2 * 60_000L
        private const val STALE_MS = 15 * 60_000L
        private const val OLD_MS = 6 * 60 * 60_000L
        /** Heights (dp) under which the foot's lines are dropped, session first, so the meters keep their room. */
        private const val NO_SESSION_LINE_DP = 190
        private const val NO_FOOT_DP = 150
        /** Meter cells for the system rows, as on the Home screen. */
        private const val CELLS = 24
        /** Meter width when the launcher has not said how wide the widget is, and the parts of the row beside it. */
        private const val FALLBACK_WIDTH_DP = 250
        private const val ROW_CHROME_DP = 14 + 14 + 40 + 58

        /** Re-draw every placed widget from the file now. */
        fun refresh(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            val ids = manager.getAppWidgetIds(ComponentName(context, OmhWidget::class.java))
            if (ids.isNotEmpty()) draw(context, manager, ids)
        }

        /**
         * A per-install secret, kept in the app's private preferences. MainActivity is exported (the launcher starts
         * it), so any app could send it OPEN=terminal; it opens the terminal only when the intent also carries this
         * token, which only the widget's PendingIntent has.
         */
        @Synchronized
        fun launchToken(context: Context): String {
            val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            prefs.getString(PREF_TOKEN, null)?.let { return it }
            val token = ByteArray(32).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
            prefs.edit().putString(PREF_TOKEN, token).commit()
            return token
        }

        private fun draw(context: Context, manager: AppWidgetManager, ids: IntArray) {
            val snap = readSnapshot(context)
            val now = System.currentTimeMillis()
            for (id in ids) {
                val options = manager.getAppWidgetOptions(id)
                val widthDp = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH).takeIf { it > 0 } ?: FALLBACK_WIDTH_DP
                // portrait: the widget's height is the options' max height; 0 when the launcher has not said
                val heightDp = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT)
                manager.updateAppWidget(id, views(context, snap, now, (widthDp - ROW_CHROME_DP).coerceAtLeast(60), heightDp))
            }
            scheduleRedraw(context, snap?.let { parseUtc(it.str("saved_at")) }, now)
        }

        /**
         * One alarm for the next age at which the drawing changes (FRESH_MS, STALE_MS, OLD_MS after the save), or none
         * past the last of them. RTC is a non-waking alarm: a sleeping phone gets it when it wakes, which is when the
         * widget can be seen again. Each draw replaces the previous alarm (same PendingIntent).
         */
        private fun scheduleRedraw(context: Context, saved: Long?, now: Long) {
            val alarms = context.getSystemService(AlarmManager::class.java) ?: return
            val pending = redrawIntent(context)
            val next = saved?.let { s -> longArrayOf(FRESH_MS, STALE_MS, OLD_MS).map { s + it }.firstOrNull { it > now } }
            if (next == null) alarms.cancel(pending) else alarms.setWindow(AlarmManager.RTC, next, REDRAW_WINDOW_MS, pending)
        }

        private fun redrawIntent(context: Context): PendingIntent = PendingIntent.getBroadcast(
            context, 0, Intent(context, OmhWidget::class.java).setAction(ACTION_REDRAW),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        private fun readSnapshot(context: Context): JSONObject? = try {
            val f = File(context.applicationInfo.dataDir, SNAPSHOT_FILE)
            if (!f.isFile) null else JSONObject(f.readText()).takeIf { it.optString("schema_version") == SNAPSHOT_SCHEMA }
        } catch (e: Exception) {
            null
        }

        private fun views(context: Context, snap: JSONObject?, now: Long, meterDp: Int, heightDp: Int): RemoteViews {
            val v = RemoteViews(context.packageName, R.layout.omh_widget)
            v.setOnClickPendingIntent(R.id.widget_root, openIntent(context, snap != null))
            if (snap == null) {
                v.setTextViewText(R.id.computer, "")
                v.setViewVisibility(R.id.age, View.GONE)
                v.setViewVisibility(R.id.state, View.GONE)
                v.setViewVisibility(R.id.grid, View.GONE)
                v.setViewVisibility(R.id.empty, View.VISIBLE)
                return v
            }
            v.setViewVisibility(R.id.grid, View.VISIBLE)
            v.setViewVisibility(R.id.empty, View.GONE)
            val meter = Meter(context, meterDp)

            val status = snap.obj("status")
            val system = status?.obj("system")
            val omh = status?.obj("omh")
            // "omh @ kami", as the terminal's top bar and the splash's status line write it
            val name = snap.obj("link")?.str("label") ?: status?.obj("host")?.str("name") ?: DASH
            v.setTextViewText(R.id.computer, SpannableStringBuilder(" @ ").apply {
                setSpan(ForegroundColorSpan(context.getColor(R.color.omh_muted)), 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                append(name)
            })

            // freshness: "updated 00:42 ago" in the quiet ink; "last update 12:30 ago" quiet until STALE_MS, amber until
            // OLD_MS, red past it. The Chronometer counts on its own; its colour is set at each draw (at least every 30 min).
            val saved = parseUtc(snap.str("saved_at"))
            if (saved == null) {
                v.setViewVisibility(R.id.age, View.GONE)
                v.setViewVisibility(R.id.state, View.VISIBLE)
                v.setTextViewText(R.id.state, "updated $DASH")
            } else {
                val age = (now - saved).coerceAtLeast(0)
                val fresh = age < FRESH_MS
                v.setViewVisibility(R.id.state, View.GONE)
                v.setViewVisibility(R.id.age, View.VISIBLE)
                v.setChronometer(R.id.age, SystemClock.elapsedRealtime() - age, if (fresh) "updated %s ago" else "last update %s ago", true)
                val ageColor = when {
                    age >= OLD_MS -> R.color.omh_bad
                    age >= STALE_MS -> R.color.omh_warn
                    else -> R.color.omh_quiet
                }
                v.setTextColor(R.id.age, context.getColor(ageColor))
            }

            // cpu: the 1-minute load against the cores; amber at one runnable task per core, red at two
            val cpu = system?.obj("cpu")
            val load = cpu?.num("load_1m")
            val cores = cpu?.num("cores")?.takeIf { it > 0 }
            val perCore = if (load != null && cores != null) load / cores else null
            val cpuTone = when {
                perCore == null -> null
                perCore >= 2 -> Tone.BAD
                perCore >= 1 -> Tone.WARN
                else -> null
            }
            row(context, v, R.id.cpu_cells, R.id.cpu, meter.draw(perCore?.coerceAtMost(1.0), CELLS, cpuTone), load?.let { String.format(Locale.US, "%.2f", it) }, cpuTone)

            val mem = ratio(system?.obj("memory"))
            val memTone = toneAt(mem, 0.9, null)
            row(context, v, R.id.mem_cells, R.id.mem, meter.draw(mem, CELLS, memTone), pct(mem), memTone)

            val disk = ratio(system?.obj("disk"))
            val diskTone = toneAt(disk, 0.9, 0.97)
            row(context, v, R.id.disk_cells, R.id.disk, meter.draw(disk, CELLS, diskTone), pct(disk), diskTone)

            // battery: no meter (a level is not usage). "charging" says so; otherwise the power source does: a full
            // battery on the charger reports charging false with source "ac", which is "on power", not "on battery".
            // A low level is a concern only while the computer runs on its battery.
            val battery = system?.obj("battery")
            if (battery == null) {
                v.setViewVisibility(R.id.battery_row, View.GONE)
            } else {
                v.setViewVisibility(R.id.battery_row, View.VISIBLE)
                val percent = battery.num("percent")
                val source = battery.str("source")
                val batTone = when {
                    percent == null || battery.bool("charging") == true || source != "battery" -> null
                    percent <= 10 -> Tone.BAD
                    percent <= 20 -> Tone.WARN
                    else -> null
                }
                val batState = when {
                    battery.bool("charging") == true -> "charging"
                    source == "ac" -> "on power"
                    source == "battery" -> "on battery"
                    source == "ups" -> "on UPS"
                    else -> null
                }
                v.setTextViewText(R.id.battery_state, batState ?: DASH)
                v.setTextColor(R.id.battery_state, context.getColor(if (batState == null) R.color.omh_quiet else toneColor(batTone) ?: R.color.omh_body))
                value(context, v, R.id.battery, percent?.let { "${it.roundToInt()}%" }, batTone)
            }

            // todo: never toned; one cell per item, up to the system rows' count
            val todo = omh?.obj("todo")
            val done = todo?.num("done")
            val total = todo?.num("total")
            val todoCells = total?.takeIf { it > 0 }?.let { minOf(it.toInt(), CELLS) } ?: CELLS
            val todoRatio = if (done != null && total != null && total > 0) (done / total).coerceIn(0.0, 1.0) else null
            val todoText = if (done == null && total == null) null else "${done?.toLong() ?: DASH}/${total?.toLong() ?: DASH}"
            row(context, v, R.id.todo_cells, R.id.todo, meter.draw(todoRatio, todoCells, null), todoText, null)

            // the foot: "session running · 1 attached" over "5.0.4 · plugin ready · idle · 0 open calls"; words in the
            // body ink, labels and separators quieter, a concern in its tone
            val session = status?.obj("session")
            v.setTextViewText(R.id.session, Words(context).apply {
                word("session", R.color.omh_muted)
                if (session == null) {
                    add(DASH, null)
                } else {
                    val exists = session.bool("exists")
                    val attached = session.num("attached_clients")
                    val tmux = session.bool("tmux_available")
                    add(when (exists) { true -> "running"; false -> "not started"; null -> DASH }, null)
                    // a session that is not running has no clients to count
                    if (exists != false) add(if (attached == null) "attached $DASH" else "${attached.toLong()} attached", null)
                    if (tmux == false) add("no tmux", R.color.omh_warn)
                }
            }.text)

            val live = omh?.bool("live")
            val active = omh?.bool("active")
            val state = when {
                live == true -> "live"
                active == true -> "active"
                live == false || active == false -> "idle"
                else -> "live $DASH"
            }
            val plugin = omh?.str("plugin")
            val calls = omh?.num("open_call_count")
            v.setTextViewText(R.id.omh, Words(context).apply {
                add(omh?.str("version") ?: "omh $DASH", R.color.omh_muted)
                add("plugin ${plugin ?: DASH}", if (plugin != null && plugin != "ready") R.color.omh_bad else null)
                add(state, null)
                add(if (calls == null) "open calls $DASH" else "${calls.toLong()} open calls", null)
            }.text)

            // a short widget drops the foot's lines, session first, so the meter rows keep their room
            val short = heightDp > 0
            v.setViewVisibility(R.id.session, if (short && heightDp < NO_SESSION_LINE_DP) View.GONE else View.VISIBLE)
            v.setViewVisibility(R.id.omh, if (short && heightDp < NO_FOOT_DP) View.GONE else View.VISIBLE)
            return v
        }

        private fun row(context: Context, v: RemoteViews, cellsId: Int, valueId: Int, cells: Bitmap, text: String?, tone: Tone?) {
            v.setImageViewBitmap(cellsId, cells)
            value(context, v, valueId, text, tone)
        }

        /** A value in the ink (or its tone); unknown is "—" in the quiet ink. */
        private fun value(context: Context, v: RemoteViews, id: Int, text: String?, tone: Tone?) {
            v.setTextViewText(id, text ?: DASH)
            v.setTextColor(id, context.getColor(if (text == null) R.color.omh_quiet else toneColor(tone) ?: R.color.omh_ink))
        }

        private fun toneColor(tone: Tone?): Int? = when (tone) {
            Tone.WARN -> R.color.omh_warn
            Tone.BAD -> R.color.omh_bad
            null -> null
        }

        private fun toneAt(r: Double?, warn: Double, bad: Double?): Tone? = when {
            r == null -> null
            bad != null && r >= bad -> Tone.BAD
            r >= warn -> Tone.WARN
            else -> null
        }

        /** A status line: words in the body ink (or a colour), " · " between them in the quiet ink; `word` adds a lead
         *  label with no separator after it. */
        private class Words(private val context: Context) {
            val text = SpannableStringBuilder()
            private var bare = true

            fun word(label: String, color: Int) {
                span(label, color)
                text.append(" ")
                bare = true
            }

            fun add(word: String, color: Int?) {
                if (!bare) span(" · ", R.color.omh_quiet)
                if (color == null) text.append(word) else span(word, color)
                bare = false
            }

            private fun span(s: String, color: Int) {
                val at = text.length
                text.append(s)
                text.setSpan(ForegroundColorSpan(context.getColor(color)), at, text.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        }

        /** Segmented meters, as the Home screen draws them: equal cells, 2 px gaps, square corners. */
        private class Meter(private val context: Context, widthDp: Int) {
            private val density = context.resources.displayMetrics.density
            private val width = (widthDp * density).roundToInt()
            private val height = (10 * density).roundToInt()
            private val gap = 2f * density // the page's 2 CSS px

            /** `ratio` null: no filled cells and a dotted baseline, never an empty 0. */
            fun draw(ratio: Double?, cells: Int, tone: Tone?): Bitmap {
                val bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
                val c = Canvas(bmp)
                val paint = Paint(Paint.ANTI_ALIAS_FLAG)
                if (ratio == null) {
                    paint.color = context.getColor(R.color.omh_line_strong)
                    val dot = density.coerceAtLeast(1f)
                    val y = height / 2f
                    var x = 0f
                    while (x < width) {
                        c.drawRect(x, y - dot / 2, x + dot, y + dot / 2, paint)
                        x += dot * 3
                    }
                    return bmp
                }
                val on = (ratio * cells).roundToInt().coerceIn(0, cells)
                val cell = (width - gap * (cells - 1)) / cells
                val onColor = context.getColor(toneColor(tone) ?: R.color.omh_cell)
                val offColor = context.getColor(R.color.omh_cell_off)
                for (i in 0 until cells) {
                    paint.color = if (i < on) onColor else offColor
                    val x = i * (cell + gap)
                    c.drawRect(x, 0f, x + cell, height.toFloat(), paint)
                }
                return bmp
            }
        }

        /** Tapping opens the app; with a snapshot (a linked computer) it opens straight into the terminal. */
        private fun openIntent(context: Context, terminal: Boolean): PendingIntent {
            val intent = Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (terminal) intent.putExtra(EXTRA_OPEN, OPEN_TERMINAL).putExtra(EXTRA_TOKEN, launchToken(context))
            return PendingIntent.getActivity(context, if (terminal) 1 else 0, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        }

        /** used / total in 0..1, or null when either is unknown or the total is not positive. */
        private fun ratio(o: JSONObject?): Double? {
            val used = o?.num("used_bytes")
            val total = o?.num("total_bytes")
            return if (used == null || total == null || total <= 0) null else (used / total).coerceIn(0.0, 1.0)
        }

        private fun pct(r: Double?): String? = r?.let { "${(it * 100).roundToInt()}%" }

        private fun parseUtc(s: String?): Long? = try {
            s?.let { SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US).apply { timeZone = TimeZone.getTimeZone("UTC") }.parse(it)?.time }
        } catch (e: Exception) {
            null
        }

        private fun JSONObject.obj(k: String): JSONObject? = if (isNull(k)) null else optJSONObject(k)
        private fun JSONObject.str(k: String): String? = if (isNull(k)) null else optString(k).ifEmpty { null }
        private fun JSONObject.num(k: String): Double? = if (isNull(k)) null else optDouble(k).takeUnless { it.isNaN() }
        private fun JSONObject.bool(k: String): Boolean? = if (isNull(k)) null else (opt(k) as? Boolean)
    }
}
