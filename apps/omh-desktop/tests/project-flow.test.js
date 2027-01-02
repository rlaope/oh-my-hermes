import assert from "node:assert/strict"
import test from "node:test"
import { setImmediate as settle } from "node:timers/promises"

// Drive the real desktop event handlers and RPC client. Only the DOM and native
// host are replaced, in this Node test's own process.
test("a new chat can send directly or opt into a folder before its first send", async () => {
  const handlers = {}
  const addEventListener = (name, fn) => {
    handlers[name] = fn
  }
  const app = { addEventListener, innerHTML: "" }
  let menuHtml = "", menuWrites = 0
  const popup = {
    get innerHTML() { return menuHtml },
    set innerHTML(value) { menuWrites++; menuHtml = value },
  }
  const calls = []
  const zooms = []
  const released = []
  let holdSteer, resumeSteer, finishInstall, holdActivity, resumeActivity, holdPrompt, resumePrompt
  let windowCloses = 0, finishRestart, restarts = 0
  const paramsFor = (method) => calls.filter((r) => r.method === method).map((r) => r.params)
  const profile = { name: "default", configured: true, omh: true }
  const model = { model: "selected", provider: "local" }
  const sessions = []
  const picks = [["/work/selected"], []]
  const tauri = {
    event: { listen: addEventListener },
    core: {
      async invoke(name, args) {
        if (name === "desktop_zoom") return zooms.push(args.percent)
        if (name === "desktop_reconnect") {
          restarts++
          return new Promise(resolve => { finishRestart = resolve })
        }
        if (name === "desktop_check_updates")
          return { desktop: "0.2.0", currentDesktop: "0.1.0", hermes: "", omh: "7.0.3", unavailable: [], canUpdateDesktop: true }
        if (name === "desktop_update" && args.target === "desktop")
          return new Promise(resolve => { finishInstall = resolve })
        if (name === "desktop_update") return { steps: [{target:args.target,ok:true}] }
        if (name === "desktop_close_window") return ++windowCloses
        if (name === "desktop_diagnostics")
          return { version: "0.1.25", os: "macos", arch: "aarch64", adapterRunning: true, log: "adapter ready\n", logBytes: 14, truncated: false }
        if (name === "select_paths") {
          if (!args.folder) return ["/work/chart.png", "/work/brief.pdf"]
          return picks.shift()
        }
        if (name === "release_selection") return released.push(...args.paths)
        if (name === "paste_png") {
          assert.ok(args instanceof Uint8Array)
          return "/tmp/Pasted-1.png"
        }
        const { id, method, params } = args.request
        calls.push(args.request)
        if (method === "session.steer" && holdSteer) {
          holdSteer = false
          await new Promise(resolve => { resumeSteer = resolve })
        }
        if (method === "subagent.list" && holdActivity) {
          holdActivity = false
          await new Promise(resolve => { resumeActivity = resolve })
        }
        if (method === "prompt.submit" && holdPrompt) {
          holdPrompt = false
          await new Promise(resolve => { resumePrompt = resolve })
        }
        const replies = {
          environment: { profile: profile.name, profiles: [profile], hermes: true, version: "7.0.2", cwd: "/home" },
          connect: { model: "default", provider: "local", cwd: "/home" },
          "session.list": { sessions },
          "providers.usage": { available:true, accounts:[{provider:"openai-codex",index:1,windows:[{label:"Weekly",used_percent:58}]}] },
          "providers.spend": { providers:[] },
          "session.resume": {session_id: "new-" + params.session_id, stored_id: params.session_id,
            history: [
              {role:"tool",name:"edit_file",args:{path:"README.md"},content:{success:true,diff:"-Old heading\n+New heading"}},
              {role:"assistant",content:"Resumed from Hermes"},
            ]},
          "commands.catalog": {commands: [{name:"/docs", description:"Find docs", skill:true}]},
          "workspace.files": { files: [{ path: "src/app.js" }, { path: "README.md" }] },
          "session.search": { query: params.query || "", results: [{ session_id: "s1", title: "Matched thread", snippet: "found target" }] },
          "prompt.submit": { images: (params.attachments || []).filter(path => path.endsWith(".png"))
            .map((_, i) => ({ name: "upload_123.png", ref: "media-" + i })) },
          "model.options": { models: [model] },
          "model.switch": { info: model },
          "session.defaults": { reasoning_effort: "medium" },
          "model.reasoning": { info: { reasoning_effort: params.effort } },
          "session.yolo": { info: { yolo: params.enabled } },
        }
        if (method === "session.create") {
          const session_id = "s" + (sessions.length + 1)
          sessions.push({ id: session_id })
          replies[method] = { session_id, info: { ...params, cwd: params.cwd || "/private/chat" } }
        }
        handlers["omh-message"]({ payload: { id, result: replies[method] || {} } })
      },
    },
  }
  const store = new Map([["omh.desktop.lastRelease", "0.1.19"]])
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: { getItem: (key) => store.get(key), setItem: (key, value) => store.set(key, value) },
  })
  globalThis.window = { addEventListener, __TAURI__: tauri }
  Object.defineProperty(globalThis, "navigator", { value: { platform: "MacIntel" }, configurable: true })
  globalThis.HTMLElement = class {}
  globalThis.document = {
    addEventListener,
    documentElement: { addEventListener },
    hasFocus: () => true,
    createElement: () => ({setAttribute() {}, remove() {}}),
    body: { append() {} },
    querySelectorAll: () => [],
    querySelector: (key) => ({ "#app": app, "#popup": popup })[key],
  }
  const reducedMotion = { matches: true, addEventListener }
  globalThis.matchMedia = query => query === "(prefers-reduced-motion: reduce)"
    ? reducedMotion : { matches: true, addEventListener }
  globalThis.cancelAnimationFrame = () => {}

  const draft = Object.assign(new HTMLElement(), { id: "draft" })
  const draftText = () => app.innerHTML.match(/id="draft"[^>]*>([^<]*)<\/textarea>/)?.[1]
  function expectLocation(name) {
    const strip = app.innerHTML.match(/class="draftLocation">(.*?)<\/div>/s)?.[1]
    assert.match(strip, />This Computer</)
    assert.equal(strip.match(/data-action="project"[^>]*><span[^>]*>([^<]*)</)?.[1], name)
    assert.equal(app.innerHTML.match(/data-action="project"/g)?.length, 1)
    assert.doesNotMatch(app.innerHTML, /class="subject clip"|projectChoice/)
  }
  function type(value) {
    draft.value = value
    handlers.input({ target: draft })
  }
  async function enter() {
    handlers.keydown({ key: "Enter", target: draft, preventDefault() {} })
    await settle()
  }
  async function click(action) {
    assert.ok(app.innerHTML.includes('data-action="' + action + '"'), "missing control " + action)
    handlers.click({ target: { closest: () => ({ dataset: { action } }) } })
    await settle()
  }
  await import("../ui/desktop.js")
  await settle()
  assert.deepEqual(paramsFor("connect"), [{ profile: "default" }])
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="What’s new"/)
  await click("close")
  assert.doesNotMatch(app.innerHTML, /class="releaseNotes"/)
  await command("closeTab")
  assert.equal(windowCloses, 1)
  assert.doesNotMatch(app.innerHTML, /data-action="send"[^>]*disabled/)
  const priorAppearance = store.get("omh.desktop.appearance.v1")
  for (const key of ["=", "+", "-", "0"]) {
    let prevented = false
    handlers.keydown({ key, metaKey:true, target:draft, preventDefault() { prevented = true } })
    assert.equal(prevented, true)
    await settle()
  }
  assert.deepEqual(zooms, [105,110,105,100])
  assert.equal(store.get("omh.desktop.appearance.v1"), priorAppearance)
  await click("grouping")
  await click("refresh")
  assert.equal(paramsFor("session.list").length, 2)
  await click("showUpdatePrompt")
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="Update Desktop\?"/)
  assert.equal(finishInstall, undefined)
  await click("confirm")
  handlers["desktop-update"]({ payload: { target: "desktop", state: "running", phase: "Verifying Desktop" } })
  assert.match(app.innerHTML, /role="dialog".*Verifying Desktop/s)
  finishInstall({ steps: [{ target: "desktop", ok: true }] })
  await settle()
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="Restart Desktop\?"/)
  await click("close")
  assert.doesNotMatch(app.innerHTML, /data-action="showUpdatePrompt"/)
  assert.doesNotMatch(app.innerHTML, /data-action="accountUsage"/)
  await click("search")
  assert.match(app.innerHTML, /data-action="accountUsage"/)
  await click("accountUsage")
  assert.match(app.innerHTML, /class="row usageSource".*data-action="providerUsage".*42% left/s)
  assert.doesNotMatch(app.innerHTML, /usagePage/)
  await click("providerUsage")
  assert.match(app.innerHTML, /usagePage.*42% left/s)
  assert.equal(paramsFor("providers.usage").length, 1)
  await click("usageView:costs")
  assert.match(app.innerHTML, /No cost records/)
  await click("versions")
  await click("restart")
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="Restart Desktop\?"/)
  await click("close")
  await click("backToChat")
  assert.doesNotMatch(app.innerHTML, /role="dialog"|class="versionsPane"/)
  assert.doesNotMatch(app.innerHTML, /groupBy:status/)
  expectLocation("No Project")
  await click("add")
  assert.equal(app.innerHTML.match(/data-action="project"/g)?.length, 2)
  assert.match(app.innerHTML, /data-action="project"[^>]*>(?:(?!<\/button>).)*Add folder…/s)
  await click("add")
  assert.match(app.innerHTML, /data-action="mic"/)
  assert.match(app.innerHTML, /Reasoning effort · Medium/)
  assert.doesNotMatch(app.innerHTML, /data-action="effort"/)
  await click("models")
  assert.match(app.innerHTML, /Model &amp; reasoning/)
  assert.match(app.innerHTML, /id="modelQuery".*data-action="refreshModels".*class="modelRows scroll"/s)
  assert.match(app.innerHTML, /data-action="model:0"[^>]+aria-pressed="false"/)
  await click("models")
  await click("models")
  assert.equal(paramsFor("model.options").length, 1)
  await click("model:0")
  assert.match(app.innerHTML, /data-action="model:0"[^>]+aria-pressed="true"/)
  assert.match(app.innerHTML, /class="effortLegend".*selected.*aria-label="Reasoning effort".*Use model/s)
  assert.deepEqual(paramsFor("model.switch"), [])
  await click("effortChoice:3")
  assert.match(app.innerHTML, /selected · Reasoning effort · High/)
  type("keep this draft")
  await command("closeTab")
  assert.match(app.innerHTML, /Close the window\?/)
  assert.equal(windowCloses, 1)
  await click("close")
  assert.deepEqual(paramsFor("session.create"), [])
  assert.deepEqual(paramsFor("prompt.submit"), [])
  assert.deepEqual(paramsFor("model.switch"), [])
  assert.match(app.innerHTML, /keep this draft/)
  await click("settings")
  await click("general")
  await click("yolo")
  await click("close")
  assert.doesNotMatch(app.innerHTML, /Disable YOLO/)
  await click("yolo")
  await click("confirm")
  assert.match(app.innerHTML, /Disable YOLO/)
  await click("backToChat")
  assert.deepEqual(paramsFor("session.yolo"), [])
  assert.deepEqual(paramsFor("session.create"), [])
  await enter()
  assert.doesNotMatch(app.innerHTML, /draftLocation|projectChoice|\/private\/chat/)
  assert.equal(paramsFor("model.reasoning")[0].effort, "high")
  assert.deepEqual(paramsFor("session.yolo"), [{ enabled: true, confirmed: true, session_id: "s1" }])
  assert.ok(calls.findIndex((r) => r.method === "session.yolo") < calls.findIndex((r) => r.method === "prompt.submit"))
  await click("settings")
  assert.match(app.innerHTML, /data-action="memory"/)
  await click("general")
  await click("yolo")
  assert.equal(paramsFor("session.yolo")[1].enabled, false)
  assert.match(app.innerHTML, /Typing particles/)
  await click("backToChat")
  assert.match(app.innerHTML, /keep this draft/)
  assert.deepEqual(paramsFor("session.create"), [{ project: "none" }])
  assert.equal(paramsFor("model.switch")[0].model, model.model)
  assert.deepEqual(paramsFor("prompt.submit"), [
    { session_id: "s1", text: "keep this draft", attachments: [] },
  ])

  for (const [i, action] of ["browseProject", "recentProject:0"].entries()) {
    await click("new")
    expectLocation("No Project")
    assert.doesNotMatch(app.innerHTML, /data-action="send"[^>]*disabled/)
    type("folder chat")
    if (i) await click("add")
    await click("project")
    assert.match(app.innerHTML, /class="pop scroll projectPop"/)
    assert.equal(paramsFor("session.create").length, i + 1)
    assert.equal(draftText(), "folder chat")
    await click(action)
    expectLocation("selected")
    assert.equal(draftText(), "folder chat")
    assert.equal(paramsFor("session.create").length, i + 1)
    assert.equal(paramsFor("prompt.submit").length, i + 1)
    await enter()
    assert.doesNotMatch(app.innerHTML, /draftLocation/)
    assert.match(app.innerHTML, /projectChoice.*?>selected</s)
    assert.deepEqual(paramsFor("session.create")[i + 1], { project: "folder", cwd: "/work/selected" })
    assert.equal(paramsFor("prompt.submit").length, i + 2)
    assert.equal(paramsFor("prompt.submit").at(-1).text, "folder chat")
  }
  await click("grouping")
  handlers.keydown({ key: "Escape" })
  await settle()
  assert.doesNotMatch(app.innerHTML, /groupBy:projects/)
  await click("grouping")
  await click("groupBy:projects")
  assert.doesNotMatch(app.innerHTML, /groupBy:projects/)
  assert.match(app.innerHTML, /No project/)
  assert.match(app.innerHTML, /New chat in \/work\/selected/)
  await click("newHere:0")
  expectLocation("selected")
  type("change my workspace")
  await click("project")
  await click("noProject")
  expectLocation("No Project")
  assert.equal(draftText(), "change my workspace")
  type("")
  assert.equal(paramsFor("session.create").length, 3)
  await click("grouping")
  await click("groupBy:status")
  await click("new")
  type("/dag new task")
  await command("project")
  assert.match(app.innerHTML, /class="pop scroll projectPop"/)
  await click("project")
  assert.doesNotMatch(app.innerHTML, /class="pop scroll projectPop"/)
  handlers.keydown({ key: "o", code: "KeyO", metaKey: true, preventDefault() {} })
  await settle()
  await click("browseProject")
  assert.equal(draftText(), "/dag new task")
  expectLocation("No Project")
  assert.deepEqual(paramsFor("tasks.command"), [])
  assert.equal(paramsFor("session.create").length, 3)
  assert.equal(paramsFor("connect").length, 1)
  type("")
  await click("add")
  await click("attach")
  assert.match(app.innerHTML, /data-selection="true".*chart.png/)
  assert.match(app.innerHTML, /data-action="remove:0"/)
  assert.match(app.innerHTML, /brief.pdf/)
  handlers["tauri://drag-drop"]({ payload: { paths: ["/work/chart.png", "/work/readme.md"] } })
  await click("remove:0")
  assert.deepEqual(released, ["/work/chart.png"])
  handlers.paste({ target: draft, preventDefault() {}, clipboardData: {
    files: [new Blob(["clipboard bytes"], { type: "image/png" })],
  } })
  await settle()
  assert.match(app.innerHTML, /Pasted-1.png/)
  assert.match(app.innerHTML, /Please review the attached files/)
  await enter()
  assert.deepEqual(paramsFor("session.create").at(-1), { project: "none" })
  assert.deepEqual(paramsFor("prompt.submit").at(-1), {
    session_id: "s4", text: "Please review the attached files.",
    attachments: ["/work/brief.pdf", "/work/readme.md", "/tmp/Pasted-1.png"],
  })
  assert.deepEqual(released, ["/work/chart.png", "/work/brief.pdf", "/work/readme.md", "/tmp/Pasted-1.png"])

  assert.match(app.innerHTML, /data-gallery="sent-.*data-photo="media-0" data-name="Pasted-1.png"/s)
  assert.doesNotMatch(app.innerHTML, /data-selection="true"|upload_123|\/tmp\/Pasted/)
  assert.match(app.innerHTML, /brief.pdf.*readme.md/s)

  // Exercise menu events and the keyboard fallback against the same renderer.
  async function command(payload) {
    handlers["desktop-shortcut"]({ payload })
    await settle()
  }
  await command("newTab")
  assert.doesNotMatch(app.innerHTML, /chatTabs|Conversation tabs|class="icon addTab"/)
  expectLocation("No Project")
  assert.doesNotMatch(app.innerHTML, /data-action="send"[^>]*disabled/)
  type("first draft")
  let prevented = false
  handlers.keydown({ key: "ㅅ", code: "KeyT", metaKey: true, preventDefault() { prevented = true } })
  await settle()
  assert.ok(prevented)
  assert.equal(draftText(), "")
  assert.match(app.innerHTML, /aria-label="Drafts".*first draft/s)
  type("second draft")
  await command("previousTab")
  assert.equal(draftText(), "first draft")
  await command("closeTab")
  assert.equal(draftText(), "second draft")
  await command("reopenTab")
  assert.equal(draftText(), "first draft")
  handlers.compositionstart()
  await command("newTab")
  handlers.compositionend()
  await command("shortcuts")
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="Keyboard shortcuts"/)
  await command("newTab")
  handlers.keydown({ key: "Escape" })
  assert.equal(draftText(), "first draft")
  await command("new")
  assert.doesNotMatch(app.innerHTML, /data-action="send"[^>]*disabled/)
  await command("previousTab")
  assert.equal(draftText(), "first draft")
  await command("commands")
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="Find a command"/)
  assert.doesNotMatch(app.innerHTML.split('role="dialog"').at(-1), /data-action="session:/)
  await command("closeTab")
  assert.equal(draftText(), "first draft")
  assert.equal(paramsFor("session.create").length, 4)
  assert.deepEqual(paramsFor("session.resume"), [])
  assert.equal(paramsFor("prompt.submit").length, 4)
  assert.equal(windowCloses, 1)

  // A background request opens the original tab. A cancelled request cannot
  // trigger a reply or redirect to a newer card in that tab.
  const incoming = (event, params) => handlers["omh-message"]({ payload: { event, params } })
  const request = { session_id: "s1", request_id: "req:1", kind: "approval", prompt: "Inspect release files?" }
  incoming("decision", request)
  await command("attention")
  assert.match(app.innerHTML, /aria-label="Inbox"/)
  assert.match(app.innerHTML, /Inspect release files/)
  incoming("request.cancel", request)
  assert.match(app.innerHTML, /All caught up/)
  incoming("decision", { ...request, request_id: "req:2", kind: "clarify", prompt: "Which build?" })
  await click("openRequest:" + encodeURIComponent(JSON.stringify(["s1", "req:2"])))
  assert.match(app.innerHTML, /Which build/)
  assert.doesNotMatch(app.innerHTML, /aria-label="Inbox".*class="dialog/s)
  assert.deepEqual(paramsFor("decision"), [])
  assert.deepEqual(paramsFor("session.resume"), [])
  incoming("request.cancel", { ...request, request_id:"req:2" })
  type("")
  const priorCalls = paramsFor("prompt.submit").length
  incoming("message.start", { session_id: "s1", turn_id: "hint-turn" })
  incoming("message.complete", { session_id: "s1", turn_id: "hint-turn", text: "Ready.",
    next_prompt: "Review the output", prompt_hints: true })
  assert.equal(draftText(), "")
  handlers.keydown({ key: "Tab", target: draft, preventDefault() {} })
  assert.equal(draftText(), "Review the output")
  assert.equal(paramsFor("prompt.submit").length, priorCalls)
  const idleWrites = menuWrites
  type("normal draft")
  assert.equal(menuWrites, idleWrites)
  type("$do")
  assert.match(popup.innerHTML,/\$docs/)
  type("plain text again")
  assert.equal(popup.innerHTML, "")
  type("$do")
  assert.match(popup.innerHTML,/\$docs/)
  await enter()
  assert.match(app.innerHTML, /\$docs /)
  type("$docs compare files")
  await enter()
  assert.deepEqual(paramsFor("slash"), [{ session_id: "s1", text: "/docs compare files" }])
  type("keep through the restart")
  await click("settings")
  await click("versions")
  await click("whatsNew")
  assert.match(app.innerHTML, /class="releaseNotes"/)
  await click("close")
  await click("update:omh")
  await click("confirm")
  assert.equal(restarts,1)
  // A second disconnect while the native adapter is being swapped must not
  // consume the only retry. Hold it longer than the first retry delay.
  handlers["omh-disconnected"]()
  await new Promise(resolve => setTimeout(resolve, 710))
  finishRestart()
  await new Promise(resolve => setTimeout(resolve, 790))
  assert.deepEqual(paramsFor("connect"), [{ profile: "default" }, { profile: "default", recovering: true }])
  assert.equal(restarts,1)
  assert.ok(paramsFor("session.resume").some(p => p.session_id === "s1"))
  assert.doesNotMatch(app.innerHTML, /Reconnecting/)
  assert.doesNotMatch(app.innerHTML, /class="releaseNotes"/)
  await click("backToChat")
  assert.match(app.innerHTML,/Resumed from Hermes/)
  assert.doesNotMatch(app.innerHTML, /draftLocation/)
  assert.equal(draftText(),"keep through the restart")
  handlers.compositionstart({target:draft})
  type("한글 입력")
  await click("review")
  assert.doesNotMatch(app.innerHTML, /role="dialog"/)
  handlers.compositionend()
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="Review changes".*README\.md.*New heading/s)
  await click("close")
  assert.equal(draftText(), "한글 입력")
  await click("review")
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="Review changes"/)
  handlers.keydown({ key: "Escape" })
  assert.doesNotMatch(app.innerHTML, /role="dialog"/)
  // Native close request respects active drafts and confirms before closing.
  await handlers["desktop-close-requested"]()
  assert.match(app.innerHTML, /Close the window\?/)
  await click("close")
  assert.equal(windowCloses, 1)
  // compositionend preserves committed CJK draft even if a deferred render runs before input fires.
  handlers.compositionstart({ target: draft })
  draft.value = "최종 한글"
  await click("review")
  handlers.compositionend({ target: draft })
  await click("close")
  assert.equal(draftText(), "최종 한글")
  assert.equal(paramsFor("prompt.submit").length,4)
  assert.equal(paramsFor("slash").length,1)
  assert.equal(paramsFor("session.create").length,4)

  const before = paramsFor("subagent.list").length
  holdActivity = true
  await command("overview")
  for (let i = 0; i < 6; i++) {
    await click("overviewMenu")
    await click("activityRefresh")
  }
  assert.equal(paramsFor("subagent.list").length, before + 1)
  resumeActivity()
  await settle()
  assert.equal(paramsFor("subagent.list").length, before + 2)
  await command("overview")

  // A new draft typed during acknowledgement survives a restart, even when
  // the separate preference for retaining interrupted submissions is off.
  await click("settings")
  await click("versions")
  await click("toggleDrafts")
  await click("backToChat")
  const record = () => store.get("omh.desktop.reopen.v1.default")
  holdPrompt = true
  type("awaiting acknowledgement")
  await enter()
  assert.doesNotMatch(record(), /awaiting acknowledgement/)
  type("edited during submission")
  assert.match(record(), /edited during submission/)
  resumePrompt()
  await settle()
  assert.equal(draftText(), "edited during submission")
  assert.match(record(), /edited during submission/)
  type("")

  // Phase 1 workbench flows: @ mention, FIFO prompt queue auto-drain & error pause, Cmd+F search, diagnostics log
  type("check @app")
  await new Promise(resolve => setTimeout(resolve, 200))
  assert.match(popup.innerHTML, /src\/app\.js/)
  await enter()
  assert.equal(draftText(), "check @src/app.js ")
  type("")

  await click("search")
  for (const action of ["share", "fork", "gateway"])
    assert.ok(app.innerHTML.includes('data-action="' + action + '"'))
  await click("share")
  assert.match(app.innerHTML, /role="dialog"[^>]*aria-label="Share conversation"/)
  await click("close")
  const beforeQueue = paramsFor("prompt.submit").length
  incoming("message.start", { session_id: "new-s1", turn_id: "q-turn-1" })
  type("추가 지시")
  await click("send")
  type("한 번 더")
  await enter()
  assert.deepEqual(paramsFor("session.steer").map(p => p.text), ["추가 지시", "한 번 더"])
  assert.deepEqual(paramsFor("session.interrupt"), [])
  assert.doesNotMatch(app.innerHTML, /Interruption requested|Reply interrupted|promptQueue/)
  await click("settings")
  await click("general")
  await click("queueFollowups")
  assert.equal(store.get("omh.desktop.queueFollowups"), "on")
  await click("backToChat")
  type("send first")
  await enter()
  type("follow up one")
  await click("send")
  assert.match(app.innerHTML, /Queued · 2/)
  assert.ok(app.innerHTML.indexOf("queueSteer:0") < app.innerHTML.indexOf('id="draft"'))
  await click("queueSteer:0")
  assert.equal(paramsFor("session.steer").at(-1).text, "send first")
  assert.deepEqual(paramsFor("session.interrupt"), [])
  assert.doesNotMatch(app.innerHTML, /Interruption requested|Reply interrupted/)
  await click("settings")
  await click("general")
  await click("queueFollowups")
  await click("backToChat")
  assert.equal(draftText(), "")
  assert.match(app.innerHTML, /Queued · 1/)
  type("follow up two")
  handlers.keydown({ key: "Enter", metaKey: true, target: draft, preventDefault() {} })
  await settle()
  assert.match(app.innerHTML, /Queued · 2/)
  incoming("message.complete", { session_id: "new-s1", turn_id: "q-turn-1", text: "Done one" })
  await new Promise(resolve => setTimeout(resolve, 80))
  assert.equal(paramsFor("prompt.submit").length, beforeQueue + 1)
  assert.equal(paramsFor("prompt.submit").at(-1).text, "follow up one")
  incoming("message.start", { session_id: "new-s1", turn_id: "q-turn-2" })
  incoming("error", { session_id: "new-s1", turn_id: "q-turn-2", error: "Provider error" })
  await new Promise(resolve => setTimeout(resolve, 80))
  assert.equal(paramsFor("prompt.submit").length, beforeQueue + 1)
  assert.match(app.innerHTML, /Queue paused/)
  await click("queueRemove:0")
  assert.doesNotMatch(app.innerHTML, /promptQueue/)

  // Cmd+F opens in-conversation search bar and Escape closes it
  handlers.keydown({ key: "f", code: "KeyF", metaKey: true, target: draft, preventDefault() {} })
  await settle()
  assert.match(app.innerHTML, /id="chatSearchInput"/)
  handlers.keydown({ key: "Escape", target: draft, preventDefault() {} })
  await settle()
  assert.doesNotMatch(app.innerHTML, /id="chatSearchInput"/)

  // Settings -> Updates exposes Diagnostics modal
  await click("settings")
  await click("versions")
  await click("showDiagnostics")
  assert.match(app.innerHTML, /Diagnostics log/)
  assert.match(app.innerHTML, /adapter ready/)
  await click("close")

  assert.equal(paramsFor("prompt.submit").length, 6)
  assert.equal(paramsFor("slash").length, 1)
  assert.equal(paramsFor("session.create").length, 4)

  // Finishing IME must resume a reveal even with no deferred render or event.
  await click("backToChat")
  const frames = new Map()
  let frameId = 0, clock = performance.now()
  globalThis.requestAnimationFrame = fn => { frames.set(++frameId, fn); return frameId }
  globalThis.cancelAnimationFrame = id => frames.delete(id)
  const frame = () => {
    clock += 17
    const callbacks = [...frames.values()]
    frames.clear()
    for (const callback of callbacks) callback(clock)
  }
  reducedMotion.matches = false
  incoming("message.start", { session_id: "new-s1", turn_id: "ime-reveal" })
  incoming("message.complete", { session_id: "new-s1", turn_id: "ime-reveal", text: "한글 입력이 끝난 뒤에도 마지막 답변이 부드럽게 끝까지 나타나야 합니다." })
  await new Promise(resolve => setTimeout(resolve, 100))
  assert.match(app.innerHTML, /data-reveal=/)
  assert.equal(frames.size, 1)
  handlers.compositionstart({ target: draft })
  frame()
  assert.equal(frames.size, 0)
  handlers.compositionend({ target: draft })
  assert.equal(frames.size, 1)
  for (let n = 0; frames.size && n < 120; n++) frame()
  assert.equal(frames.size, 0)
  assert.doesNotMatch(app.innerHTML, /data-reveal=/)
  assert.match(app.innerHTML, /한글 입력이 끝난 뒤에도 마지막 답변이 부드럽게 끝까지 나타나야 합니다\./)

  reducedMotion.matches = true
  incoming("message.start", { session_id: "new-s1", turn_id: "reconnect-queue" })
  type("check receipt before resending")
  handlers.keydown({ key: "Enter", metaKey: true, target: draft, preventDefault() {} })
  await settle()
  holdSteer = true
  await click("queueSteer:0")
  const sentCount = paramsFor("session.steer").length
  handlers["omh-disconnected"]()
  resumeSteer()
  await new Promise(resolve => setTimeout(resolve, 1300))
  assert.equal(paramsFor("session.steer").length, sentCount)
  assert.match(app.innerHTML, /Queue paused[^]*queueEdit:0[^>]*>check receipt before resending/)
})
