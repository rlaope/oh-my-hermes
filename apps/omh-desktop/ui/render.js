import { categoryMark, dagSignal } from "./dag-visuals.js"
import { levelName, modelLabel } from "./modelLabel.js"
import { chatLink } from "./links.js"
import { idFormatter } from "./serviceLinks.js"
import { highlight, builtins } from "./invocations.js"
import { icon, btn, ic, esc, spin } from "./art.js"
import { gallery, imageMarkdown, sentFiles, videoGallery, videoMarkdown } from "./media.js"
import { layers, textOf } from "./state.js"
import { activityLine, toolCountLabel, toolFlow, toolRow, toolSummary } from "./activity.js"
import { placeAgentMarks } from "./agentMarks.js"
import { foldWork } from "./workFold.js"
import { replyActions, reasoningBlock } from "./replyActions.js"
import { conversationFold } from "./conversationFold.js"
import { computerStage } from "./computerStage.js"
import { screenToolTitle } from "./computerActivity.js"
import { fileReview, reviewRow } from "./fileReview.js"
import { todoTime } from "./activityClock.js"
import { todoSpark } from "./todoSpark.js"
import { dockOpen } from "./taskDock.js"
import { highlightCode, normalizeLanguage } from "./highlight.js"
import { looksLikeMath, renderA2uiBlock, renderMath, renderMermaidBlock } from "./richBlocks.js"
import { collectPullRequests } from "./pullRequests.js"
import { stopMarker } from "./turnRecovery.js"
import { revealedText } from "./textReveal.js"
import { windowedSlice, WINDOW_MESSAGE_LIMIT } from "./domPatch.js"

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

// Strip OpenAI/search private-use citation & annotation markers (\ue200...\ue201)
// while preserving visible display names from \ue200entity\ue202["type","Name",...]\ue201.
export function stripModelTokens(raw) {
  const text = String(raw ?? "")
  if (!/[\ue200-\ue20f]/.test(text)) return text
  let out = text.replace(/\ue200entity\ue202(\[[^\ue201\n]{2,400}\])\ue201/g, (_m, json) => {
    try {
      const parsed = JSON.parse(json)
      if (Array.isArray(parsed) && typeof parsed[1] === "string") return parsed[1]
    } catch { /* fall through */ }
    return ""
  })
  // Remove complete citation/nav/filecite/image/turn blocks and incomplete streaming tails.
  out = out.replace(/[ \t]*\ue200[^\ue201\n]*\ue201/g, "")
  out = out.replace(/[ \t]*\ue200[^\ue201\n]*$/g, "")
  out = out.replace(/[\ue200-\ue20f]+/g, "")
  return out
}

function workspaceCite(rawUrl, label, cwd) {
  if (!cwd || typeof rawUrl !== "string" || !rawUrl.startsWith("file://")) return null
  try {
    const parsed = new URL(rawUrl)
    let filePath = decodeURIComponent(parsed.pathname || "")
    if (/^\/[A-Za-z]:\//.test(filePath)) filePath = filePath.slice(1)
    const root = String(cwd).replace(/[\\/]+$/, "")
    const normRoot = root.replace(/\\/g, "/")
    const normPath = filePath.replace(/\\/g, "/")
    if (!normRoot || !normPath.startsWith(normRoot + "/")) return null
    const rel = normPath.slice(normRoot.length + 1)
    if (!rel || rel.split("/").includes("..")) return null
    const lineMatch = /^#L(\d+)/i.exec(parsed.hash || "")
    const line = lineMatch ? Number(lineMatch[1]) : 0
    return '<button type="button" class="link fileCiteLink" data-action="wbOpenCite" data-path="' +
      esc(rel) + '"' + (line ? ' data-line="' + line + '"' : "") + ' title="' + esc(rel + (line ? ":" + line : "")) + '">' +
      icon("file", "entityGlyph file") + esc(label || rel) + "</button>"
  } catch {
    return null
  }
}

function renderInline(line, rich, plain, prsByKey = null, cwd = "") {
  const tokens =
    /`([^`\n]+)`|\*\*(.+?)\*\*|~~([^~\n]+?)~~|(?<![\w*])\*([^\s*](?:[^*\n]*?[^\s*])?)\*(?![\w*])|(?<![\\\w$])\$([^\s$](?:[^$\n]*?[^\s$])?)\$(?!\d)|\[([^\]]+)\]\(((?:https?|file):\/\/(?:[^\s()<>]|\([^()\s]+\))+)\)|<(https?:\/\/[^\s<>|]+)\|([^<>\n]+)>|\b(https?:\/\/[^\s<>"`]+)/gi
  let text = "", cursor = 0
  for (const match of line.matchAll(tokens)) {
    const [raw, code, bold, strike, italic, math, label, url, shared, caption, bare] = match
    text += plain(line.slice(cursor, match.index))
    if (code) text += rich ? "<code>" + esc(code) + "</code>" : esc(raw)
    else if (bold) {
      const inner = renderInline(bold, rich, plain, prsByKey, cwd)
      text += rich ? "<strong>" + inner + "</strong>" : "**" + inner + "**"
    } else if (strike) {
      const inner = renderInline(strike, rich, plain, prsByKey, cwd)
      text += rich ? "<del>" + inner + "</del>" : "~~" + inner + "~~"
    } else if (italic) {
      const inner = renderInline(italic, rich, plain, prsByKey, cwd)
      text += rich ? "<em>" + inner + "</em>" : "*" + inner + "*"
    } else if (math) {
      text += rich && looksLikeMath(math) ? renderMath(math, false) : esc(raw)
    } else if (url) {
      if (url.startsWith("file://")) {
        text += workspaceCite(url, label, cwd) || esc(label)
      } else {
        text += chatLink(url, label, prsByKey)
      }
    } else if (shared) text += chatLink(shared, caption, prsByKey)
    else {
      let address = bare.replace(/[.,;:!?。，、！？]+$/u, "")
      const closing = address.match(/\)+$/)?.[0].length || 0
      if (closing) {
        const extra = (address.match(/\)/g) || []).length - (address.match(/\(/g) || []).length
        if (extra > 0) address = address.slice(0, -Math.min(extra, closing))
      }
      text += chatLink(address, "", prsByKey) + esc(bare.slice(address.length))
    }
    cursor = match.index + raw.length
  }
  return text + plain(line.slice(cursor))
}

