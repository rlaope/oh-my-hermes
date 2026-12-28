// Bundled "What's new" notes for omher releases, shown once on the first launch after an update
// (matching src/tui/whats_new.py for the OMH TUI).
//
// Each omher release adds 3-5 one-line user-visible items from its `CHANGELOG.md` section here;
// `whatsNew.test.ts` fails if the bundled app version has no valid entry, so a release cannot ship without notes.
// Only a single version string is persisted locally (`omher.whatsNew.shown`); no network call is made.
import { useSyncExternalStore } from "react";
import pkg from "../../package.json";

/** Version embedded in this copy of omher (matches package.json, tauri.conf.json, Cargo.toml). */
export const BUNDLED_VERSION: string = pkg.version;

/** Last version whose What's new dialog this install recorded (local storage only, single version string). */
export const WHATS_NEW_SHOWN_KEY = "omher.whatsNew.shown";

/** Hand-written user-visible changes per omher release, taken from `CHANGELOG.md`. */
export const WHATS_NEW: Readonly<Record<string, readonly string[]>> = {
  "1.4.0": [
    "Terminals can have a gradient, your own picture or one of eight new themes behind the text",
    "Bots ask for logins, codes, keys and passwords on a secure card on your computer",
    "Settings › Connections shows every connection and manages a bot's site logins and password managers",
    "Your answers to a bot's questions are kept as you pick them, and you choose how long a bot waits",
    "The phone page is for bots only: chats, what needs your answer, Rooms and settings",
  ],
  "1.3.10": [
    "Approval cards show the full command and warn when hidden parts are masked",
    "Scheduled job approvals let you pick individual jobs with checkboxes",
    "Unread counts and typing dots show directly on each bot's avatar",
    "Rooms, New bot, and the sidebar fit phones and short windows cleanly",
    "Attached images and files follow messages into threads and stay after reload",
  ],
  "1.3.9": [
    "The Agents sidebar tab restores structured rows grouped by state",
    "Chats reattach after reconnect and refresh Elsewhere lists",
    "Usage meters update right away after /login to a different account",
    "Multi-bot rooms follow your latest messages and keep readable chat width",
  ],
};

export function whatsNewItems(version: string): readonly string[] {
  return WHATS_NEW[version.trim()] ?? [];
}

export function readShownVersion(storage: Pick<Storage, "getItem"> | null): string | null {
  try {
    const raw = storage?.getItem(WHATS_NEW_SHOWN_KEY);
    if (typeof raw !== "string") return null;
    const clean = raw.trim();
    return clean || null;
  } catch {
    return null;
  }
}

export function writeShownVersion(storage: Pick<Storage, "setItem"> | null, version: string): boolean {
  const clean = version.trim();
  if (!clean || !storage) return false;
  try {
    storage.setItem(WHATS_NEW_SHOWN_KEY, clean);
    return true;
  } catch {
    return false;
  }
}

export type LaunchDecision = {
  /** Queue the dialog to appear once startup settles. */
  show: boolean;
  /** Record `version` silently now (fresh install or a version with no bundled notes). */
  recordNow: boolean;
};

/**
 * Pure launch policy:
 * - Same version as recorded: quiet.
 * - Version has no bundled notes (e.g., dev/e2e stub): record quietly, never show an empty dialog.
 * - Fresh install (nothing recorded and no pending update completed): record quietly, show nothing.
 * - Version changed from a previously recorded one, or a pending update (restart or quit/Later) just completed:
 *   show once for this version; dismissing records it so it does not reappear.
 */
export function evaluateWhatsNewLaunch(
  version: string,
  opts: { updated: boolean; storage: Pick<Storage, "getItem"> | null },
): LaunchDecision {
  const clean = version.trim();
  if (!clean) return { show: false, recordNow: false };
  const shown = readShownVersion(opts.storage);
  if (shown === clean) return { show: false, recordNow: false };
  if (whatsNewItems(clean).length === 0) return { show: false, recordNow: true };
  if (shown === null && !opts.updated) return { show: false, recordNow: true };
  return { show: true, recordNow: false };
}

export type WhatsNewState = {
  /** Queued automatically after an update; displayed once startup and RestorePicker are out of the way. */
  pendingAuto: string | null;
  /** Opened explicitly by the person (Settings › General). */
  manual: string | null;
};

const EMPTY: WhatsNewState = { pendingAuto: null, manual: null };
let state: WhatsNewState = EMPTY;
let dismissedThisRun: string | null = null;
let boundStorage: Storage | null = null;
const subs = new Set<() => void>();

function setState(next: WhatsNewState): void {
  if (next.pendingAuto === state.pendingAuto && next.manual === state.manual) return;
  state = next;
  for (const fn of subs) fn();
}

function defaultStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function getWhatsNew(): WhatsNewState {
  return state;
}

export function subscribeWhatsNew(fn: () => void): () => void {
  subs.add(fn);
  return () => void subs.delete(fn);
}

export function useWhatsNew(): WhatsNewState {
  return useSyncExternalStore(subscribeWhatsNew, getWhatsNew, getWhatsNew);
}

/**
 * Called at updater boot once the running version is known. Idempotent across BridgeGate -> App remounts:
 * if `version` is already queued or dismissed in this page run, a second boot call does nothing.
 */
export function noteLaunchVersion(
  version: string,
  opts: { updated: boolean; storage: Storage | null },
): void {
  const clean = version.trim();
  if (!clean) return;
  boundStorage = opts.storage;
  if (state.pendingAuto === clean || dismissedThisRun === clean) return;
  const decision = evaluateWhatsNewLaunch(clean, opts);
  if (decision.recordNow) {
    writeShownVersion(opts.storage, clean);
    return;
  }
  if (decision.show) {
    setState({ ...state, pendingAuto: clean });
  }
}

/** Re-open the What's new dialog on demand (Settings › General). */
export function openWhatsNew(version?: string | null): void {
  const clean = (version ?? "").trim() || BUNDLED_VERSION;
  setState({ ...state, manual: clean });
}

/**
 * Dismiss the currently visible What's new dialog.
 * - Closing a manual view leaves stored state untouched unless it also covers the same queued auto version.
 * - Closing an automatic post-update view records the version so it does not appear again.
 */
export function dismissWhatsNew(storage?: Storage | null): void {
  if (state.manual !== null) {
    const closingManual = state.manual;
    if (state.pendingAuto === closingManual) {
      const st = storage !== undefined ? storage : boundStorage ?? defaultStorage();
      writeShownVersion(st, closingManual);
      dismissedThisRun = closingManual;
      setState({ pendingAuto: null, manual: null });
    } else {
      setState({ ...state, manual: null });
    }
    return;
  }
  if (state.pendingAuto !== null) {
    const version = state.pendingAuto;
    const st = storage !== undefined ? storage : boundStorage ?? defaultStorage();
    writeShownVersion(st, version);
    dismissedThisRun = version;
    setState({ ...state, pendingAuto: null });
  }
}

/** Reset module state between unit tests. */
export function resetWhatsNewForTests(): void {
  state = EMPTY;
  dismissedThisRun = null;
  boundStorage = null;
  for (const fn of subs) fn();
}
