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
import { conversation, observe } from "../ui/state.js"
import { asJson, findSecrets, hasSecret, redactSecrets } from "../ui/share.js"
import { rememberTabs } from "../ui/recovery.js"
import { replyActions, replyTelemetry } from "../ui/replyActions.js"
import { memoryPage } from "../ui/memory.js"
import { taskView } from "../ui/render.js"
import { looksLikeMath, renderA2uiBlock, renderMath, renderMermaidBlock } from "../ui/richBlocks.js"
import { automationFormHtml, nextCronRuns } from "../ui/cronBuilder.js"
import { buildFileTree, collectArtifacts, composeReviewFeedback, formatLineCitation, workbenchPanel } from "../ui/workbenchPanel.js"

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

test("share secret scanner detects and redacts tokens, JSON export works, and recovery skips secret drafts", () => {
  const token = "sk-proj-1234567890abcdefghij"
  const data = {
    title: "Debug key",
    messages: [
      { role: "user", text: "Using " + token + " and Bearer abcdef1234567890" },
      { role: "assistant", text: "Clean reply" },
    ],
  }
  assert.equal(hasSecret(data.messages[0].text), true)
  assert.equal(hasSecret("normal message"), false)
  assert.equal(findSecrets(data), 2)
  const redacted = redactSecrets(data.messages[0].text)
  assert.doesNotMatch(redacted, /sk-proj-1234/)
  assert.match(redacted, /\[REDACTED\]/)
  assert.match(redacted, /Bearer \[REDACTED\]/)

  const parsed = JSON.parse(asJson(data))
  assert.equal(parsed.format, "omh-desktop-conversation/v1")
  assert.equal(parsed.messages.length, 2)

  const store = new Map()
  const storage = { setItem: (k, v) => store.set(k, v), getItem: k => store.get(k) || null, removeItem: k => store.delete(k) }
  const c = conversation({ session_id: "s1" })
  c.draft = "export KEY=" + token
  const s = { connected: true, profileKey: "p1", offline: false, restoring: false, saveDrafts: true, tabs: [c], c }
  rememberTabs(s, storage)
  assert.doesNotMatch(store.get("omh.desktop.reopen.v1.p1") || "", /sk-proj-/)
  c.draft = "safe follow up"
  rememberTabs(s, storage)
  assert.match(store.get("omh.desktop.reopen.v1.p1") || "", /safe follow up/)
})

