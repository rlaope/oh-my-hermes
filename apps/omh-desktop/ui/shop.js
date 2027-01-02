import { $, esc, icon, spin } from "./art.js"
import { patchHtml } from "./domPatch.js"
import { rpc } from "./rpc.js"
import { createConnect } from "./shopConnect.js"
import { createPictures, picture } from "./shopPictures.js"
import { category, count, describe, prompts, text } from "./shopText.js"

const slice = 60
const fresh = 10 * 60 * 1000
const installMs = 11 * 60 * 1000
const tiers = ["official", "verified", "community"]
const featured = ["gmail", "slack", "notion", "googlecalendar", "googledrive", "linear"]
const appOrder = ["Communication", "Files and docs", "Work management", "Design and media", "Sales and support",
  "Commerce", "Data and monitoring", "Developer"]
const pluginOrder = ["tools", "web", "models", "memory", "automation", "voice", "platform", "desktop", "general"]
// Worth showing first to people who use OMH, when Hermes lists them.
const useful = ["hermes-memory-wiki", "langfuse", "obsidian", "agent-importers", "mcp-serve", "qdrant"]
const broken = ["expired", "failed", "revoked", "inactive"]
const reasons = {
  expired: "failExpired", sign_in: "failSignIn", not_allowed: "failNotAllowed", browser: "failBrowser",
  timeout: "failTimeout", unsupported: "failUnsupported", scan: "failScan", exists: "failExists",
  other_app: "failOtherApp", moved: "failMoved",
}
const system = () => {
  const name = String(globalThis.navigator?.platform || "")
  return /mac/i.test(name) ? "macos" : /win/i.test(name) ? "windows" : /linux/i.test(name) ? "linux" : ""
}
const systems = { macos: "macOS", linux: "Linux", windows: "Windows" }

const current = (s) => s.shop?.profile === s.profile && s.shop?.epoch === s.epoch ? s.shop : null
const ref = (kind, id) => kind + "." + encodeURIComponent(id)
const parse = (value) => {
  const at = String(value || "").indexOf(".")
  if (at < 1) return ["", ""]
  try { return [value.slice(0, at), decodeURIComponent(value.slice(at + 1))] } catch { return ["", ""] }
}
const words = (query) => query.trim().toLowerCase().split(/\s+/).filter(Boolean)
const titled = (name) => name.split(/[-_/]/).filter(Boolean).map((part) =>
  /^(ai|api|cli|llm|mcp|pdf|sdk|sql|tts|ui)$/i.test(part) ? part.toUpperCase() : part[0].toUpperCase() + part.slice(1)).join(" ")
const label = (row) => row.title && row.title !== row.name ? row.title : titled(row.name)
const rank = (row) => useful.includes(row.name) ? useful.indexOf(row.name) : useful.length + tiers.indexOf(row.tier)

function button(action, html, type = "", extra = "") {
  return '<button type="button" data-action="' + action + '" class="' + type + '"' + (extra && " " + extra) + ">" + html + "</button>"
}
const named = (value) => 'aria-label="' + esc(value) + '" title="' + esc(value) + '"'

// One look for every row, wherever it came from.
function logo(panel, kind, id, name, type = "") {
  const key = kind + ":" + id
  const tone = [...id].reduce((sum, letter) => (sum * 31 + letter.charCodeAt(0)) % 997, 7) % 5
  return '<span class="shopLogo tone' + tone + " " + type + (panel.pictures.has(key) ? " ready" : "") +
    '"><b aria-hidden="true">' + esc([...name][0] || "·") + "</b>" + (kind === "none" ? "" : picture(kind, id)) + "</span>"
}

const bannered = (panel, listed) => listed?.image && !panel.pictures.missing("banner:" + listed.name)

// A plugin has no logo of its own, so it wears its maker's GitHub picture.
// Nous' mark is left out: nothing in the catalog says others may show it.
function face(panel, listed, id, name, type = "") {
  const own = listed?.repo && !listed.repo.startsWith("https://github.com/NousResearch/")
  return logo(panel, own ? "owner" : "none", listed?.name || id, name, type + (own ? " owner" : ""))
}

const installedRow = (panel, name) => panel.mine?.find((row) => row.catalog_name === name || row.key === name || row.name === name)
const plugin = (panel, kind, id) => {
  const mine = kind === "mine" ? panel.mine?.find((row) => row.key === id) : installedRow(panel, id)
  const listed = panel.plugins.byName.get(kind === "mine" ? mine?.catalog_name || "" : id)
  return { mine, listed, name: listed ? label(listed) : titled(mine?.name || id) }
}
// Both tabs show the same plugin under different keys. Its work has one name,
// so an update started in one shows in the other and is never sent twice.
function slot(panel, key) {
  const [kind, id] = parse(key)
  if (kind === "app" || !id) return key
  const { mine } = plugin(panel, kind, id)
  return ref("plugin", mine ? mine.catalog_name || mine.key : id)
}
const working = (panel, key) => panel.jobs.get(slot(panel, key))
// A switch shows where it is going until Hermes has answered.
const turned = (panel, key, value) => panel.flips.has(slot(panel, key)) ? panel.flips.get(slot(panel, key)) : value !== false
// Hermes repeats a catalog entry's known issues among its warnings.
const warned = (listed, lines = []) => lines.map((line) => line.replace(/^Known issue: /, ""))
  .filter((line) => !listed?.known_issues?.includes(line))
const reason = (job, fallback) => text(reasons[job.reason] || fallback)

