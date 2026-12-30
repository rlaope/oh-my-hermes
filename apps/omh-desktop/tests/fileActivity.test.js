import assert from "node:assert/strict"
import test from "node:test"
import { toolFlow, toolRow, toolSummary } from "../ui/activity.js"
import { fileActivityStatus } from "../ui/fileActivity.js"
import { icon } from "../ui/art.js"

const step = (name, args, result, extra = {}) => ({
  role: "tool", name, args: JSON.stringify(args), text: JSON.stringify(result), finished: !!result, ...extra,
})
const render = (...steps) => toolFlow(steps, 0, steps.length, "/repo")
const summary = html => html.match(/<summary>(.*?)<\/summary>/s)[1]

test("known file actions use readable status labels without rewriting arbitrary text or connectors", () => {
  for (const [name, status] of [
    ["read_file", "Reading file"], ["functions.read_file", "Reading file"],
    ["search_files", "Searching files"], ["functions.patch", "Editing file"], ["write_file", "Writing file"],
  ]) assert.equal(fileActivityStatus(name), status)
  for (const other of ["slack_read_file", "read_file for code review", "git.patch", "not_read_file"])
    assert.equal(fileActivityStatus(other), other)
  const slack = step("mcp__slack__read_file", { path: "/repo/local.txt" }, {})
  assert.equal(toolSummary(slack).action.group, "slack")
  assert.doesNotMatch(summary(render(slack)), /local.txt/)
})

test("a wrapped read shows its live verb, path and page, then the actual range after truncation", () => {
  const row = step("functions.tool_call", { calls: [{ name: "functions.read_file",
    arguments: JSON.stringify({ path: "/repo/src/app.ts", offset: 10, limit: 100 }) }] })
  const { name, action } = toolSummary(row, "/repo")
  assert.equal(name, "read_file")
  assert.equal(action.subject, "src/app.ts")
  assert.ok(summary(render(row)).includes(icon("file") + '<span class="verb shimmer">Reading</span>'))
  assert.match(summary(render(row)), /src\/app.ts.*lines 10–109/)
  row.finished = true
  row.text = JSON.stringify({ content: "10|message", next_offset: 12, total_lines: 42, truncated: true })
  const html = render(row)
  assert.match(summary(html), />Read<.*src\/app.ts.*lines 10–11/)
  assert.doesNotMatch(html.split("Raw details")[0], /tool_call|read_file|109/)
  assert.match(html, /Raw details.*functions.tool_call.*functions.read_file/)
})

test("read ranges respect EOF, tail offsets and invalid or binary results", () => {
  const range = (args, result) => toolSummary(step("read_file", { path: "file.txt", ...args }, result)).action.range
  assert.equal(range({ offset: 3, limit: 10 }, { total_lines: 3 }), "line 3")
  assert.equal(range({ offset: 3, limit: 10 }, { total_lines: 6 }), "lines 3–6")
  assert.equal(range({ offset: -10 }, { total_lines: 5 }), "last 5 lines")
  assert.equal(range({ offset: 13 }, {}), "from line 13")
  for (const [args, result] of [
    [{ offset: 0 }, {}], [{ offset: 1, limit: 3 }, { total_lines: 0 }],
    [{ offset: "99" }, {}], [{ offset: 3 }, { is_binary: true }], [{ offset: 12 }, { total_lines: 2 }],
  ]) assert.equal(range(args, result), "")
})

test("repeat reads count project paths instead of basenames and never imply projected completion", () => {
  const read = path => step("read_file", { path }, { content: "file" })
  const one = read("/repo/src/app.js"), same = read("./src/app.js"), other = read("web/app.js")
  assert.match(summary(render(one, same)), /Read src\/app.js twice/)
  assert.match(summary(render(one, other)), /Read 2 files/)
  assert.match(summary(render(one, same, other)), /Read 2 files · 3 reads/)
  assert.match(summary(render(one, read(undefined))), /Completed 2 file reads/)
  assert.match(summary(render(one, { ...other, finished: false })), /Reading 2 files.*1 done/)
  assert.match(summary(render({ ...one, projected: true }, { ...same, projected: true })), /2 recorded file reads/)
  const folder = read("docs")
  folder.text = JSON.stringify({ is_directory: true, total_entries: 3 })
  assert.match(render(folder, one), /Listed.*docs.*>Read<.*src\/app.js/s)
  assert.doesNotMatch(render(folder, one), /Read 2 files/)
})

test("search and patch targets use structured metadata and escape markup", () => {
  const search = step("search_files", { pattern: "<needle>" }, { total_count: 2 })
  assert.match(summary(render(search)), /Searched for.*&lt;needle&gt;/)
  assert.match(summary(render({ ...search, finished: false })), /Searching for/)
  const patch = step("patch", {}, { files_modified: ["/repo/index.html"], diff: "<code>" })
  assert.match(render(patch), /Edited.*index.html.*File edit.*&lt;code&gt;/s)
  assert.match(summary(render(step("patch", {}, { files_modified: ["a", "b", "b"] }))), /Edited.*2 files/)
  assert.match(summary(render(step("patch", { path: "a" }, { no_change: true }))), /No changes.*>a</)
  const hidden = step("read_file", {}, { content: "/repo/not-a-target.md" }, { context: "read_file" })
  assert.match(summary(render(hidden)), /Read a file/)
  assert.doesNotMatch(summary(render(hidden)), /read_file|not-a-target/)
  const denied = step("read_file", { path: "private" }, { status: "blocked" })
  assert.match(summary(render(denied)), /File read.*private.*Blocked/)
  assert.doesNotMatch(summary(render(denied)), />Read</)
})

test("inspector keys are separate from cached chat rows and raw payloads", () => {
  const row = step("functions.patch", { path: "C:\\repo\\src\\main.ts" }, { diff: "updated" })
  const chat = toolRow(row, 7, "C:\\repo")
  const inspect = toolRow(row, "inspect-7", "C:\\repo")
  assert.match(inspect.html, /data-row="inspect-7".*Edited.*src\\main.ts.*data-row="raw-inspect-7"/s)
  assert.doesNotMatch(inspect.html.split("Raw details")[0], /functions\.patch/)
  assert.equal(toolRow(row, 7, "C:\\repo"), chat)
  row.duration = 0.125
  assert.match(toolRow(row, 7, "C:\\repo").html, /125 ms/)
})
