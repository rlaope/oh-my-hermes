import assert from "node:assert/strict"
import fs from "node:fs"
import path from "node:path"
import test from "node:test"
import vm from "node:vm"
import { fileURLToPath } from "node:url"
import {
  applyBridgeEvent,
  createPreviewState,
  extractObservedLocalUrls,
  formatDiagnosticsForChat,
  formatElementCitation,
  formatElementPrompt,
  formatSnapshotForChat,
  isLoopbackHttpUrl,
  normalizeLocalUrl,
  previewErrorCount,
  renderPreviewTab,
} from "../ui/previewPanel.js"
import { workbenchPanel } from "../ui/workbenchPanel.js"
import { linkMenu } from "../ui/links.js"

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")

test("normalizeLocalUrl accepts loopback HTTP and dev port shorthands while rejecting unsafe targets", () => {
  assert.equal(normalizeLocalUrl("5173"), "http://localhost:5173/")
  assert.equal(normalizeLocalUrl(":3000/dashboard?x=1"), "http://localhost:3000/dashboard?x=1")
  assert.equal(normalizeLocalUrl("localhost:8080/api"), "http://localhost:8080/api")
  assert.equal(normalizeLocalUrl("127.0.0.1:4173"), "http://127.0.0.1:4173/")
  assert.equal(normalizeLocalUrl("[::1]:9000/test"), "http://[::1]:9000/test")
  assert.equal(normalizeLocalUrl("http://localhost:5173/app#top"), "http://localhost:5173/app#top")

  assert.equal(isLoopbackHttpUrl("http://localhost:5173/"), true)
  assert.equal(isLoopbackHttpUrl("5173"), false)
  assert.equal(isLoopbackHttpUrl("https://localhost:5173/"), false)

  for (const bad of [
    "",
    "https://localhost:5173/",
    "https://example.org/",
    "http://example.org:3000/",
    "http://10.0.0.1:3000/",
    "http://100.64.0.1:3000/",
    "http://192.168.1.5:3000/",
    "http://sub.localhost:5173/",
    "http://127.1:5173/",
    "http://2130706433:5173/",
    "http://user:pass@localhost:5173/",
    "http://localhost:0/",
    "http://localhost:70000/",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "http://localhost:5173/a b",
  ]) {
    assert.equal(normalizeLocalUrl(bad), null, bad)
  }
})

test("extractObservedLocalUrls collects unique localhost URLs from chat prose and terminal outputs", () => {
  const c = {
    messages: [
      { role: "tool", name: "terminal", args: "pnpm dev", result: { stdout: "Local: http://localhost:5173/\nNetwork: http://192.168.1.9:5173/" } },
      { role: "assistant", text: "Open http://localhost:5173/settings or http://127.0.0.1:8000/docs." },
      { role: "user", text: "Also check https://example.org/docs" },
    ],
  }
  const found = extractObservedLocalUrls(c)
  assert.equal(found.length, 2)
  assert.equal(found[0].url, "http://127.0.0.1:8000/docs")
  assert.equal(found[1].url, "http://localhost:5173/settings")
})

