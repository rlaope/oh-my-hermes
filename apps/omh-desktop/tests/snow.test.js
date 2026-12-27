import test from "node:test"
import assert from "node:assert/strict"
import { body } from "../ui/views.js"
import { conversation } from "../ui/state.js"
import { attachSnow, snowSpark, sendWave } from "../ui/snow.js"

test("snow follows the message box in fresh and resumed chats and the preference is reversible", () => {
  const s = { connected: true, c: conversation(), profile: "personal", open: [], sessions: [] }
  assert.match(body(s), /class="snowfall" aria-hidden="true"/)
  s.c = conversation({ session_id: "x", history: [{ role: "user", content: "test" }] })
  assert.match(body(s), /class="snowfall"/)
  s.snow = false
  assert.doesNotMatch(body(s), /class="snowfall"|composer winter/)
})

test("the OMH composer preserves frost, reuses its sprite cache and animates only the top strip", (t) => {
  const surfaces = [],
    timers = new Map()
  let timerId = 0
  let time = 0
  t.mock.method(performance, "now", () => time)
  const surface = () => {
    const clears = [],
      images = [],
      colors = [],
      lines = []
    const gradient = () => ({
      addColorStop(_offset, color) {
        colors.push(color)
      },
    })
    const ctx = new Proxy(
      {
        createRadialGradient: gradient,
        createLinearGradient: gradient,
        clearRect(...args) {
          clears.push(args)
        },
        drawImage(...args) {
          images.push(args)
        },
        lineTo(...args) {
          lines.push(args)
        },
      },
      { get: (obj, key) => obj[key] ?? (() => {}) },
    )
    return { width: 0, height: 0, clears, images, colors, lines, getContext: () => ctx }
  }
  const motion = Object.assign(new EventTarget(), { matches: false })
  const canvas = { ...surface(), clientWidth: 960, clientHeight: 120, parentElement: { clientHeight: 105 } }
  let slot = canvas
  globalThis.document = Object.assign(new EventTarget(), {
    hidden: false,
    hasFocus: () => true,
    querySelector: () => slot,
    createElement() {
      const s = surface()
      surfaces.push(s)
      return s
    },
  })
  globalThis.window = Object.assign(new EventTarget(), { devicePixelRatio: 2 })
  globalThis.matchMedia = () => motion
  t.mock.method(globalThis, "setTimeout", (fn) => {
    timers.set(++timerId, fn)
    return timerId
  })
  t.mock.method(globalThis, "clearTimeout", (id) => timers.delete(id))
  const tick = () => {
    assert.equal(timers.size, 1)
    const [id, fn] = [...timers][0]
    timers.delete(id)
    time += 34
    fn()
  }
  attachSnow()
  const cache = surfaces[0]
  assert.deepEqual([canvas.width, canvas.height, cache.width, cache.height], [1920, 240, 1920, 148])
  assert.equal(surfaces.length, 5)
  assert.equal(cache.images.length, 1)
  assert.ok(canvas.colors.some((c) => c.startsWith("rgba(196,50,128,")))
  assert.ok(canvas.lines.length > 100)
  canvas.clears.length = 0
  const initialGradients = canvas.colors.length
  tick()
  assert.equal(canvas.colors.length, initialGradients)
  slot = {
    replaceWith(el) {
      slot = el
    },
  }
  attachSnow(false, true)
  assert.equal(slot, canvas)
  snowSpark({ value: "안녕하세요", selectionStart: 5 })
  tick()
  assert.ok(canvas.colors.length > initialGradients)
  const typing = canvas.colors.length
  sendWave()
  tick()
  assert.ok(canvas.colors.length > typing)
  assert.equal(cache.images.length, 1)
  for (const clear of canvas.clears) assert.deepEqual(clear, [0, 0, 1920, 148])
  window.dispatchEvent(new Event("blur"))
  assert.equal(timers.size, 0)
  assert.equal(canvas.width, 1920)
  assert.equal(cache.width, 0)
  window.dispatchEvent(new Event("focus"))
  assert.equal(timers.size, 1)
  document.hidden = true
  document.dispatchEvent(new Event("visibilitychange"))
  assert.equal(timers.size, 0)
  assert.equal(canvas.width, 0)
  document.hidden = false
  motion.matches = true
  motion.dispatchEvent(new Event("change"))
  assert.equal(timers.size, 0)
  motion.matches = false
  motion.dispatchEvent(new Event("change"))
  assert.equal(timers.size, 1)
  slot = null
  attachSnow()
  assert.equal(timers.size, 0)
})
