import { icon, btn, ic, esc, eyes, spin } from "./art.js"
import { layers, textOf } from "./state.js"

/** @type {Array<[RegExp, string]>} */
const logos = [
  [/claude|anthropic/, "claude-color"],
  [/gemini|google|vertex/, "gemini-color"],
  [/gemma/, "gemma-color"],
  [/qwen|alibaba|dashscope/, "qwen-color"],
  [/deepseek/, "deepseek-color"],
  [/grok|xai/, "grok"],
  [/mistral/, "mistral-color"],
  [/minimax/, "minimax-color"],
  [/llama|meta/, "meta-color"],
  [/glm|zhipu|z\.ai/, "zhipu-color"],
  [/kimi|moonshot/, "kimi-color"],
  [/hermes|nous/, "nousresearch"],
  [/gpt|codex|openai|^o[1-9]/, "openai"],
  [/openrouter/, "openrouter"],
  [/groq/, "groq"],
  [/perplexity|sonar/, "perplexity-color"],
  [/nvidia/, "nvidia-color"],
  [/cohere/, "cohere-color"],
  [/cerebras/, "cerebras-color"],
  [/bedrock|aws/, "aws-color"],
  [/doubao/, "doubao-color"],
  [/hunyuan/, "hunyuan-color"],
  [/baichuan/, "baichuan-color"],
  [/stepfun/, "stepfun-color"],
  [/^yi-/, "yi-color"],
]

export function mark(model, provider = "") {
  const brand = [model, provider]
    .map((s) => logos.find(([re]) => re.test(String(s).toLowerCase()))?.[1])
    .find(Boolean)
  return brand ? '<img class="modelmark" alt="" src="./assets/' + brand + '.svg">' : icon("box", "violet")
}

