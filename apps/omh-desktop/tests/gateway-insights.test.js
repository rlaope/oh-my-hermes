import assert from "node:assert/strict"
import test from "node:test"
import { gatewayGraph, gatewayUsage } from "../ui/gateway-insights.js"

const bot = (name, state = "shared") => ({
  name, state, display: "", model: "gpt-local", provider: "local", platforms: [], pid: 321, host: "home",
})
const local = () => ({
  bots: [bot("home", "online"), bot("work"), bot("quiet", "offline")],
  threads: [
    { id: "2", profile: "work", platform: "slack", title: "<meeting>" },
    { id: "1", profile: "work", platform: "slack", title: "Release" },
    { id: "3", profile: "quiet", platform: "telegram", title: "Last week" },
  ],
  model: "", scope: "",
})

test("The map separates live routes and saved history, with scoped destinations", () => {
  const g = local()
  g.bots[1].platforms.push({ name: "slack", state: "connected" }, { name: "discord", state: "reconnecting" })
  const map = gatewayGraph(g)
  assert.match(map, /1 gateway · 3 bots · 3 conversations/)
  assert.match(map, /No verified gateway/)
  assert.match(map, /History only/)
  assert.match(map, /reconnecting/)
  assert.match(map, /data-gw="filter" data-key="slack" data-profile="work"\s+title="work · Slack · 2 conversations"/)
  assert.doesNotMatch(map, /data-gw="filter" data-key="discord"/)
  assert.match(map, /data-gw="thread" data-key="2"/)
  assert.match(map, /&lt;meeting&gt;/)
  assert.doesNotMatch(map, /<meeting>/)
  g.scope = "work"
  const scoped = gatewayGraph(g)
  assert.match(scoped, /PID 321 · 1 bot/)
  assert.doesNotMatch(scoped, /Last week|No verified gateway/)
  g.scope = "quiet"
  assert.doesNotMatch(gatewayGraph(g), /PID 321/)
})

test("Shared gateways collapse quiet bots and only draw the five newest thread buttons", () => {
  const g = local()
  g.bots.push(...Array.from({ length: 23 }, (_, i) => bot("bot" + i)))
  g.threads = Array.from({ length: 360 }, (_, i) => ({ id: "t" + i, profile: "bot22", platform: "discord" }))
  const map = gatewayGraph(g)
  assert.match(map, /26 bots · 360 conversations/)
  assert.match(map, /data-gw="cluster" data-key="home"/)
  assert.match(map, /data-gw="bot" data-key="bot22"/)
  assert.doesNotMatch(map, /data-gw="bot" data-key="bot21"/)
  assert.equal(map.match(/data-gw="thread"/g).length, 5)
  const expanded = gatewayGraph({ ...g, cluster: "home" })
  assert.match(expanded, /Show fewer[\s\S]*home · More bots[\s\S]*data-gw="bot" data-key="bot21"/)
})

test("Usage groups the same model and provider, preserves actual and estimated cost, and drills into profiles", () => {
  const g = local()
  const row = { model: "gpt-<x>", provider: "local", calls: 300, input: 2000, output: 400,
    cacheRead: 900, cacheWrite: 150, reasoning: 310, actual: null, estimated: .54 }
  g.usage = { issues: 1, rows: [
    { ...row, profile: "home" }, { ...row, profile: "work", actual: 1.25 }, { ...row, profile: "work", provider: "other" },
  ] }
  const html = gatewayUsage(g)
  assert.match(html, /Usage unavailable for 1 source/)
  assert.match(html, /Model &amp; provider \(2\)/)
  assert.match(html, /Input tokens<\/small><b>6,000/)
  assert.match(html, /Output tokens<\/small><b>1,200/)
  assert.match(html, /Recorded cost<\/small><b>\$1\.25/)
  assert.match(html, /Estimated cost<\/small><b>\$1\.62/)
  assert.match(html, /openai.svg/)
  assert.doesNotMatch(html, /gpt-<x>|data-gw="bot"/)
  g.model = JSON.stringify(["local", row.model])
  const open = gatewayUsage(g)
  assert.match(open, /Reasoning<\/small><b>620/)
  assert.match(open, /data-gw="bot" data-key="work"/)
  g.scope = "home"
  const scoped = gatewayUsage(g)
  assert.match(scoped, /Recorded cost<\/small><b>—/)
  assert.match(scoped, /Estimated cost<\/small><b>\$0\.54/)
  assert.match(scoped, /Reasoning<\/small><b>310/)
  assert.doesNotMatch(scoped, /data-gw="bot" data-key="work"/)
})

test("Missing and zero usage are distinguishable from pending data", () => {
  const g = { bots: [], threads: [] }
  assert.match(gatewayGraph(g), /No local bots/)
  assert.match(gatewayUsage(g), /Reading usage/)
  assert.match(gatewayUsage({ ...g, usage: { rows: [] } }), /No model usage/)
  const row = { profile: "p", model: '"<model>', actual: 0, estimated: null }
  const html = gatewayUsage({ ...g, usage: { rows: [row] } })
  assert.match(html, /Recorded cost<\/small><b>\$0\.00/)
  assert.doesNotMatch(html, /NaN|Infinity|<model>/)
})

test("The graph disambiguates duplicate display names and keeps profiles without chat history accessible", () => {
  const g = local()
  g.bots[0].display = g.bots[1].display = "Research & QA"
  g.bots[0].files = ["MEMORY.md", "USER.md"]
  g.bots[1].platforms = [{name:"discord", state:"connected"}]
  const html = gatewayGraph(g)
  assert.match(html, /Research &amp; QA · home<\/option>/)
  assert.match(html, /Research &amp; QA · work<\/option>/)
  assert.match(html, /class="gw-alias">@home</)
  assert.match(html, /class="gw-alias">@work</)
  assert.match(html, /data-gw="bot" data-key="home" title="No channel history · Open home"[^]*?2 profile files/)
  assert.match(html, /gw-connected[^>]*><i><\/i>connected/)
  assert.doesNotMatch(html, /data-gw="filter" data-key="discord"/)
})
