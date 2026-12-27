import { btn, esc, ic, icon, spin } from "./art.js"
import { mark } from "./render.js"
import { rpc } from "./rpc.js"

const title = (key) => key.replaceAll("-", " ").replace(/^./, (c) => c.toUpperCase())
const level = (key) => key === "xhigh" ? "Extra high" : key === "none" ? "Off" : title(key || "auto")
const modelFor = (state, alias) => state.models.find((item) => item.model === alias)
const display = (state, entry) => modelFor(state, entry.model)?.label || entry.model
const mapped = (m) => m.wire && m.wire !== m.model
const provider = (id) => id === "claude-subscription-directsdk-experimental" ? "Claude subscription" : id

function via(m, full = false) {
  const ids = m.providers
  const label = m.served === false ? "No provider match" : !ids.length ? "Provider unknown" :
    m.pinned ? "Pinned to " + provider(ids[0]) :
    ids.length === 1 ? provider(ids[0]) : full ? "Eligible · " + ids.map(provider).join(", ") : ids.length + " eligible providers"
  return mapped(m) ? label + " · " + m.wire : label
}

function identity(m) {
  return mark(m.wire || m.model, m.providers[0]) + '<span class="space"><span class="clip">' +
    esc(m.label) + '</span><small class="clip">' + esc(via(m)) + "</small></span>"
}

function categoryList(state) {
  return '<div class="routingHead routeGrid"><span>Category</span><span>Effective model</span>' +
    '<span>Reasoning</span><span>Source</span></div>' +
    '<div class="routingCategories scroll" role="group" aria-label="OMH categories">' +
    state.rows.map((row, i) => {
      const first = row.effective[0]
      const m = modelFor(state, first.model)
      const custom = row.origin === "override"
      const changed = first.model !== row.chain[0].model
      const saved = changed ? "Saved first · " + display(state, row.chain[0]) : row.purpose
      const hint = [row.category, row.purpose, saved !== row.purpose ? saved : "", m.model, via(m, true),
        level(first.reasoning_effort), custom ? "Custom" : "Default"].filter(Boolean).join(" · ")
      return btn("routeCategory:" + i, '<span><span class="clip">' + esc(title(row.category)) +
        '</span><small class="clip' + (changed ? " amber" : "") + '">' + esc(saved) + "</small></span>" +
        '<span class="row">' + identity(m) + '</span><span class="routeLevel clip">' +
        esc(level(first.reasoning_effort)) + '</span><span class="routeOrigin' + (custom ? " violet" : "") +
        '">' + (custom ? "Custom" : "Default") + "</span>" + icon("right"), "routeGrid routeCategory", hint, state.pending)
    }).join("") + "</div>"
}

function modelChoice(state, row, m) {
  const current = row.effective[0]
  const active = current.model === m.model
  const keep = m.efforts.includes(current.reasoning_effort)
  const address = state.selected + "." + state.models.indexOf(m)
  const action = "Save " + title(row.category) + " · " + m.model + " · "
  const apply = m.efforts.length ? level(current.reasoning_effort) : "Fixed effort"
  const hint = [m.model, via(m, true), ...m.providers, !m.known ? "Unverified effort levels" : ""].filter(Boolean)
  return '<div class="choice routingChoice' + (active ? " current" : "") + '" title="' +
    esc(hint.join(" · ")) + '">' +
    '<div class="row routingName">' + identity(m) + (active ? icon("tick", "pink") : "") + "</div>" +
    (m.served === false ? '<small class="amber">Unavailable</small>' :
      '<div class="routingLevels" role="group" aria-label="' + esc(m.label + " reasoning effort") + '">' +
      m.efforts.map((v, i) => {
        const selected = active && current.reasoning_effort === v
        return btn("routePick:" + address + "." + i, esc(level(v)), selected ? "selected" : "",
          (selected ? "Current · " : action) + level(v), selected || state.pending)
      }).join("") +
      (!active && (keep || !m.efforts.length) ? btn("routeApply:" + address, "Apply", "apply",
        action + apply, state.pending) : "") +
      (active && !m.efforts.length ? "<small>Fixed</small>" : "") + "</div>") + "</div>"
}

