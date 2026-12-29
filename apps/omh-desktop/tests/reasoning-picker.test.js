import assert from "node:assert/strict"
import test from "node:test"
import { modelEffort, navigateModels } from "../ui/controls.js"

test("the picker marks the actual level and suppresses unsupported choices", () => {
  const info = { model: "alpha", provider: "sample", reasoning_effort_wire: "high" }
  const s = { c: { info }, modelPick: { ...info, efforts: ["none", "high"] } }
  const html = modelEffort(s)
  assert.match(html, /aria-pressed="true" aria-label="Use alpha · High"/)
  assert.equal(html.match(/class="effortMark"/g).length, 2)
  s.modelPick = { model: "beta", provider: "sample", efforts: [] }
  const fixed = modelEffort(s)
  assert.match(fixed, /Model default/)
  assert.match(fixed, /data-action="useModel"/)
  assert.doesNotMatch(fixed, /data-action="effortChoice:/)
})

test("keyboard browsing previews models and returns to search when the model is filtered out", () => {
  let focused, clicked
  const row = type => ({
    closest: () => picker, matches: selector => selector.split(", ").includes(type),
    focus() { focused = this }, click() { clicked = this },
  })
  const search = { ...row("input"), id: "modelQuery" }
  const model = row(".choice"), level = row(".effortChoice")
  const picker = {
    querySelector: selector => selector === "#modelQuery" ? search : null,
    querySelectorAll: selector => selector === ".choice:not([hidden]):enabled" ? [model] : [],
  }
  assert.equal(navigateModels(search, "arrowdown"), true)
  assert.equal(focused, model)
  assert.equal(navigateModels(model, "arrowright"), true)
  assert.equal(clicked, model)
  assert.equal(navigateModels(level, "arrowleft"), true)
  assert.equal(focused, search)
  assert.equal(navigateModels(search, "arrowleft"), false)
})
