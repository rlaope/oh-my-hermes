// Soft saturation keeps the eyes inside the center of the particle field.
// The two eyes travel together. A CSS transform on each eyelid still owns blink.
export function gazeOffset(dx, dy, small = false) {
  const distance = Math.hypot(dx, dy)
  const strength = (small ? 1.55 : 6.4) / Math.hypot(distance, 210)
  return [dx * strength, dy * strength * 0.63]
}

export function followPointer() {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)")
  let x = 0,
    y = 0,
    tx = 0,
    ty = 0,
    last = 0,
    frame,
    rest
  function tick(now) {
    const dt = last ? Math.min(64, now - last) : 16
    last = now
    const easing = 1 - Math.exp(-dt / 155)
    x += (tx - x) * easing
    y += (ty - y) * easing
    if (Math.hypot(tx - x, ty - y) < 0.025) {
      x = tx
      y = ty
      frame = 0
      last = 0
    } else frame = requestAnimationFrame(tick)
    const root = document.documentElement.style
    root.setProperty("--look-x", x.toFixed(2) + "px")
    root.setProperty("--look-y", y.toFixed(2) + "px")
  }
  function target(a, b) {
    tx = a
    ty = b
    if (!frame) frame = requestAnimationFrame(tick)
  }
  function settle() {
    clearTimeout(rest)
    target(0, 0)
  }
  document.addEventListener(
    "pointermove",
    (e) => {
      if (reduced.matches || e.pointerType === "touch") return
      const pair = document.querySelector(".art .eyes,.activity .eyes")
      if (!pair) return
      const rect = pair.getBoundingClientRect()
      const [a, b] = gazeOffset(
        e.clientX - rect.left - rect.width / 2,
        e.clientY - rect.top - rect.height / 2,
        pair.classList.contains("smallEyes"),
      )
      target(a, b)
      clearTimeout(rest)
      rest = setTimeout(() => target(a * 0.35, b * 0.35), 1050)
    },
    { passive: true },
  )
  document.documentElement.addEventListener("pointerleave", settle)
  window.addEventListener("blur", settle)
  document.addEventListener("visibilitychange", settle)
  reduced.addEventListener("change", settle)
}
