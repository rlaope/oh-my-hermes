import assert from "node:assert/strict"
import test from "node:test"
import { conversation, observe } from "../ui/state.js"
import { transcript, toolInspector } from "../ui/render.js"
import { computerStage, computerStageAction } from "../ui/computerStage.js"

function chat() {
  const c = conversation({ session_id: "local" })
  observe(c, "message.start", { turn_id: "current" })
  return c
}

const start = (c, name, args, id = "a") => observe(c, "tool.start", { name, args, tool_id: id })
const complete = (c, name, result = { ok: true }, images = [], id = "a") =>
  observe(c, "tool.complete", { name, tool_id: id, result, images })
const frame = { ref: "chat-image:1", name: "Desktop.png" }

test("only a real computer start opens a virtual window, with no typed content or synthetic image", () => {
  const c = chat()
  observe(c, "tool.generating", { name: "computer_use" })
  assert.equal(computerStage(c), "")
  start(c, "computer_use", { action: "type", app: "TextEdit", text: "secret value" })
  assert.match(transcript(c), /computerStage compact live/)
  assert.match(computerStage(c), /Computer use.+TextEdit.+Typing/)
  assert.doesNotMatch(computerStage(c), /secret|<img|src=|iframe|data-photo/)
  observe(c, "decision", { request_id: "consent" })
  assert.equal(computerStage(c), "")
  observe(c, "decision.resolved", { request_id: "consent" })
  complete(c, "computer_use", { approved: false }, [frame])
  assert.equal(computerStage(c), "")
  assert.match(transcript(c), /Blocked/)
})

test("a successful capture opens a session gallery and stays labeled through the next action", () => {
  const c = chat()
  start(c, "computer_use", { action: "capture", app: "Aside" })
  complete(c, "computer_use", { meta: { screenshot_path: "/private/screen.png" } }, [frame])
  const done = computerStage(c)
  assert.match(done, /computerStage compact done/)
  assert.match(done, /data-action="photo" data-photo="chat-image:1"/)
  assert.match(done, /Last capture/)
  assert.doesNotMatch(done, /src=|private|screenGrid/)
  start(c, "computer_use", { action: "click", app: "Aside" }, "b")
  assert.match(computerStage(c), /data-photo="chat-image:1".+Clicking/)
  complete(c, "computer_use", { ok: true }, [{ ref: "chat-image:2" }], "b")
  assert.match(computerStage(c), /data-photo="chat-image:2"/)
  assert.doesNotMatch(computerStage(c), /chat-image:1/)
  observe(c, "message.complete", { turn_id: "current", text: "Finished" })
  assert.doesNotMatch(transcript(c), /computerStage/)
  assert.match(transcript(c), /data-photo="chat-image:2"/)
})

test("a new target, new chat turn, failed call or unsafe ref never borrows an old desktop capture", () => {
  for (const action of ["session", "turn", "target", "browser", "failure", "unsafe"]) {
    const c = chat()
    start(c, "computer_use", { action: "capture", app: "Aside", session: "A" })
    complete(c, "computer_use", { ok: action !== "failure", screenshot_path: "private.png" },
      action === "unsafe" ? [{ ref: "https://example.org/p.png" }] : [frame])
    if (action === "turn") observe(c, "message.start", { turn_id: "other" })
    start(c, action === "browser" ? "browser_exec" : "computer_use", {
      action: "click", session: action === "session" ? "B" : "A", app: action === "target" ? "Finder" : "Aside",
    }, "b")
    assert.match(computerStage(c), /screenGrid/, action)
    assert.doesNotMatch(computerStage(c), /data-photo|example.org|private/, action)
  }
})

