import test from "node:test"
import assert from "node:assert/strict"
import { createInbox, sessionGroup } from "../ui/inbox.js"
import { conversation, observe } from "../ui/state.js"

function memory() {
  const data = new Map()
  return { getItem: (key) => data.get(key), setItem: (key, value) => data.set(key, value) }
}

test("first import and older pages start read, only activity metadata is persisted", () => {
  const storage = memory()
  const inbox = createInbox("local", storage)
  inbox.sync([{ id: "a", updated: 10, title: "secret title", preview: "secret message" }])
  inbox.sync([{ id: "b", updated: 9, message_count: 2 }])
  assert.equal(inbox.unread("a"), false)
  assert.equal(inbox.unread("b"), false)
  assert.doesNotMatch(storage.getItem("omh.desktop.inbox.v1.local"), /secret/)
})

test("a background completion survives a restart and only reading that profile clears it", () => {
  const storage = memory()
  const inbox = createInbox("work", storage)
  inbox.complete("job", false)
  inbox.sync([{ id: "job", updated: 10 }], "other")
  const reopened = createInbox("work", storage)
  assert.equal(reopened.unread("job"), true)
  assert.equal(createInbox("personal", storage).unread("job"), false)
  reopened.read("job")
  assert.equal(createInbox("work", storage).unread("job"), false)
})

test("a visible completion stays read when its delayed list update arrives", () => {
  const inbox = createInbox("work", memory())
  const before = Date.now() / 1000 - 30
  inbox.sync([{ id: "here", updated: before, message_count: 1 }])
  inbox.complete("here", true)
  inbox.sync([{ id: "here", updated: before + 1, message_count: 2 }], "next")
  assert.equal(inbox.unread("here"), false)
  inbox.complete("here", false)
  assert.equal(inbox.unread("here"), true)
  inbox.sync([{ id: "here" }], "here")
  assert.equal(inbox.unread("here"), false)
})

test("list updates restore missed activity, ignoring renames and stale replies", () => {
  const storage = memory()
  createInbox("work", storage).sync([{ id: "job", updated: 12, message_count: 3 }])
  const inbox = createInbox("work", storage)
  inbox.sync([{ id: "job", updated: 13, message_count: 3 }])
  assert.equal(inbox.unread("job"), false)
  inbox.sync([{ id: "job", updated: 14, message_count: 4 }])
  inbox.sync([{ id: "job", updated: 12, message_count: 3 }])
  assert.equal(inbox.unread("job"), true)
  inbox.sync([{ id: "job", updated: 14, message_count: 4 }], "job")
  assert.equal(inbox.unread("job"), false)
})

test("offline transcript handles are transient and do not pollute online read marks", () => {
  const storage = memory()
  const inbox = createInbox("work", storage)
  inbox.complete("live", false)
  const transient = "history-" + "a".repeat(32)
  inbox.sync([{ id: transient, updated: 99 }])
  inbox.read(transient)
  assert.doesNotMatch(storage.getItem("omh.desktop.inbox.v1.work"), /history-/)
  assert.equal(createInbox("work", storage).unread("live"), true)
})

test("missing IDs and unavailable storage cannot interrupt live activity", () => {
  const inbox = createInbox("work", {
    getItem: () => "bad json",
    setItem() {
      throw Error("quota")
    },
  })
  inbox.read()
  inbox.complete("", false)
  inbox.complete("active", false)
  assert.equal(inbox.unread(""), false)
  assert.equal(inbox.unread("active"), true)
})

test("gateway and live session status take precedence over unread", () => {
  const inbox = createInbox("work", memory())
  const row = { id: "a" }
  const live = { stored: "a", running: false, decisions: [] }
  assert.equal(sessionGroup(row, live, inbox), "Idle")
  inbox.complete("a", false)
  assert.equal(sessionGroup(row, undefined, inbox), "Unread")
  assert.equal(sessionGroup({ ...row, running: true }, live, inbox), "Working")
  assert.equal(sessionGroup(row, { ...live, running: true }, inbox), "Working")
  assert.equal(sessionGroup({ ...row, status: "waiting" }, live, inbox), "Needs you")
  assert.equal(sessionGroup(row, { running: true, decisions: [{}] }, inbox), "Needs you")
})

test("constant creation dates still detect new messages after restart", () => {
  const storage = memory()
  const inbox = createInbox("work", storage)
  const session = { id: "pin", updated: 12, message_count: 3 }
  inbox.sync([session])
  inbox.complete("pin", true)
  inbox.sync([{ ...session, message_count: 4 }], "other")
  assert.equal(inbox.unread("pin"), false)
  const reopened = createInbox("work", storage)
  reopened.sync([{ ...session, message_count: 6 }])
  assert.equal(reopened.unread("pin"), true)
})

test("live child work survives the parent turn and yields to a pending decision", () => {
  const row = { id: "dag" }
  const inbox = createInbox("work", memory())
  const live = conversation({ session_id: row.id })
  const nodes = [{ status: "pending" }, { status: "running" }]
  observe(live, "message.start", {})
  observe(live, "tasks.updated", { dag: { status: "running", nodes } })
  observe(live, "message.complete", {})
  inbox.complete(row.id, false)
  assert.equal(sessionGroup(row, live, inbox), "Working")
  observe(live, "decision", { request_id: "approval" })
  assert.equal(sessionGroup(row, live, inbox), "Needs you")
  observe(live, "decision.resolved", { request_id: "approval" })
  observe(live, "tasks.updated", { dag: { status: "running", nodes: [{ status: "completed" }] } })
  assert.equal(sessionGroup(row, live, inbox), "Unread")
})

test("historical and paused DAG snapshots cannot advertise running work", () => {
  const tasks = { dag: { status: "running", nodes: [{ status: "running" }] } }
  const row = { id: "dag", tasks }
  assert.equal(sessionGroup(row, undefined, null), "Idle")
  for (const flags of [{ readOnly: true }, { gap: true }])
    assert.equal(sessionGroup(row, { tasks, ...flags }, null), "Idle")
  for (const status of ["paused", "failed", "completed", "blocked"]) {
    const dag = { ...tasks.dag, status }
    assert.equal(sessionGroup(row, { tasks: { dag } }, null), "Idle")
  }
})

test("only a running Persistent goal keeps the session working between turns", () => {
  const row = { id: "goal" }
  const live = conversation({ session_id: row.id })
  for (const status of ["armed", "running", "paused", "running", "completed"]) {
    observe(live, "tasks.updated", { persistent: { status } })
    assert.equal(sessionGroup(row, live, null), status === "running" ? "Working" : "Idle")
  }
})
