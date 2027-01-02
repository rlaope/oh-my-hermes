import assert from "node:assert/strict"
import test from "node:test"
import { shortcutAllowed, shortcutFor, shortcutSheet } from "../ui/shortcuts.js"
import { conversation } from "../ui/state.js"
import { draftRows } from "../ui/sidebar.js"
import { adjacent, allChats, newChat, removeTab, showChat } from "../ui/tabs.js"

test("desktop commands work with non-Latin keyboards and leave editing and composition alone", () => {
  const command = (key, options = {}) => shortcutFor({ key, metaKey: true, ...options }, true)
  for (const [key, name] of Object.entries({
    t: "newTab", n: "new", w: "closeTab", k: "search", p: "files", o: "project",
    b: "collapse", f: "findMemory", ",": "settings", "/": "shortcuts", 9: "tabNumber:9",
  })) assert.equal(command(key), name)
  assert.equal(command("ㅅ", { code: "KeyT" }), "newTab")
  assert.equal(command("T", { shiftKey: true }), "reopenTab")
  assert.equal(command("P", { shiftKey: true }), "commands")
  assert.equal(command("ㅗ", { code: "KeyH", shiftKey: true }), "commandHistory")
  assert.equal(command("ø", { code: "KeyO", altKey: true }), "overview")
  assert.equal(command("}", { code: "BracketRight", shiftKey: true }), "nextTab")
  assert.equal(shortcutFor({ key: "Tab", ctrlKey: true, shiftKey: true }, true), "previousTab")
  assert.equal(shortcutFor({ key: "Tab", ctrlKey: true }, false), "nextTab")
  assert.equal(shortcutFor({ key: "k", ctrlKey: true }, false), "search")
  assert.equal(shortcutFor({ key: "k", ctrlKey: true }, true), "")
  for (const key of "acuvxz") assert.equal(command(key), "")
  for (const options of [{ isComposing: true }, { keyCode: 229 }, { defaultPrevented: true },
    { ctrlKey: true }, { getModifierState: name => name === "AltGraph" }])
    assert.equal(command("t", options), "")
})

test("native menu dispatch is allowlisted and respects dialogs and offline mode", () => {
  const s = { connected: true }
  assert.equal(shortcutAllowed(s, "newTab"), true)
  assert.equal(shortcutAllowed(s, "tabNumber:1"), true)
  for (const unsafe of ["tabNumber:10", "confirm", "setup", "yolo", "__proto__", { action: "newTab" }])
    assert.equal(shortcutAllowed(s, unsafe), false)
  assert.equal(shortcutAllowed({ ...s, modal: {} }, "newTab"), false)
  assert.equal(shortcutAllowed({ ...s, modal: {} }, "commandHistory"), false)
  assert.equal(shortcutAllowed({ ...s, offline: true }, "commandHistory"), false)
  assert.equal(shortcutAllowed({ ...s, modal: {} }, "closeTab"), true)
  assert.equal(shortcutAllowed({ ...s, busy: true }, "settings"), false)
  assert.equal(shortcutAllowed({ ...s, offline: true }, "project"), false)
  assert.equal(shortcutAllowed({ ...s, offline: true }, "search"), true)
  assert.match(shortcutSheet(), /Reopen closed conversation/)
  assert.doesNotMatch(shortcutSheet(true), /Choose project/)
})

