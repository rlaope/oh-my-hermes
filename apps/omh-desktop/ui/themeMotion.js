// Only the presentation waits for the WebView's snapshot. The caller owns
// preferences and native effects, even when an animation is interrupted.
export function themeMotion(root) {
  const doc = root?.ownerDocument
  const reduced = doc?.defaultView?.matchMedia("(prefers-reduced-motion: reduce)")
  let current, pending

  function stop() {
    const transition = current
    clear()
    transition.skipTransition()
    commit()
  }

  function commit() {
    const paint = pending
    pending = undefined
    paint?.()
  }

  function clear() {
    current = undefined
    delete root.dataset.shading
    root.style.removeProperty("--shade-origin")
    reduced?.removeEventListener("change", stop)
    doc.removeEventListener("visibilitychange", stop)
  }

  return (origin, paint) => {
    if (current) {
      pending = undefined
      stop()
    }
    if (!doc?.startViewTransition || doc.hidden || reduced?.matches) return paint()

    const box = origin?.getBoundingClientRect()
    if (box) root.style.setProperty("--shade-origin",
      (box.left + box.width / 2) + "px " + (box.top + box.height / 2) + "px")
    root.dataset.shading = ""
    let transition
    pending = paint
    try {
      // skipTransition still runs its callback. A newer selection owns the paint.
      transition = doc.startViewTransition(() => {
        if (current === transition) commit()
      })
    } catch {
      clear()
      return commit()
    }
    current = transition
    reduced?.addEventListener("change", stop)
    doc.addEventListener("visibilitychange", stop)
    transition.ready.catch(() => {}) // Skipping the animation rejects ready.
    const finish = () => { if (current === transition) clear() }
    transition.finished.then(finish, finish)
    return transition.updateCallbackDone
  }
}
