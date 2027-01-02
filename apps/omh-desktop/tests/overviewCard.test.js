import { test } from "node:test"
import assert from "node:assert/strict"
import { conversation } from "../ui/state.js"
import { ROOM, overview, syncOverview, toggleOverview } from "../ui/overviewCard.js"
import { conversationMenu, conversationShelf } from "../ui/conversationMenu.js"

const plan = "# Release plan\n\n" + "- a step that is long enough to count as a plan\n".repeat(4)
const working = () => conversation({ session_id: "s1", history: [{ role: "assistant", content: plan }] })
const app = (c = working(), more = {}) => ({ c, connected: true, drawer: false, autoOverview: true, page: "", ...more })

test("the overview opens by itself only with something to show and room for it", () => {
  const s = app()
  assert.equal(syncOverview(s, ROOM - 1), false)
  assert.equal(s.drawer, false)
  assert.equal(syncOverview(s, ROOM), true)
  assert.equal(s.drawer, true)
  assert.equal(syncOverview(s, ROOM), false, "only the opening asks for fresh lists")
  for (const more of [{ autoOverview: false }, { page: "places" }, { restoring: true }, { connected: false }, { offline: true },
    { c: conversation({ session_id: "empty", history: [{ role: "user", content: "hi" }] }) }]) {
    const other = app(undefined, more)
    syncOverview(other, 2000)
    assert.equal(other.drawer, false, JSON.stringify(Object.keys(more)))
  }
})

test("closing holds for one conversation, and a panel opened by hand is left alone", () => {
  const s = app()
  syncOverview(s, 1400)
  toggleOverview(s)
  syncOverview(s, 1400)
  assert.equal(s.drawer, false)
  const first = s.c
  s.c = working()
  syncOverview(s, 1400)
  assert.equal(s.drawer, true)
  s.c = first
  syncOverview(s, 1400)
  assert.equal(s.drawer, false)
  toggleOverview(s)
  syncOverview(s, 600)
  assert.equal(s.drawer, true, "a narrow window does not close it again")
  s.drawer = false
  s.c = working()
  syncOverview(s, 1400)
  s.workbenchTab = "files"
  s.c = conversation()
  syncOverview(s, 1400)
  assert.equal(s.drawer, true, "a panel in use stays when the conversation changes")
})

test("the card lists each file once, hides empty groups and keeps every panel in reach", () => {
  const edit = i => ({ role: "tool", name: "write_file", call: "c" + i, finished: true,
    args: JSON.stringify({ path: "notes.md" }), text: JSON.stringify({ success: true, path: "notes.md", diff: "--- a\n+++ b\n+x" }) })
  const c = working()
  c.messages = [...c.messages, edit(1), edit(2)]
  c.agents = [{ id: "a", name: "Scout", status: "running" }, { id: "b", name: "Old", status: "completed" }]
  const s = app(c)
  let html = overview(s)
  assert.match(html, /class="overviewCard"/)
  assert.doesNotMatch(html, /wbTabs|Pull Requests|Background tasks|Old/)
  assert.match(html, /Subagents<\/span><small class="tag">2</)
  assert.match(html, /data-action="agents:0"[^]*Scout/)
  assert.match(html, /Artifacts<\/span><small class="tag">2</)
  assert.match(html, /Release plan/)
  assert.match(html, /data-action="plugins"[^>]*><svg/)
  s.menu = "overview"
  html = overview(s)
  for (const key of ["wbTab:files", "wbTab:artifacts", "wbTab:preview", "wbTab:rules", "commandHistory", "agentWork", "wbPopout", "autoOverview"])
    assert.ok(html.includes('data-action="' + key + '"'), key)
  s.workbenchTab = "rules"
  Object.assign(s, { workbench: { rulesDocs: [] }, catalog: [] })
  assert.match(overview(s), /wbTabs/)
})

test("a separate window leaves out what opens in the main view, and an automatic close takes its menu along", () => {
  const s = app()
  globalThis.document = { body: { classList: { contains: name => name === "popoutMode" } } }
  try {
    const html = overview(Object.assign(s, { workbench: {}, catalog: [] }))
    assert.match(html, /data-action="commandHistory"/)
    assert.doesNotMatch(html, /data-action="(agentWork|plugins)"/)
  } finally { delete globalThis.document }
  syncOverview(s, ROOM)
  s.menu = "overview"
  syncOverview(s, ROOM - 1)
  assert.equal(s.menu, "")
})

test("archiving offers Undo, which restores the row and keeps its pin", () => {
  const saved = new Map()
  const storage = { getItem: key => saved.get(key) ?? null, setItem: (key, value) => saved.set(key, value) }
  const s = { profileKey: "one", sessions: [{ id: "chat", title: "Chat" }], open: [] }
  const shelf = conversationShelf(s, storage)
  shelf.set("chat", { pinned: true })
  let offered, notices = []
  const menu = conversationMenu(s, { title: row => row.title, ref: () => undefined, render() {}, notify: text => notices.push(text),
    undoable: (text, undo) => { offered = { text, undo } }, blocked: () => false })
  menu.quickArchive({ index: 0, conversation: "chat", operation: "archive" })
  assert.equal(shelf.get("chat").archived, true)
  assert.equal(offered.text, "Conversation archived")
  assert.deepEqual(notices, [])
  // The profile can change before Undo is pressed.
  s.profileKey = "two"
  offered.undo()
  assert.deepEqual(shelf.get("chat"), { pinned: true })
  assert.deepEqual(JSON.parse(saved.get(shelf.key)), [["chat", { pinned: true }]])
  let focused = ""
  globalThis.document = { querySelector: key => ({ focus: () => { focused = key } }) }
  try { offered.undo(true) } finally { delete globalThis.document }
  assert.equal(focused, '[data-action="session:0"]')
})
