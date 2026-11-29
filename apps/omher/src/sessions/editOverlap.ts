// Two TERMINALS agents editing the same file (BOUNDARY rule 64). Two Claude Code or Codex rows working in one
// repository sometimes edit one file minutes apart and overwrite each other's work. The shell already reads each row's
// conversation tail (agentState.ts, rule 58); from the same lines it gives the files the CLI edited, as paths and the
// time of each edit (agent_state.rs `claude_edits`, `codex_edits`). This keeps them per row and warns when two rows
// touch the same one: a small amber mark on each row and one Needs-you entry per pair. It only shows: nothing is typed,
// paused, blocked or written, no notification or sound. The idea is kasaterm's (2rami/kasaterm, MIT), whose guard
// blocks such an edit; its numbers bound a block before an edit (a transcript active within 90 s, the other side quiet
// for 15 s), not a warning after one, so the window and caps here are omher's own. Code written fresh.
//
// What is kept is in this page's memory only (never on disk, in the saved sessions or in storage), at most EDITS_MAX
// paths per row, each for OVERLAP_WINDOW_MS after its edit. A path is made absolute against the row's folder and
// compared by `pathKey` (folders.ts): nothing on disk is looked at. Two worktrees of one repository are two folders,
// so the same relative file in each is two paths and no overlap.
import { useSyncExternalStore } from "react";
import { pathKey, pathSpelling } from "./folders";
import { onTermSettings, readTermSettings } from "./term/settings";

/** How long after its edit a file counts (both rows must have edited it within this of now). */
export const OVERLAP_WINDOW_MS = 10 * 60_000;
/** Paths kept per row, the latest (the shell sends at most as many: agent_state.rs `EDITS_MAX`). */
export const EDITS_MAX = 32;
/** Pairs Needs you lists, the latest first. */
export const PAIRS_MAX = 8;
/** Files an entry names before "+N". */
export const FILES_SHOWN = 3;

/** One edit as the shell sends it: the path as the CLI wrote it, ms since the epoch. */
export interface EditedPath {
  path: string;
  at: number;
}

/** An edit as kept: the absolute path, its comparison key, its time. */
export interface HeldEdit {
  key: string;
  path: string;
  at: number;
}

export interface OverlapFile {
  key: string;
  /** the absolute path (row `a`'s spelling) */
  path: string;
  /** when each row edited it */
  aAt: number;
  bAt: number;
}

export interface OverlapPair {
  /** `a|b`, the two row ids in order */
  key: string;
  a: string;
  b: string;
  /** the files both edited in the window and not dismissed, the latest first */
  files: OverlapFile[];
  /** the latest edit among them */
  at: number;
}

/** Where a row's mark points: a file it edited that `other` edited too, at `otherAt`. */
export interface OverlapMark {
  path: string;
  other: string;
  otherAt: number;
}

const isAbs = (p: string) => p.startsWith("/") || p.startsWith("\\\\") || /^[A-Za-z]:[\\/]/.test(p);

/** `p` (already spelled by `pathSpelling`) with `.` and `..` folded, never above its root. */
function foldDots(p: string): string {
  const sep = p.startsWith("/") ? "/" : "\\";
  const parts = p.split(sep);
  const rootLen = sep === "\\" && p.startsWith("\\\\") ? 4 : 1;
  const rest: string[] = [];
  for (const s of parts.slice(rootLen)) {
    if (s === "" || s === ".") continue;
    if (s === "..") rest.pop();
    else rest.push(s);
  }
  return [...parts.slice(0, rootLen), ...rest].join(sep) || sep;
}

/** `path` made absolute against the folder `cwd`, with `.` and `..` folded; null when it is relative and `cwd` is not
 *  an absolute folder (fail closed: no guess). Nothing is looked up on disk. Pure. */
export function absPath(cwd: string, path: string): string | null {
  if (!path) return null;
  let p = path;
  if (!isAbs(p)) {
    if (!cwd || !isAbs(cwd)) return null;
    const win = !cwd.startsWith("/");
    p = `${cwd}${win ? "\\" : "/"}${win ? p.replace(/\//g, "\\") : p}`;
  }
  return foldDots(pathSpelling(p));
}

