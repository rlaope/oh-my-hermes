import test from "node:test"
import assert from "node:assert/strict"
import { createPictures } from "../ui/shopPictures.js"

// Just enough of a page: every canvas is in view as soon as it is observed.
function page(t) {
  const saved = ["document", "Image", "IntersectionObserver"].map((name) => [name, globalThis[name]])
  t.after(() => { for (const [name, value] of saved) value === undefined ? delete globalThis[name] : globalThis[name] = value })
  const context = { clearRect() {}, drawImage() {} }
  globalThis.document = { createElement: () => ({ getContext: () => context }) }
  globalThis.Image = class { async decode() { if (this.src === "data:broken") throw Error("broken") } }
  globalThis.IntersectionObserver = class {
    constructor(report) { this.report = report }
    observe(target) { this.report([{ isIntersecting: true, target }]) }
    unobserve() {}
    disconnect() {}
  }
  const canvases = ["app:gmail", "app:slack", "app:odd"].map((picture) => ({ dataset: { picture }, width: 1, height: 1,
    getContext: () => context, parentElement: { classList: { add() {} } } }))
  return { isConnected: true, querySelectorAll: () => canvases }
}
const soon = () => new Promise((done) => setTimeout(done, 50))

test("a picture that could not be reached is asked for again, one that is unusable is not", async (t) => {
  const root = page(t)
  const asked = []
  let up = false
  const pictures = createPictures(async (_, { ids }) => {
    asked.push(ids)
    return { images: up ? { gmail: "data:ok", slack: "data:ok", odd: "" } : { gmail: "data:ok", odd: "data:broken" } }
  })
  t.after(pictures.close)
  pictures.sync(root)
  await soon()
  assert.deepEqual([pictures.has("app:gmail"), pictures.missing("app:odd"), pictures.missing("app:slack")], [true, true, false])
  pictures.sync(root)
  await soon()
  assert.equal(asked.length, 1)
  up = true
  pictures.retry()
  await soon()
  assert.deepEqual(asked.at(-1), ["slack"])
  assert.equal(pictures.has("app:slack"), true)
  // A new list can name another address for a picture that had none.
  pictures.retry(true)
  await soon()
  assert.deepEqual(asked.at(-1), ["odd"])
})

test("coming back online asks again for everything that was lost", async (t) => {
  const root = page(t)
  const events = new EventTarget()
  for (const name of ["addEventListener", "removeEventListener"]) {
    const saved = globalThis[name]
    globalThis[name] = events[name].bind(events)
    t.after(() => { saved ? globalThis[name] = saved : delete globalThis[name] })
  }
  let calls = 0
  const pictures = createPictures(async () => { calls++; throw Error("offline") })
  pictures.sync(root)
  await soon()
  events.dispatchEvent(new Event("online"))
  await soon()
  assert.equal(calls, 2)
  pictures.close()
  events.dispatchEvent(new Event("online"))
  await soon()
  assert.equal(calls, 2)
})
