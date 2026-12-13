// A chat's assistant-reply count and newest reply, memoized by its `items` array, for a voice call's 140 ms poll.
// Pure: it imports only types, so the store's reducer can carry a summary forward (carryAssistants) without an
// import cycle, and the mobile build's voice aliases (which rebind "../../state/store") never reach it.
import type { ChatItem, MessageItem } from "../../state/store";

export type Assistants = { assistantCount: number; lastAssistant: MessageItem | null };

const byItems = new WeakMap<readonly ChatItem[], Assistants>();

export function assistantsOf(items: readonly ChatItem[]): Assistants {
  const known = byItems.get(items);
  if (known) return known;
  let assistantCount = 0;
  let lastAssistant: MessageItem | null = null;
  for (const it of items) {
    if (it.kind !== "assistant") continue;
    assistantCount += 1;
    lastAssistant = it;
  }
  const found = { assistantCount, lastAssistant };
  byItems.set(items, found);
  return found;
}

/** For a reducer step that copied `items` without touching a user or assistant row (a streamed delta patching the
 *  live activity row): the copy keeps the summary already worked out for the original, so the poll does not rescan. */
export function carryAssistants(from: readonly ChatItem[], to: readonly ChatItem[]) {
  if (from === to) return;
  const known = byItems.get(from);
  if (known) byItems.set(to, known);
}
