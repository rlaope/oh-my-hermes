import { btn, esc, icon } from "./art.js"
import { conversation } from "./state.js"
import { historyWorkflow, stripModelTokens } from "./render.js"

const viewer = "https://omher.app/share/#"
const maxBytes = 1024 * 1024
const maxLink = 64 * 1024

const secretPatterns = [
  /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/g,
  /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----/g,
  /\b(Bearer\s+)([A-Za-z0-9._~+/=-]{12,})/gi,
  /\b(?:sk-proj-|sk-ant-|sk-|ghp_|gho_|ghu_|ghs_|ghr_|github_pat_|xox[baprs]-|AKIA)[A-Za-z0-9_-]{12,}\b/g,
]

export function hasSecret(text) {
  if (typeof text !== "string" || text.length < 16) return false
  return secretPatterns.some((pattern) => {
    pattern.lastIndex = 0
    return pattern.test(text)
  })
}

export function redactSecrets(text) {
  if (typeof text !== "string") return ""
  let out = text
  out = out.replace(secretPatterns[0], "[REDACTED PRIVATE KEY]")
  out = out.replace(secretPatterns[1], "[REDACTED PRIVATE KEY]")
  out = out.replace(secretPatterns[2], "$1[REDACTED]")
  out = out.replace(secretPatterns[3], "[REDACTED]")
  return out
}

export function findSecrets(data) {
  let count = 0
  for (const m of data?.messages || []) {
    if (typeof m?.text !== "string") continue
    for (const pattern of secretPatterns) {
      pattern.lastIndex = 0
      const matches = m.text.match(pattern)
      if (matches) count += matches.length
    }
  }
  return count
}

// Project only visible text into a fresh value. No live references, attachments,
// tool arguments, side questions, account labels or expanded workflow prompts.
export function snapshot(title, rows) {
  const messages = []
  for (const row of rows) {
    if (row.role !== "user" && row.role !== "assistant") continue
    if (row.streaming || row.display_kind === "failed_turn" || typeof row.text !== "string") continue
    let text = stripModelTokens(row.text)
    if (row.role === "user" && row.history) {
      const workflow = historyWorkflow(text, row.display_kind)
      if (!workflow && text.startsWith("[IMPORTANT: The user has invoked the ")) continue
      text = workflow?.prompt ?? text
    }
    if (text.trim()) messages.push({ role: row.role, text })
  }
  return { title: title?.trim() || "Shared conversation", messages }
}

export function asMarkdown(data) {
  return ["# " + data.title, ...data.messages.map(m =>
    "## " + (m.role === "user" ? "User" : "Assistant") + "\n\n" + m.text)].join("\n\n")
}

export function asJson(data) {
  return JSON.stringify(
    {
      format: "omh-desktop-conversation/v1",
      title: data.title,
      messages: data.messages.map(m => ({ role: m.role, text: m.text })),
    },
    null,
    2,
  )
}

// The viewer receives no query parameters. The browser decodes this fragment
// locally. The URL itself contains the entire selected text and is not revocable.
export async function snapshotLink(data) {
  if (!data.messages.length || data.messages.length > 2000) return ""
  let bytes = new TextEncoder().encode(JSON.stringify(data))
  if (bytes.length > maxBytes) return ""
  let version = "v0."
  if (typeof CompressionStream !== "undefined") {
    try {
      const zipped = new Blob([bytes]).stream().pipeThrough(new CompressionStream("gzip"))
      const compressed = new Uint8Array(await new Response(zipped).arrayBuffer())
      if (compressed.length < bytes.length) {
        bytes = compressed
        version = "v1."
      }
    } catch { /* Uncompressed fragments also work on older WebViews. */ }
  }
  if (bytes.length > maxLink * 3 / 4) return ""
  let binary = ""
  for (let i = 0; i < bytes.length; i += 8192)
    binary += String.fromCharCode(...bytes.subarray(i, i + 8192))
  const link = viewer + version + btoa(binary).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "")
  return link.length <= maxLink ? link : ""
}

