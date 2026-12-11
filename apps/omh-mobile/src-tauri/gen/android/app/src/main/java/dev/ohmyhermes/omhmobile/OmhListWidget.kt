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
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import kotlin.math.floor
import kotlin.math.roundToInt

/**
 * The text widgets that each show one part of the snapshot as terminal lines under a "omh @ kami" header and the
 * snapshot's age: the plan's todo list, the newest DAG runs, the sessions, and compact system gauges. They follow
 * OmhWidget's rules: a value the computer could not observe is "—", never 0; colour only marks a concern; a part the
 * snapshot does not have (an older omh on the computer, no plan, no run yet) gets a line saying so, not a made-up value.
 *
 * Each line is its own one-line view (res/layout/omh_fetch_line.xml, a long one ends in "…"; a meter line puts its value
 * before the meter and is cut at the widget's edge, because launchers report a wider size than they draw), so the lines that fit
 * the widget's height are counted before they are added; the rest are left out.
 */
abstract class OmhListWidget internal constructor(private val kind: Kind) : AppWidgetProvider() {
    internal enum class Kind { TODO, DAG, SESSIONS, GAUGES }

    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        draw(context, manager, ids, kind)
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) {
        draw(context, manager, intArrayOf(id), kind)
    }

    internal class Out(private val context: Context) {
        val text = SpannableStringBuilder()
        fun add(s: String, color: Int): Out {
            val at = text.length
            text.append(s)
            text.setSpan(ForegroundColorSpan(context.getColor(color)), at, text.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            return this
        }
    }

    /** A meter line: drawn in res/layout/omh_meter_line.xml, which cuts the meter at the widget's edge, no "…". */
    internal class MeterLine(val text: CharSequence) : CharSequence by text

    companion object {
        private const val PADDING_DP = 14 * 2
        private const val HEADER_DP = 24
        private const val LINE_SP = 10.5f
        /** The most a sessions or gauges line grows to fill a widget with room to spare. */
        private const val MAX_LINE_SP = 15f
        /** The title's size (res/layout/omh_list_widget.xml) and the room its age ("2:23:24 ago" at 10sp, its margin) takes. */
        private const val TITLE_SP = 13f
        private const val AGE_DP = 76f
        private const val SHORT_AGE_DP = 52f
        private const val FALLBACK_WIDTH_DP = 250
        private const val FALLBACK_HEIGHT_DP = 110
        private const val GIB = 1024.0 * 1024 * 1024
        /** "■" falls back to a font wider than the monospace cell: about 1.2 cells each, so meters are sized by it. */
        private const val BLOCK_CELLS = 1.2

        private val KINDS = listOf(
            OmhTodoWidget::class.java to Kind.TODO,
            OmhDagWidget::class.java to Kind.DAG,
            OmhSessionsWidget::class.java to Kind.SESSIONS,
            OmhGaugesWidget::class.java to Kind.GAUGES,
        )

        fun refreshAll(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            for ((cls, kind) in KINDS) {
                val ids = manager.getAppWidgetIds(ComponentName(context, cls))
                if (ids.isNotEmpty()) draw(context, manager, ids, kind)
            }
        }

        private fun draw(context: Context, manager: AppWidgetManager, ids: IntArray, kind: Kind) {
            val snap = readSnapshot(context)
            val now = System.currentTimeMillis()
            for (id in ids) {
                val options = manager.getAppWidgetOptions(id)
                val widthDp = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH).takeIf { it > 0 } ?: FALLBACK_WIDTH_DP
                val heightDp = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT).takeIf { it > 0 } ?: FALLBACK_HEIGHT_DP
                manager.updateAppWidget(id, views(context, snap, now, kind, widthDp - PADDING_DP, heightDp - PADDING_DP))
            }
        }

        private fun views(context: Context, snap: JSONObject?, now: Long, kind: Kind, widthDp: Int, heightDp: Int): RemoteViews {
            val v = RemoteViews(context.packageName, R.layout.omh_list_widget)
            v.setOnClickPendingIntent(R.id.widget_root, openIntent(context, snap != null))
            val fontScale = context.resources.configuration.fontScale
            val heading = heading(kind)
            val computer = computerName(snap)
            val title = Out(context).add("omh", R.color.omh_brand)
            title.add(" $heading", R.color.omh_accent)
            // The computer's name only where it fits beside the age; a 2-wide widget keeps "omh system" whole.
            // A 2-wide widget also drops the age's " ago", so "omh system" is never cut.
            fun titleDp(cells: Int) = cells * TITLE_SP * fontScale * AsciiArt.CELL_WIDTH_EM
            val narrow = titleDp("omh $heading".length) > widthDp - AGE_DP * fontScale
            val titleRoomDp = widthDp - (if (narrow) SHORT_AGE_DP else AGE_DP) * fontScale
            if (computer != null && titleDp("omh $heading @ $computer".length) <= titleRoomDp) {
                title.add(" @ $computer", R.color.omh_muted)
            }
            v.setTextViewText(R.id.title, title.text)
            setAge(context, v, snap, now, if (narrow) "%s" else "%s ago")

            val bodyDp = heightDp - HEADER_DP
            fun fitAt(sp: Float) = floor(bodyDp / (sp * fontScale * AsciiArt.CELL_HEIGHT_EM)).toInt().coerceAtLeast(1)
            fun colsAt(sp: Float) = floor(widthDp / (sp * fontScale * AsciiArt.CELL_WIDTH_EM)).toInt().coerceAtLeast(12)
            fun build(sp: Float): List<CharSequence> =
                if (snap == null) listOf(Out(context).add(context.getString(R.string.omh_widget_empty), R.color.omh_muted).text)
                else when (kind) {
                    Kind.TODO -> todo(context, snap, fitAt(sp))
                    Kind.DAG -> dag(context, snap, colsAt(sp))
                    Kind.SESSIONS -> sessions(context, snap)
                    Kind.GAUGES -> gauges(context, snap, colsAt(sp))
                }

            // Sessions and gauges have a fixed handful of lines: where the widget has room to spare, the lines grow
            // (up to MAX_LINE_SP) to fill its height, as long as the longest label/value line still fits its width.
            var sp = LINE_SP
            var lines = build(sp)
            if (snap != null && (kind == Kind.SESSIONS || kind == Kind.GAUGES) && lines.size <= fitAt(sp)) {
                val byHeight = bodyDp / (lines.size * fontScale * AsciiArt.CELL_HEIGHT_EM)
                val widest = lines.maxOf { if (it is MeterLine) LABEL + 6 + 4 * BLOCK_CELLS else it.length.toDouble() }
                val byWidth = widthDp / (widest * fontScale * AsciiArt.CELL_WIDTH_EM)
                val grown = minOf(byHeight.toDouble(), byWidth, MAX_LINE_SP.toDouble()).toFloat()
                if (grown > sp) {
                    sp = floor(grown * 2) / 2
                    lines = build(sp)
                }
            }
            v.removeAllViews(R.id.lines)
            for (line in lines.take(fitAt(sp))) {
                val row = RemoteViews(context.packageName, if (line is MeterLine) R.layout.omh_meter_line else R.layout.omh_fetch_line)
                row.setTextViewText(R.id.line, (line as? MeterLine)?.text ?: line)
                if (sp != LINE_SP) row.setTextViewTextSize(R.id.line, TypedValue.COMPLEX_UNIT_SP, sp)
                v.addView(R.id.lines, row)
            }
            return v
        }

        private fun heading(kind: Kind) = when (kind) {
            Kind.TODO -> "todo"
            Kind.DAG -> "dag"
            Kind.SESSIONS -> "sessions"
            Kind.GAUGES -> "system"
        }

        /** The snapshot's age as a counting Chronometer, toned as OmhWidget tones it. */
        private fun setAge(context: Context, v: RemoteViews, snap: JSONObject?, now: Long, format: String) {
            val saved = parseUtc(snap?.str("saved_at"))
            if (saved == null) {
                v.setViewVisibility(R.id.age, View.GONE)
                return
            }
            val age = (now - saved).coerceAtLeast(0)
            v.setViewVisibility(R.id.age, View.VISIBLE)
            v.setChronometer(R.id.age, SystemClock.elapsedRealtime() - age, format, true)
            v.setTextColor(R.id.age, context.getColor(when {
                age >= OmhWidget.OLD_MS -> R.color.omh_bad
                age >= OmhWidget.STALE_MS -> R.color.omh_warn
                else -> R.color.omh_quiet
            }))
        }

        // ---------------------------------------------------------------------------------------------------------
        // todo: the plan's title and count, then its rows; a plan longer than the widget ends with "+N more"

        private fun todo(context: Context, snap: JSONObject, fit: Int): List<CharSequence> {
            val omh = snap.obj("status")?.obj("omh")
            val todo = omh?.obj("todo") ?: return listOf(Out(context).add("No plan todo on the computer.", R.color.omh_muted).text)
            val done = todo.num("done")?.toLong()
            val total = todo.num("total")?.toLong()
            val head = Out(context)
                .add("${done ?: DASH}/${total ?: DASH}", R.color.omh_ink)
            todo.str("status")?.let { head.add(" $it", if (it == "stale") R.color.omh_quiet else R.color.omh_accent) }
            todo.str("title")?.let { head.add("  $it", R.color.omh_body) }
            val out = mutableListOf<CharSequence>(head.text)
            val items = todo.optJSONArray("items")
            if (items == null) {
                out += Out(context).add("The rows need a newer omh on the computer.", R.color.omh_muted).text
                return out
            }
            val rows = items.objects().mapNotNull { item ->
                val text = item.str("text") ?: return@mapNotNull null
                val (mark, markColor, textColor) = when (item.str("state")) {
                    "done" -> Triple("✓", R.color.omh_accent, R.color.omh_muted)
                    "active" -> Triple("▸", R.color.omh_brand, R.color.omh_ink)
                    "skipped" -> Triple("–", R.color.omh_quiet, R.color.omh_quiet)
                    else -> Triple("·", R.color.omh_muted, R.color.omh_body)
                }
                Out(context).add("$mark ", markColor).add(text, textColor).text
            }
            val shown = total?.toInt() ?: rows.size
            val room = fit - out.size
            if (rows.size > room || shown > rows.size) {
                val keep = (room - 1).coerceAtLeast(0)
                out += rows.take(keep)
                val more = shown - keep
                if (more > 0) out += Out(context).add("+$more more", R.color.omh_quiet).text
            } else {
                out += rows
            }
            return out
        }

        // ---------------------------------------------------------------------------------------------------------
        // dag: each of the newest runs as its title and state, then a bar of its nodes done

        private fun dag(context: Context, snap: JSONObject, cols: Int): List<CharSequence> {
            val status = snap.obj("status")
            if (status?.has("dag") != true) return listOf(Out(context).add("DAG runs need a newer omh on the computer.", R.color.omh_muted).text)
            val runs = status.obj("dag")?.optJSONArray("runs")?.objects().orEmpty()
            if (runs.isEmpty()) return listOf(Out(context).add("No DAG run on the computer yet.", R.color.omh_muted).text)
            val out = mutableListOf<CharSequence>()
            for (run in runs) {
                val state = run.str("state")
                val line = Out(context).add(run.str("title") ?: run.str("run") ?: DASH, R.color.omh_ink)
                if (state != null) line.add("  $state", when (state) {
                    "running", "paused" -> R.color.omh_brand
                    "failed", "needs_repair", "blocked" -> R.color.omh_bad
                    "done" -> R.color.omh_accent
                    else -> R.color.omh_quiet
                })
                run.str("verdict")?.let { line.add(" · $it", if (it == "verified") R.color.omh_accent else R.color.omh_warn) }
                out += line.text

                val counts = run.obj("counts")
                val done = counts?.num("done")
                val total = counts?.num("total")
                val tail = buildString {
                    append(" ${done?.toLong() ?: DASH}/${total?.toLong() ?: DASH}")
                    counts?.num("running")?.takeIf { it > 0 }?.let { append(" · ${it.toLong()} running") }
                    counts?.num("failed")?.takeIf { it > 0 }?.let { append(" · ${it.toLong()} failed") }
                }
                val bar = Out(context).add("${tail.trim()} ", R.color.omh_muted)
                meter(bar, if (done != null && total != null && total > 0) done / total else null, blocks(cols - tail.length - 1, 4, 20), R.color.omh_cell)
                out += MeterLine(bar.text)
            }
            return out
        }

        // ---------------------------------------------------------------------------------------------------------
        // sessions: Hermes' sessions, omh's own activity, the mobile tmux session and the selected coding run

        private fun sessions(context: Context, snap: JSONObject): List<CharSequence> {
            val status = snap.obj("status")
            val out = mutableListOf<CharSequence>()
            fun line(label: String, value: String?, color: Int = R.color.omh_body) =
                Out(context).add(label.padEnd(7), R.color.omh_accent).add(value ?: DASH, if (value == null) R.color.omh_quiet else color).text

            val hermes = status?.obj("runs")?.obj("hermes_sessions")
            out += line("hermes", hermes?.let {
                listOfNotNull(
                    it.num("live")?.let { n -> "${n.toLong()} live" },
                    it.num("open")?.let { n -> "${n.toLong()} open" },
                    it.num("total")?.let { n -> "${n.toLong()} total" },
                ).joinToString(" · ").ifEmpty { null }
            })

            val omh = status?.obj("omh")
            val live = omh?.bool("live")
            val active = omh?.bool("active")
            val state = when {
                live == true -> "live"
                active == true -> "active"
                live == false || active == false -> "idle"
                else -> null
            }
            val calls = omh?.num("open_call_count")?.toLong()
            out += line("omh", listOfNotNull(state, calls?.let { "$it open call${if (it == 1L) "" else "s"}" }).joinToString(" · ").ifEmpty { null },
                if (live == true) R.color.omh_brand else R.color.omh_body)

            val session = status?.obj("session")
            val exists = session?.bool("exists")
            val tmux = when {
                session?.bool("tmux_available") == false -> "no tmux"
                exists == true -> listOfNotNull("running", session.num("attached_clients")?.let { "${it.toLong()} attached" }).joinToString(" · ")
                exists == false -> "not started"
                else -> null
            }
            out += line("tmux", tmux, if (session?.bool("tmux_available") == false) R.color.omh_warn else R.color.omh_body)
            if (exists == true) {
                val created = parseUtc(session.str("created_at"))
                out += line("since", created?.let { since(System.currentTimeMillis() - it) })
            }

            // The run's name and its state on two lines, so the widest line stays short enough for the lines to grow.
            val run = status?.obj("runs")?.obj("coding_run")
            out += line("run", run?.str("name") ?: if (run == null) "none selected" else null,
                if (run == null) R.color.omh_quiet else R.color.omh_body)
            run?.str("status_label")?.let { out += line("state", it) }
            return out
        }

        // ---------------------------------------------------------------------------------------------------------
        // gauges: cpu (1-minute load per core), memory, disk and battery as one-line meters

        private fun gauges(context: Context, snap: JSONObject, cols: Int): List<CharSequence> {
            val system = snap.obj("status")?.obj("system")
            val out = mutableListOf<CharSequence>()
            val width = blocks(cols - LABEL - 6, 4, 24)
            fun gauge(label: String, share: Double?, value: String?, tone: Int?) {
                val o = Out(context).add(label.padEnd(LABEL), R.color.omh_accent)
                o.add((value ?: DASH).padStart(5) + " ", when { value == null -> R.color.omh_quiet; tone != null -> tone; else -> R.color.omh_ink })
                meter(o, share, width, tone ?: R.color.omh_cell)
                out += MeterLine(o.text)
            }
            val cpu = system?.obj("cpu")
            val load = cpu?.num("load_1m")
            val cores = cpu?.num("cores")?.takeIf { it > 0 }
            val perCore = if (load != null && cores != null) load / cores else null
            gauge("cpu", perCore?.coerceIn(0.0, 1.0), load?.let { String.format(Locale.US, "%.2f", it) },
                when { perCore == null -> null; perCore >= 2 -> R.color.omh_bad; perCore >= 1 -> R.color.omh_warn; else -> null })
            val mem = ratio(system?.obj("memory"))
            gauge("mem", mem, mem?.let { "${(it * 100).roundToInt()}%" }, if (mem != null && mem >= 0.9) R.color.omh_warn else null)
            val disk = ratio(system?.obj("disk"))
            gauge("disk", disk, disk?.let { "${(it * 100).roundToInt()}%" },
                when { disk == null -> null; disk >= 0.97 -> R.color.omh_bad; disk >= 0.9 -> R.color.omh_warn; else -> null })
            val battery = system?.obj("battery")
            if (battery != null) {
                val percent = battery.num("percent")
                val onBattery = battery.str("source") == "battery" && battery.bool("charging") != true
                gauge("bat", percent?.let { it / 100 }, percent?.let { "${it.roundToInt()}%" },
                    when { percent == null || !onBattery -> null; percent <= 10 -> R.color.omh_bad; percent <= 20 -> R.color.omh_warn; else -> null })
            }
            val memory = system?.obj("memory")
            val used = memory?.num("used_bytes")
            val total = memory?.num("total_bytes")
            if (used != null && total != null) {
                out += Out(context).add("${" ".repeat(LABEL)}${String.format(Locale.US, "%.1f/%.1f GiB", used / GIB, total / GIB)}", R.color.omh_quiet).text
            }
            return out
        }

        private const val LABEL = 5

        /** How many "■" fit in `cells` monospace cells, kept within min..max. */
        private fun blocks(cells: Int, min: Int, max: Int) = floor(cells / BLOCK_CELLS).toInt().coerceIn(min, max)

        /** `width` cells, the first `share` of them lit in `color`; all dark when the share is unknown. */
        private fun meter(o: Out, share: Double?, width: Int, color: Int) {
            val lit = share?.let { (it.coerceIn(0.0, 1.0) * width).roundToInt() } ?: 0
            if (lit > 0) o.add("■".repeat(lit), color)
            if (width - lit > 0) o.add("■".repeat(width - lit), R.color.omh_cell_off)
        }

        /** "3d 4h", "2h 5m", "12m", "now". */
        private fun since(ms: Long): String {
            val s = ms.coerceAtLeast(0) / 1000
            val d = s / 86_400
            val h = s % 86_400 / 3_600
            val m = s % 3_600 / 60
            return when {
                d > 0 -> "${d}d ${h}h"
                h > 0 -> "${h}h ${m}m"
                m > 0 -> "${m}m"
                else -> "now"
            }
        }

        private fun JSONArray.objects(): List<JSONObject> = (0 until length()).mapNotNull { optJSONObject(it) }
    }
}

class OmhTodoWidget : OmhListWidget(Kind.TODO)
class OmhDagWidget : OmhListWidget(Kind.DAG)
class OmhSessionsWidget : OmhListWidget(Kind.SESSIONS)
class OmhGaugesWidget : OmhListWidget(Kind.GAUGES)
