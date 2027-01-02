import { sidebarGrip } from "./sidebarResize.js"
import { archiveAction, archiveBlocked, conversationShelf, menuIcon } from "./conversationMenu.js"
import { hasDraft } from "./tabs.js"
import { updateNotice } from "./updates.js"
import { isProjectPath } from "./project.js"
import { liveWorking, sessionGroup } from "./inbox.js"
import { keys } from "./shortcuts.js"
import { attentionItems } from "./attention.js"
import { recoveryLabel } from "./turnRecovery.js"
import { icon, btn, ic, mini, esc, spin } from "./art.js"
import { stripModelTokens } from "./render.js"

export const title = (s) =>
  stripModelTokens(s.title || s.preview || s.messages?.find((m) => m.role === "user")?.text || "New conversation").trim() || "New conversation"
function ago(raw) {
  if (!raw) return ""
  const date = Number(raw) ? Number(raw) * (Number(raw) < 1e12 ? 1000 : 1) : Date.parse(raw)
  if (!Number.isFinite(date)) return ""
  const m = Math.max(0, Math.round((Date.now() - date) / 60000))
  return m < 1 ? "now" : m < 60 ? m + "m" : m < 1440 ? Math.floor(m / 60) + "h" : Math.floor(m / 1440) + "d"
}
function timestampMs(raw) {
  if (!raw) return 0
  const ms = Number(raw) ? Number(raw) * (Number(raw) < 1e12 ? 1000 : 1) : Date.parse(raw)
  return Number.isFinite(ms) && ms > 0 ? Math.round(ms) : 0
}

export function grouping(profile, mode, storage = globalThis.localStorage) {
  const key = "omh.desktop.groupBy." + profile
  try {
    if (mode === "status" || mode === "projects") storage.setItem(key, mode)
    else mode = storage.getItem(key)
  } catch {
    /* The switch still works without persistent storage. */
  }
  return mode === "projects" ? "projects" : "status"
}

// Never merge unrelated repositories with the same basename. Never put an
// unidentified legacy session in the explicit No project group.
export function sessionProject(session, live) {
  const row = live?.info?.project || live?.info?.cwd ? live.info : session
  if (row.project === "none") return "none"
  if (!isProjectPath(row.cwd)) return "unknown"
  if (row.cwd.startsWith("/")) return row.cwd.replace(/\/+$/, "") || "/"
  const key = row.cwd.replaceAll("/", "\\").replace(/\\+$/, "")
  return key.endsWith(":") ? key + "\\" : key
}

const statuses = ["Needs you", "Working", "Unread", "Idle"]

export function projectLabels(folders) {
  // Shortest unique path suffix keeps similarly named checkouts distinguishable.
  const separator = path => path.startsWith("/") ? "/" : "\\"
  const paths = folders.map((path) => path.split(path.startsWith("/") ? "/" : /[\\/]/).filter(Boolean))
  const root = new Map()
  const counts = paths.map((parts) => {
    let node = root
    return parts
      .slice()
      .reverse()
      .map((part) => {
        if (!node.has(part)) node.set(part, { count: 0, children: new Map() })
        const entry = node.get(part)
        entry.count++
        node = entry.children
        return entry
      })
  })
  return folders.map((key, i) => {
    const length = counts[i].findIndex((entry) => entry.count === 1) + 1
    const label = length ? paths[i].slice(-length).join(separator(key)) : key
    return /^(no project|unknown folder|new project)$/i.test(label) ? key : label
  })
}

