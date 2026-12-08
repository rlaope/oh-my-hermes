// TERMINALS folder groups, Orca-style (owner, 2026-11-16 "사이드바 세션 쪽에 폴더 orca마냥"): each folder header
// collapses and expands its sessions, the whole list collapses or expands at once, headers reorder by drag, and a
// session opened inside a collapsed folder opens that folder (reveal). A folder the person added from the right-click
// menu ("New folder…") is a group of its own even with no session in it. Kept on this computer (localStorage
// `omher.term.folders`), never in Hermes; omher makes and deletes no folder on disk for it. The pure helpers below carry the rules; `useTermFolders` is the store.
import { useSyncExternalStore } from "react";

export const FOLDERS_KEY = "omher.term.folders";

export interface FolderPrefs {
  /** folders (cwd) whose sessions are hidden under their header */
  collapsed: string[];
  /** folders in the order the person dragged them into; folders not named here follow in their own order */
  order: string[];
  /** folders the person added from the menu: each is listed as a group even while no session runs in it. Absent
   *  while there is none, so a record saved before this field, and one of a person who never adds a folder, read and
   *  save as they always did. Read it through `addedFolders`. */
  added?: string[];
}

/** A folder as the list shows it and starts sessions in: the path as written, with repeated separators made one and
 *  a trailing one dropped; the root stays (`/`, `C:\\`). A Windows path (`C:\\…`, `C:/…`, `\\\\server\\…`) is spelled with
 *  backslashes. Letters and their case are left as they came, so what a shell is started in is still a path the
 *  system gave. Nothing is looked up on disk and `~` is never expanded. */
export function pathSpelling(path: string): string {
  if (!path) return path;
  const unc = path.startsWith("\\\\");
  if (unc || /^[A-Za-z]:[\\/]/.test(path)) {
    const p = (unc ? "\\" : "") + path.replace(/[\\/]+/g, "\\");
    return /^[A-Za-z]:\\$/.test(p) ? p : p.replace(/\\$/, "");
  }
  const p = path.replace(/\/+/g, "/");
  return p.length > 1 ? p.replace(/\/$/, "") : p;
}

/** One key per folder: what every comparison here goes by (a session's folder, the folder dialog's answer, the saved
 *  `collapsed` / `order`, an added folder, a folder found gone). `pathSpelling`, then composed Unicode (NFC): macOS
 *  hands a shell's folder over decomposed (NFD), so a Korean folder name reported by the shell and the same folder
 *  picked in the dialog were two groups. A drive-letter path (`C:\\…`) is also case-folded, as Windows compares
 *  names: `C:\\Users` and `c:\\users` are one folder. A macOS or Linux path keeps its case (a macOS volume can be
 *  case-sensitive and Linux always is), and so does a `\\\\server\\share` path, whose case rules are the server's. A key
 *  is for comparing only: it is never shown and never sent to a shell. */
export function pathKey(path: string): string {
  const p = pathSpelling(path).normalize("NFC");
  return /^[A-Za-z]:\\/.test(p) ? p.toLowerCase() : p;
}

/** `paths` as spelled, once per folder (the first spelling of each wins). */
function onePerFolder(paths: readonly string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const c of paths) {
    const key = pathKey(c);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(pathSpelling(c));
  }
  return out;
}

/** `~` or `~/…`: a shell's shorthand, not a folder a program can start in. It is never expanded here and never kept
 *  as an added folder. */
export const isTildePath = (path: string): boolean => /^~(?:$|[\\/])/.test(path);

const EMPTY: FolderPrefs = { collapsed: [], order: [] };
const NO_ADDED: readonly string[] = [];

/** The folders the person added, newest first (none: the same empty list every time). */
export const addedFolders = (p: FolderPrefs): readonly string[] => p.added ?? NO_ADDED;

/** `p` with `added` as its added folders (no field when there is none). */
function setAdded(p: FolderPrefs, added: string[]): FolderPrefs {
  const { added: _was, ...rest } = p;
  return added.length ? { ...rest, added } : rest;
}
const MAX = 200;

