import test from "node:test"
import assert from "node:assert/strict"
import { routingAction, routingPage } from "../ui/routing.js"

const sdk = "claude-subscription-directsdk-experimental"
const entry = (model, reasoning_effort) => ({ model, reasoning_effort })
function snapshot() {
  const quick = [entry("other", "low"), entry("claude-haiku", "low")]
  const writing = [entry("claude-opus", "high"), entry("claude-sonnet", "medium")]
  return {
    revision: "a", backend: "default", source: "~/.omh/routing/model-chains.json",
    rows: [
      { category: "writing", origin: "default", purpose: "Prose and docs", defaults: writing, chain: writing, effective: writing },
      { category: "quick", origin: "default", purpose: "Short tasks", defaults: quick, chain: quick, effective: quick.slice().reverse() },
    ],
    models: [
      { model: "claude-haiku", label: "Haiku", wire: "claude-remote", pinned: true, efforts: ["low", "medium"], providers: [sdk], known: true, served: true },
      { model: "claude-opus", label: "Opus", efforts: ["low", "high"], providers: [sdk], known: true, served: true },
      { model: "claude-sonnet", label: "Sonnet", efforts: ["medium", "high"], providers: [sdk], known: true, served: true },
      { model: "other", label: "Other", efforts: ["low"], providers: [], known: false, served: false },
    ],
  }
}
const app = () => ({ connected: true, profile: "test", epoch: 1, drawer: true })
const click = (s, key, idx, send = async () => snapshot()) => routingAction(s, key, idx, () => {}, send)

test("entry opens the active profile and separates configured and effective preferences", async () => {
  const s = app()
  await click(s, "routing")
  assert.equal(s.page, "routing")
  assert.equal(s.drawer, false)
  const view = routingPage(s)
  assert.match(view, /Pinned to Claude subscription · claude-remote/)
  assert.match(view, /claude-color.svg/)
  assert.match(view, /model-chains.json/)
  assert.ok(view.indexOf("Writing") < view.indexOf("Quick"))
  assert.match(view, /Saved first · Other/)
  assert.doesNotMatch(view, /routingChoice/)
  await click(s, "routeCategory", "1")
  const choices = routingPage(s)
  assert.match(choices, /Other is saved first but has no matching provider/)
  assert.match(choices, /Check the DAG/)
  assert.match(choices, /id="modelQuery"/)
  assert.match(choices, /routePick:1.0.0" class="selected" disabled/)
  assert.doesNotMatch(choices, /routePick:1.3./)
})

test("one level saves exactly one category, and the reset requires confirmation", async () => {
  const s = app()
  const calls = []
  const send = async (method, params) => {
    calls.push([method, params])
    const next = snapshot()
    if (method === "routing.set") {
      const writing = next.rows[0]
      writing.origin = "override"
      writing.effective = writing.chain = [entry(params.model, params.effort)]
      next.revision = "b"
    }
    return next
  }
  await click(s, "routing", undefined, send)
  await click(s, "routeCategory", "0", send)
  assert.deepEqual(calls, [["routing.get", {}]])
  assert.match(routingPage(s), /Choose a level to save Writing immediately/)
  await click(s, "routePick", "0.2.0", send)
  assert.deepEqual(calls[1], ["routing.set", { revision: "a", category: "writing", model: "claude-sonnet", effort: "medium" }])
  assert.match(routingPage(s), /Writing saved for new delegations/)
  assert.doesNotMatch(routingPage(s), /routingPicker/)
  await click(s, "routeCategory", "0", send)
  await click(s, "routeReset", "0", send)
  assert.equal(calls.length, 2)
  assert.match(routingPage(s), /Reset Writing/)
  await click(s, "routeConfirm", "0", async (method, params) => {
    assert.deepEqual([method, params], ["routing.set", { category: "writing", revision: "b", reset: true }])
    return snapshot()
  })
  assert.equal(s.routing.rows[0].origin, "default")
})

test("Apply keeps the matched effort and rejects unavailable models or a different category", async () => {
  const s = app()
  const calls = []
  const send = async (method, params) => { calls.push([method, params]); return snapshot() }
  await click(s, "routing")
  await click(s, "routeCategory", "1")
  assert.match(routingPage(s), /routeApply:1.1/)
  assert.doesNotMatch(routingPage(s), /routeApply:1.2/)
  for (const [action, index] of [
    ["routePick", "0.1.0"], ["routePick", "1.3.0"], ["routeApply", "1.2"],
    ["routePick", "1.0.0"], ["routeConfirm", "1"],
  ]) await click(s, action, index, send)
  assert.deepEqual(calls, [])
  await click(s, "routeApply", "1.1", send)
  assert.deepEqual(calls, [["routing.set", { revision: "a", category: "quick", model: "claude-opus", effort: "low" }]])
})

test("aliases are escaped, failed writes show an error and refresh reloads", async () => {
  const s = app()
  s.profile = "<bad-profile>"
  await click(s, "routing", undefined, async () => {
    const data = snapshot()
    data.models[3].label = '<img onerror="attack">'
    return data
  })
  await click(s, "routeCategory", "1")
  assert.doesNotMatch(routingPage(s), /<bad-profile>|<img onerror/)
  await click(s, "routePick", "1.2.0", async () => { throw Error("Refresh <now>") })
  assert.match(routingPage(s), /Refresh &lt;now&gt;/)
  assert.match(routingPage(s), /routingPicker/)
  assert.equal(s.routing.revision, "a")
  await click(s, "routeRefresh")
  assert.doesNotMatch(routingPage(s), /Refresh &lt;now&gt;|routingPicker/)
})

test("offline edits and stale profile replies cannot cross connections", async () => {
  const s = app()
  await assert.rejects(click({ ...s, offline: true }, "routing"), /Connect/)
  let resolve
  let paints = 0
  const pending = routingAction(s, "routing", undefined, () => paints++,
    () => new Promise((done) => { resolve = done }))
  s.epoch++
  s.routing = null
  s.page = ""
  resolve(snapshot())
  await pending
  assert.equal(paints, 1)
  assert.equal(s.routing, null)
})
