// TERMINALS splits, kept apart from React and xterm: each split is a layout tree (terminal/layout.ts) of up to four
// TERMINALS sessions, right of or under each other in any nesting. A pane's number is its session's (`s12` -> 12), so
// a layout names its sessions and comes back after a restart as it was. A session is in one split at most. The pane
// with the keyboard is the session open in the main column (`ui.session`): focusing a pane opens its session, so the
// header, the row and the Plans panel follow it. Taking a pane out of a split stops nothing: its session stays listed.
// Bot chats and threads are never in a split: only TERMINALS sessions go in one.
//
// Saved on this computer (`omher.splits`) on every change; read once at load. Panes whose session is gone are dropped
// when the session list says so (SplitView prunes), and a split left with one pane ends.
import { useSyncExternalStore } from "react";
import { clampCardHeight } from "./splitCard";
import { equalize, MAX_PANES, moveToEdge, neighbor, panesOf, parseLayout, removePane, resizePane, setRatioAt, splitLayout, stepPane, swapPanes, type FocusDir, type Layout, type PaneKey } from "../terminal/layout";

export interface SplitGroup {
  layout: Layout;
  /** the focused pane fills the split; the others keep running behind it */
  zoom?: boolean;
  /** the sidebar card's map height, px, once someone dragged its grip (none: the default for its panes) */
  mapH?: number;
}

/** Which side of a pane a new one goes: the keys split right and down; a drop on a pane's part may take any side. */
export type SplitDirName = "right" | "down" | "left" | "up";

export interface SplitState {
  groups: SplitGroup[];
}

/** The split pane that holds `active` (the element with the keyboard): that pane's session. Focus in the split's own
 *  chrome (between panes, the zoomed note) falls back to `selected`, the pane last picked; focus outside a split is
 *  null. The ⌘W key in a pane and the menu's Close Window both close the pane this names (one decision for both). */
export function splitPaneOf(active: Element | null, selected: string | null): string | null {
  if (!active?.closest?.('[data-testid="session-split"]')) return null;
  return active.closest('[data-testid="split-pane"]')?.getAttribute("data-session") || selected;
}

export const SPLITS_KEY = "omher.splits";
const MAX_GROUPS = 20;
const ID = /^s(\d{1,9})$/;

/** A session id's pane number (`s12` -> 12), or null for anything else. */
export const paneOf = (id: string): number | null => {
  const m = ID.exec(id);
  return m ? Number(m[1]) : null;
};
export const sessionOf = (n: number): string => `s${n}`;

/** The sessions of a split, in reading order. */
export const groupSessions = (g: SplitGroup): string[] => panesOf(g.layout).map(sessionOf);

/** The split session `id` is in (two panes or more), or null. */
export function groupOf(groups: readonly SplitGroup[], id: string): SplitGroup | null {
  const n = paneOf(id);
  if (n === null) return null;
  return groups.find((g) => panesOf(g.layout).length > 1 && panesOf(g.layout).includes(n)) ?? null;
}

/** Splits with one pane or none end. */
const tidy = (groups: SplitGroup[]) => groups.filter((g) => panesOf(g.layout).length > 1);

/** A rebuilt group keeps the card height dragged for it (a layout change is not a reason to lose it). */
const keepH = (g: SplitGroup): { mapH?: number } => (g.mapH === undefined ? {} : { mapH: g.mapH });

/** `id` taken out of whichever split holds it; `heir` is the pane nearest to where it was (null when none). */
export function leaveIn(groups: SplitGroup[], id: string): { groups: SplitGroup[]; heir: string | null } {
  const n = paneOf(id);
  const g = groupOf(groups, id);
  if (n === null || !g) return { groups, heir: null };
  const { layout, heir } = removePane(g.layout, n);
  // a pane leaving a zoomed split shows every pane again (tmux): the zoom was the focused pane's, and the layout changed
  const next = groups.map((x) => (x === g ? { layout: layout ?? x.layout, ...keepH(x) } : x));
  return { groups: tidy(layout ? next : groups.filter((x) => x !== g)), heir: heir === null ? null : sessionOf(heir) };
}

/** Split `at`'s pane, putting `add` on its `dir` side (half each). `add` leaves any split it was in first, so a pane of
 *  `at`'s own split moves there. The same list back when `at` and `add` are one, either is not a session id, or `at`'s
 *  split already has MAX_PANES and `add` is not one of them. */
