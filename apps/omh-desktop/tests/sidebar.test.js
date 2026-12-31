import test from "node:test"
import assert from "node:assert/strict"
import { grouping, sessionGroups, sidebar } from "../ui/sidebar.js"
import { conversation, observe } from "../ui/state.js"
import { createInbox } from "../ui/inbox.js"

function state() {
  const sessions = [
    { id: "a", cwd: "/apps/alpha/link", title: "first", project: "folder" },
    { id: "b", cwd: "/apps/beta/link", title: "second", project: "folder", running: true },
    { id: "c", cwd: "/apps/alpha/link/", title: "third" },
    { id: "d", cwd: "/private/Workspaces/chat-a", project: "none", title: "personal" },
    { id: "e", cwd: "/private/Workspaces/chat-b", project: "none", title: "personal too" },
    { id: "f", cwd: "", title: "older" },
  ]
  return {
    c: conversation(),
    sessions,
    open: [],
    profile: "test",
    groupBy: "projects",
    inbox: createInbox("test"),
  }
}

test("same-named folders get unique suffixes and projectless sessions share a separate group", () => {
  const s = state()
  const groups = sessionGroups(s)
  assert.deepEqual(
    groups.map(({ label, rows }) => [label, rows.map((r) => r.i)]),
    [
      ["alpha/link", [0, 2]],
      ["beta/link", [1]],
      ["No project", [3, 4]],
      ["Unknown folder", [5]],
    ],
  )
  const html = sidebar(s)
  assert.doesNotMatch(html, /Workspaces|chat-a|data-action="newHere:5"/)
  assert.match(html, /data-action="newHere:3"/)
  assert.match(html, /data-action="grouping" aria-expanded="false"/)
  assert.doesNotMatch(html, /groupBy:|groupSwitch/)
  s.menu = "grouping"
  const expanded = sidebar(s)
  assert.match(expanded, /data-action="grouping" aria-expanded="true"/)
  assert.match(expanded, /data-action="groupBy:projects" aria-pressed="true"/)
  assert.match(expanded, /data-action="groupBy:status" aria-pressed="false"/)
  assert.match(expanded, /data-action="refresh"/)
  s.menu = ""
  assert.equal(sidebar(s), html)
  s.offline = true
  assert.doesNotMatch(sidebar(s), /newHere/)
})

test("switching and folding leaves session indexes intact and preserves live status", () => {
  const s = state()
  const live = conversation({
    session_id: "live",
    stored_id: "a",
    info: { project: "folder", cwd: "/work/live" },
  })
  s.open.push(live)
  assert.match(sidebar(s), /title="\/work\/live"/)
  live.decisions.push({ request_id: "question" })
  assert.match(sidebar(s), /first · Needs you/)
  s.inbox.complete("d", false)
  assert.match(sidebar(s), /personal · Unread/)
  s.folded = new Set(["/work/live"])
  assert.doesNotMatch(sidebar(s), /data-action="session:0"/)
  assert.match(sidebar(s), /data-action="session:1"/)
  s.groupBy = "status"
  assert.deepEqual(
    sessionGroups(s).map((g) => g.label),
    ["Needs you", "Working", "Unread", "Idle"],
  )
  assert.match(sidebar(s), /data-action="session:0"/)
  s.inbox.read("d")
  assert.doesNotMatch(sidebar(s), /personal · Unread/)
})

test("view preference is per profile and ignores malformed saved values", () => {
  const data = new Map()
  const storage = { getItem: (k) => data.get(k), setItem: (k, v) => data.set(k, v) }
  assert.equal(grouping("a", undefined, storage), "status")
  grouping("a", "projects", storage)
  assert.equal(grouping("a", undefined, storage), "projects")
  assert.equal(grouping("b", undefined, storage), "status")
  data.set("omh.desktop.groupBy.a", "invalid")
  assert.equal(grouping("a", undefined, storage), "status")
})

test("a new snapshot invalidates cached sidebar markup without leaking folder text as HTML", () => {
  const s = state()
  assert.match(sidebar(s), /first · Idle/)
  s.sessions = [{ id: "other", title: "<img onerror=bad>", cwd: '/tmp/<a href="x">' }]
  const view = sidebar(s)
  assert.doesNotMatch(view, /first · Idle|<img|<a href/)
  assert.match(view, /&lt;img/)
})

test("task updates invalidate cached working indicators between parent turns", () => {
  for (const groupBy of ["projects", "status"]) {
    const s = state()
    s.groupBy = groupBy
    const c = conversation({ session_id: "live", stored_id: "a" })
    s.open.push(c)
    assert.match(sidebar(s), /first · Idle/)
    const dag = { status: "running", nodes: [{ status: "running" }] }
    observe(c, "tasks.updated", { dag })
    assert.match(sidebar(s), /first · Working/)
    observe(c, "tasks.updated", { dag: { status: "completed", nodes: [] } })
    assert.match(sidebar(s), /first · Idle/)
    observe(c, "tasks.updated", { persistent: { status: "running" } })
    assert.match(sidebar(s), /first · Working/)
    observe(c, "session.replay_gap", {})
    assert.match(sidebar(s), /first · Idle/)
  }
})

