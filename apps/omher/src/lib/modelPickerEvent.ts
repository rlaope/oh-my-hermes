// `/model` typed in a bot's chat opens the chat's composer model picker instead of going to the bot as a message,
// during a turn too, as Claude Code's `/model` does: a pick made while a turn runs is Hermes' deferred switch, from
// the next turn (the picker says so). The store sends this event; the picker (chat/model/ModelPicker.slot.tsx)
// listens and opens above its composer pill (or an explicitly supplied anchor).

export const OPEN_MODEL_PICKER = "omher:open-model-picker";

export interface OpenModelPickerDetail {
  chat: string;
  anchor?: HTMLElement | null;
  side?: "top" | "bottom";
  toggle?: boolean;
}

/** Ask the model picker of a chat to open: `chat` is the bot's name for its main chat, a thread's chat key
 *  (`fold:<bot>:<thread>`) for that thread's own picker. Pass `opts.anchor` to open anchored above/below a trigger. */
export function openModelPicker(
  chat: string,
  opts?: { anchor?: HTMLElement | null; side?: "top" | "bottom"; toggle?: boolean },
): void {
  if (typeof window === "undefined") return;
  const detail: string | OpenModelPickerDetail = opts ? { chat, ...opts } : chat;
  window.dispatchEvent(new CustomEvent<string | OpenModelPickerDetail>(OPEN_MODEL_PICKER, { detail }));
}