function appButton(panel, app, where = "") {
  const key = ref("app", app.slug)
  const job = panel.jobs.get(key)
  const link = panel.links.apps[app.slug]
  const type = "shopAct " + where
  if (job && job.phase !== "failed")
    return button("shop-cancel:" + key, spin + (where ? "<span>" + text("waiting") + "</span>" : ""), type + " going",
      named(text("cancelWaiting", { name: app.name })))
  if (link?.connected)
    return '<span class="' + type + ' tickMark" role="img" ' + named(text("connected")) + ">" + icon("tick") +
      (where ? "<span>" + text("connected") + "</span>" : "") + "</span>"
  const again = broken.includes(link?.status)
  return button("shop-connect:" + key, text(again ? "reconnect" : "connect"), type + (where ? " primary" : ""),
    'aria-label="' + esc(again ? text("reconnect") + ": " + app.name : text("connectNamed", { name: app.name })) + '"')
}

function appLine(panel, app) {
  const job = panel.jobs.get(ref("app", app.slug))
  if (job?.phase === "failed") return ["bad", reason(job, "failConnect")]
  if (job?.blocked) return ["bad", text("failBrowser")]
  if (job) return ["", text("waitingLine")]
  const link = panel.links.apps[app.slug]
  if (link && !link.connected && broken.includes(link.status)) return ["bad", text("needsReconnect")]
  return ["", describe(app)]
}

function pluginButton(panel, key, { mine, listed, name }, where = "") {
  const job = working(panel, key)
  const type = "shopAct " + where
  if (job?.phase === "working")
    return '<button type="button" class="' + type + ' going" aria-disabled="true" ' + named(text(mine ? "updating" : "installing")) +
      ">" + spin + (where ? "<span>" + text(mine ? "updating" : "installing") + "</span>" : "") + "</button>"
  if (mine?.update_available && mine.source !== "bundled")
    return button("shop-update:" + key, text("update"), type + (where ? " primary" : ""))
  if (mine)
    return !turned(panel, key, mine.enabled)
      ? '<span class="' + type + ' quiet">' + text("off") + "</span>"
      : '<span class="' + type + ' tickMark" role="img" ' + named(text("installed")) + ">" + icon("tick") +
        (where ? "<span>" + text("installed") + "</span>" : "") + "</span>"
  const only = listed?.platforms
  if (only?.length && system() && !only.includes(system()))
    return '<span class="' + type + ' quiet">' + esc(text("onlyOn", { systems: only.map((key) => systems[key]).join(", ") })) + "</span>"
  return button("shop-install:" + key, text("install"), type + (where ? " primary" : ""),
    'aria-label="' + esc(text("installNamed", { name })) + '"')
}

function card(panel, section, key, front, name, [tone, line], act, type = "") {
  return '<article class="shopCard ' + type + (panel.detail === key ? " sel" : "") + '" data-patch-key="' + section + "-" + key + '">' +
    button("shop-open:" + key, front + '<span class="shopText"><strong class="clip">' + esc(name) +
      '</strong><span class="shopLine ' + tone + '"' + (tone ? ' role="status"' : "") + ">" + esc(line) + "</span></span>",
    "shopOpen", 'aria-haspopup="dialog"') + act + "</article>"
}

const appCard = (panel, section, app) => card(panel, section, ref("app", app.slug), logo(panel, "app", app.slug, app.name),
  app.name, appLine(panel, app), appButton(panel, app))

function pluginCard(panel, section, kind, id, wide = false) {
  const key = ref(kind, id)
  const row = plugin(panel, kind, id)
  const job = working(panel, key)
  const { listed, mine } = row
  const line = job?.phase === "failed" ? ["bad", reason(job, mine ? "failChange" : "failInstall")]
    : ["", listed?.description || mine?.description || ""]
  const front = wide && bannered(panel, listed) ? logo(panel, "banner", id, row.name, "shopBanner")
    : face(panel, listed, id, row.name, wide ? "shopBanner" : "")
  return card(panel, section, key, front, row.name, line, pluginButton(panel, key, row), wide ? "wide" : "")
}

const grid = (html, type = "") => '<div class="shopGrid ' + type + '">' + html + "</div>"
const group = (key, title, html, type = "") => '<section class="shopGroup" data-patch-key="group-' + esc(key) + '">' +
  (title ? "<h3>" + esc(title) + "</h3>" : "") + grid(html, type) + "</section>"
const message = (html) => '<div class="shopEmpty" role="status">' + html + "</div>"
const noMatch = (panel) => message("<p>" + esc(text("noMatch", { query: panel.query.trim() })) + "</p>")
const skeleton = () => '<div class="shopGrid" aria-busy="true" aria-label="' + text("loading") + '">' +
  '<div class="shopCard shopGhost"><i></i><span><i></i><i></i></span></div>'.repeat(12) + "</div>"
const failed = (list) => message("<p>" + text("unavailable") + "</p>" + button("shop-retry", text("retry"), "soft", list.loading ? "disabled" : ""))

function appList(panel) {
  const { rows, loading, source } = panel.apps
  if (source === "unsupported") return message("<p>" + text("appsUnsupported") + "</p>")
  if (!rows.length) return loading ? skeleton() : failed(panel.apps)
  const terms = words(panel.query)
  const chosen = panel.filter.apps
  if (terms.length || chosen) {
    const found = rows.filter((row) => (!chosen || row.category === chosen) && terms.every((term) => row.search.includes(term)))
      .sort((a, b) => starts(b, terms) - starts(a, terms))
    return found.length ? group("found", "", found.map((row) => appCard(panel, "found", row)).join("")) : noMatch(panel)
  }
  const top = featured.map((slug) => rows.find((row) => row.slug === slug)).filter(Boolean)
  const groups = [...appOrder, ...new Set(rows.map((row) => row.category).filter((name) => !appOrder.includes(name)))]
  return group("popular", text("popular"), top.map((row) => appCard(panel, "popular", row)).join("")) +
    groups.map((name) => {
      const inside = rows.filter((row) => row.category === name)
      return inside.length ? group(name, category(name), inside.map((row) => appCard(panel, "all", row)).join("")) : ""
    }).join("")
}
const starts = (row, terms) => terms.length && (row.name || "").toLowerCase().startsWith(terms[0]) ? 1 : 0

