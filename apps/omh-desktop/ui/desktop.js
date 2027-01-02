import { reasoningEnabled, toggleReasoning, saveReply, restoreReplies, forgetReplies } from "./replyHistory.js"
import { expireUsage, loadUsage, usagePopup } from "./providerUsage.js"
import { setupSidebarResize, savedWidth } from "./sidebarResize.js"
import { readName, saveName, editName, nameSetting } from "./displayName.js"
import { shareConversation, shareAction } from "./share.js"
import { paintQueue } from "./paintQueue.js"
import { patchHtml } from "./domPatch.js"
import { createTextReveal, revealedText } from "./textReveal.js"
import { createAppearance } from "./appearance.js"
import { computerStageAction } from "./computerStage.js"
import { openGateway, gatewayOpen, gatewayShortcut } from "./gateway.js"
import { requestUpdate, checkUpdates, checkRestartDebt, requestRestart, toggleRestartGateway, showUpdatePrompt, updateProgress } from "./updates.js"
import { desktopRelease, releaseNotice, showRelease } from "./whatsNew.js"
import { filterShop, shopAction, shopFocused, shopKey, shopPainted } from "./shop.js"
import { restoreSessions, retryDelay, rememberTabs, reopenTabs, toggleDrafts, toggleRecovery, recoverHistory } from "./recovery.js"
import { commandHistory, commandResults, historyEntries } from "./commandHistory.js"
import { admitPrompt, beginPrompt, canRecall, failSubmission, recallArrow, rememberPrompt } from "./turnJournal.js"
import { trackCompression } from "./conversationFold.js"
import { createModelCache } from "./modelCache.js"
import { draftVariant, modelFamilies, preferredVariant, routeOf, sameRoute } from "./modelContext.js"
import { windowPicker } from "./windowPicker.js"
import { builtins, catalogFor, commandCatalog, insertSuggestion, invocation, suggestions } from "./invocations.js"
import { highlightDraft, insertMention, mentionCandidates, mentionQuery } from "./mentions.js"
import { enqueuePrompt, MAX_QUEUE, removeQueued, takeQueuedToDraft } from "./queue.js"
import { formatSubagentTail, subagentActive, subagentId, subagentModalBody } from "./subagents.js"
import { applyChatHighlights, clearChatHighlights } from "./searchBar.js"
import { automationFormHtml, CRON_PRESETS, cronPreviewHtml } from "./cronBuilder.js"
import {
  collectArtifacts,
  composeReviewFeedback,
  formatLineCitation,
  MAX_PANEL_WIDTH,
  MIN_PANEL_WIDTH,
  persistPanelWidth,
  savedPanelWidth,
} from "./workbenchPanel.js"
import {
  applyBridgeEvent,
  createPreviewState,
  extractObservedLocalUrls,
  formatDiagnosticsForChat,
  formatElementCitation,
  formatElementPrompt,
  formatSnapshotForChat,
  normalizeLocalUrl,
  VIEWPORT_PRESETS,
} from "./previewPanel.js"
import { collectPullRequests, prIconName, renderPrCard } from "./pullRequests.js"
import { stripModelTokens } from "./render.js"
import { attachQuestionRail } from "./questionRail.js"
import { syncDraftHighlight } from "./draftHighlight.js"
import { activePrompt, clearPrompt, offerPrompt, promptKey, promptMarkup } from "./nextPrompt.js"
import { conversationMenu, conversationShelf, requestFork } from "./conversationMenu.js"
import { grouping, sessionProject, sidebar } from "./sidebar.js"
import { createInbox } from "./inbox.js"
import { ROOM, syncOverview, toggleOverview } from "./overviewCard.js"
import { undoBar } from "./undoBar.js"
import { LEAVE, dockOpen, showTasks, syncDock, toggleTasks } from "./taskDock.js"
import { attentionPanel, attentionItems } from "./attention.js"
import { dagAction } from "./dag.js"
import { projectArgs, projectFolders, chooseProject, recentProjects, stageRoute } from "./project.js"
import { attachSnow, syncPresence, snowSpark, sendWave } from "./snow.js"
import { followPointer } from "./gaze.js"
import { interviewAnswers, interviewInput } from "./interview.js"
import { $, btn, ic, esc, icon, spin } from "./art.js"
import { animateBrand } from "./flight.js"
import { setupStep } from "./welcome.js"
import { body, menu, projectMenu, commands, item, caption, ref, title, base } from "./views.js"
import { details, streamMarkdown, nodeDetails, persistentDetails, dagInspector, toolInspector } from "./render.js"
import { conversation, observe, textOf } from "./state.js"
import { refreshClocks } from "./activityClock.js"
import { reactToReply } from "./replyActions.js"
import { rpc, listen, pick, disconnect } from "./rpc.js"
import { autoAccept, levels, navigateModels, pickedModel } from "./controls.js"
import { dictating, syncDictation, dictationAction } from "./dictation.js"
import { filterMemory, memoryAction } from "./memory.js"
import { filePrompt, imagePath, pastedImages, releaseFiles } from "./uploads.js"
import { gallery, imageList } from "./media.js"
import { mountMedia, rememberMedia, photoAction, videoAction } from "./mediaPreview.js"
import { closeViewer, viewing } from "./imageViewer.js"
import { routingAction } from "./routing.js"
import { activeChat, adjacent, allChats, hasDraft, newChat, removeTab, showChat } from "./tabs.js"
import { shortcutAllowed, shortcutFor, shortcutSheet, zoomShortcut } from "./shortcuts.js"

import { preferences, setPreference, chooseSource } from "./preferences.js"
import { agentWork } from "./agentWork.js"
import { addressBar, linkMenu, visitLink } from "./links.js"

const modelCache = createModelCache()
const app = $("#app")
const syncSidebarResize = setupSidebarResize(app, localStorage, fit)
let announceRelease = releaseNotice(localStorage)
const urlParams = new URLSearchParams(globalThis.location?.search || "")
const popoutPanel = ["overview", "files", "artifacts", "preview", "rules", "dag"].includes(urlParams.get("popout"))
  ? urlParams.get("popout")
  : ""
const popoutSession = urlParams.get("session") || ""
if (popoutPanel) globalThis.document?.body?.classList?.add("popoutMode")
const s = {
  env: null,
  desktopVersion: desktopRelease,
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
  catalog: builtins,
  catalogRequest: null,
  pick: null,
  mentionPick: null,
  chatSearch: { open: false, query: "", index: 0, total: 0 },
  collapsed: false,
  groupBy: "status",
  folded: new Set(),
  ...preferences(),
  drawer: !!popoutPanel,
  workbenchTab: popoutPanel && popoutPanel !== "dag" ? popoutPanel : "overview",
  workbenchWidth: savedPanelWidth(localStorage),
  workbench: {
    fileMode: "tree",
    fileQuery: "",
    files: [],
    filesKey: "",
    filesLoading: false,
    filesError: "",
    expandedDirs: new Set(),
    grepMatches: [],
    grepTruncated: false,
    fileView: null,
    lineSel: null,
    artifactId: "",
    commentDraft: null,
    rulesDocs: [],
    rulesKey: "",
    rulesLoading: false,
    ruleDocKey: "",
  },
  preview: createPreviewState(),
  modal: null,
  menu: "",
  models: null,
  modelPick: null,
  routing: null,
  memory: null,
  doctor: null,
  localModels: null,
  skillEval: null,
  proofread: null,
  places: { tab: "board", loading: false, data: null, error: "" },
  epoch: 0, restoring: false, restoreError: "", updating: "", updateSteps: [], saveDrafts: false,
}
const call = (c, method, params = {}) => rpc(method, { ...params, session_id: c.id })
const action = (handler) => Promise.resolve().then(handler).catch(report)
const valid = (c) => s.connected && !s.restoring && c === s.c
const windows = windowPicker(s, { call, render, modal, notify, switchModel, valid })
let paintedNav = ""
let painted,
  timer,
  refreshTimer,
  subagentPollTimer,
  mentionFetchTimer,
  searchPaletteTimer,
  loading = false,
  composing = false,
  paintAfterComposition = false,
  paintAfterSelection = false
const mentionFilesCache = new Map()
const mentionFilesInflight = new Set()
if (typeof document !== "undefined" && document.documentElement?.dataset) {
  document.documentElement.dataset.platform = s.setupAvailable ? "macos" : "other"
}

function hasActiveSelection() {
  const sel = globalThis.window?.getSelection?.()
  if (!sel || sel.isCollapsed || !sel.toString().trim()) return false
  const node = sel.anchorNode
  const el = node?.nodeType === 1 ? node : node?.parentElement
  return !!el?.closest?.(".threadCanvas, .dialog")
}

// At 1000 px and below the card covers the chat, so it only opens by hand.
let roomy = false, sideWidth = savedWidth(localStorage) || 254
function overviewRoom() {
  const width = window.innerWidth || 0
  // A hidden sidebar returns at the width it had.
  sideWidth = $("#conversationSidebar")?.offsetWidth || sideWidth
  return width > 1000 ? width - (s.connected && !s.collapsed ? sideWidth : 0) : 0
}
function resized() {
  syncPreviewHost()
  if (s.connected && !popoutPanel && overviewRoom() >= ROOM !== roomy) renderSoft()
}

const rail = attachQuestionRail(app, { chat: () => s.c, still: () => reduceTextMotion.matches || s.c.running || textReveal.busy(),
  show() { s.c.showEarlier = s.c.showAllMessages = true; render() } })
function renderSoft() {
  if (hasActiveSelection()) {
    paintAfterSelection = true
    return
  }
  render()
}

const reduceTextMotion = matchMedia("(prefers-reduced-motion: reduce)")
const textReveal = createTextReveal({
  frame: callback => requestAnimationFrame(callback), cancel: id => cancelAnimationFrame(id),
  now: () => performance.now(),
  enabled: () => !reduceTextMotion.matches && !document.hidden && s.connected && !s.restoring && !s.page,
  paused: () => hasActiveSelection() || composing,
  paint(row, index, text) {
    const block = $('.threadCanvas [data-reveal="' + index + '"]')
    const scroll = $(".content")
    if (!block || !scroll) return
    const follow = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 72
    streamMarkdown(block, text, s.c)
    if (follow) scroll.scrollTop = scroll.scrollHeight
  },
  settled: renderSoft,
})
reduceTextMotion.addEventListener?.("change", renderSoft)
window.addEventListener("pagehide", () => textReveal.clear())
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { textReveal.clear(); renderSoft() }
})

const looks = createAppearance({
  root: document.documentElement, system: matchMedia("(prefers-color-scheme: light)"), mac: s.setupAvailable,
  invoke: (name, params) => window.__TAURI__.core.invoke(name, params),
  notify, redraw: () => { if (s.page === "appearance") render() },
})
s.appearance = looks.state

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
let activeUndo = null
function clearNotice() {
  clearTimeout(timer)
  activeUndo?.stop()
  activeUndo = null
  $("#toast")?.remove()
}
function undoable(text, undo) {
  clearNotice()
  const bar = activeUndo = undoBar(text, undo, () => {
    if (activeUndo === bar) activeUndo = null
  })
  document.body.append(bar.el)
}
function notify(text, delay = 4200) {
  clearNotice()
  const el = document.createElement("div")
  el.id = "toast"
  el.className = "notice"
  el.setAttribute("role", "status")
  el.textContent = text
  document.body.append(el)
  timer = setTimeout(() => el.remove(), delay)
}

function focusDialog() {
  const field = $(".dialog input") || $(".dialog button")
  field?.focus()
}
function modal(title, content, options = {}) {
  s.modal = { title, content, ...options }
  s.menu = ""
  render()
  if (!composing) focusDialog()
  return s.modal
}
function close() {
  clearTimeout(subagentPollTimer)
  clearTimeout(searchPaletteTimer)
  if (s.modal?.naming && s.modal.first && !s.displayName) {
    try { saveName(s.profileKey, "", localStorage) } catch (error) { notify(error.message) }
  }
  const returnToUsage = s.modal?.accountPanel
  const returnToNotes = s.modal?.releaseNotes && s.page === "versions"
  const returnToReview = s.modal?.tools === "review" && s.modal.reviewOrigin
  const focus = { grouping: "grouping", models: "models", overview: "overviewMenu", projects: $(".draftLocation") ? "project" : "add" }[s.menu]
  s.menu = ""
  s.pick = null
  s.mentionPick = null
  s.modal = null
  render()
  if (returnToUsage) $('.top [data-action="search"]')?.focus({ preventScroll:true })
  else if (returnToReview && $(returnToReview)) $(returnToReview).focus({ preventScroll: true })
  else if (returnToNotes) $('[data-action="whatsNew"]')?.focus({ preventScroll: true })
  else if (focus) $('[data-action="' + focus + '"]')?.focus({ preventScroll: true })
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
  if (s.updating && s.page !== "versions")
    return '<div class="shade"><section role="dialog" aria-modal="true" aria-label="Updating" class="dialog updateDialog">' +
      updateProgress(s) + "</section></div>"
  const m = s.modal
  if (!m) return ""
  if (m.accountPanel) return usagePopup(s)
  return (
    '<div class="shade"><section role="dialog" aria-modal="true" aria-label="' +
    esc(m.title) +
    '" class="dialog scroll ' +
    (m.inspectDag ? "dagInspector" : m.sharing ? "shareDialog" : m.wide ? "palette" : "") +
    '"><div class="row dialogTitle"><h2 class="clip">' +
    esc(m.title) +
    "</h2>" +
    ic("close", "x", "Close", "end") +
    "</div>" +
    (m.inspectDag ? dagInspector(s.c.tasks.dag, m.nodeId) : m.attention ? attentionPanel(s) :
      m.subagentInspect ? subagentModalBody(m, s.c) :
      m.timeline ? persistentDetails(s.c.tasks.persistent) :
      m.historyItems ? commandHistory(m.historyItems, m.historyQuery) :
      m.tools ? m.content + toolInspector(s.c, m.tools) : m.content) +
    "</section></div>"
  )
}

let saveFailed = false
function saveTabs() {
  if (s.restoring || s.offline || !s.connected) return
  const failed = rememberTabs(s, localStorage) === false
  if (failed && !saveFailed)
    notify("Desktop could not save tabs and drafts. Copy unsent text before quitting.", 8500)
  saveFailed = failed
}

let dockTimer = null
function scheduleDock() {
  clearTimeout(dockTimer)
  // Do not take the panel away from under the pointer or the keyboard focus.
  const wait = syncDock(s.c, !!$(".graphlayer:hover, .graphlayer :focus-visible"))
  if (wait) dockTimer = setTimeout(renderSoft, wait)
}

