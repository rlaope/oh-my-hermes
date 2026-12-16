// The chat timeline's reading position per conversation, kept for this app session only: leaving a chat for
// another bot/thread/session or another page and coming back returns to where the person was reading.
//
// Keyed by the Timeline's chat key (its `bot.name`: a bot's own name, `fold:<bot>:<thread>`, or a SESSIONS chat key).
// A conversation left while following the bottom keeps `pinned: true`, so returning still starts at the live tail
// (new messages that arrived meanwhile included). The map holds one small entry per visited conversation and is not
// persisted: a page reload starts fresh. Callers removing a conversation may `forgetScroll(key)`; `clearScroll` is
// for tests.
export type SavedScroll = { top: number; pinned: boolean };

const saved = new Map<string, SavedScroll>();

/** The position a conversation was last left at, or undefined when it has not been left yet. */
export function getScroll(key: string): SavedScroll | undefined {
  return saved.get(key);
}

/** Remember where a conversation was left: its scrollTop and whether it was following the bottom. */
export function saveScroll(key: string, pos: SavedScroll): void {
  saved.set(key, pos);
}

/** Drop one conversation's entry (its chat was deleted or a room disbanded). */
export function forgetScroll(key: string): void {
  saved.delete(key);
}

/** Forget every conversation (tests only). */
export function clearScroll(): void {
  saved.clear();
}
