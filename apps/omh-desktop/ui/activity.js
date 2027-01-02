import { esc, eyes, ic, icon, spin } from "./art.js"
import { gallery, imageList } from "./media.js"
import { imagePath } from "./uploads.js"
import { isTerminal, serviceActivity, serviceNames } from "./activityKinds.js"
import { waitClock } from "./activityClock.js"
import { commandTitle } from "./commandTitle.js"
import { computerActivity, screenInfo } from "./computerActivity.js"
import { fileActivity, fileToolName } from "./fileActivity.js"

const services = { github: "GitHub", git: "Git", browse: "Browser", computer: "Computer use", ...serviceNames }
const batches = {
  command: ["commands", "Running", "Ran"],
  git: ["Git commands", "Running", "Ran"],
  browse: ["browser actions", "Running", "Completed"],
  computer: ["computer actions", "Running", "Completed"],
  read: ["file reads", "Running", "Completed"],
  write: ["file writes", "Running", "Completed"],
  edit: ["edits", "Applying", "Applied"],
  search: ["file searches", "Running", "Ran"],
  web: ["web searches", "Running", "Ran"],
}

// Decode the desktop wire payload and the JSON strings stored by older Hermes
// versions. A command's own stdout is always rendered literally.
function object(value) {
  if (typeof value === "string") {
    if (!value.trimStart().startsWith("{")) return {}
    try { value = JSON.parse(value) } catch { return {} }
  }
  return value && typeof value === "object" && !Array.isArray(value) ? value : {}
}

const first = (...values) => values.find(s => typeof s === "string" && s.trim()) || ""
const clean = s => s.replace(/\s+/g, " ").trim()
const title = s => clean(s.replaceAll("_", " ")).replace(/^./, ch => ch.toUpperCase())
const operationLabels = new Map([
  ["omh_dag", "DAG"], ["omh_delegate_route", "Model route"], ["omh_gather_evidence", "Evidence collection"],
  ["omh_persistent", "Persistent task"], ["todo", "Task list"], ["todo_list", "Task list"],
  ["tool_describe", "Tool lookup"], ["delegate_task", "Delegation"],
])
const toolTitle = name => operationLabels.get(name) || title(name).replace(/^Omh\b/, "OMH")

// A DAG receipt counts invocations, without a per-call result or file identity.
export function toolCountLabel(identifier) {
  const name = identifier.trim().replace(/^functions\./, "")
  if (isTerminal(name)) return "Command"
  const file = fileActivity(name, {}, {}, "recorded")
  if (file) return file.noun
  const label = toolTitle(name.replace(/^mcp__(?:codex_apps__)?/, "").replace(/__+|[.:]+/g, " · ")) || "Tool"
  return label.length > 27 ? label.slice(0, 26).trimEnd() + "…" : label
}

// Compact histories sometimes echo the tool ID as a title in context.
// Keep structured paths and search strings intact even when they resemble IDs.
function summarySubject(row, name, label, action) {
  if (action.group || action.subject) return action.subject
  const context = first(row.context)
  if (!context) return ""
  const formatted = title(fileToolName(context.trim())).toLowerCase()
  if (formatted === title(name).toLowerCase() || formatted === label.toLowerCase()) return ""
  if (action.glyph === "todo" && /^(?:checking|updating) tasks$/.test(formatted)) return ""
  return context
}

function outcome(row, result) {
  if (!row.finished) return "live"
  if (row.missing) return "missing"
  const status = result.status || row.status
  if ((status === "blocked" && result.ok !== true) || result.approved === false || result.user_consent === false ||
    ["denied", "refused", "cancelled", "interrupted"].includes(status)) return "blocked"
  if (result.error || result.success === false || result.ok === false || result.is_error === true ||
    result.isError === true || ["error", "failed"].includes(status) ||
    (Number.isInteger(result.exit_code) && result.exit_code !== 0)) return "failed"
  return row.projected ? "recorded" : "done"
}

