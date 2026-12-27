import assert from "node:assert/strict"
import test from "node:test"
import { memoryAction, memoryPage } from "../ui/memory.js"

const state = () => ({
  page: "memory", profile: "work", epoch: 0, connected: true, memory: null,
  c: { info: { cwd: "/repo", project: "folder" } },
})
function localData() {
  return {
    settings: {
      values: { memory_enabled: false, user_profile_enabled: true, write_approval: true, recall_mode: "auto" },
      limits: [2200, 1375], revision: "one",
    },
    usage: [{ entries: 2, chars: 24 }, { entries: 1, chars: 13 }],
    graph: {
      project: "sample", scope: "project", total: 2, pending: 1,
      records: [
        { id: "a", summary: "Client uses <Hermes>.", date: "2026-12-23", kind: "fact" },
        { id: "b", summary: "Hermes uses SQLite.", date: "2026-12-22", kind: "fact" },
      ],
      edges: [
        { from: "client", relation: "uses", to: "hermes", record: "a" },
        { from: "hermes", relation: "uses", to: "sqlite", record: "b" },
      ],
    },
  }
}
function driver(s, rpc) {
  return (key, idx = "") => memoryAction(s, key, idx, { rpc, render() {}, notify() {} })
}

test("Memory opens for the selected project before a draft is sent and drills down locally", async () => {
  const s = state()
  const calls = []
  const act = driver(s, (method, params) => {
    calls.push([method, params])
    return localData()
  })
  await act("memoryRefresh")
  assert.deepEqual(calls, [["memory.get", { cwd: "/repo", project: "folder", scope: undefined }]])
  const page = memoryPage(s)
  assert.match(page, /2 approved.*1 awaiting review/)
  assert.match(page, /2 entries · 24 \/ 2200 chars/)
  assert.match(page, /&lt;Hermes&gt;/)
  assert.match(page, /memoryRecord:1/)
  assert.doesNotMatch(page, /<Hermes>/)
  await act("memoryRecord", "1")
  assert.match(memoryPage(s), /Hermes uses SQLite/)
  await act("memoryNext")
  assert.equal(s.memory.index, 0)
  await act("memoryPrev")
  assert.equal(s.memory.index, 1)
  assert.equal(calls.length, 1)
})

test("Only confirmed settings are shown, with the revision returned by Hermes", async () => {
  const s = state()
  s.c.id = "live"
  const calls = []
  const act = driver(s, (method, params) => {
    calls.push([method, params])
    if (method === "memory.get") return localData()
    return { settings: { ...localData().settings, values: { ...s.memory.settings.values, [params.key]: params.value },
      revision: "next" } }
  })
  await act("memoryRefresh")
  await act("memoryToggle", "memory_enabled")
  await act("memoryRecall", "on_demand")
  assert.deepEqual(calls, [
    ["memory.get", { session_id: "live", scope: undefined }],
    ["memory.set", { key: "memory_enabled", value: true, revision: "one" }],
    ["memory.set", { key: "recall_mode", value: "on_demand", revision: "next" }],
  ])
  assert.match(memoryPage(s), /aria-checked="true" data-action="memoryToggle:memory_enabled"/)
  assert.match(memoryPage(s), /memoryRecall:on_demand" aria-pressed="true"/)
  assert.match(memoryPage(s), /Memory graph/)
})

test("An old profile's delayed response cannot repopulate the pane", async () => {
  const s = state()
  let resolve
  const act = driver(s, () => new Promise(done => { resolve = done }))
  const waiting = act("memoryRefresh")
  s.epoch++
  s.memory = null
  resolve(localData())
  await waiting
  assert.equal(s.memory, null)
  assert.doesNotMatch(memoryPage(s), /SQLite/)
})

test("An empty graph has guidance and never presents a pending item as a connected memory", async () => {
  const s = state()
  const data = localData()
  data.graph.records = []
  data.graph.edges = []
  data.graph.total = 0
  await driver(s, () => data)("memoryRefresh")
  const html = memoryPage(s)
  assert.match(html, /No approved memories/)
  assert.match(html, /1 awaiting review/)
  assert.doesNotMatch(html, /memNode/)
})

test("Memory starts at the largest neighborhood and keeps nodes still when exploring it", async () => {
  const s = state()
  const data = localData()
  data.graph.records.unshift({ id: "c", summary: "UI uses CSS.", date: "2026-12-24", kind: "fact" })
  data.graph.edges.unshift({ from: "ui", relation: "uses", to: "css", record: "c" })
  const act = driver(s, () => data)
  await act("memoryRefresh")
  assert.equal(s.memory.index, 1)
  const positions = () => [...memoryPage(s).matchAll(/memoryRecord:(\d+)/g)].map(m => m[1])
  assert.deepEqual(positions(), ["1", "2"])
  await act("memoryRecord", "2")
  assert.deepEqual(positions(), ["1", "2"])
  assert.match(memoryPage(s), /Hermes uses SQLite/)
})