function pluginList(panel) {
  return '<p class="shopHint">' + text("pluginsRun") + "</p>" + pluginRows(panel)
}

function pluginRows(panel) {
  const { rows, loading } = panel.plugins
  if (!rows.length) return loading ? skeleton() : failed(panel.plugins)
  const terms = words(panel.query)
  const chosen = panel.filter.plugins
  const web = '<p class="shopEnd">' + button("shop-web", text("web") + icon("external"), "shopLink") + "</p>"
  if (terms.length || chosen || panel.all) {
    const found = rows.filter((row) => (!chosen || row.category === chosen) && terms.every((term) => row.search.includes(term)))
    if (terms.length) found.sort((a, b) => starts(b, terms) - starts(a, terms))
    if (!found.length) return noMatch(panel)
    const rest = found.length > panel.limit
    return group("found", "", found.slice(0, panel.limit).map((row) => pluginCard(panel, "found", "plugin", row.name)).join("")) +
      (rest ? '<p class="shopEnd" id="shopMore">' + button("shop-more", text("more"), "soft") + "</p>" : web)
  }
  const curated = rows.filter((row) => row.tier !== "community")
  return group("curated", text("recommended"), curated.map((row) => pluginCard(panel, "curated", "plugin", row.name, true)).join(""), "wide") +
    '<p class="shopEnd">' + button("shop-all", text("showCommunity", { count: count(rows.length - curated.length) }), "soft") + "</p>" + web
}

function mineList(panel) {
  const terms = words(panel.query)
  const has = (...values) => terms.every((term) => values.join(" ").toLowerCase().includes(term))
  const apps = panel.apps.rows.filter((row) => (panel.links.apps[row.slug]?.status) && has(row.search))
  const mine = (panel.mine || []).filter((row) => has(row.key, row.name, row.description, row.catalog_name))
  const own = mine.filter((row) => row.source !== "bundled")
  const bundled = mine.filter((row) => row.source === "bundled")
  const list = (rows, section) => rows.map((row) => pluginCard(panel, section, "mine", row.key)).join("")
  if (!panel.mine && !apps.length) return panel.mineFailed ? failed({ loading: false }) : skeleton()
  if (terms.length && !apps.length && !mine.length) return noMatch(panel)
  return (apps.length ? group("apps", text("tabApps"), apps.map((row) => appCard(panel, "mine", row)).join("")) : "") +
    (own.length ? group("own", text("tabPlugins"), list(own, "own")) : "") +
    (!apps.length && !own.length && !terms.length ? message("<p>" + text("noneInstalled") + "</p>") : "") +
    (bundled.length ? group("bundled", text("builtIn"), list(bundled, "bundled")) : "")
}

function chips(panel) {
  if (panel.tab === "installed") return ""
  const order = panel.tab === "apps" ? appOrder : pluginOrder
  const present = new Set(panel[panel.tab].rows.map((row) => row.category))
  const names = order.filter((name) => present.has(name))
  if (names.length < 2) return '<div class="shopChips" aria-hidden="true"></div>'
  return '<div class="shopChips" role="group" aria-label="' + text("categories") + '">' + ["", ...names].map((name) =>
    button("shop-filter:" + encodeURIComponent(name), esc(name ? category(name) : text("all")), "shopChip",
      'aria-pressed="' + (panel.filter[panel.tab] === name) + '"')).join("") + "</div>"
}

const switchRow = (action, title, on) => '<button type="button" role="switch" aria-checked="' + !!on + '" data-action="' + action +
  '" class="shopSwitch"><span>' + esc(title) + "</span><i></i></button>"
const facts = (title, lines) => lines.length ? '<div class="shopFacts"><h4>' + title + "</h4><ul>" +
  lines.map((line) => "<li>" + esc(line) + "</li>").join("") + "</ul></div>" : ""

function appDetail(panel, slug) {
  const app = panel.apps.rows.find((row) => row.slug === slug)
  if (!app) return ""
  const key = ref("app", slug)
  const job = panel.jobs.get(key)
  const link = panel.links.apps[slug]
  const accounts = panel.accounts[slug] || []
  const asks = link?.connected ? prompts(slug) : []
  const [tone, line] = appLine(panel, app)
  const waiting = job && job.phase !== "failed"
  return '<div class="shopFace">' + logo(panel, "app", slug, app.name, "big") + "<div><h3>" + esc(app.name) + "</h3><small>" +
    esc(category(app.category)) + "</small></div></div>" + '<p class="shopAbout">' + esc(describe(app)) + "</p>" +
    appButton(panel, app, "full") +
    '<p class="shopNote ' + tone + '" role="status">' + (tone || waiting ? esc(line) : "") + "</p>" +
    (waiting && job.url ? button("shop-page", text("openAgain"), "shopLink") : "") +
    (asks.length ? '<div class="shopFacts"><h4>' + text("tryIt") + "</h4>" + asks.map((ask, index) =>
      button("shop-try:" + index, "<span>" + esc(ask) + "</span>" + icon("arrow"), "shopAsk")).join("") + "</div>" : "") +
    (accounts.length ? '<div class="shopFacts"><h4>' + text("accounts") + "</h4>" + accounts.map((account, index) =>
      '<div class="row shopAccount"><span class="clip">' + esc(panel.sure === ref("account", account.id)
        ? text("disconnectAsk") : account.label || text("account")) + "</span>" +
      (panel.sure === ref("account", account.id)
        ? button("shop-sure", text("disconnect"), "shopLink bad") + button("shop-keep", text("keep"), "shopLink") + "</div>" :
      (broken.includes(account.status) ? button("shop-repair:" + index, text("reconnect"), "shopLink") : "") +
      button("shop-disconnect:" + index, text("disconnect"), "shopLink", account.busy ? "disabled" : "") + "</div>")).join("") +
      (link?.connected && !waiting ? button("shop-another", text("addAccount"), "shopLink") : "") + "</div>" : "") +
    (link?.connected ? switchRow("shop-allow", text("allow"), turned(panel, key, link.enabled)) : "") + noted(panel, key)
}

