import { esc, icon, spin } from "./art.js"
import { mark } from "./render.js"
import { webAddress } from "./links.js"
import { platformIcon } from "./gateway-icons.js"

export const tabs = { conversations: "chat", bots: "agents", graph: "dag", usage: "usage" }
const cap = value => value.charAt(0).toUpperCase() + value.slice(1)
const stamp = at => at ? new Date(at * 1000).toLocaleString("en", { month: "short", day: "numeric",
  year: "numeric", hour: "numeric", minute: "2-digit" }) : "Unknown time"
function when(at) {
  if (!at) return ""
  const ago = Math.max(0, Date.now() / 1000 - at)
  return ago < 60 ? "now" : ago < 3600 ? Math.floor(ago / 60) + "m" : ago < 86400 ? Math.floor(ago / 3600) + "h" :
    new Date(at * 1000).toLocaleDateString("en", { month: "short", day: "numeric" })
}
const label = b => b.display || b.name
const pill = (name, state) => `<span class="gw-state gw-${esc(state)}"><i></i>${esc(name)}</span>`
const select = (name, description, entries, value) => `<select data-gw="${name}" aria-label="${description}">
  <option value="">${description}</option>${entries.map(([k, v]) =>
    `<option value="${esc(k)}" ${value === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`

export function sourceAddress(t) {
  const parsed = webAddress(t?.url)
  const hosts = { discord: "discord.com", slack: "app.slack.com", telegram: "t.me" }
  return parsed?.protocol === "https:" && parsed.host === hosts[t.platform] ? parsed.href : ""
}

function sourceButton(t, wide = false) {
  const enabled = sourceAddress(t)
  const name = cap(t.platform)
  const hint = enabled ? `Open ${t.link_kind || "conversation"} in ${name}` : `${name} · No original link recorded`
  return `<button class="gw-link" data-gw="source" data-key="${esc(t.id)}" title="${esc(hint)}"
    aria-label="${esc(hint)}" ${enabled ? "" : "disabled"}>${platformIcon(t.platform)}
    ${wide ? (enabled ? "Open in " : "") + esc(name) + (enabled ? icon("arrow") : "") : ""}</button>`
}

export function gatewayFrame() {
  return `<header class="gw-top" data-tauri-drag-region>
    <button data-gw="close" aria-label="Back to Desktop" title="Back to Desktop (Esc)">${icon("left")}<strong>Gateway</strong></button>
    <nav aria-label="Gateway views">${Object.entries(tabs).map(([key, symbol]) =>
      `<button data-gw="tab" data-key="${key}">${icon(symbol)}${cap(key)}</button>`).join("")}</nav>
    <div class="gw-tools"><span class="gw-live"></span><button data-gw="refresh" title="Refresh local data" aria-label="Refresh local data">${icon("refresh")}</button></div>
    </header><div class="gw-notices" role="status"></div><div class="gw-panel"></div>`
}

export function columns(g) {
  const bots = g.tab === "bots"
  const hint = bots ? "Find a bot, model or file" : "Find a conversation"
  return `<div class="gw-split"><div class="gw-rail">
    <div class="gw-query"><label>${icon("search")}<input type="search" id="gw-find" aria-label="${hint}" placeholder="${hint}" autocomplete="off" spellcheck="false"></label>
    <div class="gw-filters"></div></div><div class="gw-list"></div></div>
    <div class="gw-right"><div class="gw-heading"></div><div class="gw-reading" tabindex="0"></div><div class="gw-jump"></div></div></div>`
}

export function filters(g) {
  if (g.tab === "bots") return ""
  const platforms = [...new Set(g.threads.map(t => t.platform))].sort()
  return select("platform", "All platforms", platforms.map(k => [k, cap(k)]), g.platform) +
    select("profile", "All bots", g.bots.filter(b => g.threads.some(t => t.profile === b.name))
      .map(b => [b.name, label(b)]), g.profile)
}

export function matching(g) {
  const term = g.query.trim().toLowerCase()
  const hit = (...parts) => !term || parts.join(" ").toLowerCase().includes(term)
  if (g.tab === "bots") return g.bots.filter(b => hit(b.name, b.display, b.model, b.provider, b.host,
    ...b.files, ...b.platforms.map(p => p.name))).sort((a, b) => {
    const ranks = {online: 0, shared: 1, offline: 2, unknown: 3}
    return ranks[a.state] - ranks[b.state] || label(a).localeCompare(label(b))
  })
  const names = new Map(g.bots.map(b => [b.name, label(b)]))
  return g.threads.filter(t => (!g.platform || t.platform === g.platform) && (!g.profile || t.profile === g.profile) &&
    hit(t.title, t.channel, t.preview, t.platform, t.profile, names.get(t.profile), t.model))
}

const title = t => t.title || t.channel || cap(t.platform) + " conversation"
export function rail(g, rows) {
  const bots = g.tab === "bots"
  const filtered = g.query || (!bots && (g.platform || g.profile))
  const meta = `<div class="gw-caption">${bots ? "Profiles" : "Most recent"}<span>${rows.length}</span>
    ${filtered ? '<button data-gw="clear">Clear</button>' : ""}</div>`
  if (!rows.length) return meta + `<p class="gw-empty">${filtered ? "No matches" : bots ? "No Hermes profiles found" :
    "No messenger history on this Mac"}</p>`
  return meta + rows.slice(0, g.limit).map(r => bots ?
    `<button class="gw-bot" data-gw="bot" data-key="${esc(r.name)}" aria-pressed="${r.name === g.bot}">
      <span class="gw-avatar">${esc(label(r).slice(0, 1).toUpperCase())}</span>
      <span class="gw-main"><b>${esc(label(r))}</b><small>${esc(r.model || r.name)}</small></span>
      ${pill(cap(r.state), r.state)}</button>` :
    `<div class="gw-thread" data-selected="${r.id === g.thread}">${sourceButton(r)}
      <button data-gw="thread" data-key="${esc(r.id)}" aria-pressed="${r.id === g.thread}">
      <span class="gw-main"><span class="gw-pair"><b>${esc(title(r))}</b><time title="${stamp(r.updated)}">${when(r.updated)}</time></span>
      <small>${esc(r.preview || r.channel || "No message preview")}</small>
      <small class="gw-context">${esc([r.profile, r.channel && r.channel !== title(r) ? r.channel : "", r.thread ? "Thread" : ""].filter(Boolean).join("  ·  "))}</small></span></button></div>`
  ).join("") + (rows.length > g.limit ? `<button class="gw-more" data-gw="more">Show more (${rows.length - g.limit})</button>` : "")
}

export function threadHeader(t) {
  return `<div class="gw-pair"><div class="gw-main"><h2 title="${esc(title(t))}">${esc(title(t))}</h2>
    <div class="gw-line"><button data-gw="bot" data-key="${esc(t.profile)}">${icon("agents")}${esc(t.profile)}</button>
    <small>${esc([t.channel, t.thread ? "Thread" : "", t.count > 1 ? t.count + " sessions" : "", t.model].filter(Boolean).join("  ·  "))}</small></div>
    </div>${sourceButton(t, true)}</div>`
}

export function transcript(g) {
  const h = g.history
  if (!h) return waiting("Loading conversation")
  if (!h.messages.length && !h.before) return blank("No visible messages in the local history.")
  return `<div class="gw-messages">${h.before ? '<button class="gw-more" data-gw="older">Load earlier messages</button>' : ""}
    ${h.messages.map(m => `<div class="gw-message" data-id="${esc(m.id)}">
      <div class="gw-line"><b class="${m.role === "assistant" ? "gw-assistant" : ""}">${esc(m.author ||
        (m.role === "assistant" ? h.profile : "User"))}</b><time>${stamp(m.at)}</time></div>
      <div dir="auto">${esc(m.text)}</div></div>`).join("")}</div>`
}

export function botHeader(g, b) {
  const host = g.bots.find(x => x.name === b.host)
  const count = g.threads.filter(t => t.profile === b.name).length
  const report = host?.pid ? `${b.host} · PID ${host.pid} · ${host.agents} active` : "No verified process"
  return `<div class="gw-pair"><div class="gw-main"><h2>${esc(label(b))}</h2>
    <div class="gw-line">${pill(cap(b.state), b.state)}<small>${esc([b.name, b.omh ? "OMH" : "", b.version && "Hermes " + b.version].filter(Boolean).join(" · "))}</small></div></div>
    <button class="gw-action" data-gw="restart" data-key="${esc(b.name)}" ${host?.pid && !g.busy ? "" : "disabled"}>${icon("refresh")} Restart gateway…</button></div>
    <div class="gw-facts"><div><small>Model</small><div class="gw-line">${mark(b.model,b.provider)}<b title="${esc(b.model)}">${esc(b.model || "Not set")}</b></div></div>
    <div><small>Gateway</small><div class="gw-line" title="${esc(report)}"><b>${esc(report)}</b></div></div></div>
    <div class="gw-platforms">${b.platforms.map(p =>
      `<button data-gw="filter" data-key="${esc(p.name)}" data-profile="${esc(b.name)}" title="Browse local conversations">${platformIcon(p.name)}${esc(cap(p.name))} ${pill(p.state, p.state)}</button>`).join("")}
      <button data-gw="filter" data-profile="${esc(b.name)}" ${count ? "" : "disabled"}>${icon("chat")}${count} chats</button>
      <button data-gw="usage" aria-label="View usage for this bot" data-key="${esc(b.name)}">${icon("usage")}Usage${icon("right")}</button></div>
    <div class="gw-docs">${b.files.map(n => `<button data-gw="file" data-key="${esc(n)}" aria-pressed="${g.file === n}">${icon("file")}${esc(n)}</button>`).join("")}
      ${g.file ? `<button data-gw="raw" aria-pressed="${!!g.raw}" title="Show Markdown source">Raw</button>` : ""}</div>`
}

export function blank(text) {
  return `<div class="gw-empty">${esc(text)}</div>`
}
export function waiting(text) {
  return `<div class="gw-empty">${spin} ${esc(text)}…</div>`
}
// Profile files stay inert. Preserve code blocks, indentation and the raw
// source without enabling images, outside links or chat actions.
function readingText(text) {
  if (text.length > 65536 || text.split("\n", 2001).length > 2000) return `<pre>${esc(text)}</pre>`
  return text.split(/^\x60\x60\x60.*$/gm).map((block, index) => {
    if (index % 2) return '<pre>' + esc(block.trim()) + '</pre>'
    return block.split("\n").map(line => {
      const escaped = esc(line)
      if (/^#{1,6} /.test(line)) return "<h3>" + escaped.replace(/^#+ /,"") + "</h3>"
      const inline = escaped.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/\x60([^\x60]+)\x60/g, "<code>$1</code>")
      if (/^[-*+] /.test(line)) return '<div class="bullet">' + inline.slice(2) + '</div>'
      return inline ? '<div>' + inline + '</div>' : '<div class="breath"></div>'
    }).join("")
  }).join("")
}

export function documentText(g, bot) {
  if (!g.file) return blank(bot.files.length ? "Select a document to read it here." : "No profile documents found.")
  if (!g.doc) return waiting("Reading " + g.file)
  const text = g.doc.text || "This file is empty."
  return (g.raw ? `<pre class="gw-text" dir="auto">${esc(text)}</pre>` :
    `<div class="gw-text gw-preview prose" dir="auto">${readingText(text)}</div>`) +
    (g.doc.truncated ? blank("Showing a partial preview of this document.") : "")
}
