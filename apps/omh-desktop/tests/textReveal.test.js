import assert from "node:assert/strict"
import test from "node:test"
import { createTextReveal, revealedText } from "../ui/textReveal.js"
import { conversation, observe } from "../ui/state.js"
import { transcript, markdown } from "../ui/render.js"

function harness(chat) {
  const frames = new Map(), paints = []
  let id = 0, time = 0, enabled = true, paused = false, settled = 0
  const reveal = createTextReveal({
    frame: fn => { frames.set(++id, fn); return id }, cancel: id => frames.delete(id), now: () => time,
    enabled: () => enabled, paused: () => paused,
    paint: (row, index, text) => paints.push({ row, index, text }), settled: () => settled++,
  })
  reveal.context(chat, 1)
  return {
    reveal, paints, frames,
    get settled() { return settled },
    enabled(value) { enabled = value }, paused(value) { paused = value },
    tick() {
      time += 1000 / 60
      const next = [...frames.values()]
      frames.clear()
      for (const fn of next) fn(time)
    },
    finish() { for (let n = 0; frames.size && n < 180; n++) this.tick(); assert.equal(frames.size, 0) },
    event(name, data) {
      const prior = chat.messages.at(-1), previous = prior?.text || ""
      assert.equal(observe(chat, name, data), true)
      const row = chat.messages.at(-1)
      if (["message.delta", "message.interim", "message.complete"].includes(name))
        reveal.observe(chat, row, chat.messages.length - 1, data.replay || data.replayed || chat.timingLive === false,
          row === prior ? previous : "")
      reveal.wake()
      return row
    },
  }
}

test("bulk Korean progress and final replies reveal while tool events and source text remain immediate", () => {
  const chat = conversation(), h = harness(chat)
  h.event("message.start", { turn_id: "one" })
  const text = "한국어로 진행하겠습니다. 먼저 저장소와 최신 파일을 확인하겠습니다. 👨‍👩‍👧‍👦 끝"
  const row = h.event("message.interim", { text, segment: 1 })
  assert.equal(row.text, text)
  assert.equal(revealedText(row), "")
  assert.match(transcript(chat), /revealAccessible/)
  assert.match(transcript(chat), /aria-hidden="true" inert><\/div>/)
  h.tick()
  assert.ok(revealedText(row).length > 0 && revealedText(row).length < text.length)
  h.event("tool.start", { name: "read_file", tool_call_id: "read", arguments: { path: "file.txt" } })
  assert.equal(chat.messages.at(-1).role, "tool")
  assert.match(transcript(chat), /class="toolStep live"/)
  const answer = h.event("message.complete", { text: "확인이 끝났습니다. 변경 내용을 순서대로 알려드리겠습니다.", turn_id: "one" })
  assert.equal(chat.running, false)
  assert.equal(revealedText(answer), "")
  h.finish()
  assert.equal(revealedText(row), null)
  assert.equal(revealedText(answer), null)
  assert.equal(row.text, text)
  assert.doesNotMatch(transcript(chat), /revealAccessible|data-reveal/)
  assert.ok(h.paints.length > 6)
})

test("combining Korean and ZWJ emoji deltas keep grapheme boundaries and seal the final cluster", () => {
  const chat = conversation(), h = harness(chat)
  h.event("message.start", {})
  const text = "첫 글자 한 café 👨‍👩‍👧‍👦 🇰🇷 마지막"
  const prefixes = new Set([""])
  for (const part of new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(text))
    prefixes.add(text.slice(0, part.index + part.segment.length))
  for (const part of ["첫 글자 ᄒ", "ᅡ", "ᆫ cafe", "́ 👨", "‍👩", "‍👧", "‍👦 🇰", "🇷 마지막"]) {
    h.event("message.delta", { text: part })
    h.finish()
  }
  const row = h.event("message.complete", { text })
  h.finish()
  for (const paint of h.paints) assert.ok(prefixes.has(paint.text), JSON.stringify(paint.text))
  assert.equal(row.text, text)
  assert.equal(revealedText(row), null)
})

test("history, replay, reduced motion and background rows render immediately without a frame", () => {
  const chat = conversation({ history: [{ role: "assistant", content: "Saved response" }] })
  const h = harness(chat), history = chat.messages[0]
  h.reveal.observe(chat, history, 0)
  assert.equal(revealedText(history), null)
  h.event("message.start", { replay: true })
  const replay = h.event("message.delta", { text: "Replayed text" })
  assert.equal(revealedText(replay), null)
  h.event("message.complete", { text: "Replayed text" })
  h.enabled(false)
  const reduced = h.event("message.interim", { text: "Reduced motion text" })
  assert.equal(revealedText(reduced), null)
  h.enabled(true)
  const background = conversation(), other = { role: "assistant", text: "Other chat" }
  background.messages.push(other)
  h.reveal.observe(background, other, 0)
  assert.equal(revealedText(other), null)
  assert.equal(h.frames.size, 0)
})

