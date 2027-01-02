import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import test from "node:test"
import { setImmediate as flush } from "node:timers/promises"

import { dictating, dictationAction, dictationControls, nextWords, syncDictation } from "../ui/dictation.js"
import { advance } from "../ui/dictationWave.js"

function setup(t, begin = () => Promise.resolve()) {
  const calls = []
  const notices = []
  const inputs = []
  const chat = { draft: "Existing draft" }
  const s = { connected: true, epoch: 1, profileKey: "profile", c: chat }
  globalThis.HTMLTextAreaElement = class extends EventTarget {
    focus() { this.focused = true }
    setSelectionRange(a, b) { this.selection = [a, b] }
  }
  const draft = new HTMLTextAreaElement()
  draft.addEventListener("input", () => inputs.push(draft.value))
  globalThis.document = Object.assign(new EventTarget(), {
    hidden: false,
    querySelector: (selector) => selector === "#draft" ? draft : null,
  })
  globalThis.requestAnimationFrame = () => 1
  globalThis.cancelAnimationFrame = () => {}
  globalThis.window = Object.assign(new EventTarget(), {
    __TAURI__: {
      core: {
        Channel: class {},
        invoke(name, args) {
          calls.push({ name, ...args })
          return name === "start_dictation" ? begin() : Promise.resolve()
        },
      },
    },
  })
  const render = () => {
    syncDictation(s)
    draft.value = s.c.draft
  }
  const control = (key = "mic") => dictationAction(s, key, render, (t) => notices.push(t))
  const event = (state, text = "") => calls[0].events.onmessage({ state, text })
  t.after(() => control("micCancel"))
  return { s, chat, draft, calls, inputs, notices, control, event, render }
}

test("words appear in the draft while you speak, and stopping keeps them editable", async (t) => {
  const { s, calls, inputs, event, control, chat, draft } = setup(t)
  assert.match(dictationControls(s), /data-action="mic"/)
  assert.deepEqual(calls, [])
  await control()
  await control() // Repeated click while the permission sheet opens.
  assert.equal(calls.length, 1)
  assert.equal(dictating(), true)
  assert.match(dictationControls(s), /Opening/)
  event("listening")
  assert.match(dictationControls(s), /Listening/)
  assert.match(dictationControls(s), /class="micWave"/)
  assert.match(dictationControls(s), /0:00/)
  assert.match(dictationControls(s), /Discard what you said/)
  event("heard", "음성")
  assert.equal(draft.value, "Existing draft 음성")
  event("heard", "음성 테스트") // The recognizer replaces its earlier guess.
  assert.equal(chat.draft, "Existing draft 음성 테스트")
  await control()
  assert.deepEqual(calls[1], { name: "end_dictation", id: calls[0].id, cancel: false })
  event("finishing")
  assert.match(dictationControls(s), /Finishing/)
  event("final", "  음성 테스트.  ")
  assert.equal(dictating(), false)
  assert.equal(chat.draft, "Existing draft 음성 테스트.")
  assert.deepEqual(inputs, ["Existing draft 음성", "Existing draft 음성 테스트", "Existing draft 음성 테스트."])
  assert.equal(draft.focused, true)
  assert.deepEqual(draft.selection, [chat.draft.length, chat.draft.length])
  assert.deepEqual(calls.map(({ name }) => name), ["start_dictation", "end_dictation"])
  event("final", "late transcript")
  assert.equal(inputs.length, 3)
})

test("an empty final result keeps the words already on screen", async (t) => {
  const { control, event, chat, notices } = setup(t)
  await control()
  event("listening")
  event("heard", "첫 문장")
  await control()
  event("final", "")
  assert.equal(chat.draft, "Existing draft 첫 문장")
  assert.deepEqual(notices, [])
})

test("discarding removes only what was said", async (t) => {
  const { control, event, chat, draft, calls } = setup(t)
  await control()
  event("listening")
  event("heard", "지울 말")
  await control("micCancel")
  assert.equal(dictating(), false)
  assert.equal(chat.draft, "Existing draft")
  assert.equal(draft.value, "Existing draft")
  await flush()
  assert.equal(calls[1].cancel, true)
})

