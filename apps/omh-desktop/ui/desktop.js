import { grouping, sessionProject, sidebar } from "./sidebar.js"
import { createInbox } from "./inbox.js"
import { attentionPanel, attentionItems } from "./attention.js"
import { dagAction } from "./dag.js"
import { projectArgs, chooseProject, recentProjects, stageRoute } from "./project.js"
import { attachSnow, snowSpark, sendWave } from "./snow.js"
import { followPointer } from "./gaze.js"
import { interviewAnswers, interviewInput } from "./interview.js"
import { $, btn, ic, esc, icon, spin } from "./art.js"
import { animateBrand } from "./flight.js"
import { setupStep } from "./welcome.js"
import { body, menu, projectMenu, commands, workflows, item, caption, ref, title, base } from "./views.js"
import { details, markdown, nodeDetails, persistentDetails, dagInspector } from "./render.js"
import { conversation, observe, textOf } from "./state.js"
import { rpc, listen, pick } from "./rpc.js"
import { autoAccept, levels, pickedModel } from "./controls.js"
import { dictating, syncDictation, dictationAction } from "./dictation.js"
import { filterMemory, memoryAction } from "./memory.js"
import { filePrompt, imagePath, pastedImages, releaseFiles } from "./uploads.js"
import { gallery, imageList } from "./media.js"
import { mountMedia, rememberMedia, photoAction } from "./mediaPreview.js"
import { closeViewer, viewing } from "./imageViewer.js"
import { routingAction } from "./routing.js"
import { adjacent, allChats, hasDraft, newChat, removeTab, showChat } from "./tabs.js"
import { shortcutAllowed, shortcutFor, shortcutSheet } from "./shortcuts.js"

const app = $("#app")
const s = {
  env: null,
  profile: "",
  recents: [],
  inbox: null,
  tabs: [],
  closedTabs: [],
  connected: false,
  busy: "Finding Hermes",
  setupAvailable: /^Mac/.test(globalThis.navigator?.platform || ""),
  missingRuntime: false,
  setupOpened: "",
  error: "",
  open: [],
  sessions: [],
  c: conversation(),
  page: "",
  items: null,
  defaults: {},
  catalog: workflows,
  collapsed: false,
  groupBy: "status",
  folded: new Set(),
  snow: localStorage.getItem("omh.desktop.snow") !== "off",
  drawer: false,
  modal: null,
  menu: "",
  models: null,
  modelPick: null,
  routing: null,
  memory: null,
  epoch: 0,
}
const call = (c, method, params = {}) => rpc(method, { ...params, session_id: c.id })
const action = (handler) => Promise.resolve().then(handler).catch(report)
const valid = (c) => s.connected && c === s.c
let paintedNav = ""
let painted,
  timer,
  refreshTimer,
  loading = false,
  composing = false

function report(e) {
  const message = e?.message || String(e)
  if (!s.connected) {
    s.error = message
    s.busy = ""
    render()
    return
  }
  notify(message, 8500)
}
function notify(text, delay = 4200) {
  clearTimeout(timer)
  $("#toast")?.remove()
  const el = document.createElement("div")
  el.id = "toast"
  el.className = "notice"
  el.setAttribute("role", "status")
  el.textContent = text
  document.body.append(el)
  timer = setTimeout(() => el.remove(), delay)
}

function modal(title, content, options = {}) {
  s.modal = { title, content, ...options }
  s.menu = ""
  render()
  const field = $(".dialog input") || $(".dialog button")
  field?.focus()
  return s.modal
}
function close() {
  const focus = { grouping: "grouping", models: "models", projects: "project" }[s.menu]
  s.menu = ""
  s.modal = null
  render()
  if (focus) $('[data-action="' + focus + '"]')?.focus({ preventScroll: true })
  else $("#draft")?.focus()
}
function confirmAction(title, text, accept, fn) {
  modal(
    title,
    "<pre>" +
      esc(text) +
      '</pre><div class="row">' +
      btn("close", "Cancel", "soft end") +
      btn("confirm", esc(accept), "primary") +
      "</div>",
    { confirm: fn },
  )
}
function dialog() {
  const m = s.modal
  if (!m) return ""
  return (
    '<div class="shade"><section role="dialog" aria-modal="true" aria-label="' +
    esc(m.title) +
    '" class="dialog scroll ' +
    (m.inspectDag ? "dagInspector" : m.wide ? "palette" : "") +
    '"><div class="row dialogTitle"><h2 class="clip">' +
    esc(m.title) +
    "</h2>" +
    ic("close", "x", "Close", "end") +
    "</div>" +
    (m.inspectDag ? dagInspector(s.c.tasks.dag, m.nodeId) : m.attention ? attentionPanel(s) :
      m.timeline ? persistentDetails(s.c.tasks.persistent) : m.content) +
    "</section></div>"
  )
}

