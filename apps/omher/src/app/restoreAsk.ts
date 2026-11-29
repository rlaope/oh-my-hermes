// The restore question after an unclean end (lastEnd.ts has the rules, RestorePicker.tsx draws it). At boot,
// resumeBoot.ts hands the saved sessions here instead of restoring them; they are held back (sessions.ts `hold`: no
// program starts, no file of theirs is removed, and the resume snapshot keeps carrying them) until the person answers:
// - Restore selected / Restore all: the rows ticked (all of them) and every saved session the question did not list
//   go through `restore`, the one path a clean start takes; the unticked rows are gone as a closed row is (their
//   history and files are removed by that same restore).
// - Start fresh: nothing comes back. The rows stay held for the undo window closing a row has (Settings › Terminal ›
//   Undo window after closing), with Undo bringing the question back; then `restore` runs with only the sessions the
//   question did not list, and the rows' history and files go as a closed row's do.
// - Decide later (Esc): nothing is restored and nothing removed; the question waits as a Needs-you entry, and at the
//   next start too (ASK_KEY stays pending), until it is answered.
import { useSyncExternalStore } from "react";
import { getSessions } from "../sessions/sessions";
import { readTermSettings } from "../sessions/term/settings";
import { ASK_KEY, chosen, firstTicks, pickRows, type PickRow, type RestoreAsk } from "./lastEnd";
import type { SavedSession } from "./resume";

export interface AskView {
  ask: RestoreAsk;
  rows: PickRow[];
  /** what is ticked (all at first, none after a crash loop); kept while the card is away */
  ticks: ReadonlySet<string>;
  /** the card is shown (false: left for later, or Start fresh's undo window) */
  open: boolean;
  /** Start fresh was picked: until this time (ms since the epoch) Undo brings the card back */
  freshUntil: number | null;
}

let view: AskView | null = null;
let saved: SavedSession[] = [];
let freshTimer: ReturnType<typeof setTimeout> | null = null;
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
export function onAskChange(f: () => void): void {
  subs.add(f);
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

/** The saved sessions held back while the question waits: the resume snapshot keeps them, so nothing is lost. */
export const heldSaved = (): SavedSession[] => (view ? saved : []);

/** Ask about `rows` of `all` (the snapshot's sessions); false when there is nothing to ask about, and the caller
 *  restores as before. */
export function startAsk(ask: RestoreAsk, all: SavedSession[]): boolean {
  const rows = pickRows(all, getSessions().getState().agents, ask.ids);
  if (!rows.length) {
    store({ ...ask, pending: false });
    return false;
  }
  saved = all;
  getSessions().hold(all);
  ask = { ...ask, ids: rows.map((r) => r.id) };
  store(ask);
  set({ ask, rows, ticks: firstTicks(rows, ask.loop), open: true, freshUntil: null });
  return true;
}

function answered(): void {
  if (!view) return;
  store({ ...view.ask, pending: false });
  if (freshTimer) clearTimeout(freshTimer);
  freshTimer = null;
  saved = [];
  set(null);
}

/** The person ticked or unticked rows. */
export function setTicks(ticks: ReadonlySet<string>): void {
  if (view) set({ ...view, ticks: new Set(ticks) });
}

/** Restore the ticked rows (Restore selected) or every row (Restore all). */
export function restoreRows(keep: ReadonlySet<string> | "all"): void {
  if (!view) return;
  const pick = chosen(saved, view.rows, keep === "all" ? new Set(view.rows.map((r) => r.id)) : keep);
  answered();
  getSessions().restore(pick);
}

/** Start fresh: nothing comes back; after the undo window the rows go as closed rows do. */
export function startFresh(): void {
  if (!view || view.freshUntil !== null) return;
  const ms = Math.max(0, readTermSettings().undoClose) * 1000;
  const finish = () => {
    if (!view) return;
    const pick = chosen(saved, view.rows, new Set());
    answered();
    getSessions().restore(pick);
  };
  if (ms === 0) return finish();
  set({ ...view, open: false, freshUntil: Date.now() + ms });
  freshTimer = setTimeout(finish, ms);
}

/** Undo of Start fresh: the card again, as it was. */
export function undoFresh(): void {
  if (!view || view.freshUntil === null) return;
  if (freshTimer) clearTimeout(freshTimer);
  freshTimer = null;
  set({ ...view, open: true, freshUntil: null });
}

/** Decide later: the card closes and waits as a Needs-you entry; nothing is restored or removed. */
export function later(): void {
  if (view?.open) set({ ...view, open: false });
}

/** The Needs-you entry opens the card again. */
export function reopen(): void {
  if (view && !view.open && view.freshUntil === null) set({ ...view, open: true });
}
