const key = "omh.desktop.sidebarWidth.v1"
const minWidth = 208, maxWidth = 480
export const sidebarGrip = '<div class="sidebarGrip" role="separator" tabindex="0" aria-orientation="vertical" ' +
  'aria-controls="conversationSidebar" aria-label="Conversation sidebar width" ' +
  'aria-valuemin="' + minWidth + '" aria-valuemax="' + maxWidth + '" aria-valuenow="254" ' +
  'title="Drag or use arrow keys to resize. Double-click or press Home to reset."></div>'

export function savedWidth(storage) {
  try {
    const width = Number(storage.getItem(key))
    if (Number.isInteger(width) && width >= minWidth && width <= maxWidth) return width
  } catch { /* Preferences may be unavailable in a restricted WebView. */ }
  return null
}

export function setupSidebarResize(app, storage, fit) {
  const view = app.ownerDocument?.defaultView
  if (!view) return () => {}
  let preferred = savedWidth(storage), grip, width, maximum, drag, frame
  const clamp = value => Math.min(maximum, Math.max(minWidth, Math.round(value)))

  function paint(value, refit = true) {
    if (!grip) return
    const next = clamp(value ?? (view.innerWidth <= 1150 ? 224 : 254))
    if (next === width) return
    width = next
    grip.parentElement.style.width = width + "px"
    grip.setAttribute("aria-valuenow", String(width))
    grip.setAttribute("aria-valuetext", width + " pixels")
    if (refit) fit()
  }

  function save(value) {
    preferred = value
    try {
      if (value === null) storage.removeItem(key)
      else storage.setItem(key, String(value))
    } catch { /* Keep the choice for this window. */ }
    paint(preferred)
  }

  function finish(commit) {
    if (!drag) return
    const { id, start, next } = drag
    drag = null
    if (frame != null) view.cancelAnimationFrame(frame)
    frame = null
    app.classList.remove("resizingSidebar")
    if (app.hasPointerCapture(id)) app.releasePointerCapture(id)
    if (commit && next !== start) save(next)
    else paint(preferred)
  }

  function syncSidebarResize() {
    const next = app.querySelector("#conversationSidebar > .sidebarGrip")
    if (next !== grip) {
      grip = next
      width = null
      maximum = null
    }
    if (!grip) return finish(false)
    // At compact widths the overview overlays the chat. At larger widths its
    // 275px column sits beside it. Leave room for the composer in both modes.
    const reserved = !app.querySelector(".deck > aside") ? 520 :
      view.innerWidth <= 1150 ? 294 + 302 : 275 + 520
    const limit = Math.max(minWidth, Math.min(maxWidth, view.innerWidth - reserved))
    if (maximum !== limit) {
      maximum = limit
      grip.setAttribute("aria-valuemax", String(maximum))
    }
    // Render already refits the draft. Never persist a temporary layout clamp.
    paint(drag?.next ?? preferred, false)
  }

  // The app outlives the nav element when incoming events replace the sidebar.
  app.addEventListener("pointerdown", e => {
    if (!grip || e.target !== grip || e.button !== 0 || !e.isPrimary || drag) return
    e.preventDefault()
    grip.focus({ preventScroll: true })
    app.setPointerCapture(e.pointerId)
    drag = { id: e.pointerId, x: e.clientX, start: width, next: width }
    app.classList.add("resizingSidebar")
  })
  app.addEventListener("pointermove", e => {
    if (!drag || drag.id !== e.pointerId) return
    drag.next = clamp(drag.start + e.clientX - drag.x)
    if (frame == null && drag.next !== width) frame = view.requestAnimationFrame(() => {
      frame = null
      if (drag) paint(drag.next)
    })
  })
  app.addEventListener("pointerup", e => {
    if (!drag || drag.id !== e.pointerId) return
    drag.next = clamp(drag.start + e.clientX - drag.x)
    finish(e.clientX !== drag.x)
  })
  for (const name of ["pointercancel", "lostpointercapture"]) app.addEventListener(name, e => {
    if (drag?.id === e.pointerId) finish(false)
  })
  view.addEventListener("blur", () => finish(false))
  view.addEventListener("resize", () => {
    syncSidebarResize()
    fit()
  })
  app.addEventListener("dblclick", e => {
    // A captured pointer can deliver the synthesized double click to the app.
    if (grip && (e.target === grip || (e.target === app &&
        app.ownerDocument.elementFromPoint(e.clientX, e.clientY) === grip))) save(null)
  })
  app.addEventListener("keydown", e => {
    if (!grip || e.target !== grip || e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return
    if (drag && e.key === "Escape") finish(false)
    else if (drag) return
    else if (e.key === "Home") save(null)
    else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const next = clamp(width + (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 32 : 8))
      if (next !== width) save(next)
    } else return
    e.preventDefault()
    e.stopPropagation()
  })
  return syncSidebarResize
}
