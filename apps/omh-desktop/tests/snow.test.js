import test from "node:test"
import assert from "node:assert/strict"
import { body } from "../ui/views.js"
import { conversation } from "../ui/state.js"
import { attachSnow, snowSpark, sendWave, syncPresence } from "../ui/snow.js"

test("fresh and resumed composers honor the particle setting", () => {
  const s = { connected: true, c: conversation(), profile: "personal", open: [], sessions: [] }
  assert.match(body(s), /class="snowfall" aria-hidden="true"/)
  s.c = conversation({ session_id: "x", history: [{ role: "user", content: "test" }] })
  assert.match(body(s), /class="snowfall"/)
  s.snow = false
  assert.doesNotMatch(body(s), /class="snowfall"/)
  s.snow = true
  assert.match(body(s), /class="snowfall"/)
})

function fixture(t) {
  const frames = new Map()
  const dots = []
  const motion = Object.assign(new EventTarget(), { matches: false })
  let now = 0
  let next = 0
  let report
  let focused = true
  t.mock.method(performance, "now", () => now)
  const ctx = {
    setTransform() {},
    clearRect(...rect) {
      assert.deepEqual(rect, [0, 34, 960, 32])
      dots.length = 0
    },
    beginPath() {},
    arc(x, y, radius) {
      dots.push({ x, y, radius, opacity: this.globalAlpha })
    },
    fill() {},
  }
  const canvas = { width: 0, height: 0, clientWidth: 960, clientHeight: 120, getContext: () => ctx }
  let slot = canvas
  globalThis.window = Object.assign(new EventTarget(), { devicePixelRatio: 3 })
  globalThis.document = Object.assign(new EventTarget(), {
    hidden: false,
    hasFocus: () => focused,
    querySelector: () => slot,
  })
  globalThis.matchMedia = () => motion
  globalThis.IntersectionObserver = class {
    constructor(fn) {
      report = (isIntersecting) => fn([{ isIntersecting }])
    }
    observe(el) {
      assert.equal(el, canvas)
    }
    disconnect() {
      report = null
    }
  }
  globalThis.requestAnimationFrame = (callback) => {
    frames.set(++next, callback)
    return next
  }
  globalThis.cancelAnimationFrame = (id) => frames.delete(id)
  function detach() {
    slot = null
    attachSnow()
    assert.equal(report, null)
    assert.equal(frames.size, 0)
  }
  t.after(detach)
  attachSnow(true, true)
  report(true)
  return {
    frames,
    dots,
    canvas,
    motion,
    detach,
    visible: (value) => report(value),
    focus(value) {
      focused = value
      window.dispatchEvent(new Event(value ? "focus" : "blur"))
    },
    render() {
      slot = { replaceWith: (node) => (slot = node) }
      attachSnow(true, true)
      assert.equal(slot, canvas)
    },
    advance(ms) {
      assert.equal(frames.size, 1)
      const [id, fn] = [...frames][0]
      frames.delete(id)
      now += ms
      fn(now)
    },
  }
}

const field = { value: "안녕하세요", selectionStart: 5 }

test("input and send briefly draw only small dots above the rim, with no idle frames", (t) => {
  const { frames, dots, canvas, advance, render } = fixture(t)
  render()
  assert.equal(frames.size, 0)
  assert.equal(canvas.width, 0)
  snowSpark(field)
  advance(16)
  assert.deepEqual([canvas.width, canvas.height], [1920, 240])
  assert.equal(dots.length, 2)
  const first = dots[0]
  render()
  advance(110)
  assert.ok(dots[0].y < first.y)
  assert.ok(dots[0].opacity < first.opacity)
  advance(400)
  assert.equal(frames.size, 0)
  assert.equal(canvas.width, 0)
  sendWave()
  advance(190)
  assert.equal(dots.length, 8)
  assert.ok(dots.every((p) => p.y > 34 && p.y < 66 && p.radius <= 1.2 && p.opacity < 0.8))
  advance(300)
  assert.equal(frames.size, 0)
  assert.equal(canvas.width, 0)
})

