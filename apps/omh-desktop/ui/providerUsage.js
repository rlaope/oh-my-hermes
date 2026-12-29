import { btn, esc, ic, icon, spin } from "./art.js"
import { mark } from "./render.js"
import { modelLabel } from "./modelLabel.js"

const brands = new Map([
  ["nous", "Nous Portal"], ["openai-codex", "OpenAI Codex"], ["openai", "OpenAI"],
  ["claude-subscription-directsdk-experimental", "Claude subscription"], ["og", "OG"],
  ["anthropic", "Claude"], ["claude-code", "Claude Code"], ["openrouter", "OpenRouter"],
  ["google", "Google"], ["gemini", "Gemini"], ["deepseek", "DeepSeek"],
  ["github-copilot", "GitHub Copilot"], ["xai", "xAI"], ["unknown", "Unattributed"],
])
const brand = name => brands.get(name) || String(name).replace(/[-_]/g, " ").replace(/^\w/, c => c.toUpperCase())
const usd = new Intl.NumberFormat("en-US", {style:"currency", currency:"USD"})
const date = new Intl.DateTimeFormat("en-US", { month:"short", day:"numeric", hour:"numeric", minute:"2-digit" })
const number = new Intl.NumberFormat("en-US")
const money = n => n > 0 && n < .01 ? "<$0.01" : usd.format(n)
const instant = n => Number.isFinite(n) && n > 0 && n <= 8640000000000 ? date.format(n * 1000) : ""
const cost = row => [row?.actual_usd, row?.estimated_usd].filter(Number.isFinite)
const label = (a, multi) => {
  const name = brand(a.provider)
  const kind = a.kind === "subscription" && !name.endsWith("subscription") ? "Subscription" : a.kind === "api" ? "API" : ""
  return [name, multi ? a.label || "Account " + a.index : a.label, a.plan || (!multi && kind)].filter(Boolean).join(" · ")
}
const row = (title, value) => '<div class="usagePair"><span>' + esc(title) + '</span><b>' + esc(value) + '</b></div>'
const hint = text => '<div class="usageHint">' + esc(text) + '</div>'
const activeProvider = s => s.c.nextModel?.provider || s.c.info?.provider || s.defaults?.provider
const visible = s => s.page === "providerUsage" || s.modal?.accountPanel
const nextExpiry = (accounts, now) => {
  let next = Infinity
  for (const a of accounts) {
    for (const t of [a.expires_at, a.resets_at, a.renews_at, ...(a.windows || []).map(w => w.resets_at)]) {
      if (Number.isFinite(t) && t > now) next = Math.min(next, t)
    }
  }
  return next
}

// Expire readings on screen without polling providers or inferring a fresh allowance.
export function expireUsage(s, render, now = Date.now() / 1000) {
  if (!visible(s) || !(s.billing?.expires <= now)) return
  s.billing.expires = nextExpiry(s.billing.usage.accounts, now)
  s.billing.at = null
  render()
}

const pending = state => !!(state?.reading || state?.counting)

function windowRow(w) {
  if (!Number.isFinite(w.used_percent)) return row(w.label, "Unavailable")
  const left = Math.max(0, Math.min(100, 100 - w.used_percent))
  const reset = instant(w.resets_at)
  const percent = left > 0 && left < 1 ? "<1%" : left > 99 && left < 100 ? ">99%" : Math.round(left) + "%"
  return '<div class="usageWindow' + (left <= 10 ? ' low' : '') + '">' +
    row(w.label, percent + " left") + '<progress aria-label="' + esc(w.label + " remaining") +
    '" max="100" value="' + left + '"></progress>' + (reset ? hint("Resets " + reset) : "") + '</div>'
}

function allowance(a, now) {
  const elapsed = t => Number.isFinite(t) && t <= now
  const expired = elapsed(a.expires_at) || elapsed(a.renews_at)
  const windows = expired ? [] : (a.windows || []).filter(w => !elapsed(w.resets_at))
  const changed = expired || elapsed(a.resets_at) || windows.length < (a.windows?.length || 0)
  const credits = expired ? {} : a.credits || {}
  const remaining = [["Plan balance", credits.subscription_remaining_usd], ["Top-up credits", credits.topup_remaining_usd],
    ["Available credit", credits.total_spendable_usd]].filter(([,amount]) => Number.isFinite(amount))
  const last = a.state === "stale" && !expired
  const notice = changed ? "Last reading expired. Refresh to check again." : last ? "Last known · " + instant(a.as_of) :
    ({ limited: "Limit reached", paused: "Plan paused", pending: "Waiting for usage data",
      no_reading: "Limit data unavailable", unavailable: "Account unavailable" })[a.state]
  const reset = !elapsed(a.resets_at) && instant(a.resets_at), renew = !elapsed(a.renews_at) && instant(a.renews_at)
  const full = windows.some(w => w.scope === "account" && w.used_percent >= 100)
  const large = !full && windows.some(w => w.scope === "top_tier" && w.used_percent >= 100)
  let fallback = ""
  if (!changed && (full || large) && a.provider === "nous") {
    const models = large ? "Large models" : "Paid models"
    if (a.state === "ready" && a.credits_pay === true) fallback = models + " now use top-up credits."
    else if (a.credits_pay === false) fallback = models + " must wait for the limit to reset."
  }
  return (notice ? hint(notice) : "") +
    windows.map(windowRow).join("") + remaining.map(([title, value]) => row(title, money(value))).join("") +
    (!windows.length && !remaining.length && !notice ? hint("No limit reported by Hermes.") : "") +
    (reset && !windows.some(w => w.resets_at === a.resets_at) ? hint("Resets " + reset) : "") +
    (renew ? hint("Renews " + renew) : "") + (fallback ? hint(fallback) : "")
}

