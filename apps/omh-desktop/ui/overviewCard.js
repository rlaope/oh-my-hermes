// The overview is a small card beside the conversation. It opens by itself when
// the conversation has something to show and the window has room for it.
import { esc, icon, btn, ic, mini } from "./art.js"
import { diffLineStats } from "./fileReview.js"
import { collectPullRequests, prIconName } from "./pullRequests.js"
import { collectArtifacts, workbenchPanel } from "./workbenchPanel.js"
import { subagentActive } from "./subagents.js"

// Space beside the sidebar that still leaves a readable chat next to the card.
export const ROOM = 890

const cache = new WeakMap()
// Collecting reads every message. While a reply streams, once a second is enough.
function facts(c, now = Date.now()) {
  const old = cache.get(c)
  if (old && old.rows === c.messages && old.length === c.messages.length && old.running === c.running &&
      now - old.at < (c.running ? 1000 : 3000)) return old
  const files = new Map()
  // Newest first. Repeated edits of one file are one line here.
  for (const item of collectArtifacts(c)) if (!files.has(item.title)) files.set(item.title, item)
  const next = { at: now, rows: c.messages, length: c.messages.length, running: c.running,
    diff: diffLineStats(c), prs: collectPullRequests(c), artifacts: [...files.values()] }
  cache.set(c, next)
  return next
}
const jobsOf = c => [...(c.tasks.background || []), ...(c.jobs || [])]

function hasWork(c) {
  if (c.activeAgents?.size || c.agents?.length || jobsOf(c).length) return true
  if (!c.messages.length) return false
  const { diff, prs, artifacts } = facts(c)
  return !!(diff.added || diff.removed || prs.length || artifacts.length)
}

// Returns true when the card has just opened, so its live lists can be read.
export function syncOverview(s, width) {
  const c = s.c
  if (s.drawer && (!s.drawerAuto || s.workbenchTab !== "overview")) {
    s.drawerAuto = false
    return false
  }
  const want = s.autoOverview !== false && s.connected && !s.restoring && !s.offline && !s.page &&
    !c.overviewClosed && width >= ROOM && hasWork(c)
  const opened = want && !s.drawer
  s.drawer = s.drawerAuto = want
  if (!want && s.menu === "overview") s.menu = ""
  if (opened) s.workbenchTab = "overview"
  return opened
}

// Closing by hand holds for this conversation. Another one decides for itself.
export function toggleOverview(s) {
  s.drawer = !s.drawer
  s.drawerAuto = false
  s.c.overviewClosed = !s.drawer
}

const section = (head, rows = "") => '<div class="ovSection">' + head + rows + "</div>"
const label = (text, count) => '<span class="ovSecLabel">' + text + '</span><small class="tag">' + count + "</small>"
const head = (text, count) => '<div class="ovSecHead row">' + label(text, count) + "</div>"

function prRow(pr) {
  const key = esc(pr.key), open = "prOpen:" + encodeURIComponent(pr.url)
  return '<div class="ovPrRow row" data-pr-key="' + key + '">' +
    '<button type="button" class="ovPrMain row space clip" data-action="' + open + '" data-pr-key="' + key +
    '" title="' + esc(pr.key + (pr.title ? " · " + pr.title : "")) + '">' +
    icon(prIconName(pr.state), "prGlyph " + pr.state) +
    '<span class="ovPrNum">#' + pr.number + "</span>" +
    '<span class="clip ovPrTitle">' + esc(pr.title || pr.repo) + "</span></button></div>"
}

