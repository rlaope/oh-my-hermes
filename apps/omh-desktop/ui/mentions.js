import { esc, icon } from "./art.js"
import { builtins, highlight } from "./invocations.js"

const MENTION_PATTERN = /`+[^`]*`*|(?:^|\s)(@(?:"[^"\n]{1,200}"|[\p{L}\p{N}_./:\\-]{1,200}))(?=\s|$|[.,;:!?)\]}])/gu

export function mentionQuery(text, caret) {
  const before = text.slice(0, caret)
  const match = before.match(/(?:^|\s)@([^\s@`]*)$/)
  if (!match || (before.match(/`/g)?.length || 0) % 2) return null
  const query = match[1]
  const start = caret - query.length - 1
  const end = caret + text.slice(caret).match(/^\S*/)[0].length
  return { start, end, query, text }
}

export function mentionCandidates(query, files = [], sessions = [], currentId = "") {
  const q = String(query || "").trim().toLowerCase()
  const fileItems = []
  const fileLower = q.startsWith("chat:") ? "" : q
  if (!q.startsWith("chat:")) {
    const scored = []
    for (const entry of files || []) {
      const path = typeof entry === "string" ? entry : entry?.path
      if (!path) continue
      const lower = path.toLowerCase()
      const base = lower.split(/[\\/]/).pop() || lower
      let rank = 3
      if (!fileLower) rank = 1
      else if (base.startsWith(fileLower)) rank = 0
      else if (lower.startsWith(fileLower)) rank = 1
      else if (lower.includes(fileLower)) rank = 2
      else continue
      scored.push({ rank, path })
    }
    scored.sort((a, b) => a.rank - b.rank || a.path.length - b.path.length || a.path.localeCompare(b.path))
    for (const item of scored.slice(0, 14)) {
      const needsQuotes = /\s/.test(item.path)
      fileItems.push({
        kind: "file",
        label: item.path,
        meta: "Workspace file",
        insert: "@" + (needsQuotes ? '"' + item.path + '"' : item.path),
      })
    }
  }
  const chatQuery = q.startsWith("chat:") ? q.slice(5) : q
  const chatItems = []
  for (const row of sessions || []) {
    if (!row?.id || row.id === currentId) continue
    const label = String(row.alias || row.title || row.preview || "").trim()
    if (!label) continue
    if (chatQuery && !label.toLowerCase().includes(chatQuery) && !row.id.toLowerCase().includes(chatQuery)) continue
    chatItems.push({
      kind: "chat",
      label: label.slice(0, 80),
      meta: "Conversation",
      insert: "@chat:" + row.id,
    })
    if (chatItems.length >= (q.startsWith("chat:") ? 10 : 4)) break
  }
  return [...fileItems, ...chatItems]
}

export function insertMention(pick, index) {
  const item = pick?.items?.[index]
  if (!item) return null
  const after = pick.text.slice(pick.end)
  const value = pick.text.slice(0, pick.start) + item.insert + (after.startsWith(" ") ? "" : " ") + after
  return { value, caret: pick.start + item.insert.length + 1 }
}

export function mentionMenu(pick) {
  if (!pick) return ""
  const rows = pick.items?.length
    ? pick.items.map((item, i) =>
        '<button type="button" tabindex="-1" role="option" id="mention-' + i + '" aria-selected="' +
        (i === pick.index) + '" data-action="mentionPick:' + i + '" class="wide">' +
        icon(item.kind === "chat" ? "chat" : "file") +
        '<span class="clip mentionToken">' + esc(item.label) + '</span>' +
        '<small class="clip">' + esc(item.meta) + "</small></button>"
      ).join("")
    : '<div class="mentionEmpty">' + (pick.loading ? "Searching workspace files…" : "No matching files or chats") + "</div>"
  return '<div class="pop scroll invocationMenu mentionMenu" id="mentions" role="listbox" aria-label="Mention files or conversations">' +
    rows + "</div>"
}

function highlightMentionsOnly(text) {
  if (!text.includes("@")) return ""
  let i = 0, out = "", matched = false
  for (const m of text.matchAll(MENTION_PATTERN)) {
    if (!m[1]) continue
    const start = m.index + m[0].length - m[1].length
    const end = start + m[1].length
    out += esc(text.slice(i, start)) + '<span class="mentionToken">' + esc(m[1]) + "</span>"
    i = end
    matched = true
  }
  return matched ? out + esc(text.slice(i)) : ""
}

export function highlightDraft(text, catalog = builtins) {
  const format = segment => highlightMentionsOnly(segment) || esc(segment)
  const invoked = highlight(text, catalog, format)
  if (invoked) return invoked
  return highlightMentionsOnly(text)
}