export function parseFolderPrefs(raw: string | null): FolderPrefs {
  try {
    const v = JSON.parse(raw ?? "null") as Partial<FolderPrefs> | null;
    const strings = (x: unknown) => (Array.isArray(x) ? x.filter((s): s is string => typeof s === "string") : []);
    // a record saved with another spelling of a folder (`/a/b/`) reads as that folder, once. This is also how a
    // record saved under an older key reads: `collapsed` and `order` were keyed by the spelling alone, so a folder
    // saved decomposed (NFD) or as `C:\\Users` is mapped to its key here and stays collapsed and in its place; two
    // saved names of one folder become one, at the first one's place
    const keys = (x: unknown) => [...new Set(strings(x).map(pathKey))].slice(0, MAX);
    // `added` is newer than the other two: a record saved before it reads as none added. It keeps each folder's own
    // spelling (it is shown and started in), once per folder
    const added = onePerFolder(strings(v?.added).filter((c) => c !== "" && !isTildePath(c))).slice(0, MAX);
    return setAdded({ collapsed: keys(v?.collapsed), order: keys(v?.order) }, added);
  } catch {
    return EMPTY;
  }
}

/** `groups` in the saved order: named folders first as saved, the rest after them as they came. */
export function orderFolders<T extends { cwd: string }>(groups: readonly T[], order: readonly string[]): T[] {
  const at = new Map<string, number>();
  for (const c of order) if (!at.has(pathKey(c))) at.set(pathKey(c), at.size);
  const of = (cwd: string) => at.get(pathKey(cwd));
  return groups
    .map((g, i) => ({ g, i }))
    .sort((a, b) => (of(a.g.cwd) ?? order.length + a.i) - (of(b.g.cwd) ?? order.length + b.i))
    .map((x) => x.g);
}

/** Move folder `cwd` to place `to` among `shown` (the folders as the list shows them now). The saved order holds keys. */
export function moveFolder(shown: readonly string[], cwd: string, to: number): string[] {
  cwd = pathKey(cwd);
  shown = [...new Set(shown.map(pathKey))];
  const rest = shown.filter((c) => c !== cwd);
  const i = Math.max(0, Math.min(rest.length, to));
  return [...rest.slice(0, i), cwd, ...rest.slice(i)];
}

export function toggleFolder(p: FolderPrefs, cwd: string, collapsed?: boolean): FolderPrefs {
  cwd = pathKey(cwd);
  const on = collapsed ?? !p.collapsed.includes(cwd);
  const rest = p.collapsed.filter((c) => c !== cwd);
  return { ...p, collapsed: on ? [...rest, cwd] : rest };
}

/** Collapse every folder in `all` (true) or open them all (false). */
export function setAllFolders(p: FolderPrefs, all: readonly string[], collapsed: boolean): FolderPrefs {
  all = all.map(pathKey);
  return { ...p, collapsed: collapsed ? [...new Set([...p.collapsed, ...all])] : p.collapsed.filter((c) => !all.includes(c)) };
}

/** Every folder of `all` but `keep` collapsed, `keep` open. */
export function collapseOthers(p: FolderPrefs, all: readonly string[], keep: string): FolderPrefs {
  return toggleFolder(setAllFolders(p, all.filter((c) => pathKey(c) !== pathKey(keep)), true), keep, false);
}

/** Whether `cwd` is one of the folders the person added, however either is spelled. */
export const isAddedFolder = (p: FolderPrefs, cwd: string): boolean => addedFolders(p).some((c) => pathKey(c) === pathKey(cwd));

/** The person picked folder `cwd` in "New folder…". A folder already in the list (`listed`: the groups shown now, by
 *  a session or added before) only opens; a new one is added, open, at the top of the saved order, kept as the
 *  dialog spelled it. */
export function addFolder(p: FolderPrefs, cwd: string, listed: readonly string[] = []): FolderPrefs {
  const key = pathKey(cwd);
  const keys = listed.map(pathKey);
  if (!key || isTildePath(key)) return p;
  const open = p.collapsed.includes(key) ? toggleFolder(p, key, false) : p;
  if (isAddedFolder(p, key) || keys.includes(key)) return open;
  // the folders shown now keep their places under it, named or not
  const order = [...new Set([key, ...orderFolders(keys.map((c) => ({ cwd: c })), p.order).map((g) => g.cwd), ...p.order])].slice(0, MAX);
  return setAdded({ ...open, order }, [pathSpelling(cwd), ...addedFolders(p)].slice(0, MAX));
}

/** "Remove from list": `cwd` is no longer an added folder. Nothing on disk changes, and while a session runs there
 *  its group stays (sessions make their own group). */
export function removeFolder(p: FolderPrefs, cwd: string): FolderPrefs {
  if (!isAddedFolder(p, cwd)) return p;
  return setAdded(p, addedFolders(p).filter((c) => pathKey(c) !== pathKey(cwd)));
}

