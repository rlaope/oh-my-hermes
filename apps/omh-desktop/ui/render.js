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

export function transcript(c) {
  const rows = c.messages.map((r, i) => {
    if (r.role === "user") return '<div class="user">' + esc(r.text) + "</div>"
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

function graph(dag) {
  const nodes = dag.nodes || []
  if (!nodes.length) return '<p class="inset">' + esc(dag.status) + "</p>"
  const groups = layers(nodes)
  const height = Math.max(...groups.map((group) => group.length)) * 72
  const points = new Map()
  groups.forEach((group, x) =>
    group.forEach((n, y) => points.set(n.id, { x: x * 222 + 10, y: ((y + 0.5) * height) / group.length })),
  )
  const edges = [],
    cards = []
  nodes.forEach((node, i) => {
    const { x, y } = points.get(node.id)
    for (const parent of node.depends_on || []) {
      const from = points.get(parent)
      if (!from || from.x >= x) continue
      const left = from.x + 176
      const d =
        "M" +
        left +
        " " +
        from.y +
        "C" +
        (left + 25) +
        " " +
        from.y +
        " " +
        (x - 25) +
        " " +
        y +
        " " +
        x +
        " " +
        y
      edges.push(
        '<path d="' + d + '"/>' + (node.status === "running" ? '<path class="live" d="' + d + '"/>' : ""),
      )
    }
    const model = node.model
    const body =
      '<span class="row ntitle">' +
      glyph(node.status) +
      '<b class="clip">' +
      esc(node.title || node.id) +
      '</b></span><span class="nmodel">' +
      (model ? mark(model) : "") +
      "<span>" +
      esc(model || node.worker || node.status) +
      "</span></span>"
    cards.push(
      '<div style="left:' +
        x +
        "px;top:" +
        (y - 30) +
        'px">' +
        btn(
          "node:" + i,
          body,
          "node " + (node.status === "running" ? "sel" : ""),
          [node.title, node.model, node.status].filter(Boolean).join(" · "),
        ) +
        "</div>",
    )
  })
  return (
    '<div class="graphScroll scroll"><div class="diagram network" style="width:' +
    (groups.length * 222 - 26) +
    "px;height:" +
    height +
    'px"><svg aria-hidden="true" class="edges">' +
    edges.join("") +
    "</svg>" +
    cards.join("") +
    "</div></div>"
  )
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