test("observed turn telemetry, DAG node IDs, memory graph links, and mobile sidebar toggle render safely", () => {
  const c = conversation({
    session_id: "s1",
    info: { usage: { context_used: 80000, context_max: 100000 } },
  })
  observe(c, "message.start", { turn_id: "t1" })
  c.turnStartedAt = Date.now() - 2000
  observe(c, "message.delta", { turn_id: "t1", text: "Hello" })
  c.firstDeltaAt = c.turnStartedAt + 400
  observe(c, "message.complete", { turn_id: "t1", text: "Hello world", usage: { output_tokens: 80 } })
  const lastRow = c.messages.at(-1)
  assert.ok(lastRow.telemetry.elapsedMs >= 1900)
  assert.equal(lastRow.telemetry.ttftMs, 400)
  assert.equal(lastRow.telemetry.outputTokens, 80)
  const telHtml = replyTelemetry(lastRow)
  assert.match(telHtml, /TTFT 0\.4s/)
  assert.match(telHtml, /tok\/s/)
  assert.match(replyActions(c, c.messages.length - 1), /class="replyTelemetry"/)

  const s = {
    connected: true,
    profile: "default",
    page: "",
    collapsed: false,
    sessions: [],
    open: [c],
    tabs: [c],
    closedTabs: [],
    c,
    env: { version: "7.0.0" },
  }
  const html = body(s)
  // Keep the same small composer surface for idle and active conversations.
  for (const running of [false, true]) {
    c.running = running
    c.info.approval_mode = "smart"
    for (const queueFollowups of [false, true]) {
      const view = body({ ...s, queueFollowups })
      const actions = view.split("<main>")[1].split('<div class="deck">')[0].split('class="space" data-tauri-drag-region>')[1]
      assert.deepEqual([...actions.matchAll(/data-action="([^"]+)"/g)].map(m => m[1]), ["search", "overview"])
      const bar = view.split('<div class="row tools">')[1].split('<div id="popup">')[0]
      assert.deepEqual([...bar.matchAll(/data-action="([^"]+)"/g)].map(m => m[1]),
        ["add", "models", "mic", "send"])
      assert.doesNotMatch(bar, /disabled[^>]*aria-label="(?:Send message|Queue follow-up)"|80%|Smart|Interrupt/)
      assert.doesNotMatch(view, /Session usage|contextGauge/)
    }
  }
  c.running = false
  assert.match(html, /data-action="collapse"[^>]*class="icon mobile"/)

  c.tasks = {
    dag: {
      status: "running",
      nodes: [
        { id: "n/alpha", title: "Alpha", status: "done", depends_on: [] },
        { id: "n/beta", title: "Beta", status: "running", depends_on: ["n/alpha", "n/beta"] },
        { id: "n/gamma", title: "Gamma", status: "pending", depends_on: ["n/alpha", "n/beta"] },
      ],
    },
  }
  c.tab = "dag"
  const dagHtml = taskView(c, false)
  assert.match(dagHtml, /data-node-id="n\/alpha"/)
  assert.match(dagHtml, /data-node-id="n\/beta"/)

  const memHtml = memoryPage({
    profile: "default",
    memory: {
      busy: false,
      index: 0,
      settings: { values: {}, limits: [] },
      graph: {
        scope: "profile",
        total: 1,
        pending: 0,
        records: [{ id: "r1", summary: "Keep tests fast", kind: "fact", date: "2026-12-31", automatic: false }],
        edges: [
          { from: "OMH", to: "Tests", relation: "prefers", record: "r1" },
          { from: "OMH", to: "Ghost", relation: "refs", record: "missing-record" },
        ],
      },
    },
  })
  assert.doesNotMatch(memHtml, /memoryRecord:-1/)
})

test("Phase 2 rich blocks render Mermaid SVG, A2UI charts, and Math safely without matching currency", () => {
  const flow = renderMermaidBlock("flowchart LR\nA[Input] --> B[Model]\nB -->|ok| C(Done)")
  assert.match(flow, /<svg class="mmdSvg"/)
  assert.match(flow, /Input/)
  assert.match(flow, /mmdEdgeLabel">ok</)

  const seq = renderMermaidBlock("sequenceDiagram\nUser->>Hermes: Hello\nHermes-->>User: Hi")
  assert.match(seq, /<svg class="mmdSvg"/)
  assert.match(seq, /mmdLifeline/)

  const a2ui = renderA2uiBlock(JSON.stringify({
    type: "bar",
    title: "Latency",
    items: [{ label: "p50", value: 120, unit: "ms" }, { label: "p95", value: 340, unit: "ms" }],
  }))
  assert.match(a2ui, /a2uiBars/)
  assert.match(a2ui, /340 ms/)

  assert.equal(looksLikeMath("100"), false)
  assert.equal(looksLikeMath("1,200.50"), false)
  assert.equal(looksLikeMath("x^2 + \\alpha"), true)
  const mathHtml = renderMath("\\frac{a^2}{b_1} + \\pi", true)
  assert.match(mathHtml, /class="mFrac"/)
  assert.match(mathHtml, /<sup>2<\/sup>/)
  assert.match(mathHtml, /<sub>1<\/sub>/)
  assert.match(mathHtml, /π/)

  const md = markdown("Price is $100 and $200, formula $x^2 + 1$.\n\n```mermaid\nflowchart TD\nA --> B\n```")
  assert.match(md, /\$100 and \$200/)
  assert.match(md, /class="mdMath"/)
  assert.match(md, /class="mmdSvg"/)
})

test("Phase 2 visual cron builder computes upcoming runs and workbench panel renders tree, artifacts, and inline review feedback", () => {
  const from = new Date("2026-12-31T08:30:00Z")
  const daily = nextCronRuns("0 9 * * *", 5, from)
  assert.equal(daily.valid, true)
  assert.equal(daily.runs.length, 5)
  assert.equal(nextCronRuns("invalid cron", 5, from).valid, false)
  assert.match(automationFormHtml("*/15 * * * *"), /cronPreset:0/)

  const tree = buildFileTree([{ path: "src/app.js", size: 120 }, { path: "src/ui/view.js", size: 80 }, { path: "README.md", size: 50 }])
  assert.equal(tree.dirs.has("src"), true)
  assert.equal(tree.files.length, 1)
  assert.equal(formatLineCitation("src/app.js", 10, 24), "@src/app.js:L10-L24")
  assert.equal(formatLineCitation("my dir/a.js", 5, 5), '@"my dir/a.js":L5')

  const c = conversation({
    session_id: "s1",
    info: { cwd: "/repo" },
    history: [
      { role: "assistant", content: "# Implementation Plan\n\nStep 1: Add docked panel\n\nStep 2: Add inline review comments across plans and diffs so users can iterate cleanly with Hermes without modal switching." },
      { role: "tool", name: "edit_file", args: '{"path":"src/app.js"}', content: '{"success":true,"diff":"--- a/src/app.js\\n+++ b/src/app.js\\n@@ -1 +1 @@\\n-old\\n+new"}' },
    ],
  })
  const arts = collectArtifacts(c)
  assert.equal(arts.length, 2)
  assert.equal(arts[0].kind, "diff")
  assert.equal(arts[1].kind, "plan")

  const feedback = composeReviewFeedback([
    { kind: "diff", title: "src/app.js", line: 4, excerpt: "+new", comment: "Use const here" },
  ])
  assert.match(feedback, /src\/app\.js \(line 4\)/)
  assert.match(feedback, /Use const here/)

  const s = {
    connected: true,
    profile: "default",
    workbenchTab: "artifacts",
    workbenchWidth: 380,
    workbench: { artifactId: arts[0].id, expandedDirs: new Set() },
    c,
  }
  const panel = workbenchPanel(s, "<div>overview</div>")
  assert.match(panel, /id="workbenchGrip"/)
  assert.match(panel, /style="width:380px"/)
  assert.match(panel, /data-action="wbArtLine:1"/)
  assert.match(panel, /data-action="wbApproveProceed"/)
})
