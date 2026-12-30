import test from "node:test"
import assert from "node:assert/strict"
import { setImmediate as settle } from "node:timers/promises"

test("installation requires consent, supports cancellation and rediscovers an existing profile", async () => {
  const events = {}
  const storage = new Map()
  const name = { value: "김희망", focus() {} }
  let html = "", loadingPaints = 0, allowMessages
  const connected = new Promise(resolve => { allowMessages = resolve })
  const app = {
    get innerHTML() { return html },
    set innerHTML(value) {
      html = value
      if (value.includes("Finding Hermes")) loadingPaints++
    },
    addEventListener: (k, cb) => { events[k] = cb },
  }
  const installed = []
  let profileReady = false
  const profile = { name: "work", configured: true, omh: true }
  const env = { profile: "work", profiles: [profile], hermes: true }
  const connection = []
  const sessions = []
  Object.defineProperty(globalThis, "navigator", { value: { platform: "MacIntel" }, configurable: true })
  globalThis.document = {
    addEventListener: app.addEventListener, documentElement: { addEventListener() {} },
    querySelectorAll: () => [], querySelector: (key) => key === "#app" ? app : key === "#displayName" ? name : null, hasFocus: () => true,
  }
  globalThis.matchMedia = () => ({ matches: true, addEventListener() {} })
  globalThis.localStorage = { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) }
  globalThis.window = {
    addEventListener() {},
    __TAURI__: {
      event: { listen(key, handler) {
        app.addEventListener(key, handler)
        if (key === "omh-message") return connected
      } },
      core: {
        async invoke(command, args) {
          if (command === "desktop_setup") return installed.push(args)
          const { id, method, params } = args.request
          if (!profileReady) throw new Error("OMH was not found. Install OMH.")
          if (method === "connect") connection.push(params.profile)
          if (method === "session.create" || method === "prompt.submit") sessions.push(method)
          const result = { environment: env, connect: {}, "session.list": { sessions: [] } }[method] || {}
          events["omh-message"]({ payload: { id, result } })
        },
      },
    },
  }
  async function click(key) {
    assert.ok(app.innerHTML.includes('data-action="' + key + '"'), "Missing " + key)
    events.click({ target: { closest: () => ({ dataset: { action: key } }) } })
    await settle()
  }
  await import("../ui/desktop.js")
  await settle()
  assert.ok(events["tauri://drag-drop"])
  assert.match(app.innerHTML, /Finding Hermes/)
  allowMessages()
  await settle()
  assert.equal(loadingPaints, 1)
  await click("setup")
  assert.match(app.innerHTML, /Open Terminal/)
  assert.doesNotMatch(app.innerHTML, /draftLocation/)
  await click("close")
  assert.deepEqual(installed, [])
  await click("setup")
  await click("confirm")
  assert.deepEqual(installed, [{ mode: "install", profile: "default" }])
  assert.match(app.innerHTML, /Finish setup in Terminal/)
  profileReady = true
  await click("retry")
  assert.deepEqual(connection, ["work"])
  assert.match(app.innerHTML, /id="draft"/)
  assert.doesNotMatch(app.innerHTML, /projectChoice|class="subject clip"/)
  assert.match(app.innerHTML, /What should Hermes call you/)
  await click("saveName")
  assert.equal(storage.get("omh.desktop.displayName.v1.work"), "김희망")
  assert.match(app.innerHTML, /김희망/)
  assert.doesNotMatch(app.innerHTML, /id="displayName"/)
  assert.match(app.innerHTML, /class="draftLocation".*?>This Computer<.*?data-action="project".*?>No Project</s)
  assert.doesNotMatch(app.innerHTML, /data-action="send"[^>]*disabled/)
  assert.deepEqual(sessions, [])
  await click("profiles")
  await click("editName")
  await click("clearName")
  assert.equal(storage.get("omh.desktop.displayName.v1.work"), "")
  assert.doesNotMatch(app.innerHTML, /김희망/)
  assert.equal(installed.length, 1)
})
