import test from "node:test"
import assert from "node:assert/strict"
import { setImmediate as settle } from "node:timers/promises"
import { mountMedia } from "../ui/mediaPreview.js"
import { pastedImages } from "../ui/uploads.js"

function install(t, globals) {
  for (const [key, value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, key)
    Object.defineProperty(globalThis, key, { value, configurable: true })
    t.after(() => previous ? Object.defineProperty(globalThis, key, previous) : delete globalThis[key])
  }
}

test("an oversized converted paste never enters the IPC buffer and releases its canvas", async t => {
  let copied = false
  const canvas = {
    getContext: () => ({ drawImage() {} }),
    toBlob: done => done({ size: 21 * 1024 * 1024, arrayBuffer() { copied = true } }),
  }
  install(t, {
    createImageBitmap: async () => ({ width: 4500, height: 4000, close() {} }),
    document: { createElement: () => canvas },
    window: { __TAURI__: { core: { invoke: () => "unexpected" } } },
  })
  await assert.rejects(pastedImages({ open: [] }, [{ type: "image/jpeg", size: 100 }]), /20 MiB/)
  assert.equal(copied, false)
  assert.equal(canvas.width, 0)
  assert.equal(canvas.height, 0)
})

test("closing a workspace preview drops its pending decode and never reuses stale thumbnails", async t => {
  const frames = []
  let intersection, tile
  const group = {
    getAttribute: () => "workspace", querySelector: () => null, querySelectorAll: () => [tile],
  }
  const open = src => {
    const img = {}
    tile = {
      isConnected: true, dataset: { photo: "diagram.png", name: "Diagram" },
      getClientRects: () => [1], closest: () => group, classList: { remove() {} },
      querySelector: key => key === "img" ? img : {},
    }
    mountMedia(chat, { path: "diagram.png", src: "data:image/png;base64," + src })
    intersection.show(tile)
    return img
  }
  const chat = { id: "live", files: [] }
  install(t, {
    document: {
      querySelectorAll: () => tile ? [group] : [],
      createElement: () => ({
        getContext: () => ({ drawImage() {} }), toDataURL: () => frames.at(-1),
      }),
    },
    IntersectionObserver: class {
      constructor(cb) { this.cb = cb; intersection = this }
      show(target) { if (target === this.target) this.cb([{ target, isIntersecting: true }], this) }
      observe(target) { this.target = target }
      unobserve() {}
      disconnect() {}
    },
    ResizeObserver: class { disconnect() {} },
    Image: class { async decode() { frames.push(this.src) } },
  })
  t.after(() => mountMedia(null))
  open("old")
  tile.isConnected = false
  tile = null
  mountMedia(chat)
  await settle()
  assert.deepEqual(frames, [])
  const current = open("new")
  await settle()
  assert.equal(current.src, "data:image/png;base64,new")
})

test("a temporary thumbnail failure retries after cooldown without repeating every render", async t => {
  let intersection, tile, decodes = 0, time = 1000
  t.mock.method(Date, "now", () => time)
  const file = { path: "diagram.png", src: "data:image/png;base64,photo" }
  const chat = { id: "live", files: [] }
  const group = { getAttribute: () => "workspace", querySelector: () => null, querySelectorAll: () => [tile] }
  const open = () => {
    const img = {}, wait = { querySelector: () => ({ hidden: true }) }
    tile = {
      isConnected: true, dataset: { photo: file.path, name: "Diagram" },
      getClientRects: () => [1], closest: () => group,
      classList: { remove() {}, add() {} },
      querySelector: key => key === "img" ? img : wait,
    }
    mountMedia(chat, file)
    intersection.show(tile)
    return img
  }
  install(t, {
    document: {
      querySelectorAll: () => tile ? [group] : [],
      createElement: () => ({
        getContext: () => ({ drawImage() {} }), toDataURL: () => "data:image/png;base64,recovered",
      }),
    },
    IntersectionObserver: class {
      constructor(cb) { this.cb = cb; intersection = this }
      show(target) { if (target === this.target) this.cb([{ target, isIntersecting: true }], this) }
      observe(target) { this.target = target }
      unobserve() {}
      disconnect() {}
    },
    ResizeObserver: class { disconnect() {} },
    Image: class {
      async decode() { if (++decodes === 1) throw Error("Temporary decode failure") }
    },
  })
  t.after(() => mountMedia(null))
  const failed = open()
  await settle()
  assert.equal(failed.src, undefined)
  open()
  await settle()
  assert.equal(decodes, 1)
  time += 5001
  const recovered = open()
  await settle()
  assert.equal(decodes, 2)
  assert.equal(recovered.src, "data:image/png;base64,recovered")
  assert.equal(recovered.hidden, false)
})
