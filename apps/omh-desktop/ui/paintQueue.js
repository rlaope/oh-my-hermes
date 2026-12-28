// Keep the original deadline when more status events arrive. A full paint
// wins over a text-only paint, even if a different chat takes focus.
export function paintQueue(render, stream, schedule = setTimeout) {
  let pending = false, partial = null
  return function enqueue(chat = null) {
    if (pending) {
      if (chat !== partial) partial = null
      return
    }
    pending = true
    partial = chat
    schedule(() => {
      pending = false
      const latest = partial
      partial = null
      if (!latest || !stream(latest)) render()
    }, chat ? 55 : 70)
  }
}
