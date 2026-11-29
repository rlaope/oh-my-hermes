// The "Handed to <bot>" card's state (BOUNDARY rule 58): how the first turn of the thread it started goes, read from
// that thread's own events as the store reduces them, and from what ends a turn without an event (the connection
// dropping, the bot going offline, no turn starting after the send, the thread read again, the first send refused).
// Pure; the store keeps the card in the origin chat and a
// map from the thread's chat key to it, in the page only.
import type { BridgeEvent } from "../lib/protocol";
import type { Chat, HandoffItem } from "../state/store";

/** The answer the target thread gave to the handed text: its last bot answer (the thread is new, made for it; not a
 *  mid-turn command's output, not a question's context row). */
function lastAnswer(target: Chat | undefined): string {
  const items = target?.items ?? [];
  for (let i = items.length - 1; i >= 0; i--) {
    const it = items[i];
    if (it.kind === "assistant" && !it.command && !it.id.startsWith("clarify-note-") && it.text.trim()) return it.text;
  }
  return "";
}

const open = (card: HandoffItem) => card.phase === "working" || card.phase === "waiting";

/** The bridge connection dropped, or the target bot went offline (`bot.status`; for a thread whose turn had not
 *  started the bridge sends nothing else): the thread's turn is no longer seen, so the card stops, marked `lost` so
 *  the thread's next read, or its turn starting after all, settles it. */
export function handoffLost(card: HandoffItem, error: string): HandoffItem {
  return open(card) ? { ...card, phase: "stopped", outcome: "interrupted", error, lost: true } : card;
}

/** The handed text went out PENDING_TURN_MS ago (or the held one did) and no turn started in the thread: nothing is
 *  waiting to go there and none runs, so the card stops as lost instead of working forever. A turn starting later, or
 *  the thread's next read, settles it. */
export function handoffIdle(card: HandoffItem, target: Chat | undefined): HandoffItem {
  const quiet = !!target && !target.turn && !target.pendingTurn && !target.queue?.length && !target.stale && !target.steering;
  return card.phase === "working" && quiet ? handoffLost(card, "") : card;
}

/** The target thread was read again (`target`: its chat after the read) after the connection dropped and stopped the
 *  card (`lost`), when no event may tell how its turn went: still running, the card works on; else it is done with the
 *  answer the thread holds, or stopped when it holds none. A card the drop did not stop is left to the thread's own
 *  events: a read between the handed text's send and its turn's start sees neither a turn nor an answer yet. */
export function handoffOpened(card: HandoffItem, target: Chat | undefined): HandoffItem {
  if (!card.lost) return card;
  const { lost: _l, outcome: _o, error: _e, ...base } = card;
  if (target?.turn) return { ...base, phase: "working" };
  const answer = lastAnswer(target);
  return answer ? { ...base, phase: "done", answer } : { ...base, phase: "stopped", outcome: "ended" };
}

/** A send into the target thread was refused while no turn runs there: the handed text never started one. */
export function handoffFailed(card: HandoffItem, target: Chat | undefined, error: string): HandoffItem {
  return open(card) && !target?.turn ? { ...card, phase: "stopped", outcome: "error", error } : card;
}

/** The card after one event of the target thread (`target`: that thread's chat with the event already applied). The
 *  first turn's end settles it: later turns there do not change it, and nothing goes back by itself. */
export function handoffStep(card: HandoffItem, ev: BridgeEvent, target: Chat | undefined): HandoffItem {
  // stopped with no event to say so (lost), then the thread's turn starts: it runs after all
  if (card.lost && ev.event === "turn.start") {
    const { lost: _l, outcome: _o, error: _e, ...base } = card;
    return { ...base, phase: "working" };
  }
  if (!open(card)) return card;
  switch (ev.event) {
    case "approval.request":
    case "clarify.request":
      return card.phase === "waiting" ? card : { ...card, phase: "waiting" };
    // the person answered in the thread and the bot goes on
    case "turn.start":
    case "tool.start":
    case "tool.end":
    case "delta":
    case "message":
    case "prompt.expired":
      return card.phase === "waiting" ? { ...card, phase: "working" } : card;
    case "turn.end":
      if (ev.outcome === "done" && !ev.error) return { ...card, phase: "done", answer: lastAnswer(target) };
      return { ...card, phase: "stopped", outcome: ev.outcome, ...(ev.error ? { error: ev.error } : {}) };
    default:
      return card;
  }
}