export function splitIn(groups: SplitGroup[], at: string, dir: SplitDirName, add: string): SplitGroup[] {
  const a = paneOf(at);
  const b = paneOf(add);
  if (a === null || b === null || a === b) return groups;
  const current = groupOf(groups, at);
  if (current && panesOf(current.layout).length >= MAX_PANES && !panesOf(current.layout).includes(b)) return groups;
  const rest = leaveIn(groups, add).groups;
  const g = groupOf(rest, at);
  const layout = splitLayout(g?.layout ?? { pane: a }, a, dir === "right" || dir === "left" ? "row" : "col", b, dir === "left" || dir === "up");
  if (!layout) return groups;
  // no split of `at`'s left after `add` went: a new one, unless `add` only moved within `at`'s two-pane split (which
  // ended for that moment), which keeps its card height
  return g ? rest.map((x) => (x === g ? { layout, ...keepH(x) } : x)) : [...rest, { layout, ...(current ? keepH(current) : {}) }].slice(-MAX_GROUPS);
}

/** The split holding `id`, changed by `fn` (the same list when there is none). */
function inGroup(groups: SplitGroup[], id: string, fn: (g: SplitGroup) => SplitGroup): SplitGroup[] {
  const g = groupOf(groups, id);
  return g ? groups.map((x) => (x === g ? fn(x) : x)) : groups;
}

/** `id`'s pane trades places with the pane beside it in direction `dir`. A zoomed split shows every pane again (the
 *  move is seen, not made behind the zoom). */
export const moveIn = (groups: SplitGroup[], id: string, dir: FocusDir): SplitGroup[] =>
  inGroup(groups, id, (g) => {
    const to = neighbor(g.layout, paneOf(id)!, dir);
    return to === null ? g : { layout: swapPanes(g.layout, paneOf(id)!, to), ...keepH(g) };
  });

/** `id`'s pane moved to the `side` edge of its whole split (layout.ts moveToEdge). The same list when it already is
 *  that side or is in no split; otherwise a zoomed split shows every pane again, as a move does. */
export function edgeIn(groups: SplitGroup[], id: string, side: FocusDir): SplitGroup[] {
  const g = groupOf(groups, id);
  if (!g) return groups;
  const layout = moveToEdge(g.layout, paneOf(id)!, side);
  return layout === g.layout ? groups : groups.map((x) => (x === g ? { layout, ...keepH(x) } : x));
}

/** `id`'s split resized in direction `dir` (layout.ts resizePane). A zoomed split shows every pane again so the
 *  resize is visible; the same list when `id` is in no split or nothing changed. */
export function resizeIn(groups: SplitGroup[], id: string, dir: FocusDir, delta?: number): SplitGroup[] {
  const g = groupOf(groups, id);
  if (!g) return groups;
  const layout = resizePane(g.layout, paneOf(id)!, dir, delta);
  return layout === g.layout ? groups : groups.map((x) => (x === g ? { layout, ...keepH(x) } : x));
}

export const ratioIn =(groups: SplitGroup[], id: string, path: string, ratio: number): SplitGroup[] => inGroup(groups, id, (g) => ({ ...g, layout: setRatioAt(g.layout, path, ratio) }));
export const equalizeIn = (groups: SplitGroup[], id: string): SplitGroup[] => inGroup(groups, id, (g) => ({ ...g, layout: equalize(g.layout) }));
export const zoomIn = (groups: SplitGroup[], id: string, on?: boolean): SplitGroup[] => inGroup(groups, id, (g) => ({ ...g, zoom: on ?? !g.zoom }));
/** The split holding `id` with its card's map height set (clamped), or back to the default when `h` is null. */
export const mapHeightIn = (groups: SplitGroup[], id: string, h: number | null): SplitGroup[] =>
  inGroup(groups, id, (g) => {
    const { mapH: _, ...rest } = g;
    return h === null ? rest : { ...rest, mapH: clampCardHeight(h) };
  });

/** Panes whose session is not in `alive` dropped (splits left with one pane end). */
export function pruneIn(groups: SplitGroup[], alive: Set<string>): SplitGroup[] {
  let out = groups;
  for (const g of groups) for (const id of groupSessions(g)) if (!alive.has(id)) out = leaveIn(out, id).groups;
  return out;
}

