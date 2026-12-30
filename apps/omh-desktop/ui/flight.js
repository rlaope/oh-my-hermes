import { pigments } from "./appearance.js"

// One canvas per visible brand. The two sides use mirrored feather geometry and
// independent characters, so the silhouette stays legible even at small sizes.
const TAU = Math.PI * 2
const ease = value => 1 - (1 - Math.min(1, Math.max(0, value))) ** 3

function feathers() {
  let seed = 128
  const next = () => (seed = (seed * 16807) % 2147483647) / 2147483647
  const points = []
  for (const side of [-1, 1]) {
    for (let layer = 0; layer < 4; layer++) {
      const count = 44 - layer * 8
      for (let i = 0; i < count; i++) {
        const u = (i + 0.5) / count
        const taper = Math.sin(Math.PI * u) ** 0.7
        for (let j = 0; j < 4; j++) {
          const scatter = j === 3
          const spread = scatter ? (next() - 0.5) * 92 : (j - 0.75) * (3 + taper * 6)
          const distance = 27 + 6 * layer + u * (228 - 44 * layer) + (next() - 0.5) * 4
          const y = -10 + layer * 9 + u * (32 * layer - 49)
            - (8 - 2 * layer) * Math.sin(2 * Math.PI * u) + spread + (next() - 0.5) * 4
          points.push({
            side, u, distance, y,
            phase: next() * TAU, drift: next(), layer,
            alpha: (0.32 + next() * 0.68) * (scatter ? 0.44 : 0.98 - j * 0.13),
            char: (scatter ? "·.˙+" : "·.:-+*/")[Math.floor(next() * (scatter ? 4 : 7))],
          })
        }
      }
    }
    for (let j = 0; j < 84; j++) {
      points.push({
        side, u: next(), distance: 35 + next() * 302, y: (next() - 0.5) * 145,
        phase: next() * TAU, drift: next(), layer: 4, alpha: 0.2 + next() * 0.43,
        char: j % 11 === 0 ? "+" : "·",
      })
    }
  }
  return points
}

const particles = feathers()

export function wingPose(elapsed, reduced = false) {
  const t = reduced ? 3 : Math.max(0, elapsed)
  return {
    open: ease((t - 0.04) / 1.45),
    disperse: ease((t - 0.88) / 1.18),
    breath: reduced ? 0 : Math.sin(t * TAU / 4),
    beat: reduced ? 0 : Math.sin(t * TAU / 8),
  }
}

// Preserve the original sparse home field when the opening gesture has finished.
function stars() {
  let seed = 62
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647
  return Array.from({ length: 1040 }, (_, i) => [
    rnd() * 2 - 1, rnd(), rnd() * TAU, rnd(), rnd(), i % 4,
  ])
}

const sky = stars()

function drawIdle(g, t, opacity) {
  g.font = "10px monospace"
  g.textAlign = "start"
  g.textBaseline = "alphabetic"
  for (const [u, v, p, a, b, k] of sky) {
    let x, y, o, size
    if (k < 3) {
      x = u * 394
      const z = Math.abs(u)
      y = (Math.sin(z * 8 + 0.55 * Math.sin(t) + v * 1.5) * 19 +
        Math.sin(z * 12 - 0.76 * Math.sin(t)) * 15 - 9) * (0.35 + z) +
        (a - 0.5) * (18 + z * 64) + Math.sin(p + t) * 4
      o = (1 - z * z) * Math.min(1, z * 7) * (0.08 + 0.52 * b) * (0.56 + 0.4 * Math.cos(t + p))
      size = 0.72 + 1.1 * v
    } else {
      x = u * 350 + Math.sin(p + t) * 5
      y = (v - 0.5) * 182 + 5 * Math.sin(p + t)
      o = (1 - u * u) * Math.sin(Math.PI * v) * (0.1 + 0.65 * a) * (0.62 + 0.33 * Math.sin(p + t))
      size = 0.9 + b * 1.32
    }
    g.globalAlpha = opacity * o
    g.fillStyle = pigments[b > 0.84 ? 3 : x > 0 ? 1 : 0]
    if (k === 3 && a > 0.73) g.fillText("·+*:⠄⠂"[Math.floor(6 * b)], x, y)
    else g.fillRect(x, y, size, size)
  }
  g.globalAlpha = 1
}

