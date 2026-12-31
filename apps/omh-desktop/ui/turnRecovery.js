import { btn, esc, ic, icon } from "./art.js"

// Hermes can send an error_surface, a provider error or just a short message.
// Read only error fields, never the transcript, tool output or request body.
export function recoveryReason(payload) {
  const codes = new Set()
  const messages = []
  const seen = new Set()
  function collect(value, depth = 0) {
    if (depth > 4 || seen.size >= 16) return
    if (typeof value === "string") {
      messages.push(value.slice(0, 2048))
      return
    }
    if (!value || typeof value !== "object" || seen.has(value)) return
    seen.add(value)
    for (const key of ["code", "error_code", "failure_reason", "type", "name", "status", "statusCode", "status_code", "http_status", "layer", "reason"]) {
      const code = value[key]
      if (typeof code === "string" || typeof code === "number") codes.add(String(code).slice(0, 100).toLowerCase())
    }
    for (const key of ["error_surface", "error", "cause", "message", "detail", "response", "data"])
      collect(value[key], depth + 1)
    if (value.status === "error" && !value.partial && !value.message && !value.error) collect(value.text, depth + 1)
  }
  collect(payload)
  const has = (...keys) => keys.some(key => codes.has(key))
  if (has("interrupted", "cancelled", "canceled", "aborterror")) return "interrupted"
  if (has("context_overflow", "context_length_exceeded", "context_window_exceeded")) return "context"
  if (has("billing", "billing_unverified", "quota", "insufficient_quota", "usage_window", "free_plan_limit", "402")) return "quota"
  if (has("format_error", "payload_too_large", "content_policy_blocked")) return "failed"

  const text = [...codes, ...messages].join("\n").toLowerCase().replace(/[_-]+/g, " ")
  // A tokens-per-minute refusal can say "input token limit" or even "quota
  // exceeded". Compressing the conversation won't change that rate limit.
  if (/\b(?:[tr]pm|(?:tokens?|requests?)\s*(?:per |\/)(?:min(?:ute)?|sec(?:ond)?)s?)\b/.test(text)) return "rate"
  if (/\b(?:insufficient (?:credits?|funds|balance|quota)|no (?:usable )?credits? left|payment required|credit balance|http 402)\b/.test(text) ||
      /\b(?:out of (?:credits?|extra usage|funds)|(?:credits?|balance|quota) (?:have been |is )?(?:depleted|exhausted|exceeded))\b/.test(text) ||
      /\b(?:exceeded (?:your )?(?:current )?quota|(?:billing hard|hard billing|usage|spending|spend|budget|daily|weekly|monthly) (?:limit|cap))\b/.test(text)) return "quota"
  if (has("429", "ratelimiterror") || /(?:^|\b(?:http|status|error|code)[: ]+)429\b/m.test(text) ||
      /\b(?:rate ?limit(?:ed|ing)?|too many (?:concurrent )?requests|resource ?exhausted|throttl(?:ed|ing)(?:exception)?)\b/.test(text)) return "rate"
  if (/\bcontext (?:overflow|(?:length|size|window|limit) (?:is )?(?:full|exceeded|reached|too (?:large|long))|is full)\b/.test(text) ||
      /\b(?:max(?:imum)? context (?:length|size|window)|(?:prompt|input|conversation) (?:is )?too long|too many (?:input )?tokens)\b/.test(text) ||
      /\b(?:exceed\w*|longer than|too (?:long|large) for)\b.{0,60}\b(?:context (?:length|size|window|limit)|input (?:token|length)|token limit)\b/.test(text) ||
      /\b(?:prompt|input) (?:tokens?|length)\b.{0,60}\bexceed\w*\b/.test(text)) return "context"
  if (/\b(?:interrupted|aborted|cancelled|canceled)\b/.test(text)) return "interrupted"
  if (has("offline", "streaming", "gateway_connection", "timeout", "timeouterror", "networkerror", "apiconnectionerror") ||
      /\b(?:disconnected|econnreset|econnrefused|enotfound|etimedout|eai again|enetunreach|socket hang up)\b/.test(text) ||
      /\b(?:failed to fetch|fetch failed|no reply from hermes|timed out|did not answer in time|network ?(?:error|failure))\b/.test(text) ||
      /\bconnection (?:error|failed|lost|closed|reset|refused|broken)\b/.test(text)) return "connection"
  return "failed"
}

const titles = {
  context: "This conversation is too long for the model.",
  quota: "Provider usage limit reached.",
  rate: "Rate limit reached.",
  connection: "Connection lost.",
  failed: "Hermes couldn’t finish this turn.",
}

function resetTime(ms) {
  if (!Number.isFinite(ms) || ms <= Date.now()) return ""
  const date = new Date(ms)
  if (!Number.isFinite(date.getTime())) return ""
  return " Resets " + date.toLocaleString("en", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) + "."
}

// Match only standalone gateway markers on typed failure rows. A real
// assistant reply or a longer warning about unfinished work stays intact.
export function stopMarker(row) {
  return row?.display_kind === "failed_turn" &&
    /^(?:(?:the )?(?:request|reply|response|turn)(?: was)? )?(?:interrupted|cancelled|canceled)\.?$/i.test(row.text?.trim())
}

export function recoveryLabel(c) {
  const turn = c?.interruption
  if (!turn || turn.reason === "interrupted" || c.running || c.pending || c.readOnly || c.gap || c.decisions?.length) return ""
  return ["context", "rate", "quota"].includes(turn.reason) ? "Limit" : "Paused"
}

export function recoveryBar(c) {
  if (!recoveryLabel(c)) return ""
  const turn = c.interruption
  const { reason, text, ambiguous, attachments } = turn
  const title = Object.hasOwn(titles, reason) ? titles[reason] : titles.failed
  const reset = reason === "quota" || reason === "rate" ? resetTime(turn.resetsAt) : ""
  const prompt = typeof text === "string" && text.trim()
  return '<section class="turnRecovery" aria-label="Turn recovery">' +
    '<div role="status">' + icon("pause") + "<span>" + esc(title + reset) +
    (ambiguous ? " Delivery unconfirmed. Check for completed work before resending." : "") +
    (attachments ? " Check attachments before sending." : "") + "</span></div>" +
    '<div class="turnRecoveryActions">' +
    (prompt ? btn("restorePrompt", "Restore prompt", "", "Restore prompt to draft without sending") : "") +
    (reason === "context" ? btn("prepareCompress", "Prepare /compress", "", "Prepare /compress in the draft for you to send") : "") +
    (["context", "quota", "rate"].includes(reason) ? btn("models", "Switch model") : "") +
    ic("commandHistory", "clock", "Command history") +
    ic("dismissRecovery", "x", "Dismiss recovery options") +
    "</div></section>"
}
