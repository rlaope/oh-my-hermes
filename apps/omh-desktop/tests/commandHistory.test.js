import test from "node:test"
import assert from "node:assert/strict"
import { conversation, observe } from "../ui/state.js"
import { commandHistory, commandResults, commandSnapshot, historyEntries, HISTORY_LIMIT } from "../ui/commandHistory.js"

const user = text => ({ role: "user", text })
const terminal = (command, extra = {}) => ({
  role: "tool", name: "terminal", args: JSON.stringify({ command }), finished: true, text: '{"exit_code":0}', ...extra,
})

test("typed prompts and slash-only actions keep their positions among real terminal calls", () => {
  const c = {
    messages: [user("first"), terminal("pwd"), user("$explain this"), terminal("npm test")],
    promptHistory: ["/todos", "$explain this", "/btw why?", "first", "first"],
  }
  const before = JSON.stringify(c)
  assert.deepEqual(historyEntries(c).map(e => e.text),
    ["/todos", "npm test", "$explain this", "/btw why?", "pwd", "first"])
  assert.equal(JSON.stringify(c), before)
})

test("restored skills use the visible invocation and exclude workflow bodies, notices and synthetic prompts", () => {
  const skill = name => '[IMPORTANT: The user has invoked the "' + name +
    '" skill, indicating they want you to follow its instructions. The full skill content is loaded below.]\n\nprivate instructions'
  const instruction = "\n\nThe user has provided the following instruction alongside the skill invocation: "
  const c = conversation({ history: [
    user(skill("dag-ulw") + instruction + "check code"),
    user(skill("omh-docs") + instruction + "write notes"),
    user(skill("missing")),
    user("User objective:\nreview code\n\nPersistent mode is active for this objective only. Work within the user's original scope and approvals.\n'Persistent: complete' after reporting verification evidence."),
    user("[ASYNC DELEGATION BATCH COMPLETE — deleg_1]\nprivate outputs"),
    user("[IMPORTANT: 2 background subagent delegations completed for this session.]"),
    user("<omh-context>not input</omh-context>"),
    { role: "assistant", text: "Run pwd" },
  ] })
  c.messages.push({ ...user("automation"), display_kind: "auto_continue" },
    { ...user("failed"), display_kind: "failed_turn" }, { ...user("Correction"), display_kind: "steer" })
  c.promptHistory = ["$omh-docs write notes", "/dag check code"]
  assert.deepEqual(historyEntries(c).map(e => e.text),
    ["Correction", "/persistent start review code", "$omh-docs write notes", "/dag check code"])
})

test("only structured terminal arguments are copyable, never stdout, tool descriptions or other tools", () => {
  const c = conversation({ history: [
    { role: "assistant", tool_calls: [{ id: "c", function: {
      name: "functions.tool_call",
      arguments: JSON.stringify({ calls: [{ name: "terminal", arguments: { command: "cd /repo && git status" } }] }),
    } }] },
    { role: "tool", tool_call_id: "c", content: '{"output":"private-output","exit_code":1}' },
    { role: "tool", name: "functions.shell", args: { cmd: "ls -l" }, content: null },
    { role: "function", name: "terminal", context: "echo something", content: "other command" },
    { role: "tool", name: "read_file", args: { command: "ignored" } },
    { role: "tool", name: "execute_code", args: { command: "ignored" } },
    { role: "tool", name: "tool_call", args: { calls: [{ name: "terminal" }, { name: "shell" }] } },
  ] })
  assert.deepEqual(commandSnapshot(c), [
    { kind: "command", text: "ls -l", status: "recorded" },
    { kind: "command", text: "cd /repo && git status", status: "failed" },
  ])
  const html = commandHistory(historyEntries(c))
  assert.doesNotMatch(html, /private-output|recallPrompt|data-action="(?:run|send|submit)/)
  assert.match(html, /data-action="copyHistory:0" class="[^"]*listitem/)
  assert.match(html, /cd \/repo &amp;&amp; git status/)
})