test("applyBridgeEvent tracks navigation, capped console/network logs, picked elements, and DOM actions", () => {
  const p = createPreviewState()
  p.active = true
  p.targetUrl = "http://localhost:5173/"

  assert.equal(applyBridgeEvent(p, { type: "omh:nav", url: "http://localhost:5173/items", title: "Items" }), true)
  assert.equal(p.currentUrl, "http://localhost:5173/items")
  assert.equal(p.pageTitle, "Items")

  for (let i = 0; i < 115; i++) {
    applyBridgeEvent(p, { type: "omh:console", level: i % 2 === 0 ? "error" : "log", text: "msg " + i })
  }
  assert.equal(p.consoleEntries.length, 100)

  applyBridgeEvent(p, {
    type: "omh:network",
    method: "POST",
    url: "http://localhost:5173/api/save",
    status: 500,
    ok: false,
    durationMs: 42,
    error: "Internal Server Error",
  })
  assert.equal(previewErrorCount(p), 51)

  const element = {
    selector: "button#save.primary",
    tag: "button",
    id: "save",
    classes: ["primary"],
    text: "Save changes",
    rect: { x: 10, y: 20, width: 120, height: 36 },
    styles: { display: "inline-flex", fontSize: "14px", fontFamily: "Inter", color: "#fff", backgroundColor: "#000", padding: "8px 12px" },
    html: '<button id="save" class="primary">Save changes</button>',
    url: "http://localhost:5173/items",
  }
  applyBridgeEvent(p, { type: "omh:picked", element })
  assert.equal(p.pickerOn, false)
  assert.equal(p.subTab, "element")
  assert.equal(p.controlSelector, "button#save.primary")
  assert.equal(formatElementCitation(element), '@preview(http://localhost:5173/items) <button#save> "Save changes" (120×36)')
  assert.match(formatElementPrompt(element), /Selector: `button#save\.primary`/)
  assert.match(formatDiagnosticsForChat(p), /POST http:\/\/localhost:5173\/api\/save -> 500/)

  applyBridgeEvent(p, {
    type: "omh:snapshotResult",
    snapshot: {
      url: "http://localhost:5173/items",
      title: "Items",
      viewport: { width: 1280, height: 800 },
      scroll: { x: 0, y: 0 },
      headings: ["h1: Items"],
      elements: [{ index: 1, selector: "button#save", tag: "button", type: "", label: "Save changes", value: "" }],
    },
  })
  assert.equal(p.subTab, "control")
  assert.match(formatSnapshotForChat(p), /1\. <button> "Save changes" `button#save`/)

  applyBridgeEvent(p, { type: "omh:actionResult", ok: true, action: "click", selector: "button#save", detail: "Clicked <button>" })
  assert.equal(p.actionLog.length, 1)
  assert.equal(p.actionLog[0].ok, true)
})

test("renderPreviewTab, workbenchPanel, and linkMenu render preview controls safely", () => {
  const p = createPreviewState()
  p.active = true
  p.sessionId = 3
  p.targetOrigin = "http://localhost:5173"
  p.targetUrl = "http://localhost:5173/"
  p.consoleEntries.push({ level: "error", text: "<script>alert(1)</script>", source: "", line: 0, ts: 1 })
  p.subTab = "console"

  const s = { workbenchTab: "preview", workbenchWidth: 480, preview: p, c: { messages: [] } }
  const html = workbenchPanel(s, "")
  assert.match(html, /wbTab:preview/)
  assert.match(html, /Preview · 1/)
  assert.match(html, /id="wbPreviewSlot"/)
  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/)
  assert.doesNotMatch(html, /<script>alert\(1\)<\/script>/)

  const idleHtml = renderPreviewTab({ preview: createPreviewState() }, { messages: [{ role: "assistant", text: "Server at http://localhost:3000/app" }] })
  assert.match(idleHtml, /localhost:3000/)

  assert.match(linkMenu(new URL("http://localhost:5173/app"), false), /data-action="visit:preview"/)
  assert.doesNotMatch(linkMenu(new URL("https://example.org/app"), false), /data-action="visit:preview"/)
})

