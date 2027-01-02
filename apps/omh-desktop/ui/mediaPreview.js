import { projectArgs } from "./project.js"
import { rpc } from "./rpc.js"
import { closeViewer, viewImages } from "./imageViewer.js"
import { ic, icon } from "./art.js"

// Scope previews to the current conversation. Keep only downsampled stills
// between renders. Opening an original always rechecks its source.
let owner, workspace, observer, resize, videoObserver, videoDialog
const previews = new Map()
const videoCache = new Map()
const videoInflight = new Map()
let waiting = [], active = 0
const inflight = new Map()
const locations = new WeakMap()

const VIDEO_STREAM_URL = /^http:\/\/127\.0\.0\.1:\d+\/v\/[0-9a-f]{64}$/i

function formatSize(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return ""
  if (bytes < 1024) return bytes + " B"
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0) + " KB"
  return (bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0) + " MB"
}

export async function readVideo(c, ref) {
  if (!c?.id) throw Error("Open this conversation first.")
  const res = await rpc("media.video", { session_id: c.id, ref })
  if (typeof res?.src !== "string" || !VIDEO_STREAM_URL.test(res.src))
    throw Error("Unsupported video.")
  return { src: res.src, name: res.name || "", size: res.size || 0, mime: res.mime || "video/mp4" }
}

function cachedVideo(key) {
  const value = videoCache.get(key)
  if (typeof value !== "number") return value
  if (Date.now() < value) return null
  videoCache.delete(key)
  return undefined
}

function paintVideo(card, info) {
  const player = card.querySelector("video.chatVideo")
  const wait = card.querySelector(".videoWait")
  const sizeEl = card.querySelector(".videoSize")
  if (info?.src) {
    card.classList.remove("unavailable")
    card.classList.add("ready")
    if (player && player.getAttribute("src") !== info.src) player.src = info.src
    if (player) player.hidden = false
    if (wait) wait.hidden = true
    if (sizeEl) sizeEl.textContent = formatSize(info.size)
  } else {
    card.classList.add("unavailable")
    card.classList.remove("ready")
    if (player) player.hidden = true
    if (wait) {
      wait.hidden = false
      const status = wait.querySelector(".videoStatus")
      if (status) status.textContent = "Video unavailable · " + (card.dataset.name || "Video")
    }
  }
}

function loadVideoCard(card, c) {
  const ref = card.dataset.video
  if (!ref || !card.isConnected) return
  const key = "video:" + ref
  const cached = cachedVideo(key)
  if (cached !== undefined) {
    paintVideo(card, cached)
    return
  }
  if (videoInflight.has(key)) {
    videoInflight.get(key).push(card)
    return
  }
  const targets = [card]
  videoInflight.set(key, targets)
  const current = () => videoInflight.get(key) === targets
  readVideo(c, ref).catch(() => null).then(info => {
    if (!current()) return
    for (const target of targets) if (target.isConnected) paintVideo(target, info)
    videoInflight.delete(key)
    videoCache.set(key, info || Date.now() + 5000)
    while (videoCache.size > 32) videoCache.delete(videoCache.keys().next().value)
  })
}

function openVideoViewer(card, src) {
  if (videoDialog?.open) videoDialog.close()
  const inline = card.querySelector("video.chatVideo")
  const startTime = inline && Number.isFinite(inline.currentTime) ? inline.currentTime : 0
  if (inline && !inline.paused) inline.pause()
  const name = card.dataset.name || "Video"
  const dialog = document.createElement("dialog")
  videoDialog = dialog
  dialog.className = "imageViewer videoViewer"
  dialog.setAttribute("aria-label", "Video viewer")
  dialog.innerHTML = '<header class="row">' + icon("video") + '<strong class="clip space"></strong>' +
    ic("dismiss", "x", "Close · Esc") + '</header>' +
    '<div class="viewArea"><div class="viewStage videoModalStage">' +
    '<video controls autoplay playsinline preload="metadata"></video></div></div>'
  dialog.querySelector("strong").textContent = name
  const player = dialog.querySelector("video")
  player.src = src
  player.addEventListener("loadedmetadata", () => {
    if (startTime > 0 && Number.isFinite(player.duration) && startTime < player.duration) {
      player.currentTime = startTime
    }
  }, { once: true })
  dialog.addEventListener("click", event => {
    const target = event.target
    if (!(target instanceof HTMLElement || target instanceof SVGElement)) return
    if (target === dialog || target.classList.contains("videoModalStage") || target.closest('[data-action="dismiss"]')) {
      dialog.close()
    }
  })
  dialog.onclose = () => {
    const resumeAt = Number.isFinite(player.currentTime) ? player.currentTime : 0
    player.pause()
    player.removeAttribute("src")
    dialog.remove()
    if (videoDialog === dialog) videoDialog = null
    if (inline && inline.isConnected && resumeAt > 0) {
      try { inline.currentTime = resumeAt } catch { /* ignore */ }
    }
  }
  document.body.append(dialog)
  dialog.showModal()
  dialog.querySelector('[data-action="dismiss"]')?.focus({ preventScroll: true })
}

