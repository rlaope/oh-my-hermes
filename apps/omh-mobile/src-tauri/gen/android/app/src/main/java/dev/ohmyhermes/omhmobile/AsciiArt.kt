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
 * caduceus, the helmet, the sandal and the letter are omh's own.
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
     * The frame as lines of text, each cell coloured along `stops`, dim to bright: by default the splash's ramp
     * (omhStops), or Hermes' gold for the Hermes widgets (goldStops). One span per run of a colour; blanks join the run
     * they sit in.
     */
    fun text(context: Context, stops: IntArray = omhStops(context)): SpannableStringBuilder {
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

        /** The omh splash's ramp (src/terminal/theme.ts SPLASH_COLORS: edge violet, label violet, wordmark rose, ink). */
        fun omhStops(context: Context) = intArrayOf(
            context.getColor(R.color.omh_edge),
            context.getColor(R.color.omh_accent),
            context.getColor(R.color.omh_brand),
            context.getColor(R.color.omh_ink),
        )

        /** Hermes' gold, as the Hermes splash draws it (src/terminal/theme.ts HERMES_SPLASH_COLORS). */
        fun goldStops(context: Context) = intArrayOf(
            context.getColor(R.color.omh_gold_dim),
            context.getColor(R.color.omh_gold_bronze),
            context.getColor(R.color.omh_gold_amber),
            context.getColor(R.color.omh_gold),
            context.getColor(R.color.omh_gold_cream),
        )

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
    protected fun wing(sx: Float, sy: Float, side: Float, size: Float, lift: Float, sweep: Float, sz: Float = 0f) {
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
                    plot(sx + side * x1 * cosS, sy + y1, sz - x1 * sinS, (0.18f + 0.82f * lit) * seam * (0.7f + 0.3f * rho) * covert)
                }
                rho += 0.01f
            }
            phi += 0.008f
        }
    }

    /** Lit level of a surface with normal (nx, ny, nz) under the one light, 0 when it faces away. */
    protected fun facing(nx: Float, ny: Float, nz: Float) = max(0f, nx * LX + ny * LY + nz * LZ)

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

/** Hermes' winged helmet from the side, facing right: a round cap over a brim, a wing sweeping up and back. Two beats a loop. */
internal class AsciiHelmet(cols: Int, rows: Int, aspect: Float) : ProjectedArt(cols, rows, aspect, 2.4f, 1.45f, 0.42f) {
    override val loopS = 2 * BEAT_S
    private val ct = cos(TILT)
    private val st = sin(TILT)
    private var bob = 0f

    private fun put(x: Float, y: Float, z: Float, nx: Float, ny: Float, nz: Float, base: Float, gain: Float, hi: Float) {
        val d = facing(nx, ny * ct + nz * st, -ny * st + nz * ct)
        plot(x + 0.2f, y * ct + z * st + bob, -y * st + z * ct, base + gain * d + hi * d.pow(16))
    }

    override fun frame(t: Float) {
        val beat = Beat(t, BEAT_S)
        bob = 0.035f * sin(beat.w + 1.2f)
        begin()
        var th = 0f
        while (th < TAU) {
            var ph = 0f
            while (ph <= PI.toFloat() / 2) {
                val nx = cos(ph) * cos(th)
                val ny = sin(ph)
                val nz = cos(ph) * sin(th)
                put(0.58f * nx, 0.04f + 0.52f * ny, 0.42f * nz, nx, ny, nz, 0.04f, 0.8f, 0.3f)
                ph += 0.03f
            }
            th += 0.03f
        }
        var a = 0f
        while (a < TAU) {
            val reach = 0.82f + 0.16f * max(0f, cos(a))
            var r = 0.5f
            while (r <= reach) {
                val edge = reach - r < 0.05f
                put(r * cos(a) * 1.08f, 0.03f, r * sin(a) * 0.82f, 0f, 1f, 0f, if (edge) 0.55f else 0.08f, if (edge) 0.4f else 0.3f, 0f)
                r += 0.012f
            }
            a += 0.01f
        }
        a = 0f
        while (a < TAU) {
            var y = 0.05f
            while (y <= 0.13f) {
                put(0.585f * cos(a), y, 0.425f * sin(a), cos(a), 0.2f, sin(a), 0.5f, 0.45f, 0f)
                y += 0.02f
            }
            a += 0.012f
        }
        wing(-0.2f, 0.36f + bob, -1f, 1.1f, -0.12f + 0.4f * beat.lift, 0.2f + 0.6f * (beat.sweep - 0.45f), -0.4f)
    }

    private companion object {
        const val BEAT_S = 1.2f
        const val TILT = 0.3f
    }
}

/** Hermes' winged sandal, the talaria, from the side and facing right: straps lit over a dim foot, a wing at the heel. Two steps a loop. */
internal class AsciiSandal(cols: Int, rows: Int, aspect: Float) : ProjectedArt(cols, rows, aspect, 2.2f, 1.3f, 0.4f) {
    override val loopS = 2 * BEAT_S
    private val ct = cos(TILT)
    private val st = sin(TILT)
    private var cr = 1f
    private var sr = 0f
    private var rise = 0f

