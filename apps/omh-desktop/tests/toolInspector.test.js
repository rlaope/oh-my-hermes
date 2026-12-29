import test from "node:test"
import assert from "node:assert/strict"
import { transcript, toolInspector } from "../ui/render.js"
import { conversation, observe } from "../ui/state.js"

function wrapped(name, args) {
  return { role: "tool", name: "functions.tool_call", args: { calls: [{ name, arguments: args }] },
    content: { success: true } }
}

test("format stand-alone file status signals without rewriting prose, models or stale events", () => {
  const c = conversation()
  observe(c, "message.start", { admission_id: "new" })
  for (const [event, text, label] of [
    ["status", "read_file", "Reading file"],
    ["status.update", "functions.read_file", "Reading file"],
    ["agent.status", "search_files", "Searching files"],
    ["status", "write_file", "Writing file"],
    ["status.update", "patch", "Editing file"],
    ["status", "Explaining read_file in the guide", "Explaining read_file in the guide"],
  ]) {
    observe(c, event, { text })
    assert.equal(c.activity, label)
  }
  observe(c, "status.update", { admission_id: "old", text: "read_file" })
  assert.equal(c.activity, "Explaining read_file in the guide")
  observe(c, "tool.generating", { name: "read_file" })
  assert.doesNotMatch(transcript(c), /read_file|Reading file/)
})

test("Review and chat share the wrapped file label and keep independent disclosures", () => {
  const c = conversation({ info: { cwd: "/project" }, history: [
    wrapped("functions.read_file", { path: "/project/source" }),
    wrapped("functions.edit_file", { path: "/project/file<1>.js" }),
    wrapped("terminal", { command: "ls" }),
    wrapped("web_search", { query: "documentation" }),
  ] })
  const chat = transcript(c)
  const review = toolInspector(c, "review")
  assert.match(chat, /reviewrow.*file&lt;1&gt;.js · 1 edit.*data-action="review"/s)
  assert.match(chat, /data-row="1".*Edited.*file&lt;1&gt;.js/s)
  assert.match(review, /data-row="inspect-1".*Edited.*file&lt;1&gt;.js/s)
  assert.doesNotMatch(review, /<1>|source|documentation|data-row="1"/)
  assert.match(review, /data-row="raw-inspect-1".*Raw details.*functions.edit_file/s)
  assert.match(toolInspector(c, "terminal"), /Ran.*>ls</s)
  assert.match(toolInspector(c, "browser"), /Searched for.*documentation/s)
  assert.equal(transcript(c), chat)
})

test("Review only counts confirmed local mutations, while keeping unsuccessful attempts inspectable", () => {
  const c = conversation({ history: [
    ...["todo_write", "memory_write", "slack_edit_message", "mcp__github__create_file", "replace", "read_file"]
      .map(name => ({ role: "tool", name, args: { path: "other.txt" }, content: { success: true } })),
    wrapped("functions.slack_write", { path: "other.txt" }),
    ...[{ success: false }, { success: true, no_change: true }, { status: "denied", ok: true },
      { success: true, verified: false }, { success: true, error: "error" }, { approved: false },
      { success: true, changed: false }, {}, "", "Tool canceled"].map((content, i) => ({
        role: "tool", name: "patch", args: { path: "attempt-" + i }, content,
      })),
  ] })
  assert.doesNotMatch(transcript(c), /reviewrow|data-action="review"/)
  const review = toolInspector(c, "review")
  assert.doesNotMatch(review, /other\.txt|data-row="inspect-\d+" open/)
  assert.match(review, /Failed/)
  assert.match(review, /Blocked/)
  assert.match(review, /No changes/)
  assert.match(review, /Result unavailable in history/)
})

