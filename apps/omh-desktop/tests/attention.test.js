import assert from "node:assert/strict"
import test from "node:test"
import { attentionItems, attentionPanel } from "../ui/attention.js"
import { shortcutFor } from "../ui/shortcuts.js"
import { persistentDetails } from "../ui/timeline.js"

test("Inbox resolves the request in its own live session and deduplicates stored history", () => {
  const pending = { request_id: "a:1", prompt: "Use <script>?", kind: "clarify", questions: [{}, {}] }
  const s = {
    open: [{ id: "a", stored: "old", decisions: [pending] },
      { id: "b", decisions: [{ ...pending, kind: "approval", sending: true }] }],
    sessions: [{ id: "old", status: "waiting" }, { id: "b", needs_you: true },
      { id: "history", status: "waiting", resumable: false }, { id: "idle" }],
  }
  const items = attentionItems(s)
  assert.equal(items.length, 3)
  assert.notEqual(items[0].key, items[1].key)
  assert.deepEqual(JSON.parse(decodeURIComponent(items[0].key)), ["a", "a:1"])
  const panel = attentionPanel(s)
  assert.match(panel, /Interview · 2/)
  assert.match(panel, /Use &lt;script&gt;/)
  assert.doesNotMatch(panel, /<script>/)
  assert.match(panel, /Sending answer/)
  assert.match(panel, /Review in the original client/)
  s.open[0].decisions = []
  assert.ok(!attentionItems(s).some(item => item.key === items[0].key))
  assert.match(attentionPanel({}), /All caught up/)
  assert.equal(shortcutFor({ metaKey: true, shiftKey: true, key: "ㅑ", code: "KeyI" }, true), "attention")
})

test("Persistent displays frozen elapsed time, cap, progress and honest cost coverage", () => {
  const details = persistentDetails({ status: "completed", state: "done", duration_seconds: 62,
    elapsed_seconds: 9999, spend_limit: 5, session_cost: { usd: 1.234567, partial: true, estimated: true },
    timeline: [{ state: "active", round: 1, steps: 0, elapsed: 0 }, { state: "done", round: 1, steps: 1, elapsed: 62 }] })
  assert.match(details, /Elapsed.*1m 2s/)
  assert.doesNotMatch(details, /9999/)
  assert.match(details, /≥ ~\$1.2346/)
  assert.match(details, /Limit \$5/)
  assert.match(details, /1 step</)
  assert.match(persistentDetails({ status: "running" }), /Not recorded/)
  assert.match(persistentDetails({ session_cost: { usd: 0 } }), /\$0.0000/)
  assert.match(persistentDetails(null), /No active goal/)
})