function controls(state) {
  return btn("refreshUsage", pending(state) ? spin : icon("refresh"), "icon", "Refresh usage", pending(state))
}

function choice(s, records) {
  const chosen = s.billing?.choice
  const selected = records.find(a => a === chosen || (a.slot && a.slot === chosen?.slot && a.provider === chosen.provider))
  const preferred = records.filter(a => a.provider === activeProvider(s))
  const measured = a => a.windows?.length || Object.values(a.credits || {}).some(Number.isFinite)
  const pick = rows => rows.find(a => a.active && (measured(a) || a.state === "limited")) ||
    rows.find(a => a.state === "ready" && measured(a)) || rows.find(measured)
  return selected || pick(preferred) || pick(records) || preferred[0] || records.find(a => a.active) || records[0]
}

export function usagePopup(s, now = Date.now() / 1000) {
  const b = s.billing
  const accounts = b?.usage?.accounts || []
  const a = choice(s, accounts)
  const name = item => label(item, accounts.some(other => other.provider === item.provider && other !== item))
  const picker = a && (accounts.length < 2 ? '<b class="clip">' + esc(name(a)) + '</b>' :
    '<select id="usageAccount" aria-label="Provider and account">' + accounts.map((item, index) =>
      '<option value="' + index + '"' + (item === a ? " selected" : "") + ">" + esc(name(item)) + '</option>').join("") + '</select>')
  const bill = a && b?.spend?.providers?.find(p => p.provider === a.provider)
  return '<div class="shade usageShade"><section role="dialog" aria-modal="true" aria-label="Usage and limits" class="dialog usagePopup scroll">' +
    '<div class="row usageSource">' + (a ? mark("", a.provider) + picker : '<b>Usage and limits</b>') +
    '<span class="space"></span>' + controls(b) + ic("providerUsage", "expand", "Usage details", "usageDetails") + ic("close", "x", "Close") + '</div>' +
    '<div class="usageReadout">' + (a ? allowance(a, now) :
      hint(b?.reading ? "Reading accounts…" : b?.usage?.available ? "No connected accounts found." : "Account data unavailable.")) +
    (bill && cost(bill).length ? '<div class="usageLocal">' +
      (Number.isFinite(bill.actual_usd) ? row("Recorded · all accounts", money(bill.actual_usd)) : "") +
      (Number.isFinite(bill.estimated_usd) ? row("Estimated · all accounts", money(bill.estimated_usd)) : "") +
      (b.spend.truncated || b.spend.stale ? hint("Partial records") : "") + '</div>'  : "") +
    (b?.readError ? hint("Couldn’t refresh limits.") : "") +
    '</div></section></div>'
}

function priceLine(p) {
  return (Number.isFinite(p.actual_usd) ? '<b>' + esc(money(p.actual_usd)) + '</b>' : "") +
    (Number.isFinite(p.estimated_usd) ? '<span>Est. ' + esc(money(p.estimated_usd)) + '</span>' : "") ||
    (p.included && !p.unpriced ? "Included" : "Unpriced")
}

function spendTable(report, loading) {
  const rows = report?.providers || []
  if (!rows.length) return hint(loading ? "Reading local records…" : report?.unavailable ?
    "Local cost records are unavailable." : "No cost records for this profile yet.")
  // Each cost row contributes at most one price. Never add a subscription balance to spend.
  const summary = (key, title) => {
    const amounts = rows.map(p => p[key]).filter(Number.isFinite)
    return amounts.length ? '<div><span>' + title + '</span><strong>' +
      esc(money(amounts.reduce((n, value) => n + value, 0))) + '</strong></div>' : ""
  }
  const unpriced = rows.reduce((sum, p) => sum + (p.unpriced || 0), 0)
  const totals = summary("actual_usd", "Recorded cost") + summary("estimated_usd", "Estimated cost")
  return (totals ? '<div class="usageTotals">' + totals + '</div>' : "") +
    hint("All accounts on this profile · USD. Estimates cover entries without a recorded charge. Provider invoices may differ.") +
    (unpriced ? hint(number.format(unpriced) + " unpriced " + (unpriced === 1 ? "entry" : "entries") + " excluded from totals.") : "") +
    (report.stale || report.truncated ? hint("Partial records. Totals may be incomplete.") : "") +
    '<div class="spendTable">' + rows.map((p,i) =>
      '<details data-row="spend-' + i + '"><summary>' + icon("right") + mark("", p.provider) +
      '<span class="space clip">' + esc(brand(p.provider)) + '</span>' +
      '<small>' + number.format(p.sessions) + (p.sessions === 1 ? ' session' : ' sessions') +
      '</small><span class="price">' + priceLine(p) + '</span></summary>' +
      p.models.map(model => '<div class="usageModel"><span class="space clip" title="' + esc(model.model) + '">' +
        esc(modelLabel(model.model) || model.model) + '</span><small>' + number.format(model.calls) +
        (model.calls === 1 ? ' call' : ' calls') + '</small><span class="price">' + priceLine(model) + '</span></div>').join("") +
      '</details>').join("") + '</div>'
}

