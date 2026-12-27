import assert from "node:assert/strict"
import test from "node:test"
import { conversation, observe } from "../ui/state.js"
import { transcript } from "../ui/render.js"

function start() {
  const c = conversation({ info: { cwd: "/repo" } })
  observe(c, "message.start", { admission_id: "active", turn_id: "t" })
  return c
}

test("The active line uses phase events, never private reasoning or a duplicate streaming label", () => {
  const c = start()
  for (const name of ["thinking.delta", "reasoning.delta", "reasoning.available"]) {
    observe(c, name, { text: "private reasoning" })
    assert.match(transcript(c), />Thinking</)
    assert.doesNotMatch(JSON.stringify(c), /private reasoning/)
  }
  observe(c, "status.update", { text: "Reading project files" })
  observe(c, "status.update", { admission_id: "old", text: "Stale" })
  assert.match(transcript(c), /Reading project files/)
  observe(c, "tool.generating", { name: "tool_call" })
  assert.match(transcript(c), /Preparing a tool/)
  assert.doesNotMatch(transcript(c), /tool_call|Running/)
  observe(c, "message.delta", { turn_id: "t", text: "Visible", offset: 0, segment: 0 })
  observe(c, "message.delta", { turn_id: "t", text: "Visible", offset: 0, segment: 0 })
  assert.doesNotMatch(transcript(c), /role="status"|VisibleVisible/)
  observe(c, "message.interim", { turn_id: "t", text: "Visible", segment: 0, already_streamed: true })
  observe(c, "message.delta", { turn_id: "t", text: "Visible", offset: 0, segment: 0 })
  observe(c, "message.complete", { text: "Visible", response_reused: true })
  assert.equal((transcript(c).match(/Visible/g) || []).length, 1)
  assert.doesNotMatch(transcript(c), /Thinking|Preparing a tool/)
})

test("Hermes tool_id pairs concurrent commands with observed duration and distinct output", () => {
  const c = start()
  for (const id of ["A", "B"])
    observe(c, "tool.start", { name: "terminal", tool_id: id, args: { command: "cd /repo && echo " + id } })
  const running = transcript(c)
  assert.match(running, />Running<.*>echo A</)
  assert.doesNotMatch(running, /Thinking|Preparing a tool|>Ran</)
  const a = { tool_id: "A", name: "terminal", result: { output: "<done>", exit_code: 0 }, duration_s: 0.04124 }
  observe(c, "tool.complete", a)
  observe(c, "tool.complete", a)
  assert.equal(c.messages.length, 2)
  assert.match(transcript(c), />Ran<.*>echo A<.*41 ms.*Exit 0.*&lt;done&gt;.*>Running<.*>echo B</s)
  observe(c, "tool.complete", { name: "terminal", tool_id: "B", duration_s: 2.555,
    result: { output: "error", exit_code: 1 } })
  assert.match(transcript(c), /Failed.*2.6s.*Exit 1/s)
  assert.match(transcript(c), /Thinking/)
})

test("Denied, interrupted and missing results never look like completed work", () => {
  const c = start()
  observe(c, "tool.start", { tool_id: "cmd", name: "terminal", args: { command: "pwd" } })
  observe(c, "decision", { kind: "approval", request_id: "approval" })
  assert.doesNotMatch(transcript(c), /Thinking/)
  observe(c, "decision.resolved", { request_id: "approval" })
  observe(c, "tool.complete", { tool_id: "cmd", result: { status: "blocked", exit_code: -1 } })
  observe(c, "tool.complete", { name: "terminal", tool_id: "unsafe", args: { command: "<img>" },
    result: { status: '<img src=x onerror="oops">', approved: false } })
  assert.doesNotMatch(transcript(c), /<img/)
  observe(c, "tool.start", { name: "read_file", tool_id: "read", args: { path: "/repo/docs/install.md" } })
  assert.match(transcript(c), /Reading.*>docs\/install.md</s)
  observe(c, "message.complete", { status: "interrupted" })
  assert.match(transcript(c), /Blocked.*No result.*Interrupted/s)
  assert.doesNotMatch(transcript(c), />Ran<|>Read<|>Running<|>Reading<|>Thinking</)
})