function noted(panel, key) {
  const note = panel.notes.get(slot(panel, key))
  return note ? '<div class="shopNote ' + (note.bad ? "bad" : "") + '" role="status">' +
    note.lines.map((line) => "<p>" + esc(line) + "</p>").join("") + "</div>" : ""
}

function pluginDetail(panel, kind, id) {
  const key = ref(kind, id)
  const { mine, listed, name } = plugin(panel, kind, id)
  if (!mine && !listed) return ""
  const job = working(panel, key)
  const can = listed?.capabilities || {}
  const own = mine && mine.source !== "bundled"
  const lines = [
    can.provides_tools && (can.provides_tools.length === 1 ? text("toolOne") : text("tools", { count: can.provides_tools.length })), can.provides_hooks && text("hooks"),
    can.provides_middleware && text("middleware"), can.requires_env && text("needsKey", { names: can.requires_env.join(", ") }),
  ].filter(Boolean)
  const review = job?.phase === "confirm" ? job.review : null
  const asks = review ? review.capabilities.length
    ? facts(text(mine ? "updateAsks" : "asksFor"), review.capabilities)
    : '<p class="shopNote">' + text("nothingExtra") + "</p>" : ""
  const act = job?.phase === "checking"
    ? '<button type="button" class="shopAct full going" aria-disabled="true">' + spin + "<span>" + text("checking") + "</span></button>"
    : review ? button("shop-approve", text(mine ? "approveUpdate" : "install"), "shopAct full primary")
      : pluginButton(panel, key, { mine, listed, name }, "full")
  return (bannered(panel, listed) ? logo(panel, "banner", listed.name, name, "shopBanner") : "") +
    '<div class="shopFace">' + (bannered(panel, listed) ? "" : face(panel, listed, id, name, "big")) +
    "<div><h3>" + esc(name) + "</h3><small>" +
    esc([listed && text(listed.tier), category(listed?.category || ""), mine?.version || listed?.version].filter(Boolean).join(" · ")) +
    '</small></div></div><p class="shopAbout">' + esc(listed?.description || mine?.description || "") + "</p>" +
    (!mine || review ? '<p class="shopNote">' + (!mine && listed?.tier === "community" ? text("communityNote") + " " : "") +
      text("runsCode") + "</p>" : "") +
    (mine ? "" : facts(text("canDo"), lines)) +
    facts(text("knownIssues"), [...listed?.known_issues || [], ...warned(listed, review?.warnings)]) + asks + act +
    (job?.phase === "failed" ? '<p class="shopNote bad" role="status">' + esc(reason(job, mine ? "failChange" : "failInstall")) +
      (job.detail && !reasons[job.reason] ? "<br><small>" + esc(job.detail) + "</small>" : "") + "</p>" : "") + noted(panel, key) +
    (mine ? switchRow("shop-toggle", text("turnedOn"), turned(panel, key, mine.enabled)) : "") + (panel.sure === "remove"
    ? '<div class="shopSure" role="group"><p>' + esc(text("removeAsk", { name })) + "</p>" +
      button("shop-keep", text("keep"), "soft") + button("shop-sure", text("remove"), "soft bad") + "</div>"
    : '<div class="row shopLinks">' + (listed?.repo ? '<button type="button" class="shopLink" data-action="url" data-url="' +
      esc(listed.repo) + '">' + text("source") + "</button>" : "") +
    (own ? button("shop-remove", text("remove"), "shopLink bad end", job?.phase === "working" ? "disabled" : "") : "") + "</div>")
}

function detail(panel) {
  const [kind, id] = parse(panel.detail)
  const html = !panel.detail ? "" : kind === "app" ? appDetail(panel, id) : pluginDetail(panel, kind, id)
  return html ? '<aside class="shopPanel scroll" role="dialog" aria-label="' + text("details") + '" data-patch-key="shop-panel">' +
    button("shop-close", icon("x"), "icon shopClose", named(text("close"))) + '<div data-patch-key="in-' + panel.detail + '">' +
    html + "</div></aside>" : ""
}

function question(panel) {
  const ask = panel.ask
  const app = ask && panel.apps.rows.find((row) => row.slug === ask.slug)
  if (!app) return ""
  const waiting = ask.phase === "waiting"
  const line = waiting ? text("nousWaiting") : ask.reason ? reason(ask, "failConnect") : text("nousText", { name: app.name })
  return '<div class="shopShade" data-patch-key="shop-ask"><section role="dialog" aria-modal="true" aria-labelledby="shopAskTitle" class="shopAskBox">' +
    '<div class="shopMarks" aria-hidden="true"><span class="shopMark omh">OMH</span><i></i><span class="shopMark">Nous</span><i></i>' +
    logo(panel, "app", app.slug, app.name, "big") + '</div><h3 id="shopAskTitle">' + esc(text("nousTitle", { name: app.name })) +
    '</h3><p role="status" class="' + (ask.reason || ask.blocked ? "bad" : "") + '">' + esc(ask.blocked ? text("failBrowser") : line) +
    (waiting && ask.code ? "<br>" + esc(text("nousCode", { code: ask.code })) : "") + "</p>" + (waiting
    ? '<button type="button" class="shopAct full going" aria-disabled="true">' + spin + "<span>" + text("waiting") + "</span></button>"
    : button("shop-nous:continue", text("nousContinue"), "shopAct full primary")) +
    (waiting || ask.ended ? button("shop-page", text("openAgain"), "shopLink" + (waiting ? "" : " off"), ask.url ? "" : "disabled")
      : button("shop-nous:guest", text("nousGuest"), "shopLink", 'aria-describedby="shopGuestNote"')) +
    // The line keeps its place while waiting, so the box does not jump.
    (ask.ended ? "" : '<small id="shopGuestNote" class="' + (waiting ? "off" : "") + '">' + text("nousGuestNote") + "</small>") +
    button("shop-nous:later", text(waiting ? "cancel" : "nousLater"), "shopLink dim") + "</section></div>"
}

