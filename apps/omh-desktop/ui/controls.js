import { agentsPage } from "./agentWork.js"
import { appearancePage } from "./appearance-view.js"
import { switchRow, browserSettings, suggestionPreferences } from "./preferences.js"
import { versionsPage } from "./updates.js"
import { btn, esc, icon, mini } from "./art.js"
import { details, mark } from "./render.js"
import { memoryPage } from "./memory.js"
import { keys } from "./shortcuts.js"
import { activeRoute, contextControl, familyFor, preferredVariant } from "./modelContext.js"
import { modelLabel } from "./modelLabel.js"

export const levelName = (level) =>
  ({ none: "Off", xhigh: "Extra high" })[level] ||
  (level ? level.charAt(0).toUpperCase() + level.slice(1) : "Default")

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
  return { label, requested, changed, hint: changed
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

export function modelEffort(s) {
  const { requested, changed, hint } = reasoning(s.c)
  const options = levels(s)
  const model = pickedModel(s)
  const isNew = model && (model.model !== s.c.info.model || model.provider !== s.c.info.provider)
  const keep = !requested || options.includes(requested)
  const selected = modelLabel(model?.name || model?.model || s.c.info.model)
  const locked = s.c.running && isNew
  return '<section class="effortPane"><div class="effortLegend row">' + icon("spark") +
    'Reasoning<span class="clip space" title="' + esc(selected) + '">' + esc(selected) + '</span>' +
    (isNew && (keep || locked) ? btn("useModel", locked ? "Queue model" : "Use model", "useModel") : "") +
    '</div><div class="levelChoices" role="group" aria-label="Reasoning effort">' +
    options.map((v, i) => '<button type="button" data-action="effortChoice:' + i +
      '" aria-pressed="' + (v === requested) + '"' + (locked ? " disabled" : "") +
      ' title="' + esc("Use " + selected + " · " + levelName(v)) + '">' + esc(levelName(v)) + "</button>").join("") +
    '</div>' + (locked ? '<p class="effortHint">Available after this turn</p>' :
      changed && !isNew ? '<p class="effortHint">' + esc(hint) + '</p>' :
      !keep ? '<p class="effortHint">Choose an available level to switch.</p>' : "") +
    contextControl(s, model) + "</section>"
}

export function autoAccept(c) {
  return c.nextYolo === true || c.info.yolo === true || c.info.approval_mode === "off"
}

export function approvalControl(c) {
  const on = autoAccept(c)
  const inherited = c.info.approval_mode === "off"
  const hint = inherited ? "Auto-accept is on in the Hermes profile" : on
    ? "Disable YOLO for this conversation" : "Enable YOLO · automatically accept command approvals"
  return btn("yolo", icon("shield") + '<span>' + (on ? "YOLO" : c.info.approval_mode === "smart" ? "Smart" : "Ask") + "</span>",
    "approvalChoice" + (on ? " enabled" : ""), hint, !!c.pending)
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
    tab("versions", "refresh", "Updates") + "</div>" +
    (s.page === "appearance" ? appearancePage(s) : s.page === "versions" ? versionsPage(s) : s.page === "agentWork" ? agentsPage(s) :
    (memory ? '<div class="memoryPane scroll">' + memoryPage(s) + "</div>" :
      '<div class="generalPane scroll"><h2>General</h2>' +
      '<h3>Composer</h3>' +
      suggestionPreferences(s) +
      switchRow("toggleSnow", "spark", "Typing particles", "", s.snow) +
      btn("shortcuts", icon("keyboard") + 'Keyboard shortcuts<kbd class="end">' + keys.shortcuts + "</kbd>",
        "wide preferenceAction") +
      browserSettings(s) +
      '<h3>Connection</h3>' +
      details({ profile: s.profile, project: c.info.project === "none" ? "No project" : c.info.project || (c.id ? "Session" : "Not selected"),
        workspace: c.info.cwd || "", omh_version: s.env.version, model: c.info.model,
        provider: c.info.provider, features: s.connection.capabilities }) +
      "</div>")) + "</div>"
}
