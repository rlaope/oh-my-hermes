// In-app updates. The Tauri shell's updater plugin reads one fixed endpoint (tauri.conf.json:
// the `omher-latest` release's latest.json on GitHub) and installs only a build signed with the key whose
// public half is pinned there. The page checks through the plugin (its capability allows the check and nothing else);
// the shell (src-tauri updates.rs) downloads that update through the same plugin, holds the verified bytes, and
// installs them only on Restart to update or, after Later, at the person's quit. Outside Tauri (browser dev, e2e) there is no updater, unless the page sets
// `window.__omherUpdateHost`, the e2e stand-in.
import { t } from "../i18n";

/** Download progress: bytes so far and the total when the server sent one. */
export type UpdateProgress = { done: number; total: number | null };

export interface PendingUpdate {
  version: string;
  /** Download and verify, without installing; reports progress as it goes. Rejects on failure and on cancel. */
  download(onProgress: (p: UpdateProgress) => void): Promise<void>;
  /** Stop the running download; the shell holds nothing from it. */
  cancel(): Promise<void>;
  /** Install what was downloaded. The shell first does what the tray's Quit does (session_end.rs): the page is told
   *  the end began, stops its automatic saves and saves the resume snapshot and the terminal history once. On Windows
   *  the install then starts the installer and ends omher inside the call, so it never returns. */
  install(): Promise<void>;
  /** Later: install what was downloaded when the person quits omher (after every pty and the bridge stopped). */
  later(): Promise<void>;
}

export interface UpdateHost {
  /** A newer signed release, or null when this is the newest. */
  check(): Promise<PendingUpdate | null>;
  relaunch(): Promise<void>;
  /** The version the shell holds downloaded and verified (the page reloaded since), or null. */
  held(): Promise<string | null>;
  /** This omher's own version. */
  version(): Promise<string>;
  /** What this copy does with an update (src-tauri updates.rs `mode`): everything, Restart only (the install may ask
   *  for a password, so never at quit), nothing but a line to move omher to Applications first (a macOS copy run from
   *  its disk image or a read-only translocated folder), or nothing but a link to the release page (a `.deb`, an
   *  unknown layout). */
  mode(): Promise<UpdateMode>;
  /** The install the last run could not finish where the person could see it (at quit, or on Windows after the
   *  shell stopped everything), read once: the version, a reason code and a short masked message. */
  failed(): Promise<FailedInstall | null>;
}

export type UpdateMode = "full" | "restart" | "manual" | "move";

/** Whether this copy downloads nothing by itself ("manual", "move"). */
export const byHand = (m: UpdateMode): boolean => m === "manual" || m === "move";
export type FailedInstall = { version: string; code: string; message: string };

const MIN = 60 * 1000;
/** After a good check the next one is this far away, unless the person comes back to the window first. */
export const CHECK_EVERY_MS = 6 * 60 * MIN;
/** Coming back to the window asks again only when the last good check is at least this old. */
export const FRESH_MS = 30 * MIN;
/** A failed check is tried again after this long, then twice as long each time, and never later than an hour. */
export const RETRY_FIRST_MS = 2 * MIN;
export const RETRY_MAX_MS = 60 * MIN;
/** While checks fail, coming back to the window asks again once the last try is this old. */
export const RETRY_GAP_MS = MIN;
/** A check gives up after this long, so one request that never answers cannot hold back every later check. */
export const CHECK_TIMEOUT_MS = 30 * 1000;

const inTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

function tauriHost(): UpdateHost {
  return {
    async check() {
      const { check } = await import("@tauri-apps/plugin-updater");
      const u = await check({ timeout: CHECK_TIMEOUT_MS });
      if (!u) return null;
      const { Channel, invoke } = await import("@tauri-apps/api/core");
      return {
        version: u.version,
        async download(onProgress) {
          const ch = new Channel<UpdateProgress>();
          ch.onmessage = (p) => onProgress({ done: p.done, total: p.total ?? null });
          // the shell takes the plugin's own resource for this update (`u.rid`) and downloads it there
          await invoke("update_download", { rid: u.rid, onEvent: ch });
        },
        cancel: () => invoke<void>("update_cancel"),
        // the TERMINALS rows whose programs go on across the restart (rule 69), named only by pty and link id
        install: async () => invoke<void>("update_install", { keep: await keepForUpdate() }),
        later: async () => {
          await invoke<boolean>("update_at_quit");
        },
      };
    },
    async relaunch() {
      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    },
    async held() {
      const { invoke } = await import("@tauri-apps/api/core");
      return (await invoke<string | null>("update_held")) ?? null;
    },
    async version() {
      const { getVersion } = await import("@tauri-apps/api/app");
      return getVersion();
    },
    async mode() {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<UpdateMode>("update_mode");
    },
    async failed() {
      const { invoke } = await import("@tauri-apps/api/core");
      return (await invoke<FailedInstall | null>("update_failed")) ?? null;
    },
  };
}

/** The rows Restart to update keeps running (Settings › Terminal "Keep running on update", rule 69):
 *  each running TERMINALS row's pty id and link id, or none with the switch off. The shell keeps them only on macOS. */
export async function keepForUpdate(): Promise<[number, string][]> {
  const { getSessions } = await import("../sessions/sessions");
  return getSessions().keepRows();
}

