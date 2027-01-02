import test from "node:test"
import assert from "node:assert/strict"
import { conversation, observe } from "../ui/state.js"
import { duration } from "../ui/replyTiming.js"
import { transcript } from "../ui/render.js"
import { replyTelemetry } from "../ui/replyActions.js"
import { saveReply, restoreReplies, forgetReplies, toggleReasoning, reasoningEnabled } from "../ui/replyHistory.js"

function fixture() {
  const db = new Map()
  const store = { getItem:key => db.get(key), setItem:(key, value) => db.set(key, value) }
  const c = conversation({session_id:"handle", stored_id:"session"})
  const s = {profileKey:"one", open:[c], tabs:[c], closedTabs:[]}
  const resumed = () => conversation({session_id:"new", stored_id:"session", history:[
    {role:"assistant", row_id:1, text:"reply"}, {role:"assistant", row_id:2, text:"reply"},
  ]})
  return {db, store, c, s, resumed}
}

test("display timing covers hours, carry, split reasoning periods, and measured streaming speed", t => {
  let clock = 1000
  t.mock.method(Date, "now", () => clock)
  assert.equal(duration(59969), "1m 00.0s")
  assert.equal(duration(3723400), "1h 02m 03.4s")
  const {c} = fixture()
  observe(c, "message.start", {turn_id:"a"})
  observe(c, "reasoning.delta", {text:"<script>"}, true)
  observe(c, "reasoning.delta", {text:" second"}, true)
  observe(c, "reasoning.delta", {text:"unrelated", turn_id:"z"}, true)
  observe(c, "thinking.delta", {text:"spinner"}, true)
  assert.match(transcript(c), /Thinking….*&lt;script&gt; second/s)
  assert.doesNotMatch(transcript(c), /spinner|unrelated|<script>/)
  clock += 1200
  observe(c, "tool.start", {name:"read_file"})
  clock += 6000
  observe(c, "tool.complete", {name:"read_file"})
  observe(c, "reasoning.delta", {text:"continued"}, true)
  clock += 800
  observe(c, "message.delta", {text:"reply"})
  clock += 455000
  observe(c, "message.complete", {usage:{output_tokens:910}})
  const html = transcript(c)
  assert.match(html, /7m 43.0s · TTFT 8.0s · think 2.0s · 2 tok\/s/)
  assert.match(html, /Thought for 2.0s.*continued/s)
  assert.doesNotMatch(html, /\(est\.\)/)
})

test("estimates and opted-in display text survive exact history reopens without leaking between profiles", t => {
  let now = 100
  t.mock.method(Date, "now", () => now)
  const {db, store, c, s, resumed} = fixture()
  toggleReasoning(s, store)
  assert.ok(reasoningEnabled(s, store))
  observe(c, "message.start", {})
  observe(c, "reasoning.delta", {text:"display summary"}, true)
  now += 1200
  observe(c, "message.delta", {text:"12345678"})
  now += 1000
  observe(c, "message.complete", {persisted_turn:{final_assistant_row_id:2}, text:"answer body"})
  const row = c.messages.at(-1)
  assert.match(replyTelemetry(row), /2 tok\/s \(est\.\)/)
  saveReply(s, c, row, store)
  assert.doesNotMatch([...db.values()].join(""), /answer body|12345678/)
  const next = resumed()
  restoreReplies({...s, profileKey:"other"}, next, store)
  assert.equal(next.messages[1].telemetry, undefined)
  restoreReplies(s, next, store)
  assert.equal(next.messages[0].telemetry, undefined)
  assert.deepEqual(next.messages[1].telemetry, row.telemetry)
  assert.match(transcript(next), /display summary/)
  toggleReasoning(s, store)
  assert.doesNotMatch(transcript(c) + [...db.values()].join(""), /display summary/)
  const measured = resumed()
  restoreReplies(s, measured, store)
  assert.deepEqual(measured.messages[1].telemetry, row.telemetry)
  assert.equal(measured.messages[1].reasoningText, undefined)
  forgetReplies(s, "session", store)
  const after = resumed()
  restoreReplies(s, after, store)
  assert.equal(after.messages[1].telemetry, undefined)
})

test("no replay clocks, secret retention, synthetic history, or unaddressed saves", () => {
  const {db, store, c, s} = fixture()
  observe(c, "message.start", {replay:true})
  observe(c, "reasoning.delta", {text:"old"}, true)
  observe(c, "message.complete", {text:"reply",row_id:1})
  assert.equal(c.messages.at(-1).telemetry, undefined)
  observe(c, "message.start", {})
  observe(c, "reasoning.delta", {text:"private"})
  observe(c, "message.complete", {text:"reply"})
  const row = c.messages.at(-1)
  assert.equal(row.reasoningText, undefined)
  saveReply(s, c, row, store)
  assert.equal(db.size, 0)
  toggleReasoning(s, store)
  saveReply(s, c, {...row, row_id:2, reasoningText:"Bearer 1234567890abcdef"}, store)
  assert.doesNotMatch([...db.values()].join(""), /Bearer/)
  assert.equal(saveReply(s, c, {...row, row_id:1}, {getItem:() => {throw Error("disabled")}}), false)
})

test("turning reasoning off clears malformed history and open text before reading the cache", () => {
  const {db, store, c, s} = fixture()
  toggleReasoning(s, store)
  c.reasoningText = "live"
  c.messages.push({reasoningText:"completed"})
  db.set("omh.desktop.replies.v1.one", '[{"reasoning":"old"')
  toggleReasoning(s, store, assert.fail)
  assert.equal(s.showReasoning, false)
  assert.equal(reasoningEnabled(s, store), false)
  assert.equal(c.reasoningText, undefined)
  assert.equal(c.messages[0].reasoningText, undefined)
  assert.equal(db.get("omh.desktop.replies.v1.one"), "[]")
})

test("blocked storage cannot prevent withdrawing consent or silently re-enable reasoning", () => {
  const {c, s} = fixture()
  const notices = []
  const blocked = () => { throw Error("blocked") }
  const store = {getItem:blocked, setItem:blocked, removeItem:blocked}
  s.showReasoning = true
  c.reasoningText = "live"
  c.messages.push({reasoningText:"completed"})
  toggleReasoning(s, store, message => notices.push(message))
  assert.equal(s.showReasoning, false)
  assert.equal(c.reasoningText, undefined)
  assert.equal(c.messages[0].reasoningText, undefined)
  assert.match(notices[0], /off for this session/)
  toggleReasoning(s, store, message => notices.push(message))
  assert.equal(s.showReasoning, false)
  assert.match(notices[1], /Could not enable/)
})
