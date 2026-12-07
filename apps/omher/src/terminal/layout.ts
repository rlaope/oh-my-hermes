// A bottom-panel tab's panes: a binary layout tree (a pane, or two parts side by side or one over the other), kept
// apart from React and xterm so it can be tested on its own. Each pane is one login shell. A tab holds at most
// MAX_PANES. Splitting a pane puts the new one right of it (`row`) or under it (`col`); closing a pane gives its room to
// the part beside it. Also: where a pane sits (for the focus keys) and the split keys themselves.

export type SplitDir = "row" | "col";
export type Layout = { pane: number } | { dir: SplitDir; ratio: number; a: Layout; b: Layout };
export type FocusDir = "left" | "right" | "up" | "down";

/** Most panes a tab holds (as Orca and Otty keep a split usable at panel height). */
export const MAX_PANES = 4;
/** The least a pane keeps across a divider: 120 px wide, 4 rows tall. */
export const PANE_MIN_W = 120;
export const PANE_MIN_ROWS = 4;
/** Width-to-height ratio at or above which auto-tiling splits side by side (`row`) instead of top over bottom (`col`). */
export const AUTO_SPLIT_ASPECT = 1.25;

export const isPane = (l: Layout): l is { pane: number } => "pane" in l;

/** The panes in reading order (left to right, top to bottom within each split). */
export function panesOf(l: Layout): number[] {
  return isPane(l) ? [l.pane] : [...panesOf(l.a), ...panesOf(l.b)];
}

/** Split pane `target`, putting pane `id` right of it (`row`) or under it (`col`), half each; `before`: left of it or
 *  over it instead. Null when the tab is full or `target` is not in it. */
export function splitLayout(l: Layout, target: number, dir: SplitDir, id: number, before = false): Layout | null {
  const all = panesOf(l);
  if (all.length >= MAX_PANES || !all.includes(target) || all.includes(id)) return null;
  const go = (n: Layout): Layout => (isPane(n) ? (n.pane === target ? { dir, ratio: 0.5, a: before ? { pane: id } : n, b: before ? n : { pane: id } } : n) : { ...n, a: go(n.a), b: go(n.b) });
  return go(l);
}

/** Take pane `target` out: the part beside it takes its room. `layout` is null when it was the last pane; `heir` is
 *  the pane nearest to where it was (the one that takes the keyboard), null when nothing changed. */
export function removePane(l: Layout, target: number): { layout: Layout | null; heir: number | null } {
  if (isPane(l)) return l.pane === target ? { layout: null, heir: null } : { layout: l, heir: null };
  const ra = removePane(l.a, target);
  if (ra.layout === null) return { layout: l.b, heir: panesOf(l.b)[0] };
  if (ra.layout !== l.a) return { layout: { ...l, a: ra.layout }, heir: ra.heir };
  const rb = removePane(l.b, target);
  if (rb.layout === null) {
    const left = panesOf(l.a);
    return { layout: l.a, heir: left[left.length - 1] };
  }
  if (rb.layout !== l.b) return { layout: { ...l, b: rb.layout }, heir: rb.heir };
  return { layout: l, heir: null };
}

/** The split at `path` ("" the root, then `a`/`b` per level) takes `ratio` (the first part's share). */
export function setRatioAt(l: Layout, path: string, ratio: number): Layout {
  if (isPane(l)) return l;
  if (!path) return { ...l, ratio };
  return path[0] === "a" ? { ...l, a: setRatioAt(l.a, path.slice(1), ratio) } : { ...l, b: setRatioAt(l.b, path.slice(1), ratio) };
}

