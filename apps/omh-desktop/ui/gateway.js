import { esc } from "./art.js"
import { restartBlock } from "./updates.js"
import { gatewayGraph, gatewayUsage } from "./gateway-insights.js"
import { restartTarget, restartReview, restartReason, restartAndVerify } from "./gateway-restart.js"
import { tabs, gatewayFrame, columns, filters, matching, rail, threadHeader, transcript, botHeader,
  sourceAddress, documentText, blank, waiting } from "./gateway-view.js"

let active = null
export const gatewayOpen = () => !!active
export const gatewayShortcut = name => active?.shortcut(name)

function replace(node, markup) {
  if (node.gatewayMarkup === markup) return
  const y = node.scrollTop
  const el = document.activeElement
  const restore = node.contains(el) && el.dataset.gw
  node.innerHTML = markup
  node.gatewayMarkup = markup
  if (restore) {
    const match = [...node.querySelectorAll("[data-gw]")].find(b =>
      b.dataset.gw === el.dataset.gw && b.dataset.key === el.dataset.key)
    match?.focus({preventScroll:true})
  }
  node.scrollTop = y
}

export function mergePage(history, page, older) {
  if (!history) return page
  const seen = new Set(page.messages.map(m => m.id))
  const kept = history.messages.filter(m => !seen.has(m.id))
  if (older) return {...page, messages: [...page.messages, ...kept]}
  if (!page.before || !history.messages.some(m => seen.has(m.id))) return page
  return {...page, before: history.before, messages: [...kept, ...page.messages]}
}

