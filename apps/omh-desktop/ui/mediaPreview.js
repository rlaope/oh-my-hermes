import { projectArgs } from "./project.js"
import { rpc } from "./rpc.js"
import { closeViewer, viewImages } from "./imageViewer.js"

// Scope previews to the current conversation. Keep only downsampled stills
// between renders. Opening an original always rechecks its source.
let owner, workspace, observer, resize
const previews = new Map()
let waiting = [], active = 0
const inflight = new Map()
const locations = new WeakMap()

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
  if (owner !== c) {
    previews.clear()
    inflight.clear()
    closeViewer()
    owner = c
  }
  observer?.disconnect()
  resize?.disconnect()
  observer = resize = undefined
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
