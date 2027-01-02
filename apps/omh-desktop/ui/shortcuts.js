import { esc } from "./art.js"

// Native menu accelerators and WebKit key events share the same action names.
const mac = /^Mac/.test(globalThis.navigator?.platform || "")
const mod = mac ? "⌘" : "Ctrl+"
const shift = mac ? "⇧" : "Shift+"
const alt = mac ? "⌥" : "Alt+"
export const keys = {
  new: mod + "N", newTab: mod + "T", closeTab: mod + "W", reopenTab: mod + shift + "T",
  gateway: mod + shift + "G", attention: mod + shift + "I", nextTab: "Ctrl+Tab", previousTab: "Ctrl+Shift+Tab",
  project: mod + "O", files: mod + "P", commands: mod + shift + "P", search: mod + "K",
  commandHistory: mod + shift + "H",
  collapse: mod + "B", overview: mod + alt + "O", settings: mod + ",", shortcuts: mod + "/",
}

const codes = {
  KeyN: "new", KeyT: "newTab", KeyW: "closeTab", KeyO: "project", KeyP: "files",
  KeyK: "search", KeyB: "collapse", KeyF: "findMemory", Comma: "settings", Slash: "shortcuts",
}
const shifted = { KeyG: "gateway", KeyH: "commandHistory", KeyI: "attention", KeyT: "reopenTab", KeyP: "commands", BracketLeft: "previousTab", BracketRight: "nextTab" }

// Resolve non-Latin layouts by physical key. Keep macOS Control text bindings,
// AltGr, composition, and unrelated combinations in the native editor.
export function shortcutFor(e, apple = mac) {
  if (e.isComposing || e.keyCode === 229 || e.defaultPrevented || e.getModifierState?.("AltGraph")) return ""
  if (e.ctrlKey && !e.metaKey && !e.altKey && e.key === "Tab")
    return e.shiftKey ? "previousTab" : "nextTab"
  if (e.metaKey && e.ctrlKey || !e.metaKey && (apple || !e.ctrlKey)) return ""
  const key = e.key.toUpperCase()
  const code = e.code || (/^[1-9]$/.test(key) ? "Digit" + key : /^[A-Z]$/.test(key) ? "Key" + key :
    ({ ",": "Comma", "/": "Slash", "[": "BracketLeft", "]": "BracketRight" })[key])
  if (e.altKey) return !e.shiftKey && code === "KeyO" ? "overview" : ""
  if (/^Digit[1-9]$/.test(code) && !e.shiftKey) return "tabNumber:" + code.slice(-1)
  return (e.shiftKey ? shifted : codes)[code] || ""
}

// Zoom remains available during setup, offline and in dialogs. Prefer the
// typed symbol so a layout's + key is not mistaken for a numbered tab.
export function zoomShortcut(e, apple = mac) {
  if (e.defaultPrevented || e.isComposing || e.keyCode === 229 || e.altKey || e.getModifierState?.("AltGraph")) return ""
  if (apple ? !e.metaKey || e.ctrlKey : !e.ctrlKey || e.metaKey) return ""
  if (e.key === "+" || e.key === "=") return "in"
  if (e.key === "-") return "out"
  return e.key === "0" ? "100" : ""
}

export function shortcutAllowed(s, action) {
  if (typeof action !== "string" || (!Object.hasOwn(keys, action) && !/^tabNumber:[1-9]$/.test(action))) return false
  if (action === "closeTab") return true
  if (!s.connected || s.busy || s.modal) return false
  if (s.offline && !["search", "settings", "collapse", "shortcuts", "gateway"].includes(action)) return false
  return !s.page || !["files", "overview", "commandHistory"].includes(action)
}

export function shortcutSheet(offline = false) {
  /** @type {[string, string[][]][]} */
  const groups = [
    ["Conversations", [
      ["New conversation", keys.new], ["New conversation here", keys.newTab],
      ["Close conversation or window", keys.closeTab], ["Reopen closed conversation", keys.reopenTab],
      ["Next conversation", keys.nextTab], ["Previous conversation", keys.previousTab],
      ["Go to conversation", mod + "1–8"], ["Last conversation", mod + "9"],
    ]],
    ["Workspace", [
      ["Inbox", keys.attention], ["Choose project", keys.project], ["Find files", keys.files],
      ["Command palette", keys.commands], ["Toggle overview", keys.overview],
      ["Command history", keys.commandHistory],
      ["Find in conversation or memory", mod + "F"],
    ]],
    ["Navigation", [
      ["Search", keys.search], ["Gateway", keys.gateway], ["Toggle sidebar", keys.collapse],
      ["Settings", keys.settings], ["Keyboard shortcuts", keys.shortcuts],
      ["UI zoom in / out / reset", mod + "+ / " + mod + "− / " + mod + "0"],
      ["Dismiss or go back", "Esc"],
    ]],
    ["Image viewer", [
      ["Previous or next image", "← / →"], ["Zoom out or in", "− / +"],
      ["Fit to window", "0"], ["Actual size", "1"], ["Close viewer", "Esc"],
    ]],
    ["Composer", [
      ["Send message", "Enter"], ["New line", "Shift+Enter"], ["Queue follow-up / submit interview", mod + "Enter"],
      ["Mention workspace files or chats", "@"],
      ["Insert suggested prompt", "Tab"], ["Dismiss suggested prompt", "Esc"],
      ["Recall prompts from an empty draft", "↑ / ↓"],
    ]],
  ]
  return '<div class="shortcutSheet">' + groups.filter(([name]) => !offline || name === "Navigation")
    .map(([name, pairs]) => '<section><h3>' + name + '</h3>' +
      Array.from(pairs, ([label, key]) => '<div class="row">' + esc(label) +
        '<kbd class="end">' + esc(key) + '</kbd></div>').join("") + "</section>").join("") + "</div>"
}
