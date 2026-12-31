import assert from "node:assert/strict"
import test from "node:test"
import { conversation, observe } from "../ui/state.js"
import { historyEntries } from "../ui/commandHistory.js"
import { transcript } from "../ui/render.js"
import { recoveryBar } from "../ui/turnRecovery.js"
import { admitPrompt, beginPrompt, canRecall, failSubmission, recallArrow, rememberPrompt } from "../ui/turnJournal.js"
import { rememberTabs, reopenTabs, restoreSessions, toggleRecovery, toggleDrafts } from "../ui/recovery.js"
import { shortcutAllowed, shortcutFor } from "../ui/shortcuts.js"
import { attentionItems, attentionPanel } from "../ui/attention.js"
import { sessionGroup } from "../ui/inbox.js"
import { showChat } from "../ui/tabs.js"

function setup() {
  const values = new Map()
  const storage = { setItem: (k, v) => values.set(k, v), getItem: k => values.get(k), removeItem: k => values.delete(k) }
  const c = conversation({ session_id: "live", stored_id: "conversation", info: { model: "local" } })
  const s = { c, tabs: [c], open: [c], closedTabs: [], profileKey: "one", connected: true }
  const saved = () => [...values.values()].join("")
  const reopen = () => {
    const app = { ...s, tabs: [], open: [], c: conversation() }
    reopenTabs(app, storage)
    return app
  }
  return { c, s, saved, storage, reopen }
}

async function reconnect(s, data = {}) {
  const calls = []
  const rpc = async method => {
    calls.push(method)
    if (method === "session.list") return { sessions: [{ id: "conversation" }] }
    return { session_id: "live2", stored_id: "conversation", ...data }
  }
  assert.equal(await restoreSessions(s, rpc, () => {}, () => true), 0)
  assert.deepEqual(calls, ["session.list", "session.resume"])
}

test("an error before the receipt preserves partial output and the original prompt", () => {
  const { c } = setup()
  const ticket = beginPrompt(c, "$notes verify", true)
  observe(c, "message.start", { admission_id: "admitted" })
  observe(c, "message.delta", { text: "Two checks passed." })
  observe(c, "message.complete", { status: "error", error: "Usage cap", text: "Usage cap",
    error_surface: { code: "billing", tools_may_have_run: true, resets_at: 1900000000 } })
  admitPrompt(c, ticket, { admission_id: "admitted" }, "slash")
  assert.equal(c.checkpoint, undefined)
  assert.deepEqual(c.interruption, { text: "$notes verify", attachments: true, reason: "quota",
    resetsAt: 1900000000000, ambiguous: true })
  assert.deepEqual(c.messages.map(row => row.text), ["Two checks passed.", "Usage cap"])
  assert.match(recoveryBar(c), /Check for completed work/)
})

test("receipts, repeated failures and older turns cannot settle the next submission", () => {
  const { c } = setup()
  const old = beginPrompt(c, "first", false)
  observe(c, "message.start", { admission_id: "a1", turn_id: "t1" })
  observe(c, "message.complete", { status: "complete", text: "Discussing HTTP 429 and quota exceeded." })
  assert.equal(c.interruption, undefined)
  const next = beginPrompt(c, "second", false)
  assert.equal(observe(c, "message.complete", { admission_id: "a1", text: "old" }), false)
  assert.equal(observe(c, "message.start", { turn_id: "t1" }), false)
  failSubmission(c, old, new Error("Late failure"))
  assert.equal(c.checkpoint, next)
  admitPrompt(c, next, { admission_id: "a2" }, "prompt.submit")
  observe(c, "message.start", { admission_id: "a2", turn_id: "t2" })
  observe(c, "error", { admission_id: "a2", error: { code: "insufficient_quota", message: "Limit reached" } })
  observe(c, "message.complete", { admission_id: "a2", status: "error", text: "Unknown failure" })
  assert.equal(c.interruption.reason, "quota")
  assert.equal(c.interruption.text, "second")
  assert.equal(c.messages.length, 2)
})