/** `groups` (the folders sessions run in) and, after them, an empty group for each added folder none runs in. */
export function withAdded<T>(groups: readonly { cwd: string; rows: T[] }[], added: readonly string[]): { cwd: string; rows: T[] }[] {
  const have = new Set(groups.map((g) => pathKey(g.cwd)));
  return [...groups, ...onePerFolder(added.filter((c) => !have.has(pathKey(c)))).map((cwd) => ({ cwd, rows: [] as T[] }))];
}

/** TERMINALS groups: sessions by folder (one group per folder however its path is spelled or composed, by `pathKey`),
 *  in the order each folder first appears in `list` (newest first). A group is named by its first session's folder as
 *  spelled (`pathSpelling`), which is also the folder its `+` starts in. */
export function folderGroups<T extends { cwd: string }>(list: readonly T[]): { cwd: string; rows: T[] }[] {
  const out = new Map<string, { cwd: string; rows: T[] }>();
  for (const r of list) {
    const key = pathKey(r.cwd);
    const g = out.get(key);
    if (g) g.rows.push(r);
    else out.set(key, { cwd: pathSpelling(r.cwd), rows: [r] });
  }
  return [...out.values()];
}

/** Normalize a remote session's folder path so `"~"`, `"~/"`, `""` collapse to `"~"` and trailing slashes are trimmed. */
export function normalizeRemoteCwd(raw?: string): string {
  const s = (raw ?? "").trim().replace(/\\/g, "/");
  if (!s || s === "~" || s === "~/") return "~";
  if (s === "/") return "/";
  return s.replace(/\/+$/, "") || "/";
}

/** Group a remote machine's terminal sessions by normalized `remoteCwd` (newest folder first, matching local `folderGroups`). */
export function remoteFolderGroups<T extends { remoteCwd?: string }>(list: readonly T[]): { cwd: string; rows: T[] }[] {
  const out = new Map<string, { cwd: string; rows: T[] }>();
  for (const r of list) {
    const cwd = normalizeRemoteCwd(r.remoteCwd);
    const g = out.get(cwd);
    if (g) g.rows.push(r);
    else out.set(cwd, { cwd, rows: [r] });
  }
  return [...out.values()];
}

export const isCollapsed = (p: FolderPrefs, cwd: string): boolean => p.collapsed.includes(pathKey(cwd));
export const allCollapsed = (p: FolderPrefs, all: readonly string[]): boolean => all.length > 0 && all.every((c) => isCollapsed(p, c));

/** A collapsed folder's header summary: how many sessions, whether one prints output now, whether one waits on the
 *  person (a wait omher knows: `bell`, a bot's request to type), whether one rang unseen (`news`: finished or waiting,
 *  not known which), whether one failed. */
export interface FolderSummary {
  count: number;
  busy: boolean;
  needs: boolean;
  news: boolean;
  failed: boolean;
}
export function folderSummary(statuses: readonly ("busy" | "news" | "bell" | "ok" | "err" | null)[]): FolderSummary {
  return { count: statuses.length, busy: statuses.includes("busy"), needs: statuses.includes("bell"), news: statuses.includes("news"), failed: statuses.includes("err") };
}

// ---- pure Space badge & Git worktree grouping -------------------------------------------------------------------

export function firstGrapheme(s: string): string {
  if (!s) return "";
  if (typeof Intl !== "undefined" && typeof Intl.Segmenter === "function") {
    const seg = new Intl.Segmenter(undefined, { granularity: "grapheme" });
    for (const part of seg.segment(s)) return part.segment;
  }
  return Array.from(s)[0] ?? "";
}

function leafName(cwd: string): string {
  const p = pathSpelling(cwd).normalize("NFC");
  if (!p) return "";
  if (p === "/" || p === "~") return p;
  if (/^[A-Za-z]:\\$/.test(p)) return p[0].toUpperCase();
  const win = p.startsWith("\\\\") || /^[A-Za-z]:\\/.test(p);
  const parts = p.split(win ? "\\" : "/").filter(Boolean);
  return parts[parts.length - 1] ?? p;
}

function hashTone(key: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < key.length; i++) {
    h ^= key.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0) % 6;
}

/** Clean 1–2 character Space badge initials and deterministic neutral/cool tone index (`0..5`, never warning amber)
 *  derived purely from `cwd`. */
