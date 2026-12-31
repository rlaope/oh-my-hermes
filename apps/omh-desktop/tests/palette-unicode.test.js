import assert from "node:assert/strict"
import test from "node:test"
import { setImmediate as settle } from "node:timers/promises"

// Type into the real palette. The DOM stand-in holds the rows desktop.js painted.
test("palette search finds composed, decomposed and mixed Hangul titles without changing them", async () => {
  const handlers = {}
  const addEventListener = (name, fn) => { handlers[name] = fn }
  const composed = "결제 모듈", decomposed = composed.normalize("NFD")
  const mixed = composed.slice(0, 3) + composed.slice(3).normalize("NFD")
  const titles = { composed: "One " + composed, decomposed: "Two " + decomposed, mixed: "Three " + mixed }
  const path = "/work/" + decomposed
  const sessions = [
    ...Object.entries(titles).map(([id, title]) => ({ id, title, resumable: true })),
    { id: "path", title: "Four", resumable: true, project: "folder", cwd: path },
    { id: "other", title: "Five 결재 모듈", resumable: true },
  ]
  const replies = {
    environment: { profile: "default", profiles: [{ name: "default", configured: true, omh: true }], hermes: true },
    connect: { model: "local", provider: "local" },
    "session.list": { sessions },
  }
  const core = {
    async invoke(name, args) {
      if (name === "send")
        handlers["omh-message"]({ payload: { id: args.request.id, result: replies[args.request.method] || {} } })
      return {}
    },
  }

  globalThis.HTMLElement = class {
    closest() { return null }
    matches() { return false }
  }
  let html = "", rows = [], query = null
  const app = {
    addEventListener,
    get innerHTML() { return html },
    set innerHTML(value) {
      html = value
      const dialog = value.split('role="dialog"')[1] || ""
      rows = [...dialog.matchAll(/<button([^>]*data-action="session:[^>]*)>(.*?)<\/button>/gs)].map(([, attrs, body]) =>
        ({ hidden: false, title: attrs.match(/title="([^"]*)"/)?.[1] || "", textContent: body.replace(/<[^>]*>/g, " ") }))
      const root = { querySelectorAll: key => key.startsWith(".listitem") ? rows : [] }
      query = dialog.includes('id="query"') ? Object.assign(new HTMLElement(), {
        id: "query", value: "", focus() {}, closest: key => key === ".dialog,.pop" ? root : null,
        matches: key => key.split(",").includes("#query"),
      }) : null
    },
  }
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { platform: "Win32" } })
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: { getItem: key => key.startsWith("omh.desktop.displayName") ? "" : null, setItem() {}, removeItem() {} },
  })
  globalThis.window = { addEventListener, __TAURI__: { event: { listen: addEventListener }, core } }
  globalThis.document = {
    addEventListener, documentElement: { addEventListener }, hasFocus: () => true,
    querySelectorAll: () => [],
    querySelector: key => ({ "#app": app, "#query": query, "#popup": {} })[key],
  }
  globalThis.matchMedia = () => ({ matches: true, addEventListener })
  globalThis.cancelAnimationFrame = () => {}

  await import("../ui/desktop.js")
  await settle()
  handlers.keydown({ key: "k", code: "KeyK", ctrlKey: true, target: new HTMLElement(), preventDefault() {} })
  await settle()
  assert.ok(query, "The palette did not open")
  const find = value => {
    query.value = value
    handlers.input({ target: query })
    return rows.filter(row => !row.hidden).map(row => row.textContent)
  }

  for (const value of [composed, decomposed, mixed]) {
    const found = find(value)
    assert.equal(found.length, 4)
    for (const [i, stored] of [...Object.values(titles), path].entries())
      assert.ok(found[i].includes(stored), "The stored text is shown unchanged")
  }
  assert.equal(find("four").length, 1)
  assert.equal(find("한국어").length, 0)
})
