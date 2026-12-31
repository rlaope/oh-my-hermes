// Presentation state stays separate from history, receipts and copy/export data.
const visible = new WeakMap()
const segmenter = typeof Intl.Segmenter === "function"
  ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null

export const revealedText = row => visible.get(row)?.text ?? null

export function createTextReveal({ frame, cancel, now, enabled, paused, paint, settled }) {
  const pending = new Map()
  const seen = new WeakSet()
  let scheduled = null, chat = null, epoch = null
  function stop() {
    if (scheduled !== null) cancel(scheduled)
    scheduled = null
  }
  function clear() {
    stop()
    for (const row of pending.keys()) visible.delete(row)
    pending.clear()
  }
  function context(next, generation) {
    if (chat !== next || epoch !== generation || !enabled()) clear()
    chat = next
    epoch = generation
  }
  function wake() {
    if (pending.size && scheduled === null && !paused() && enabled()) scheduled = frame(tick)
  }
  function tick(time) {
    scheduled = null
    if (!enabled()) { clear(); settled(); return }
    if (paused()) return
    let finished = false, moving = false
    for (const [row, state] of pending) {
      if (chat?.messages[state.index] !== row || !row.text.startsWith(state.text)) {
        pending.delete(row)
        visible.delete(row)
        finished = true
        continue
      }
      // Drain bursts within about half a second while keeping ordinary tokens
      // legible. Segment only the pending tail, never a completed transcript.
      const remaining = row.text.slice(state.text.length)
      const budget = Math.max(1, Math.floor(Math.min(64, Math.max(0, time - state.at)) *
        state.rate / 1000))
      state.at = time
      let count = 0, end = 0
      for (const part of segmenter.segment(remaining)) {
        const next = part.index + part.segment.length
        // A following delta can still extend the final combining/ZWJ cluster.
        if (row.streaming && next === remaining.length) break
        end = next
        if (++count >= budget) break
      }
      if (end) {
        state.text += remaining.slice(0, end)
        paint(row, state.index, state.text)
      }
      if (state.text === row.text && !row.streaming) {
        pending.delete(row)
        visible.delete(row)
        finished = true
      } else if (end && end < remaining.length) moving = true
    }
    if (finished) settled()
    if (moving) wake()
  }
  function observe(owner, row, index, replay = false, previous = "") {
    if (owner !== chat || !enabled() || !segmenter || replay || row?.history ||
        row?.role !== "assistant" || !row.text) return
    let state = pending.get(row)
    if (!state) {
      if (seen.has(row)) return
      seen.add(row)
      // A burst of progress events cannot create an unbounded animation queue.
      if (pending.size === 8) {
        const oldest = pending.keys().next().value
        pending.delete(oldest)
        visible.delete(oldest)
      }
      state = { index, text: row.text.startsWith(previous) ? previous : "", at: now() }
      pending.set(row, state)
      visible.set(row, state)
    }
    state.rate = Math.max(90, (row.text.length - state.text.length) / .45)
    wake()
  }
  return { context, observe, wake, clear }
}
