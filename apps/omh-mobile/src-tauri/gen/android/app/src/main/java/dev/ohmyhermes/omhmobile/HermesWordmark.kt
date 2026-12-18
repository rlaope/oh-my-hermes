package dev.ohmyhermes.omhmobile

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * The Hermes Agent wordmark at the foot of the Hermes widgets, as a picture.
 *
 * Wide enough, it is Hermes Agent's own six-line "HERMES-AGENT" banner (hermes-agent, ui-tui/src/banner.ts LOGO_ART,
 * MIT, Copyright (c) 2025 Nous Research; see THIRD_PARTY_NOTICES.md), row by row in its gradient (primary, accent,
 * border: gold, amber, bronze). Narrower, a one-line "HERMES AGENT". The banner's cells (full blocks and double box
 * lines) are drawn as shapes on a fixed grid, not set as text, so no font's glyph widths can push a line wider than the
 * widget: the picture is exactly as wide as it is given, never cut and never wrapped.
 */
internal object HermesWordmark {
    private val LOGO = arrayOf(
        "██╗  ██╗███████╗██████╗ ███╗   ███╗███████╗███████╗       █████╗  ██████╗ ███████╗███╗   ██╗████████╗",
        "██║  ██║██╔════╝██╔══██╗████╗ ████║██╔════╝██╔════╝      ██╔══██╗██╔════╝ ██╔════╝████╗  ██║╚══██╔══╝",
        "███████║█████╗  ██████╔╝██╔████╔██║█████╗  ███████╗█████╗███████║██║  ███╗█████╗  ██╔██╗ ██║   ██║   ",
        "██╔══██║██╔══╝  ██╔══██╗██║╚██╔╝██║██╔══╝  ╚════██║╚════╝██╔══██║██║   ██║██╔══╝  ██║╚██╗██║   ██║   ",
        "██║  ██║███████╗██║  ██║██║ ╚═╝ ██║███████╗███████║      ██║  ██║╚██████╔╝███████╗██║ ╚████║   ██║   ",
        "╚═╝  ╚═╝╚══════╝╚═╝  ╚═╝╚═╝     ╚═╝╚══════╝╚══════╝      ╚═╝  ╚═╝ ╚═════╝ ╚══════╝╚═╝  ╚═══╝   ╚═╝   ",
    )
    val LOGO_COLS = LOGO.maxOf { it.length }
    val LOGO_ROWS = LOGO.size

    /** banner.ts LOGO_GRADIENT [primary, primary, accent, accent, border, border]. */
    private val LOGO_GRADIENT = intArrayOf(R.color.omh_gold, R.color.omh_gold, R.color.omh_gold_amber, R.color.omh_gold_amber, R.color.omh_gold_bronze, R.color.omh_gold_bronze)

    private const val COMPACT = "HERMES AGENT"
    private const val COMPACT_MAX_DP = 11f

    /**
     * The banner is drawn when its cells are at least this wide (dp). Its letters are six cells tall, so at this floor
     * they stand about 15dp high and read at a glance; a 2-wide widget (about 146dp inside) still shows the banner.
     */
    const val MIN_CELL_DP = 1.3f

    /** The banner's cell width (dp) in `widthDp`, no wider than `maxCellDp`; null when it would be too small to read. */
    fun logoCell(widthDp: Float, maxCellDp: Float): Float? {
        val cell = min(maxCellDp, widthDp / LOGO_COLS)
        return if (cell >= MIN_CELL_DP) cell else null
    }

    /** The picture's height (dp) for `widthDp`: the banner's six rows, or the one line. */
    fun heightDp(widthDp: Float, maxCellDp: Float): Float {
        val cell = logoCell(widthDp, maxCellDp)
        return if (cell != null) cell * cellAspect() * LOGO_ROWS else compactSize(widthDp) * 1.3f
    }

    private fun cellAspect() = AsciiArt.CELL_HEIGHT_EM / AsciiArt.CELL_WIDTH_EM

    private fun compactSize(widthDp: Float) = min(COMPACT_MAX_DP, widthDp / (COMPACT.length * AsciiArt.CELL_WIDTH_EM * 1.15f))