test("a stopped command lacks a receipt and old running rows never restart from a snapshot", () => {
  const c = conversation()
  observe(c, "message.start", { turn_id: "t" })
  observe(c, "tool.start", { tool_id: "run", name: "exec_command", args: { cmd: "python check.py" } })
  assert.equal(historyEntries(c)[0].status, "live")
  assert.equal(historyEntries({ ...c, gap: true })[0].status, "missing")
  const previousCommands = commandSnapshot(c)
  assert.equal(historyEntries({ previousCommands })[0].status, "missing")
  observe(c, "message.complete", { turn_id: "t", status: "interrupted" })
  assert.equal(historyEntries(c)[0].status, "missing")
  const stopped = terminal("pwd", { text: '{"status":"interrupted"}' })
  assert.equal(historyEntries({ messages: [stopped] })[0].status, "interrupted")
  assert.doesNotMatch(commandHistory(historyEntries(c)), /Completed|Running/)
})

test("command reconnect merges by occurrence without multiplying repeated commands", () => {
  const c = { messages: [terminal("pwd"), terminal("ls"), terminal("pwd")] }
  c.previousCommands = commandSnapshot(c)
  c.messages = [terminal("pwd"), terminal("date")]
  for (let i = 0; i < 4; i++) c.previousCommands = commandSnapshot(c)
  assert.deepEqual(c.previousCommands.map(e => e.text), ["date", "pwd", "ls", "pwd"])
  assert.deepEqual(historyEntries({ previousCommands: [user("no"), { kind: "command", text: " " }] }), [])
})

test("prompt recall only carries the caption and explains when files are needed again", () => {
  const c = {
    messages: [{ ...user("Check this"), images: [{ path: "/private/photo" }], documents: ["private.txt"] }],
    promptHistory: ["Check this", { text: "Another", attachments: true }],
  }
  const entries = historyEntries(c)
  assert.deepEqual(entries.map(e => [e.text, e.attachments]), [["Check this", true], ["Another", true]])
  const html = commandHistory(entries)
  assert.match(html, /reattach files/)
  assert.doesNotMatch(html, /private|photo|\.txt/)
  assert.match(html, /data-action="recallPrompt:0" class="[^"]*listitem/)
})

test("omit likely secrets and unprojected attachment bodies from every source", () => {
  const c = {
    messages: [user("look at @file:/private/sample.txt"), user("data:image/png;base64,raw"),
      terminal("env API_KEY=private command"), terminal("curl -H 'Authorization: Bearer private'"),
      terminal("private", { name: "functions.other_terminal" })],
    promptHistory: [" ", "git clone https://name:pass@example.com/repo", "/login --token abc"],
    previousCommands: [{ kind: "command", text: "export DB_PASSWORD=abc" }],
  }
  assert.deepEqual(historyEntries(c), [])
})

test("search is independent of the palette and always refers to unfiltered indices", () => {
  const long = "first line\n" + "x".repeat(18000) + " End <img onerror=oops>\n"
  const entries = historyEntries({ messages: [user("<p>Hello</p>"), terminal(long), user("/dag run")] })
  const filtered = commandResults(entries, "End <IMG")
  assert.match(filtered, /copyHistory:1"/)
  assert.doesNotMatch(filtered, /copyHistory:0|recallPrompt|<img|<input/)
  assert.match(filtered, /&lt;img onerror=oops&gt;/)
  assert.ok(filtered.length < 1800)
  assert.equal(entries[1].text, long)
  const html = commandHistory(entries, "HeLLo")
  assert.match(html, /id="commandQuery"/)
  assert.match(html, /id="commandResults"/)
  assert.match(html, /recallPrompt:2"/)
  assert.match(html, /&lt;p&gt;Hello&lt;\/p&gt;/)
  assert.doesNotMatch(html, /id="query"|<p>Hello/)
  assert.match(commandHistory(entries, '"><svg'), /value="&quot;&gt;&lt;svg"/)
  assert.match(commandHistory([], ""), /no prompts or terminal commands/)
})

test("bounded scanning never opens old results or creates an unbounded history", () => {
  const old = { get role() { throw Error("scanned outside recent window") } }
  const messages = [old, ...Array.from({ length: 4800 }, (_, i) => terminal("echo " + i))]
  const entries = historyEntries({ messages })
  assert.equal(entries.length, HISTORY_LIMIT)
  assert.equal(entries[0].text, "echo 4799")
  assert.deepEqual(historyEntries({ messages: [old, ...Array(3000).fill({ role: "assistant" })] }), [])
  const large = terminal("long log", { text: "x".repeat(5 * 1024 * 1024) })
  const small = historyEntries({ messages: [user("earlier"), large, user("[Image]")] })
  assert.deepEqual(small.map(e => [e.text, e.status]), [["long log", "recorded"], ["earlier", "sent"]])
})
