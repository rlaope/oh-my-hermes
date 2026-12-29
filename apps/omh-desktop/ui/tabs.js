import { btn, esc, ic, icon, spin } from "./art.js"
import { title } from "./sidebar.js"
import { chooseProject, projectArgs } from "./project.js"
import { conversation } from "./state.js"
import { recoveryLabel } from "./turnRecovery.js"

export const hasDraft = c => !!(c.draft || c.files.length)
export const allChats = s => [...new Set([...s.open, ...s.tabs, ...s.closedTabs])]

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
  return expired?.files || []
}

export function tabStrip(s) {
  return '<div class="chatTabs" role="group" aria-label="Conversation tabs">' + s.tabs.map((c, index) => {
    const label = !c.id && c.draft.trim() ? c.draft.trim().slice(0, 80) : title(c)
    const status = c.decisions.length ? "Needs you" : c.running ? "Working" : recoveryLabel(c) || (hasDraft(c) ? "Draft" : "")
    const indicator = c.running && !c.decisions.length ? spin :
      status ? '<i class="status ' + (c.decisions.length || recoveryLabel(c) ? "amber" : "pink") + '"></i>' : icon("chat")
    return '<div class="chatTab' + (s.c === c ? ' active' : '') + '">' +
      btn("tab:" + index, indicator + '<span class="clip">' + esc(label) + "</span>", "openTab",
        label + (status ? " · " + status : ""), false, s.c === c) +
      ic("closeTab:" + index, "x", "Close tab · " + label, "closeTab") + '</div>'
  }).join("") + '</div>'
}
