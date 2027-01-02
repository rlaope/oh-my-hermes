import { btn, icon } from "./art.js"
import { destinations, linkTarget } from "./links.js"

const prefix = "omh.desktop."
const options = { snow: true, promptHints: true, followAgents: false, compactUpdates: true, showTabBar: true, autoOverview: true, queueFollowups: false }

export function preferences(storage) {
  const values = { ...options, linkTarget: "internal" }
  try {
    storage ??= globalThis.localStorage
    values.linkTarget = linkTarget(storage.getItem(prefix + "linkTarget"))
    for (const key of Object.keys(options)) {
      const raw = storage.getItem(prefix + key)
      if (raw === "off" || raw === "on") values[key] = raw === "on"
    }
  } catch {
    // A blocked preferences store must not keep the app from starting.
  }
  return values
}

export function setPreference(s, key, value, notify, storage) {
  if (key === "linkTarget") {
    if (!Object.hasOwn(destinations, value)) return
    s.linkTarget = value
  } else if (Object.hasOwn(options, key)) {
    s[key] = !s[key]
    value = s[key] ? "on" : "off"
  } else return
  try {
    (storage ?? globalThis.localStorage).setItem(prefix + key, value)
  } catch {
    notify("This change will last until you close Desktop. Local storage is unavailable.")
  }
}

export function switchRow(action, glyph, label, hint, enabled) {
  return btn(action, icon(glyph) + '<span class="space">' + label +
    (hint ? "<small>" + hint + "</small>" : "") + '</span><i aria-hidden="true" class="settingSwitch' +
    (enabled ? " active" : "") + '"></i>', "wide preferenceAction", label, false, !!enabled)
}

export function browserSettings(s) {
  const target = linkTarget(s.linkTarget)
  return '<h3>Web links</h3><section class="browserPreference"><div class="row">' + icon("globe") +
    '<span class="space">Open links in</span><div role="group" aria-label="Open links in" class="browserChoices">' +
    Object.entries(destinations).filter(([key]) => key !== "aside" || s.setupAvailable)
      .map(([key, label]) => btn("linkTarget:" + key, label, "", "", false, key === target)).join("") +
    '</div></div><small>Right-click a link for other options. Desktop previews use a separate private window.</small>' +
    btn("browser", icon("globe") + "Open a web address", "openAddress") + "</section>"
}

const sources = { state: "Tasks", hermes: "Hermes", off: "Off" }

export function suggestionPreferences(s) {
  const mode = s.connection?.suggestion_mode
  const local = mode === "default" || mode === "state"
  const enabled = mode !== "off" && mode !== "unavailable"
  const toggle = enabled ? switchRow("promptHints", "chat", "Next prompt suggestions",
    "Tab fills the draft without sending it. Esc dismisses the suggestion.", s.promptHints !== false) : ""
  if (s.offline || !mode) return toggle
  if (mode === "unavailable") return '<p>Update OMH to enable next prompt suggestions.</p>'
  const detail = mode === "off" ? "Suggestions are off for this OMH profile." :
    local ? "Uses your current tasks and next steps without another model request." :
      "Hermes can suggest a follow-up in its reply. Desktop can also use task progress."
  return toggle + '<section class="browserPreference sourcePreference"><div class="row">' + icon("spark") +
    '<span class="space">Suggestion source</span><div role="group" aria-label="Suggestion source" class="browserChoices">' +
    Object.entries(sources).map(([key, label]) => btn("source:" + key, label, "", "", false,
      key === (local ? "state" : mode))).join("") + '</div></div><small>' + detail + '</small></section>'
}

export function chooseSource(s, mode, { rpc, confirmAction, render, clear, notify }) {
  const connection = s.connection, previous = connection?.suggestion_mode
  if (!Object.hasOwn(sources, mode) || !previous || previous === "unavailable" ||
      previous === mode || (mode === "state" && previous === "default") || s.offline || s.page !== "general") return
  const description = mode === "hermes" ? "Hermes may add a suggested prompt to future replies." :
    mode === "state" ? "Use task progress without asking Hermes to generate suggestions." :
    "Turn off next prompt suggestions for this profile."
  return confirmAction("Change suggestion source?", description +
    " This changes the OMH profile used by Desktop and the terminal. Nothing is sent automatically.", "Save for profile",
    async () => {
      if (s.connection !== connection || !s.connected || s.restoring || s.offline) return
      const result = await rpc("suggestions.set", { mode, previous, confirmed: true })
      if (s.connection !== connection) return
      if (result.mode !== mode) return notify("OMH could not confirm the new suggestion source.")
      connection.suggestion_mode = mode
      clear()
      render()
    })
}