function inner(panel) {
  const tabs = [["apps", "tabApps"], ["plugins", "tabPlugins"], ["installed", "tabInstalled"]]
  const find = { apps: "searchApps", plugins: "searchPlugins", installed: "searchInstalled" }[panel.tab]
  return '<div class="shopMain"><div class="shopHead"><h2>' + text("title") + '</h2><div class="row shopBar">' +
    '<div class="shopTabs" role="tablist" aria-label="' + text("tabs") + '">' + tabs.map(([key, name]) =>
    '<button type="button" role="tab" data-action="shop-tab:' + key + '" aria-controls="shopResults" aria-selected="' + (panel.tab === key) +
    '" tabindex="' + (panel.tab === key ? 0 : -1) + '">' + text(name) + "</button>").join("") +
    '</div><label class="row shopQuery">' + icon("search") +
    '<input id="shopQuery" type="search" autocomplete="off" spellcheck="false" maxlength="160" aria-label="' + text(find) +
    '" placeholder="' + text(find) + '" value="' + esc(panel.query) + '"></label></div>' + chips(panel) + "</div>" +
    '<div id="shopResults" class="scroll" role="tabpanel"><div data-patch-key="list-' + panel.tab + '">' +
    { apps: appList, plugins: pluginList, installed: mineList }[panel.tab](panel) + "</div></div></div>" + detail(panel) + question(panel)
}

export function shopPage(s) {
  const panel = current(s)
  return '<section id="shopRoot" class="newpanel shopPage">' + (panel ? inner(panel) : "") + "</section>"
}

// Everything a repaint of the page needs afterwards. Safe to call after any paint.
export function shopPainted(s) {
  const panel = current(s)
  if (s.page !== "shop" || !panel || typeof document === "undefined") return
  panel.pictures.sync($("#shopRoot"))
  const more = $("#shopMore")
  if (!more || typeof IntersectionObserver === "undefined") return
  panel.more ||= new IntersectionObserver((entries) => {
    if (!entries.some((entry) => entry.isIntersecting) || current(s) !== panel) return
    panel.limit += slice
    panel.paint()
  }, { rootMargin: "500px" })
  panel.more.disconnect()
  panel.more.observe(more)
}

function painter(s, panel, render) {
  const at = (action) => $('#shopRoot [data-action="' + action + '"]')
  return (focus = "") => {
    if (current(s) !== panel || s.page !== "shop") return
    const root = typeof document === "undefined" ? null : $("#shopRoot")
    if (!root) return render()
    const inside = root.contains(document.activeElement)
    const held = inside && document.activeElement.dataset.action || ""
    patchHtml(root, inner(panel))
    shopPainted(s)
    if (focus === "ask") return at("shop-nous:continue")?.focus()
    // What was open may be gone, as after removing a plugin.
    if (focus) return (at(focus) || $("#shopQuery"))?.focus({ preventScroll: true })
    // A button that became a tick, or a closed dialog, hands the keyboard to the card it belongs to.
    if (inside && !root.contains(document.activeElement))
      (held && at(held) || panel.detail && at("shop-close") || at("shop-cancel:" + panel.last) || at("shop-open:" + panel.last))
        ?.focus({ preventScroll: true })
  }
}

function toTop() {
  const list = typeof document === "undefined" ? null : $("#shopResults")
  if (list) list.scrollTop = 0
}

export function filterShop(s) {
  const panel = current(s)
  const field = $("#shopQuery")
  if (!panel || !field) return
  panel.query = field.value.slice(0, 160)
  panel.limit = slice
  panel.paint()
  toTop()
}

function applyApps(panel, data) {
  panel.apps.source = data.source || ""
  if (data.unchanged || !Array.isArray(data.apps) || !data.apps.length) return
  panel.apps.revision = data.revision
  panel.pictures.retry(true)
  panel.apps.rows = data.apps.filter((row) => typeof row?.slug === "string" && typeof row.name === "string").map((row) => ({
    ...row, search: [row.name, row.slug, row.description, describe(row), row.category, category(row.category)].join(" ").toLowerCase(),
  })).sort((a, b) => a.name.localeCompare(b.name))
}

function applyPlugins(panel, data) {
  panel.plugins.source = data.source || ""
  if (data.unchanged || !Array.isArray(data.plugins) || !data.plugins.length) return
  panel.plugins.revision = data.revision
  panel.pictures.retry(true)
  panel.plugins.rows = data.plugins.filter((row) => typeof row?.name === "string" && tiers.includes(row.tier)).map((row) => ({
    ...row, search: [row.name, row.title, row.description, row.category, category(row.category), text(row.tier), row.tier, row.repo]
      .join(" ").toLowerCase(),
  })).sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name))
  panel.plugins.byName = new Map(panel.plugins.rows.map((row) => [row.name, row]))
}