export function sessionGroups(s) {
  const projects = s.groupBy === "projects"
  const groups = new Map()
  const special = new Map()
  const shelf = conversationShelf(s)
  const liveById = new Map()
  for (const c of s.open) {
    liveById.set(c.id, c)
    liveById.set(c.stored, c)
  }
  s.sessions.forEach((session, i) => {
    const live = liveById.get(session.id)
    const status = sessionGroup(session, live, s.inbox)
    const prefs = shelf.get(session.id)
    const active = status === "Needs you" || status === "Working"
    // Never hide a pending decision or live job inside a folded archive.
    const custom = prefs.archived ? (active ? "" : "@archive") :
      prefs.pinned ? "@pinned" : prefs.section ? "@section:" + prefs.section : ""
    if (custom) {
      const label = custom === "@archive" ? "Archived" : custom === "@pinned" ? "Pinned" : prefs.section
      if (!special.has(custom)) special.set(custom, { key:custom, label, custom:true, rows:[] })
      special.get(custom).rows.push({ session, i, live, status })
      return
    }
    const key = projects ? sessionProject(session, live) : status
    if (!groups.has(key)) groups.set(key, { key, rows: [] })
    groups.get(key).rows.push({ session, i, live, status })
  })
  const arrange = regular => [
    special.get("@pinned"),
    ...[...special.values()].filter(g => g.key.startsWith("@section:")).sort((a,b) => a.label.localeCompare(b.label)),
    ...regular,
    special.get("@archive"),
  ].filter(Boolean)
  if (!projects) return arrange(statuses.filter((k) => groups.has(k)).map((k) => ({ ...groups.get(k), label: k })))
  const folders = [...groups.keys()].filter(isProjectPath)
  const labels = projectLabels(folders)
  folders.forEach((key, i) => { groups.get(key).label = labels[i] })
  if (groups.has("none")) groups.get("none").label = "No project"
  if (groups.has("unknown")) groups.get("unknown").label = "Unknown folder"
  return arrange([...folders, "none", "unknown"].filter((k) => groups.has(k)).map((k) => groups.get(k)))
}

function requestLabel(live) {
  const card = live?.decisions?.[0]
  return !card ? recoveryLabel(live) || "Waiting" : card.kind === "clarify" || card.questions?.length ? "Reply" : "Review"
}

function thread(s, { session, i, live, status }) {
  const request = status === "Needs you" ? requestLabel(live) : ""
  let state
  if (request) {
    const symbol = request === "Reply" ? "chat" : request === "Review" ? "shield" : "clock"
    state = '<span class="threadWait">' + icon(symbol) + request + '</span>'
  } else if (status === "Working") state = spin
  else if (status === "Unread") state = '<i class="status cyan"></i>'
  else {
    const ms = session.resumable === false ? 0 : timestampMs(session.updated)
    state = ms
      ? '<small data-sidebar-time="' + ms + '">' + esc(ago(session.updated)) + "</small>"
      : "<small>" + (session.resumable === false ? icon("view") : esc(ago(session.updated))) + "</small>"
  }
  const name = conversationShelf(s).get(session.id).alias || live?.title || title(session)
  const open = btn(
    "session:" + i,
    '<span class="clip">' + esc(name) + "</span>" + state,
    "wide thread " + (!s.page && s.c === live ? "sel" : ""),
    name + " · " + status + (request ? " · " + request : ""),
  )
  const operation = archiveAction(s, session, live, status)
  const label = operation === "archive" ? "Archive" : "Restore to sidebar"
  const quick = operation ? `<button type="button" class="threadArchive" data-action="threadArchive"
    data-index="${i}" data-conversation="${esc(session.id)}" data-operation="${operation}"
    aria-label="${label} · ${esc(name)}" title="${label}">${menuIcon(operation === "archive" ? "archive" : "refresh")}</button>` : ""
  return `<div class="conversationRow" data-index="${i}">${open}${quick}
    <button type="button" class="threadMenu" data-action="threadMenu:${i}" aria-haspopup="menu"
      aria-expanded="false" aria-label="Actions for ${esc(name)}" title="Conversation actions">${icon("dots")}</button></div>`
}

