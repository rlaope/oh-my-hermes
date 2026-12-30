// Unsent text of a panel's own prompts (/btw, a subagent steer), kept apart from the composer's drafts.ts: in memory
// only, never in the resume snapshot, and gone when the panel closes.
import { useRef, useState } from "react";
import { bridgeErrorText } from "../lib/bridge";
import { folderKey, useStore } from "./store";

/** `rev` counts edits: text changed and changed back while a request is out is still a new draft. */
type Draft = { text: string; rev: number; sending: boolean };
/** One conversation's drafts. A request keeps the scope it left from, so its late reply never reaches another one. */
type Scope = { id: string | null; seq: number; drafts: Map<string, Draft> };

/** Drafts by `name` for the conversation shown at `bot` / `session`, each with one request out at a time. */
export function usePromptDrafts(bot: string, session?: string) {
  const key = session ? folderKey(bot, session) : bot;
  const chat = useStore().chats[key];
  const id = chat?.sessionId ?? null;
  const seq = chat?.resetSeq ?? 0;
  const scopes = useRef(new Map<string, Scope>());
  const current = useRef<Scope | null>(null);
  const [, setDrawn] = useState(0);
  const redraw = () => setDrawn((n) => n + 1);

  let found = scopes.current.get(key);
  // a reset or a replaced session is another conversation; an id that only became known (the chat opened) is not
  if (!found || found.seq !== seq || (found.id && id && found.id !== id)) {
    found = { id, seq, drafts: new Map() };
    scopes.current.set(key, found);
  }
  found.id ??= id;
  const scope = found;
  current.current = scope;

  /** Whether the conversation of this render is still the one on screen. */
  const shown = () => current.current === scope;
  return {
    shown,
    text: (name: string) => scope.drafts.get(name)?.text ?? "",
    sending: (name: string) => !!scope.drafts.get(name)?.sending,
    edit: (name: string, text: string) => {
      const draft = scope.drafts.get(name) ?? { text, rev: 0, sending: false };
      draft.text = text;
      draft.rev++;
      scope.drafts.set(name, draft);
      redraw();
    },
    /** Sends the draft once. It is cleared only when `send` says it was taken and nobody edited it meanwhile. */
    submit: async (
      name: string,
      send: (text: string) => Promise<{ sent: boolean; note: string }>,
      say: (note: string | null) => void,
    ) => {
      const draft = scope.drafts.get(name);
      if (!draft || draft.sending || !draft.text.trim()) return;
      const rev = draft.rev;
      draft.sending = true;
      say(null);
      redraw();
      let note: string;
      try {
        const reply = await send(draft.text.trim());
        if (reply.sent && draft.rev === rev) draft.text = "";
        note = reply.note;
      } catch (e) {
        note = bridgeErrorText(e);
      }
      draft.sending = false;
      if (shown()) say(note);
      redraw();
    },
  };
}