export function spaceBadge(cwd: string): { initials: string; tone: number } {
  const tone = hashTone(pathKey(cwd));
  const raw = leafName(cwd).trim();
  if (!raw) return { initials: "?", tone };
  if (raw === "/" || raw === "~") return { initials: raw, tone };

  const stripped = raw.replace(/^\.+/, "");
  const name = stripped || raw;

  const lead = firstGrapheme(name);
  if (!/^[\x00-\x7F]+$/.test(lead)) {
    return { initials: lead.toLocaleUpperCase(), tone };
  }

  const words = name
    .split(/[-_.\s]+/)
    .map((w) => w.replace(/^[^A-Za-z0-9]+/, ""))
    .filter(Boolean);

  if (words.length >= 2) {
    const a = firstGrapheme(words[0]);
    const b = firstGrapheme(words[words.length - 1]);
    if (/^[A-Za-z0-9]$/.test(a) && /^[A-Za-z0-9]$/.test(b)) {
      return { initials: (a + b).toUpperCase(), tone };
    }
    if (!/^[\x00-\x7F]+$/.test(a)) {
      return { initials: a.toLocaleUpperCase(), tone };
    }
  }

  if (words.length >= 1) {
    const first = words[0];
    const g0 = firstGrapheme(first);
    if (!/^[\x00-\x7F]+$/.test(g0)) {
      return { initials: g0.toLocaleUpperCase(), tone };
    }
    const alnum = first.replace(/[^A-Za-z0-9]/g, "");
    if (alnum.length > 0) {
      return { initials: alnum.slice(0, 2).toUpperCase(), tone };
    }
  }

  return { initials: lead.toUpperCase(), tone };
}

interface ParsedWorktree {
  parentName: string;
  worktreeLabel: string;
  parentPath: string;
}

function splitPathParts(cwd: string): { prefix: string; sep: "/" | "\\"; segments: string[] } | null {
  if (!cwd || isTildePath(cwd)) return null;
  const p = pathSpelling(cwd);
  if (!p) return null;
  if (p.startsWith("\\\\")) {
    const parts = p.slice(2).split("\\").filter(Boolean);
    if (parts.length < 3) return null;
    return { prefix: `\\\\${parts[0]}\\${parts[1]}`, sep: "\\", segments: parts.slice(2) };
  }
  if (/^[A-Za-z]:\\/.test(p)) {
    const rest = p.slice(3);
    if (!rest) return null;
    return { prefix: p.slice(0, 3), sep: "\\", segments: rest.split("\\").filter(Boolean) };
  }
  if (p === "/") return null;
  if (p.startsWith("/")) {
    return { prefix: "/", sep: "/", segments: p.slice(1).split("/").filter(Boolean) };
  }
  return { prefix: "", sep: "/", segments: p.split("/").filter(Boolean) };
}

function joinPathParts(prefix: string, sep: "/" | "\\", segments: readonly string[]): string {
  const tail = segments.join(sep);
  if (!prefix) return tail;
  if (prefix === "/" || prefix.endsWith("\\")) return `${prefix}${tail}`;
  return tail ? `${prefix}${sep}${tail}` : prefix;
}

function parseWorktreePath(cwd: string): ParsedWorktree | null {
  const parts = splitPathParts(cwd);
  if (!parts || parts.segments.length < 2) return null;
  const { prefix, sep, segments } = parts;

  for (let i = 0; i < segments.length - 1; i++) {
    const seg = segments[i];
    const cmp = sep === "\\" ? seg.toLowerCase() : seg;
    if (cmp === ".worktrees" || cmp === ".git-worktrees") {
      if (i === 0) continue;
      const parentName = segments[i - 1];
      const worktreeLabel = segments.slice(i + 1).join("/");
      if (!parentName || !worktreeLabel) continue;
      const parentPath = joinPathParts(prefix, sep, segments.slice(0, i));
      return { parentName, worktreeLabel, parentPath };
    }
    for (const suffix of ["-worktrees", "-wt"] as const) {
      if (cmp.endsWith(suffix) && seg.length > suffix.length) {
        const parentName = seg.slice(0, -suffix.length);
        const worktreeLabel = segments.slice(i + 1).join("/");
        if (!parentName || !worktreeLabel) continue;
        const parentPath = joinPathParts(prefix, sep, [...segments.slice(0, i), parentName]);
        return { parentName, worktreeLabel, parentPath };
      }
    }
  }
  return null;
}

/** Pure path-based detection for common Git worktree conventions (`<parent>-worktrees/<rest>`, `<parent>-wt/<rest>`,
 *  `<parent>/.worktrees/<rest>`, `<parent>/.git-worktrees/<rest>`). Zero filesystem I/O, cross-platform `/` and `\`. */
export function worktreeParentName(cwd: string): { parentName: string; worktreeLabel: string } | null {
  const parsed = parseWorktreePath(cwd);
  return parsed ? { parentName: parsed.parentName, worktreeLabel: parsed.worktreeLabel } : null;
}

