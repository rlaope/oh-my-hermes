import test from "node:test"
import assert from "node:assert/strict"
import { contextDialog, contextOptions, compactTokens, modelFamilies, preferredVariant, rememberVariant, draftVariant, parseTokens } from "../ui/modelContext.js"
import { pickedModel, modelButton, levels } from "../ui/controls.js"
import { windowPicker } from "../ui/windowPicker.js"
import { menu } from "../ui/views.js"
import { conversation, observe } from "../ui/state.js"

const provider = "openai-codex"
const basic = { provider, model: "gpt-6-astra", context: 272000, efforts: ["low","medium"] }
const large = { provider, model: "gpt-6-astra-900k", context: 872000, efforts: ["high","max"] }
const opus = { provider: "claude", model: "claude-opus-5-6[1m]", provider_name: "Claude Code" }
const small = { provider: "claude", model: "claude-opus-5-6", context: 200000 }
const other = { ...basic, provider: "direct" }
const models = [basic, large, opus, small, other]
const state = () => ({
  c: conversation({ info: { ...basic, reasoning_effort: "high" } }),
  connection: { reasoning_options: ["low","medium","high","max"] },
  profile: "a", profileKey: "profile-home", menu: "models", epoch: 1,
  models: modelFamilies(models),
})
test("compact display, exact IDs and account-specific Max without merging providers", () => {
  const s = state()
  assert.equal(s.models.length, 3)
  assert.equal(pickedModel(s), large)
  assert.deepEqual(levels(s), ["high","max"])
  assert.deepEqual(contextOptions(s, large).map(o => o.label), ["Max · 872K", "272K"])
  assert.match(menu(s), /Max · 872K/)
  s.c.info = opus
  assert.match(modelButton(s.c), />Opus 5.6</)
  assert.doesNotMatch(modelButton(s.c).replace(/<[^>]*>/g, ""), /\[1m\]/)
  assert.match(menu(s), /Max · 1M/)
  assert.match(menu(s), /claude-opus-5-6\[1m\]/)
  assert.equal(compactTokens(1050000), "1.05M")
  assert.equal(compactTokens(112345), "112,345")
  assert.equal(compactTokens(Infinity), "")
})
test("custom context accepts displayed counts and exact shorthand without rounding", () => {
  for (const n of [1, 64000, 112345, 1000000, 1050000, 1234000])
    assert.equal(parseTokens(compactTokens(n)), n)
  assert.equal(parseTokens(" 128 k "), 128000)
  assert.equal(parseTokens("0.125m"), 125000)
  for (const text of ["", "0", "1.2", "1.0001K", "-2", "1e3", "128,00", "NaN", "Infinity", "9007199254740992"])
    assert.equal(parseTokens(text), null)
})
test("an existing session keeps its actual route until explicitly changed", () => {
  const s = state()
  s.c.id = "open"
  assert.equal(pickedModel(s), basic)
  assert.deepEqual(levels(s), ["low","medium"])
  const options = contextOptions(s, basic)
  assert.equal(options.find(o => o.selected).label, "272K")
  assert.equal(options[0].route, large)
  s.c.running = true
  assert.match(menu(s), /id="contextWindow"[^>]*disabled/)
})
test("native preferences are profile-specific and select only available gateway routes", () => {
  const map = new Map(), row = modelFamilies(models)[0]
  const store = {getItem:k=>map.get(k),setItem:(k,v)=>map.set(k,v),removeItem:k=>map.delete(k)}
  assert.deepEqual(draftVariant(basic, {models}, "a", store), { provider, model: large.model })
  rememberVariant("a", row, basic, store)
  assert.equal(preferredVariant("a", row, store), basic)
  assert.equal(preferredVariant("b", row, store), large)
  assert.equal(draftVariant(basic, {models}, "a", store), null)
  assert.equal(draftVariant(other, {models}, "a", store), null)
  assert.equal(draftVariant({model: basic.model}, {models}, "a", store), null)
  assert.equal(draftVariant(basic, {models: [basic, {...large, unavailable:true}]}, "b", store), null)
  assert.equal(draftVariant(large, {models: [basic]}, "b", store), null)
  assert.equal(preferredVariant("a", modelFamilies([large])[0], store), large)
  rememberVariant("a", row, large, store)
  assert.equal(preferredVariant("a", row, store), large)
})
test("a stored limit offers Max, valid presets and a bounded custom edit", () => {
  const s = state()
  s.c.info = opus
  s.windowInfo = { ...opus, maximum: 1000000, minimum: 64000, override: 112345, editable: true }
  const list = contextOptions(s, opus)
  assert.equal(list.filter(item => item.selected).length, 1)
  assert.equal(list.find(item => item.selected).label, "112,345")
  assert.equal(list.find(item => item.route === small).label, "200K")
  assert.deepEqual(list.filter(item => item.tokens).map(item => item.tokens), [112345,64000,128000,256000,512000])
  assert.equal(list.at(-1).custom, true)
  assert.match(contextDialog({...s,profile:"<admin>"}, opus, s.windowInfo, null), /64,000 – 1,000,000/)
  assert.doesNotMatch(contextDialog({...s,profile:"<admin>"}, opus, s.windowInfo, null), /<admin>/)
  s.windowInfo = { ...opus, reason:"Managed", editable:false }
  assert.doesNotMatch(menu(s), /Custom…/)
  s.c.info = {...opus, usage: {context_used: 15301, context_max:128000}}
  assert.match(menu(s), /15,301 \/ 128K used/)
  assert.equal(contextOptions(s, opus)[0].label, "128K")
})
test("confirm the exact provider and route, then reload the active session only after success", async () => {
  const s = state(), calls = [], applied = []
  s.c.id = "tab-1"
  s.windowInfo = { ...basic, minimum:64000, maximum:272000, editable:true, revision:"latest" }
  const picker = windowPicker(s, { valid: c => c === s.c, render() {}, notify() {},
    modal: (title, text, data) => { s.modal = data },
    call: async (c, method, params) => {
      calls.push([method,params])
      if (method === "model.context.set") return {override:params.tokens}
      if (method === "session.window") return {context_max:128000}
      throw Error(method)
    },
    switchModel: async (route, confirm, effort, done) => {applied.push(route); await done(route)} })
  const index = contextOptions(s, basic).findIndex(o => o.tokens === 128000)
  globalThis.document = {querySelector: () => null}
  try {
    await picker.choose(index)
    assert.equal(calls.length, 0)
    const edit = s.modal.windowEdit
    await picker.save(edit)
    assert.deepEqual(calls[0], ["model.context.set", {model: basic.model, provider, revision:"latest", tokens:128000, confirmed:true}])
    assert.deepEqual(applied, [{model:basic.model,provider}])
    assert.equal(s.c.info.usage.context_max, 128000)
    s.epoch++
    await picker.save(edit)
    assert.equal(calls.length, 2)
  } finally { delete globalThis.document }
})
test("late context results cannot cross a profile or model boundary", { timeout: 4000 }, async () => {
  for (const switchProfile of [true,false]) {
    const s = state()
    let start, finish
    const started = new Promise(resolve => { start = resolve })
    const pending = new Promise(resolve => { finish = resolve })
    const picker = windowPicker(s, { valid: c => c === s.c, call: () => { start(); return pending } })
    picker.inspect()
    await started
    if (switchProfile) s.epoch++
    else s.modelPick = opus
    finish({override:64000})
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(s.windowInfo, null)
  }
})
test("context usage follows the observed session model and turn", () => {
  const c = conversation({info: opus})
  c.turn = "current"
  const usage = {model:opus.model, context_max:1000000, context_used:63000}
  assert.equal(observe(c, "session.usage", {usage,admission_id:"previous"}), false)
  assert.equal(observe(c, "session.usage", {usage:{...usage,model:basic.model}}), false)
  assert.equal(observe(c, "session.usage", {usage}), true)
  assert.equal(c.info.usage, usage)
})
