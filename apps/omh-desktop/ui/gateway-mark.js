// The profile key stays stable when its label, gateway or model changes.
const colors = ["pink", "violet", "green", "cyan", "amber", "red"]
const petals = [
  "M0-3Q-5-7 0-13Q5-7 0-3Z",
  "M-1-3C-6-9 1-14 5-11C3-10 1-6 1-3Z",
  "M0-3L-3-8 0-13 3-8Z",
  "M-1-3L-2-11Q0-14 2-11L1-3Z",
  "M0-4Q-6-9-2-12Q3-14 2-8Z",
]
export function botMark(name) {
  let seed = 2166136261
  for (const ch of name) seed = Math.imul(seed ^ ch.codePointAt(0), 16777619)
  const color = colors[(seed >>> 8) % colors.length]
  const path = petals[(seed >>> 16) % petals.length]
  const n = 5 + (seed & 3)
  const rays = Array.from({length:n}, (_, i) =>
    `<path transform="rotate(${360 * i / n})" d="${path}"/>`).join("")
  return `<svg aria-hidden="true" class="gw-avatar gw-mark-${color}" viewBox="-16 -16 32 32" fill="currentColor">
    <circle r="16" opacity=".09"/>${rays}<circle r="1.8"/></svg>`
}
