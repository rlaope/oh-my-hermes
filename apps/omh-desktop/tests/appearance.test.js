import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import test from "node:test"
import { setImmediate as settle, setTimeout as delay } from "node:timers/promises"
import { runInNewContext } from "node:vm"
import { appearanceValues, createAppearance, icons, maxTransparency, themes } from "../ui/appearance.js"
import { settingsPage } from "../ui/controls.js"

const source = name => readFileSync(new URL("../ui/" + name, import.meta.url), "utf8")
const key = "omh.desktop.appearance.v1"
const photo = "data:image/jpeg;base64,/9j/2Q=="

function setup({ initial, mac = true, respond, storage, ownerDocument } = {}) {
  const saved = new Map([[key, JSON.stringify(initial)]])
  const css = new Map(), calls = [], warnings = []
  const root = { ownerDocument, dataset: {}, style: {
    setProperty: (k,v) => css.set(k,v), removeProperty: k => css.delete(k),
  } }
  const system = { matches: false, addEventListener(name, cb) { this[name] = cb } }
  let redraws = 0
  const controller = createAppearance({
    storage: storage ?? {getItem: k => saved.get(k), setItem: (k,v) => saved.set(k,v)},
    root, mac, system, notify: message => warnings.push(message), redraw: () => redraws++,
    invoke(name, params) {
      calls.push([name, params])
      return respond ? respond(name, params) : {ok: true}
    },
  })
  return { ...controller, calls, css, warnings, root, system, redraws: () => redraws,
    stored: () => JSON.parse(saved.get(key)),
    page: () => settingsPage({appearance:controller.state, setupAvailable:mac, page:"appearance", offline:true}),
  }
}

test("invalid device settings fall back safely without accepting paths, CSS or unsupported choices", () => {
  const defaults = appearanceValues(null)
  assert.deepEqual(appearanceValues({theme:"__proto__", icon:"/tmp/image", tint:"url(https://invalid)",
    fit:"tile", position:"0% 0%", savedPhoto:"true", homeOnly:1, background:"url", blur:Infinity}), defaults)
  assert.equal(appearanceValues({strength:130}).strength, 100)
  assert.equal(appearanceValues({blur:-2}).blur, 0)
  const app = setup({ storage: { getItem: () => "{", setItem: () => { throw Error() } } })
  app.change("theme", "rose")
  app.change("theme", "graphite")
  assert.equal(app.root.dataset.palette, "graphite")
  assert.equal(app.warnings.length, 1)
  assert.deepEqual(app.calls, [])
})

test("prepaint and the live app agree on each saved palette and the system preference", () => {
  const boot = source("theme-boot.js")
  for (const theme of [...Object.keys(themes), "system"]) {
    for (const matches of [true,false]) {
      const root = {dataset:{}}
      runInNewContext(boot, { document:{documentElement:root}, matchMedia:() => ({matches}),
        localStorage:{getItem: k => k === key ? JSON.stringify({theme}) : null} })
      const app = setup({ initial:{theme} })
      app.system.matches = matches
      app.system.change()
      assert.equal(root.dataset.palette, app.state.resolved)
    }
  }
})

test("follow system and match theme are independent and a manual choice stops following", async () => {
  const app = setup()
  await app.change("system")
  await app.change("match")
  app.system.matches = true
  app.system.change()
  await settle()
  assert.equal(app.root.dataset.palette, "light")
  assert.equal(app.state.resolvedIcon, "pearl")
  await app.change("theme", "hermes")
  await app.change("icon", "glass")
  app.system.matches = false
  app.system.change()
  assert.equal(app.state.resolved, "hermes")
  await app.change("theme", "rose")
  assert.equal(app.state.resolvedIcon, "glass")
  assert.deepEqual(app.calls, ["pearl","amber","glass"].map(variant => ["desktop_icon",{variant}]))
  const restored = setup({ initial:app.stored() })
  assert.equal(restored.state.resolved, "rose")
  assert.equal(restored.calls[0][1].variant, "glass")
  await app.change("reset")
  assert.deepEqual(app.stored(), appearanceValues({}))
  assert.equal(app.calls.at(-1)[1].variant, "classic")
})

