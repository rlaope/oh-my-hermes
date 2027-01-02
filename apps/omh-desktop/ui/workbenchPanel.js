// Docked, resizable right Workbench panel: Overview | Files (Tree + Grep + Viewer + Cite) |
// Artifacts (Changes + Plans + multi-comment inline review loop) | Rules & Skills.
import { btn, esc, ic, icon, mini, spin } from "./art.js"
import { highlightCode, normalizeLanguage } from "./highlight.js"
import { toolSummary } from "./activity.js"
import { fileToolName } from "./fileActivity.js"
import { catalogFor } from "./invocations.js"
import { previewErrorCount, renderPreviewTab } from "./previewPanel.js"
import { skillBadge } from "./omhTools.js"

const WIDTH_KEY = "omh.desktop.workbenchWidth"
export const MIN_PANEL_WIDTH = 260
export const MAX_PANEL_WIDTH = 820
export const DEFAULT_PANEL_WIDTH = 340

export function savedPanelWidth(storage = globalThis.localStorage) {
  try {
    const raw = Number(storage?.getItem(WIDTH_KEY))
    if (Number.isFinite(raw) && raw >= MIN_PANEL_WIDTH && raw <= MAX_PANEL_WIDTH) return Math.round(raw)
  } catch { /* fallback to default */ }
  return DEFAULT_PANEL_WIDTH
}

export function persistPanelWidth(width, storage = globalThis.localStorage) {
  const clamped = Math.max(MIN_PANEL_WIDTH, Math.min(MAX_PANEL_WIDTH, Math.round(width)))
  try { storage?.setItem(WIDTH_KEY, String(clamped)) } catch { /* ignore */ }
  return clamped
}

// Build a deterministic sorted folder tree from flat workspace file paths.
export function buildFileTree(files = [], query = "") {
  const needle = String(query || "").trim().toLowerCase()
  const root = { name: "", path: "", dirs: new Map(), files: [] }
  for (const item of files) {
    const path = typeof item === "string" ? item : item?.path
    if (!path) continue
    if (needle && !path.toLowerCase().includes(needle)) continue
    const parts = path.split("/").filter(Boolean)
    let node = root
    for (let i = 0; i < parts.length - 1; i++) {
      const seg = parts[i]
      const nextPath = node.path ? node.path + "/" + seg : seg
      if (!node.dirs.has(seg)) node.dirs.set(seg, { name: seg, path: nextPath, dirs: new Map(), files: [] })
      node = node.dirs.get(seg)
    }
    node.files.push({ name: parts.at(-1) || path, path, size: item?.size || 0 })
  }
  return root
}

function renderTreeNode(node, expanded, selectedPath, query, depth = 0) {
  let html = ""
  const dirs = [...node.dirs.values()].sort((a, b) => a.name.localeCompare(b.name))
  for (const dir of dirs) {
    const open = !!query || expanded.has(dir.path)
    html += '<div class="wbTreeRow" style="padding-left:' + (depth * 12) + 'px">' +
      btn("wbDir:" + encodeURIComponent(dir.path), mini(open ? "down" : "right") + icon("folder") +
        '<span class="clip">' + esc(dir.name) + "</span>", "wide wbDir", dir.path, false, open) + "</div>"
    if (open) html += renderTreeNode(dir, expanded, selectedPath, query, depth + 1)
  }
  const files = [...node.files].sort((a, b) => a.name.localeCompare(b.name))
  for (const file of files) {
    const active = file.path === selectedPath
    html += '<div class="wbTreeRow" style="padding-left:' + (depth * 12 + 12) + 'px">' +
      btn("wbFile:" + encodeURIComponent(file.path), icon("file") + '<span class="clip">' + esc(file.name) + "</span>",
        "wide wbFile" + (active ? " sel" : ""), file.path, false, active) + "</div>"
  }
  return html
}

