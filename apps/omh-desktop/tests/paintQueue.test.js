import test from "node:test"
import assert from "node:assert/strict"
import { paintQueue } from "../ui/paintQueue.js"

test("a busy gateway cannot postpone the first paint or lose a full refresh", () => {
  const callbacks = [], output = [], chat = {}
  const paint = paintQueue(() => output.push("full"), c => !!output.push(c),
    (flush, ms) => callbacks.push({flush, ms}))
  paint(chat)
  for (let i = 0; i < 1000; ++i) paint(i % 2 ? chat : null)
  assert.equal(callbacks.length, 1)
  assert.equal(callbacks[0].ms, 55)
  callbacks.shift().flush()
  assert.deepEqual(output, ["full"])
  paint()
  paint(chat)
  callbacks.shift().flush()
  assert.deepEqual(output, ["full", "full"])
  paint(chat)
  paint(chat)
  callbacks.shift().flush()
  assert.equal(output[2], chat)
})

test("a tab switch and a stream that ended before paint fall back to current state", () => {
  let paints = 0
  const frames = [], chat = {}
  const paint = paintQueue(() => paints++, () => false, fn => frames.push(fn))
  paint(chat)
  paint({})
  frames.shift()()
  paint(chat)
  frames.shift()()
  assert.equal(paints, 2)
})
