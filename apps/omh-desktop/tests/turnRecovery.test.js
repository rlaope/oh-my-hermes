import assert from "node:assert/strict"
import test from "node:test"
import { recoveryBar, recoveryReason } from "../ui/turnRecovery.js"

test("Hermes typed turn failures take priority over free text, including retained partial replies", () => {
  for (const [code, expected] of [
    ["context_overflow", "context"], ["rate_limit", "rate"], ["upstream_rate_limit", "rate"],
    ["billing", "quota"], ["billing_unverified", "quota"], ["timeout", "connection"],
  ]) {
    assert.equal(recoveryReason({ status: "error", error_surface: { code }, partial: true,
      text: "Provider usage limit", error: "Provider rejected the request" }), expected, code)
  }
  assert.equal(recoveryReason({ failure_reason: "context_overflow" }), "context")
  assert.equal(recoveryReason({ status: "error", text: "The conversation is too long for this model" }), "context")
  assert.equal(recoveryReason({ status: "interrupted", text: "Rate limit" }), "interrupted")
})

test("recognize billing and usage exhaustion even when the HTTP response is a 429", () => {
  for (const input of [
    { status: 429, error: { code: "insufficient_quota" } },
    { response: { status: 429, data: { error: { type: "usage_limit_reached" } } } },
    { status_code: 402 }, { code: "terminal_quota_exhausted" },
    "Your credit balance is too low to access the API",
    "You exceeded your current quota. Please check your plan.",
    "You've hit your usage limit. Try again in 4 hours.",
    "You've reached your weekly limit", "Insufficient Balance", "No credit left",
  ]) assert.equal(recoveryReason(input), "quota", JSON.stringify(input))
})

test("HTTP 429 and per-minute token or request throttles do not recommend compression", () => {
  for (const input of [
    { status: 429 }, { status_code: "429" }, { code: 429 }, { response: { status: 429 } },
    { error: { type: "rate_limit_error" } }, { status: "RESOURCE_EXHAUSTED" },
    "HTTP 429", "Error code: 429", "Too many requests", "Request too large for tokens per min (TPM)",
    "Input token limit exceeded, requests per minute", "Quota exceeded for input tokens per minute",
    "ThrottlingException: Too many tokens", "The model provider is rate-limiting requests",
  ]) assert.equal(recoveryReason(input), "rate", JSON.stringify(input))
})

test("specific context pressure is different from an invalid output cap or request size", () => {
  for (const input of [
    { error: { code: "context_length_exceeded" } }, { code: "context_window_exceeded" },
    "Prompt is too long: 245202 tokens > 200000 maximum",
    "This model's maximum context length is 128000 tokens",
    "Your input exceeds the context window of this model.",
    "Input token count exceeds the maximum allowed number of tokens",
    "The context window is full", "Context limit reached",
  ]) assert.equal(recoveryReason(input), "context", JSON.stringify(input))
  for (const input of [
    { status: 413, error: "Request entity too large" },
    { error_surface: { code: "format_error" }, error: "An output-cap error, not a context overflow" },
    "Invalid max_tokens value", "Error in block 429", "Authentication failed",
    { status: "complete", text: "rate limit" }, { status: "error", partial: true, text: "quota exceeded" },
    { input: "Context length exceeded", output: "quota exceeded" }, null, undefined,
  ]) assert.equal(recoveryReason(input), "failed", JSON.stringify(input))
})

test("desktop transport failures, JS Errors, nested causes and explicit interruption", () => {
  for (const input of [
    Error("No reply from Hermes. Check the session before retrying."),
    Error("Hermes disconnected. Check the session before resending."),
    TypeError("Failed to fetch"), Error("Network error"),
    { error: { code: "ECONNRESET" } }, { cause: { code: "ETIMEDOUT" } },
    Object.assign(Error("Request failed"), { code: "offline" }),
  ]) assert.equal(recoveryReason(input), "connection", String(input))
  assert.equal(recoveryReason(Object.assign(Error("Stopped"), { name: "AbortError" })), "interrupted")
  const cyclic = Error("Unknown failure")
  cyclic.cause = cyclic
  assert.equal(recoveryReason(cyclic), "failed")
})

const bar = (reason, turn = {}, chat = {}) =>
  recoveryBar({ interruption: { reason, text: "private prompt", ...turn }, ...chat })
const actions = html => Array.from(html.matchAll(/data-action="([^"]+)"/g), match => match[1])

test("turn recovery is shown only on idle writable chats with no blocking request", () => {
  assert.equal(recoveryBar({}), "")
  for (const blocked of [
    { running: true }, { pending: true }, { readOnly: true }, { decisions: [{}] }, { gap: true },
  ]) assert.equal(bar("context", {}, blocked), "")
})

test("the recovery bar offers only manual actions appropriate for that turn", () => {
  for (const turn of [{}, { text: "" }, { ambiguous: true }])
    assert.equal(bar("interrupted", turn), "")
  for (const reason of ["context", "quota", "rate", "connection", "failed"]) {
    const html = bar(reason)
    assert.match(html, /role="status"/)
    assert.deepEqual(actions(html), ["restorePrompt",
      ...(reason === "context" ? ["prepareCompress"] : []),
      ...(["context", "quota", "rate"].includes(reason) ? ["models"] : []),
      "commandHistory", "dismissRecovery"])
    assert.doesNotMatch(html, /private prompt|automatically|data-action="send"/i)
  }
  assert.match(bar("context"), /Prepare \/compress/)
  assert.deepEqual(actions(bar("failed", { text: "" })), ["commandHistory", "dismissRecovery"])
  assert.doesNotMatch(bar("failed", {}, { draft: " private prompt " }), /data-action="restorePrompt"[^>]*disabled/)
  assert.doesNotMatch(bar("failed", {}, { draft: "Another draft" }), /data-action="restorePrompt"[^>]*disabled/)
})

test("uncertain delivery and attachments are explicit without interpolating private data", () => {
  const html = bar("<script>", { text: "private prompt", error: "secret-key", ambiguous: true, attachments: true })
  assert.match(html, /Delivery unconfirmed.*before resending/)
  assert.match(html, /Check attachments/)
  assert.doesNotMatch(html, /<script>|private prompt|secret-key|automatically/)
  assert.equal(bar("__proto__"), bar("failed"))
})

test("usage windows display a supplied future reset in local time without inventing a countdown", () => {
  for (const failure_reason of ["usage_window", "free_plan_limit"])
    assert.equal(recoveryReason({ failure_reason }), "quota")
  const resetsAt = Date.now() + 2 * 86400000
  const local = new Date(resetsAt).toLocaleString("en", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
  for (const reason of ["rate", "quota"])
    assert.ok(bar(reason, { resetsAt }).includes("Resets " + local))
  for (const invalid of [undefined, null, 0, 1e20, NaN, Infinity, "malicious"])
    assert.doesNotMatch(bar("quota", { resetsAt: invalid }), /Resets|Invalid Date|malicious/)
  assert.doesNotMatch(bar("context", { resetsAt }), /Resets/)
})
