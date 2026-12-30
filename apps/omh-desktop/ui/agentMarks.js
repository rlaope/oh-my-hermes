import { esc, wing } from "./art.js"

// The wordmark's single wing, a diadem and a laurel sprig at transcript scale.
const crown = '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M1 4.2 5 7 8 2l3 5 4-2.8-1.8 6.6H2.8ZM3 12h10v1.7H3z"/></svg>'
const laurel = '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M9.8 6.2Q9.5 1.7 15 1q-.7 5.2-5.2 5.2ZM7 9Q3.6 5.8 7 1.8 10.3 5.7 7 9Zm0 0q3.5-3.3 7.2 0Q10.6 12.3 7 9Zm-3 3Q.6 9 .9 5.4 5.6 7.2 4 12Zm0 0q3.9-1.5 6.6 3Q6.3 15.6 4 12Z"/><path d="M2 14 11 5" stroke="currentColor" stroke-width="1.25"/></svg>'
const motifs = [wing, crown, laurel]
const tones = ["pink", "violet", "green", "cyan", "amber"]
const endings = new Map([
  ["completed", "Completed"], ["failed", "Failed"], ["error", "Failed"], ["timeout", "Timed out"],
  ["interrupted", "Interrupted"], ["cancelled", "Cancelled"], ["canceled", "Cancelled"],
])

// Keep these observations separate from chat history and its gateway row IDs.
// Background children can finish after the parent turn, even during another one.
export function observeAgent(c, event, p) {
  const key = p.subagent_id || p.child_session_id
  if (!key) return false
  const marks = c.agentMarks
  const mark = marks.find(m => (p.subagent_id && m.id === p.subagent_id) ||
    (p.child_session_id && m.session === p.child_session_id))
  if (!mark) {
    if (event !== "subagent.start") return false
    const ordinal = (marks.at(-1)?.ordinal ?? -1) + 1
    const goal = typeof p.goal === "string" ? p.goal.trim().split(/\r?\n/, 1)[0].slice(0, 160) : ""
    marks.push({ key, id: p.subagent_id, session: p.child_session_id, ordinal, anchor: c.messages.length,
      title: goal || "Subagent " + (ordinal + 1), phase: "Started", tools: 0 })
    c.activeAgents.add(key)
    return true
  }
  if (!c.activeAgents.has(mark.key)) return false
  if (p.subagent_id) mark.id = p.subagent_id
  if (p.child_session_id) mark.session = p.child_session_id
  if (event === "subagent.complete") {
    c.activeAgents.delete(mark.key)
    mark.phase = endings.get(p.status) || "Ended"
    // Bound retained decorations without evicting an in-flight sibling.
    if (marks.length - c.activeAgents.size > 48)
      marks.splice(marks.findIndex(m => !c.activeAgents.has(m.key)), 1)
    return true
  }
  if (event !== "subagent.progress") return false
  const tools = Number.isSafeInteger(p.tool_count) ? Math.max(mark.tools, p.tool_count) : mark.tools
  if (mark.phase === "Running" && mark.tools === tools) return false
  mark.phase = "Running"
  mark.tools = tools
  return true
}

function line(mark) {
  const { ordinal, phase, tools } = mark
  const progress = phase === "Running" && tools ? " · " + tools + (tools === 1 ? " tool" : " tools") : ""
  const warning = ["Failed", "Timed out", "Interrupted", "Cancelled"].includes(phase)
  return '<div class="agentMark ' + tones[ordinal % tones.length] + '">' + motifs[ordinal % motifs.length] +
    '<bdi class="clip">' + esc(mark.title) + '</bdi><span' + (warning ? ' class="amber"' : "") + '>' +
    phase + progress + '</span></div>'
}

export function placeAgentMarks(c, rows, start) {
  if (c.gap || !c.agentMarks?.length) return
  const groups = new Map()
  for (const mark of c.agentMarks) {
    if (start && mark.anchor <= start) continue
    if (!groups.has(mark.anchor)) groups.set(mark.anchor, [])
    groups.get(mark.anchor).push(mark)
  }
  for (const [anchor, marks] of groups) {
    const rest = marks.length - 3
    const more = rest > 0 ? '<details data-row="agents-' + anchor + '"><summary>' + rest +
      ' more ' + (rest === 1 ? 'subagent' : 'subagents') + '</summary>' +
      marks.slice(3).map(line).join("") + '</details>' : ""
    const html = '<section class="agentMarks" aria-label="Subagents">' +
      marks.slice(0, 3).map(line).join("") + more + '</section>'
    const index = Math.min(anchor - start, rows.length) - 1
    if (index < 0) rows[0] = html + (rows[0] || "")
    else rows[index] += html
  }
}