/** A row's kept edits after `fresh` came: one per file at its latest time, those older than the window dropped, the
 *  newest EDITS_MAX. A time in the future (another clock) counts as now. Pure. */
export function mergeEdits(held: readonly HeldEdit[], fresh: readonly EditedPath[], cwd: string, now: number): HeldEdit[] {
  const by = new Map<string, HeldEdit>();
  const add = (e: HeldEdit) => {
    const was = by.get(e.key);
    if (!was || was.at < e.at) by.set(e.key, e);
  };
  for (const e of held) add(e);
  for (const f of fresh) {
    if (typeof f?.path !== "string" || !Number.isFinite(f.at)) continue;
    const path = absPath(cwd, f.path);
    if (path) add({ key: pathKey(path), path, at: Math.min(f.at, now) });
  }
  return [...by.values()]
    .filter((e) => now - e.at < OVERLAP_WINDOW_MS)
    .sort((x, y) => y.at - x.at)
    .slice(0, EDITS_MAX);
}

export const pairKey = (a: string, b: string): string => (a < b ? `${a}|${b}` : `${b}|${a}`);

/** The pairs of rows that edited the same file within the window, the latest first, at most PAIRS_MAX, each without
 *  the files dismissed for it (a pair left with none is not listed); `live` has every pair's overlapping files,
 *  dismissed or not (a dismissal lasts while its file overlaps). Rows given are the running ones. Pure. */
export function findOverlaps(
  rows: readonly { id: string; edits: readonly HeldEdit[] }[],
  now: number,
  dismissed: ReadonlyMap<string, ReadonlySet<string>> = new Map(),
): { pairs: OverlapPair[]; live: Map<string, Set<string>> } {
  const recent = rows.map((r) => ({ id: r.id, edits: r.edits.filter((e) => now - e.at < OVERLAP_WINDOW_MS) }));
  const pairs: OverlapPair[] = [];
  const live = new Map<string, Set<string>>();
  for (let i = 0; i < recent.length; i++) {
    for (let j = i + 1; j < recent.length; j++) {
      const [x, y] = recent[i].id < recent[j].id ? [recent[i], recent[j]] : [recent[j], recent[i]];
      if (x.id === y.id) continue;
      const theirs = new Map(y.edits.map((e) => [e.key, e]));
      const files = x.edits.flatMap((e) => {
        const o = theirs.get(e.key);
        return o ? [{ key: e.key, path: e.path, aAt: e.at, bAt: o.at }] : [];
      });
      if (!files.length) continue;
      const key = pairKey(x.id, y.id);
      live.set(key, new Set(files.map((f) => f.key)));
      const quiet = dismissed.get(key);
      const shown = files.filter((f) => !quiet?.has(f.key)).sort((p, q) => Math.max(q.aAt, q.bAt) - Math.max(p.aAt, p.bAt));
      if (shown.length) pairs.push({ key, a: x.id, b: y.id, files: shown, at: Math.max(shown[0].aAt, shown[0].bAt) });
    }
  }
  pairs.sort((p, q) => q.at - p.at || (p.key < q.key ? -1 : 1));
  return { pairs: pairs.slice(0, PAIRS_MAX), live };
}

/** Row `id`'s marks in `pairs`: each file it shares, with the other row and when that one edited it. Pure. */
export function marksOf(pairs: readonly OverlapPair[], id: string): OverlapMark[] {
  return pairs.flatMap((p) => (p.a === id ? p.files.map((f) => ({ path: f.path, other: p.b, otherAt: f.bAt })) : p.b === id ? p.files.map((f) => ({ path: f.path, other: p.a, otherAt: f.aAt })) : []));
}

/** An entry's file names: up to FILES_SHOWN base names, and how many more. Pure. */
export function shownFiles(files: readonly { path: string }[]): { names: string[]; more: number } {
  return { names: files.slice(0, FILES_SHOWN).map((f) => f.path.split(/[\\/]/).filter(Boolean).pop() ?? f.path), more: Math.max(0, files.length - FILES_SHOWN) };
}