// Preserve scroll anchors, open tool disclosures and text selection across updates.
// Never replace a composer in the middle of IME composition.
function render() {
  textReveal.context(s.c, s.epoch)
  if (painted && painted !== s.c) clearPrompt(painted)
  if (s.promptHints === false) clearPrompt(s.c)
  saveTabs()
  syncDictation(s)
  if (!s.connected || s.page !== "memory") s.memory = null
  if (composing) {
    paintAfterComposition = true
    return
  }
  paintAfterComposition = false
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
  const usageFocus = s.modal?.accountPanel && el?.closest?.(".usagePopup") && (el.id || el.dataset.action)
  const shareFocus = s.modal?.sharing && el?.closest?.(".shareDialog") && el.dataset.action
  const notesFocus = s.modal?.releaseNotes && el?.closest?.(".dialog")
  const closedDefault = painted === s.c && s.modal && [...document.querySelectorAll(
    '.dialog details[data-default-open][data-row]:not([open])',
  )].map(node => node.dataset.row)
  const pickerFocus = el?.closest?.(".modelPicker") && el instanceof HTMLButtonElement ? el.dataset.action : ""
  const shopFocus = el?.closest?.("#shopRoot") && el instanceof HTMLButtonElement ? el.dataset.action : ""
  const focus = id && (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)
  const sel = focus ? { start: el.selectionStart, end: el.selectionEnd } : null
  const old = $(".content")
  const bottom = painted !== s.c || !old || old.scrollHeight - old.clientHeight - old.scrollTop < 72
  const toolFocus = painted === s.c && el?.matches?.(".toolFlow summary, .workFold > summary") ? el.parentElement.dataset.row : ""
  const replyFocus = painted === s.c && el?.matches?.(".copyrow button") ? el.dataset.action : ""
  const opened =
    painted === s.c
      ? Array.from(document.querySelectorAll("details[open][data-row]"), (e) => ({
        key: e.dataset.row,
        visibleTool: e.matches(".toolStep") && !e.closest("details:not([open])"),
      }))
      : []
  const scroll = [
    "nav .scroll",
    "#draft",
    ".content",
    ".pop",
    ".modelRows",
    ".levelChoices",
    ".todoitems",
    ".layerList",
    ".graphlayer .graphScroll",
    ".dagInspector .graphScroll",
    ".dagInspector .dagInfo",
    ".dialog",
    ".sharePreview",
    ".historyList",
    "aside",
    ".newpanel",
    ".memoryPane",
    ".generalPane",
    ".appearancePane",
    ".settingsTabs",
    "#shopResults",
    ".shopPanel",
    ".routingCategories",
    ".routingDetails",
    ".subagentLog",
    ".tabStrip",
    ".wbBody",
    ".ovBody",
    ".wbCode",
    ".wbArtBody",
    ".wbRuleText",
    ".wbPrevLogList",
  ].map((key) => {
    const node = $(key)
    return [key, node?.scrollTop || 0, node?.scrollLeft || 0]
  })
  const fields = ["modelQuery", "query", "draft", "routePresetName", "displayName", "chatSearchInput", "subagentSteerInput", "rewindPrompt", "wbFileQuery", "wbCommentInput", "wbPreviewUrl", "wbControlSelector", "wbControlValue"].map((k) => [k, $("#" + k)?.value])
  const dockFocus = el?.closest?.(".graphlayer")
  const lookFocus = el?.closest(".appearancePane") ? el.dataset.action : ""
  const canvas = $(".art canvas")
  const wall = $(".stage > .wall-layer")
  const navigation = s.connected && !s.collapsed ? sidebar(s) : ""
  scheduleDock()
  const room = overviewRoom()
  const hadCard = !!$(".overviewCard")
  roomy = room >= ROOM
  if (!popoutPanel && syncOverview(s, room))
    action(() => activity(s.c))
  const content = body(s, false) + dialog()
  // Leave the navigation DOM and its scroll position intact while replies stream.
  // Reconcile #mainView incrementally so text selection, focus, open disclosures,
  // and mounted localhost preview iframes survive live updates without teardown.
  const main = $("#mainView")
  if (main && paintedNav === navigation) patchHtml(main, content)
  else {
    app.innerHTML = navigation + '<div id="mainView">' + content + "</div>"
    paintedNav = navigation
    // A rebuilt panel must continue its exit, not play it again.
    if (s.c.dock?.leave)
      for (const motion of $(".graphlayer.leaving")?.getAnimations?.() || [])
        motion.currentTime = Date.now() - (s.c.dock.leave - LEAVE)
  }
  // Play the entrance here. In CSS it would run again on every sidebar rebuild.
  if (!hadCard && !reduceTextMotion.matches)
    $(".overviewCard")?.animate?.([{ opacity: 0, transform: "translateX(10px)" }, { opacity: 1, transform: "none" }],
      { duration: 200, easing: "cubic-bezier(.2, 0, 0, 1)" })
  if (dockFocus && (s.c.dock?.leave || !dockOpen(s.c))) $("#draft")?.focus({ preventScroll: true })
  syncSidebarResize()
  rowMenu.sync()
  if (canvas && $(".art canvas")) $(".art canvas").replaceWith(canvas)
  const nextWall = $(".stage > .wall-layer")
  if (wall && nextWall && wall.className === nextWall.className) nextWall.replaceWith(wall)
  animateBrand()
  attachSnow(s.c.running, !!s.c.draft)
  syncPresence(s)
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
  for (const key of closedDefault || []) {
    const detail = $('.dialog details[data-default-open][data-row="' + key + '"]')
    if (detail) detail.open = false
  }
  for (const { key, visibleTool } of opened) {
    const detail = $('details[data-row="' + key + '"]')
    if (!detail) continue
    detail.open = true
    // A second call can wrap an already expanded single step in a new batch.
    for (let group = visibleTool && detail.parentElement?.closest(".previousSteps, .workFold"); group;
      group = group.parentElement?.closest(".previousSteps, .workFold")) group.open = true
  }
  if (toolFocus) {
    const detail = $('.toolFlow details[data-row="' + toolFocus + '"], .workFold[data-row="' + toolFocus + '"]')
    let closed = null
    for (let outer = detail?.parentElement.closest("details"); outer; outer = outer.parentElement.closest("details"))
      if (!outer.open) closed = outer
    const target = closed || detail || $('.toolFlow details[data-row="' + toolFocus.replace(/^group-/, "") + '"]')
    target?.querySelector("summary")?.focus({ preventScroll: true })
  }
  if (replyFocus) $('.copyrow [data-action="' + replyFocus + '"]')?.focus({ preventScroll: true })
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
  shopPainted(s)
  if (shopFocus && !document.activeElement?.closest?.("#shopRoot"))
    $('#shopRoot [data-action="' + shopFocus + '"]')?.focus({ preventScroll: true })
  if (lookFocus) $('.appearancePane [data-action="' + lookFocus + '"]')?.focus({preventScroll:true})
  if (usageFocus && s.modal?.accountPanel)
    $(usageFocus === "usageAccount" ? "#usageAccount" : '.usagePopup [data-action="' + usageFocus + '"]')?.focus({preventScroll:true})
  if (shareFocus && s.modal?.sharing)
    $('.shareDialog [data-action="' + shareFocus + '"]')?.focus({ preventScroll: true })
  if (notesFocus) $(el.matches("summary") ? ".releaseNotes summary" :
    el.closest(".releaseNotes") ? ".releaseNotes button" : ".dialog button")?.focus({ preventScroll: true })
  if (pickerFocus && s.menu === "models")
    $('.modelPicker [data-action="' + pickerFocus + '"]')?.focus({ preventScroll: true })
  if (dagFocus && s.modal?.inspectDag) {
    const button = [...document.querySelectorAll(".dagInspector button")].find(b =>
      b instanceof HTMLButtonElement && b.dataset.action === dagFocus)
    if (button instanceof HTMLButtonElement) button.focus({ preventScroll: true })
  }
  if (painted !== s.c && !s.page)
    $("nav .thread.sel")?.scrollIntoView?.({ block: "nearest" })
  painted = s.c
  if (bottom && $(".content")) $(".content").scrollTop = $(".content").scrollHeight
  mountMedia(s.connected ? s.c : null, s.modal?.image)
  if ($("#query") || $("#modelQuery")) filter()
  if (s.chatSearch?.open && !s.page) syncChatSearch()
  textReveal.wake()
  syncPreviewHost()
  rail.sync()
}
function fit() {
  const el = $("#draft")
  if (!el) return
  el.style.height = "auto"
  el.style.height = Math.min(el.scrollHeight, Math.min(200, innerHeight * 0.22)) + "px"
  const hint = !composing && !el.value && activePrompt(s)
  if (hint) el.setAttribute?.("aria-description", "Tab to insert, Escape to dismiss. " + hint)
  else el.removeAttribute?.("aria-description")
  syncDraftHighlight(el, composing ? "" : hint ? promptMarkup(hint) : highlightDraft(el.value, catalogFor(s)))
}

let wbGrepTimer = null
let wbGrepInflight = false
let wbGrepQueued = null
let fileSearchInflight = false
let fileSearchQueued = null
let draggingWorkbench = false
let previewReqSeq = 0

function previewHostEl() {
  return typeof document !== "undefined" ? document.getElementById?.("previewHost") || null : null
}

function previewFrameEl() {
  return typeof document !== "undefined" ? document.getElementById?.("wbPreviewFrame") || null : null
}

function prHoverEl() {
  return typeof document !== "undefined" ? document.getElementById?.("prHoverCard") || null : null
}

let prHoverTimer = null

function hidePrHoverCard() {
  clearTimeout(prHoverTimer)
  const card = prHoverEl()
  if (card) card.hidden = true
}

function showPrHoverCard(target) {
  const card = prHoverEl()
  if (!card || !target || s.modal) return
  const key = target.dataset?.prKey
  if (!key) return
  const pr = collectPullRequests(s.c).find(p => p.key === key)
  if (!pr) return
  const rect = target.getBoundingClientRect?.()
  if (!rect || (!rect.width && !rect.height)) return
  card.innerHTML = renderPrCard(pr)
  card.hidden = false
  const cardW = 320
  const cardH = Math.min(260, card.offsetHeight || 180)
  const vw = globalThis.innerWidth || 1280
  const vh = globalThis.innerHeight || 800
  const inAside = !!target.closest?.(".workbenchAside, .overviewCard")
  const left = inAside
    ? Math.max(12, rect.left - cardW - 12)
    : Math.max(12, Math.min(vw - cardW - 12, rect.left))
  const top = Math.max(12, Math.min(vh - cardH - 12, inAside ? rect.top - 12 : rect.bottom + 8))
  card.style.left = Math.round(left) + "px"
  card.style.top = Math.round(top) + "px"
}

function syncPreviewHost() {
  const host = previewHostEl()
  if (!host) return
  const p = s.preview
  const slot = $("#wbPreviewSlot")
  const visible = !!(
    s.connected &&
    !s.page &&
    s.drawer &&
    s.workbenchTab === "preview" &&
    p?.active &&
    p.proxyUrl &&
    slot
  )
  if (!visible) {
    host.hidden = true
    return
  }
  const rect = slot.getBoundingClientRect?.()
  if (!rect || rect.width < 20 || rect.height < 20) {
    host.hidden = true
    return
  }
  host.hidden = false
  host.style.left = Math.round(rect.left) + "px"
  host.style.top = Math.round(rect.top) + "px"
  host.style.width = Math.round(rect.width) + "px"
  host.style.height = Math.round(rect.height) + "px"
  host.classList.toggle("blocked", !!(s.modal || s.menu || draggingWorkbench))

  let frame = previewFrameEl()
  if (!frame) {
    frame = document.createElement("iframe")
    frame.id = "wbPreviewFrame"
    frame.className = "wbPreviewFrame"
    frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms")
    frame.setAttribute("referrerpolicy", "no-referrer")
    frame.title = "Localhost live preview"
    host.replaceChildren(frame)
  }
  if (frame.dataset.session !== String(p.sessionId)) {
    frame.dataset.session = String(p.sessionId)
    frame.src = p.proxyUrl
  }
  const preset = VIEWPORT_PRESETS.find(v => v.id === p.viewport) || VIEWPORT_PRESETS[0]
  if (preset.width > 0 && preset.height > 0) {
    const scale = Math.min(rect.width / preset.width, rect.height / preset.height, 1)
    frame.style.width = preset.width + "px"
    frame.style.height = preset.height + "px"
    frame.style.transform = "scale(" + scale.toFixed(4) + ")"
    frame.style.left = Math.max(0, Math.floor((rect.width - preset.width * scale) / 2)) + "px"
    frame.style.top = "0px"
  } else {
    frame.style.width = "100%"
    frame.style.height = "100%"
    frame.style.transform = ""
    frame.style.left = "0px"
    frame.style.top = "0px"
  }
}

function postToPreview(msg) {
  const p = s.preview
  const frame = previewFrameEl()
  if (!p?.active || !p.token || !p.proxyOrigin || !frame?.contentWindow) return false
  try {
    frame.contentWindow.postMessage({ ...msg, token: p.token }, p.proxyOrigin)
    return true
  } catch {
    return false
  }
}

async function startLocalPreview(rawUrl) {
  const normalized = normalizeLocalUrl(rawUrl)
  s.drawer = true
  s.workbenchTab = "preview"
  if (s.workbenchWidth < 440) {
    s.workbenchWidth = persistPanelWidth(480, localStorage)
  }
  if (!normalized) {
    s.preview.urlInput = String(rawUrl || "")
    s.preview.error = "Enter a local HTTP address (e.g. localhost:5173, 127.0.0.1:3000, or [::1]:8080)."
    render()
    return
  }
  const epoch = s.epoch
  s.preview.loading = true
  s.preview.error = ""
  s.preview.urlInput = normalized
  render()
  try {
    const res = await window.__TAURI__.core.invoke("desktop_preview_start", { url: normalized })
    if (epoch !== s.epoch) return
    if (!res?.ok || !res.proxyUrl || !res.token) throw Error("Preview proxy failed to start.")
    const prevViewport = s.preview.viewport || "fit"
    s.preview = {
      ...createPreviewState(),
      active: true,
      urlInput: res.targetUrl || normalized,
      proxyOrigin: res.proxyOrigin,
      proxyUrl: res.proxyUrl,
      targetOrigin: res.targetOrigin,
      targetUrl: res.targetUrl || normalized,
      currentUrl: res.targetUrl || normalized,
      token: res.token,
      sessionId: Number(res.sessionId) || Date.now(),
      viewport: prevViewport,
    }
  } catch (err) {
    if (epoch !== s.epoch) return
    s.preview.error = err?.message || String(err)
  } finally {
    if (epoch === s.epoch) {
      s.preview.loading = false
      render()
    }
  }
}

async function stopLocalPreview(silent = false) {
  const frame = previewFrameEl()
  if (frame) {
    frame.dataset.session = ""
    frame.src = "about:blank"
  }
  const host = previewHostEl()
  if (host) host.hidden = true
  const wasActive = !!s.preview?.active
  s.preview = createPreviewState()
  if (wasActive && window.__TAURI__?.core?.invoke) {
    try { await window.__TAURI__.core.invoke("desktop_preview_stop") } catch { /* ignore */ }
  }
  if (!silent) render()
}

function resetWorkbench() {
  clearTimeout(wbGrepTimer)
  void stopLocalPreview(true)
  const wb = s.workbench
  wb.files = []
  wb.filesKey = ""
  wb.filesLoading = false
  wb.filesLoadingKey = ""
  wb.filesError = ""
  wb.grepMatches = []
  wb.grepTruncated = false
  wb.fileView = null
  wb.lineSel = null
  wb.artifactId = ""
  wb.commentDraft = null
  wb.rulesDocs = []
  wb.rulesKey = ""
  wb.rulesLoading = false
  wb.ruleDocKey = ""
}

async function loadWorkbenchFiles(force = false) {
  const c = s.c
  const wb = s.workbench
  if (!s.connected || s.offline) return
  const target = c.id ? { session_id: c.id } : projectArgs(c)
  const key = (s.profileKey || s.profile) + "::" + (c.id || target?.cwd || "")
  if (!force && wb.filesLoading && wb.filesLoadingKey === key) return
  if (!force && wb.filesKey === key && wb.files.length) return
  if (!c.id && target?.project !== "folder") {
    wb.files = []
    wb.filesKey = key
    wb.filesLoadingKey = ""
    wb.filesError = ""
    render()
    return
  }
  const epoch = s.epoch
  wb.filesLoading = true
  wb.filesLoadingKey = key
  wb.filesError = ""
  render()
  try {
    const res = await call(c, "workspace.files", { ...target, query: "" })
    if (epoch !== s.epoch) return
    wb.files = res.files || []
    wb.filesKey = key
  } catch (err) {
    if (epoch !== s.epoch) return
    wb.files = []
    wb.filesError = err?.message || "Could not list workspace files."
  } finally {
    if (epoch === s.epoch) {
      wb.filesLoading = false
      wb.filesLoadingKey = ""
      render()
    }
  }
}

async function runWorkbenchGrep(query) {
  const c = s.c
  const wb = s.workbench
  if (!s.connected || s.offline) return
  const needle = String(query || "").trim()
  if (needle.length < 2) {
    wbGrepQueued = null
    wb.grepMatches = []
    wb.grepTruncated = false
    render()
    return
  }
  if (wbGrepInflight) {
    wbGrepQueued = needle
    return
  }
  const target = c.id ? { session_id: c.id } : projectArgs(c)
  if (!c.id && target?.project !== "folder") return
  const epoch = s.epoch
  wbGrepInflight = true
  wb.filesLoading = true
  wb.filesError = ""
  render()
  try {
    const res = await call(c, "workspace.grep", { ...target, query: needle })
    if (epoch !== s.epoch || wb.fileQuery.trim() !== needle) return
    wb.grepMatches = res.matches || []
    wb.grepTruncated = !!res.truncated
  } catch (err) {
    if (epoch !== s.epoch) return
    wb.grepMatches = []
    wb.filesError = err?.message || "Workspace search unavailable."
  } finally {
    wbGrepInflight = false
    const next = wbGrepQueued
    wbGrepQueued = null
    if (epoch === s.epoch) {
      wb.filesLoading = false
      render()
      if (next && next !== needle && wb.fileMode === "grep" && wb.fileQuery.trim() === next) {
        void runWorkbenchGrep(next)
      }
    }
  }
}

async function openWorkbenchFile(path, highlightLine = 0) {
  const c = s.c
  const wb = s.workbench
  const target = c.id ? { session_id: c.id } : projectArgs(c)
  const epoch = s.epoch
  wb.fileView = { path, loading: true }
  wb.lineSel = highlightLine > 0 ? { path, start: highlightLine, end: highlightLine } : null
  render()
  try {
    const res = await call(c, "workspace.preview", { ...target, path })
    if (epoch !== s.epoch || wb.fileView?.path !== path) return
    wb.fileView = { ...res, loading: false }
  } catch (err) {
    if (epoch !== s.epoch || wb.fileView?.path !== path) return
    wb.fileView = { path, loading: false, error: err?.message || "Could not preview this file." }
  }
  render()
}

async function loadWorkbenchRules(force = false) {
  const c = s.c
  const wb = s.workbench
  if (!s.connected || s.offline) return
  const target = c.id ? { session_id: c.id } : projectArgs(c) || {}
  const key = (s.profileKey || s.profile) + "::" + (c.id || target?.cwd || "")
  if (!force && wb.rulesKey === key && wb.rulesDocs.length) return
  const epoch = s.epoch
  wb.rulesLoading = true
  render()
  try {
    const res = await call(c, "workspace.rules", target)
    if (epoch !== s.epoch) return
    wb.rulesDocs = res.docs || []
    wb.rulesKey = key
  } catch {
    if (epoch !== s.epoch) return
    wb.rulesDocs = []
  } finally {
    if (epoch === s.epoch) {
      wb.rulesLoading = false
      render()
    }
  }
}

function appendToDraft(snippet) {
  const c = s.c
  const sep = c.draft && !/\s$/.test(c.draft) ? " " : ""
  c.draft = (c.draft || "") + sep + snippet + " "
  render()
  const field = $("#draft")
  if (field) {
    field.focus({ preventScroll: true })
    field.selectionStart = field.selectionEnd = field.value.length
    fit()
    syncDraftHighlight(field, c.draft)
  }
}

