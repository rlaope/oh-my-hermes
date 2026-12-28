import { icon } from "./art.js"

const userTurn = row => row.role === "user" && !["auto_continue", "failed_turn"].includes(row.display_kind)

export function trackCompression(c, usage) {
  const count = usage?.compressions
  if (!Number.isSafeInteger(count) || count < 0) return false
  const previous = c.compressions ?? c.info.usage?.compressions
  c.compressions = count
  // The first sample is a baseline, including on resume. A progress signal
  // alone cannot confirm that Hermes actually compacted the conversation.
  if (!Number.isSafeInteger(previous) || count <= previous) return false
  c.compactedBefore = Math.max(0, c.messages.findLastIndex(userTurn))
  return true
}

export function conversationFold(c) {
  const turns = []
  for (let i = 0; i < c.messages.length; i++) if (userTurn(c.messages[i])) turns.push(i)
  // Independently bound the initial render cost of a large resumed history.
  // This local fold makes no claim about what is in the model's context.
  const earlier = turns.length >= 12 ? turns.at(-6) : 0
  const cut = Math.max(earlier, c.compactedBefore || 0)
  const compacted = c.compactedBefore != null
  const count = cut ? turns.filter(i => i < cut).length : 0
  if (!count) return { start: 0, cut: 0, html: compacted ?
    '<div class="conversationFold">' + icon("stack") + 'Context compacted</div>' : "" }
  const html = '<button type="button" class="conversationFold" data-action="toggleEarlier" aria-expanded="' +
    !!c.showEarlier + '">' + icon(c.showEarlier ? "down" : "right") +
    (compacted ? "Context compacted · " : "") + count + (count === 1 ? " earlier turn" : " earlier turns") +
    '<span>' + (c.showEarlier ? "Hide" : "Show") + '</span></button>'
  return { start: c.showEarlier ? 0 : cut, cut, html }
}