function order(state, row) {
  const chain = (entries) => entries.map((e) =>
    esc(e.model + " · " + level(e.reasoning_effort))).join(" → ")
  const differs = row.effective.some((e, i) => e.model !== row.chain[i].model)
  return '<details class="routingOrder" data-row="route-' + state.selected + '"><summary>Routing order · ' +
    row.effective.length + ' models</summary><p>' + chain(row.effective) + "</p>" +
    (differs ? "<p>Saved order · " + chain(row.chain) + "</p>" : "") +
    "<p>Check the DAG for the model each worker actually used.</p></details>"
}

function picker(state, row) {
  const matched = row.effective[0]
  const name = title(row.category)
  const selected = modelFor(state, matched.model)
  const models = [selected, ...state.models.filter((m) => m !== selected)]
  return '<div class="row"><h2 class="clip">' + esc(name) + "</h2>" +
    (row.origin === "override" ? btn("routeReset:" + state.selected, "Reset to default", "routeReset",
      "Preview the default for " + name, state.pending) : "") +
    ic("routeDismiss", "x", "Close model picker", "end") + "</div>" +
    '<p class="routeTip">Choose a level to save ' + esc(name) + " immediately. Apply keeps " +
    esc(level(matched.reasoning_effort)) + " when available.</p>" +
    (matched.model !== row.chain[0].model ? '<p class="amber">' + esc(display(state, row.chain[0])) +
      " is saved first but has no matching provider. OMH tries " + esc(selected.label) + " first.</p>" : "") +
    order(state, row) +
    '<label class="modelsearch row">' + icon("search") +
    '<input id="modelQuery" type="search" placeholder="Find a model, alias or provider" aria-label="Search models"></label>' +
    '<div class="routingDetails scroll">' + models.map((m) => modelChoice(state, row, m)).join("") +
    '<p class="routingEmpty">No matching models</p></div>'
}

function confirmReset(state, row) {
  const name = title(row.category)
  const next = row.defaults.find((e) => modelFor(state, e.model)?.served !== false) || row.defaults[0]
  return "<h2>Reset " + esc(name) + "?</h2><p>Restore the OMH default chain for this category. " +
    "The first choice with this profile will be " + esc(display(state, next) + " · " + level(next.reasoning_effort)) +
    '.</p><div class="row">' + btn("routeDismiss", "Cancel", "end") +
    btn("routeConfirm:" + state.selected, "Reset category", "primary", "", state.pending) + "</div>"
}

function errorText(state) {
  return state.error ? '<div class="row amber routingError" role="alert"><span class="space">' +
    esc(state.error) + "</span>" + btn("routeRefresh", "Refresh") + "</div>" : ""
}

export function routingPage(s) {
  const r = s.routing
  const row = r?.rows?.[r.selected]
  const open = row && r.dialog && s.menu === r.dialog
  const custom = r?.rows?.filter((item) => item.origin === "override").length
  const reset = r?.dialog === "routingReset"
  return '<div class="newpanel scroll routingPage"' + (open ? " inert" : "") + '><div class="row"><h2>Model routing</h2>' +
    '<small class="tag clip">' + esc(s.profile) + "</small>" + ic("routeRefresh", "refresh", "Reload routing", "end") +
    "</div>" + (!r?.rows ? r?.error ? errorText(r) : '<div class="waiting">' + spin + "Loading model chains</div>" :
      '<div class="row routingSource"><span class="clip">' + esc(r.source || "OMH model chains") + "</span>" +
      "<span>" + custom + " custom · " + (r.rows.length - custom) + " default</span></div>" +
      (r.saved ? '<p class="green" role="status">' + esc(title(r.saved)) + " saved for new delegations.</p>" :
        "<p>Choose a category to change its model and reasoning. Running agents keep their model.</p>") +
      (!["default", "omh"].includes(r.backend) ? '<p class="amber">' +
        (r.backend === "unknown" ? "Hermes could not confirm its delegation backend." :
          "The active Hermes backend may override these preferences.") + "</p>" : "") +
      (open ? "" : errorText(r)) + categoryList(r)) + "</div>" +
    (open ? '<div class="shade"><section class="pop routingPicker' + (reset ? " resetting" : "") +
      '" role="dialog" aria-modal="true" aria-label="' + esc("Routing for " + title(row.category)) + '">' +
      errorText(r) + (reset ? confirmReset(r, row) : picker(r, row)) + "</section></div>" : "")
}