export function formatLineCitation(path, start, end = start) {
  const safePath = /\s/.test(path) ? '"' + path + '"' : path
  const lo = Math.min(start, end), hi = Math.max(start, end)
  return "@" + safePath + (lo > 0 ? ":L" + lo + (hi > lo ? "-L" + hi : "") : "")
}

function extLang(path) {
  const ext = String(path || "").split(".").at(-1)?.toLowerCase() || ""
  return normalizeLanguage(ext)
}

function renderCodeViewer(viewer, selection) {
  if (!viewer) return ""
  if (viewer.loading) return '<div class="wbViewer"><div class="waiting">' + spin + "Loading file…</div></div>"
  if (viewer.error) return '<div class="wbViewer"><p class="dim">' + esc(viewer.error) + "</p></div>"
  const lang = extLang(viewer.path)
  const lines = String(viewer.text || "").split(/\r?\n/)
  const lo = selection?.path === viewer.path ? Math.min(selection.start, selection.end) : 0
  const hi = selection?.path === viewer.path ? Math.max(selection.start, selection.end) : 0
  const rows = lines.slice(0, 600).map((line, idx) => {
    const n = idx + 1
    const sel = lo > 0 && n >= lo && n <= hi
    return '<div class="wbCodeLine' + (sel ? " sel" : "") + '">' +
      '<button type="button" class="wbLineNum" data-action="wbLine:' + n + '" title="Click to select line ' + n +
      ' (Shift+click for range)">' + n + "</button>" +
      '<span class="wbCodeText">' + highlightCode(line, lang) + "</span></div>"
  }).join("")
  const citeLabel = lo > 0 ? "Cite " + formatLineCitation(viewer.path, lo, hi) : "Cite @" + viewer.path
  return '<div class="wbViewer">' +
    '<div class="row wbViewerBar">' +
    ic("wbCloseFile", "left", "Back to files") +
    '<span class="clip mono space" title="' + esc(viewer.path) + '">' + esc(viewer.path) + "</span>" +
    btn("wbCite", icon("chat") + esc(citeLabel), "soft wbCiteBtn") +
    "</div>" +
    (viewer.src
      ? '<div class="wbImgWrap"><img alt="' + esc(viewer.path) + '" src="' + esc(viewer.src) + '"></div>'
      : '<div class="wbCode scroll" tabindex="0">' + rows +
        (lines.length > 600 || viewer.truncated ? '<p class="dim wbTrunc">Showing first 600 lines.</p>' : "") + "</div>") +
    "</div>"
}

const MUTATIONS = new Set(["write_file", "edit_file", "patch"])

