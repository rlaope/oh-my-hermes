import test from "node:test"
import assert from "node:assert/strict"
import { shopAction, shopKey, shopPage } from "../ui/shop.js"
import { tables } from "../ui/shopText.js"

// The words follow the system language, so a test run fixes one.
Object.defineProperty(globalThis, "navigator", { configurable: true, value: { language: "en-US", platform: "MacIntel" } })

const catalogs = {
  "apps.catalog": { source: "live", revision: "a1", apps: [
    { slug: "gmail", name: "Gmail", description: "Read mail", category: "Communication" },
    { slug: "turso", name: "Turso", description: "Manage <SQLite>", category: "Developer" },
    { slug: "ramp_mcp", name: "Ramp", description: "Use Ramp through Hermes", category: "Developer" },
  ] },
  "plugins.catalog": { source: "live", revision: "p1", plugins: [
    { name: "langfuse", title: "langfuse", description: "Trace turns", category: "tools", tier: "official", repo: "https://github.com/NousResearch/langfuse" },
    { name: "obsidian", title: "Obsidian", description: "Notes", category: "tools", tier: "verified", repo: "https://github.com/a/obsidian" },
    { name: "windows-only", title: "", description: "", category: "tools", tier: "verified", repo: "", platforms: ["windows"] },
    ...Array.from({ length: 150 }, (_, i) => ({ name: "made-" + i, title: "", description: "Community", category: "web", tier: "community",
      repo: "https://github.com/b/made", known_issues: ["Slow <start>"], capabilities: { provides_tools: ["x", "y"] } })),
  ] },
  "apps.state": { ok: true, available: true, identity: "none", apps: {} },
  "plugins.list": { plugins: [{ key: "obsidian", name: "obsidian", catalog_name: "obsidian", enabled: true, source: "git" }] },
  "apps.accounts": { ok: true, accounts: [{ id: "c1", label: "me@example.com", active: true, status: "active" }] },
}

// The gateway side is a table of answers. A list is used up one call at a time.
function setup(answers = {}, fields = {}) {
  const s = { connected: true, profile: "work", epoch: 1, page: "", ...fields }
  const calls = [], opened = [], drafts = [], invoked = []
  const tools = {
    render() {}, wait: () => new Promise((done) => setImmediate(done)),
    invoke: (name) => { invoked.push(name) }, draft: (line) => drafts.push(line),
    openPage: async (url) => { opened.push(url); return answers.browser !== false },
    send: async (method, params) => {
      calls.push([method, params])
      let answer = answers[method] ?? catalogs[method]
      if (Array.isArray(answer)) answer = answer.length > 1 ? answer.shift() : answer[0]
      if (typeof answer === "function") answer = await answer(params)
      if (answer instanceof Error) throw answer
      return structuredClone(answer ?? { ok: true })
    },
  }
  const press = (key) => {
    const at = key.indexOf(":")
    return shopAction(at < 0 ? key : key.slice(0, at), at < 0 ? "" : key.slice(at + 1), s, tools)
  }
  return { s, calls, opened, drafts, invoked, press, page: () => shopPage(s), sent: (method) => calls.filter(([name]) => name === method) }
}
const settle = async (check) => {
  for (let i = 0; i < 200 && !check(); i++) await new Promise((done) => setImmediate(done))
  assert.ok(check(), "never settled: " + check)
}
const cardOf = (html, key) => html.match(new RegExp('<article[^>]*data-patch-key="[^"]*-' + key.replace(".", "\\.") + '".*?</article>'))?.[0] || ""
const noDom = (t) => {
  const saved = globalThis.document
  t.after(() => { if (saved) globalThis.document = saved; else delete globalThis.document })
}

test("apps come first, grouped by category, with one action on each card", async () => {
  const h = setup()
  await h.press("shop")
  const page = h.page()
  assert.match(page, /data-action="shop-tab:apps"[^>]*aria-selected="true"/)
  assert.ok(page.indexOf(tables.en.popular) < page.indexOf("Turso"))
  assert.match(page, /Manage &lt;SQLite&gt;/)
  for (const card of page.match(/<article.*?<\/article>/g)) assert.equal(card.match(/shopAct /g).length, 1)
  assert.doesNotMatch(page, /Nous|undefined|role="alert"/)
  await h.press("shop-filter:Developer")
  assert.doesNotMatch(cardOf(h.page(), "app.gmail"), /./)
})

