// What the person chose for the character, on this computer only (localStorage `omher.her`); nothing goes to Hermes.
import { useSyncExternalStore } from "react";

export interface HerPrefs {
  /** Not shown at all; Settings › Appearance brings her back. */
  hidden: boolean;
  /** Folded to a thin bar: nothing is drawn. */
  folded: boolean;
  /** Eyes and head follow the pointer. */
  gaze: boolean;
  /** Breath and blinks only. Null until the person chooses: then the system's "reduce motion" decides. */
  calm: boolean | null;
  /** The chosen character's id (characters.ts): a shipped one or `own:<n>`; null until the person picks one. */
  character: string | null;
  /** An older version's address of a VRM file to show; read only while `character` is null, cleared on a pick. */
  model: string | null;
}

const KEY = "omher.her";
const DEFAULTS: HerPrefs = { hidden: false, folded: false, gaze: true, calm: null, character: null, model: null };

export function parsePrefs(raw: string | null): HerPrefs {
  if (!raw) return DEFAULTS;
  try {
    const v = JSON.parse(raw) as Partial<Record<keyof HerPrefs, unknown>>;
    return {
      hidden: v.hidden === true,
      folded: v.folded === true,
      gaze: v.gaze !== false,
      calm: typeof v.calm === "boolean" ? v.calm : null,
      character: typeof v.character === "string" && v.character ? v.character : null,
      model: typeof v.model === "string" && v.model ? v.model : null,
    };
  } catch {
    return DEFAULTS;
  }
}

const store = (): Storage | undefined => (typeof localStorage === "undefined" ? undefined : localStorage);
let current: HerPrefs | null = null;
const listeners = new Set<() => void>();

function read(): HerPrefs {
  if (!current) {
    try {
      current = parsePrefs(store()?.getItem(KEY) ?? null);
    } catch {
      current = DEFAULTS;
    }
  }
  return current;
}

/** The prefs as they are now, outside a render. */
export const getHerPrefs = (): HerPrefs => read();

export function setHerPrefs(patch: Partial<HerPrefs>): void {
  current = { ...read(), ...patch };
  try {
    store()?.setItem(KEY, JSON.stringify(current));
  } catch {
    // a full or blocked storage keeps the choice for this run only
  }
  for (const fn of listeners) fn();
}

const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => listeners.delete(fn);
};

export function useHerPrefs(): HerPrefs {
  return useSyncExternalStore(subscribe, read, read);
}

/** The system asks for less motion. */
export const systemCalm = (): boolean => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Whether motion is reduced: the person's own choice, else the system's. */
export const isCalm = (p: HerPrefs, system = systemCalm()): boolean => (p.calm === null ? system : p.calm);
