import test from "node:test"
import assert from "node:assert/strict"
import { filterShop, shopAction, shopPage } from "../ui/shop.js"

const app = () => ({ connected: true, profile: "work", epoch: 1, page: "plugins", items: [{ name: "obsidian" }] })
const plugin = (name, fields = {}) => ({
  name, title: name, description: "Connect notes", category: "tools", tier: "community", ...fields,
})
const catalog = {
  source: "bundled",
  plugins: [
    plugin("langfuse", { tier: "official", description: "Trace turns" }),
    plugin("obsidian", { tier: "verified" }),
    ...Array.from({length: 24}, (_, i) => plugin("a-tool-" + i)),
    plugin("b-model", { category: "models", title: "<Model>", description: "<unsafe>" }),
    plugin("wrong; command"), plugin("--help"),
  ],
}
const click = (s, key, send = async () => catalog) => shopAction(key, s, () => {}, () => {}, send)

test("the shop loads on demand, ranks available OMH integrations, paginates and reuses the profile catalog", async () => {
  const s = app()
  const requests = []
  const send = async (method) => { requests.push(method); return catalog }
  await click(s, "shop", send)
  assert.equal(s.page, "shop")
  const page = shopPage(s)
  assert.match(page, /Bundled catalog/)
  assert.match(page, /1–18 of 27/)
  assert.equal(page.match(/class="shopCard"/g).length, 18)
  assert.ok(page.indexOf("Langfuse") < page.indexOf("A Tool 1"))
  assert.match(page, /shopInstalled/)
  assert.doesNotMatch(page, /shop-copy-obsidian|wrong;|--help|undefined/)
  await click(s, "shop-next", send)
  assert.match(shopPage(s), /19–27 of 27/)
  await click(s, "shop-filter-omh", send)
  assert.match(shopPage(s), /1–2 of 2/)
  await click(s, "shop-filter-installed", send)
  assert.match(shopPage(s), /1–1 of 1/)
  assert.doesNotMatch(shopPage(s), /Langfuse/)
  await click(s, "shop-filter-models", send)
  assert.match(shopPage(s), /&lt;Model&gt;/)
  assert.doesNotMatch(shopPage(s), /<unsafe>/)
  s.page = "plugins"
  await click(s, "shop", send)
  assert.deepEqual(requests, ["plugins.catalog"])
})

test("search updates only the results and supports simultaneous terms across fields", async (t) => {
  const s = app()
  await click(s, "shop")
  const results = { scrollTop: 90 }
  const field = { value: "trace official" }
  const saved = globalThis.document
  t.after(() => { globalThis.document = saved })
  globalThis.document = { querySelector: (selector) => selector === "#shopQuery" ? field : results }
  filterShop(s)
  assert.match(results.innerHTML, /Langfuse/)
  assert.doesNotMatch(results.innerHTML, /Obsidian|shopQuery/)
  assert.equal(results.scrollTop, 0)
  field.value = '"><script>'
  filterShop(s)
  assert.match(results.innerHTML, /No matches/)
  assert.doesNotMatch(shopPage(s), /<script>/)
})

test("the only install affordance copies a profile-bound command for a current validated catalog row", async (t) => {
  const s = app()
  const writes = []
  const saved = Object.getOwnPropertyDescriptor(globalThis, "navigator")
  t.after(() => {
    if (saved) Object.defineProperty(globalThis, "navigator", saved)
    else delete globalThis.navigator
  })
  Object.defineProperty(globalThis, "navigator", { configurable: true,
    value: { clipboard: { writeText: async (line) => writes.push(line) } } })
  await click(s, "shop")
  for (const key of ["shop-copy-langfuse", "shop-copy-obsidian", "shop-copy---help", "shop-copy-unknown",
    "shop-copy-langfuse; touch file"]) await click(s, key)
  s.epoch++
  await click(s, "shop-copy-langfuse")
  assert.deepEqual(writes, ["hermes -p work plugins install langfuse"])
})

test("a stale reply cannot replace a different profile or re-open a dismissed shop", async () => {
  const s = app()
  let resolve
  const first = click(s, "shop", () => new Promise((done) => { resolve = done }))
  assert.match(shopPage(s), /Reading the Hermes catalog/)
  s.epoch++
  s.profile = "new"
  s.page = "plugins"
  await click(s, "shop", async () => { throw Error("hidden diagnostic") })
  resolve(catalog)
  await first
  assert.match(shopPage(s), /Catalog unavailable/)
  assert.doesNotMatch(shopPage(s), /hidden diagnostic|Langfuse/)
  s.page = "memory"
  await click(s, "shop-copy-langfuse")
  assert.equal(s.page, "memory")
})

test("the marketplace button invokes only the native fixed destination and ignores arbitrary URLs", async (t) => {
  const s = app()
  const calls = []
  const saved = globalThis.window
  t.after(() => { globalThis.window = saved })
  globalThis.window = { __TAURI__: { core: { invoke: (...args) => calls.push(args) } } }
  await click(s, "shop")
  await click(s, "shop-web-https://example.org")
  await click(s, "shop-web")
  assert.deepEqual(calls, [["desktop_marketplace"]])
})
