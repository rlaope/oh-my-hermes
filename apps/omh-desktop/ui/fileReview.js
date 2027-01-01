import { btn, esc, icon, mini } from "./art.js"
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

function fileLangBadge(path) {
  const ext = String(path || "").split(".").at(-1)?.toLowerCase() || ""
  if (["js", "mjs", "cjs", "jsx"].includes(ext)) return ["JS", "js"]
  if (["ts", "tsx"].includes(ext)) return ["TS", "ts"]
  if (["py", "pyi"].includes(ext)) return ["PY", "py"]
  if (ext === "rs") return ["RS", "rs"]
  if (ext === "go") return ["GO", "go"]
  if (["css", "scss", "less", "json", "jsonc"].includes(ext)) return ["{ }", "brace"]
  if (["md", "mdx"].includes(ext)) return ["MD", "md"]
  if (["html", "htm", "xml", "svg"].includes(ext)) return ["<>", "html"]
  if (["sh", "zsh", "bash"].includes(ext)) return ["$", "sh"]
  if (["yml", "yaml", "toml"].includes(ext)) return ["≡", "cfg"]
  return ["·", "plain"]
}

function splitPathParts(path) {
  const clean = String(path || "").replace(/\\/g, "/")
  const idx = clean.lastIndexOf("/")
  return idx >= 0 ? { name: clean.slice(idx + 1), dir: clean.slice(0, idx) } : { name: clean, dir: "" }
}

export function diffLineStats(c) {
  const byFile = new Map()
  let edits = 0, added = 0, removed = 0, unknown = false
  if (!c?.messages?.length) return { files: 0, fileNames: [], perFile: [], edits: 0, added: 0, removed: 0, unknown: false }
  for (const { changed, paths, diff } of operations(c)) {
    if (!changed) continue
    edits++
    if (!paths.length) unknown = true
    let stepAdd = 0, stepRem = 0
    if (diff) {
      for (const line of diff.split(/\r?\n/)) {
        if (line.startsWith("+") && !line.startsWith("+++")) stepAdd++
        else if (line.startsWith("-") && !line.startsWith("---")) stepRem++
      }
    }
    added += stepAdd
    removed += stepRem
    for (const path of paths) {
      const prev = byFile.get(path) || { path, added: 0, removed: 0 }
      if (paths.length === 1) {
        prev.added += stepAdd
        prev.removed += stepRem
      }
      byFile.set(path, prev)
    }
  }
  const perFile = [...byFile.values()].map(entry => {
    const { name, dir } = splitPathParts(entry.path)
    const [badge, badgeCls] = fileLangBadge(entry.path)
    return { ...entry, name, dir, badge, badgeCls }
  })
  return { files: byFile.size, fileNames: [...byFile.keys()], perFile, edits, added, removed, unknown }
}

export function reviewRow(c) {
  const { files, fileNames, perFile, edits, added, removed, unknown } = diffLineStats(c)
  if (!edits) return ""
  const target = unknown ? "" : files === 1 ? fileNames[0] : files + " files"
  const delta = added || removed
    ? ' <span class="diffCounts"><span class="diffPlus">+' + added + '</span> <span class="diffMinus">-' + removed + "</span></span>"
    : ""
  const list = perFile.length
    ? '<div class="reviewFileList">' +
      perFile.map(f =>
        '<button type="button" class="reviewFileRow row" data-action="wbOpenCite" data-path="' + esc(f.path) + '" title="' + esc(f.path) + '">' +
        '<span class="fileLangBadge ' + f.badgeCls + '">' + esc(f.badge) + "</span>" +
        '<span class="reviewFileName">' + esc(f.name) + "</span>" +
        (f.dir ? '<span class="reviewFileDir clip space">' + esc(f.dir) + "</span>" : '<span class="space"></span>') +
        (f.added || f.removed
          ? '<span class="diffCounts"><span class="diffPlus">+' + f.added + '</span> <span class="diffMinus">-' + f.removed + "</span></span>"
          : "") +
        "</button>"
      ).join("") +
      "</div>"
    : ""
  return '<details class="reviewrow reviewCard" data-row="review-summary"><summary class="row reviewCardHead">' +
    icon("review") + '<span class="space clip reviewCardTitle">' +
    (target ? esc(target) + " · " : "") + edits + (edits === 1 ? " edit" : " edits") + delta +
    (perFile.length ? mini("down") : "") +
    "</span>" + btn("review", icon("review") + "Review", "soft") + "</summary>" + list + "</details>"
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
