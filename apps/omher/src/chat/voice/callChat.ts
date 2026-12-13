// What a voice call reads of its own chat while it runs (useVoiceCall's 140 ms poll): one chat by key, never the
// whole store, and never a copy of its history per tick.
import { getStore, type MessageItem } from "../../state/store";
import { assistantsOf } from "./assistantSummary";

/** What a call's poll reads of its own chat: only `chatKey`'s chat, with no copy of its messages. */
export function chatSnapshot(chatKey: string) {
  const chat = getStore().getState().chats[chatKey];
  if (!chat) return null;
  let activeTool: string | null = null;
  const steps = chat.turn?.steps ?? [];
  for (let i = steps.length - 1; i >= 0; i -= 1) {
    if (steps[i].endedAt !== undefined) continue;
    activeTool = steps[i].name;
    break;
  }
  return {
    running: Boolean(chat.turn),
    streaming: chat.turn?.streaming ?? "",
    activeTool,
    ...assistantsOf(chat.items),
  };
}

/** The chat's user and assistant messages, read once when a live session starts (its history), never per tick. */
export function chatMessages(chatKey: string): MessageItem[] {
  const chat = getStore().getState().chats[chatKey];
  return chat ? chat.items.filter((it): it is MessageItem => it.kind === "user" || it.kind === "assistant") : [];
}
