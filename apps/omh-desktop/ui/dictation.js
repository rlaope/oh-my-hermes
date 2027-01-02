import { $, btn, icon } from "./art.js"
import { attachWave, haltWave, hearWave, startWave, stopWave, waveTime } from "./dictationWave.js"

// This lease belongs to the exact draft and connection that opened it.
// Recording and recognition stay in the native process. Only text and loudness cross IPC.
let active = null
// Whole percents while the speech model for every language downloads.
let percent = null

export const dictating = () => active !== null
export const openingMicrophone = () => active?.phase === "opening"

function available(s) {
  return s.connected && !s.offline && !s.busy && !s.page && !s.modal &&
    !s.c.readOnly && !s.c.pending && !s.c.gap && !s.c.decisions?.length
}

function owns(s, job) {
  return job === active && job.chat === s.c && job.epoch === s.epoch && job.profile === s.profileKey && available(s)
}

const STATUS = { opening: "Opening the microphone", listening: "Listening", finishing: "Finishing" }

// While you speak, the waveform takes the place of the model and attachment buttons.
export function dictationControls(s) {
  if (s.setupAvailable === false) return ""
  if (!active)
    return (
      (percent === null ? "" : '<span class="micGet" title="Downloading the speech model for every language">' + percent + "%</span>") +
      btn("mic", icon("mic"), "icon mic", "Dictate on this Mac", !available(s))
    )
  return (
    '<span class="sr" role="status">' + STATUS[active.phase] + "</span>" +
    '<canvas class="micWave" aria-hidden="true"></canvas>' +
    '<span class="micTime" role="timer" aria-live="off">' + waveTime() + "</span>" +
    btn("micCancel", icon("x"), "icon", "Discard what you said (Esc)") +
    btn("mic", icon("close"), "icon micStop", "Stop and keep the text", active.phase !== "listening")
  )
}

function release(job) {
  if (active !== job) return
  active = null
  clearTimeout(job.timer)
  stopWave()
  document.removeEventListener("visibilitychange", job.hide)
  window.removeEventListener("pagehide", job.drop)
}

// The start acknowledgement can still be in flight if the user switches
// conversations immediately. Queue the cancellation behind it.
// Words already shown stay in the draft that heard them.
function discard(job) {
  if (active !== job) return
  if (job.chat.draft === job.before + job.words) job.chat.draft = job.before + job.goal
  release(job)
  job.started?.then(() => job.core.invoke("end_dictation", { id: job.id, cancel: true }))
    .catch(() => job.notify("Could not confirm microphone shutdown. Check the macOS microphone indicator."))
}

export function syncDictation(s) {
  if (active && !owns(s, active)) discard(active)
}

// The next step from the words on screen to the words heard. Corrections take their
// place at once, and new words follow a few letters at a time.
export function nextWords(shown, goal, count) {
  let end = Math.min(goal.length, shown.length + count)
  if (/[\uD800-\uDBFF]/.test(goal[end - 1] || "")) end++
  return goal.slice(0, end)
}

function show(job, words) {
  if (words === job.words) return
  job.words = words
  job.chat.draft = job.before + words
  const field = $("#draft")
  if (!(field instanceof HTMLTextAreaElement)) return
  field.value = job.chat.draft
  field.dispatchEvent(new Event("input", { bubbles: true }))
  field.scrollTop = field.scrollHeight
}

// Words arrive several at a time, about twice a second. Spread them over that time.
function step(job) {
  if (active !== job) return
  if (job.chat.draft !== job.before + job.words) {
    discard(job)
    return job.render()
  }
  show(job, nextWords(job.words, job.goal, job.pace))
  if (job.words !== job.goal) job.timer = setTimeout(step, 33, job)
}

// Takes all the words so far, because the recognizer corrects them as it goes.
// Returns false when something else has changed the draft underneath.
function write(job, heard, whole = false) {
  const words = heard.trim()
  if (!job.words) job.before = job.chat.draft
  else if (job.chat.draft !== job.before + job.words) return false
  job.goal = (words && job.before && !/\s$/.test(job.before) ? " " : "") + words
  clearTimeout(job.timer)
  if (whole || !globalThis.matchMedia || matchMedia("(prefers-reduced-motion: reduce)").matches) show(job, job.goal)
  else {
    job.pace = Math.max(1, Math.ceil((job.goal.length - job.words.length) / 14))
    step(job)
  }
  return true
}