function draw(ctx, elapsed, reduced) {
  const { open, disperse, breath, beat } = wingPose(elapsed, reduced)
  const phase = reduced ? 0 : elapsed * TAU / 8
  ctx.setTransform(2, 0, 0, 2, 820, 210)
  ctx.clearRect(-410, -105, 820, 210)
  if (disperse > 0) drawIdle(ctx, phase, disperse)
  if (disperse === 1) return
  ctx.font = "11px Menlo, monospace"
  ctx.textAlign = "center"
  ctx.textBaseline = "middle"
  for (const p of particles) {
    const reach = ease(open * 1.26 - p.u * 0.36 - p.layer * 0.02)
    if (!reach) continue
    const ripple = Math.sin(phase * 2 + p.phase)
    const floating = disperse * p.drift ** 2
    const lateral = (p.distance - 19) * reach + (10 + 47 * floating) * p.u * disperse
    const x = 19 + lateral + 4 * ripple + beat * p.u * 5
    const y = p.y * reach + (1 - reach) * (25 - 42 * p.u)
      - p.u * 8 * breath + ripple * (1.6 + 32 * floating) + beat * 2.5
    const glint = 0.77 + 0.23 * Math.cos(phase * 3 - 4 * p.u + p.phase)
    const lift = 0.55 * Math.max(0, 1 - Math.abs(open - p.u) * 7) * (1 - disperse)
    ctx.globalAlpha = (1 - disperse) * Math.min(1, reach * glint * p.alpha * (0.72 + lift))
    ctx.fillStyle = pigments[p.drift > 0.85 ? 3 : p.side === 1 ? 1 : 0]
    if (p.char === "·") ctx.fillRect(p.side * x, y, 1.65, 1.65)
    else ctx.fillText(p.char, p.side * x, y)
  }
  ctx.globalAlpha = 1
}

let running, opened = false

export function animateBrand() {
  const canvas = document.querySelector(".art canvas")
  if (!canvas || !(canvas instanceof HTMLCanvasElement)) {
    running?.stop()
    running = undefined
    return
  }
  const logo = document.querySelector(".logo")
  if (!(logo instanceof HTMLElement)) return
  if (running?.canvas === canvas) {
    // A focus, model or profile refresh rebuilds the DOM. Keep the current clock.
    logo.style.setProperty("--elapsed", (running.start - performance.now()) + "ms")
    return
  }
  running?.stop()
  const ctx = canvas.getContext("2d")
  const motion = matchMedia("(prefers-reduced-motion: reduce)")
  const start = performance.now() - (opened || motion.matches ? 3000 : 0)
  opened = true
  logo.style.setProperty("--elapsed", (start - performance.now()) + "ms")
  let frame, last = -100, blurred = false
  function tick(now) {
    if (document.hidden || blurred) return
    const elapsed = (now - start) / 1000
    if (now - last >= (elapsed < 2.1 ? 15 : 32)) {
      last = now
      draw(ctx, elapsed, motion.matches)
    }
    if (!motion.matches) frame = requestAnimationFrame(tick)
  }
  function sync() {
    cancelAnimationFrame(frame)
    last = -100
    tick(performance.now())
  }
  const onBlur = () => { blurred = true; cancelAnimationFrame(frame) }
  const onFocus = () => { blurred = false; sync() }
  running = { canvas, start, stop() {
    cancelAnimationFrame(frame)
    motion.removeEventListener("change", sync)
    document.removeEventListener("visibilitychange", sync)
    window.removeEventListener?.("blur", onBlur)
    window.removeEventListener?.("focus", onFocus)
  } }
  motion.addEventListener("change", sync)
  document.addEventListener("visibilitychange", sync)
  window.addEventListener?.("blur", onBlur)
  window.addEventListener?.("focus", onFocus)
  sync()
}
