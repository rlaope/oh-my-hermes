import assert from "node:assert/strict"
import test from "node:test"
import { settingsPage } from "../ui/controls.js"
import { conversation } from "../ui/state.js"
import { requestUpdate, versionsPage } from "../ui/updates.js"

const success = target => ({ target, ok: true, message: "Update finished." })

function setup() {
  const c = conversation()
  const s = {
    c, tabs: [c], closedTabs: [], open: [], sessions: [], page: "versions",
    profile: "work", epoch: 1, connected: true, updating: "", updateSteps: [], updateError: "",
    env: { hermes_version: "v1.2", version: "7.0.0" },
    updateAvailable: { hermes: "1.3", omh: "7.0.1", desktop: "", unavailable: [] },
  }
  const calls = []
  const notices = []
  const frames = []
  const actions = {
    confirmAction: (title, text, label, accept) => ({ title, text, label, accept }),
    render: () => frames.push(versionsPage(s)),
    notify: message => { notices.push(message) },
    invoke: async (name, params) => {
      calls.push([name, params])
      const targets = params.target === "both" ? ["hermes", "omh"] : [params.target]
      return { steps: targets.map(success) }
    },
    recover: async force => { calls.push(["recover", force, s.updating]) },
  }
  const request = target => requestUpdate(s, target, actions)
  return { s, calls, notices, frames, actions, request }
}

