"""Exercise the Celestials scene with the real renderer and an instrumented Canvas 2D host."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "examples" / "desktop-plugins" / "omh-celestials"

HOST = r"""
const assert = require('node:assert/strict')
const LOGO_SRC = 'logo', INSCRIPTION_SRC = 'inscription'
const children = new Set(), frames = new Map(), listeners = new Set()
let logo, serial = 0, now = 0
const requestAnimationFrame = f => { frames.set(++serial, f); return serial }
const cancelAnimationFrame = id => frames.delete(id)
function advance(ms) {
  now += ms
  const callbacks = [...frames.values()]
  frames.clear()
  for (const f of callbacks) f(now)
  assert.ok(frames.size <= 1, 'duplicate animation clock')
}
function visibility(hidden) {
  document.hidden = hidden
  for (const f of listeners) f()
}
const window = { devicePixelRatio: 2 }
const root = { appendChild(el) { children.add(el) } }
class Image {
  style = {}
  setAttribute(key, value) { this[key] = value }
  set src(value) { if (value === LOGO_SRC) logo = this }
  remove() { children.delete(this) }
}

// Record only coordinates painted in the region clipped above the composer.
// The ocean reflection also clips, but its rectangle starts below the horizon.
class Canvas extends Image {
  points = []
  stack = []
  paints = 0
  getContext() { return this }
  save() { this.stack.push(this.clipped) }
  restore() { this.clipped = this.stack.pop() }
  beginPath() { this.area = null }
  rect(x, y, w, h) { this.area = { x, y, w, h } }
  clip() { this.clipped = this.area?.y === 0 ? this.area : null }
  clearRect() { this.points = []; this.paints++ }
  sample(x, y) {
    if (this.clipped) this.points.push({ x, y, edge: this.clipped.h })
  }
  moveTo(x, y) { this.sample(x, y) }
  arc(x, y) { this.sample(x, y) }
  fillRect(x, y) { this.sample(x, y) }
  createImageData(w, h) { return {data: new Uint8ClampedArray(4 * w * h)} }
  getImageData(...args) { return this.createImageData(args[2], args[3]) }
  createLinearGradient() { return this }
  createRadialGradient() { return this }
  drawImage(source) { assert.ok(!children.has(source), 'repainting a visible canvas') }
}
for (const method of ['addColorStop','translate','rotate','scale','lineTo','ellipse','quadraticCurveTo',
    'bezierCurveTo','setTransform','fill','stroke','putImageData','closePath','createPattern']) {
  Canvas.prototype[method] = function (...args) {
    if (args.some(a => typeof a === 'number' && !Number.isFinite(a))) assert.fail(method)
  }
}
const document = {
  hidden: false,
  createElement(type) { assert.equal(type, 'canvas'); return new Canvas() },
  addEventListener(name, f) { assert.equal(name, 'visibilitychange'); listeners.add(f) },
  removeEventListener(name, f) { assert.equal(name, 'visibilitychange'); listeners.delete(f) },
}
const bar = {left: 350, top: 425, width: 808, height: 110}
function mount(mode, reduced = false) {
  const sky = createSky(root, mode, reduced)
  sky.resize(1580, 900, bar)
  logo.onload?.()
  const layers = [...children]
  assert.ok(layers.every(el => el['aria-hidden'] === 'true' && /pointer-events:\s*none/.test(el.style.cssText)))
  const [base, dynamic] = layers.filter(el => el instanceof Canvas)
  const title = layers.find(el => el.className === 'omhc-wordmark')
  assert.ok(parseFloat(title.style.top) + parseFloat(title.style.height) < bar.top)
  assert.ok(base.width >= dynamic.width && dynamic.width > 0)
  return {sky, title, base, dynamic}
}
// Trace one frame at a time. Advance the scene's actual clock in bounded
// steps so the renderer never has to compensate for a multi-second pause.
function traceFrame(canvas) {
  const calls = {}
  for (const name of ['translate', 'lineTo', 'quadraticCurveTo', 'bezierCurveTo', 'ellipse', 'fillRect']) {
    const draw = canvas[name].bind(canvas)
    calls[name] = []
    canvas[name] = (...args) => { calls[name].push(args); draw(...args) }
  }
  return (ms = 32) => {
    const n = Math.ceil(ms / 60)
    for (let i = 0; i < n; i++) {
      for (const list of Object.values(calls)) list.length = 0
      advance(ms / n)
    }
    return calls
  }
}
function unmount(sky) {
  sky.destroy()
  assert.equal(frames.size, 0)
  assert.equal(listeners.size, 0)
  assert.equal(children.size, 0)
}
"""


class CelestialsTests(unittest.TestCase):
    def run_node(self, *args: str, script: str | None = None) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node is required to test the Desktop plugin")
        result = subprocess.run(
            [node, *args],
            cwd=ROOT,
            input=script,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def scene(self, exercise: str) -> None:
        source = "\n".join(
            (PLUGIN / "src" / f"{name}.js").read_text(encoding="utf-8")
            for name in (
                "fireworks", "shore", "olympus", "flight", "tide", "breeze", "citadel",
                "mediterranean", "landscape", "valley", "scene",
            )
        )
        self.run_node("-", script="\n".join((HOST, source, exercise)))

    def test_idle_fireworks_stay_distant_and_leave_the_sky_quiet(self):
        self.scene(r"""
