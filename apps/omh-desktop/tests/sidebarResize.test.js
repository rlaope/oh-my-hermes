import assert from "node:assert/strict"
import test from "node:test"
import { sidebarGrip, setupSidebarResize } from "../ui/sidebarResize.js"

function setup(saved, viewport = 1440) {
  const handlers = {}, frames = new Map(), writes = [], classes = new Set()
  const on = (name, listener) => { handlers[name] = listener }
  let grip, captured, fits = 0, sequence = 0, overview = false
  const view = {
    innerWidth: viewport, addEventListener: on,
    requestAnimationFrame(fn) { frames.set(sequence, fn); return sequence++ },
    cancelAnimationFrame(id) { frames.delete(id) },
  }
  const app = {
    ownerDocument: { defaultView: view, elementFromPoint: () => grip },
    addEventListener: on,
    classList: { add: name => classes.add(name), remove: name => classes.delete(name) },
    querySelector(selector) {
      if (selector === "#conversationSidebar > .sidebarGrip") return grip
      if (selector === ".deck > aside") return overview ? {} : null
      throw Error("Unexpected selector " + selector)
    },
    setPointerCapture(id) { captured = id },
    hasPointerCapture(id) { return captured === id },
    releasePointerCapture() { captured = null },
  }
  const storage = {
    getItem: () => saved,
    setItem: (key, value) => writes.push([key, value]),
    removeItem: key => writes.push([key, null]),
  }
  const sync = setupSidebarResize(app, storage, () => fits++)
  function replace(visible = true) {
    grip = visible ? {
      parentElement: { style: {} },
      focus() { this.focused = true },
      setAttribute(name, value) { this[name] = value },
    } : null
    sync()
  }
  replace()
  return {
    app, writes, storage, classes, frames, replace,
    get grip() { return grip },
    get width() { return grip.parentElement.style.width },
    get captured() { return captured },
    get fits() { return fits },
    resize(w) { view.innerWidth = w; handlers.resize() },
    overview(show) { overview = show; sync() },
    frame() { const pending = [...frames.values()]; frames.clear(); pending.forEach(fn => fn()) },
    emit(name, props = {}) {
      const event = {
        target: grip, isPrimary: true, pointerId: 1, button: 0, clientX: 254,
        preventDefault() { this.prevented = true }, stopPropagation() { this.stopped = true }, ...props,
      }
      handlers[name](event)
      return event
    },
  }
}

test("the vertical splitter follows the viewport without saving temporary limits", () => {
  assert.match(sidebarGrip, /role="separator".*tabindex="0".*aria-orientation="vertical"/)
  assert.match(sidebarGrip, /aria-controls="conversationSidebar"/)
  for (const invalid of [null, "", 0, -1, "320px", "310.5", "481", "NaN"]) {
    const h = setup(invalid, 1150)
    assert.equal(h.width, "224px")
    h.resize(1151)
    assert.equal(h.width, "254px")
  }
  const h = setup("470")
  assert.equal(h.width, "470px")
  h.resize(1200)
  h.overview(true)
  assert.equal(h.width, "405px")
  assert.equal(h.grip["aria-valuemax"], "405")
  h.overview(false)
  assert.equal(h.width, "470px")
  h.emit("pointerdown")
  h.resize(820)
  h.emit("pointerup")
  assert.equal(h.width, "300px")
  h.overview(true)
  assert.equal(h.width, "224px")
  h.emit("pointerdown")
  h.emit("pointerup")
  h.replace(false)
  h.resize(1440)
  h.replace()
  assert.equal(h.width, "470px")
  assert.deepEqual(h.writes, [])
})

test("capturing the app survives a replaced sidebar and coalesces drag events until release", () => {
  const h = setup()
  h.emit("pointerdown", { target: h.app })
  h.emit("pointerdown", { button: 2 })
  h.emit("pointerdown", { isPrimary: false })
  assert.equal(h.captured, undefined)
  assert.ok(h.emit("pointerdown").prevented)
  assert.equal(h.captured, 1)
  assert.equal(h.grip.focused, true)
  assert.ok(h.classes.has("resizingSidebar"))
  for (let x = 255; x <= 326; x++) h.emit("pointermove", { target: h.app, clientX: x })
  assert.equal(h.frames.size, 1)
  h.frame()
  assert.equal(h.fits, 1)
  assert.equal(h.width, "326px")
  assert.deepEqual(h.writes, [])
  h.replace()
  assert.equal(h.grip["aria-valuenow"], "326")
  h.emit("pointerup", { pointerId: 2 })
  assert.equal(h.captured, 1)
  h.emit("pointermove", { clientX: 337 })
  h.emit("pointerup", { target: h.app, clientX: 900 })
  assert.equal(h.width, "480px")
  assert.equal(h.frames.size, 0)
  assert.equal(h.captured, null)
  assert.equal(h.classes.size, 0)
  assert.deepEqual(h.writes, [["omh.desktop.sidebarWidth.v1", "480"]])
  h.emit("dblclick", { target: h.app })
  assert.equal(h.width, "254px")
  assert.equal(h.writes.at(-1)[1], null)
})

test("interrupted drags restore the previous size and discard pending animation frames", () => {
  for (const reason of ["pointercancel", "lostpointercapture", "blur", "keydown", "hide"]) {
    const h = setup("312")
    h.emit("pointerdown")
    h.emit("pointermove", { clientX: -100 })
    h.frame()
    assert.equal(h.width, "208px")
    h.emit("pointermove", { clientX: 408 })
    if (reason === "hide") { h.replace(false); h.replace() }
    else h.emit(reason, { key: "Escape" })
    assert.equal(h.frames.size, 0)
    assert.equal(h.captured, null)
    assert.equal(h.classes.size, 0)
    assert.equal(h.width, "312px")
    assert.deepEqual(h.writes, [])
  }
})

test("keyboard sizing stays on the separator and remains usable without persistent storage", () => {
  const h = setup("240", 950)
  for (const props of [{ target: h.app }, { metaKey: true }, { ctrlKey: true }, { isComposing: true }])
    assert.ok(!h.emit("keydown", { key: "ArrowLeft", ...props }).prevented)
  assert.equal(h.writes.length, 0)
  assert.ok(h.emit("keydown", { key: "ArrowLeft" }).stopped)
  assert.equal(h.grip["aria-valuetext"], "232 pixels")
  h.storage.setItem = h.storage.removeItem = () => { throw Error("Storage unavailable") }
  h.emit("keydown", { key: "ArrowRight", shiftKey: true })
  assert.equal(h.width, "264px")
  h.emit("keydown", { key: "Home" })
  assert.equal(h.width, "224px")
  h.resize(1400)
  assert.equal(h.width, "254px")
})