test("switching chat, reconnecting, hiding or removing a row cancels stale work", () => {
  for (const change of ["chat", "epoch", "hidden", "removed"]) {
    const chat = conversation(), h = harness(chat)
    const row = h.event("message.interim", { text: "A long progress sentence which is still appearing." })
    assert.equal(h.frames.size, 1)
    if (change === "chat") h.reveal.context(conversation(), 1)
    if (change === "epoch") h.reveal.context(chat, 2)
    if (change === "hidden") { h.enabled(false); h.reveal.context(chat, 1) }
    if (change === "removed") { chat.messages = []; h.tick() }
    assert.equal(h.frames.size, 0)
    assert.equal(revealedText(row), null)
    assert.equal(h.paints.length, 0)
  }
})

test("selection pauses without a busy frame loop and resumes without replaying completed rows", () => {
  const chat = conversation(), h = harness(chat)
  const row = h.event("message.interim", { text: "Select some text while this sentence is being revealed." })
  h.tick()
  const prefix = revealedText(row)
  h.paused(true)
  h.tick()
  assert.equal(h.frames.size, 0)
  assert.equal(revealedText(row), prefix)
  h.paused(false)
  h.reveal.wake()
  h.finish()
  h.reveal.observe(chat, row, 0)
  assert.equal(h.frames.size, 0)
  assert.equal(revealedText(row), null)
})

test("an answer flows at an even pace instead of popping in, whole or in chunks", () => {
  const timed = (length, chunk) => {
    const chat = conversation(), h = harness(chat), text = "가나다라 마바사. ".repeat(1000).slice(0, length)
    let frames = 0, still = 0, longest = 0, biggest = 0, shown = 0
    const step = row => {
      h.tick(); frames++
      const now = (revealedText(row) ?? row.text).length
      still = now === shown ? still + 1 : 0
      longest = Math.max(longest, still); biggest = Math.max(biggest, now - shown); shown = now
    }
    if (chunk) for (let at = 0; at < length; at += chunk) {
      const row = h.event("message.delta", { text: text.slice(at, at + chunk) })
      for (let n = 0; n < 18; n++) step(row)
    }
    const row = h.event("message.complete", { text })
    while (h.frames.size && frames < 900) step(row)
    assert.equal(revealedText(row), null)
    return { seconds: frames / 60, longest, biggest }
  }
  const short = timed(134)
  assert.ok(short.seconds > .8 && short.seconds < 1.4, JSON.stringify(short))
  assert.ok(short.biggest <= 4, JSON.stringify(short))
  const long = timed(6000)
  assert.ok(long.seconds > 2 && long.seconds < 2.9, JSON.stringify(long))
  const chunks = timed(1200, 60)
  assert.ok(chunks.longest <= 2 && chunks.biggest <= 6, JSON.stringify(chunks))
})

test("large Markdown bursts catch up promptly, keep bounded frames and use authoritative corrections", () => {
  const chat = conversation(), h = harness(chat)
  const text = "# Details\n\n" + "**한글** and `code` with a [link](https://example.com).\n".repeat(100)
  const row = h.event("message.complete", { text })
  h.finish()
  assert.equal(revealedText(row), null)
  assert.ok(h.paints.length < 180)
  assert.ok(transcript(chat).includes(markdown(text, "answer-0", [], chat, 0)))
  const corrected = h.event("message.interim", { text: "Original long sentence with a corrected prefix." })
  h.tick()
  corrected.text = "Correction"
  h.tick()
  assert.equal(revealedText(corrected), null)
  assert.match(transcript(chat), /Correction/)
})

test("progress bursts use one frame and a bounded pending set without dropping source rows", () => {
  const chat = conversation(), h = harness(chat)
  for (let i = 0; i < 30; i++) h.event("message.interim", { text: "Progress update " + i })
  assert.equal(chat.messages.length, 30)
  assert.equal(chat.messages.filter(row => revealedText(row) !== null).length, 8)
  assert.equal(h.frames.size, 1)
  h.finish()
  assert.equal(chat.messages.filter(row => revealedText(row) !== null).length, 0)
  assert.equal(chat.messages[0].text, "Progress update 0")
  assert.equal(chat.messages.at(-1).text, "Progress update 29")
})