function cachedPreview(key) {
  const value = previews.get(key)
  if (typeof value !== "number") return value
  if (Date.now() < value) return ""
  previews.delete(key)
  return undefined
}

function selectionURL(bytes, path) {
  const mime = { png: "png", jpg: "jpeg", jpeg: "jpeg", gif: "gif", webp: "webp" }[path.split(".").pop().toLowerCase()]
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(Error("Unable to read this selection."))
    reader.onload = () => resolve(reader.result)
    reader.readAsDataURL(new Blob([bytes], { type: "image/" + mime }))
  })
}

export async function readPhoto(c, item, file, original = false) {
  const ref = item.ref
  let src
  if (item.selection) {
    if (!c.files.includes(ref)) throw Error("Attachment removed.")
    const bytes = await window.__TAURI__.core.invoke("selection_preview", { path: ref })
    if (!c.files.includes(ref)) throw Error("Attachment removed.")
    src = await selectionURL(bytes, ref)
  } else if (item.workspace && file?.path === ref) {
    const target = c.id ? { session_id: c.id } : projectArgs(c)
    src = original ? (await rpc("workspace.preview", { ...target, path: ref })).src : file.src
  } else {
    if (!c.id) throw Error("Open this conversation first.")
    src = (await rpc("media.read", { session_id: c.id, ref })).src
  }
  if (typeof src !== "string" || !/^data:image\/(?:png|jpeg|gif|webp);base64,/i.test(src))
    throw Error("Unsupported image.")
  return src
}

async function thumbnail(src) {
  const image = new Image()
  image.src = src
  await image.decode()
  const scale = Math.min(1, 640 / image.naturalWidth, 400 / image.naturalHeight)
  const canvas = document.createElement("canvas")
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale))
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale))
  const ctx = canvas.getContext("2d")
  ctx.imageSmoothingQuality = "high"
  ctx.drawImage(image, 0, 0, canvas.width, canvas.height)
  const thumb = canvas.toDataURL("image/png")
  canvas.width = canvas.height = 0
  if (thumb === "data:,") throw Error("Preview unavailable.")
  return thumb
}

function descriptor(node) {
  const { photo, name, selection } = node.dataset
  return { ref: photo, name, selection: !!selection, workspace: !!node.closest(".workspacePhoto") }
}
const keyOf = item => (item.selection ? "draft:" : item.workspace ? "workspace:" : "chat:") + item.ref

function paint(node, src) {
  const image = node.querySelector("img")
  const wait = node.querySelector(".photoWait")
  if (src) {
    node.classList.remove("unavailable")
    node.title = node.dataset.name
    image.src = src
    image.hidden = false
    wait.hidden = true
  } else {
    node.classList.add("unavailable")
    node.title = "Preview unavailable · " + node.dataset.name + " · Click to retry"
    wait.querySelector("span").hidden = false
  }
}

function pump() {
  while (active < 2 && waiting.length) {
    const job = waiting.shift()
    if (!job.node.isConnected || !job.node.getClientRects().length) continue
    const { item, node, c, file } = job
    const key = keyOf(item)
    const cached = cachedPreview(key)
    if (cached !== undefined) {
      paint(node, cached)
      continue
    }
    if (inflight.has(key)) {
      inflight.get(key).push(node)
      continue
    }
    const targets = [node]
    inflight.set(key, targets)
    const current = () => inflight.get(key) === targets
    active++
    readPhoto(c, item, file).then(src => current() ? thumbnail(src) : "").catch(() => "").then(src => {
      if (!current()) return
      for (const target of targets) if (target.isConnected) paint(target, src)
      inflight.delete(key)
      // A transient gateway/read/decode error must not poison this chat's cache.
      // Remounts retry after a short delay; continuous painting cannot hammer RPC.
      if (!item.selection || c.files.includes(item.ref)) previews.set(key, src || Date.now() + 5000)
      while (previews.size > 48) previews.delete(previews.keys().next().value)
    }).finally(() => { active--; pump() })
  }
}

function edges(rail) {
  const frame = rail.parentElement
  frame.classList.toggle("railBefore", rail.scrollLeft > 2)
  frame.classList.toggle("railAfter", rail.scrollWidth - rail.clientWidth - rail.scrollLeft > 2)
}

export function rememberMedia() {
  if (!owner) return
  const groups = new Map()
  for (const el of document.querySelectorAll("[data-gallery]")) {
    const rail = el.querySelector(".photoRail") || el
    groups.set(el.getAttribute("data-gallery"), { left: rail.scrollLeft, closed: el.matches("details:not([open])") })
  }
  if (groups.size) locations.set(owner, groups)
}

