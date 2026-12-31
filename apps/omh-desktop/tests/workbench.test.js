import assert from "node:assert/strict"
import test from "node:test"
import { highlightCode, normalizeLanguage } from "../ui/highlight.js"
import { highlightDraft, insertMention, mentionCandidates, mentionMenu, mentionQuery } from "../ui/mentions.js"
import { enqueuePrompt, MAX_QUEUE, popNextQueued, queueStrip, removeQueued, takeQueuedToDraft } from "../ui/queue.js"
import { formatSubagentTail, subagentActive, subagentId, subagentModalBody } from "../ui/subagents.js"
import { tabStrip } from "../ui/tabStrip.js"
import { chatSearchBar } from "../ui/searchBar.js"
import { markdown, transcript } from "../ui/render.js"
import { documentText } from "../ui/gateway-view.js"
import { attentionPanel } from "../ui/attention.js"
import { menuOptions } from "../ui/conversationMenu.js"
import { versionsPage } from "../ui/updates.js"
import { body } from "../ui/views.js"
import { conversation } from "../ui/state.js"

const stripTags = html => html.replace(/<[^>]+>/g, "")
  .replaceAll("&lt;", "<").replaceAll("&gt;", ">")
  .replaceAll("&quot;", '"').replaceAll("&#39;", "'").replaceAll("&amp;", "&")