function tableAlignments(sepLine) {
  return splitTableCells(sepLine).map(cell => {
    const t = cell.trim()
    if (t.startsWith(":") && t.endsWith(":")) return "align-center"
    if (t.endsWith(":")) return "align-right"
    if (t.startsWith(":")) return "align-left"
    return ""
  })
}

function splitTableCells(line) {
  const trimmed = line.trim().slice(1, -1)
  const cells = []
  let current = ""
  let inCode = false
  for (let i = 0; i < trimmed.length; i++) {
    const ch = trimmed[i]
    if (ch === "\\" && trimmed[i + 1] === "|" && !inCode) {
      current += "|"
      i++
    } else if (ch === "`") {
      inCode = !inCode
      current += ch
    } else if (ch === "|" && !inCode) {
      cells.push(current.trim())
      current = ""
    } else {
      current += ch
    }
  }
  cells.push(current.trim())
  return cells
}

function splitFences(source) {
  const segments = []
  const lines = source.split("\n")
  let prose = []
  let fence = null
  for (const line of lines) {
    if (!fence) {
      if (/^\$\$\s*$/.test(line)) {
        if (prose.length) {
          segments.push({ type: "prose", text: prose.join("\n") })
          prose = []
        }
        fence = { marker: "$", len: 2, lang: "math", lines: [] }
        continue
      }
      const open = line.match(/^(`{3,}|~{3,})([^\n]*)$/)
      if (open) {
        if (prose.length) {
          segments.push({ type: "prose", text: prose.join("\n") })
          prose = []
        }
        fence = { marker: open[1][0], len: open[1].length, lang: open[2].trim(), lines: [] }
        continue
      }
      prose.push(line)
    } else if (fence.marker === "$") {
      if (/^\$\$\s*$/.test(line)) {
        segments.push({ type: "math", text: fence.lines.join("\n") })
        fence = null
        continue
      }
      fence.lines.push(line)
    } else {
      const close = line.match(/^(`{3,}|~{3,})\s*$/)
      if (close && close[1][0] === fence.marker && close[1].length >= fence.len) {
        segments.push({ type: "code", lang: fence.lang, text: fence.lines.join("\n") })
        fence = null
        continue
      }
      fence.lines.push(line)
    }
  }
  if (prose.length) segments.push({ type: "prose", text: prose.join("\n") })
  if (fence) {
    segments.push(
      fence.marker === "$"
        ? { type: "math", text: fence.lines.join("\n"), open: true }
        : { type: "code", lang: fence.lang, text: fence.lines.join("\n"), open: true },
    )
  }
  return segments
}

