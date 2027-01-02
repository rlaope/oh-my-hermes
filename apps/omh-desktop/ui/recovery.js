import { restoreReplies } from "./replyHistory.js"
import { stopMarker } from "./turnRecovery.js"
import { conversation } from "./state.js"
import { projectArgs } from "./project.js"
import { activeChat, allChats } from "./tabs.js"
import { commandSnapshot, historyEntries } from "./commandHistory.js"
import { readRecovery, savedRecovery } from "./turnJournal.js"
import { hasSecret } from "./share.js"

const storeKey = s => "omh.desktop.reopen.v1." + s.profileKey
const preference = s => "omh.desktop.saveDrafts." + s.profileKey
const recoveryKey = s => "omh.desktop.saveRecovery." + s.profileKey

// A fresh Hermes process can have a durable failed_turn marker without an
// inflight envelope. Never recover from prose or reach past a synthetic user.
export function recoverHistory(c) {
  const last = c.messages.at(-1)
  if (c.running || c.readOnly || c.interruption?.text || last?.role !== "assistant" ||
      last.display_kind !== "failed_turn" || stopMarker(last)) return
  const index = c.messages.findLastIndex(row => row.role === "user")
  if (index < 0) return
  const [entry] = historyEntries({ messages: [c.messages[index]] })
  if (!entry) return
  c.interruption = { reason: "failed", ...c.interruption, text: entry.text, attachments: entry.attachments,
    ambiguous: !!c.interruption?.ambiguous || c.messages.slice(index).some(row => row.role === "tool"),
    fromHistory: true }
}

export function toggleRecovery(s, storage) {
  const enabled = !s.saveRecovery
  storage.setItem(recoveryKey(s), enabled ? "on" : "off")
  if (!enabled) storage.removeItem(storeKey(s))
  s.saveRecovery = enabled
  s.lastTabs = ""
  rememberTabs(s, storage)
}
export function saveDrafts(s, storage) {
  try { return storage.getItem(preference(s)) === "on" } catch { return false }
}
export function toggleDrafts(s, storage) {
  const enabled = !s.saveDrafts
  storage.setItem(preference(s), enabled ? "on" : "off")
  if (!enabled) storage.removeItem(storeKey(s))
  s.saveDrafts = enabled
  s.lastTabs = ""
  rememberTabs(s, storage)
}

// Keep stable IDs, never runtime handles, permissions, file grants or history.
// New drafts restore their text only with explicit consent, never a folder grant.
export function rememberTabs(s, storage) {
  if (!s.connected || !s.profileKey || s.offline || s.restoring || !s.tabs.length) return
  // Fill the whole window even when the selected tab is near the end.
  const start = Math.max(0, Math.min(s.tabs.indexOf(s.c) - 11, s.tabs.length - 24))
  const tabs = s.tabs.slice(start, start + 24).map(c => ({
    id: c.stored || "",
    ...(s.saveDrafts && c.draft && c.draft !== c.submittedDraft && !hasSecret(c.draft) && { draft: c.draft }),
    ...(s.saveRecovery && { recovery: savedRecovery(c) }),
  }))
  const value = JSON.stringify({ active: s.tabs.indexOf(s.c) - start, tabs })
  if (s.lastTabs === value) return
  try {
    storage.setItem(storeKey(s), value)
    s.lastTabs = value
  } catch {
    // Leave the previous record intact and retry on the next edit or paint.
    return false
  }
}

export function reopenTabs(s, storage) {
  s.lastTabs = ""
  s.saveDrafts = saveDrafts(s, storage)
  try { s.saveRecovery = storage.getItem(recoveryKey(s)) === "on" } catch { s.saveRecovery = false }
  if (s.offline) return
  let saved
  try { saved = JSON.parse(storage.getItem(storeKey(s)) || "null") } catch { return }
  if (!Array.isArray(saved?.tabs) || !saved.tabs.length || saved.tabs.length > 24) return
  const seen = new Set()
  s.tabs = saved.tabs.map(row => {
    const c = conversation({ info: { ...s.defaults } })
    if (typeof row?.id === "string" && row.id && row.id.length <= 512 && !seen.has(row.id)) {
      c.stored = row.id
      c.gap = true
      if (s.saveRecovery) {
        const item = readRecovery(row.recovery)
        if (item && row.recovery.pending === true && item.ambiguous && item.reason === "connection")
          c.checkpoint = { text: item.text, attachments: item.attachments }
        else c.interruption = item
      }
      seen.add(row.id)
    }
    if (s.saveDrafts && typeof row?.draft === "string") c.draft = row.draft
    return c
  })
  s.c = Number.isInteger(saved.active) && s.tabs[saved.active] || s.tabs[0]
  s.open = s.tabs.filter(c => c.stored)
}

