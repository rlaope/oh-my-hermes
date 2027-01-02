import { esc, icon } from "./art.js"
import { toolFlow, toolRow } from "./activity.js"
import { todoTime } from "./activityClock.js"

const clean = text => String(text || "").replace(/\s+/g, " ").trim()
const plural = (count, one, many = one + "s") => count + " " + (count === 1 ? one : many)

function counts(tools) {
  const files = new Set()
  const n = { image: 0, read: 0, command: 0, edit: 0, search: 0, other: 0 }
  for (const { family, fileKey, media } of tools) {
    if (media) n.image += media.images.length
    else if (family === "read" && fileKey) files.add(fileKey)
    else if (family === "read") n.read++
    else if (family === "command" || family === "git") n.command++
    else if (family === "edit" || family === "write") n.edit++
    else if (family === "search" || family === "web") n.search++
    else n.other++
  }
  const read = files.size + n.read
  return [read && plural(read, "file") + " read", n.edit && plural(n.edit, "edit"), n.command && plural(n.command, "command"),
    n.search && plural(n.search, "search", "searches"),
    n.image && plural(n.image, "image") + " viewed", n.other && plural(n.other, "other step")].filter(Boolean)
}

// Only times Hermes gave. A turn without them says nothing about how long it took.
function elapsed(c, start, end) {
  const from = c.messages[start - 1]?.timestamp
  const to = c.messages[end]?.timestamp
  return from && to && to > from ? todoTime(from, to) : ""
}

/** Puts the steps and short notes of a stretch of work under one line. Answers, questions, pictures it made and a
 *  step the work stopped on stay outside. A picture it only looked at is a step like any other. `rows` keeps its length, so callers can still address a message by its index. */
export function foldWork(c, rows, notes, first) {
  const all = c.messages
  let live = false
  for (let start = first; start < all.length; start++) {
    if (all[start].role !== "tool" && !notes.has(start)) continue
    let end = start
    while (end < all.length && (all[end].role === "tool" || notes.has(end))) end++
    const tools = []
    for (let i = start; i < end; i++) if (all[i].role === "tool") tools.push(toolRow(all[i], i, c.info?.cwd))
    const running = !!c.running && !c.gap && start >= (c.turnStart ?? 0) && end === all.length
    const last = tools.at(-1)
    const outside = tools.filter(tool => tool.media?.kind === "Generated" ||
      tool === last && !running && ["failed", "blocked"].includes(tool.phase))
    const kept = new Set(outside.map(tool => tool.index))
    const inside = tools.filter(tool => !kept.has(tool.index))
    if (inside.length < 2) { start = end; continue }
    let inner = "", after = ""
    for (let i = start; i < end;) {
      if (all[i].role !== "tool") { inner += rows[i++]; continue }
      let stop = i
      const out = kept.has(i)
      while (stop < end && all[stop].role === "tool" && kept.has(stop) === out) stop++
      const html = toolFlow(all, i, stop, c.info?.cwd)
      if (out) after += html
      else inner += html
      i = stop
    }
    const failed = inside.filter(tool => tool.phase === "failed").length
    const recorded = inside.every(tool => tool.phase === "recorded")
    const now = running && (inside.findLast(tool => tool.phase === "live")?.title || clean(c.activity) || "Thinking")
    const time = running ? c.turnStartedAt > 0 ? todoTime(c.turnStartedAt / 1000, 0, true) : "" : elapsed(c, start, end)
    const label = running ? "Working" : recorded ? "Work" : time ? "Worked for" : "Worked"
    rows[start] = '<details class="workFold' + (running ? " live" : "") + '" data-row="work-' + start + '"><summary>' +
      icon("stack") + '<span class="verb' + (running ? " shimmer" : "") + '">' + label + "</span>" + time +
      '<span class="workFacts clip">' + esc(running ? now : counts(inside).join(" · ")) + "</span>" +
      (failed ? '<span class="workFailed">' + failed + " failed</span>" : "") + icon("right", "disclose") +
      '</summary><div class="workSteps">' + inner + "</div></details>" + after
    for (let i = start + 1; i < end; i++) rows[i] = ""
    live ||= running
    start = end
  }
  return live
}