    /** The wordmark `widthDp` wide (the banner's cells no wider than `maxCellDp`), at the screen's density. */
    fun draw(context: Context, widthDp: Float, maxCellDp: Float): Bitmap {
        val density = context.resources.displayMetrics.density
        val cell = logoCell(widthDp, maxCellDp)
        val w = max(1, (widthDp * density).roundToInt())
        val h = max(1, ceil(heightDp(widthDp, maxCellDp) * density).toInt())
        val bitmap = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        if (cell != null) {
            // whole pixels and no anti-aliasing: neighbouring blocks share an edge exactly, with no seam between them
            val paint = Paint()
            val cw = cell * density
            val ch = cw * cellAspect()
            val left = (w - cw * LOGO_COLS) / 2f
            for ((row, line) in LOGO.withIndex()) {
                paint.color = context.getColor(LOGO_GRADIENT[row])
                val y0 = (row * ch).roundToInt().toFloat()
                val y1 = ((row + 1) * ch).roundToInt().toFloat()
                for ((col, c) in line.withIndex()) {
                    val x0 = (left + col * cw).roundToInt().toFloat()
                    val x1 = (left + (col + 1) * cw).roundToInt().toFloat()
                    drawCell(canvas, paint, c, x0, y0, x1 - x0, y1 - y0)
                }
            }
        } else {
            val paint = Paint(Paint.ANTI_ALIAS_FLAG)
            paint.typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            paint.textSize = compactSize(widthDp) * density
            paint.letterSpacing = 0.15f
            val hermes = "HERMES "
            val total = paint.measureText(COMPACT)
            var x = (w - total) / 2f
            val y = h / 2f - (paint.ascent() + paint.descent()) / 2f
            paint.color = context.getColor(R.color.omh_gold)
            canvas.drawText(hermes, x, y, paint)
            x += paint.measureText(hermes)
            paint.color = context.getColor(R.color.omh_gold_amber)
            canvas.drawText(COMPACT.substring(hermes.length), x, y, paint)
        }
        return bitmap
    }

    /** One banner cell at (x, y), w × h: a full block, or a double box line or corner. */
    private fun drawCell(canvas: Canvas, paint: Paint, c: Char, x: Float, y: Float, w: Float, h: Float) {
        if (c == '█') {
            canvas.drawRect(x, y, x + w, y + h, paint)
            return
        }
        // the two strokes of a double line sit `g` either side of the cell's middle, `t` thick, on whole pixels
        val t = max(1f, (w * 0.16f).roundToInt().toFloat())
        val g = w * 0.22f
        val cx = x + w / 2f
        val cy = y + h / 2f
        fun px(v: Float) = v.roundToInt().toFloat()
        fun hLine(x0: Float, x1: Float, at: Float) = canvas.drawRect(px(x0), px(at - t / 2f), px(x1), px(at - t / 2f) + t, paint)
        fun vLine(y0: Float, y1: Float, at: Float) = canvas.drawRect(px(at - t / 2f), px(y0), px(at - t / 2f) + t, px(y1), paint)
        val r = x + w
        val b = y + h
        when (c) {
            '═' -> {
                hLine(x, r, cy - g)
                hLine(x, r, cy + g)
            }
            '║' -> {
                vLine(y, b, cx - g)
                vLine(y, b, cx + g)
            }
            '╗' -> { // from the left, down
                hLine(x, cx + g + t / 2f, cy - g)
                vLine(cy - g - t / 2f, b, cx + g)
                hLine(x, cx - g + t / 2f, cy + g)
                vLine(cy + g - t / 2f, b, cx - g)
            }
            '╔' -> { // to the right, down
                hLine(cx - g - t / 2f, r, cy - g)
                vLine(cy - g - t / 2f, b, cx - g)
                hLine(cx + g - t / 2f, r, cy + g)
                vLine(cy + g - t / 2f, b, cx + g)
            }
            '╝' -> { // from the left, up
                hLine(x, cx + g + t / 2f, cy + g)
                vLine(y, cy + g + t / 2f, cx + g)
                hLine(x, cx - g + t / 2f, cy - g)
                vLine(y, cy - g + t / 2f, cx - g)
            }
            '╚' -> { // to the right, up
                hLine(cx - g - t / 2f, r, cy + g)
                vLine(y, cy + g + t / 2f, cx - g)
                hLine(cx + g - t / 2f, r, cy - g)
                vLine(y, cy - g + t / 2f, cx + g)
            }
        }
    }
}