function inline(line) {
  return esc(line).replace(
    /`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    (_, code, bold, label, url) =>
      code
        ? "<code>" + code + "</code>"
        : bold
          ? "<strong>" + bold + "</strong>"
          : '<button class="link" data-action="url" data-url="' +
            url +
            '">' +
            label +
            icon("globe") +
            "</button>",
  )
}

// Tokenize a small Markdown subset. All model, terminal and file text is inert.
export function markdown(text) {
  return String(text)
    .split(/^```/gm)
    .map((block, i) => {
      if (i % 2) {
        const nl = block.indexOf("\n")
        const lang = nl >= 0 ? block.slice(0, nl) : ""
        return (
          '<div class="codeblock"><div class="row">' +
          esc(lang) +
          ic("copyCode", "stack", "Copy code", "end") +
          "</div><pre><code>" +
          esc(block.slice(nl + 1)) +
          "</code></pre></div>"
        )
      }
      const out = []
      let table = false
      for (const line of block.split("\n")) {
        if (/^\s*\|.*\|\s*$/.test(line)) {
          if (!table) {
            out.push('<div class="table"><table>')
            table = true
          }
          if (!/^\s*\|[:|\s-]+\|\s*$/.test(line))
            out.push(
              "<tr>" +
                line
                  .trim()
                  .slice(1, -1)
                  .split("|")
                  .map((c) => "<td>" + inline(c.trim()) + "</td>")
                  .join("") +
                "</tr>",
            )
          continue
        }
        if (table) {
          out.push("</table></div>")
          table = false
        }
        if (/^#{1,6} /.test(line)) out.push("<h3>" + inline(line.replace(/^#+ /, "")) + "</h3>")
        else if (/^\s*[-*+] /.test(line))
          out.push('<div class="bullet">' + inline(line.replace(/^\s*[-*+] /, "")) + "</div>")
        else if (line.startsWith("> ")) out.push("<blockquote>" + inline(line.slice(2)) + "</blockquote>")
        else if (line.trim()) out.push("<div>" + inline(line) + "</div>")
        else if (out.length) out.push('<div class="breath"></div>')
      }
      if (table) out.push("</table></div>")
      return out.join("")
    })
    .join("")
}

// On resume, Hermes can supply the expanded workflow in a user-role row.
// Keep its exact content available without making it the entire conversation.
function historyWorkflow(text) {
  const skill = text.match(/^\[IMPORTANT: The user has invoked the "(dag-ulw|ulw-work)" skill, indicating they want you to follow its instructions\. The full skill content is loaded below\.\]/)
  const instruction = "\n\nThe user has provided the following instruction alongside the skill invocation: "
  if (skill) {
    const start = text.indexOf(instruction, skill[0].length)
    if (start >= 0) return { name: "Skill instructions", prompt:
      "/" + skill[1] + " " + text.slice(start + instruction.length) }
  }
  const marker = text.indexOf("\n\nPersistent mode is active for this objective only. Work within the user's original scope and approvals.")
  if (marker > 0 && text.endsWith("'Persistent: complete' after reporting verification evidence.")) {
    if (text.startsWith("User objective:\n"))
      return { name: "Persistent instructions", prompt: "/persistent start " + text.slice("User objective:\n".length, marker) }
    if (text.startsWith("Continue the original persistent objective in this conversation. Keep all previous constraints."))
      return { name: "Persistent follow-up", prompt: "" }
  }
  if (text.startsWith("[ASYNC DELEGATION BATCH COMPLETE — deleg_") &&
      text.includes("\n[INTERNAL NOTIFICATION — generated by the Hermes gateway, not written by a human user."))
    return { name: "Delegation results", prompt: "" }
  return null
}

export function transcript(c) {
  const rows = c.messages.map((r, i) => {
    if (r.role === "user") {
      const workflow = r.history && historyWorkflow(r.text)
      const message = workflow ? workflow.prompt : r.text
      const bubble = message ? '<div class="user">' + esc(message) + "</div>" : ""
      return workflow ? bubble + '<details class="log" data-row="' + i + '"><summary>' +
        icon("right") + workflow.name + "</summary><pre>" + esc(r.text) + "</pre></details>" : bubble
    }
    if (r.role === "notice") return '<div class="noticeRow">' + esc(r.text) + "</div>"
    if (r.role === "side")
      return (
        '<details class="log sideAnswer" open><summary>' +
        icon("chat") +
        esc(r.name) +
        " · " +
        esc(r.question || "") +
        '</summary><section class="prose">' +
        markdown(r.text) +
        "</section></details>"
      )
    if (r.role === "tool")
      return (
        '<details class="log" data-row="' +
        i +
        '"><summary>' +
        (r.finished ? icon("right") : spin) +
        esc(r.name) +
        '<span class="clip dim">' +
        esc((r.args || "").replace(/\s+/g, " ").slice(0, 96)) +
        "</span></summary><pre>" +
        esc(r.args || "") +
        "</pre><pre>" +
        esc(r.text) +
        "</pre></details>"
      )
    return (
      '<div class="answer' +
      (r.streaming ? " streaming" : "") +
      '"><div class="prose">' +
      markdown(r.text) +
      (r.streaming ? "" : '<div class="copyrow">' + ic("copy:" + i, "stack", "Copy reply") + "</div>") +
      "</div></div>"
    )
  })
  const edits = c.messages.filter(
    (r) => r.role === "tool" && r.finished && /patch|write|edit|replace|create_file/.test(r.name),
  )
  if (edits.length && !c.running)
    rows.push(
      '<div class="row reviewrow">' +
        icon("review") +
        '<span class="space">' +
        edits.length +
        (edits.length === 1 ? " file operation" : " file operations") +
        "</span>" +
        btn("review", "Review", "soft") +
        "</div>",
    )
  if (c.running || c.pending)
    rows.push(
      '<div class="row activity" role="status">' +
        eyes(true) +
        spin +
        '<span class="shimmer clip">' +
        esc(c.activity || (c.running ? "Working" : "Sending")) +
        "</span></div>",
    )
  return rows.join("")
}

function glyph(status) {
  if (["running", "in_progress", "active"].includes(status)) return spin
  if (["completed", "returned", "done"].includes(status)) return icon("tick", "green")
  if (["failed", "cancelled"].includes(status)) return icon("x", "amber")
  if (["blocked", "paused"].includes(status)) return icon("pause", "amber")
  return '<i class="emptytick"></i>'
}

// Use model IDs rather than provider names. Two models from the same catalog
// keep separate traces, while an unobserved worker never inherits a color.
function traceColors(nodes) {
  const colors = new Map()
  const hues = []
  for (const { model } of nodes) {
    if (!model || colors.has(model)) continue
    let hash = 2166136261
    for (const char of String(model)) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619)
    let hue = (708 - (hash >>> 0) % 360) % 360
    // Separate near-identical hues in this graph, including private model IDs.
    for (let i = 0; i < 12 && hues.some(h => Math.abs(h - hue) < 24 || Math.abs(h - hue) > 336); i++)
      hue = (hue + 137) % 360
    hues.push(hue)
    colors.set(model, "--trace:hsl(" + hue + " 78% 76%)")
  }
  return colors
}

