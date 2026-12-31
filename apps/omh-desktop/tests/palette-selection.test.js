import assert from "node:assert/strict"
import test from "node:test"
import { setImmediate as settle } from "node:timers/promises"

// Drive the real palette, list refresh and RPC client. The DOM stand-in only
// holds what desktop.js painted, so a stale row stays stale here as it does on screen.
test("palette rows open the conversation they show after the list is reordered or shortened", async t => {
  const handlers = {}, calls = [], notices = []
  const addEventListener = (name, fn) => { handlers[name] = fn }
  const alpha = { id: "A", title: "Alpha billing", resumable: true, project: "folder", cwd: "/work/alpha" }
  const beta = { id: "B", title: "Beta release", resumable: true, project: "folder", cwd: "/work/beta" }
  const gamma = { id: "C", title: "Gamma notes", resumable: true }
  const delta = { id: "D", title: "Delta plan", resumable: true }
  let sessions = [alpha, beta, gamma, delta]
  const profile = { name: "default", configured: true, omh: true }
  const resumed = () => calls.filter(r => r.method === "session.resume").map(r => r.params.session_id)

  globalThis.HTMLElement = class {
    constructor(id = "") { this.id = id }
    closest() { return null }
    matches() { return false }
  }
  globalThis.HTMLButtonElement = class extends HTMLElement {}

  let html = "", rows = [], query = null
  const text = value => value.replace(/<[^>]*>/g, " ").replace(/&amp;/g, "&")
  const app = {
    addEventListener,
    get innerHTML() { return html },
    set innerHTML(value) {
      html = value
      const dialog = value.split('role="dialog"')[1] || ""
      rows = [...dialog.matchAll(/<button([^>]*class="[^"]*listitem[^"]*"[^>]*)>(.*?)<\/button>/gs)].map(([, attrs, body]) =>
        Object.assign(new HTMLButtonElement(), {
          hidden: false, title: attrs.match(/title="([^"]*)"/)?.[1] || "", textContent: text(body),
          dataset: { action: attrs.match(/data-action="([^"]*)"/)[1] },
          click() { handlers.click({ target: { closest: () => this } }) },
        }))
      const root = {
        querySelectorAll: key => key.startsWith(".listitem") ? rows : [],
        querySelector: () => rows.find(row => !row.hidden),
      }
      const before = query?.value || ""
      query = dialog.includes('id="query"') ? Object.assign(new HTMLElement("query"), {
        value: before, focus() {}, closest: key => key === ".dialog,.pop" ? root : null,
        matches: key => key.split(",").includes("#query"),
      }) : null
    },
  }
  const native = {
    async invoke(name, args) {
      if (name !== "send") return {}
      const { id, method, params } = args.request
      calls.push(args.request)
      const replies = {
        environment: { profile: "default", profiles: [profile], hermes: true },
        connect: { model: "local", provider: "local" },
        "session.list": { sessions: structuredClone(sessions) },
        "session.resume": { session_id: "handle-" + params.session_id, stored_id: params.session_id, history: [] },
      }
      handlers["omh-message"]({ payload: { id, result: replies[method] || {} } })
    },
  }
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { platform: "Win32" } })
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: { getItem: key => key.startsWith("omh.desktop.displayName") ? "" : null, setItem() {}, removeItem() {} },
  })
  globalThis.window = { addEventListener, __TAURI__: { event: { listen: addEventListener }, core: native } }
  globalThis.document = {
    addEventListener, documentElement: { addEventListener }, hasFocus: () => true,
    createElement: () => ({ setAttribute() {}, remove() {} }),
    body: { append: el => notices.push(el.textContent) },
    querySelectorAll: () => [],
    querySelector: key => key === "#app" ? app : key === "#query" ? query : key === "#popup" ? {} : undefined,
  }
  globalThis.matchMedia = () => ({ matches: true, addEventListener })
  globalThis.cancelAnimationFrame = () => {}

  await import("../ui/desktop.js")
  await settle()

  const visible = () => rows.filter(row => !row.hidden && row.dataset.action.startsWith("session:"))
  const keydown = event => handlers.keydown({ preventDefault() {}, target: new HTMLElement(), ...event })
  async function open(value) {
    if (query) await close()
    keydown({ key: "k", code: "KeyK", ctrlKey: true })
    await settle()
    assert.ok(query, "The palette did not open")
    find(value)
  }
  function find(value) {
    query.value = value
    handlers.input({ target: query })
  }
  async function close() {
    handlers.click({ target: { closest: () => ({ dataset: { action: "close" } }) } })
    await settle()
  }
  async function refreshTo(next) {
    sessions = next
    t.mock.timers.enable({ apis: ["setTimeout"] })
    handlers["omh-message"]({ payload: { event: "sessions.changed", params: {} } })
    t.mock.timers.tick(1000)
    t.mock.timers.reset()
    await settle()
  }

  // Enter, with the order swapped under an open palette.
  await open("Alpha")
  await refreshTo([beta, alpha, gamma, delta])
  assert.match(visible()[0].textContent, /Alpha billing/)
  keydown({ key: "Enter", target: query })
  await settle()
  assert.deepEqual(resumed(), ["A"])

  // The same with a pointer, and an unchanged list as the control.
  await open("Beta")
  await refreshTo([gamma, delta, alpha, beta])
  visible()[0].click()
  await settle()
  assert.deepEqual(resumed(), ["A", "B"])
  await open("Gamma")
  visible()[0].click()
  await settle()
  assert.deepEqual(resumed(), ["A", "B", "C"])

  // A row that vanished opens nothing and the refreshed list keeps the query.
  await open("Delta")
  await refreshTo([alpha, beta, gamma])
  visible()[0].click()
  await settle()
  assert.deepEqual(resumed(), ["A", "B", "C"])
  assert.match(notices.at(-1), /no longer in the list/)
  assert.equal(query.value, "Delta")
  assert.equal(visible().length, 0)
  await close()
})
