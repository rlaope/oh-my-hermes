import { esc, ic, icon, spin } from "./art.js"
import { projectArgs } from "./project.js"

const preferences = [
  ["memory_enabled", "Long-term notes", "Bring saved facts into new Hermes conversations."],
  ["user_profile_enabled", "User profile", "Include your saved preferences and working style."],
  ["write_approval", "Review memory writes", "Ask before saving. Background proposals wait for review."],
]
const recall = [
  ["auto", "Automatic", "Let OMH recall relevant context on each turn."],
  ["on_demand", "On request", "Recall context only through an explicit tool request."],
  ["off", "Off", "Stop OMH recall. Saved records stay in place."],
]

function segments(action, choices, current, disabled) {
  return '<div class="memSegments">' + choices.map(([id, label]) =>
    '<button type="button" data-action="' + action + ':' + id + '" aria-pressed="' + (current === id) +
    '"' + (disabled ? " disabled" : "") + '>' + esc(label) + '</button>').join("") + "</div>"
}

function preferenceRows(panel) {
  const config = panel.settings
  if (!config)
    return '<p class="amber">Hermes memory settings are unavailable for this profile. Check your local Hermes version and configuration.</p>'
  const disable = config.managed || panel.busy
  const val = config.values
  let html = preferences.map(([key, label, hint], i) => {
    if (typeof val[key] !== "boolean") return ""
    const usage = panel.usage?.[i]
    const limit = config.limits[i]
    const used = usage && i < 2 ? '<small class="memUsage">' +
      usage.entries + (usage.entries === 1 ? " entry" : " entries") + " · " + usage.chars +
      (limit ? " / " + limit : "") + " chars</small>" : ""
    return '<button type="button" class="memRow wide" role="switch" aria-checked="' + val[key] +
      '" data-action="memoryToggle:' + key + '"' + (disable ? " disabled" : "") + '>' +
      '<span class="space"><b>' + label + '</b><small>' + hint + '</small></span>' + used +
      '<i aria-hidden="true" class="settingSwitch' + (val[key] ? " active" : "") + '"></i></button>'
  }).join("")
  const mode = recall.find(([name]) => name === val.recall_mode)
  if (mode) html += '<div class="memRow row"><span class="space"><b>OMH recall</b><small>' +
    mode[2] + '</small></span>' + segments("memoryRecall", recall, val.recall_mode, disable) + '</div>'
  if (config.managed) html += "<p>These preferences are managed by your administrator.</p>"
  if (config.external) html += "<p>This profile also uses an external memory provider. Usage above covers local files only.</p>"
  return html
}

// Open the most connected neighborhood. Prefer the newest record for equal degrees.
function initialRecord(graph) {
  if (!graph?.edges?.length) return 0
  const degree = new Map()
  for (const { from, to } of graph.edges) {
    degree.set(from, (degree.get(from) || 0) + 1)
    degree.set(to, (degree.get(to) || 0) + 1)
  }
  const busiest = Math.max(...degree.values())
  const ids = new Set(graph.edges
    .filter(e => degree.get(e.from) === busiest || degree.get(e.to) === busiest)
    .map(e => e.record))
  return Math.max(0, graph.records.findIndex(r => ids.has(r.id)))
}

// Each leaf links to its source record. With no extracted relationship, show
// records of the same kind instead of inventing semantic links.
function neighborhood(graph, record) {
  const edge = graph.edges.find(e => e.record === record.id)
  if (!edge) {
    const records = graph.records.filter(r => r.kind === record.kind)
    return {
      root: record.kind || "Record",
      links: [record, ...records.filter(r => r !== record)].map(r => ({
        id: r.id, label: r.summary, relation: r.date,
      })),
    }
  }
  const degree = entity => graph.edges.filter(e => e.from === entity || e.to === entity).length
  const root = degree(edge.to) > degree(edge.from) ? edge.to : edge.from
  const links = graph.edges.filter(e => e.from === root || e.to === root)
    .map(e => ({
      id: e.record,
      label: e.from === root ? e.to : e.from,
      relation: (e.from === root ? "→ " : "← ") + e.relation.replaceAll("_", " "),
    }))
  return { root, links }
}

function diagram(g, record) {
  const { root, links } = neighborhood(g, record)
  const selectedIndex = links.findIndex(link => link.id === record.id)
  const shown = links.slice(0, 6)
  if (selectedIndex >= shown.length) shown[shown.length - 1] = links[selectedIndex]
  const perSide = Math.ceil(shown.length / 2)
  const height = Math.max(150, perSide * 62 + 30)
  let paths = "", leaves = ""
  shown.forEach((leaf, i) => {
    const left = i % 2 === 1
    const count = left ? Math.floor(shown.length / 2) : perSide
    const y = height / 2 + (Math.floor(i / 2) - (count - 1) / 2) * 62
    const x = left ? 16 : 84
    const mid = left ? 34 : 66
    const selected = leaf.id === record.id
    paths += '<path class="' + (selected ? "active" : "") + '" d="M50 ' + height / 2 +
      ' C' + mid + ' ' + height / 2 + ' ' + mid + ' ' + y + ' ' + x + ' ' + y + '"/>'
    const idx = g.records.findIndex(r => r.id === leaf.id)
    const label = leaf.relation + " " + leaf.label
    leaves += '<button type="button" data-action="memoryRecord:' + idx + '" aria-pressed="' + selected +
      '" title="' + esc(label) + '" class="memNode" style="top:' + y + 'px;left:' + x + '%">' +
      '<small class="clip">' + esc(leaf.relation) + '</small><span class="clip">' + esc(leaf.label) +
      "</span></button>"
  })
  return '<div class="memDiagram" role="group" aria-label="Memory connections" style="height:' + height +
    'px"><svg aria-hidden="true" viewBox="0 0 100 ' + height + '" preserveAspectRatio="none">' + paths +
    '</svg><div class="memCenter clip" title="' + esc(root) + '">' + esc(root) + '</div>' +
    leaves + (links.length > shown.length ? '<small class="memMore">6 of ' + links.length + " links</small>" : "") + "</div>"
}

