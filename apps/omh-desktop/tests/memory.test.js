import assert from "node:assert/strict"
import test from "node:test"
import { filterMemory, memoryAction, memoryPage } from "../ui/memory.js"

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

test("Profile files are opt-in and local with inert notes, filtering, source and refresh", async () => {
  const s = state()
  const calls = []
  const file = { state: "ready", text: "# First\n**Keep** `this`\n§\n<img src=x> [example](https://example.org)",
    usage: { entries: 2, chars: 66 } }
  const act = driver(s, (method, params) => {
    calls.push([method, params])
    return method === "memory.get" ? localData() : file
  })
  await act("memoryRefresh")
  assert.match(memoryPage(s), /memoryFile:MEMORY.md.*memoryFile:USER.md/)
  await act("memoryFile", "../config.yaml")
  assert.equal(calls.length, 1)
  await act("memoryFile", "MEMORY.md")
  assert.deepEqual(calls[1], ["memory.file", { name: "MEMORY.md" }])
  assert.match(memoryPage(s), /Read only.*<strong>First<\/strong>.*<strong>Keep<\/strong> <code>this<\/code>.*&lt;img/s)
  assert.doesNotMatch(memoryPage(s), /<img|data-action="url"|memoryToggle:/)
  const results = { innerHTML: "" }
  filterMemory(s, "kEEp", results)
  assert.match(results.innerHTML, /First/)
  assert.doesNotMatch(memoryPage(s), /example.org/)
  filterMemory(s, '" onclick="', results)
  assert.match(memoryPage(s), /No matching entries/)
  assert.doesNotMatch(memoryPage(s), /" onclick="/)
  await act("memoryMode", "source")
  assert.match(memoryPage(s), /# First.*§.*&lt;img/s)
  assert.equal(calls.length, 2)
  file.text = "Updated on disk"
  await act("memoryRefresh")
  assert.match(memoryPage(s), /Updated on disk/)
  assert.deepEqual(calls[2], calls[1])
  await act("memoryClose")
  assert.doesNotMatch(JSON.stringify(s.memory), /Updated on disk|example.org/)
  assert.match(memoryPage(s), /Memory graph/)
})

test("Switching file or profile discards stale reads and keeps connection diagnostics private", async () => {
  const s = state()
  s.memory = localData()
  const pending = []
  const act = driver(s, () => new Promise((resolve, reject) => pending.push({ resolve, reject })))
  const first = act("memoryFile", "MEMORY.md")
  assert.match(memoryPage(s), /Reading MEMORY.md/)
  const second = act("memoryFile", "USER.md")
  pending[1].resolve({ state: "missing", usage: { entries: 0, chars: 0 } })
  pending[0].resolve({ state: "ready", text: "stale text" })
  await Promise.all([first, second])
  assert.match(memoryPage(s), /USER.md has not been created/)
  assert.doesNotMatch(JSON.stringify(s.memory), /stale text/)
  const read = act("memoryRefresh")
  pending[2].reject(new Error("private path"))
  await read
  assert.match(memoryPage(s), /Cannot read USER.md/)
  assert.doesNotMatch(memoryPage(s), /private path/)
  const empty = act("memoryRefresh")
  pending[3].resolve({ state: "empty", text: "", usage: { entries: 0, chars: 0 } })
  await empty
  assert.match(memoryPage(s), /USER.md is empty/)
  const late = act("memoryRefresh")
  s.profile = "other"
  s.epoch++
  s.memory = null
  pending[4].resolve({ state: "ready", text: "previous profile" })
  await late
  assert.equal(s.memory, null)
})

test("History is opt in, compares inert file text, and confirms one exact version", async () => {
  const s = state()
  const calls = []
  const act = driver(s, (method, params) => {
    calls.push([method, params])
    if (method === "memory.get") return localData()
    if (method === "memory.file") return { state: "missing" }
    if (method === "memory.history") return { versions: [{ id: "old", saved: 1700000000000, current: false }] }
    if (method === "memory.compare") return {
      revision: "seen", missing: true, identical: false, rows: [["insert", "", "<img src=x>code"]],
    }
    if (method === "memory.restore") return { restored: true }
    throw Error(method)
  })
  await act("memoryRefresh")
  await act("memoryFile", "USER.md")
  assert.deepEqual(calls.map(c => c[0]), ["memory.get", "memory.file"])
  assert.match(memoryPage(s), /memoryHistory/)
  await act("memoryHistory")
  assert.match(memoryPage(s), /20 local versions.*memoryCompare:0/s)
  await act("memoryCompare", "0")
  assert.match(memoryPage(s), /missing.*Selected version.*&lt;img src=x&gt;code/s)
  assert.doesNotMatch(memoryPage(s), /<img/)
  await act("memoryDecide", "restore")
  assert.match(memoryPage(s), /Replace USER\.md.*Confirm restore/s)
  await act("memoryCancel")
  assert.equal(calls.length, 4)
  await act("memoryDecide", "restore")
  await act("memoryConfirm")
  assert.deepEqual(calls.slice(-2), [
    ["memory.restore", { name: "USER.md", version: "old", revision: "seen", confirmed: true }],
    ["memory.history", { name: "USER.md" }],
  ])
  await act("memoryClose")
  assert.equal(calls.at(-1)[0], "memory.get")
})

test("Review keeps Hermes and OMH proposals separate and binds decisions to the active project", async () => {
  const s = state()
  s.c.id = "live"
  const calls = []
  const act = driver(s, (method, params) => {
    calls.push([method, params])
    if (method === "memory.get") return localData()
    if (method === "memory.pending") return {
      cards: params.scope === "hermes" ? [{
        id: "proposal", name: "USER.md", revision: "r1", canApprove: false,
        edits: [{ action: "patch", entry: "Use SQL", match: "SQL", content: "<svg onload=bad>" }],
      }] : [{
        id: "candidate", revision: "r2", canApprove: true, summary: "Use Hermes.",
        kind: "fact", date: "2026-12-27", store: "Project", safety: "safe", warning: "Relative date",
      }],
    }
    if (method === "memory.review") return { decision: params.decision }
    throw Error(method)
  })
  await act("memoryRefresh")
  assert.match(memoryPage(s), /memoryQueue:project/)
  await act("memoryQueue", "hermes")
  assert.deepEqual(calls.at(-1), ["memory.pending", { scope: "hermes" }])
  assert.match(memoryPage(s), /Use SQL.*&lt;svg onload=bad&gt;.*memoryDecide:approve[^>]*disabled/s)
  await act("memoryDecide", "approve")
  assert.doesNotMatch(memoryPage(s), /Confirm approve/)
  await act("memoryDecide", "reject")
  await act("memoryConfirm")
  assert.deepEqual(calls.at(-2), ["memory.review", {
    scope: "hermes", id: "proposal", revision: "r1", decision: "reject", confirmed: true,
  }])
  await act("memoryQueue", "project")
  assert.deepEqual(calls.at(-1), ["memory.pending", { scope: "project", session_id: "live" }])
  assert.match(memoryPage(s), /Use Hermes\..*Relative date/s)
  assert.doesNotMatch(memoryPage(s), /Use SQL/)
  await act("memoryDecide", "approve")
  await act("memoryConfirm")
  assert.deepEqual(calls.at(-2), ["memory.review", {
    scope: "project", session_id: "live", id: "candidate", revision: "r2", decision: "approve", confirmed: true,
  }])
})

test("Late proposals never replace a new view, and stale approval requires a fresh review", async () => {
  const s = state()
  let resolve
  let decisions = 0
  const act = driver(s, (method, params) => {
    if (method === "memory.get") return localData()
    if (method === "memory.pending") {
      if (params.scope === "hermes") return new Promise(done => { resolve = done })
      return { cards: [{ id: "a", revision: "first", summary: "New item", canApprove: true }] }
    }
    if (method === "memory.review") {
      decisions += 1
      throw Error("/private/profile/details")
    }
  })
  await act("memoryRefresh")
  const first = act("memoryQueue", "hermes")
  await act("memoryQueue", "profile")
  resolve({ cards: [{ summary: "Old item" }] })
  await first
  assert.match(memoryPage(s), /New item/)
  assert.doesNotMatch(memoryPage(s), /Old item/)
  await act("memoryDecide", "approve")
  await Promise.all([act("memoryConfirm"), act("memoryConfirm")])
  assert.equal(decisions, 1)
  assert.match(memoryPage(s), /Could not verify/)
  assert.doesNotMatch(memoryPage(s), /private|memoryConfirm|memoryDecide/)
  await act("memoryRefresh")
  assert.match(memoryPage(s), /New item/)
  assert.doesNotMatch(memoryPage(s), /memoryConfirm/)
})

test("Entries split cleanly on Windows CRLF separators", async () => {
  const s = state()
  const act = driver(s, (method) => {
    if (method === "memory.get") return localData()
    if (method === "memory.file") return { state: "ready", text: "First note\r\n§\r\nSecond note", usage: { entries: 2, chars: 21 } }
    throw Error(method)
  })
  await act("memoryRefresh")
  await act("memoryFile", "MEMORY.md")
  const html = memoryPage(s)
  assert.match(html, /01.*First note.*02.*Second note/s)
})