for (const [mode, delay, u, v] of [[0, 1650, .12, .40], [1, 2300, .14, .39]]) {
  const {sky, dynamic} = mount(mode)
  const frame = traceFrame(dynamic)
  // Sample the small points of light in the sky, excluding the settled
  // particles just above the bar and all the reflections below the horizon.
  const embers = ms => frame(ms).fillRect.filter(([x, y, width, height]) =>
    y < 900 * .6 && width === height && !(x >= bar.left && x <= bar.left + bar.width && y >= bar.top - 16))
  frame() // The first animation callback establishes the time origin.
  assert.equal(embers(delay - 150).length, 0, 'burst appeared before its flight')
  const bloom = embers(600)
  const radii = bloom.map(([x, y]) => Math.hypot(x - 1580 * u, y - 900 * v))
  assert.ok(bloom.length > 12, 'no visible burst without pointer input')
  assert.ok(Math.max(...radii) > 15 && Math.max(...radii) < 900 * .08, 'oversized or misplaced shell')
  // A shell lasts well over half a second. Sample the whole quiet period.
  assert.equal(embers(1950).length, 0, 'the first shell did not fade')
  for (let i = 0; i < 15; i++) assert.equal(embers(500).length, 0, 'another shell arrived too soon')
  unmount(sky)

  const still = mount(mode, true)
  const before = still.dynamic.paints
  const hold = traceFrame(still.dynamic)
  hold(delay + 450)
  assert.equal(still.dynamic.paints, before, 'idle fireworks repainted a reduced-motion sky')
  assert.equal(frames.size, 0)
  unmount(still.sky)
}
""")

    def test_click_wings_stay_small_and_clear_of_composer(self):
        self.scene(r"""
for (const mode of [0, 2]) {
  const {sky, dynamic} = mount(mode)
  const frame = traceFrame(dynamic)
  const center = bar.left + bar.width / 2, bottom = bar.top + bar.height
  frame()
  sky.press(center, bottom + 60)
  assert.equal(frame(440).bezierCurveTo.length, 0, 'wings overlapped the composer')
  sky.press(center, bottom + 155)
  // Each side is drawn in mirrored local coordinates around the click.
  const open = frame(520)
  const span = Math.max(...open.bezierCurveTo.map(([, , , , x]) => Math.abs(x)))
  assert.ok(open.bezierCurveTo.length > 6, 'click did not open a wing pair')
  assert.ok(span > 18 && span <= 72, 'wing tips should stay close to the click')
  assert.equal(frame(1800).bezierCurveTo.length, 0, 'wing seal did not dissolve')
  unmount(sky)
}
""")

    def test_breeze_responds_locally_without_chasing_the_pointer(self):
        self.scene(r"""
