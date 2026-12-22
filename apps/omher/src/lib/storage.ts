// A failed read is different from an empty record. Keep the affected key untouched for this page,
// even if storage later starts accepting writes. A reload can then restore the original record.
type Area = "localStorage" | "sessionStorage";
const unreadable = { localStorage: new Set<string>(), sessionStorage: new Set<string>() };
let failed = false;
const listeners = new Set<() => void>();

export function onStorageFailure(fn: () => void) {
  listeners.add(fn);
  if (failed) fn();
  return () => { listeners.delete(fn); };
}

function reportFailure() {
  if (failed) return;
  failed = true;
  // Preference reads can happen while a component is rendering.
  queueMicrotask(() => { for (const fn of listeners) fn(); });
}

/** For features that take an optional store and already handle failures of its methods. */
export function browserStorage(): Storage | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    reportFailure();
    return null;
  }
}

/** null means absent. undefined means we don't know whether a record exists. */
export function readStored(key: string, area: Area = "localStorage"): string | null | undefined {
  if (unreadable[area].has(key)) return undefined;
  try {
    const store = globalThis[area];
    if (!store && typeof window === "undefined") return null;
    return store.getItem(key);
  } catch {
    unreadable[area].add(key);
    reportFailure();
    return undefined;
  }
}

/** A caller with its own persistent error and retry control can replace the generic notice. */
export function saveStored(key: string, value: string | null, area: Area = "localStorage", notice: "default" | "custom" = "default"): boolean {
  if (unreadable[area].has(key)) return false;
  try {
    if (value === null) globalThis[area].removeItem(key);
    else globalThis[area].setItem(key, value);
    return true;
  } catch {
    if (notice === "default") reportFailure();
    return false;
  }
}

/** Read just this feature's keys. Access to the storage object itself may throw. */
export function storedKeys(prefix: string): string[] {
  const keys: string[] = [];
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key?.startsWith(prefix)) keys.push(key);
    }
  } catch {
    reportFailure();
  }
  return keys;
}