test("a failed RPC keeps edited drafts and a manual /compress does not replace the original goal", () => {
  const { c } = setup()
  c.draft = "editing a new request"
  const ticket = beginPrompt(c, "/dag fix", false)
  failSubmission(c, ticket, new Error("maximum context length exceeded"))
  assert.equal(c.interruption.reason, "context")
  const command = beginPrompt(c, "/compress", false)
  admitPrompt(c, command, { output: "OK" }, "slash")
  assert.equal(c.interruption.text, "/dag fix")
  assert.equal(c.draft, "editing a new request")
  assert.equal(c.checkpoint, undefined)
  const retry = beginPrompt(c, "retry", false)
  failSubmission(c, retry, Error("No reply from Hermes."))
  assert.equal(c.interruption.ambiguous, true)
})

test("a reconnect to a running turn settles only the matching admission", async () => {
  for (const same of [true, false]) {
    const { c, s } = setup()
    beginPrompt(c, "verify migration", false)
    observe(c, "message.start", { admission_id: "original", turn_id: "before" })
    await reconnect(s, { info: { running: true } })
    assert.equal(recoveryBar(c), "")
    observe(c, "message.complete", { admission_id: same ? "original" : "other", turn_id: "resumed", text: "Done" })
    assert.equal(c.checkpoint, undefined)
    if (same) assert.equal(c.interruption, undefined)
    else assert.equal(c.interruption.ambiguous, true)
  }
})

test("a reconnect keeps command receipts and unconfirmed work inspectable, never replays it", async () => {
  const { c, s } = setup()
  beginPrompt(c, "verify output", false)
  rememberPrompt(c, "verify output")
  observe(c, "message.start", { admission_id: "turn" })
  observe(c, "tool.start", { name: "terminal", args: { command: "git diff" }, tool_id: "inspect" })
  await reconnect(s)
  assert.equal(c.interruption.ambiguous, true)
  assert.equal(c.interruption.text, "verify output")
  assert.deepEqual(historyEntries(c).map(e => [e.text, e.status]), [["verify output", "sent"], ["git diff", "missing"]])
  await reconnect(s, { inflight: { status: "error", error: "Rate limit exceeded" } })
  assert.equal(c.interruption.reason, "rate")
  assert.equal(c.interruption.text, "verify output")
  assert.equal(historyEntries(c).length, 2)
})

test("restart recovery is bounded, profile-scoped, separately opted in and removed on success or opt-out", async () => {
  const { c, s, saved, storage, reopen } = setup()
  c.draft = "another draft"
  c.files = ["/private/file"]
  c.messages = [{ role: "tool", name: "terminal", args: '{"command":"private command"}', text: "stdout" }]
  const ticket = beginPrompt(c, "the original prompt", true)
  admitPrompt(c, ticket, { admission_id: "runtime-secret" }, "prompt.submit")
  toggleDrafts(s, storage)
  assert.doesNotMatch(saved(), /original prompt/)
  toggleRecovery(s, storage)
  assert.match(saved(), /original prompt/)
  assert.doesNotMatch(saved(), /private|stdout|runtime-secret|live/)
  const app = reopen()
  await reconnect(app)
  assert.equal(app.c.draft, "another draft")
  assert.equal(app.c.interruption.text, "the original prompt")
  assert.equal(app.c.interruption.ambiguous, true)
  assert.deepEqual(app.c.files, [])
  const running = reopen()
  await reconnect(running, { info: { running: true } })
  observe(running.c, "message.complete", { text: "Done" })
  assert.equal(running.c.interruption, undefined)
  rememberTabs(running, storage)
  assert.doesNotMatch(saved(), /original prompt/)
  failSubmission(c, ticket, Error("Rate limit exceeded"))
  rememberTabs(s, storage)
  assert.equal(reopen().c.interruption.reason, "rate")
  const other = { ...s, open: [], tabs: [], profileKey: "two" }
  reopenTabs(other, storage)
  assert.equal(other.saveRecovery, false)
  beginPrompt(c, "too large".repeat(5000), false)
  rememberTabs(s, storage)
  assert.doesNotMatch(saved(), /too large/)
  beginPrompt(c, "pending request", false)
  rememberTabs(s, storage)
  toggleRecovery(s, storage)
  assert.doesNotMatch(saved(), /pending request/)
  assert.match(saved(), /another draft/)
})

