import test from "node:test"
import assert from "node:assert/strict"
import { chooseProject, projectArgs, recentProjects } from "../ui/project.js"
import { createInbox } from "../ui/inbox.js"
import { sessionGroups, sidebar } from "../ui/sidebar.js"
import { conversation } from "../ui/state.js"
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
