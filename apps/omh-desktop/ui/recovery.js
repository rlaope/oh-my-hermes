import { conversation } from "./state.js"
import { projectArgs } from "./project.js"
import { allChats } from "./tabs.js"

const storeKey = s => "omh.desktop.reopen.v1." + s.profileKey
const preference = s => "omh.desktop.saveDrafts." + s.profileKey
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
  const start = Math.max(0, s.tabs.indexOf(s.c) - 11)
  const tabs = s.tabs.slice(start, start + 24).map(c => ({
    id: c.stored || "",
    ...(s.saveDrafts && c.draft && !c.pending && { draft: c.draft }),
  }))
  const value = JSON.stringify({ active: s.tabs.indexOf(s.c) - start, tabs })
  if (s.lastTabs === value) return
  try {
    storage.setItem(storeKey(s), value)
    s.lastTabs = value
  } catch { /* Live reconnection still keeps the tabs. */ }
}

export function reopenTabs(s, storage) {
  s.lastTabs = ""
  s.saveDrafts = saveDrafts(s, storage)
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
  const chats = allChats(s).filter(c => c.stored && (s.tabs.includes(c) || c.running || c.restoreDecisions || c.decisions.length || c.draft || c.files.length))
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
      Object.assign(c, conversation({ ...data, session_id: data.session_id || id,
        stored_id: data.stored_id || id, title: row.title || c.title, readOnly }),
        { draft: c.draft, files: c.files, collapsed: c.collapsed, tab: c.tab })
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