// The first press finds the model missing. The macOS recognizer listens meanwhile.
function fetchModel(core, render, notify) {
  if (percent !== null) return
  percent = 0
  const events = new core.Channel()
  const stop = (text, time) => {
    percent = null
    render()
    notify(text, time)
  }
  events.onmessage = (event) => {
    if (event.state === "progress") {
      percent = event.percent
      render()
    } else if (event.state === "ready") stop("Dictation now understands every language.")
    else stop("The speech model did not download. " + (event.text || "") + " Press the microphone to try again.", 8500)
  }
  render()
  notify("Downloading the speech model for every language (574 MB). Until then dictation uses the language of your Mac.", 8500)
  core.invoke("fetch_speech_model", { events }).catch((error) => stop(String(error), 8500))
}

// Enter and the caret belong in the draft, unless you have moved to another field.
function focusDraft() {
  const at = document.activeElement
  const field = $("#draft")
  if (!(field instanceof HTMLTextAreaElement) || at && at !== document.body && !at.closest(".composer")) return
  field.focus()
  field.setSelectionRange(field.value.length, field.value.length)
}

async function finish(job) {
  if (job.phase !== "listening") return
  job.phase = "finishing"
  haltWave()
  job.render()
  try {
    await job.core.invoke("end_dictation", { id: job.id, cancel: false })
  } catch {
    if (active !== job) return
    discard(job)
    job.render()
    job.notify("Could not finish dictation. Please try again.")
  }
}

function update(s, job, event) {
  if (active !== job) return
  if (!owns(s, job)) {
    discard(job)
    job.render()
    return
  }
  if (event.state === "level") return hearWave(event.text.split(" ").map(Number))
  if (event.state === "listening" || event.state === "finishing") {
    if (event.state === "listening") startWave()
    else {
      haltWave()
      job.notice = event.text
    }
    job.phase = event.state
    job.render()
    return
  }
  if (event.state === "heard") {
    if (write(job, event.text)) return
    discard(job)
    job.render()
    return
  }
  // An error or a cancellation has no text of its own. Keep what is already there.
  const final = event.state === "final"
  const kept = write(job, final && event.text || job.goal, true)
  release(job)
  job.render()
  focusDraft()
  if (event.state === "error") job.notify(event.text?.trim() || "Dictation is unavailable.", 8500)
  else if (final && kept && job.send && job.chat.draft.trim()) job.send()
  else if (job.notice) job.notify(job.notice, 8500)
  else if (final && !job.words) job.notify("No speech detected. Try again.")
}

export async function dictationAction(s, key, render, notify, send) {
  if (key === "micCancel") {
    if (active) active.cancel()
    return
  }
  syncDictation(s)
  if (active) {
    if (key === "micLeave") return active.leave()
    if (key === "micSend" && active.phase !== "opening") active.send = send
    return finish(active)
  }
  if (key !== "mic" || !available(s) || document.hidden) return

  const core = window.__TAURI__?.core
  if (!core?.Channel) return notify("Open the macOS desktop app to use dictation.")
  const job = {
    core, render, notify, chat: s.c, profile: s.profileKey, epoch: s.epoch,
    id: crypto.getRandomValues(new Uint32Array(1))[0],
    phase: "opening",
    before: s.c.draft,
    words: "",
    goal: "",
    cancel() {
      if (active !== job) return
      if (job.words) write(job, "", true)
      discard(job)
      render()
      focusDraft()
    },
    drop() {
      discard(job)
    },
    leave() {
      if (job.phase === "opening") job.cancel()
      else return finish(job)
    },
    hide() {
      if (document.hidden) job.leave()
    },
  }
  const events = new core.Channel()
  events.onmessage = (event) => update(s, job, event)
  active = job
  document.addEventListener("visibilitychange", job.hide)
  window.addEventListener("pagehide", job.drop)
  render()
  attachWave()
  focusDraft()
  try {
    job.started = core.invoke("start_dictation", { id: job.id, events })
    if (await job.started) fetchModel(core, render, notify)
  } catch (error) {
    if (active !== job) return
    release(job)
    render()
    notify(String(error), 8500)
  }
}
