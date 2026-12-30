import test from "node:test"
import assert from "node:assert/strict"
import { chooseProject, projectArgs, projectFolders, recentProjects } from "../ui/project.js"
import { createInbox } from "../ui/inbox.js"
import { sessionGroups, sidebar } from "../ui/sidebar.js"
import { conversation } from "../ui/state.js"
import { projectMenu } from "../ui/views.js"
import { newChat } from "../ui/tabs.js"

test("native project selections survive send, recent folders and new tabs", () => {
  for (const cwd of ["C:\\Users\\홍 길동\\Work", "D:/work", "E:\\", "\\\\host\\share\\work", "\\\\?\\C:\\long folder", "\\\\?\\UNC\\host\\share"]) {
    const selection = { project: "folder", cwd }
    const c = conversation()
    chooseProject(c, selection)
    assert.deepEqual(projectArgs(c), selection)
    assert.deepEqual(projectArgs(newChat({ c }, true)), selection)
    const saved = new Map()
    const storage = { getItem: key => saved.get(key), setItem: (key, value) => saved.set(key, value) }
    recentProjects("dev", storage, cwd)
    assert.deepEqual(recentProjects("dev", storage), [cwd])
  }
  for (const cwd of ["", "folder", "C:relative", "\\no-drive", "\\\\host", "\\\\.\\device", "C:\\null\0file"])
    assert.equal(projectArgs({info: {project:"folder", cwd}}), null)
})

test("Windows project groups keep drive and network identities, and expose New chat here", () => {
  const sessions = ["C:\\dev\\app", "D:\\dev\\app", "C:/dev/app/", "\\\\server\\share\\design", "C:\\"]
    .map((cwd, index) => ({id: "chat-" + index, title: "Chat " + index, cwd, project: "folder"}))
  sessions.push({ id: "personal", project: "none", cwd: "C:\\temp\\chat-only" })
  const s = {sessions, c: conversation(), open: [], profile: "test", groupBy: "projects", inbox: createInbox("test")}
  assert.deepEqual(sessionGroups(s).map(g => [g.key, g.rows.length]), [
    ["C:\\dev\\app", 2], ["D:\\dev\\app", 1], ["\\\\server\\share\\design", 1], ["C:\\", 1], ["none", 1],
  ])
  const html = sidebar(s)
  assert.ok(html.includes("New chat in C:\\dev\\app"))
  assert.ok(html.includes("New chat in \\\\server\\share\\design"))
  assert.doesNotMatch(html, /Unknown folder|chat-only/)
})

test("the project menu places recent folders first and checks the exact selection", () => {
  const s = {
    c: conversation(),
    recents: ["/work/oh-my-hermes", "/one/CLI Project", "/work/oh-my-hermes"],
    sessions: [
      { project: "none", cwd: "/private/chat-a" },
      { project: "folder", cwd: "/older/dev.ohmyhermes.desktop/Workspaces/chat-private" },
      { project: "folder", cwd: "/history/read-only", resumable: false },
      { project: "folder", cwd: "/two/CLI Project" },
      { project: "folder", cwd: "/path/New Project" },
      { project: "folder", cwd: "/tmp/<img>" },
    ],
  }
  const html = projectMenu(s)
  assert.match(html, />oh-my-hermes<.*>one\/CLI Project<.*>two\/CLI Project<.*>\/path\/New Project<.*>&lt;img&gt;<.*<hr>.*>New Project<.*<hr>.*>No Project</s)
  assert.doesNotMatch(html, /private|read-only|<img>|undefined|No project|Recent projects/)
  assert.equal(html.match(/>oh-my-hermes</g)?.length, 1)
  assert.equal(html.match(/aria-pressed="true"/g)?.length, 1)
  assert.match(html, /data-action="noProject"[^>]*aria-pressed="true"/)
  chooseProject(s.c, {project: "folder", cwd: "/two/CLI Project"})
  const changed = projectMenu(s)
  assert.equal(changed.match(/aria-pressed="true"/g)?.length, 1)
  assert.match(changed, /data-action="recentProject:0"[^>]*aria-pressed="true"[^>]*title="\/two\/CLI Project"/)
  assert.match(changed, /data-action="noProject"[^>]*aria-pressed="false"/)
})

test("empty and long project menus always offer both workspace actions", () => {
  const s = {c: conversation(), sessions: [], recents: []}
  const empty = projectMenu(s)
  assert.doesNotMatch(empty, /recentProject|^<hr>/)
  assert.match(empty, /data-action="browseProject".*>New Project<.*data-action="noProject".*>No Project</s)
  s.recents = Array.from({length: 12}, (_, i) => "/folders/" + i)
  s.projectChoices = projectFolders(s)
  s.recents.unshift("/folders/later")
  const full = projectMenu(s)
  assert.equal(full.match(/data-action="recentProject:/g)?.length, 8)
  assert.doesNotMatch(full, /later/)
  assert.match(full, /data-action="noProject"/)
})
