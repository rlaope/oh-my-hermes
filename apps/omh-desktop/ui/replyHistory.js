import { hasSecret } from "./share.js"
import { allChats } from "./tabs.js"

// Never key a reply by text, order, or transient gateway handle. No prompt,
// answer, tool output or raw event is written alongside the measurements.
const key = s => "omh.desktop.replies.v1." + s.profileKey
const preference = s => "omh.desktop.reasoning.v1." + s.profileKey
const exact = id => Number.isSafeInteger(id) && id > 0

function read(s, storage) {
  const rows = JSON.parse(storage.getItem(key(s)) || "[]")
  return Array.isArray(rows) ? rows.filter(r => typeof r?.session === "string" && exact(r.id)).slice(0, 512) : []
}

function write(s, rows, storage) {
  let remaining = 512 * 1024
  for (const row of rows) {
    if (typeof row.reasoning !== "string" || row.reasoning.length > remaining) delete row.reasoning
    else remaining -= row.reasoning.length
  }
  storage.setItem(key(s), JSON.stringify(rows.slice(0, 512)))
}

export function reasoningEnabled(s, storage) {
  try { return (storage ?? globalThis.localStorage).getItem(preference(s)) === "on" } catch { return false }
}

export function toggleReasoning(s, storage) {
  if (s.showReasoning) {
    const rows = read(s, storage)
    for (const row of rows) delete row.reasoning
    write(s, rows, storage)
    for (const chat of allChats(s)) {
      delete chat.reasoningText
      for (const row of chat.messages) delete row.reasoningText
    }
  }
  storage.setItem(preference(s), s.showReasoning ? "off" : "on")
  s.showReasoning = !s.showReasoning
}

export function saveReply(s, c, row, storage) {
  if (!s.profileKey || !c.stored || !row?.telemetry || !exact(row.row_id) || row.history) return
  try {
    storage ??= globalThis.localStorage
    const rows = read(s, storage).filter(item => item.session !== c.stored || item.id !== row.row_id)
    const {elapsedMs, ttftMs, reasoningMs, outputTokens, tokensPerSecond, estimated} = row.telemetry
    const item = {session:c.stored, id:row.row_id, elapsedMs, ttftMs, reasoningMs, outputTokens, tokensPerSecond, estimated}
    if (s.showReasoning && row.reasoningText && !hasSecret(row.reasoningText)) item.reasoning = row.reasoningText
    write(s, [item, ...rows], storage)
  } catch { return false }
}

export function restoreReplies(s, c, storage) {
  if (!s.profileKey || !c.stored || s.offline) return
  try {
    const rows = read(s, storage ?? globalThis.localStorage)
    const items = new Map(rows.filter(r => r.session === c.stored).map(r => [r.id, r]))
    for (const row of c.messages) {
      if (row.role !== "assistant" || !row.history || !items.has(row.row_id)) continue
      const {elapsedMs, ttftMs, reasoningMs, outputTokens, tokensPerSecond, estimated, reasoning} = items.get(row.row_id)
      if (!exact(elapsedMs)) continue
      row.telemetry = {elapsedMs, ttftMs, reasoningMs, outputTokens, tokensPerSecond, estimated}
      if (s.showReasoning && typeof reasoning === "string") row.reasoningText = reasoning.slice(0, 131072)
    }
  } catch { /* A blocked or malformed local store must not block a resume. */ }
}

export function forgetReplies(s, id, storage, fromRow = 0) {
  try {
    storage ??= globalThis.localStorage
    write(s, read(s, storage).filter(item => item.session !== id || item.id < fromRow), storage)
  } catch { return false }
}
