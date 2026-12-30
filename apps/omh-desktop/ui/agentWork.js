import { btn, esc, icon, spin } from "./art.js"
import { liveWorking } from "./inbox.js"
import { title } from "./sidebar.js"
import { switchRow } from "./preferences.js"

const active = row => ["starting", "active", "running", "working", "in_progress"].includes(row.status || row.kanban_status)
const count = (n, word) => n ? n + " " + word + (n === 1 ? "" : "s") : ""

// Inventory rows don't require a resume. A live handle replaces its stored
// session row and is resolved again on click, even after the list reorders.
export function agentWork(s) {
  const sessions = new Map((s.sessions || []).map(row => [row.id, row]))
  const work = []
  function append(live, session) {
    const tasks = live?.tasks || {}
    const id = live?.stored || live?.id || session?.id
    if (!id || live?.readOnly || live?.gap) return
    const requests = live ? live.decisions.length : Number(!!(session?.needs_you || session?.status === "waiting"))
    const agents = live?.activeAgents?.size || 0
    const background = (tasks.background || []).filter(active).length
    const running = liveWorking(live) || agents || background || session?.running || session?.active || active(session || {})
    const paused = ["paused", "blocked", "failed"].includes(tasks.persistent?.status) ||
      ["paused", "blocked", "failed"].includes(tasks.dag?.status)
    if (!requests && !running && !paused) return
    const state = requests ? "Needs you" : running ? "Working" : "Review"
    const detail = [count(requests, "request"), count(agents, "subagent"), count(background, "background task"),
      tasks.dag?.status && "DAG · " + tasks.dag.status,
      tasks.persistent?.status && "Persistent · " + tasks.persistent.status, live?.info?.model || session?.model]
      .filter(Boolean).join("   /   ")
    work.push({ live, session, key: encodeURIComponent(id), state, detail, name: title(live || session) })
  }
  for (const live of s.open || []) {
    const session = sessions.get(live.stored) || sessions.get(live.id)
    sessions.delete(live.stored)
    sessions.delete(live.id)
    append(live, session)
  }
  for (const session of sessions.values()) append(null, session)
  return work
}

export function agentsPage(s) {
  const rows = agentWork(s)
  return '<div class="generalPane agentPane scroll"><div class="row"><h2>Agent activity</h2>' +
    btn("refresh", icon("refresh") + "Refresh", "soft end", "Refresh sessions", !!s.listing) +
    '</div><p>Current profile · Open a conversation to review its tools, decisions and progress.</p>' +
    switchRow("followAgents", "panel", "Show overview when a subagent starts",
      "Only for the conversation you’re viewing.", s.followAgents) +
    (rows.length ? ["Needs you", "Working", "Review"].map(state => {
      const group = rows.filter(row => row.state === state)
      return group.length ? '<h3>' + state + ' · ' + group.length + '</h3><div class="workRows">' +
        group.map(({ name, live, session, key, detail }) =>
          btn("workChat:" + key, (state === "Working" ? spin : icon(state === "Review" ? "clock" : "inbox", "pink")) +
            '<span class="space"><b class="clip">' + esc(name) + '</b><small class="clip">' +
            esc(detail || (session?.resumable === false ? "View transcript" : "Open conversation")) +
            "</small></span>" + icon("right"), "wide workChat", "", !!live?.pending)).join("") + '</div>' : ""
    }).join("") : '<div class="emptyInbox">' + icon("done") +
      '<strong>No active work</strong><span>Running sessions and requests will appear here.</span></div>') +
    (s.nextPage ? btn("older", "Load older conversations", "soft") : "") + "</div>"
}