test("waiting requests stay visible through grouping, folding and request replacement", () => {
  const s = state()
  const c = conversation({ session_id: "live", stored_id: "a" })
  c.running = true
  s.open.push(c)
  observe(c, "decision", { kind: "clarify", request_id: "a" })
  assert.match(sidebar(s), /first · Needs you · Reply/)
  s.folded = new Set(["/apps/alpha/link"])
  assert.match(sidebar(s), /1 waiting/)
  assert.doesNotMatch(sidebar(s), /data-action="session:0"/)
  s.groupBy = "status"
  assert.match(sidebar(s), /first · Needs you · Reply/)
  observe(c, "decision.resolved", { request_id: "a" })
  observe(c, "decision", { kind: "approval", request_id: "b" })
  assert.match(sidebar(s), /first · Needs you · Review/)
  assert.doesNotMatch(sidebar(s), /Needs you · Reply/)
  observe(c, "decision.resolved", { request_id: "b" })
  assert.match(sidebar(s), /first · Working/)
  assert.doesNotMatch(sidebar(s), /threadWait|hasRequests/)
  s.sessions = [{ id: "x", title: "Unopened", status: "waiting" }]
  assert.match(sidebar(s), /Unopened · Needs you · Waiting/)
})

test("the compact profile control distinguishes connection state, named profiles and OMH versions", () => {
  const s = state()
  s.profile = "default"
  s.connected = true
  s.env = { version: "7.0.0" }
  assert.match(sidebar(s), /data-action="profiles".*Hermes · Connected.*status online.*OMH 7.0.0.*data-action="settings"/s)
  assert.doesNotMatch(sidebar(s), /default/)
  assert.match(sidebar(s), /class="avatar"[^>]*>H</)
  s.env.version = "7.0.1"
  assert.match(sidebar(s), /OMH 7.0.1/)
  s.profile = "studio <work>"
  s.offline = true
  assert.match(sidebar(s), /studio &lt;work&gt; · Offline.*status offline/)
  assert.doesNotMatch(sidebar(s), /<work>|status online/)
})

test("profile display names update cached initials without changing the selected Hermes profile", () => {
  const s = state()
  s.connected = true
  s.profile = "studio"
  s.displayName = "김하늘"
  const korean = sidebar(s)
  assert.match(korean, /aria-label="Choose Hermes profile · 김하늘 · studio · Connected"/)
  assert.match(korean, /class="avatar"[^>]*>김하</)
  assert.match(korean, />김하늘</)
  s.displayName = "Ada Byron Lovelace"
  const latin = sidebar(s)
  assert.match(latin, /class="avatar"[^>]*>AL</)
  assert.match(latin, />Ada Byron Lovelace</)
  assert.doesNotMatch(latin, /김하/)
  assert.equal(s.profile, "studio")
  s.restoring = true
  assert.match(sidebar(s), /studio · Reconnecting.*status reconnecting/)
  s.displayName = 'Dana <img src=x> "Demo"'
  const escaped = sidebar(s)
  assert.match(escaped, /Dana &lt;img src=x&gt; &quot;Demo&quot;/)
  assert.doesNotMatch(escaped, /<img/)
})

test("unnamed profiles never use account metadata and keep settings reachable without a version", () => {
  const s = state()
  s.profile = "default"
  s.env = { username: "account-name", home: "/home/private-account", email: "private@example.com" }
  s.displayName = "   "
  const html = sidebar(s)
  assert.match(html, /data-action="profiles".*Hermes · Offline/)
  assert.match(html, /data-action="settings".*aria-label="Settings and memory"/)
  assert.doesNotMatch(html, /account-name|private-account|private@example|runtimeVersion|default/)
  s.env.version = '7.0" title="untrusted'
  assert.match(sidebar(s), /OMH 7.0&quot; title=&quot;untrusted/)
  assert.doesNotMatch(sidebar(s), /title="untrusted/)
})

test("the footer keeps only the profile, version, confirmed updates and settings", () => {
  const s = state()
  s.env = { version:"7.0.0" }
  const noUpdate = () => {
    const footer = sidebar(s).split('class="profile row">')[1]
    assert.doesNotMatch(footer, /showUpdatePrompt|sidebarUpdate|updateDot/)
    assert.deepEqual([...footer.matchAll(/data-action="([^"]+)"/g)].map(m => m[1]), ["profiles", "settings"])
    assert.match(footer, /runtimeVersion.*OMH 7\./)
  }
  noUpdate()
  s.updateAvailable = { omh:"7.1.0", unavailable:["omh"] }
  noUpdate()
  s.updateAvailable = { omh:"7.1.0", disabled:true }
  noUpdate()
  s.updateAvailable = { omh:"7.1.0" }
  assert.match(sidebar(s), /data-action="showUpdatePrompt"/)
  s.restartReady = true
  noUpdate()
  s.restartReady = false
  s.updateCheckError = "Unavailable"
  noUpdate()
  s.updateCheckError = ""
  s.env.version = "7.1.0"
  noUpdate()
})