function groupView(s, { key, label, rows, custom }) {
  const projects = !custom && s.groupBy === "projects"
  const folded = key === "@archive" ? !s.folded?.has(key) : s.folded?.has(key)
  const folder = isProjectPath(key)
  const tooltip = folder ? key : label
  const symbol = folder ? "folder" : key === "none" ? "chat" : "stack"
  const waiting = rows.filter(row => row.status === "Needs you").length
  const summary = '<span class="groupCount">' + rows.length + "</span>" +
    ((projects || custom) && folded && waiting ? '<span class="threadWait">' + waiting + ' waiting</span>' : "")
  const header =
    '<button type="button" class="groupHead" aria-expanded="' +
    !folded +
    '" data-action="fold:' +
    esc(encodeURIComponent(key)) +
    '" title="' +
    esc(tooltip) +
    '">' +
    mini(folded ? "right" : "down") +
    (custom ? menuIcon(key === "@archive" ? "archive" : key === "@pinned" ? "pin" : "stack") : "") +
    (projects || custom ? (projects ? icon(symbol) : "") + '<span class="clip">' + esc(label) + "</span>" : esc(label)) +
    summary +
    "</button>"
  const add =
    projects && !s.offline && key !== "unknown"
      ? ic(
          "newHere:" + rows[0].i,
          "plus",
          folder ? "New chat in " + key : "New chat without a project",
          "newHere",
        )
      : ""
  return (
    '<section class="threadGroup' +
    (projects ? " byFolder" : "") +
    (waiting ? " hasRequests" : "") +
    '"><div class="row groupRow">' +
    header +
    add +
    "</div>" +
    (folded ? "" : rows.map((row) => thread(s, row)).join("")) +
    "</section>"
  )
}

function groupingControl(s) {
  const open = s.menu === "grouping"
  const current = s.groupBy === "projects" ? "Project" : "Status"
  const choice = (mode, symbol, label) =>
    '<button type="button" data-action="groupBy:' +
    mode +
    '" aria-pressed="' +
    (current === label) +
    '" class="wide">' +
    icon(symbol) +
    label +
    (current === label ? icon("tick", "end pink") : "") +
    "</button>"
  return (
    '<div class="groupTools"><button type="button" data-action="grouping" aria-expanded="' +
    open +
    '" aria-label="Conversations, grouped by ' +
    current.toLowerCase() +
    '" title="Group conversations by status or project">Conversations' +
    icon("switch", "end") +
    "</button>" +
    (open
      ? '<div class="pop groupOptions" role="group" aria-label="Group conversations by">' +
        '<div class="caption">Group by</div>' +
        choice("status", "clock", "Status") +
        choice("projects", "folder", "Project") +
        "<hr>" +
        btn("refresh", icon("refresh") + "Refresh conversations", "wide") +
        "</div>"
      : "") +
    "</div>"
  )
}

// Unsent chats have no session ID yet. Keep their original handles so
// returning from another conversation never re-uploads or loses a draft.
export function draftRows(s) {
  if (s.offline) return ""
  const rows = (s.tabs || []).map((c, index) => {
    if (c.id || c === s.c || !hasDraft(c)) return ""
    const name = c.draft.trim().slice(0, 80) || (c.files.length === 1 ? "1 attachment" : c.files.length + " attachments")
    return btn("tab:" + index, icon("pencil") + '<span class="clip">' + esc(name) + "</span>",
      "wide thread", "Resume draft · " + name)
  }).join("")
  return rows ? '<section class="threadGroup" aria-label="Drafts"><div class="caption">Drafts</div>' + rows + "</section>" : ""
}

function initials(name) {
  const words = name.normalize("NFC").match(/[\p{L}\p{N}]+/gu)
  if (!words) return "H"
  const first = Array.from(words[0])[0]
  if (/[\p{Script=Hangul}\p{Script=Han}]/u.test(first)) return Array.from(words.join("")).slice(0, 2).join("")
  const last = words.length > 1 ? Array.from(words.at(-1))[0] : ""
  return Array.from((first + last).toUpperCase()).slice(0, 2).join("")
}

function profileFooter(s) {
  // The explicit display name is local UI text. Never infer one from a home path or account.
  const profile = s.profile && s.profile !== "default" ? s.profile : "Hermes"
  const name = (typeof s.displayName === "string" && s.displayName.trim()) || profile
  const connected = s.connected && !s.offline && !s.restoring
  const connection = s.restoring ? "Reconnecting" : connected ? "Connected" : "Offline"
  const status = s.restoring ? "reconnecting" : connected ? "online" : "offline"
  const label = ["Choose Hermes profile", name, name !== profile && profile, connection].filter(Boolean).join(" · ")
  const avatar = '<span class="avatar" aria-hidden="true">' + esc(initials(name)) +
    '<i class="status ' + status + '"></i></span>'
  const version = s.env?.version ? "OMH " + esc(s.env.version) : ""
  const inSettings = ["general", "memory", "appearance", "agentWork", "routing", "versions", "providerUsage"].includes(s.page)
  return '<div class="profile row">' +
    btn("profiles", avatar + '<span class="clip">' + esc(name) + "</span>" + mini(), "profileSwitch", label) +
    (version ? '<small class="runtimeVersion clip" title="' + version + '">' + version + '</small>' : "") +
    updateNotice(s) + ic("settings", "gear", "Settings and memory", inSettings ? "sel" : "") + "</div>"
}

