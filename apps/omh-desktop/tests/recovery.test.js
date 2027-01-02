import assert from "node:assert/strict"
import test from "node:test"
import { conversation } from "../ui/state.js"
import { rememberTabs, reopenTabs, restoreSessions, retryDelay, toggleDrafts } from "../ui/recovery.js"

function fixture() {
  const values = new Map()
  const storage = {
    getItem: key => values.get(key), setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  }
  const c = conversation({ session_id: "handle", stored_id: "saved", info: { yolo: true },
    history: [{ role: "assistant", content: "private reply" }] })
  Object.assign(c, { draft: "work in progress", files: ["/tmp/upload"], nextYolo: true })
  const s = { connected: true, profileKey: "one", c, open: [c], tabs: [conversation(), c],
    closedTabs: [], defaults: { model: "test" } }
  return { s, storage, values }
}
test("restart restores only stable tabs and explicit local drafts, per profile", () => {
  const { s, storage, values } = fixture()
  rememberTabs(s, storage)
  assert.doesNotMatch([...values.values()].join(""), /handle|work in progress|private|upload|yolo/i)
  const fresh = { ...s, tabs: [] }
  reopenTabs(fresh, storage)
  assert.equal(fresh.c.stored, "saved")
  assert.equal(fresh.tabs[1], fresh.c)
  assert.equal(fresh.c.draft, "")
  toggleDrafts(s, storage)
  reopenTabs(fresh, storage)
  assert.equal(fresh.c.draft, "work in progress")
  assert.deepEqual(fresh.c.files, [])
  assert.equal(fresh.c.nextYolo, false)
  assert.equal(fresh.c.gap, true)
  const other = { ...fresh, tabs: [], profileKey: "other" }
  reopenTabs(other, storage)
  assert.equal(other.tabs.length, 0)
  toggleDrafts(s, storage)
  assert.doesNotMatch([...values.values()].join(""), /progress/)
})

test("reconnect verifies inventory, restores pending state from Hermes and never sends a turn", async () => {
  const { s } = fixture()
  s.c.decisions.push({request_id:"stale"})
  const calls = []
  const rpc = async (method, params) => {
    calls.push(method)
    if (method === "session.list") return params.page ?
      { sessions: [{ id:"saved", resumable: true }] } : { sessions: [], next_page:"p2" }
    assert.deepEqual(params, {session_id:"saved"})
    return {session_id:"new", info:{ running:true }, history:[{role:"user",content:"sent"}]}
  }
  const hydrated = []
  assert.equal(await restoreSessions(s, rpc, c => hydrated.push(c.id), () => true), 0)
  assert.deepEqual(calls, ["session.list", "session.list", "session.resume"])
  assert.deepEqual(hydrated, ["new"])
  assert.equal(s.c.id, "new")
  assert.equal(s.c.running, true)
  assert.equal(s.c.messages[0].text,"sent")
  assert.deepEqual(s.c.decisions, [])
  assert.deepEqual(s.c.files, ["/tmp/upload"])
  assert.equal(s.c.draft,"work in progress")
  assert.equal(s.c.nextYolo,false)
})

test("reconnect keeps a dismissed task panel dismissed", async () => {
  const { s } = fixture()
  s.c.dock = "gone"
  const tasks = { todos: [{ id: "a", content: "Old work", status: "completed" }] }
  await restoreSessions(s, async method => method === "session.list" ?
    { sessions: [{ id: "saved", resumable: true }] } :
    { session_id: "new", info: { running: true }, tasks }, () => {}, () => true)
  assert.equal(s.c.id, "new")
  assert.equal(s.c.dock, "gone")
})

test("missing IDs stay blocked without creating sessions, granting permissions or retrying writes", async () => {
  const { s } = fixture()
  const list = async method => { assert.equal(method,"session.list"); return { sessions:[] } }
  assert.equal(await restoreSessions(s, list, assert.fail, () => true), 1)
  assert.equal(s.c.id, undefined)
  assert.equal(s.c.gap, true)
  assert.equal(s.c.draft, "work in progress")
  assert.deepEqual([0,1,2,10,100].map(retryDelay),[600,1200,2400,30000,30000])
})

test("late profile results are ignored and read-only rows never gain resume authority", async () => {
  const { s } = fixture()
  const rpc = async method => {
    if (method === "session.list") return { sessions:[{id:"saved",resumable:false}] }
    assert.equal(method, "session.transcript")
    return { history: [] }
  }
  await restoreSessions(s, rpc, assert.fail, () => false)
  assert.equal(s.c.id, "handle")
  await restoreSessions(s, rpc, assert.fail, () => true)
  assert.equal(s.c.readOnly, true)
})

test("failed draft writes report failure and retry without destroying the last saved copy", () => {
  const { s, storage, values } = fixture()
  toggleDrafts(s, storage)
  const before = new Map(values)
  s.c.draft = "the next draft"
  const full = { ...storage, setItem: () => { throw Error("quota") } }
  assert.equal(rememberTabs(s, full), false)
  assert.deepEqual(values, before)
  rememberTabs(s, storage)
  reopenTabs(s, storage)
  assert.equal(s.c.draft, "the next draft")
})

test("reconnect keeps a closed chat with background work without resubmitting it", async () => {
  const { s } = fixture()
  const live = s.c
  live.files = []
  live.draft = ""
  live.tasks = { background: [{ kanban_status: "running" }] }
  s.tabs.pop()
  s.c = s.tabs[0]
  const methods = []
  await restoreSessions(s, async method => {
    methods.push(method)
    return method === "session.list" ? {sessions:[{id:"saved"}]} : {session_id:"new"}
  }, () => {}, () => true)
  assert.deepEqual(methods, ["session.list", "session.resume"])
  assert.equal(s.open[0], live)
  assert.equal(live.id, "new")
})