const w = 1236, h = 840
function sampleAir(mode) {
  const breeze = createBreeze(mode, () => {})
  const canvas = new Canvas()
  let points
  canvas.arc = (x, y) => points.push([x, y])
  return {
    ...breeze,
    move: (x, y) => breeze.move(x, y, w, h),
    step() {
      points = []
      breeze.draw(canvas, 1 / 60, w, h)
      assert.equal(canvas.stack.length, 0)
      return points
    },
  }
}
for (const mode of [0, 1, 2]) {
  // Compare the same air mass in still air and after a single short sweep.
  const wind = sampleAir(mode), control = sampleAir(mode)
  const before = control.step()
  assert.deepEqual(wind.step(), before)
  const i = before.findIndex(([x, y]) => x > 180 && x < w - 360 && y > 80 && y < h / 2)
  assert.ok(i >= 0, 'expected an airborne particle away from the edges')
  const [x, y] = before[i]
  wind.move(x, y)
  wind.move(x, y)
  const idle = wind.step()
  assert.deepEqual(idle, control.step(), 'a stationary pointer pulled on the sky')
  assert.notDeepEqual(idle[i], before[i], 'ambient flow stopped without a moving pointer')
  wind.move(x + 320, y)
  assert.deepEqual(wind.step(), control.step(), 'teleporting swept the space between positions')
  wind.leave()
  wind.move(x - 40, y)
  wind.move(x + 40, y)
  wind.leave()
  const actual = wind.step(), expected = control.step()
  assert.equal(actual.length, expected.length, 'sweep spawned a new trail')
  const delta = actual[i][0] - expected[i][0]
  assert.ok(delta > 0, 'the air did not receive the horizontal impulse')
  let distant = 0
  for (let j = 0; j < expected.length; j++) {
    const [u, v] = expected[j]
    if (Math.hypot(u - x, v - y) > 150) {
      assert.deepEqual(actual[j], expected[j], 'the sweep disturbed a distant particle')
      distant++
    }
    if (mode === 1) assert.ok(v < h * 0.68, 'airborne motes crossed the horizon')
  }
  assert.ok(distant > 0)
  const next = wind.step()[i][0] - control.step()[i][0]
  assert.ok(next > delta && next < 2 * delta, 'momentum should continue and decay after release')
}
""")

    def test_wings_fade_and_typing_cancels_a_fresh_click(self):
        self.scene(r"""
for (const mode of [0, 2]) {
  const {sky, dynamic} = mount(mode)
  const frame = traceFrame(dynamic)
  frame()
  sky.press(700, 200)
  assert.ok(frame(150).bezierCurveTo.length > 6, 'wings did not open')
  assert.equal(frame(800).bezierCurveTo.length, 0, 'wings outlasted a short glint')
  sky.press(680, 210)
  assert.ok(frame(150).bezierCurveTo.length > 6)
  sky.input()
  assert.equal(frame(32).bezierCurveTo.length, 0, 'input left a wing animation running')
  unmount(sky)
}
""")

    def test_valley_geometry_contains_solid_landmarks_and_distinct_terrain(self):
        self.scene(r"""
