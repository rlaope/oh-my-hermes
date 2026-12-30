import { chooseProject, projectArgs } from "./project.js"
import { conversation } from "./state.js"

export const hasDraft = c => !!(c.draft || c.files.length)
export const allChats = s => [...new Set([...s.open, ...s.tabs, ...s.closedTabs])]

export function activeChat(c) {
  const { dag, persistent, background } = c.tasks || {}
  return c.running || c.pending || c.creating || c.pasting || c.decisions?.length || c.activeAgents?.size ||
    dag?.status === "running" || dag?.nodes?.some(node => node.status === "running") ||
    ["running", "armed"].includes(persistent?.status) ||
    background?.some(task => task.status === "running" || task.kanban_status === "running")
}

// Read-only transcripts have no live events or task owner. Once a transcript
// leaves the tab and reopen lists, the next visit can read it from history.
function discardTranscripts(s) {
  const retained = new Set([...s.tabs, ...s.closedTabs])
  s.open = s.open.filter(c => !c.readOnly || retained.has(c))
}

// A tab points to a conversation, not a second gateway session. Its identity
// survives the first send, when Hermes assigns a handle to the existing draft.
export function newChat(s, inProject) {
  const next = conversation({ info: { ...s.defaults } })
  const target = inProject && projectArgs(s.c)
  if (target) chooseProject(next, target)
  return next
}

export function showChat(s, next, append = false) {
  s.closedTabs = s.closedTabs.filter(c => c !== next)
  if (!s.tabs.includes(next)) {
    const current = s.tabs.indexOf(s.c)
    if (append || current === -1 || hasDraft(s.c) || s.c.running || s.c.decisions.length || s.c.interruption || s.c.checkpoint)
      s.tabs.push(next)
    else s.tabs[current] = next
  }
  s.c = next
  discardTranscripts(s)
  s.modelPick = null
}

export function adjacent(s, offset) {
  const count = s.tabs.length
  return s.tabs[(s.tabs.indexOf(s.c) + count + offset) % count]
}

// Keep a bounded, profile-local reopen list. No conversation content is saved
// to localStorage. The owning adapter stays live when a tab closes.
export function removeTab(s, index) {
  if (s.tabs.length < 2 || !s.tabs[index]) return []
  const [removed] = s.tabs.splice(index, 1)
  s.closedTabs.push(removed)
  if (s.c === removed) showChat(s, s.tabs[Math.min(index, s.tabs.length - 1)])
  const expired = s.closedTabs.length > 12 ? s.closedTabs.shift() : null
  if (expired?.readOnly) discardTranscripts(s)
  return expired?.files || []
}