function describe(name, args, result, phase, cwd) {
  const service = serviceActivity(name, args, cwd) || computerActivity(name, args)
  if (service) {
    const label = phase === "live" ? service.running : phase === "done" ? service.done : services[service.group]
    return { glyph: service.glyph, label, subject: service.subject, group: service.group }
  }
  const operation = fileActivity(name, args, result, phase, cwd)
  if (operation) return operation
  const file = first(args.path, args.file_path, args.filename, name === "vision_analyze" && args.image_url)
  const display = file && cwd && (file.startsWith(cwd + "/") || file.startsWith(cwd + "\\")) ? file.slice(cwd.length + 1) :
    file.replace(/^.*[\\/]/, "")
  // Only shorten a redundant cd into this very workspace, and only in the summary.
  const command = first(args.command, args.cmd)
  const target = cwd && command.startsWith("cd " + cwd + " && ") ? command.slice(cwd.length + 7) : command
  const action = (glyph, running, done, subject = "") => ({
    glyph, label: phase === "live" ? running : phase === "done" ? done : toolTitle(name), subject,
  })
  if (isTerminal(name)) {
    const steps = commandTitle(target)
    return { ...action("term", "Running", "Ran", steps || target), steps: !!steps }
  }
  switch (name) {
    case "vision_analyze":
    case "view_image":
    case "read_image":
    case "open_image": return action("photo", "Viewing", "Viewed", display)
    case "image_generate": return action("photo", "Generating image", "Generated image")
    case "web_search": return action("search", "Searching for", "Searched for", first(args.pattern, args.query, display))
    case "todo":
    case "todo_list": return action("todo", "Checking tasks", "Checked tasks")
    case "omh_gather_evidence": return action("verified", "Gathering evidence", "Gathered evidence")
    case "omh_delegate_route": {
      const category = title(first(args.category, result.category))
      const model = first(result.applied?.alias, result.applied?.model)
      return action("route", "Selecting route", model ? "Routed" : "Checked route",
        [category, model].filter(Boolean).join(" → "))
    }
    case "omh_dag":
      if (args.action === "define") return action("dag", "Planning DAG", "Planned DAG", first(args.run))
      if (args.action === "settle") return action("dag", "Updating node", "Updated node", first(args.node))
      return action("dag", "Checking DAG", "Checked DAG", first(args.run))
    case "delegate_task": {
      const count = result.count || args.tasks?.length
      const group = Number.isInteger(count) && count > 1
      const goal = first(result.goals?.[0], args.tasks?.[0]?.goal, args.goal).replace(/\s*\[dag:.*?\]$/, "")
      return action("agents", "Delegating", result.status === "dispatched" ? "Started" : "Delegated",
        group ? count + " subagents" : goal || "Subagent")
    }
    case "tool_describe":
      return action("box", "Checking tools", "Checked tools",
        Array.isArray(args.names) ? args.names.filter(n => typeof n === "string").map(n => toolTitle(fileToolName(n))).join(", ") : "")
    default:
      return action("box", "Using", "Used", phase === "live" || phase === "done" ? toolTitle(name) : "")
  }
}

const timing = seconds => !Number.isFinite(seconds) || seconds < 0 ? "" :
  seconds < 1 ? Math.round(seconds * 1000) + " ms" : Number(seconds.toFixed(1)) + "s"

// A later call can overwrite a browser scratch file. Only the adapter's
// frozen handle can identify the frame this call produced.
const browserScratch = /(?:^|[\\/])(?:browser-harness[\\/]tmp|cache[\\/]browser-use[\\/]workspace)[\\/]/i
const capturePath = result => first(result.screenshot_path, result.meta?.screenshot_path, result.image_path, result.meta?.image_path)