test("browser scripts and desktop previews use observed verbs and public hosts only", () => {
  const c = chat()
  start(c, "functions.tool_call", { calls: [
    { name: "browser_exec", arguments: { code: "fill('secret')", session: "personal" } },
  ] })
  assert.match(computerStage(c), /Browser.+Running browser script/)
  assert.doesNotMatch(computerStage(c), /fill\(|secret|personal/)
  complete(c, "functions.tool_call")
  start(c, "drive_preview", { action: "type", selector: "#private", text: "secret" }, "b")
  assert.match(computerStage(c), /Preview.+Typing/)
  assert.doesNotMatch(computerStage(c), /private|secret/)
  complete(c, "drive_preview", { ok: true }, [], "b")
  start(c, "desktop_preview", { action: "open", url: "https://example.org/private?secret=true" }, "c")
  assert.match(computerStage(c), /Preview.+example.org.+Opening page/)
  assert.doesNotMatch(computerStage(c), /private|secret/)
  complete(c, "desktop_preview", { ok: true }, [], "c")
  start(c, "browser_navigate", { url: "https://user:secret@example.org/" }, "d")
  assert.doesNotMatch(computerStage(c), /secret|example.org/)
})

test("no stage for shell strings, ambiguous wrappers, stale or replayed calls and disconnected chats", () => {
  for (const [name, args] of [
    ["terminal", { command: "browser_exec()" }], ["mcp__other__computer_use", { action: "click" }],
    ["tool_call", { calls: [{ name: "computer_use" }, { name: "browser_exec" }] }],
  ]) {
    const c = chat()
    start(c, name, args)
    assert.equal(computerStage(c), "")
  }
  const c = chat()
  observe(c, "tool.start", { name: "computer_use", args: { action: "click" }, replayed: true })
  assert.equal(computerStage(c), "")
  start(c, "computer_use", { action: "program" })
  assert.match(computerStage(c), /Running computer script/)
  for (const state of [{ gap: true }, { running: false }, { readOnly: true }, { timingLive: false }])
    assert.equal(computerStage({ ...c, ...state }), "")
  observe(c, "error", { message: "disconnected" })
  assert.equal(computerStage(c), "")
})

test("out-of-order completion returns to the other live call and view controls stay local to the tab", () => {
  const c = chat(), other = chat()
  start(c, "computer_use", { action: "run_steps" })
  start(other, "computer_use", { action: "type" })
  start(c, "browser_exec", { code: "..." }, "b")
  assert.match(computerStage(c), /Running browser script/)
  complete(c, "browser_exec", { ok: true }, [frame], "b")
  assert.match(computerStage(c), /Running computer steps/)
  assert.doesNotMatch(computerStage(c), /data-photo/)
  let rendered = 0
  const render = () => rendered++
  computerStageAction(c, "size", render)
  assert.match(computerStage(c), /expanded live/)
  computerStageAction(c, "toggle", render)
  assert.match(computerStage(c), /minimized live.+Restore view/)
  assert.doesNotMatch(computerStage(c), /screenGrid|data-photo/)
  assert.match(computerStage(other), /compact live/)
  computerStageAction(c, "toggle", render)
  assert.match(computerStage(c), /compact live/)
  computerStageAction(c, "unknown", render)
  assert.equal(rendered, 3)
})

test("unverified browser captures explain the missing preview only in expanded details", () => {
  for (const path of [
    "/home/user/.config/browser-harness/tmp/p-0123456789ab/shot.png",
    "C:\\Users\\user\\.config\\browser-harness\\tmp\\p-0123456789ab\\shot.png",
    "/home/user/.hermes/cache/browser-use/workspace/local-a/report.png",
    "C:\\Users\\user\\.hermes\\cache\\browser-use\\workspace\\local-b\\report.png",
  ]) {
    const c = chat()
    start(c, "browser_exec", {})
    complete(c, "browser_exec", { success: true, screenshot_path: path })
    const restored = conversation({ history: [
      { role: "tool", name: "browser_exec", content: { meta: { screenshot_path: path } } },
    ] })
    for (const view of [c, restored]) {
      for (const html of [transcript(view), toolInspector(view, "browser")]) {
        assert.doesNotMatch(html, /data-photo=|Captured 1 image|Failed|Blocked/)
        assert.match(html, /<section class="toolBody">.*No saved preview.*browser workspace\./s)
        assert.doesNotMatch(html.split("</summary>")[0], /No saved preview/)
      }
    }
    const failed = chat()
    start(failed, "browser_exec", {})
    complete(failed, "browser_exec", { success: false, screenshot_path: path })
    assert.doesNotMatch(transcript(failed), /No saved preview|data-photo=/)
  }
})

test("browser tiles use the frozen capture handle and retain workspace image support", () => {
  const c = chat()
  start(c, "browser_exec", {})
  complete(c, "browser_exec", { screenshot_path: "/home/user/.config/browser-harness/tmp/p-0123456789ab/shot.png" }, [frame])
  for (const html of [computerStage(c), transcript(c), toolInspector(c, "browser")]) {
    assert.match(html, /data-photo="chat-image:1"/)
    assert.doesNotMatch(html, /data-photo="[^"]*shot\.png"|No saved preview/)
  }
  const restored = conversation({ history: [
    { role: "tool", name: "browser_exec", content: { screenshot_path: "reports/frame.png" } },
  ] })
  assert.match(toolInspector(restored, "browser"), /data-photo="reports\/frame\.png"/)
})

test("Browser inspector includes preview and computer screenshots without also listing scripts as terminal calls", () => {
  const c = conversation({ session_id: "local", history: [
    { role: "tool", name: "browser_exec", content: { ok: true }, images: [frame] },
    { role: "tool", name: "functions.tool_call", args: { calls: [{ name: "drive_preview", arguments: { action: "click" } }] }, content: { ok: true } },
    { role: "tool", name: "computer_use", args: { action: "capture" }, content: { ok: true }, images: [{ ref: "chat-image:2" }] },
    { role: "tool", name: "desktop_preview", args: { action: "read" }, content: { ok: true } },
    { role: "tool", name: "exec_command", args: { command: "ls" }, content: { exit_code: 0 } },
  ] })
  const browser = toolInspector(c, "browser")
  assert.match(browser, /Ran browser script.*data-gallery="inspect-0".*chat-image:1.*Clicked.*Captured screen.*chat-image:2.*Read page/s)
  assert.doesNotMatch(browser, /exec_command/)
  const terminal = toolInspector(c, "terminal")
  assert.match(terminal, /exec_command/)
  assert.doesNotMatch(terminal, /browser_exec|computer_use|preview|chat-image/)
  assert.equal(computerStage(c), "")
})
