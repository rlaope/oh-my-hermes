import assert from "node:assert/strict"
import test from "node:test"
import { refreshClocks, replyTime, waitClock } from "../ui/activityClock.js"
import { transcript } from "../ui/render.js"
import { conversation, observe } from "../ui/state.js"

const start = 1_800_000_000_000
const live = { finished: false, startedAt: start }
const sleep = { name: "terminal", tool_id: "a", args: { command: "sleep 600", timeout: 1200 } }

test("observed waits survive duplicate starts and require Hermes to end the call", t => {
  let now = start
  t.mock.method(Date, "now", () => now)
  const c = conversation()
  observe(c, "message.start", { turn_id: "t" })
  observe(c, "tool.start", sleep)
  const row = c.messages[0]
  const clock = () => waitClock(row, row.name, JSON.parse(row.args))
  assert.match(clock(), /Waiting for 10m timer · 10m left/)
  now += 360_000
  observe(c, "tool.start", sleep)
  assert.equal(c.messages.length, 1)
  assert.match(clock(), /4m left/)
  assert.match(transcript(c), /Waiting for 10m timer · 4m left/)
  now += 241_000
  assert.match(clock(), /Awaiting result/)
  assert.equal(row.finished, false)
  observe(c, "tool.complete", { ...sleep, result: "done" })
  assert.equal(clock(), "")
  assert.doesNotMatch(transcript(c), /waitClock|Awaiting result/)
})

test("only a single foreground sleep or an explicit timer has a deadline", t => {
  t.mock.method(Date, "now", () => start + 360_000)
  for (const [name, args] of [
    ["terminal", { command: "sleep 10m" }], ["exec_command", { cmd: "/bin/sleep 600s" }],
    ["sleep", { seconds: 600 }], ["timer", { duration_s: 600 }], ["wait", { duration: "10m" }],
    ["tool_call", { name: "terminal", arguments: JSON.stringify(sleep.args) }],
    ["tool_call", { calls: [sleep] }],
  ]) assert.match(waitClock(live, name, args), /10m timer · 4m left/)
  for (const [name, args] of [
    ["terminal", { command: "echo sleep 600" }], ["terminal", { command: "sleep 600 && build" }],
    ["terminal", { command: "sleep 600 &" }], ["terminal", { command: "sleep 600", background: true }],
    ["terminal", { command: "sleep 1e99" }], ["terminal", { command: 'sleep 600"><img>' }],
    ["timer", { seconds: -1 }], ["timer", { duration: 600, seconds: 30 }], ["wait", { timeout: 600 }],
    ["tool_call", { calls: [sleep, sleep] }], ["tool_call", { name: "timer", arguments: "{" }],
    ["process_manage", { action: "poll", timeout: 60 }], ["unknown", { duration: 600 }],
  ]) assert.equal(waitClock(live, name, args), "")
  for (const name of ["process", "process_manage"]) {
    const html = waitClock(live, name, { action: "wait", timeout: 600 })
    assert.match(html, /Waiting for process · 6m elapsed/)
    assert.doesNotMatch(html, /timer|left/)
  }
})

test("resume, replay, previews and unknown starts never invent a countdown", () => {
  for (const c of [conversation({ info: { running: true } }), conversation()]) {
    observe(c, "message.start", c.running ? {} : { replayed: true })
    observe(c, "tool.start", sleep)
    assert.equal(c.messages[0].startedAt, undefined)
    observe(c, "message.complete", { text: "Returned" })
    assert.equal(replyTime(c.messages.at(-1)), "")
    observe(c, "message.start", { turn_id: "fresh" })
    observe(c, "tool.start", sleep)
    assert.ok(c.messages.at(-1).startedAt)
    observe(c, "session.replay_gap", {})
    assert.equal(waitClock(c.messages.at(-1), sleep.name, sleep.args), "")
  }
  const c = conversation()
  observe(c, "tool.start", { name: "terminal", preview: JSON.stringify(sleep.args) })
  assert.equal(c.messages[0].startedAt, undefined)
  for (const fields of [{ startedAt: undefined }, { history: true }, { projected: true }, { missing: true }])
    assert.equal(waitClock({ ...live, ...fields }, sleep.name, sleep.args), "")
})

