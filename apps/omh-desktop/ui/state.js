// Session identity is always a gateway-issued handle. No local transcript cache.
import { reasoningDelta, stopReasoning, finishTiming } from "./replyTiming.js"
import { recoveryReason } from "./turnRecovery.js"
import { imageList, videoList } from "./media.js"
import { observeAgent } from "./agentMarks.js"
import { fileActivityStatus } from "./fileActivity.js"
import { failedTurn, interruptedPrompt, settlePrompt } from "./turnJournal.js"
import { trackCompression } from "./conversationFold.js"
import { clearTodoSpark, observeTodos, settleTodos } from "./todoSpark.js"
import { dismissTasks, tasksFinished } from "./taskDock.js"

export function conversation(data = {}) {
  return {
    id: data.session_id,
    stored: data.stored_id || data.session_id,
    // A new chat always sends an explicit private-workspace request. Never infer
    // a folder from the launcher or assign an origin to a resumed session.
    info: data.session_id || data.readOnly || data.info?.project || data.info?.cwd
      ? data.info ?? {}
      : { ...data.info, project: "none", cwd: "" },
    title: data.title || "",
    tasks: data.tasks || {},
    messages: historyRows(data.history),
    compressions: data.info?.usage?.compressions,
    compactedBefore: undefined,
    ...(data.inflight?.status === "error" && !data.info?.running && !data.readOnly &&
      { interruption: interruptedPrompt(null, data.inflight) }),
    decisions: [],
    files: [],
    queue: [],
    queuePaused: false,
    artifactComments: [],
    catalog: null,
    catalogRequest: null,
    pasting: false,
    creating: null,
    draft: "",
    running: !!data.info?.running,
    // A resumed turn can replay previous tool starts without their start time.
    timingLive: !data.info?.running,
    reasoningSince: 0, reasoningMs: 0, reasoningText: "", streamedCharacters: 0,
    pending: false,
    gap: false,
    nextModel: null,
    nextEffort: null,
    nextYolo: false,
    tab: "todos",
    collapsed: false,
    todoOpen: undefined,
    dock: undefined,
    activity: "",
    activeAgents: new Set(),
    agentMarks: [],
    agents: [],
    jobs: [],
    ...(data.readOnly && { readOnly: true }),
  }
}

export const textOf = (content) =>
  Array.isArray(content)
    ? content
        .map((part) =>
          typeof part === "string" ? part : /thinking|reasoning/i.test(part?.type) ? "" :
            part?.text || (part?.type?.includes("image") ? "[Image]" : ""),
        )
        .join("\n")
    : typeof content === "object"
      ? JSON.stringify(content ?? "", null, 2)
      : String(content ?? "")

const rowId = id => Number.isSafeInteger(id) && id > 0
const reactionList = value => Array.isArray(value) &&
  value.every(r => typeof r?.emoji === "string" && ["user", "agent"].includes(r.author))

function replyMetadata(row, p, live = false, id = p.row_id) {
  if (Number.isFinite(p.timestamp) && p.timestamp > 0) row.timestamp = p.timestamp
  else if (live && !row.timestamp && !p.replay && !p.replayed) row.timestamp = Date.now() / 1000
  if (rowId(id) && (!row.row_id || row.row_id === id)) row.row_id = id
  if (reactionList(p.reactions) && (!rowId(id) || row.row_id === id)) row.reactions = p.reactions
  return row
}

