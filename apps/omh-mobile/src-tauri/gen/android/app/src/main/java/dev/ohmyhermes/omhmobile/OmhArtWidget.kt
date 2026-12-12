package dev.ohmyhermes.omhmobile

import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.os.Bundle
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.util.TypedValue
import android.widget.RemoteViews
import org.json.JSONObject
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * The launch splash's arts on the home screen, one widget each (the torus, Hermes' winged orb, his caduceus, the
 * ripples, his winged helmet, his winged sandal, his flying letter), over the splash's status line
 * ("⠋  omh @ kami · idle").
 *
 * A widget cannot draw on a clock: the app would have to push a new picture many times a second, which Android neither
 * allows nor should. So each draw renders one loop of the art as `frames` text frames into a ViewFlipper
 * (res/layout/omh_torus_widget.xml), and the launcher flips them itself, `loopS / frames` apart. The flipper runs only
 * while the home screen shows it; the app does no work between draws. Each art's motion comes back to where it started
 * at the end of its loop (AsciiArt.kt), so the last frame runs into the first.
 *
 * The grid is sized to the widget at each draw (OPTION_APPWIDGET_*), at TEXT_DP per cell, smaller when the widget is.
 *
 * The Hermes widgets (`hermes`) draw four of the arts in Hermes' gold on a dark gold page, with the Hermes Agent
 * wordmark at the foot in place of the status line (HermesWordmark), and their tap opens the Hermes Agent TUI
 * (OmhWidget.OPEN_HERMES) instead of omh.
 */
abstract class OmhArtWidget internal constructor(private val art: Art, private val hermes: Boolean = false) : AppWidgetProvider() {
    /** `splash` is the art's name in src/splash/art.ts (ART_KINDS). */
    internal enum class Art(val make: (Int, Int, Float) -> AsciiArt, val frames: Int) {
        TORUS(::AsciiTorus, 40),
        WINGS(::AsciiWings, 32),
        CADUCEUS(::AsciiCaduceus, 40),
        RIPPLES(::AsciiRipples, 16),
        HELMET(::AsciiHelmet, 32),
        SANDAL(::AsciiSandal, 32),
        LETTER(::AsciiLetter, 32),
        ;