// ---- the store --------------------------------------------------------------------------------------------------

/** A running row the poll looked at: its CLI, its folder and its kept edits. */
interface HeldRow {
  agent: string;
  cwd: string;
  edits: HeldEdit[];
}

const held = new Map<string, HeldRow>();
const dismissed = new Map<string, Set<string>>();
let pairs: OverlapPair[] = [];
let marks = new Map<string, OverlapMark[]>();
const NO_MARKS: OverlapMark[] = [];
const subs = new Set<() => void>();

const sig = (ps: readonly OverlapPair[]) => ps.map((p) => `${p.key}:${p.files.map((f) => `${f.key}@${f.aAt},${f.bAt}`).join(";")}`).join("\n");

function publish(next: OverlapPair[]): void {
  if (sig(next) === sig(pairs)) return;
  pairs = next;
  marks = new Map([...new Set(next.flatMap((p) => [p.a, p.b]))].map((id) => [id, marksOf(next, id)]));
  for (const fn of [...subs]) fn();
}

function recompute(now: number): void {
  const { pairs: next, live } = findOverlaps([...held].map(([id, r]) => ({ id, edits: r.edits })), now, dismissed);
  for (const [k, files] of dismissed) {
    const l = live.get(k);
    for (const f of [...files]) if (!l?.has(f)) files.delete(f);
    if (!files.size) dismissed.delete(k);
  }
  publish(next);
}

/** Whether the warning is on (Settings › Terminal; on by default). Off: the poll asks the shell for no paths. */
export const overlapOn = (): boolean => readTermSettings().overlapWarn;

/** What the poll saw this tick: every running row with Claude Code or Codex in front (a row not given has ended, and
 *  its edits go), with the edits the shell sent for it now (none: nothing new). */
export function noteEdits(rows: readonly { id: string; agent: string; cwd: string; edits?: readonly EditedPath[] | null }[], now: number): void {
  if (!overlapOn()) return clearOverlaps();
  const ids = new Set(rows.map((r) => r.id));
  for (const id of [...held.keys()]) if (!ids.has(id)) held.delete(id);
  for (const r of rows) {
    const edits = mergeEdits(held.get(r.id)?.edits ?? [], r.edits ?? [], r.cwd, now);
    held.set(r.id, { agent: r.agent, cwd: r.cwd, edits });
  }
  recompute(now);
}

/** Dismiss pair `key`: it stays quiet for the files it lists now, for as long as they overlap; a new file between the
 *  same two rows lists it again. */
export function dismissOverlap(key: string): void {
  const p = pairs.find((x) => x.key === key);
  if (!p) return;
  const quiet = dismissed.get(key) ?? new Set<string>();
  for (const f of p.files) quiet.add(f.key);
  dismissed.set(key, quiet);
  recompute(Date.now());
}

/** Forget everything (the setting went off; tests). */
export function clearOverlaps(): void {
  held.clear();
  dismissed.clear();
  publish([]);
}

/** Row `id`'s CLI and folder as the poll last saw them (the mark and the entry name the other row by them). */
export function overlapRow(id: string): { agent: string; cwd: string } | undefined {
  const r = held.get(id);
  return r && { agent: r.agent, cwd: r.cwd };
}

function subscribe(fn: () => void) {
  subs.add(fn);
  return () => subs.delete(fn);
}

/** The pairs Needs you lists now. */
export const overlapPairs = (): OverlapPair[] => pairs;

/** The pairs Needs you lists. */
export function useOverlapPairs(): OverlapPair[] {
  return useSyncExternalStore(subscribe, () => pairs, () => pairs);
}

/** Row `id`'s marks (none: the same empty list every time). */
export function useRowOverlap(id: string): OverlapMark[] {
  const get = () => marks.get(id) ?? NO_MARKS;
  return useSyncExternalStore(subscribe, get, get);
}

// the setting turned off: the marks and entries go at once, not at the next poll
onTermSettings((s) => {
  if (!s.overlapWarn && (held.size || pairs.length)) clearOverlaps();
});