test("rapid typing shares a single bounded burst and detaching cancels it", (t) => {
  const { frames, dots, advance, detach } = fixture(t)
  for (let i = 0; i < 60; i++) snowSpark(field)
  sendWave()
  advance(16)
  assert.equal(dots.length, 16)
  detach()
  sendWave()
  assert.equal(frames.size, 0)
})

test("offscreen, hidden, unfocused and reduced-motion states stop particles without replaying", (t) => {
  const { frames, canvas, motion, visible, focus, advance } = fixture(t)
  for (const suspend of [
    (value) => visible(!value),
    (value) => focus(!value),
    (value) => {
      document.hidden = value
      document.dispatchEvent(new Event("visibilitychange"))
    },
    (value) => {
      motion.matches = value
      motion.dispatchEvent(new Event("change"))
    },
  ]) {
    snowSpark(field)
    advance(16)
    suspend(true)
    assert.equal(canvas.width, 0)
    assert.equal(frames.size, 0)
    snowSpark(field)
    sendWave()
    suspend(false)
    assert.equal(canvas.width, 0)
    assert.equal(frames.size, 0)
  }
})

test("work dust and decision cues follow the active tab, live workflow and window visibility", (t) => {
  const element = () => {
    const names = new Set()
    const styles = new Map()
    return {
      names, styles,
      classList: {
        toggle(name, active) { if (active) names.add(name); else names.delete(name) },
        remove(name) { names.delete(name) },
      },
      style: { setProperty: (key, value) => styles.set(key, value) },
    }
  }
  const host = element()
  let composer = element()
  const original = globalThis.document
  t.after(() => { globalThis.document = original })
  globalThis.document = Object.assign(new EventTarget(), {
    hidden: false,
    querySelector: key => ({ "#app": host, ".composer.winter": composer })[key],
  })
  let now = 10
  t.mock.method(performance, "now", () => now)
  const c = conversation({ session_id: "chat" })
  const s = { connected: true, c }
  syncPresence(s)
  assert.equal(composer.names.size, 0)
  assert.equal(host.names.size, 0)
  c.running = true
  syncPresence(s)
  assert.ok(composer.names.has("workingDust"))
  assert.equal(composer.styles.get("--dust-delay"), "-10ms")
  now = 4015
  composer = element()
  syncPresence(s)
  assert.equal(composer.styles.get("--dust-delay"), "-15ms")
  c.decisions.push({ kind: "clarify", request_id: "interview" })
  syncPresence(s)
  assert.ok(host.names.has("needsInput"))
  assert.equal(composer.names.size, 0)
  document.hidden = true
  document.dispatchEvent(new Event("visibilitychange"))
  assert.ok(host.names.has("presencePaused"))
  document.hidden = false
  document.dispatchEvent(new Event("visibilitychange"))
  assert.ok(!host.names.has("presencePaused"))
  s.c = conversation()
  syncPresence(s)
  assert.equal(host.names.size, 0)
  s.c = c
  s.snow = false
  c.decisions = [{ kind: "approval", request_id: "review" }]
  syncPresence(s)
  assert.ok(host.names.has("needsInput"))
  c.decisions = []
  syncPresence(s)
  assert.equal(host.names.size, 0)
  assert.equal(composer.names.size, 0)
  c.running = false
  s.snow = true
  for (const tasks of [
    { dag: { status: "running", nodes: [{ status: "running" }] } },
    { persistent: { status: "running" } },
  ]) {
    c.tasks = tasks
    syncPresence(s)
    assert.ok(composer.names.has("workingDust"))
  }
  c.tasks = {}
  c.activeAgents.add("child")
  syncPresence(s)
  assert.ok(composer.names.has("workingDust"))
  c.gap = true
  syncPresence(s)
  assert.equal(composer.names.size, 0)
  document.hidden = true
  document.dispatchEvent(new Event("visibilitychange"))
  assert.equal(host.names.size, 0)
})