// Prefer the adapter's session-bound handles. Older and compact rows can
// still identify a workspace image by a named field. Never scan free text,
// a shell command, arbitrary path arguments, or a model's prose for files.
function toolImages(row, name, args, result, phase) {
  if (phase !== "done" && phase !== "recorded") return null
  const viewing = ["vision_analyze", "view_image", "open_image", "read_image"].includes(name)
  const screenshot = first(result.screenshot_path, result.meta?.screenshot_path)
  const generated = name === "image_generate"
  let images = imageList(row.images)
  if (!images.length) {
    const ref = first(viewing && first(args.image_url, args.path, args.file_path),
      generated && first(result.host_image, result.image), capturePath(result))
    if (!imagePath(ref) || browserScratch.test(ref)) return null
    images = imageList([{ ref }])
    if (!images.length) return null
  }
  const kind = phase === "recorded" && !(viewing && row.viewed) ? "reference" : viewing ? "Viewed" : generated ? "Generated" :
    screenshot || name === "browser_exec" || name === "computer_use" ? "Captured" : "Returned"
  return { images, kind }
}

function toolText(label, value) {
  if (!value) return ""
  return '<div class="codeblock toolText"><div class="row">' + title(label) +
    ic("copyCode", "stack", "Copy " + label, "end") + "</div><pre><code>" +
    esc(value) + "</code></pre></div>"
}

const rows = new WeakMap()

export function toolSummary(row, cwd) {
  let args = object(row.args)
  let name = first(row.name, "Tool")
  // History retains the gateway's tool discovery wrapper. Live events name
  // its target directly. Never infer a single target for a batch.
  if (name === "tool_call" || name === "functions.tool_call") {
    const child = Array.isArray(args.calls) ? (args.calls.length === 1 ? args.calls[0] : null) : args
    if (typeof child?.name === "string") {
      name = child.name
      args = object(child.arguments ?? child.args)
    }
  }
  name = fileToolName(name)
  const result = object(row.text)
  // A status probe before the first definition found no run. Keep the
  // original refusal in the disclosure and never soften a blocked mutation.
  if (name === "omh_dag" && row.finished && !row.missing && !args.run &&
      result.status === "refused" && result.reason === "run_not_found" &&
      result.action === "status" && (!args.action || args.action === "status")) {
    return { name, args, result, phase: "empty", action: { glyph: "dag", label: "No active DAG" } }
  }
  const phase = outcome(row, result)
  const action = describe(name, args, result, phase, cwd)
  return { name, args, result, phase, action }
}

