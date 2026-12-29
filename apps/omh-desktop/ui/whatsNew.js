import { btn, esc, icon } from "./art.js"
import { keys } from "./shortcuts.js"
import { isNewer } from "./updates.js"

// Shipped with the UI. A remote update check must never announce an uninstalled build.
export const desktopRelease = "0.1.20"
const seenKey = "omh.desktop.lastRelease"

export function releaseNotice(storage) {
  try {
    const previous = storage.getItem(seenKey)
    if (previous == null) {
      // Pre-0.1.20 installations saved tabs but no version. Look only at key
      // names, before the first connection writes a fresh tab for this profile.
      let existing = false
      for (let i = 0; i < storage.length; i++) {
        if (storage.key(i)?.startsWith("omh.desktop.reopen.v1.")) {
          existing = true
          break
        }
      }
      if (!existing) storage.setItem(seenKey, desktopRelease)
      return existing
    }
    return isNewer(desktopRelease, previous)
  } catch {
    return false
  }
}

export function showRelease(s, storage, modal, automatic = false) {
  if (automatic && (!s.connected || s.error || s.busy || s.restoring || s.modal || s.menu || s.page ||
      s.tabs.some(c => c.running || c.pending || c.gap || c.interruption || c.checkpoint || c.decisions.length) ||
      s.sessions.some(row => row.needs_you))) return false
  const highlights = [
    ["clock", "Pick up an interrupted prompt",
      "Review the prompt before retrying. Search earlier prompts and commands with " + keys.commandHistory + "."],
    ["gateway", "See your other machines",
      "Add a trusted SSH host in Gateway for a read-only view of its bots and conversations. Copy thread IDs from the conversation header."],
    ["globe", "Follow computer activity in chat",
      "See browser actions and available screenshots as the agent works. Recognize Slack, Discord and GitHub links by their icons."],
  ]
  if (s.setupAvailable) highlights.push(["palette", "Adjust window transparency",
    "Use the Window transparency slider in Appearance to see your Mac desktop behind the chat."])
  modal("What’s new", '<div class="releaseNotes"><div class="releaseBadge">' + icon("spark") +
    'OMH Desktop ' + desktopRelease + '</div><ul>' +
    highlights.map(([symbol, title, detail]) => '<li>' + icon(symbol) + '<div><b>' + esc(title) +
      '</b><p>' + esc(detail) + '</p></div></li>').join("") +
    '</ul><div class="row">' + btn("close", "Got it", "primary end") + '</div></div>', { releaseNotes: true })
  try {
    const last = storage.getItem(seenKey)
    if (last == null || isNewer(desktopRelease, last)) storage.setItem(seenKey, desktopRelease)
  } catch { /* Settings can still show the bundled notes without storage. */ }
  return true
}