function mentionSessionsList() {
  const shelf = conversationShelf(s)
  return (s.sessions || []).map(row => ({
    ...row,
    alias: shelf.get(row.id).alias || "",
  }))
}

function mentionCacheKey(c) {
  const folder = c.id ? (c.info?.cwd || c.id) : projectArgs(c)?.cwd || ""
  return (s.profileKey || s.profile) + "::" + folder
}

function refreshMentionMenu(el, mq, files, loading = false) {
  const items = mentionCandidates(mq.query, files, mentionSessionsList(), s.c.stored || s.c.id || "")
  s.mentionPick = { ...mq, items, index: 0, loading }
  s.menu = "mention"
  const popup = $("#popup")
  if (popup) popup.innerHTML = menu(s)
  if (items.length) el?.setAttribute?.("aria-activedescendant", "mention-0")
  else el?.removeAttribute?.("aria-activedescendant")
}

function pickCommand(el) {
  const end = el.selectionEnd ?? el.value.length
  const collapsed = !composing && (el.selectionStart ?? end) === end
  const next = collapsed ? suggestions(el.value, end, catalogFor(s)) : null
  if (next) {
    s.pick = next
    s.mentionPick = null
    s.menu = "slash"
    $("#popup").innerHTML = menu(s)
    el.setAttribute?.("aria-activedescendant", "invocation-0")
    return
  }
  const mq = collapsed && s.connected && !s.offline ? mentionQuery(el.value, end) : null
  if (mq) {
    s.pick = null
    const c = s.c
    const hasWorkspace = !!(c.id || projectArgs(c)?.project === "folder")
    const cacheKey = mentionCacheKey(c)
    const cached = mentionFilesCache.get(cacheKey)
    const fresh = cached && Date.now() - cached.at < 30000
    const initialFiles = fresh ? cached.files : (cached?.files || [])
    refreshMentionMenu(el, mq, initialFiles, hasWorkspace && !fresh)
    if (hasWorkspace && !fresh && !mentionFilesInflight.has(cacheKey)) {
      clearTimeout(mentionFetchTimer)
      const epoch = s.epoch
      mentionFetchTimer = setTimeout(() => action(async () => {
        if (epoch !== s.epoch || !valid(c) || s.menu !== "mention" || mentionFilesInflight.has(cacheKey)) return
        mentionFilesInflight.add(cacheKey)
        try {
          const res = await call(c, "workspace.files", { ...fileTarget(c), query: "" }).catch(() => null)
          if (epoch !== s.epoch || !valid(c) || !res) return
          const files = res.files || []
          mentionFilesCache.set(cacheKey, { files, at: Date.now() })
          const draftEl = $("#draft") || el
          if (s.menu === "mention" && draftEl) {
            const latest = mentionQuery(draftEl.value, draftEl.selectionEnd ?? draftEl.value.length)
            if (latest) refreshMentionMenu(draftEl, latest, files, false)
          }
        } finally {
          mentionFilesInflight.delete(cacheKey)
        }
      }), 140)
    }
    return
  }
  if (!s.pick && !s.mentionPick && !s.menu) return
  s.pick = null
  s.mentionPick = null
  s.menu = ""
  $("#popup").innerHTML = ""
  el.removeAttribute?.("aria-activedescendant")
}

function acceptSuggestion(index) {
  if (!s.pick?.items[index] || s.c.draft !== s.pick.text) return
  const { value, caret } = insertSuggestion(s.pick, index)
  s.pick = null
  edit(value, caret)
}

function acceptMention(index) {
  const result = insertMention(s.mentionPick, index)
  if (!result || s.c.draft !== s.mentionPick?.text) return
  s.mentionPick = null
  edit(result.value, result.caret)
}

function navigateSuggestions(event, key) {
  if (event.shiftKey || event.metaKey || event.ctrlKey || event.altKey) return false
  if (s.menu === "mention" && s.mentionPick?.items?.length) {
    const { items, index } = s.mentionPick
    if (["arrowup", "arrowdown"].includes(key)) {
      event.preventDefault()
      $("#mention-" + index)?.setAttribute("aria-selected", "false")
      s.mentionPick.index = (index + (key === "arrowdown" ? 1 : -1) + items.length) % items.length
      const id = "mention-" + s.mentionPick.index
      event.target.setAttribute?.("aria-activedescendant", id)
      const option = $("#" + id)
      option?.setAttribute("aria-selected", "true")
      option?.scrollIntoView({ block: "nearest" })
      return true
    }
    if (key === "tab" || key === "enter") {
      event.preventDefault()
      if (!event.repeat) acceptMention(index)
      return true
    }
    return false
  }
  if (s.menu !== "slash" || !s.pick) return false
  const { items, index, text, start, end, prefix } = s.pick
  if (["arrowup", "arrowdown"].includes(key)) {
    event.preventDefault()
    $("#invocation-" + index)?.setAttribute("aria-selected", "false")
    s.pick.index = (index + (key === "arrowdown" ? 1 : -1) + items.length) % items.length
    const id = "invocation-" + s.pick.index
    event.target.setAttribute?.("aria-activedescendant", id)
    const option = $("#" + id)
    option?.setAttribute("aria-selected", "true")
    option?.scrollIntoView({ block: "nearest" })
    return true
  }
  if (key !== "tab" && key !== "enter") return false
  const word = text.slice(start, end).toLowerCase()
  if (key === "enter" && word === prefix + items[index].name) return false
  event.preventDefault()
  if (!event.repeat) acceptSuggestion(index)
  return true
}

