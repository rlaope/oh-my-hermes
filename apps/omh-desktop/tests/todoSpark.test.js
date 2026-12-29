import test from "node:test"
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { conversation, observe } from "../ui/state.js"
import { taskView } from "../ui/render.js"
import { body } from "../ui/views.js"

const step = (id, status) => ({ id, content: "Step " + id, status })
const active = step("b", "in_progress")
const first = step("a", "completed")
const last = step("b", "completed")
const update = (c, todos, rest = {}) => observe(c, "tasks.updated", { todos, ...rest })
const start = (todos = [first, active]) => {
  const c = conversation({ session_id: "test" })
  observe(c, "message.start", { turn_id: "t" })
  update(c, todos)
  return c
}

test("a running Todo spark stays by the title and preserves its phase across repaints", t => {
  let now = 2500
  t.mock.method(performance, "now", () => now)
  const c = start()
  const html = taskView(c)
  assert.match(html, /class="todoTitle">Todo<span aria-hidden="true" class="todoSpark" style="--todo-delay:-100ms">/)
  assert.equal(html.match(/todoSpark/g).length, 1)
  assert.match(html, /class="tcount">1 \/ 2/)
  now += 180
  update(c, [active, first], { dag: { nodes: [] } })
  assert.match(taskView(c), /--todo-delay:-280ms/)
  for (const status of ["pending", "blocked", "cancelled"])
    assert.doesNotMatch(taskView(start([step("a", status)])), /todoSpark/)
})

test("only the final checkmark pops once, surviving the turn end and duplicate task snapshots", t => {
  let now = 6000
  t.mock.method(performance, "now", () => now)
  const c = start([step("a", "in_progress"), step("b", "pending")])
  update(c, [first, active])
  assert.doesNotMatch(taskView(c), /todoSpark done/)
  update(c, [last, first])
  assert.match(taskView(c), /class="todoSpark done" style="--todo-delay:-0ms"/)
  observe(c, "message.complete", { turn_id: "t", text: "Done" })
  now += 500
  update(c, [{ ...first }, { ...last }], { dag: { status: "done", nodes: [] } })
  assert.match(taskView(c), /class="todoSpark done" style="--todo-delay:-500ms"/)
  now += 250
  assert.doesNotMatch(taskView(c), /todoSpark/)
  update(c, [first, last])
  assert.doesNotMatch(taskView(c), /todoSpark/)
})

test("dropping, cancelling or replacing work cannot count as finishing it", () => {
  for (const todos of [
    [], [first], [first, step("b", "cancelled")], [first, step("x", "completed")],
    [first, { ...last, content: "Reused id" }], [first, { ...last, parent: "a" }], [first, first],
    [first, last, step("c", "completed")], [step("a", "cancelled"), last],
  ]) {
    const c = start()
    update(c, todos)
    assert.doesNotMatch(taskView(c), /todoSpark/)
  }
  const cancelled = step("a", "cancelled")
  const c = start([cancelled, active])
  update(c, [cancelled, last])
  assert.match(taskView(c), /todoSpark done/)
})

test("a delayed final update can finish the same active list after the reply", t => {
  let now = 100
  t.mock.method(performance, "now", () => now)
  const c = start()
  observe(c, "message.complete", { turn_id: "t", text: "Done" })
  assert.doesNotMatch(taskView(c), /todoSpark/)
  now += 900
  update(c, [{ ...first }, { ...active }], { dag: { status: "done", nodes: [] } })
  now += 1100
  update(c, [first, last])
  assert.match(taskView(c), /todoSpark done/)
  now += 750
  assert.doesNotMatch(taskView(c), /todoSpark/)
})

test("a late snapshot cannot celebrate stale, replaced, cancelled or unobserved work", t => {
  let now = 1000
  t.mock.method(performance, "now", () => now)
  for (const invalidate of [
    c => { now += 2300 },
    c => update(c, [first, step("b", "cancelled")]),
    c => update(c, [first, step("c", "in_progress")]),
    c => update(c, [], { replay: true }),
    c => { c.tasks = { todos: [first, active] } }, // tasks.get on reopening
    c => observe(c, "error", {}),
  ]) {
    const c = start()
    observe(c, "message.complete", { turn_id: "t" })
    invalidate(c)
    update(c, [first, last])
    assert.doesNotMatch(taskView(c), /todoSpark/)
  }
  const c = start()
  assert.equal(update(c, [first, last], { turn_id: "older" }), false)
  assert.match(taskView(c), /class="todoSpark"/)
  const history = conversation({ tasks: { todos: [first, active] } })
  observe(history, "message.complete", { turn_id: "old" })
  update(history, [first, last])
  assert.doesNotMatch(taskView(history), /todoSpark/)
})

test("history, restored work and a new or interrupted turn never replay a completion", () => {
  const c = start([active])
  update(c, [last])
  const restored = conversation({ session_id: "test", tasks: c.tasks })
  assert.doesNotMatch(taskView(restored), /todoSpark/)
  for (const event of ["message.start", "error", "message.complete"]) {
    const current = start([active])
    update(current, [last])
    observe(current, event, event === "message.start" ? { turn_id: "next" } : { status: "cancelled" })
    assert.doesNotMatch(taskView(current), /todoSpark/)
  }
  const replay = conversation({ info: { running: true }, tasks: { todos: [active] } })
  update(replay, [last])
  assert.doesNotMatch(taskView(replay), /todoSpark/)
  for (const flags of [{ replay: true }, { replayed: true }, { persistent: { status: "paused" } }]) {
    const current = start([active])
    update(current, [last], flags)
    assert.doesNotMatch(taskView(current), /todoSpark/)
  }
})

test("task effects follow particle settings and stop on approval, pause, disconnection or reduced motion", () => {
  const c = start()
  const s = { connected: true, c, profile: "personal", open: [], sessions: [] }
  assert.match(body(s), /todoSpark/)
  for (const flags of [{ snow: false }, { restoring: true }, { offline: true }])
    assert.doesNotMatch(body({ ...s, ...flags }), /todoSpark/)
  for (const flags of [{ running: false }, { readOnly: true }, { gap: true }, { decisions: [{}] }, { paused: true }]) {
    const waiting = Object.assign(start(), flags)
    assert.doesNotMatch(taskView(waiting), /todoSpark/)
    update(waiting, [first, last])
    assert.doesNotMatch(taskView(waiting), /todoSpark/)
  }
  update(c, [first, last])
  assert.doesNotMatch(body({ ...s, snow: false }), /todoSpark/)
  const css = readFileSync(new URL("../ui/readability.css", import.meta.url), "utf8")
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)\s*{\s*\.todoSpark\s*{\s*display: none/)
  assert.match(css, /\.presencePaused \.todoSpark i\s*{\s*animation-play-state: paused/)
  assert.match(css, /todoPop 750ms/)
})
