import assert from "node:assert/strict"
import test from "node:test"
import { modelLabel, distinctModelLabels } from "../ui/modelLabel.js"
import { botHeader, matching, rail, threadHeader } from "../ui/gateway-view.js"
import { gatewayGraph, gatewayUsage } from "../ui/gateway-insights.js"
import { routingPage } from "../ui/routing.js"

const opus = "anthropic/claude-opus-5-6[1m]"

test("context variants share a compact brand label, without hiding versions or snapshots", () => {
  for (const [raw, label] of [
    [opus, "Opus 5.6"],
    ["Opus 5.6 [1M]", "Opus 5.6"],
    ["@provider:claude-haiku-4-5[200k]", "Haiku 4.5"],
    ["openrouter/anthropic/claude-sonnet-5-6-20260401", "Sonnet 5.6 20260401"],
    ["claude-opus-5-6:beta", "Opus 5.6:beta"],
    ["Claude Fable 5.2", "Fable 5.2"],
    ["openai/gpt-6-astra-900k", "GPT-6 Astra"],
    ["gpt-5.6-sol-2026-07-09-900k", "GPT-5.6 Sol 2026-07-09"],
    ["gpt-4o-mini", "GPT-4o Mini"],
    ["google/gemini-3.8-flash", "Gemini 3.8 Flash"],
    ["deepseek/deepseek-flash", "DeepSeek Flash"],
    ["DeepSeek V4.1 Flash", "DeepSeek V4.1 Flash"],
    ["lab/analytics-900k", "lab/analytics-900k"],
    ["my-opus-5-6[preview]", "my-opus-5-6[preview]"],
    ["local/Qwen4:Q5_K_M", "local/Qwen4:Q5_K_M"],
    [null, ""],
  ]) assert.equal(modelLabel(raw), label, raw)
})

test("routes sharing a model label remain distinguishable, scoped by provider", () => {
  const base = opus.replace("[1m]", "")
  const rows = [
    { model: opus, provider: "anthropic" }, { model: base, provider: "anthropic" },
    { model: opus, provider: "openrouter" },
  ]
  assert.deepEqual(distinctModelLabels(rows), [opus, base, "Opus 5.6"])
  const usage = gatewayUsage({ bots: [], usage: { rows } })
  assert.match(usage, /Model &amp; provider \(3\)/)
  for (const label of [opus, base, "Opus 5.6"]) assert.ok(usage.includes(">" + label + "</b>"))
})

test("the gateway preserves raw model search and titles while displaying clean names", () => {
  const bot = { name: "demo", state: "offline", platforms: [], files: [], model: opus }
  const thread = { profile: "demo", platform: "slack", title: "Notes", model: opus }
  const g = { tab: "bots", bots: [bot], threads: [thread], query: "opus 5.6", limit: 10 }
  for (const query of [g.query, opus, "[1m]"]) {
    assert.deepEqual(matching({ ...g, query }), [bot])
    assert.deepEqual(matching({ ...g, query, tab: "conversations" }), [thread])
  }
  for (const html of [rail(g, [bot]), botHeader(g, bot), threadHeader(thread), gatewayGraph(g)]) {
    assert.ok(html.includes(opus))
    assert.ok(html.includes("Opus 5.6"))
    assert.ok(!html.replace(/<[^>]*>/g, "").includes("[1m]"))
  }
})

test("the routing picker displays friendly labels without modifying exact aliases", () => {
  const model = Object.freeze({ model: opus, label: "Claude Opus 5.6 [1M]", providers: ["anthropic"], efforts: ["high"] })
  const chain = [{ model: opus, reasoning_effort: "high" }]
  const row = { category: "writing", purpose: "Writing", effective: chain, chain }
  const routing = { dialog: "routingPicker", models: [model], rows: [row], selected: 0 }
  const html = routingPage({ menu: "routingPicker", routing })
  assert.match(html, /Opus 5.6 · High/)
  assert.ok(html.includes('title="' + opus + '"'))
  assert.ok(!html.replace(/<[^>]*>/g, "").toLowerCase().includes("[1m]"))
  assert.equal(routing.models[0], model)
})
