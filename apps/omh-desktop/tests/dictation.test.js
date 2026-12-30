import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import test from "node:test"
import { setImmediate as flush } from "node:timers/promises"

import { dictating, dictationAction, dictationControls, syncDictation } from "../ui/dictation.js"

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

test("one explicit press, stop, and editable insertion without a prompt RPC", async (t) => {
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
  assert.match(dictationControls(s), /Cancel dictation/)
  await control()
  assert.deepEqual(calls[1], { name: "end_dictation", id: calls[0].id, cancel: false })
  event("finishing")
  assert.match(dictationControls(s), /Transcribing/)
  assert.deepEqual(inputs, [])
  chat.draft += " updated"
  event("final", "  음성 테스트  ")
  assert.equal(dictating(), false)
  assert.equal(chat.draft, "Existing draft updated 음성 테스트")
  assert.deepEqual(inputs, [chat.draft])
  assert.equal(draft.focused, true)
  assert.deepEqual(draft.selection, [chat.draft.length, chat.draft.length])
  assert.deepEqual(calls.map(({ name }) => name), ["start_dictation", "end_dictation"])
  event("final", "late transcript")
  assert.equal(inputs.length, 1)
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
  ["hidden window", () => {
    document.hidden = true
    document.dispatchEvent(new Event("visibilitychange"))
  }],
]) {
  test("discard dictation on a change of " + name, async (t) => {
    const { s, chat, control, event, render, calls, inputs } = setup(t)
    await control()
    event("listening")
    change(s)
    render()
    await flush()
    assert.equal(dictating(), false)
    assert.deepEqual(calls[1], { name: "end_dictation", id: calls[0].id, cancel: true })
    event("final", "late text")
    assert.equal(chat.draft, "Existing draft")
    assert.deepEqual(inputs, [])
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
  assert.match(native, /!_recognizer\.supportsOnDeviceRecognition/)
  assert.match(native, /requiresOnDeviceRecognition = YES/)
  assert.match(native, /NSApplicationDidResignActiveNotification/)
  assert.match(native, /55 \* NSEC_PER_SEC/)
  assert.doesNotMatch(native, /NSURLSession|AVAudioFile|writeToFile:|NSLog\(/)
})
