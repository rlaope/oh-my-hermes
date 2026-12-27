import assert from "node:assert/strict"
import test from "node:test"
import { setImmediate as settle } from "node:timers/promises"

// Drive the real desktop event handlers and RPC client. Only the DOM and native
// host are replaced, in this Node test's own process.
test("a project choice is required for every new chat, including after selecting a model", async () => {
  const handlers = {}
  const addEventListener = (name, fn) => {
    handlers[name] = fn
  }
  const app = { addEventListener, innerHTML: "" }
  const popup = {}
  const calls = []
  const paramsFor = (method) => calls.filter((r) => r.method === method).map((r) => r.params)
  const profile = { name: "default", configured: true, omh: true }
  const model = { model: "selected", provider: "local" }
  const sessions = []
  const picks = [["/work/selected"], []]
  const tauri = {
    event: { listen: addEventListener },
    core: {
      async invoke(name, args) {
        if (name === "select_paths") {
          assert.equal(args.folder, true)
          return picks.shift()
        }
        const { id, method, params } = args.request
        calls.push(args.request)
        const replies = {
          environment: { profile: profile.name, profiles: [profile], hermes: true, cwd: "/home" },
          connect: { model: "default", provider: "local", cwd: "/home" },
          "session.list": { sessions },
          "model.options": { models: [model] },
          "model.switch": { info: model },
        }
        if (method === "session.create") {
          const session_id = "s" + (sessions.length + 1)
          sessions.push({ id: session_id })
          replies[method] = { session_id, info: { ...params, cwd: params.cwd || "/private/chat" } }
        }
        handlers["omh-message"]({ payload: { id, result: replies[method] || {} } })
      },
    },
  }
  const store = new Map()
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: { getItem: (key) => store.get(key), setItem: (key, value) => store.set(key, value) },
  })
  globalThis.window = { addEventListener, __TAURI__: tauri }
  globalThis.HTMLElement = class {}
  globalThis.document = {
    addEventListener,
    documentElement: { addEventListener },
    hasFocus: () => true,
    querySelectorAll: () => [],
    querySelector: (key) => ({ "#app": app, "#popup": popup })[key],
  }
  globalThis.matchMedia = () => ({ matches: true, addEventListener })
  globalThis.cancelAnimationFrame = () => {}

  const draft = Object.assign(new HTMLElement(), { id: "draft" })
  function type(value) {
    draft.value = value
    handlers.input({ target: draft })
  }
  async function enter() {
    handlers.keydown({ key: "Enter", target: draft, preventDefault() {} })
    await settle()
  }
  async function click(action) {
    assert.ok(app.innerHTML.includes('data-action="' + action + '"'), "missing control " + action)
    handlers.click({ target: { closest: () => ({ dataset: { action } }) } })
    await settle()
  }
  await import("../ui/desktop.js")
  await settle()
  assert.deepEqual(paramsFor("connect"), [{ profile: "default" }])
  assert.match(app.innerHTML, /data-action="send"[^>]*disabled/)
  await click("grouping")
  await click("refresh")
  assert.equal(paramsFor("session.list").length, 2)
  assert.doesNotMatch(app.innerHTML, /groupBy:status/)
  await click("models")
  await click("model:0")
  type("keep this draft")
  await enter()
  assert.deepEqual(paramsFor("session.create"), [])
  assert.deepEqual(paramsFor("prompt.submit"), [])
  assert.deepEqual(paramsFor("model.switch"), [])
  await click("noProject")
  assert.match(app.innerHTML, /keep this draft/)
  assert.deepEqual(paramsFor("session.create"), [])
  await enter()
  assert.deepEqual(paramsFor("session.create"), [{ project: "none" }])
  assert.equal(paramsFor("model.switch")[0].model, model.model)
  assert.deepEqual(paramsFor("prompt.submit"), [
    { session_id: "s1", text: "keep this draft", attachments: [] },
  ])

  for (const [i, action] of ["browseProject", "recentProject:0"].entries()) {
    await click("new")
    assert.match(app.innerHTML, /data-action="send"[^>]*disabled/)
    type("folder chat")
    await click("project")
    await click(action)
    assert.equal(paramsFor("session.create").length, i + 1)
    await enter()
    assert.deepEqual(paramsFor("session.create")[i + 1], { project: "folder", cwd: "/work/selected" })
    assert.equal(paramsFor("prompt.submit").length, i + 2)
  }
  await click("grouping")
  handlers.keydown({ key: "Escape" })
  await settle()
  assert.doesNotMatch(app.innerHTML, /groupBy:projects/)
  await click("grouping")
  await click("groupBy:projects")
  assert.doesNotMatch(app.innerHTML, /groupBy:projects/)
  assert.match(app.innerHTML, /No project/)
  assert.match(app.innerHTML, /New chat in \/work\/selected/)
  await click("newHere:0")
  assert.match(app.innerHTML, /aria-label="\/work\/selected"/)
  assert.equal(paramsFor("session.create").length, 3)
  await click("grouping")
  await click("groupBy:status")
  await click("new")
  type("/dag new task")
  await click("project")
  await click("browseProject")
  assert.match(app.innerHTML, /data-action="send"[^>]*disabled/)
  await enter()
  assert.match(app.innerHTML, /\/dag new task/)
  assert.deepEqual(paramsFor("tasks.command"), [])
  assert.equal(paramsFor("session.create").length, 3)
  assert.equal(paramsFor("connect").length, 1)
})
