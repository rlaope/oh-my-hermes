// The restore question after an unclean end (lastEnd.ts has the rules, RestorePicker.tsx draws it). At boot,
// resumeBoot.ts restores every saved session the question does not list (chat sessions, drafts, rows made after an
// earlier Decide later), as a clean start does, and hands the listed TERMINALS rows here; they are held back
// (sessions.ts `hold`: no program starts, no file of theirs is removed, and the resume snapshot keeps carrying them)
// until the person answers:
// - Restore selected / Restore all: the rows ticked (all of them) come back through `restoreHeld`, the same per-row
//   path a clean start takes, and nothing that came back at boot is pruned.
// - The rows that do not come back (the unticked ones; every row on Start fresh) stay held for the undo window closing
//   a row has (Settings › Terminal › Undo window after closing), with Undo bringing the question back for them; then
//   they go as a closed row goes (`dropHeld`: their history, files and Program Resume record). While the session ends
//   (sessionEnd.ts) they do not go: the snapshot saved for the end still lists them, so they stay held and the
//   question stays open for the next start.
// - Decide later (Esc): nothing is restored and nothing removed; the question waits as a Needs-you entry, and at the
//   next start too (ASK_KEY stays pending, naming the rows it holds), until it is answered.
import { useSyncExternalStore } from "react";
import { getSessions } from "../sessions/sessions";
import { readTermSettings } from "../sessions/term/settings";
import { sessionEnding } from "./sessionEnd";
import { ASK_KEY, firstTicks, pickRows, type PickRow, type RestoreAsk } from "./lastEnd";
import type { SavedSession } from "./resume";

export interface AskView {
  ask: RestoreAsk;
  rows: PickRow[];
  /** what is ticked (all at first, none after a crash loop); kept while the card is away */
  ticks: ReadonlySet<string>;
  /** the card is shown (false: left for later, or the undo window of rows not restored) */
  open: boolean;
  /** rows not restored by an answer: until this time (ms since the epoch) Undo brings the card back for them */
  goneUntil: number | null;
  /** that answer was Start fresh (nothing came back) */
  fresh: boolean;
}

/** While the session ends, the rows an answer let go are looked at again this often. */
export const ENDING_RETRY_MS = 1_000;

let view: AskView | null = null;
/** the held rows, as they were saved */
let saved: SavedSession[] = [];
let goneTimer: ReturnType<typeof setTimeout> | null = null;
const subs = new Set<() => void>();

function set(next: AskView | null): void {
  view = next;
  for (const f of subs) f();
}

function store(a: RestoreAsk): void {
  try {
    localStorage.setItem(ASK_KEY, JSON.stringify(a));
  } catch {
    /* no storage: the question is not asked again at the next start */
  }
}

/** `f` runs whenever the question changes (resumeBoot.ts saves the snapshot again: an answer drops the held rows). */
export function onAskChange(f: () => void): () => void {
  subs.add(f);
  return () => {
    subs.delete(f);
  };
}

/** The question now (null: none). */
export const askView = (): AskView | null => view;

export function useRestoreAsk(): AskView | null {
  return useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => subs.delete(f);
    },
    askView,
    askView,
  );
}

/** The rows held back while the question waits: the resume snapshot keeps them, so nothing is lost. */
export const heldSaved = (): SavedSession[] => (view ? saved : []);

/** Ask about the TERMINALS rows of `all` (the snapshot's sessions) the question lists, and hold them back; their ids,
 *  or null when there is nothing to ask about. The caller restores the rest at once (everything, on null). */
export function startAsk(ask: RestoreAsk, all: SavedSession[]): ReadonlySet<string> | null {
  const rows = pickRows(all, getSessions().getState().agents, ask.ids);
  if (!rows.length) {
    store({ ...ask, pending: false });
    return null;
  }
  const ids = new Set(rows.map((r) => r.id));
  saved = all.filter((s) => ids.has(s.id));
  getSessions().hold(saved);
  ask = { ...ask, ids: [...ids] };
  store(ask);
  set({ ask, rows, ticks: firstTicks(rows, ask.loop), open: true, goneUntil: null, fresh: false });
  return ids;
}

function finished(): void {
  if (!view) return;
  store({ ...view.ask, pending: false });
  if (goneTimer) clearTimeout(goneTimer);
  goneTimer = null;
  saved = [];
  set(null);
}

/** The person ticked or unticked rows. */
export function setTicks(ticks: ReadonlySet<string>): void {
  if (view) set({ ...view, ticks: new Set(ticks) });
}

/** The answer: the rows in `keep` come back now; the rest go after the undo window, unless Undo asks again. */
function answer(keep: ReadonlySet<string>): void {
  if (!view || view.goneUntil !== null) return;
  const back = saved.filter((s) => keep.has(s.id));
  const goneRows = view.rows.filter((r) => !keep.has(r.id));
  getSessions().restoreHeld(back);
  saved = saved.filter((s) => !keep.has(s.id));
  if (!goneRows.length) return finished();
  const ids = goneRows.map((r) => r.id);
  const drop = () => {
    goneTimer = null;
    // the session is ending (a quit, a logoff): the snapshot saved for it still lists these rows, so they stay held
    // and the question stays open for the next start instead of losing their history and files under it; an end
    // that is called off lets them go a moment later
    if (sessionEnding()) {
      goneTimer = setTimeout(drop, ENDING_RETRY_MS);
      return;
    }
    getSessions().dropHeld(ids);
    finished();
  };
  const ms = Math.max(0, readTermSettings().undoClose) * 1000;
  if (ms === 0 && !sessionEnding()) return drop();
  // until the window ends the question is still open for these rows (a quit meanwhile asks again at the next start)
  const ask = { ...view.ask, ids };
  store(ask);
  set({ ...view, ask, rows: goneRows, ticks: new Set([...view.ticks].filter((id) => ids.includes(id))), open: false, goneUntil: Date.now() + ms, fresh: back.length === 0 });
  goneTimer = setTimeout(drop, ms);
}

/** Restore the ticked rows (Restore selected) or every row (Restore all). */
export function restoreRows(keep: ReadonlySet<string> | "all"): void {
  if (view) answer(keep === "all" ? new Set(view.rows.map((r) => r.id)) : keep);
}

/** Start fresh: nothing comes back; after the undo window the rows go as closed rows do. */
export function startFresh(): void {
  answer(new Set());
}

/** Undo within the window: the card again, for the rows that did not come back. */
export function undoGone(): void {
  if (!view || view.goneUntil === null) return;
  if (goneTimer) clearTimeout(goneTimer);
  goneTimer = null;
  set({ ...view, open: true, goneUntil: null, fresh: false });
}

/** Decide later: the card closes and waits as a Needs-you entry; nothing is restored or removed. */
export function later(): void {
  if (view?.open) set({ ...view, open: false });
}

/** The Needs-you entry opens the card again. */
export function reopen(): void {
  if (view && !view.open && view.goneUntil === null) set({ ...view, open: true });
}
