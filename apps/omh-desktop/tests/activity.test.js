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

test("the interim frame settles a held Markdown fence before a tool without duplicating streamed prose", () => {
  const c = start()
  const text = "Example\n```js\nwork()\n```"
  observe(c, "message.delta", { turn_id: "t", segment: 0, offset: 0, text: text.slice(0, -3) })
  observe(c, "message.interim", { turn_id: "t", segment: 0, already_streamed: true, text })
  observe(c, "tool.start", { name: "read_file", tool_id: "r" })
  observe(c, "message.complete", { text: "Finished" })
  assert.equal(c.messages[0].text, text)
  assert.equal(c.messages[0].streaming, false)
  assert.equal((transcript(c).match(/work\(\)/g) || []).length, 1)
  assert.deepEqual(c.messages.map(row => row.role), ["assistant", "tool", "assistant"])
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

test("Image calls stay together and visible before a long terminal run, with all details retained", () => {
  const c = start()
  for (let i = 0; i < 6; i++)
    observe(c, "tool.complete", { name: "vision_analyze", tool_id: "img-" + i,
      args: { image_url: "/repo/시안 " + i + ".png" }, result: { success: true, analysis: "result " + i } })
  for (let i = 0; i < 39; i++)
    observe(c, "tool.complete", { name: "terminal", tool_id: "term-" + i,
      args: { command: "echo " + i }, result: { exit_code: 0 } })
  observe(c, "tool.start", { name: "terminal", tool_id: "live", args: { command: "pwd" } })
  const html = transcript(c)
  assert.match(html, /Viewed 6 images.*Tool details.*result 5.*Ran 39 commands.*echo 38.*>Running<.*>pwd</s)
  assert.equal((html.match(/class="toolStep done"/g) || []).length, 45)
  assert.equal((html.match(/class="photoTile"/g) || []).length, 6)
  assert.match(html, /data-gallery="tools-0".*data-photo="\/repo\/시안 0.png".*data-photo="\/repo\/시안 5.png"/s)
  assert.doesNotMatch(html, /earlier steps/)
})

test("restoring out-of-order and reused tool IDs preserves the original call positions", () => {
  const { messages } = conversation({ history: [
    { role: "assistant", tool_calls: [
      { id: "a", name: "first", args: "original" }, { id: "b", name: "second" }, { name: "no id" },
    ] },
    { role: "assistant", content: "Continued", tool_calls: [{ call_id: "a", name: "third" }] },
    { role: "function", tool_id: "a", content: "latest" },
    { role: "tool", tool_call_id: "b", content: "parallel" },
    { role: "tool", tool_call_id: "a", content: "earliest", args: "fallback" },
    { role: "tool", tool_call_id: "a", name: "extra", content: "standalone" },
    { role: "tool", name: "no id", content: "unnamed" },
  ] })
  assert.deepEqual(messages.map(m => [m.name, m.text]), [
    ["first", "earliest"], ["second", "parallel"], ["no id", ""], [undefined, "Continued"],
    ["third", "latest"], ["extra", "standalone"], ["no id", "unnamed"],
  ])
  assert.equal(messages[0].args, "original")
  assert.equal(messages[2].missing, true)
})

test("compact tool-only histories retain every result in chronological order", () => {
  const history = Array.from({ length: 5000 }, (_, i) => ({
    role: "tool", name: "read_file", tool_call_id: "id-" + i, content: "result " + i,
  }))
  const { messages } = conversation({ history })
  assert.deepEqual(messages.map(m => m.text), history.map(m => m.content))
  assert.ok(messages.every(m => m.finished && !m.missing))
})

test("Only successful tool images get a completion label, even through a history wrapper", () => {
  const history = [
    { role: "assistant", tool_calls: [{ id: "a", function: { name: "tool_call",
      arguments: { calls: [{ name: "vision_analyze", arguments: { image_url: "seen.webp" } }] } } }] },
    { role: "tool", tool_call_id: "a", content: { _multimodal: true, text_summary: "Attached" } },
    { role: "tool", name: "image_generate", content: { success: true, image: "output.jpg" } },
    { role: "tool", name: "browser_exec", content: { meta: { screenshot_path: "frame.png" } } },
    { role: "tool", name: "vision_analyze", args: { image_url: "unknown.gif" } },
    { role: "tool", name: "vision_analyze", args: { image_url: "hidden.png" }, content: { success: false } },
    { role: "tool", name: "vision_analyze", args: { image_url: "denied.png" }, content: { status: "blocked" } },
  ]
  const html = transcript(conversation({ history }))
  assert.match(html, /Viewed 1 image.*Generated 1 image.*Captured 1 image.*1 image reference.*Failed.*Blocked/s)
  assert.equal((html.match(/Tool details/g) || []).length, 4)
})

test("Live and missing calls, command text and remote URLs never imply a viewed image", () => {
  const c = start()
  observe(c, "tool.complete", { name: "terminal", tool_id: "cmd", args: { command: "echo local.png" },
    result: { output: "file.png", exit_code: 0 } })
  observe(c, "tool.complete", { name: "read_file", tool_id: "file", args: { path: "other.png" },
    result: { content: "not an image" } })
  for (const url of ["https://example.com/image.png", "//example.com/image.png", "data:image/png;base64,BBBB"])
    observe(c, "tool.complete", { name: "vision_analyze", tool_id: url, args: { image_url: url },
      result: { success: true } })
  observe(c, "tool.start", { name: "vision_analyze", tool_id: "pending", args: { image_url: "unseen.png" } })
  assert.match(transcript(c), />Viewing<.*>unseen.png</s)
  observe(c, "message.complete", { status: "interrupted" })
  assert.match(transcript(c), /No result/)
  assert.doesNotMatch(transcript(c), /Tool details|Viewed \d|<img/)
})

test("Projected image tokens work without paths and consecutive terminal summaries preserve failure boundaries", () => {
  const c = start()
  const media = [{ ref: "token-01", name: "photo.png" }, { ref: "token-02", name: "photo.png" },
    { ref: "https://example.com/image.png", name: "external" }]
  c.messages.push({ role: "tool", finished: true, name: "image_generate", text: '{"success":true}', images: media })
  for (let i = 0; i < 7; i++)
    observe(c, "tool.complete", { name: "terminal", tool_id: "cmd-" + i, args: { command: "printf '<bar>'" },
      result: { exit_code: i === 3 ? 64 : 0, output: "out <tag>" } })
  const html = transcript(c)
  assert.match(html, /Generated 2 images.*Ran 3 commands.*Failed.*Exit 64.*Ran 3 commands/s)
  assert.match(html, /aria-label="Copy command".*&lt;bar&gt;.*aria-label="Copy output".*out &lt;tag&gt;/s)
  assert.match(html, /data-photo="token-01".*data-photo="token-02"/s)
  assert.doesNotMatch(html, /<bar>|<tag>|example.com/)
})

test("Mixed successes still fold without swallowing later galleries, command groups or live work", () => {
  const c = start()
  for (let i = 0; i < 8; i++)
    observe(c, "tool.complete", { name: i % 2 ? "terminal" : "read_file", tool_id: "mixed-" + i,
      args: i % 2 ? { command: "pwd" } : { path: "run.md" }, result: { success: true } })
  observe(c, "tool.complete", { name: "vision_analyze", tool_id: "image",
    args: { image_url: "graph.png" }, result: { success: true } })
  for (let i = 0; i < 3; i++)
    observe(c, "tool.complete", { name: "shell", tool_id: "shell-" + i, args: { cmd: "pwd" }, result: { exit_code: 0 } })
  observe(c, "tool.start", { name: "vision_analyze", tool_id: "latest", args: { image_url: "latest.png" } })
  assert.match(transcript(c), /8 earlier steps.*Viewed 1 image.*Ran 3 commands.*>Viewing<.*latest.png/s)
})