// Preserve scroll anchors, open tool disclosures and text selection across updates.
// Never replace a composer in the middle of IME composition.
function render() {
  syncDictation(s)
  if (!s.connected || s.page !== "memory") s.memory = null
  if (composing) return
  rememberMedia()
  const controls = () =>
    Array.from(
      document.querySelectorAll(".decision:not(.interview) input,.dialog input,.dialog textarea"),
    ).filter((field) => field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement)
  const savedInputs = controls().map((field) => ({
    id: field.id,
    name: field.name,
    checked: field instanceof HTMLInputElement && field.checked,
    value: field.value,
  }))
  const priorDecision = $(".decision")?.dataset.key
  const interviewScroll = $(".interviewBody")?.scrollTop || 0
  const el = document.activeElement,
    id = el?.id
  const dagFocus = el?.closest(".dagInspector") && el instanceof HTMLButtonElement ? el.dataset.action : ""
  const focus = id && (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)
  const sel = focus ? { start: el.selectionStart, end: el.selectionEnd } : null
  const hadTabs = !!$(".chatTabs")
  const old = $(".content")
  const bottom = painted !== s.c || !old || old.scrollHeight - old.clientHeight - old.scrollTop < 72
  const opened =
    painted === s.c
      ? Array.from(document.querySelectorAll("details[open]"), (e) => e.getAttribute("data-row"))
      : []
  const scroll = [
    "nav .scroll",
    ".chatTabs",
    ".content",
    ".pop",
    ".modelRows",
    ".todoitems",
    ".graphlayer .graphScroll",
    ".dagInspector .graphScroll",
    ".dagInspector .dagInfo",
    ".dialog",
    "aside",
    ".newpanel",
    ".memoryPane",
    ".generalPane",
    ".routingCategories",
    ".routingDetails",
  ].map((k) => [k, $(k)?.scrollTop || 0, $(k)?.scrollLeft || 0])
  const fields = ["modelQuery", "query", "draft", "routePresetName"].map((k) => [k, $("#" + k)?.value])
  const canvas = $(".art canvas")
  const navigation = s.connected && !s.collapsed ? sidebar(s) : ""
  const content = body(s, false) + dialog()
  // Leave the navigation DOM and its scroll position intact while replies stream.
  const main = $("#mainView")
  if (main && paintedNav === navigation) main.innerHTML = content
  else {
    app.innerHTML = navigation + '<div id="mainView">' + content + "</div>"
    paintedNav = navigation
  }
  if (canvas && $(".art canvas")) $(".art canvas").replaceWith(canvas)
  animateBrand()
  attachSnow(s.c.running, !!s.c.draft)
  for (const [key, value] of fields) {
    const field = $("#" + key)
    if (field && value != null && painted === s.c && key !== "draft") field.value = value
  }
  if (painted === s.c && priorDecision === $(".decision")?.dataset.key && $(".interviewBody"))
    $(".interviewBody").scrollTop = interviewScroll
  if (painted === s.c)
    for (const [i, field] of controls().entries()) {
      const saved = savedInputs[i]
      if (!saved || saved.id !== field.id || saved.name !== field.name) continue
      if (field.closest(".decision") && priorDecision !== String(s.c.decisions[0]?.request_id)) continue
      if (field instanceof HTMLInputElement) field.checked = saved.checked
      field.value = saved.value
    }
  for (const index of opened) {
    const detail = $('details[data-row="' + index + '"]')
    if (detail) detail.open = true
  }
  fit()
  if (
    focus &&
    painted === s.c &&
    (!el.closest(".decision") || priorDecision === $(".decision")?.dataset.key)
  ) {
    const field = document.getElementById(id)
    if (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) {
      field.focus({ preventScroll: true })
      if (sel.start != null) field.setSelectionRange(sel.start, sel.end)
    }
  }
  for (const [key, top, left] of scroll) {
    const node = $(key)
    if (node && (painted === s.c || key.startsWith("nav"))) {
      node.scrollTop = top
      node.scrollLeft = left
    }
  }
  if (dagFocus && s.modal?.inspectDag) {
    const button = [...document.querySelectorAll(".dagInspector button")].find(b =>
      b instanceof HTMLButtonElement && b.dataset.action === dagFocus)
    if (button instanceof HTMLButtonElement) button.focus({ preventScroll: true })
  }
  if (painted !== s.c || !hadTabs)
    $(".chatTab.active")?.scrollIntoView({ block: "nearest", inline: "nearest" })
  painted = s.c
  if (bottom && $(".content")) $(".content").scrollTop = $(".content").scrollHeight
  mountMedia(s.connected ? s.c : null, s.modal?.image)
  if ($("#query") || $("#modelQuery")) filter()
}
function fit() {
  const el = $("#draft")
  if (!el) return
  el.style.height = "auto"
  el.style.height = Math.min(el.scrollHeight, Math.min(200, innerHeight * 0.22)) + "px"
}
function filter() {
  const input = $("#query") || $("#modelQuery")
  if (!input) return
  const value = input.value.trim().toLowerCase()
  const root = input.closest(".dialog,.pop")
  root.querySelectorAll(".listitem,.choice").forEach((node) => {
    node.hidden = !(node.textContent + " " + node.title).toLowerCase().includes(value)
  })
  root.querySelectorAll(".section").forEach((group) => {
    group.hidden = !group.querySelector(".listitem:not([hidden])")
  })
}

function visibleChat() {
  return s.connected && !s.page && document.hasFocus() && !document.hidden ? s.c.stored : ""
}
function markRead() {
  const id = visibleChat()
  if (id) s.inbox?.read(id)
}
function syncSessions(list) {
  s.sessions = list.filter((row) => row.id)
  const listed = new Set(s.sessions.map((row) => row.id))
  const additions = []
  for (const c of s.open) {
    if (c.readOnly || listed.has(c.stored) || listed.has(c.id)) continue
    additions.push({
      id: c.stored,
      title: title(c),
      resumable: true,
      project: c.info.project,
      cwd: c.info.cwd,
    })
    listed.add(c.stored)
  }
  s.sessions.unshift(...additions.reverse())
  s.inbox.sync(s.sessions, visibleChat())
}
async function refresh(more = false) {
  const epoch = s.epoch
  const serial = (s.listing = Symbol())
  try {
    const result = await rpc("session.list", more ? { page: s.nextPage } : {})
    if (epoch !== s.epoch || serial !== s.listing) return
    const all = more ? [...s.sessions, ...result.sessions] : result.sessions || []
    s.nextPage = result.next_page
    syncSessions([...new Map(all.map((t) => [t.id, t])).values()])
  } finally {
    if (s.listing === serial) {
      s.listing = null
      render()
    }
  }
}
function laterRefresh() {
  clearTimeout(refreshTimer)
  refreshTimer = setTimeout(() => {
    if (s.connected) action(refresh)
  }, 900)
}
async function discover() {
  s.busy = "Finding Hermes"
  s.error = ""
  render()
  s.missingRuntime = false
  try {
    s.env = await rpc("environment")
  } catch (error) {
    s.env = null
    if (!s.setupAvailable || !String(error?.message).startsWith("OMH was not found.")) throw error
    s.busy = ""
    s.missingRuntime = true
    return render()
  }
  if (!s.env.profiles.some(p => p.name === s.profile)) s.profile = s.env.profile
  s.busy = ""
  const profile = s.env.profiles.find((p) => p.name === s.profile)
  if (s.env.hermes && profile?.configured && profile.omh) {
    s.setupOpened = ""
    return connect()
  }
  render()
}
async function connect(offline = false) {
  if (loading) return
  loading = true
  try {
    s.error = ""
    s.busy = offline ? "Opening local history…" : "Connecting to Hermes…"
    render()
    const current = await rpc(offline ? "offline" : "connect", { profile: s.profile })
    s.epoch++
    s.connection = current
    s.offline = !!current.offline
    s.defaults = { model: current.model, provider: current.provider }
    const profile = s.env.profiles.find((p) => p.name === s.profile)
    s.profileKey = profile?.home || s.profile
    s.inbox = createInbox(s.profileKey)
    s.groupBy = grouping(s.profileKey, undefined)
    s.folded = new Set()
    s.recents = recentProjects(s.profileKey, localStorage)
    s.closedTabs = []
    s.connected = true
    s.open = []
    s.sessions = []
    s.models = null
    s.memory = null
    s.routing = null
    s.page = ""
    s.drawer = false
    s.catalog = workflows
    s.nextPage = null
    s.c = conversation({ info: s.defaults, readOnly: s.offline })
    s.tabs = [s.c]
    if (!s.offline) {
      const epoch = s.epoch
      rpc("session.defaults").then((defaults) => {
        if (epoch !== s.epoch || !s.connected) return
        s.defaults = { ...s.defaults, ...defaults }
        for (const c of allChats(s))
          if (c && !c.id) c.info = { ...defaults, ...c.info }
        render()
      }).catch(() => {}) // Older gateways may have no config read.
    }
    action(refresh)
  } finally {
    loading = false
    s.busy = ""
    render()
    $("#draft")?.focus()
  }
}
async function leave() {
  const c = s.c
  if (c.id && !c.readOnly) await call(c, "tasks.leave")
  s.page = ""
  s.menu = ""
  s.modal = null
}
async function resetProfile(profile, keep = []) {
  if (s.connected) {
    if (s.open.some((c) => c.running || c.pending || c.decisions.length))
      throw Error("Finish the active turns and decisions before switching profiles.")
    await leave()
  }
  s.epoch++
  s.connected = false
  s.memory = null
  s.routing = null
  s.profile = profile
  s.setupOpened = ""
  s.error = ""
  s.modal = null
  s.menu = ""
  const grants = allChats(s).flatMap(c => c.files)
  s.tabs = []
  s.closedTabs = []
  s.open = []
  s.c = conversation()
  releaseFiles(s, grants.filter(path => !keep.includes(path)))
  render()
}
async function switchProfile(profile) {
  const change = async () => {
    const connected = s.connected
    await resetProfile(profile)
    if (connected && !setupStep(s)) await connect()
  }
  if (s.connected && allChats(s).some(hasDraft)) {
    return confirmAction("Switch profile?", "Unsent drafts will be discarded.", "Switch", change)
  }
  await change()
}

