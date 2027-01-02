import { btn, esc, icon } from "./art.js"
import { linkService } from "./serviceLinks.js"
import { isLoopbackHttpUrl } from "./previewPanel.js"
import { parseRichEntity } from "./pullRequests.js"

export const destinations = {
  internal: "In Desktop",
  system: "Default browser",
  aside: "Aside",
  ask: "Ask each time",
}

export function linkTarget(value) {
  return typeof value === "string" && Object.hasOwn(destinations, value) ? value : "internal"
}

// The native handler independently validates every destination. Never start a
// network request while parsing a message, file, preview or saved conversation.
export function webAddress(value) {
  if (typeof value !== "string" || value.length > 8192) return null
  const url = value.trim()
  if (!/^https?:\/\/[^/\\]/i.test(url) || /[\s\\<>"\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/u.test(url)) return null
  try {
    const parsed = new URL(url)
    if (!parsed.hostname || parsed.username || parsed.password || /^https?:\/\/[^/?#]*@/i.test(url) ||
        /\.localhost\.?$/i.test(parsed.hostname)) return null
    const authority = url.slice(url.indexOf("://") + 3).split(/[/?#]/)[0].toLowerCase()
    if (["127.0.0.1", "localhost", "[::1]"].includes(parsed.hostname) &&
        authority !== parsed.hostname && !authority.startsWith(parsed.hostname + ":")) return null
    return parsed
  } catch {
    return null
  }
}

export function chatLink(raw, label, prsByKey = null) {
  const url = webAddress(raw)
  if (!url) return esc(label || raw)
  const service = linkService(raw, url)
  const entity = service ? parseRichEntity(url, prsByKey) : null
  const text = esc(label || (entity?.kind && entity.kind !== "pr" && entity.kind !== "issue" ? entity.shortLabel : raw))
  const badge = service ? ' data-service="' + service.mark + '" aria-label="' + esc(service.label + " · " + (label || entity?.shortLabel || raw)) + '"' : ""
  const extra = entity
    ? ' data-entity-kind="' + entity.kind + '"' +
      (entity.prKey ? ' data-pr-key="' + esc(entity.prKey) + '"' : "") +
      (entity.state ? ' data-pr-state="' + esc(entity.state) + '"' : "")
    : ""
  const markIcon = entity
    ? icon(entity.glyph, entity.kind === "pr" ? "prGlyph " + entity.state : "entityGlyph " + entity.kind)
    : service
      ? icon(service.mark)
      : ""
  const body = entity
    ? markIcon + text
    : service
      ? markIcon + text
      : text + icon("globe")
  return '<button type="button" class="link' + (entity ? " entityLink" : "") + '" data-action="url" data-url="' + esc(raw) +
    '"' + badge + extra + ' title="' + esc((entity?.title ? entity.title + " · " : "") + url.href) + ' · Right-click for options">' +
    body + "</button>"
}

export function linkMenu(url, mac) {
  return '<div class="linkMenu"><pre dir="ltr">' + esc(url.href) + "</pre>" +
    (isLoopbackHttpUrl(url.href) ? btn("visit:preview", icon("panel") + "Open in live Preview", "wide") : "") +
    btn("visit:internal", icon("panel") + "Open in Desktop", "wide") +
    btn("visit:system", icon("globe") + "Open in default browser", "wide") +
    (mac ? btn("visit:aside", icon("globe") + "Open in Aside", "wide") : "") +
    btn("copyLink", icon("stack") + "Copy URL", "wide") + "</div>"
}

export function addressBar(target) {
  const label = destinations[linkTarget(target)]
  return '<div class="addressBar row"><input id="webAddress" type="text" inputmode="url" spellcheck="false" ' +
    'autocomplete="off" autocapitalize="off" placeholder="https://… or http://localhost:5173" aria-label="Web address">' +
    btn("openAddress", "Open", "primary", "Open web address") +
    btn("openLocalPreview", "Live Preview", "soft", "Open localhost server in docked Workbench Preview") +
    '</div><p class="browserHint">' + label + ' · Change in Settings → General</p>'
}

export async function visitLink(raw, target, { invoke, choose, notify }) {
  const url = webAddress(raw)
  if (!url) {
    notify("Enter a full HTTP or HTTPS address without a username or password.")
    return false
  }
  if (target === "ask" || target !== linkTarget(target)) {
    choose(url)
    return false
  }
  try {
    const result = await invoke("desktop_open_link", { url: raw.trim(), target })
    if (result?.ok !== true) throw Error("The browser could not open this link.")
    return true
  } catch (error) {
    // A failed launch never authorizes switching the browser automatically.
    choose(url)
    notify(error?.message || String(error))
    return false
  }
}