test("send waits for the last words, and only after the microphone has opened", async (t) => {
  const { s, control, event, chat, render, notices } = setup(t)
  const sent = []
  const send = () => dictationAction(s, "micSend", render, (n) => notices.push(n), () => sent.push(chat.draft))
  await control()
  await send() // Enter while the permission sheet is open.
  event("listening")
  event("heard", "보내")
  await control()
  event("final", "보내 줘")
  assert.deepEqual(sent, [])

  const again = setup(t)
  const sendAgain = () => dictationAction(again.s, "micSend", again.render, () => {}, () => sent.push(again.chat.draft))
  await again.control()
  again.event("listening")
  again.event("heard", "보내")
  await sendAgain()
  assert.deepEqual(sent, [])
  again.event("final", "보내 줘")
  assert.deepEqual(sent, ["Existing draft 보내 줘"])
})

test("a failed dictation is not sent, and silence sends what was typed", async (t) => {
  for (const [state, text, typed, count] of [
    ["error", "Microphone lost.", "Existing draft", 0], ["final", "", "Existing draft", 1], ["final", "", " ", 0],
  ]) {
    const { s, control, event, render, chat } = setup(t)
    chat.draft = typed
    let sent = 0
    await control()
    event("listening")
    await dictationAction(s, "micSend", render, () => {}, () => sent++)
    event(state, text)
    assert.equal(sent, count, state + typed)
    assert.equal(chat.draft, typed)
  }
})

test("an error keeps the words that were still flowing in", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] })
  globalThis.matchMedia = () => ({ matches: false })
  t.after(() => { delete globalThis.matchMedia })
  const { chat, control, event } = setup(t)
  await control()
  event("listening")
  event("heard", "the quick brown fox jumps over the lazy dog")
  event("error", "Dictation timed out.")
  assert.equal(chat.draft, "Existing draft the quick brown fox jumps over the lazy dog")
})

test("a lost microphone keeps the words and says why it stopped", async (t) => {
  const { chat, control, event, notices } = setup(t)
  await control()
  event("listening")
  event("finishing", "The microphone changed.")
  event("final", "half a sentence")
  assert.equal(chat.draft, "Existing draft half a sentence")
  assert.deepEqual(notices, ["The microphone changed."])
})

test("another change to the draft ends dictation instead of being overwritten", async (t) => {
  const { control, event, chat } = setup(t)
  await control()
  event("listening")
  event("heard", "하나")
  chat.draft = "Restored from history"
  event("heard", "하나 둘")
  assert.equal(dictating(), false)
  assert.equal(chat.draft, "Restored from history")
})

test("hiding the window closes the microphone and keeps the words", async (t) => {
  const { control, event, chat, calls } = setup(t)
  await control()
  event("listening")
  event("heard", "여기까지")
  document.hidden = true
  document.dispatchEvent(new Event("visibilitychange"))
  assert.deepEqual(calls[1], { name: "end_dictation", id: calls[0].id, cancel: false })
  event("final", "여기까지 말함")
  assert.equal(chat.draft, "Existing draft 여기까지 말함")
})

test("new words flow in and corrections land in place", () => {
  assert.equal(nextWords("오늘", "오늘 회의에서", 2), "오늘 회")
  assert.equal(nextWords("Please summarise", "Please summarize the", 1), "Please summarize ")
  assert.equal(nextWords("too many words", "fewer", 3), "fewer")
  assert.equal(nextWords("", "😀 ok", 1), "😀")
})

test("words still flowing in are kept whole when the conversation changes", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] })
  globalThis.matchMedia = () => ({ matches: false })
  t.after(() => { delete globalThis.matchMedia })
  const { s, chat, control, event, render } = setup(t)
  await control()
  event("listening")
  event("heard", "one two three four five six seven eight")
  const first = chat.draft
  assert.ok(first.length > "Existing draft".length && first.length < 30, first)
  t.mock.timers.tick(33)
  assert.ok(chat.draft.length > first.length)
  s.c = { draft: "" }
  render()
  assert.equal(chat.draft, "Existing draft one two three four five six seven eight")
  t.mock.timers.tick(1000)
  assert.equal(s.c.draft, "")
})