const skylines = []
for (const mode of [0, 1, 2]) {
  const {land, town} = valleyGeometry(mode)
  for (const mesh of [land, town]) {
    assert.ok(mesh instanceof Float32Array)
    assert.equal(mesh.length % 21, 0, 'incomplete triangle in the seven-float vertex format')
    assert.ok(mesh.length > 0 && mesh.every(Number.isFinite))
  }
  let near = -Infinity, far = Infinity
  for (let i = 0; i < land.length; i += 7) {
    near = Math.max(near, land[i + 2])
    far = Math.min(far, land[i + 2])
  }
  assert.ok(near - far > 500, 'ridges collapsed onto one plane')
  // Inspect the geometry above the foundations. A cliff alone must not
  // satisfy the landmark check and a flat backdrop must not supply its depth.
  let top = 0, back = Infinity, front = -Infinity, lights = 0
  for (let i = 0; i < town.length; i += 7) {
    if (town[i + 1] < 40) continue
    top = Math.max(top, town[i + 1])
    back = Math.min(back, town[i + 2])
    front = Math.max(front, town[i + 2])
    if (town[i + 6] > 0) lights++
  }
  assert.ok(top > 60 && front - back > 20, 'missing architecture or depth')
  if (mode !== 2) assert.ok(lights > 0, 'missing lit windows in the night scene')
  skylines.push(top)
}
assert.equal(new Set(skylines).size, 3, 'all themes need distinct skylines')
""")

    def test_aegean_water_click_splashes_immediately_sky_click_dives_first(self):
        self.scene(r"""
const {sky, dynamic} = mount(1)
const frame = traceFrame(dynamic)
assert.equal(frame().ellipse.length, 0)
sky.press(1250, 755)
const spray = frame(90)
assert.ok(spray.ellipse.some(([x, y, rx, ry]) => x === 1250 && y === 755 && rx > ry))
assert.ok(spray.lineTo.some(([x, y]) => x > 1200 && y > 612 && y < 750), 'missing airborne drops')
sky.input()
assert.equal(frame().ellipse.length, 0)
sky.press(1200, 210)
const dive = frame(560)
assert.equal(dive.ellipse.length, 0, 'the sky click splashed before landing')
assert.ok(dive.translate.some(([x, y]) => x > 1230 && y > 410 && y < 612), 'no falling star')
assert.ok(frame(230).ellipse.some(([x, y]) => x > 1200 && y > 612))
assert.equal(frame(3300).ellipse.length, 0)
sky.press(1200, 210)
frame(280)
sky.input()
assert.equal(frame(600).ellipse.length, 0, 'cancelled dive still landed')
unmount(sky)
""")

    def test_generated_plugin_is_current(self):
        self.run_node(str(PLUGIN / "build.mjs"), "--check")

    def test_sweeping_dislodges_only_nearby_grains_and_they_return(self):
        self.scene(r"""
for (const mode of [0, 1, 2]) {
  const {sky, dynamic} = mount(mode)
  const inBrush = () => dynamic.points.filter(p => p.x > 625 && p.x < 685 && p.y > bar.top - 16)
  const quietSide = () => dynamic.points.filter(p => p.x > 975)
  const before = inBrush().length, untouched = quietSide()
  assert.ok(before > 4 && untouched.length > 4)
  sky.pointer(630, 230)
  advance(80)
  assert.equal(inBrush().length, before)
  sky.leave()
  sky.pointer(610, bar.top - 3)
  sky.pointer(700, bar.top - 3)
  advance(70)
  advance(70)
  assert.ok(dynamic.points.some(p => p.x > 560 && p.x < 780 && p.y < bar.top - 22), 'no airborne grains')
  sky.leave()
  for (let i = 0; i < 12; i++) advance(80)
  assert.equal(inBrush().length, 0, 'the brushed area should stay clear briefly')
  assert.deepEqual(quietSide(), untouched)
  for (let i = 0; i < 140; i++) advance(80)
  assert.equal(inBrush().length, before)
  unmount(sky)
}
""")

    def test_unavailable_webgl_context_preserves_the_interactive_canvas(self):
        self.scene(r"""