test("malformed recovery entries and duplicate session IDs cannot inject a prompt", () => {
  const { s, storage, reopen } = setup()
  toggleRecovery(s, storage)
  const recovery = { text: "injected", reason: "context", attachments: false, ambiguous: false }
  storage.setItem("omh.desktop.reopen.v1.one", JSON.stringify({ tabs: [
    { id: "id", recovery: { ...recovery, attachments: ["/tmp/secret"] } }, { id: "id", recovery }, { recovery },
  ] }))
  assert.ok(reopen().tabs.every(c => !c.interruption && !c.checkpoint && !c.draft))
})

test("stopped replies stay quiet in live chats and restored histories", async () => {
  for (const status of ["interrupted", "cancelled", "canceled"]) {
    const { c, s } = setup()
    beginPrompt(c, "keep my message", false)
    observe(c, "message.start", { turn_id: "live" })
    observe(c, "message.complete", { turn_id: "live", status, partial: true, text: "진행 중인 문장" })
    assert.match(transcript(c), /진행 중인 문장/)
    assert.doesNotMatch(transcript(c), /Interrupted|noticeRow/i)
    assert.equal(recoveryBar(c), "")
    assert.equal(sessionGroup({}, c), "Idle")
    assert.deepEqual(attentionItems(s), [])
  }
  for (const content of ["The request was interrupted.", "Reply interrupted.", "Interrupted"]) {
    const { c, s } = setup()
    await reconnect(s, { history: [{ role: "user", content: "Check the migration" },
      { role: "assistant", display_kind: "failed_turn", content }] })
    assert.equal(recoveryBar(c), "")
    assert.doesNotMatch(transcript(c), /interrupted|noticeRow/i)
    assert.match(transcript(c), /Check the migration/)
    assert.match(transcript(conversation({history: [{ role: "assistant", content }]})), /interrupted/i)
  }
})

test("only a trailing Hermes failure marker recovers the adjacent visible prompt, without caching it on disk", async () => {
  const user = { role: "user", content: "Check the migration" }
  const failed = { role: "assistant", display_kind: "failed_turn", content: "The request failed." }
  const { c, s, saved, storage } = setup()
  toggleRecovery(s, storage)
  await reconnect(s, { history: [user, failed] })
  assert.equal(c.interruption.text, user.content)
  assert.match(recoveryBar(c), /Restore prompt/)
  assert.doesNotMatch(transcript(c), /data-action="fork"/)
  rememberTabs(s, storage)
  assert.doesNotMatch(saved(), /Check the migration/)
  for (const history of [[user, failed, user, { role: "assistant", content: "OK" }],
    [user, { ...failed, display_kind: undefined }], [user, { ...user, display_kind: "auto_continue" }, failed]]) {
    const fresh = setup()
    await reconnect(fresh.s, { history })
    assert.equal(fresh.c.interruption, undefined)
  }
})