test("Review expands the latest confirmed edit with a colored recorded diff, even after a failed call", () => {
  const diff = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-<old>\n+<script>alert(1)</script>"
  const c = conversation({ info: { cwd: "/project" }, history: [
    { role: "tool", name: "write_file", args: { path: "/project/a.txt" }, content: { bytes_written: 12 } },
    { ...wrapped("functions.patch", {}), content: { success: true, diff, files_modified: ["./a.txt", "/project/a.txt"] } },
    { role: "tool", name: "patch", content: { success: false, diff: "+failed" } },
  ] })
  assert.match(transcript(c), /reviewrow.*a.txt · 2 edits/s)
  const review = toolInspector(c, "review")
  assert.match(review, /data-row="inspect-1" open data-default-open>.*a\.txt.*class="reviewDiff"/s)
  assert.equal(review.match(/ open data-default-open>/g).length, 1)
  assert.match(review, /diffHeader">--- a\/a\.txt/)
  assert.match(review, /diffHeader">\+\+\+ b\/a\.txt/)
  assert.match(review, /diffrem">-&lt;old&gt;/)
  assert.match(review, /diffadd">\+&lt;script&gt;alert\(1\)&lt;\/script&gt;/)
  assert.doesNotMatch(review, /<script>|diffadd">\+failed/)
  assert.match(review, /data-row="inspect-0">.*No diff was saved.*Raw details/s)
  c.running = true
  assert.doesNotMatch(transcript(c), /reviewrow/)
})

test("Review counts distinct paths across created, changed and deleted files, without inferring a Git diff", () => {
  const c = conversation({ history: [
    { role: "tool", name: "functions.patch", content: {
      files_modified: ["docs/a", "./docs/a"], files_created: ["app/a"], files_deleted: ["<old>"],
    } },
    { role: "tool", name: "functions.write_file", args: { path: "docs/a" }, content: { bytes_written: 0 } },
  ] })
  assert.match(transcript(c), /reviewrow.*3 files · 2 edits/s)
  const review = toolInspector(c, "review")
  assert.match(review, /data-row="inspect-1" open data-default-open>.*Wrote.*docs\/a.*No diff was saved/s)
  assert.match(review, /docs\/a<br>app\/a<br>&lt;old&gt;/)
  assert.doesNotMatch(review, /<old>|Git|class="reviewDiff"/)
})

test("inspector updates with events, keeps failed calls visible and never guesses a mixed wrapper", () => {
  const c = conversation()
  observe(c, "message.start", { turn_id: "t" })
  const tool = { tool_id: "id", name: "write_file", args: { path: "draft.md" } }
  observe(c, "tool.start", tool)
  assert.match(toolInspector(c, "review"), /Writing.*draft.md/s)
  observe(c, "tool.complete", { ...tool, result: { error: "read-only" } })
  const html = toolInspector(c, "review")
  assert.match(html, /draft.md.*Failed.*read-only/s)
  assert.doesNotMatch(html, /Writing|Wrote/)
  const mix = conversation({ history: [{ role: "tool", name: "tool_call", args: { calls: [
    { name: "terminal" }, { name: "patch" },
  ] } }] })
  assert.match(toolInspector(mix, "terminal"), /No matching/)
  assert.match(toolInspector(mix, "review"), /No matching/)
})

test("compact DAG activity has one descriptive label without echoing tool IDs or claiming success", () => {
  const summary = (name, context, args) => {
    const html = transcript(conversation({ history: [{ role: "tool", name, context, args }] }))
    return html.match(/<summary>(.*?)<\/summary>/s)[1].replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim()
  }
  assert.equal(summary("omh_dag", "Omh Dag"), "DAG")
  assert.equal(summary("omh_dag", "coverage"), "DAG coverage")
  assert.equal(summary("omh_gather_evidence", "Omh gather evidence"), "Evidence collection")
  assert.equal(summary("todo_list", "Updating tasks"), "Task list")
  assert.equal(summary("tool_describe", "", { names: ["omh_gather_evidence"] }), "Tool lookup Evidence collection")
  assert.equal(summary("other_tool", "Other tool"), "Other tool")
  assert.equal(summary("read_file", "read_file", { path: "read_file" }), "File read read_file")
})
