import { $, btn, esc, icon, spin } from "./art.js"
import { rpc } from "./rpc.js"

const pageSize = 18
const slug = /^[a-z0-9_][a-z0-9_-]{0,63}$/
const profile = /^[a-z0-9][a-z0-9_-]{0,63}$/
const sources = { live: "Live catalog", cache: "Cached catalog", bundled: "Bundled catalog" }
const tiers = ["official", "verified", "community"]
const categories = {
  memory: "memory", tools: "term", automation: "clock", models: "box", web: "globe", voice: "mic",
  platform: "chat", general: "puzzle", desktop: "grid",
}
// Highlight complementary capabilities only when Hermes actually lists them.
const useful = ["hermes-memory-wiki", "langfuse", "obsidian", "agent-importers", "mcp-serve", "qdrant"]
const title = (name) => name.charAt(0).toUpperCase() + name.slice(1)
const display = (row) => row.title && row.title !== row.name
  ? row.title : row.name.split(/[-_]/).map(title).join(" ")
const rank = (row) => useful.includes(row.name) ? useful.indexOf(row.name) : useful.length + tiers.indexOf(row.tier)
const installed = (list) => new Set((list || []).flatMap((item) => [item.key, item.name]).filter(Boolean))
const current = (s) => s.shop?.profile === s.profile && s.shop?.epoch === s.epoch ? s.shop : null
const command = (panel, name) => profile.test(panel.profile) && slug.test(name)
  ? "hermes -p " + panel.profile + " plugins install " + name : ""

function card(panel, row) {
  const present = panel.installed.has(row.name)
  const text = command(panel, row.name)
  const category = Object.hasOwn(categories, row.category) ? row.category : "general"
  return '<article class="shopCard"><div class="row shopTitle">' +
    icon(categories[category], "shopGlyph") + '<strong class="clip" title="' + esc(row.name) + '">' +
    esc(display(row)) + '</strong><span class="shopTier ' + row.tier + '">' + title(row.tier) +
    '</span></div><p title="' + esc(row.description) + '">' + esc(row.description || row.name) +
    '</p><div class="row shopFooter"><span class="clip">' + title(category) +
    (useful.includes(row.name) ? " · For OMH" : "") + '</span>' +
    (present ? '<span class="shopInstalled">' + icon("tick") + "Installed</span>" :
      btn("shop-copy-" + row.name, icon("file") + "Copy install", "shopCopy",
        text ? "Copy " + text : "No valid profile selected", !text)) + "</div></article>"
}

function results(panel) {
  if (panel.loading) return '<div class="waiting" role="status">' + spin + "Reading the Hermes catalog…</div>"
  if (!panel.rows.length) return '<p class="shopEmpty" role="status">This Hermes installation could not load its catalog. ' +
    'Retry or open the official marketplace.</p>'
  const terms = panel.query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const visible = panel.rows.filter((row) => {
    if (panel.filter === "installed" && !panel.installed.has(row.name)) return false
    if (panel.filter === "omh" && !useful.includes(row.name)) return false
    if (Object.hasOwn(categories, panel.filter) && row.category !== panel.filter) return false
    return terms.every((term) => row.search.includes(term))
  })
  const start = Math.min(panel.index, Math.max(Math.ceil(visible.length / pageSize) - 1, 0)) * pageSize
  const slice = visible.slice(start, start + pageSize)
  return '<div class="row shopCounts"><span role="status">' +
    (slice.length ? (start + 1) + "–" + (start + slice.length) + " of " + visible.length : "No matches") +
    '</span><span class="end"></span>' +
    btn("shop-prev", icon("left"), "icon", "Previous plugins", !start) +
    btn("shop-next", icon("right"), "icon", "Next plugins", start + pageSize >= visible.length) +
    '</div>' + (slice.length ? '<div class="shopGrid">' + slice.map((row) => card(panel, row)).join("") +
    '</div>' : '<div class="shopEmpty">Try another search or ' + btn("shop-clear", "clear filters", "pink") + ".</div>")
}

