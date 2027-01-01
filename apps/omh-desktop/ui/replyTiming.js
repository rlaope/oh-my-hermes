// Clamp negative durations if the wall clock steps back between events.
// Only count intervals of gateway display deltas. Spinner and tool time do not
// identify model reasoning, and a replay has no trustworthy arrival clock.
export function reasoningDelta(c, p, show) {
  if (!c.timingLive || !c.turnStartedAt || p.replay || p.replayed || !p.text || typeof p.text !== "string") return false
  if (!c.reasoningSince) {
    c.reasoningSince = Date.now()
    if (c.reasoningText) c.reasoningText += "\n\n"
  }
  if (!show || c.reasoningText?.length >= 131072) return false
  c.reasoningText = ((c.reasoningText || "") + p.text).slice(0, 131072)
  return true
}

export function stopReasoning(c) {
  if (!c.reasoningSince) return
  c.reasoningMs = (c.reasoningMs || 0) + Math.max(0, Date.now() - c.reasoningSince)
  c.reasoningSince = 0
}

export function finishTiming(c, answer, usage) {
  const elapsedMs = Math.max(1, Date.now() - c.turnStartedAt)
  const ttftMs = c.firstDeltaAt ? Math.max(0, Math.min(elapsedMs, c.firstDeltaAt - c.turnStartedAt)) : null
  const measured = Number.isSafeInteger(usage?.output_tokens) && usage.output_tokens > 0
  const characters = c.streamedCharacters || answer.text?.length || 0
  const outputTokens = measured ? usage.output_tokens : Math.ceil(characters / 4)
  const generatedMs = ttftMs !== null && ttftMs < elapsedMs ? elapsedMs - ttftMs : elapsedMs
  answer.telemetry = {
    elapsedMs, ttftMs, outputTokens, estimated: !measured || generatedMs === elapsedMs && ttftMs !== 0,
    tokensPerSecond: outputTokens * 1000 / generatedMs,
    reasoningMs: Math.min(elapsedMs, c.reasoningMs || 0),
  }
  if (c.reasoningText) answer.reasoningText = c.reasoningText
}

export function duration(ms) {
  const tenths = Math.round(ms / 100)
  const hours = Math.floor(tenths / 36000)
  const minutes = Math.floor(tenths / 600) % 60
  const seconds = ((tenths % 600) / 10).toFixed(1)
  return (hours ? hours + "h " : "") +
    (hours || minutes ? String(minutes).padStart(hours ? 2 : 1, "0") + "m " : "") +
    seconds.padStart(hours || minutes ? 4 : 3, "0") + "s"
}
