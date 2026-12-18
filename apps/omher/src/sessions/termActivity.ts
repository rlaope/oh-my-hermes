// What a terminal's output says about it, per session: when output last flowed (`lastOut`), whether that output
// means work (its `beats` and the person's last key, `keyAt`: workSignal.ts), the last line its screen shows with text
// (`lastLine`) and the title it set (`oscTitle`). These change while a program prints, hidden or not,
// so they live here and not in the sessions list: a change notifies the one session's readers (its TERMINALS row,
// its collapsed folder's spinner) and never re-renders the list or its other rows.
import { useEffect, useState } from "react";
import { outputWorking, outputWorkingHeld, workChangeAt, type Beat } from "./workSignal";

export interface TermAct {
  /** ms since epoch of the terminal's last output (throttled): the row's age label and "it printed since" checks. Any
   *  output moves it, the echo of a key too; it never says the program works (`beats` does). */
  lastOut?: number;
  /** The recent output that drew something (workSignal.ts `addBeat`): whether the program works. */
  beats?: readonly Beat[];
  /** ms since epoch of the person's last key or paste in this terminal: output just after it is its echo. */
  keyAt?: number;
  /** ms since epoch of the person's last Enter there: a Claude Code or Codex turn counts as open for a moment after it
   *  (agentState.ts). */
  enterAt?: number;
  /** The last line the terminal shows with text on it (read from its own screen, throttled): the card's second line. */
  lastLine?: string;
  /** The window title the program set (OSC 0/2), when it set one: the second line while nothing is printed yet. */
  oscTitle?: string;
  /** The folder its shell last reported (OSC 7), when it reported one: the row's folder, which the start folder was. */
  cwd?: string;
  /** A program other than the session's own runs in front of it (fg.ts `other`: a command its shell runs, or a CLI). */
  fgOther?: boolean;
  /** The shell could not tell what is in front of it (fg.ts `unsure`; `fgOther` is set with it). */
  fgUnsure?: boolean;
  /** Its program reports progress (OSC 9;4 working) and has not reported done: the row shows it working. */
  progress?: boolean;
  /** ms since epoch this run of the terminal's program began (a Restart or a restore starts another): a Claude Code
   *  hook record from before it is of an earlier run (agentState.ts, rule 66). */
  runAt?: number;
  /** ms since epoch the current unbroken busy streak began (working output or progress without a break): the split
   *  card's elapsed time. A break ends the streak; the next work starts a new one. */
  busySince?: number;
}

const NONE: TermAct = Object.freeze({});

export function createTermActivity() {
  const acts = new Map<string, TermAct>();
  const subs = new Map<string, Set<() => void>>();
  const notify = (id: string) => {
    const listeners = subs.get(id);
    if (listeners) for (const fn of [...listeners]) fn();
  };
  return {
    get: (id: string): TermAct => acts.get(id) ?? NONE,
    /** Set fields of session `id`; its readers hear of it only when a value changed, and not at all when `quiet` (a
     *  new beat that changes nothing they show: they read it when they next look, as their clock makes them). */
    patch(id: string, p: TermAct, quiet = false) {
      const cur = acts.get(id) ?? NONE;
      if (!(Object.keys(p) as (keyof TermAct)[]).some((k) => cur[k] !== p[k])) return;
      acts.set(id, { ...cur, ...p });
      if (!quiet) notify(id);
    },
    forget(id: string) {
      if (acts.delete(id)) notify(id);
    },
    subscribe(id: string, fn: () => void): () => void {
      let set = subs.get(id);
      if (!set) subs.set(id, (set = new Set()));
      set.add(fn);
      return () => {
        set.delete(fn);
        if (set.size === 0 && subs.get(id) === set) subs.delete(id);
      };
    },
  };
}

export type TermActivityStore = ReturnType<typeof createTermActivity>;

/** The app's one store (session ids are unique for the page's life). */
export const termActs: TermActivityStore = createTermActivity();

/** The program works at `now`: it reports progress (OSC 9;4, until it reports done), or its output means work
 *  (workSignal.ts: echo, idle animation and a 1 Hz status line do not). Decisions read this: a bot's prompt typed
 *  in, the status file's `working`, the restart warning. */
export const flowing = (a: TermAct, now: number): boolean => !!a.progress || outputWorking(a.beats, a.keyAt, now);

/** `flowing` as the person sees it, held through a CLI's quiet seconds mid-run (workSignal.ts `outputWorkingHeld`):
 *  the row's spinner and lane, a collapsed folder's spinner, the split card's working edge and elapsed time, the chat
 *  chip's dot and keep-awake read this. */
export const flowingShown = (a: TermAct, now: number): boolean => !!a.progress || outputWorkingHeld(a.beats, a.keyAt, now);

/** When `flowing` can next change by the clock alone: Infinity while progress holds it (a report changes it). */
const flowChangeAt = (a: TermAct, now: number): number => (a.progress ? Infinity : workChangeAt(a.beats, a.keyAt, now));

/** The busy streak's start once work is seen at `now`: kept while `prev` was still working, else now. */
export const nextBusySince = (prev: TermAct, now: number): number => (flowingShown(prev, now) && prev.busySince !== undefined ? prev.busySince : now);