function historyRows(history = []) {
  const rows = []
  // A compact history can contain thousands of tool results with no call row.
  // Index only unmatched calls, preserving newest-first matching for reused IDs.
  const pending = new Map()
  for (const m of history) {
    const images = imageList(m.images)
    const videos = m.role === "assistant" ? videoList(m.videos) : []
    const parts = m.content ?? m.text
    const text = textOf(images.length && Array.isArray(parts)
      ? parts.filter(p => !p?.type?.includes("image")) : parts)
    if (m.role === "tool" || m.role === "function") {
      const key = m.tool_call_id || m.tool_id
      const calls = pending.get(key)
      const old = calls?.pop()
      if (calls?.length === 0) pending.delete(key)
      const args = old?.args?.trim() && old.args !== "{}" ? old.args : textOf(m.args ?? "")
      const result = { text, args, images, viewed: m.image_viewed === true, context: m.context, duration: m.duration_s, missing: false,
        projected: !text.trim(), status: m.status }
      if (old) Object.assign(old, result)
      else rows.push({ role: "tool", ...(key && { call: key }), name: m.name || m.tool_name || "Tool", ...result, finished: true })
    } else if (m.role === "assistant" || m.role === "user") {
      const documents = m.role === "user" && Array.isArray(m.documents)
        ? m.documents.filter(name => typeof name === "string") : []
      const context = m.role === "user" && typeof m.omh_context === "string" && m.omh_context
      if (text || images.length || videos.length || documents.length || context) rows.push(replyMetadata({
        ...(context && { context }),
        ...(m.display_kind && { display_kind: m.display_kind }),
        role: m.role, text, history: true, ...(images.length && { images }), ...(videos.length && { videos }), ...(documents.length && { documents }),
      }, m))
      for (const call of Array.isArray(m.tool_calls) ? m.tool_calls : []) {
        const row = {
          role: "tool",
          call: call.id || call.call_id,
          missing: true,
          name: call.function?.name || call.name || "Tool",
          args: textOf(call.function?.arguments ?? call.args),
          text: "",
          finished: true,
        }
        rows.push(row)
        if (row.call) {
          if (!pending.has(row.call)) pending.set(row.call, [])
          pending.get(row.call).push(row)
        }
      }
    }
  }
  return rows
}

// A stopped turn can lack a tool completion. Never show those calls as successful.
function endTools(c) {
  for (let i = c.turnStart || 0; i < c.messages.length; i++) {
    const tool = c.messages[i]
    if (tool.role === "tool" && !tool.finished) {
      tool.finished = true
      tool.missing = true
    }
  }
}