test("A resumed wrapped route and file results use the same human summaries as live calls", () => {
  const c = conversation({ history: [
    { role: "assistant", tool_calls: [{ id: "id", function: { name: "tool_call",
      arguments: JSON.stringify({ calls: [{ name: "omh_delegate_route", arguments: { category: "writing" } }] }) } }] },
    { role: "tool", tool_call_id: "id", content: JSON.stringify({ status: "routed", applied: { model: "Claude" } }) },
    { role: "assistant", tool_calls: [{ id: "r", function: { name: "read_file", arguments: { path: "/tmp/README.md" } } }] },
    { role: "tool", tool_call_id: "r", duration_s: 0.2, content: '{"content":"<file>"}' },
  ] })
  assert.match(transcript(c), /Routed.*Writing → Claude.*Read.*>README.md<.*200 ms.*&lt;file&gt;/s)
  assert.doesNotMatch(transcript(c), /<file>|<summary>[^<]*\{/)
})

test("A long burst of tools folds old successes and keeps the latest action, failures and original indices", () => {
  const c = start()
  for (let i = 0; i < 7; i++)
    observe(c, "tool.complete", { tool_id: String(i), name: "read_file", args: { path: i + ".txt" },
      result: i === 4 ? { error: "Unavailable" } : { content: "file" } })
  assert.match(transcript(c), /4 earlier steps.*<\/details><details class="toolStep failed" data-row="4".*6.txt/s)
  observe(c, "message.complete", { text: "Finished" })
  assert.match(transcript(c), /data-action="copy:7"/)
})

test("Only real subagent starts count, and completion and replay gaps release them", () => {
  const c = start()
  for (const id of ["a", "a", "b"]) observe(c, "subagent.start", { subagent_id: id })
  observe(c, "subagent.thinking", { subagent_id: "b", text: "private" })
  observe(c, "message.complete", {})
  assert.match(transcript(c), /2 subagents running/)
  assert.doesNotMatch(transcript(c), /private/)
  observe(c, "subagent.complete", { subagent_id: "b" })
  assert.match(transcript(c), /1 subagent running/)
  observe(c, "session.replay_gap", {})
  assert.doesNotMatch(transcript(c), /running/)
})

test("Projected Hermes tool rows show targets without inventing commands or successful results", () => {
  const c = conversation({ info: { cwd: "/repo" }, history: [
    { role: "tool", name: "read_file", args: { path: "/repo/docs/README.md" }, context: "truncated…" },
    { role: "tool", name: "search_files", args: { pattern: "setup" }, content: "" },
    { role: "function", name: "terminal", args: '{"command":"pwd"}', content: null },
    { role: "tool", name: "read_file", context: "only <preview>" },
  ] })
  const html = transcript(c)
  assert.match(html, />Read file<.*>docs\/README.md<.*>Search<.*>setup<.*>Command<.*>pwd</s)
  assert.match(html, /only &lt;preview&gt;/)
  assert.doesNotMatch(html, />Ran<|>Searched for<|Exit 0|truncated|<preview>|toolStep done/)
  assert.match(html, /Result unavailable in history/)
})

test("A full assistant call wins over a compact tool preview, while real errors are retained", () => {
  const c = conversation({ history: [
    { role: "assistant", tool_calls: [{ id: "cmd", function: { name: "terminal",
      arguments: '{"command":"echo full"}' } }] },
    { role: "tool", tool_call_id: "cmd", name: "terminal", args: { command: "echo short" },
      content: { exit_code: 3, output: "failed" } },
  ] })
  assert.equal(c.messages.length, 1)
  assert.match(transcript(c), /echo full.*Failed.*Exit 3/s)
  assert.doesNotMatch(transcript(c), /echo short|Result unavailable/)
})