function graphPanel(panel) {
  const g = panel.graph
  if (!g) return ""
  const scope = g.project ? segments("memoryScope", [["project", "Project"], ["profile", "Personal"]],
    g.scope, panel.busy) : ""
  let header = '<div class="row memGraphHead">' + icon("branch", "violet") +
    '<h3>Memory graph</h3>' +
    (g.scope === "project" ? '<small class="clip">' + esc(g.project || "") + '</small>' : "") +
    '<div class="end">' + scope + '</div></div>'
  if (g.issue) return header + '<p class="memEmpty">' + esc(g.issue) + '</p>'
  header += '<div class="memCounts"><span>' + g.total + ' approved</span> · ' +
    g.pending + ' awaiting review' + (g.limited ? ' · Limited to the latest records' : '') + '</div>'
  if (!g.records.length)
    return header + '<div class="memEmpty">' + icon("memory") +
      '<b>No approved memories to show</b><small>Connections appear when OMH has eligible ' +
      (g.scope === "project" ? "project" : "personal") + " records. Pending items stay private.</small></div>"
  const index = panel.index || 0
  const record = g.records[index]
  const pager = g.records.length > 1 ? '<div class="row end memPager">' +
    ic("memoryPrev", "left", "Previous approved memory") + '<small>' + (index + 1) + ' / ' +
    g.records.length + '</small>' + ic("memoryNext", "right", "Next approved memory") + '</div>' : ""
  return header + '<div class="memBox">' + diagram(g, record) +
    '<section class="memSource" aria-live="polite"><div class="row"><small>' + esc(record.kind) +
    ' · ' + (record.automatic ? "Auto-approved" : "Reviewed") + ' · ' + esc(record.date) + '</small>' +
    pager + '</div><p>' + esc(record.summary) + '</p></section></div>'
}

export function memoryPage(s) {
  const panel = s.memory
  const title = '<div class="row"><h2>Memory</h2><small class="clip">' + esc(s.profile) + '</small>' +
    (panel?.busy ? '<span class="end">' + spin + '</span>' :
      ic("memoryRefresh", "refresh", "Refresh memory", "end")) + '</div>'
  if (!panel || (panel.busy && !panel.graph)) return title + '<p role="status">Reading local memory…</p>'
  if (panel.error) return title + '<p role="alert">' + esc(panel.error) + '</p>'
  return title + preferenceRows(panel) + graphPanel(panel)
}

function restoreButton(key, idx) {
  if (typeof document === "undefined") return
  const action = idx ? key + ":" + idx : key
  const button = document.querySelector('button[data-action="' + CSS.escape(action) + '"]')
  if (button instanceof HTMLButtonElement) button.focus({ preventScroll: true })
}

export async function memoryAction(s, key, idx, { rpc, render, notify }) {
  const current = s.memory
  if (current?.busy || !s.connected || s.offline || s.page !== "memory") return
  const g = current?.graph
  if (["memoryRecord", "memoryNext", "memoryPrev"].includes(key)) {
    const length = g?.records?.length
    if (!length) return
    const n = key === "memoryRecord" ? Number(idx) : (current.index + (key === "memoryNext" ? 1 : -1) + length) % length
    if (!g.records[n]) return
    current.index = n
    render()
    restoreButton(key, idx)
    return
  }
  const write = key === "memoryToggle" || key === "memoryRecall"
  if (write && (!current?.settings || current.settings.managed)) return
  const params = write ? {
    revision: current.settings.revision,
    key: key === "memoryToggle" ? idx : "recall_mode",
    value: key === "memoryToggle" ? !current.settings.values[idx] : idx,
  } : {
    ...(s.c.id && !s.c.readOnly ? { session_id: s.c.id } : projectArgs(s.c) || {}),
    scope: key === "memoryScope" ? idx : key === "memoryRefresh" ? g?.scope : undefined,
  }
  if ("key" in params && current.settings.values[params.key] === params.value) return
  const panel = { ...(write ? current : {}), busy: true }
  const epoch = s.epoch
  s.memory = panel
  render()
  const active = () => s.memory === panel && s.page === "memory" && s.epoch === epoch
  try {
    const result = await rpc(write ? "memory.set" : "memory.get", params)
    if (!active()) return
    Object.assign(panel, result)
    if (write) notify("Saved for this profile. Start a new conversation to use the updated settings.")
    else panel.index = initialRecord(panel.graph)
  } catch (err) {
    if (active()) panel.error = err?.message || "Refresh to read local memory again."
  } finally {
    if (active()) {
      panel.busy = false
      render()
      if (!panel.error && (write || key === "memoryScope")) restoreButton(key, idx)
    }
  }
}
