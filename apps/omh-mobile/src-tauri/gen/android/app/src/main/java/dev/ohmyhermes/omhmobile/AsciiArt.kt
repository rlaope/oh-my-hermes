package dev.ohmyhermes.omhmobile

import android.content.Context
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * The launch splash's arts, for the widgets: the same maths as src/splash/art.ts, which draws them in the app. A widget
 * draws a fixed loop of frames, so each art here is drawn at a time `t` inside its loop, LOOP_S long, and its motion
 * comes back to where it started at the end of the loop.
 *
 * The torus and the ripples are Omalauncher's (MIT, Copyright (c) 2026 Simon Schubert and contributors;
 * app/src/main/kotlin/dev/omalauncher/ui/terminal/AsciiArt.kt, see THIRD_PARTY_NOTICES.md). The winged orb and the
 * caduceus are omh's own.
 *
 * `aspect` is a cell's width over its height.
 */
internal abstract class AsciiArt(val cols: Int, val rows: Int, protected val aspect: Float) {
    val chars = CharArray(cols * rows) { ' ' }
    val light = FloatArray(cols * rows)

    /** How long one loop is, in seconds. */
    abstract val loopS: Float

    /** Draw the art at `t` seconds into its loop (0 until loopS). */
    abstract fun frame(t: Float)

    protected fun clear() = chars.fill(' ')

    protected fun shade(x: Int, y: Int, level: Float) {
        if (x !in 0 until cols || y !in 0 until rows) return
        val l = level.coerceIn(0f, 1f)
        val i = y * cols + x
        chars[i] = RAMP[(l * (RAMP.length - 1)).roundToInt()]
        light[i] = l
    }

