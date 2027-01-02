import { mock, test } from "node:test"
import assert from "node:assert/strict"
import { setImmediate as settle } from "node:timers/promises"
import { LEAVE, REST } from "../ui/taskDock.js"

test("the painted panel leaves on its own timer and /dag does not bring it back", async () => {
  const events = {}
  const app = { innerHTML: "", addEventListener: (k, cb) => { events[k] = cb } }
  const on = (k, cb) => { events[k] = cb }
  const profile = { name: "work", configured: true, omh: true }
  const todos = [{ id: "a", content: "Write notes", status: "completed" }]
  const results = {
    environment: { profile: "work", profiles: [profile], hermes: true },
    "session.list": { sessions: [] },
    "session.create": { session_id: "live", stored_id: "kept", info: { model: "m", provider: "p" } },
    "prompt.submit": { admission_id: "one", status: "started" },
    "tasks.command": { submitted: true, admission_id: "two", todos },
  }
  const draft = { value: "", style: {}, focus() {}, setAttribute() {}, removeAttribute() {} }
  Object.defineProperty(globalThis, "navigator", { value: { platform: "MacIntel" }, configurable: true })
  globalThis.document = {
    addEventListener: on, documentElement: { addEventListener() {} }, hasFocus: () => true,
    querySelectorAll: () => [], querySelector: key => key === "#app" ? app : null,
  }
  globalThis.matchMedia = () => ({ matches: true, addEventListener() {} })
  globalThis.requestAnimationFrame = cb => setTimeout(cb, 0)
  globalThis.cancelAnimationFrame = clearTimeout
  globalThis.localStorage = { getItem: key => key.includes("displayName") ? "" : null, setItem() {} }
  globalThis.window = {
    addEventListener() {},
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
  const send = async text => {
    events.input({ target: Object.assign(draft, { id: "draft", value: text, selectionStart: text.length, closest: () => null, matches: () => false }) })
    events.click({ target: { closest: () => ({ dataset: { action: "send" } }) } })
    await wait(1300)
  }
  try {
    await import("../ui/desktop.js")
    await wait(50)
    await send("first")
    emit("message.start", { admission_id: "one" })
    emit("tasks.updated", { todos: [{ ...todos[0], status: "in_progress" }] })
    emit("tasks.updated", { todos })
    emit("message.complete", { admission_id: "one", text: "ok" })
    await wait(100)
    assert.match(app.innerHTML, /todoCompact/)
    await wait(REST)
    assert.match(app.innerHTML, /todoCompact[^"]* leaving/)
    await wait(LEAVE)
    assert.doesNotMatch(app.innerHTML, /graphlayer/)
    await send("/dag plan it")
    await wait(100)
    assert.doesNotMatch(app.innerHTML, /graphlayer/)
  } finally {
    mock.timers.reset()
  }
})