/** Every pane the same size along each line of splits (a double click on a divider). */
export function equalize(l: Layout): Layout {
  if (isPane(l)) return l;
  const count = (n: Layout): number => (isPane(n) || n.dir !== l.dir ? 1 : count(n.a) + count(n.b));
  const a = count(l.a);
  const b = count(l.b);
  return { ...l, ratio: a / (a + b), a: equalize(l.a), b: equalize(l.b) };
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Auto-tiling split direction for a pane of size `rect`: side-by-side (`row`) when wide enough, else top-bottom
 *  (`col`). Invalid or non-positive dimensions fall back to `"row"`. */
export function autoSplitDir(rect: Pick<Rect, "w" | "h">): SplitDir {
  if (!Number.isFinite(rect.w) || !Number.isFinite(rect.h) || rect.w <= 0 || rect.h <= 0) return "row";
  return rect.w >= rect.h * AUTO_SPLIT_ASPECT ? "row" : "col";
}

/** Keyboard-driven resize: finds the nearest ancestor split holding `target` whose axis matches `dir` (`row` for
 *  left/right, `col` for up/down) and nudges its divider in `dir` by `delta` (clamped to [0.15, 0.85]). Returns `l`
 *  unchanged when `target` is missing, `delta` is zero/non-finite, or no matching-axis ancestor exists. */
export function resizePane(l: Layout, target: number, dir: FocusDir, delta = 0.06): Layout {
  if (!Number.isFinite(delta) || delta === 0) return l;
  const axis: SplitDir = dir === "left" || dir === "right" ? "row" : "col";
  const step = dir === "right" || dir === "down" ? delta : -delta;
  const go = (n: Layout): { layout: Layout; found: boolean; done: boolean } => {
    if (isPane(n)) return { layout: n, found: n.pane === target, done: false };
    const a = go(n.a);
    if (a.found) {
      if (a.done) return { layout: a.layout === n.a ? n : { ...n, a: a.layout }, found: true, done: true };
      if (n.dir === axis) {
        const ratio = Math.min(0.85, Math.max(0.15, n.ratio + step));
        return { layout: ratio === n.ratio ? n : { ...n, ratio }, found: true, done: true };
      }
      return { layout: n, found: true, done: false };
    }
    const b = go(n.b);
    if (b.found) {
      if (b.done) return { layout: b.layout === n.b ? n : { ...n, b: b.layout }, found: true, done: true };
      if (n.dir === axis) {
        const ratio = Math.min(0.85, Math.max(0.15, n.ratio + step));
        return { layout: ratio === n.ratio ? n : { ...n, ratio }, found: true, done: true };
      }
      return { layout: n, found: true, done: false };
    }
    return { layout: n, found: false, done: false };
  };
  return go(l).layout;
}

/** Where each pane sits in a unit square. */
export function paneRects(l: Layout, box: Rect = { x: 0, y: 0, w: 1, h: 1 }, out = new Map<number, Rect>()): Map<number, Rect> {
  if (isPane(l)) {
    out.set(l.pane, box);
    return out;
  }
  if (l.dir === "row") {
    const w = box.w * l.ratio;
    paneRects(l.a, { ...box, w }, out);
    paneRects(l.b, { ...box, x: box.x + w, w: box.w - w }, out);
  } else {
    const h = box.h * l.ratio;
    paneRects(l.a, { ...box, h }, out);
    paneRects(l.b, { ...box, y: box.y + h, h: box.h - h }, out);
  }
  return out;
}

/** The pane next to `from` in direction `dir` (the nearest one that lines up with it), or null at the edge. */
export function neighbor(l: Layout, from: number, dir: FocusDir): number | null {
  const all = paneRects(l);
  const r = all.get(from);
  if (!r) return null;
  const eps = 1e-6;
  const horiz = dir === "left" || dir === "right";
  let best: { id: number; gap: number; off: number } | null = null;
  for (const [id, c] of all) {
    if (id === from) continue;
    const gap = dir === "left" ? r.x - (c.x + c.w) : dir === "right" ? c.x - (r.x + r.w) : dir === "up" ? r.y - (c.y + c.h) : c.y - (r.y + r.h);
    if (gap < -eps) continue;
    // it must share some of the edge it is across
    const overlap = horiz ? Math.min(r.y + r.h, c.y + c.h) - Math.max(r.y, c.y) : Math.min(r.x + r.w, c.x + c.w) - Math.max(r.x, c.x);
    if (overlap <= eps) continue;
    // nearest first, then the one whose start lines up with this pane's
    const off = horiz ? Math.abs(c.y - r.y) : Math.abs(c.x - r.x);
    if (!best || gap < best.gap - eps || (Math.abs(gap - best.gap) <= eps && off < best.off)) best = { id, gap, off };
  }
  return best?.id ?? null;
}

/** A divider's share kept so each side has at least `min` px of `total` (half each when there is no room for both). */
export function clampRatio(ratio: number, total: number, min: number): number {
  if (!Number.isFinite(ratio)) return 0.5;
  if (total <= 2 * min) return 0.5;
  const lo = min / total;
  return Math.min(1 - lo, Math.max(lo, ratio));
}

/** Pane `a` and pane `b` trade places (a pane moved with ⌘⇧⌥arrows); the layout is unchanged when either is missing. */
export function swapPanes(l: Layout, a: number, b: number): Layout {
  const all = panesOf(l);
  if (a === b || !all.includes(a) || !all.includes(b)) return l;
  const go = (n: Layout): Layout => (isPane(n) ? (n.pane === a ? { pane: b } : n.pane === b ? { pane: a } : n) : { ...n, a: go(n.a), b: go(n.b) });
  return go(l);
}

/** Pane `id` moved to the `side` edge of the whole layout: under everything at full width (`down`), over it (`up`), or
 *  beside everything at full height (`left`, `right`). It takes 1/n of that axis (n panes); the rest keeps its shape,
 *  each divider's share recomputed from the room its parts had, so the room `id` left is shared out evenly rather
 *  than given to one neighbour. The same layout back when `id` already runs along that whole edge (however the tree
 *  nests), is missing, or is alone. */
export function moveToEdge(l: Layout, id: number, side: FocusDir): Layout {
  const all = panesOf(l);
  if (all.length < 2 || !all.includes(id)) return l;
  const dir: SplitDir = side === "left" || side === "right" ? "row" : "col";
  const first = side === "left" || side === "up";
  const rects = paneRects(l);
  // already along that whole edge (however the tree nests): nothing to do
  const r = rects.get(id)!;
  const eps = 1e-6;
  const whole = dir === "row" ? r.y < eps && r.h > 1 - eps : r.x < eps && r.w > 1 - eps;
  const at = { left: r.x < eps, right: r.x + r.w > 1 - eps, up: r.y < eps, down: r.y + r.h > 1 - eps }[side];
  if (whole && at) return l;
  const rest = removePane(l, id).layout!;
  const span = (n: Layout, d: SplitDir) => {
    const rs = panesOf(n).map((p) => rects.get(p)!);
    return d === "row" ? Math.max(...rs.map((r) => r.x + r.w)) - Math.min(...rs.map((r) => r.x)) : Math.max(...rs.map((r) => r.y + r.h)) - Math.min(...rs.map((r) => r.y));
  };
  const refit = (n: Layout): Layout => {
    if (isPane(n)) return n;
    const a = span(n.a, n.dir);
    const b = span(n.b, n.dir);
    return { ...n, ratio: Math.min(0.95, Math.max(0.05, a / (a + b))), a: refit(n.a), b: refit(n.b) };
  };
  const share = 1 / all.length;
  const me: Layout = { pane: id };
  return first ? { dir, ratio: share, a: me, b: refit(rest) } : { dir, ratio: 1 - share, a: refit(rest), b: me };
}

/** The pane after (1) or before (-1) `from` in reading order, wrapping; null with one pane. */
export function stepPane(l: Layout, from: number, step: 1 | -1): number | null {
  const all = panesOf(l);
  const at = all.indexOf(from);
  if (all.length < 2 || at < 0) return null;
  return all[(at + step + all.length) % all.length];
}

/** A layout read back from storage, checked: at most MAX_PANES distinct whole-number panes, ratios kept in (0, 1).
 *  Null when it is anything else. */
export function parseLayout(v: unknown, depth = 0): Layout | null {
  if (!v || typeof v !== "object" || Array.isArray(v) || depth > MAX_PANES) return null;
  const o = v as Record<string, unknown>;
  let out: Layout | null = null;
  if ("pane" in o) out = typeof o.pane === "number" && Number.isInteger(o.pane) && o.pane >= 0 && o.pane < 1_000_000 ? { pane: o.pane } : null;
  else if ((o.dir === "row" || o.dir === "col") && typeof o.ratio === "number" && Number.isFinite(o.ratio)) {
    const a = parseLayout(o.a, depth + 1);
    const b = parseLayout(o.b, depth + 1);
    if (a && b) out = { dir: o.dir, ratio: Math.min(0.95, Math.max(0.05, o.ratio)), a, b };
  }
  if (!out || depth > 0) return out;
  const all = panesOf(out);
  return all.length <= MAX_PANES && new Set(all).size === all.length ? out : null;
}

type KeyLike = { key: string; code?: string; metaKey: boolean; ctrlKey: boolean; altKey: boolean; shiftKey: boolean; getModifierState?: (k: string) => boolean };

const isKey = (e: KeyLike, letter: string) =>
  e.key.toLowerCase() === letter || (!/^[a-z]$/i.test(e.key) && e.code === `Key${letter.toUpperCase()}`);
const ARROWS: Record<string, FocusDir> = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" };
const VIM_DIRS: readonly [string, FocusDir][] = [
  ["h", "left"],
  ["j", "down"],
  ["k", "up"],
  ["l", "right"],
];
const vimDir = (e: KeyLike): FocusDir | undefined => VIM_DIRS.find(([letter]) => isKey(e, letter))?.[1];
const isBracket = (e: KeyLike, side: "[" | "]") => e.code === (side === "]" ? "BracketRight" : "BracketLeft") || (!e.code && e.key === side);
const isEqual = (e: KeyLike) => e.code === "Equal" || (!e.code && (e.key === "=" || e.key === "+"));
const isBackslash = (e: KeyLike) => e.code === "Backslash" || (!e.code && (e.key === "\\" || e.key === "|"));

export type PaneKey =
  | { kind: "split"; dir: "right" | "down" }
  | { kind: "auto-split" }
  | { kind: "close" }
  | { kind: "focus"; dir: FocusDir }
  | { kind: "move"; dir: FocusDir }
  | { kind: "resize"; dir: FocusDir }
  | { kind: "step"; step: 1 | -1 }
  | { kind: "zoom" }
  | { kind: "equalize" };

/** A pane key, or null. macOS: ⌘D split right, ⌘⇧D split down, ⌘⇧\ auto-split, ⌘W close the pane, ⌘⌥arrows move
 *  between panes, ⌘⇧⌥arrows move the pane itself, ⌘⌃arrows resize the pane, ⌘] / ⌘[ the next / previous pane,
 *  ⌘⇧↩ zoom the pane (again: back), ⌘⌃= even them out. Elsewhere Ctrl+<key> in a terminal is the program's (Ctrl+D,
 *  Ctrl+W), so: Ctrl+Shift+D right, Alt+Shift+D down (Orca's), Ctrl+Shift+\ auto-split, Ctrl+Shift+W close,
 *  Ctrl+Alt+arrows move between, Ctrl+Alt+Shift+arrows move the pane, Alt+Shift+arrows resize the pane, Ctrl+Tab /
 *  Ctrl+Shift+Tab next / previous, Ctrl+Shift+Enter zoom, Ctrl+Alt+= even out (not AltGr, which types a character
 *  there). With `opts.vimKeys`, H/J/K/L also focus/move panes alongside arrows (⌘⌥ / ⌘⇧⌥ on macOS, Ctrl+Alt /
 *  Ctrl+Alt+Shift elsewhere, skipping AltGr). */
export function paneKey(e: KeyLike, mac: boolean, opts?: { vimKeys?: boolean }): PaneKey | null {
  const dir = ARROWS[e.key];
  const vdir = opts?.vimKeys ? vimDir(e) : undefined;
  if (mac) {
    if (!e.metaKey) return null;
    if (e.ctrlKey) {
      if (!e.altKey && !e.shiftKey && dir) return { kind: "resize", dir };
      return !e.altKey && !e.shiftKey && isEqual(e) ? { kind: "equalize" } : null;
    }
    const moveDir = dir ?? vdir;
    if (moveDir && e.altKey) return { kind: e.shiftKey ? "move" : "focus", dir: moveDir };
    if (e.altKey) return null;
    if (isKey(e, "d")) return { kind: "split", dir: e.shiftKey ? "down" : "right" };
    if (e.shiftKey && isBackslash(e)) return { kind: "auto-split" };
    if (e.shiftKey && e.key === "Enter") return { kind: "zoom" };
    if (e.shiftKey) return null;
    if (isKey(e, "w")) return { kind: "close" };
    if (isBracket(e, "]")) return { kind: "step", step: 1 };
    if (isBracket(e, "[")) return { kind: "step", step: -1 };
    return null;
  }
  if (e.metaKey) return null;
  const altGr = !!e.getModifierState?.("AltGraph");
  if (dir && e.ctrlKey && e.altKey) return { kind: e.shiftKey ? "move" : "focus", dir };
  const altGrVimChar = e.key.length === 1 && !/^[hjkl]$/i.test(e.key) && /^[\x21-\x7e\u00a0-\u024f\u20ac]$/.test(e.key);
  if (vdir && e.ctrlKey && e.altKey && !altGr && !altGrVimChar) {
    return { kind: e.shiftKey ? "move" : "focus", dir: vdir };
  }
  // AltGr reads as Ctrl+Alt: AltGr+= types } on French AZERTY (~ Swiss, | Danish), so only a key that still says = or
  // + evens the panes out, and never with AltGr held
  if (e.ctrlKey && e.altKey && !e.shiftKey && isEqual(e) && (e.key === "=" || e.key === "+") && !altGr) return { kind: "equalize" };
  if (e.key === "Tab" && e.ctrlKey && !e.altKey) return { kind: "step", step: e.shiftKey ? -1 : 1 };
  if (!e.shiftKey) return null;
  if (dir && e.altKey && !e.ctrlKey && !altGr) return { kind: "resize", dir };
  if (e.key === "Enter" && e.ctrlKey && !e.altKey) return { kind: "zoom" };
  if (isBackslash(e) && e.ctrlKey && !e.altKey) return { kind: "auto-split" };
  if (isKey(e, "d") && e.ctrlKey && !e.altKey) return { kind: "split", dir: "right" };
  if (isKey(e, "d") && e.altKey && !e.ctrlKey) return { kind: "split", dir: "down" };
  if (isKey(e, "w") && e.ctrlKey && !e.altKey) return { kind: "close" };
  return null;
}