// One lost answer is asked for again before anything is said about it.
async function read(panel, send, method, params) {
  const ask = async () => {
    const answer = await send(method, params)
    if (answer.ok === false && !["unsupported", "sign_in"].includes(answer.reason) || answer.source === "unavailable") throw new Error(method)
    return answer
  }
  try {
    return await ask()
  } catch {
    await panel.pause(1200)
    return ask()
  }
}

// The last good list first, the live one behind it. Both end up in the same place.
async function loadList(panel, list, method, apply, send) {
  if (list.loading) return
  list.loading = true
  try {
    if (!list.rows.length) {
      panel.paint()
      apply(panel, await send(method, { cached: true }).catch(() => ({})))
      if (list.rows.length) panel.paint()
    }
    apply(panel, await read(panel, send, method, list.revision ? { known: list.revision } : {}))
    list.at = Date.now()
  } catch {
    // Whatever is on screen stays. An empty list says so below.
  } finally {
    list.loading = false
    panel.paint()
  }
}

async function loadLinks(panel, send) {
  const answer = await read(panel, send, "apps.state").catch(() => null)
  if (!answer?.ok) return
  panel.links = { identity: answer.identity, apps: answer.apps || {} }
  panel.paint()
}

async function loadMine(panel, send) {
  try {
    const answer = await read(panel, send, "plugins.list")
    panel.mine = (answer.plugins || []).filter((row) => typeof row.key === "string" || typeof row.name === "string")
      .map((row) => ({ ...row, key: row.key || row.name, name: row.name || row.key }))
    panel.mineFailed = false
  } catch {
    panel.mineFailed = !panel.mine
  }
  panel.paint()
}

async function loadAccounts(panel, slug, send) {
  const answer = await read(panel, send, "apps.accounts", { slug }).catch(() => null)
  if (!answer?.ok) return
  panel.accounts[slug] = answer.accounts
  panel.paint()
}

function create(s, tools) {
  const { send, render } = tools
  const panel = {
    profile: s.profile, epoch: s.epoch, tab: "apps", query: "", filter: { apps: "", plugins: "" }, limit: slice, all: false,
    apps: { rows: [] }, plugins: { rows: [], byName: new Map() }, mine: null, links: { identity: "", apps: {} },
    accounts: {}, jobs: new Map(), notes: new Map(), flips: new Map(), detail: "", sure: "", last: "", ask: null,
    line: Promise.resolve(),
  }
  panel.here = () => current(s) === panel
  panel.pause = tools.wait || ((ms) => new Promise((done) => setTimeout(done, ms)))
  panel.paint = painter(s, panel, render)
  panel.pictures = createPictures(send, () => panel.paint())
  panel.connect = createConnect({
    panel, send, openPage: tools.openPage, paint: panel.paint, wait: tools.wait,
    alive: () => current(s) === panel && s.page === "shop",
    connected(slug) {
      panel.links.apps[slug] = { enabled: true, ...panel.links.apps[slug], connected: true, status: "active" }
      panel.notes.delete(ref("app", slug))
      if (panel.detail !== ref("app", slug)) delete panel.accounts[slug]
      if (!panel.detail && panel.last === ref("app", slug) && prompts(slug).length) panel.detail = ref("app", slug)
      panel.paint()
      void loadLinks(panel, send)
      if (panel.detail === ref("app", slug)) void loadAccounts(panel, slug, send)
    },
  })
  return panel
}

// Plugins

function finish(panel, key, answer) {
  const at = slot(panel, key)
  panel.jobs.delete(at)
  if (answer.ok) {
    const [kind, id] = parse(key)
    const lines = [answer.missing_env?.length && text("missingKey", { names: answer.missing_env.join(", ") }),
      answer.restart && text("restartNote"), ...warned(plugin(panel, kind, id).listed, answer.warnings)].filter(Boolean)
    lines.length ? panel.notes.set(at, { lines }) : panel.notes.delete(at)
    // Something to read opens the panel, unless the person has gone on to something else.
    if (lines.length && (!panel.detail || panel.last === key)) show(panel, key)
  } else if (answer.reason === "confirm") {
    panel.jobs.set(at, { phase: "confirm", review: answer.review })
    show(panel, key)
  } else panel.jobs.set(at, { phase: "failed", reason: answer.reason, detail: answer.detail })
}

// Hermes changes plugins one at a time. Each one is sent when the one before it
// has answered, so its own time starts with its work. One still waiting when
// the profile changes is never sent: it was meant for the other profile.
function inLine(panel, work) {
  const next = panel.line.then(() => panel.here() ? work() : { ok: false })
    .catch(() => ({ ok: false, reason: "failed", lost: true }))
  panel.line = next
  return next
}

async function change(panel, key, method, params, send) {
  const at = slot(panel, key)
  panel.jobs.set(at, { phase: "working" })
  panel.notes.delete(at)
  panel.paint()
  const answer = await inLine(panel, () => send(method, params, installMs))
  // No answer in time can still be done. The list Hermes keeps is the answer.
  const unsure = answer.lost || answer.reason === "timeout"
  if (answer.ok || unsure) await loadMine(panel, send)
  const [kind, id] = parse(key)
  const { mine } = plugin(panel, kind, id)
  if (unsure && { "plugins.install": mine, "plugins.remove": !mine, "plugins.update": mine && !mine.update_available }[method])
    answer.ok = true
  panel.jobs.delete(at)
  finish(panel, key, answer)
  panel.paint()
}

