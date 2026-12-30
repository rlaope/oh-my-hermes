// Soft saturation keeps the eyes inside the center of the particle field.
// The two eyes travel together. A CSS transform on each eyelid still owns blink.
export function gazeOffset(dx, dy, small = false) {
  const distance = Math.hypot(dx, dy)
  const strength = (small ? 1.55 : 6.4) / Math.hypot(distance, 210)
  return [dx * strength, dy * strength * 0.63]
}

export function followPointer() {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)")
  let x = 0, y = 0, tx = 0, ty = 0, last = 0
  let frame = null, rest, pointer, pair

  function schedule() {
    if (frame === null) frame = requestAnimationFrame(tick)
  }

  function tick(now) {
    frame = null
    if (!pair?.isConnected) pair = document.querySelector(".art .eyes,.activity .eyes")
    if (!pair) return reset()
    // High-rate mice can deliver many samples per refresh. Measure only
    // the newest one, before writing styles local to the two eyelids.
    if (pointer) {
      const rect = pair.getBoundingClientRect()
      const [a, b] = gazeOffset(
        pointer.clientX - rect.left - rect.width / 2,
        pointer.clientY - rect.top - rect.height / 2,
        pair.classList.contains("smallEyes"),
      )
      pointer = undefined
      tx = a
      ty = b
      clearTimeout(rest)
      rest = setTimeout(() => {
        tx = a * 0.35
        ty = b * 0.35
        schedule()
      }, 1050)
    }
    const dt = last ? Math.min(64, now - last) : 16
    last = now
    const easing = 1 - Math.exp(-dt / 155)
    x += (tx - x) * easing
    y += (ty - y) * easing
    if (Math.hypot(tx - x, ty - y) < 0.025) {
      x = tx
      y = ty
      last = 0
    } else schedule()
    pair.style.setProperty("--look-x", x.toFixed(2) + "px")
    pair.style.setProperty("--look-y", y.toFixed(2) + "px")
    if (frame === null) pair = undefined
  }

  function reset() {
    clearTimeout(rest)
    if (frame !== null) cancelAnimationFrame(frame)
    frame = null
    pointer = pair = undefined
    x = y = tx = ty = last = 0
  }

  function settle() {
    clearTimeout(rest)
    pointer = undefined
    if (document.hidden || reduced.matches) {
      const eyes = document.querySelector(".art .eyes,.activity .eyes")
      eyes?.style.removeProperty("--look-x")
      eyes?.style.removeProperty("--look-y")
      return reset()
    }
    tx = ty = 0
    if (x || y) schedule()
  }

  document.addEventListener(
    "pointermove",
    (e) => {
      if (reduced.matches || document.hidden || e.pointerType === "touch") return
      pointer = e
      schedule()
    },
    { passive: true },
  )
  document.documentElement.addEventListener("pointerleave", settle)
  window.addEventListener("blur", settle)
  document.addEventListener("visibilitychange", settle)
  reduced.addEventListener("change", settle)
}
