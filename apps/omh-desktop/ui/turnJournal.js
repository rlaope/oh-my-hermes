import { recoveryReason } from "./turnRecovery.js"
import { dismissTasks } from "./taskDock.js"

// The only durable text this module can produce is one explicitly opted-in
// composer submission. Never serialize a turn, a tool, or a transport receipt.
const reasons = new Set(["context", "quota", "rate", "connection", "interrupted", "failed"])
const maxSaved = 32768

export function rememberPrompt(c, text, attachments = false) {
  delete c.recall
  if (!text || text.length > 100000) return
  let remaining = 100000 - text.length
  c.promptHistory = [{ text, attachments }, ...(c.promptHistory || []).filter(item => {
    if (item.text === text) return false
    remaining -= item.text.length
    return remaining >= 0
  }).slice(0, 39)]
}

export function beginPrompt(c, text, attachments) {
  // Register before the RPC. A terminal event can arrive before its receipt.
  const checkpoint = { text, attachments }
  c.checkpoint = checkpoint
  dismissTasks(c)
  return checkpoint
}

export function admitPrompt(c, ticket, result, method) {
  if (!ticket || c.checkpoint !== ticket) return
  if (method === "tasks.command" && !result.submitted ||
      method === "slash" && !result.admission_id && !["started", "streaming", "queued"].includes(result.status)) {
    delete c.checkpoint
    return
  }
  if (result.admission_id) ticket.admission = result.admission_id
  delete c.interruption
}

export function interruptedPrompt(ticket, failure, ambiguous = false) {
  const surface = failure?.error_surface
  const reset = surface?.usage_limit?.resets_at_ms ?? surface?.resets_at * 1000
  return {
    text: ticket?.text || "", attachments: !!ticket?.attachments,
    reason: recoveryReason(failure), ambiguous: ambiguous || surface?.tools_may_have_run === true,
    ...(Number.isFinite(reset) && reset > 0 && { resetsAt: reset }),
  }
}

export function failSubmission(c, ticket, error) {
  if (!ticket || c.checkpoint !== ticket) return
  delete c.checkpoint
  c.interruption = interruptedPrompt(ticket, error, recoveryReason(error) === "connection" ||
    /admission was not confirmed/i.test(error.message || ""))
}

export function failedTurn(event, p) {
  return event === "error" || !!p.error || ["error", "failed", "interrupted", "cancelled", "canceled"].includes(p.status)
}

export function settlePrompt(c, event, p) {
  const ticket = c.checkpoint
  const admission = p.admission_id || c.turn
  if (ticket?.admission && admission && ticket.admission !== admission) {
    if (ticket.resuming) {
      delete c.checkpoint
      c.interruption = interruptedPrompt(ticket, { code: "gateway_connection" }, true)
    }
    return
  }
  if (ticket) {
    delete c.checkpoint
    delete c.interruption
  }
  if (!failedTurn(event, p)) return
  // Some peers emit both error and message.complete for one failure.
  if (!ticket && c.interruption) return
  c.interruption = interruptedPrompt(ticket, p)
}

export function savedRecovery(c) {
  const item = c.checkpoint ? { ...c.checkpoint, reason: "connection", ambiguous: true } : c.interruption
  if (!c.stored || !item?.text || item.fromHistory || item.text.length > maxSaved) return
  return { text: item.text, attachments: !!item.attachments, reason: item.reason, ambiguous: !!item.ambiguous,
    ...(c.checkpoint && { pending: true }),
    ...(Number.isFinite(item.resetsAt) && { resetsAt: item.resetsAt }) }
}

export function readRecovery(item) {
  if (!reasons.has(item?.reason) || typeof item.text !== "string" || !item.text.trim() || item.text.length > maxSaved ||
      typeof item.attachments !== "boolean" || typeof item.ambiguous !== "boolean") return
  return { text: item.text, attachments: item.attachments, reason: item.reason, ambiguous: item.ambiguous,
    ...(Number.isFinite(item.resetsAt) && { resetsAt: item.resetsAt }) }
}

// Recovery can stage text, never attach a file, steer a turn or consume an approval.
export function canRecall(c) {
  return !c.pending && !c.running && !c.pasting && !c.files.length && !c.gap &&
    !c.readOnly && !c.nextYolo && !c.decisions.length
}

export function recallArrow(c, e, entries) {
  if (!["ArrowUp", "ArrowDown"].includes(e.key) || e.isComposing || e.keyCode === 229 ||
      e.shiftKey || e.altKey || e.metaKey || e.ctrlKey || !canRecall(c) ||
      e.target.selectionStart !== e.target.selectionEnd) return
  const up = e.key === "ArrowUp"
  if (!c.recall) {
    if (!up || c.draft || e.target.value) return
    const prompts = entries(c).filter(item => item.kind === "prompt" && !item.attachments)
    if (!prompts.length) return
    c.recall = { prompts, index: -1 }
  } else if (e.target.value !== c.recall.prompts[c.recall.index]?.text || e.target.selectionEnd !== e.target.value.length) {
    delete c.recall
    return
  }
  const cursor = c.recall
  cursor.index = Math.min(cursor.prompts.length - 1, cursor.index + (up ? 1 : -1))
  if (cursor.index < 0) delete c.recall
  return cursor.prompts[cursor.index]?.text || ""
}
