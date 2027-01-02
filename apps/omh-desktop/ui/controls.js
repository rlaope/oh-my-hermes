import { providerUsagePage } from "./providerUsage.js"
import { nameSetting } from "./displayName.js"
import { agentsPage } from "./agentWork.js"
import { appearancePage } from "./appearance-view.js"
import { switchRow, browserSettings, suggestionPreferences } from "./preferences.js"
import { versionsPage } from "./updates.js"
import { btn, esc, icon, mini } from "./art.js"
import { details, mark } from "./render.js"
import { memoryPage } from "./memory.js"
import { routingPage } from "./routing.js"
import { keys } from "./shortcuts.js"
import { activeRoute, contextControl, familyFor, preferredVariant } from "./modelContext.js"
import { levelName, modelLabel } from "./modelLabel.js"

export { levelName }

export function pickedModel(s) {
  if (s.modelPick) return s.modelPick
  const current = activeRoute(s)
  if (s.c.id || s.c.nextModel || !current) return current
  return preferredVariant(s.profileKey, familyFor(s, current))
}

export function levels(s) {
  const supported = s.c.info.reasoning_options || s.connection?.reasoning_options || ["none", "low", "medium", "high"]
  const ladder = pickedModel(s)?.efforts
  return supported.filter((v) => typeof v === "string" && /^[a-z]+$/.test(v) &&
    (!Array.isArray(ladder) || ladder.includes(v)))
}

function reasoning(c) {
  const requested = c.nextEffort?.effort || c.info.reasoning_effort
  const active = c.nextEffort ? "" : c.info.reasoning_effort_wire
  const label = levelName(active || requested)
  const changed = requested && active && requested !== active
  return { label, requested, effective: active || requested, changed, hint: changed
    ? levelName(requested) + " requested · " + label + " on this route"
    : "Reasoning effort · " + label }
}

export function modelButton(c) {
  const { label, hint } = reasoning(c)
  const name = c.info.model || "Choose model"
  return btn("models", mark(name, c.info.provider) + '<span class="clip">' + esc(modelLabel(name)) +
    '</span><span class="inlineEffort">' + esc(label) + '</span>' + mini(),
    "model", name + " · " + hint, !!c.pending)
}

// Fixed positions keep the same level recognizable across different ladders.
// Metadata from Hermes still determines which actions exist and in what order.
const effortScale = ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
function effortMark(level) {
  const rank = effortScale.indexOf(level)
  if (rank < 0) return icon("spark")
  const bars = effortScale.slice(1).map((_, i) => {
    const x = 1.5 + 3 * i
    return '<path d="M' + x + ' 13V' + (11 - i * 1.6).toFixed(1) + '"/>'
  })
  return '<svg class="effortMark" aria-hidden="true" viewBox="0 0 21 15" stroke="currentColor" ' +
    'stroke-width="1.8" stroke-linecap="round">' + bars.slice(0, rank).join("") +
    '<g opacity=".22">' + bars.slice(rank).join("") + '</g></svg>'
}

export function modelEffort(s) {
  const { requested, effective, changed, hint } = reasoning(s.c)
  const options = levels(s)
  const model = pickedModel(s)
  const isNew = model && (model.model !== s.c.info.model || model.provider !== s.c.info.provider)
  const keep = !requested || options.includes(requested) || !options.length
  const selected = modelLabel(model?.name || model?.model || s.c.info.model)
  const locked = s.c.running && isNew
  const active = isNew ? requested : effective
  const message = locked ? "Available after this turn" : !options.length ? "Model default" :
    changed && !isNew ? hint : !keep ? "Choose a level to switch" : ""
  return '<section class="effortPane"><div class="effortLegend">Reasoning' +
    '<small class="clip" title="' + esc(selected) + '">' + esc(selected) + '</small></div>' +
    '<div class="levelChoices scroll" role="group" aria-label="Reasoning effort">' +
    options.map((v, i) => btn("effortChoice:" + i,
      effortMark(v) + '<span class="clip space">' + esc(levelName(v)) + "</span>" +
      (v === active ? icon("tick") : ""), "effortChoice", "Use " + selected + " · " + levelName(v), locked, v === active)
    ).join("") + '</div>' +
    (message ? '<p class="effortHint">' + esc(message) + '</p>' : "") +
    (isNew && (keep || locked) ? btn("useModel", locked ? "Queue model" : "Use model", "useModel") : "") +
    "</section>" + contextControl(s, model)
}

