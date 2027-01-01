import assert from "node:assert/strict"
import test from "node:test"
import { refreshClocks, todoTime } from "../ui/activityClock.js"
import { icon, spin } from "../ui/art.js"
import { taskView } from "../ui/render.js"

const view = (todos, flags) => taskView({ tasks: { todos }, running: true, ...flags })
const done = (start, end) => ({ content: "Check", status: "completed", started_at: start, completed_at: end })
const cancelled = { content: "Skipped", status: "cancelled" }

test("Todo shows wall time once for overlapping tasks, auto-collapses when all done, and shows measured times when expanded", () => {
  const todos = [done(1000, 1040), done(1008, 1065), cancelled]
  const compact = view(todos)
  assert.match(compact, /todoCompact/)
  assert.match(compact, /2 \/ 2/)
  assert.match(compact, /All done · <time datetime="PT65S">1m 5s/)
  assert.match(compact, /<progress .*max="2" value="2"/)
  assert.doesNotMatch(compact, /role="listitem"/)
  const html = view(todos, { todoOpen: true })
  assert.doesNotMatch(html, /todoCompact/)
  assert.match(html, /40s<\/time>/)
  assert.match(html, /57s<\/time>/)
  assert.doesNotMatch(html, /0 in progress|data-todo-start/)
  assert.match(view([cancelled]), /Cancelled/)
  assert.doesNotMatch(view([cancelled]), /All done|0 \/ 0|<progress/)
})

test("Todo clocks use a shared refresh and never make a restored or disconnected row tick", t => {
  t.mock.method(Date, "now", () => 123000)
  const rows = [
    { content: "Check timing", status: "in_progress", started_at: 62 },
    { content: "Review", status: "blocked", reason: "Waiting <input>" },
    { content: "Verify", status: "pending" },
  ]
  const html = view(rows)
  assert.match(html, /data-todo-start="62000">1m 1s/)
  assert.match(html, /3 left · 1 blocked/)
  assert.match(html, /Waiting &lt;input&gt;/)
  assert.match(html, />Pending</)
  const node = { dataset: { todoStart: "60000" } }
  refreshClocks({ querySelectorAll: selector => selector.includes("[data-todo-start]") ? [node] : [] })
  assert.equal(node.textContent, "1m 3s")
  for (const flags of [{ gap: true }, { readOnly: true }, { running: false }]) {
    const restored = view(rows, flags)
    assert.doesNotMatch(restored, /data-todo-start/)
    assert.match(restored, /stationary/)
    assert.match(restored, />In progress</)
  }
})

test("Missing or invalid times leave the status intact without an invented duration", () => {
  const html = view([done(100, 101), done(undefined, 200)], { todoOpen: true })
  assert.match(html, /All done<progress/)
  assert.match(html, />Done<\/span>/)
  assert.match(todoTime(100, 100.5), /&lt;1s/)
  for (const [a,b] of [[0,10], [1,0], [1,NaN], [100,99], [1,111], ["4",5], [Infinity,3]])
    assert.equal(todoTime(a, b, false, 110000), "")
  assert.equal(todoTime(201, null, true, 200000), "")
})

test("Todo distinguishes completed, active and pending tasks without hiding elapsed statuses", t => {
  t.mock.method(Date, "now", () => 123000)
  const html = view([
    { ...done(10, 20), content: "Read <notes>" },
    { content: "Write", status: "in_progress", started_at: 80, parent: "a" },
    { content: "Verify", status: "pending" },
  ])
  const [, completed, current, pending] = html.split('role="listitem"')
  assert.ok(completed.includes(icon("done")))
  assert.match(completed, /Read &lt;notes&gt;/)
  assert.match(completed, /Done\s*<\/span>.*>10s<\/time>/)
  assert.doesNotMatch(completed, /<(?:s|del|strike)>|class="orbit"/)
  assert.ok(current.includes(spin))
  assert.equal(current.match(/<i><\/i>/g).length, 4)
  assert.match(current, /nested/)
  assert.doesNotMatch(current, /stationary/)
  assert.match(current, /In progress\s*<\/span>.*>43s<\/time>/)
  assert.match(pending, /emptytick/)
  assert.match(pending, />Pending</)
  assert.doesNotMatch(pending, /class="orbit"|<time/)
})

test("Todo transitions reset manual fold so completion auto-collapses and new work auto-expands", async () => {
  const { conversation, observe } = await import("../ui/state.js")
  const c = conversation({ session_id: "s1" })
  observe(c, "tasks.updated", { todos: [{ content: "Step 1", status: "in_progress" }] })
  assert.doesNotMatch(taskView(c), /todoCompact/)
  c.todoOpen = false
  assert.match(taskView(c), /todoCompact/)
  observe(c, "tasks.updated", { todos: [{ content: "Step 1", status: "completed" }] })
  assert.equal(c.todoOpen, undefined)
  assert.match(taskView(c), /todoCompact/)
  c.todoOpen = true
  assert.doesNotMatch(taskView(c), /todoCompact/)
  observe(c, "tasks.updated", { todos: [{ content: "Step 1", status: "completed" }, { content: "Step 2", status: "in_progress" }] })
  assert.equal(c.todoOpen, undefined)
  assert.doesNotMatch(taskView(c), /todoCompact/)
})
