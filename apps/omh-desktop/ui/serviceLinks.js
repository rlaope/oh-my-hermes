import { esc, icon } from "./art.js"

// Static glyphs from art.js. No favicons, lookups or requests to a pasted URL.
const hosts = new Map()
function register(mark, label, domains) {
  for (const host of domains.split(" ")) hosts.set(host, { mark, label })
}
register("github", "GitHub", "github.com www.github.com gist.github.com api.github.com raw.githubusercontent.com")
register("discord", "Discord", "discord.com www.discord.com ptb.discord.com canary.discord.com discordapp.com discord.gg")
register("telegram", "Telegram", "t.me telegram.me telegram.org web.telegram.org")
register("gitlab", "GitLab", "gitlab.com www.gitlab.com")
register("gmail", "Gmail", "mail.google.com")
register("gdrive", "Google Drive", "drive.google.com")
register("gcalendar", "Google Calendar", "calendar.google.com")
register("figma", "Figma", "figma.com www.figma.com")
register("youtube", "YouTube", "youtube.com www.youtube.com m.youtube.com youtu.be")
register("notion", "Notion", "notion.so www.notion.so notion.com www.notion.com")
register("linear", "Linear", "linear.app")
register("asana", "Asana", "app.asana.com")
register("todoist", "Todoist", "app.todoist.com todoist.com")
register("sentry", "Sentry", "sentry.io")

export function linkService(raw, url) {
  // Require the visible ASCII authority to match the parsed, canonical host.
  // URL normalizes encoded characters and Unicode separators in hostnames.
  if (url.protocol !== "https:" || url.port) return null
  const host = url.hostname
  const authority = raw.trim().slice(8).split(/[/?#]/, 1)[0].toLowerCase()
  if (authority !== host && authority !== host + ":443") return null
  if (hosts.has(host)) return hosts.get(host)
  if (/^(?:[a-z0-9-]+\.)?slack\.com$/.test(host)) return { mark: "slack", label: "Slack" }
  if (/^[a-z0-9-]+\.notion\.site$/.test(host)) return { mark: "notion", label: "Notion" }
  if (/^[a-z0-9-]+\.atlassian\.net$/.test(host))
    return /^\/wiki(?:\/|$)/.test(url.pathname) ? { mark: "confluence", label: "Confluence" } :
      { mark: "jira", label: "Jira" }
  if (host === "docs.google.com") {
    if (url.pathname.startsWith("/spreadsheets/")) return { mark: "gsheets", label: "Google Sheets" }
    if (url.pathname.startsWith("/presentation/")) return { mark: "gslides", label: "Google Slides" }
    if (url.pathname.startsWith("/document/")) return { mark: "gdocs", label: "Google Docs" }
  }
  return null
}

// A bare number has no intrinsic platform. Remember the provenance of successful
// Gateway copies only for this live chat, outside persisted messages and drafts.
const copied = new WeakMap()
const formats = new Map([
  ["slack", /^(?:[CDG][A-Z0-9]{7,30}|\d{10,12}\.\d{6})$/],
  ["discord", /^[1-9]\d{14,19}$/],
  ["telegram", /^(?:[1-9]\d{0,19}|-[1-9]\d{6,19}|@[A-Za-z][A-Za-z0-9_]{6,31})$/],
])

export function rememberCopiedId(chat, platform, value) {
  if (!Array.isArray(chat?.messages) || typeof value !== "string" || !formats.get(platform)?.test(value)) return
  const ids = copied.get(chat) || new Map()
  const prior = ids.get(value)
  ids.delete(value)
  // Never resolve an ambiguous numeric ID in favor of the last copy.
  if (prior && prior.platform !== platform) prior.platform = null
  ids.set(value, prior || {platform, start:chat.messages.length, first:Infinity, sent:new WeakSet()})
  if (ids.size > 24) ids.delete(ids.keys().next().value)
  copied.set(chat, ids)
}

// Called only on plain text after code and URL tokens have been separated.
// Recognize a reply only after the person has sent this exact ID as prose.
export function idFormatter(chat, index) {
  const ids = copied.get(chat)
  if (!ids) return esc
  index ??= chat.messages.length - 1
  const row = chat.messages[index]
  const standalone = /(^|[\s([{"'“‘])(-?\d{1,20}(?:\.\d{6})?|[CDG][A-Z0-9]{7,30}|@[A-Za-z][A-Za-z0-9_]{6,31})(?=$|[\s)\]}"'”’。，、！？]|[.,;:!?](?:\s|$))/g
  return text => {
    let html = "", cursor = 0
    for (const match of text.matchAll(standalone)) {
      const [, lead, value] = match
      const id = ids.get(value)
      if (!id?.platform || index < id.start) continue
      // A Telegram topic can be a small integer. Never badge counts in prose,
      // including a streamed reply that might still grow into "24 files".
      if (value.length < 7 && (row?.streaming || row?.text?.trim() !== value)) continue
      // A refused submission can remove a provisional row and reuse its index.
      if (!id.sent.has(chat.messages[id.first])) id.first = Infinity
      if (row?.role === "user" && !row.history) {
        id.sent.add(row)
        id.first = Math.min(index, id.first)
      }
      if (index < id.first) continue
      const label = id.platform[0].toUpperCase() + id.platform.slice(1)
      const start = match.index + lead.length
      html += esc(text.slice(cursor, start)) + '<span class="service-id" data-service="' + id.platform +
        '" title="' + label + ' ID"><span role="img" aria-label="' + label + '">' + icon(id.platform) +
        "</span>" + esc(value) + "</span>"
      cursor = start + value.length
    }
    return html + esc(text.slice(cursor))
  }
}