function openProjects() {
  if (s.offline || !s.connected || s.c.pending) return
  if (s.page) return modal("Project", projectMenu(s))
  s.menu = "projects"
  s.modal = null
  render()
  $(".projectPop button")?.focus({ preventScroll: true })
}

async function selectProject(c, selection) {
  if (!valid(c) || s.offline || c.pending || loading) return
  if (c.id) {
    await moveTo(newChat(s, false))
    if (!s.connected || s.c.id) return
  }
  chooseProject(s.c, selection)
  if (selection.project === "folder") s.recents = recentProjects(s.profileKey, localStorage, selection.cwd)
  s.page = ""
  close()
}

function fresh(inProject = false) {
  return moveTo(newChat(s, inProject), inProject)
}

// Resolve a sidebar row lazily so changing tabs never creates, resumes or
// submits a second copy of a session. Keep the original object for live events.
async function moveTo(next, append = false, session = null, closing = -1) {
  if (loading || s.c.pending || s.c.pasting || s.c.creating) return
  if (next === s.c && !s.page) return close()
  loading = true
  const epoch = s.epoch
  try {
    await leave()
    if (epoch !== s.epoch) return
    if (!next) {
      const readOnly = session.resumable === false
      s.busy = readOnly ? "Opening transcript" : "Resuming session"
      render()
      const result = await rpc(readOnly ? "session.transcript" : "session.resume", {
        session_id: session.id,
      })
      if (epoch !== s.epoch) return
      next = conversation({
        ...result,
        readOnly,
        session_id: result.session_id || session.id,
        stored_id: result.stored_id || session.id,
        title: title(session),
      })
      s.open.push(next)
      if (!readOnly) context(next)
    } else if (next.id && !next.readOnly) {
      action(async () => {
        next.tasks = await call(next, "tasks.get")
        if (valid(next)) render()
      })
    }
    if (closing >= 0) releaseFiles(s, removeTab(s, closing))
    else showChat(s, next, append)
    markRead()
    if (s.drawer) activity(s.c)
  } finally {
    loading = false
    s.busy = ""
    render()
    $("#draft")?.focus()
  }
}

function activate(session, append = false) {
  if (session) return moveTo(ref(s, session), append, session)
}

function closeTab(index = s.tabs.indexOf(s.c)) {
  if (!s.connected || s.tabs.length <= 1) {
    const quit = () => window.__TAURI__.core.invoke("desktop_close_window")
    if (s.connected && allChats(s).some(c => hasDraft(c) || c.running || c.decisions.length || c.pasting))
      return confirmAction("Close the window?", "Unsent drafts will be discarded and active work may be interrupted.", "Close window", quit)
    return quit()
  }
  if (s.tabs[index] !== s.c) {
    releaseFiles(s, removeTab(s, index))
    return render()
  }
  return moveTo(s.tabs[index + 1] || s.tabs[index - 1], false, null, index)
}

