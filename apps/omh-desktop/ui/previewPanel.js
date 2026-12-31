// Docked localhost live preview panel: loopback proxy controls, responsive viewports,
// Design Mode DOM element picker, console/network capture, and structured DOM actions.
import { btn, esc, ic, icon, spin } from "./art.js"

export const VIEWPORT_PRESETS = [
  { id: "fit", label: "Fit", width: 0, height: 0 },
  { id: "desktop", label: "1280", width: 1280, height: 800 },
  { id: "tablet", label: "768", width: 768, height: 1024 },
  { id: "mobile", label: "390", width: 390, height: 844 },
]

const MAX_LOGS = 100
const MAX_ACTIONS = 40

export function createPreviewState() {
  return {
    active: false,
    loading: false,
    error: "",
    urlInput: "",
    proxyOrigin: "",
    proxyUrl: "",
    targetOrigin: "",
    targetUrl: "",
    currentUrl: "",
    pageTitle: "",
    token: "",
    sessionId: 0,
    viewport: "fit",
    subTab: "element",
    pickerOn: false,
    selectedElement: null,
    consoleEntries: [],
    networkEntries: [],
    snapshot: null,
    controlSelector: "",
    controlValue: "",
    actionLog: [],
  }
}

export function normalizeLocalUrl(raw) {
  if (typeof raw !== "string") return null
  let text = raw.trim()
  if (!text || text.length > 8192 || /[\s\\<>"\x00-\x1f\x7f]/u.test(text)) return null
  // Support convenient dev shorthand: "5173", ":3000", "localhost:5173/app", "127.0.0.1:8000"
  if (/^:?\d{1,5}(?:[/?#].*)?$/.test(text)) {
    const clean = text.startsWith(":") ? text.slice(1) : text
    text = "http://localhost:" + clean
  } else if (/^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?(?:[/?#].*)?$/i.test(text)) {
    text = "http://" + text
  }
  if (!/^http:\/\//i.test(text)) return null
  const rest = text.slice(text.indexOf("://") + 3)
  const authority = rest.split(/[/?#]/)[0]
  if (!authority || authority.includes("@")) return null
  try {
    const parsed = new URL(text)
    if (parsed.protocol !== "http:" || parsed.username || parsed.password) return null
    const host = parsed.hostname.toLowerCase()
    if (!["localhost", "127.0.0.1", "[::1]"].includes(host)) return null
    const lowerAuth = authority.toLowerCase()
    if (lowerAuth !== host && !lowerAuth.startsWith(host + ":")) return null
    const port = parsed.port ? Number(parsed.port) : 80
    if (!Number.isInteger(port) || port < 1 || port > 65535) return null
    return parsed.href
  } catch {
    return null
  }
}

export function isLoopbackHttpUrl(raw) {
  return typeof raw === "string" && /^http:\/\//i.test(raw.trim()) && normalizeLocalUrl(raw) !== null
}

const LOCAL_URL_RE = /http:\/\/(?:localhost|127\.0\.0\.1|\[::1\]):(\d{1,5})(?:\/[^\s<>"'`)\],;]*)?/gi

export function extractObservedLocalUrls(c) {
  if (!c?.messages?.length) return []
  const byOrigin = new Map()
  const scan = (text) => {
    if (typeof text !== "string" || !text.includes("http://")) return
    for (const match of text.matchAll(LOCAL_URL_RE)) {
      const cleaned = match[0].replace(/[.,;:!?)]+$/, "")
      const norm = normalizeLocalUrl(cleaned)
      if (!norm) continue
      const parsed = new URL(norm)
      byOrigin.delete(parsed.origin)
      byOrigin.set(parsed.origin, { origin: parsed.origin, url: norm, label: parsed.host })
    }
  }
  for (const row of c.messages) {
    scan(row.text)
    if (row.role === "tool") {
      scan(row.args)
      scan(typeof row.result === "string" ? row.result : row.result?.output || row.result?.stdout || "")
    }
  }
  return [...byOrigin.values()].reverse().slice(0, 8)
}

export function previewErrorCount(p) {
  if (!p) return 0
  const consoleErrs = (p.consoleEntries || []).filter(e => e.level === "error").length
  const netErrs = (p.networkEntries || []).filter(e => !e.ok).length
  return consoleErrs + netErrs
}

export function applyBridgeEvent(p, data) {
  if (!p || !data || typeof data !== "object") return false
  switch (data.type) {
    case "omh:nav":
      p.currentUrl = String(data.url || p.targetUrl || "").slice(0, 1024)
      p.urlInput = p.currentUrl
      p.pageTitle = String(data.title || "").slice(0, 140)
      return true
    case "omh:pickerState":
      p.pickerOn = !!data.enabled
      return true
    case "omh:picked":
      p.pickerOn = false
      if (data.element && typeof data.element === "object") {
        p.selectedElement = data.element
        p.controlSelector = String(data.element.selector || "")
        p.subTab = "element"
      }
      return true
    case "omh:console":
      p.consoleEntries.push({
        level: ["error", "warn", "log"].includes(data.level) ? data.level : "log",
        text: String(data.text || "").slice(0, 600),
        source: String(data.source || "").slice(0, 240),
        line: Number(data.line) || 0,
        ts: Number(data.ts) || Date.now(),
      })
      if (p.consoleEntries.length > MAX_LOGS) p.consoleEntries.splice(0, p.consoleEntries.length - MAX_LOGS)
      return true
    case "omh:network":
      p.networkEntries.push({
        method: String(data.method || "GET").slice(0, 12),
        url: String(data.url || "").slice(0, 300),
        status: Number(data.status) || 0,
        ok: !!data.ok,
        durationMs: Math.max(0, Number(data.durationMs) || 0),
        error: String(data.error || "").slice(0, 160),
        ts: Number(data.ts) || Date.now(),
      })
      if (p.networkEntries.length > MAX_LOGS) p.networkEntries.splice(0, p.networkEntries.length - MAX_LOGS)
      return true
    case "omh:snapshotResult":
      if (data.snapshot && typeof data.snapshot === "object") {
        p.snapshot = data.snapshot
        p.subTab = "control"
      }
      return true
    case "omh:actionResult":
      p.actionLog.unshift({
        ok: !!data.ok,
        action: String(data.action || ""),
        selector: String(data.selector || ""),
        detail: String(data.detail || "").slice(0, 220),
        matches: Array.isArray(data.matches) ? data.matches.slice(0, 20) : null,
        ts: Date.now(),
      })
      if (p.actionLog.length > MAX_ACTIONS) p.actionLog.length = MAX_ACTIONS
      return true
    default:
      return false
  }
}

export function formatElementCitation(el) {
  if (!el) return ""
  const cls = Array.isArray(el.classes) && el.classes.length ? "." + el.classes.slice(0, 2).join(".") : ""
  const idPart = el.id ? "#" + el.id : cls
  const tag = "<" + (el.tag || "el") + idPart + ">"
  const text = el.text ? ' "' + el.text.slice(0, 60) + '"' : ""
  const size = el.rect ? ` (${el.rect.width}×${el.rect.height})` : ""
  const url = el.url ? `(${el.url})` : ""
  return `@preview${url} ${tag}${text}${size}`
}

export function formatElementPrompt(el) {
  if (!el) return ""
  const lines = [
    `Inspect and update this element from the live localhost preview:`,
    `- URL: ${el.url || "localhost"}`,
    `- Selector: \`${el.selector || el.tag}\``,
  ]
  if (el.text) lines.push(`- Text: "${el.text.slice(0, 140)}"`)
  if (el.rect) lines.push(`- Box: ${el.rect.width}×${el.rect.height} at (${el.rect.x}, ${el.rect.y})`)
  if (el.styles) {
    const st = el.styles
    lines.push(`- Styles: display=${st.display}, font=${st.fontSize} ${st.fontFamily}, color=${st.color}, bg=${st.backgroundColor}, padding=${st.padding}`)
  }
  if (el.html) lines.push(`- HTML: \`${el.html.slice(0, 320)}\``)
  return lines.join("\n")
}

export function formatDiagnosticsForChat(p) {
  if (!p) return ""
  const errs = (p.consoleEntries || []).filter(e => e.level === "error" || e.level === "warn")
  const failedNet = (p.networkEntries || []).filter(e => !e.ok)
  const lines = [`Live preview diagnostics for ${p.currentUrl || p.targetUrl || "localhost"}:`]
  if (errs.length) {
    lines.push("", "Console errors/warnings:")
    errs.slice(-12).forEach(e => {
      const loc = e.source ? ` (${e.source}${e.line ? ":" + e.line : ""})` : ""
      lines.push(`- [${e.level}] ${e.text}${loc}`)
    })
  }
  if (failedNet.length) {
    lines.push("", "Failed network requests:")
    failedNet.slice(-12).forEach(n => {
      lines.push(`- ${n.method} ${n.url} -> ${n.status || "ERR"} (${n.durationMs}ms)${n.error ? " " + n.error : ""}`)
    })
  }
  if (!errs.length && !failedNet.length) {
    lines.push("No console errors or failed network requests captured.")
  }
  return lines.join("\n")
}

export function formatSnapshotForChat(p) {
  if (!p) return ""
  const snap = p.snapshot
  const lines = [`Live localhost preview state (${p.currentUrl || p.targetUrl || "localhost"}):`]
  if (snap?.title || p.pageTitle) lines.push(`- Title: ${snap?.title || p.pageTitle}`)
  if (snap?.viewport) lines.push(`- Viewport: ${snap.viewport.width}×${snap.viewport.height} (scroll ${snap.scroll?.x || 0}, ${snap.scroll?.y || 0})`)
  if (snap?.headings?.length) {
    lines.push(`- Headings: ${snap.headings.slice(0, 8).join(" | ")}`)
  }
  if (p.selectedElement) {
    lines.push(`- Selected element: ${formatElementCitation(p.selectedElement)} (\`${p.selectedElement.selector}\`)`)
  }
  if (snap?.elements?.length) {
    lines.push("", "Interactive elements:")
    snap.elements.slice(0, 25).forEach(el => {
      const lbl = el.label ? ` "${el.label}"` : ""
      const val = el.value ? ` value="${el.value}"` : ""
      lines.push(`${el.index}. <${el.tag}${el.type ? "[" + el.type + "]" : ""}>${lbl}${val} \`${el.selector}\``)
    })
  }
  const errCount = previewErrorCount(p)
  if (errCount) {
    lines.push("", formatDiagnosticsForChat(p))
  }
  return lines.join("\n")
}

function renderElementSubTab(p) {
  const el = p.selectedElement
  if (!el) {
    return '<div class="wbPrevPane">' +
      '<p class="dim wbEmpty">Click <b>Pick</b> and click any element inside the localhost preview to inspect its selector, dimensions, and styles, or cite it in chat.</p>' +
      "</div>"
  }
  const st = el.styles || {}
  return '<div class="wbPrevPane">' +
    '<div class="wbElemHead row"><code class="clip space" title="' + esc(el.selector) + '">' + esc(el.selector) + '</code>' +
    '<small class="tag">' + (el.rect?.width || 0) + "×" + (el.rect?.height || 0) + "</small></div>" +
    (el.text ? '<p class="wbElemText clip">"' + esc(el.text) + '"</p>' : "") +
    '<div class="wbElemStyles">' +
    '<span><b>display</b> ' + esc(st.display || "") + "</span>" +
    '<span><b>font</b> ' + esc((st.fontSize || "") + " " + (st.fontFamily || "").split(",")[0]) + "</span>" +
    '<span><b>color</b> ' + esc(st.color || "") + "</span>" +
    '<span><b>padding</b> ' + esc(st.padding || "") + "</span>" +
    "</div>" +
    '<div class="row wbElemActions">' +
    btn("prevCiteElem", icon("chat") + "Cite in chat", "primary") +
    btn("prevAskElem", icon("spark") + "Ask Hermes", "soft") +
    btn("prevDomAct:highlight", "Flash", "soft") +
    btn("prevDomAct:click", "Click", "soft") +
    "</div>" +
    "</div>"
}

function renderConsoleSubTab(p) {
  const entries = p.consoleEntries || []
  const errCount = entries.filter(e => e.level === "error" || e.level === "warn").length
  return '<div class="wbPrevPane">' +
    '<div class="row wbPrevSubBar">' +
    btn("prevSendDiag", icon("chat") + "Send errors to chat", "soft", "", !errCount && !(p.networkEntries || []).some(n => !n.ok)) +
    btn("prevClearLogs:console", "Clear", "soft end", "", !entries.length) +
    "</div>" +
    (entries.length
      ? '<div class="wbPrevLogList scroll">' +
        entries.slice().reverse().map(e =>
          '<div class="wbPrevLogRow ' + esc(e.level) + '">' +
          '<span class="tag">' + esc(e.level) + "</span>" +
          '<span class="wbPrevLogText">' + esc(e.text) +
          (e.source ? '<small class="dim"> ' + esc(e.source + (e.line ? ":" + e.line : "")) + "</small>" : "") +
          "</span></div>"
        ).join("") + "</div>"
      : '<p class="dim wbEmpty">Console logs, uncaught errors, and promise rejections from the preview appear here.</p>') +
    "</div>"
}

function renderNetworkSubTab(p) {
  const entries = p.networkEntries || []
  const failCount = entries.filter(e => !e.ok).length
  return '<div class="wbPrevPane">' +
    '<div class="row wbPrevSubBar">' +
    btn("prevSendDiag", icon("chat") + "Send failures to chat", "soft", "", !failCount && !(p.consoleEntries || []).some(c => c.level === "error")) +
    btn("prevClearLogs:network", "Clear", "soft end", "", !entries.length) +
    "</div>" +
    (entries.length
      ? '<div class="wbPrevLogList scroll">' +
        entries.slice().reverse().map(n =>
          '<div class="wbPrevLogRow ' + (n.ok ? "ok" : "error") + '">' +
          '<span class="tag">' + esc(n.method) + " " + esc(n.status || "ERR") + "</span>" +
          '<span class="wbPrevLogText clip" title="' + esc(n.url) + '">' + esc(n.url) +
          '<small class="dim"> · ' + n.durationMs + "ms" + (n.error ? " · " + esc(n.error) : "") + "</small></span></div>"
        ).join("") + "</div>"
      : '<p class="dim wbEmpty">fetch() and XHR requests from the preview appear here (bodies and secrets are never logged).</p>') +
    "</div>"
}

function renderControlSubTab(p) {
  const snap = p.snapshot
  const logs = p.actionLog || []
  return '<div class="wbPrevPane">' +
    '<div class="wbCtrlForm">' +
    '<input id="wbControlSelector" type="text" placeholder="CSS selector (e.g. button.submit, #email)" value="' + esc(p.controlSelector || "") + '" spellcheck="false" autocomplete="off">' +
    '<input id="wbControlValue" type="text" placeholder="Value for Fill action…" value="' + esc(p.controlValue || "") + '" spellcheck="false" autocomplete="off">' +
    '<div class="row wbCtrlBtns">' +
    btn("prevDomAct:highlight", "Highlight", "soft") +
    btn("prevDomAct:click", "Click", "primary") +
    btn("prevDomAct:fill", "Fill", "soft") +
    btn("prevDomAct:query", "Query", "soft") +
    btn("prevScroll:up", "↑", "soft", "Scroll up") +
    btn("prevScroll:down", "↓", "soft", "Scroll down") +
    "</div></div>" +
    (snap?.elements?.length
      ? '<div class="wbSnapHead row"><small class="dim">Interactive elements (' + snap.elements.length + ")</small>" +
        btn("prevSendSnap", icon("chat") + "Send to chat", "soft end") + "</div>" +
        '<div class="wbPrevLogList scroll">' +
        snap.elements.slice(0, 30).map((el, idx) =>
          '<div class="wbSnapRow row">' +
          '<button type="button" class="wbSnapSel clip space" data-action="prevUseSnap:' + idx + '" title="' + esc(el.selector) + '">' +
          '<span class="tag">' + esc(el.tag) + "</span> " + esc(el.label || el.selector) + "</button>" +
          btn("prevSnapClick:" + idx, "Click", "soft") +
          "</div>"
        ).join("") + "</div>"
      : '<p class="dim wbEmpty">Click <b>Snapshot</b> to list visible interactive DOM elements and control them.</p>') +
    (logs.length
      ? '<div class="wbActLog">' + logs.slice(0, 6).map(a =>
          '<div class="wbPrevLogRow ' + (a.ok ? "ok" : "error") + '"><span class="tag">' + esc(a.action) +
          '</span><span class="wbPrevLogText">' + esc(a.detail) + "</span></div>"
        ).join("") + "</div>"
      : "") +
    "</div>"
}

export function renderPreviewTab(s, c) {
  const p = s.preview || createPreviewState()
  const errTotal = previewErrorCount(p)
  const consoleErrs = (p.consoleEntries || []).filter(e => e.level === "error").length
  const netFails = (p.networkEntries || []).filter(e => !e.ok).length
  const observed = extractObservedLocalUrls(c)
  const bar = '<div class="wbPrevBar">' +
    '<div class="row wbPrevNav">' +
    ic("prevNav:back", "left", "Back", "", !p.active) +
    ic("prevNav:forward", "right", "Forward", "", !p.active) +
    ic("prevNav:reload", "refresh", "Reload", "", !p.active) +
    '<input id="wbPreviewUrl" type="text" inputmode="url" placeholder="localhost:5173 or http://127.0.0.1:3000" value="' +
    esc(p.urlInput || p.currentUrl || p.targetUrl || "") + '" spellcheck="false" autocomplete="off">' +
    (p.active
      ? btn("prevGo", "Go", "soft") + ic("prevStop", "x", "Stop preview")
      : btn("prevGo", "Open", "primary")) +
    "</div>" +
    (p.active
      ? '<div class="row wbPrevTools">' +
        btn("prevPick", icon("spark") + (p.pickerOn ? "Picking…" : "Pick"), "soft" + (p.pickerOn ? " sel" : ""), "Pick DOM element", false, p.pickerOn) +
        btn("prevSnapshot", "Snapshot", "soft", "Capture visible interactive DOM elements") +
        '<div class="wbVpGroup row" role="group" aria-label="Viewport preset">' +
        VIEWPORT_PRESETS.map(v => btn("prevViewport:" + v.id, esc(v.label), "soft" + (p.viewport === v.id ? " sel" : ""), "", false, p.viewport === v.id)).join("") +
        "</div>" +
        ic("prevSendSnap", "chat", "Insert live preview state into chat", "end") +
        "</div>"
      : "") +
    "</div>"

  if (p.loading) {
    return '<div class="wbPreview">' + bar + '<div class="waiting">' + spin + "Starting local preview proxy…</div></div>"
  }
  if (!p.active) {
    const chips = observed.length
      ? '<div class="group"><div class="caption">Observed in this chat</div><div class="wbPrevChips">' +
        observed.map((u, i) => btn("prevQuick:" + i, icon("globe") + esc(u.label), "soft wbPrevChip", u.url)).join("") +
        "</div></div>"
      : '<div class="group"><div class="caption">Common local dev ports</div><div class="wbPrevChips">' +
        ["http://localhost:5173/", "http://localhost:3000/", "http://localhost:8000/", "http://localhost:8080/"].map(u =>
          btn("prevQuickUrl:" + encodeURIComponent(u), icon("globe") + esc(u.replace("http://", "").replace(/\/$/, "")), "soft wbPrevChip", u)
        ).join("") +
        "</div></div>"
    return '<div class="wbPreview">' + bar +
      (p.error ? '<p class="wbPrevErr">' + esc(p.error) + "</p>" : "") +
      chips +
      '<p class="dim wbEmpty">Loopback-only proxy (<code>127.0.0.1</code>): inspects local dev servers with DOM element picking, console/network capture, responsive viewports, and structured DOM controls without leaving OMH Desktop.</p>' +
      "</div>"
  }

  const subTabs = [
    ["element", "Element"],
    ["console", "Console" + (consoleErrs ? " · " + consoleErrs : "")],
    ["network", "Network" + (netFails ? " · " + netFails : "")],
    ["control", "Control"],
  ]
  const subBody = p.subTab === "console"
    ? renderConsoleSubTab(p)
    : p.subTab === "network"
      ? renderNetworkSubTab(p)
      : p.subTab === "control"
        ? renderControlSubTab(p)
        : renderElementSubTab(p)

  return '<div class="wbPreview active">' + bar +
    (p.error ? '<p class="wbPrevErr">' + esc(p.error) + "</p>" : "") +
    '<div id="wbPreviewSlot" class="wbPreviewSlot" data-session="' + p.sessionId + '" data-viewport="' + esc(p.viewport) + '">' +
    '<span class="dim wbSlotHint">' + esc(p.targetOrigin) + (errTotal ? " · " + errTotal + " issues" : "") + "</span></div>" +
    '<div class="wbPrevSubTabs row" role="tablist">' +
    subTabs.map(([id, label]) =>
      btn("prevSub:" + id, esc(label), "wbTab" + (p.subTab === id ? " sel" : ""), "", false, p.subTab === id)
    ).join("") +
    "</div>" +
    subBody +
    "</div>"
}