export interface SpaceGroup<T> {
  cwd: string;
  rows: T[];
  worktrees: { cwd: string; label: string; rows: T[] }[];
}

/** Group flat folder groups into top-level Spaces with nested Git worktrees.
 *  Nests a worktree group under its matching parent Space (by normalized `pathKey`) when that parent exists in
 *  `groups`. Never creates a phantom parent folder: unmatched worktrees stay standalone top-level Spaces in
 *  their original caller order, and no row is ever dropped. */
export function groupSpaces<T>(groups: readonly { cwd: string; rows: T[] }[]): SpaceGroup<T>[] {
  const items = groups.map((g) => ({
    key: pathKey(g.cwd),
    space: { cwd: g.cwd, rows: g.rows, worktrees: [] } as SpaceGroup<T>,
    wt: parseWorktreePath(g.cwd),
  }));

  const byKey = new Map<string, (typeof items)[number]>();
  for (const item of items) {
    if (!byKey.has(item.key)) byKey.set(item.key, item);
  }

  const parentOf = new Map<(typeof items)[number], (typeof items)[number]>();
  for (const item of items) {
    if (!item.wt) continue;
    const parentKey = pathKey(item.wt.parentPath);
    if (parentKey === item.key) continue;
    const parent = byKey.get(parentKey);
    if (parent) parentOf.set(item, parent);
  }

  const topLevel: SpaceGroup<T>[] = [];
  for (const item of items) {
    const parent = parentOf.get(item);
    if (parent && !parentOf.has(parent) && item.wt) {
      parent.space.worktrees.push({
        cwd: item.space.cwd,
        label: item.wt.worktreeLabel,
        rows: item.space.rows,
      });
    } else {
      topLevel.push(item.space);
    }
  }
  return topLevel;
}

// ---- the store --------------------------------------------------------------------------------------------------

let prefs: FolderPrefs = EMPTY;
let loaded = false;
const listeners = new Set<() => void>();

function load(): FolderPrefs {
  if (!loaded) {
    loaded = true;
    try {
      prefs = parseFolderPrefs(localStorage.getItem(FOLDERS_KEY));
    } catch {
      prefs = EMPTY;
    }
  }
  return prefs;
}

export function getFolderPrefs(): FolderPrefs {
  return load();
}

export function setFolderPrefs(next: FolderPrefs): void {
  load();
  if (next === prefs) return;
  prefs = next;
  try {
    localStorage.setItem(FOLDERS_KEY, JSON.stringify(prefs));
  } catch {
    /* no storage */
  }
  for (const fn of listeners) fn();
}

/** Open folder `cwd` if it is collapsed (a session in it was opened: reveal its row). */
export function revealFolder(cwd: string): void {
  if (isCollapsed(load(), cwd)) setFolderPrefs(toggleFolder(prefs, cwd, false));
}

// ---- folders found gone ---------------------------------------------------------------------------------------------
// A listed folder can be deleted on disk while omher keeps its group (an added folder is kept with no session in it).
// omher looks nothing up on disk for the list: it learns a folder is gone only when a shell asked to start there
// reports another folder (the host starts it in home). Kept for this run of the app only, never saved.

/** The folder a shell runs in when that is not the folder it was asked to start in (`wanted`): the host's own
 *  answer, `got`. Null when it runs where it was asked, or was asked for no folder. */
export function ranElsewhere(wanted: string | null | undefined, got: string | null | undefined): string | null {
  if (!wanted || !got) return null;
  return pathKey(wanted) === pathKey(got) ? null : got;
}

let gone: readonly string[] = [];

/** Folder `cwd` was found gone (`on`), or a shell started in it after all (`on` false). */
export function setFolderGone(cwd: string, on: boolean): void {
  const key = pathKey(cwd);
  if (!key || gone.includes(key) === on) return;
  gone = on ? [...gone, key] : gone.filter((c) => c !== key);
  for (const fn of listeners) fn();
}

export const goneFolders = (): readonly string[] => gone;
export const isFolderGone = (cwd: string): boolean => gone.includes(pathKey(cwd));

const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
};

export function useFolderPrefs(): FolderPrefs {
  return useSyncExternalStore(subscribe, getFolderPrefs, getFolderPrefs);
}

/** The folders found gone in this run of the app (their group says so). */
export function useGoneFolders(): readonly string[] {
  return useSyncExternalStore(subscribe, goneFolders, goneFolders);
}