test("preview_bridge.js enforces token authentication, masks secrets/passwords, and executes DOM actions", async () => {
  const source = fs.readFileSync(path.join(ROOT, "src-tauri/src/preview_bridge.js"), "utf8")
  const posted = []
  const listeners = new Map()
  const addListener = (type, fn) => {
    if (!listeners.has(type)) listeners.set(type, [])
    listeners.get(type).push(fn)
  }
  const emit = (type, ev) => {
    for (const fn of listeners.get(type) || []) fn(ev)
  }

  let clicked = 0
  const passInput = {
    nodeType: 1,
    tagName: "INPUT",
    type: "password",
    id: "pwd",
    name: "password",
    className: "",
    value: "top-secret-123",
    disabled: false,
    isContentEditable: false,
    getAttribute: (k) => (k === "name" ? "password" : null),
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 30, right: 100, bottom: 30 }),
    scrollIntoView: () => {},
    focus: () => {},
    dispatchEvent: () => true,
    closest: () => null,
    parentElement: null,
  }
  const submitBtn = {
    nodeType: 1,
    tagName: "BUTTON",
    id: "go",
    className: "primary",
    innerText: "Submit",
    textContent: "Submit",
    disabled: false,
    getAttribute: () => null,
    getBoundingClientRect: () => ({ left: 0, top: 40, width: 80, height: 32, right: 80, bottom: 72 }),
    scrollIntoView: () => {},
    focus: () => {},
    click: () => { clicked++ },
    closest: () => null,
    parentElement: null,
  }

  const parentWin = { postMessage: (msg) => posted.push(msg) }
  const sandbox = {
    __OMH_CFG__: { token: "tok-123", targetOrigin: "http://localhost:5173", proxyOrigin: "http://127.0.0.1:55555" },
    URL,
    Date,
    Object,
    Array,
    String,
    Number,
    JSON,
    Error,
    Event: class Event { constructor(t) { this.type = t } },
    HTMLInputElement: class HTMLInputElement {},
    HTMLTextAreaElement: class HTMLTextAreaElement {},
    HTMLSelectElement: class HTMLSelectElement {},
    setTimeout: (fn) => { fn(); return 1 },
    clearTimeout: () => {},
    console: { error: () => {}, warn: () => {}, log: () => {} },
    document: {
      title: "Demo App",
      readyState: "complete",
      documentElement: { style: {}, appendChild: () => {}, scrollHeight: 1200 },
      querySelectorAll: (sel) => (sel === "#pwd" ? [passInput] : sel === "#go" ? [submitBtn] : [passInput, submitBtn]),
      querySelector: (sel) => (sel === "#pwd" ? passInput : sel === "#go" ? submitBtn : null),
      createElement: () => ({ setAttribute: () => {}, style: {}, textContent: "" }),
      addEventListener: () => {},
      removeEventListener: () => {},
    },
  }
  sandbox.window = {
    parent: parentWin,
    location: { href: "http://127.0.0.1:55555/login", origin: "http://127.0.0.1:55555", pathname: "/login", search: "", hash: "" },
    innerWidth: 1024,
    innerHeight: 768,
    scrollX: 0,
    scrollY: 0,
    history: { pushState: () => {}, replaceState: () => {}, back: () => {}, forward: () => {} },
    addEventListener: addListener,
    getComputedStyle: () => ({ display: "block", visibility: "visible", opacity: "1", color: "#000", backgroundColor: "#fff", fontSize: "14px", fontFamily: "sans-serif", padding: "0", margin: "0", borderRadius: "0" }),
    scrollTo: () => {},
    scrollBy: () => {},
    fetch: async () => ({ status: 401, ok: false, statusText: "Unauthorized" }),
  }
  vm.runInNewContext(source, sandbox)

  // Initial nav event rewrites proxy origin back to logical target origin.
  assert.equal(posted[0].type, "omh:nav")
  assert.equal(posted[0].url, "http://localhost:5173/login")

  // Network hook redacts sensitive query params.
  await sandbox.window.fetch("http://127.0.0.1:55555/api/me?token=secret123&page=1")
  const netMsg = posted.find(m => m.type === "omh:network")
  assert.equal(netMsg.status, 401)
  assert.equal(netMsg.ok, false)
  assert.match(netMsg.url, /token=%5BREDACTED%5D|token=\[REDACTED\]/)
  assert.doesNotMatch(netMsg.url, /secret123/)

  // Wrong token or wrong source is ignored completely.
  emit("message", { source: parentWin, data: { type: "omh:domAction", token: "wrong", action: "click", selector: "#go" } })
  emit("message", { source: {}, data: { type: "omh:domAction", token: "tok-123", action: "click", selector: "#go" } })
  assert.equal(clicked, 0)

  // Snapshot masks password input value.
  emit("message", { source: parentWin, data: { type: "omh:snapshot", token: "tok-123", reqId: "s1" } })
  const snapMsg = posted.find(m => m.type === "omh:snapshotResult")
  assert.equal(snapMsg.snapshot.elements[0].value, "••••")
  assert.doesNotMatch(JSON.stringify(snapMsg), /top-secret-123/)

  // Valid token executes click and fill (masking password in receipt).
  emit("message", { source: parentWin, data: { type: "omh:domAction", token: "tok-123", reqId: "a1", action: "click", selector: "#go" } })
  assert.equal(clicked, 1)
  emit("message", { source: parentWin, data: { type: "omh:domAction", token: "tok-123", reqId: "a2", action: "fill", selector: "#pwd", value: "new-secret-999" } })
  const fillRes = posted.filter(m => m.type === "omh:actionResult").at(-1)
  assert.equal(fillRes.ok, true)
  assert.match(fillRes.detail, /\[password\]/)
  assert.doesNotMatch(fillRes.detail, /new-secret-999/)
})