function context(c) {
  const epoch = s.epoch
  call(c, "commands.catalog")
    .then((data) => {
      if (epoch !== s.epoch) return
      const pairs = data.pairs || data.commands?.map((cmd) => [cmd.name, cmd.description]) || []
      s.catalog = Array.from(
        new Map([...pairs.map(([key, val]) => ["/" + key.replace(/^\//, ""), val]), ...workflows]),
      ).sort((a, b) => a[0].localeCompare(b[0]))
    })
    .catch(() => {})
  call(c, "approval.pending")
    .then((data) => {
      for (const d of data.requests || []) if (d.request_id) observe(c, "decision", d)
      if (c.decisions.length) render()
    })
    .catch(() => {})
}
async function ensure(c) {
  if (c.readOnly) throw Error("This transcript is read-only.")
  if (c.id) return
  const target = projectArgs(c)
  if (!target) throw Error("Choose a project or select No project.")
  if (!c.creating)
    c.creating = rpc("session.create", target)
      .then((data) => {
        if (!valid(c)) throw Error("The workspace changed while opening the session.")
        if (!data.session_id) throw Error("Hermes did not return a session handle.")
        Object.assign(c, {
          id: data.session_id,
          stored: data.stored_id || data.session_id,
          info: data.info || s.defaults,
          tasks: data.tasks || {},
        })
        s.open.push(c)
        context(c)
      })
      .finally(() => {
        c.creating = null
      })
  return c.creating
}

function onDisconnect() {
  s.epoch++
  s.connected = false
  s.env = null
  s.busy = ""
  s.modal = null
  s.menu = ""
  s.error = "The local adapter disconnected. Reconnect and check history before retrying."
  render()
}
let frame
function event(name, p) {
  if (name === "disconnected" || name === "gateway.disconnected") return onDisconnect()
  if (name === "notification.show" || (name === "error" && !p.session_id))
    return notify(p.message || p.text || "Hermes reported an error.")
  if (name === "sessions.changed") return laterRefresh()
  if (name === "cron.changed" && s.page === "automations") return action(() => integrations("automations"))
  const c = s.open.find((t) => t.id === p.session_id && !t.readOnly)
  if (!c) return
  if (name === "request.cancel") {
    for (const id of p.request_ids || [p.id || p.request_id])
      observe(c, "decision.resolved", { request_id: id })
    return render()
  }
  if (name === "session.info" && p.stored_session_id) c.stored = p.stored_session_id
  if (name === "session.replay_gap") notify("Hermes paused delivery. Reopen the session to refresh it.")
  if (name.startsWith("subagent.") || name.startsWith("process.")) {
    if (s.drawer && valid(c) && !c.activityTimer)
      c.activityTimer = setTimeout(() => {
        c.activityTimer = null
        if (valid(c)) activity(c)
      }, 650)
    if (name !== "subagent.start" && name !== "subagent.complete") return
  }
  if (!observe(c, name, p)) return
  if (name === "decision" || name === "decision.resolved") return render()
  if (name === "message.delta" && !valid(c)) return
  if (["message.complete", "error", "btw.complete", "background.complete"].includes(name))
    s.inbox.complete(c.stored, visibleChat() === c.stored)
  if (name === "message.complete" || name === "error") {
    laterRefresh()
    call(c, "session.info")
      .then((info) => {
        c.info = { ...c.info, ...info }
        if (valid(c)) render()
      })
      .catch(() => {})
    if (s.drawer && valid(c)) activity(c)
  }
  if (name === "message.delta" && !frame && $(".threadCanvas .answer.streaming") && !s.page && valid(c)) {
    frame = setTimeout(() => {
      frame = null
      const block = $(".threadCanvas .answer.streaming .prose"),
        row = c.messages.at(-1)
      if (!valid(c) || !block || !row?.streaming || !c.running) return render()
      const scroll = $(".content")
      const follow = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 72
      block.innerHTML = markdown(row.text)
      if (follow) scroll.scrollTop = scroll.scrollHeight
    }, 55)
    return
  }
  if (name !== "message.delta" && frame) {
    clearTimeout(frame)
    frame = null
  }
  if (!frame)
    frame = setTimeout(() => {
      frame = null
      render()
    }, 70)
}

async function activity(c) {
  if (!c.id || c.readOnly) return
  const [agents, jobs] = await Promise.allSettled([call(c, "subagent.list"), call(c, "process.list")])
  for (const [key, res] of Object.entries({ agents, jobs })) {
    if (res.status !== "fulfilled") continue
    const list = res.value
    const rows = [list, list.subagents, list.agents, list.processes, list.items, list.jobs].find(
      Array.isArray,
    )
    if (rows) c[key] = rows
  }
  if (valid(c)) render()
}
async function backToChat() {
  const c = s.c
  s.page = ""
  s.menu = ""
  s.modal = null
  markRead()
  render()
  $("#draft")?.focus()
  if (c.id && !c.readOnly) {
    const tasks = await call(c, "tasks.get")
    if (valid(c) && !s.page) {
      c.tasks = tasks
      render()
    }
  }
}

async function changeApproval(c, enabled) {
  if (!valid(c) || c.readOnly || c.gap) throw Error("Open a connected conversation first.")
  if (!c.id) {
    c.nextYolo = enabled
    render()
    $("#draft")?.focus()
    return
  }
  s.busy = "Updating command approvals"
  render()
  try {
    const result = await call(c, "session.yolo", { enabled, confirmed: enabled })
    c.info = { ...c.info, ...result.info }
    if (!enabled && autoAccept(c)) notify("Hermes is still auto-accepting commands. Check the profile or gateway.")
  } catch (e) {
    // Never assume an ambiguous write failed or retry it automatically.
    try {
      c.info = { ...c.info, ...await call(c, "session.info") }
    } catch {
      c.gap = true
    }
    throw e
  } finally {
    s.busy = ""
    render()
  }
}

async function integrations(key) {
  if (!s.page) await leave()
  s.page = key
  s.items = null
  s.drawer = false
  s.modal = null
  render()
  try {
    const cron = key === "automations"
    const data = await rpc(cron ? "cron.list" : "plugins.list")
    if (s.page === key) s.items = cron ? data.jobs || [] : data.plugins || []
  } catch (e) {
    s.items = []
    throw e
  } finally {
    render()
  }
}

async function models(refresh = false) {
  const c = s.c
  if (c.readOnly) return
  s.menu = "models"
  s.modelPick = null
  s.modal = null
  s.page = ""
  s.models = null
  render()
  $("#modelQuery")?.focus()
  try {
    const data = await call(c, "model.options", { refresh })
    if (!valid(c)) return
    s.models = data.models || []
    if (!c.info.model && data.model) c.info = { ...c.info, model: data.model, provider: data.provider }
  } catch (e) {
    s.models = []
    throw e
  } finally {
    render()
  }
}
async function switchModel(choice, confirm = false, thenEffort = "") {
  const c = s.c
  if (!choice || c.pending) return
  s.menu = ""
  if (!c.id) {
    stageRoute(c, choice)
    if (thenEffort) stageRoute(c, { effort: thenEffort })
    render()
    $("#draft")?.focus()
    return
  }
  s.busy = "Updating session model"
  render()
  try {
    if (await applyRoute(c, choice, confirm, thenEffort) && thenEffort)
      await applyRoute(c, { effort: thenEffort })
  } finally {
    s.busy = ""
    render()
  }
}

async function applyRoute(c, choice, confirm = false, thenEffort = "") {
  const result = await call(c, choice.effort ? "model.reasoning" : "model.switch", { ...choice, confirm })
  if (!valid(c)) return false
  if (result.confirm_required) {
    confirmAction("Confirm model switch", result.confirm_message, "Switch", () => valid(c) && switchModel(choice, true, thenEffort))
    return false
  }
  if (choice.effort) c.nextEffort = null
  else c.nextModel = null
  if (result.info) c.info = { ...c.info, ...result.info }
  if (result.deferred) notify(thenEffort
    ? "Model change queued. Choose reasoning effort after the current turn."
    : "Model change pending. The current turn keeps its model.")
  else if (result.message) notify(result.message)
  return !result.deferred
}

async function submit(override, confirmed = false) {
  const c = s.c
  const raw = override ?? (c.draft.trim() || (c.files.length ? filePrompt : ""))
  if (c.pasting || dictating() || !raw || c.pending || loading || c.readOnly || c.gap || s.busy || s.modal || s.page) return
  if (!c.id && !projectArgs(c)) return openProjects()
  if (c.decisions.length && !override) throw Error("Answer the pending request first.")
  const armed = c.tasks.persistent?.status === "armed"
  const text = armed && !raw.startsWith("/") ? "/persistent start " + raw : raw
  const task = /^\/(dag(?:-ulw)?|todos|persistent|agents)(?:\s|$)/i.test(text)
  const slash = text.startsWith("/")
  const btw = /^\/btw(?:\s|$)/i.test(text)
  if (c.files.length && !override && (slash || c.running))
    throw Error("Attachments require a regular message on an idle session.")
  if (c.running && !slash && c.files.length) return
  if (!override && (text === "/todos" || text === "/dag")) {
    c.tab = text.slice(1)
    c.collapsed = false
  }
  const draft = c.draft
  const attachments = [...c.files]
  const steering = c.running && !slash
  const method = task
    ? "tasks.command"
    : btw
      ? "prompt.btw"
      : slash
        ? "slash"
        : steering
          ? "session.steer"
          : "prompt.submit"
  const params = task
    ? { text, confirmed, from_draft: !override }
    : btw
      ? { text: raw.slice(4).trim() }
      : slash || steering
        ? { text }
        : { text, attachments }
  s.menu = ""
  c.pending = true
  const entry = {
    role: "user", history: false,
    text: raw,
    images: [],
    documents: override ? [] : attachments.filter(path => !imagePath(path)).map(base),
  }
  const visible =
    !override && !btw && (!slash || /^\/(dag|agents|dag-ulw|persistent start)\s+\S/.test(text))
  render()
  try {
    await ensure(c)
    if (!valid(c)) throw Error("Return to the original conversation before submitting.")
    for (const route of [c.nextModel, c.nextEffort]) {
      if (route && !(await applyRoute(c, route))) return
    }
    if (c.nextYolo) {
      c.nextYolo = false
      await changeApproval(c, true)
      if (!valid(c) || !autoAccept(c)) throw Error("Check auto-accept before sending.")
    }
    if (visible) c.messages.push(entry)
    render()
    const result = await call(c, method, params)
    if (result.error || result.success === false)
      throw Error(result.error?.message || result.error || result.message || "Hermes declined this action.")
    if (result.confirmation) {
      if (visible) c.messages = c.messages.filter((m) => m !== entry)
      return confirmAction("Start background work?", result.confirmation, "Start", () =>
        submit(raw, true).then((ok) => {
          if (ok && c.draft === draft) {
            c.draft = ""
            updateDraft(c)
            render()
          }
        }),
      )
    }
    if (!override && attachments.length) {
      entry.images = imageList(result.images)
      const names = attachments.filter(imagePath).map(base)
      if (entry.images.length === names.length)
        entry.images.forEach((item, i) => { item.name = names[i] })
      else if (!entry.images.length) entry.documents.push(...names)
    }
    if (!override && valid(c)) sendWave()
    if (!override) {
      if (draft === c.draft) c.draft = ""
      c.files = c.files.filter(path => !attachments.includes(path))
      releaseFiles(s, attachments)
      updateDraft(c)
    }
    if (!c.title && visible) c.title = raw.slice(0, 80)
    if (task) {
      c.tasks = result
      if (text.startsWith("/dag")) {
        c.tab = "dag"
        c.collapsed = false
      }
      // The live strip owns the round count as soon as Hermes admits the goal.
      const admittedGoal = result.submitted && /^\/(persistent|ulw-loop)\b/i.test(text)
      if (result.message && !admittedGoal) notify(result.message)
      else if (text === "/todos" && !result.todos?.length) notify("No todos in this session.")
      else if (text === "/dag" && !result.dag) notify("No DAG recorded in this session.")
      else if (text.startsWith("/persistent status ")) modal("Background tasks", details(result.background))
    }
    if (btw) {
      if (result.task_id) notify("Side question sent. The answer will appear in the thread.")
      else modal("Side question", details(result), { wide: true })
    } else if (!task && slash && (result.output || result.message))
      c.messages.push({ role: "notice", history: false, text: textOf(result.output || result.message) })
    syncSessions(s.sessions)
    return true
  } catch (error) {
    if (visible) c.messages = c.messages.filter((m) => m !== entry)
    throw error
  } finally {
    c.pending = false
    render()
    if (!s.modal) $("#draft")?.focus()
  }
}
function updateDraft(c) {
  const active = !!(c.draft || c.files.length)
  if (c.id && c.drafting !== active && c.tasks.persistent) {
    c.drafting = active
    action(() => call(c, "tasks.draft", { active }))
  }
}
function filesAdded(paths) {
  const c = s.c
  if (!paths?.length) return
  if (!s.connected || s.page || s.modal || viewing() || c.readOnly || c.pending || c.gap || s.busy) {
    releaseFiles(s, paths)
    return
  }
  const files = Array.from(new Set([...c.files, ...paths]))
  if (files.filter(imagePath).length > 10) {
    releaseFiles(s, paths)
    return notify("Attach up to 10 images per message.")
  }
  if (files.length > 12) {
    releaseFiles(s, paths)
    return notify("Attach up to 12 files per message.")
  }
  if (files.length === c.files.length) return notify("Already attached.")
  c.files = files
  s.menu = ""
  updateDraft(c)
  render()
  $("#draft")?.focus()
}

function finder(label, groups, options = {}) {
  const header =
    '<div class="finder row">' +
    icon("search") +
    '<input id="query" aria-label="Search" placeholder="' +
    esc(label) +
    '" autocomplete="off"></div>'
  return modal(
    label,
    header +
      groups
        .filter(([, body]) => body)
        .map(([name, body]) => '<div class="section">' + caption(name) + body + "</div>")
        .join(""),
    { wide: true, ...options },
  )
}
function palette(onlyCommands = false) {
  const rows = commands.filter(([key]) => {
    if (key === "reopenTab") return s.closedTabs.length
    return !["usage", "fork"].includes(key) || (s.c.id && !s.c.readOnly)
  })
  const actions = rows
    .map(([key, i, n, shortcut]) => item(key, i, n, "", shortcut ? "<kbd>" + shortcut + "</kbd>" : ""))
    .join("")
  const sessions = s.sessions
    .map((t, i) =>
      item("session:" + i, "chat", title(t), t.project === "none" ? "No project" : t.cwd || t.source),
    )
    .join("")
  const commandsList = s.catalog.map(([name, desc], i) => item("insert:" + i, "term", name, desc)).join("")
  if (s.offline) return finder("Search local history", [["Conversations", sessions]])
  finder(onlyCommands ? "Find a command" : "Search conversations and actions", [
    ["Actions", actions],
    ["Conversations", onlyCommands ? "" : sessions],
    ["Commands", commandsList],
  ])
}
function inspectTools(type) {
  const pattern = {
    review: /patch|write|edit|replace|create_file/,
    terminal: /terminal|shell|exec|process/,
    browser: /browser|web_|navigate|browse/,
  }[type]
  const rows = s.c.messages.filter((t) => t.role === "tool" && pattern.test(t.name))
  const label = { review: "Review changes", terminal: "Terminal activity", browser: "Browser activity" }[
    type
  ]
  modal(
    label,
    rows.length
      ? rows
          .map(
            (r) =>
              '<details class="toolDetail"><summary>' +
              esc(r.name) +
              "</summary><pre>" +
              esc(r.args || "") +
              "</pre><pre>" +
              esc(r.text) +
              "</pre></details>",
          )
          .join("")
      : "<p>No matching tool calls in this conversation.</p>",
    { wide: true },
  )
}
let fileTimeout
function searchWorkspace(value) {
  clearTimeout(fileTimeout)
  const dialog = s.modal,
    c = s.c
  fileTimeout = setTimeout(
    () =>
      action(async () => {
        if (!valid(c) || dialog !== s.modal) return
        const result = await call(c, "workspace.files", { ...fileTarget(c), query: value })
        if (!valid(c) || dialog !== s.modal || $("#query")?.value !== value) return
        const files = result.files || []
        dialog.files = files
        dialog.content =
          dialog.content.split('<div class="fileResults">')[0] +
          '<div class="fileResults">' +
          fileResults(files, result.truncated) +
          "</div>"
        render()
      }),
    220,
  )
}
function fileResults(files, truncated) {
  return (
    files.map((file, i) => item("file:" + i, imagePath(file.path) ? "photo" : "file", file.path)).join("") +
    (truncated
      ? "<p>First 200 matches. Type more to narrow the search.</p>"
      : !files.length
        ? "<p>No visible files found.</p>"
        : "")
  )
}
function fileTarget(c) {
  return c.id ? {} : projectArgs(c)
}
async function findFiles(value = "") {
  const c = s.c
  if (!c.id && !projectArgs(c)) return openProjects()
  if (!c.id && c.info.project === "none")
    return notify("This chat gets its own folder when you send the first message.")
  const d = modal("Workspace files", '<div class="waiting">' + spin + "Reading workspace</div>")
  const result = await call(c, "workspace.files", { ...fileTarget(c), query: value }).catch((error) => {
    if (s.modal === d) close()
    throw error
  })
  if (s.modal !== d || !valid(c)) return
  const files = result.files || []
  modal(
    "Find a file",
    '<div class="finder row">' +
      icon("search") +
      '<input id="query" aria-label="Find a file" placeholder="Search workspace"></div><div class="fileResults">' +
      fileResults(files, result.truncated) +
      "</div>",
    { wide: true, files },
  )
  $("#query").value = value
  $("#query").focus()
}
function edit(value) {
  s.page = ""
  s.modal = null
  s.menu = ""
  markRead()
  s.c.draft = value
  updateDraft(s.c)
  render()
  $("#draft")?.focus()
  $("#draft")?.setSelectionRange(value.length, value.length)
}
function threadItems(key, c) {
  return key === "agents" ? c.agents : [...(c.tasks.background || []), ...c.jobs]
}
async function decide(c, index, element) {
  const card = c.decisions[0]
  if (!card || card.sending || element.closest(".decision")?.dataset.key !== String(card.request_id)) return
  const answer = card.questions
    ? index === "skip"
      ? null
      : interviewAnswers(card, (i) => $("#q" + i + " input")?.focus())
    : index === undefined
      ? $("#answer")?.value
      : card.choices[index]
  card.sending = true
  try {
    await call(c, "decision", { request_id: card.request_id, answer })
    c.decisions = c.decisions.filter((d) => d !== card)
  } finally {
    card.sending = false
    render()
  }
}
async function act(element) {
  const raw = element.dataset.action
  const [key, idx] = raw.split(":")
  const c = s.c
  const m = s.modal
  if (
    c.pending &&
    ["session", "sessionTab", "tab", "tabNumber", "newTab", "closeTab", "reopenTab", "nextTab", "previousTab",
      "new", "profile", "project", "models", "plugins", "automations", "fork", "yolo", "openRequest",
      "settings", "routing", "memory", "general", "mic"].includes(key)
  )
    return notify("Wait for Hermes to acknowledge this message.")
  if (["photo", "photosBack", "photosNext"].includes(key)) return photoAction(s, element, key)
  if (key === "close") return close()
  if (key === "confirm" && m?.confirm) {
    close()
    return m.confirm()
  }
  if (s.busy || loading) return
  if (["dagRetry", "dagPick", "dagConfirm", "dagCommands", "dagContinue", "dagResume"].includes(key))
    return dagAction(s, key, idx, { call, modal, render, notify })
  if (m && key !== "file") s.modal = null
  if (!["models", "add", "project", "grouping", "model"].includes(key)) s.menu = ""
  if (key === "routing" || key.startsWith("route")) {
    if (s.offline) return
    if (key === "routing" && !s.page) await leave()
    return routingAction(s, key, idx, render)
  }
  if (key.startsWith("memory") && key !== "memory" && s.page === "memory")
    return memoryAction(s, key, idx, { rpc, render, notify })
  switch (key) {
    case "setup": {
      const step = setupStep(s)
      if (!step) return
      const profile = s.profile || "default"
      return confirmAction(step.action + "?", step.consent, "Open Terminal", async () => {
        if (step.mode !== setupStep(s)?.mode || profile !== (s.profile || "default")) return
        s.error = ""
        s.busy = "Opening Terminal…"
        render()
        try {
          await window.__TAURI__.core.invoke("desktop_setup", { mode: step.mode, profile })
          s.setupOpened = step.mode
        } finally {
          s.busy = ""
          render()
        }
      })
    }
    case "retry":
      return discover()
    case "offline":
      return connect(true)
    case "reconnect":
      await resetProfile(s.profile)
      return connect()
    case "connect":
      return connect()
    case "project":
      return s.menu === "projects" ? close() : openProjects()
    case "browseProject": {
      close()
      const [cwd] = await pick(true)
      if (cwd) return selectProject(c, { project: "folder", cwd })
      return
    }
    case "noProject":
      return selectProject(c, { project: "none" })
    case "recentProject":
      return selectProject(c, { project: "folder", cwd: s.recents[idx] })
    case "profiles":
      return modal(
        "Hermes profiles",
        s.env.profiles
          .map((p, i) =>
            item(
              "profile:" + i,
              "agents",
              p.name,
              p.home,
              p.name === s.profile ? icon("tick", "pink") : "",
            ),
          )
          .join(""),
      )
    case "profile": {
      const profile = s.env.profiles[idx].name
      if (profile === s.profile) return close()
      return switchProfile(profile)
    }
    case "toggleSnow":
      s.snow = !s.snow
      localStorage.setItem("omh.desktop.snow", s.snow ? "on" : "off")
      return render()
    case "settings":
    case "general":
    case "memory":
      if (!s.page) await leave()
      s.page = key === "general" || s.offline ? "general" : "memory"
      s.drawer = false
      render()
      if (s.page === "memory") await memoryAction(s, "memoryRefresh", "", { rpc, render, notify })
      return
    case "backToChat":
      return backToChat()
    case "mic":
    case "micCancel":
      return dictationAction(s, key, render, notify)
    case "yolo":
      if (c.info.approval_mode === "off")
        return notify("Your Hermes profile already auto-accepts commands. Change the profile to require approvals.")
      if (autoAccept(c)) return changeApproval(c, false)
      if (c.running || c.decisions.length) return notify("Finish this turn and any pending decisions first.")
      return confirmAction("Enable YOLO for this conversation?",
        "Hermes will automatically accept command approvals in this conversation, including commands that change files. This can persist when you resume it. Other conversations keep their own settings.",
        "Enable YOLO", () => changeApproval(c, true))
    case "grouping":
      if (s.menu === "grouping") return close()
      s.menu = "grouping"
      render()
      $('.groupOptions [aria-pressed="true"]')?.focus({ preventScroll: true })
      return
    case "groupBy": {
      const changed = idx !== s.groupBy
      s.groupBy = grouping(s.profileKey, idx)
      render()
      const scroll = $("nav .scroll")
      if (changed && scroll) scroll.scrollTop = 0
      $('[data-action="grouping"]')?.focus({ preventScroll: true })
      return
    }
    case "fold": {
      const group = decodeURIComponent(idx)
      const folded = new Set(s.folded)
      if (folded.has(group)) folded.delete(group)
      else folded.add(group)
      s.folded = folded
      render()
      const toggled = Array.from(document.querySelectorAll(".groupHead")).find(
        (button) => button.getAttribute("data-action") === raw,
      )
      if (toggled instanceof HTMLElement) toggled.focus({ preventScroll: true })
      return
    }
    case "newHere": {
      const row = s.sessions[idx]
      if (!row || s.offline || c.pending) return
      const path = sessionProject(row, ref(s, row))
      if (path === "unknown") return
      return selectProject(c, path === "none" ? { project: "none" } : { project: "folder", cwd: path })
    }
    case "collapse":
      s.collapsed = !s.collapsed
      break
    case "new":
      return fresh()
    case "newTab":
      return fresh(true)
    case "closeTab":
      return closeTab(idx === undefined ? undefined : Number(idx))
    case "reopenTab":
      if (!s.closedTabs.length) return notify("No recently closed tabs.")
      return moveTo(s.closedTabs.at(-1), true)
    case "tabNumber":
    case "tab": {
      const target = key === "tab" ? s.tabs[idx] : idx === "9" ? s.tabs.at(-1) : s.tabs[Number(idx) - 1]
      if (target) return moveTo(target)
      return
    }
    case "previousTab":
    case "nextTab":
      if (s.tabs.length > 1) return moveTo(adjacent(s, key === "nextTab" ? 1 : -1))
      return
    case "shortcuts":
      return modal("Keyboard shortcuts", shortcutSheet(s.offline), { wide: true })
    case "attention":
      if (!s.offline) modal("Inbox", "", { attention: true, wide: true })
      return
    case "openRequest": {
      const entry = attentionItems(s).find((item) => item.key === idx)
      if (!m?.attention || !entry || s.offline) return close()
      const { live, card, session } = entry
      if (!live) return activate(session, true)
      if (card && !card.sending && live.decisions[0] !== card && !live.decisions[0]?.sending) {
        live.decisions = [card, ...live.decisions.filter(d => d !== card)]
      }
      await moveTo(live, true)
      if (valid(live)) $(".decision button:not([disabled]),.decision input")?.focus()
      return
    }
    case "session":
    case "sessionTab":
      return activate(s.sessions[idx], key === "sessionTab")
    case "reloadSession": {
      const saved = c.draft,
        files = c.files
      if (allChats(s).some((t) => t !== c && hasDraft(t)))
        throw Error("Save drafts in the other open sessions before reconnecting.")
      await resetProfile(s.profile, files)
      if (s.connected) return
      await connect()
      if (!s.connected) return
      await refresh()
      const row = s.sessions.find((row) => row.id === c.stored)
      if (!row) throw Error("Check the session list for your most recent conversation.")
      await activate(row)
      s.c.draft = saved
      s.c.files = files
      break
    }
    case "refresh":
      await refresh()
      $('[data-action="grouping"]')?.focus({ preventScroll: true })
      return
    case "older":
      return refresh(true)
    case "search":
      return palette()
    case "commands":
      return palette(true)
    case "overview":
      s.drawer = !s.drawer
      if (s.drawer) activity(c)
      break
    case "activityRefresh":
      return activity(c)
    case "automations":
    case "plugins":
      return integrations(key)
    case "item":
      return modal(s.items[idx].name || "Details", details(s.items[idx]))
    case "addJob":
      return modal(
        "New automation",
        '<label>Name<input id="jobName" type="text" maxlength="120"></label><label>Schedule<input id="schedule" type="text" placeholder="0 9 * * 1-5" maxlength="200"></label><label>Prompt<textarea id="jobPrompt" maxlength="8000"></textarea></label>' +
          btn("createJob", "Review automation", "primary"),
      )
    case "createJob": {
      const name = $("#jobName").value.trim(),
        schedule = $("#schedule").value.trim(),
        prompt = $("#jobPrompt").value.trim()
      if (!name || !schedule || !prompt) {
        s.modal = m
        throw Error("Enter a name, schedule and prompt.")
      }
      return confirmAction(
        "Create automation?",
        [s.profile, name, schedule, prompt].join("\n"),
        "Create",
        async () => {
          await rpc("cron.manage", { action: "add", name, schedule, prompt, confirmed: true })
          await integrations("automations")
        },
      )
    }
    case "cron": {
      const job = s.items[idx]
      const op = job.enabled ? "pause" : "resume"
      return confirmAction(
        job.enabled ? "Pause automation?" : "Resume automation?",
        job.name || job.job_id,
        job.enabled ? "Pause" : "Resume",
        async () => {
          await rpc("cron.manage", { action: op, name: job.job_id })
          await integrations("automations")
        },
      )
    }
    case "agents":
    case "jobs": {
      const list = threadItems(key, c),
        t = list[idx]
      if (!t)
        return modal(
          key === "agents" ? "Subagents" : "Background tasks",
          list
            .map((a, i) =>
              item(
                key + ":" + i,
                key === "agents" ? "agents" : "term",
                a.title || a.name || a.task_id || a.command || a.id,
                a.status,
              ),
            )
            .join(""),
        )
      return modal(
        t.name || t.title || "Details",
        details(t) + (t.task_id && t.board ? btn("status:" + idx, "Refresh status", "soft") : ""),
        { wide: true },
      )
    }
    case "status": {
      const t = threadItems("jobs", c)[idx]
      return submit("/persistent status " + t.task_id + " " + t.board)
    }
    case "models":
      return s.menu === "models" ? close() : models()
    case "refreshModels":
      return models(true)
    case "model": {
      const model = s.models?.[idx]
      if (!model || model.unavailable) return notify("This model is currently unavailable.")
      s.modelPick = model
      render()
      $('.levelChoices [aria-pressed="true"]:not(:disabled),.levelChoices button:not(:disabled)')?.focus({ preventScroll: true })
      return
    }
    case "useModel":
    case "effortChoice": {
      const model = pickedModel(s)
      const effort = key === "effortChoice" ? levels(s)[idx] : ""
      if (model && (model.model !== c.info.model || model.provider !== c.info.provider))
        return switchModel({ model: model.model, provider: model.provider }, false, effort)
      if (effort) return switchModel({ effort })
      return close()
    }
    case "usage": {
      await ensure(c)
      const usage = await call(c, "session.usage")
      if (valid(c))
        return modal("Session usage", details(usage) + btn("usage", icon("refresh") + "Refresh", "soft"))
      break
    }
    case "fork":
      if (!c.id || c.running || c.readOnly) throw Error("Open an idle local conversation to fork it.")
      return confirmAction("Fork this conversation?", title(c), "Fork", async () => {
        const result = await call(c, "session.fork")
        if (result.branched_session_id)
          await activate({ id: result.branched_session_id, title: "Fork · " + title(c) })
        else notify(result.output || "Check your sessions for the new branch.")
        laterRefresh()
      })
    case "review":
    case "terminal":
    case "browser":
      return inspectTools(key)
    case "files":
      return findFiles()
    case "file": {
      const result = await call(c, "workspace.preview", { ...fileTarget(c), path: m.files[idx].path })
      if (s.modal === m)
        return modal(
          result.path,
          (result.src ? '<div class="workspacePhoto">' +
            gallery([{ ref: result.path, name: result.name }], "workspace") + "</div>" :
            "<pre>" + esc(result.text) + "</pre>" +
            (result.truncated ? "<p>Preview truncated.</p>" : "")) +
            btn("mention", "Add path to message", "soft"),
          { wide: true, path: result.path, image: result.src ? result : null },
        )
      break
    }
    case "mention":
      return edit(c.draft + (c.draft ? " " : "") + m.path + " ")
    case "btw":
      return edit("/btw " + c.draft.replace(/^\/btw\s*/, ""))
    case "insert":
      return edit(s.catalog[idx][0] + " ")
    case "add":
      s.menu = s.menu === "add" ? "" : "add"
      break
    case "attach": {
      close()
      const paths = await pick(false)
      if (valid(c)) filesAdded(paths)
      else releaseFiles(s, paths)
      return
    }
    case "remove":
      if (c.pending) return
      releaseFiles(s, c.files.splice(idx, 1))
      updateDraft(c)
      break
    case "send":
      return submit()
    case "interrupt":
      await call(c, "session.interrupt")
      notify("Interruption requested")
      break
    case "decision":
      return decide(c, idx, element)
    case "collapseTasks":
      c.collapsed = !c.collapsed
      break
    case "todos":
    case "dag":
      c.tab = key
      break
    case "expandDag":
      modal("DAG", "", { inspectDag: true })
      $(".dagInspector .inspected")?.scrollIntoView({ block: "nearest", inline: "nearest" })
      return
    case "node": {
      const node = c.tasks.dag?.nodes?.[idx]
      if (!node) return render()
      if (m?.inspectDag) {
        s.modal = { ...m, nodeId: node.id }
        render()
        $(".dagInfo").scrollTop = 0
        return
      }
      return modal(node.title || node.id, nodeDetails(node))
    }
    case "persistentInfo":
      return modal("Persistent", "", { timeline: true, wide: true })
    case "pause":
    case "resume":
    case "stopPersistent":
      return submit("/persistent " + (key === "stopPersistent" ? "stop" : key))
    case "url":
      return modal(
        "Link",
        "<pre>" + esc(element.dataset.url) + "</pre>" + btn("copyLink", "Copy URL", "soft"),
        { url: element.dataset.url },
      )
    case "copyLink":
    case "copy":
    case "copyCode": {
      const value =
        key === "copyLink"
          ? m.url
          : key === "copy"
            ? c.messages[idx].text
            : element.closest(".codeblock").querySelector("code").textContent
      await navigator.clipboard.writeText(value)
      notify("Copied")
      break
    }
    default:
      return
  }
  render()
}

app.addEventListener("click", (e) => {
  const el = e.target.closest("button[data-action]")
  if (el && (e.metaKey || e.ctrlKey) && el.dataset.action.startsWith("session:") && !s.offline) {
    const target = el.dataset.action.replace("session:", "sessionTab:")
    return action(() => act({ dataset: { action: target } }))
  }
  if (el) action(() => act(el))
  else if (e.target.matches(".shade") || (s.menu && !e.target.closest(".pop"))) close()
})
app.addEventListener("input", (e) => {
  if (e.target.id === "draft") {
    s.c.draft = e.target.value
    snowSpark(e.target)
    updateDraft(s.c)
    if (s.menu === "projects") { s.menu = ""; return render() }
    fit()
    s.menu = /^\/[^\s]*$/.test(s.c.draft) ? "slash" : ""
    $("#popup").innerHTML = menu(s)
  } else if (e.target.id === "memoryFind") {
    filterMemory(s, e.target.value, $("#memoryResults"))
  } else if (e.target.id === "answer" && s.c.decisions[0]) {
    s.c.decisions[0].answerDraft = e.target.value
  } else if (e.target.closest(".interview")) {
    interviewInput(s.c.decisions[0], e.target)
  } else if (e.target.matches("#query,#modelQuery")) {
    filter()
    if (s.modal?.files) searchWorkspace(e.target.value)
  }
})
app.addEventListener("paste", (e) => {
  if (e.target.id !== "draft" || !e.clipboardData?.files.length) return
  e.preventDefault()
  const files = Array.from(e.clipboardData.files)
  if (files.some(file => !/^image\/(png|jpeg|gif|webp)$/.test(file.type)))
    return notify("Use + or drag files into the conversation to attach documents.")
  const c = s.c
  if (c.readOnly || c.pending || c.pasting || s.page || s.modal) return
  if (c.files.filter(imagePath).length + files.length > 10) return notify("Attach up to 10 images per message.")
  if (c.files.length + files.length > 12) return notify("Attach up to 12 files per message.")
  c.pasting = true
  action(async () => {
    try {
      const paths = await pastedImages(s, files)
      if (valid(c)) filesAdded(paths)
      else releaseFiles(s, paths)
    } finally {
      c.pasting = false
      if (valid(c)) render()
    }
  })
})
app.addEventListener("compositionstart", () => {
  composing = true
  if (dictating()) action(() => dictationAction(s, "micCancel", render, notify))
})
app.addEventListener("compositionend", () => {
  composing = false
  // A cancellation or a new question can arrive while the IME owns the field.
  if ($(".micLive") || $(".decision")?.dataset.key !== s.c.decisions[0]?.request_id) render()
})
function dispatchShortcut(name) {
  if (viewing()) {
    if (name === "closeTab") closeViewer()
    return
  }
  if (composing || !shortcutAllowed(s, name)) return
  if (name === "closeTab" && (s.menu || s.modal)) return close()
  if (name === "closeTab" && !s.connected) return action(() => closeTab())
  action(() => act({ dataset: { action: name } }))
}

document.addEventListener("keydown", (e) => {
  if (viewing() || e.isComposing || composing || e.keyCode === 229) return
  const key = e.key.toLowerCase()
  const command = e.metaKey || e.ctrlKey
  if (key === "escape") {
    if (dictating()) return action(() => dictationAction(s, "micCancel", render, notify))
    if (s.modal || s.menu) close()
    else if (s.page === "memory" && s.memory?.file)
      action(() => memoryAction(s, "memoryClose", "", { rpc, render, notify }))
    else if (s.page) action(backToChat)
    else if (s.drawer) {
      s.drawer = false
      render()
    }
    return
  }
  const shortcut = shortcutFor(e)
  const find = shortcut === "findMemory" && !s.modal && $("#memoryFind")
  if (find) {
    e.preventDefault()
    find.focus()
    find.select()
    return
  }
  if (shortcut && shortcutAllowed(s, shortcut)) {
    e.preventDefault()
    if (!e.repeat || ["nextTab", "previousTab"].includes(shortcut)) dispatchShortcut(shortcut)
    return
  }
  if (!s.connected || s.busy) return
  const popup = { grouping: ".groupOptions", models: ".modelPicker", projects: ".projectPop" }[s.menu]
  if (popup && e.target instanceof HTMLButtonElement && e.target.closest(popup)) {
    const options = Array.from(document.querySelectorAll(popup + " button")).filter(
      (el) => el instanceof HTMLButtonElement,
    ).filter(el => !el.disabled && !el.hidden)
    const index = options.indexOf(e.target)
    if (key === "arrowdown" || key === "arrowup") {
      e.preventDefault()
      options[(index + (key === "arrowdown" ? 1 : -1) + options.length) % options.length]?.focus()
      return
    }
    if (key === "tab" && index === (e.shiftKey ? 0 : options.length - 1)) {
      e.preventDefault()
      close()
      return
    }
  }
  if (command && key === "enter" && e.target instanceof HTMLElement && e.target.closest(".interview")) {
    e.preventDefault()
    if (!e.repeat) action(() => decide(s.c, undefined, e.target))
    return
  }
  if (s.modal && (key === "arrowdown" || key === "arrowup") && !command && !e.altKey &&
      e.target instanceof HTMLElement && e.target.matches("#query,.listitem")) {
    const items = Array.from(document.querySelectorAll(".dialog .listitem:not([hidden]):not(:disabled)"))
    const index = items.indexOf(e.target)
    const next = key === "arrowdown" ? (index + 1) % items.length :
      index === -1 ? items.length - 1 : index - 1
    if (items.length) {
      e.preventDefault()
      const target = items[next] || $("#query")
      target?.focus()
    }
    return
  }
  if (!(e.target instanceof HTMLElement)) return
  if (e.target.id === "routePresetName" && key === "enter") {
    e.preventDefault()
    if (!e.repeat) $('[data-action="routeCreate"]')?.click()
    return
  }
  if (e.target.id === "draft" && key === "enter" && !e.shiftKey) {
    e.preventDefault()
    if (!e.repeat) action(() => submit())
    return
  }
  if (key === "enter" && e.target.matches("#query,#modelQuery")) {
    e.preventDefault()
    const first = e.target
      .closest(".dialog,.pop")
      .querySelector(".choice:not([hidden]),.listitem:not([hidden])")
    if (first instanceof HTMLButtonElement) first.click()
  }
  if (key === "tab" && s.modal) {
    const els = Array.from(document.querySelectorAll(".dialog input,.dialog button")).filter(
      (el) => el instanceof HTMLElement,
    )
    const shown = els.filter((el) => el.offsetParent)
    if (e.shiftKey && e.target === shown[0]) {
      e.preventDefault()
      shown.at(-1)?.focus()
    }
    if (!e.shiftKey && e.target === shown.at(-1)) {
      e.preventDefault()
      shown[0]?.focus()
    }
  }
})
function focusChanged() {
  if (!visibleChat()) return
  markRead()
  render()
}
window.addEventListener("focus", focusChanged)
document.addEventListener("visibilitychange", focusChanged)
followPointer()
render()
action(async () => {
  await listen(event, onDisconnect, filesAdded, active => {
    const ready = active && s.connected && !s.busy && !s.page && !s.modal && !viewing() &&
      !s.c.readOnly && !s.c.pending && !s.c.gap
    document.documentElement.classList?.toggle("droppingFiles", ready)
  })
  await window.__TAURI__.event.listen("desktop-shortcut", ({ payload }) => dispatchShortcut(payload))
  await discover()
})
