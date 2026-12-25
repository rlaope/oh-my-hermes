// The app's one update controller (updateFlow.ts), shared by the user row's update control, Settings › General's
// "Check for updates" row and the macOS app menu's Check for Updates… (src-tauri app_menu.rs: `menu-check-updates`;
// the mock host gets `window.__omherMenuCheck()` instead).
import { useSyncExternalStore } from "react";
import { saveResumeNow } from "../app/resumeBoot";
import { createUpdates, type Updates, type UpdState } from "./updateFlow";
import { updateHost } from "./updater";
import { noteLaunchVersion } from "./whatsNew";

function readStorage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function listenMenu(check: () => void): void {
  if (!("__TAURI_INTERNALS__" in window)) {
    (window as unknown as { __omherMenuCheck?: () => void }).__omherMenuCheck = check;
    return;
  }
  void import("@tauri-apps/api/event").then(({ listen }) => listen("menu-check-updates", check)).catch(() => {});
}

let one: Updates | null = null;

export function updates(): Updates {
  one ??= createUpdates({
    host: updateHost,
    save: saveResumeNow,
    storage: readStorage,
    listenMenu,
    onLaunchVersion: (version, { updated }) => noteLaunchVersion(version, { updated, storage: readStorage() }),
  });
  return one;
}

export function useUpdates(): UpdState {
  const u = updates();
  return useSyncExternalStore(u.subscribe, u.get, u.get);
}