// Desktop may expose the interface while refusing a context under GPU pressure.
globalThis.WebGL2RenderingContext = class {}
const original = Canvas.prototype.getContext
let attempts = 0
Canvas.prototype.getContext = function (type, ...options) {
  if (type === 'webgl2') { attempts++; return null }
  return original.call(this, type, ...options)
}
const {sky, base, dynamic} = mount(0)
assert.ok(attempts > 0, 'no attempt to mount the 3D view')
assert.equal(children.size, 3, 'failed GPU canvas obscures the fallback')
assert.ok(base.width > 0 && dynamic.points.length > 0)
const frame = traceFrame(dynamic)
sky.press(700, 200)
assert.ok(frame(180).bezierCurveTo.length > 6, 'fallback ignored a background click')
unmount(sky)
""")

    def test_resize_tracks_composer_and_hidden_or_removed_surfaces_stop(self):
        self.scene(r"""
const pending = createSky(root, 0, false)
pending.resize(1580, 900, bar)
const lateLoad = logo.onload
unmount(pending)
lateLoad()
assert.equal(frames.size, 0)
assert.equal(children.size, 0)
const {sky, base, dynamic, title} = mount(1)
const initialWidth = base.width, initialTitle = parseFloat(title.style.width)
const next = {left: 100, width: 455, top: 231, height: 90}
sky.resize(640, 520, next)
assert.ok(base.width < initialWidth && parseFloat(title.style.width) < initialTitle)
assert.ok(dynamic.points.length > 10)
assert.ok(dynamic.points.every(p => p.edge === next.top && p.x >= next.left && p.x <= next.left + next.width))
const painted = dynamic.paints
sky.pointer(175, 235)
advance(17)
advance(17)
assert.equal(dynamic.paints, painted + 2)
visibility(true)
assert.equal(frames.size, 0)
visibility(false)
assert.equal(frames.size, 1)
sky.input()
sky.resize(640, 520, null)
assert.equal(dynamic.points.length, 0)
sky.resize(0, 0, null)
assert.equal(frames.size, 0)
sky.resize(640, 520, next)
assert.equal(frames.size, 1)
unmount(sky)
const previousLogo = logo
const preview = mount(2)
assert.equal(logo, previousLogo, 'a preview should reuse the decoded portrait')
assert.ok(preview.dynamic.paints > 0)
unmount(preview.sky)
""")

    def test_reduced_motion_paints_a_still_without_a_clock(self):
        self.scene(r"""
for (const mode of [0, 1, 2]) {
  const {sky, dynamic} = mount(mode, true)
  assert.ok(dynamic.points.length > 10)
  assert.equal(frames.size, 0, 'reduced motion scheduled an initial frame')
  const painted = dynamic.paints
  sky.pointer(600, bar.top)
  sky.press(300, 740)
  visibility(true)
  visibility(false)
  assert.equal(frames.size, 0, 'reduced motion resumed on visibility')
  advance(100)
  assert.equal(dynamic.paints, painted)
  assert.equal(frames.size, 0)
  unmount(sky)
}
""")

    def test_host_registration_follows_preview_and_reparented_composer(self):
        # Evaluate the unmodified ESM entry with only its two host imports supplied.
        # The scene tests above cover the renderer, so record just its lifetime here.
        exercise = r"""
import assert from 'node:assert/strict'
import { getEventListeners } from 'node:events'
import { readFileSync } from 'node:fs'
import { SourceTextModule, SyntheticModule } from 'node:vm'

const observers = new Set(), mounted = new Set(), motion = new EventTarget(), presses = []
const bounds = {clientWidth: 960, clientHeight: 700, prepend() {},
  getBoundingClientRect: () => ({left: 140, top: 30, width: 960, height: 700})}
const bar = {clientWidth: 620, getBoundingClientRect: () => ({left: 250, top: 350, width: 620, height: 72})}
const chat = Object.assign(new EventTarget(), {dataset: {chatLanding:'true'}, contains: () => true,
  hasAttribute: () => false, querySelector: () => bounds})
