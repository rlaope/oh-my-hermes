// Display only. A context suffix or route can change what Hermes executes.
// Keep the original model and provider for requests, lookup and attribution.
const words = tail => tail.replace(/[- ]([a-z])/gi, (_, c) => " " + c.toUpperCase())
  .replace(/-(?=\d{4,})/, " ")

export function levelName(level) {
  if (level === "none") return "Off"
  if (level === "xhigh") return "Extra high"
  return level ? level.charAt(0).toUpperCase() + level.slice(1) : "Default"
}

export function modelLabel(raw) {
  const name = String(raw ?? "").trim()
  const clean = name.replace(/\s*\[\d+(?:\.\d+)?[km]\]$/i, "") || name
  const leaf = clean.split("/").at(-1).replace(/^@?[\w.-]+:(?=claude-|gpt-|gemini-|deepseek-)/i, "")
  const claude = /^(?:claude[- ])?(opus|sonnet|haiku|fable)[- ](\d+)(?:[.-](\d{1,2})(?!\d))?((?:[- :].*)?)$/i.exec(leaf)
  if (claude) {
    const [, family, major, minor, variant] = claude
    const title = family[0].toUpperCase() + family.slice(1).toLowerCase()
    return title + " " + major + (minor ? "." + minor : "") + words(variant)
  }
  const gpt = /^gpt[- ](\d+(?:\.\d+)?[a-z]?)((?:[- :].*)?)$/i.exec(leaf)
  if (gpt) return "GPT-" + gpt[1] + words(gpt[2].replace(/-900k$/i, ""))
  const gemini = /^gemini[- ](\d+(?:\.\d+)?)((?:[- :].*)?)$/i.exec(leaf)
  if (gemini) return "Gemini " + gemini[1] + words(gemini[2])
  if (/^deepseek[- ][a-z]/i.test(leaf)) return "DeepSeek" + words(leaf.slice(8))
  return clean
}

// When distinct IDs share a friendly name under one provider, the exact ID
// is the only reliable way to select a route or distinguish usage counters.
export function distinctModelLabels(rows) {
  const seen = new Set(), duplicates = new Set()
  const labels = rows.map(row => {
    const label = modelLabel(row.label || row.model)
    const key = JSON.stringify([row.provider, label])
    if (seen.has(key)) duplicates.add(key)
    seen.add(key)
    return { label, key }
  })
  return labels.map(({ label, key }, i) => duplicates.has(key) ? rows[i].model : label)
}
