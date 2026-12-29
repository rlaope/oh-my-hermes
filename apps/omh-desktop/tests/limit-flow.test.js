import assert from "node:assert/strict"
import test from "node:test"
import { setImmediate as settle } from "node:timers/promises"

// Exercise desktop.js, its RPC client and its rendered controls in this file's
// isolated Node process. Only the native transport and browser APIs are replaced.
test("quota recovery and command history preserve draft ownership without replaying work", async () => {
  const handlers = {}, calls = []
  const addEventListener = (name, fn) => { handlers[name] = fn }
  const app = { addEventListener, innerHTML: "" }, results = { innerHTML: "" }
  const profile = { name: "default", configured: true, omh: true }
  const paramsFor = method => calls.filter(r => r.method === method).map(r => r.params)
  const emit = payload => handlers["omh-message"]({ payload })
  const incoming = (event, params) => emit({ event, params: { session_id: "chat", ...params } })
  const native = {
    async invoke(name, { request }) {
      assert.equal(name, "send")
      calls.push(request)
      const replies = {
        environment: { profile: profile.name, profiles: [profile], hermes: true },
        connect: { model: "local", provider: "local" },
        "session.list": { sessions: [] },
        "session.create": { session_id: "chat", info: { project: "none", cwd: "/private/chat" } },
        "session.usage": { usage: { compressions: paramsFor("slash").length } },
        slash: { type: "exec", output: "Compression report" },
        "prompt.submit": { admission_id: "turn-" + paramsFor("prompt.submit").length, status: "started" },
      }
      emit({ id: request.id, result: replies[request.method] || {} })
    },
  }
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { platform: "MacIntel" } })
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true, value: { getItem: () => null, setItem() {} },
  })
  globalThis.window = { addEventListener, __TAURI__: { event: { listen: addEventListener }, core: native } }
  globalThis.HTMLElement = class {
    constructor(id) { this.id = id }
    closest() { return null }
    matches() { return false }
  }
  globalThis.document = {
    addEventListener, documentElement: { addEventListener }, hasFocus: () => true,
    querySelectorAll: () => [],
    querySelector: key => ({ "#app": app, "#popup": {}, "#commandResults": results })[key],
  }
  globalThis.matchMedia = () => ({ matches: true, addEventListener })
  globalThis.cancelAnimationFrame = () => {}

  const draft = new HTMLElement("draft")
  const draftText = () => app.innerHTML.match(/id="draft"[^>]*>([^<]*)<\/textarea>/)?.[1]
  const type = (value, field = draft) => {
    field.value = value
    handlers.input({ target: field })
  }
  async function press(key, modifiers = {}) {
    handlers.keydown({ key, target: draft, preventDefault() {}, ...modifiers })
    await settle()
  }
  async function click(action, html = app.innerHTML) {
    const control = html.match(new RegExp('<button[^>]*data-action="' + action + '"[^>]*>'))?.[0]
    assert.ok(control, "Missing " + action)
    assert.doesNotMatch(control, /\sdisabled\b/, "Disabled " + action)
    handlers.click({ target: { closest: () => ({ dataset: { action } }) } })
    await settle()
  }

  await import("../ui/desktop.js")
  await settle()
  assert.match(app.innerHTML, /What should Hermes call you/)
  await click("close")
  assert.doesNotMatch(app.innerHTML, /id="displayName"/)
  const original = "Review the working tree"
  type(original)
  await press("Enter")
  assert.deepEqual(paramsFor("session.create"), [{ project: "none" }])
  assert.deepEqual(paramsFor("prompt.submit"), [{ session_id: "chat", text: original, attachments: [] }])

  const first = { admission_id: "turn-1", turn_id: "first" }
  incoming("message.start", first)
  incoming("tool.start", { ...first, name: "terminal", tool_id: "inspect", args: { command: "git status" } })
  incoming("tool.complete", { ...first, name: "terminal", tool_id: "inspect", result: { exit_code: 0, output: "clean" } })
  incoming("message.complete", { ...first, status: "error", error_surface: { code: "insufficient_quota" } })
  await settle()
  assert.match(app.innerHTML, /Provider usage limit reached/)
  assert.equal(draftText(), "")
  await click("restorePrompt")
  assert.equal(draftText(), original)
  await click("restorePrompt")
  assert.doesNotMatch(app.innerHTML, /role="dialog"/)
  assert.equal(paramsFor("prompt.submit").length, 1)

  type("Keep my edits")
  // Editing the restored value must not leave a stale disabled button.
  await click("restorePrompt")
  assert.match(app.innerHTML, /role="dialog".*data-action="confirm"/s)
  await click("close")
  assert.equal(draftText(), "Keep my edits")
  type("")
  await press("H", { code: "KeyH", metaKey: true, shiftKey: true })
  assert.match(app.innerHTML, /role="dialog".*id="commandQuery"/s)
  const query = new HTMLElement("commandQuery")
  type("git status", query)
  assert.match(results.innerHTML, /data-action="copyHistory:0"/)
  assert.doesNotMatch(results.innerHTML, /recallPrompt|Review the working tree/)
  type("working tree", query)
  assert.doesNotMatch(results.innerHTML, /git status/)
  await click("recallPrompt:1", results.innerHTML)
  assert.equal(draftText(), original)
  assert.equal(paramsFor("prompt.submit").length, 1)

  const followup = "Summarize the existing result"
  type(followup)
  await press("Enter")
  const second = { admission_id: "turn-2", turn_id: "second" }
  incoming("message.start", second)
  incoming("message.complete", { ...second, status: "complete", text: "The working tree is clean." })
  await settle()
  assert.match(app.innerHTML, /The working tree is clean/)
  assert.doesNotMatch(app.innerHTML, /aria-label="Turn recovery"|data-action="restorePrompt"/)
  assert.deepEqual(paramsFor("prompt.submit").map(p => p.text), [original, followup])
  assert.equal(paramsFor("session.create").length, 1)
  for (const method of ["session.steer", "tasks.command", "slash", "tool.execute"])
    assert.deepEqual(paramsFor(method), [])

  type("Check the pending change")
  await press("Enter")
  const third = { admission_id: "turn-3", turn_id: "third" }
  incoming("message.start", third)
  incoming("message.complete", { ...third, status: "error", error_surface: { code: "context_overflow" } })
  await settle()
  await click("prepareCompress")
  assert.equal(draftText(), "/compress")
  assert.deepEqual(paramsFor("slash"), [])
  await press("Enter")
  assert.deepEqual(paramsFor("slash"), [{ session_id: "chat", text: "/compress" }])
  assert.equal(paramsFor("session.usage").length, 2)
  assert.match(app.innerHTML, /Context compacted · 2 earlier turns/)
  assert.doesNotMatch(app.innerHTML, /The working tree is clean/)
  await click("restorePrompt")
  assert.equal(draftText(), "Check the pending change")
  assert.equal(paramsFor("prompt.submit").length, 3)
  assert.equal(paramsFor("session.history").length, 0)
})
