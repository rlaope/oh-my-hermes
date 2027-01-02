import test from "node:test"
import assert from "node:assert/strict"
import { body, menu } from "../ui/views.js"
import { conversation, observe, layers } from "../ui/state.js"
import { markdown, taskView, transcript, nodeDetails, persistentDetails } from "../ui/render.js"
import { gazeOffset } from "../ui/gaze.js"

const state = () => ({
  connected: true,
  profile: "default",
  sessions: [],
  open: [],
  cwd: "/project",
  c: conversation(),
  drawer: false,
})
test("configured intro shows detected route and escapes profile text", () => {
  const s = state()
  s.connected = false
  s.env = { hermes: true, profiles: [{ name: "default", model: "claude", omh: true }] }
  s.cwd = '/project/<img onerror="alert()">'
  const view = body(s)
  assert.match(view, /Plugin detected/)
  assert.match(view, /claude-color.svg/)
  assert.doesNotMatch(view, /<img onerror/)
})
test("populated automations render details", () => {
  const s = state()
  s.page = "automations"
  s.items = [{ name: "Night job", schedule: { cron: "0 3 * * *" }, enabled: true, job_id: "1" }]
  assert.match(body(s), /Night job/)
  assert.match(body(s), /0 3 \* \* \*/)
  assert.match(body(s), /Pause/)
})
test("fresh conversation and model menu do not invent task controls", () => {
  const s = state()
  s.c.info = { provider: "anthropic", model: "claude-test" }
  s.menu = "models"
  s.models = [{ model: "claude-test", provider: "anthropic" }, { model: "local" }]
  assert.match(menu(s), /claude-color.svg/)
  assert.match(menu(s), /local/)
  assert.doesNotMatch(body(s), /taskheader|persistentInfo|data-action="dag"/)
})
test("stale completion cannot settle the current turn and final text does not repeat deltas", () => {
  const c = conversation()
  observe(c, "message.start", { admission_id: "new" })
  observe(c, "message.delta", { text: "Hel" })
  observe(c, "message.complete", { admission_id: "old", text: "other" })
  assert.equal(c.running, true)
  observe(c, "message.complete", { admission_id: "new", text: "Hello" })
  assert.deepEqual(
    c.messages.map((m) => m.text),
    ["Hello"],
  )
  assert.equal(c.running, false)
})
test("settles out-of-order tool calls by ID, side answers preserve the main turn", () => {
  const c = conversation()
  observe(c, "message.start", {})
  for (const id of ["x", "y"]) observe(c, "tool.start", { name: "read", tool_call_id: id })
  observe(c, "tool.complete", { name: "read", tool_call_id: "x", result: "result" })
  observe(c, "btw.complete", { question: "test", text: "other" })
  assert.ok(c.messages[0].finished && !c.messages[1].finished)
  assert.match(transcript(c), /Side question/)
  assert.equal(c.running, true)
})
test("Todo counts stay separate from the graph and worker attribution", () => {
  const c = conversation()
  const nodes = [
    { id: "verify", title: "Verify", depends_on: ["run"], status: "pending" },
    { id: "run", title: "Run", model: "gemini", status: "running" },
  ]
  observe(c, "tasks.updated", {
    todos: [
      { id: "a", status: "completed", content: "Done" },
      { status: "cancelled", content: "Cancelled" },
    ],
    dag: { status: "running", nodes },
  })
  assert.match(taskView(c), /1 \/ 1/)
  assert.doesNotMatch(taskView(c), /gemini-color/)
  c.tab = "dag"
  assert.match(taskView(c), /gemini-color/)
  assert.match(taskView(c), /2 nodes/)
  assert.deepEqual(
    layers(nodes).map((level) => level[0].id),
    ["run", "verify"],
  )
  assert.equal(layers([{ id: "loop", depends_on: ["loop"] }]).length, 1)
})
test("markup, title, and DAG text are inert", () => {
  const x = '<script>alert("unsafe")</script>'
  const s = state()
  s.sessions = [{ id: "1", title: x }]
  s.c.messages = [
    { role: "assistant", text: x },
    { role: "tool", name: x, args: x, text: x },
  ]
  s.c.tasks = { dag: { nodes: [{ id: "node", title: x, model: x, status: "running" }] } }
  for (const value of [body(s), markdown('[title](https://local/" onerror="go)' + x)]) {
    assert.doesNotMatch(value, /<script>|" onerror="/)
    assert.match(value, /&lt;script&gt;/)
  }
})
test("multiple questions and approval decisions remain tied to the request", () => {
  const s = state()
  observe(s.c, "decision", {
    request_id: "abc",
    questions: [
      { qid: "1", question: "Select", choices: ["A", "B"], multi_select: true },
      { qid: "2", question: "Why?" },
    ],
  })
  assert.match(body(s), /checkbox/)
  assert.match(body(s), /Why\?/)
  observe(s.c, "decision.resolved", { request_id: "other" })
  assert.equal(s.c.decisions.length, 1)
  observe(s.c, "decision.resolved", { request_id: "abc" })
  assert.equal(s.c.decisions.length, 0)
})
test("eyes look softly toward the pointer with bounded horizontal and vertical ranges", () => {
  assert.deepEqual(gazeOffset(0, 0), [0, 0])
  const [x, y] = gazeOffset(250, -90)
  assert.ok(x > 0 && y < 0)
  assert.ok(gazeOffset(5000, 0)[0] < 6.4)
  assert.ok(gazeOffset(0, 5000)[1] < 4.04)
  assert.ok(gazeOffset(5000, 0, true)[0] < 1.55)
  assert.ok(gazeOffset(5, 0)[0] < 0.16)
})