/** After asking for the restart, the page waits this long; still here means the restart did not happen. */
export const RESTART_WAIT_MS = 10 * 1000;

/** The wait, or the e2e stand-in's shorter one (`window.__omherRestartWaitMs`). */
export function restartWaitMs(): number {
  const w = typeof window === "undefined" ? undefined : (window as unknown as { __omherRestartWaitMs?: unknown }).__omherRestartWaitMs;
  return typeof w === "number" && w >= 0 ? w : RESTART_WAIT_MS;
}

/**
 * One restart attempt for an update that is already installed: saves what is open (`save`, so the new version opens
 * it again), asks the host to relaunch, and calls `onStuck` once when the relaunch was refused or the page is still
 * here `waitMs` later. Never installs anything. Returns a function that drops the pending wait.
 */
export function relaunchOrWait(host: Pick<UpdateHost, "relaunch">, save: () => void, onStuck: () => void, waitMs = restartWaitMs()): () => void {
  let done = false;
  const stuck = () => {
    if (done) return;
    done = true;
    clearTimeout(timer);
    onStuck();
  };
  const timer = setTimeout(stuck, waitMs);
  save();
  host.relaunch().catch(stuck);
  return () => {
    done = true;
    clearTimeout(timer);
  };
}

/**
 * Restart to update, in the one order that keeps what is open on every system: install, where the shell first does
 * what the tray's Quit does (its `session-ending` notice: the automatic saves stop, then the resume snapshot and the
 * terminal history are saved once, while the terminals still run), and only where the install returned (macOS, Linux)
 * make one restart attempt (`relaunchOrWait`, which saves again). On Windows the install starts the installer and ends
 * omher inside the call, so the shell's save is the last one, and the stopped automatic saves keep the ptys the shell
 * stops for the installer from being saved as ended. A failed install rejects (the shell has called its quit off, so
 * saving resumes). Resolves to the function that drops the restart's wait.
 */
export async function installAndRestart(
  update: Pick<PendingUpdate, "install">,
  host: Pick<UpdateHost, "relaunch">,
  save: () => void,
  onStuck: () => void,
  waitMs = restartWaitMs(),
): Promise<() => void> {
  await update.install();
  return relaunchOrWait(host, save, onStuck, waitMs);
}

export function updateHost(): UpdateHost | null {
  if (typeof window === "undefined") return null;
  const injected = (window as unknown as { __omherUpdateHost?: UpdateHost }).__omherUpdateHost;
  if (injected) return injected;
  return inTauri() ? tauriHost() : null;
}

/** How long to wait after the nth failed check in a row: 2, 4, 8, 16, 32 minutes, then an hour. */
export function retryDelay(failures: number): number {
  return Math.min(RETRY_MAX_MS, RETRY_FIRST_MS * 2 ** Math.max(0, failures - 1));
}

/**
 * Keeps an open app looking for a newer release: once now, 6 hours after each good check, minutes after a failed
 * one (see `retryDelay`), and when the window is shown or focused again while the last good check is half an hour
 * old or more. That last one does not depend on a timer, so it also covers a Mac that slept and a window that was
 * hidden. One request at a time; `paused` (an install is running) skips a check. Returns the stop function.
 */
export function watchForUpdates(
  host: UpdateHost,
  found: (u: PendingUpdate | null) => void,
  paused: () => boolean = () => false,
  failed?: () => void,
): () => void {
  let live = true;
  let flying = false;
  let failures = 0;
  let lastOk: number | null = null;
  let lastTry = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const plan = (ms: number) => {
    clearTimeout(timer);
    if (live) timer = setTimeout(() => void run(), ms);
  };
  const run = async () => {
    if (!live || flying) return;
    if (paused()) return plan(CHECK_EVERY_MS);
    flying = true;
    lastTry = Date.now();
    clearTimeout(timer);
    try {
      const u = await host.check();
      failures = 0;
      lastOk = Date.now();
      if (live && !paused()) found(u);
      plan(CHECK_EVERY_MS);
    } catch {
      if (live && !paused()) failed?.();
      // offline or the endpoint is down: stay quiet and try again soon
      failures += 1;
      plan(retryDelay(failures));
    } finally {
      flying = false;
    }
  };
  const back = () => {
    if (document.visibilityState === "hidden") return;
    const now = Date.now();
    if (lastOk !== null && now - lastOk < FRESH_MS) return;
    if (now - lastTry < RETRY_GAP_MS) return;
    void run();
  };
  window.addEventListener("focus", back);
  document.addEventListener("visibilitychange", back);
  void run();
  return () => {
    live = false;
    clearTimeout(timer);
    window.removeEventListener("focus", back);
    document.removeEventListener("visibilitychange", back);
  };
}

/** Whole percent of a download, or null when the size is unknown. */
export function percent(p: UpdateProgress): number | null {
  if (!p.total || p.total <= 0) return null;
  return Math.min(100, Math.floor((p.done / p.total) * 100));
}

/** One short line for a failed check or install. */
export function shortError(e: unknown): string {
  const raw = e instanceof Error ? e.message : typeof e === "string" ? e : "";
  const line = raw.split("\n")[0].trim();
  if (!line) return t("upd.failed");
  return line.length > 80 ? `${line.slice(0, 79)}…` : line;
}