test("official and verified plugins show first and thousands of others never render at once", async () => {
  const h = setup()
  await h.press("shop")
  await h.press("shop-tab:plugins")
  let page = h.page()
  assert.equal(page.match(/<article/g).length, 3)
  assert.match(cardOf(page, "plugin.obsidian"), /tickMark/)
  assert.match(cardOf(page, "plugin.windows-only"), /Windows only/)
  assert.doesNotMatch(cardOf(page, "plugin.langfuse"), /owner:/)
  assert.match(page, /150 community plugins/)
  await h.press("shop-all")
  assert.equal(h.page().match(/<article/g).length, 60)
  await h.press("shop-more")
  assert.equal(h.page().match(/<article/g).length, 120)
  h.s.shop.query = "made-149"
  assert.equal(h.page().match(/<article/g).length, 1)
  h.s.shop.query = '"><script>'
  assert.doesNotMatch(h.page(), /<script>/)
  await h.press("shop-web")
  assert.deepEqual(h.invoked, ["desktop_marketplace"])
})

test("the kept list shows at once and a failed refresh behind it says nothing", async () => {
  let fail
  const h = setup({ "apps.catalog": (params) => params.cached ? catalogs["apps.catalog"] : new Promise((_, no) => { fail = () => no(Error("secret detail")) }) })
  const opening = h.press("shop")
  await settle(() => fail)
  assert.match(h.page(), /Gmail/)
  fail()
  fail = null
  await settle(() => fail)
  fail()
  await opening
  assert.match(h.page(), /Gmail/)
  assert.doesNotMatch(h.page(), /secret|shop-retry/)
})

test("one lost read is repeated quietly, and only an empty screen offers one retry", async () => {
  const broken = { source: "unavailable", apps: [] }
  const h = setup({ "apps.catalog": [broken, broken, catalogs["apps.catalog"]] })
  await h.press("shop")
  assert.match(h.page(), /Gmail/)
  const empty = setup({ "apps.catalog": broken })
  await empty.press("shop")
  assert.equal(empty.page().match(/shop-retry/g).length, 1)
  assert.match(empty.page(), new RegExp(tables.en.unavailable))
})

test("a known account goes straight to the browser and ends in a tick with example prompts", async () => {
  const h = setup({
    "apps.connect": { ok: true, op: "o1", state: "initiated", url: "https://example.com/sign-in" },
    "apps.status": [{ ok: true, state: "pending" }, { ok: false, reason: "failed" }, { ok: true, state: "connected" }],
    "apps.state": [{ ok: true, identity: "known", apps: {} }, { ok: true, identity: "known", apps: { gmail: { connected: true, enabled: true, status: "active" } } }],
  })
  await h.press("shop")
  const going = h.press("shop-connect:app.gmail")
  assert.match(cardOf(h.page(), "app.gmail"), /shop-cancel:app\.gmail/)
  await going
  assert.deepEqual(h.opened, ["https://example.com/sign-in"])
  assert.match(cardOf(h.page(), "app.gmail"), /tickMark/)
  assert.doesNotMatch(h.page(), /shopAskBox/)
  await h.press("shop-try:0")
  assert.deepEqual(h.drafts, [tables.en["try:gmail:1"]])
  assert.equal(h.calls.some(([method]) => /prompt|message/.test(method)), false)
})