// Only resume after the new adapter has listed the ID for this profile.
// Restore the focused chat last so it owns the adapter's single task watcher.
export async function restoreSessions(s, rpc, context, current) {
  const tabs = new Set(s.tabs)
  const chats = allChats(s).filter(c => c.stored && (tabs.has(c) || activeChat(c) ||
    c.restoreDecisions || c.draft || c.files.length || c.queue?.length || c.checkpoint || c.interruption))
  const rows = new Map()
  const pages = new Set()
  let page
  do {
    const result = await rpc("session.list", page ? { page } : {})
    if (!current()) return
    for (const row of result.sessions || []) if (row.id) rows.set(row.id, row)
    page = result.next_page
    if (!page || pages.has(page)) break
    pages.add(page)
  } while (pages.size < 20 && chats.some(c => !rows.has(c.stored)))
  s.nextPage = page
  s.sessions = [...rows.values()]
  s.open = chats
  s.closedTabs = s.closedTabs.filter(c => !c.stored || chats.includes(c))
  let failed = 0
  for (const c of chats.sort((a,b) => Number(a === s.c) - Number(b === s.c))) {
    const row = rows.get(c.stored)
    const id = c.stored
    const readOnly = row?.resumable === false
    try {
      if (!row) throw Error("Session unavailable")
      const data = await rpc(readOnly ? "session.transcript" : "session.resume", { session_id: id })
      if (!current()) return
      if (!readOnly && !data.session_id) throw Error("Missing session handle")
      delete c.readOnly
      delete c.restoreDecisions
      delete c.catalog
      const resumed = conversation({ ...data, session_id: data.session_id || id,
        stored_id: data.stored_id || id, title: row.title || c.title, readOnly })
      const pending = c.checkpoint
      const original = pending || c.interruption
      // A new handle cannot authenticate the old turn. Preserve a copy for
      // inspection, but never infer that the prompt needs to be submitted.
      const failure = resumed.interruption
      const checkpoint = pending && resumed.running && !readOnly ? { ...pending, resuming: true } : undefined
      const interruption = failure ? { ...failure, text: original?.text || "", attachments: !!original?.attachments } :
        checkpoint ? undefined : pending ? { text: pending.text, attachments: pending.attachments,
          reason: "connection", ambiguous: true } : c.interruption
      const previousCommands = commandSnapshot(c)
      Object.assign(c, resumed, { draft: c.draft, files: c.files, collapsed: c.collapsed, dock: c.dock, tab: c.tab,
        // The new handle cannot confirm receipt of an in-flight follow-up.
        queue: c.queue, queuePaused: !!c.queue?.length,
        previousCommands, interruption, checkpoint, recall: undefined, turn: null,
        streamId: undefined, sealed: -1, turnStart: 0 })
      restoreReplies(s, c)
      recoverHistory(c)
      if (!readOnly) context(c)
    } catch {
      if (!current()) return
      failed++
      Object.assign(c, { id: undefined, gap: true, running: false, pending: false, decisions: [],
        readOnly: false, nextYolo: false, tasks: {}, activeAgents: new Set() })
    }
  }
  for (const c of s.tabs) {
    if (c.stored) continue
    c.nextYolo = false
    c.info = { ...s.defaults, ...projectArgs(c), ...c.nextModel,
      ...(c.nextEffort && { reasoning_effort: c.nextEffort.effort }) }
  }
  return failed
}

export const retryDelay = attempt => Math.min(30000, 600 * 2 ** Math.min(6, attempt))
