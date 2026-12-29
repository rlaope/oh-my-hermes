import assert from "node:assert/strict"
import test from "node:test"
import { refreshClocks, todoTime } from "../ui/activityClock.js"
import { taskView } from "../ui/render.js"

const view = (todos, flags) => taskView({ tasks: { todos }, running: true, ...flags })
const done = (start, end) => ({ content: "Check", status: "completed", started_at: start, completed_at: end })
const cancelled = { content: "Skipped", status: "cancelled" }

test("Todo shows wall time once for overlapping tasks, with measured times on the right", () => {
  const html = view([done(1000, 1040), done(1008, 1065), cancelled])
  assert.match(html, /2 \/ 2/)
  assert.match(html, /All done · <time datetime="PT65S">1m 5s/)
  assert.match(html, /<progress .*max="2" value="2"/)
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
  for (const flags of [{ gap: true }, { readOnly: true }, { running: false }])
    assert.doesNotMatch(view(rows, flags), /data-todo-start/)
})

test("Missing or invalid times leave the status intact without an invented duration", () => {
  const html = view([done(100, 101), done(undefined, 200)])
  assert.match(html, /All done<progress/)
  assert.match(html, />Done<\/span>/)
  assert.match(todoTime(100, 100.5), /&lt;1s/)
  for (const [a,b] of [[0,10], [1,0], [1,NaN], [100,99], [1,111], ["4",5], [Infinity,3]])
    assert.equal(todoTime(a, b, false, 110000), "")
  assert.equal(todoTime(201, null, true, 200000), "")
})
