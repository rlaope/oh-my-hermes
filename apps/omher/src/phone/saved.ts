// What a phone keeps between two openings of the page: the unsent text of its chats. It used to keep the terminals it had
// open too; those stay on the computer and are no longer listed here. Nothing in this file talks to the computer, so
// clearing the list closes nothing there.
import { allDrafts, loadDrafts, onDraftChange, saveDraft } from "../app/drafts";
import { readDraftEdits, saveDraftEdits, takeOlderEdits } from "../app/draftEdits";
import { dropTermOutbox } from "../chat/offlineOutbox";
import { buildResume, parseResume, RESUME_KEY, type ResumeSnap } from "../app/resume";

/** A saved state with every terminal taken out: the list, the one that was open, and what was typed to them. */
export function withoutTerminals(snap: ResumeSnap): ResumeSnap {
  return {
    ...snap,
    view: "chat",
    session: null,
    panelOpen: false,
    runsFull: false,
    runId: null,
    sessions: [],
    drafts: Object.fromEntries(Object.entries(snap.drafts).filter(([k]) => !k.startsWith("agent:") && !k.startsWith("term:"))),
  };
}

/** What is stored. `keyed` marks a snapshot of this version; one without it has news for the chats' own keys. */
const read = (): ResumeSnap | null => {
  try {
    const raw = localStorage.getItem(RESUME_KEY);
    const saved = parseResume(raw);
    const snap = saved && withoutTerminals(saved);
    if (snap && !JSON.parse(raw!).keyed) takeOlderEdits(snap.drafts);
    return snap;
  } catch {
    return null;
  }
};
const putSaved = (snap: ResumeSnap | null) => {
  try {
    if (snap) localStorage.setItem(RESUME_KEY, JSON.stringify({ ...snap, keyed: true }));
    else localStorage.removeItem(RESUME_KEY);
  } catch {
    /* no storage: the page works, unsent text ends with it */
  }
};

/** What this page last knew to be stored, so it writes only the text that changed here. */
let stored: ResumeSnap["drafts"] = {};

/** Before the store reads anything: an old state loses its terminals, one that cannot be read is dropped. Messages an
 *  older omher kept on this phone for a terminal go too; nothing here could send or show them. */
export function openSaved(): void {
  void dropTermOutbox().catch(() => undefined);
  const next = read();
  putSaved(next);
  loadDrafts((stored = readDraftEdits(next?.drafts ?? {})));
}

/** Saves the unsent text a moment after it changes, and at once when the page goes away. */
export function keepDrafts(bots: () => { selected: string | null; names: string[] }): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const save = () => {
    clearTimeout(timer);
    timer = undefined;
    const { selected, names } = bots();
    if (!names.length) return; // the bot list is not in yet: whose text it is cannot be told, so nothing is dropped
    const drafts = Object.fromEntries(Object.entries(allDrafts()).map(([k, v]) => [k, saveDraft(v)]));
    read();
    saveDraftEdits(stored, drafts);
    // every chat with text counts as listed: a bot whose computer is off now has its text later
    putSaved(buildResume({ bot: selected, bots: [...names, ...Object.keys(drafts)], view: "home", session: null, panelOpen: false, panelTab: "details", runsFull: false, runId: null, drafts, sessions: [], messages: () => undefined }, Date.now()));
  };
  const off = onDraftChange(() => {
    timer ??= setTimeout(save, 400);
  });
  const leave = () => {
    if (timer) save();
  };
  window.addEventListener("pagehide", leave);
  document.addEventListener("visibilitychange", leave);
  return () => {
    off();
    leave();
    window.removeEventListener("pagehide", leave);
    document.removeEventListener("visibilitychange", leave);
  };
}
