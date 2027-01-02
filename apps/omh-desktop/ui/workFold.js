import { esc, eyes, icon } from "./art.js"
import { drawTools, toolFlow, toolRow } from "./activity.js"
import { todoTime } from "./activityClock.js"

const plural = (count, one, many = one + "s") => count + " " + (count === 1 ? one : many)

function counts(tools) {
  const files = new Set()
  const n = { read: 0, command: 0, edit: 0, search: 0, other: 0 }
  for (const { family, fileKey } of tools) {
    if (family === "read" && fileKey) files.add(fileKey)
    else if (family === "read") n.read++
    else if (family === "command" || family === "git") n.command++
    else if (family === "edit" || family === "write") n.edit++
    else if (family === "search" || family === "web") n.search++
    else n.other++
  }
  const read = files.size + n.read
  return [read && plural(read, "file") + " read", n.edit && plural(n.edit, "edit"), n.command && plural(n.command, "command"),
    n.search && plural(n.search, "search", "searches"), n.other && plural(n.other, "other step")].filter(Boolean)
}

// Only times Hermes gave. A turn without them says nothing about how long it took.
function elapsed(c, start, end) {
  const from = c.messages[start - 1]?.timestamp
  const to = c.messages[end]?.role === "assistant" && c.messages[end].timestamp
  return from && to && to > from ? todoTime(from, to) : ""
}

// The eyes stay in place for the whole stretch, so they can close on the mark that replaces them.
const mark = (mood, sign) => '<span class="workMark" data-mood="' + mood + '" aria-hidden="true">' + eyes(true) + icon(sign) + "</span>"

// What follows a stretch of steps in the same turn.
function following(all, end) {
  let next = end
  while (next < all.length && !all[next - 1].turnEnd && (all[next].role !== "user" || all[next].display_kind === "failed_turn")) next++
  return all.slice(end, next)
}

// A tick claims the work held, so it needs an answer after the steps and a known result for each of them.
function ending(after, last, tools) {
  if (["failed", "blocked", "missing"].includes(tools.at(-1).phase) ||
      [last, ...after].some(row => row.turnFailed || row.display_kind === "failed_turn")) return "stopped"
  return after.some(row => row.role === "assistant" && !row.streaming && (row.text?.trim() || row.images?.length || row.videos?.length)) &&
    !tools.some(tool => ["live", "recorded", "missing"].includes(tool.phase)) ? "done" : "unsure"
}

/** Puts the steps and short notes of a stretch of work under one line. Answers, questions, pictures and a step the
 *  work stopped on stay outside. `rows[0]` is the message at `first`, and keeps its place. */
export function foldWork(c, rows, notes, first) {
  const all = c.messages
  let live = false
  for (let start = first; start < all.length; start++) {
    if (all[start].role !== "tool" && !notes.has(start)) continue
    let end = start
    while (end < all.length && (all[end].role === "tool" || notes.has(end)) && !(end > start && all[end - 1].turnEnd)) end++
    const tools = []
    for (let i = start; i < end; i++) if (all[i].role === "tool") tools.push(toolRow(all[i], i, c.info?.cwd))
    const after = following(all, end)
    const running = !!c.running && !c.gap && start >= (c.turnStart ?? 0) &&
      // While the answer or a note is being written the work still goes on, until a later step carries the line.
      (end + after.length === all.length && !after.some(row => row.role === "tool") || tools.some(tool => tool.phase === "live"))
    const last = tools.at(-1)
    const outside = tools.filter(tool => tool.media ||
      tool === last && !running && ["failed", "blocked", "missing"].includes(tool.phase))
    const kept = new Set(outside.map(tool => tool.index))
    const inside = tools.filter(tool => !kept.has(tool.index))
    if (inside.length < 2) { start = end - 1; continue }
    // A long turn is drawn from its middle. The line still speaks for the whole stretch, and keeps its key as it grows.
    let begin = start
    while (begin > 0 && begin <= first && (all[begin - 1].role === "tool" || notes.has(begin - 1)) &&
      !all[begin - 1].turnEnd) begin--
    let key = begin
    while (all[key].role !== "tool") key++
    for (let i = start - 1; i >= begin; i--) if (all[i].role === "tool") {
      const tool = toolRow(all[i], i, c.info?.cwd)
      if (!tool.media) inside.unshift(tool)
      tools.unshift(tool)
    }
    let inner = ""
    for (let i = start; i < end;) {
      if (all[i].role !== "tool") { inner += rows[i++ - first]; continue }
      let stop = i
      if (kept.has(i)) { i++; continue }
      while (stop < end && all[stop].role === "tool" && !kept.has(stop)) stop++
      inner += toolFlow(all, i, stop, c.info?.cwd)
      i = stop
    }
    // Pictures from the whole stretch share one gallery per kind, whatever ran between them.
    const kinds = [...new Set(outside.map(tool => tool.media?.kind))].sort((a, b) => !a - !b)
    const beneath = outside.length ? drawTools(kinds.flatMap(kind => outside.filter(tool => tool.media?.kind === kind))) : ""
    const troubles = [["failed", "failed"], ["blocked", "blocked"], ["missing", "no result"]].flatMap(([phase, label]) => {
      const count = inside.filter(tool => tool.phase === phase).length
      return count ? [count + " " + label] : []
    }).join(" · ")
    const recorded = inside.every(tool => tool.phase === "recorded")
    const time = running ? c.turnStartedAt > 0 ? todoTime(c.turnStartedAt / 1000, 0, true) : "" : elapsed(c, begin, end)
    const label = running ? "Working" : recorded ? "Work" : time ? "Worked for" : "Worked"
    const mood = running ? c.decisions?.length ? "wait" : inside.some(tool => tool.phase === "live") ? "work" : "think" :
      c.running && !c.gap && start >= (c.turnStart ?? 0) ? "unsure" : ending(after, all[end - 1], tools)
    rows[start - first] = '<details class="workFold' + (running ? " live" : "") + '" data-row="work-' + key + '"><summary>' +
      mark(mood, { done: "tick", stopped: "x" }[mood] || "stack") + '<span class="verb' + (["work", "think"].includes(mood) ? " sweep" : "") + '">' + label + "</span>" + time +
      // While it runs the eyes and the time are enough. What happened is worth a word once it is over.
      (running ? "" : '<span class="workFacts clip">' + esc(counts(inside).join(" · ")) + "</span>" +
        (troubles ? '<span class="workFailed">' + troubles + "</span>" : "")) + icon("right", "disclose") +
      '</summary><div class="workSteps">' + inner + "</div></details>" + beneath
    for (let i = start + 1; i < end; i++) rows[i - first] = ""
    live ||= running
    start = end - 1
  }
  return live
}
