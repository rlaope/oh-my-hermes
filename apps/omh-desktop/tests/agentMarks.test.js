import assert from "node:assert/strict"
import test from "node:test"
import { conversation, observe } from "../ui/state.js"
import { transcript } from "../ui/render.js"
import { wing } from "../ui/art.js"

test("Overlapping subagents update one stable line each without splitting a streamed answer", () => {
  const c = conversation()
  observe(c, "message.start", { admission_id: "turn" })
  observe(c, "message.delta", { text: "Working " })
  const a = { subagent_id: "a", goal: "Todo time" }
  const b = { subagent_id: "b", child_session_id: "other", goal: "Review tests" }
  assert.ok(observe(c, "subagent.start", a))
  assert.equal(observe(c, "subagent.start", a), false)
  observe(c, "subagent.start", b)
  const start = transcript(c)
  assert.ok(start.includes(wing))
  assert.match(start, /agentMark pink.*Todo time.*Started.*agentMark violet.*Review tests.*Started/)
  observe(c, "message.delta", { text: "on it" })
  assert.equal(c.messages.length, 1)
  assert.equal(c.messages[0].text, "Working on it")
  observe(c, "subagent.progress", { ...a, tool_count: 4, text: "do not render" })
  assert.equal(observe(c, "subagent.progress", { ...a, tool_count: 2 }), false)
  observe(c, "subagent.complete", { child_session_id: "other", status: "timeout" })
  assert.equal(observe(c, "subagent.start", b), false)
  const progress = transcript(c)
  assert.match(progress, /agentMark pink.*Todo time.*Running · 4 tools.*agentMark violet.*Review tests.*Timed out/)
  assert.equal(progress.match(/class="agentMark /g).length, 2)
  assert.doesNotMatch(progress, /do not render/)
  assert.deepEqual([...c.activeAgents], ["a"])
  observe(c, "message.complete", {})
  observe(c, "subagent.complete", { ...a, status: "completed" })
  assert.match(transcript(c), /agentMark pink.*Todo time.*Completed.*agentMark violet.*Review tests.*Timed out/)
  assert.doesNotMatch(transcript(c), /orbit|Started|Running/)
})

test("Only observed starts make marks, and goals are escaped, single line, and cleared on replay gaps", () => {
  const c = conversation()
  for (const event of ["spawn_requested", "progress", "thinking", "complete"])
    assert.equal(observe(c, "subagent." + event, { subagent_id: "a", text: "hidden" }), false)
  assert.equal(observe(c, "subagent.start", { goal: "unknown" }), false)
  assert.equal(transcript(c), "")
  observe(c, "subagent.start", { child_session_id: "a", goal: "Review <img>\nprivate details" })
  observe(c, "subagent.thinking", { child_session_id: "a", text: "hidden" })
  assert.match(transcript(c), /Review &lt;img&gt;.*Started/)
  assert.doesNotMatch(JSON.stringify(c), /private details|hidden/)
  observe(c, "subagent.progress", { child_session_id: "a", subagent_id: "new-id" })
  observe(c, "subagent.complete", { subagent_id: "new-id", status: "interrupted" })
  assert.equal(c.activeAgents.size, 0)
  assert.match(transcript(c), /Interrupted/)
  observe(c, "session.replay_gap", {})
  assert.doesNotMatch(transcript(c), /agentMark|Started/)
})

test("Subagent status stays next to the recorded tool across later turns and folds", () => {
  const c = conversation({ history: [{ role: "user", content: "Delegate it" }] })
  observe(c, "tool.start", { name: "delegate_task", tool_id: "d" })
  observe(c, "subagent.start", { subagent_id: "a", goal: "Check output" })
  observe(c, "tool.complete", { name: "delegate_task", tool_id: "d", result: "ok" })
  observe(c, "message.complete", { text: "Handed off" })
  observe(c, "message.start", { admission_id: "next" })
  observe(c, "subagent.complete", { admission_id: "old", subagent_id: "a", status: "failed" })
  assert.match(transcript(c), /data-row="1".*Check output.*Failed.*Handed off.*data-action="copy:2"/s)
  for (let i = 0; i < 11; i++) c.messages.push({ role: "user", text: "More" })
  assert.doesNotMatch(transcript(c), /Check output/)
  c.showEarlier = true
  assert.match(transcript(c), /Check output.*Failed/)
})

test("Large batches fold, retain active siblings and avoid implying success on missing status", () => {
  const c = conversation()
  observe(c, "subagent.start", { subagent_id: "working", goal: "Still here" })
  for (let i = 0; i < 70; i++) {
    const child = { subagent_id: "agent-" + i }
    observe(c, "subagent.start", child)
    observe(c, "subagent.complete", child)
  }
  const html = transcript(c)
  assert.equal(c.agentMarks.length, 49)
  assert.match(html, /Still here.*Started.*46 more subagents.*Ended/)
  assert.doesNotMatch(html, /Completed/)
  assert.deepEqual([...c.activeAgents], ["working"])
})
