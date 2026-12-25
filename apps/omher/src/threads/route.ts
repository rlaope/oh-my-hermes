// Which message a "Send this to <thread>?" card is about (bridge `thread.route`). A bot may answer with the route block
// alone, so there can be no answer row to look above, and the next message's turn may already run when the card comes.
// The card moves that message and its files, so a wrong one is worse than no card.
import type { ActivityItem, Chat, ChatItem, MessageItem, Turn } from "../state/store";
import type { ThreadEvent } from "./types";

export type RouteEvent = Extract<ThreadEvent, { event: "thread.route" }>;
export type RoutedMessage = Pick<MessageItem, "text" | "files"> & { turnId?: string };

/** The message, null when it cannot be told, or "later" while a send has not come back with the name that decides it. */
export function routedMessage(chat: Chat, ev: RouteEvent): RoutedMessage | "later" | null {
  if (ev.steer) return { text: ev.steer };
  if (!ev.input_id && !ev.admission_key) return unnamedMessage(chat, ev);
  const users = chat.items.filter((i): i is MessageItem => i.kind === "user");
  const other = (named: string | undefined, has: string | undefined) => !!named && !!has && named !== has;
  const hits = users.filter((i) => (!!ev.input_id && i.inputId === ev.input_id) || (!!ev.admission_key && i.admissionKey === ev.admission_key));
  if (hits.length) return hits.some((i) => other(ev.input_id, i.inputId) || other(ev.admission_key, i.admissionKey)) ? null : hits[0]!;
  // `chat.send` answers with the names; the turn it started can be over before that answer is here
  const unanswered = users.some((i) => i.id.startsWith("local-") && !i.held && !i.steered && !i.error && !i.inputId);
  return unanswered ? "later" : null;
}

/** An older bridge on another computer names no message. Then it is the one that started the turn the card came from,
 *  and none when that turn cannot be told. With no turn of the card's on this page (a chat read back), it is the message
 *  right above that answer, or the last one when no turn was seen at all. */
function unnamedMessage(chat: Chat, ev: RouteEvent): RoutedMessage | null {
  const wrote = chat.items.find((i): i is ActivityItem => i.kind === "activity" && i.turn.answerId === ev.message);
  const answer = chat.items.findIndex((i) => i.kind === "assistant" && i.id === ev.message);
  const withTurn = (msg: MessageItem | null, turnId?: string): RoutedMessage | null =>
    msg ? (turnId ? { text: msg.text, files: msg.files, turnId } : msg) : null;
  // a steer taken after the answer pulls the turn's row down with it, below the answer
  if (answer >= 0 && (!wrote || answer < chat.items.indexOf(wrote))) return withTurn(startAbove(chat, answer), wrote?.turn.id);
  if (wrote) return withTurn(startOf(chat, wrote.turn), wrote.turn.id);
  if (!chat.turn && !chat.lastTurn) return startAbove(chat, chat.items.length);
  const turn = likelyWriter(chat, ev);
  return turn ? withTurn(startOf(chat, turn), turn.id) : null;
}

/** The turn a card comes from when no turn here has its answer. A bare block is sent as its turn ends, so its card can
 *  come just after the next turn's start: the running turn or the one before, or null when either could be it. */
function likelyWriter(chat: Chat, ev: RouteEvent): Turn | null {
  const { turn: live, lastTurn: last } = chat;
  // the card carries the id of its turn's answer, except for a block written mid-turn (`turn-…`): a turn with another
  // answer did not send it, whatever it streamed. `…-a` is an answer only this page named: nothing to compare
  const midTurn = ev.message.startsWith("turn-");
  const answered = (t: Turn) => !!t.answerId && t.answerId !== `${t.id}-a`;
  if (live && answered(live)) return midTurn ? live : null; // its answer came, so its own card is due
  // a turn sends one card, as it ends: the one before is out once it failed, or already got a card
  const before = last?.outcome === "done" && (midTurn || !answered(last)) ? last : null;
  const sent = !!before && chat.items.some((i) =>
    i.kind === "threadRoute" && (i.turnId !== undefined ? i.turnId === before.id : i.ts * 1000 >= before.startedAt),
  );
  if (!live) return sent ? null : before;
  const streamed = (t: Turn) => t.streaming.includes("omher-thread-route") && t.streaming.includes(JSON.stringify(ev.thread));
  if (!before || streamed(live)) return live;
  return !sent && streamed(before) ? before : null;
}

/** A person's row that reached the bot: not held here, waiting in Hermes' queue, on its way, failed or in doubt. */
const read = (chat: Chat, i: ChatItem): i is MessageItem =>
  i.kind === "user" && i.id !== chat.pendingTurn &&
  !(i.held || i.waiting || i.wait || i.goalWait || i.error || i.steerPending || i.steerUnknown);

/** What `turn` answers: the last steer it took before its answer, else the message that started it. */
function startOf(chat: Chat, turn: Turn): MessageItem | null {
  const at = chat.items.findIndex((i) => i.kind === "activity" && i.id === turn.id);
  if (at < 0) return null;
  let said = startAbove(chat, at);
  for (const i of chat.items.slice(at + 1)) {
    if (i.kind === "activity" || (i.kind === "assistant" && i.id === turn.answerId)) break;
    if (!read(chat, i)) continue;
    if (!i.steered) break; // the next turn's message
    said = i;
  }
  return said;
}

/** The message right above row `end`, no further than the turn before it (that turn's row, or its answer): a steer, as
 *  the live row of a turn moves below each it takes, else the send. Null when there is none (a turn the bot started
 *  itself), and when more than one was sent: either may be it. */
function startAbove(chat: Chat, end: number): MessageItem | null {
  let start: MessageItem | null = null;
  let steer: MessageItem | null = null;
  for (const i of chat.items.slice(0, end).reverse()) {
    if (i.kind === "activity" || (i.kind === "assistant" && !i.command)) break;
    if (!read(chat, i)) continue;
    if (i.steered) {
      if (!start) steer ??= i;
    } else if (start) return null;
    else start = i;
  }
  return steer ?? start;
}
