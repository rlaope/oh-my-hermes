import assert from "node:assert/strict"
import test from "node:test"
import { conversationMenu, conversationShelf, conversationTarget, menuOptions, requestFork } from "../ui/conversationMenu.js"
import { createInbox } from "../ui/inbox.js"
import { sidebar, sessionGroups, title } from "../ui/sidebar.js"
import { conversation } from "../ui/state.js"

function fixture() {
  const slots = new Map()
  const storage = { getItem:key => slots.get(key), setItem:(key, value) => slots.set(key, value) }
  const focused = conversation({ session_id:"live-a", stored_id:"a", title:"Active" })
  const row = { id:"b", title:"Other", cwd:"/work/research" }
  const s = { profile:"work", epoch:1, open:[focused], sessions:[{id:"a"}, row], c:focused,
    inbox:createInbox("work", storage), folded:new Set(), connected:true }
  const shelf = conversationShelf(s, storage)
  return { s, row, shelf, slots, storage }
}

test("the row menu is separate from activation and resolves the same session after a reorder", () => {
  const { s, row } = fixture()
  assert.match(sidebar(s), /data-action="threadMenu:1" aria-haspopup="menu"/)
  const selected = conversationTarget(s, row)
  s.sessions = [{ ...row, title:"Updated" }, { id:"a" }]
  assert.equal(selected().title, "Updated")
  s.sessions = [{ id:"a" }]
  assert.equal(selected(), undefined)
  const missing = conversationTarget(s, row)
  s.sessions.push(row)
  assert.equal(missing(), undefined)
  assert.equal(conversationTarget(s, null)(), undefined)
  s.epoch++
  assert.equal(selected(), undefined)
  const sameEpoch = conversationTarget(s, row)
  s.profile = "elsewhere"
  assert.equal(sameEpoch(), undefined)
})

test("aliases, pins, sections and archive are profile-local, escaped and reversible", () => {
  const { s, row, shelf, storage, slots } = fixture()
  const original = sidebar(s)
  shelf.set("b", { section:"Research <1>", alias:"<my topic>", preview:"private body" })
  assert.deepEqual(shelf.sections(), ["Research <1>"])
  assert.match(sidebar(s), /Research &lt;1&gt;.*&lt;my topic&gt;/s)
  assert.equal(row.title, "Other")
  assert.doesNotMatch([...slots.values()].join(""), /private body|Other|live-a/)
  assert.equal(conversationShelf({profile:"elsewhere"}, storage).get("b").alias, undefined)
  assert.equal(conversationShelf({profile:"work"}, storage).get("b").alias, "<my topic>")
  s.groupBy = "projects"
  shelf.set("b", { pinned:true })
  assert.equal(sessionGroups(s)[0].label, "Pinned")
  assert.doesNotMatch(sidebar(s), /newHere:1/)
  shelf.set("b", { archived:true })
  assert.doesNotMatch(sidebar(s), /data-action="session:1"/)
  assert.match(sidebar(s), /Archived/)
  s.folded = new Set(["@archive"])
  assert.match(sidebar(s), /data-action="session:1"/)
  s.folded = new Set()
  row.needs_you = true
  assert.equal(sessionGroups(s).find(group => group.rows.some(r => r.i === 1)).key, "/work/research")
  delete row.needs_you
  shelf.set("b", { archived:false, pinned:false, alias:"", section:"" })
  s.groupBy = "status"
  assert.equal(sidebar(s), original)
})

test("manual unread survives a visible list refresh until opening or explicitly marking read", () => {
  const { s, storage } = fixture()
  s.inbox.sync(s.sessions, "a")
  s.inbox.markUnread("a")
  s.inbox.sync([{id:"a", updated:10, message_count:3}], "a")
  assert.match(sidebar(s), /Active · Unread/)
  const restored = createInbox("work", storage)
  assert.equal(restored.unread("a"), true)
  restored.read("a")
  assert.equal(restored.unread("a"), false)
  s.inbox.read("a")
  assert.match(sidebar(s), /Active · Idle/)
})