async function review(panel, key, name, send) {
  show(panel, key)
  panel.jobs.set(slot(panel, key), { phase: "checking" })
  panel.paint("shop-close")
  const answer = await send("plugins.review", { name }, installMs).catch(() => ({ ok: false, reason: "failed" }))
  // Closed while Hermes was looking: the person moved on.
  if (panel.detail !== key) {
    panel.jobs.delete(slot(panel, key))
    return panel.paint()
  }
  finish(panel, key, !answer.ok ? answer : answer.agent ? { reason: "confirm", review: answer } : { reason: "other_app" })
  panel.paint(globalThis.document?.activeElement?.dataset?.action === "shop-close" ? "shop-approve" : "")
}

const waitingFor = (panel, key) => ["working", "checking"].includes(working(panel, key)?.phase)

function show(panel, key) {
  panel.detail = key
  panel.sure = ""
}

export async function shopAction(action, value, s, tools) {
  if (!s.connected || s.offline) return
  const { render } = tools
  const send = tools.send || rpc
  let panel = current(s)
  if (action === "shop") {
    const first = !panel
    if (s.shop && first) s.shop.pictures?.close()
    panel ||= s.shop = create(s, { ...tools, send })
    Object.assign(s, { page: "shop", modal: null, drawer: false, menu: "" })
    render()
    shopPainted(s)
    panel.pictures.retry()
    panel.connect.resume()
    void loadLinks(panel, send)
    void loadMine(panel, send)
    const stale = (list) => !list.rows.length || Date.now() - (list.at || 0) > fresh
    return Promise.all([
      stale(panel.apps) && loadList(panel, panel.apps, "apps.catalog", applyApps, send),
      stale(panel.plugins) && loadList(panel, panel.plugins, "plugins.catalog", applyPlugins, send),
    ])
  }
  if (!panel || s.page !== "shop") return
  const [kind, id] = parse(value)
  const open = parse(panel.detail)
  if (id) panel.last = value
  if (action === "shop-web") return tools.invoke("desktop_marketplace")
  if (action === "shop-retry") {
    void loadLinks(panel, send)
    void loadMine(panel, send)
    return Promise.all([loadList(panel, panel.apps, "apps.catalog", applyApps, send),
      loadList(panel, panel.plugins, "plugins.catalog", applyPlugins, send)])
  }
  if (action === "shop-tab" && ["apps", "plugins", "installed"].includes(value)) {
    panel.tab = value
    panel.all = false
    panel.limit = slice
    panel.paint("shop-tab:" + value)
    return toTop()
  }
  if (action === "shop-filter" && panel.filter[panel.tab] !== undefined) {
    panel.filter[panel.tab] = decodeURIComponent(value || "")
    panel.all = false
    panel.limit = slice
    panel.paint()
    return toTop()
  }
  if (action === "shop-all") { panel.all = true; panel.paint(); return toTop() }
  if (action === "shop-more") { panel.limit += slice; return panel.paint() }
  if (action === "shop-close") return closeDetail(panel)
  if (action === "shop-open") {
    show(panel, value)
    panel.paint("shop-close")
    if (kind === "app" && panel.links.apps[id]?.status) await loadAccounts(panel, id, send)
    return
  }
  // Apps
  if (action === "shop-connect" && panel.apps.rows.some((row) => row.slug === id)) {
    const row = panel.links.apps[id]
    return panel.connect.connect(id, { find: row && !row.connected && (async () => {
      if (broken.includes(row.status) && !panel.accounts[id]) await loadAccounts(panel, id, send)
      return panel.accounts[id]?.find((account) => broken.includes(account.status))?.id
    }) })
  }
  if (action === "shop-cancel") return panel.connect.cancel(id)
  if (action === "shop-page") return panel.connect.reopen()
  if (action === "shop-nous" && panel.ask) {
    if (value === "continue" && panel.ask.phase === "ask") return panel.connect.signIn()
    if (value === "guest" && panel.ask.phase === "ask") return panel.connect.guest()
    if (value === "later") {
      const back = "shop-connect:" + ref("app", panel.ask.slug)
      panel.connect.dismiss()
      return panel.paint(back)
    }
    return
  }
  if (action === "shop-try") {
    const line = prompts(open[1])[Number(value)]
    return line && tools.draft(line)
  }
  if (action === "shop-keep") return keep(panel)
  if (action === "shop-sure" && !panel.sure) return
  // A card names its own plugin. Every other button belongs to the open panel.
  const named = ["shop-install", "shop-update"].includes(action)
  if (open[0] === "app" && !named) {
    const slug = open[1]
    const account = panel.accounts[slug]?.[Number(value)]
    if (action === "shop-repair" && account) return panel.connect.connect(slug, { account: account.id })
    if (action === "shop-another" && panel.links.apps[slug]?.connected) return panel.connect.connect(slug, { another: true })
    if (action === "shop-disconnect" && account && !account.busy) return doubt(panel, ref("account", account.id))
    if (action === "shop-sure") return disconnect(panel, slug, send)
    if (action === "shop-allow" && panel.links.apps[slug])
      return flip(panel, () => panel.links.apps[slug], (enabled) => send("apps.allow", { slug, enabled }), () => loadLinks(panel, send))
    return
  }
  // Plugins
  const key = named ? value : panel.detail
  const [from, target] = parse(key)
  const { mine, listed } = plugin(panel, from, target)
  // The panel was closed while Hermes still looks at this plugin: show it again.
  if (named && working(panel, key)?.phase === "checking") {
    show(panel, key)
    return panel.paint("shop-close")
  }
  if (waitingFor(panel, key)) return
  if (action === "shop-install" && listed && !mine)
    return listed.tier === "community" ? review(panel, key, listed.name, send)
      : change(panel, key, "plugins.install", { name: listed.name }, send)
  if (action === "shop-approve" && working(panel, key)?.phase === "confirm") {
    const approved = working(panel, key).review.sha
    return mine ? change(panel, key, "plugins.update", { key: mine.key, approved }, send)
      : change(panel, key, "plugins.install", { name: listed.name, approved }, send)
  }
  if (!mine) return
  if (action === "shop-update") return change(panel, key, "plugins.update", { key: mine.key }, send)
  if (action === "shop-toggle")
    return flip(panel, () => plugin(panel, from, target).mine,
      (enable) => inLine(panel, () => send("plugins.toggle", { key: mine.key, enable }, installMs)), () => loadMine(panel, send))
  if (action === "shop-remove" && mine.source !== "bundled") return doubt(panel, "remove")
  if (action === "shop-sure") {
    panel.sure = ""
    await change(panel, key, "plugins.remove", { key: mine.key }, send)
    // An entry of the catalog stays, to install again. Anything else is gone.
    if (panel.detail === key && !plugin(panel, from, target).mine && (from === "mine" || !listed)) closeDetail(panel)
  }
}

