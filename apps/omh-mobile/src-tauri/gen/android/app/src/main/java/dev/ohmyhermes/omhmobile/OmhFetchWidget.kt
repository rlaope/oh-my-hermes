package dev.ohmyhermes.omhmobile

import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.os.Bundle
import android.os.SystemClock
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.util.TypedValue
import android.view.View
import android.widget.RemoteViews
import org.json.JSONObject
import java.util.Locale
import kotlin.math.floor
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * The computer at a glance, the way neofetch prints it: a still of the splash's torus on the left, "omh@kami" over
 * label/value lines on the right, and a row of the palette's colours under them. It reads the same snapshot as
 * OmhWidget and follows its rules: a null is "—", never 0, and a value takes a colour only when it is a concern (the
 * same thresholds as the meters).
 *
 * Lines that do not fit the widget's height are dropped, least useful first (DROP_ORDER); the torus is left out when
 * the widget is narrower than LOGO_MIN_WIDTH_DP.
 */
class OmhFetchWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        draw(context, manager, ids)
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) {
        draw(context, manager, intArrayOf(id))
    }

    private enum class Tone { WARN, BAD }

    private class Line(val key: String, val label: String, val value: String?, val tone: Tone? = null)

    companion object {
        private const val PADDING_DP = 14 * 2
        /** The header (16sp-ish line plus its gap) and the colour row under the lines. */
        private const val HEADER_DP = 24
        private const val BLOCKS_DP = 18
        private const val LINE_SP = 10.5f
        private const val LABEL_WIDTH = 8
        private const val LOGO_MIN_WIDTH_DP = 260
        private const val LOGO_SHARE = 0.36f
        private const val LOGO_COLS = 20
        private const val LOGO_ROWS = 10
        private const val FALLBACK_WIDTH_DP = 250
        private const val FALLBACK_HEIGHT_DP = 180
        private const val GIB = 1024.0 * 1024 * 1024
        /** First dropped first when the height runs short. */
        private val DROP_ORDER = listOf("host", "hermes", "session", "battery", "todo", "os", "uptime")

        fun refresh(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            val ids = manager.getAppWidgetIds(ComponentName(context, OmhFetchWidget::class.java))
            if (ids.isNotEmpty()) draw(context, manager, ids)
        }

        private fun draw(context: Context, manager: AppWidgetManager, ids: IntArray) {
            val snap = readSnapshot(context)
            val now = System.currentTimeMillis()
            for (id in ids) {
                val options = manager.getAppWidgetOptions(id)
                val widthDp = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH).takeIf { it > 0 } ?: FALLBACK_WIDTH_DP
                val heightDp = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT).takeIf { it > 0 } ?: FALLBACK_HEIGHT_DP
                manager.updateAppWidget(id, views(context, snap, now, widthDp - PADDING_DP, heightDp - PADDING_DP))
            }
        }

        private fun views(context: Context, snap: JSONObject?, now: Long, widthDp: Int, heightDp: Int): RemoteViews {
            val v = RemoteViews(context.packageName, R.layout.omh_fetch_widget)
            v.setOnClickPendingIntent(R.id.widget_root, openIntent(context, snap != null))

            // the torus still, sized to its share of the width and to the height
            if (widthDp < LOGO_MIN_WIDTH_DP) {
                v.setViewVisibility(R.id.logo, View.GONE)
            } else {
                v.setViewVisibility(R.id.logo, View.VISIBLE)
                val size = min(widthDp * LOGO_SHARE / (LOGO_COLS * AsciiArt.CELL_WIDTH_EM), heightDp * 0.9f / (LOGO_ROWS * AsciiArt.CELL_HEIGHT_EM))
                val torus = AsciiTorus(LOGO_COLS, LOGO_ROWS, AsciiArt.CELL_WIDTH_EM / AsciiArt.CELL_HEIGHT_EM)
                torus.frame(0.535f)
                v.setTextViewText(R.id.logo, torus.text(context))
                v.setTextViewTextSize(R.id.logo, TypedValue.COMPLEX_UNIT_DIP, size)
            }

            val name = computerName(snap)
            v.setTextViewText(R.id.title, SpannableStringBuilder().apply {
                span(this, "omh", R.color.omh_brand, context)
                span(this, "@", R.color.omh_muted, context)
                span(this, name ?: "phone", R.color.omh_accent, context)
            })

            if (snap == null) {
                v.setViewVisibility(R.id.age, View.GONE)
                v.removeAllViews(R.id.lines)
                v.addView(R.id.lines, RemoteViews(context.packageName, R.layout.omh_fetch_line).apply { setTextViewText(R.id.line, context.getString(R.string.omh_widget_empty)) })
                v.setTextViewText(R.id.blocks, blocks(context))
                return v
            }

            val saved = parseUtc(snap.str("saved_at"))
            if (saved == null) {
                v.setViewVisibility(R.id.age, View.GONE)
            } else {
                val age = (now - saved).coerceAtLeast(0)
                v.setViewVisibility(R.id.age, View.VISIBLE)
                v.setChronometer(R.id.age, SystemClock.elapsedRealtime() - age, "%s ago", true)
                v.setTextColor(R.id.age, context.getColor(when {
                    age >= OmhWidget.OLD_MS -> R.color.omh_bad
                    age >= OmhWidget.STALE_MS -> R.color.omh_warn
                    else -> R.color.omh_quiet
                }))
            }

            // each line is its own one-line view (a long value ends in "…"), so this height count holds
            val lineSp = LINE_SP * context.resources.configuration.fontScale
            val fit = floor((heightDp - HEADER_DP - BLOCKS_DP) / (lineSp * AsciiArt.CELL_HEIGHT_EM)).toInt().coerceAtLeast(1)
            var lines = lines(snap)
            for (key in DROP_ORDER) {
                if (lines.size <= fit) break
                lines = lines.filter { it.key != key }
            }
            v.removeAllViews(R.id.lines)
            for (line in lines.take(fit)) {
                val text = SpannableStringBuilder()
                span(text, line.label.padEnd(LABEL_WIDTH), R.color.omh_accent, context)
                if (line.value == null) span(text, DASH, R.color.omh_quiet, context)
                else span(text, line.value, when (line.tone) { Tone.BAD -> R.color.omh_bad; Tone.WARN -> R.color.omh_warn; null -> R.color.omh_body }, context)
                val row = RemoteViews(context.packageName, R.layout.omh_fetch_line)
                row.setTextViewText(R.id.line, text)
                v.addView(R.id.lines, row)
            }
            v.setTextViewText(R.id.blocks, blocks(context))
            return v
        }

        private fun lines(snap: JSONObject): List<Line> {
            val status = snap.obj("status")
            val host = status?.obj("host")
            val system = status?.obj("system")
            val omh = status?.obj("omh")
            val out = mutableListOf<Line>()

            val os = listOfNotNull(host?.str("os"), host?.str("os_version"), host?.str("arch")).joinToString(" ").ifEmpty { null }
            out += Line("os", "os", os)
            out += Line("host", "host", host?.str("name"))
            out += Line("uptime", "uptime", host?.num("uptime_seconds")?.let { uptime(it.toLong()) })

            val cpu = system?.obj("cpu")
            val load = cpu?.num("load_1m")
            val cores = cpu?.num("cores")?.takeIf { it > 0 }
            val perCore = if (load != null && cores != null) load / cores else null
            val cpuText = when {
                load == null && cores == null -> null
                else -> listOfNotNull(load?.let { String.format(Locale.US, "%.2f load", it) }, cores?.let { "${it.toLong()} cores" }).joinToString(" · ")
            }
            out += Line("cpu", "cpu", cpuText, when { perCore == null -> null; perCore >= 2 -> Tone.BAD; perCore >= 1 -> Tone.WARN; else -> null })

            out += bytesLine("memory", system?.obj("memory"), 0.9, null)
            out += bytesLine("disk", system?.obj("disk"), 0.9, 0.97)

            val battery = system?.obj("battery")
            if (battery != null) {
                val percent = battery.num("percent")
                val source = battery.str("source")
                val charging = battery.bool("charging") == true
                val state = when {
                    charging -> "charging"
                    source == "ac" -> "on power"
                    source == "battery" -> "on battery"
                    source == "ups" -> "on UPS"
                    else -> null
                }
                val tone = when {
                    percent == null || charging || source != "battery" -> null
                    percent <= 10 -> Tone.BAD
                    percent <= 20 -> Tone.WARN
                    else -> null
                }
                val text = listOfNotNull(percent?.let { "${it.roundToInt()}%" }, state).joinToString(" · ").ifEmpty { null }
                out += Line("battery", "battery", text, tone)
            }

            val live = omh?.bool("live")
            val active = omh?.bool("active")
            val state = when {
                live == true -> "live"
                active == true -> "active"
                live == false || active == false -> "idle"
                else -> null
            }
            val plugin = omh?.str("plugin")
            val omhText = listOfNotNull(omh?.str("version"), plugin?.let { "plugin $it" }, state).joinToString(" · ").ifEmpty { null }
            out += Line("omh", "omh", omhText, if (plugin != null && plugin != "ready") Tone.BAD else null)

            val session = status?.obj("session")
            val sessionText = session?.let {
                val exists = it.bool("exists")
                val attached = it.num("attached_clients")
                listOfNotNull(
                    when (exists) { true -> "running"; false -> "not started"; null -> null },
                    if (exists != false) attached?.let { a -> "${a.toLong()} attached" } else null,
                    if (it.bool("tmux_available") == false) "no tmux" else null,
                ).joinToString(" · ").ifEmpty { null }
            }
            out += Line("session", "session", sessionText, if (session?.bool("tmux_available") == false) Tone.WARN else null)

            val todo = omh?.obj("todo")
            val done = todo?.num("done")
            val total = todo?.num("total")
            val todoText = if (done == null && total == null) null else
                listOfNotNull("${done?.toLong() ?: DASH}/${total?.toLong() ?: DASH}", todo?.str("title")).joinToString(" ")
            out += Line("todo", "todo", todoText)

            val hermes = status?.obj("runs")?.obj("hermes_sessions")
            val hermesText = hermes?.let {
                listOfNotNull(
                    it.num("live")?.let { n -> "${n.toLong()} live" },
                    it.num("open")?.let { n -> "${n.toLong()} open" },
                    it.num("total")?.let { n -> "${n.toLong()} total" },
                ).joinToString(" · ").ifEmpty { null }
            }
            out += Line("hermes", "hermes", hermesText)
            return out
        }

        /** "37.2/48.0 GiB 78%", the share toned at `warn` and `bad`. */
        private fun bytesLine(key: String, o: JSONObject?, warn: Double, bad: Double?): Line {
            val used = o?.num("used_bytes")
            val total = o?.num("total_bytes")
            val r = ratio(o)
            if (used == null || total == null || r == null) return Line(key, key, null)
            val tone = when { bad != null && r >= bad -> Tone.BAD; r >= warn -> Tone.WARN; else -> null }
            return Line(key, key, String.format(Locale.US, "%.1f/%.1f GiB %d%%", used / GIB, total / GIB, (r * 100).roundToInt()), tone)
        }

        /** "16d 1h", "3h 12m", "12m". */
        private fun uptime(seconds: Long): String {
            val d = seconds / 86_400
            val h = seconds % 86_400 / 3_600
            val m = seconds % 3_600 / 60
            return when {
                d > 0 -> "${d}d ${h}h"
                h > 0 -> "${h}h ${m}m"
                else -> "${m}m"
            }
        }

        /** neofetch's colour row: the palette, one block each. */
        private fun blocks(context: Context): CharSequence = SpannableStringBuilder().apply {
            for (c in intArrayOf(R.color.omh_brand, R.color.omh_accent, R.color.omh_edge, R.color.omh_warn, R.color.omh_bad, R.color.omh_cell, R.color.omh_body, R.color.omh_ink)) {
                span(this, "███", c, context)
            }
        }

        private fun span(out: SpannableStringBuilder, s: String, color: Int, context: Context) {
            val at = out.length
            out.append(s)
            out.setSpan(ForegroundColorSpan(context.getColor(color)), at, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
    }
}
