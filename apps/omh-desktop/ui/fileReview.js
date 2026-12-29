import { btn, esc, icon } from "./art.js"
import { toolRow, toolSummary } from "./activity.js"
import { fileToolName } from "./fileActivity.js"

const mutations = new Set(["write_file", "edit_file", "patch"])

function changedPaths(result, cwd) {
  const paths = [result.files_modified, result.files_created, result.files_deleted]
    .filter(Array.isArray).flat().filter(p => typeof p === "string" && p.trim())
  const root = typeof cwd === "string" && cwd.replace(/[\\/]+$/, "")
  return [...new Set(paths.map(path => {
    if (root && (path.startsWith(root + "/") || path.startsWith(root + "\\"))) path = path.slice(root.length + 1)
    return path.replace(/^\.[\\/]/, "")
  }))]
}

const incomplete = new Set(["blocked", "denied", "refused", "failed", "error", "cancelled", "interrupted", "no_change"])

// The inspector includes attempts. The chat shortcut needs evidence of a
// change, even when an old session retained a call without its result.
function* operations(c) {
  for (const [index, row] of c.messages.entries()) {
    if (row.role !== "tool" || (!mutations.has(fileToolName(row.name)) &&
      row.name !== "tool_call" && row.name !== "functions.tool_call")) continue
    const { name, phase, action, result } = toolSummary(row, c.info?.cwd)
    if (!mutations.has(name)) continue
    const paths = changedPaths(result, c.info?.cwd)
    const diff = typeof result.diff === "string" && result.diff.trim() ? result.diff : ""
    const changed = phase === "done" && !result.no_change && result.changed !== false &&
      result.verified !== false && !incomplete.has(row.status) && !incomplete.has(result.status) &&
      (result.success === true || result.ok === true || (Number.isInteger(result.bytes_written) && result.bytes_written >= 0) ||
        ["success", "completed"].includes(result.status) || !!diff || paths.length > 0)
    if (!paths.length && action.key) paths.push(action.key)
    yield { row, index, action, paths, diff, changed }
  }
}

export function reviewRow(c) {
  const files = new Set()
  let edits = 0, unknown = false
  for (const { changed, paths } of operations(c)) {
    if (!changed) continue
    edits++
    if (!paths.length) unknown = true
    paths.forEach(path => files.add(path))
  }
  if (!edits) return ""
  const target = unknown ? "" : files.size === 1 ? [...files][0] : files.size + " files"
  return '<div class="row reviewrow">' + icon("review") + '<span class="space clip">' +
    (target ? esc(target) + " · " : "") + edits + (edits === 1 ? " edit" : " edits") +
    "</span>" + btn("review", "Review", "soft") + "</div>"
}

function recordedDiff(diff) {
  if (!diff) return "<p>No diff was saved for this edit. See Raw details for the recorded request and result.</p>"
  // Keep the dialog responsive on large patches. Raw details retain the entire receipt.
  const lines = diff.split(/\r?\n/, 1001)
  const truncated = lines.length > 1000
  if (truncated) lines.pop()
  const body = lines.map(line => {
    const cls = /^(?:--- |\+\+\+ |@@)/.test(line) ? "diffHeader" :
      line.startsWith("+") ? "diffadd" : line.startsWith("-") ? "diffrem" : ""
    return cls ? '<span class="' + cls + '">' + esc(line) + "</span>" : esc(line)
  }).join("\n")
  return '<pre class="reviewDiff">' + body + "</pre>" +
    (truncated ? "<p>Showing the first 1,000 lines. See Raw details for the full recorded diff.</p>" : "")
}

function changeStep({ row, index, action, paths, diff }, open) {
  const key = "inspect-" + index
  const target = paths.length > 1 ? paths.length + " files" : paths[0]
  return '<details class="toolStep done" data-row="' + key + '"' + (open ? " open data-default-open" : "") + "><summary>" +
    icon("pencil") + '<span class="verb">' + esc(action.label) + "</span>" +
    (target ? '<span class="clip target fileTarget" title="' + esc(target) + '">' + esc(target) + "</span>" : "") +
    icon("right", "disclose") + '</summary><section class="toolBody">' +
    (paths.length > 1 ? '<div class="toolMeta">' + paths.map(esc).join("<br>") + "</div>" : "") +
    recordedDiff(diff) + '<details data-row="raw-' + key + '"><summary>Raw details</summary>' +
    [row.name, row.args, row.text].filter(Boolean).map(text => "<pre>" + esc(text) + "</pre>").join("") +
    "</details></section></details>"
}

export function fileReview(c) {
  const steps = [...operations(c)].reverse()
  if (!steps.length) return "<p>No matching tool calls in this conversation.</p>"
  const latest = steps.find(step => step.changed)
  return '<section class="toolFlow">' + steps.map(step => step.changed
    ? changeStep(step, step === latest)
    : toolRow(step.row, "inspect-" + step.index, c.info?.cwd).html).join("") + "</section>"
}
