// Session identity is always a gateway-issued handle. No local transcript cache.
export function conversation(data = {}) {
  return {
    id: data.session_id,
    stored: data.stored_id || data.session_id,
    info: data.info ?? {},
    title: data.title || "",
    tasks: data.tasks || {},
    messages: historyRows(data.history),
    decisions: [],
    files: [],
    pasting: false,
    draft: "",
    running: !!data.info?.running,
    pending: false,
    gap: false,
    nextModel: null,
    nextEffort: null,
    nextYolo: false,
    tab: "todos",
    collapsed: false,
    activity: "",
    agents: [],
    jobs: [],
    ...(data.readOnly && { readOnly: true }),
  }
}

export const textOf = (content) =>
  Array.isArray(content)
    ? content
        .map((part) =>
          typeof part === "string" ? part : part?.text || (part?.type?.includes("image") ? "[Image]" : ""),
        )
        .join("\n")
    : typeof content === "object"
      ? JSON.stringify(content ?? "", null, 2)
      : String(content ?? "")

function historyRows(history = []) {
  const rows = []
  for (const m of history) {
    const text = textOf(m.content ?? m.text)
    if (m.role === "tool") {
      const old = m.tool_call_id && rows.findLast((r) => r.call && r.call === m.tool_call_id)
      if (old) {
        old.text = text
        old.finished = true
      } else rows.push({ role: "tool", name: m.name || m.tool_name || "Tool", text, finished: true })
    } else if (m.role === "assistant" || m.role === "user") {
      if (text) rows.push({ role: m.role, text, history: true })
      for (const call of Array.isArray(m.tool_calls) ? m.tool_calls : []) {
        rows.push({
          role: "tool",
          call: call.id,
          name: call.function?.name || call.name || "Tool",
          args: textOf(call.function?.arguments ?? call.args),
          text: "",
          finished: true,
        })
      }
    }
  }
  return rows
}

export function observe(c, event, p) {
  const rows = c.messages
  const row = rows.at(-1)
  const turn = p.admission_id
  const stale = turn && c.turn && turn !== c.turn
  switch (event) {
    case "tasks.updated":
      c.tasks = p
      break
    case "decision":
      if (!c.decisions.some((d) => d.request_id === p.request_id)) c.decisions.push(p)
      break
    case "decision.resolved":
      c.decisions = c.decisions.filter((d) => d.request_id !== p.request_id)
      break
    case "message.start":
      c.turn = turn
      c.running = true
      c.activity = ""
      break
    case "message.delta":
      if (stale) return
      c.running = true
      if (row?.streaming) row.text += p.text || ""
      else rows.push({ role: "assistant", streaming: true, text: p.text || "" })
      break
    case "message.interim":
      if (stale) return
      if (row?.streaming) row.streaming = false
      else if (!p.already_streamed && p.text) rows.push({ role: "assistant", text: p.text })
      break
    case "message.complete":
    case "error":
      if (stale) return
      c.activity = ""
      c.running = false
      c.turn = null
      if (row?.streaming) {
        row.streaming = false
        if (p.text) row.text = p.text
      } else if (p.text && event !== "error") rows.push({ role: "assistant", text: p.text })
      if (event === "error" || p.error || p.status === "error")
        rows.push({ role: "notice", text: textOf(p.error || p.message || p.text || "The turn failed.") })
      if (p.status === "interrupted") rows.push({ role: "notice", text: "Interrupted" })
      break
    case "tool.start":
    case "tool.complete": {
      if (stale) return
      if (row?.streaming) row.streaming = false
      const key = p.tool_call_id || p.call_id || p.id
      const name = p.name || p.tool_name || "Tool"
      const matched =
        event === "tool.complete" &&
        rows.findLast(
          (r) => r.role === "tool" && !r.finished && (key && r.call ? r.call === key : r.name === name),
        )
      const tool = matched || { role: "tool", name, call: key, args: textOf(p.args), text: "" }
      if (!matched) rows.push(tool)
      tool.finished = event === "tool.complete"
      if (tool.finished) tool.text = textOf(p.result ?? p.error)
      c.activity = tool.finished ? "" : name
      break
    }
    case "session.replay_gap":
      c.gap = true
      c.running = false
      break
    case "btw.complete":
    case "background.complete":
      rows.push({
        role: "side",
        name: event === "btw.complete" ? "Side question" : "Background task",
        question: p.question || p.task,
        text: textOf(p.text || p.error),
      })
      break
    case "status.update":
    case "status":
    case "agent.status":
    case "tool.generating":
      c.activity = p.text || p.name || ""
      break
    case "session.info":
    case "model.changed":
      c.info = { ...c.info, ...(p.info || p) }
      break
    case "session.title":
    case "title.updated":
      if (p.title) c.title = p.title
      break
    default:
      return false
  }
  return true
}

// Layer actual dependency edges. Keep disconnected and unresolved nodes visible.
export function layers(nodes) {
  const pending = new Set(nodes.map((n) => n.id))
  const levels = []
  while (pending.size) {
    let batch = nodes.filter(
      (n) => pending.has(n.id) && !(n.depends_on || []).some((id) => pending.has(id)),
    )
    if (!batch.length) batch = nodes.filter((n) => pending.has(n.id))
    levels.push(batch)
    for (const node of batch) pending.delete(node.id)
  }
  return levels
}
