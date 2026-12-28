import assert from "node:assert/strict"
import test from "node:test"
import { createModelCache } from "../ui/modelCache.js"

const options = model => ({ model, provider: "local", models: [{ model, efforts: ["low", "high"] }] })

function deferred() {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

test("drafts share a catalog, live handles never inherit draft or stored session options", async () => {
  const cache = createModelCache()
  const chat = { stored: "same" }
  const draft = options("base")
  const live = options("active")
  assert.equal(cache.peek(chat), null)
  await cache.load(chat, false, () => draft)
  assert.equal(await cache.load({}, false, assert.fail), draft)
  chat.id = "a"
  assert.equal(cache.peek(chat), null)
  await cache.load(chat, false, () => live)
  assert.equal(cache.peek({ id: "a" }), live)
  assert.equal(cache.peek({ id: "b", stored: "same" }), null)
  assert.equal(cache.peek({}), draft)
})

test("coalesced requests stay fresh from completion and expired rows remain visible while loading", async () => {
  let now = 0
  const cache = createModelCache(() => now)
  const chat = { id: "a" }
  const slow = deferred()
  const pending = cache.load(chat, false, () => slow.promise)
  assert.equal(cache.load(chat, false, assert.fail), pending)
  now += 90_000
  const first = options("first")
  slow.resolve(first)
  assert.equal(await pending, first)
  now += 59_999
  assert.equal(await cache.load(chat, false, assert.fail), first)
  now++
  const replacement = options("updated")
  const reload = cache.load(chat, false, () => replacement)
  assert.equal(cache.peek(chat), first)
  assert.equal(await reload, replacement)
  assert.equal(cache.peek(chat), replacement)
})

test("a refresh bypasses fresh data and a failed refresh preserves the last good rows for retry", async () => {
  const cache = createModelCache()
  const chat = { id: "a" }
  const first = options("first")
  await cache.load(chat, false, () => first)
  const slow = deferred()
  const refresh = cache.load(chat, true, () => slow.promise)
  assert.equal(cache.load(chat, true, assert.fail), refresh)
  assert.equal(cache.load(chat, false, assert.fail), refresh)
  assert.equal(cache.peek(chat), first)
  slow.reject(Error("offline"))
  await assert.rejects(refresh, /offline/)
  assert.equal(cache.peek(chat), first)
  const empty = { models: [] }
  assert.equal(await cache.load(chat, false, () => empty), empty)
  assert.equal(await cache.load(chat, false, assert.fail), empty)
})

test("a forced refresh behind an ordinary read cannot race the adapter's route list", async () => {
  const cache = createModelCache()
  const chat = { id: "a" }
  const old = deferred()
  const newer = deferred()
  const first = cache.load(chat, false, () => old.promise)
  let calls = 0
  const refresh = cache.load(chat, true, () => { calls++; return newer.promise })
  assert.equal(cache.load(chat, true, assert.fail), refresh)
  assert.equal(calls, 0)
  old.resolve(options("old"))
  await first
  assert.equal(cache.peek(chat), null)
  const current = options("new")
  newer.resolve(current)
  assert.equal(await refresh, current)
  assert.equal(calls, 1)
  assert.equal(cache.peek(chat), current)
})

test("reconnecting discards old completions and never sends queued refreshes into another profile", async () => {
  const cache = createModelCache()
  const chat = {}
  const pending = deferred()
  const stale = cache.load(chat, false, () => pending.promise)
  const refresh = cache.load(chat, true, assert.fail)
  cache.clear()
  assert.equal(cache.peek(chat), null)
  const expected = options("new profile")
  await cache.load(chat, false, () => expected)
  pending.resolve(options("old profile"))
  await stale
  await assert.rejects(refresh, /session changed/)
  assert.equal(cache.peek(chat), expected)
})

test("a draft acquiring a handle cannot send a queued draft refresh for the new session", async () => {
  const cache = createModelCache()
  const chat = {}
  const old = deferred()
  const first = cache.load(chat, false, () => old.promise)
  const queued = cache.load(chat, true, assert.fail)
  chat.id = "live"
  old.reject(Error("no catalog"))
  await assert.rejects(first, /no catalog/)
  await assert.rejects(queued, /session changed/)
  assert.equal(cache.peek(chat), null)
  await assert.rejects(cache.load(chat, false, () => { throw Error("retry") }), /retry/)
  const live = options("connected")
  assert.equal(await cache.load(chat, false, () => live), live)
})

test("old catalogs are bounded without dropping an active request", async () => {
  const cache = createModelCache()
  const slow = deferred()
  const first = cache.load({}, false, () => slow.promise)
  for (let i = 0; i < 30; i++) await cache.load({ id: String(i) }, false, () => options(i))
  assert.equal(cache.peek({ id: "0" }), null)
  assert.equal(cache.peek({ id: "29" }).model, 29)
  assert.equal(cache.load({}, false, assert.fail), first)
  slow.resolve(options("base"))
  await first
  assert.equal(cache.peek({}).model, "base")
})