export function observe(c, event, p, showReasoning = false) {
  const rows = c.messages
  const row = rows.at(-1)
  const turn = p.admission_id
  // A duplicate completion can arrive between the next send and its RPC
  // receipt, while neither c.turn nor the new checkpoint has an ID yet.
  if (((event.startsWith("message.") && event !== "message.reaction") || event === "error" || event === "tool.start") &&
      (turn || p.turn_id) && c.settled?.some(item =>
        (turn && turn === item.admission) || (p.turn_id && p.turn_id === item.stream))) return false
  const stale = (turn && c.turn && turn !== c.turn) ||
    (p.turn_id && c.streamId && p.turn_id !== c.streamId)
  switch (event) {
    case "tasks.updated": {
      if (stale) return false
      const doneState = rows => {
        const active = (rows || []).filter(t => t.status !== "cancelled")
        return active.length > 0 && active.every(t => t.status === "completed")
      }
      if (doneState(c.tasks.todos) !== doneState(p.todos)) c.todoOpen = undefined
      observeTodos(c, p)
      c.tasks = p
      // Also covers a list that starts and ends in a background tab.
      if (!tasksFinished(p)) c.dock = null
      break
    }
    case "decision":
      if (!stale) stopReasoning(c)
      clearTodoSpark(c)
      if (!c.decisions.some((d) => d.request_id === p.request_id)) c.decisions.push(p)
      break
    case "decision.resolved":
      c.decisions = c.decisions.filter((d) => d.request_id !== p.request_id)
      break
    case "message.reaction": {
      if (!rowId(p.row_id) || !reactionList(p.reactions)) return false
      const target = rows.findLast(r => r.row_id === p.row_id && (!p.role || r.role === p.role))
      if (!target) return false
      target.reactions = p.reactions
      break
    }
    case "message.start":
      if ((turn && turn === c.turn) || (p.turn_id && p.turn_id === c.streamId)) return false
      clearTodoSpark(c)
      dismissTasks(c)
      c.streamId = p.turn_id
      c.sealed = -1
      endTools(c)
      // An automatic round has no question of its own, so the turn before it is closed here.
      if (row) row.turnEnd = true
      c.turnStart = rows.length
      c.turn = turn
      if (turn && c.checkpoint && !c.checkpoint.admission) c.checkpoint.admission = turn
      c.timingLive = (!c.running || c.timingLive) && !p.replay && !p.replayed
      c.turnStartedAt = c.timingLive ? Date.now() : 0
      c.reasoningSince = c.reasoningMs = c.streamedCharacters = 0
      c.reasoningText = ""
      c.firstDeltaAt = 0
      c.running = true
      c.activity = ""
      break
    case "message.delta":
      if (stale || !p.text || (Number.isInteger(p.segment) && p.segment <= c.sealed)) return false
      // Newer gateways stamp offsets in UTF-16 code units, including on replay.
      if (p.turn_id && row?.streaming && Number.isInteger(p.offset) && p.offset < row.text.length)
        return false
      stopReasoning(c)
      c.streamedCharacters += p.text.length
      if (c.timingLive && c.turnStartedAt > 0 && !c.firstDeltaAt) c.firstDeltaAt = Date.now()
      c.activity = ""
      c.running = true
      if (row?.streaming) row.text += p.text || ""
      else rows.push({ role: "assistant", streaming: true, text: p.text || "" })
      if (p.row_id || p.timestamp || p.reactions) replyMetadata(rows.at(-1), p)
      break
    case "message.interim":
      if (stale || (Number.isInteger(p.segment) && p.segment <= c.sealed)) return false
      stopReasoning(c)
      if (Number.isInteger(p.segment)) c.sealed = p.segment
      c.activity = ""
      if (row?.streaming) {
        row.streaming = false
        row.interim = true
        // The adapter can hold an ambiguous fence until the segment is sealed.
        if (p.text || ((p.images?.length || p.videos?.length) && p.text != null)) row.text = textOf(p.text)
        if (p.images?.length) row.images = imageList(p.images)
        if (p.videos?.length) row.videos = videoList(p.videos)
        replyMetadata(row, p, c.timingLive)
      } else if (!p.already_streamed && (p.text || p.images?.length || p.videos?.length))
        rows.push(replyMetadata({ role: "assistant", interim: true, text: textOf(p.text), images: imageList(p.images), ...(p.videos?.length && { videos: videoList(p.videos) }) }, p, c.timingLive))
      break
    case "message.complete":
    case "error": {
      if (stale) return false
      stopReasoning(c)
      const failed = failedTurn(event, p)
      settleTodos(c, p, failed)
      if (turn || c.turn || p.turn_id || c.streamId)
        c.settled = [{ admission: turn || c.turn, stream: p.turn_id || c.streamId }, ...(c.settled || []).slice(0, 15)]
      settlePrompt(c, event, p)
      if (event === "message.complete") trackCompression(c, p.usage)
      endTools(c)
      const open = c.running
      c.activity = ""
      c.running = false
      c.turn = null
      if (row?.streaming) {
        row.streaming = false
        if ((!failed || p.partial) && (p.text || ((p.images?.length || p.videos?.length) && p.text != null)) && !p.response_reused)
          row.text = textOf(p.text)
      } else if (p.text && !p.response_reused && (!failed || p.partial) &&
                 !(row?.role === "assistant" && row.text === p.text && rows.length > (c.turnStart ?? 0)))
        rows.push({ role: "assistant", text: textOf(p.text) })
      if (event === "message.complete" && (p.images?.length || p.videos?.length) && !p.response_reused) {
        let answer = rows.at(-1)
        if (answer?.role !== "assistant" || rows.length <= (c.turnStart ?? 0)) {
          answer = { role: "assistant", text: "" }
          rows.push(answer)
        }
        if (p.images?.length) answer.images = imageList(p.images)
        if (p.videos?.length) answer.videos = videoList(p.videos)
      }
      if (!failed) {
        const answer = rows.at(-1)
        // Only the final assistant address identifies a reply. The receipt's
        // other row IDs can belong to prompts, tool calls or compacted turns.
        if (answer?.role === "assistant" && !answer.history && rows.length > (c.turnStart ?? 0) &&
            (!p.response_reused || !p.text || textOf(p.text) === answer.text)) {
          replyMetadata(answer, p, c.timingLive, p.unsaved ? null : p.persisted_turn?.final_assistant_row_id ?? p.row_id)
          if (c.timingLive && c.turnStartedAt > 0 && !p.replay && !p.replayed)
            finishTiming(c, answer, p.usage)
        }
      }
      c.reasoningText = ""
      c.turnStartedAt = 0
      c.firstDeltaAt = 0
      // The work line reads this later, when the recovery card is long gone.
      if (failed && open && rows.length > (c.turnStart ?? 0)) rows.at(-1).turnFailed = true
      if (failed && recoveryReason(p) !== "interrupted") {
        const message = textOf(p.error?.message || p.error?.code || p.error || p.message || (!p.partial && p.text) || "The turn failed.")
        if (row?.role !== "notice" || row.text !== message) rows.push({ role: "notice", text: message })
      }
      break
    }
    case "tool.start":
    case "tool.complete": {
      if (stale) return false
      stopReasoning(c)
      // Hermes identifies concurrent calls by tool_id, even through tool_call.
      // Older peers can lack an ID. Only pair those by name within this turn.
      const key = p.tool_id || p.tool_call_id || p.call_id || p.id
      const name = p.name || p.tool_name || "Tool"
      const complete = event === "tool.complete"
      const matched = rows.findLast((r, i) => i >= (c.turnStart || 0) && r.role === "tool" &&
        (key && r.call ? r.call === key : complete && !r.finished && r.name === name))
      if (matched?.finished && !matched.missing) return false
      if (row?.streaming) {
        row.streaming = false
        replyMetadata(row, {}, c.timingLive)
      }
      const tool = matched || { role: "tool", name, call: key, args: "", text: "" }
      if (!matched && !complete && c.timingLive && !c.gap && !p.replay && !p.replayed && (p.args || p.args_text))
        tool.startedAt = Date.now()
      if (!matched) rows.push(tool)
      if (!tool.args || (p.args && Object.keys(p.args).length))
        tool.args = textOf(p.args ?? p.args_text ?? p.context ?? p.preview ?? "")
      tool.finished = complete
      if (complete) {
        tool.missing = false
        if (p.images?.length) tool.images = imageList(p.images)
        const output = p.result !== undefined && p.result !== null && p.result !== ""
          ? p.result
          : (p.error ?? p.result_text ?? p.summary ?? p.result ?? "")
        tool.text = textOf(output)
        tool.status = p.error ? "error" : p.status
        tool.duration = p.duration_s
      }
      c.activity = ""
      break
    }
    case "subagent.start":
    case "subagent.progress":
    case "subagent.complete":
      return observeAgent(c, event, p)
    case "session.replay_gap":
      endTools(c)
      c.activeAgents.clear()
      c.agentMarks = []
      c.reasoningText = ""
      c.timingLive = false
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
    case "thinking.delta":
    case "reasoning.delta": {
      if (stale || !c.running) return false
      // Hermes gates reasoning.delta on display.show_reasoning. thinking.delta
      // is a spinner, and reasoning.available repeats the assistant answer.
      const grew = event === "reasoning.delta" && reasoningDelta(c, p, showReasoning)
      if (event === "tool.generating") stopReasoning(c)
      const next = event === "tool.generating" ? "Preparing a tool" :
        event.endsWith(".delta") ? "Thinking" : fileActivityStatus(String(p.text || "").split("\n")[0])
      if (c.activity === next) return grew
      c.activity = next
      break
    }
    case "session.usage": {
      if (stale || (p.usage?.model && p.usage.model !== c.info.model)) return false
      const changed = trackCompression(c, p.usage)
      if (!p.usage?.context_max) return changed
      c.info = { ...c.info, usage: p.usage }
      break
    }
    case "session.info":
    case "model.changed":
      if (event === "session.info" && !stale) trackCompression(c, (p.info || p).usage)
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