export function toolRow(row, index, cwd) {
  // Avoid decoding and escaping the entire tool history for each new event.
  const cached = rows.get(row)
  if (cached && !cached.waiting && cached.index === index && cached.cwd === cwd && cached.finished === row.finished &&
      cached.name === row.name && cached.context === row.context && cached.duration === row.duration &&
      cached.missing === row.missing && cached.args === row.args && cached.sourceImages === row.images &&
      cached.text === row.text && cached.status === row.status) return cached
  const { name, args, result, phase, action } = toolSummary(row, cwd)
  const { glyph } = action
  // Compact history establishes a recorded call, not its outcome. Use nouns
  // until the gateway supplies an actual result, especially for commands.
  const recorded = { term: "Command", search: "Search", dag: "DAG", route: "Model route", agents: "Delegation" }
  const label = phase === "recorded" && !action.group && !action.noun ? recorded[glyph] || toolTitle(name) :
    isTerminal(name) && phase === "failed" && !action.group ? "Failed" : action.label
  const subject = summarySubject(row, name, label, action)
  const live = phase === "live"
  const dots = live && !action.group && !action.noun // one moving thing per row: dots, or a shimmer beside a kept icon
  const waiting = live && waitClock(row, name, args)
  const terminal = isTerminal(name)
  const failed = terminal && phase === "failed" && !action.group
  const status = failed ? "" : phase === "blocked" ? (["interrupted", "cancelled"].includes(result.status || row.status)
    ? "Stopped" : "Blocked") : phase === "failed" ? "Failed" : phase === "missing" ? "No result" : ""
  const command = terminal ? first(args.command, args.cmd) : ""
  const output = first(terminal && first(result.output, result.stdout), result.user_summary, result.error,
    result.say, result.output, result.content, result.stdout, result.text_summary, result.analysis,
    action.noun && first(result.diff, result.note))
  const duration = timing(row.duration)
  const exit = Number.isInteger(result.exit_code) && phase !== "blocked" ? "Exit " + result.exit_code : ""
  const media = toolImages(row, name, args, result, phase)
  const previewNote = !media && phase === "done" && /^(?:functions\.)?browser_exec$/.test(name) &&
    browserScratch.test(capturePath(result))
    ? "<p>No saved preview for this capture. Ask Hermes to save the next screenshot in this session’s browser workspace.</p>" : ""
  const detail = terminal
    ? toolText("command", command) + toolText("output", output) + toolText("stderr", first(result.stderr))
    : [output, first(result.stderr)].filter(Boolean).map(line => "<pre>" + esc(line) + "</pre>").join("")
  const raw = [row.args, row.text].filter(Boolean).map(line => "<pre>" + esc(line) + "</pre>").join("")
  const meta = [action.noun || services[action.group] || toolTitle(name), action.path, action.range,
    exit, action.noun && duration].filter(Boolean).join(" · ")
  const targetClass = command && !action.group && !action.steps ? " cmd" : action.noun ? " fileTarget" : ""
  const displayGlyph = glyph === "github" && phase === "done" && action.label === "Requested PR merge" ? "prMerged" : glyph
  const glyphClass = displayGlyph === "prMerged" ? "prGlyph merged" : ""
  const html = '<details class="toolStep ' + phase + '" data-row="' + esc(index) + '"><summary>' +
    (waiting ? icon("clock") + waiting :
      (dots ? spin : icon(displayGlyph, glyphClass)) + '<span class="verb' + (failed ? " toolFlag" : live && !dots ? " shimmer" : "") + '">' + esc(label) + '</span>' +
      (subject ? '<span class="clip target' + targetClass + '">' + esc(clean(subject)) + "</span>" : "") +
      (action.range ? '<small class="fileRange">' + esc(action.range) + "</small>" : "")) +
    (status ? '<span class="toolFlag">' + esc(status) + "</span>" : "") +
    (duration ? "<small>" + duration + "</small>" : "") + icon("right", "disclose") + "</summary>" +
    '<section class="toolBody"><div class="toolMeta">' + esc(meta) +
    "</div>" + (row.projected ? "<p>Result unavailable in history.</p>" : "") + previewNote + detail +
    (raw ? '<details data-row="raw-' + esc(index) + '"><summary>Raw details</summary><pre>' +
      esc(row.name || name) + "</pre>" + raw + "</details>" : "") + "</section></details>"
  const entry = { html, title: clean(label + " " + (subject || "")), phase, index, cwd, finished: row.finished, missing: row.missing, args: row.args, glyph,
    screen: screenInfo(name, args, action),
    name: row.name, fileKey: action.key, fileName: action.subject, context: row.context, duration: row.duration,
    waiting: !!waiting, family: waiting ? undefined : action.group || action.family ||
      (terminal ? "command" : name === "web_search" ? "web" : undefined),
    text: row.text, status: row.status, sourceImages: row.images, media }
  if (Number.isInteger(index)) rows.set(row, entry)
  return entry
}

function group(tools, label, glyph, { live = false, progress = "", images = false } = {}) {
  const extra = images ? " imageSteps" : live ? " live" : ""
  return '<details class="previousSteps' + extra + '" data-row="group-' + tools[0].index + '"><summary>' +
    icon(glyph) + (images ? esc(label) : '<span class="verb' + (live ? ' shimmer' : '') + '">' + esc(label) + "</span>") +
    (progress ? "<small>" + esc(progress) + "</small>" : "") +
    icon("right", "disclose") + "</summary>" + tools.map(t => t.html).join("") + "</details>"
}

