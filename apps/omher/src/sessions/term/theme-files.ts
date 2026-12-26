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
}

/** A theme as the page has it. */
export interface ThemeFile {
  id: string;
  /** what is drawn: the last valid version, with the changes on their way to the file; null: there was none yet */
  theme: FileTheme | null;
  /** which picture that is: another value, another picture */
  picture: string;
  /** a picture in the folder that the theme does not use now */
  spare: string | null;
  /** what is wrong with the file as it is now */
  problems: FileProblem[];
  /** the last change made here did not reach the file */
  unsaved: boolean;
}

type Patch = Partial<Omit<FileTheme, "version" | "id">>;
interface Job {
  patch: Patch;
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

/** Every theme folder, by name; the same array, and the same objects in it, while nothing changed. */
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
    const f = { id, theme: good && Object.assign({}, good.theme, ...early), picture: good?.picture ?? "", spare: entry.spare, problems: entry.problems, unsaved: failed.has(id) };
    const was = shown.find((x) => x.id === id);
    return was && JSON.stringify(was) === JSON.stringify(f) ? was : f;
  });
  if (next.length === shown.length && next.every((f, i) => f === shown[i])) return;
  shown = next;
  for (const fn of listeners) fn();
}

const hold = (entry: ThemeEntry) => ({ entry, good: entry.theme ? { theme: entry.theme, picture: entry.picture } : (kept.get(entry.id)?.good ?? null) });

async function reload(): Promise<void> {
  try {
    const entries = await themeHost()!.read();
    kept = new Map(entries.map((e) => [e.id, hold(e)]));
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
      const saved = await host.save({ ...entry.theme, ...job.patch }, entry.stamp, job.drop);
      kept.set(id, hold(saved));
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
export function editThemeFile(id: string, patch: Patch, drop: string | null = null): Promise<boolean> {
  const f = themeFile(id);
  if (!f?.theme || f.problems.length) return Promise.resolve(false);
  const was = f.theme.background;
  const b = patch.background;
  const early = b?.type !== "image" || (was.type === "image" && was.file === b.file);
  const list = jobs.get(id) ?? [];
  // the first may be on its way already
  const waiting = list.length > 1 ? list[list.length - 1] : undefined;
  if (waiting && waiting.early === early && !waiting.drop && !drop) {
    Object.assign(waiting.patch, patch);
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
      kept.set(free, hold(entry));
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
  shown = [];
  started = false;
  last = Promise.resolve();
}