// Extract reviewable artifacts from the current conversation: file diffs and structured plans.
export function collectArtifacts(c) {
  const items = []
  if (!c?.messages?.length) return items
  c.messages.forEach((row, index) => {
    if (row.role === "tool") {
      const baseName = fileToolName(row.name)
      if (!MUTATIONS.has(baseName) && row.name !== "tool_call" && row.name !== "functions.tool_call") return
      const { name, phase, action, result } = toolSummary(row, c.info?.cwd)
      if (!MUTATIONS.has(name) || !["done", "recorded"].includes(phase)) return
      const diff = typeof result.diff === "string" && result.diff.trim() ? result.diff : ""
      const target = action.key || (Array.isArray(result.files_modified) && result.files_modified[0]) ||
        (Array.isArray(result.files_created) && result.files_created[0]) || "Edited file"
      if (diff || target) {
        items.push({
          id: "diff-" + index,
          kind: "diff",
          title: target,
          subtitle: action.label || "File edit",
          lines: (diff || result.summary || "File updated (no unified diff recorded).").split(/\r?\n/).slice(0, 400),
          rowIndex: index,
        })
      }
    } else if (row.role === "assistant" && !row.streaming && typeof row.text === "string" && row.text.length >= 120) {
      const heading = row.text.match(/^#{1,3}\s+(.+)$/m)
      if (heading || /\n(?:- |\d+\. |\|.+\|)/.test(row.text)) {
        // Without a heading, its opening words say more than a row number.
        const opening = row.text.split("\n").map(line => line.replace(/^[\s>*\-\d.|]+|[*_`|]+/g, "").trim()).find(Boolean)
        const title = (heading ? heading[1].trim() : opening || "Response plan #" + (index + 1)).slice(0, 80)
        const blocks = row.text.split(/\n{2,}/).map(b => b.trim()).filter(Boolean).slice(0, 80)
        items.push({
          id: "plan-" + index,
          kind: "plan",
          title,
          subtitle: blocks.length + " sections",
          lines: blocks,
          rowIndex: index,
        })
      }
    }
  })
  return items.reverse()
}

export function composeReviewFeedback(comments = []) {
  if (!comments.length) return ""
  const lines = ["Please address these inline review comments:"]
  comments.forEach((item, i) => {
    const loc = item.kind === "diff" ? `${item.title} (line ${item.line})` : `${item.title} (section ${item.line})`
    const excerpt = item.excerpt ? ` — "${item.excerpt.slice(0, 90)}"` : ""
    lines.push(`${i + 1}. [${loc}]${excerpt}\n   ${item.comment}`)
  })
  return lines.join("\n")
}

function renderArtifactsTab(s, c) {
  const artifacts = collectArtifacts(c)
  const comments = c.artifactComments || []
  const wb = s.workbench || {}
  const active = artifacts.find(a => a.id === wb.artifactId) || null
  if (active) {
    const itemComments = comments.filter(cm => cm.artifactId === active.id)
    const draft = wb.commentDraft
    const rows = active.lines.map((line, i) => {
      const num = i + 1
      const cls = active.kind === "diff"
        ? (/^(?:--- |\+\+\+ |@@)/.test(line) ? " diffHeader" : line.startsWith("+") ? " diffadd" : line.startsWith("-") ? " diffrem" : "")
        : ""
      const existing = itemComments.filter(cm => cm.line === num)
      const isDrafting = draft && draft.artifactId === active.id && draft.line === num
      return '<div class="wbArtLine' + cls + '">' +
        '<button type="button" class="wbLineNum" data-action="wbArtLine:' + num + '" title="Add inline comment on ' +
        (active.kind === "diff" ? "line " : "section ") + num + '">' + num + "</button>" +
        '<span class="wbArtText">' + esc(line) + "</span></div>" +
        existing.map(cm => '<div class="wbInlineComment row"><span class="space">' + esc(cm.comment) + "</span>" +
          ic("wbDelComment:" + esc(cm.id), "x", "Remove comment") + "</div>").join("") +
        (isDrafting
          ? '<div class="wbCommentBox"><input id="wbCommentInput" type="text" placeholder="Write inline review comment…" value="' +
            esc(draft.text || "") + '"><div class="row">' +
            btn("wbSaveComment", "Add", "primary") + btn("wbCancelComment", "Cancel", "soft") + "</div></div>"
          : "")
    }).join("")
    return '<div class="wbArtifacts">' +
      '<div class="row wbViewerBar">' +
      ic("wbArtBack", "left", "All artifacts") +
      '<span class="clip space" title="' + esc(active.title) + '"><b>' + esc(active.title) + "</b></span>" +
      "</div>" +
      '<p class="dim wbHint">Click any line number to attach inline review comments.</p>' +
      '<div class="wbArtBody scroll" tabindex="0">' + rows + "</div>" +
      renderReviewFooter(comments, c) +
      "</div>"
  }
  return '<div class="wbArtifacts">' +
    (artifacts.length
      ? '<div class="wbArtList scroll">' + artifacts.map(a => {
          const cnt = comments.filter(cm => cm.artifactId === a.id).length
          return btn(
            "wbOpenArt:" + esc(a.id),
            icon(a.kind === "diff" ? "review" : "file") +
              '<span class="space clip">' + esc(a.title) + '<small class="clip">' + esc(a.subtitle) + "</small></span>" +
              (cnt ? '<small class="tag">' + cnt + "</small>" : mini("right")),
            "wide wbArtItem",
          )
        }).join("") + "</div>"
      : '<p class="dim wbEmpty">Generated plans and file diffs from this conversation appear here for inline review.</p>') +
    renderReviewFooter(comments, c) +
    "</div>"
}

function renderReviewFooter(comments, c) {
  const disabled = !!(c.readOnly || c.gap || c.running || c.pending)
  return '<div class="wbReviewBar row">' +
    (comments.length
      ? btn("wbSendComments", icon("arrow") + "Send " + comments.length + (comments.length === 1 ? " comment" : " comments"), "primary space", "", disabled) +
        ic("wbClearComments", "x", "Clear comments")
      : btn("wbApproveProceed", icon("tick") + "Approve & Proceed", "soft space", "Approve the current plan and ask Hermes to proceed", disabled)) +
    "</div>"
}

function renderFilesTab(s, c) {
  const wb = s.workbench || {}
  if (wb.fileView) return renderCodeViewer(wb.fileView, wb.lineSel)
  const mode = wb.fileMode === "grep" ? "grep" : "tree"
  const query = wb.fileQuery || ""
  const header = '<div class="wbFileTools">' +
    '<div class="row wbModeRow">' +
    btn("wbFileMode:tree", "Tree", "soft" + (mode === "tree" ? " sel" : ""), "", false, mode === "tree") +
    btn("wbFileMode:grep", "Search text", "soft" + (mode === "grep" ? " sel" : ""), "", false, mode === "grep") +
    ic("wbRefreshFiles", "refresh", "Refresh files", "end") +
    "</div>" +
    '<label class="row wbSearchBox">' + icon("search") +
    '<input type="search" id="wbFileQuery" placeholder="' +
    (mode === "grep" ? "Search text in workspace (2+ chars)…" : "Filter workspace files…") +
    '" value="' + esc(query) + '" autocomplete="off" spellcheck="false"></label>' +
    "</div>"
  if (wb.filesLoading) return header + '<div class="waiting">' + spin + "Loading…</div>"
  if (wb.filesError) return header + '<p class="dim wbEmpty">' + esc(wb.filesError) + "</p>"
  if (mode === "grep") {
    const matches = wb.grepMatches || []
    if (query.trim().length < 2) return header + '<p class="dim wbEmpty">Type at least 2 characters to search file contents.</p>'
    if (!matches.length) return header + '<p class="dim wbEmpty">No matching lines found.</p>'
    return header + '<div class="wbGrepList scroll">' +
      matches.map((m, i) => btn(
        "wbGrepHit:" + i,
        '<span class="clip mono">' + esc(m.path) + ":" + m.line + '</span><small class="clip">' + esc(m.text) + "</small>",
        "wide wbGrepRow",
        m.path + ":" + m.line,
      )).join("") +
      (wb.grepTruncated ? '<p class="dim wbTrunc">Showing first ' + matches.length + " matches.</p>" : "") +
      "</div>"
  }
  const files = wb.files || []
  if (!files.length) return header + '<p class="dim wbEmpty">Choose a project folder to browse its file tree.</p>'
  const tree = buildFileTree(files, query)
  const expanded = wb.expandedDirs || new Set()
  const rows = renderTreeNode(tree, expanded, wb.fileView?.path || "", query)
  return header + '<div class="wbTree scroll">' + (rows || '<p class="dim wbEmpty">No matching files.</p>') + "</div>"
}

function renderRulesTab(s) {
  const wb = s.workbench || {}
  const docs = wb.rulesDocs || []
  const skills = catalogFor(s).filter(cmd => cmd.skill)
  if (wb.rulesLoading) return '<div class="waiting">' + spin + "Loading rules…</div>"
  const activeDoc = docs.find(d => d.scope + ":" + d.path === wb.ruleDocKey)
  if (activeDoc) {
    return '<div class="wbRules">' +
      '<div class="row wbViewerBar">' + ic("wbRuleBack", "left", "All rules") +
      '<span class="clip space"><b>' + esc(activeDoc.name) + '</b> <small class="dim">' + esc(activeDoc.scope) + "</small></span></div>" +
      '<pre class="wbRuleText scroll">' + esc(activeDoc.text) + "</pre></div>"
  }
  const docHtml = docs.length
    ? '<div class="group"><div class="caption">Project &amp; profile rules</div>' +
      docs.map(d => btn(
        "wbOpenRule:" + encodeURIComponent(d.scope + ":" + d.path),
        icon("file") + '<span class="clip space">' + esc(d.name) + '</span><small class="tag">' + esc(d.scope) + "</small>",
        "wide sideitem",
      )).join("") + "</div>"
    : '<p class="dim wbEmpty">No AGENTS.md / CLAUDE.md / profile rule files found.</p>'
  const skillHtml = skills.length
    ? '<div class="group"><div class="caption row"><span class="space">Session skills (' + skills.length + ")</span>" +
      btn("wbSkillEval", s.skillEval?.loading ? spin : icon("verified") + (s.skillEval?.data ? "Recheck" : "Check fit"),
        "soft wbSkillEvalBtn", "Run offline OMH skill-eval compatibility check", !!s.skillEval?.loading) +
      "</div>" +
      skills.slice(0, 40).map(sk => btn(
        "wbInsertSkill:" + encodeURIComponent(sk.name),
        icon("spark") + '<span class="clip space">' + esc(sk.name) + "</span>" + skillBadge(sk.name, s.skillEval),
        "wide sideitem",
        sk.description || sk.name,
      )).join("") + "</div>"
    : ""
  return '<div class="wbRules scroll">' + docHtml + skillHtml + "</div>"
}

export function workbenchPanel(s, overviewContent) {
  const tab = s.workbenchTab || "overview"
  const width = s.workbenchWidth || DEFAULT_PANEL_WIDTH
  const artifactsCount = collectArtifacts(s.c).length
  const commentCount = s.c.artifactComments?.length || 0
  const prevErrs = previewErrorCount(s.preview)
  const tabs = [
    ["overview", "Overview"],
    ["files", "Files"],
    ["artifacts", "Artifacts" + (commentCount ? " · " + commentCount : artifactsCount ? " (" + artifactsCount + ")" : "")],
    ["preview", "Preview" + (prevErrs ? " · " + prevErrs : s.preview?.active ? " ●" : "")],
    ["rules", "Rules"],
  ]
  const body = tab === "files"
    ? renderFilesTab(s, s.c)
    : tab === "artifacts"
      ? renderArtifactsTab(s, s.c)
      : tab === "preview"
        ? renderPreviewTab(s, s.c)
        : tab === "rules"
          ? renderRulesTab(s)
          : overviewContent
  return '<aside class="workbenchAside" style="width:' + width + 'px">' +
    '<div id="workbenchGrip" class="workbenchGrip" role="separator" aria-orientation="vertical" aria-label="Resize workbench panel" tabindex="0"></div>' +
    '<div class="overview workbenchInner">' +
    '<div class="caption row">Workbench' +
    ic("wbPopout", "external", "Pop out Workbench panel", "end") +
    ic("overview", "x", "Close workbench") + "</div>" +
    '<div class="wbTabs row" role="tablist" aria-label="Workbench panels">' +
    tabs.map(([id, label]) => btn("wbTab:" + id, esc(label), "wbTab" + (tab === id ? " sel" : ""), "", false, tab === id)).join("") +
    "</div>" +
    '<div class="wbBody scroll">' + body + "</div>" +
    "</div></aside>"
}