function batch(tools) {
  const { family, glyph, phase } = tools[0]
  const [noun, running, done] = batches[family] || [services[family] + " requests", "Running", "Completed"]
  const count = tools.length
  if (phase === "recorded") return group(tools, count + " recorded " + noun, glyph)
  const finished = tools.reduce((n, t) => n + Number(t.phase === "done"), 0)
  const live = finished < count
  let label = (live ? running : done) + " " + count + " " + noun
  if (family === "read" && tools.every(t => t.fileKey)) {
    const paths = new Set(tools.map(t => t.fileKey))
    const times = count === 2 ? " twice" : " " + count + " times"
    label = (live ? "Reading " : "Read ") + (paths.size === 1 ? clean(tools[0].fileName) + times :
      paths.size + " files" + (paths.size < count ? " · " + count + " reads" : ""))
  }
  return group(tools, label, glyph,
    { live, progress: live && finished ? finished + " done" : "" })
}

function imageSteps(tools) {
  const images = tools.flatMap(tool => tool.media.images)
  const kind = tools[0].media.kind
  const count = images.length + " image"
  const label = kind === "reference" ? count + (images.length === 1 ? " reference" : " references") :
    kind + " " + count + (images.length === 1 ? "" : "s")
  return gallery(images, "tools-" + tools[0].index, label, group(tools, "Tool details", "dots", { images: true }))
}

export function toolFlow(messages, start, end, cwd) {
  return drawTools(messages.slice(start, end).map((row, i) => toolRow(row, start + i, cwd)))
}

export function drawTools(tools) {
  // Keep unconfirmed history separate from observed calls. Failures,
  // interruptions and individual service icons stay visible in mixed runs.
  const output = []
  const foldable = step => !step.media && !Object.hasOwn(services, step.family) &&
    ["done", "recorded"].includes(step.phase)
  const pair = (a, b) => a.family && a.family === b?.family && !a.media && !b.media &&
    (a.phase === "recorded" ? b.phase === "recorded" :
      (a.phase === "done" || a.phase === "live") && (b.phase === "done" || b.phase === "live"))
  for (let i = 0; i < tools.length;) {
    const step = tools[i]
    let after = i + 1
    if (step.media) {
      while (after < tools.length && tools[after].media?.kind === step.media.kind) after++
      output.push(imageSteps(tools.slice(i, after)))
    } else if (pair(step, tools[after])) {
      while (pair(step, tools[after])) after++
      output.push(batch(tools.slice(i, after)))
    } else {
      if (foldable(step)) {
        while (after < tools.length - 2 && foldable(tools[after]) && tools[after].phase === step.phase &&
          !pair(tools[after], tools[after + 1])) after++
      }
      if (after - i >= 3) output.push(group(tools.slice(i, after), (after - i) + " earlier steps", "stack"))
      else output.push(...tools.slice(i, after).map(t => t.html))
    }
    i = after
  }
  return '<section class="toolFlow">' + output.join("") + "</section>"
}

export function activityLine(c, folded = false) {
  if (c.gap || c.decisions?.length || c.messages.at(-1)?.streaming) return ""
  const agents = c.activeAgents?.size || 0
  const active = (c.pending || c.running) && !c.messages.some(r => r.role === "tool" && !r.finished)
  const text = active ? c.activity || (agents ? "" : c.running ? "Thinking" : "Sending") : ""
  // The fold already shows it; only a screen reader still needs to hear it.
  const heard = folded && text ? '<span class="sr" role="status">' + esc(text) + "</span>" : ""
  const label = folded ? "" : text
  if (!label && !agents) return heard
  return heard + '<div class="row activity" role="status">' +
    (label ? eyes(true) + '<span class="clip">' + esc(label) + "</span>" : "") +
    (agents ? '<span class="liveAgents">' + (label ? icon("agents") : spin) + agents + (agents === 1 ? " subagent running" :
      " subagents running") + "</span>" : "") + "</div>"
}