test("Settings never runs current or unchecked components, including through Update both", async () => {
  const { s, request, calls } = setup()
  s.env = { hermes_version: "1.1.2", version: "7.0.2" }
  s.desktopVersion = "0.1.24"
  const checked = { hermes: "", omh: "", desktop: "", unavailable: [] }
  for (const result of [null, checked, { ...checked, unavailable: ["hermes"] }]) {
    s.updateAvailable = result
    for (const target of ["both", "hermes", "omh"]) assert.equal(request(target), undefined)
    const html = versionsPage(s)
    assert.doesNotMatch(html, /data-action="update:/)
    if (result) assert.equal(html.match(/>Up to date</g).length, result.unavailable.length ? 2 : 3)
    if (result?.unavailable.length) assert.match(html, /Check unavailable/)
  }
  for (const target of ["hermes", "omh"]) {
    s.updateAvailable = { ...checked, [target]: "8.0.0" }
    assert.doesNotMatch(versionsPage(s), /data-action="update:both"/)
    assert.equal(request("both"), undefined)
    const open = request(target)
    s.updateAvailable = checked
    await open.accept()
    s.updateAvailable = { ...checked, [target]: "8.0.0" }
    s.updateChecking = true
    assert.equal(request(target), undefined)
    s.updateChecking = false
  }
  assert.deepEqual(calls, [])
  await request("omh").accept()
  assert.deepEqual(calls[0], ["desktop_update", { target: "omh", confirmed: true }])
})

test("non-Mac and non-standard installs get downloads, never a Mac install attempt", () => {
  for (const limits of [{setupAvailable:false}, {setupAvailable:true,canUpdateDesktop:false}]) {
    const { s, calls, notices, request } = setup()
    Object.assign(s, limits, {desktopVersion:"0.1.16",updateAvailable:{desktop:"0.1.17"}})
    assert.match(versionsPage(s), /data-action="desktopDownloads"/)
    assert.doesNotMatch(versionsPage(s), /data-action="update:desktop"/)
    request("desktop")
    assert.match(notices[0], /Open Downloads/)
    assert.deepEqual(calls, [])
  }
})

test("installed versions and draft opt-in explain local storage and never expose chat content", () => {
  const { s } = setup()
  s.c.draft = "private draft"
  s.c.files.push("/private/photo.png")
  const html = settingsPage(s)
  assert.match(html, /data-action="versions" class="settingsTab selected"/)
  assert.match(html, /generalPane scroll versionsPane/)
  assert.match(html, /Hermes Agent.*v1\.2.*Oh-My-Hermes.*7\.0\.0/)
  assert.match(html, /hermes update.*omh update.*reconnects automatically.*Shared gateways.*restart later/)
  assert.match(html, /data-action="toggleDrafts"[^>]*aria-pressed="false"/)
  assert.match(html, /open session IDs.*plaintext.*this profile.*Attachments are never saved.*never sent automatically/)
  assert.doesNotMatch(html, /private draft|photo.png/)
  s.saveDrafts = true
  s.env.hermes_version = "<unsafe>"
  s.env.version = ""
  s.updateError = "<error>"
  const second = versionsPage(s)
  assert.match(second, /data-action="toggleDrafts"[^>]*aria-pressed="true"/)
  assert.match(second, /&lt;unsafe&gt;.*Version unavailable.*role="alert">&lt;error&gt;/)
  assert.doesNotMatch(second, /<unsafe>|<error>/)
})

test("each action requires consent, starts on its selected tool and reconnects once after success", async () => {
  for (const target of ["hermes", "omh", "both"]) {
    const { s, calls, request, frames } = setup()
    const dialog = request(target)
    assert.deepEqual(calls, [])
    assert.match(dialog.text, /Shared gateways keep running/)
    assert.equal(dialog.text.includes("hermes update"), target !== "omh")
    assert.equal(dialog.text.includes("omh update"), target !== "hermes")
    assert.ok(versionsPage(s).includes('data-action="update:' + target + '"'))
    const result = dialog.accept()
    assert.equal(s.updating, target === "omh" ? "omh" : "hermes")
    assert.match(frames[0], /role="status".*Updating…/)
    assert.equal(frames[0].match(/data-action="update:\w+"[^>]*disabled/g).length, 3)
    await result
    await dialog.accept()
    assert.deepEqual(calls, [["desktop_update", { target, confirmed: true }], ["recover", true, ""]])
    assert.equal(s.updateError, "")
    assert.match(frames.at(-1), /Finished/)
    assert.doesNotMatch(frames.at(-1), /Updating…/)
  }
})

test("pending work anywhere in the profile blocks all targets and is rechecked after consent", async () => {
  const changes = [
    s => { s.c.pending = true },
    s => { s.c.pasting = true },
    s => { s.c.creating = Promise.resolve() },
    s => { s.closedTabs.push({ running: true }) },
    s => { s.open.push({ decisions: [{ request_id: "a" }] }) },
    s => { s.tabs.push({ activeAgents: new Set(["a"]) }) },
    s => { s.c.tasks.dag = { status: "running" } },
    s => { s.c.tasks.dag = { nodes: [{ status: "running" }] } },
    s => { s.c.tasks.persistent = { status: "armed" } },
    s => { s.c.tasks.persistent = { status: "running" } },
    s => { s.c.tasks.background = [{ kanban_status: "running" }] },
    s => { s.sessions.push({ active: true }) },
    s => { s.sessions.push({ running: true }) },
    s => { s.sessions.push({ needs_you: true }) },
    s => { s.restoring = true },
    s => { s.updating = "hermes" },
    s => { s.busy = "Saving" },
    s => { s.routing = { pending: true } },
    s => { s.connected = false },
  ]
  for (const change of changes) {
    const { s, request, calls, notices } = setup()
    const dialog = request("both")
    change(s)
    assert.equal(request("omh"), undefined)
    await dialog.accept()
    assert.deepEqual(calls, [])
    assert.equal(notices.length, 2)
    assert.equal(versionsPage(s).match(/data-action="update:\w+"[^>]*disabled/g).length, 3)
  }
})

test("unknown commands, changed profiles and fresh connections cannot reuse a confirmation", async () => {
  const { s, request, calls } = setup()
  for (const target of ["all", "toString", "", "hermes --force", ["omh"]]) assert.equal(request(target), undefined)
  const first = request("both")
  s.profile = "other"
  await first.accept()
  const second = request("hermes")
  s.epoch++
  await second.accept()
  assert.deepEqual(calls, [])
})

test("a partial failure shows both outcomes and reconnects after a successful first step", async () => {
  const { s, request, actions, calls } = setup()
  actions.invoke = async () => {
    s.updating = "omh"
    s.updateSteps = [success("hermes")]
    assert.match(versionsPage(s), /Hermes Agent.*Finished.*Oh-My-Hermes.*Updating…/)
    return { steps: [...s.updateSteps, { target: "omh", ok: false, message: "Run omh doctor." }] }
  }
  await request("both").accept()
  assert.deepEqual(calls, [["recover", true, ""]])
  assert.match(versionsPage(s), /Finished.*Failed.*role="alert">Run omh doctor\./)
  assert.equal(s.updating, "")
})

test("an unsuccessful first step never claims the second ran or reconnects an intact session", async () => {
  const { s, request, actions, calls } = setup()
  actions.invoke = async () => ({ steps: [{ target: "hermes", ok: false, message: "Update interrupted." }] })
  await request("both").accept()
  assert.equal(s.updateError, "Update interrupted.")
  assert.doesNotMatch(versionsPage(s), /Finished|Updating…/)
  actions.invoke = async () => ({ steps: [] })
  await request("both").accept()
  assert.match(s.updateError, /result incomplete/)
  assert.deepEqual(s.updateSteps, [])
  assert.deepEqual(calls, [])
})

test("native rejection and reconnect failures remain visible without retrying the update", async () => {
  const { s, calls, request, actions } = setup()
  actions.invoke = async () => { throw Error("Not installed.") }
  await request("hermes").accept()
  assert.equal(s.updateError, "Not installed.")
  assert.equal(s.updating, "")
  assert.deepEqual(calls, [])
  actions.invoke = async () => {
    s.restoring = true
    throw "Connection lost."
  }
  actions.recover = async force => {
    calls.push(["recover", force, s.updating])
    throw Error("Reconnect failed.")
  }
  await request("omh").accept()
  assert.deepEqual(calls, [["recover", true, ""]])
  assert.equal(s.updateError, "Connection lost. Reconnect failed.")
})

test("activation with repairs pending reopens the updated adapter without claiming success", async () => {
  const { s, calls, actions, request } = setup()
  actions.invoke = async () => ({ steps: [{ target: "omh", ok: false, activated: true, message: "Run omh doctor" }] })
  await request("omh").accept()
  assert.deepEqual(calls, [["recover", true, ""]])
  assert.match(versionsPage(s), /Needs repair/)
  assert.match(s.updateError, /omh doctor/)
})

test("explicit local history can run the installed CLIs with an offline warning", async () => {
  const { s, request, calls } = setup()
  const old = request("hermes")
  s.offline = true
  await old.accept()
  assert.deepEqual(calls, [])
  const dialog = request("both")
  assert.match(dialog.text, /cannot check active work/)
  assert.match(versionsPage(s), /cannot check active work/)
  await dialog.accept()
  assert.deepEqual(calls, [["desktop_update", { target:"both", confirmed:true }], ["recover", true, ""]])
})