function edit(state, key, parts) {
  const row = state.rows[state.selected]
  if (parts[0] !== state.selected || !row) return
  if (state.dialog === "routingReset")
    return key === "routeConfirm" && row.origin === "override" && parts.length === 1 ? { reset: true } : null
  if (state.dialog !== "routingPicker") return
  const current = row.effective[0]
  const m = state.models[parts[1]]
  if (!m || m.served === false) return
  let effort
  if (key === "routePick" && parts.length === 3) effort = m.efforts[parts[2]]
  if (key === "routeApply" && parts.length === 2 && current.model !== m.model) {
    if (m.efforts.length && !m.efforts.includes(current.reasoning_effort)) return
    effort = m.efforts.length ? current.reasoning_effort : ""
  }
  if (effort == null || (current.model === m.model && current.reasoning_effort === effort)) return
  return { model: m.model, effort }
}

export async function routingAction(s, key, idx, render, send = rpc) {
  if (!s.connected || s.offline) throw Error("Connect to Hermes to edit model routing.")
  if (key !== "routing" && s.page !== "routing") return
  if (s.routing?.pending) return
  const epoch = s.epoch
  const load = key === "routing" || key === "routeRefresh"
  if (load) {
    s.page = "routing"
    s.drawer = false
    s.routing = { error: "" }
  }
  const state = s.routing
  if (!load && !state?.rows) return
  const parts = /^\d+(\.\d+)*$/.test(idx) ? idx.split(".").map(Number) : []
  const index = parts[0]
  state.error = ""
  s.menu = ""
  if (key === "routeCategory" && state.rows[index]) {
    state.selected = index
    state.dialog = s.menu = "routingPicker"
  } else if (key === "routeReset" && index === state.selected && state.rows[index]?.origin === "override") {
    state.dialog = s.menu = "routingReset"
  } else if (key === "routeDismiss") state.dialog = ""
  else {
    const change = load ? null : edit(state, key, parts)
    if (!load && !change) return
    const category = load ? "" : state.rows[state.selected].category
    const params = load ? {} : { category, revision: state.revision, ...change }
    state.pending = true
    state.saved = ""
    s.menu = state.dialog || ""
    render()
    try {
      const data = await send(load ? "routing.get" : "routing.set", params)
      if (s.routing !== state || s.page !== "routing" || epoch !== s.epoch) return
      Object.assign(state, data, { saved: category })
      if (s.menu === state.dialog) s.menu = ""
      state.dialog = ""
    } catch (e) {
      state.error = e.message
    } finally {
      state.pending = false
    }
  }
  if (s.routing !== state || s.page !== "routing" || epoch !== s.epoch) return
  render()
  if (typeof document === "undefined") return
  const focus = s.menu === "routingPicker" ? "#modelQuery" : s.menu === "routingReset" ?
    '[data-action="routeDismiss"]' : '[data-action="routeCategory:' + state.selected + '"]'
  const target = document.querySelector(focus)
  if (target instanceof HTMLElement) target.focus({ preventScroll: true })
}