test("live work, approval requests, read-only sources and transient handles have no fork route", () => {
  const { s, row, shelf } = fixture()
  const open = menuOptions(s, row)
  assert.match(open.main, /Fork conversation/)
  assert.match(open.copy, /Copy conversation.*Copy title.*Copy session ID/s)
  assert.match(open.main, /Share…/)
  for (const change of [{running:true}, {status:"waiting"}, {resumable:false}])
    assert.doesNotMatch(menuOptions(s, {...row, ...change}).main, /data-item="fork"/)
  for (const state of [{readOnly:true}, {pending:true}, {gap:true}, {decisions:[{}]}])
    assert.equal(menuOptions(s, row, state).fork, false)
  assert.doesNotMatch(menuOptions(s, row, {running:true}).main, /data-item="archive"/)
  const temporary = "history-" + "a".repeat(32)
  s.offline = true
  const offline = menuOptions(s, {id:temporary})
  assert.doesNotMatch(offline.main + offline.copy, /Pin|Rename|Archive|Fork|Copy session ID/)
  assert.match(offline.copy, /Copy title/)
  assert.equal(shelf.set(temporary, {pinned:true}), false)
})

function forkFixture() {
  const { s, row } = fixture()
  const calls = []
  let confirm
  const ops = {
    title, blocked:() => false, notify:assert.fail, laterRefresh() {},
    ref:(state, session) => state.open.find(c => c.stored === session.id),
    confirmAction(heading, label, button, fn) {
      assert.equal(heading, "Fork this conversation?")
      calls.push(["confirm", label])
      confirm = fn
    },
    async activate(session) {
      calls.push(["open", session.id])
      s.c = conversation({ session_id:"live-" + session.id, stored_id:session.id })
      s.open.push(s.c)
    },
    async call(chat, method) {
      calls.push([method, chat.id])
      return {branched_session_id:"child"}
    },
  }
  return { s, row, ops, calls, confirm:() => confirm() }
}

test("cancel leaves an unopened source untouched and confirmation forks exactly its live handle", async () => {
  const {s, row, ops, calls, confirm} = forkFixture()
  requestFork(s, row, ops)
  assert.deepEqual(calls, [["confirm","Other"]])
  assert.equal(s.c.id, "live-a")
  s.sessions.reverse()
  await confirm()
  assert.deepEqual(calls.slice(1), [["open","b"], ["session.fork","live-b"], ["open","child"]])
})

test("focused and background live handles are reused without opening the source", async () => {
  for (const focused of [false,true]) {
    const {s, row, ops, calls, confirm} = forkFixture()
    const chat = conversation({session_id:"already-open", stored_id:"b", title:"Other"})
    s.open.push(chat)
    if (focused) s.c = chat
    requestFork(s, row, ops, focused ? chat : undefined)
    await confirm()
    assert.deepEqual(calls, [["confirm","Other"], ["session.fork","already-open"], ["open","child"]])
  }
})

test("a missing, superseded or newly active source cannot be forked on confirmation", async () => {
  for (const mutate of [s => s.epoch++, s => s.sessions.pop(), s => { s.sessions[1].running = true }]) {
    const {s, row, ops, calls, confirm} = forkFixture()
    assert.throws(() => requestFork(s, {id:"missing"}, ops), /idle/)
    requestFork(s, row, ops)
    mutate(s)
    await assert.rejects(confirm(), /idle/)
    assert.deepEqual(calls, [["confirm","Other"]])
  }
})

