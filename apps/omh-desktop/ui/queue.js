import { btn, esc, icon } from "./art.js"

export const MAX_QUEUE = 10

let nextId = 1

export function enqueuePrompt(c, raw) {
  const text = String(raw || "").trim()
  if (!text) return null
  if (!Array.isArray(c.queue)) c.queue = []
  if (c.queue.length >= MAX_QUEUE) return null
  const entry = { id: "q-" + nextId++, text }
  c.queue.push(entry)
  return entry
}

export function removeQueued(c, index) {
  if (!Array.isArray(c.queue) || index < 0 || index >= c.queue.length) return null
  const [removed] = c.queue.splice(index, 1)
  if (!c.queue.length) c.queuePaused = false
  return removed
}

export function popNextQueued(c) {
  if (!Array.isArray(c.queue) || !c.queue.length) return null
  const next = c.queue.shift()
  if (!c.queue.length) c.queuePaused = false
  return next
}

export function takeQueuedToDraft(c, index) {
  const entry = removeQueued(c, index)
  return entry ? entry.text : null
}

export function queueStrip(c) {
  const items = c?.queue || []
  if (!items.length) return ""
  const paused = !!c.queuePaused
  return (
    '<div class="promptQueue" role="region" aria-label="Queued follow-ups">' +
    '<div class="row queueHeader">' +
    icon("clock") +
    '<span class="space">' +
    (paused ? "Queue paused · " : "Queued · ") +
    items.length +
    (paused ? " (review before sending)" : " · sends when turn finishes") +
    "</span>" +
    (paused && items.length > 1 ? btn("queueSendNext", "Send next", "soft queueBtn", "", !!c.pending) : "") +
    (items.length > 1 ? btn("queueClear", "Clear", "queueBtn", "", !!c.pending) : "") +
    "</div>" +
    '<div class="queueItems">' +
    items
      .map(
        (entry, i) =>
          '<div class="row queueRow">' +
          '<span class="queueIndex">' + (i + 1) + "</span>" +
          '<button type="button" class="space clip queueText" data-action="queueEdit:' + i +
          '"' + (c.pending ? " disabled" : "") + ' title="Move back to composer to edit">' + esc(entry.text) + "</button>" +
          btn("queueSteer:" + i, icon("arrow") + "Send now", "sendNow", "Send now", !!c.pending) +
          btn("queueRemove:" + i, icon("x"), "icon", "Remove queued prompt", !!c.pending) +
          "</div>",
      )
      .join("") +
    "</div></div>"
  )
}