let floating = false, paint, effect, cleanup
// Node ignores a bare boolean on removal. Normalize the DOM capture shorthand.
class Dock extends EventTarget {
  removeEventListener(type, listener, options) {
    super.removeEventListener(type, listener, typeof options === 'boolean' ? {capture: options} : options)
  }
}
const dock = Object.assign(new Dock(), {
  closest: selector => selector === '[data-chat-surface]' ? (floating ? null : chat) : null,
  querySelector: () => bar,
})
const anchor = {closest: () => dock}
class Observer {
  constructor(run) { this.run = run }
  observe(target, options) {
    if (options?.attributeFilter?.includes('data-popped-out')) this.dock = target
    observers.add(this)
  }
  disconnect() { observers.delete(this) }
}
Object.assign(globalThis, {
  ResizeObserver: Observer, MutationObserver: Observer, matchMedia: () => motion,
  document: {createElement: () => ({dataset:{}, style:{}, setAttribute(){}, remove(){}})},
  cancelAnimationFrame() {},
  createSky(layer, mode) {
    assert.ok(!mounted.size, 'the old preview must be disposed first')
    mounted.add(mode)
    return {press: (x, y) => presses.push([x, y]), resize(w, h, rect) {
      assert.deepEqual(rect, {left:110, top:320, width:620, height:72})
    }, destroy() { mounted.delete(mode) }}
  }
})
const imports = {
  react: {
    createElement(type, props) {
      if (typeof type === 'function') return type()
      props.ref.current = anchor
    },
    useRef: current => ({current}), useEffect: fn => { effect = fn },
  },
  '@hermes/plugin-sdk': {THEMES_AREA: 'themes', COMPOSER_AREAS: {underside:'underside'}, useTheme: () => paint},
}
const entry = new SourceTextModule(readFileSync(process.argv[2], 'utf8'))
await entry.link(key => {
  const values = imports[key]
  return new SyntheticModule(Object.keys(values), function() {
    for (const [name, value] of Object.entries(values)) this.setExport(name, value)
  })
})
await entry.evaluate()
const items = []
entry.namespace.default.register({registerMany: contributions => items.push(...contributions)})
assert.deepEqual(items.filter(c => c.area === 'themes').map(c => c.data.name),
  ['omh-elysium', 'omh-aegean', 'omh-olympus'])
const slot = items.find(c => c.area === 'underside')
function preview(painted) {
  cleanup?.()
  paint = {themeName:'omh-elysium', theme:painted ? {name:painted} : undefined}
  effect = null
  slot.render()
  cleanup = effect?.()
}
function popout(value) {
  floating = value
  for (const observer of [...observers]) if (observer.dock === dock) observer.run()
}
function detached() {
  assert.equal(mounted.size, 0)
  assert.equal(getEventListeners(chat, 'pointermove').length, 0)
  assert.equal(getEventListeners(chat, 'pointerdown').length, 0)
  assert.equal(getEventListeners(dock, 'input').length, 0)
  assert.equal(getEventListeners(motion, 'change').length, 0)
}
preview()
assert.deepEqual([...mounted], [0])
function click(button, onControl) {
  chat.closest = () => onControl ? dock : null
  chat.dispatchEvent(Object.assign(new Event('pointerdown'), {button, clientX: 410, clientY: 110, isPrimary:true}))
}
click(0, true)
click(2, false)
click(0, false)
assert.deepEqual(presses, [[270, 80]], 'only primary background presses reach the local scene')
preview('omh-olympus-dark')
assert.deepEqual([...mounted], [2])
preview('another-theme-dark')
detached()
assert.equal(observers.size, 0)
preview('omh-aegean-light')
assert.deepEqual([...mounted], [1])
popout(true)
detached()
preview('omh-olympus-dark')
detached()
popout(false)
assert.deepEqual([...mounted], [2])
assert.equal(getEventListeners(chat, 'pointermove').length, 1)
cleanup()
detached()
assert.equal(observers.size, 0)
"""
        self.run_node(
            "--experimental-vm-modules", "--input-type=module", "-", str(PLUGIN / "src" / "host.js"), script=exercise
        )
