// Pictures arrive late, in small batches, and only for cards near the view.
// Each one is drawn once into a canvas: the screen's HTML stays small, and a
// repaint keeps the drawn element instead of loading the picture again.
import { rpc } from "./rpc.js"

const sizes = { app: [96, 96], owner: [96, 96], banner: [640, 320] }
const batches = { app: 24, owner: 24, banner: 4 }

export function createPictures(send = rpc, changed = () => {}) {
  const ready = new Map()
  // `missing` answered with no usable picture. `later` could not be reached.
  const missing = new Set()
  const later = new Set()
  const asked = new Set()
  const waiting = { app: [], owner: [], banner: [] }
  const drawn = new WeakMap()
  let watched = new WeakMap()
  let timer = null
  let busy = 0
  let observer = null
  let root = null
  let closed = false

  function draw(canvas) {
    const key = canvas.dataset.picture
    const picture = ready.get(key)
    if (drawn.get(canvas) === key || (!picture && !drawn.has(canvas))) return
    // A repaint can hand this element to another card.
    const context = canvas.getContext("2d")
    context.clearRect(0, 0, canvas.width, canvas.height)
    drawn.delete(canvas)
    if (!picture) return
    context.drawImage(picture, 0, 0, canvas.width, canvas.height)
    drawn.set(canvas, key)
    canvas.parentElement.classList.add("ready")
  }

  // Keep only a canvas of the shown size. A catalog banner can be 2400 pixels wide.
  async function keep(key, kind, address) {
    const image = new Image()
    if (!address) throw new Error("No picture.")
    image.src = address
    await image.decode()
    const [width, height] = sizes[kind]
    const canvas = document.createElement("canvas")
    canvas.width = width
    canvas.height = height
    const from = [image.naturalWidth || width, image.naturalHeight || height]
    const scale = (kind === "banner" ? Math.max : Math.min)(width / from[0], height / from[1])
    const size = from.map((side) => side * scale)
    const context = canvas.getContext("2d")
    context.imageSmoothingQuality = "high"
    context.drawImage(image, (width - size[0]) / 2, (height - size[1]) / 2, ...size)
    ready.set(key, canvas)
  }

  async function load(kind, ids) {
    const before = missing.size
    busy++
    try {
      const answer = await send(kind === "app" ? "apps.images" : "plugins.images", kind === "app" ? { ids } : { kind, ids })
      await Promise.all(ids.map(async (id) => {
        const key = kind + ":" + id
        if (!(id in answer.images)) return later.add(key)
        try { await keep(key, kind, answer.images[id]) } catch { missing.add(key) }
      }))
    } catch {
      for (const id of ids) later.add(kind + ":" + id)
    } finally {
      busy--
    }
    if (closed) return
    for (const canvas of root?.querySelectorAll("canvas[data-picture]") || []) draw(canvas)
    if (missing.size > before) changed()
    flush()
  }

  function flush() {
    timer = null
    for (const kind of Object.keys(waiting))
      while (busy < 2 && waiting[kind].length) void load(kind, waiting[kind].splice(0, batches[kind]))
  }

  function ask(key) {
    if (asked.has(key)) return
    asked.add(key)
    const split = key.indexOf(":")
    waiting[key.slice(0, split)]?.push(key.slice(split + 1))
    timer ||= setTimeout(flush, 30)
  }

  function sync(container) {
    if (!container || typeof IntersectionObserver === "undefined") return
    if (root !== container) {
      observer?.disconnect()
      root = container
      observer = new IntersectionObserver((entries) => {
        for (const { isIntersecting, target } of entries) if (isIntersecting) ask(target.dataset.picture)
      }, { rootMargin: "240px" })
    }
    for (const canvas of container.querySelectorAll("canvas[data-picture]")) {
      draw(canvas)
      const key = canvas.dataset.picture
      if (ready.has(key) || watched.get(canvas) === key) continue
      // Observing again reports the current position, also for a reused element.
      observer.unobserve(canvas)
      observer.observe(canvas)
      watched.set(canvas, key)
    }
  }

  // Ask again for what could not be reached. A new list can also name another
  // address for a picture that had none, so `all` forgets those as well.
  function retry(all = false) {
    for (const set of all ? [later, missing] : [later]) {
      for (const key of set) asked.delete(key)
      set.clear()
    }
    watched = new WeakMap()
    if (root?.isConnected) sync(root)
  }
  const online = () => retry()
  globalThis.addEventListener?.("online", online)

  return {
    retry,
    has: (key) => ready.has(key),
    missing: (key) => missing.has(key),
    // Call after every paint. Canvases already known to the observer are left alone.
    sync,
    close() {
      closed = true
      globalThis.removeEventListener?.("online", online)
      clearTimeout(timer)
      observer?.disconnect()
    },
  }
}

export function picture(kind, id) {
  const [width, height] = sizes[kind]
  return '<canvas aria-hidden="true" data-picture="' + kind + ":" + id + '" width="' + width + '" height="' + height +
    '"></canvas>'
}