test("limits surface in the inbox without acting as approvals or leaking the prompt", () => {
  const { c, s } = setup()
  c.title = "Document review"
  c.interruption = { reason: "context", text: "private request" }
  assert.equal(sessionGroup({}, c), "Needs you")
  assert.equal(attentionItems(s)[0].recovery, "Limit")
  showChat(s, conversation())
  assert.equal(s.tabs[0], c)
  assert.equal(s.tabs.length, 2)
  assert.match(attentionPanel(s), /Limit.*Document review/s)
  assert.doesNotMatch(attentionPanel(s), /private request|Approval/)
  c.decisions = [{ request_id: "approval" }]
  assert.equal(attentionItems(s).length, 1)
  assert.match(attentionPanel(s), /Approval/)
  c.decisions = []
  delete c.interruption
  assert.equal(sessionGroup({}, c), "Idle")
  assert.deepEqual(attentionItems(s), [])
})

test("confirmed compression folds only previous turns while indexes and search survive expansion", () => {
  const history = [
    { role: "user", content: "first" }, { role: "tool", name: "terminal", tool_call_id: "cmd1",
      args: { command: "git status" }, content: "clean" },
    { role: "assistant", content: "old answer" }, { role: "user", content: "latest" },
  ]
  const c = conversation({ history, info: { model: "m" } })
  assert.equal(c.messages[1].call, "cmd1")
  observe(c, "message.start", {})
  observe(c, "status.update", { kind: "compacting", text: "Compacting…" })
  observe(c, "session.usage", { usage: { compressions: 2 } })
  assert.doesNotMatch(transcript(c), /Context compacted/)
  observe(c, "session.usage", { usage: { model: "other", compressions: 5 } })
  assert.doesNotMatch(transcript(c), /Context compacted/)
  observe(c, "message.complete", { text: "current answer", usage: { compressions: 3 } })
  assert.match(transcript(c), /Context compacted · 1 earlier turn.*latest.*current answer.*copy:4/s)
  assert.doesNotMatch(transcript(c), /old answer|git status/)
  assert.equal(historyEntries(c).find(e => e.kind === "command").text, "git status")
  c.showEarlier = true
  assert.match(transcript(c), /old answer.*Context compacted.*latest.*copy:4/s)
  assert.equal(c.messages.length, 5)
})

test("long restored histories start folded without claiming a provider compression", () => {
  const history = Array.from({ length: 14 }, (_, i) => ({ role: "user", content: "turn-" + i + "!" }))
  const c = conversation({ history })
  assert.match(transcript(c), /8 earlier turns/)
  assert.doesNotMatch(transcript(c), /Context compacted|turn-0!/)
  assert.equal(historyEntries(c).length, 14)
  c.showEarlier = true
  assert.match(transcript(c), /turn-0!/)
})

test("composer recall is local, bounded and leaves the IME, attachments and typed text alone", () => {
  const { c } = setup()
  for (let i = 0; i < 50; i++) rememberPrompt(c, "request " + i)
  rememberPrompt(c, "/dag review")
  rememberPrompt(c, "needs reattachment", true)
  assert.equal(c.promptHistory.length, 40)
  const up = { key: "ArrowUp", target: { value: "", selectionStart: 0, selectionEnd: 0 } }
  assert.equal(recallArrow(c, { ...up, isComposing: true }, historyEntries), undefined)
  assert.equal(recallArrow(c, up, historyEntries), "/dag review")
  const previous = { ...up, target: { value: "/dag review", selectionStart: 11, selectionEnd: 11 } }
  assert.equal(recallArrow(c, { ...previous, key: "ArrowDown" }, historyEntries), "")
  c.draft = "already typing"
  assert.equal(recallArrow(c, up, historyEntries), undefined)
  for (const props of [{ files: ["file"] }, { decisions: [{}] }, { readOnly: true }, { nextYolo: true },
    { pending: true }, { running: true }, { gap: true }]) assert.equal(canRecall({ ...c, ...props }), false)
  const shortcut = shortcutFor({ key: "H", shiftKey: true, metaKey: true }, true)
  assert.equal(shortcut, "commandHistory")
  assert.equal(shortcutAllowed({ connected: true, page: "memory" }, shortcut), false)
  assert.equal(shortcutFor({ key: "H", shiftKey: true, ctrlKey: true }, false), shortcut)
})