function tracePath(start, end, y1, y2, crossesColumn) {
  const mid = (start + end) / 2
  if (!crossesColumn) return `M${start} ${y1}C${mid} ${y1} ${mid} ${y2} ${end} ${y2}`
  // Keep a link that skips a layer clear of the cards in between.
  return `M${start} ${y1}C${start + 32} ${y1} ${start + 12} 6 ${start + 40} 6` +
    `H${end - 40}C${end - 12} 6 ${end - 32} ${y2} ${end} ${y2}`
}

function graph(dag, focus = null) {
  const nodes = dag.nodes || []
  if (!nodes.length) return '<p class="inset">' + esc(dag.status) + "</p>"
  const groups = layers(nodes)
  const colors = traceColors(nodes)
  const width = focus ? 246 : groups.length > 2 ? 198 : 236
  const gap = groups.length > 2 ? 58 : 86
  const height = Math.max(...groups.map(group => group.length)) * 80 + 12
  const points = new Map()
  groups.forEach((group, column) => group.forEach((n, row) => {
    points.set(n.id, {
      x: 16 + column * (width + gap),
      y: Math.round(6 + ((row + 0.5) * (height - 12)) / group.length),
      color: colors.get(n.model) || "", active: ["running", "active", "in_progress"].includes(n.status),
      selected: n === focus, incoming: [], outgoing: [],
    })
  }))

  const links = []
  for (const node of nodes) {
    const to = points.get(node.id)
    for (const parent of node.depends_on || []) {
      const from = points.get(parent)
      if (!from || from.x >= to.x) continue
      const link = { from, to, y1: from.y, y2: to.y }
      from.outgoing.push(link)
      to.incoming.push(link)
      links.push(link)
    }
  }
  // Give each dependency its own port, ordered by the other end of the link.
  const offset = (i, total) => (i - (total - 1) / 2) * Math.min(16, 38 / Math.max(total - 1, 1))
  for (const { incoming, outgoing } of points.values()) {
    incoming.sort((a, b) => a.from.y - b.from.y).forEach((link, i) => link.y2 += offset(i, incoming.length))
    outgoing.sort((a, b) => a.to.y - b.to.y).forEach((link, i) => link.y1 += offset(i, outgoing.length))
  }
  const edges = links.map(({ from, to, y1, y2 }) => {
    const end = to.x - 3
    const d = tracePath(from.x + width, end, y1, y2, to.x - from.x > width + gap)
    const muted = focus && !from.selected && !to.selected ? ' opacity="0.36"' : ""
    return `<g style="${from.color}"${muted}><path class="traceLink" d="${d}"/>` +
      (from.active || to.active ? `<path class="tracePulse" pathLength="100" d="${d}"/>` : "") +
      `<circle cx="${end}" cy="${y2}" r="2.6"/></g>`
  })
  const cards = nodes.map((node, i) => {
    const { x, y, color, active } = points.get(node.id)
    const title = node.title || node.id
    const description = node.model || node.worker || node.status || ""
    const duration = seconds(node.elapsed_seconds)
    const body = '<span class="dagName">' + glyph(node.status) + "<b>" + esc(title) + "</b></span>" +
      '<span class="dagRoute">' + (node.model ? mark(node.model) : "") +
      '<span class="clip">' + esc(description) + "</span>" +
      (duration ? "<small>" + esc(duration) + "</small>" : "") + "</span>"
    const label = [title, node.model || node.worker, node.status, duration].filter(Boolean).join(" · ")
    return `<div style="left:${x}px;top:${y - 34}px;${color}">` +
      btn("node:" + i, body, "dagCard" + (color ? " assigned" : "") + (active ? " active" : "") +
        (node === focus ? " inspected" : ""), label, false, focus ? node === focus : null) + "</div>"
  })
  const span = groups.length * (width + gap) - gap + 32
  return '<div class="graphScroll scroll"><div class="diagram network dagNetwork" ' +
    `style="width:${span}px;height:${height}px;--node-width:${width}px">` +
    '<svg aria-hidden="true" class="edges">' + edges.join("") + "</svg>" + cards.join("") + "</div></div>"
}