    /**
     * The frame as lines of text, each cell coloured along the splash's ramp (src/terminal/theme.ts: edge violet, label
     * violet, wordmark rose, ink). One span per run of a colour; blanks join the run they sit in.
     */
    fun text(context: Context): SpannableStringBuilder {
        val stops = intArrayOf(
            context.getColor(R.color.omh_edge),
            context.getColor(R.color.omh_accent),
            context.getColor(R.color.omh_brand),
            context.getColor(R.color.omh_ink),
        )
        val out = SpannableStringBuilder()
        for (y in 0 until rows) {
            if (y > 0) out.append('\n')
            var runStart = out.length
            var runColor = 0
            var hasRun = false
            for (x in 0 until cols) {
                val i = y * cols + x
                val c = chars[i]
                if (c != ' ') {
                    val color = gradient(stops, (light[i] * (RAMP.length - 1)).roundToInt() / (RAMP.length - 1f))
                    if (hasRun && color != runColor) {
                        out.setSpan(ForegroundColorSpan(runColor), runStart, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                        runStart = out.length
                    }
                    if (!hasRun) runStart = out.length
                    runColor = color
                    hasRun = true
                }
                out.append(c)
            }
            if (hasRun) out.setSpan(ForegroundColorSpan(runColor), runStart, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        return out
    }

    companion object {
        const val RAMP = ".,-~:;=!*#\$@"
        const val TAU = 6.2831855f

        /** A monospace cell (the widget TextViews: `monospace`, no font padding): about 0.6 em wide, 1.17 em tall. */
        const val CELL_WIDTH_EM = 0.6f
        const val CELL_HEIGHT_EM = 1.17f

        private fun gradient(stops: IntArray, at: Float): Int {
            val scaled = at * (stops.size - 1)
            val i = scaled.toInt().coerceAtMost(stops.size - 2)
            return blend(stops[i], stops[i + 1], scaled - i)
        }

        private fun blend(a: Int, b: Int, t: Float): Int {
            fun ch(shift: Int) = ((a shr shift and 0xff) + ((b shr shift and 0xff) - (a shr shift and 0xff)) * t).roundToInt()
            return (0xff shl 24) or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
        }
    }
}

/** Omalauncher's torus, with both of its angles making one whole turn over the loop. */
internal class AsciiTorus(cols: Int, rows: Int, aspect: Float) : AsciiArt(cols, rows, aspect) {
    private val depth = FloatArray(cols * rows)
    override val loopS = 4.8f

    override fun frame(t: Float) {
        val turn = TAU * t / loopS
        clear()
        depth.fill(0f)
        val cosA = cos(turn)
        val sinA = sin(turn)
        val cosB = cos(turn)
        val sinB = sin(turn)
        val k1 = cols * K2 * 3f / (8f * (R1 + R2))
        var theta = 0f
        while (theta < TAU) {
            val cosT = cos(theta)
            val sinT = sin(theta)
            var phi = 0f
            while (phi < TAU) {
                val cosP = cos(phi)
                val sinP = sin(phi)
                val circleX = R2 + R1 * cosT
                val circleY = R1 * sinT
                val x = circleX * (cosB * cosP + sinA * sinB * sinP) - circleY * cosA * sinB
                val y = circleX * (sinB * cosP - sinA * cosB * sinP) + circleY * cosA * cosB
                val z = K2 + cosA * circleX * sinP + circleY * sinA
                val ooz = 1f / z
                val xp = (cols / 2f + k1 * ooz * x).toInt()
                val yp = (rows / 2f - k1 * ooz * y * aspect).toInt()
                if (xp in 0 until cols && yp in 0 until rows) {
                    val i = yp * cols + xp
                    if (ooz > depth[i]) {
                        depth[i] = ooz
                        val l = cosP * cosT * sinB - cosA * cosT * sinP - sinA * sinT + cosB * (cosA * sinT - cosT * sinA * sinP)
                        shade(xp, yp, (l + SQRT2) / (2f * SQRT2))
                    }
                }
                phi += 0.02f
            }
            theta += 0.07f
        }
    }

    private companion object {
        const val R1 = 1f
        const val R2 = 2f
        const val K2 = 5f
        const val SQRT2 = 1.4142135f
    }
}

/** Omalauncher's ripples, already spread over the whole grid; one loop is one wave. */
internal class AsciiRipples(cols: Int, rows: Int, aspect: Float) : AsciiArt(cols, rows, aspect) {
    private val reach = sqrt(dx(0) * dx(0) + dy(0) * dy(0)) + 1f
    override val loopS = TAU / SPEED

    private fun dx(x: Int) = x + 0.5f - cols / 2f
    private fun dy(y: Int) = (y + 0.5f - rows / 2f) / aspect

    override fun frame(t: Float) {
        clear()
        for (y in 0 until rows) {
            for (x in 0 until cols) {
                val px = dx(x)
                val py = dy(y)
                val r = sqrt(px * px + py * py)
                val fade = 1f - r / reach
                if (fade <= 0f) continue
                val v = cos(r * WAVE - t * SPEED)
                if (v > 0.4f) shade(x, y, (v - 0.4f) / 0.6f * (0.3f + 0.7f * fade))
            }
        }
    }

    private companion object {
        const val WAVE = 0.55f
        const val SPEED = 6.5f
    }
}

/**
 * omh's own arts: 3D samples projected with a little perspective, kept by a depth test, shaded by one light from the
 * upper left front. `width` and `height` are the art's size in its own units; it fills 90% of the grid.
 */
internal abstract class ProjectedArt(cols: Int, rows: Int, aspect: Float, width: Float, height: Float, private val yMid: Float) :
    AsciiArt(cols, rows, aspect) {
    private val depth = FloatArray(cols * rows)
    private val scale = min(0.9f * cols / width, 0.9f * rows / (height * aspect))

    protected fun begin() {
        clear()
        depth.fill(0f)
    }

    /** A sample at (x, y, z), z away from the viewer, lit at `level`; the nearest sample of a cell wins. */
    protected fun plot(x: Float, y: Float, z: Float, level: Float) {
        val ooz = 1f / (CAM + z)
        val f = CAM * ooz * scale
        val xp = (cols / 2f + f * x).toInt()
        val yp = (rows / 2f - f * (y - yMid) * aspect).toInt()
        if (xp !in 0 until cols || yp !in 0 until rows) return
        val i = yp * cols + xp
        if (ooz <= depth[i]) return
        depth[i] = ooz
        shade(xp, yp, level)
    }

    /** A shaded ball: the light on its surface, and a small highlight. */
    protected fun ball(cx: Float, cy: Float, cz: Float, radius: Float) {
        var th = 0f
        while (th < TAU) {
            var ph = -PI.toFloat() / 2
            while (ph <= PI.toFloat() / 2) {
                val nx = cos(ph) * cos(th)
                val ny = sin(ph)
                val nz = cos(ph) * sin(th)
                val d = max(0f, nx * LX + ny * LY + nz * LZ)
                plot(cx + radius * nx, cy + radius * ny, cz + radius * nz, 0.12f + 0.7f * d + 0.35f * d.pow(24))
                ph += 0.07f
            }
            th += 0.07f
        }
    }

    /**
     * One feathered wing from its shoulder, `side` 1 to the right and -1 to the left. Five feathers fan from below the
     * shoulder to above it, longer towards the top, rounded, lit along the shaft and parted at the tips. `lift` turns
     * the wing up about the axis through the viewer (the flap), `sweep` turns it back about the vertical.
     */
    protected fun wing(sx: Float, sy: Float, side: Float, size: Float, lift: Float, sweep: Float) {
        val cosL = cos(lift)
        val sinL = sin(lift)
        val cosS = cos(sweep)
        val sinS = sin(sweep)
        val lit = abs(side * -sinS * LX - cosS * LZ)
        var phi = WING_FROM
        while (phi <= WING_TO) {
            val s = (phi - WING_FROM) / (WING_TO - WING_FROM)
            val feather = s * FEATHERS
            val frac = feather - floor(feather)
            val length = (0.42f + 0.53f * s.pow(0.8f)) * (0.84f + 0.16f * sin(PI.toFloat() * frac))
            val edge = abs(frac - 0.5f) * 2
            val seam = 0.55f + 0.5f * (1 - edge * edge)
            val cosP = cos(phi)
            val sinP = sin(phi)
            var rho = 0.08f
            while (rho <= 1f) {
                if (!(rho > 0.4f && edge > 0.62f)) {
                    val u = rho * length * cosP * size
                    val v = rho * length * sinP * size
                    val x1 = u * cosL - v * sinL
                    val y1 = u * sinL + v * cosL
                    val covert = if (rho < 0.3f) 1.1f else 1f
                    plot(sx + side * x1 * cosS, sy + y1, -x1 * sinS, (0.18f + 0.82f * lit) * seam * (0.7f + 0.3f * rho) * covert)
                }
                rho += 0.01f
            }
            phi += 0.008f
        }
    }

    protected class Beat(t: Float, period: Float) {
        val w = TAU * t / period
        val lift = 0.42f * sin(w)
        val sweep = 0.45f + 0.28f * cos(w)
    }

    companion object {
        private const val CAM = 4f
        private const val WING_FROM = -0.6f
        private const val WING_TO = 0.95f
        private const val FEATHERS = 5
        private val L_NORM = sqrt(0.45f * 0.45f + 0.55f * 0.55f + 0.7f * 0.7f)
        val LX = -0.45f / L_NORM
        val LY = 0.55f / L_NORM
        val LZ = -0.7f / L_NORM
    }
}

/** A lit orb between two beating wings, rising a little on each downstroke. Two beats to a loop. */
internal class AsciiWings(cols: Int, rows: Int, aspect: Float) : ProjectedArt(cols, rows, aspect, 2.3f, 1.7f, 0.22f) {
    override val loopS = 2 * BEAT_S

    override fun frame(t: Float) {
        val beat = Beat(t, BEAT_S)
        val bob = 0.04f * sin(beat.w + 1.2f)
        begin()
        ball(0f, bob, 0f, 0.24f)
        wing(0.19f, 0.05f + bob, 1f, 1f, beat.lift, beat.sweep)
        wing(-0.19f, 0.05f + bob, -1f, 1f, beat.lift, beat.sweep)
    }

    private companion object {
        const val BEAT_S = 1.1f
    }
}

/** Hermes' staff: two snakes winding up a rod that turns once a loop, under a pair of wings beating four times. */
internal class AsciiCaduceus(cols: Int, rows: Int, aspect: Float) : ProjectedArt(cols, rows, aspect, 1.6f, 2.1f, 0.04f) {
    override val loopS = TURN_S

    override fun frame(t: Float) {
        val spin = TAU * t / TURN_S
        val beat = Beat(t, BEAT_S)
        begin()
        var y = -1f
        while (y <= 0.88f) {
            var th = 0f
            while (th < TAU) {
                val nx = cos(th)
                val nz = sin(th)
                plot(0.028f * nx, y, 0.028f * nz, 0.1f + 0.75f * max(0f, nx * LX + nz * LZ))
                th += 0.3f
            }
            y += 0.012f
        }
        ball(0f, 0.93f, 0f, 0.065f)
        val from = -0.82f
        val to = 0.55f
        val k = TAU * 2 / (to - from)
        for (j in 0 until 2) {
            var sy = from
            while (sy <= to) {
                val s = (sy - from) / (to - from)
                val a = k * (sy - from) + spin + j * PI.toFloat()
                val r = 0.09f + 0.22f * s.pow(0.6f)
                val rs = 0.06f * min(1f, 0.35f + s * 3)
                tube(r * cos(a), sy, r * sin(a), rs)
                sy += 0.008f
            }
            val a = k * (to - from) + spin + j * PI.toFloat()
            tube(0.34f * cos(a), to + 0.03f, 0.34f * sin(a), 0.09f)
        }
        wing(0.04f, 0.72f, 1f, 0.62f, beat.lift, beat.sweep)
        wing(-0.04f, 0.72f, -1f, 0.62f, beat.lift, beat.sweep)
    }

    private fun tube(cx: Float, cy: Float, cz: Float, radius: Float) {
        var a = 0f
        while (a < TAU) {
            var b = -1.5f
            while (b <= 1.5f) {
                val nx = cos(b) * cos(a)
                val ny = sin(b)
                val nz = cos(b) * sin(a)
                val d = max(0f, nx * LX + ny * LY + nz * LZ)
                plot(cx + radius * nx, cy + radius * ny, cz + radius * nz, 0.12f + 0.75f * d + 0.25f * d.pow(16))
                b += 0.5f
            }
            a += 0.5f
        }
    }

    private companion object {
        const val TURN_S = 3.6f
        const val BEAT_S = 0.9f
    }
}