export function shopPage(s) {
  const panel = current(s)
  if (!panel) return ""
  const filters = [["all", "All"], ["omh", "For OMH"], ["installed", "Installed"],
    ...Object.keys(categories).filter((key) => panel.categories.has(key)).map((key) => [key, title(key)])]
  return '<section class="newpanel shopPage"><div class="row shopHeader">' +
    btn("plugins", icon("left"), "icon", "Back to installed plugins") +
    '<h2>Plugin Shop</h2>' + btn("shop-web", icon("globe") + "Marketplace", "soft end", "Open the Hermes marketplace") +
    btn("shop-reload", icon("refresh"), "icon", "Reload the Hermes catalog", panel.loading) +
    '</div><div class="shopSource clip">' + esc(panel.profile) + " · " +
    (panel.loading ? "Hermes Agent" : sources[panel.source] || "Catalog unavailable") +
    '</div><label class="row shopQuery">' + icon("search") +
    '<input id="shopQuery" type="search" autocomplete="off" maxlength="160" aria-label="Search plugins" ' +
    'placeholder="Search by name, capability, category or tier" value="' + esc(panel.query) + '"></label>' +
    '<div class="shopFilters" role="group" aria-label="Plugin category">' +
    filters.map(([key, label]) => btn("shop-filter-" + key, label, "shopFilter", "", false, panel.filter === key)).join("") +
    '</div><div id="shopResults" class="scroll">' + results(panel) +
    '</div><small class="shopHint">Copy an install command to review in your terminal. Desktop extensions may require Hermes Desktop.</small></section>'
}

export function filterShop(s) {
  const panel = current(s)
  const field = $("#shopQuery")
  const list = $("#shopResults")
  if (!panel || !field || !list) return
  panel.query = field.value.slice(0, 160)
  panel.index = 0
  list.innerHTML = results(panel)
  list.scrollTop = 0
}

export async function shopAction(key, s, render, notify, send = rpc) {
  if (!s.connected || s.offline) return
  let panel = current(s)
  if (key === "shop" || key === "shop-reload") {
    const fromList = s.page === "plugins" && Array.isArray(s.items)
    s.page = "shop"
    s.modal = null
    s.drawer = false
    s.menu = ""
    if (panel && (key === "shop" || panel.loading)) {
      if (fromList) panel.installed = installed(s.items)
      return render()
    }
    panel = s.shop = {
      profile: s.profile, epoch: s.epoch, loading: true, source: "", rows: [], categories: new Set(),
      query: panel?.query || "", filter: panel?.filter || "all", index: 0,
      installed: fromList ? installed(s.items) : panel?.installed || new Set(),
    }
    render()
    try {
      const [data, list] = await Promise.all([
        send("plugins.catalog"),
        fromList ? null : send("plugins.list").catch(() => null),
      ])
      if (current(s) !== panel) return
      if (list) panel.installed = installed(list.plugins)
      const rows = Array.isArray(data?.plugins) ? data.plugins : []
      panel.source = Object.hasOwn(sources, data?.source) ? data.source : ""
      panel.rows = rows.filter((row) => typeof row?.name === "string" && slug.test(row.name) && tiers.includes(row.tier))
        .map((row) => ({ ...row, search: [row.name, row.title, row.description, row.category, row.tier, row.repo].join(" ").toLowerCase() }))
        .sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name))
      panel.categories = new Set(panel.rows.map((row) => row.category))
    } catch {
      panel.source = ""
    } finally {
      panel.loading = false
      if (current(s) === panel && s.page === "shop") render()
    }
    return
  }
  if (!panel || s.page !== "shop") return
  if (key === "shop-web") return window.__TAURI__.core.invoke("desktop_marketplace")
  if (key.startsWith("shop-copy-")) {
    const name = key.slice("shop-copy-".length)
    const text = command(panel, name)
    if (!text || panel.installed.has(name) || !panel.rows.some((row) => row.name === name)) return
    await navigator.clipboard.writeText(text)
    return notify("Copied " + text)
  }
  if (key.startsWith("shop-filter-")) {
    panel.filter = key.slice("shop-filter-".length)
    panel.index = 0
  } else if (key === "shop-clear") {
    panel.filter = "all"
    panel.query = ""
    panel.index = 0
  } else if (key === "shop-prev" || key === "shop-next") {
    panel.index = Math.max(0, panel.index + (key === "shop-prev" ? -1 : 1))
  } else return
  if (typeof document !== "undefined") {
    const list = $("#shopResults")
    if (list) list.scrollTop = 0
  }
  render()
}
