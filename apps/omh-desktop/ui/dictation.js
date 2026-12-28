import { $, btn, icon } from "./art.js"

// This lease belongs to the exact draft and connection that opened it.
// Recording and recognition stay in the native process. Only final text crosses IPC.
let active = null

export const dictating = () => active !== null

function available(s) {
  return s.connected && !s.offline && !s.busy && !s.page && !s.modal &&
    !s.c.readOnly && !s.c.pending && !s.c.gap && !s.c.decisions?.length
}

function owns(s, job) {
  return job === active && job.chat === s.c && job.epoch === s.epoch && job.profile === s.profileKey && available(s)
}

export function dictationControls(s) {
  if (s.setupAvailable === false) return ""
  if (!active) {
    return btn("mic", icon("mic"), "icon mic", "Dictate on this Mac", !available(s))
  }
  const listening = active.phase === "listening"
  const label = listening ? "Listening" : active.phase === "opening" ? "Opening…" : "Transcribing…"
  return (
    '<div class="micLive row"><span role="status">' + label + '</span>' +
    (listening ? btn("mic", icon("close"), "icon micStop", "Stop and insert text") : "") +
    btn("micCancel", icon("x"), "icon", "Cancel dictation (Esc)") +
    "</div>"
  )
}

function release(job) {
  if (active !== job) return
  active = null
  document.removeEventListener("visibilitychange", job.hide)
  window.removeEventListener("pagehide", job.cancel)
}

// The start acknowledgement can still be in flight if the user switches
// conversations immediately. Queue the cancellation behind it.
function discard(job) {
  if (active !== job) return
  release(job)
  job.started?.then(() => job.core.invoke("end_dictation", { id: job.id, cancel: true }))
    .catch(() => job.notify("Could not confirm microphone shutdown. Check the macOS microphone indicator."))
}

export function syncDictation(s) {
  if (active && !owns(s, active)) discard(active)
}

function update(s, job, event) {
  if (active !== job) return
  if (!owns(s, job) || document.hidden) {
    discard(job)
    job.render()
    return
  }
  if (event.state === "listening" || event.state === "finishing") {
    job.phase = event.state
    job.render()
    return
  }
  release(job)
  const text = event.text?.trim()
  if (event.state === "final" && text) {
    const draft = job.chat.draft
    job.chat.draft = draft + (draft && !/\s$/.test(draft) ? " " : "") + text
    job.render()
    const field = $("#draft")
    if (field instanceof HTMLTextAreaElement) {
      field.focus()
      field.setSelectionRange(field.value.length, field.value.length)
      field.dispatchEvent(new Event("input", { bubbles: true }))
    }
    return
  }
  job.render()
  if (event.state === "error") job.notify(text || "Dictation is unavailable.", 8500)
  else if (event.state === "final") job.notify("No speech detected. Try again.")
}

export async function dictationAction(s, key, render, notify) {
  if (key === "micCancel") {
    if (active) active.cancel()
    return
  }
  syncDictation(s)
  if (key !== "mic" || !available(s) || document.hidden) return
  if (active) {
    const job = active
    if (job.phase !== "listening") return
    job.phase = "finishing"
    render()
    try {
      await job.core.invoke("end_dictation", { id: job.id, cancel: false })
    } catch {
      if (active !== job) return
      job.cancel()
      notify("Could not finish dictation. Please try again.")
    }
    return
  }

  const core = window.__TAURI__?.core
  if (!core?.Channel) return notify("Open the macOS desktop app to use dictation.")
  const job = {
    core, render, notify, chat: s.c, profile: s.profileKey, epoch: s.epoch,
    id: crypto.getRandomValues(new Uint32Array(1))[0],
    phase: "opening",
    cancel() {
      if (active !== job) return
      discard(job)
      render()
    },
    hide() {
      if (document.hidden) job.cancel()
    },
  }
  const events = new core.Channel()
  events.onmessage = (event) => update(s, job, event)
  active = job
  document.addEventListener("visibilitychange", job.hide)
  window.addEventListener("pagehide", job.cancel)
  render()
  try {
    job.started = core.invoke("start_dictation", { id: job.id, events })
    await job.started
  } catch (error) {
    if (active !== job) return
    release(job)
    render()
    notify(String(error), 8500)
  }
}