// A separate window has no main view, so it leaves out what opens a page there.
function content(s, popout) {
  const c = s.c
  const { diff, prs, artifacts } = facts(c)
  const agents = c.agents || [], jobs = jobsOf(c)
  const delta = diff.added || diff.removed
    ? '<span class="diffCounts ovDelta"><span class="diffPlus">+' + diff.added +
      '</span> <span class="diffMinus">-' + diff.removed + "</span></span>" : ""
  const row = (key, glyph, text, extra = "") => btn(key, icon(glyph) + "<span>" + text + "</span>" + extra, "wide ovRow")
  const live = agents.map((agent, i) => [agent, i]).filter(([agent]) => subagentActive(agent)).slice(0, 4)
  const listHead = (key, text, count) => btn(key, label(text, count) + mini("right"), "wide ovSecBtn")
  return '<div class="ovPrimary">' +
    row("review", "review", "Review", delta) + row("files", "file", "Files") + row("terminal", "term", "Terminal") +
    row("browser", "globe", "Browser") + (popout ? "" : row("shop", "grid", "Apps &amp; plugins", '<i class="space"></i>' + mini("right"))) + "</div>" +
    (prs.length ? section(head("Pull Requests", prs.length), prs.slice(0, 4).map(prRow).join("") +
      (prs.length > 4 ? btn("prListAll", "See all", "ovSeeAll") : "")) : "") +
    (agents.length ? section(listHead("agents", "Subagents", agents.length), live.map(([agent, i]) =>
      btn("agents:" + i, icon("agents") + '<span class="clip">' +
        esc(agent.name || agent.title || agent.goal || agent.task || agent.id || "Subagent") + "</span>", "wide ovItem")).join("")) : "") +
    (jobs.length ? section(listHead("jobs", "Background tasks", jobs.length)) : "") +
    (artifacts.length ? section(head("Artifacts", artifacts.length), artifacts.slice(0, 4).map(a =>
      btn("wbJumpArt:" + esc(a.id), icon(a.kind === "diff" ? "review" : "file") + '<span class="clip">' +
        esc(a.title) + "</span>", "wide ovItem", a.title)).join("") +
      (artifacts.length > 4 ? btn("wbTab:artifacts", "See all", "ovSeeAll") : "")) : "")
}

const item = (key, glyph, text) => btn(key, icon(glyph) + "<span>" + text + "</span>", "wide")
const tools = (c, popout) => item("commandHistory", "clock", "Command history") +
  (popout ? "" : item("agentWork", "agents", "Agent work")) +
  (c.id && !c.readOnly ? item("activityRefresh", "refresh", "Refresh activity") : "")

function moreMenu(s) {
  const c = s.c
  return '<div class="pop ovMenu" role="group" aria-label="Overview options">' +
    item("wbTab:files", "folder", "Browse workspace") + item("wbTab:artifacts", "file", "All artifacts") +
    item("wbTab:preview", "globe", "Local preview") + item("wbTab:rules", "stack", "Rules") + "<hr>" +
    tools(c) +
    item("wbPopout", "external", "Open in a window") + "<hr>" +
    btn("autoOverview", icon("panel") + '<span class="space">Show automatically</span>' +
      (s.autoOverview !== false ? icon("tick") : ""), "wide", "", false, s.autoOverview !== false) + "</div>"
}

export function overview(s) {
  // Files, artifacts, preview and rules need a wide, resizable panel. So does
  // a separate window, where the card has no conversation to sit beside.
  const popout = !!globalThis.document?.body?.classList?.contains("popoutMode")
  if (popout || (s.workbenchTab || "overview") !== "overview")
    return workbenchPanel(s, content(s, popout) + section(tools(s.c, popout)))
  const menu = s.menu === "overview"
  return '<aside class="overviewCard" aria-label="Overview"><div class="ovCard">' +
    '<div class="ovTitle row"><span class="space">Overview</span>' +
    '<button type="button" class="icon" data-action="overviewMenu" aria-label="Overview options" aria-haspopup="true" aria-expanded="' +
    menu + '" title="Overview options">' + icon("more") + "</button>" +
    ic("overview", "x", "Close overview") + "</div>" + (menu ? moreMenu(s) : "") +
    '<div class="ovBody scroll">' + content(s) + "</div></div></aside>"
}
