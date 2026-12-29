import { toolRow } from "./activity.js"
import { esc, ic, icon } from "./art.js"
import { gallery, imageList } from "./media.js"

const modes = new WeakMap()

export function computerStageAction(c, action, render) {
  if (action !== "toggle" && action !== "size") return
  const mode = modes.get(c)
  modes.set(c, action === "toggle" ? (mode === "minimized" ? "compact" : "minimized") :
    (mode === "expanded" ? "compact" : "expanded"))
  render()
  globalThis.document?.querySelector('[data-action="computerStage:' + action + '"]')?.focus({ preventScroll: true })
}

// The gateway's clock marks observed starts. Never animate a reconstructed
// call, a lost connection, or an action that is still waiting for consent.
function currentScreen(c) {
  if (!c.running || !c.timingLive || c.readOnly || c.gap || c.decisions?.length) return
  let latest
  for (let i = c.messages.length - 1; i >= (c.turnStart ?? 0); i--) {
    const row = c.messages[i]
    if (row.role === "user") break
    if (row.role !== "tool" || !row.startedAt || (row.finished && i !== c.messages.length - 1)) continue
    const step = toolRow(row, i, c.info?.cwd)
    if (!step.screen) continue
    if (step.phase === "live") return step
    if (step.phase === "done") latest = step
  }
  return latest
}

// A still is the last capture returned to this conversation, never a stream.
// Don't construct image URLs, read paths from scripts, or cross target changes.
function lastCapture(c, step) {
  const screen = step.screen
  for (let i = step.index; i >= Math.max(c.turnStart ?? 0, step.index - 24); i--) {
    const row = c.messages[i]
    if (row.role !== "tool" || !row.startedAt) break
    const previous = toolRow(row, i, c.info?.cwd)
    const other = previous.screen
    if (!other || other.title !== screen.title || other.session !== screen.session ||
        ["app", "pid", "window"].some(k => screen[k] != null && other[k] !== screen[k]) ||
        (screen.subject && other.subject && screen.subject !== other.subject)) break
    if (i !== step.index && previous.phase !== "done") break
    if (previous.phase === "done") {
      const frame = imageList(row.images).at(-1)
      if (frame) return gallery([frame], "screen-" + i)
    }
  }
  return ""
}

const pointer = '<svg class="screenPointer" viewBox="0 0 34 34" aria-hidden="true">' +
  '<path d="M6 4 28 19 18 20 13 29Z" fill="currentColor" stroke-linejoin="round" stroke="currentColor" stroke-width="2"/></svg>'

export function computerStage(c) {
  const step = currentScreen(c)
  if (!step) return ""
  const { screen, phase, glyph } = step
  const mode = modes.get(c) || "compact"
  const minimized = mode === "minimized"
  const frame = minimized ? "" : lastCapture(c, step)
  // The transcript DOM is replaced on menu and tool events. Keep the same
  // animation phase through those refreshes without running a JS timer.
  const elapsed = Math.max(0, Date.now() - c.messages[step.index].startedAt) % 3600
  const clock = phase === "live" ? ' style="--screen-delay:-' + elapsed + 'ms"' : ""
  const status = '<span class="screenStatus clip" role="status">' +
    (phase === "live" ? '<i aria-hidden="true"></i>' : icon("tick")) + esc(screen.label) + "</span>"
  const subject = screen.subject ? '<span class="clip screenSubject">' + esc(screen.subject) + "</span>" : ""
  const controls = (minimized ? "" : ic("computerStage:size", "expand",
    mode === "expanded" ? "Use compact view" : "Expand view")) +
    ic("computerStage:toggle", "down", minimized ? "Restore view" : "Minimize view")
  const display = frame || '<div class="screenGrid" aria-hidden="true">' + pointer + "</div>"
  return '<section class="computerStage ' + mode + " " + phase + '"' + clock + ' aria-label="' + screen.title + '">' +
    '<div class="screenBar row">' + icon(glyph) + '<b class="clip">' + screen.title + '</b>' +
    (minimized ? status : subject) + '<span class="space"></span>' + controls + '</div>' +
    (minimized ? "" : display + '<div class="screenFoot row">' + status +
      (frame ? '<small class="clip">Last capture</small>' : "") + "</div>") + "</section>"
}