function animatedAppearance(initial) {
  const transitions = []
  const motion = Object.assign(new EventTarget(), { matches: false })
  const doc = Object.assign(new EventTarget(), {
    hidden: false,
    defaultView: { matchMedia: () => motion },
    startViewTransition(update) {
      let resolve, reject, finish, applied
      const ready = new Promise((yes, no) => { resolve = yes; reject = no })
      const finished = new Promise(done => { finish = done })
      const updateCallbackDone = new Promise(done => { applied = done })
      const transition = {
        ready, finished, updateCallbackDone, finish, skipped: false,
        snapshot() { update(); applied(); resolve() },
        skipTransition() { this.skipped = true; reject(Error("Skipped")); finish() },
      }
      transitions.push(transition)
      return transition
    },
  })
  return { ...setup({initial, ownerDocument:doc}), doc, motion, transitions }
}

test("only a changed palette shades the view, with the selected card as its origin", async () => {
  const app = animatedAppearance({theme:"light", icon:"match"})
  await app.change("theme", "light")
  await app.change("background", "dots")
  await app.change("theme", "unknown")
  assert.equal(app.transitions.length, 0)
  const card = { getBoundingClientRect: () => ({left:200, top:180, width:150, height:60}) }
  const changed = app.change("theme", "amethyst", card)
  const [transition] = app.transitions
  assert.equal(app.css.get("--shade-origin"), "275px 210px")
  assert.equal(app.root.dataset.palette, "light")
  assert.equal(app.stored().theme, "amethyst")
  assert.equal(app.state.resolvedIcon, "amethyst")
  transition.snapshot()
  await changed
  assert.equal(app.root.dataset.palette, "amethyst")
  assert.equal(app.root.dataset.wall, "dots")
  transition.finish()
  await settle()
  assert.equal(app.css.has("--shade-origin"), false)
  assert.equal(app.root.dataset.shading, undefined)
  const css = source("appearance.css")
  assert.match(css, /::view-transition-new\(root\)[^{]*\{\s*mask-image: radial-gradient\(circle farthest-corner at var\(--shade-origin,/)
  assert.match(css, /::view-transition\s*\{ pointer-events: none/)
})

test("late callbacks from interrupted transitions leave the newest palette in charge", async () => {
  const app = animatedAppearance()
  const first = app.change("theme", "light")
  const last = app.change("theme", "rose")
  const [early, late] = app.transitions
  assert.ok(early.skipped)
  early.snapshot()
  await first
  assert.equal(app.redraws(), 0)
  assert.equal(app.root.dataset.shading, "")
  late.snapshot()
  await last
  assert.equal(app.redraws(), 1)
  assert.equal(app.root.dataset.palette, "rose")
  assert.equal(app.stored().theme, "rose")
  const reset = app.change("reset")
  assert.ok(late.skipped)
  app.transitions[2].snapshot()
  app.transitions[2].finish()
  await reset
  assert.equal(app.root.dataset.palette, "dark")
})

test("system changes settle immediately when hidden or reduced motion interrupts a snapshot", async () => {
  for (const reason of ["hidden", "reduced"]) {
    const app = animatedAppearance({theme:"system"})
    app.system.matches = true
    app.system.change()
    assert.equal(app.css.has("--shade-origin"), false)
    if (reason === "hidden") {
      app.doc.hidden = true
      app.doc.dispatchEvent(new Event("visibilitychange"))
    } else {
      app.motion.matches = true
      app.motion.dispatchEvent(new Event("change"))
    }
    assert.ok(app.transitions[0].skipped)
    assert.equal(app.root.dataset.palette, "light")
    assert.equal(app.root.dataset.shading, undefined)
    await app.change("theme", "graphite")
    app.transitions[0].snapshot()
    assert.equal(app.transitions.length, 1)
    assert.equal(app.root.dataset.palette, "graphite")
    assert.equal(app.redraws(), 2)
  }
})

test("a WebView refusing a snapshot still paints the saved palette", async () => {
  const app = animatedAppearance()
  app.doc.startViewTransition = () => { throw Error("Unavailable") }
  await app.change("theme", "light")
  assert.equal(app.root.dataset.palette, "light")
  assert.equal(app.stored().theme, "light")
  assert.equal(app.root.dataset.shading, undefined)
})

test("fast Dock selections coalesce and a native failure restores the last working icon", async () => {
  let finish
  const app = setup({ respond: () => new Promise(resolve => { finish = resolve }) })
  const first = app.change("icon", "tide")
  app.change("icon", "wine")
  app.change("icon", "amber")
  finish({ok:true})
  await settle()
  assert.deepEqual(app.calls.map(([,p]) => p.variant), ["tide", "amber"])
  finish({ok:false})
  await first
  assert.equal(app.stored().icon, "tide")
  assert.equal(app.state.resolvedIcon, "tide")
  assert.equal(app.warnings.length, 1)
})

test("the offline settings tab offers complete palettes and native choices only on Mac", () => {
  const page = setup().page()
  assert.equal((page.match(/data-action="look-theme:/g) || []).length, 8)
  assert.equal((page.match(/data-action="look-icon:/g) || []).length, 8)
  assert.equal((page.match(/data-action="look-background:/g) || []).length, 6)
  for (const name of Object.keys(icons)) assert.match(source("assets/appearance/"+name+".svg"), /^<svg /)
  for (const [,icon] of Object.values(themes)) assert.ok(Object.hasOwn(icons, icon))
  const other = setup({mac:false,initial:{background:"photo", icon:"glass", transparency:10}})
  assert.doesNotMatch(other.page(), /look-icon:|look-photo:|look-background:photo|look-transparency/)
  other.adjust("transparency", 10)
  assert.equal(other.state.transparency, 0)
  assert.equal(other.root.dataset.wall, "plain")
  assert.deepEqual(other.calls, [])
})

test("window transparency is opt-in, bounded, independent of wallpaper and restored on launch", async () => {
  for (const transparency of [undefined, null, -1, "15", 1.5, maxTransparency + 1, 100]) {
    const app = setup({initial:{transparency}})
    assert.equal(app.state.transparency, 0)
    assert.deepEqual(app.calls, [])
  }
  const app = setup()
  assert.match(app.page(), /data-adjust="transparency".*min="0" max="15".*value="0"/)
  app.adjust("transparency", "100")
  app.persist()
  await settle()
  assert.deepEqual(app.calls, [["desktop_transparency", {transparency:15}]])
  assert.equal(app.css.get("--window-blend"), "1")
  assert.equal(app.root.dataset.translucent, "true")
  await app.change("background", "dots")
  app.adjust("strength", "80")
  app.persist()
  const restored = setup({initial:app.stored()})
  await settle()
  assert.deepEqual(restored.calls, app.calls)
  assert.equal(restored.css.get("--wall-strength"), "0.8")
  assert.match(restored.page(), /<output for="look-transparency">15%/)
  await restored.change("reset")
  assert.deepEqual(restored.calls.at(-1), ["desktop_transparency", {transparency:0}])
  assert.equal(restored.root.dataset.translucent, "false")
  assert.deepEqual(restored.stored(), appearanceValues({}))
})

test("native transparency coalesces a drag, rolls back failures and honors a reset mid-drag", async () => {
  let finish
  const app = setup({respond: () => new Promise(resolve => { finish = resolve })})
  for (const value of [3, 5, 9, 10]) app.adjust("transparency", value)
  assert.equal(app.redraws(), 0)
  assert.equal(app.calls.length, 1)
  finish({ok:true})
  await settle()
  assert.deepEqual(app.calls.map(([, p]) => p.transparency), [3, 10])
  finish({ok:false})
  await settle()
  assert.equal(app.stored().transparency, 3)
  assert.equal(app.css.get("--window-blend"), "0.2")
  assert.equal(app.warnings.length, 1)
  app.adjust("transparency", 14)
  await app.change("reset")
  finish({ok:true})
  await settle()
  assert.deepEqual(app.calls.at(-1), ["desktop_transparency", {transparency:0}])
  finish({ok:true})
  await settle()
  assert.equal(app.stored().transparency, 0)
})

test("the two preview modes follow chat wallpaper scope without changing the saved preferences", () => {
  const app = setup({initial:{background:"glow"}})
  assert.match(app.page(), /class="wall-layer wall-home"/)
  app.change("preview", "thread")
  assert.match(app.page(), /class="wall-layer wall-thread"/)
  assert.match(app.page(), /data-action="look-preview:thread"[^>]*aria-pressed="true"/)
  assert.deepEqual(app.stored(), {background:"glow"})
  app.change("homeOnly")
  assert.equal(app.root.dataset.wallScope, "new")
  assert.equal(Object.hasOwn(app.stored(), "preview"), false)
  app.change("preview", "new")
  assert.match(app.page(), /class="wall-layer wall-home"/)
})

test("dragging updates the preview without rendering, native calls or a write per input", async () => {
  const app = setup()
  await app.change("background", "solid")
  for (let i = 1; i <= 100; ++i) app.adjust("strength", i)
  app.adjust("tint", "#aa0115")
  app.adjust("blur", 100)
  assert.equal(app.css.get("--wall-strength"), "1")
  assert.equal(app.css.get("--wall-blur"), "32px")
  assert.equal(app.css.get("--wall-tint"), "#aa0115")
  assert.equal(app.redraws(), 1)
  assert.equal(app.stored().strength, 40)
  await delay(200)
  assert.equal(app.stored().strength, 100)
  assert.equal(app.stored().blur, 32)
  assert.deepEqual(app.calls, [])
})

test("a normalized photo is held outside markup and preferences until its saved copy is removed", async () => {
  const respond = (_,p) => ({ok:true, image:p.action === "clear" ? "" : photo})
  const app = setup({ respond })
  await app.change("background", "photo")
  await app.change("position","left")
  await app.change("fit","contain")
  await app.change("homeOnly")
  assert.equal(app.root.dataset.wallScope, "new")
  assert.equal(app.css.get("--wall-fit"), "contain")
  assert.equal(app.css.get("--wall-position"), "left")
  assert.match(app.css.get("--wall-photo"), /^url\("data:image\/jpeg/)
  assert.doesNotMatch(app.page() + JSON.stringify(app.stored()), /base64/)
  const restored = setup({ initial:app.stored(), respond })
  await settle()
  assert.deepEqual(restored.calls, [["desktop_wallpaper",{action:"load"}]])
  assert.equal(restored.root.dataset.wall, "photo")
  await restored.change("reset")
  assert.equal(restored.root.dataset.wall, "plain")
  assert.ok(restored.stored().savedPhoto)
  await restored.change("background", "photo")
  assert.equal(restored.calls.length, 1)
  await restored.change("photo", "clear")
  assert.equal(restored.css.has("--wall-photo"), false)
  assert.deepEqual(restored.stored(), appearanceValues({}))
})

test("cancellation, invalid image and a late reply preserve the selected style", async () => {
  let response = {cancelled:true}
  const app = setup({ initial:{background:"dots"}, respond: () => response })
  await app.change("photo", "pick")
  assert.deepEqual(app.warnings, [])
  response = {ok:true, image:"https://invalid.test/photo"}
  await app.change("photo","pick")
  assert.equal(app.warnings.length, 1)
  assert.equal(app.root.dataset.wall, "dots")
  let complete
  response = new Promise(resolve => {complete = resolve})
  const pending = app.change("photo","pick")
  await app.change("background", "glow")
  complete({ok:true,image:photo})
  await pending
  assert.equal(app.stored().background, "glow")
  assert.equal(app.css.has("--wall-photo"), false)
})

test("missing and damaged photos recover once, leaving a damaged copy removable", async () => {
  for (const missing of [false,true]) {
    const app = setup({ initial:{background:"photo",savedPhoto:true}, respond: () => {
      if (missing) return {ok:true,image:""}
      throw Error("Damaged image")
    } })
    await settle()
    assert.equal(app.stored().background, "plain")
    assert.equal(app.stored().savedPhoto, !missing)
    assert.equal(app.warnings.length, 1)
    const next = setup({initial:app.stored()})
    assert.deepEqual(next.calls, [])
    assert.equal(next.root.dataset.wall, "plain")
  }
})

function luminance(hex, opacity = 0, extreme = 0, ink = hex, boost = 0) {
  const linear = hex.slice(1).match(/../g).map((channel,i) => {
    const text = (1-boost) * parseInt(channel,16) + boost * parseInt(ink.slice(1+2*i,3+2*i),16)
    const c = ((1-opacity) * text + opacity * extreme) / 255
    return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4
  })
  return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]
}

test("text size defaults to 14px, clamps to 12..20px, syncs prepaint, and resets cleanly", async () => {
  const boot = source("theme-boot.js")
  const app = setup()
  assert.equal(app.state.fontSize, 14)
  assert.equal(app.css.get("--chat-font-size"), "14px")
  assert.match(app.page(), /data-adjust="fontSize".*min="12" max="20".*value="14"/)
  assert.match(app.page(), /data-action="look-fontSize:14"[^>]*aria-pressed="true"/)

  // Invalid inputs fall back to default 14px; out-of-range numeric values clamp.
  assert.equal(appearanceValues({ fontSize: null }).fontSize, 14)
  assert.equal(appearanceValues({ fontSize: "bad" }).fontSize, 14)
  assert.equal(appearanceValues({ fontSize: true }).fontSize, 14)
  assert.equal(appearanceValues({ fontSize: 6 }).fontSize, 12)
  assert.equal(appearanceValues({ fontSize: 42 }).fontSize, 20)

  await app.change("fontSize", 16)
  assert.equal(app.state.fontSize, 16)
  assert.equal(app.css.get("--chat-font-size"), "16px")
  assert.equal(app.stored().fontSize, 16)

  // Prepaint script agrees on saved fontSize and gracefully ignores invalid ones.
  const bootCss = new Map()
  const bootRoot = { dataset: {}, style: { setProperty: (k, v) => bootCss.set(k, v) } }
  runInNewContext(boot, {
    document: { documentElement: bootRoot },
    matchMedia: () => ({ matches: false }),
    localStorage: { getItem: k => k === key ? JSON.stringify({ theme: "dark", fontSize: 16 }) : null },
  })
  assert.equal(bootCss.get("--chat-font-size"), "16px")

  app.adjust("fontSize", "24")
  assert.equal(app.state.fontSize, 20)
  assert.equal(app.css.get("--chat-font-size"), "20px")

  await app.change("reset")
  assert.equal(app.state.fontSize, 14)
  assert.equal(app.css.get("--chat-font-size"), "14px")
})

test("all palettes keep readable text and controls on the main and secondary surfaces", () => {
  const css = source("themes.css")
  const look = source("appearance.css")
  const boost = Object.fromEntries([...look.matchAll(/--(body|dim|faint): color-mix\(.*?\* (\d+)%/g)]
    .map(([,name,percent]) => [name, Number(percent) / 100]))
  const attenuation = Number(look.match(/--thread-cap\) \* \(1 - var\(--window-blend, 0\) \* ([.\d]+)/)[1])
  for (const theme of Object.keys(themes)) {
    const block = css.split(`[data-palette="${theme}"] {`)[1].split("}")[0]
    const colors = Object.fromEntries([...block.matchAll(/--(\w+): (#[\da-f]{6});/g)].map(([,k,v]) => [k,v]))
    const cap = Number((block.match(/--thread-cap: ([.\d]+);/) || css.match(/--thread-cap: ([.\d]+);/))[1])
    assert.ok(cap > 0 && cap < 1)
    function check(text, bg, opacity = 0) {
      const [a,b] = [luminance(text), luminance(bg, opacity, theme === "light" ? 0 : 255)].sort((x,y) => x-y)
      assert.ok((b+.05)/(a+.05) >= 4.5, `${theme} ${text} on ${bg}`)
    }
    for (const fg of ["ink","body","dim","faint","pink","cyan","violet","green","amber","red"]) {
      for (const surface of ["bg","tile","side","pop"]) check(colors[fg], colors[surface])
      // White in dark mode or black in light mode at maximum photo intensity.
      check(colors[fg], colors.bg, cap)
    }
    for (const stop of block.match(/--brand: ([^;]+)/)[1].match(/#[\da-f]{6}/g)) check("#ffffff",stop)
    // Test opposite desktop extremes behind each glyph and its background,
    // combined with a full-strength white or black photo under conversations.
    const extreme = theme === "light" ? 0 : 255
    for (let level = 1; level <= maxTransparency; ++level) {
      const blend = level / maxTransparency, alpha = level / 100
      for (const fg of ["ink","body","dim","faint"]) {
        const text = luminance(colors[fg], alpha, 255-extreme, colors.ink, (boost[fg] || 0) * blend)
        for (const surface of ["bg","tile","side","pop"]) {
          const photo = surface === "bg" ? cap * (1 - attenuation * blend) : 0
          const bg = luminance(colors[surface], alpha + (1-alpha) * photo, extreme)
          const ratio = (Math.max(text,bg)+.05) / (Math.min(text,bg)+.05)
          assert.ok(ratio >= 4.5, `${theme} ${fg} on ${surface} at ${level}% transparency`)
        }
      }
    }
  }
})

test("UI zoom scales the app independently of text and restores across windows", async () => {
  const store = new Map(), handlers = {}
  const storage = {getItem: k => store.get(k), setItem: (k,v) => store.set(k,v)}
  const ownerDocument = {defaultView: {matchMedia: () => ({matches:true}), addEventListener(name, cb) { handlers[name] = cb }}}
  const app = setup({storage, mac:false})
  assert.equal(app.state.zoom, 100)
  assert.match(app.page(), /UI zoom/)
  for (const n of [80,90,100,110,125]) assert.ok(app.page().includes(`data-action="look-zoom:${n}"`))
  await app.change("fontSize", 18)
  await app.change("zoom", "110")
  assert.deepEqual(app.calls, [["desktop_zoom", {percent:110}]])
  assert.match(app.page(), /look-zoom:110"[^>]*aria-pressed="true"/)
  const peer = setup({storage, ownerDocument, mac:false})
  await settle()
  assert.deepEqual(peer.calls, app.calls)
  await app.change("zoom", "in")
  handlers.storage({key:"omh.desktop.zoom", newValue:"115"})
  await settle()
  assert.equal(peer.state.zoom, 115)
  assert.equal(peer.state.fontSize, 18)
  await peer.change("zoom", "out")
  assert.equal(peer.state.zoom, 110)
  await peer.change("zoom", "100")
  assert.equal(peer.state.fontSize, 18)
  await peer.change("zoom", 125)
  await peer.change("zoom", "in")
  assert.equal(peer.state.zoom, 125)
  await peer.change("zoom", 75)
  await peer.change("zoom", "out")
  assert.equal(peer.state.zoom, 75)
  await peer.change("reset")
  assert.equal(peer.state.zoom, 100)
  assert.equal(store.get("omh.desktop.zoom"), "100")
})
test("UI zoom rejects invalid storage, coalesces rapid steps and recovers on native failure", async () => {
  let resolve
  const saved = new Map([["omh.desktop.zoom", "999"]])
  const app = setup({mac:false, storage:{getItem:k => saved.get(k), setItem:(k,v) => saved.set(k,v)},
    respond: (_, {percent}) => {
      if (percent === 105) return new Promise(done => { resolve = done })
      if (percent === 120) throw Error("native failure")
    }})
  assert.equal(app.state.zoom, 100)
  const pending = app.change("zoom", "in")
  app.change("zoom", "in")
  app.change("zoom", "in")
  resolve()
  await pending
  assert.deepEqual(app.calls.map(([,p]) => p.percent), [105,115])
  await app.change("zoom", "in")
  assert.equal(app.state.zoom, 115)
  assert.equal(saved.get("omh.desktop.zoom"), "115")
  assert.match(app.warnings[0], /Could not change UI zoom/)
})
test("a failed final zoom saves the last successful step, never the rejected target", async () => {
  let finish
  const store = new Map()
  const storage = {getItem:k => store.get(k), setItem:(k,v) => store.set(k,v)}
  const app = setup({storage, respond: (_, {percent}) => {
    if (percent === 105) return new Promise(done => { finish = done })
    throw Error("rejected")
  }})
  const pending = app.change("zoom", "in")
  app.change("zoom", "in")
  finish()
  await pending
  assert.equal(app.state.zoom, 105)
  assert.equal(setup({storage}).state.zoom, 105)
})
