import { btn, esc, icon, mini } from "./art.js"
import { modelLabel } from "./modelLabel.js"

// Labels are display-only. Group exact siblings from the same provider and
// send only IDs listed by the connected gateway, never a constructed variant.
const bracket = /\s*\[(\d+(?:\.\d+)?)([km])\]$/i
const codex = row => /^openai-codex$/.test(row.provider) && /-900k$/i.test(row.model)
const base = row => codex(row) ? row.model.slice(0, -5) : row.model.replace(bracket, "")
const available = row => !row.unavailable && row.configured !== false
export const routeOf = row => ({ model: row.model, provider: row.provider })
export const sameRoute = (a, b) => a?.model === b?.model && a?.provider === b?.provider
export const familyKey = row => JSON.stringify([row.provider, base(row)])
export function routeWindow(row) {
  if (Number.isSafeInteger(row?.context) && row.context > 0) return row.context
  const m = row?.model?.match(bracket)
  const value = m && Number(m[1]) * (m[2].toLowerCase() === "m" ? 1e6 : 1e3)
  return Number.isSafeInteger(value) && value > 0 ? value : 0
}

export function compactTokens(tokens) {
  if (!Number.isSafeInteger(tokens) || tokens <= 0) return ""
  if (tokens % 10000 === 0 && tokens >= 1e6) return tokens / 1e6 + "M"
  if (tokens % 1000 === 0) return tokens / 1000 + "K"
  return tokens.toLocaleString("en-US")
}

// Accept the same token counts the picker displays, including 1.05M.
export function parseTokens(text) {
  const match = /^(\d+|\d{1,3}(?:,\d{3})+)(?:\.(\d+))?\s*([km]?)$/i.exec(text.trim())
  if (!match) return null
  const places = { k: 3, m: 6, "": 0 }[match[3].toLowerCase()]
  const fraction = match[2] || ""
  if (fraction.length > places) return null
  const count = Number(match[1].replaceAll(",", "") + fraction.padEnd(places, "0"))
  return Number.isSafeInteger(count) && count > 0 ? count : null
}

export function modelFamilies(rows) {
  const groups = new Map()
  for (const row of rows) {
    const key = familyKey(row)
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(row)
  }
  const score = row => routeWindow(row) || (codex(row) ? Number.MAX_SAFE_INTEGER : 0)
  return [...groups.values()].map(group => {
    const variants = group.filter(available).sort((a, b) => score(b) - score(a))
    return { ...(variants[0] || group[0]), variants }
  })
}

export function activeRoute(s) {
  const info = s.c.info
  const rows = s.models?.filter(row => !info.provider || row.provider === info.provider) || []
  for (const row of rows) {
    const exact = (row.variants || [row]).find(r => r.model === info.model)
    if (exact) return exact
  }
  // A profile may name the base ID even when the provider lists only [1m].
  return info.model && rows.find(row => base(row) === info.model && !row.unavailable)
}

export function familyFor(s, route) {
  return route && s.models?.find(row => familyKey(row) === familyKey(route))
}

const preferenceKey = (profile, row) => "omh.context.variant:" + JSON.stringify([profile, familyKey(row)])
export function preferredVariant(profile, row, storage = globalThis.localStorage) {
  if (!row?.variants?.length) return row
  if (row.variants.length === 1) return row.variants[0]
  try {
    const id = storage?.getItem(preferenceKey(profile, row))
    return row.variants.find(v => v.model === id) || row.variants[0]
  } catch { return row.variants[0] }
}

export function rememberVariant(profile, row, route, storage = globalThis.localStorage) {
  if (!row?.variants?.some(v => sameRoute(v, route))) return
  try {
    const key = preferenceKey(profile, row)
    if (sameRoute(row, route)) storage?.removeItem(key)
    else storage?.setItem(key, route.model)
  } catch { /* The confirmed session selection still works without storage. */ }
}

export function draftVariant(info, data, profile, storage = globalThis.localStorage) {
  if (!info?.model || !info.provider || !data?.models?.length) return null
  const row = modelFamilies(data.models).find(row => familyKey(row) === familyKey(info))
  const route = preferredVariant(profile, row, storage)
  if (!route || !available(route) || sameRoute(info, route)) return null
  // A stale default must not auto-fall back to a different route.
  if (info.model !== base(info) && !row.variants.some(v => sameRoute(info, v))) return null
  return routeOf(route)
}

