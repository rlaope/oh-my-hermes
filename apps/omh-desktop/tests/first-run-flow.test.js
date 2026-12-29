import test from "node:test"
import assert from "node:assert/strict"
import { setImmediate as settle } from "node:timers/promises"

test("installation requires consent, supports cancellation and rediscovers an existing profile", async () => {
  const events = {}
  const app = { innerHTML: "", addEventListener: (k, cb) => { events[k] = cb } }
  const installed = []
  let profileReady = false
  const profile = { name: "work", configured: true, omh: true }
  const env = { profile: "work", profiles: [profile], hermes: true }
  const connection = []
  Object.defineProperty(globalThis, "navigator", { value: { platform: "MacIntel" }, configurable: true })
  globalThis.document = {
    addEventListener: app.addEventListener, documentElement: { addEventListener() {} },
    querySelectorAll: () => [], querySelector: (key) => key === "#app" ? app : null, hasFocus: () => true,
  }
  globalThis.matchMedia = () => ({ matches: true, addEventListener() {} })
  globalThis.localStorage = { getItem: () => null, setItem() {} }
  globalThis.window = {
    addEventListener() {},
    __TAURI__: {
      event: { listen: app.addEventListener },
      core: {
        async invoke(command, args) {
          if (command === "desktop_setup") return installed.push(args)
          const { id, method, params } = args.request
          if (!profileReady) throw new Error("OMH was not found. Install OMH.")
          if (method === "connect") connection.push(params.profile)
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
  await click("setup")
  assert.match(app.innerHTML, /Open Terminal/)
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
  assert.doesNotMatch(app.innerHTML, /Choose project|projectChoice/)
  assert.equal(installed.length, 1)
})
