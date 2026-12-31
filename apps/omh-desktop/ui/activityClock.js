import { isTerminal } from "./activityKinds.js"

function durationMs(value) {
  if (typeof value !== "string" && typeof value !== "number") return 0
  const match = /^(\d+(?:\.\d+)?)([smh]?)$/.exec(String(value))
  if (!match) return 0
  const ms = Math.round(Number(match[1]) * ({ h: 3600000, m: 60000, s: 1000 }[match[2]] || 1000))
  return Number.isSafeInteger(ms) && ms > 0 ? ms : 0
}

function timer(name, args) {
  if (isTerminal(name)) {
    const cmd = args.command ?? args.cmd
    if (typeof cmd !== "string" || cmd.length > 100) return 0
    const sleep = /^[ \t]*(?:\/(?:usr\/)?bin\/)?sleep[ \t]+(\S+)[ \t]*$/.exec(cmd)
    return sleep ? durationMs(sleep[1]) : 0
  }
  if (!["sleep", "timer", "wait"].includes(name) || (args.action && !["sleep", "wait"].includes(args.action))) return 0
  const values = [args.seconds, args.duration_s, args.duration_seconds, args.duration].filter(v => v != null)
  return values.length === 1 ? durationMs(values[0]) : 0
}

function span(seconds) {
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds / 60) % 60, s = seconds % 60
  return [h && h + "h", m && m + "m", s && s + "s"].filter(Boolean).join(" ") || "0s"
}

// Todo timestamps are optional Unix seconds. Never start a clock at render
// time, since a restored task may have been running for quite a while.
export function todoTime(started, finished, live = false, now = Date.now()) {
  if (!Number.isFinite(started) || started <= 0 || started * 1000 > now) return ""
  const start = Math.round(started * 1000)
  if (live) return '<time data-todo-start="' + start + '">' + span(Math.floor((now - start) / 1000)) + "</time>"
  if (!Number.isFinite(finished) || finished < started || finished * 1000 > now) return ""
  const seconds = Math.floor(finished - started)
  return '<time datetime="PT' + seconds + 'S">' + (seconds ? span(seconds) : "&lt;1s") + "</time>"
}

function waitLabel(start, ms, now) {
  const elapsed = Math.max(0, now - start)
  if (!ms) return "Waiting for process · " + span(Math.floor(elapsed / 1000)) + " elapsed"
  const remaining = Math.ceil((ms - elapsed) / 1000)
  return "Waiting for " + span(Math.ceil(ms / 1000)) + " timer · " +
    (remaining > 0 ? span(remaining) + " left" : "Awaiting result")
}

// Live rows only. A process wait timeout limits the call, not the job's duration.
// No clock ever marks a row complete; only the gateway can do that.
export function waitClock(row, name, args) {
  const start = row.startedAt
  if (row.finished !== false || row.history || row.projected || row.missing ||
      !Number.isSafeInteger(start) || start <= 0) return ""
  if (name === "tool_call") {
    const child = Array.isArray(args?.calls) ? args.calls.length === 1 && args.calls[0] : args
    name = child?.name
    args = child?.arguments ?? child?.args
  }
  if (typeof args === "string") {
    try { args = JSON.parse(args) } catch { return "" }
  }
  if (!args || args.background || args.run_in_background) return ""
  const process = (name === "process" || name === "process_manage") && args.action === "wait"
  const ms = timer(name, args)
  if (!process && !ms) return ""
  return '<span class="waitClock" data-wait-start="' + start + '" data-wait-ms="' + ms + '">' +
    waitLabel(start, ms, Date.now()) + "</span>"
}

function age(at, now) {
  const seconds = Math.floor((now - at) / 1000)
  return seconds < 60 ? "Just now" : seconds < 3600 ? Math.floor(seconds / 60) + "m ago" :
    seconds < 86400 ? Math.floor(seconds / 3600) + "h ago" : Math.floor(seconds / 86400) + "d ago"
}

export function replyTime(row) {
  if (row.streaming || !Number.isFinite(row.timestamp) || row.timestamp <= 0) return ""
  const at = Math.round(row.timestamp < 1e11 ? row.timestamp * 1000 : row.timestamp)
  if (at <= 0 || at > 8.64e15) return ""
  const iso = new Date(at).toISOString()
  return '<time class="replyTime" datetime="' + iso + '" title="' + iso + '" data-reply-time="' + at + '">' +
    age(at, Date.now()) + "</time>"
}

function sidebarAge(at, now) {
  const m = Math.max(0, Math.round((now - at) / 60000))
  return m < 1 ? "now" : m < 60 ? m + "m" : m < 1440 ? Math.floor(m / 60) + "h" : Math.floor(m / 1440) + "d"
}

export function refreshClocks(root) {
  const now = Date.now()
  for (const node of root.querySelectorAll("[data-wait-start], [data-reply-time], [data-todo-start], [data-sidebar-time]")) {
    const { waitStart, waitMs, replyTime, todoStart, sidebarTime } = node.dataset
    const label = todoStart ? span(Math.max(0, Math.floor((now - Number(todoStart)) / 1000))) :
      replyTime ? age(Number(replyTime), now) :
      sidebarTime ? sidebarAge(Number(sidebarTime), now) :
      waitLabel(Number(waitStart), Number(waitMs), now)
    if (node.textContent !== label) node.textContent = label
  }
}