test("history retains exact row metadata, and events change only the matching reply", t => {
  t.mock.method(Date, "now", () => start + 300_000)
  const reactions = [{ author: "user", emoji: "👍", at: 2, seen: true }]
  const c = conversation({ history: [
    { role: "assistant", text: "Yes", row_id: 37, timestamp: start / 1000, reactions },
    { role: "assistant", text: "Yes", row_id: 38 },
    { role: "assistant", text: "Untimed", row_id: "39" },
  ] })
  const [first, second, last] = c.messages
  assert.equal(first.row_id, 37)
  assert.deepEqual(first.reactions, reactions)
  assert.match(replyTime(first), /5m ago/)
  assert.match(transcript(c), /<time class="replyTime"[^>]+>5m ago<\/time>/)
  assert.equal(last.row_id, undefined)
  assert.equal(replyTime(last), "")
  assert.equal(observe(c, "message.reaction", { role: "user", row_id: 37, reactions: [] }), false)
  assert.equal(observe(c, "message.reaction", { row_id: 37, reactions: [null] }), false)
  assert.equal(observe(c, "message.reaction", { row_id: 39, reactions }), false)
  assert.equal(observe(c, "message.reaction", { role: "assistant", row_id: 37, reactions: [] }), true)
  assert.deepEqual(first.reactions, [])
  assert.equal(second.reactions, undefined)
})

test("only the final assistant receipt binds a streamed reply, including a reused response", t => {
  t.mock.method(Date, "now", () => start)
  const c = conversation()
  observe(c, "message.start", { turn_id: "a" })
  observe(c, "message.delta", { text: "Ready" })
  assert.equal(replyTime(c.messages[0]), "")
  observe(c, "message.interim", { already_streamed: true })
  assert.match(replyTime(c.messages[0]), /Just now/)
  const persisted_turn = { row_ids: [4, 5, 6], final_assistant_row_id: 5 }
  const reactions = [{ author: "agent", emoji: "👍" }]
  observe(c, "message.complete", { text: "Ready", response_reused: true, persisted_turn, reactions })
  assert.equal(c.messages[0].row_id, 5)
  assert.deepEqual(c.messages[0].reactions, reactions)
  observe(c, "message.start", { turn_id: "b" })
  observe(c, "message.complete", { text: "Next", persisted_turn: { row_ids: [7, 8] }, timestamp: start - 3600000 })
  assert.equal(c.messages[1].row_id, undefined)
  assert.match(replyTime(c.messages[1]), /1h ago/)
  observe(c, "message.start", { turn_id: "c" })
  observe(c, "message.complete", { response_reused: true, persisted_turn })
  assert.equal(c.messages[1].row_id, undefined)
  observe(c, "message.start", { turn_id: "d" })
  observe(c, "message.interim", { text: "Checking" })
  observe(c, "message.complete", { response_reused: true, text: "Earlier reply", persisted_turn })
  assert.equal(c.messages[2].row_id, undefined)
  observe(c, "message.start", { turn_id: "e" })
  observe(c, "message.complete", { text: "Unsaved", unsaved: "disk", persisted_turn })
  assert.equal(c.messages[3].row_id, undefined)
  observe(c, "message.start", { turn_id: "f" })
  observe(c, "message.complete", { text: "Unsaved", row_id: 30 })
  assert.equal(c.messages[4].row_id, 30)
  assert.equal(c.messages[3].row_id, undefined)
})

test("one refresh changes clock text only when necessary and never interpolates user data", t => {
  t.mock.method(Date, "now", () => start + 361_000)
  let writes = 0
  const node = dataset => ({
    dataset, label: "", get textContent() { return this.label },
    set textContent(value) { this.label = value; writes++ },
  })
  const timer = node({ waitStart: String(start), waitMs: "600000" })
  const reply = node({ replyTime: String(start) })
  const root = { querySelectorAll: () => [timer, reply] }
  refreshClocks(root)
  assert.equal(timer.textContent, "Waiting for 10m timer · 3m 59s left")
  assert.equal(reply.textContent, "6m ago")
  refreshClocks(root)
  assert.equal(writes, 2)
  for (const timestamp of [0, NaN, Infinity, Number.MAX_VALUE, '1"><img>']) assert.equal(replyTime({ timestamp }), "")
  assert.equal(replyTime({ streaming: true, timestamp: start }), "")
})
