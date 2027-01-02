// Keep zoom separate from the appearance snapshot: changing the theme in an
// older window must not overwrite a newer window's zoom.
const key = "omh.desktop.zoom"
export const minZoom = 75, maxZoom = 125
const step = 5
const valid = n => Number.isInteger(n) && n >= minZoom && n <= maxZoom && n % step === 0

export function connectZoom({state, view, storage, invoke, redraw, notify}) {
  let applied = 100, busy = false, save = false
  state.zoom = applied

  // A held shortcut can outrun native calls. Only apply the latest target
  // after the in-flight request finishes, and never echo a storage event.
  async function sync() {
    if (busy) return
    busy = true
    const initial = applied
    try {
      while (applied !== state.zoom) {
        const percent = state.zoom
        try {
          await invoke("desktop_zoom", {percent})
          applied = percent
        } catch {
          if (percent !== state.zoom) continue
          state.zoom = applied
          // Keep any earlier step that succeeded during this burst.
          save = save && applied !== initial
          redraw()
          notify("Could not change UI zoom.")
        }
      }
      if (save) {
        try { (storage ?? globalThis.localStorage).setItem(key, String(applied)) }
        catch { notify("UI zoom will last until you quit Desktop. Local storage is unavailable.") }
      }
    } finally { busy = false }
  }

  function restore(refresh) {
    let percent
    try { percent = Number((storage ?? globalThis.localStorage).getItem(key)) } catch { return }
    save = false
    state.zoom = valid(percent) ? percent : 100
    if (refresh) redraw()
    void sync()
  }
  restore(false)
  view?.addEventListener?.("storage", e => {
    if (e.key === key || e.key === null) restore(true)
  })

  return value => {
    const next = value === "in" ? state.zoom + step : value === "out" ? state.zoom - step : Number(value)
    if (!valid(next) || next === state.zoom) return
    state.zoom = next
    save = true
    redraw()
    return sync()
  }
}
