// Settings › General › Launch at login (BOUNDARY rule 91): reads and toggles the OS autostart entry
// managed by `src-tauri/src/autostart.rs`. Outside Tauri (browser dev / Playwright E2E), keeps a
// lightweight localStorage fallback so the Settings toggle stays interactive and verifiable.

export interface AutostartState {
  enabled: boolean;
  supported: boolean;
}

const FALLBACK_KEY = "omher.autostart";

async function invokeTauri<T>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return null;
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(cmd, args);
}

export async function getAutostart(): Promise<AutostartState> {
  const res = await invokeTauri<AutostartState>("autostart_get");
  if (res) return res;
  try {
    return {
      enabled: typeof localStorage !== "undefined" && localStorage.getItem(FALLBACK_KEY) === "1",
      supported: true,
    };
  } catch {
    return { enabled: false, supported: false };
  }
}

export async function setAutostart(enabled: boolean): Promise<AutostartState> {
  const res = await invokeTauri<AutostartState>("autostart_set", { enabled });
  if (res) return res;
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(FALLBACK_KEY, enabled ? "1" : "0");
    return { enabled, supported: true };
  } catch {
    return { enabled: false, supported: false };
  }
}
