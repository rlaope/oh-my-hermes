// Most-recently-used navigation history (bots/threads and terminal sessions) plus per-Space last active session.
// Kept in memory for the current run of the app; `⌘\`` / `Ctrl+Shift+\`` toggles between index 0 and index 1.
import { useEffect, useSyncExternalStore } from "react";
import { pathKey } from "../sessions/folders";
import { getSessions } from "../sessions/sessions";
import { useStore } from "../state/store";

export type MruEntry =
  | { kind: "bot"; bot: string; thread?: string | null; at: number }
  | { kind: "session"; session: string; cwd?: string; at: number };

/** Distributive Omit<MruEntry, "at"> so both union members preserve their fields. */
export type MruInput = MruEntry extends infer T ? (T extends MruEntry ? Omit<T, "at"> : never) : never;

const MAX_MRU = 24;

let entries: MruEntry[] = [];
const lastBySpace = new Map<string, string>();
const listeners = new Set<() => void>();

function emit(): void {
  for (const fn of listeners) fn();
}

function sameEntry(a: MruEntry, b: MruInput): boolean {
  if (a.kind !== b.kind) return false;
  if (a.kind === "bot" && b.kind === "bot") {
    return a.bot === b.bot && (a.thread ?? null) === (b.thread ?? null);
  }
  if (a.kind === "session" && b.kind === "session") {
    return a.session === b.session;
  }
  return false;
}

/** Record `entry` as the most recently visited target (deduping same bot+thread or same session, cap 24).
 *  For sessions with a `cwd`, also updates the Space's last active session keyed by normalized `pathKey(cwd)`. */
export function recordMru(entry: MruInput): void {
  const at = Date.now();
  const full: MruEntry =
    entry.kind === "bot"
      ? { kind: "bot", bot: entry.bot, ...(entry.thread !== undefined ? { thread: entry.thread } : {}), at }
      : { kind: "session", session: entry.session, ...(entry.cwd !== undefined ? { cwd: entry.cwd } : {}), at };

  if (full.kind === "session" && full.cwd) {
    const key = pathKey(full.cwd);
    if (key) lastBySpace.set(key, full.session);
  }

  const rest = entries.filter((e) => !sameEntry(e, entry));
  entries = [full, ...rest].slice(0, MAX_MRU);
  emit();
}

/** The most recently visited entry (index 0), e.g. for returning from a non-MRU view (Settings/Tasks). */
export function latestMru(): MruEntry | null {
  return entries[0] ?? null;
}

/** The entry right before the current top (index 1), for MRU back-and-forth toggling (`⌘\`` / `Ctrl+Shift+\``). */
export function previousMru(): MruEntry | null {
  return entries[1] ?? null;
}

/** Recent MRU entries, newest first. */
export function recentMru(limit?: number): MruEntry[] {
  if (limit === undefined) return [...entries];
  return entries.slice(0, Math.max(0, limit));
}

/** The last visited session id in the Space for `cwd` (matched via `pathKey`), or null. */
export function lastSessionForSpace(cwd: string): string | null {
  const key = pathKey(cwd);
  return key ? (lastBySpace.get(key) ?? null) : null;
}

export function subscribeMru(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

/** Reactive snapshot of the MRU list (for pickers). */
export function useMru(): readonly MruEntry[] {
  return useSyncExternalStore(subscribeMru, () => entries, () => entries);
}

/** Tracks the currently open bot/thread chat or terminal session into the MRU stack. */
export function useMruTracker(): void {
  const s = useStore();
  const view = s.ui.view;
  const bot = s.selectedBot;
  const thread = s.ui.thread;
  const session = s.ui.session;
  const ssStore = getSessions();
  const sessionCwd = useSyncExternalStore(
    ssStore.subscribe,
    () => (view === "session" && session ? ssStore.getState().list.find((r) => r.id === session)?.cwd : undefined),
    () => undefined,
  );

  useEffect(() => {
    if (view === "chat" && bot) {
      recordMru({ kind: "bot", bot, thread: thread ?? null });
    } else if (view === "session" && session) {
      recordMru({ kind: "session", session, ...(sessionCwd ? { cwd: sessionCwd } : {}) });
    }
  }, [view, bot, thread, session, sessionCwd]);
}

/** Tests: clear all recorded MRU and per-Space state. */
export function resetMruForTest(): void {
  entries = [];
  lastBySpace.clear();
  emit();
}