// Arrows browse within one column. Enter/Right previews a route, while
// changing effort or explicitly using the model commits the choice.
export function navigateModels(target, key) {
  if (!key.startsWith("arrow")) return false
  const picker = target.closest?.(".modelPicker")
  if (!picker) return false
  const model = target.matches(".choice")
  const detail = target.matches(".effortChoice, .useModel")
  if (key === "arrowright" && model) {
    target.click()
    return true
  }
  if (key === "arrowleft" && detail) {
    const back = picker.querySelector(".choice.sel:not([hidden])") || picker.querySelector("#modelQuery")
    back?.focus()
    return true
  }
  if (key !== "arrowup" && key !== "arrowdown") return false
  if (!model && !detail && target.id !== "modelQuery") return false
  const rows = detail
    ? [...picker.querySelectorAll(".effortPane button:enabled")]
    : [picker.querySelector("#modelQuery"), ...picker.querySelectorAll(".choice:not([hidden]):enabled")]
  const index = rows.indexOf(target)
  if (index < 0) return false
  rows[(index + (key === "arrowdown" ? 1 : -1) + rows.length) % rows.length].focus()
  return true
}

export function autoAccept(c) {
  return c.nextYolo === true || c.info.yolo === true || c.info.approval_mode === "off"
}

function approvalControl(c) {
  const on = autoAccept(c)
  const inherited = c.info.approval_mode === "off"
  const hint = inherited ? "Auto-accept is on in the Hermes profile" : on
    ? "Disable YOLO for this conversation" : "Enable YOLO · automatically accept command approvals"
  return btn("yolo", icon("shield") + '<span class="space">Command approvals<small>' + hint + '</small></span>' +
    (on ? "YOLO" : c.info.approval_mode === "smart" ? "Smart" : "Ask"), "wide preferenceAction", hint, !!c.pending)
}

export function settingsPage(s) {
  const c = s.c
  const memory = s.page === "memory"
  const tab = (key, symbol, name) => btn(key, icon(symbol) + name,
    "settingsTab" + (key === s.page ? " selected" : ""))
  return '<div class="preferences">' +
    '<div class="settingsTabs row">' +
    (!s.offline ? tab("memory", "memory", "Memory") : "") +
    tab("general", "switch", "General") +
    tab("appearance", "palette", "Appearance") +
    (!s.offline ? tab("agentWork", "agents", "Agents") : "") +
    (!s.offline ? tab("routing", "route", "Model routing") : "") +
    (!s.offline ? tab("providerUsage", "usage", "Usage") : "") +
    tab("versions", "refresh", "Updates") + "</div>" +
    (s.page === "routing" ? routingPage(s) : s.page === "providerUsage" ? providerUsagePage(s) : s.page === "appearance" ? appearancePage(s) : s.page === "versions" ? versionsPage(s) : s.page === "agentWork" ? agentsPage(s) :
    (memory ? '<div class="memoryPane scroll">' + memoryPage(s) + "</div>" :
      '<div class="generalPane scroll"><h2>General</h2>' +
      nameSetting(s) +
      '<h3>Composer</h3>' +
      switchRow("queueFollowups", "clock", "Queue follow-ups",
        "Hold messages above the composer until the reply finishes. Send now delivers one immediately.", !!s.queueFollowups) +
      suggestionPreferences(s) +
      switchRow("toggleSnow", "spark", "Typing particles", "", s.snow) +
      btn("shortcuts", icon("keyboard") + 'Keyboard shortcuts<kbd class="end">' + keys.shortcuts + "</kbd>",
        "wide preferenceAction") +
      '<h3>Conversation</h3>' +
      (!s.offline && !c.readOnly ? approvalControl(c) : "") +
      switchRow("toggleReasoning", "spark", "Show and remember reasoning",
        "Save display text shared by Hermes on this device for this profile. Turning this off removes saved reasoning.", !!s.showReasoning) +
      switchRow("compactUpdates", "chat", "Compact progress updates",
        "Put the steps and short updates of each reply under one line. Open it to see them in order.", s.compactUpdates !== false) +
      switchRow("showTabBar", "stack", "Show open conversation tabs",
        "Display a tab bar above the chat when multiple conversations are open.", s.showTabBar !== false) +
      switchRow("autoOverview", "panel", "Show the overview automatically",
        "Open it when a conversation has changes, pull requests, subagents or artifacts and the window has room.", s.autoOverview !== false) +
      browserSettings(s) +
      '<h3>Connection</h3>' +
      details({ profile: s.profile, project: c.info.project === "none" ? "No project" : c.info.project || (c.id ? "Session" : "Not selected"),
        workspace: c.info.cwd || "", omh_version: s.env.version, model: c.info.model,
        provider: c.info.provider, features: s.connection.capabilities }) +
      "</div>")) + "</div>"
}
