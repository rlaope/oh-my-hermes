import test from "node:test"
import assert from "node:assert/strict"
import { intro, setupStep } from "../ui/welcome.js"
import { wingPose } from "../ui/flight.js"

const setup = { setupAvailable: true, profile: "writer" }
const env = p => ({ hermes: true, profiles: [{ name: "writer", ...p }] })

test("missing OMH offers setup only on supported hosts and never on an arbitrary error", () => {
  const state = { ...setup, missingRuntime: true }
  assert.match(intro(state), /data-action="setup".*Install Oh-My-Hermes/)
  assert.doesNotMatch(intro({ ...state, setupAvailable: false }), /data-action="setup"/)
  assert.equal(setupStep({ ...setup, error: "Disconnected" }), null)
  assert.match(intro({ ...state, setupOpened: "install" }), /Finish setup in Terminal.*Check again.*Reopen Terminal/)
  assert.doesNotMatch(intro({ ...state, busy: "Opening Terminal" }), /data-action="setup"/)
})

test("hosts without the Mac installer guide setup and return to the actual profile", () => {
  const missing = { ...setup, setupAvailable:false, missingRuntime:true }
  assert.match(intro(missing), /omh setup.*Check again.*Installation guide/)
  const profile = { ...missing, missingRuntime:false, env:env({configured:true, omh:false, model:"claude-opus-5-6[1m]"}) }
  assert.match(intro(profile), /Opus 5\.6.*Check again/)
  assert.doesNotMatch(intro(profile), /\[1m\]|data-action="connect"|on this Mac/)
  profile.env.profiles[0].omh = true
  assert.match(intro(profile), /data-action="connect"/)
  assert.doesNotMatch(intro(profile), /Installation guide/)
})

test("first run differentiates an absent gateway, profile setup, and missing plugin", () => {
  const pending = { ...setup, env: env({ configured: false }) }
  assert.equal(setupStep({ ...pending, env: { ...pending.env, hermes: false } }).mode, "install")
  assert.equal(setupStep(pending).mode, "configure")
  const existing = { ...setup, env: env({ configured: true, omh: false }) }
  assert.equal(setupStep(existing).mode, "connect")
  assert.match(setupStep(existing).consent, /writer/)
  assert.doesNotMatch(intro(existing), /Install Oh-My-Hermes/)
  assert.match(intro(existing), /data-action="offline"/)
  assert.equal(setupStep({ ...existing, connected: true }), null)
  const active = { ...setup, env: env({ configured: true, omh: true, model: "a<bad>" }) }
  assert.equal(setupStep(active), null)
  assert.match(intro(active), /a&lt;bad&gt;.*data-action="connect"/)
})

test("the wings unfold once, have a periodic idle pose and stay still with reduced motion", () => {
  assert.equal(wingPose(0).open, 0)
  assert.ok(wingPose(0.38).open > 0.2)
  assert.equal(wingPose(1.5).open, 1)
  assert.equal(wingPose(3).disperse, 1)
  assert.deepEqual(wingPose(0, true), wingPose(8, true))
  for (const key of ["breath", "beat"]) assert.ok(Math.abs(wingPose(3)[key] - wingPose(11)[key]) < 1e-8)
})