test("the first connection asks once, signs in to Nous and continues without another press", async () => {
  const h = setup({
    "apps.connect": [{ ok: false, reason: "choose" }, { ok: true, op: "o1", state: "initiated", url: "https://example.com/app" }],
    "nous.start": { ok: true, id: 4 },
    "nous.status": [{ ok: true, state: "starting" }, { ok: true, state: "code", url: "https://example.com/nous", code: "AB-12" },
      { ok: true, state: "code", url: "https://example.com/nous", code: "AB-12" }, { ok: true, state: "completed" }],
    "apps.status": { ok: true, state: "connected" },
  })
  await h.press("shop")
  await h.press("shop-connect:app.gmail")
  assert.match(h.page(), /Gmail connects through Nous/)
  assert.deepEqual(h.opened, [])
  await h.press("shop-nous:continue")
  assert.deepEqual(h.opened, ["https://example.com/nous", "https://example.com/app"])
  assert.equal(h.sent("apps.connect").some(([, params]) => params.guest), false)
  assert.doesNotMatch(h.page(), /shopAskBox/)
})

test("not now creates nothing, and connecting without signing in is its own explicit choice", async () => {
  const h = setup({ "apps.connect": (params) => params.guest ? { ok: true, op: "o", state: "connected" } : { ok: false, reason: "choose" } })
  await h.press("shop")
  await h.press("shop-connect:app.gmail")
  await h.press("shop-nous:later")
  assert.equal(h.calls.some(([method, params]) => method.startsWith("nous.") || params?.guest), false)
  await h.press("shop-connect:app.gmail")
  await h.press("shop-nous:guest")
  assert.deepEqual(h.sent("apps.connect").at(-1)[1], { slug: "gmail", guest: true })
})

test("pressing again cancels, and a page that arrives late is never opened", async () => {
  let answer
  const h = setup({ "apps.connect": () => new Promise((done) => { answer = done }) })
  await h.press("shop")
  const going = h.press("shop-connect:app.gmail")
  await settle(() => answer)
  await h.press("shop-cancel:app.gmail")
  assert.match(cardOf(h.page(), "app.gmail"), /shop-connect:app\.gmail/)
  answer({ ok: true, op: "o9", state: "initiated", url: "https://example.com/late" })
  await going
  assert.deepEqual(h.opened, [])
  assert.deepEqual(h.sent("apps.cancel"), [["apps.cancel", { op: "o9" }]])
})

test("polling stops on leaving the screen and after a profile switch", async () => {
  for (const leave of [(s) => { s.page = "memory" }, (s) => { s.epoch++ }]) {
    const h = setup({ "apps.connect": { ok: true, op: "o1", state: "initiated", url: "https://example.com/x" },
      "apps.status": { ok: true, state: "pending" } })
    await h.press("shop")
    const going = h.press("shop-connect:app.gmail")
    await settle(() => h.sent("apps.status").length > 1)
    leave(h.s)
    await going
    const before = h.sent("apps.status").length
    await new Promise((done) => setTimeout(done, 20))
    assert.equal(h.sent("apps.status").length, before)
  }
})

test("a failed connect puts one short reason on the same card and keeps the button", async () => {
  const h = setup({ "apps.connect": { ok: false, reason: "not_allowed", detail: "token=abc" } })
  await h.press("shop")
  await h.press("shop-connect:app.gmail")
  const card = cardOf(h.page(), "app.gmail")
  assert.match(card, new RegExp(tables.en.failNotAllowed.replace("'", "(&#39;|')")))
  assert.match(card, /shop-connect:app\.gmail/)
  assert.doesNotMatch(h.page(), /token=abc/)
})

test("a verified plugin installs with one press; a consent request stops for an answer", async () => {
  const h = setup({ "plugins.install": [{ ok: true, missing_env: ["LANGFUSE_KEY"] }] })
  await h.press("shop")
  await h.press("shop-tab:plugins")
  await h.press("shop-install:plugin.langfuse")
  assert.deepEqual(h.sent("plugins.install"), [["plugins.install", { name: "langfuse" }]])
  assert.match(h.page(), /Add LANGFUSE_KEY/)
  const asks = setup({ "plugins.install": [{ ok: false, reason: "confirm", review: { sha: "abc", capabilities: ["Replace <tools>"] } }, { ok: true }] })
  await asks.press("shop")
  await asks.press("shop-tab:plugins")
  await asks.press("shop-install:plugin.langfuse")
  assert.match(asks.page(), /Replace &lt;tools&gt;/)
  assert.equal(asks.sent("plugins.install").length, 1)
  await asks.press("shop-approve")
  assert.deepEqual(asks.sent("plugins.install").at(-1)[1], { name: "langfuse", approved: "abc" })
})