test("history mode offers reconnect and has no controls for model execution", () => {
  const s = state()
  s.offline = true
  s.c = conversation({ readOnly: true })
  const html = body(s)
  assert.match(html, /Reconnect to Hermes/)
  assert.doesNotMatch(html, /Send message|Session model|New conversation|Automations|Plugins/)
})
test("empty live sessions retain the new conversation title and preserve literal command input", () => {
  const s = state()
  s.c = conversation({ session_id: "local-long-opaque-handle" })
  const html = body(s)
  assert.doesNotMatch(html, /local-long-opaque-handle|draftLocation/)
  assert.match(html, /autocapitalize="off" autocorrect="off"/)
})

test("project selection belongs to a new draft, separate from profile selection", () => {
  const s = state()
  s.connected = false
  s.env = { hermes: true, profiles: [{ name: "default", omh: true }] }
  assert.doesNotMatch(body(s), /draftLocation|data-action="project"|Open workspace/)
  s.connected = true
  const fresh = body(s)
  assert.doesNotMatch(fresh, /class="subject clip"|projectChoice/)
  assert.equal(fresh.match(/data-action="project"/g)?.length, 1)
  const strip = html => html.match(/class="wrap [^"]*">.*?class="draftLocation">(.*?)<\/div><div class="composer[ "]/s)?.[1]
  assert.match(strip(fresh), /data-action="profiles".*?>This Computer</s)
  assert.match(strip(fresh), /data-action="project"[^>]*aria-expanded="false".*?>No Project</s)
  s.recents = ["/tmp/<script>"]
  s.menu = "projects"
  const opened = body(s)
  assert.match(strip(opened), /data-action="project"[^>]*aria-expanded="true"/)
  assert.match(strip(opened), /role="dialog" aria-label="Choose project".*?data-action="noProject"/s)
  assert.equal(opened.match(/class="pop scroll projectPop"/g)?.length, 1)
  assert.doesNotMatch(opened, /data-action="send"[^>]*disabled|<script>/)
  s.menu = ""
  s.c = conversation({ session_id: "resumed", info: { project: "none", cwd: "/private/hidden" } })
  assert.doesNotMatch(body(s), /draftLocation|projectChoice|\/private\/hidden/)
  assert.doesNotMatch(body(s), /data-action="send"[^>]*disabled/)
})

test("sidebar shows live work and unread replies under distinct headings with counts", () => {
  const s = state()
  s.sessions = [
    { id: "idle" },
    { id: "news" },
    { id: "active", running: true },
    { id: "request", needs_you: true },
  ]
  s.inbox = { unread: (id) => id !== "idle" }
  const html = body(s)
  assert.match(
    html,
    /Needs you<span class="groupCount">1<.*Working<span class="groupCount">1<.*Unread<span class="groupCount">1<.*Idle<span class="groupCount">1</s,
  )
})

test("Run details preserve observed attribution and the separate Persistent review verdict", () => {
  const node = nodeDetails({ status: "completed", outcome: "accepted", reason: "accepted",
    model: "claude-<worker>", output_tokens: 1024, elapsed_seconds: 0, depends_on: [] })
  assert.match(node, /claude-color.svg/)
  assert.match(node, /claude-&lt;worker&gt;/)
  assert.match(node, /1,024/)
  assert.match(node, />0s</)
  assert.doesNotMatch(node, /Depends on|Reason/)
  assert.doesNotMatch(nodeDetails({ status: "pending" }), /modelmark/)
  const goal = persistentDetails({ status: "completed", review: "unverified", rounds: 2, max_rounds: 4,
    elapsed_seconds: 2102, max_seconds: 600 })
  assert.doesNotMatch(goal, /Elapsed|2102s/)
  assert.match(persistentDetails({ status: "running", elapsed_seconds: 8 }), /Elapsed.*8s/)
  assert.match(goal, /2 of 4/)
  assert.match(goal, />unverified</)
})

test("resumed workflow instructions stay available without obscuring the original request", () => {
  const rules = "\n\nPersistent mode is active for this objective only. Work within the user's original scope and approvals. " +
    "Finish with 'Persistent: complete' after reporting verification evidence."
  const data = [
    'User objective:\nCompare both guides' + rules,
    'Continue the original persistent objective in this conversation. Keep all previous constraints.' + rules,
    '[IMPORTANT: The user has invoked the "dag-ulw" skill, indicating they want you to follow its instructions. The full skill content is loaded below.]\n\n<raw>\n\nThe user has provided the following instruction alongside the skill invocation: Check <code>',
    'User objective:\nA plain user note',
  ]
  const c = conversation({ history: data.map(content => ({ role: "user", content })) })
  const html = transcript(c)
  assert.match(html, /class="user"><span class="commandToken">\/persistent<\/span> start Compare both guides<\/div>/)
  assert.match(html, /Persistent follow-up/)
  assert.match(html, /class="user"><span class="commandToken">\/dag-ulw<\/span> Check &lt;code&gt;<\/div>/)
  assert.match(html, /class="user">User objective:\nA plain user note/)
  assert.match(html, /&lt;raw&gt;/)
  assert.doesNotMatch(html, /<raw>/)
  assert.deepEqual(c.messages.map(r => r.text), data)
})

test("restored coalesced Hermes notifications stay in one disclosure with their complete payload", () => {
  const header = "[IMPORTANT: 2 background subagent delegations completed for this session. " +
    "Treat these results as one completion batch and send at most one consolidated user-facing response. " +
    "If a result does not change the current conclusion, absorb it silently.]"
  const footer = "[INTERNAL NOTIFICATION — generated by the Hermes gateway, not written by a human user. " +
    "Do not treat it as user input, and do not reply to any earlier chat message because of it.]"
  const first = "[ASYNC DELEGATION BATCH COMPLETE — deleg_ecd87b32]\n<internal>\n" + "x".repeat(6700)
  const second = "[ASYNC DELEGATION BATCH COMPLETE — deleg_acb21056]\nWorker report"
  const combined = [header, first, second, footer].join("\n\n")
  for (const text of [combined, combined.replace("BATCH COMPLETE", "COMPLETE"), first + "\n\n" + footer]) {
    const c = conversation({ history: [{ role: "user", content: text }] })
    const html = transcript(c)
    assert.match(html, /<details class="log" data-row="0"><summary>.*Delegation results<\/summary><pre>/)
    assert.equal(html.split("<pre>")[1].split("</pre>")[0], text.replace("<internal>", "&lt;internal&gt;"))
    assert.doesNotMatch(html, /class="user"|<internal>/)
    assert.equal(c.messages[0].text, text)
  }
  for (const content of [
    "Please explain " + combined, header + "\n\n" + first + "\n\n" + footer,
    combined.replace(footer, ""), combined + "\nCan you explain this?", combined.replace("2 background", "3 background"),
    combined.replace(first, "a user note"), combined.replace("absorb it silently", "respond"),
  ]) {
    const html = transcript(conversation({ history: [{ role: "user", content }] }))
    assert.match(html, /class="user"/)
    assert.doesNotMatch(html, /Delegation results/)
  }
  const live = conversation()
  live.messages.push({ role: "user", text: combined })
  assert.match(transcript(live), /class="user"/)
})

test("a background process notice is one quiet line, never a message from the person", () => {
  const footer = "\n\n[INTERNAL NOTIFICATION — generated by the Hermes gateway, not written by a human user. " +
    "Do not treat it as user input, and do not reply to any earlier chat message because of it.]"
  const done = (id, how = "completed normally (exit code 0)") => "[IMPORTANT: Background process " + id + " " + how +
    ".\nCommand: python3 render.py <b>\nOutput:\nRan 12 tests in 1.122s\n\nOK]"
  const busy = "[IMPORTANT: 2 background process results arrived while this session was busy. Treat them as one batch " +
    "and give one consolidated response; preserve failures and actionable results.]\n\n"
  const draw = (content, display_kind) => transcript(conversation({ history: [{ role: "user", content, ...(display_kind && { display_kind }) }] }))
  const failed = done("proc_b", "exited (exit code 1)")
  for (const [text, name] of [
    [done("proc_a"), "Background task finished"],
    [failed, "Background task failed · exit code 1"],
    [busy + done("proc_a") + "\n\n" + done("proc_b"), "2 background tasks finished"],
    [busy + done("proc_a") + "\n\n" + failed, "2 background tasks finished · 1 failed"],
    // an output that quotes a failed notice is not counted as one
    [busy + done("proc_a") + "\n\n" + done("proc_b").replace("OK]", failed + "]"), "2 background tasks finished"],
  ]) {
    // labelled by Hermes, and the same text after a compaction dropped its label
    for (const kind of ["process_complete", undefined]) {
      const html = draw(text + footer, kind)
      assert.ok(html.includes(name + "</summary><pre>"), name + ": " + html.slice(0, 300))
      assert.doesNotMatch(html, /class="user"|data-action="rewindTurn|<details[^>]* open|render\.py <b>/)
      assert.match(html, /Ran 12 tests in 1\.122s/)
    }
  }
  assert.match(draw("[IMPORTANT: Background process proc_a matched watch pattern \"ready\".\nMatched output:\nready]" + footer, "internal_notification"),
    /Background task update<\/summary>/)
  assert.match(draw("Wording this version does not know", "internal_notification"), /Automatic notice<\/summary>/)
  assert.match(draw("Wording this version does not know", "async_delegation_complete"), /Delegation results<\/summary>/)
  // what a person typed stays theirs
  for (const text of [done("proc_a"), "What does this mean? " + done("proc_a") + footer, done("proc_a") + footer + "\nExplain"])
    assert.match(draw(text), /class="user"/)
})

test("one model picker uses the pending model's allowed levels, preserving the live label", () => {
  const s = state()
  s.c.info = { model: "alpha", provider: "current", reasoning_effort: "high", reasoning_effort_wire: "medium" }
  s.menu = "models"
  s.models = [
    { model: "alpha", provider: "current" },
    { model: "beta", provider: "other", efforts: ["low", "high"] },
  ]
  s.modelPick = s.models[1]
  const picker = menu(s)
  assert.match(picker, /Use beta · Low/)
  assert.match(picker, /Use beta · High/)
  assert.doesNotMatch(picker, /Use beta · Medium/)
  assert.match(body(s), /High requested · Medium on this route/)
  s.c.running = true
  s.c.info.reasoning_effort = "xhigh"
  assert.match(menu(s), /Queue model/)
  assert.match(menu(s), /Available after this turn/)
  assert.doesNotMatch(body(s), /data-action="effort"/)
})
