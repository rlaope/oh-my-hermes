import { esc, icon, spin } from "./art.js"

const categories = new Map(Object.entries({
  writing: "pencil", quick: "bolt", capable: "spark", architect: "dag",
  "visual-engineering": "grid", artistry: "palette", ultrabrain: "spark",
  "review-wide": "view", "review-deep": "search", forensics: "search",
  "google-search": "globe", "x-search": "globe", swarm: "agents", synthesize: "stack",
  "simple-work": "todo", "deep-work": "stack", deep: "stack",
}))

export function categoryMark(category, withLabel = false) {
  if (!category) return ""
  const hint = "Planned category · " + category
  return '<span class="dagKind" title="' + esc(hint) + '">' + icon(categories.get(category) || "route") +
    (withLabel ? '<span aria-label="' + esc(hint) + '">' + esc(category) + '</span>' : "") + '</span>'
}

// A completed worker, an accepted attempt and a verified goal are distinct observations.
function signal(value) {
  switch (value) {
    case "verified": return ["green", "verified"]
    case "accepted": case "completed": case "done": return ["green", "done"]
    case "running": case "in_progress": case "active": return ["violet", null]
    case "failed": case "rejected": case "verify_failed": case "error": return ["dagError", "x"]
    case "blocked": case "paused": case "parked": case "cancelled": case "stopped": return ["amber", "pause"]
    case "unverified": case "inconclusive": case "escalated": return ["amber", "shield"]
    case "retry": return ["amber", "refresh"]
    default: return ["dim", "clock"]
  }
}

export function dagSignal(value, label = "") {
  const [tone, symbol] = signal(value)
  return '<span class="dagSignal ' + tone + '">' + (symbol ? icon(symbol) : spin) +
    '<span>' + (label ? '<span class="dagAccessible">' + esc(label) + ' </span>' : "") +
    esc(String(value).replaceAll("_", " ")) + '</span></span>'
}