test("a community plugin shows what it does and its known issues before anything is installed", async () => {
  const h = setup({ "plugins.review": { ok: true, sha: "def", agent: true, capabilities: [] } })
  await h.press("shop")
  await h.press("shop-tab:plugins")
  await h.press("shop-all")
  await h.press("shop-install:plugin.made-3")
  assert.equal(h.sent("plugins.install").length, 0)
  const page = h.page()
  assert.match(page, /Adds 2 tools/)
  assert.match(page, /Slow &lt;start&gt;/)
  assert.doesNotMatch(page, /Nous/)
  await h.press("shop-approve")
  assert.deepEqual(h.sent("plugins.install")[0][1], { name: "made-3", approved: "def" })
  const scan = setup({ "plugins.install": { ok: false, reason: "scan" } })
  await scan.press("shop")
  await scan.press("shop-tab:plugins")
  await scan.press("shop-install:plugin.langfuse")
  assert.match(cardOf(scan.page(), "plugin.langfuse"), /security scan/)
  assert.equal(scan.sent("plugins.install").length, 1)
})

test("closing the panel while Hermes checks a plugin does not bring it back", async () => {
  let answer
  const h = setup({ "plugins.review": () => new Promise((done) => { answer = done }) })
  await h.press("shop")
  await h.press("shop-tab:plugins")
  await h.press("shop-all")
  const going = h.press("shop-install:plugin.made-3")
  await settle(() => answer)
  await h.press("shop-close")
  answer({ ok: true, sha: "def", agent: true, capabilities: [] })
  await going
  assert.doesNotMatch(h.page(), /shopPanel/)
})

test("a switch moves at once and goes back when Hermes refuses", async () => {
  let answer
  const h = setup({ "plugins.toggle": () => new Promise((done) => { answer = done }) })
  await h.press("shop")
  await h.press("shop-tab:plugins")
  await h.press("shop-open:plugin.obsidian")
  const going = h.press("shop-toggle")
  await settle(() => answer)
  assert.match(h.page(), /aria-checked="false"/)
  answer({ ok: false, reason: "failed" })
  await going
  assert.match(h.page(), /aria-checked="true"/)
  assert.deepEqual(h.sent("plugins.toggle"), [["plugins.toggle", { key: "obsidian", enable: false }]])
})

test("an answer for another profile is never painted", async () => {
  let answer
  const h = setup({ "apps.catalog": () => new Promise((done) => { answer = done }) })
  const first = h.press("shop")
  await settle(() => answer)
  h.s.epoch++
  h.s.profile = "home"
  assert.doesNotMatch(h.page(), /Gmail/)
  answer(catalogs["apps.catalog"])
  await settle(() => h.sent("apps.catalog").length > 1)
  answer(catalogs["apps.catalog"])
  await first
  assert.doesNotMatch(h.page(), /Gmail/)
})

test("names that are not in the list start nothing", async () => {
  const h = setup()
  await h.press("shop")
  const before = h.calls.length
  for (const key of ["shop-connect:app.unknown", "shop-install:plugin.unknown", "shop-remove", "shop-approve", "shop-try:0",
    "shop-disconnect:0", "shop-connect:%E0%A4%A"]) await h.press(key)
  assert.equal(h.calls.length, before)
})

test("escape closes the question first, then the panel, then leaves the key to the app", async (t) => {
  noDom(t)
  const h = setup({ "apps.connect": { ok: false, reason: "choose" } })
  await h.press("shop")
  await h.press("shop-open:app.gmail")
  await h.press("shop-connect:app.gmail")
  globalThis.document = { activeElement: null, querySelector: () => null }
  const press = () => shopKey({ key: "Escape", preventDefault() {} }, h.s)
  assert.equal(press(), true)
  assert.doesNotMatch(h.page(), /shopAskBox/)
  assert.match(h.page(), /shopPanel/)
  assert.equal(press(), true)
  assert.doesNotMatch(h.page(), /shopPanel/)
  assert.equal(press(), false)
})