test("the first dictation downloads the model once and shows its progress", async (t) => {
  const { s, calls, control, event, notices } = setup(t, () => Promise.resolve(true))
  await control()
  await control("micCancel")
  const fetches = () => calls.filter(({ name }) => name === "fetch_speech_model")
  assert.equal(fetches().length, 1)
  fetches()[0].events.onmessage({ state: "progress", percent: 41 })
  assert.match(dictationControls(s), /41%/)
  await control()
  assert.equal(fetches().length, 1)
  await control("micCancel")
  fetches()[0].events.onmessage({ state: "error", text: "Check your connection." })
  assert.doesNotMatch(dictationControls(s), /%/)
  assert.match(notices.at(-1), /Check your connection\. Press the microphone to try again/)
  await control()
  assert.equal(fetches().length, 2)
  fetches()[1].events.onmessage({ state: "ready" })
  assert.match(notices.at(-1), /every language/)
  event("final", "")
})

test("the waveform moves evenly and catches up with bursts of sound", () => {
  let at = 0, newest = 0, least = Infinity, most = 0
  for (let frame = 1; frame <= 600; frame++) {
    if (frame % 6 === 0) newest += 2 // Ten bursts of two bars each second.
    const next = advance(at, newest, 1 / 60)
    if (frame > 120) {
      least = Math.min(least, next - at)
      most = Math.max(most, next - at)
    }
    at = next
  }
  assert.ok(least > 0.2 && most < 0.5, least + " to " + most)
  assert.ok(newest - at > 1 && newest - at < 6)
  assert.equal(advance(0, 500, 1 / 60), 497)
})

test("cancel before start acknowledgement still revokes native capture", async (t) => {
  const { promise, resolve } = Promise.withResolvers()
  const { calls, control, event, inputs } = setup(t, () => promise)
  const starting = control()
  await control("micCancel")
  assert.equal(dictating(), false)
  resolve()
  await starting
  await flush()
  assert.deepEqual(calls[1], { name: "end_dictation", id: calls[0].id, cancel: true })
  event("final", "discard me")
  assert.deepEqual(inputs, [])
})

for (const [name, change] of [
  ["conversation", (s) => { s.c = { draft: "" } }],
  ["profile", (s) => { s.profileKey = "new" }],
  ["gateway", (s) => { s.epoch++ }],
  ["settings", (s) => { s.page = "memory" }],
  ["permission prompt", (s) => { s.c.decisions = [{}] }],
]) {
  test("stop listening but keep the words on a change of " + name, async (t) => {
    const { s, chat, control, event, render, calls, inputs } = setup(t)
    await control()
    event("listening")
    event("heard", "들린 말")
    change(s)
    render()
    await flush()
    assert.equal(dictating(), false)
    assert.deepEqual(calls[1], { name: "end_dictation", id: calls[0].id, cancel: true })
    event("final", "late text")
    assert.equal(chat.draft, "Existing draft 들린 말")
    assert.equal(inputs.length, 1)
  })
}

test("microphone permission denial leaves the draft unchanged, retry works", async (t) => {
  const { s, calls, control, event, notices, chat } = setup(t)
  s.offline = true
  await control()
  assert.match(dictationControls(s), /disabled/)
  assert.equal(calls.length, 0)
  s.offline = false
  await control()
  event("error", "Allow microphone access")
  assert.equal(dictating(), false)
  assert.deepEqual(notices, ["Allow microphone access"])
  await control()
  event("final", "stale transcript")
  assert.equal(dictating(), true)
  calls[1].events.onmessage({ state: "final", text: "" })
  assert.equal(dictating(), false)
  assert.match(notices.at(-1), /No speech/)
  assert.equal(chat.draft, "Existing draft")
})

test("native access is gated and recognition is local with a bounded lifetime", () => {
  const native = readFileSync(new URL("../src-tauri/src/dictation.m", import.meta.url), "utf8")
  const plist = readFileSync(new URL("../src-tauri/Info.plist", import.meta.url), "utf8")
  assert.match(plist, /<key>NSMicrophoneUsageDescription<\/key>/)
  assert.match(plist, /<key>NSSpeechRecognitionUsageDescription<\/key>/)
  // The app is English only, so the default recognizer would hear English only.
  assert.match(native, /for \(NSString \*language in NSLocale\.preferredLanguages\)/)
  assert.match(native, /owner\.recognizer = listener\(\)/)
  assert.match(native, /!_recognizer\.supportsOnDeviceRecognition/)
  assert.match(native, /requiresOnDeviceRecognition = YES/)
  assert.match(native, /NSApplicationDidResignActiveNotification/)
  assert.match(native, /LIMIT \* NSEC_PER_SEC/)
  assert.doesNotMatch(native, /NSURLSession|AVAudioFile|writeToFile:|NSLog\(/)
})
