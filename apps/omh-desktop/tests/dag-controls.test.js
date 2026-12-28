import assert from "node:assert/strict"
import test from "node:test"
import { dagAction } from "../ui/dag.js"
import { dagInspector, nodeDetails, taskView } from "../ui/render.js"
import { conversation } from "../ui/state.js"

const node = {
  id: "tests", title: "Check output", worker: "worker", handle: "revision", attempt: 2, status: "failed",
  reason: "Mismatch <input>", tools: { terminal: 2 }, repairable: true, verify_ran: true,
  checks: [
    { id: "one", status: "met", check: "pytest -q", text: "Tests run" },
    { id: "two", status: "met", text: "Read report" },
    { id: "three", status: "unobserved", text: "<script>bad()</script>" },
  ],
}
const dag = { run_id: "build", nodes: [node], verdict: "unverified", criteria: "1/3 criteria met" }

function harness() {
  const c = conversation({ session_id: "live", tasks: { dag } })
  const s = { c, modal: { inspectDag: true }, connected: true, epoch: 1 }
  const calls = [], notices = []
  const api = {
    call: async (c, method, params) => {
      calls.push({ method, params })
      if (method === "tasks.dag.commands") return { commands: [
        { command: "test <file>", exit: 0, passed: false, output: "<img onerror=bad>" },
        { command: "ls", exit: null, passed: null, output: "" },
      ] }
      if (method === "tasks.dag.options") return { choices: [{ category: "quick" },
        { category: "quick", model: "claude-sonnet", provider: "anthropic" }], confirmation: "one-use", backend: "default" }
      return { submitted: true, request: "Retry tests in build with claude-sonnet" }
    },
    notify: message => notices.push(message),
    render: () => {},
    modal: (title, content, opts) => (s.modal = { title, content, ...opts }),
  }
  return { s, api, calls, notices, act: (action, id) => dagAction(s, action, id, api) }
}

test("Attempt evidence distinguishes checked, reported and unobserved criteria", () => {
  const html = dagInspector(dag, node.id)
  for (const value of ["Passed · receipt", "Reported met", "Unobserved", "Command × 2", "Mismatch &lt;input&gt;",
    "unverified", "1/3 criteria met", "dagCommands:revision", "dagRetry:revision"]) assert.ok(html.includes(value))
  assert.doesNotMatch(html, /<script>|<input>/)
  assert.doesNotMatch(nodeDetails({ ...node, repairable: false }), /dagRetry/)
})

test("DAG tool chips count calls with neutral names and preserve escaped raw identifiers", () => {
  const html = nodeDetails({ status: "failed", tools: {
    read_file: 6, skill_view: 2, terminal: 1, tool_call: 1, tool_describe: 1, write_file: 1,
    "functions.search_files": 3, "functions.omh_dag": 4, "functions.patch": 2,
    "mcp__custom__read_file": 7, 'plug_in"<img>': 5,
  } })
  for (const text of ["File read × 6", "Skill view × 2", "Command × 1", "Tool call × 1", "Tool lookup × 1",
    "File write × 1", "File search × 3", "DAG × 4", "File edit × 2", "Custom · read file × 7"])
    assert.ok(html.includes(">" + text + "</span>"), text)
  assert.match(html, /title="functions.search_files"/)
  assert.match(html, /title="plug_in&quot;&lt;img&gt;"/)
  assert.doesNotMatch(html, /<img>|>read_file|>functions\.|Read 6 files|Completed|Succeeded/)
  const long = "third_party_extension_for_custom_code_analysis"
  assert.ok(nodeDetails({ tools: { [long]: 1 } }).includes('title="' + long + '">Third party extension for… × 1'))
})

test("Command records open on demand and keep unknown and failed evidence distinct", async () => {
  const { s, calls, act } = harness()
  await act("dagCommands", "revision")
  assert.deepEqual(calls, [{ method: "tasks.dag.commands", params: { handle: "revision" } }])
  assert.match(s.modal.content, /Check failed · Exit 0/)
  assert.match(s.modal.content, /Exit unknown/)
  assert.match(s.modal.content, /&lt;img onerror=bad&gt;/)
  assert.doesNotMatch(s.modal.content, /Passed|<img/)
  await act("dagPick", "back")
  assert.equal(s.modal.nodeId, node.id)
  assert.equal(s.modal.inspectDag, true)
})