function draw(s) {
  const pending = s.offline ? 0 : attentionItems(s).length
  return (
    '<nav id="conversationSidebar"' + (s.mobileNav ? ' class="show"' : "") + '><div class="row navtop" data-tauri-drag-region><span class="space" data-tauri-drag-region></span>' +
    ic("collapse", "side", "Hide sidebar") +
    ic("search", "search", "Search conversations and actions") +
    "</div>" +
    (s.offline
      ? [["reconnect", "refresh", "Reconnect to Hermes"]]
      : [
          ["new", "plus", "New conversation"],
          ["attention", "inbox", "Inbox"],
          ["places", "stack", "Places"],
          ["automations", "clock", "Automations"],
          ["shop", "grid", "Apps & plugins"],
          ["routing", "route", "Model routing"],
        ]
    )
      .map(([key, i, n]) =>
        btn(
          key,
          icon(i) + n + (key === "attention" && pending ? '<span class="requestCount end">' + pending + '</span>' :
            key === "new" ? '<kbd class="end">' + keys.new + "</kbd>" : ""),
          "wide navmain " + (s.page === key || (!s.page && key === "new" && !s.c.id) ? "sel" : ""),
        ),
      )
      .join("") +
    groupingControl(s) +
    '<div class="scroll">' +
    draftRows(s) +
    sessionGroups(s)
      .map((group) => groupView(s, group))
      .join("") +
    (s.nextPage
      ? btn("older", "More conversations", "wide dim")
      : !s.sessions.length && !s.tabs?.some(c => !c.id && c !== s.c && hasDraft(c))
        ? '<p class="muted">' +
          (s.listing ? "Loading conversations…" : "No recent sessions in this profile.") +
          "</p>"
        : "") +
    "</div>" + profileFooter(s) + sidebarGrip + "</nav>"
  )
}

// Session list snapshots and folded sets are replaced on change. Compare only
// the mutable fields in open chats that can affect a sidebar row.
const cache = new WeakMap()
export function sidebar(s) {
  const last = cache.get(s)
  const keys = [
    s.sessions,
    conversationShelf(s),
    conversationShelf(s).revision,
    s.tabs?.length,
    s.inbox,
    s.inbox?.revision,
    s.groupBy,
    s.menu === "grouping",
    s.folded,
    s.c,
    s.c.id,
    s.profile,
    s.displayName,
    s.connected,
    s.restoring,
    s.env?.version,
    s.env?.hermes_version,
    s.desktopVersion,
    s.updateAvailable,
    s.updateCheckError,
    s.updating,
    s.restartReady,
    s.env?.gateway_restart_pending,
    s.restartRetry,
    s.restarting,
    s.offline,
    s.page,
    !!s.mobileNav,
    !!s.nextPage,
    !s.sessions.length && !!s.listing,
    Math.floor(Date.now() / 60000),
  ]
  const equal =
    last &&
    keys.every((key, i) => key === last.keys[i]) &&
    last.live.length === s.open.length &&
    s.open.every((c, i) => {
      const l = last.live[i]
      return (
        l.c === c &&
        l.stored === c.stored &&
        l.title === c.title &&
        l.running === liveWorking(c) &&
        l.archiveBlocked === archiveBlocked(c) &&
        l.waiting === c.decisions?.length &&
        l.request === requestLabel(c) &&
        l.cwd === c.info?.cwd &&
        l.project === c.info?.project
      )
    })
  if (equal) return last.html
  const live = s.open.map((c) => ({
    c,
    stored: c.stored,
    title: c.title,
    running: liveWorking(c),
    archiveBlocked: archiveBlocked(c),
    waiting: c.decisions?.length,
    request: requestLabel(c),
    cwd: c.info?.cwd,
    project: c.info?.project,
  }))
  const html = draw(s)
  cache.set(s, { keys, live, html })
  return html
}
