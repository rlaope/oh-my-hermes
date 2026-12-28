// Terminal themes kept as files: `~/.omher/term-themes/<id>/`, which a person (Settings › Terminal) and an agent edit
// alike. The shell reads and checks them (../theme-host.ts); this holds what it said, the changes made here that are not
// written yet, and for a file that is not valid now the last version that was. The settings keep only which one is picked.
import type { TermCursor, TermEditKey } from "./settings";
import { themeHost } from "../theme-host";

export type TermFit = "cover" | "contain" | "tile";
export type TermSoften = "none" | "light" | "strong";
export const TERM_FITS: readonly TermFit[] = ["cover", "contain", "tile"];
export const TERM_SOFTENS: readonly TermSoften[] = ["none", "light", "strong"];
/** How much of the theme's background covers what is behind it. The least is raised as the picture needs (veil.ts). */
export const TERM_VEIL = { min: 0, max: 0.95, start: 0.8 } as const;

export type FileBackground =
  | { type: "none" }
  | { type: "gradient"; from: string; to: string; angle: number; veil: number }
  | { type: "image"; file: string; fit: TermFit; soften: TermSoften; veil: number };

/** What a theme may set of the look beside its colours. One it leaves out stays the person's own setting. */
export interface FileLook {
  fontFamily?: string;
  fontSize?: number;
  lineHeight?: number;
  cursorStyle?: TermCursor;
  cursorBlink?: boolean;
  padding?: number;
}

/** A checked `theme.json`, version 1, with the defaults filled in (term_themes.rs `Theme`). */
export interface FileTheme extends FileLook {
  version: 1;
  id: string;
  name: string;
  author?: string;
  license?: string;
  kind: "dark" | "light";
  colors?: Partial<Record<TermEditKey | "selectionForeground", string>>;
  background: FileBackground;
}

/** Why a file is not used: the field, what is wrong, and what is accepted there. */
export interface FileProblem {
  field: string;
  wrong: "missing" | "unknown" | "refused";
  accepted: string;
}

/** A folder as the shell tells of it (term_themes.rs `Entry`). */
export interface ThemeEntry {
  id: string;
  theme: FileTheme | null;
  problems: FileProblem[];
  stamp: string;
  picture: string;
  spare: string | null;
  /** comes with omher: there is no folder, and it is not written */
  bundled?: boolean;
}

/** A theme as the page has it. */
export interface ThemeFile {
  id: string;
  /** what is drawn: the last valid version, with the changes on their way to the file; null: there was none yet */
  theme: FileTheme | null;
  /** which picture that is: another value, another picture */
  picture: string;
  /** the last picture the theme used, when it uses none now and the file is still there */
  spare: string | null;
  /** what is wrong with the file as it is now */
  problems: FileProblem[];
  /** the last change made here did not reach the file */
  unsaved: boolean;
  /** comes with omher: read only (settings/terminal/own-theme.ts makes a copy to change) */
  bundled: boolean;
}

type Gradient = Extract<FileBackground, { type: "gradient" }>;
type Picture = Extract<FileBackground, { type: "image" }>;
/** A background to have, or parts of the one there is (its `type` says which it is meant for). */
type BackgroundPatch = FileBackground | (Partial<Gradient> & { type: "gradient" }) | (Partial<Picture> & { type: "image" });
/** What to change: of `colors` only the ones named, and of `background` only the parts named. */
export type ThemePatch = Partial<Omit<FileTheme, "version" | "id" | "background">> & { background?: BackgroundPatch };

/** What a background's file may leave out (term_themes.rs fills in the same). */
const REST = {
  none: {},
  gradient: { angle: 135, veil: TERM_VEIL.start },
  image: { fit: "cover", soften: "none", veil: TERM_VEIL.start },
} as const;

function withBackground(was: FileBackground, b: BackgroundPatch): FileBackground {
  if (was.type === b.type) return { ...was, ...b } as FileBackground;
  // meant for a background another writer has taken away since: a part of it has nothing to go on
  const whole = b.type === "none" || (b.type === "image" ? b.file !== undefined : b.from !== undefined && b.to !== undefined);
  return whole ? ({ ...REST[b.type], ...b } as FileBackground) : was;
}
/** `theme` with a change made on it: every colour and part it does not name stays as `theme` has it. */
function withPatch(theme: FileTheme, { colors, background, ...rest }: ThemePatch): FileTheme {
  return {
    ...theme,
    ...rest,
    ...(colors ? { colors: { ...theme.colors, ...colors } } : {}),
    ...(background ? { background: withBackground(theme.background, background) } : {}),
  };
}
/** Two changes that wait, as one. */
function joined(a: ThemePatch, b: ThemePatch): ThemePatch {
  const background = a.background && b.background && a.background.type === b.background.type ? ({ ...a.background, ...b.background } as BackgroundPatch) : (b.background ?? a.background);
  return { ...a, ...b, ...(a.colors || b.colors ? { colors: { ...a.colors, ...b.colors } } : {}), ...(background ? { background } : {}) };
}

interface Job {
  patch: ThemePatch;
  drop: string | null;
  /** shown before it is written; a new picture is not (which one it is comes back with the save) */
  early: boolean;
  done: Promise<boolean>;
}

let kept = new Map<string, { entry: ThemeEntry; good: { theme: FileTheme; picture: string } | null }>();
const jobs = new Map<string, Job[]>();
const failed = new Set<string>();
let shown: readonly ThemeFile[] = [];
const listeners = new Set<() => void>();
let started = false;