function preview(state) {
  const { data, excluded, link, truncated, redact } = state
  const n = data.messages.length - excluded.size
  const selectedRaw = { title: data.title, messages: data.messages.filter((_, i) => !excluded.has(i)) }
  const secretCount = findSecrets(selectedRaw)
  const rows = data.messages.map((m, i) => {
    const omit = excluded.has(i)
    const label = m.role === "user" ? "User" : "Assistant"
    const text = redact ? redactSecrets(m.text) : m.text
    return '<article class="share-' + m.role + (omit ? ' omitted' : '') + '"><div class="row"><b>' + label +
      '</b>' + btn("shareToggle:" + i, omit ? "Include" : "Exclude", "end",
        (omit ? "Include " : "Exclude ") + "message " + (i + 1), false, !omit) +
      '</div><div class="shareText">' + esc(text) + "</div></article>"
  }).join("")
  return '<p>Only the selected messages are shared. Profile details, files, tool activity and later replies stay out.</p>' +
    (truncated ? '<p>Only the latest available history is shown.</p>' : "") +
    '<div class="shareTitle row">' +
    btn("shareTitle", (state.includeTitle ? icon("tick") : "") + "Include title", "soft", "Include conversation title", false, state.includeTitle) +
    '<span>' + esc(redact ? redactSecrets(data.title) : data.title) + '</span></div>' +
    (secretCount
      ? '<div class="shareSecretWarn row" role="alert">' + icon("shield") + '<span>' +
        (redact
          ? "Redacting " + secretCount + " detected credential pattern" + (secretCount === 1 ? "" : "s") + "."
          : "Detected " + secretCount + " possible API key or credential in selected messages.") +
        '</span>' + btn("shareRedact", redact ? "Show original" : "Redact secrets", "soft end", "", false, !!redact) + '</div>'
      : "") +
    '<div class="shareCount row"><span>Preview</span><span class="end">' + n + " of " + data.messages.length +
    ' messages</span></div><div class="sharePreview scroll" tabindex="0">' + rows + '</div>' +
    '<p class="shareWarning">' + icon("shield") + '<span>Anyone with the link can read this snapshot. Check for private text. The link cannot be revoked.</span></p>' +
    (n && link === "" ? '<p role="status">Too long for a link. Exclude messages or copy as Markdown.</p>' : "") +
    '<div class="row shareFooter">' + btn("shareMarkdown", "Copy Markdown", "soft", "", !n) +
    btn("shareJson", "Copy JSON", "soft", "", !n) +
    btn("shareLink", icon("copy") + (link === null ? "Preparing…" : "Copy link"), "primary end", "", !link) + "</div>"
}

function selection(state) {
  // Hermes may derive a title from a prompt the person decided to exclude.
  const rawTitle = state.includeTitle ? state.data.title : "Shared conversation"
  const messages = state.data.messages
    .filter((_, i) => !state.excluded.has(i))
    .map(m => state.redact ? { ...m, text: redactSecrets(m.text) } : m)
  return { title: state.redact ? redactSecrets(rawTitle) : rawTitle, messages }
}

async function update(s, m, render) {
  const state = m.sharing
  const revision = ++state.revision
  state.link = null
  m.content = preview(state)
  render()
  const link = await snapshotLink(selection(state))
  if (s.modal !== m || state.revision !== revision) return
  state.link = link
  m.content = preview(state)
  render()
}

export async function shareConversation(s, session, { modal, render, rpc, notify, copyOnly = false }) {
  if (!session?.id) return
  const chat = [s.c, ...s.open].find(t => t.stored === session.id || t.id === session.id)
  const m = modal(copyOnly ? "Copy conversation" : "Share conversation",
    '<p role="status">Loading conversation…</p>')
  let rows = chat?.messages, truncated = false
  try {
    if (!rows) {
      const result = await rpc("session.transcript", { session_id: session.id })
      if (s.modal !== m) return
      truncated = result.older || result.history?.length >= 200
      rows = conversation(result).messages
    }
    const data = snapshot(session.title || chat?.title, rows)
    if (!data.messages.length) {
      m.content = "<p>No completed text messages to share yet.</p>"
      return render()
    }
    if (copyOnly) {
      await navigator.clipboard.writeText(asMarkdown(data))
      if (s.modal !== m) return
      s.modal = null
      render()
      return notify(truncated ? "Copied the available conversation history." : "Conversation copied as Markdown.")
    }
    m.title = "Share conversation"
    m.sharing = { data, includeTitle: false, redact: false, excluded: new Set(), revision: 0, truncated }
    return update(s, m, render)
  } catch (error) {
    if (s.modal !== m) return
    m.content = "<p>" + esc(error.message || "Could not load this conversation.") + "</p>"
    render()
  }
}

export async function shareAction(s, key, idx, { render, notify }) {
  const m = s.modal
  const state = m?.sharing
  if (!state) return
  if (key === "shareTitle") {
    state.includeTitle = !state.includeTitle
    return update(s, m, render)
  }
  if (key === "shareRedact") {
    state.redact = !state.redact
    return update(s, m, render)
  }
  if (key === "shareToggle") {
    const index = Number(idx)
    if (!state.data.messages[index]) return
    if (!state.excluded.delete(index)) state.excluded.add(index)
    return update(s, m, render)
  }
  if (key === "shareLink" && state.link) {
    await navigator.clipboard.writeText(state.link)
    return notify("Share link copied.")
  }
  if (key === "shareMarkdown" && state.excluded.size < state.data.messages.length) {
    await navigator.clipboard.writeText(asMarkdown(selection(state)))
    return notify("Selected messages copied as Markdown.")
  }
  if (key === "shareJson" && state.excluded.size < state.data.messages.length) {
    await navigator.clipboard.writeText(asJson(selection(state)))
    return notify("Selected messages copied as JSON.")
  }
}
