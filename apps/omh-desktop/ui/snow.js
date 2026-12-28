import { liveWorking } from "./inbox.js"

// .snowfall extends 20px to either side and 66px above the composer.
// Leave the canvas empty until the user types or sends a message.
const RIM = 66
const colors = ["#cd9be5", "#f19aca", "#f5afbb", "#ffe6f6"]
let active

function mount(canvas) {
  const ctx = canvas.getContext("2d")
  if (!ctx) return
  const motion = matchMedia("(prefers-reduced-motion: reduce)")
  const dots = []
  let frame = null
  let visible = typeof IntersectionObserver === "undefined"

  function stop() {
    if (frame !== null) cancelAnimationFrame(frame)
    frame = null
    dots.length = 0
    if (canvas.width) canvas.width = 0
  }

  function paint(now) {
    frame = null
    ctx.clearRect(0, RIM - 32, canvas.clientWidth, 32)
    for (let i = dots.length - 1; i >= 0; i--) {
      const dot = dots[i]
      const age = Math.max(0, (now - dot.start) / dot.life)
      if (age >= 1) {
        dots.splice(i, 1)
        continue
      }
      const x = dot.x + dot.drift * age
      const y = RIM - 2 - dot.lift * age * (2.6 - 1.6 * age)
      ctx.fillStyle = dot.color
      ctx.globalAlpha = 0.79 * (1 - age * age)
      ctx.beginPath()
      ctx.arc(x, y, dot.radius, 0, Math.PI * 2)
      ctx.fill()
    }
    if (dots.length) frame = requestAnimationFrame(paint)
    else stop()
  }

  function burst(field) {
    if (!visible || motion.matches || document.hidden || !document.hasFocus()) return
    const width = canvas.clientWidth
    const height = canvas.clientHeight
    if (!width || !height) return
    const scale = Math.min(2, window.devicePixelRatio || 1)
    const pixels = Math.round(width * scale)
    if (canvas.width !== pixels || canvas.height !== Math.round(height * scale)) {
      canvas.width = pixels
      canvas.height = Math.round(height * scale)
      ctx.setTransform(scale, 0, 0, scale, 0, 0)
    }

    const start = performance.now()
    const count = field ? 2 : 8
    // Estimate the caret's column without measuring or mirroring the draft.
    const col = field ? (field.selectionStart ?? field.value.length) % 72 : 0
    const origin = field ? 50 + (col / 72) * (width - 100) : width / 2
    const spread = field ? 10 : Math.min(160, width * 0.3)
    for (let i = 0; i < count; i++) {
      dots.push({
        start,
        life: (field ? 250 : 340) + Math.random() * 130,
        x: origin + ((i + Math.random()) / count - 0.5) * spread,
        drift: (Math.random() - 0.5) * (field ? 20 : 38),
        lift: 7 + Math.random() * (field ? 10 : 18),
        radius: 0.68 + Math.random() * 0.48,
        color: colors[Math.floor(Math.random() * colors.length)],
      })
    }
    if (dots.length > 16) dots.splice(0, dots.length - 16)
    if (frame === null) frame = requestAnimationFrame(paint)
  }

  const observer = visible
    ? null
    : new IntersectionObserver((entries) => {
        visible = !!entries.at(-1)?.isIntersecting
        if (!visible) stop()
      })
  observer?.observe(canvas)
  window.addEventListener("blur", stop)
  motion.addEventListener("change", stop)
  document.addEventListener("visibilitychange", stop)
  return {
    canvas,
    burst,
    dispose() {
      stop()
      observer?.disconnect()
      window.removeEventListener("blur", stop)
      motion.removeEventListener("change", stop)
      document.removeEventListener("visibilitychange", stop)
    },
  }
}

// Streamed replies replace the surrounding markup. Preserve only a live burst.
export function attachSnow(_running = false, _typing = false) {
  const slot = document.querySelector(".snowfall")
  if (slot && active) {
    if (slot !== active.canvas) slot.replaceWith(active.canvas)
    return
  }
  active?.dispose()
  active = slot ? mount(slot) : undefined
}

export function snowSpark(field) {
  active?.burst(field)
}

export function sendWave() {
  active?.burst(null)
}

// The viewport survives transcript refreshes. Keep its attention cue separate
// from the composer's brief typing bursts, including when particles are off.
function pausePresence() {
  document.querySelector("#app")?.classList.toggle("presencePaused", document.hidden)
}

export function syncPresence(s) {
  const host = document.querySelector("#app")
  if (!host?.classList) return
  const c = s.c
  const visible = s.connected && !s.offline && !s.page && !c.gap && !c.readOnly
  const waiting = visible && !!c.decisions?.length
  host.classList.toggle("needsInput", waiting)
  const working = visible && !waiting && s.snow !== false && (liveWorking(c) || !!c.activeAgents?.size)
  const composer = /** @type {HTMLElement | null} */ (document.querySelector(".composer.winter"))
  composer?.classList.toggle("workingDust", working)
  if (!working && !waiting) {
    host.classList.remove("presencePaused")
    document.removeEventListener("visibilitychange", pausePresence)
    return
  }
  document.addEventListener("visibilitychange", pausePresence)
  pausePresence()
  if (working) {
    // A repaint replaces the composer. Resume the current four-second cycle.
    composer?.style.setProperty("--dust-delay", -(performance.now() % 4000) + "ms")
  }
}