// Removing and disconnecting ask once, in the place of the button that was pressed.
function doubt(panel, what) {
  panel.sure = what
  panel.paint("shop-keep")
}

function keep(panel) {
  const [kind, id] = parse(panel.sure)
  const at = kind === "account" ? panel.accounts[parse(panel.detail)[1]]?.findIndex((row) => row.id === id) : -1
  panel.sure = ""
  panel.paint(at >= 0 ? "shop-disconnect:" + at : "shop-remove")
}

async function disconnect(panel, slug, send) {
  const account = panel.accounts[slug]?.find((row) => panel.sure === ref("account", row.id))
  panel.sure = ""
  if (!account) return panel.paint()
  account.busy = true
  panel.paint()
  const answer = await send("apps.disconnect", { slug, account: account.id }).catch(() => ({ ok: false }))
  if (answer.ok) {
    panel.accounts[slug] = panel.accounts[slug].filter((row) => row.id !== account.id)
    if (!panel.accounts[slug].some((row) => row.status === "active")) delete panel.links.apps[slug]
    void loadLinks(panel, send)
  } else {
    account.busy = false
    panel.notes.set(ref("app", slug), { bad: true, lines: [text("failChange")] })
  }
  panel.paint()
}

// A switch moves at once. When the answer is no, or none came, Hermes' own list says where it is.
async function flip(panel, row, write, reread) {
  const at = slot(panel, panel.detail)
  if (panel.flips.has(at)) return
  const wanted = row().enabled === false
  panel.flips.set(at, wanted)
  panel.notes.delete(at)
  panel.paint()
  const answer = await write(wanted).catch(() => ({ ok: false }))
  if (!answer.ok) await reread()
  const now = row()
  if (answer.ok && now) now.enabled = wanted
  panel.flips.delete(at)
  if (!answer.ok && now && (now.enabled !== false) !== wanted)
    panel.notes.set(at, { bad: true, lines: [text(reasons[answer.reason] || "failChange")] })
  else if (answer.restart) panel.notes.set(at, { lines: [text("restartNote")] })
  panel.paint()
}

function closeDetail(panel) {
  const key = panel.detail
  show(panel, "")
  if (working(panel, key)?.phase === "confirm") panel.jobs.delete(slot(panel, key))
  panel.paint("shop-open:" + key)
}

export function shopFocused(s) {
  const panel = current(s)
  if (panel && s.page === "shop") panel.connect.focus()
}

// True when the key was used here. Everything else keeps its usual meaning.
export function shopKey(event, s) {
  const panel = current(s)
  if (!panel || s.page !== "shop" || s.modal || s.menu || event.metaKey || event.ctrlKey || event.altKey) return false
  const at = document.activeElement
  const box = $(".shopAskBox")
  const used = () => { event.preventDefault(); return true }
  if (event.key === "Escape") {
    if (panel.ask) {
      const back = "shop-connect:" + ref("app", panel.ask.slug)
      panel.connect.dismiss()
      panel.paint(back)
    } else if (panel.sure) keep(panel)
    else if (panel.detail) closeDetail(panel)
    else if (panel.query && at?.id === "shopQuery") {
      at.value = ""
      filterShop(s)
    } else return false
    return used()
  }
  if (box) {
    const inside = [...box.querySelectorAll("button:not([disabled])")]
    const step = event.key === "Tab" ? (event.shiftKey ? -1 : 1) : { ArrowDown: 1, ArrowUp: -1 }[event.key]
    if (!step) return false
    inside[(inside.indexOf(at) + step + inside.length) % inside.length]?.focus()
    return used()
  }
  const arrow = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key]
  if (!arrow || !at) return false
  if (at.getAttribute("role") === "tab" && arrow[0]) {
    const tabs = [...at.parentElement.children]
    const next = tabs[(tabs.indexOf(at) + arrow[0] + tabs.length) % tabs.length]
    next.click()
    return used()
  }
  const cards = [...document.querySelectorAll("#shopResults .shopOpen")]
  if (at.id === "shopQuery" && arrow[1] === 1 && cards.length) { cards[0].focus(); return used() }
  const card = at.closest("#shopResults .shopCard")
  if (!card) return false
  const from = card.getBoundingClientRect()
  let best = null
  for (const open of cards) {
    const to = open.parentElement.getBoundingClientRect()
    const dx = to.left - from.left, dy = to.top - from.top
    const ahead = arrow[0] ? Math.abs(dy) < 4 && dx * arrow[0] > 4 : dy * arrow[1] > 4
    const far = arrow[0] ? Math.abs(dx) : Math.abs(dy) * 10 + Math.abs(dx)
    if (ahead && (!best || far < best.far)) best = { open, far }
  }
  if (best) best.open.focus()
  else if (arrow[1] === -1) $("#shopQuery")?.focus()
  return used()
}
