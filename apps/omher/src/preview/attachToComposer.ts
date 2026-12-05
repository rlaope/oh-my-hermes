// Insert a formatted Design Mode element block into the active chat or session composer draft.
import { getDraft, setDraft } from "../app/drafts";
import { getSessions } from "../sessions/sessions";
import { getStore } from "../state/store";
import { threadKey } from "../threads/types";
import { appendContextToDraft } from "./designPick";

/** Resolve the composer draft key for whichever chat/session is currently active, or fallback to selectedBot. */
export function activeComposerKey(): string | null {
  const st = getStore().getState();
  if (st.ui.view === "chat" && st.selectedBot) {
    return st.ui.thread ? threadKey(st.selectedBot, st.ui.thread) : st.selectedBot;
  }
  if (st.ui.view === "session" && st.ui.session) {
    const ss = getSessions();
    const rec = ss.getState().list.find((r) => r.id === st.ui.session);
    if (rec) {
      if (rec.status === "draft") return `agent:${rec.id}`;
      const chatKey = ss.chatKey(rec.id);
      if (chatKey) return chatKey;
    }
  }
  return st.selectedBot || null;
}

/** Insert `context` into the active composer's draft so it appears immediately in the textarea ready to send.
 *  Returns true if an active chat/session target was found and updated. */
export function attachContextToActiveComposer(context: string): boolean {
  const key = activeComposerKey();
  if (!key) return false;
  const next = appendContextToDraft(getDraft(key), context);
  setDraft(key, next);
  getStore().dispatch({ type: "ui.draft", bot: key, text: next });
  return true;
}