        val splash get() = name.lowercase()
    }

    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        draw(context, manager, ids, art, hermes)
    }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) {
        draw(context, manager, intArrayOf(id), art, hermes)
    }

    companion object {
        private const val SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        private const val TEXT_DP = 6.5f
        private const val MIN_TEXT_DP = 4.5f
        private const val PADDING_DP = 12 * 2
        /** The status line under the art and the gap above it, in cells. */
        private const val STATUS_ROWS = 2
        private const val MIN_ROWS = 8
        /** The torus is about 0.75 cols wide and 0.39 cols tall in rows (at a 0.51 cell aspect): wider grids add only blank. */
        private const val TORUS_COLS_PER_ROW = 2.5f
        private const val FALLBACK_DP = 150
        /** The gap between a Hermes widget's art and its wordmark. */
        private const val WORDMARK_GAP_DP = 6

        /** Every art widget class, with its art and whether it is a Hermes one. */
        private val KINDS = listOf(
            Triple(OmhTorusWidget::class.java, Art.TORUS, false),
            Triple(OmhWingsWidget::class.java, Art.WINGS, false),
            Triple(OmhCaduceusWidget::class.java, Art.CADUCEUS, false),
            Triple(OmhRipplesWidget::class.java, Art.RIPPLES, false),
            Triple(OmhHelmetWidget::class.java, Art.HELMET, false),
            Triple(OmhSandalWidget::class.java, Art.SANDAL, false),
            Triple(OmhLetterWidget::class.java, Art.LETTER, false),
            Triple(HermesCaduceusWidget::class.java, Art.CADUCEUS, true),
            Triple(HermesWingsWidget::class.java, Art.WINGS, true),
            Triple(HermesHelmetWidget::class.java, Art.HELMET, true),
            Triple(HermesSandalWidget::class.java, Art.SANDAL, true),
        )

        /** Re-draw every placed art widget (their status line, their tap) from the snapshot. */
        fun refreshAll(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            for ((cls, art, hermes) in KINDS) {
                val ids = manager.getAppWidgetIds(ComponentName(context, cls))
                if (ids.isNotEmpty()) draw(context, manager, ids, art, hermes)
            }
        }

        private fun draw(context: Context, manager: AppWidgetManager, ids: IntArray, art: Art, hermes: Boolean) {
            val snap = readSnapshot(context)
            for (id in ids) {
                val options = manager.getAppWidgetOptions(id)
                val widthDp = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH).takeIf { it > 0 } ?: FALLBACK_DP
                val heightDp = options.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT).takeIf { it > 0 } ?: FALLBACK_DP
                val v = if (hermes) hermesViews(context, snap, art, widthDp - PADDING_DP, heightDp - PADDING_DP)
                else views(context, snap, art, widthDp - PADDING_DP, heightDp - PADDING_DP)
                manager.updateAppWidget(id, v)
            }
        }

        /** The cell size for `heightDp`: TEXT_DP when MIN_ROWS fit, else as small as MIN_TEXT_DP. */
        private fun textSize(heightDp: Int, statusRows: Int): Float {
            var size = TEXT_DP
            while (size > MIN_TEXT_DP && rowsFor(heightDp, size, statusRows) < MIN_ROWS) size -= 0.5f
            return size
        }

        private fun makeArt(kind: Art, widthDp: Int, rows: Int, size: Float): AsciiArt {
            var cols = max(floor(widthDp / (size * AsciiArt.CELL_WIDTH_EM)).toInt(), 8)
            if (kind == Art.TORUS) cols = max(min(cols, (rows * TORUS_COLS_PER_ROW).toInt()), 8)
            return kind.make(cols, rows, AsciiArt.CELL_WIDTH_EM / AsciiArt.CELL_HEIGHT_EM)
        }

        /** The art's frames into the flipper, `line` (when given) under each one. */
        private fun addFrames(context: Context, v: RemoteViews, kind: Art, art: AsciiArt, size: Float, stops: IntArray, line: ((Int, SpannableStringBuilder) -> Unit)?) {
            v.setInt(R.id.flipper, "setFlipInterval", (art.loopS * 1000 / kind.frames).roundToInt())
            v.removeAllViews(R.id.flipper)
            for (f in 0 until kind.frames) {
                art.frame(art.loopS * f / kind.frames)
                val text = art.text(context, stops)
                line?.invoke(f, text)
                val frame = RemoteViews(context.packageName, R.layout.omh_torus_frame)
                frame.setTextViewText(R.id.frame, text)
                frame.setTextViewTextSize(R.id.frame, TypedValue.COMPLEX_UNIT_DIP, size)
                v.addView(R.id.flipper, frame)
            }
        }

        private fun views(context: Context, snap: JSONObject?, kind: Art, widthDp: Int, heightDp: Int): RemoteViews {
            val size = textSize(heightDp, STATUS_ROWS)
            val rows = max(rowsFor(heightDp, size, STATUS_ROWS), 4)
            val art = makeArt(kind, widthDp, rows, size)
            val status = status(context, snap)

            val v = RemoteViews(context.packageName, R.layout.omh_torus_widget)
            v.setOnClickPendingIntent(R.id.widget_root, openIntent(context, snap != null, kind.splash))
            addFrames(context, v, kind, art, size, AsciiArt.omhStops(context)) { f, text ->
                text.append("\n\n")
                val spinnerAt = text.length
                text.append(SPINNER[f % SPINNER.length])
                text.setSpan(ForegroundColorSpan(context.getColor(R.color.omh_accent)), spinnerAt, text.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                text.append("  ").append(status)
            }
            return v
        }

        /**
         * A Hermes widget: the art in gold over the Hermes Agent wordmark (the six-line banner across the width, its cells
         * no wider than the art's, or the one line where even that would be too small: HermesWordmark.MIN_CELL_DP); the
         * tap opens the Hermes Agent TUI.
         */
        private fun hermesViews(context: Context, snap: JSONObject?, kind: Art, widthDp: Int, heightDp: Int): RemoteViews {
            var size = textSize(heightDp, 0)
            var markDp = HermesWordmark.heightDp(widthDp.toFloat(), size * AsciiArt.CELL_WIDTH_EM)
            var artDp = (heightDp - markDp - WORDMARK_GAP_DP).toInt()
            size = textSize(artDp, 0)
            markDp = HermesWordmark.heightDp(widthDp.toFloat(), size * AsciiArt.CELL_WIDTH_EM)
            artDp = (heightDp - markDp - WORDMARK_GAP_DP).toInt()
            val rows = max(rowsFor(artDp, size, 0), 4)
            val art = makeArt(kind, widthDp, rows, size)

            val v = RemoteViews(context.packageName, R.layout.omh_hermes_widget)
            v.setOnClickPendingIntent(R.id.widget_root, openIntent(context, snap != null, kind.splash, OmhWidget.OPEN_HERMES))
            addFrames(context, v, kind, art, size, AsciiArt.goldStops(context), null)
            v.setImageViewBitmap(R.id.wordmark, HermesWordmark.draw(context, widthDp.toFloat(), size * AsciiArt.CELL_WIDTH_EM))
            return v
        }

        private fun rowsFor(heightDp: Int, size: Float, statusRows: Int) = floor(heightDp / (size * AsciiArt.CELL_HEIGHT_EM)).toInt() - statusRows

        /** "omh @ kami · idle" as the splash's status line writes it, the name in the muted ink; just "omh" before a link. */
        private fun status(context: Context, snap: JSONObject?): CharSequence {
            val out = SpannableStringBuilder("omh")
            out.setSpan(ForegroundColorSpan(context.getColor(R.color.omh_brand)), 0, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            val name = computerName(snap) ?: return out
            val at = out.length
            out.append(" @ ").append(name)
            val omh = snap?.obj("status")?.obj("omh")
            val state = when {
                omh?.bool("live") == true -> "live"
                omh?.bool("active") == true -> "active"
                omh?.bool("live") == false || omh?.bool("active") == false -> "idle"
                else -> null
            }
            if (state != null) out.append(" · ").append(state)
            out.setSpan(ForegroundColorSpan(context.getColor(R.color.omh_muted)), at, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            return out
        }
    }
}

class OmhTorusWidget : OmhArtWidget(Art.TORUS)
class OmhWingsWidget : OmhArtWidget(Art.WINGS)
class OmhCaduceusWidget : OmhArtWidget(Art.CADUCEUS)
class OmhRipplesWidget : OmhArtWidget(Art.RIPPLES)
class OmhHelmetWidget : OmhArtWidget(Art.HELMET)
class OmhSandalWidget : OmhArtWidget(Art.SANDAL)
class OmhLetterWidget : OmhArtWidget(Art.LETTER)
class HermesCaduceusWidget : OmhArtWidget(Art.CADUCEUS, hermes = true)
class HermesWingsWidget : OmhArtWidget(Art.WINGS, hermes = true)
class HermesHelmetWidget : OmhArtWidget(Art.HELMET, hermes = true)
class HermesSandalWidget : OmhArtWidget(Art.SANDAL, hermes = true)
