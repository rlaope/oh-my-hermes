import assert from "node:assert/strict"
import test from "node:test"
import { disconnect, rpc } from "../ui/rpc.js"

test("synchronous send failures, async rejection and disconnect release their RPC deadlines", async t => {
  const timers = new Set()
  t.mock.method(globalThis, "setTimeout", fn => { timers.add(fn); return fn })
  t.mock.method(globalThis, "clearTimeout", fn => timers.delete(fn))
  const core = { invoke() { throw Error("serialization failed") } }
  globalThis.window = { __TAURI__: {core} }
  t.after(() => { disconnect(); delete globalThis.window })
  await assert.rejects(rpc("environment"), /serialization failed/)
  assert.equal(timers.size, 0)
  core.invoke = async () => { throw Error("pipe failed") }
  await assert.rejects(rpc("environment"), /pipe failed/)
  assert.equal(timers.size, 0)
  core.invoke = async () => {}
  const pending = rpc("environment")
  assert.equal(timers.size, 1)
  disconnect()
  await assert.rejects(pending, /disconnected/)
  assert.equal(timers.size, 0)
})
