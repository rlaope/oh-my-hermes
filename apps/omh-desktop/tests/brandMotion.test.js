import test from "node:test"
import assert from "node:assert/strict"
import { followPointer, gazeOffset } from "../ui/gaze.js"
import { animateBrand } from "../ui/flight.js"
import { pigments } from "../ui/appearance.js"

function scene(t, querySelector) {
  const frames = new Map()
  const motion = Object.assign(new EventTarget(), { matches: false })
  let next = 0
  const globals = {
    document: Object.assign(new EventTarget(), { querySelector, documentElement: new EventTarget(), hidden: false }),
    window: new EventTarget(),
    matchMedia: () => motion,
    requestAnimationFrame(fn) { frames.set(++next, fn); return next },
    cancelAnimationFrame(id) { frames.delete(id) },
    HTMLCanvasElement: class {},
    HTMLElement: class {},
  }
  Object.assign(globalThis, globals)
  t.after(() => { for (const key in globals) delete globalThis[key] })
  return {
    motion, frames,
    advance(now) {
      assert.equal(frames.size, 1)
      const [[id, fn]] = frames
      frames.delete(id)
      fn(now)
    },
  }
}

test("gaze samples only the latest pointer per frame, follows replaced eyes and stops when hidden", t => {
  let reads = 0
  const makePair = () => ({
    isConnected: true,
    style: { setProperty(k, v) { this[k] = v }, removeProperty(k) { delete this[k] } },
    classList: { contains: () => false },
    getBoundingClientRect() {
      reads++
      return { left: 10, top: 10, width: 20, height: 20 }
    },
  })
  let pair = makePair()
  const { advance, motion, frames } = scene(t, () => pair)
  const move = (clientX, pointerType = "mouse") => document.dispatchEvent(
    Object.assign(new Event("pointermove"), { clientX, clientY: 20, pointerType }),
  )
  followPointer()
  move(100, "touch")
  assert.equal(frames.size, 0)
  for (let i = 0; i < 100; i++) move(-300)
  move(320)
  assert.equal(reads, 0)
  advance(16)
  assert.equal(reads, 1)
  const expected = gazeOffset(300, 0)[0] * (1 - Math.exp(-16 / 155))
  assert.equal(pair.style["--look-x"], expected.toFixed(2) + "px")
  pair.isConnected = false
  pair = makePair()
  advance(32)
  assert.ok(parseFloat(pair.style["--look-x"]) > expected)
  assert.equal(reads, 1)
  document.hidden = true
  document.dispatchEvent(new Event("visibilitychange"))
  move(340)
  assert.equal(frames.size, 0)
  assert.equal(pair.style["--look-x"], undefined)
  document.hidden = false
  move(600)
  motion.matches = true
  motion.dispatchEvent(new Event("change"))
  move(610)
  assert.equal(frames.size, 0)
  assert.equal(reads, 1)
})

test("idle stars preserve their eight-second cycle, read fresh colors and stop on reduced motion", t => {
  let canvas, logo, dots
  const { advance, motion, frames } = scene(t, selector => selector === ".logo" ? logo : canvas)
  t.mock.method(performance, "now", () => 0)
  const ctx = {
    setTransform() {},
    clearRect() { dots = [] },
    fillText(...args) { dots.push([...args, this.globalAlpha, this.fillStyle]) },
    fillRect(...args) { dots.push([...args, this.globalAlpha, this.fillStyle]) },
  }
  canvas = Object.assign(new HTMLCanvasElement(), { getContext: () => ctx })
  logo = Object.assign(new HTMLElement(), { style: { setProperty() {} } })
  animateBrand()
  advance(3000)
  const original = dots
  assert.equal(original.length, 1040)
  advance(11000)
  for (const [i, row] of dots.entries()) {
    row.forEach((value, k) => {
      if (typeof value === "number") assert.ok(Math.abs(value - original[i][k]) < 1e-9)
      else assert.equal(value, original[i][k])
    })
  }
  const saved = pigments[0]
  t.after(() => { pigments[0] = saved })
  pigments[0] = "#123456"
  advance(11034)
  assert.ok(dots.some(row => row.at(-1) === "#123456"))
  motion.matches = true
  motion.dispatchEvent(new Event("change"))
  assert.equal(dots.length, 1040)
  assert.equal(frames.size, 0)
  canvas = null
  animateBrand()
})
