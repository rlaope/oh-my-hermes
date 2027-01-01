import { btn, esc, icon } from "./art.js"
import { menuIcon } from "./conversationMenu.js"
import { keys } from "./shortcuts.js"
import { isNewer } from "./updates.js"

// Shipped with the UI. A remote update check must never announce an uninstalled build.
export const desktopRelease = "0.1.28"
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
    ["grid", "Docked Workbench & localhost preview",
      "Explore workspace files, inline artifact review, live localhost previews with element inspection, Overview PR cards, and offline skill-eval fit in one resizable panel."],
    ["stack", "Places hub, OMH tools & live DAG controls",
      "Inspect Work Board, Signals, Cron Inbox and Artifacts in Places; run read-only OMH Doctor, local model discovery, opt-in Proofread, and Pause/Resume/Stop DAG nodes live."],
    ["palette", "Multi-window, custom text size & smoother updates",
      "Open extra Desktop windows or pop out Workbench tabs, tune chat font size (14px default), and enjoy incremental DOM patching with non-blocking adapter lanes."],
  ]
  if (s.setupAvailable) highlights.push(["shield", "macOS may block this app",
    "Mac builds through 0.1.28 use ad hoc signing without Apple notarization."])
  highlights.push(["download", "Check your download",
    "Open the Oh-My-Hermes Desktop release on GitHub. Compare your download’s SHA-256 checksum with the value in the matching .sha256 file."])
  const steering = [
    ["chat", "Follow live replies",
      "New text appears smoothly, even when a long reply arrives in bursts."],
    ["pencil", "Steer the current reply",
      "By default, follow-ups go straight to Hermes while it’s working."],
    ["clock", "Queue follow-ups",
      "Enable Queue follow-ups in Settings › General to stack messages above the composer. Choose Send now to send one immediately."],
  ]
  const responsiveness = [
    ["chat", "Keep typing as replies arrive",
      "Desktop updates the part of a reply that’s still streaming and spends less time refreshing inactive views."],
    ["refresh", "Keep your draft through a reconnect",
      "If the connection drops, Desktop keeps your edits and reconnects without resending earlier messages."],
  ]
  const projects = [
    ["folder", "Choose a project before you type",
      "Open the project menu above your first message to pick a recent folder, start a New Project or work with No Project."],
  ]
  const archive = [
    ["archive", "Archive in one click",
      "Hover over an idle conversation in the sidebar or focus it with Tab, then select Archive. Running conversations stay in place."],
    ["refresh", "Restore a conversation",
      "Expand Archived and use Restore to sidebar next to the conversation."],
  ]
  const sidebar = [
    ["side", "Resize the sidebar",
      "Drag the right edge to fit longer titles or make room for chat. Desktop remembers the width after a restart."],
    ["usage", "Check limits and costs",
      "Open Settings → Usage to compare provider limits, credits and costs by model."],
    ["keyboard", "Adjust the width from the keyboard",
      "Focus the divider and use the Left and Right arrow keys. Press Home or double-click the divider to restore the default width."],
    ["download", "Spot available updates",
      "The download icon appears beside Settings when an update is available. Select it to compare versions."],
  ]
  const conversations = [
    ["chat", "Focus on one conversation",
      "Start typing without choosing a project. Use + to add a folder. Switch conversations or return to drafts in the sidebar."],
    ["pencil", "Make your profile yours",
      "Choose what Hermes calls you in General. The arrow next to your name shows available updates. Choose when to restart."],
    ["todo", "Read progress at a glance",
      "Finished tasks fade without a strikethrough. Short updates stay next to their tools. Choose full replies in General."],
    ["share", "Share a snapshot",
      "Preview messages and exclude any you want to keep private. Copy a link or Markdown from the conversation menu."],
    ["box", "Choose a model and reasoning level together",
      "Compare the levels available for each model in the same picker."],
    ["gateway", "Find a bot’s recent work",
      "Choose a bot in Gateway to see its threads, files, usage and connections."],
  ]
  const edits = [
    ["review", "Review file edits",
      "Open Review to see the latest file edit and its recorded diff. Todo updates no longer count as file edits."],
    ["todo", "Track work as it runs",
      "See how many tasks remain, follow elapsed time when available and recognize subagents by their marks."],
  ]
  const prior = [
    ["clock", "Pick up an interrupted prompt",
      "Review the prompt before retrying. Search earlier prompts and commands with " + keys.commandHistory + "."],
    ["gateway", "See your other machines",
      "Add a trusted SSH host in Gateway for a read-only view of its bots and conversations. Copy thread IDs from the conversation header."],
    ["globe", "Follow computer activity in chat",
      "See browser actions and available screenshots as the agent works. Recognize Slack, Discord and GitHub links by their icons."],
  ]
  if (s.setupAvailable) prior.push(["palette", "Adjust window transparency",
    "Use the Window transparency slider in Appearance to see your Mac desktop behind the chat."])
  const list = items => "<ul>" + items.map(([symbol, title, detail]) => '<li>' + menuIcon(symbol) +
    '<div><b>' + esc(title) + '</b><p>' + esc(detail) + '</p></div></li>').join("") + "</ul>"
  let last
  try { last = storage.getItem(seenKey) } catch { /* Reading the notes still works. */ }
  const earlier = (version, rows) => {
    const open = automatic && (!last || isNewer(version, last))
    return '<details data-row="release-' + version.split(".").at(-1).padStart(3, "0") + '"' +
      (open ? " open data-default-open" : "") + "><summary>Also in " + version + "</summary>" + list(rows) + "</details>"
  }
  modal("What’s new", '<div class="releaseNotes"><div class="releaseBadge">' + icon("spark") +
    'OMH Desktop ' + desktopRelease + '</div>' + list(highlights) +
    earlier("0.1.27", steering) +
    earlier("0.1.26", responsiveness) + earlier("0.1.25", projects) + earlier("0.1.24", archive) +
    earlier("0.1.23", sidebar) + earlier("0.1.22", conversations) + earlier("0.1.21", edits) +
    earlier("0.1.20", prior) +
    '<div class="row">' + btn("close", "Got it", "primary end") +
    '</div></div>', { releaseNotes: true })
  try {
    if (last == null || isNewer(desktopRelease, last)) storage.setItem(seenKey, desktopRelease)
  } catch { /* Settings can still show the bundled notes without storage. */ }
  return true
}