export function providerUsagePage(s, now = Date.now() / 1000) {
  const b = s.billing
  const list = b?.usage?.accounts || []
  const groups = new Map()
  for (const a of list) {
    if (!groups.has(a.provider)) groups.set(a.provider, [])
    groups.get(a.provider).push(a)
  }
  const selected = choice(s, list)?.provider || activeProvider(s)
  const ordered = [...groups.entries()].sort(([x],[y]) => Number(y === selected) - Number(x === selected))
  const costs = s.usageView === "costs"
  const header = '<div class="generalPane scroll usagePage"><div class="row"><h2>Usage</h2><span class="space"></span>' +
    (b?.at && !b.readError ? hint("Checked " + instant(b.at / 1000)) : "") + controls(b) + '</div>' +
    '<div class="usageViews" role="group" aria-label="Usage view">' +
    btn("usageView:accounts", "Accounts and limits", "", "", false, !costs) +
    btn("usageView:costs", "API costs", "", "", false, costs) + '</div>'
  if (costs) return header + spendTable(b?.spend, b?.counting) + '</div>'
  return header +
    (b?.readError ? hint("Couldn’t refresh limits. Previous readings may be out of date.") : "") +
    (!list.length ? hint(b?.reading ? "Reading accounts…" : b?.usage?.available ? "No connected accounts found." : "Account data unavailable.") : "") +
    ordered.map(([provider, rows]) => '<section class="usageProvider"><div class="usageBrand">' + mark("", provider) +
      '<strong>' + esc(brand(provider)) + '</strong>' +
      (rows.length > 1 ? '<small>' + rows.length + ' accounts</small>' : "") + '</div><div class="usageAccounts">' +
      rows.map(a => '<div class="usageAccount"><div class="row">' +
        '<b class="clip">' + esc(a.label || (rows.length > 1 ? "Account " + a.index :
          a.kind === "api" ? "API" : a.kind === "subscription" && !brand(provider).endsWith("subscription") ? "Subscription" : "Account")) + '</b>' +
        (a.plan ? '<span class="clip">' + esc(a.plan) + '</span>' : "") +
        (a.active ? '<small class="usageActive">Current</small>' : "") +
        '</div>' + allowance(a, now) + '</div>').join("") + '</div></section>').join("") +
    (b?.usage?.truncated ? hint("Some accounts or limits were omitted.") : "") + '</div>'
}

// Cache only projected usage in the connected window. A profile switch or
// reconnect invalidates the entire snapshot, including a pending response.
export function loadUsage(s, {rpc, render, now = Date.now}, force = false) {
  const sid = s.c.id && !s.c.readOnly ? s.c.id : ""
  if (s.offline || !s.connected || s.restoring) return
  let b = s.billing
  if (!b || b.epoch !== s.epoch || b.sid !== sid) b = s.billing = {epoch:s.epoch, sid}
  const age = now() - b.at
  if (pending(b) || (!force && b.at && !b.readError && age >= 0 && age < 30000 && b.expires > now() / 1000)) return
  const current = () => s.billing === b && b.epoch === s.epoch
  const repaint = () => { if (current() && visible(s)) render() }
  b.reading = b.counting = true
  b.readError = false
  repaint()
  const finish = key => {
    if (!current()) return
    b[key] = false
    if (!pending(b)) b.at = now()
    repaint()
  }
  return Promise.all([
    rpc("providers.usage", { ...(sid && {session_id:sid}), refresh:true }).then(data => {
      if (!current()) return
      if (!data.available && b.usage?.available) b.readError = true
      else {
        const prior = b.choice
        b.choice = prior && data.accounts?.find(a => a.provider === prior.provider &&
          (a.slot ? a.slot === prior.slot : !prior.slot && data.accounts.filter(item => item.provider === a.provider).length === 1))
        b.usage = data
        b.expires = nextExpiry(data.accounts || [], now() / 1000)
      }
    }, () => { if (current()) b.readError = true }).finally(() => finish("reading")),
    rpc("providers.spend").then(data => { if (current()) b.spend = data },
      () => { if (current()) b.spend = {unavailable:true} }).finally(() => finish("counting")),
  ])
}
