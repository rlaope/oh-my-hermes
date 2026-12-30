import { esc, icon } from "./art.js"

export const workflows = [
  ["/todos", "Show session Todo"],
  ["/dag", "View the graph or enter a task to run"],
  ["/agents", "Delegate a task"],
  ["/persistent start", "Continue toward a goal"],
  ["/persistent status", "Check progress"],
  ["/persistent pause", "Pause this goal"],
  ["/persistent resume", "Resume this goal"],
  ["/persistent stop", "Stop this goal"],
  ["/persistent background", "Request a background goal"],
  ["/btw", "Ask a side question"],
]

export function commandCatalog(data = {}) {
  const rows = new Map()
  function add(name, description, skill) {
    if (typeof name !== "string") return
    const key = name.replace(/^\//, "").toLowerCase()
    if (!/^[\p{L}\p{N}_][\p{L}\p{N}_.:-]*(?: [a-z]+)?$/u.test(key)) return
    rows.set(key, { name: key, description, skill })
  }
  for (const row of data.pairs || []) add(row[0], row[1], false)
  for (const row of data.commands || []) add(row.name, row.description, row.skill === true)
  for (const [name, desc] of workflows) add(name, desc, false)
  const list = [...rows.values()].sort((a,b) => Number(a.skill) - Number(b.skill) || a.name.localeCompare(b.name))
  const commands = new Set(list.filter(x => !x.skill).map(x => x.name.split(" ")[0]))
  // Workflow aliases can be restored even in offline history.
  commands.add("dag-ulw")
  commands.add("ulw-work")
  const skills = new Set(list.filter(x => x.skill).map(x => x.name))
  return { list, commands, skills }
}
export const builtins = commandCatalog()
export const catalogFor = s => s.c.catalog || s.catalog || builtins

// Keep complete whitespace-delimited tokens. A pasted path, code span, URL,
// shell variable or amount must never become an invocation by substring.
function tokens(text, catalog) {
  if (!text.includes("/") && !text.includes("$")) return []
  const result = []
  const pattern = /`+[^`]*`*|(?:^|\s)([/$])([\p{L}\p{N}_][\p{L}\p{N}_.:-]*)(?=\s|$)/gu
  for (const match of text.matchAll(pattern)) {
    if (!match[1]) continue
    const name = match[2].toLowerCase()
    const start = match.index + match[0].length - match[2].length - 1
    const first = !text.slice(0, start).trim()
    // A slash in ordinary prose is often an example or a filesystem path.
    // Only a leading slash command (or its adjacent skill stack) is actionable.
    const adjacent = result.length && !text.slice(result.at(-1).end, start).trim()
    if (match[1] === "/" && !first && !adjacent) continue
    if (match[1] === "$" && /^(?:[A-Z_][A-Z0-9_]*|\d+)$/.test(match[2])) continue
    const skill = catalog.skills.has(name)
    if (!skill && !(first && match[1] === "/" && catalog.commands.has(name))) continue
    result.push({ name, skill, start, end: start + match[2].length + 1, first })
  }
  return result
}

export function highlight(text, catalog = builtins, format = esc) {
  const spans = tokens(text, catalog)
  if (!spans.length) return ""
  let i = 0, html = ""
  for (const token of spans) {
    html += format(text.slice(i, token.start)) + '<span class="' +
      (token.skill ? "skillToken" : "commandToken") + '">' + esc(text.slice(token.start, token.end)) + "</span>"
    i = token.end
  }
  return html + format(text.slice(i))
}

// Hermes expands skills via slash.exec. Keep the spelling the person typed
// for display. Never reinterpret a workflow's arguments as another command.
export function invocation(text, catalog = builtins) {
  const found = tokens(text, catalog)
  if (!found.length || !found[0].skill || (text.startsWith("/") && !found[0].first))
    return { text, skill: false }
  const names = [...new Set(found.map(t => t.name))]
  if (names.length > 5) throw Error("Hermes supports up to five skills in one message.")
  let args = "", offset = 0
  for (const token of found) {
    args += text.slice(offset, token.start)
    offset = token.end + Number(text[token.end] === " ")
  }
  args = (args + text.slice(offset)).trim()
  return { text: names.map(name => "/" + name).join(" ") + (args ? " " + args : ""), skill: true }
}

export function suggestions(text, caret, catalog) {
  const before = text.slice(0, caret)
  const match = before.match(/(?:^|\s)([/$])([\p{L}\p{N}_.:-]*)$/u)
  if (!match || (before.match(/`/g)?.length || 0) % 2) return null
  const prefix = match[1], query = match[2].toLowerCase()
  const start = caret - query.length - 1
  const end = caret + text.slice(caret).match(/^\S*/)[0].length
  if (text.slice(caret, end).includes("/")) return null
  if (prefix === "/" && text.slice(0, start).trim()) {
    const last = tokens(text.slice(0, start), catalog).at(-1)
    if (!last?.skill || text.slice(last.end, start).trim()) return null
  }
  const onlySkills = prefix === "$" || !!text.slice(0, start).trim()
  const matches = catalog.list.filter(r => (!onlySkills || r.skill) && r.name.includes(query))
  const items = [...matches.filter(r => r.name.startsWith(query)), ...matches.filter(r => !r.name.startsWith(query))]
  return items.length ? { start, end, prefix, items, index: 0, text } : null
}

export function insertSuggestion(pick, index) {
  const word = pick.prefix + pick.items[index].name
  const after = pick.text.slice(pick.end)
  const value = pick.text.slice(0, pick.start) + word + (after ? "" : " ") + after
  return { value, caret: pick.start + word.length + 1 }
}

export function suggestionMenu(pick) {
  if (!pick) return ""
  return '<div class="pop scroll invocationMenu" id="invocations" role="listbox" aria-label="Commands and skills">' +
    pick.items.map(({ name, description, skill }, i) =>
      '<button type="button" tabindex="-1" role="option" id="invocation-' + i + '" aria-selected="' +
      (i === pick.index) + '" data-action="complete:' + i + '" class="wide">' +
      icon(skill ? "spark" : "term") + '<span class="clip ' + (skill ? "skillToken" : "commandToken") +
      '">' + esc(pick.prefix + name) + '</span><small class="clip">' + esc(description) + "</small></button>"
    ).join("") + "</div>"
}
