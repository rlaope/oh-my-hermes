// Moving between the person's own messages in a long chat (Alt+ArrowUp / Alt+ArrowDown with the chat body focused, or
// the arrows on the pinned-message header): which of the person's messages to bring into view next. A message is
// brought to the middle of the view (as a quote's click does), so the reading position is the view's middle line. Pure:
// the caller measures where the middle of each own message's row is in the scrolled column. Behaviour after
// 2rami/kasaterm (MIT) `chat_view_jump_turn`, code written fresh.

/** How far from the view's middle a message's middle may be and still count as the one being read. */
export const OWN_SLACK = 8;

/**
 * The index (in `mids`, the own messages' row middles in scroll coordinates, top to bottom) of the message to move to,
 * or null to stay put (no message that way).
 *
 * `current`: the message the last move went to, while it is still the one being read (-1 otherwise); the next move
 * steps from it, so a second press during the scroll's animation does not read a position half-way. Without it, up is
 * the last message whose middle is above the view's middle, down the first whose middle is below it.
 */
export function ownTarget(mids: number[], viewMid: number, current: number, down: boolean): number | null {
  if (current >= 0 && current < mids.length) {
    const next = current + (down ? 1 : -1);
    return next >= 0 && next < mids.length ? next : null;
  }
  if (down) {
    const i = mids.findIndex((m) => m > viewMid + OWN_SLACK);
    return i >= 0 ? i : null;
  }
  for (let i = mids.length - 1; i >= 0; i--) if (mids[i] < viewMid - OWN_SLACK) return i;
  return null;
}