test("new tabs inherit only a chosen project, never local approvals, draft files, or private paths", () => {
  const current = conversation({ info: { project: "folder", cwd: "/work", yolo: true, model: "custom" } })
  current.nextYolo = true
  current.draft = "<draft>"
  current.files = ["/work/file"]
  const s = { c: current, defaults: { model: "default" }, tabs: [current], closedTabs: [], open: [] }
  const next = newChat(s, true)
  assert.deepEqual(next.info, { project: "folder", cwd: "/work", model: "default" })
  assert.equal(next.nextYolo, false)
  assert.deepEqual(next.files, [])
  assert.equal(next.draft, "")
  assert.deepEqual(newChat(s, false).info, { ...s.defaults, project: "none", cwd: "" })
  showChat(s, next, true)
  assert.equal(adjacent(s, -1), current)
  assert.equal(adjacent(s, 1), current)
  assert.match(draftRows(s), /&lt;draft&gt;/)
  assert.doesNotMatch(draftRows(s), /<draft>/)
  assert.match(draftRows(s), /data-action="tab:0"/)
  current.draft = ""
  assert.match(draftRows(s), /1 attachment/)
  showChat(s, current)
  assert.equal(draftRows(s), "")
  showChat(s, next)
  next.info = { project: "none", cwd: "/private/hermes/session" }
  assert.deepEqual(newChat(s, true).info, { project: "none", cwd: "", model: "default" })
  next.info = { cwd: "/inferred" }
  assert.deepEqual(newChat(s, true).info, { ...s.defaults, project: "none", cwd: "" })
})

test("close and reopen reuse the live object, keep inactive work, and bound closed draft retention", () => {
  const running = conversation({ session_id: "s1", info: { running: true } })
  const s = { c: running, tabs: [running], closedTabs: [], open: [running] }
  const draft = conversation()
  draft.files = ["/paste.png"]
  showChat(s, draft)
  assert.deepEqual(s.tabs, [running, draft])
  removeTab(s, 0)
  assert.equal(s.c, draft)
  assert.equal(running.running, true)
  showChat(s, s.closedTabs.at(-1), true)
  assert.equal(s.c, running)
  assert.equal(s.closedTabs.length, 0)
  showChat(s, draft, true)
  assert.equal(s.tabs.length, 2)
  assert.equal(allChats(s).length, 2)
  assert.deepEqual(removeTab(s, 1), [])
  assert.deepEqual(removeTab(s, 0), [])
  assert.equal(s.c, draft)
  for (let i = 0; i < 12; i++) {
    showChat(s, conversation(), true)
    assert.deepEqual(removeTab(s, 0), [])
  }
  showChat(s, conversation(), true)
  assert.deepEqual(removeTab(s, 0), ["/paste.png"])
  assert.equal(s.closedTabs.length, 12)
  assert.equal(allChats(s).includes(running), true)
})

test("read-only transcripts live only in open tabs and the bounded reopen list", () => {
  const live = conversation({ session_id: "running", info: { running: true } })
  const s = { c: live, open: [live], tabs: [live], closedTabs: [] }
  for (let i = 0; i < 80; i++) {
    const transcript = conversation({ session_id: String(i), readOnly: true })
    s.open.push(transcript)
    showChat(s, transcript)
    if (i % 2) removeTab(s, s.tabs.indexOf(transcript))
    assert.deepEqual(new Set(s.open), new Set([...s.tabs, ...s.closedTabs]))
  }
  assert.ok(s.open.includes(live))
  assert.equal(s.open.length, 13)
})
test("UI zoom is available offline and respects platform modifiers and input methods", async () => {
  assert.match(shortcutSheet(true), /UI zoom/)
  const { zoomShortcut } = await import("../ui/shortcuts.js")
  for (const apple of [true, false]) {
    const mod = apple ? {metaKey:true} : {ctrlKey:true}
    for (const [key, action] of Object.entries({"+":"in", "=":"in", "-":"out", "0":"100"})) {
      assert.equal(zoomShortcut({key,...mod,shiftKey:key === "+"}, apple), action)
      assert.equal(zoomShortcut({key}, apple), "")
      for (const extra of [{altKey:true}, {isComposing:true}, {keyCode:229}, {defaultPrevented:true},
        {getModifierState:k => k === "AltGraph"}, {ctrlKey:true,metaKey:true}])
        assert.equal(zoomShortcut({key,...mod,...extra}, apple), "")
    }
  }
  assert.equal(zoomShortcut({key:"-", ctrlKey:true}, true), "")
  assert.equal(zoomShortcut({key:"_", code:"Minus", ctrlKey:true, shiftKey:true}, false), "")
})