/** Which label `ageOf(at, now)` shows ("now", "5m", "3h", "2d"), as a key: equal keys, equal labels. */
export function ageBucket(at: number, now: number): string {
  const s = Math.max(0, Math.floor((now - at) / 1000));
  if (s < 3600) return s < 60 ? "now" : `m${Math.floor(s / 60)}`;
  return s < 86_400 ? `h${Math.floor(s / 3600)}` : `d${Math.floor(s / 86_400)}`;
}

/** When the age label of `at` next reads differently, after `now`: ms since epoch. */
export function ageChangeAt(at: number, now: number): number {
  const s = Math.max(0, Math.floor((now - at) / 1000));
  const step = s < 3600 ? 60 : s < 86_400 ? 3600 : 86_400;
  return at + (Math.floor(s / step) + 1) * step * 1000;
}

/** What a TERMINALS row shows from its activity at `now` (spinner, age label, second line), as a key. */
export function faceKey(a: TermAct, startedAt: number, now: number): string {
  return `${flowingShown(a, now) ? 1 : 0}|${ageBucket(a.lastOut ?? startedAt, now)}|${a.lastLine ?? ""}|${a.oscTitle ?? ""}|${a.cwd ?? ""}`;
}

/** When `faceKey` next changes by the clock alone (the spinner stops, the age label steps): ms since epoch. */
export function nextFaceAt(a: TermAct, startedAt: number, now: number): number {
  const age = ageChangeAt(a.lastOut ?? startedAt, now);
  // progress holds the spinner until the program says otherwise (a store change), not until a time; work that is
  // not working yet starts only with a new beat (a store change)
  return flowingShown(a, now) ? Math.min(age, flowChangeAt(a, now)) : age;
}

/** Session `id`'s activity, read at render time with the time it was read. The row re-renders only when what it shows
 *  changes: its spinner, its age label or its second line. While `ticking`, the clock moves it (the spinner stops
 *  once the output stops meaning work, the age label steps); a program that keeps printing the same line re-renders nothing. */
export function useTermFace(id: string, startedAt: number, ticking: boolean, store: TermActivityStore = termActs): { act: TermAct; now: number } {
  const [, setKey] = useState(() => faceKey(store.get(id), startedAt, Date.now()));
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const check = () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      const now = Date.now();
      const a = store.get(id);
      setKey(faceKey(a, startedAt, now));
      if (ticking) timer = setTimeout(check, Math.max(0, nextFaceAt(a, startedAt, now) - now) + 5);
    };
    check();
    const off = store.subscribe(id, check);
    return () => {
      off();
      if (timer !== null) clearTimeout(timer);
    };
  }, [id, startedAt, ticking, store]);
  return { act: store.get(id), now: Date.now() };
}

/** Notify the inbox and group spinners on setup and when membership changes. The map is live:
 *  read it in the callback. Only a new beat or progress report can make an idle session active. */
export function watchFlowing(ids: readonly string[], store: TermActivityStore, notify: (active: ReadonlyMap<string, number>) => void): () => void {
  const active = new Map<string, number>(); // session -> next possible change by the clock
  let timer: ReturnType<typeof setTimeout> | undefined;
  let wake = Infinity;

  function check(id: string, now: number): boolean {
    const a = store.get(id);
    if (!flowingShown(a, now)) return active.delete(id);
    const added = !active.has(id);
    active.set(id, flowChangeAt(a, now));
    return added;
  }

  function schedule(at: number, now: number) {
    // Keep an earlier wake when output extends a hold. It rechecks the deadlines once.
    if (at >= wake && (active.size || timer === undefined)) return;
    clearTimeout(timer);
    wake = at;
    timer = at === Infinity ? undefined : setTimeout(refresh, at - now + 5);
  }

  function refresh() {
    timer = undefined;
    wake = Infinity;
    const now = Date.now();
    let changed = false;
    let next = Infinity;
    for (const [id, at] of active) {
      // Steady output can extend a hold without notifying us. Read it again at its old deadline.
      if (at <= now && check(id, now)) changed = true;
      next = Math.min(next, active.get(id) ?? Infinity);
    }
    schedule(next, now);
    if (changed) notify(active);
  }

  const now = Date.now();
  let next = Infinity;
  const offs = ids.map((id) => {
    check(id, now);
    next = Math.min(next, active.get(id) ?? Infinity);
    return store.subscribe(id, () => {
      const now = Date.now();
      const changed = check(id, now);
      schedule(active.get(id) ?? Infinity, now);
      if (changed) notify(active);
    });
  });
  schedule(next, now);
  notify(active);
  return () => {
    for (const off of offs) off();
    clearTimeout(timer);
  };
}

/** Any of sessions `ids` works (a collapsed folder's spinner). Re-renders only when that flips. */
export function useAnyFlowing(ids: readonly string[], store: TermActivityStore = termActs): boolean {
  const key = ids.join("\n");
  const [on, setOn] = useState(() => ids.some((id) => flowingShown(store.get(id), Date.now())));
  useEffect(() => watchFlowing(key ? key.split("\n") : [], store, (active) => setOn(active.size > 0)), [key, store]);
  return on;
}

/** Dev builds only (e2e, the bench): how many times each sidebar part rendered, on `window.__omherRenders`. */
export function countRender(part: string): void {
  if (!import.meta.env?.DEV || typeof window === "undefined") return;
  const w = window as unknown as { __omherRenders?: Record<string, number> };
  const m = (w.__omherRenders ??= {});
  m[part] = (m[part] ?? 0) + 1;
}