export function contextOptions(s, model) {
  const family = familyFor(s, model)
  const variants = family?.variants || [model]
  const details = sameRoute(s.windowInfo, model) ? s.windowInfo : null
  const live = sameRoute(s.c.info, model) && s.c.info.usage?.context_max
  const maximum = details?.maximum || routeWindow(model) || (!details?.override && live) || 0
  const choices = variants.map((route, i) => {
    const window = sameRoute(route, model) ? maximum : routeWindow(route)
    const size = compactTokens(window)
    const locked = details?.reason && !details.editable && sameRoute(route, model)
    const label = locked ? compactTokens(live) || (details.reason.includes("precedence") ? "Profile limit" : "Auto") :
      !i ? (size ? "Max · " + size : "Max") : (size || "Standard")
    return { route, label, selected: sameRoute(model, route) && !details?.override }
  })
  if (details?.override) choices.push({ tokens: details.override, label: compactTokens(details.override), selected: true })
  if (details?.editable && !s.c.running) {
    const min = details.minimum
    for (const tokens of [64000, 128000, 200000, 256000, 512000, 1000000]) {
      if (tokens < min || tokens >= maximum || tokens === details.override ||
          variants.some(v => routeWindow(v) === tokens)) continue
      choices.push({ tokens, label: compactTokens(tokens) })
    }
    if (maximum > min) choices.push({ custom: true, label: "Custom…" })
  }
  return choices
}

export function contextControl(s, model) {
  if (!model || !available(model)) return ""
  const details = sameRoute(s.windowInfo, model) ? s.windowInfo : null
  const options = contextOptions(s, model)
  const current = options.find(option => option.selected) || options[0]
  const reason = s.c.running ? "Change context after this turn" :
    details?.reason || (details?.editable ? "Edit this model’s context window" : "Hermes manages this model’s window")
  const loading = !details && s.windowRequest && sameRoute(model, s.windowRequest)
  const disabled = s.c.running || options.length < 2 || loading
  const active = sameRoute(s.c.info, model) && s.c.info.usage
  const observed = active?.context_max
  const usage = Number.isSafeInteger(active?.context_used) && observed > 0
    ? '<small title="Last reported by Hermes">' + esc(compactTokens(active.context_used) || "0") + " / " + esc(compactTokens(observed)) + " used</small>" : ""
  return '<div class="contextRow row">' + icon("usage") + '<label for="contextWindow">Context</label>' + usage +
    '<span class="space"></span><div class="windowSelect" title="' + esc(reason) + '">' +
    esc(loading ? "Checking…" : current.label) + (disabled ? "" : mini()) +
    '<select id="contextWindow" aria-label="Context window"' + (disabled ? " disabled" : "") + ">" +
    options.map((item, i) => '<option value="' + i + '"' + (item.selected ? " selected" : "") + ">" +
      esc(item.label) + "</option>").join("") + "</select></div></div>"
}

export function contextDialog(s, route, details, tokens) {
  const maximum = details.maximum
  const custom = tokens == null
  const value = custom ? details.override || maximum : tokens
  const size = custom ? "" : tokens ? compactTokens(value) : "Max"
  const name = modelLabel(route.model)
  const provider = (route.provider_name || route.provider).replace(/ \(subscription\)$/i, "")
  return '<div class="contextDialog"><p title="' + esc(route.provider + " · " + route.model) +
    '"><strong>' + esc(name) + '</strong> · ' + esc(provider) + '</p>' +
    (custom ? '<label for="customWindow">Tokens</label><input id="customWindow" inputmode="numeric" autocomplete="off" ' +
      'value="' + value + '" aria-describedby="windowRange"><small id="windowRange">' +
      esc(details.minimum.toLocaleString("en-US")) + " – " + esc(maximum.toLocaleString("en-US")) + " tokens</small>"
      : '<p>' + (tokens ? "Set context to " : "Restore ") + '<strong>' + esc(size) + '</strong>' +
        (tokens ? " (" + value.toLocaleString("en-US") + " tokens)" : " using the provider’s limit") + ".</p>") +
    '<p>Applies to this model and its bots in the <strong>' + esc(s.profile) + '</strong> profile. ' +
    (s.c.id ? 'Hermes reports the new window after the next turn. ' : '') +
    'Other open chats may need to reload the model.</p>' +
    '<div class="row">' + btn("close", "Cancel", "soft end") + btn("applyContext", "Apply to profile", "primary") + "</div></div>"
}