async function loadCatalog(c = null) {
  const epoch = s.epoch
  const owner = c || s
  const request = c ? call(c, "commands.catalog") : rpc("commands.catalog")
  owner.catalogRequest = request
  try {
    const data = await request
    if (epoch !== s.epoch || request !== owner.catalogRequest) return
    owner.catalog = commandCatalog(data)
    if (c && !valid(c)) return
    const el = $("#draft")
    if (el && (!s.menu || s.menu === "slash") && !composing) {
      fit()
      if (s.menu === "slash" || (el === document.activeElement && el.value)) pickCommand(el)
    }
    if (c?.messages.length) render()
  } catch {
    // An older gateway can still run the built-in OMH workflows.
  } finally {
    if (owner.catalogRequest === request) owner.catalogRequest = null
  }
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
  return !gatewayOpen() && s.connected && !s.page && document.hasFocus() && !document.hidden ? s.c.stored : ""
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
    if (c.readOnly || c.gap || listed.has(c.stored) || listed.has(c.id)) continue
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
  // The initial render already shows discovery while native listeners attach.
  if (s.busy !== "Finding Hermes" || s.error) {
    s.busy = "Finding Hermes"
    s.error = ""
    render()
  }
  s.missingRuntime = false
  try {
    s.env = await rpc("environment")
  } catch (error) {
    s.env = null
    if (!String(error?.message).startsWith("OMH was not found.")) throw error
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
let launchTimer, launchAttempt = 0
async function connect(offline = false) {
  if (loading) return
  clearTimeout(launchTimer)
  loading = true
  try {
    s.error = ""
    s.busy = offline ? "Opening local history…" : "Connecting to Hermes…"
    render()
    const current = await rpc(offline ? "offline" : "connect", { profile: s.profile })
    s.epoch++
    launchAttempt = 0
    modelCache.clear()
    s.connection = current
    s.offline = !!current.offline
    s.defaults = { model: current.model, provider: current.provider }
    const profile = s.env.profiles.find((p) => p.name === s.profile)
    s.billing = null
    s.profileKey = profile?.home || s.profile
    s.showReasoning = reasoningEnabled(s)
    s.restartRetry = null
    s.displayName = readName(s.profileKey, localStorage)
    s.updateChecked = 0
    s.updateAvailable = null
    s.updateChecking = false
    s.updateCheckError = ""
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
    s.doctor = null
    s.localModels = null
    s.skillEval = null
    s.proofread = null
    s.places = { tab: "board", loading: false, data: null, error: "" }
    s.page = ""
    s.drawer = !!popoutPanel
    if (popoutPanel && popoutPanel !== "dag") s.workbenchTab = popoutPanel
    s.catalog = builtins
    s.pick = null
    if (!s.offline) loadCatalog()
    s.nextPage = null
    s.c = conversation({ info: s.defaults, readOnly: s.offline })
    s.tabs = [s.c]
    reopenTabs(s, localStorage)
    if (!s.offline) loadDefaults()
    if (s.open.length) {
      const epoch = s.epoch
      s.restoring = true
      try {
        const failed = await restoreSessions(s, rpc, context, () => epoch === s.epoch)
        if (epoch !== s.epoch) return
        s.restoring = false
        syncSessions(s.sessions)
        if (failed) notify("Some conversations could not reopen. Select Reopen to retry.", 8000)
      } catch {
        if (epoch === s.epoch) onDisconnect()
      }
    } else action(refresh)
    if (!s.offline && !s.restoring) {
      prefetchModels(s.c)
      void checkForUpdates()
    }
  } catch (error) {
    if (offline || s.connected || !["starting", "offline", "timeout"].includes(error?.code)) throw error
    const epoch = s.epoch
    s.error = "Waiting for the local Hermes gateway. Desktop will retry automatically."
    const scheduleLaunchRetry = () => {
      clearTimeout(launchTimer)
      launchTimer = setTimeout(() => {
        if (s.epoch !== epoch || s.connected) return
        if (s.modal) return scheduleLaunchRetry()
        action(() => connect())
      }, retryDelay(++launchAttempt))
    }
    scheduleLaunchRetry()
  } finally {
    loading = false
    s.busy = ""
    render()
    if (announceRelease && showRelease(s, localStorage, modal, true)) announceRelease = false
    else if (!announceRelease && s.connected && !s.offline && !s.restoring && !s.error && !s.page && !s.modal &&
        !s.menu && !s.open.length && !s.c.draft && !s.c.decisions.length && !s.sessions.some(row => row.needs_you) &&
        s.displayName === null) editName(s, modal, true)
    else if (!s.modal) $("#draft")?.focus()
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
    if (loading || allChats(s).some(activeChat))
      throw Error("Finish the active turns and decisions before switching profiles.")
    const epoch = s.epoch
    await leave()
    if (epoch !== s.epoch || loading || allChats(s).some(activeChat))
      throw Error("The current work changed. Review the profile switch again.")
  }
  s.epoch++
  s.billing = null
  modelCache.clear()
  mentionFilesCache.clear()
  clearTimeout(retryTimer)
  clearTimeout(launchTimer)
  clearTimeout(subagentPollTimer)
  clearTimeout(mentionFetchTimer)
  clearTimeout(searchPaletteTimer)
  s.restoring = false
  s.connected = false
  s.memory = null
  s.routing = null
  s.doctor = null
  s.localModels = null
  s.skillEval = null
  s.proofread = null
  s.places = { tab: "board", loading: false, data: null, error: "" }
  s.profile = profile
  s.setupOpened = ""
  s.error = ""
  s.modal = null
  s.menu = ""
  s.pick = null
  s.mentionPick = null
  s.chatSearch = { open: false, query: "", index: 0, total: 0 }
  resetWorkbench()
  const chats = allChats(s)
  for (const chat of chats) clearTimeout(chat.activityTimer)
  const grants = chats.flatMap(c => c.files)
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
  s.projectChoices = projectFolders(s)
  if (s.page || s.c.readOnly) return modal("Project", projectMenu(s))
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
      restoreReplies(s, next)
      recoverHistory(next)
      s.open.push(next)
      if (!readOnly) context(next)
    } else if (next.id && !next.readOnly) {
      if (!next.catalog && !next.catalogRequest) loadCatalog(next)
      action(async () => {
        next.tasks = await call(next, "tasks.get")
        if (valid(next)) render()
      })
    }
    if (closing >= 0) releaseFiles(s, removeTab(s, closing))
    else showChat(s, next, append)
    s.chatSearch = { open: false, query: "", index: 0, total: 0 }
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
  if (session && !s.page && ref(s, session) === s.c && s.inbox?.unread(session.id)) s.inbox.read(session.id)
  if (session) return moveTo(ref(s, session), append, session)
}

const sidebarBlocked = () => !s.connected || s.restoring || s.updating || s.restarting || s.busy || loading
const forkConversation = (session, source) => requestFork(s, session, {
  title, ref, confirmAction, activate, call, laterRefresh, notify, blocked: sidebarBlocked,
}, source)
async function renameSession(selected, newTitle) {
  const epoch = s.epoch
  const cleanTitle = String(newTitle || "").trim().slice(0, 160)
  if (!cleanTitle || !selected?.id) return
  try {
    await rpc("session.title", { session_id: selected.id, title: cleanTitle })
    if (epoch !== s.epoch) return
    selected.title = cleanTitle
    const live = ref(s, selected)
    if (live) live.title = cleanTitle
    conversationShelf(s).set(selected.id, { alias: "" })
    render()
    notify("Conversation renamed")
    laterRefresh()
  } catch {
    if (epoch !== s.epoch) return
    const saved = conversationShelf(s).set(selected.id, { alias: cleanTitle })
    render()
    notify(saved ? "Saved as local sidebar name" : "This sidebar change will last until you close the app.")
  }
}

function deleteSession(selected) {
  if (!selected?.id || s.offline) return
  const shelf = conversationShelf(s)
  const label = shelf.get(selected.id).alias || ref(s, selected)?.title || title(selected)
  const epoch = s.epoch
  return confirmAction(
    "Delete this conversation?",
    'Permanently delete "' + label + '" from Hermes? This cannot be undone.',
    "Delete",
    async () => {
      if (epoch !== s.epoch) return
      await rpc("session.delete", { session_id: selected.id, confirmed: true })
      if (epoch !== s.epoch) return
      if (forgetReplies(s, selected.id) === false) notify("Desktop could not clear local reply details.")
      const matching = s.open.filter(chat => chat.stored === selected.id || chat.id === selected.id)
      const grants = matching.flatMap(chat => chat.files || [])
      s.open = s.open.filter(chat => !matching.includes(chat))
      s.tabs = s.tabs.filter(chat => !matching.includes(chat))
      s.closedTabs = s.closedTabs.filter(chat => !matching.includes(chat))
      if (!s.tabs.length) {
        s.c = newChat(s, false)
        s.tabs = [s.c]
      } else if (!s.tabs.includes(s.c)) {
        s.c = s.tabs[0]
      }
      s.sessions = s.sessions.filter(row => row.id !== selected.id)
      shelf.set(selected.id, { alias: "", archived: false, pinned: false, section: "" })
      s.inbox?.read(selected.id)
      releaseFiles(s, grants)
      render()
      notify("Conversation deleted")
      laterRefresh()
    },
  )
}

const rowMenu = conversationMenu(s, {
  title, ref, render, notify, undoable, action, blocked: sidebarBlocked,
  share: (session, copyOnly) => shareConversation(s, session, { modal, render, rpc, notify, copyOnly }),
  fork: forkConversation,
  renameSession,
  deleteSession,
})

function closeWindow() {
  const quit = () => window.__TAURI__.core.invoke("desktop_close_window")
  if (s.connected && allChats(s).some(c => hasDraft(c) || c.running || c.decisions.length || c.pasting))
    return confirmAction("Close the window?", s.saveDrafts && !saveFailed
      ? "Keep saved text drafts. File attachments will be discarded and active work may be interrupted."
      : "Unsent drafts will be discarded and active work may be interrupted.", "Close window", quit)
  return quit()
}

function closeTab(index = s.tabs.indexOf(s.c)) {
  // A pending tab switch owns the indices passed to moveTo until leave settles.
  if (loading && s.connected) return
  if (!s.connected || s.tabs.length <= 1) return closeWindow()
  if (s.tabs[index] !== s.c) {
    releaseFiles(s, removeTab(s, index))
    return render()
  }
  return moveTo(s.tabs[index + 1] || s.tabs[index - 1], false, null, index)
}

function context(c) {
  const epoch = s.epoch
  loadCatalog(c)
  call(c, "approval.pending")
    .then((data) => {
      if (epoch !== s.epoch) return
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

let retryTimer, reconnecting, retries = 0, lastProbe = Date.now(), probing = false
function suspend() {
  s.epoch++
  s.billing = null
  s.restoring = true
  s.menu = ""
  s.modal = null
  s.drawer = false
  s.busy = ""
  s.models = null
  s.pick = null
  s.mentionPick = null
  s.listing = null
  clearTimeout(subagentPollTimer)
  clearTimeout(mentionFetchTimer)
  clearTimeout(searchPaletteTimer)
  for (const c of allChats(s)) {
    c.pending = false
    delete c.submittedDraft
    c.pasting = false
    clearTimeout(c.activityTimer)
    c.activityTimer = null
    if (c.decisions.length) c.restoreDecisions = true
    c.decisions = []
  }
  modelCache.clear()
  clearTimeout(refreshTimer)
  disconnect()
  render()
}
function onDisconnect() {
  if (!s.connected) return
  suspend()
  if (!s.updating && !reconnecting) scheduleRecovery()
}
function scheduleRecovery() {
  clearTimeout(retryTimer)
  retryTimer = setTimeout(() => recover(), retryDelay(retries++))
}
function recover(restart = false) {
  if (reconnecting || s.updating || !s.connected) return reconnecting
  clearTimeout(retryTimer)
  if (!s.restoring) suspend()
  const epoch = s.epoch
  const current = () => epoch === s.epoch && s.connected
  s.restoreError = ""
  render()
  reconnecting = (async () => {
    try {
      if (restart) await window.__TAURI__.core.invoke("desktop_reconnect")
      if (!current()) return
      const env = await rpc("environment")
      if (!current()) return
      const profile = env.profiles.find(p => p.name === s.profile)
      if (!profile || (profile.home || profile.name) !== s.profileKey)
        throw Error("The selected profile has moved. Reopen the app to choose a profile.")
      s.env = env
      const connected = s.offline ? await rpc("offline", { profile: s.profile }) :
        await rpc("connect", { profile: s.profile, recovering: true })
      if (!current()) return
      s.connection = connected
      s.defaults = { model: connected.model, provider: connected.provider }
      if (s.offline) {
        // Offline handles belong exclusively to the previous local inventory.
        s.open = []
        s.closedTabs = []
        s.c = conversation({ info: s.defaults, readOnly: true })
        s.tabs = [s.c]
      }
      const failed = await restoreSessions(s, rpc, context, current)
      if (!current()) return
      s.restoring = false
      retries = 0
      lastProbe = Date.now()
      syncSessions(s.sessions)
      if (s.page === "providerUsage") void loadUsage(s, {rpc, render})
      if (s.page === "shop") action(() => shopAction("shop", "", s, shopTools))
      if (!s.offline) {
        loadCatalog()
        loadDefaults()
        prefetchModels(s.c)
        if (s.c.id && s.tabs.some(c => !c.id && c.nextModel)) prefetchModels({ id: undefined })
      }
      if (failed) notify("Some conversations could not reopen. Select Reopen to retry.", 8000)
      else if (!restart) notify("Reconnected to Hermes. No messages were resent.")
    } catch (error) {
      if (current()) {
        s.restoreError = String(error?.message || error)
      }
    } finally {
      reconnecting = null
      // A disconnect can invalidate this attempt during a native restart.
      // Schedule once after ownership is released, even on stale-epoch exits.
      if (s.connected && s.restoring && !s.updating) scheduleRecovery()
      render()
    }
  })()
  return reconnecting
}
function loadDefaults() {
  const epoch = s.epoch
  rpc("session.defaults").then((defaults) => {
    if (epoch !== s.epoch || !s.connected) return
    s.defaults = { ...s.defaults, ...defaults }
    for (const c of allChats(s))
      if (c && !c.id) c.info = { ...defaults, ...c.info }
    render()
  }).catch(() => {}) // Older gateways may have no config read.
}

async function probe(force = false) {
  if (!s.connected || s.updating || s.offline || loading || document.hidden || probing || s.busy) return
  if (s.restoring) return recover()
  if (!force && Date.now() - lastProbe < 30000) return
  probing = true
  lastProbe = Date.now()
  const epoch = s.epoch
  try {
    const list = await rpc("session.list")
    if (epoch !== s.epoch) return
    const rows = list.sessions || []
    const byId = new Map(rows.map(row => [row.id, row]))
    const c = s.open.find(c => {
      const row = byId.get(c.stored)
      return c.running && row && !row.active && !row.running
    })
    if (c) {
      const info = await call(c, "session.info")
      if (epoch === s.epoch && info.running === false && c.running) return recover()
    }
    if (epoch === s.epoch && !s.listing) {
      syncSessions([...rows, ...s.sessions.filter(r => !byId.has(r.id))])
      renderSoft()
    }
  } catch {
    if (epoch === s.epoch) onDisconnect()
  } finally { probing = false }
}
function prefetchModels(c) {
  if (c.readOnly || c.gap || s.offline || s.restoring || !s.connected) return
  modelCache.load(c, false, () => call(c, "model.options", { refresh: false })).catch(() => {})
}
const queuePaint = paintQueue(render, c => {
  if (!valid(c) || s.page || !c.running) return false
  if (revealedText(c.messages.at(-1)) !== null) {
    const block = $('.threadCanvas [data-reveal="' + (c.messages.length - 1) + '"]')
    if (!block) return false
    block.previousElementSibling.textContent = c.messages.at(-1).text
    textReveal.wake()
    return true
  }
  const block = $(".threadCanvas .answer.streaming .prose")
  const row = c.messages.at(-1)
  const scroll = $(".content")
  if (!block || !row?.streaming || !scroll) return false
  const follow = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 72
  streamMarkdown(block, row.text, c)
  if (follow) scroll.scrollTop = scroll.scrollHeight
  return true
})
function event(name, p) {
  if (name === "disconnected" || name === "gateway.disconnected") return onDisconnect()
  if (s.restoring && !reconnecting && !loading) return
  if (name === "notification.show" || (name === "error" && !p.session_id))
    return notify(p.message || p.text || "Hermes reported an error.")
  if (name === "skills.changed") {
    loadCatalog()
    // Invalidate old lookups too. Only the visible composer needs a fresh
    // per-session catalog. Other chats refresh when activated.
    for (const chat of s.open) {
      chat.catalog = null
      chat.catalogRequest = null
    }
    if (s.c.id && !s.c.readOnly && !s.c.gap) loadCatalog(s.c)
    return
  }
  if (name === "sessions.changed") return laterRefresh()
  if (name === "cron.changed" && s.page === "automations") return action(() => automations())
  if (name === "plugin.omh.kanban.changed") {
    if (s.page === "places") return action(() => loadPlaces(true))
    return
  }
  if (name === "plugin.omh.dag.changed") {
    if (s.page === "places") action(() => loadPlaces(true))
    const target = s.open.find(t => !t.readOnly && (t.id === p.session_id || t.stored === p.session_id)) || (!s.c.readOnly && s.c.id ? s.c : null)
    if (target) {
      call(target, "tasks.get").then(data => {
        if (!s.open.includes(target)) return
        target.tasks = { ...target.tasks, ...data }
        render()
      }).catch(() => {})
    }
    return
  }
  const c = s.open.find((t) => t.id === p.session_id && !t.readOnly)
  if (!c) return
  if (name === "request.cancel") {
    for (const id of p.request_ids || [p.id || p.request_id])
      observe(c, "decision.resolved", { request_id: id })
    return render()
  }
  if (name === "session.info" && p.stored_session_id) c.stored = p.stored_session_id
  if (name === "session.replay_gap") {
    observe(c, name, p)
    render()
    const epoch = s.epoch
    Promise.all([call(c, "session.history"), call(c, "session.info")])
      .then(([snapshot, info]) => {
        if (epoch !== s.epoch || !s.open.includes(c)) return
        c.messages = conversation({ history: snapshot.history }).messages
        restoreReplies(s, c)
        c.info = { ...c.info, ...info }
        c.running = !!info.running
        c.gap = false
        render()
      })
      .catch(() => {
        if (epoch === s.epoch) onDisconnect()
      })
    return
  }
  if (name.startsWith("subagent.") || name.startsWith("process.")) {
    if (name === "subagent.start" && s.followAgents && valid(c) && !s.page && !s.modal && !s.menu)
      s.drawer = true
    if (s.drawer && valid(c) && !c.activityTimer)
      c.activityTimer = setTimeout(() => {
        c.activityTimer = null
        if (s.drawer && valid(c)) activity(c)
      }, 650)
    if (name !== "subagent.start" && name !== "subagent.progress" && name !== "subagent.complete") return
  }
  const previousRow = c.messages.at(-1), previousText = previousRow?.text || ""
  if (!observe(c, name, p, s.showReasoning)) return
  if (name === "message.complete" && !p.unsaved && !p.replay && !p.replayed &&
      saveReply(s, c, c.messages.at(-1)) === false)
    notify("Desktop could not save local reply details.")
  if (valid(c) && ["message.delta", "message.interim", "message.complete"].includes(name)) {
    textReveal.context(c, s.epoch)
    const row = c.messages.at(-1)
    textReveal.observe(c, row, c.messages.length - 1, !!(p.replay || p.replayed || c.timingLive === false),
      row === previousRow ? previousText : "")
  }
  if (name === "message.complete") offerPrompt(s, c, p)
  else if (["message.start", "error", "decision", "tasks.updated"].includes(name)) clearPrompt(c)
  if (name === "decision") {
    if (document.hidden || (typeof document.hasFocus === "function" && !document.hasFocus()))
      window.__TAURI__?.core?.invoke("desktop_attention", { critical: true }).catch?.(() => {})
    return render()
  }
  if (name === "decision.resolved") return render()
  if (name === "message.delta" && !valid(c)) return
  if (["message.complete", "error", "btw.complete", "background.complete"].includes(name))
    s.inbox.complete(c.stored, visibleChat() === c.stored)
  if (name === "message.complete" || name === "error") {
    const completedRow = c.messages.at(-1)
    if ((document.hidden || (typeof document.hasFocus === "function" && !document.hasFocus())) &&
        (name === "error" || (completedRow?.telemetry?.elapsedMs || 0) >= 3000)) {
      window.__TAURI__?.core?.invoke("desktop_attention", { critical: false }).catch?.(() => {})
    }
    const failed = name === "error" || !!p.error || ["interrupted", "cancelled", "canceled"].includes(p.status)
    if (failed && c.queue?.length) {
      c.queuePaused = true
    } else if (!failed && c.queue?.length && !c.queuePaused && !c.decisions.length && !c.gap && !s.restoring &&
        !c.pending && valid(c) && !s.page && !s.modal && c.tasks.persistent?.status !== "running") {
      const next = c.queue[0]
      if (next) {
        const queuedEpoch = s.epoch
        setTimeout(() => {
          if (queuedEpoch === s.epoch && valid(c) && !c.running && !c.pending && !c.gap && !s.page && !s.modal) {
            if (c.queue?.[0] === next && !c.queuePaused) action(() => sendQueued(c, 0))
          }
        }, 40)
      }
    }
    saveTabs()
    laterRefresh()
    const epoch = s.epoch
    call(c, "session.info")
      .then((info) => {
        if (epoch !== s.epoch) return
        trackCompression(c, info.usage)
        c.info = { ...c.info, ...info }
        if (valid(c)) renderSoft()
      })
      .catch(() => {})
    if (s.drawer && valid(c)) activity(c)
  }
  queuePaint(name === "message.delta" ? c : null)
}

const activityReads = new WeakMap()
async function activity(c) {
  if (!c.id || c.readOnly || !s.drawer || !valid(c)) return
  const epoch = s.epoch, handle = c.id
  const active = activityReads.get(c)
  if (active?.epoch === epoch && active.handle === handle) {
    active.again = true
    return
  }
  const read = { epoch, handle, again: false }
  activityReads.set(c, read)
  const [agents, jobs] = await Promise.allSettled([call(c, "subagent.list"), call(c, "process.list")])
  if (activityReads.get(c) !== read) return
  activityReads.delete(c)
  if (epoch !== s.epoch || handle !== c.id || !valid(c) || !s.drawer) return
  for (const [key, res] of Object.entries({ agents, jobs })) {
    if (res.status !== "fulfilled") continue
    const list = res.value
    const rows = [list, list.subagents, list.agents, list.processes, list.items, list.jobs].find(
      Array.isArray,
    )
    if (rows) c[key] = rows
  }
  render()
  if (read.again) void activity(c)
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

async function loadPlaces(force = false) {
  if (s.offline || !s.connected) return
  if (!force && s.places?.data) return render()
  const epoch = s.epoch
  s.places = { ...(s.places || { tab: "board" }), loading: true, error: "" }
  render()
  try {
    const data = await rpc("places.snapshot", { limit: 40 })
    if (s.epoch !== epoch) return
    s.places = { ...(s.places || { tab: "board" }), loading: false, data, error: "" }
  } catch (err) {
    if (s.epoch !== epoch) return
    s.places = { ...(s.places || { tab: "board" }), loading: false, error: err?.message || "Could not load Places." }
  }
  render()
}

async function automations() {
  if (!s.page) await leave()
  s.page = "automations"
  s.items = null
  s.drawer = false
  s.modal = null
  render()
  try {
    const data = await rpc("cron.list")
    if (s.page === "automations") s.items = data.jobs || []
  } catch (e) {
    s.items = []
    throw e
  } finally {
    render()
  }
}

const shopTools = {
  render,
  invoke: (name, args) => window.__TAURI__.core.invoke(name, args),
  // A provider's sign-in page belongs in a real browser, where the person is already signed in.
  openPage: async url => (await shopTools.invoke("desktop_open_link", {
    url, target: s.linkTarget === "aside" ? "aside" : "system",
  }))?.ok === true,
  draft: async line => {
    if (s.c.readOnly) await fresh()
    edit(s.c.draft?.trim() ? s.c.draft.trimEnd() + "\n" + line : line)
  },
}

function revealSelection() {
  const row = $(".modelRows .choice.sel:not([hidden])")
  const list = $(".modelRows")
  if (row && list) list.scrollTop = row.offsetTop - list.offsetTop - 4
  const effort = $('.levelChoices [aria-pressed="true"]')
  const levels = $(".levelChoices")
  if (effort && levels) levels.scrollTop = effort.offsetTop - levels.offsetTop - (levels.clientHeight - effort.offsetHeight) / 2
}
async function models(refresh = false) {
  const c = s.c
  if (c.readOnly) return
  s.menu = "models"
  s.modelPick = null
  s.modal = null
  s.page = ""
  const handle = c.id
  const epoch = s.epoch
  const cached = modelCache.peek(c)
  s.models = cached ? modelFamilies(cached.models || []) : null
  windows.inspect()
  render()
  $("#modelQuery")?.focus()
  revealSelection()
  const current = () => valid(c) && epoch === s.epoch && c.id === handle && s.menu === "models"
  try {
    const data = await modelCache.load(c, refresh, () => call(c, "model.options", { refresh }))
    if (!current() || cached === data || modelCache.peek(c) !== data) return
    s.models = modelFamilies(data.models || [])
    if (s.modelPick) s.modelPick = s.models.flatMap(row => row.variants)
      .find(row => sameRoute(row, s.modelPick)) || null
    if (!c.info.model && data.model) c.info = { ...c.info, model: data.model, provider: data.provider }
    windows.inspect()
    render()
    if (!s.modelPick) revealSelection()
  } catch (error) {
    if (!current()) return
    if (!s.models) { s.models = []; render() }
    throw error
  }
}
async function switchModel(choice, confirm = false, thenEffort = "", applied) {
  const c = s.c
  if (!choice || c.pending) return
  s.menu = ""
  if (!c.id) {
    stageRoute(c, choice)
    if (thenEffort) stageRoute(c, { effort: thenEffort })
    if (applied) await applied(choice)
    render()
    $("#draft")?.focus()
    return
  }
  s.busy = "Updating session model"
  render()
  try {
    if (await applyRoute(c, choice, confirm, thenEffort, applied)) {
      if (applied) await applied(choice)
      if (thenEffort) await applyRoute(c, { effort: thenEffort })
    }
  } finally {
    s.busy = ""
    render()
  }
}

async function applyRoute(c, choice, confirm = false, thenEffort = "", applied) {
  const result = await call(c, choice.effort ? "model.reasoning" : "model.switch", { ...choice, confirm })
  if (!valid(c)) return false
  if (result.confirm_required) {
    confirmAction("Confirm model switch", result.confirm_message, "Switch", () => valid(c) && switchModel(choice, true, thenEffort, applied))
    return false
  }
  if (choice.effort) c.nextEffort = null
  else c.nextModel = null
  if (result.info) c.info = { ...c.info, ...result.info }
  if (choice.model && !result.deferred) delete c.info.usage
  if (result.deferred) notify(thenEffort
    ? "Model change queued. Choose reasoning effort after the current turn."
    : "Model change pending. The current turn keeps its model.")
  else if (result.message) notify(result.message)
  return !result.deferred
}

async function submit(override, confirmed = false, showUser = false) {
  const c = s.c
  const epoch = s.epoch
  const raw = override ?? (c.draft.trim() || (c.files.length ? filePrompt : ""))
  if (s.updating || s.restoring || c.pasting || dictating() || !raw || c.pending || loading || c.readOnly || c.gap || s.busy || s.modal || s.page) return
  if (!c.id && !projectArgs(c)) return openProjects()
  if (c.decisions.length && !override) throw Error("Answer the pending request first.")
  clearPrompt(c)
  if (raw.includes("$") || raw.startsWith("/")) {
    const pending = c.catalogRequest || s.catalogRequest
    if (pending) {
      c.pending = true
      try { await pending.catch(() => {}) } finally { c.pending = false }
      if (epoch !== s.epoch || !valid(c) || (!override && raw !== c.draft.trim())) return render()
    }
  }
  const armed = c.tasks.persistent?.status === "armed"
  const resolved = invocation(raw, catalogFor(s))
  const text = armed && !resolved.text.startsWith("/") ? "/persistent start " + raw : resolved.text
  const task = /^\/(dag(?:-ulw)?|todos|persistent|agents)(?:\s|$)/i.test(text)
  const slash = text.startsWith("/")
  const btw = /^\/btw(?:\s|$)/i.test(text)
  const compress = /^\/compress(?:\s|$)/i.test(text)
  if (c.files.length && !override && (slash || c.running))
    throw Error("Attachments require a regular message on an idle session.")
  if (c.running && !slash && c.files.length) return
  if (!override && (text === "/todos" || text === "/dag")) {
    c.tab = text.slice(1)
    showTasks(c)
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
  if (method === "prompt.submit" && (!override || showUser) && s.displayName && c.nameSent !== s.displayName)
    params.display_name = s.displayName
  s.menu = ""
  s.pick = null
  s.mentionPick = null
  c.pending = true
  const entry = {
    role: "user", history: false,
    text: raw,
    images: [],
    documents: override ? [] : attachments.filter(path => !imagePath(path)).map(base),
  }
  const visible =
    (!override || showUser) && !btw && (!slash || resolved.skill || /^\/(dag|agents|dag-ulw|persistent start)\s+\S/.test(text))
  let ticket
  render()
  try {
    if (!c.id && (c.nextModel || (c.info.model && c.info.provider))) {
      // A cold provider catalog must not stall an ordinary first prompt.
      // An explicitly staged route still needs the gateway allowlist.
      const lookup = modelCache.load(c, false, () => rpc("model.options", { refresh: false }))
      const options = c.nextModel ? await lookup : await Promise.race([
        lookup.catch(() => null),
        new Promise(resolve => setTimeout(() => resolve(modelCache.peek(c)), 1200)),
      ])
      if (epoch !== s.epoch || !valid(c)) return
      if (!c.nextModel) c.nextModel = draftVariant(c.info, options, s.profileKey)
    }
    await ensure(c)
    if (epoch !== s.epoch || !valid(c)) throw Error("Return to the original conversation before submitting.")
    for (const route of [c.nextModel, c.nextEffort]) {
      if (route && !(await applyRoute(c, route))) return
    }
    if (c.nextYolo) {
      c.nextYolo = false
      await changeApproval(c, true)
      if (!valid(c) || !autoAccept(c)) throw Error("Check auto-accept before sending.")
    }
    if (epoch !== s.epoch || !valid(c)) return
    // Manual compression may only invalidate the prompt cache on the event
    // stream. Compare Hermes' own counters, even on a freshly resumed chat.
    if (compress && c.compressions == null && c.info.usage?.compressions == null) {
      const sample = await Promise.race([call(c, "session.usage").catch(() => null),
        new Promise(resolve => setTimeout(() => resolve(null), 1000))])
      if (epoch !== s.epoch || !valid(c)) return
      trackCompression(c, sample?.usage || sample)
    }
    // Only the submitted value belongs to the pending turn. Edits while
    // awaiting its receipt remain an independently recoverable draft.
    if (!override || confirmed) c.submittedDraft = draft
    if (visible) c.messages.push(entry)
    if (!c.running && visible && text !== "/dag status")
      ticket = beginPrompt(c, raw, !!attachments.length)
    render()
    const result = await call(c, method, params)
    if (epoch !== s.epoch) return
    if (steering && result.status === "rejected")
      throw Error("This turn has already ended. Send the message again.")
    if (result.error || result.success === false)
      throw Object.assign(Error(result.error?.message || result.message || textOf(result.error || "Hermes declined this action.")),
        { error: result.error, error_surface: result.error_surface, code: result.code })
    if (result.confirmation) {
      if (ticket && c.checkpoint === ticket) delete c.checkpoint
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
    if (params.display_name && result.name_context) {
      c.nameSent = params.display_name
      entry.context = result.name_context
    }
    admitPrompt(c, ticket, result, method)
    if (compress) {
      const handle = c.id
      call(c, "session.usage").then(sample => {
        if (epoch === s.epoch && c.id === handle && trackCompression(c, sample.usage || sample) && valid(c))
          render()
      }).catch(() => {})
    }
    if (!override || confirmed) rememberPrompt(c, raw, !!attachments.length)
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
        // A submitted task shows its own DAG. Do not reopen the previous work.
        if (result.submitted) c.collapsed = false
        else showTasks(c)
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
    if (epoch !== s.epoch) return
    if (visible && (!ticket || c.checkpoint === ticket)) c.messages = c.messages.filter((m) => m !== entry)
    failSubmission(c, ticket, error)
    throw error
  } finally {
    if (epoch === s.epoch) {
      c.pending = false
      delete c.submittedDraft
      render()
      if (!s.modal) $("#draft")?.focus()
    }
  }
}
function updateDraft(c) {
  const active = !!(c.draft || c.files.length)
  if (c.id && !s.restoring && c.drafting !== active && c.tasks.persistent) {
    c.drafting = active
    action(() => call(c, "tasks.draft", { active }))
  }
}
function filesAdded(paths) {
  const c = s.c
  if (!paths?.length) return
  if (gatewayOpen() || !s.connected || s.restoring || s.updating || s.page || s.modal || viewing() || c.readOnly || c.pending || c.gap || s.busy) {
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
  clearPrompt(c)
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
function highlightSnippet(text, query) {
  const safe = esc(text)
  const q = String(query || "").trim()
  if (!q) return safe
  const lower = text.toLowerCase()
  const idx = lower.indexOf(q.toLowerCase())
  if (idx < 0) return safe
  return esc(text.slice(0, idx)) + "<mark>" + esc(text.slice(idx, idx + q.length)) + "</mark>" + esc(text.slice(idx + q.length))
}

function searchPaletteMessages(value) {
  clearTimeout(searchPaletteTimer)
  const dialog = s.modal
  if (!dialog?.palette) return
  const query = value.trim()
  const box = $("#paletteSearchResults")
  if (!box) return
  if (query.length < 2 && /^[\x00-\x7f]*$/.test(query)) {
    dialog.searchResults = []
    dialog.searchQuery = ""
    box.innerHTML = ""
    return
  }
  const epoch = s.epoch
  searchPaletteTimer = setTimeout(() => action(async () => {
    if (epoch !== s.epoch || dialog !== s.modal) return
    const res = await rpc("session.search", { query, limit: 12 }).catch(() => null)
    if (epoch !== s.epoch || dialog !== s.modal || $("#query")?.value.trim() !== query) return
    const matches = res?.results || []
    dialog.searchResults = matches
    dialog.searchQuery = query
    const host = $("#paletteSearchResults")
    if (!host) return
    host.innerHTML = matches.length
      ? '<div class="section">' + caption("Messages") + matches.map((row, i) =>
          btn(
            "searchResult:" + i,
            icon("search") +
              '<span class="space clip">' +
              esc(row.title) +
              '<small class="clip searchSnippet">' + highlightSnippet(row.snippet || "", query) + "</small></span>",
            "wide listitem",
          ),
        ).join("") + "</div>"
      : ""
  }), 220)
}

function openChatSearch(initial = "") {
  if (!s.connected || s.page) return
  s.chatSearch = { open: true, query: initial, index: 0, total: 0 }
  s.menu = ""
  render()
  const input = $("#chatSearchInput")
  input?.focus()
  input?.select?.()
  syncChatSearch()
}

function syncChatSearch() {
  const countEl = $(".chatSearchCount")
  if (!s.chatSearch?.open) return
  const result = applyChatHighlights($(".threadCanvas"), s.chatSearch.query, s.chatSearch.index)
  s.chatSearch.total = result.total
  s.chatSearch.index = result.index
  if (countEl) {
    countEl.textContent = s.chatSearch.query ? (result.total ? (result.index + 1) + " / " + result.total : "0 / 0") : ""
  }
}

function closeChatSearch() {
  clearChatHighlights($(".threadCanvas"))
  s.chatSearch = { open: false, query: "", index: 0, total: 0 }
  render()
  $("#draft")?.focus()
}

async function sendQueued(c, index) {
  if (!valid(c) || c.pending || c.decisions.length || c.files.length || c.gap || c.readOnly) return
  const entry = c.queue?.[index]
  if (!entry) return
  // Keep ownership in the conversation across reconnects. A lost acknowledgement
  // must leave the item available for review and never trigger automatic replay.
  const epoch = s.epoch
  let accepted = false
  try {
    accepted = await submit(entry.text, false, true)
  } finally {
    if (accepted && epoch === s.epoch && c.queue?.[index] === entry) {
      removeQueued(c, index)
      c.queuePaused = false
    } else c.queuePaused = true
    if (valid(c)) render()
  }
}

function sendDraft(queueOnce = false) {
  const c = s.c
  if (c.running && !c.files.length && (queueOnce || s.queueFollowups && !c.draft.trimStart().startsWith("/")))
    return queueDraft()
  return submit()
}

function queueDraft() {
  const c = s.c
  if (!valid(c) || !c.running || c.pending || c.readOnly || c.gap || c.files.length) return
  const text = c.draft.trim()
  if (!text) return
  if (text.startsWith("/")) return notify("Slash commands cannot be queued while a turn is running.")
  if (!enqueuePrompt(c, text)) return notify("You can queue up to " + MAX_QUEUE + " follow-up prompts.")
  c.draft = ""
  s.menu = ""
  s.pick = null
  s.mentionPick = null
  updateDraft(c)
  render()
  $("#draft")?.focus()
}

async function refreshSubagentTail(m) {
  const c = s.c
  const epoch = s.epoch
  if (!m?.subagentInspect || !m.subagentId || !valid(c)) return
  try {
    const data = await call(c, "subagent.tail", { subagent_id: m.subagentId })
    if (epoch !== s.epoch || s.modal !== m || !valid(c)) return
    m.subagentTail = formatSubagentTail(data)
    m.subagentError = ""
    if (typeof data?.status === "string" && data.status) {
      m.subagent = { ...m.subagent, status: data.status }
      m.subagentLive = subagentActive(m.subagent)
    }
    if (data?.found === false) m.subagentLive = false
  } catch (error) {
    if (epoch !== s.epoch || s.modal !== m) return
    m.subagentError = error?.message || String(error)
  } finally {
    if (epoch === s.epoch && s.modal === m) {
      m.subagentLoading = false
      render()
      clearTimeout(subagentPollTimer)
      if (m.subagentLive && valid(c)) {
        subagentPollTimer = setTimeout(() => action(() => refreshSubagentTail(m)), 1500)
      }
    }
  }
}

function openSubagentModal(agent) {
  const id = subagentId(agent)
  if (!id || !s.c.id || s.c.readOnly) {
    return modal(agent.name || agent.title || "Subagent", details(agent), { wide: true })
  }
  const m = modal(agent.name || agent.title || id, "", {
    wide: true,
    subagentInspect: true,
    subagent: agent,
    subagentId: id,
    subagentLive: subagentActive(agent),
    subagentLoading: true,
    subagentTail: "",
    subagentError: "",
    subagentPending: false,
  })
  action(() => refreshSubagentTail(m))
}

function formatDiagnosticsText(info) {
  const lines = [
    "Oh-My-Hermes Desktop " + (info?.version || s.desktopVersion || ""),
    "Platform: " + [info?.os, info?.arch].filter(Boolean).join(" / "),
    "Profile: " + (s.profile || "default"),
    "Adapter: " + (info?.adapterRunning ? "running" : "stopped"),
    "OMH: " + (s.env?.version || "unknown") + " · Hermes: " + (s.env?.hermes_version || "unknown"),
    "",
    "--- Adapter log (" + (info?.logBytes || 0) + " bytes" + (info?.truncated ? ", last 32 KiB" : "") + ") ---",
    info?.log?.trim() || "(empty)",
  ]
  return lines.join("\n")
}

function palette(onlyCommands = false) {
  const rows = commands.filter(([key]) => {
    if (key === "commandHistory" && s.page) return false
    if (key === "share") return s.c.id && !s.page
    if (key === "reopenTab") return s.closedTabs.length
    if (key === "interrupt") return s.c.id && s.c.running && !s.c.readOnly
    return key !== "fork" || (s.c.id && !s.c.readOnly)
  })
  const actions = rows
    .map(([key, i, n, shortcut]) => item(key, i, n, "", shortcut ? "<kbd>" + shortcut + "</kbd>" : ""))
    .join("")
  const shelf = conversationShelf(s)
  const sessions = s.sessions.map((t, i) => {
    const { alias, section, archived } = shelf.get(t.id)
    const folder = t.project === "none" ? "No project" : t.cwd || t.source
    const meta = [archived && "Archived", section, alias && title(t), folder].filter(Boolean).join(" · ")
    return item("session:" + i, "chat", alias || title(t), meta)
  }).join("")
  const commandsList = catalogFor(s).list.map(({ name, description, skill }) => item("insert:" + name, skill ? "spark" : "term", "/" + name, description)).join("")
  // Rows stay on screen while the list refreshes, so an index must keep naming the same chat.
  const sessionIds = s.sessions.map(t => t.id)
  const searchSlot = '<div id="paletteSearchResults"></div>'
  if (s.offline) {
    const opened = finder("Search local history", [["Conversations", sessions]], { palette: true, searchResults: [], sessionIds })
    opened.content += searchSlot
    render()
    $("#query")?.focus()
    return
  }
  const opened = finder(onlyCommands ? "Find a command" : "Search conversations and actions", [
    ["Actions", actions],
    ["Conversations", onlyCommands ? "" : sessions],
    ["Commands", commandsList],
  ], { palette: !onlyCommands, searchResults: [], sessionIds })
  if (!onlyCommands) {
    opened.content += searchSlot
    render()
    $("#query")?.focus()
  }
}
let opening = false
async function openLink(raw, target) {
  if (opening) return
  const origin = s.modal, epoch = s.epoch, chat = s.c
  const current = () => s.epoch === epoch && chat === s.c && s.modal === origin
  opening = true
  try {
    const opened = await visitLink(raw, target, {
      notify, invoke: (name, args) => window.__TAURI__.core.invoke(name, args),
      choose: url => {
        if (current()) modal(url.host, linkMenu(url, s.setupAvailable), { url: raw.trim() })
      },
    })
    if (opened && origin && current()) close()
  } finally {
    opening = false
  }
}
function inspectTools(type, element) {
  const label = { review: "Review changes", terminal: "Terminal activity", browser: "Browser" }[type]
  const browser = type === "browser"
  const reviewOrigin = type === "review" && (element?.closest?.("aside") ? "aside " : ".reviewrow ") +
    '[data-action="review"]'
  modal(label, browser ? addressBar(s.linkTarget) + "<h3>Browser &amp; computer activity</h3>" : "",
    { wide: true, browser, tools: type, reviewOrigin })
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
        if (fileSearchInflight) {
          fileSearchQueued = { value, dialog, c }
          return
        }
        fileSearchInflight = true
        try {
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
        } finally {
          fileSearchInflight = false
          const next = fileSearchQueued
          fileSearchQueued = null
          if (next && next.dialog === s.modal && valid(next.c) && $("#query")?.value === next.value && next.value !== value) {
            searchWorkspace(next.value)
          }
        }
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
function edit(value, caret = value.length) {
  s.page = ""
  s.modal = null
  s.menu = ""
  markRead()
  clearPrompt(s.c)
  s.c.draft = value
  updateDraft(s.c)
  render()
  $("#draft")?.focus()
  $("#draft")?.setSelectionRange(caret, caret)
}
function stageRecall(c, text, attachments = false) {
  if (!valid(c) || !text || s.page || s.restoring || s.updating) return
  if (dictating() || !canRecall(c))
    return notify("Finish the active request and clear any staged files or approvals before restoring text.")
  const draft = c.draft
  if (draft === text) return close()
  const apply = () => {
    if (!valid(c) || !canRecall(c) || dictating() || c.draft !== draft || s.page) return
    delete c.recall
    edit(text)
    if (attachments) notify("Restored the text only. Add the files again before sending.")
  }
  if (draft.trim() && draft !== text)
    return confirmAction("Replace your draft?", "This replaces the current text without sending it.", "Replace", apply)
  apply()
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
async function act(element, shiftKey = false) {
  const raw = element.dataset.action
  const [key, idx] = raw.split(":")
  const c = s.c
  if (s.restoring && key === "retryConnection") return recover()
  if (key === "review" && (s.restoring || s.updating || s.restarting || s.busy || loading))
    return notify("File review will be available when Desktop finishes the current operation.")
  if (s.restoring || s.updating || s.restarting) return
  const m = s.modal
  if (
    c.pending &&
    ["session", "sessionTab", "tab", "tabNumber", "newTab", "closeTab", "reopenTab", "nextTab", "previousTab",
      "new", "profile", "project", "models", "automations", "places", "fork", "yolo", "openRequest",
      "settings", "routing", "memory", "general", "appearance", "agentWork", "workChat", "versions", "providerUsage", "shop", "mic"].includes(key)
  )
    return notify("Wait for Hermes to acknowledge this message.")
  if (["photo", "photosBack", "photosNext"].includes(key)) return photoAction(s, element, key)
  if (["videoExpand", "videoRetry"].includes(key)) return videoAction(s, element, key)
  if (key === "close") return close()
  if (m?.naming && (key === "saveName" || key === "clearName")) {
    const value = key === "clearName" ? "" : $("#displayName").value
    if (key === "saveName" && !value.trim()) return $("#displayName").focus()
    s.displayName = saveName(s.profileKey, value, localStorage)
    close()
    $('[data-action="editName"]')?.focus()
    return
  }
  if (key === "refreshUsage" && (m?.accountPanel || s.page === "providerUsage"))
    return loadUsage(s, {rpc, render}, true)
  if (key === "restartGateway") return toggleRestartGateway(s, render)
  if (key === "confirm" && m?.confirm) {
    close()
    return m.confirm()
  }
  if (s.busy || loading) return
  if (key === "share" && c.id && !s.page)
    return shareConversation(s, { id: c.stored || c.id, title: title(c) }, { modal, render, rpc, notify })
  if (m?.sharing && ["shareToggle", "shareLink", "shareMarkdown", "shareJson", "shareTitle", "shareRedact"].includes(key))
    return shareAction(s, key, idx, { render, notify })
  if (key === "computerStage" && !m) return computerStageAction(c, idx, render)
  if (key === "recallPrompt" || key === "copyHistory") {
    const entry = m?.historyItems?.[Number(idx)]
    if (m?.chat !== c || !entry?.text) return
    if (key === "copyHistory") {
      await navigator.clipboard.writeText(entry.text)
      return notify(entry.kind === "command" ? "Command copied." : "Prompt copied.")
    }
    if (entry.kind === "prompt") return stageRecall(c, entry.text, entry.attachments)
    return
  }
  if (key === "applyContext" && m?.windowEdit) return windows.save(m.windowEdit)
  if (["dagRetry", "dagPick", "dagConfirm", "dagCommands", "dagContinue", "dagResume",
      "dagPause", "dagResumeRun", "dagStopNode"].includes(key))
    return dagAction(s, key, idx, { call, modal, render, notify, confirmAction })
  if (key === "openAddress" && m?.browser) return openLink($("#webAddress")?.value, s.linkTarget)
  if (key === "openLocalPreview" && m?.browser) {
    const raw = $("#webAddress")?.value?.trim() || ""
    s.modal = null
    if (raw) return startLocalPreview(raw)
    s.drawer = true
    s.workbenchTab = "preview"
    return render()
  }
  if (key === "visit" && m?.url) {
    if (idx === "preview") {
      const target = m.url
      s.modal = null
      return startLocalPreview(target)
    }
    return openLink(m.url, idx)
  }
  if (key === "url") return openLink(element.dataset.url, s.linkTarget)
  if (m && key !== "file") s.modal = null
  if (!["models", "add", "project", "grouping", "model", "overviewMenu"].includes(key)) s.menu = ""
  if (key.startsWith("look-") && s.page === "appearance") return looks.change(key.slice(5), idx, element)
  if (key === "shop" || key.startsWith("shop-")) {
    if (!s.page) await leave()
    return shopAction(key, idx, s, shopTools)
  }
  if (key === "routing" || key.startsWith("route")) {
    if (s.offline) return
    if (key === "routing" && !s.page) await leave()
    return routingAction(s, key, idx, render)
  }
  if (key.startsWith("memory") && key !== "memory" && s.page === "memory")
    return memoryAction(s, key, idx, { rpc, render, notify })
  switch (key) {
    case "toggleEarlier": {
      const top = element.getBoundingClientRect().top
      c.showEarlier = !c.showEarlier
      render()
      const button = $('[data-action="toggleEarlier"]')
      const scroller = $(".content")
      if (button && scroller) {
        scroller.scrollTop += button.getBoundingClientRect().top - top
        button.focus({ preventScroll: true })
      }
      return
    }
    case "commandHistory":
      if (s.page) return
      return modal("Command history", "", { wide: true, chat: c, historyItems: historyEntries(c) })
    case "restorePrompt":
      return stageRecall(c, c.interruption?.text, c.interruption?.attachments)
    case "prepareCompress":
      if (c.interruption?.reason === "context") return stageRecall(c, "/compress")
      return
    case "dismissRecovery":
      delete c.interruption
      return render()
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
      return selectProject(c, { project: "folder", cwd: s.projectChoices[idx] })
    case "editName":
      return editName(s, modal)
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
          .join("") + nameSetting(s),
      )
    case "profile": {
      const profile = s.env.profiles[idx].name
      if (profile === s.profile) return close()
      return switchProfile(profile)
    }
    case "source":
      return chooseSource(s, idx, { rpc, confirmAction, render, clear: () => clearPrompt(c), notify })
    case "toggleReasoning":
      toggleReasoning(s, undefined, notify)
      return render()
    case "toggleSnow":
    case "linkTarget":
    case "promptHints":
    case "compactUpdates":
    case "queueFollowups":
    case "showTabBar":
    case "autoOverview":
    case "followAgents":
      setPreference(s, key === "toggleSnow" ? "snow" : key, idx, notify)
      render()
      $('[data-action="' + raw + '"]')?.focus({ preventScroll: true })
      return
    case "showDiagnostics": {
      const info = await window.__TAURI__.core.invoke("desktop_diagnostics")
      const text = formatDiagnosticsText(info)
      return modal(
        "Diagnostics log",
        '<pre class="diagnosticsLog scroll">' + esc(text) + '</pre><div class="row">' +
          btn("copyDiagnostics", icon("copy") + "Copy diagnostics", "primary end") +
          btn("close", "Close", "soft") + "</div>",
        { wide: true, diagnosticsText: text },
      )
    }
    case "copyDiagnostics": {
      const text = m?.diagnosticsText || formatDiagnosticsText(await window.__TAURI__.core.invoke("desktop_diagnostics"))
      await navigator.clipboard.writeText(text)
      notify("Diagnostics copied")
      if (m?.diagnosticsText) s.modal = m
      return
    }
    case "runDoctor": {
      if (s.offline || !s.connected) return notify("Connect to Hermes to run OMH doctor.")
      const epoch = s.epoch
      s.doctor = { loading: true, data: s.doctor?.data || null, error: "" }
      render()
      try {
        const data = await rpc("omh.doctor", {})
        if (s.epoch !== epoch) return
        s.doctor = { loading: false, data, error: "" }
      } catch (err) {
        if (s.epoch !== epoch) return
        s.doctor = { loading: false, data: null, error: err?.message || "OMH doctor failed." }
      }
      return render()
    }
    case "scanLocalModels": {
      if (s.offline || !s.connected) return notify("Connect to Hermes to scan local runtimes.")
      const epoch = s.epoch
      s.localModels = { loading: true, data: s.localModels?.data || null, error: "" }
      render()
      try {
        const data = await rpc("omh.local_models", {})
        if (s.epoch !== epoch) return
        s.localModels = { loading: false, data, error: "" }
      } catch (err) {
        if (s.epoch !== epoch) return
        s.localModels = { loading: false, data: null, error: err?.message || "Local runtime scan failed." }
      }
      return render()
    }
    case "copyLocalCmd": {
      const cmd = s.localModels?.data?.plan?.apply_command
      if (!cmd) return
      await navigator.clipboard.writeText(cmd)
      return notify("Command copied.")
    }
    case "wbSkillEval": {
      if (s.offline || !s.connected) return notify("Connect to Hermes to check skill compatibility.")
      const epoch = s.epoch
      s.skillEval = { loading: true, data: s.skillEval?.data || null }
      render()
      try {
        const params = c.id && !c.readOnly ? { session_id: c.id } : {}
        const data = await rpc("omh.skill_eval", params)
        if (s.epoch !== epoch) return
        s.skillEval = { loading: false, data }
      } catch (err) {
        if (s.epoch !== epoch) return
        s.skillEval = { loading: false, data: null }
        notify(err?.message || "Skill check unavailable.")
      }
      return render()
    }
    case "proofread": {
      if (s.offline || !s.connected) return notify("Connect to Hermes before proofreading.")
      const draft = c.draft || ""
      if (!draft.trim()) return notify("Write a draft first to proofread.")
      const epoch = s.epoch
      const sessionKey = c.id || "draft"
      s.proofread = { sessionKey, loading: true, draft, issues: [], error: "", message: "" }
      render()
      try {
        const res = await rpc("omh.proofread", { text: draft })
        if (s.epoch !== epoch || s.c !== c || c.draft !== draft) {
          s.proofread = null
          return render()
        }
        s.proofread = {
          sessionKey,
          loading: false,
          draft,
          issues: res?.issues || [],
          error: res?.ok === false ? (res.error || "Proofread failed.") : "",
          message: res?.message || "",
        }
      } catch (err) {
        if (s.epoch !== epoch) return
        s.proofread = { sessionKey, loading: false, draft, issues: [], error: err?.message || "Proofread failed.", message: "" }
      }
      return render()
    }
    case "proofreadDismiss":
      s.proofread = null
      return render()
    case "proofreadApply": {
      const parts = raw.split(":")
      const issueIdx = Number(parts[1])
      const repIdx = Number(parts[2])
      const pr = s.proofread
      const issue = pr?.issues?.[issueIdx]
      const replacement = issue?.replacements?.[repIdx]
      if (!pr || !issue || typeof replacement !== "string") return
      if (c.draft !== pr.draft) {
        s.proofread = null
        notify("Draft changed since proofread; run Proofread again.")
        return render()
      }
      const next = c.draft.slice(0, issue.start) + replacement + c.draft.slice(issue.end)
      const delta = replacement.length - (issue.end - issue.start)
      c.draft = next
      const remaining = pr.issues
        .filter((_, i) => i !== issueIdx)
        .map(item => item.start >= issue.end
          ? { ...item, start: item.start + delta, end: item.end + delta }
          : item)
      s.proofread = remaining.length ? { ...pr, draft: next, issues: remaining } : null
      render()
      const box = $("#draft")
      if (box) {
        box.value = next
        box.focus()
      }
      return
    }
    case "places": {
      if (s.offline || !s.connected) return notify("Connect to Hermes to open Places.")
      if (!s.page) await leave()
      s.page = "places"
      s.drawer = false
      s.mobileNav = false
      return loadPlaces(true)
    }
    case "placesTab": {
      if (!["board", "signals", "inbox", "artifacts"].includes(idx)) return
      s.places = { ...(s.places || {}), tab: idx }
      return render()
    }
    case "placesRefresh":
      return loadPlaces(true)
    case "showEarlierMessages":
      c.showAllMessages = true
      return render()
    case "newWindow": {
      if (!window.__TAURI__?.core?.invoke) return
      await window.__TAURI__.core.invoke("desktop_new_window")
      return
    }
    case "wbPopout": {
      if (!window.__TAURI__?.core?.invoke) return
      const panel = s.modal?.inspectDag ? "dag" : (s.workbenchTab || "overview")
      await window.__TAURI__.core.invoke("desktop_popout_panel", {
        panel,
        sessionId: c.stored || c.id || null,
      })
      return
    }
    case "searchResult": {
      const hit = m?.searchResults?.[Number(idx)]
      const q = m?.searchQuery || ""
      if (!hit?.session_id) return close()
      const existing = s.sessions.find(row => row.id === hit.session_id)
      const target = existing || {
        id: hit.session_id,
        title: hit.title,
        cwd: hit.cwd || "",
        project: hit.project || "",
        resumable: !s.offline,
      }
      await activate(target, false)
      if (q && !s.page) openChatSearch(q)
      return
    }
    case "chatSearchNext":
    case "chatSearchPrev":
      if (!s.chatSearch?.open) return
      s.chatSearch.index += key === "chatSearchNext" ? 1 : -1
      syncChatSearch()
      return
    case "chatSearchClose":
      return closeChatSearch()
    case "queueEdit": {
      if (c.pending) return
      const text = takeQueuedToDraft(c, Number(idx))
      if (text == null) return
      const nextDraft = c.draft.trim() ? c.draft.trimEnd() + "\n" + text : text
      return edit(nextDraft)
    }
    case "queueRemove":
      if (c.pending) return
      removeQueued(c, Number(idx))
      break
    case "queueClear":
      if (c.pending) return
      c.queue = []
      c.queuePaused = false
      break
    case "queueSendNext":
    case "queueSteer": {
      const index = key === "queueSendNext" ? 0 : Number(idx)
      return sendQueued(c, index)
    }
    case "rewindTurn": {
      const index = Number(idx)
      const row = c.messages[index]
      if (!c.id || c.readOnly || c.gap || c.running || c.pending || row?.role !== "user" || !Number.isSafeInteger(row.row_id))
        return notify("Wait for the current turn to finish before rewinding.")
      return modal(
        "Rewind & edit turn",
        '<p>Later messages after this turn will be removed in Hermes and replaced with your edited prompt.</p>' +
          '<textarea id="rewindPrompt" class="rewindField" aria-label="Edited prompt">' + esc(row.text) + '</textarea>' +
          '<div class="row">' + btn("close", "Cancel", "soft end") +
          btn("confirmRewind", "Rewind & send", "primary") + "</div>",
        { wide: true, rewind: { index, row_id: row.row_id, chat: c } },
      )
    }
    case "confirmRewind": {
      const req = m?.rewind
      const edited = $("#rewindPrompt")?.value?.trim() || ""
      if (!req || req.chat !== c || !valid(c) || c.running || c.pending) return close()
      if (!edited) return $("#rewindPrompt")?.focus()
      const epoch = s.epoch
      c.pending = true
      s.modal = null
      render()
      try {
        const result = await call(c, "prompt.submit", {
          text: edited,
          truncate_before_row_id: req.row_id,
          confirmed: true,
        })
        if (epoch !== s.epoch || !valid(c)) return
        if (result.error || result.success === false)
          throw Error(result.error?.message || result.message || "Hermes could not rewind this turn.")
        forgetReplies(s, c.stored, localStorage, req.row_id)
        c.messages = c.messages.slice(0, req.index)
        c.messages.push({ role: "user", history: false, text: edited, images: [], documents: [] })
        c.queue = []
        c.queuePaused = false
        c.running = true
        notify("Conversation rewound")
      } finally {
        if (epoch === s.epoch) {
          c.pending = false
          render()
          $("#draft")?.focus()
        }
      }
      return
    }
    case "subagentRefresh":
      if (m?.subagentInspect) {
        s.modal = m
        m.subagentLoading = true
        render()
        return refreshSubagentTail(m)
      }
      return
    case "subagentSteer": {
      if (!m?.subagentInspect || !m.subagentId || m.subagentPending) return
      s.modal = m
      const input = $("#subagentSteerInput")
      const steerText = input?.value?.trim() || ""
      if (!steerText) return input?.focus()
      m.subagentPending = true
      render()
      try {
        const res = await call(c, "subagent.steer", { subagent_id: m.subagentId, text: steerText })
        if (s.modal === m) {
          if (input) input.value = ""
          notify(res?.status === "rejected" || res?.found === false ? "Subagent did not accept steering." : "Guidance sent to subagent")
        }
      } finally {
        if (s.modal === m) {
          m.subagentPending = false
          await refreshSubagentTail(m)
        }
      }
      return
    }
    case "subagentInterrupt": {
      if (!m?.subagentInspect || !m.subagentId || m.subagentPending) return
      const targetId = m.subagentId
      const targetAgent = m.subagent
      const epoch = s.epoch
      return confirmAction(
        "Interrupt this subagent?",
        "Stop subagent " + (targetAgent?.name || targetAgent?.title || targetId) + "?",
        "Interrupt",
        async () => {
          if (epoch !== s.epoch || !valid(c)) return
          await call(c, "subagent.interrupt", { subagent_id: targetId, confirmed: true })
          notify("Subagent interruption requested")
          if (s.drawer && valid(c)) await activity(c)
        },
      )
    }
    case "workChat": {
      if (s.offline || s.page !== "agentWork") return
      const work = agentWork(s).find(row => row.key === idx)
      if (!work) return notify("This task is no longer active.")
      if (work.live) await moveTo(work.live, true)
      else await activate(work.session, true)
      if (!s.page && !s.c.readOnly && !s.c.decisions.length && !s.c.gap) {
        s.drawer = true
        render()
        await activity(s.c)
      }
      return
    }
    case "toggleDrafts":
      toggleDrafts(s, localStorage)
      return render()
    case "toggleRecovery":
      toggleRecovery(s, localStorage)
      return render()
    case "usageView":
      if (s.page !== "providerUsage") return
      s.usageView = idx
      render()
      $('.usageViews [aria-pressed="true"]')?.focus({preventScroll:true})
      return
    case "accountUsage": {
      if (s.offline) return
      const request = loadUsage(s, {rpc, render})
      modal("Usage and limits", "", {accountPanel:true})
      return request
    }
    case "showUpdatePrompt": {
      const epoch = s.epoch
      if (!s.offline) await refresh()
      if (epoch !== s.epoch || s.modal) return
      return showUpdatePrompt(s, { modal, render, notify, invoke: window.__TAURI__.core.invoke, recover, restartPrompt })
    }
    case "desktopDownloads":
      if (m?.updatePrompt) render()
      return openLink("https://omher.app/#desktop", "system")
    case "installGuide":
      return openLink("https://omher.app/#install", "system")
    case "update": {
      if (s.page !== "versions") return
      const epoch = s.epoch
      if (!s.offline) await refresh()
      if (s.page !== "versions" || epoch !== s.epoch || s.modal) return
      return requestUpdate(s, idx, { confirmAction, render, notify, invoke: window.__TAURI__.core.invoke, recover, restartPrompt })
    }
    case "whatsNew":
      announceRelease = false
      return showRelease(s, localStorage, modal)
    case "checkUpdates":
      return checkForUpdates(true)
    case "cancelGatewayRetry":
      s.restartRetry = null
      return render()
    case "restart":
    case "restartShared":
      if (!s.offline) await refresh()
      return restartPrompt(key === "restartShared")
    case "providerUsage":
    case "versions":
    case "settings":
    case "general":
    case "appearance":
    case "agentWork":
    case "memory":
      if (!s.page) await leave()
      if (key === "providerUsage") s.usageView = "accounts"
      s.page = key === "versions" || key === "appearance" ? key : s.offline ? "general" : key === "settings" ? "memory" : key
      s.drawer = false
      render()
      if (s.page === "providerUsage") {
        $('[data-action="providerUsage"]')?.scrollIntoView?.({block:"nearest",inline:"nearest"})
        return loadUsage(s, {rpc, render})
      }
      if (s.page === "versions") void checkForUpdates()
      if (s.page === "general" && !s.offline && s.connection?.suggestion_mode) {
        const connection = s.connection
        const { mode } = await rpc("suggestions.get")
        if (connection === s.connection && s.page === "general" && mode !== connection.suggestion_mode) {
          connection.suggestion_mode = mode
          clearPrompt(s.c)
          render()
        }
      }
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
      if (typeof window !== "undefined" && window.innerWidth > 0 && window.innerWidth <= 800 && !s.collapsed) {
        s.mobileNav = !s.mobileNav
      } else {
        s.collapsed = !s.collapsed
        s.mobileNav = false
      }
      break
    case "new":
      return fresh()
    case "newTab":
      return fresh(true)
    case "closeTab":
      return closeTab(idx === undefined ? undefined : Number(idx))
    case "reopenTab":
      if (!s.closedTabs.length) return notify("No recently closed conversations.")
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
      if (valid(live)) $(entry.recovery ? ".turnRecovery button" : ".decision button:not([disabled]),.decision input")?.focus()
      return
    }
    case "session":
    case "sessionTab": {
      const id = m?.sessionIds?.[idx]
      const row = id ? s.sessions.find(row => row.id === id) : s.sessions[idx]
      if (id && !row) {
        const query = $("#query")?.value || ""
        palette()
        const input = $("#query")
        if (input) input.value = query
        filter()
        searchPaletteMessages(query)
        return notify("That conversation is no longer in the list.")
      }
      return activate(row, key === "sessionTab")
    }
    case "reloadSession":
      return recover()
    case "refresh":
      await refresh()
      if (s.page === "agentWork") return
      $('[data-action="grouping"]')?.focus({ preventScroll: true })
      return
    case "older":
      return refresh(true)
    case "gateway":
      render()
      return openGateway(s, {rpc, invoke: window.__TAURI__.core.invoke, notify, refresh,
        done: () => { markRead(); render() }})
    case "search":
      return palette()
    case "commands":
      return palette(true)
    case "overviewMenu":
      s.menu = s.menu === "overview" ? "" : "overview"
      render()
      return $(s.menu ? ".ovMenu button" : '[data-action="overviewMenu"]')?.focus({ preventScroll: true })
    case "overview":
      toggleOverview(s)
      if (s.drawer) {
        activity(c)
        if (s.workbenchTab === "files") loadWorkbenchFiles()
        else if (s.workbenchTab === "rules") loadWorkbenchRules()
      }
      break
    case "wbTab":
      s.workbenchTab = ["overview", "files", "artifacts", "preview", "rules"].includes(idx) ? idx : "overview"
      s.drawer = true
      if (s.workbenchTab === "overview") activity(c)
      else if (s.workbenchTab === "files") loadWorkbenchFiles()
      else if (s.workbenchTab === "rules") loadWorkbenchRules()
      break
    case "wbFileMode":
      s.workbench.fileMode = idx === "grep" ? "grep" : "tree"
      s.workbench.filesError = ""
      if (s.workbench.fileMode === "grep" && s.workbench.fileQuery.trim().length >= 2)
        runWorkbenchGrep(s.workbench.fileQuery)
      break
    case "wbRefreshFiles":
      s.workbench.fileView = null
      if (s.workbench.fileMode === "grep") return runWorkbenchGrep(s.workbench.fileQuery)
      return loadWorkbenchFiles(true)
    case "wbDir": {
      const dir = decodeURIComponent(idx || "")
      if (s.workbench.expandedDirs.has(dir)) s.workbench.expandedDirs.delete(dir)
      else s.workbench.expandedDirs.add(dir)
      break
    }
    case "wbFile":
      return openWorkbenchFile(decodeURIComponent(idx || ""))
    case "wbCloseFile":
      s.workbench.fileView = null
      s.workbench.lineSel = null
      break
    case "wbLine": {
      const line = Number(idx)
      const path = s.workbench.fileView?.path
      if (!path || !Number.isInteger(line) || line < 1) return
      const prev = s.workbench.lineSel
      if (shiftKey && prev && prev.path === path) s.workbench.lineSel = { path, start: prev.start, end: line }
      else s.workbench.lineSel = { path, start: line, end: line }
      break
    }
    case "wbCite": {
      const path = s.workbench.fileView?.path
      if (!path) return
      const sel = s.workbench.lineSel?.path === path ? s.workbench.lineSel : null
      appendToDraft(formatLineCitation(path, sel?.start || 0, sel?.end || 0))
      notify("Added citation to draft.")
      return
    }
    case "wbGrepHit": {
      const hit = s.workbench.grepMatches?.[Number(idx)]
      if (!hit) return
      return openWorkbenchFile(hit.path, hit.line)
    }
    case "wbOpenArt":
      s.workbench.artifactId = idx || ""
      s.workbench.commentDraft = null
      break
    case "wbArtBack":
      s.workbench.artifactId = ""
      s.workbench.commentDraft = null
      break
    case "wbArtLine": {
      const line = Number(idx)
      if (!s.workbench.artifactId || !Number.isInteger(line) || line < 1) return
      s.workbench.commentDraft = { artifactId: s.workbench.artifactId, line, text: "" }
      render()
      $("#wbCommentInput")?.focus({ preventScroll: true })
      return
    }
    case "wbSaveComment": {
      const draft = s.workbench.commentDraft
      const text = ($("#wbCommentInput")?.value ?? draft?.text ?? "").trim()
      if (!draft || !text) return
      const art = collectArtifacts(c).find(a => a.id === draft.artifactId)
      if (!art) return
      if (!Array.isArray(c.artifactComments)) c.artifactComments = []
      c.artifactComments.push({
        id: "cm-" + Date.now() + "-" + c.artifactComments.length,
        artifactId: art.id,
        kind: art.kind,
        title: art.title,
        line: draft.line,
        excerpt: art.lines[draft.line - 1] || "",
        comment: text.slice(0, 600),
      })
      s.workbench.commentDraft = null
      break
    }
    case "wbCancelComment":
      s.workbench.commentDraft = null
      break
    case "wbDelComment":
      c.artifactComments = (c.artifactComments || []).filter(cm => cm.id !== idx)
      break
    case "wbClearComments":
      c.artifactComments = []
      s.workbench.commentDraft = null
      break
    case "wbSendComments": {
      const comments = c.artifactComments || []
      if (!comments.length) return
      const text = composeReviewFeedback(comments)
      c.artifactComments = []
      s.workbench.commentDraft = null
      await submit(text, false, true)
      return
    }
    case "wbApproveProceed":
      await submit("Approved. Please proceed with the implementation.", false, true)
      return
    case "wbOpenRule":
      s.workbench.ruleDocKey = decodeURIComponent(idx || "")
      break
    case "wbRuleBack":
      s.workbench.ruleDocKey = ""
      break
    case "wbInsertSkill": {
      const name = decodeURIComponent(idx || "").replace(/^\//, "")
      if (name) appendToDraft("$" + name)
      return
    }
    case "wbJumpArt": {
      s.drawer = true
      s.workbenchTab = "artifacts"
      s.workbench.artifactId = idx || ""
      s.workbench.commentDraft = null
      break
    }
    case "wbOpenCite": {
      const rel = element?.dataset?.path || ""
      const line = Number(element?.dataset?.line || 0)
      if (!rel) return
      s.drawer = true
      s.workbenchTab = "files"
      await openWorkbenchFile(rel, line)
      return
    }
    case "prOpen": {
      const url = decodeURIComponent(idx || "")
      hidePrHoverCard()
      if (url) return openLink(url, s.linkTarget)
      return
    }
    case "prListAll": {
      hidePrHoverCard()
      const prs = collectPullRequests(c)
      return modal(
        "Pull Requests (" + prs.length + ")",
        prs.length
          ? '<div class="prModalList">' +
            prs.map(pr =>
              '<button type="button" class="wide listitem row" data-action="prOpen:' + encodeURIComponent(pr.url) + '" data-pr-key="' + esc(pr.key) + '">' +
              icon(prIconName(pr.state), "prGlyph " + pr.state) +
              '<span class="ovPrNum">#' + pr.number + "</span>" +
              '<span class="clip space">' + esc(pr.title || pr.key) + "</span>" +
              '<span class="prStatePill ' + esc(pr.state) + '">' + esc(pr.state === "unknown" ? "PR" : pr.state) + "</span></button>"
            ).join("") + "</div>"
          : "<p>No pull requests observed in this conversation.</p>",
        { wide: true },
      )
    }
    case "prevGo": {
      const raw = $("#wbPreviewUrl")?.value ?? s.preview.urlInput
      return startLocalPreview(raw)
    }
    case "prevStop":
      return stopLocalPreview()
    case "prevQuick": {
      const found = extractObservedLocalUrls(c)[Number(idx)]
      if (found) return startLocalPreview(found.url)
      return
    }
    case "prevQuickUrl": {
      const target = decodeURIComponent(idx || "")
      if (target) return startLocalPreview(target)
      return
    }
    case "prevNav":
      postToPreview({ type: "omh:navCmd", cmd: idx })
      return
    case "prevPick":
      postToPreview({ type: "omh:picker", enabled: !s.preview.pickerOn })
      return
    case "prevSnapshot":
      postToPreview({ type: "omh:snapshot", reqId: "snap-" + (++previewReqSeq) })
      return
    case "prevViewport":
      s.preview.viewport = VIEWPORT_PRESETS.some(v => v.id === idx) ? idx : "fit"
      break
    case "prevSub":
      s.preview.subTab = ["element", "console", "network", "control"].includes(idx) ? idx : "element"
      break
    case "prevClearLogs":
      if (idx === "console") s.preview.consoleEntries = []
      else if (idx === "network") s.preview.networkEntries = []
      break
    case "prevCiteElem":
      if (s.preview.selectedElement) appendToDraft(formatElementCitation(s.preview.selectedElement))
      return
    case "prevAskElem":
      if (s.preview.selectedElement) appendToDraft(formatElementPrompt(s.preview.selectedElement))
      return
    case "prevSendDiag":
      appendToDraft(formatDiagnosticsForChat(s.preview))
      return
    case "prevSendSnap":
      appendToDraft(formatSnapshotForChat(s.preview))
      return
    case "prevDomAct": {
      const selector = ($("#wbControlSelector")?.value ?? s.preview.controlSelector ?? s.preview.selectedElement?.selector ?? "").trim()
      const value = $("#wbControlValue")?.value ?? s.preview.controlValue ?? ""
      s.preview.controlSelector = selector
      s.preview.controlValue = value
      postToPreview({ type: "omh:domAction", reqId: "act-" + (++previewReqSeq), action: idx, selector, value })
      return
    }
    case "prevScroll":
      postToPreview({ type: "omh:domAction", reqId: "act-" + (++previewReqSeq), action: "scroll", direction: idx })
      return
    case "prevUseSnap": {
      const itemEl = s.preview.snapshot?.elements?.[Number(idx)]
      if (!itemEl) return
      s.preview.controlSelector = itemEl.selector
      postToPreview({ type: "omh:domAction", reqId: "act-" + (++previewReqSeq), action: "highlight", selector: itemEl.selector })
      break
    }
    case "prevSnapClick": {
      const itemEl = s.preview.snapshot?.elements?.[Number(idx)]
      if (!itemEl) return
      s.preview.controlSelector = itemEl.selector
      postToPreview({ type: "omh:domAction", reqId: "act-" + (++previewReqSeq), action: "click", selector: itemEl.selector })
      return
    }
    case "cronPreset": {
      const preset = CRON_PRESETS[Number(idx)]
      const input = $("#schedule")
      if (!preset || !input) return
      input.value = preset.expr
      const previewEl = $("#cronPreview")
      if (previewEl) previewEl.innerHTML = cronPreviewHtml(preset.expr)
      return
    }
    case "activityRefresh":
      return activity(c)
    case "automations":
      return automations()
    case "item":
      return modal(s.items[idx].name || "Details", details(s.items[idx]))
    case "addJob":
      return modal("New automation", automationFormHtml())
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
          await automations()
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
          await automations()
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
      if (key === "agents") return openSubagentModal(t)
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
      s.modelPick = preferredVariant(s.profileKey, model)
      windows.inspect()
      render()
      const level = $('.effortChoice[aria-pressed="true"]:enabled') || $(".effortChoice:enabled") || $(".useModel")
      level?.focus()
      return
    }
    case "useModel":
    case "effortChoice": {
      const model = pickedModel(s)
      const effort = key === "effortChoice" ? levels(s)[idx] : ""
      if (model && (model.model !== c.info.model || model.provider !== c.info.provider))
        return switchModel(routeOf(model), false, effort)
      if (effort) return switchModel({ effort })
      return close()
    }
    case "fork":
      return forkConversation({ id:c.stored || c.id, title:title(c) }, c)
    case "review":
    case "terminal":
    case "browser":
      return inspectTools(key, element)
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
      return edit("/" + raw.slice(7) + " ")
    case "complete":
      return acceptSuggestion(Number(idx))
    case "mentionPick":
      return acceptMention(Number(idx))
    case "add":
      s.menu = s.menu === "add" ? "" : "add"
      break
    case "attach": {
      close()
      const epoch = s.epoch
      const paths = await pick(false)
      if (epoch === s.epoch && valid(c)) filesAdded(paths)
      else releaseFiles(s, paths)
      return
    }
    case "remove":
      if (c.pending) return
      releaseFiles(s, c.files.splice(idx, 1))
      updateDraft(c)
      break
    case "send":
      return sendDraft()
    case "interrupt":
      if (c.running && !c.readOnly) await call(c, "session.interrupt")
      break
    case "decision":
      return decide(c, idx, element)
    case "collapseTasks":
      toggleTasks(c)
      break
    case "toggleTodoFold": {
      const items = (c.tasks.todos || []).filter(t => t.status !== "cancelled")
      const allDone = items.length > 0 && items.every(t => t.status === "completed")
      const folded = c.todoOpen === false || (c.todoOpen === undefined && allDone)
      c.todoOpen = folded ? true : false
      break
    }
    case "todos": {
      const wasTodo = !!c.tasks.todos?.length && (c.tab === "todos" || !c.tasks.dag)
      if (wasTodo) {
        const items = (c.tasks.todos || []).filter(t => t.status !== "cancelled")
        const allDone = items.length > 0 && items.every(t => t.status === "completed")
        const folded = c.todoOpen === false || (c.todoOpen === undefined && allDone)
        c.todoOpen = folded ? true : false
      } else {
        c.tab = "todos"
      }
      break
    }
    case "layers":
    case "dag":
      c.tab = key
      break
    case "expandDag":
      modal("DAG", "", { inspectDag: true })
      $(".dagInspector .inspected")?.scrollIntoView({ block: "nearest", inline: "nearest" })
      return
    case "node": {
      const nodes = c.tasks.dag?.nodes || []
      const nodeId = element?.dataset?.nodeId
      const node = (nodeId ? nodes.find(n => String(n.id) === nodeId) : null) || nodes[Number(idx)]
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
    case "upvote":
    case "downvote": {
      const focused = document.activeElement === element
      try {
        return await reactToReply(c, Number(idx), key, call, () => { if (valid(c)) render() })
      } finally {
        if (focused && valid(c) && !s.modal && document.activeElement === document.body)
          $('.copyrow [data-action="' + raw + '"]')?.focus({ preventScroll: true })
      }
    }
    case "copyLink":
    case "copy":
    case "copyCode": {
      const value =
        key === "copyLink"
          ? m.url
          : key === "copy"
            ? stripModelTokens(c.messages[idx].text)
            : element.closest(".codeblock, .richDiagram")?.querySelector("code")?.textContent || ""
      await navigator.clipboard.writeText(value)
      notify("Copied")
      break
    }
    default:
      return
  }
  render()
}

app.addEventListener("pointerover", e => {
  if (e.target.closest('[data-action="models"]')) prefetchModels(s.c)
  const prEl = e.target.closest?.("[data-pr-key]")
  if (prEl) {
    clearTimeout(prHoverTimer)
    prHoverTimer = setTimeout(() => showPrHoverCard(prEl), 120)
  } else if (!e.target.closest?.("#prHoverCard")) {
    clearTimeout(prHoverTimer)
    prHoverTimer = setTimeout(hidePrHoverCard, 180)
  }
})
app.addEventListener("focusin", e => {
  const prEl = e.target.closest?.("[data-pr-key]")
  if (prEl) showPrHoverCard(prEl)
})
app.addEventListener("focusout", e => {
  if (e.target.closest?.("[data-pr-key]")) hidePrHoverCard()
})
app.addEventListener("contextmenu", (e) => {
  if (rowMenu.context(e)) return
  const link = e.target.closest('button[data-action="url"]')
  if (!link || s.restoring || s.updating || s.restarting) return
  e.preventDefault()
  action(() => openLink(link.dataset.url, "ask"))
})
app.addEventListener("click", (e) => {
  hidePrHoverCard()
  // Only the reader's own click eases the steps in. A repaint that rebuilds an open list must not replay it.
  const fold = e.target.closest("summary")?.parentElement
  if (fold?.matches(".workFold:not([open])") && !reduceTextMotion.matches) requestAnimationFrame(() =>
    fold.querySelector(".workSteps")?.animate([{ opacity: 0, transform: "translateY(-5px)", clipPath: "inset(0 0 40% 0)" },
      { opacity: 1, transform: "none", clipPath: "inset(0 0 0 0)" }], { duration: 200, easing: "cubic-bezier(.2, .8, .3, 1)" }))
  const el = e.target.closest("button[data-action]")
  if (el?.dataset.action === "review" && el.closest?.("summary")) e.preventDefault()
  if (el?.dataset.action === "threadArchive") return rowMenu.quickArchive(el.dataset, e.detail === 0)
  if (el?.dataset.action.startsWith("threadMenu:")) return rowMenu.open(e, el.dataset.action.split(":")[1])
  if (el && (e.metaKey || e.ctrlKey) && el.dataset.action.startsWith("session:") && !s.offline) {
    const target = el.dataset.action.replace("session:", "sessionTab:")
    return action(() => act({ dataset: { action: target } }))
  }
  if (el) action(() => act(el, e.shiftKey))
  else if (e.target.matches(".shade") || (s.menu && !e.target.closest(".pop"))) close()
})
app.addEventListener("pointerdown", (e) => {
  if (e.target?.id !== "workbenchGrip") return
  const aside = $(".workbenchAside")
  if (!aside) return
  e.preventDefault()
  const startX = e.clientX
  const startW = s.workbenchWidth
  draggingWorkbench = true
  syncPreviewHost()
  const onMove = (moveEvent) => {
    const next = Math.max(MIN_PANEL_WIDTH, Math.min(MAX_PANEL_WIDTH, Math.round(startW + (startX - moveEvent.clientX))))
    s.workbenchWidth = next
    aside.style.width = next + "px"
    syncPreviewHost()
  }
  const onUp = () => {
    draggingWorkbench = false
    window.removeEventListener("pointermove", onMove)
    window.removeEventListener("pointerup", onUp)
    persistPanelWidth(s.workbenchWidth, localStorage)
    syncPreviewHost()
  }
  window.addEventListener("pointermove", onMove)
  window.addEventListener("pointerup", onUp)
})
app.addEventListener("change", (e) => {
  if (e.target.id === "usageAccount" && s.modal?.accountPanel) {
    const accounts = s.billing?.usage?.accounts
    if (accounts) {
      s.billing.choice = accounts[Number(e.target.value)]
      return render()
    }
    return
  }
  if (e.target.id === "contextWindow") return action(() => windows.choose(Number(e.target.value)))
  if (s.page !== "appearance") return
  const input = e.target
  if (input.dataset.adjust) looks.persist()
  if (input.dataset.look) {
    looks.change(input.dataset.look, input.value)
    document.getElementById(input.id)?.focus({preventScroll:true})
  }
})
app.addEventListener("input", (e) => {
  if (s.page === "appearance" && e.target.dataset?.adjust) {
    const field = e.target, key = field.dataset.adjust
    looks.adjust(key, field.value)
    const readout = field.parentElement.querySelector("output,.mono")
    if (readout) readout.textContent = field.value + ({blur:" px",strength:"%",transparency:"%",fontSize:"px"}[key] || "")
    return
  }
  if (e.target.id === "draft") {
    clearPrompt(s.c)
    delete s.c.recall
    s.c.draft = e.target.value
    if (s.saveDrafts) saveTabs()
    snowSpark(e.target)
    updateDraft(s.c)
    if (s.menu === "projects") { s.menu = ""; return render() }
    fit()
    if (!s.restoring) pickCommand(e.target)
  } else if (e.target.id === "commandQuery" && s.modal?.historyItems) {
    s.modal.historyQuery = e.target.value
    $("#commandResults").innerHTML = commandResults(s.modal.historyItems, e.target.value)
  } else if (e.target.id === "shopQuery") {
    filterShop(s)
  } else if (e.target.id === "memoryFind") {
    filterMemory(s, e.target.value, $("#memoryResults"))
  } else if (e.target.id === "answer" && s.c.decisions[0]) {
    s.c.decisions[0].answerDraft = e.target.value
  } else if (e.target.closest(".interview")) {
    interviewInput(s.c.decisions[0], e.target)
  } else if (e.target.id === "chatSearchInput" && s.chatSearch?.open) {
    s.chatSearch.query = e.target.value
    s.chatSearch.index = 0
    syncChatSearch()
  } else if (e.target.id === "wbFileQuery") {
    s.workbench.fileQuery = e.target.value
    if (s.workbench.fileMode === "grep") {
      clearTimeout(wbGrepTimer)
      const q = e.target.value
      wbGrepTimer = setTimeout(() => runWorkbenchGrep(q), 180)
    } else {
      render()
    }
  } else if (e.target.id === "wbCommentInput" && s.workbench.commentDraft) {
    s.workbench.commentDraft.text = e.target.value
  } else if (e.target.id === "wbPreviewUrl") {
    s.preview.urlInput = e.target.value
  } else if (e.target.id === "wbControlSelector") {
    s.preview.controlSelector = e.target.value
  } else if (e.target.id === "wbControlValue") {
    s.preview.controlValue = e.target.value
  } else if (e.target.id === "schedule") {
    const previewEl = $("#cronPreview")
    if (previewEl) previewEl.innerHTML = cronPreviewHtml(e.target.value)
  } else if (e.target.matches("#query,#modelQuery")) {
    filter()
    if (s.modal?.files) searchWorkspace(e.target.value)
    if (s.modal?.palette) searchPaletteMessages(e.target.value)
  }
})
app.addEventListener("paste", (e) => {
  if (e.target.id !== "draft" || !e.clipboardData?.files.length) return
  e.preventDefault()
  const files = Array.from(e.clipboardData.files)
  if (files.some(file => !/^image\/(png|jpeg|gif|webp)$/.test(file.type)))
    return notify("Use + or drag files into the conversation to attach documents.")
  const c = s.c
  if (s.restoring || s.updating || c.readOnly || c.pending || c.pasting || s.page || s.modal) return
  if (c.files.filter(imagePath).length + files.length > 10) return notify("Attach up to 10 images per message.")
  if (c.files.length + files.length > 12) return notify("Attach up to 12 files per message.")
  const epoch = s.epoch
  c.pasting = true
  clearPrompt(c)
  fit()
  action(async () => {
    try {
      const paths = await pastedImages(s, files)
      if (epoch === s.epoch && valid(c)) filesAdded(paths)
      else releaseFiles(s, paths)
    } finally {
      if (epoch === s.epoch) {
        c.pasting = false
        if (valid(c)) render()
      }
    }
  })
})
app.addEventListener("compositionstart", (e) => {
  composing = true
  if (e?.target?.id === "draft") clearPrompt(s.c)
  syncDraftHighlight($("#draft"), "")
  if (dictating()) action(() => dictationAction(s, "micCancel", render, notify))
})
app.addEventListener("compositionend", (e) => {
  composing = false
  if (e?.target?.id === "draft" && typeof e.target.value === "string") {
    s.c.draft = e.target.value
  }
  fit()
  const shownDecision = $(".decision")?.dataset.key ?? ""
  const nextDecision = s.c.decisions[0]?.request_id != null ? String(s.c.decisions[0].request_id) : ""
  // A dialog request can arrive before the IME releases the composer. Flush
  // the deferred paint once, without losing the final input or dialog focus.
  if (paintAfterComposition || $(".micLive") || shownDecision !== nextDecision) {
    const opened = s.modal && !$(".dialog")
    render()
    if (opened) focusDialog()
  }
  textReveal.wake()
})
function dispatchShortcut(name) {
  if (rowMenu.active()) {
    rowMenu.dismiss()
    if (name === "closeTab") return
  }
  if (gatewayOpen()) return gatewayShortcut(name)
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
  const zoom = !composing && zoomShortcut(e)
  if (zoom) {
    e.preventDefault()
    looks.change("zoom", zoom)
    notify("UI zoom " + s.appearance.zoom + "%", 1200)
    return
  }
  if ((e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) && rowMenu.context(e)) return
  if (gatewayOpen()) {
    const key = shortcutFor(e)
    if (key) { e.preventDefault(); gatewayShortcut(key) }
    return
  }
  if (s.restoring || s.updating || viewing() || e.isComposing || composing || e.keyCode === 229) return
  const key = e.key.toLowerCase()
  const command = e.metaKey || e.ctrlKey
  if (command && e.shiftKey && !e.altKey && key === "n" && !s.modal) {
    e.preventDefault()
    action(() => window.__TAURI__?.core?.invoke?.("desktop_new_window"))
    return
  }

  if (promptKey(s, e, edit, fit)) return
  if (shopKey(e, s)) return
  if (key === "escape") {
    if (dictating()) return action(() => dictationAction(s, "micCancel", render, notify))
    if (s.chatSearch?.open && !s.modal) return closeChatSearch()
    if (s.modal || s.menu) close()
    else if (s.page === "memory" && s.memory?.file)
      action(() => memoryAction(s, "memoryClose", "", { rpc, render, notify }))
    else if (s.page) action(backToChat)
    else if (s.drawer) {
      toggleOverview(s)
      render()
    }
    return
  }
  const shortcut = shortcutFor(e)
  if (shortcut === "findMemory" && !s.modal) {
    const find = $("#memoryFind")
    if (find) {
      e.preventDefault()
      find.focus()
      find.select()
      return
    }
    if (s.connected && !s.page) {
      e.preventDefault()
      openChatSearch()
      return
    }
  }
  if (e.target instanceof HTMLElement && e.target.id === "chatSearchInput" && key === "enter") {
    e.preventDefault()
    if (s.chatSearch?.open) {
      s.chatSearch.index += e.shiftKey ? -1 : 1
      syncChatSearch()
    }
    return
  }
  if (shortcut && shortcutAllowed(s, shortcut)) {
    e.preventDefault()
    if (!e.repeat || ["nextTab", "previousTab"].includes(shortcut)) dispatchShortcut(shortcut)
    return
  }
  if (!s.connected || s.busy) return
  const popup = { grouping: ".groupOptions", models: ".modelPicker", projects: ".projectPop", overview: ".ovMenu" }[s.menu]
  if (s.menu === "models" && !command && !e.altKey && !e.shiftKey && navigateModels(e.target, key)) {
    e.preventDefault()
    return
  }
  if (popup && (e.target instanceof HTMLButtonElement || e.target instanceof HTMLSelectElement) && e.target.closest(popup)) {
    const options = Array.from(document.querySelectorAll(popup + " button," + popup + " select"))
      .filter(el => !el.disabled && !el.hidden)
    const index = options.indexOf(e.target)
    if ((key === "arrowdown" || key === "arrowup") && e.target instanceof HTMLButtonElement) {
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
  if (command && key === "enter" && e.target instanceof HTMLElement && e.target.closest?.(".interview")) {
    e.preventDefault()
    if (!e.repeat) action(() => decide(s.c, undefined, e.target))
    return
  }
  if (s.modal && (key === "arrowdown" || key === "arrowup") && !command && !e.altKey &&
      e.target instanceof HTMLElement && e.target.matches("#query,#commandQuery,.listitem")) {
    const items = Array.from(document.querySelectorAll(".dialog .listitem:not([hidden]):not(:disabled)"))
    const index = items.indexOf(e.target)
    const next = key === "arrowdown" ? (index + 1) % items.length :
      index === -1 ? items.length - 1 : index - 1
    if (items.length) {
      e.preventDefault()
      const target = items[next] || $("#commandQuery") || $("#query")
      target?.focus()
    }
    return
  }
  if (!(e.target instanceof HTMLElement)) return
  if (e.target.id === "customWindow" && key === "enter") {
    e.preventDefault()
    if (!e.repeat) $('[data-action="applyContext"]')?.click()
    return
  }
  if (e.target.id === "webAddress" && key === "enter" && s.modal?.browser) {
    e.preventDefault()
    if (!e.repeat) $('[data-action="openAddress"]')?.click()
    return
  }
  if (e.target.id === "displayName" && s.modal?.naming && key === "enter") {
    e.preventDefault()
    if (!e.repeat) $('[data-action="saveName"]')?.click()
    return
  }
  if (e.target.id === "routePresetName" && key === "enter") {
    e.preventDefault()
    if (!e.repeat) $('[data-action="routeCreate"]')?.click()
    return
  }
  if (e.target.id === "subagentSteerInput" && s.modal?.subagentInspect && key === "enter") {
    e.preventDefault()
    if (!e.repeat) $('[data-action="subagentSteer"]')?.click()
    return
  }
  if (e.target.id === "wbCommentInput" && s.workbench.commentDraft && key === "enter") {
    e.preventDefault()
    if (!e.repeat) $('[data-action="wbSaveComment"]')?.click()
    return
  }
  if (e.target.id === "wbPreviewUrl" && key === "enter") {
    e.preventDefault()
    if (!e.repeat) action(() => startLocalPreview(e.target.value))
    return
  }
  if (e.target.id === "draft" && navigateSuggestions(e, key)) return
  if (e.target.id === "draft" && !s.menu && !s.modal && !s.page && !dictating() &&
      (key === "arrowup" || key === "arrowdown")) {
    const text = recallArrow(s.c, e, historyEntries)
    if (text !== undefined) {
      e.preventDefault()
      edit(text)
      return
    }
  }
  if (e.target.id === "draft" && key === "enter" && !e.shiftKey) {
    e.preventDefault()
    if (!e.repeat) action(() => sendDraft(command))
    return
  }
  if (key === "enter" && e.target.matches("#query,#modelQuery,#commandQuery")) {
    e.preventDefault()
    const first = e.target
      .closest(".dialog,.pop")
      .querySelector(".choice:not([hidden]),.listitem:not([hidden])")
    if (first instanceof HTMLButtonElement) first.click()
    else if (first instanceof HTMLElement) {
      const btnEl = first.querySelector("button.apply:not(:disabled), .routingLevels button:not(:disabled), button:not(:disabled)")
      if (btnEl instanceof HTMLButtonElement) btnEl.click()
    }
  }
  if (key === "tab" && s.modal) {
    const els = Array.from(
      document.querySelectorAll('.dialog input,.dialog textarea,.dialog select,.dialog button,.dialog summary,.dialog [tabindex="0"]'),
    ).filter((el) => el instanceof HTMLElement && !el.disabled && el.offsetParent)
    if (els.length) {
      if (e.shiftKey && e.target === els[0]) {
        e.preventDefault()
        els.at(-1)?.focus()
      } else if (!e.shiftKey && e.target === els.at(-1)) {
        e.preventDefault()
        els[0]?.focus()
      }
    }
  }
})
function checkForUpdates(refresh = false) {
  if (globalThis.navigator?.onLine === false || document.hidden) return
  return checkUpdates(s, { invoke: window.__TAURI__.core.invoke, render }, refresh)
}
function restartPrompt(gatewayOnly = false) {
  return requestRestart(s, { modal, render, notify, invoke: window.__TAURI__.core.invoke,
    remember: saveTabs, recover }, gatewayOnly)
}
function focusChanged() {
  if (!document.hidden) shopFocused(s)
  probe()
  void checkForUpdates()
  if (!visibleChat()) return
  markRead()
  render()
}
window.addEventListener("focus", focusChanged)
window.addEventListener("resize", resized)
window.addEventListener("message", (event) => {
  const p = s.preview
  const frame = previewFrameEl()
  if (!p?.active || !frame || event.source !== frame.contentWindow) return
  if (event.origin !== p.proxyOrigin) return
  if (!event.data || typeof event.data !== "object" || event.data.token !== p.token) return
  if (applyBridgeEvent(p, event.data)) renderSoft()
})
window.addEventListener("online", () => { probe(true); void checkForUpdates() })
window.addEventListener("pageshow", () => probe())
// A lid wake may deliver no focus or online event. Detect timer drift without
// polling the gateway during normal use or when the window is hidden.
let lastTick = Date.now()
window.setInterval?.(() => {
  const now = Date.now()
  if (now - lastTick > 45000) probe(true)
  lastTick = now
  if (s.env?.gateway_restart_pending && !document.hidden) {
    void checkRestartDebt(s, { environment: () => rpc("environment"), render, notify,
      invoke: window.__TAURI__.core.invoke, recover }).catch(() => {
        // Keep the warning. A failed observation never authorizes a restart.
      })
  }
}, 15000)
window.setInterval?.(() => {
  if (!document.hidden && !s.page && document.querySelector(".waitClock, [data-todo-start]")) refreshClocks(document)
  if (!document.hidden) expireUsage(s, renderSoft)
  if (!document.hidden && (s.updating || (s.page === "versions" && s.restoring)) && s.updateStarted) render()
}, 1000)
document.addEventListener("selectionchange", () => {
  if (paintAfterSelection && !hasActiveSelection()) {
    paintAfterSelection = false
    render()
  }
  textReveal.wake()
})
window.setInterval?.(() => {
  if (!document.hidden && !s.page && !document.querySelector(".waitClock, [data-todo-start]")) refreshClocks(document)
}, 30000)
document.addEventListener("visibilitychange", focusChanged)
followPointer()
render()
action(async () => {
  await listen(event, onDisconnect, filesAdded, active => {
    const ready = active && !gatewayOpen() && s.connected && !s.restoring && !s.updating && !s.busy && !s.page && !s.modal && !viewing() &&
      !s.c.readOnly && !s.c.pending && !s.c.gap
    document.documentElement.classList?.toggle("droppingFiles", ready)
  })
  await window.__TAURI__.event.listen("desktop-shortcut", ({ payload }) => dispatchShortcut(payload))
  await window.__TAURI__.event.listen("desktop-close-requested", () => action(() => closeWindow()))
  await window.__TAURI__.event.listen("desktop-update", ({ payload }) => {
    if (!s.updating || !["hermes", "omh", "desktop"].includes(String(payload.target))) return
    if (payload.state === "running") {
      s.updating = String(payload.target)
      s.updatePhase = typeof payload.phase === "string" && payload.phase ? payload.phase.slice(0, 180) :
        ({ hermes: "Checking Hermes and installed profiles", omh: "Updating OMH and syncing profiles", desktop: "Downloading and verifying Desktop" })[payload.target]
    }
    if (payload.state === "done" || payload.state === "failed")
      s.updateSteps.push({ target: payload.target, ok: payload.state === "done" })
    render()
  })
  await discover()
})
