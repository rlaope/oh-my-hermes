import { test } from "node:test"
import assert from "node:assert/strict"
import { conversation, observe } from "../ui/state.js"
import { taskView } from "../ui/render.js"
import { beginPrompt } from "../ui/turnJournal.js"
import { LEAVE, REST, dockOpen, showTasks, syncDock, toggleTasks } from "../ui/taskDock.js"

const done = [{ id: "a", content: "Write notes", status: "completed" }, { id: "b", content: "Old idea", status: "cancelled" }]
const open = [{ id: "c", content: "Next job", status: "in_progress" }]

// A conversation that has just finished its list, still inside the turn.
function finishing() {
  const c = conversation({ session_id: "s1" })
  observe(c, "message.start", { admission_id: "one" })
  observe(c, "tasks.updated", { todos: [{ ...done[0], status: "in_progress" }, done[1]] })
  syncDock(c, false, 0)
  observe(c, "tasks.updated", { todos: done })
  return c
}
function finished() {
  const c = finishing()
  observe(c, "message.complete", { admission_id: "one", text: "ok" })
  return c
}

test("a finished list stays during its turn, rests, then leaves by itself", () => {
  const c = finishing()
  assert.equal(syncDock(c, false, 1000), 0)
  assert.match(taskView(c), /todoCompact/)
  observe(c, "message.complete", { admission_id: "one", text: "ok" })
  assert.equal(syncDock(c, false, 1000), REST)
  assert.equal(syncDock(c, false, 1000 + REST - 1), 1, "another paint must not restart the wait")
  assert.doesNotMatch(taskView(c), /leaving/)
  assert.equal(syncDock(c, false, 1000 + REST), LEAVE)
  assert.match(taskView(c), /leaving/)
  assert.equal(syncDock(c, false, 1000 + REST + LEAVE), 0)
  assert.equal(taskView(c), "")
  assert.equal(c.tasks.todos.length, 2, "the record itself is kept")
})

test("the next prompt dismisses a finished list, also when the user had opened it", () => {
  for (const start of [c => beginPrompt(c, "next", false), c => observe(c, "message.start", { admission_id: "two" })]) {
    const c = finished()
    c.todoOpen = true
    assert.equal(syncDock(c, false, 0), 0, "a list being read has no timer")
    assert.equal(dockOpen(c), true)
    start(c)
    assert.match(taskView(c), /leaving/)
    syncDock(c, false, Date.now() + LEAVE)
    assert.equal(taskView(c), "")
    // The adapter repeats the same list on its next refresh.
    observe(c, "tasks.updated", { todos: done.map(t => ({ ...t })) })
    syncDock(c, false, Date.now() + LEAVE)
    assert.equal(taskView(c), "")
    observe(c, "tasks.updated", { todos: open })
    syncDock(c)
    assert.match(taskView(c), /Next job/)
  }
})

test("unfinished work never leaves", () => {
  for (const tasks of [
    { todos: open }, { todos: [done[0], { id: "x", content: "Stuck", status: "blocked" }] },
    { todos: done, dag: { status: "running", nodes: [] } }, { todos: done, dag: { status: "blocked", nodes: [] } },
    { dag: { status: "blocked", nodes: [] } },
  ]) {
    const c = conversation({ session_id: "s1", tasks })
    assert.equal(syncDock(c, false, 0), 0)
    beginPrompt(c, "next", false)
    assert.equal(syncDock(c, false, 1e15), 0)
    assert.notEqual(taskView(c), "")
  }
})

test("a reopened conversation starts without finished work and the button restores it", () => {
  const c = conversation({ session_id: "s1", tasks: { todos: done } })
  syncDock(c)
  assert.equal(taskView(c), "")
  toggleTasks(c)
  assert.equal(syncDock(c, false, 0), 0)
  assert.match(taskView(c), /Write notes/)
  toggleTasks(c)
  assert.equal(taskView(c), "")
  showTasks(c)
  assert.match(taskView(c), /Write notes/)
})

test("folding a list away by hand does not hide the next one", () => {
  const c = conversation({ session_id: "s1" })
  observe(c, "tasks.updated", { todos: open })
  syncDock(c)
  toggleTasks(c)
  assert.equal(taskView(c), "")
  observe(c, "tasks.updated", { todos: open.map(t => ({ ...t, status: "completed" })) })
  syncDock(c)
  assert.equal(taskView(c), "")
  beginPrompt(c, "next", false)
  observe(c, "tasks.updated", { todos: [{ id: "d", content: "Later job", status: "pending" }] })
  syncDock(c)
  assert.match(taskView(c), /Later job/)
})

test("the pointer, a question and a new turn hold the panel", () => {
  const c = finished()
  syncDock(c, false, 0)
  assert.equal(syncDock(c, true, REST), REST)
  c.decisions.push({ request_id: "q" })
  assert.equal(syncDock(c, false, 3 * REST), 0)
  c.decisions = []
  assert.equal(syncDock(c, false, 3 * REST), REST)
})

test("an unopened DAG result waits for the next prompt", () => {
  const c = finished()
  c.tasks = { todos: done, dag: { status: "completed", nodes: [{ id: "n", title: "Node", status: "completed" }] } }
  c.tab = "dag"
  assert.equal(syncDock(c, false, 0), 0)
  assert.equal(dockOpen(c), true)
  beginPrompt(c, "next", false)
  syncDock(c, false, Date.now() + LEAVE)
  assert.equal(taskView(c), "")
})

test("an ended DAG of any outcome does not pin later finished lists", () => {
  for (const status of ["completed", "cancelled", "failed"]) {
    const c = finished()
    c.tasks = { todos: done, dag: { status, nodes: [] } }
    assert.equal(syncDock(c, false, 0), status === "failed" ? 0 : REST)
    beginPrompt(c, "next", false)
    syncDock(c, false, Date.now() + LEAVE)
    assert.equal(taskView(c), "", status)
  }
})

test("a lost connection keeps the decision and never hides the next list", () => {
  const c = finished()
  beginPrompt(c, "next", false)
  syncDock(c, false, Date.now() + LEAVE)
  Object.assign(c, { gap: true, tasks: {} })
  syncDock(c)
  Object.assign(c, { gap: false, running: true, tasks: { todos: done } })
  syncDock(c)
  assert.equal(taskView(c), "")
  Object.assign(c, { collapsed: true, dock: "gone" })
  beginPrompt(c, "again", false)
  observe(c, "tasks.updated", { todos: open })
  syncDock(c)
  assert.match(taskView(c), /Next job/)
})

test("a list that starts and ends in a background tab is shown on return", () => {
  const c = finished()
  c.dock = "gone"
  observe(c, "message.start", { admission_id: "two" })
  observe(c, "tasks.updated", { todos: open })
  observe(c, "tasks.updated", { todos: open.map(t => ({ ...t, status: "completed" })) })
  observe(c, "message.complete", { admission_id: "two", text: "ok" })
  assert.equal(syncDock(c, false, 0), REST)
  assert.match(taskView(c), /todoCompact/)
})
