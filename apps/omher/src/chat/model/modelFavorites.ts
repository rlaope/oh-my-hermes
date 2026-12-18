// Model picker favorites: starred provider/model pairs persisted in localStorage on this computer.
import { useSyncExternalStore } from "react";

export const MODEL_FAVS_KEY = "omher.modelFavorites";

export function modelFavKey(providerSlug: string, model: string): string {
  return `${providerSlug}/${model}`;
}

export function readModelFavorites(
  storage: Pick<Storage, "getItem"> | undefined = typeof localStorage === "undefined" ? undefined : localStorage,
): readonly string[] {
  try {
    const raw = storage?.getItem(MODEL_FAVS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const seen = new Set<string>();
    const out: string[] = [];
    for (const item of parsed) {
      if (typeof item === "string" && item.includes("/") && !seen.has(item)) {
        seen.add(item);
        out.push(item);
      }
    }
    return out;
  } catch {
    return [];
  }
}

let list: readonly string[] = readModelFavorites();
let set: ReadonlySet<string> = new Set(list);
const subs = new Set<() => void>();

function save(next: readonly string[]): void {
  list = next;
  set = new Set(next);
  try {
    if (typeof localStorage !== "undefined") {
      if (next.length === 0) localStorage.removeItem(MODEL_FAVS_KEY);
      else localStorage.setItem(MODEL_FAVS_KEY, JSON.stringify(next));
    }
  } catch {
    /* private/unavailable storage */
  }
  for (const fn of subs) fn();
}

export function getModelFavorites(): ReadonlySet<string> {
  return set;
}

export function isModelFavorite(favs: ReadonlySet<string>, providerSlug: string, model: string): boolean {
  return favs.has(modelFavKey(providerSlug, model));
}

export function toggleModelFavorite(key: string): boolean {
  if (!key.includes("/")) return false;
  if (set.has(key)) {
    save(list.filter((k) => k !== key));
    return false;
  }
  save([...list, key]);
  return true;
}

export function useModelFavorites(): ReadonlySet<string> {
  return useSyncExternalStore(
    (fn) => {
      subs.add(fn);
      return () => subs.delete(fn);
    },
    () => set,
    () => set,
  );
}

/** Tests: reset in-memory favorite set. */
export function resetModelFavoritesForTest(initial: readonly string[] = []): void {
  list = [...initial];
  set = new Set(list);
  subs.clear();
}
