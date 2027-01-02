import { mock, test } from "node:test"
import assert from "node:assert/strict"
import { setImmediate as settle } from "node:timers/promises"

test("the painted card follows the window, and archiving offers an Undo that works", async () => {
  const events = {}, windowEvents = {}
  class Element { closest() { return this } matches() { return false } focus() { focused = this } }
  let focused = null, painted = ""
  const options = [new Element(), new Element(), new Element()], list = { scrollTop: 0, scrollLeft: 0 }
  Object.assign(globalThis, { HTMLElement: Element, HTMLButtonElement: Element, HTMLSelectElement: class {},
    HTMLInputElement: class {}, HTMLTextAreaElement: class {} })
  // A new painting starts at the top, as a real one does.
  const app = { get innerHTML() { return painted }, set innerHTML(html) { painted = html; list.scrollTop = 0 }, addEventListener: (k, cb) => { events[k] = cb } }
  const on = (k, cb) => { events[k] = cb }
  const results = {
    environment: { profile: "work", profiles: [{ name: "work", configured: true, omh: true }], hermes: true },
    "session.list": { sessions: [{ id: "old", title: "Old chat", resumable: true }] },
    "session.create": { session_id: "live", stored_id: "kept", info: { model: "m", provider: "p" } },
    "prompt.submit": { admission_id: "one", status: "started" },
  }
  const node = () => ({ style: {}, dataset: {}, children: [], setAttribute() {}, addEventListener() {}, focus() {},
    append(...all) { this.children.push(...all) }, remove() { toasts.delete(this) } })
  const toasts = new Set()
  const draft = { value: "", style: {}, focus() {}, setAttribute() {}, removeAttribute() {} }
  Object.defineProperty(globalThis, "navigator", { value: { platform: "MacIntel" }, configurable: true })
  globalThis.document = {
    addEventListener: on, documentElement: { addEventListener() {} }, hasFocus: () => true, createElement: node,
    body: { append: el => toasts.add(el) },
    querySelectorAll: key => key.startsWith(".ovMenu button") ? options : [],
    querySelector: key => ({ "#app": app, ".ovBody": list, ".ovMenu button": options[0] })[key] || null,
  }
  globalThis.matchMedia = () => ({ matches: true, addEventListener() {} })
  globalThis.requestAnimationFrame = cb => setTimeout(cb, 0)
  globalThis.cancelAnimationFrame = clearTimeout
  globalThis.localStorage = { getItem: key => key.includes("displayName") ? "" : null, setItem() {} }
  globalThis.window = {
    innerWidth: 1440,
    addEventListener: (k, cb) => { windowEvents[k] = cb },
    __TAURI__: {
      event: { listen: async (key, handler) => on(key, handler) },
      core: { async invoke(command, args) {
        if (command !== "send") return
        const { id, method } = args.request
        events["omh-message"]({ payload: { id, result: results[method] || {} } })
      } },
    },
  }
  mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1e12 })
  const wait = async ms => { for (let i = 0; i < 6; i++) await settle(); mock.timers.tick(ms); for (let i = 0; i < 6; i++) await settle() }
  const emit = (event, params) => events["omh-message"]({ payload: { event, params: { session_id: "live", ...params } } })
  const click = dataset => events.click({ detail: 1, target: { closest: () => ({ dataset }) } })
  const resize = async width => { window.innerWidth = width; windowEvents.resize(); await wait(50) }
  const card = /class="overviewCard"/, row = /data-conversation="old" data-operation="archive"/
  try {
    await import("../ui/desktop.js")
    await wait(50)
    events.input({ target: Object.assign(draft, { id: "draft", value: "plan", selectionStart: 4, closest: () => null, matches: () => false }) })
    click({ action: "send" })
    await wait(1300)
    assert.ok(!card.test(app.innerHTML))
    emit("message.start", { admission_id: "one" })
    emit("message.complete", { admission_id: "one", text: "# Release plan\n\n" + "- a step that is long enough to count as a plan\n".repeat(4) })
    await wait(1300)
    assert.ok(card.test(app.innerHTML))
    await resize(950)
    assert.ok(!card.test(app.innerHTML))
    await resize(1440)
    assert.ok(card.test(app.innerHTML))

    click({ action: "overviewMenu" })
    await wait(50)
    assert.ok(/class="pop ovMenu"/.test(app.innerHTML))
    assert.equal(focused, options[0], "the menu opens with its first item ready")
    events.keydown({ key: "ArrowDown", target: options[0], preventDefault() {} })
    assert.equal(focused, options[1])
    click({ action: "overviewMenu" })
    await wait(50)

    assert.ok(row.test(app.innerHTML))
    list.scrollTop = 40
    click({ action: "threadArchive", index: "1", conversation: "old", operation: "archive" })
    await wait(50)
    assert.ok(!row.test(app.innerHTML))
    assert.equal(list.scrollTop, 40)
    assert.equal(toasts.size, 1)
    const undo = [...toasts][0].children.find(el => el.className === "undo")
    undo.onclick({ detail: 1 })
    await wait(50)
    assert.ok(row.test(app.innerHTML))
    assert.equal(toasts.size, 0)
  } finally {
    mock.timers.reset()
  }
})