export function mountMedia(c, file = null) {
  // Every render remounts the photo tiles. Do not retain obsolete DOM trees.
  for (const targets of inflight.values()) targets.length = 0
  for (const targets of videoInflight.values()) targets.length = 0
  if (owner !== c) {
    previews.clear()
    inflight.clear()
    videoCache.clear()
    videoInflight.clear()
    closeViewer()
    if (videoDialog?.open) videoDialog.close()
    owner = c
  }
  observer?.disconnect()
  videoObserver?.disconnect()
  resize?.disconnect()
  observer = videoObserver = resize = undefined
  waiting = []
  // Opening the same path again can return different bytes. Drop its old
  // request too, so a late decode cannot overwrite the newer thumbnail.
  if (workspace !== file && workspace) {
    const key = "workspace:" + workspace.path
    inflight.delete(key)
    previews.delete(key)
  }
  workspace = file
  if (!c) return
  const removed = key => key.startsWith("draft:") && !c.files.includes(key.slice(6))
  for (const key of previews.keys()) if (removed(key)) previews.delete(key)
  for (const key of inflight.keys()) if (removed(key)) inflight.delete(key)
  const videoCards = Array.from(document.querySelectorAll("[data-video-gallery] .videoCard"))
    .filter(el => typeof el?.dataset?.video === "string" && el.dataset.video)
  if (videoCards.length) {
    videoObserver = new IntersectionObserver((entries, source) => {
      if (source !== videoObserver) return
      for (const entry of entries) {
        if (!entry.isIntersecting) continue
        source.unobserve(entry.target)
        loadVideoCard(entry.target, c)
      }
    }, { rootMargin: "200px" })
    for (const card of videoCards) {
      const cached = cachedVideo("video:" + card.dataset.video)
      if (cached !== undefined) paintVideo(card, cached)
      else videoObserver.observe(card)
    }
  }
  const groups = document.querySelectorAll("[data-gallery]")
  if (!groups.length) return
  observer = new IntersectionObserver((entries, source) => {
    if (source !== observer) return
    for (const entry of entries) {
      if (!entry.isIntersecting) continue
      const node = entry.target
      source.unobserve(node)
      const item = descriptor(node)
      waiting.push({ item, node, c, file: item.workspace ? file : null })
    }
    pump()
  }, { rootMargin: "140px" })
  resize = new ResizeObserver(entries => entries.forEach(entry => edges(entry.target)))
  for (const group of groups) {
    const saved = locations.get(c)?.get(group.getAttribute("data-gallery"))
    if (saved?.closed) group.removeAttribute("open")
    const rail = group.querySelector(".photoRail")
    if (saved) (rail || group).scrollLeft = saved.left
    if (rail) {
      rail.addEventListener("scroll", () => edges(rail), { passive: true })
      resize.observe(rail)
    }
    for (const tile of group.querySelectorAll(".photoTile")) {
      const key = keyOf(descriptor(tile))
      const cached = cachedPreview(key)
      if (cached !== undefined) paint(tile, cached)
      else observer.observe(tile)
    }
  }
}

export function videoAction(s, node, action) {
  const card = node.closest(".videoCard")
  if (!card || !s?.c) return
  const ref = card.dataset.video
  if (!ref) return
  if (action === "videoRetry") {
    videoCache.delete("video:" + ref)
    card.classList.remove("unavailable")
    const status = card.querySelector(".videoStatus")
    if (status) status.textContent = "Loading " + (card.dataset.name || "video") + "…"
    loadVideoCard(card, s.c)
    return
  }
  if (action === "videoExpand") {
    const cached = cachedVideo("video:" + ref)
    if (cached?.src) {
      openVideoViewer(card, cached.src)
      return
    }
    readVideo(s.c, ref).then(info => {
      videoCache.set("video:" + ref, info)
      if (card.isConnected) paintVideo(card, info)
      openVideoViewer(card, info.src)
    }).catch(() => {
      if (card.isConnected) paintVideo(card, null)
    })
  }
}

export function photoAction(s, node, action) {
  const group = node.closest("[data-gallery]")
  if (!group) return
  if (action === "photo") {
    const items = Array.from(group.querySelectorAll(".photoTile"), descriptor)
    const c = s.c
    const file = s.modal?.image
    viewImages(group.dataset.gallery, items, Number(node.dataset.index), item => readPhoto(c, item, file, true))
    if (node.classList.contains("unavailable")) {
      const item = descriptor(node)
      previews.delete(keyOf(item))
      waiting.push({ item, node, c, file })
      pump()
    }
    return
  }
  const rail = group.querySelector(".photoRail")
  rail.scrollBy({ left: (action === "photosBack" ? -1 : 1) * Math.max(150, rail.clientWidth * .8),
    behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" })
}
