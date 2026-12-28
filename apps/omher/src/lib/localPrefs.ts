// Best-effort local preferences. These callers keep working in memory on a failed read or write.
// Unlike storage.ts, they never mark a key unreadable or raise a storage notice.
export function readPreference<T>(key: string, parse: (raw: string | null) => T, fallback: () => NoInfer<T>): T {
  try {
    return parse(typeof localStorage !== "undefined" ? localStorage.getItem(key) : null);
  } catch {
    return fallback();
  }
}

export function enabledUnlessOff(key: string): boolean {
  try {
    return typeof localStorage === "undefined" || localStorage.getItem(key) !== "off";
  } catch {
    return true;
  }
}

export function saveSwitch(key: string, on: boolean): void {
  try {
    localStorage.setItem(key, on ? "on" : "off");
  } catch {
    /* no storage */
  }
}

export function saveLocalJson(key: string, value: object): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* no storage */
  }
}

// Some preferences have no backing store outside the browser. Defer encoding
// until the store is available and keep encoding errors inside the same guard.
export function saveIfAvailable(key: string, encode: () => string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(key, encode());
  } catch {
    /* storage unavailable */
  }
}