test("syntax highlighter covers languages, escapes HTML, and preserves exact source text", () => {
  assert.equal(normalizeLanguage("TypeScript"), "js")
  assert.equal(normalizeLanguage("rust"), "rs")
  assert.equal(normalizeLanguage("python3"), "")
  assert.equal(normalizeLanguage("py"), "py")

  const samples = [
    ["js", 'const x = "hi <script>"; // note\nreturn work(42)'],
    ["py", 'def run(name: str):\n    """doc"""\n    return True # ok'],
    ["rs", "fn parse<'a>(s: &'a str) -> Option<usize> { Some(1_000usize) }"],
    ["json", '{"key": "val", "n": -3.5, "ok": true}'],
    ["yaml", "name: demo # comment\nenabled: true\ncount: 4"],
    ["diff", "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new"],
    ["html", '<!-- hi --><div class="a">text</div>'],
    ["css", "@media screen { --accent: #ff00aa; margin: 12px; }"],
    ["sql", "SELECT id FROM sessions WHERE active = 1 -- filter"],
    ["sh", 'export FOO="bar"\necho $FOO # done'],
  ]
  for (const [lang, code] of samples) {
    const html = highlightCode(code, lang)
    assert.match(html, /class="tok-/)
    assert.doesNotMatch(html, /<script>/)
    assert.equal(stripTags(html), code, `text preserved for ${lang}`)
  }
  const huge = "const a = 1;\n".repeat(6000)
  assert.doesNotMatch(highlightCode(huge, "js"), /class="tok-/)
})

test("GFM markdown supports rich blocks, inline nesting, escaped table pipes, and multi-backtick fences", () => {
  const md = [
    "# Title",
    "## Subtitle",
    "Text with *italic*, ~~strike~~, and **bold `code`**.",
    "---",
    "1. First item",
    "- [x] Done task",
    "- [ ] Open task",
    "",
    "| Col A | Col B |",
    "| --- | --- |",
    "| a \\| b | `c | d` |",
    "",
    "````markdown",
    "```js",
    "const x = 1",
    "```",
    "````",
  ].join("\n")
  const html = markdown(md)
  assert.match(html, /<h1>Title<\/h1>/)
  assert.match(html, /<h2>Subtitle<\/h2>/)
  assert.match(html, /<em>italic<\/em>/)
  assert.match(html, /<del>strike<\/del>/)
  assert.match(html, /<strong>bold <code>code<\/code><\/strong>/)
  assert.match(html, /<hr class="mdRule">/)
  assert.match(html, /class="orderedNum">1\.<\/span>/)
  assert.match(html, /taskBox checked/)
  assert.match(html, /<thead><tr><th>Col A<\/th><th>Col B<\/th><\/tr><\/thead>/)
  assert.match(html, /<td>a \| b<\/td><td><code>c \| d<\/code><\/td>/)
  assert.match(html, /const x = 1/)

  // Streaming unclosed fence does not swallow language tag as code
  const streaming = markdown("```py\ndef hello():")
  assert.match(streaming, /<div class="row">py/)
  assert.match(streaming, /class="tok-kw">def<\/span>/)
})

test("gateway profile doc inline formatter prevents overlapping bold and code tags", () => {
  const html = documentText(
    { file: "MEMORY.md", doc: { text: "Check `a **b** c` and **bold**" }, raw: false },
    { files: ["MEMORY.md"] },
  )
  assert.match(html, /<code>a \*\*b\*\* c<\/code>/)
  assert.match(html, /<b>bold<\/b>/)
  assert.doesNotMatch(html, /<code>[^<]*<b>/)
})

test("user turns show Rewind & edit only when idle with a valid row_id and side answers keep data-row", () => {
  const c = conversation({
    session_id: "s1",
    history: [
      { role: "user", content: "first prompt", row_id: 10 },
      { role: "assistant", content: "answer", row_id: 11 },
    ],
  })
  c.messages.push({ role: "side", name: "Side question", question: "q?", text: "side" })
  const idleHtml = transcript(c)
  assert.match(idleHtml, /data-action="rewindTurn:0"/)
  assert.match(idleHtml, /<details class="log sideAnswer" data-row="side-2" open>/)
  c.running = true
  assert.doesNotMatch(transcript(c), /data-action="rewindTurn:/)
})

test("@ context mentions detect safely, rank candidates, quote paths with spaces, and highlight drafts", () => {
  assert.equal(mentionQuery("email user@example.com", 22), null)
  assert.equal(mentionQuery("in `@code`", 9), null)
  const mq = mentionQuery("check @app", 10)
  assert.deepEqual(mq, { start: 6, end: 10, query: "app", text: "check @app" })

  const files = [{ path: "docs/my app.md" }, { path: "src/app.js" }, { path: "lib/wrapper.js" }]
  const sessions = [{ id: "s2", title: "App review" }, { id: "s1", title: "Current" }]
  const items = mentionCandidates("app", files, sessions, "s1")
  assert.equal(items[0].label, "src/app.js")
  assert.ok(items.some(item => item.kind === "chat" && item.insert === "@chat:s2"))

  const quoted = insertMention({ ...mq, items: [{ insert: '@"docs/my app.md"' }] }, 0)
  assert.equal(quoted.value, 'check @"docs/my app.md" ')
  assert.match(mentionMenu({ items, index: 0 }), /id="mentions"/)

  const highlighted = highlightDraft("/dag inspect @src/app.js and <tag>")
  assert.match(highlighted, /class="commandToken">\/dag<\/span>/)
  assert.match(highlighted, /class="mentionToken">@src\/app\.js<\/span>/)
  assert.match(highlighted, /&lt;tag&gt;/)
})

test("FIFO prompt queue bounds entries, pauses cleanly, and supports edit/remove/pop", () => {
  const c = conversation({ session_id: "s1", info: { running: true } })
  for (let i = 0; i < MAX_QUEUE; i++) assert.ok(enqueuePrompt(c, "Step " + i))
  assert.equal(enqueuePrompt(c, "Overflow"), null)
  assert.equal(c.queue.length, MAX_QUEUE)
  assert.equal(takeQueuedToDraft(c, 0), "Step 0")
  assert.equal(removeQueued(c, 0).text, "Step 1")
  assert.equal(popNextQueued(c).text, "Step 2")
  assert.match(queueStrip(c), /Queued · 7/)
  c.running = false
  c.queuePaused = true
  const pausedHtml = queueStrip(c)
  assert.match(pausedHtml, /Queue paused/)
  assert.match(pausedHtml, /data-action="queueSendNext"/)
})

test("subagent inspector formats live streams and exposes controls only while active", () => {
  const agent = { subagent_id: "sub-1", name: "Researcher", status: "running", model: "claude-sonnet" }
  assert.equal(subagentId(agent), "sub-1")
  assert.equal(subagentActive(agent), true)
  assert.equal(formatSubagentTail({ messages: [{ role: "assistant", text: "Found 2 files" }] }), "[assistant] Found 2 files")
  assert.match(formatSubagentTail({ found: false }), /no longer available/)

  const liveHtml = subagentModalBody(
    { subagent: agent, subagentId: "sub-1", subagentLive: true, subagentTail: "step 1\n<raw>" },
    { id: "s1", readOnly: false, gap: false },
  )
  assert.match(liveHtml, /id="subagentSteerInput"/)
  assert.match(liveHtml, /data-action="subagentInterrupt"/)
  assert.match(liveHtml, /&lt;raw&gt;/)

  const doneHtml = subagentModalBody(
    { subagent: { ...agent, status: "completed" }, subagentId: "sub-1", subagentLive: false, subagentTail: "done" },
    { id: "s1", readOnly: false, gap: false },
  )
  assert.doesNotMatch(doneHtml, /subagentSteerInput|subagentInterrupt/)
})

test("tab strip shows only with 2+ tabs when enabled, and search bar renders counts safely", () => {
  const a = conversation({ session_id: "a", title: "Alpha" })
  const b = conversation({ session_id: "b", title: "Beta <1>" })
  const s = { connected: true, profile: "default", page: "", showTabBar: true, tabs: [a], c: a, open: [a], sessions: [] }
  assert.equal(tabStrip(s), "")
  s.tabs = [a, b]
  const html = tabStrip(s)
  assert.match(html, /role="tablist"/)
  assert.match(html, /Beta &lt;1&gt;/)
  assert.match(html, /data-action="closeTab:1"/)
  s.showTabBar = false
  assert.equal(tabStrip(s), "")

  assert.equal(chatSearchBar({ open: false }), "")
  assert.match(chatSearchBar({ open: true, query: "test", index: 1, total: 5 }), /2 \/ 5/)
})

test("Settings routing keeps settings tab bar, Inbox rows are listitems, and Updates includes diagnostics", () => {
  const s = {
    connected: true,
    profile: "default",
    page: "routing",
    sessions: [],
    open: [],
    tabs: [],
    closedTabs: [],
    c: conversation(),
    routing: { rows: [], models: [] },
    env: { version: "7.0.0", hermes_version: "1.1.2" },
    desktopVersion: "0.1.25",
  }
  const html = body(s)
  assert.match(html, /class="settingsTabs row"/)
  assert.match(html, /class="settingsTab selected"/)
  assert.match(html, /data-action="settings"[^>]*class="icon sel"/)

  const inbox = attentionPanel({
    open: [{ id: "s1", stored: "s1", title: "Approve", decisions: [{ request_id: "r1", kind: "approval", prompt: "Run tests" }] }],
    sessions: [],
  })
  assert.match(inbox, /class="requestRow listitem"/)

  const upd = versionsPage(s)
  assert.match(upd, /data-action="showDiagnostics"/)
  assert.match(upd, /data-action="copyDiagnostics"/)

  const idleOpts = menuOptions({ offline: false, profile: "default" }, { id: "s1", resumable: true })
  assert.match(idleOpts.main, /data-item="delete"/)
  const busyOpts = menuOptions({ offline: false, profile: "default" }, { id: "s1", running: true })
  assert.doesNotMatch(busyOpts.main, /data-item="delete"/)
})