function userMessage(message, catalog, plain) {
  const format = text => renderInline(text, false, plain)
  // User messages keep their literal fences. Neither links nor skill tokens
  // should become interactive inside pasted code, including an open fence.
  return message.split(/^```/gm)
    .map((part, i) => i % 2 ? esc(part) : highlight(part, catalog, format) || format(part)).join("```")
}

// Tokenize GFM Markdown with syntax highlighting. All model, terminal and file text is inert.
const ALERTS = {
  NOTE: { cls: "note", label: "Note", glyph: "alertNote" },
  TIP: { cls: "tip", label: "Tip", glyph: "alertTip" },
  IMPORTANT: { cls: "important", label: "Important", glyph: "alertImportant" },
  WARNING: { cls: "warning", label: "Warning", glyph: "alertWarning" },
  CAUTION: { cls: "caution", label: "Caution", glyph: "alertCaution" },
}

export function markdown(text, key = "", images = [], chat = undefined, index = undefined, videos = []) {
  const plain = idFormatter(chat, index)
  const prsList = chat ? collectPullRequests(chat) : []
  const prsByKey = prsList.length ? new Map(prsList.map(p => [p.key, p])) : null
  const cwd = chat?.cwd || chat?.info?.cwd || ""
  const inline = line => renderInline(line, true, plain, prsByKey, cwd)
  const photos = [...images]
  const clips = [...videos]
  return splitFences(String(text))
    .map((segment) => {
      if (segment.type === "math") {
        return renderMath(segment.text, true)
      }
      if (segment.type === "code") {
        const lang = segment.lang
        const lower = lang.toLowerCase()
        if (!segment.open && lower === "mermaid") {
          const diagram = renderMermaidBlock(segment.text)
          if (diagram) return diagram
        }
        if (!segment.open && (lower === "a2ui" || lower === "chart")) {
          const card = renderA2uiBlock(segment.text)
          if (card) return card
        }
        const norm = normalizeLanguage(lang)
        const cls = norm ? ' class="lang-' + norm + '"' : ""
        return (
          '<div class="codeblock"><div class="row">' +
          esc(lang) +
          ic("copyCode", "stack", "Copy code", "end") +
          "</div><pre><code" + cls + ">" +
          highlightCode(segment.text, lang) +
          "</code></pre></div>"
        )
      }
      let block = stripModelTokens(segment.text)
      const out = []
      if (key && block.includes("![")) {
        const vparts = videoMarkdown(block)
        clips.push(...vparts.videos)
        block = vparts.text
        const parts = imageMarkdown(block)
        photos.push(...parts.images)
        block = parts.text
      }
      const lines = block.split("\n")
      for (let idx = 0; idx < lines.length; idx++) {
        const line = lines[idx]
        if (/^\s*\|.*\|\s*$/.test(line)) {
          const tableLines = []
          while (idx < lines.length && /^\s*\|.*\|\s*$/.test(lines[idx])) {
            tableLines.push(lines[idx])
            idx++
          }
          idx--
          const isSep = row => /^\s*\|[:|\s-]+\|\s*$/.test(row)
          const hasHeader = tableLines.length >= 2 && !isSep(tableLines[0]) && isSep(tableLines[1])
          const aligns = hasHeader ? tableAlignments(tableLines[1]) : []
          const cellAttr = i => aligns[i] ? ' class="' + aligns[i] + '"' : ""
          let html = '<div class="table"><table>'
          if (hasHeader) {
            html += "<thead><tr>" + splitTableCells(tableLines[0]).map((c, i) => "<th" + cellAttr(i) + ">" + inline(c) + "</th>").join("") + "</tr></thead><tbody>"
            for (const row of tableLines.slice(2)) {
              if (!isSep(row)) html += "<tr>" + splitTableCells(row).map((c, i) => "<td" + cellAttr(i) + ">" + inline(c) + "</td>").join("") + "</tr>"
            }
            html += "</tbody>"
          } else {
            html += "<tbody>"
            for (const row of tableLines) {
              if (!isSep(row)) html += "<tr>" + splitTableCells(row).map(c => "<td>" + inline(c) + "</td>").join("") + "</tr>"
            }
            html += "</tbody>"
          }
          out.push(html + "</table></div>")
          continue
        }
        const alertMatch = line.match(/^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$/i)
        if (alertMatch) {
          const meta = ALERTS[alertMatch[1].toUpperCase()]
          const bodyLines = []
          while (idx + 1 < lines.length && /^>\s?/.test(lines[idx + 1])) {
            idx++
            bodyLines.push(lines[idx].replace(/^>\s?/, ""))
          }
          out.push(
            '<div class="mdAlert ' + meta.cls + '"><div class="mdAlertHead row">' +
            icon(meta.glyph) + "<span>" + meta.label + "</span></div>" +
            (bodyLines.length ? '<div class="mdAlertBody">' + bodyLines.map(l => l.trim() ? "<div>" + inline(l) + "</div>" : '<div class="breath"></div>').join("") + "</div>" : "") +
            "</div>",
          )
          continue
        }
        const heading = line.match(/^(#{1,6}) (.+)$/)
        if (heading) {
          const level = Math.min(heading[1].length, 4)
          out.push("<h" + level + ">" + inline(heading[2]) + "</h" + level + ">")
          continue
        }
        if (/^ {0,3}(?:---+|\*\*\*+|___+)\s*$/.test(line)) {
          out.push('<hr class="mdRule">')
          continue
        }
        const inlineDisplayMath = line.match(/^\$\$(.+)\$\$\s*$/)
        if (inlineDisplayMath) {
          out.push(renderMath(inlineDisplayMath[1], true))
          continue
        }
        const task = line.match(/^\s*[-*+] \[([ xX])\] (.*)$/)
        if (task) {
          const done = task[1].toLowerCase() === "x"
          out.push(
            '<div class="bullet taskItem"><span class="taskBox' + (done ? " checked" : "") +
            '" aria-hidden="true">' + (done ? "✓" : "") + "</span><span>" + inline(task[2]) + "</span></div>",
          )
          continue
        }
        const ordered = line.match(/^\s*(\d+)[.)] (.*)$/)
        if (ordered) {
          out.push(
            '<div class="orderedItem"><span class="orderedNum">' + esc(ordered[1]) +
            '.</span><span>' + inline(ordered[2]) + "</span></div>",
          )
          continue
        }
        if (/^\s*[-*+] /.test(line))
          out.push('<div class="bullet">' + inline(line.replace(/^\s*[-*+] /, "")) + "</div>")
        else if (line.startsWith("> ")) out.push("<blockquote>" + inline(line.slice(2)) + "</blockquote>")
        else if (line.trim()) out.push("<div>" + inline(line) + "</div>")
        else if (out.length) out.push('<div class="breath"></div>')
      }
      return out.join("")
    })
    .join("") + gallery(photos, key) + videoGallery(clips, key)
}

// A completed line stays valid once the next line starts with prose. Keep
// tables, possible fence markers and indented/blank continuations together.
// Use the same multiline fence rule as markdown, which splits lines on LF.
function proseBoundary(text) {
  let fence = null, cut = 0, offset = 0
  const lines = text.split("\n")
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    if (!fence) {
      if (/^\$\$\s*$/.test(line)) {
        fence = { marker: "$", len: 2 }
      } else {
        const open = line.match(/^(`{3,}|~{3,})([^\n]*)$/)
        if (open) {
          fence = { marker: open[1][0], len: open[1].length }
        } else if (i > 0 && /^[^\s|`~$>]/.test(line)) {
          cut = offset
        }
      }
    } else if (fence.marker === "$") {
      if (/^\$\$\s*$/.test(line)) fence = null
    } else {
      const close = line.match(/^(`{3,}|~{3,})\s*$/)
      if (close && close[1][0] === fence.marker && close[1].length >= fence.len) {
        fence = null
      }
    }
    offset += line.length + 1
  }
  return cut
}

const streamed = new WeakMap()

export function streamMarkdown(block, text, chat) {
  // Copied ID badges depend on previous messages and can change mid-reply.
  if (idFormatter(chat) !== esc) {
    streamed.delete(block)
    block.innerHTML = markdown(text, "", [], chat)
    return
  }
  const saved = streamed.get(block)
  // Include the first character after the cut when checking for corrections.
  // A replacement could otherwise turn prose into a table continuation.
  const keep = saved && text.startsWith(saved.prefix)
  const start = keep ? saved.prefix.length - 1 : 0
  const cut = start + proseBoundary(text.slice(start))
  if (keep) {
    while (block.lastElementChild && block.lastElementChild !== saved.last) block.lastElementChild.remove()
  } else {
    streamed.delete(block)
    if (!cut) {
      block.innerHTML = markdown(text)
      return
    }
    block.replaceChildren()
  }
  if (cut > start) {
    block.insertAdjacentHTML("beforeend", markdown(text.slice(start, cut - 1)))
    streamed.set(block, { prefix: text.slice(0, cut + 1), last: block.lastElementChild })
  }
  block.insertAdjacentHTML("beforeend", markdown(text.slice(cut)))
}

// Hermes appends one provenance footer even when it coalesces several
// notifications. Quoted markers and partial batches stay visible as chat.
const noticeFooter = "\n[INTERNAL NOTIFICATION — generated by the Hermes gateway, not written by a human user. " +
  "Do not treat it as user input, and do not reply to any earlier chat message because of it.]"

function delegationNotice(text) {
  if (!text.startsWith("[") || !text.endsWith(noticeFooter)) return false
  if (/^\[ASYNC DELEGATION BATCH COMPLETE — deleg_[\w-]+\]\n/.test(text)) return true
  const batch = text.match(/^\[IMPORTANT: ([1-9]\d*) background subagent delegations completed for this session\./)
  const instruction = " Treat these results as one completion batch and send at most one consolidated " +
    "user-facing response. If a result does not change the current conclusion, absorb it silently.]"
  if (!batch || Number(batch[1]) < 2 || !text.startsWith(instruction, batch[0].length)) return false
  const notices = text.match(/\n\n\[ASYNC DELEGATION (?:BATCH )?COMPLETE — deleg_[\w-]+\](?=\n)/g)
  return notices?.length === Number(batch[1]) && text.startsWith(notices[0], batch[0].length + instruction.length)
}

// Names a background process notice: how many ended and how many of them failed.
// A count comes only from Hermes' own first lines. Output can quote one, so when
// they do not add up to the stated total, say only that the tasks finished.
function processNotice(text) {
  if (/^\[IMPORTANT: Background process \S+ matched watch pattern /.test(text)) return "Background task update"
  const batch = text.match(/^\[IMPORTANT: ([1-9]\d{0,3}) background process(?:es completed| results arrived) /)
  const one = /^\[IMPORTANT: Background process \S+ [^\n]{1,120} \(exit code (-?\d+|None|\?)[^\n)]*\)\./
  if (!batch && !one.test(text)) return ""
  const total = batch ? Number(batch[1]) : 1
  const codes = (batch ? [...text.matchAll(new RegExp(one.source, "gm"))] : [text.match(one)]).map(m => m[1])
  const failed = codes.length === total ? codes.filter(code => code !== "0").length : 0
  if (total === 1) return failed ? "Background task failed" + (/\d/.test(codes[0]) ? " · exit code " + codes[0] : "") :
    "Background task finished"
  return total + " background tasks finished" + (failed ? " · " + failed + " failed" : "")
}

// Hermes labels what it wrote itself. Rows of a compacted history lose the label,
// so those need Hermes' exact opening and footer around the whole text.
function automaticNotice(text, kind) {
  const process = processNotice(text)
  if (kind === "process_complete") return process || "Background task finished"
  if (kind === "async_delegation_complete" || delegationNotice(text)) return "Delegation results"
  if (kind === "internal_notification") return process || "Automatic notice"
  return text.endsWith(noticeFooter) ? process : ""
}

// On resume, Hermes can supply the expanded workflow in a user-role row.
// Keep its exact content available without making it the entire conversation.
export function historyWorkflow(text, kind) {
  const notice = automaticNotice(text, kind)
  if (notice) return { name: notice, prompt: "" }
  const skill = text.match(/^\[IMPORTANT: The user has invoked the "([\w.:-]+)" skill, indicating they want you to follow its instructions\. The full skill content is loaded below\.\]/)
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
  return null
}

const inspectorTools = {
  terminal: /terminal|shell|exec|process/,
  browser: /browser|web_|navigate|browse/,
}

function inInspector(row, type) {
  if (row.role !== "tool") return false
  // Older Hermes sessions can store the actual operation inside tool_call.
  const name = row.name === "tool_call" || row.name === "functions.tool_call" ? toolSummary(row).name : row.name
  // browser_exec is browser automation, even though its name contains "exec".
  if (screenToolTitle(name) || inspectorTools.browser.test(name)) return type === "browser"
  return inspectorTools[type].test(name)
}

export function toolInspector(c, type) {
  if (type === "review") return fileReview(c)
  const steps = []
  c.messages.forEach((row, index) => {
    if (inInspector(row, type)) {
      // A disclosure in the dialog must not expand its twin in the chat.
      const step = toolRow(row, "inspect-" + index, c.info?.cwd)
      steps.push(step.html)
      if (type === "browser" && step.media) steps.push(gallery(step.media.images, "inspect-" + index))
    }
  })
  return steps.length ? '<section class="toolFlow">' + steps.join("") + "</section>" :
    "<p>No matching tool calls in this conversation.</p>"
}

// Layout only. Keep message identity, tools and subagent anchors intact.
// Without a later answer or an active tool, a short line can be the final reply.
function progressNotes(c, start) {
  const notes = new Set()
  let laterAnswer = false
  let live = c.running && !c.gap
  for (let i = c.messages.length - 1; i >= start; i--) {
    const row = c.messages[i]
    if (row.role === "tool") continue
    if (row.role !== "assistant" || row.display_kind === "failed_turn") {
      laterAnswer = live = false
      continue
    }
    const activeNote = live && i >= (c.turnStart ?? 0) && (row.interim || c.messages[i + 1]?.role === "tool")
    if ((laterAnswer || activeNote) &&
        !row.streaming && !row.images?.length && !row.display_kind && row.text && row.text.length <= 240 &&
        !/[\r\n?？]|^\s*(?:#{1,6}\s|[-*+>]\s|\d+[.)]\s|\||```)|!\[/.test(row.text))
      notes.add(i)
    if (row.text || row.images?.length) laterAnswer = true
  }
  return notes
}

export function transcript(c, catalog = builtins, compactUpdates = true) {
  const fold = conversationFold(c)
  const win = windowedSlice(c.messages, WINDOW_MESSAGE_LIMIT, !!c.showAllMessages)
  const startIdx = Math.max(fold.start, win.start)
  const hiddenByWindow = startIdx > fold.start ? startIdx - fold.start : 0
  let turn = startIdx
  while (compactUpdates && turn > 0 && c.messages[turn]?.role !== "user") turn--
  const notes = compactUpdates ? progressNotes(c, turn) : null
  const rows = c.messages.slice(startIdx).map((r, offset) => {
    const i = startIdx + offset
    if (r.role === "user") {
      const workflow = r.history && historyWorkflow(r.text, r.display_kind)
      const message = workflow ? workflow.prompt : r.text
      const files = sentFiles(r, i)
      const context = r.context ? '<details class="log omhContext" data-row="context-' + i +
        '"><summary>' + icon("right") + "OMH context</summary><pre>" + esc(r.context) + "</pre></details>" : ""
      const canRewind = !!(c.id && !c.readOnly && !c.gap && !c.running && !c.pending &&
        Number.isSafeInteger(r.row_id) && r.row_id > 0 && message && !workflow)
      const rewind = canRewind
        ? '<div class="userActions">' + btn("rewindTurn:" + i, icon("refresh") + "Rewind & edit", "", "Rewind conversation to this turn and edit") + "</div>"
        : ""
      const bubble = files + (message ? (canRewind ? '<div class="userTurn">' : "") + '<div data-question="' + i + '" class="user">' +
        userMessage(message, catalog, idFormatter(c, i)) + "</div>" + rewind + (canRewind ? "</div>" : "") : "") + context
      return workflow ? bubble + '<details class="log" data-row="' + i + '"><summary>' +
        icon("right") + workflow.name + "</summary><pre>" + esc(r.text) + "</pre></details>" : bubble
    }
    if (stopMarker(r)) return ""
    if (r.role === "notice" || r.display_kind === "failed_turn")
      return '<div class="noticeRow">' + esc(r.text) + "</div>"
    if (r.role === "side")
      return (
        '<details class="log sideAnswer" data-row="side-' + i + '" open><summary>' +
        icon("chat") +
        esc(r.name) +
        " · " +
        esc(r.question || "") +
        '</summary><section class="prose">' +
        markdown(r.text, "side-" + i, r.images, c, i, r.videos) +
        "</section></details>"
      )
    if (r.role === "tool") {
      const before = offset ? c.messages[i - 1] : null
      if (before?.role === "tool" && !before.turnEnd) return ""
      let end = i + 1
      while (c.messages[end]?.role === "tool" && !c.messages[end - 1].turnEnd) end++
      return toolFlow(c.messages, i, end, c.info?.cwd)
    }
    const shown = revealedText(r)
    const answer = shown === null
      ? markdown(r.text, r.streaming ? "" : "answer-" + i, r.images, c, i, r.videos)
      : '<span class="revealAccessible">' + esc(r.text) + '</span><div data-reveal="' + i +
        '" aria-hidden="true" inert>' + markdown(shown, "", [], c, i) + '</div>'
    return (
      reasoningBlock(r.reasoningText, i, r.telemetry?.reasoningMs) +
      '<div class="answer' +
      (r.streaming ? " streaming" : notes?.has(i) ? " progressNote" : "") +
      '"><div class="prose">' +
      answer +
      replyActions(c, i) +
      "</div></div>"
    )
  })
  const folded = compactUpdates && foldWork(c, rows, notes, startIdx)
  placeAgentMarks(c, rows, startIdx)
  if (fold.html && fold.cut >= startIdx) rows.splice(fold.cut - startIdx, 0, fold.html)
  if (hiddenByWindow > 0) {
    rows.unshift(
      '<div class="earlierMsgsBar" data-patch-key="earlier-msgs">' +
      btn("showEarlierMessages", icon("clock") + "Show " + hiddenByWindow +
        " earlier message" + (hiddenByWindow === 1 ? "" : "s"), "soft earlierMsgsBtn") +
      "</div>"
    )
  }
  if (!c.running) rows.push(reviewRow(c))
  if (c.running && c.reasoningText) {
    const streaming = c.messages.at(-1)?.streaming
    rows.splice(rows.length - (streaming ? 1 : 0), 0, reasoningBlock(c.reasoningText, c.messages.length - (streaming ? 1 : 0)))
  }
  rows.push(computerStage(c), activityLine(c, folded))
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

function tracePath(start, end, y1, y2, crossesColumn, skipLane = 0) {
  const mid = (start + end) / 2
  if (!crossesColumn) return `M${start} ${y1}C${mid} ${y1} ${mid} ${y2} ${end} ${y2}`
  // Keep links that skip layers clear of cards and staggered away from each other.
  const lane = 6 + (skipLane % 4) * 5
  return `M${start} ${y1}C${start + 32} ${y1} ${start + 12} ${lane} ${start + 40} ${lane}` +
    `H${end - 40}C${end - 12} ${lane} ${end - 32} ${y2} ${end} ${y2}`
}

// Use only this worker's recorded effort. The current picker may belong to
// another turn, or the node may still be waiting for a worker.
function nodeEffort(node) {
  const value = typeof node.effort === "string" ? node.effort.trim() : ""
  return node.model && value && value !== "?" ? levelName(value) : ""
}

function nodeRoute(node, effort, color = "") {
  const route = node.model ? modelLabel(node.model) : node.worker || ""
  if (!route) return ""
  return '<span class="dagRoute"' + (color ? ' style="' + color + '"' : "") + '>' +
    (node.model ? mark(node.model) : "") + '<span class="clip">' + esc(route) + '</span>' +
    (effort ? '<span class="dagEffort clip">' + esc(effort) + '</span>' : "") + '</span>'
}

function nodeSummary(node) {
  return node.summary ? '<span class="dagBrief clip">' + esc(node.summary) + '</span>' : ""
}

function graph(dag, focus = null) {
  const nodes = dag.nodes || []
  if (!nodes.length) return '<p class="inset">' + esc(dag.status) + "</p>"
  // A repair is linked to the failure it answers without claiming a dependency on success.
  const layout = nodes.map(n => n.repair_from
    ? { ...n, depends_on: [...(n.depends_on || []), n.repair_from] } : n)
  const groups = layers(layout)
  const colors = traceColors(nodes)
  const width = focus ? 246 : groups.length > 2 ? 198 : 236
  const gap = groups.length > 2 ? 58 : 86
  const cardHeight = nodes.some(n => n.summary) ? 82 : 68
  const height = Math.max(...groups.map(group => group.length)) * (cardHeight + 12) + 12
  // Cards and SVG ports share a horizontal coordinate system. Narrow the
  // gutters and cards together, then allow scrolling before labels disappear.
  const span = groups.length * (width + gap) - gap + 32
  const percent = value => (value * 100 / span) + "%"
  const minimum = groups.length * 172 + (groups.length - 1) * 38 + 24
  const points = new Map()
  groups.forEach((group, column) => group.forEach((n, row) => {
    points.set(n.id, {
      x: 16 + column * (width + gap),
      y: Math.round(6 + ((row + 0.5) * (height - 12)) / group.length),
      color: colors.get(n.model) || "", active: ["running", "active", "in_progress"].includes(n.status),
      selected: n.id === focus?.id, incoming: [], outgoing: [],
    })
  }))

  const links = []
  const backLinks = []
  for (const node of layout) {
    const to = points.get(node.id)
    for (const parent of node.depends_on || []) {
      const from = points.get(parent)
      if (!from || from === to) continue
      if (from.x >= to.x) {
        backLinks.push({ from, to, repair: parent === node.repair_from })
        continue
      }
      const link = { from, to, y1: from.y, y2: to.y, repair: parent === node.repair_from }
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
  let skipLane = 0
  const edges = links.map(({ from, to, y1, y2, repair }) => {
    const end = to.x - 3
    const crosses = to.x - from.x > width + gap
    const d = tracePath(from.x + width, end, y1, y2, crosses, crosses ? skipLane++ : 0)
    const muted = focus && !from.selected && !to.selected ? ' opacity="0.36"' : ""
    const style = repair ? ' stroke-dasharray="4 4"' : ""
    return `<g style="${from.color}"${muted}><path class="traceLink"${style} d="${d}"/>` +
      (from.active || to.active ? `<path class="tracePulse" pathLength="100" d="${d}"/>` : "") +
      `<circle cx="${end}" cy="${y2}" r="2.6"/></g>`
  })
  backLinks.forEach(({ from, to }, idx) => {
    const lane = height - 4 - (idx % 3) * 4
    const startX = from.x + width / 2
    const endX = to.x + width / 2
    const d = `M${startX} ${from.y + cardHeight / 2}C${startX} ${lane} ${endX} ${lane} ${endX} ${to.y + cardHeight / 2}`
    const muted = focus && !from.selected && !to.selected ? ' opacity="0.28"' : ""
    edges.push(`<g style="${from.color}"${muted}><path class="traceLink" stroke-dasharray="3 3" d="${d}"/></g>`)
  })
  const cards = nodes.map((node, i) => {
    const { x, y, color, active } = points.get(node.id)
    const title = node.title || node.id
    const effort = nodeEffort(node)
    const duration = seconds(node.elapsed_seconds)
    const body = '<span class="dagName">' + glyph(node.status) + "<b>" + esc(title) + "</b>" +
      (duration ? "<small>" + esc(duration) + "</small>" : "") + categoryMark(node.category) + "</span>" +
      nodeSummary(node) + (nodeRoute(node, effort) || '<span class="dagRoute">' + esc(node.status || "") + '</span>')
    const label = [title, node.category, node.model || node.worker, effort && "Reasoning " + effort,
      node.status, duration, node.summary].filter(Boolean).join(" · ")
    const button = btn("node:" + i, body, "dagCard" + (color ? " assigned" : "") + (active ? " active" : "") +
      (node === focus ? " inspected" : ""), label, false, focus ? node === focus : null)
      .replace("<button ", '<button data-node-id="' + esc(node.id) + '" ')
    return `<div style="left:${percent(x)};top:${y - cardHeight / 2}px;${color}">${button}</div>`
  })
  return '<div class="graphScroll scroll"><div class="diagram network dagNetwork" ' +
    `style="width:min(100%, ${span}px);min-width:${minimum}px;height:${height}px;--node-height:${cardHeight}px;--node-width:${percent(width)}">` +
    `<svg aria-hidden="true" class="edges" viewBox="0 0 ${span} ${height}" preserveAspectRatio="none">` +
    edges.join("") + "</svg>" + cards.join("") + "</div></div>"
}

// The inspector follows live task updates. Use the node ID so a reordered graph
// cannot silently swap the result being read for a different worker's result.
export function dagInspector(dag, selectedId) {
  const nodes = dag?.nodes || []
  if (!nodes.length) return '<p class="dim">No nodes available for this run.</p>'
  const focus = nodes.find(n => n.id === selectedId) ||
    nodes.find(n => ["running", "active", "in_progress", "failed", "blocked"].includes(n.status)) || nodes.at(-1)
  const legend = [...traceColors(nodes)].map(([model, color]) => {
    const label = modelLabel(model)
    const title = label === model ? "" : ' title="' + esc(model) + '"'
    return '<span class="dagKey"' + title + ' style="' + color + '"><i></i>' + esc(label) + '</span>'
  }).join("")
  const runControls = dag.paused
    ? btn("dagResumeRun", icon("arrow") + "Resume DAG", "soft dagCtrl")
    : (dag.status === "running" || nodes.some(n => ["running", "active", "in_progress"].includes(n.status)))
      ? btn("dagPause", icon("pause") + "Pause DAG", "soft dagCtrl")
      : ""
  return '<div class="dagSummary">' + dagSignal(dag.paused ? "paused" : (dag.status || "Unknown")) +
    (dag.verdict ? dagSignal(dag.verdict, "Goal") : "") +
    (dag.criteria ? '<span>' + esc(dag.criteria) + '</span>' : "") +
    '<span class="dagCount">' + icon("dag") + nodes.length + (nodes.length === 1 ? " node" : " nodes") +
    '</span>' + legend + (runControls ? '<span class="dagRunControls end">' + runControls + '</span>' : "") + '</div>' +
    '<div class="dagSplit">' + graph(dag, focus) + '<section class="dagInfo scroll">' +
    '<h3>' + esc(focus.title || focus.id) + '</h3>' + nodeDetails(focus) + '</section></div>'
}

export function dagBusy(c) {
  return c.readOnly || c.gap || c.running || c.pending || c.draft || c.files?.length || c.decisions?.length ||
    c.pasting || c.nextYolo || c.nextModel || c.nextEffort || c.info?.plan_mode || c.activeAgents?.size ||
    ["running", "armed"].includes(c.tasks.persistent?.status)
}

// Use declared dependencies only. The graph's dashed repair links are not
// prerequisites. Preserve the source indices used by the node detail action.
function layerList(nodes) {
  const indices = new Map(nodes.map((node, i) => [node, i]))
  const colors = traceColors(nodes)
  const row = (node) => {
    const title = node.title || node.id || "Untitled node"
    const state = String(node.status || "Unknown").replaceAll("_", " ")
    const route = node.model || node.worker || ""
    const color = colors.get(node.model)
    const effort = nodeEffort(node)
    const body = '<span class="layerTitle"><span class="dagName">' + glyph(node.status) +
      '<span class="clip">' + esc(title) + '</span>' + categoryMark(node.category) + '</span>' + nodeSummary(node) + '</span>' +
      (nodeRoute(node, effort, color) || '<span class="dagRoute"></span>') +
      '<span class="layerState clip">' + esc(state) + '</span>'
    const label = [title, node.category, route, effort && "Reasoning " + effort,
      state, seconds(node.elapsed_seconds), node.summary].filter(Boolean).join(" · ")
    return btn("node:" + indices.get(node), body, "layerNode" + (color ? " assigned" : ""), label)
      .replace("<button ", '<button data-node-id="' + esc(node.id) + '" ')
  }
  const groups = layers(nodes).map((group, index) => {
    const n = index + 1
    return '<section class="dagLayer" aria-labelledby="dagLayer' + n + '">' +
      '<h4 id="dagLayer' + n + '">Layer ' + n + '</h4><div>' + group.map(row).join("") + '</div></section>'
  })
  return '<div class="layerList scroll">' + groups.join("") + '</div>'
}

function todoSummary(items, count) {
  const total = items.length
  if (!total) return "Cancelled"
  const done = count === total
  const blocked = items.filter(t => t.status === "blocked").length
  // Measure the whole interval once. Concurrent tasks can overlap.
  const elapsed = done && items.every(t => todoTime(t.started_at, t.completed_at))
    ? todoTime(Math.min(...items.map(t => t.started_at)), Math.max(...items.map(t => t.completed_at)))
    : ""
  const label = done ? "All done" + (elapsed ? " · " + elapsed : "") :
    (total - count) + " left" + (blocked ? " · " + blocked + " blocked" : "")
  return '<span class="todoSummary">' + label + '<progress aria-label="Completed tasks" max="' +
    total + '" value="' + count + '"' + (done ? ' class="done"' : "") + '></progress></span>'
}

const todoLabels = {
  completed: "Done", in_progress: "In progress", blocked: "Blocked", cancelled: "Cancelled", pending: "Pending",
}

function todoRow(t, c) {
  const status = typeof t.status === "string" && Object.hasOwn(todoLabels, t.status) ? t.status : "pending"
  const label = todoLabels[status]
  const live = status === "in_progress" && c.running && !c.gap && !c.readOnly
  const elapsed = status === "completed" || live ? todoTime(t.started_at, t.completed_at, live) : ""
  const stationary = status === "in_progress" && !live ? " stationary" : ""
  const marker = status === "completed" ? icon("done") : glyph(status)
  const hint = esc(t.reason || label)
  // Retain the spoken status when a measured time replaces its visible label, and keep
  // completed rows visually quiet when no duration was recorded.
  const meta = elapsed
    ? '<span class="sr">' + label + ' </span>' + (live ? icon("clock") : "") + elapsed
    : status === "completed"
      ? '<span class="sr">' + label + '</span>'
      : label
  return '<div role="listitem" class="todorow ' + status + (t.parent ? " nested" : "") + '" title="' + hint + '">' +
    '<span class="todoicon' + stationary + '" aria-hidden="true">' + marker + '</span>' +
    '<span class="todotext">' + esc(t.content) + '</span>' +
    '<span class="todoMeta" title="' + hint + '">' + meta + '</span></div>'
}

export function taskView(c, effects = true) {
  const { todos = [], dag } = c.tasks
  if (!dockOpen(c) || !(todos.length || dag)) return ""
  const items = todos.filter(t => t.status !== "cancelled")
  const count = items.filter(t => t.status === "completed").length
  const allDone = items.length > 0 && count === items.length
  const isTodo = !!todos.length && (c.tab === "todos" || !dag)
  const nodeCount = dag?.nodes?.length || 0
  const isLayers = nodeCount > 0 && c.tab === "layers"
  const tabCount = (todos.length ? 1 : 0) + (dag ? 1 : 0) + (nodeCount ? 1 : 0)
  const todoFolded = isTodo && (c.todoOpen === false || (c.todoOpen === undefined && allDone))
  const tab = (key, content, selected) =>
    btn(key, content, "tasktab" + (selected ? " selected" : ""), "", false, selected)
  const todoGlyph = allDone ? icon("done", "green") : icon("todo")
  const tabsHtml =
    (todos.length
      ? tab(
          "todos",
          todoGlyph + '<span class="todoTitle">Todo' + (effects ? todoSpark(c) : "") + "</span>" +
            (items.length ? ' <span class="tcount' + (allDone ? " done" : "") + '">' + count + " / " + items.length + "</span>" : ""),
          isTodo,
        )
      : "") +
    (dag ? tab("dag", icon("dag") + "DAG", !isTodo && !isLayers) : "") +
    (nodeCount ? tab("layers", icon("stack") + "Layers", isLayers) : "")
  const summaryHtml = isTodo
    ? todoSummary(items, count)
    : (dag.status ? esc(dag.status) + " · " : "") + nodeCount + (nodeCount === 1 ? " node" : " nodes")
  const header =
    '<div class="row taskheader">' +
    '<div class="taskTabs" role="tablist">' + tabsHtml + "</div>" +
    '<span class="space"></span>' +
    (isTodo
      ? '<button type="button" class="dim counts taskSummaryBtn" data-action="toggleTodoFold" aria-expanded="' +
        (!todoFolded) + '" title="' + (todoFolded ? "Expand tasks" : "Collapse tasks") + '">' + summaryHtml + "</button>"
      : '<span class="dim counts">' + summaryHtml + "</span>") +
    (!isTodo && dag?.continue_handle && dag.continue_handle !== c.continuedDag && !dagBusy(c)
      ? btn("dagContinue:" + esc(dag.continue_handle), icon("right") + "Continue DAG", "dagContinue",
        "Review the next DAG step before sending") : "") +
    (!isTodo && nodeCount ? ic("expandDag", "expand", "Expand DAG") : "") +
    (isTodo
      ? ic("toggleTodoFold", todoFolded ? "right" : "down", todoFolded ? "Expand tasks" : "Collapse tasks", "taskFoldBtn" + (todoFolded ? " folded" : ""))
      : ic("collapseTasks", "down", "Collapse task view")) +
    "</div>"
  const body = isTodo
    ? (todoFolded
        ? ""
        : '<div class="todoitems scroll" role="list">' +
          todos.map(t => todoRow(t, c)).join("") +
          "</div>")
    : isLayers ? layerList(dag.nodes) : graph(dag)
  return '<div class="graphlayer' + (todoFolded ? " todoCompact" : "") + (tabCount > 1 ? " multiTab" : " singleTab") +
    (allDone && isTodo ? " todoAllDone" : "") + (c.dock?.leave ? " leaving" : "") + '">' + header + body + "</div>"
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

function dagFacts(facts) {
  const rows = facts.filter(([, value]) => value != null && value !== "")
    .map(([label, value, symbol]) => "<dt>" + icon(symbol) + label + "</dt><dd>" +
      esc(typeof value === "boolean" ? (value ? "Yes" : "No") : value) + "</dd>").join("")
  return rows ? '<dl class="dagFacts">' + rows + '</dl>' : ""
}

function dagMetric(label, value, symbol) {
  return value == null || value === "" ? "" : '<div><dt>' + icon(symbol) + label +
    '</dt><dd>' + esc(value) + '</dd></div>'
}

function seconds(value) {
  return Number.isFinite(value) ? Number(value.toFixed(2)) + "s" : ""
}

export function nodeDetails(node) {
  const model = node.model ? '<div class="dagActual" title="' + esc(node.model) + '">' +
    mark(node.model) + esc(modelLabel(node.model)) + '</div>' : ""
  const handle = esc(node.handle)
  const actions = ((node.worker || node.runner_checks) && node.handle
    ? btn("dagCommands:" + handle, icon("term") + "Commands", "soft") : "") +
    (node.stoppable && node.handle
      ? btn("dagStopNode:" + handle, icon("pause") + "Stop node", "soft dagStopBtn") : "") +
    (node.repairable && node.handle
      ? btn("dagRetry:" + handle, icon("refresh") + "Retry node", "soft retryNode") : "")
  const checks = (node.checks || []).map(item => {
    const observed = item.check && item.status === "met"
    const description = observed ? "Passed · receipt" : item.status === "met" ? "Reported met" :
      item.status === "unmet" ? "Unmet" : "Unobserved"
    return '<li><div class="row"><b>' + esc(item.id) + '</b><span class="end ' +
      (observed ? "receipt" : item.status === "unmet" ? "unmet" : "dim") + '">' +
      icon(observed ? "verified" : item.status === "unmet" ? "x" : item.status === "met" ? "chat" : "clock") +
      description + '</span></div>' +
      esc(item.text) + (item.check ? '<code>' + esc(item.check) + '</code>' : "") + '</li>'
  }).join("")
  const metrics = dagMetric("Elapsed", seconds(node.elapsed_seconds), "clock") +
    dagMetric("Output tokens", node.output_tokens?.toLocaleString("en-US"), "stack") +
    dagMetric("Attempt", node.attempt, "refresh")
  const tools = Object.entries(node.tools || {}).map(([name, count]) =>
    '<span title="' + esc(name) + '">' + esc(toolCountLabel(name) + " × " + count) + '</span>').join("")
  const details = dagFacts([
    ["Worker exit", node.exit, "term"], ["Check tool ran", node.verify_ran, "todo"],
    ["Handoff checked", node.handoff_checked, "review"], ["Cycle", node.cycle, "loop"],
    ["Node", node.id, "dag"], ["Role", node.role, "agents"], ["Worker", node.worker, "box"],
    ["Ledger pruned", node.ledger_pruned, "file"],
  ])
  return '<div class="dagNode">' +
    (node.summary ? '<p class="dagDescription">' + esc(node.summary) + '</p>' : "") +
    '<div class="dagNodeState">' + dagSignal(node.status || "Unknown") +
    (node.outcome && node.outcome !== node.status ? dagSignal(node.outcome, "Outcome") : "") +
    categoryMark(node.category, true) + '</div>' +
    model + (metrics ? '<dl class="dagMetrics">' + metrics + '</dl>' : "") +
    dagFacts([
      ["Reason", node.reason !== node.outcome && node.reason !== node.status ? node.reason : "", "chat"],
      ["Provider error", node.provider_error, "shield"], ["Truncated", node.truncated, "shield"],
      ["Repairs", node.repair_from, "refresh"], ["Reasoning", nodeEffort(node), "spark"],
      ["Worker route", [node.route_backend, node.route_label, node.route_origin].filter(Boolean).join(" · "), "route"],
      ["Route warning", node.route_mismatch ? "Worker differs from requested route" : "", "shield"],
      ["Depends on", node.depends_on?.join(", "), "branch"],
    ]) +
    (tools ? '<div class="dagTools" role="group" aria-label="Tools">' + tools + '</div>' : "") +
    (actions ? '<div class="row dagActions">' + actions + '</div>' : "") +
    (checks ? '<section class="dagChecks"><h4>Verification</h4><ul>' + checks + '</ul></section>' : "") +
    details + '</div>'
}

export { persistentDetails } from "./timeline.js"
