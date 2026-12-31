import { btn, ic, icon } from "./art.js"
import { replyTime } from "./activityClock.js"

const pending = new WeakSet()
const reactions = { upvote: "👍", downvote: "👎" }
const selected = row => row.reactions?.find(item => item.author === "user")?.emoji
const exact = row => Number.isSafeInteger(row.row_id) && row.row_id > 0
const local = c => c.id && !c.readOnly && !c.gap
const last = (c, i) => i === c.messages.length - 1 && !c.running && !c.pending

export function replyTelemetry(row) {
  const t = row?.telemetry
  if (!t || !Number.isFinite(t.elapsedMs) || t.elapsedMs <= 0) return ""
  const sec = t.elapsedMs / 1000
  const parts = [sec < 10 ? sec.toFixed(1) + "s" : Math.round(sec) + "s"]
  if (Number.isFinite(t.ttftMs) && t.ttftMs > 0 && t.ttftMs <= t.elapsedMs) {
    const ttft = t.ttftMs / 1000
    parts.push("TTFT " + (ttft < 10 ? ttft.toFixed(1) + "s" : Math.round(ttft) + "s"))
  }
  if (Number.isFinite(t.outputTokens) && t.outputTokens > 0) {
    const genSec = t.ttftMs > 0 && t.elapsedMs > t.ttftMs ? (t.elapsedMs - t.ttftMs) / 1000 : sec
    if (genSec > 0.05) parts.push(Math.round(t.outputTokens / genSec) + " tok/s")
  }
  return '<span class="replyTelemetry" title="Observed turn timing">' + parts.join(" · ") + "</span>"
}

export function replyActions(c, i) {
  const row = c.messages[i]
  if (row.role !== "assistant" || row.streaming || !row.text) return ""
  const controls = [ic("copy:" + i, "copy", "Copy reply")]
  // Hermes branches the whole conversation. Never offer an older reply as
  // a branch point, or redirect a reaction to a different, newer reply.
  if (local(c) && last(c, i)) controls.push(ic("fork", "branch", "Fork this conversation"))
  if (local(c) && (exact(row) || last(c, i))) {
    for (const [key, emoji] of Object.entries(reactions)) {
      const active = selected(row) === emoji
      const label = key === "upvote" ? "thumbs up" : "thumbs down"
      controls.push(btn(key + ":" + i, icon(key), "icon",
        (active ? "Remove " : "React with ") + label, pending.has(row), active))
    }
  }
  return '<div class="copyrow">' + controls.join("") + replyTime(row) + replyTelemetry(row) + "</div>"
}

export async function reactToReply(c, i, key, call, refresh) {
  const row = c.messages[i]
  if (!local(c) || row?.role !== "assistant" || !row.text || row.streaming ||
      !Object.hasOwn(reactions, key) || pending.has(row)) return
  const id = c.id
  const target = exact(row) ? { row_id: row.row_id } : last(c, i) ? { latest_text: row.text } : null
  if (!target) return
  const emoji = selected(row) === reactions[key] ? null : reactions[key]
  pending.add(row)
  try {
    refresh()
    const result = await call(c, "message.react", { ...target, emoji })
    if (id !== c.id || c.messages[i] !== row) return
    if (!result || !exact(result) || (exact(row) && result.row_id !== row.row_id) ||
        !Array.isArray(result.reactions) || !result.reactions.every(r => typeof r?.emoji === "string")) {
      throw Error("Hermes did not confirm the reaction on this reply.")
    }
    row.row_id = result.row_id
    row.reactions = result.reactions
  } finally {
    pending.delete(row)
    refresh()
  }
}
