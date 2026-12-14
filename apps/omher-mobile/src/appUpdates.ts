import { locale } from "../../omher/src/i18n";

export type UpdateReason = "network" | "verify" | "storage";

export type UpdateState =
  | { kind: "idle"; current: string; checkedAt?: number }
  | { kind: "checking"; current: string }
  | { kind: "downloading"; current: string; version: string; percent?: number }
  | { kind: "ready"; current: string; version: string; bytes: number }
  | { kind: "needsPermission"; current: string; version: string }
  | { kind: "failed"; current: string; reason: UpdateReason };

export interface AppUpdates {
  state(): Promise<UpdateState>;
  auto?(): Promise<UpdateState>;
  check(): Promise<UpdateState>;
  install(): Promise<UpdateState | void>;
  openInstallSettings(): Promise<UpdateState | void>;
}

declare global {
  interface Window {
    __OMHER_MOBILE_UPDATES__?: AppUpdates;
  }
}

export const DISMISSED_UPDATE_KEY = "omher-mobile.update.dismissed";

async function invokeUpdate(action: "state" | "auto" | "check" | "install" | "settings"): Promise<UpdateState> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<UpdateState>("mobile_update", { action });
}

const native: AppUpdates = {
  state: () => invokeUpdate("state"),
  auto: () => invokeUpdate("auto"),
  check: () => invokeUpdate("check"),
  install: () => invokeUpdate("install"),
  openInstallSettings: () => invokeUpdate("settings"),
};

export function isAndroidShell(
  win: unknown = typeof window === "undefined" ? undefined : window,
  userAgent: string = typeof navigator === "undefined" ? "" : (navigator.userAgent ?? ""),
): boolean {
  return typeof win === "object" && win !== null && "__TAURI_INTERNALS__" in win && /Android/i.test(userAgent);
}

export function appUpdates(
  testEnabled: boolean = import.meta.env.VITE_OMHER_MOBILE_TEST === "1",
  win: (Partial<Pick<Window, "__OMHER_MOBILE_UPDATES__">> & Record<string, unknown>) | undefined = typeof window === "undefined"
    ? undefined
    : (window as unknown as Record<string, unknown>),
  userAgent: string = typeof navigator === "undefined" ? "" : (navigator.userAgent ?? ""),
): AppUpdates | undefined {
  if (!win) return undefined;
  if (testEnabled && win.__OMHER_MOBILE_UPDATES__) return win.__OMHER_MOBILE_UPDATES__;
  if (isAndroidShell(win, userAgent)) return native;
  return undefined;
}

function defaultStorage(): Storage | undefined {
  try {
    return typeof localStorage === "undefined" ? undefined : localStorage;
  } catch {
    return undefined;
  }
}

export function readDismissedUpdate(
  storage: Pick<Storage, "getItem"> | null | undefined = defaultStorage(),
): string | null {
  try {
    const value = storage?.getItem(DISMISSED_UPDATE_KEY);
    return typeof value === "string" && value ? value : null;
  } catch {
    return null;
  }
}

export function dismissUpdateVersion(
  version: string,
  storage: Pick<Storage, "setItem"> | null | undefined = defaultStorage(),
): void {
  try {
    storage?.setItem(DISMISSED_UPDATE_KEY, version);
  } catch {
    /* Dismissal stays in memory for this session when storage is unavailable. */
  }
}

export function isUpdateDismissed(version: string, dismissed: string | null): boolean {
  return dismissed !== null && dismissed === version;
}

export function formatCheckedTime(checkedAt: number, loc: string = locale()): string {
  return new Date(checkedAt).toLocaleTimeString(loc, { hour: "numeric", minute: "2-digit" });
}

export function formatUpdateSize(bytes: number, loc: string = locale()): string {
  const formatted = new Intl.NumberFormat(loc, {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  }).format(bytes / 1_000_000);
  return `${formatted} MB`;
}