    private fun put(x: Float, y: Float, z: Float, level: Float, near: Float = 0f) {
        val x1 = x * cr - y * sr
        val y1 = x * sr + y * cr
        plot(x1 + 0.25f, y1 * ct + z * st + rise, -y1 * st + z * ct - near, level)
    }

    override fun frame(t: Float) {
        val beat = Beat(t, BEAT_S)
        val rock = 0.08f * sin(beat.w)
        cr = cos(rock)
        sr = sin(rock)
        rise = 0.04f * sin(beat.w + 0.8f)
        begin()
        var x = -0.85f
        while (x <= 0.85f) {
            val u = (x + 0.85f) / 1.7f
            val half = 0.24f * sin(PI.toFloat() * min(1f, 0.05f + u * 0.97f)).pow(0.5f)
            val high = 0.08f + 0.3f * (1 - u).pow(1.3f)
            var y = -0.12f
            while (y <= 0f) {
                put(x, y, -half - 0.03f, 0.72f)
                y += 0.015f
            }
            var b = 0.1f
            while (b <= PI.toFloat() - 0.1f) {
                put(x, high * sin(b), -half * cos(b), 0.1f + 0.22f * sin(b))
                b += 0.04f
            }
            if (abs(x - 0.45f) < 0.04f || abs(x - 0.05f) < 0.04f) {
                b = 0.05f
                while (b <= PI.toFloat() - 0.05f) {
                    put(x, high * sin(b), -half * cos(b), 0.92f, 0.02f)
                    b += 0.02f
                }
            }
            x += 0.01f
        }
        var y = 0.18f
        while (y <= 0.95f) {
            var a = 0f
            while (a < TAU) {
                val k = y * 9
                val strap = abs(sin(k + a / 2)) < 0.22f || abs(sin(k - a / 2)) < 0.22f
                put(-0.5f + 0.17f * cos(a), y, 0.17f * sin(a), if (strap) 0.9f else 0.08f + 0.18f * max(0f, -cos(a)), if (strap) 0.02f else 0f)
                a += 0.05f
            }
            y += 0.01f
        }
        wing(-0.56f, 0.66f, -1f, 0.78f, 0.3f + 0.45f * beat.lift, 0.2f + 0.6f * (beat.sweep - 0.45f), -0.22f)
    }

    private companion object {
        const val BEAT_S = 1.0f
        const val TILT = 0.3f
    }
}

/** Hermes' errand: a letter flying on two beating wings, the wind streaming past behind it. Two beats a loop. */
internal class AsciiLetter(cols: Int, rows: Int, aspect: Float) : ProjectedArt(cols, rows, aspect, 2.05f, 1.45f, 0.16f) {
    override val loopS = 2 * BEAT_S

    override fun frame(t: Float) {
        val beat = Beat(t, BEAT_S)
        val bob = 0.05f * sin(beat.w + 1.2f)
        val yaw = 0.25f + 0.06f * sin(beat.w)
        val cy = cos(yaw)
        val sy = sin(yaw)
        val hw = 0.66f
        val hh = 0.42f
        val ox = 0.16f
        begin()
        val phase = (t / BEAT_S) % 1f
        for ((ly, len) in STREAKS) {
            var x = 0f
            while (x <= len) {
                val d = (x / DASH + phase) % 1f
                if (d <= 0.6f) plot(ox - hw * cy - 0.06f - x, ly + bob, 0.2f, 0.08f + 0.4f * (1 - x / len))
                x += 0.01f
            }
        }
        var u = -hw
        while (u <= hw) {
            var v = -hh
            while (v <= hh) {
                val seamAt = hh - (hh + 0.06f) * (1 - abs(u) / hw)
                val border = hw - abs(u) < 0.035f || hh - abs(v) < 0.03f
                val flap = abs(v - seamAt) < 0.03f
                val level = if (border) 0.95f else if (flap) 0.9f else if (v < seamAt) 0.1f else 0.4f
                plot(ox + u * cy, v + bob, u * sy - (if (border || flap) 0.03f else 0f), level)
                v += 0.012f
            }
            u += 0.008f
        }
        wing(ox - 0.5f * cy, hh - 0.04f + bob, -1f, 0.55f, 0.45f + 0.5f * beat.lift, beat.sweep, -0.5f * sy + 0.02f)
        wing(ox + 0.5f * cy, hh - 0.04f + bob, 1f, 0.55f, 0.45f + 0.5f * beat.lift, beat.sweep, 0.5f * sy + 0.02f)
    }

    private companion object {
        const val BEAT_S = 0.9f
        const val DASH = 0.36f
        val STREAKS = listOf(-0.26f to 0.7f, -0.08f to 0.95f, 0.1f to 0.6f)
    }
}
