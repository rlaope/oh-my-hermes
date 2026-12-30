import { btn, esc, icon, spin } from "./art.js"
import { mark } from "./render.js"
import { modelLabel } from "./modelLabel.js"
import { textOf } from "./state.js"

const ACTIVE_STATES = new Set(["running", "active", "in_progress", "starting", "working", "queued"])

export function subagentId(agent) {
  if (!agent || typeof agent !== "object") return ""
  for (const key of ["subagent_id", "id", "agent_id", "task_id"]) {
    const val = agent[key]
    if (typeof val === "string" && val.trim()) return val.trim()
  }
  return ""
}

export function subagentActive(agent) {
  const status = String(agent?.status || "").toLowerCase()
  return ACTIVE_STATES.has(status)
}

export function formatSubagentTail(data) {
  if (!data) return ""
  if (typeof data === "string") return data
  for (const key of ["tail", "text", "output", "content", "log"]) {
    if (typeof data[key] === "string" && data[key].trim()) return data[key]
  }
  const list = data.messages || data.entries || data.events || data.rows
  if (Array.isArray(list) && list.length) {
    return list
      .map(row => {
        if (typeof row === "string") return row
        if (!row || typeof row !== "object") return ""
        const role = row.role || row.kind || row.type || ""
        const body = textOf(row.text ?? row.content ?? row.message ?? row.summary ?? "")
        return (role ? "[" + role + "] " : "") + body
      })
      .filter(Boolean)
      .join("\n\n")
  }
  if (data.found === false) return "Subagent transcript is no longer available in memory."
  return ""
}

export function subagentModalBody(m, c) {
  const agent = m?.subagent || {}
  const id = m?.subagentId || subagentId(agent)
  const active = m?.subagentLive ?? subagentActive(agent)
  const status = String(agent.status || (active ? "running" : "completed"))
  const model = agent.model ? '<span class="row subagentModel">' + mark(agent.model, agent.provider) +
    esc(modelLabel(agent.model)) + "</span>" : ""
  const task = agent.task || agent.description || agent.prompt || ""
  const canControl = !!(active && c?.id && !c.readOnly && !c.gap && id)
  const log = m?.subagentLoading && !m.subagentTail
    ? '<div class="waiting">' + spin + "Loading subagent stream…</div>"
    : m?.subagentError
      ? '<p class="amber" role="alert">' + esc(m.subagentError) + "</p>"
      : '<pre class="subagentLog scroll">' + esc(m?.subagentTail || "No live output captured yet.") + "</pre>"

  return (
    '<div class="subagentInspector">' +
    '<div class="row subagentMeta">' +
    '<span class="tag">' + (active ? spin : icon(status === "failed" ? "x" : "tick", status === "failed" ? "amber" : "green")) +
    " " + esc(status) + "</span>" +
    model +
    (id ? '<span class="mono dim clip">' + esc(id) + "</span>" : "") +
    btn("subagentRefresh", icon("refresh") + "Refresh", "soft end", "Refresh live output") +
    "</div>" +
    (task ? '<p class="subagentTask">' + esc(String(task).slice(0, 400)) + "</p>" : "") +
    log +
    (canControl
      ? '<div class="row subagentControls">' +
        '<input id="subagentSteerInput" type="text" autocomplete="off" placeholder="Steer this subagent…" aria-label="Steer subagent">' +
        btn("subagentSteer", "Steer", "primary", "Send guidance to subagent", !!m?.subagentPending) +
        btn("subagentInterrupt", icon("close") + "Interrupt", "soft subagentStop", "Interrupt subagent", !!m?.subagentPending) +
        "</div>"
      : "") +
    "</div>"
  )
}