test("The repair's dashed link preserves its real prerequisites and selection", () => {
  const repair = { id: "retry", repair_from: "tests", depends_on: [], status: "running" }
  const html = dagInspector({ ...dag, nodes: [node, repair] }, repair.id)
  assert.match(html, /stroke-dasharray="4 4"/)
  assert.match(html, /Repairs<\/dt><dd>tests/)
  assert.doesNotMatch(html, /Depends on/)
  assert.deepEqual(repair.depends_on, [])
})

test("Picking a model waits for explicit confirmation, sends a scoped handle and reports admission only", async () => {
  const { s, calls, notices, act } = harness()
  await act("dagRetry", "revision")
  assert.match(s.modal.content, /Keep the original route/)
  assert.match(s.modal.content, /claude-color.svg/)
  await act("dagPick", "1")
  assert.match(s.modal.content, /Request retry/)
  await act("dagPick", "change")
  await act("dagPick", "1")
  assert.equal(calls.length, 1)
  assert.equal(s.c.messages.length, 0)
  await act("dagConfirm")
  assert.deepEqual(calls[1], { method: "tasks.dag.retry", params: {
    handle: "revision", confirmed: true, confirmation: "one-use", choice: 1,
  } })
  assert.equal(s.c.messages[0].text, "Retry tests in build with claude-sonnet")
  assert.match(notices[0], /requested/)
  assert.equal(s.c.tasks.dag.nodes[0].status, "failed")
  assert.equal(s.c.pending, false)
  assert.equal(s.modal, null)
})

test("A stale picker cannot consume a draft or authorize another revision", async () => {
  const { s, calls, notices, act } = harness()
  await act("dagRetry", "revision")
  await act("dagPick", "1")
  s.c.draft = "keep"
  await act("dagConfirm")
  assert.equal(s.c.draft, "keep")
  s.c.draft = ""
  s.c.tasks = { dag: { nodes: [{ ...node, handle: "changed" }] } }
  await act("dagConfirm")
  assert.equal(calls.length, 1)
  assert.equal(notices.length, 2)
  assert.equal(s.c.messages.length, 0)
})

test("Continue DAG previews only on explicit request and confirms against the same session and handle", async () => {
  const { s, api, calls, act } = harness()
  s.modal = null
  s.c.tasks = { dag: { ...dag, continue_handle: "revision", status: "running" } }
  assert.match(taskView(s.c), /dagContinue:revision/)
  api.call = async (c, method, params) => {
    calls.push({ method, params })
    return params.confirmed ? { submitted: true } : { preview: "Check <returned>", confirmation: "key" }
  }
  await act("dagContinue", "revision")
  assert.match(s.modal.content, /Check &lt;returned&gt;/)
  assert.equal(s.c.messages.length, 0)
  s.c.draft = "keep"
  await act("dagResume")
  assert.equal(calls.length, 1)
  assert.doesNotMatch(taskView(s.c), /dagContinue/)
  s.c.draft = ""
  await act("dagResume")
  assert.deepEqual(calls, [
    { method: "tasks.dag.continue", params: { handle: "revision" } },
    { method: "tasks.dag.continue", params: { handle: "revision", confirmed: true, confirmation: "key" } },
  ])
  assert.equal(s.c.messages[0].text, "Continue DAG build")
  assert.doesNotMatch(taskView(s.c), /dagContinue/)
})

test("A closed picker cannot reopen on a late result and a rejected request leaves no transcript claim", async () => {
  const { s, api, act } = harness()
  const prior = s.modal
  const reading = act("dagRetry", "revision")
  s.modal = null
  await reading
  assert.equal(s.modal, null)
  s.modal = prior
  await act("dagRetry", "revision")
  await act("dagPick", "1")
  api.call = async () => { throw Error("Refused") }
  await assert.rejects(act("dagConfirm"), /Refused/)
  assert.equal(s.c.pending, false)
  assert.equal(s.c.messages.length, 0)
})