/** The saved splits, checked; none when missing or malformed. A session in two saved splits keeps the first. */
export function parseSplits(raw: string | null): SplitGroup[] {
  let v: unknown;
  try {
    v = raw ? JSON.parse(raw) : null;
  } catch {
    return [];
  }
  const list = v && typeof v === "object" && Array.isArray((v as { groups?: unknown }).groups) ? (v as { groups: unknown[] }).groups : [];
  const out: SplitGroup[] = [];
  const seen = new Set<number>();
  for (const g of list.slice(0, MAX_GROUPS)) {
    const layout = parseLayout((g as { layout?: unknown } | null)?.layout);
    if (!layout) continue;
    const panes = panesOf(layout);
    if (panes.length < 2 || panes.some((p) => p < 1 || seen.has(p))) continue;
    for (const p of panes) seen.add(p);
    const mapH = (g as { mapH?: unknown }).mapH;
    out.push({ layout, ...((g as { zoom?: unknown }).zoom === true ? { zoom: true } : {}), ...(typeof mapH === "number" && Number.isFinite(mapH) ? { mapH: clampCardHeight(mapH) } : {}) });
  }
  return out;
}

export const serializeSplits = (groups: SplitGroup[]): string => JSON.stringify({ v: 1, groups });

function read(): SplitGroup[] {
  try {
    return parseSplits(typeof localStorage !== "undefined" ? localStorage.getItem(SPLITS_KEY) : null);
  } catch {
    return [];
  }
}

let state: SplitState = { groups: read() };
const listeners = new Set<() => void>();

export function setSplit(patch: Partial<SplitState>): void {
  const before = state.groups;
  state = { ...state, ...patch };
  if (state.groups !== before) {
    try {
      if (typeof localStorage !== "undefined") {
        if (state.groups.length) localStorage.setItem(SPLITS_KEY, serializeSplits(state.groups));
        else localStorage.removeItem(SPLITS_KEY);
      }
    } catch {
      /* no storage */
    }
  }
  for (const fn of listeners) fn();
}

const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => void listeners.delete(fn);
};
export const getSplit = (): SplitState => state;
export const useSplit = (): SplitState => useSyncExternalStore(subscribe, getSplit, getSplit);

/** The card's map height for the split holding `id` (null: back to the default), saved with the split. */
export function setMapHeight(id: string, h: number | null): void {
  setSplit({ groups: mapHeightIn(state.groups, id, h) });
}

/** Tests: start from nothing. */
export function resetSplit(): void {
  setSplit({ groups: [] });
}

/** What a pane key does to the split holding `id` (the focused pane). `focus` is where the keyboard goes next, null
 *  when it stays; `took` is false when the key means nothing here (no split, or the edge) and should go on. */
export function paneKeyIn(groups: SplitGroup[], id: string, k: PaneKey): { groups: SplitGroup[]; focus: string | null; took: boolean } {
  const g = groupOf(groups, id);
  const n = paneOf(id);
  const none = { groups, focus: null, took: false };
  if (!g || n === null) return none;
  switch (k.kind) {
    case "close": {
      const r = leaveIn(groups, id);
      return { groups: r.groups, focus: r.heir, took: true };
    }
    // a zoomed split stays zoomed and the zoom goes with the keyboard: the split draws the focused pane's part
    // (SplitView), so typing never goes to a pane behind the zoom
    case "focus": {
      const to = neighbor(g.layout, n, k.dir);
      return to === null ? { ...none, took: true } : { groups, focus: sessionOf(to), took: true };
    }
    case "step": {
      const to = stepPane(g.layout, n, k.step);
      return to === null ? { ...none, took: true } : { groups, focus: sessionOf(to), took: true };
    }
    case "move":
      return { groups: moveIn(groups, id, k.dir), focus: null, took: true };
    case "resize":
      return { groups: resizeIn(groups, id, k.dir), focus: null, took: true };
    case "zoom":
      return { groups: zoomIn(groups, id), focus: null, took: true };
    case "equalize":
      return { groups: equalizeIn(groups, id), focus: null, took: true };
    default:
      return none;
  }
}

/** Step between workspace units (each split group counts once at the position of its first member in `orderedIds`,
 *  represented by `current` if `current` is in that group else its first member; lone sessions are single units),
 *  wrapping. Skips sibling panes already visible together in the same split. */
export function stepWorkspaceSession(orderedIds: readonly string[], groups: readonly SplitGroup[], current: string | null, step: 1 | -1): string | null {
  const curGroup = current ? groupOf(groups, current) : null;
  const seen = new Set<SplitGroup>();
  const units: string[] = [];
  for (const id of orderedIds) {
    const g = groupOf(groups, id);
    if (g) {
      if (seen.has(g)) continue;
      seen.add(g);
      units.push(g === curGroup && current !== null ? current : id);
    } else {
      units.push(id);
    }
  }
  if (!units.length) return null;
  const at = current ? units.indexOf(current) : -1;
  if (at < 0) return step === 1 ? units[0] : units[units.length - 1];
  return units[(at + step + units.length) % units.length];
}
