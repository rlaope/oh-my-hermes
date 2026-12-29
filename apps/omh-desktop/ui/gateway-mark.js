// Derive a persistent seal from the profile key. Aliases, models and process
// IDs can change independently. Shape carries identity even without color.
const colors = ["pink", "violet", "green", "cyan", "amber", "red"]
const seals = [
  "M2 17 7 8Q8 6 11 6H22L20 9H11L10 11H18L16 14H9L8 16H14L12 19H2Z",
  "M3 6 8 10 12 3 16 10 21 6 19 16H5ZM5 18H19V20H5Z",
  "M12 2 15 9 22 12 15 15 12 22 9 15 2 12 9 9Z",
  "M14 3A9 9 0 1 0 21 14 7 7 0 0 1 14 3ZM18 3 19 6 22 7 19 8 18 11 17 8 14 7 17 6Z",
  "M12 2Q4 8 12 16 20 8 12 2ZM3 8Q2 18 11 19 10 12 3 8ZM21 8Q22 18 13 19 14 12 21 8Z",
  "M4 4H8C4 15 10 16 11 16V5H13V16C14 16 20 15 16 4H20C23 17 15 18 14 18L17 21H7L10 18C9 18 1 17 4 4Z",
  "M12 2 15 6 12 10 9 6ZM12 14 15 18 12 22 9 18ZM2 12 6 9 10 12 6 15ZM14 12 18 9 22 12 18 15Z",
  "M4 4H10V10H4ZM14 4H20V10H14ZM4 14H10V20H4ZM14 14H20V20H14Z",
  "M12 2 14 7 19 5 17 10 22 12 17 14 19 19 14 17 12 22 10 17 5 19 7 14 2 12 7 10 5 5 10 7ZM12 9A3 3 0 1 0 12 15 3 3 0 1 0 12 9Z",
  "M12 2 22 12 12 22 2 12ZM12 7 7 12 12 17 17 12Z",
]

export function botMark(name = "") {
  let seed = 2166136261
  for (const ch of name) seed = Math.imul(seed ^ ch.codePointAt(0), 16777619)
  const color = colors[(seed >>> 8) % colors.length]
  const path = seals[(seed >>> 16) % seals.length]
  return `<svg aria-hidden="true" class="gw-avatar gw-mark-${color}" viewBox="-3 -3 30 30" fill="currentColor">
    <circle cx="12" cy="12" r="15" opacity=".09"/><path fill-rule="evenodd" d="${path}"/></svg>`
}