// The inspector follows live task updates. Use the node ID so a reordered graph
// cannot silently swap the result being read for a different worker's result.
export function dagInspector(dag, selectedId) {
  const nodes = dag?.nodes || []
  if (!nodes.length) return '<p class="dim">No nodes available for this run.</p>'
  const focus = nodes.find(n => n.id === selectedId) ||
    nodes.find(n => ["running", "active", "in_progress", "failed", "blocked"].includes(n.status)) || nodes.at(-1)
  const legend = [...traceColors(nodes)].map(([model, color]) =>
    '<span style="' + color + '"><i></i>' + esc(model) + '</span>').join("")
  return '<div class="dagSummary"><strong>' + esc(dag.status || "Unknown") + '</strong>' +
    nodes.length + (nodes.length === 1 ? " node" : " nodes") + legend + '</div>' +
    '<div class="dagSplit">' + graph(dag, focus) + '<section class="dagInfo scroll">' +
    '<h3>' + esc(focus.title || focus.id) + '</h3>' + nodeDetails(focus) + '</section></div>'
}

export function taskView(c) {
  const { todos = [], dag } = c.tasks
  if (c.collapsed || !(todos.length || dag)) return ""
  const total = todos.filter((t) => t.status !== "cancelled").length
  const count = todos.filter((t) => t.status === "completed").length
  const isTodo = todos.length && (c.tab === "todos" || !dag)
  const selected = (b) => "tasktab " + (b ? "selected" : "")
  const header =
    '<div class="row taskheader">' +
    (todos.length
      ? btn(
          "todos",
          icon("todo") + 'Todo <span class="tcount">' + count + " / " + total + "</span>",
          selected(isTodo),
        )
      : "") +
    (dag ? btn("dag", icon("dag") + "DAG", selected(!isTodo)) : "") +
    '<span class="space"></span><span class="dim counts">' +
    (isTodo
      ? todos.filter((t) => t.status === "in_progress").length + " in progress"
      : esc(dag.status) + " · " + (dag.nodes?.length || 0) + " nodes") +
    "</span>" +
    (!isTodo && dag?.nodes?.length ? ic("expandDag", "expand", "Expand DAG") : "") +
    ic("collapseTasks", "down", "Collapse task view") +
    "</div>"
  const body = isTodo
    ? '<div class="todoitems scroll" role="list">' +
      todos
        .map(
          (t) =>
            '<div role="listitem" class="todorow ' +
            (["completed", "in_progress", "cancelled"].includes(t.status) ? t.status : "") +
            (t.parent ? " nested" : "") +
            '" title="' +
            esc(t.reason || t.status) +
            '"><span class="todoicon">' +
            glyph(t.status) +
            '</span><span class="todotext">' +
            esc(t.content) +
            "</span></div>",
        )
        .join("") +
      "</div>"
    : graph(dag)
  return '<div class="graphlayer">' + header + body + "</div>"
}