/** Hear that a theme changed, from outside or here. */
export function onThemeFiles(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

/** Every theme folder, and every theme that comes with omher, by name; the same array, and the same objects in it, while nothing changed. */
export function themeFiles(): readonly ThemeFile[] {
  if (!started) {
    const host = themeHost();
    if (host) {
      started = true;
      host.onChange(() => void reload());
      void reload();
    }
  }
  return shown;
}
export const themeFile = (id: string): ThemeFile | undefined => themeFiles().find((f) => f.id === id);

function show(): void {
  const next = [...kept].map(([id, { entry, good }]): ThemeFile => {
    const early = (jobs.get(id) ?? []).filter((j) => j.early).map((j) => j.patch);
    const f = { id, theme: good && early.reduce(withPatch, good.theme), picture: good?.picture ?? "", spare: entry.spare, problems: entry.problems, unsaved: failed.has(id), bundled: !!entry.bundled };
    const was = shown.find((x) => x.id === id);
    return was && JSON.stringify(was) === JSON.stringify(f) ? was : f;
  });
  if (next.length === shown.length && next.every((f, i) => f === shown[i])) return;
  shown = next;
  for (const fn of listeners) fn();
}

/** A file that is not valid keeps its last valid look, but a person's own folder never that of omher's theme by its name. */
function hold(entry: ThemeEntry) {
  const was = kept.get(entry.id);
  const good = was && !!was.entry.bundled === !!entry.bundled ? was.good : null;
  return { entry, good: entry.theme ? { theme: entry.theme, picture: entry.picture } : good };
}

/** Counts readings of the folders and writes to them, and when each theme was last written: a reading does not hold up a
 *  write, so what it says of a theme written since it began is old. */
let clock = 0;
let readAt = 0;
const wroteAt = new Map<string, number>();
function keep(entry: ThemeEntry): void {
  kept.set(entry.id, hold(entry));
  wroteAt.set(entry.id, ++clock);
}

/** The folders as they are now. */
export async function readThemeFiles(): Promise<void> {
  themeFiles();
  await reload();
}

async function reload(): Promise<void> {
  const began = ++clock;
  try {
    const entries = await themeHost()!.read();
    if (began < readAt) return; // a later reading was quicker
    readAt = began;
    const newer = [...kept].filter(([id]) => (wroteAt.get(id) ?? 0) > began);
    kept = new Map([...entries.map((e) => [e.id, hold(e)] as const), ...newer].sort(([a], [b]) => (a < b ? -1 : 1)));
    show();
  } catch {
    /* what is shown stays */
  }
}

const isError = (e: unknown, code: string) => (e instanceof Error ? e.message : String(e)) === code;

/** Write one change. The file may have been changed from outside since it was read: the change is then made again on what
 *  it says now, so only the fields changed here are written over. A file that is not valid is left alone. */
async function put(id: string, job: Job): Promise<boolean> {
  const host = themeHost();
  let ok = false;
  for (let tries = 0; host && tries < 3; tries++) {
    const entry = kept.get(id)?.entry;
    if (!entry?.theme) break;
    try {
      const saved = await host.save(withPatch(entry.theme, job.patch), entry.stamp, job.drop);
      keep(saved);
      ok = true;
      break;
    } catch (e) {
      if (!isError(e, "changed")) break;
      await reload();
    }
  }
  if (ok) failed.delete(id);
  else failed.add(id);
  const left = jobs.get(id)!.filter((j) => j !== job);
  if (left.length) jobs.set(id, left);
  else jobs.delete(id);
  show();
  return ok;
}

let last: Promise<unknown> = Promise.resolve();

/** Change a theme: shown at once, written after the changes before it. A run of changes (a colour being dragged) that
 *  waits for its turn is written as one. False: it could not be written, and what is shown is the file again. */
export function editThemeFile(id: string, patch: ThemePatch, drop: string | null = null): Promise<boolean> {
  const f = themeFile(id);
  if (!f?.theme || f.problems.length || f.bundled) return Promise.resolve(false);
  const was = f.theme.background;
  const b = patch.background;
  const early = b?.type !== "image" || (was.type === "image" && (b.file === undefined || b.file === was.file));
  const list = jobs.get(id) ?? [];
  // the first may be on its way already
  const waiting = list.length > 1 ? list[list.length - 1] : undefined;
  if (waiting && waiting.early === early && !waiting.drop && !drop) {
    waiting.patch = joined(waiting.patch, patch);
    show();
    return waiting.done;
  }
  const job: Job = { patch: { ...patch }, drop, early, done: Promise.resolve(false) };
  jobs.set(id, [...list, job]);
  last = job.done = last.then(() => put(id, job));
  show();
  return job.done;
}

/** Make a theme's folder, under `id` or the first free `id-2`, `id-3`…; its id. Throws when it could not be made. */
export async function addThemeFile(id: string, theme: Omit<FileTheme, "version" | "id">): Promise<string> {
  const host = themeHost();
  for (let n = 1; host && n <= 200; n++) {
    const free = n === 1 ? id : `${id}-${n}`;
    if (kept.has(free)) continue;
    try {
      const entry = await host.save({ ...theme, version: 1, id: free, name: n === 1 ? theme.name : `${theme.name} ${n}` }, null, null);
      keep(entry);
      show();
      return free;
    } catch (e) {
      if (!isError(e, "exists")) throw e;
    }
  }
  throw new Error("no theme folder");
}

/** Tests: as if the app had just started. */
export function resetThemeFiles(): void {
  kept = new Map();
  jobs.clear();
  failed.clear();
  wroteAt.clear();
  shown = [];
  started = false;
  last = Promise.resolve();
}