export function openGateway(s, {rpc, invoke, notify, refresh, done}) {
  if (active) return
  const prev = document.activeElement
  const root = document.createElement("dialog")
  root.className = "gw"
  root.setAttribute("aria-label", "Local Hermes gateway")
  root.innerHTML = gatewayFrame()
  const $ = sel => root.querySelector(sel)
  const panel = $(".gw-panel")
  const g = { bots:[], threads:[], tab:"bots", botState:"", query:"", platform:"", profile:"", scope:"", model:"",
    cluster:"", bot:"", thread:"", file:"", limit:60, busy:false, revision:"", usage:null }
  let timer, fetching = false, again = false, failures = 0, detailId = 0, viewKey = "", detailKey = ""
  let lastList = 0
  let manual = false, usageAt = 0, documentAt = 0, historyAt = 0, issue = "", note = "", review, pending = false
  active = {shortcut}
  document.body.append(root)
  root.showModal()

  function shortcut(name) {
    if (review) {
      if (name === "closeTab") review.close()
      return
    }
    if (name === "closeTab" || name === "gateway") return root.close()
    if (name === "findMemory" || name === "search") {
      const find = $("#gw-find, #gw-model-find")
      find?.focus()
      find?.select()
    }
  }
  root.oncancel = e => {
    if (g.tab === "usage" && g.modelQuery) { e.preventDefault(); g.modelQuery = ""; filterModels() }
    else if (g.query || (g.tab === "bots" && g.botState)) { e.preventDefault(); clearSearch() }
  }
  root.onclose = () => {
    active = null
    clearTimeout(timer)
    detailId++
    document.removeEventListener("visibilitychange", wake)
    window.removeEventListener("focus", wake)
    window.removeEventListener("blur", pause)
    root.remove()
    if (!g.busy) void rpc("gateway.close").catch(() => {})
    done()
    if (prev?.isConnected) prev.focus({preventScroll:true})
  }
  function status() {
    const warnings = [issue, note]
    if (g.issues) warnings.push(`${g.issues} local archive(s) unavailable`)
    if (g.truncated) warnings.push("Showing the most recent local history")
    replace($(".gw-notices"), warnings.filter(Boolean).map(value => `<span>${esc(value)}</span>`).join(""))
    const live = root.open && !document.hidden && document.hasFocus()
    const state = failures ? "Retrying" : !live ? "Paused" : g.revision ? "Live" : "Reading"
    replace($(".gw-live"), `<i class="${state === "Live" ? "is-live" : ""}"></i>${state}`)
  }
  function pause() { clearTimeout(timer); status() }
  function wake() { if (root.open) void poll() }
  document.addEventListener("visibilitychange", wake)
  window.addEventListener("focus", wake)
  window.addEventListener("blur", pause)

  function draw() {
    if (!root.open) return
    status()
    for (const button of root.querySelectorAll("nav button"))
      button.setAttribute("aria-pressed", String(button.dataset.key === g.tab))
    if (!g.revision) {
      replace(panel, failures ? blank("Cannot read this machine. Refresh to try again.") : waiting("Reading local profiles"))
      return
    }
    const changed = viewKey !== g.tab
    if (changed) {
      viewKey = g.tab
      panel.scrollTop = 0
      detailKey = ""
      detailId++
      g.history = g.doc = null
      g.file = ""
      g.raw = false
      pending = false
    }
    if (g.tab === "graph") return replace(panel, gatewayGraph(g))
    if (g.tab === "usage") {
      replace(panel, gatewayUsage(g))
      filterModels()
      return
    }
    if (changed) {
      replace(panel, columns(g))
      $("#gw-find").value = g.query
    }
    replace($(".gw-filters"), filters(g))
    const rows = matching(g)
    const bot = g.tab === "bots"
    const current = (bot ? rows.find(b => b.name === g.bot) : rows.find(t => t.id === g.thread)) || rows[0]
    const key = bot ? current?.name : current?.id
    if (bot) g.bot = key || ""
    else g.thread = key || ""
    const moved = detailKey !== key
    if (moved) {
      detailKey = key
      g.file = ""
      g.raw = false
      g.history = g.doc = null
      detailId++
      pending = false
      $(".gw-reading").scrollTop = 0
      replace($(".gw-jump"), "")
    }
    lastList = Date.now()
    if (bot && current) g.limit = Math.max(g.limit, rows.indexOf(current) + 1)
    replace($(".gw-list"), rail(g, rows))
    if (bot && (changed || moved)) $('.gw-list [aria-pressed="true"]')?.scrollIntoView({block:"nearest"})
    if (!current) {
      replace($(".gw-heading"), "")
      return replace($(".gw-reading"), blank(bot ? "No matching profile" : "No conversations to show"))
    }
    if (bot) {
      if (g.file && !current.files.includes(g.file)) {
        detailId++
        g.file = ""
        g.doc = null
      }
      replace($(".gw-heading"), botHeader(g, current))
      replace($(".gw-reading"), documentText(g, current))
    } else {
      replace($(".gw-heading"), threadHeader(current))
      if (moved) replace($(".gw-reading"), transcript(g))
      if (!pending && (moved || g.history?.updated !== current.updated || g.history?.preview !== current.preview))
        void readThread()
    }
  }

  function jump() {
    const reading = $(".gw-reading")
    reading.scrollTop = reading.scrollHeight
    replace($(".gw-jump"), "")
  }
  async function readThread(older = false) {
    if (!g.thread || pending || (older && !g.history?.before)) return
    const row = g.threads.find(t => t.id === g.thread)
    if (!row) return
    const version = ++detailId
    pending = true
    try {
      const page = await rpc("gateway.history", {id: row.id, before: older ? g.history.before : null})
      if (version !== detailId) return
      const el = $(".gw-reading")
      const y = el.scrollTop, height = el.scrollHeight
      const bottom = !g.history || height - y - el.clientHeight < 60
      const was = g.history?.messages.at(-1)?.id
      g.history = {...mergePage(g.history, page, older), profile: row.profile, updated:row.updated, preview:row.preview}
      historyAt = Date.now()
      replace(el, transcript(g))
      if (older) el.scrollTop = y + el.scrollHeight - height
      else if (bottom) jump()
      else if (was !== g.history.messages.at(-1)?.id)
        replace($(".gw-jump"), '<button data-gw="jump">New messages ↓</button>')
    } catch (error) {
      if (version === detailId) {
        if (!g.history) replace($(".gw-reading"), blank(error.message))
        else { note = error.message; status() }
      }
    } finally { if (version === detailId) pending = false }
  }
  async function readFile(name) {
    const version = ++detailId
    if (g.file !== name) {
      g.file = name
      g.doc = null
      draw()
      $(".gw-reading").scrollTop = 0
    }
    documentAt = Date.now()
    try {
      const data = await rpc("gateway.document", {profile:g.bot, name})
      if (version !== detailId) return
      if (g.doc?.text === data.text && g.doc?.truncated === data.truncated) return
      g.doc = data
      draw()
    } catch (error) {
      if (version === detailId) {
        g.doc = null
        replace($(".gw-reading"), blank(error.message))
      }
    }
  }

  function accept(data) {
    if (!data.unchanged) {
      Object.assign(g, data)
      if (g.scope && !g.bots.some(b => b.name === g.scope)) g.scope = ""
    }
    failures = 0
    issue = ""
    draw()
  }

  async function poll(force = false) {
    clearTimeout(timer)
    if (!root.open || g.busy) return
    if (!force && (document.hidden || !document.hasFocus())) return pause()
    if (fetching) { again = true; manual ||= force; return }
    fetching = true
    try {
      const data = await rpc("gateway.snapshot", {revision:g.revision, refresh:force})
      if (!root.open || g.busy) return
      const update = force || !data.unchanged
      if (g.tab === "conversations" && !update && $(".gw-list") && Date.now() - lastList > 60000) {
        replace($(".gw-list"), rail(g, matching(g)))
        lastList = Date.now()
      }
      if (update) accept(data)
      else { failures = 0; issue = ""; status() }
      if (g.tab === "usage" && (update || Date.now() - usageAt > 9000)) {
        const result = await rpc("gateway.usage")
        if (root.open && g.tab === "usage") {
          g.usage = result
          usageAt = Date.now()
          draw()
        }
      } else if (g.tab === "bots" && g.file && (force || Date.now() - documentAt > 10000)) {
        await readFile(g.file)
      } else if (g.tab === "conversations" && g.thread && (force || Date.now() - historyAt > 15000)) {
        await readThread()
      }
    } catch {
      if (!root.open) return
      failures++
      issue = "Local refresh failed. Retrying…"
      draw()
    } finally {
      fetching = false
      if (root.open && !g.busy) {
        const delay = again ? 0 : Math.min(30000, 2500 * 2 ** failures)
        const retry = manual
        again = manual = false
        timer = setTimeout(() => poll(retry), delay)
      }
    }
  }

  function filterModels() {
    const input = $("#gw-model-find")
    if (!input) return
    if (input.value !== (g.modelQuery || "")) input.value = g.modelQuery || ""
    const term = input.value.toLowerCase().trim()
    const entries = [...panel.querySelectorAll(".gwi-model")]
    for (const row of entries) {
      const name = row.querySelector(".gwi-name")
      row.hidden = !(name.textContent + " " + name.title).toLowerCase().includes(term)
    }
    $(".gwi-none").hidden = entries.some(el => !el.hidden)
  }
  function switchTab(tab) {
    if (!Object.hasOwn(tabs, tab)) return
    if (g.tab !== tab) {
      g.query = g.botState = ""
      g.limit = 60
      g.tab = tab
    }
    draw()
    if (tab === "usage") wake()
  }
  function clearSearch() {
    g.query = g.botState = g.profile = g.platform = ""
    if ($("#gw-find")) $("#gw-find").value = ""
    refreshResults()
  }
  function refreshResults() {
    g.limit = 60
    draw()
    $(".gw-list").scrollTop = 0
    $('.gw-list [aria-pressed="true"]')?.scrollIntoView({block:"nearest"})
  }

  function reviewRestart(profile) {
    const target = restartTarget(g.bots, profile)
    if (!target || g.busy || review) return
    const block = restartReason(target, target) || restartBlock(s, "gateway")
    review = document.createElement("dialog")
    review.className = "gw-confirm"
    review.setAttribute("aria-label", "Confirm gateway restart")
    review.innerHTML = restartReview(target, block)
    root.append(review)
    review.onclose = () => { review.remove(); review = null }
    review.onclick = e => {
      const key = e.target.closest("button")?.dataset.gw
      if (!key) return
      e.stopPropagation()
      review.close()
      if (key === "confirm" && !block) void restart(target)
    }
    review.showModal()
  }
  async function restart(target) {
    if (g.busy) return
    g.busy = true
    clearTimeout(timer)
    note = "Checking live work…"
    draw()
    let owned = false
    try {
      await refresh()
      const report = await restartAndVerify(target, {
        read: () => rpc("gateway.status", {refresh:true}),
        block: () => !root.open ? "Restart cancelled." : restartBlock(s, "gateway"),
        invoke: (method, args) => {
          owned = s.gatewayRestarting = true
          return invoke(method,args)
        },
        progress: message => { note = message; if (root.open) status() },
      })
      const host = report.bots.find(b => b.name === target.name)
      note = `${target.name} restarted · PID ${host.pid} · ${target.names.length} profile${target.names.length === 1 ? "" : "s"} online`
      if (root.open) {
        g.bots = report.bots
        if (target.names.includes(s.profile)) void refresh().catch(() => {})
      }
    } catch (err) {
      note = err?.message || String(err)
    } finally {
      if (owned) s.gatewayRestarting = false
      g.busy = false
      if (root.open) { draw(); wake() }
      else {
        notify(note)
        if (!active) void rpc("gateway.close").catch(() => {})
      }
    }
  }
  root.onkeydown = e => {
    if (e.isComposing || review || e.metaKey || e.ctrlKey || e.altKey) return
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return
    if (e.target.id !== "gw-find" && !e.target.closest(".gw-list")) return
    const items = [...root.querySelectorAll(".gw-list [aria-pressed]")]
    if (!items.length) return
    e.preventDefault()
    const pos = items.findIndex(el => el.getAttribute("aria-pressed") === "true")
    const item = items[Math.max(0,Math.min(items.length-1,pos + (e.key === "ArrowDown" ? 1 : -1)))]
    item.click()
    $('.gw-list [aria-pressed="true"]')?.focus({preventScroll:true})
  }
  root.oninput = e => {
    if (e.target.id === "gw-model-find") {
      g.modelQuery = e.target.value
      return filterModels()
    }
    if (e.target.id !== "gw-find") return
    g.query = e.target.value
    refreshResults()
  }
  root.onchange = e => {
    const key = e.target.dataset.gw
    if (!["platform", "profile", "scope"].includes(key)) return
    g[key] = e.target.value
    g.model = g.cluster = ""
    g.limit = 60
    draw()
    if ($(".gw-list")) $(".gw-list").scrollTop = 0
  }
  root.onclick = async e => {
    const element = e.target.closest("button[data-gw]")
    if (!element || element.disabled || review) return
    const {gw, key = "", profile = ""} = element.dataset
    switch (gw) {
      case "close": return root.close()
      case "refresh": if (!g.busy) note = ""; return poll(true)
      case "tab": return switchTab(key)
      case "clear": return clearSearch()
      case "state":
        g.botState = key
        return refreshResults()
      case "bot": case "thread": {
        const tab = gw === "bot" ? "bots" : "conversations"
        if (tab !== g.tab) {
          g.platform = g.profile = ""
          g.query = ""
        }
        g[gw] = key
        switchTab(tab)
        const index = matching(g).findIndex(r => (gw === "bot" ? r.name : r.id) === key)
        if (index >= g.limit) { g.limit = index + 1; draw() }
        $('.gw-list [aria-pressed="true"]')?.scrollIntoView({block:"nearest"})
        return
      }
      case "usage": g.scope = key; g.model = g.modelQuery = ""; return switchTab("usage")
      case "model": case "cluster": g[gw] = g[gw] === key ? "" : key; return draw()
      case "filter":
        g.platform = key
        g.profile = profile
        return switchTab("conversations")
      case "older": return readThread(true)
      case "jump": return jump()
      case "more": g.limit += 60; return draw()
      case "raw": g.raw = !g.raw; return draw()
      case "files":
        detailId++
        g.file = ""
        g.raw = false
        g.doc = null
        draw()
        $(".gw-reading").scrollTop = 0
        $('.gw-library button')?.focus({preventScroll:true})
        return
      case "file": {
        const fromLibrary = !!element.closest(".gw-library")
        const reading = readFile(key)
        if (fromLibrary) $('.gw-docs [data-gw="file"][aria-pressed="true"]')?.focus({preventScroll:true})
        return reading
      }
      case "restart": return reviewRestart(key)
      case "source": {
        const url = sourceAddress(g.threads.find(t => t.id === key))
        if (!url) return
        try {
          const result = await invoke("desktop_open_link", {url, target:s.linkTarget === "aside" ? "aside" : "system"})
          if (!result?.ok) throw Error()
        } catch { note = "Could not open the original message."; status() }
      }
    }
  }
  draw()
  void poll(true)
}