export function persistent(c) {
  const p = c.tasks.persistent
  if (!p) return ""
  const active = p.status === "running"
  const controls = active || ["paused", "armed"].includes(p.status)
  return (
    '<div class="dock">' +
    glyph(p.status) +
    btn(
      "persistentInfo",
      "Persistent · " +
        esc(p.status) +
        (p.turns != null ? " · " + p.turns + (p.max_turns ? " / " + p.max_turns : "") : ""),
      "",
      p.reason || p.objective || "Persistent details",
    ) +
    '<span class="clip space">' +
    esc(p.objective || p.reason || "") +
    "</span>" +
    (active
      ? btn("pause", "Pause", "soft")
      : p.status === "paused"
        ? btn("resume", "Resume", "soft")
        : "") +
    (controls ? btn("stopPersistent", "Stop") : "") +
    "</div>"
  )
}

export function details(data) {
  if (data == null) return ""
  if (typeof data !== "object") return "<pre>" + esc(data) + "</pre>"
  return Object.entries(data)
    .filter(([, v]) => v != null && v !== "")
    .map(
      ([k, v]) =>
        '<div class="kv"><small>' +
        esc(k.replaceAll("_", " ")) +
        "</small><pre>" +
        esc(textOf(v)) +
        "</pre></div>",
    )
    .join("")
}

// These snapshots have distinct owners. A successful turn is not a verified goal.
function taskSnapshot(status, heading, facts) {
  const rows = facts.filter(([, value]) => value != null && value !== "")
    .map(([label, value]) => "<dt>" + label + "</dt><dd>" + esc(String(value)) + "</dd>").join("")
  return '<section class="taskSnapshot"><div class="row snapshotHeader">' + glyph(status) +
    esc(status || "Unknown") + heading + '</div><dl>' + rows + "</dl></section>"
}

function seconds(value) {
  return Number.isFinite(value) ? Number(value.toFixed(2)) + "s" : ""
}

export function nodeDetails(node) {
  const model = node.model ? '<span class="row end">' + mark(node.model) + esc(node.model) + "</span>" : ""
  return taskSnapshot(node.status, model, [
    ["Outcome", node.outcome],
    ["Reason", node.reason !== node.outcome && node.reason !== node.status ? node.reason : ""],
    ["Depends on", node.depends_on?.join(", ")],
    ["Elapsed", seconds(node.elapsed_seconds)],
    ["Output tokens", node.output_tokens?.toLocaleString("en-US")],
    ["Handoff checked", node.handoff_checked],
    ["Attempt", node.attempt], ["Cycle", node.cycle],
    ["Node", node.id], ["Role", node.role], ["Worker", node.worker],
    ["Ledger pruned", node.ledger_pruned],
  ])
}

export function persistentDetails(goal) {
  const rounds = goal.rounds ?? goal.turns
  const limit = goal.max_rounds ?? goal.max_turns
  return taskSnapshot(goal.status, '<span class="end">' + esc(goal.strategy || "") + "</span>", [
    ["Objective", goal.objective || goal.title],
    ["Rounds", rounds == null ? "" : rounds + (limit ? " of " + limit : "")],
    ["Review", goal.review], ["Reason", goal.reason],
    ["Progress", goal.progress], ["Elapsed", seconds(goal.elapsed_seconds)],
    ["Time limit", seconds(goal.max_seconds)], ["Wait", goal.wait_seconds > 0 ? seconds(goal.wait_seconds) : ""],
  ])
}