test("a sidebar share, copy and fork stay bound to the chosen row while navigation closes its menu", async t => {
  const { s, row } = fixture()
  const before = { window:globalThis.window, document:globalThis.document }
  t.after(() => Object.assign(globalThis, before))
  let dialog
  const input = {value:""}
  const trigger = { getBoundingClientRect:() => ({right:150, top:350}), setAttribute(){}, focus(){} }
  globalThis.window = Object.assign(new EventTarget(), {innerWidth:820, innerHeight:560})
  globalThis.document = {
    body:{ append(el) { dialog = el } },
    querySelector:() => trigger,
    createElement:() => ({
      style:{}, offsetWidth:220, offsetHeight:310, setAttribute(){},
      querySelector:selector => selector === "input" ? input : null,
      showModal() { this.open = true }, close() { this.open = false }, remove(){},
    }),
  }
  const calls = []
  const menu = conversationMenu(s, {
    title, ref:() => undefined, render(){}, notify:assert.fail, action:fn => fn(), blocked:() => false,
    share:(session, copyOnly) => calls.push([copyOnly ? "copy" : "share", session.id]),
    fork:session => calls.push(["fork", session.id]),
  })
  const choose = item => dialog.onclick({target:{closest:() => ({dataset:{item}})}})
  menu.open({}, 8)
  assert.equal(menu.active(), false)
  menu.open({}, 1)
  const modifier = /^Mac/.test(globalThis.navigator?.platform || "") ? {metaKey:true} : {ctrlKey:true}
  for (const panel of ["main", "rename"]) {
    if (panel === "rename") { choose("rename"); input.value = "Unfinished title" }
    for (const key of ["+", "=", "-", "0"]) {
      dialog.onkeydown({...modifier, key, stopPropagation:() => assert.fail("blocked UI zoom " + key)})
    }
    window.dispatchEvent(new Event("resize"))
    assert.equal(menu.active(), true)
  }
  assert.equal(input.value, "Unfinished title")
  choose("back")
  s.sessions.reverse()
  menu.sync()
  choose("share")
  menu.open({}, 0)
  choose("copy")
  choose("transcript")
  menu.open({}, 0)
  choose("fork")
  assert.deepEqual(calls, [["share", row.id], ["copy", row.id], ["fork", row.id]])
  assert.equal(s.c.stored, "a")
  menu.open({}, 0)
  s.page = "memory"
  menu.sync()
  assert.equal(dialog.open, false)
  menu.open({}, 0)
  s.sessions = []
  menu.sync()
  assert.equal(menu.active(), false)
})

test("one click archives and restores the chosen row without activating it or losing its section", () => {
  for (const groupBy of ["status", "projects"]) {
    const { s, row, shelf, storage } = fixture()
    s.groupBy = groupBy
    shelf.set(row.id, { alias:"Notes & ideas", section:"Work" })
    const notices = []
    const menu = conversationMenu(s, {
      title, blocked:() => false, ref:() => undefined, render:() => sidebar(s),
      notify:text => notices.push(text), action:assert.fail,
    })
    const target = {index:"1", conversation:row.id, operation:"archive"}
    assert.match(sidebar(s), /data-action="threadArchive"\s+data-index="1" data-conversation="b" data-operation="archive"\s+aria-label="Archive · Notes &amp; ideas"/)
    menu.quickArchive(target, false)
    assert.equal(s.c.stored, "a")
    assert.equal(conversationShelf({...s}, storage).get(row.id).archived, true)
    assert.doesNotMatch(sidebar(s), /data-action="session:1"/)
    s.folded = new Set(["@archive"])
    assert.match(sidebar(s), /data-operation="restore"\s+aria-label="Restore to sidebar · Notes &amp; ideas"/)
    menu.quickArchive(target, false)
    menu.quickArchive({...target, operation:"restore"}, false)
    assert.deepEqual(conversationShelf({...s}, storage).get(row.id), {alias:"Notes & ideas", section:"Work"})
    assert.equal(s.c.stored, "a")
    assert.equal(notices.length, 2)
  }
})

test("a stale, busy, offline or blocked quick action cannot hide a conversation", () => {
  const {s, row, shelf} = fixture()
  const chat = s.c
  const target = {index:"0", conversation:"a", operation:"archive"}
  const menu = conversationMenu(s, {
    title, blocked:() => s.restoring, ref:() => chat, render:assert.fail, notify:assert.fail,
  })
  for (const key of ["pending", "creating", "pasting", "running", "decisions"]) {
    assert.match(sidebar(s), /data-conversation="a"/)
    chat[key] = key === "decisions" ? [{}] : true
    assert.doesNotMatch(sidebar(s), /data-conversation="a"/)
    menu.quickArchive(target)
    chat[key] = key === "decisions" ? [] : false
  }
  s.restoring = true
  menu.quickArchive(target)
  s.restoring = false
  s.offline = true
  assert.doesNotMatch(sidebar(s), /threadArchive/)
  menu.quickArchive(target)
  s.offline = false
  s.sessions = [row, s.sessions[0]]
  menu.quickArchive(target)
  assert.equal(shelf.revision, 0)
})
