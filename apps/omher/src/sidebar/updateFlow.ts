// The update control's states, as one pure step function (`step`) and the controller that runs it against the
// updater host (`createUpdates`; the app's one is `updates()`). Ideas from 2rami/kasaterm (MIT), code written fresh.
//
// - Found: the user row says a newer version exists and offers Download, Later and Skip this version. Nothing
//   downloads by itself. Later hides it until the next launch, a newer version or a manual check; Skip hides that
//   version (and older ones) on this computer for good (`omher.update.skip`), until a newer one is published. A
//   manual check shows a skipped version anyway.
// - Downloading: MB and percent, with Cancel. The shell downloads and verifies through Tauri's updater and keeps the
//   bytes in memory only, so a cancelled or failed download leaves nothing behind.
// - Ready: downloaded and verified. "Restart to update" goes through the confirm that names what a restart would
//   break, then installs (the shell first has the page save what is open, as the tray's Quit does) and relaunches
//   ("Waiting to restart" when the relaunch does not happen). Later: the shell installs it when the person quits omher, after every pty and the bridge stopped.
// - Failed: one line with the reason, Retry, and a link to the release page.
// - Manual check (Settings › General, the macOS app menu): "omher is up to date" for 4 s, or what it found, or one
//   line saying why the check failed. After an update the first launch says "Updated to <version>" for 6 s.
// - The downloaded bytes do not outlive the process. After a crash or a quit that did not install, the next launch
//   that finds the same version downloads it again by itself (the person already chose to take it) and says so.
//   A page that only reloaded asks the shell first (`held`) and goes straight to Ready. An install the last run could
//   not finish where the person saw it (at quit, or on Windows after the shell stopped everything) is said as a
//   failure instead, with Retry (download again) and the release page; nothing downloads by itself then.
// - What this copy can do (`mode`, from the shell): "restart" never installs at quit (Later is not offered on Ready),
//   "manual" (a .deb or .rpm install, an unknown layout) offers no download: the card names the version and links its
//   release page; "move" (a macOS copy run from its disk image or a translocated folder) offers no download either
//   and says to move omher to Applications first.
import { t } from "../i18n";
import { byHand, shortError, installAndRestart, relaunchOrWait, watchForUpdates, type PendingUpdate, type UpdateHost, type UpdateMode } from "./updater";

export type Main =
  | { k: "none" }
  | { k: "found"; update: PendingUpdate }
  | { k: "downloading"; update: PendingUpdate; done: number; total: number | null; again: boolean }
  /** Downloaded and verified; `atQuit` after Later. */
  | { k: "ready"; update: PendingUpdate; atQuit: boolean }
  | { k: "restarting"; update: PendingUpdate }
  /** Installed, but omher is still here after asking for the restart: the card with Restart again / Later. */
  | { k: "waiting"; update: PendingUpdate }
  /** Installed, the card closed with Later: the button restarts (never installs again). */
  | { k: "installed"; update: PendingUpdate }
  | { k: "failed"; update: PendingUpdate; stage: "download" | "install"; error: string };

/** A short answer that is not a state of the update itself: a manual check's, or the first launch after one. */
export type Note =
  | { k: "none" }
  | { k: "checking" }
  | { k: "latest" }
  | { k: "checkFailed"; error: string }
  | { k: "updated"; version: string };

export type UpdState = {
  main: Main;
  note: Note;
  /** Later on Found: this version (and older) is not offered again by a timed check until the next launch. */
  dismissed: string | null;
  /** This omher's own version, once the host said it. */
  current: string | null;
  checkedAt: number | null;
  lastAvailable: string | null;
  stale: boolean;
  mode: UpdateMode;
};

export const START: UpdState = { main: { k: "none" }, note: { k: "none" }, dismissed: null, current: null, checkedAt: null, lastAvailable: null, stale: false, mode: "full" };

export type UpdEvent =
  | { t: "version"; version: string }
  | { t: "mode"; mode: UpdateMode }
  | { t: "checking" }
  /** A check answered. `skipped`: the version Skip remembers; `held`: the version the shell holds downloaded;
   *  `again`: the version a quit was to install, which a crash lost; `lost`: an install of that version that failed
   *  where the person could not see it, and the line that says why. */
  | {
      t: "checked";
      update: PendingUpdate | null;
      manual: boolean;
      skipped: string | null;
      held: string | null;
      again: string | null;
      lost?: { version: string; error: string } | null;
    }
  | { t: "checkFailed"; manual: boolean; error: string }
  | { t: "download" }
  | { t: "progress"; done: number; total: number | null }
  | { t: "downloaded" }
  | { t: "cancel" }
  | { t: "downloadFailed"; error: string }
  | { t: "later" }
  | { t: "skip" }
  | { t: "restart" }
  | { t: "installFailed"; error: string }
  | { t: "stuck" }
  | { t: "closeCard" }
  | { t: "updated"; version: string }
  | { t: "noteGone" };

/** "omher is up to date" lingers this long; "Updated to <version>" this long. */
export const LATEST_MS = 4_000;
export const UPDATED_MS = 6_000;

/** States that hold an update the person has started to take: no timed check replaces them. */
export function busy(m: Main): boolean {
  return m.k === "downloading" || m.k === "ready" || m.k === "restarting" || m.k === "waiting" || m.k === "installed" || (m.k === "failed" && m.stage === "install");
}

/** -1, 0 or 1: `1.2.10` is newer than `1.2.9`; a release is newer than its own `-rc` builds. */
export function compareVersions(a: string, b: string): number {
  const parse = (v: string) => /^v?(\d+(?:\.\d+)*)(?:-(.+))?$/.exec(v.trim());
  const pa = parse(a);
  const pb = parse(b);
  if (!pa || !pb) return a === b ? 0 : a < b ? -1 : 1;
  const na = pa[1].split(".").map(Number);
  const nb = pb[1].split(".").map(Number);
  for (let i = 0; i < Math.max(na.length, nb.length); i++) {
    const d = (na[i] ?? 0) - (nb[i] ?? 0);
    if (d) return d < 0 ? -1 : 1;
  }
  if (pa[2] === pb[2]) return 0;
  if (!pa[2]) return 1;
  if (!pb[2]) return -1;
  return pa[2] < pb[2] ? -1 : 1;
}

/** Skip (or Later) of `hidden` hides `found` when it is that version or an older one. */
export function hides(found: string, hidden: string | null): boolean {
  return hidden !== null && compareVersions(found, hidden) <= 0;
}

export function step(s: UpdState, e: UpdEvent): UpdState {
  const m = s.main;
  switch (e.t) {
    case "version":
      return { ...s, current: e.version };
    case "mode":
      return { ...s, mode: e.mode };
    case "checking":
      return { ...s, note: { k: "checking" } };
    case "checkFailed":
      return e.manual ? { ...s, note: { k: "checkFailed", error: e.error } } : s;
    case "checked": {
      // the person already took this update: a check changes nothing (the Settings row then names the state itself)
      if (busy(m)) return e.manual ? { ...s, note: { k: "none" } } : s;
      const note: Note = e.manual ? { k: "none" } : s.note;
      const u = e.update;
      if (!u) return { ...s, main: { k: "none" }, note: e.manual ? { k: "latest" } : s.note };
      if (e.held === u.version) return { ...s, main: { k: "ready", update: u, atQuit: false }, note };
      if (e.lost?.version === u.version) return { ...s, main: { k: "failed", update: u, stage: "download", error: e.lost.error }, note };
      const dismissed = e.manual ? null : s.dismissed;
      if (!e.manual && (hides(u.version, e.skipped) || hides(u.version, s.dismissed))) return { ...s, main: { k: "none" }, note, dismissed };
      if (e.again === u.version) return { ...s, main: { k: "downloading", update: u, done: 0, total: null, again: true }, note, dismissed };
      return { ...s, main: { k: "found", update: u }, note, dismissed };
    }
    case "download":
      if (byHand(s.mode)) return s;
      if (m.k === "found" || (m.k === "failed" && m.stage === "download")) {
        return { ...s, main: { k: "downloading", update: m.update, done: 0, total: null, again: false } };
      }
      return s;
    case "progress":
      return m.k === "downloading" ? { ...s, main: { ...m, done: e.done, total: e.total } } : s;
    case "downloaded":
      return m.k === "downloading" ? { ...s, main: { k: "ready", update: m.update, atQuit: false } } : s;
    case "cancel":
      return m.k === "downloading" ? { ...s, main: { k: "found", update: m.update } } : s;
    case "downloadFailed":
      return m.k === "downloading" ? { ...s, main: { k: "failed", update: m.update, stage: "download", error: e.error } } : s;
    case "later":
      if (m.k === "found") return { ...s, main: { k: "none" }, dismissed: m.update.version };
      if (m.k === "ready") return s.mode === "full" ? { ...s, main: { ...m, atQuit: true } } : s;
      return s;
    case "skip":
      return m.k === "found" ? { ...s, main: { k: "none" }, dismissed: m.update.version } : s;
    case "restart":
      if (m.k === "ready" || m.k === "waiting" || m.k === "installed" || (m.k === "failed" && m.stage === "install")) {
        return { ...s, main: { k: "restarting", update: m.update } };
      }
      return s;
    case "installFailed":
      return m.k === "restarting" ? { ...s, main: { k: "failed", update: m.update, stage: "install", error: e.error } } : s;
    case "stuck":
      return m.k === "restarting" ? { ...s, main: { k: "waiting", update: m.update } } : s;
    case "closeCard":
      return m.k === "waiting" ? { ...s, main: { k: "installed", update: m.update } } : s;
    case "updated":
      return { ...s, note: { k: "updated", version: e.version } };
    case "noteGone":
      return { ...s, note: { k: "none" } };
  }
}

/** "Downloading 12.3 of 48.0 MB · 25%", in MB of 1,000,000 bytes, or null parts when unknown. */
export function sizeParts(done: number, total: number | null): { done: string; total: string | null; pct: number | null } {
  const mb = (n: number) => (n / 1_000_000).toFixed(1);
  if (!total || total <= 0) return { done: mb(done), total: null, pct: null };
  return { done: mb(Math.min(done, total)), total: mb(total), pct: Math.min(100, Math.floor((done / total) * 100)) };
}

/** The release page of a version: the failed line links here (the manifest's notes say only "omher <version>"). */
export function releaseUrl(version: string): string {
  return `https://github.com/rlaope/oh-my-hermes/releases/tag/omher-v${encodeURIComponent(version)}`;
}

/** Skip this version, kept on this computer. */
export const SKIP_KEY = "omher.update.skip";
/** What the last run was about to install and how: `{to, how: "restart" | "quit"}`; the next launch reads it once. */
export const PENDING_KEY = "omher.update.pending";

type Pending = { to: string; how: "restart" | "quit" };

function readPending(st: Storage | null): Pending | null {
  try {
    const v = JSON.parse(st?.getItem(PENDING_KEY) ?? "null") as Partial<Pending> | null;
    if (v && typeof v.to === "string" && (v.how === "restart" || v.how === "quit")) return { to: v.to, how: v.how };
  } catch {
    /* not JSON: read as none */
  }
  return null;
}

function write(st: Storage | null, key: string, value: string | null): void {
  try {
    if (value === null) st?.removeItem(key);
    else st?.setItem(key, value);
  } catch {
    /* no storage: the choice lasts this run */
  }
}

export type UpdateDeps = {
  host: () => UpdateHost | null;
  /** Save what is open. */
  save: () => void;
  storage: () => Storage | null;
  /** Called once when the controller starts with a host: hears the app menu's Check for Updates…. */
  listenMenu?: (check: () => void) => void;
  /** Called at boot once this copy's version is known, with whether a pending restart/quit update completed. */
  onLaunchVersion?: (version: string, info: { updated: boolean }) => void;
};

export type Updates = ReturnType<typeof createUpdates>;

export function createUpdates(deps: UpdateDeps) {
  let st: UpdState = START;
  const subs = new Set<() => void>();
  let users = 0;
  let stopWatch: (() => void) | null = null;
  let noteTimer: ReturnType<typeof setTimeout> | undefined;
  let stopWait: (() => void) | null = null;
  /** The version a lost quit-time install was for, used by the first check that finds it. */
  let again: string | null = null;
  /** The version the shell held downloaded when the page started, used by the first check that finds it. */
  let held: string | null = null;
  /** The install the last run could not finish, used by the first check that answers. */
  let lost: { version: string; error: string } | null = null;
  /** Each download's number: a cancelled or replaced one reports nothing. */
  let dl = 0;
  let menu = false;

  const set = (e: UpdEvent) => {
    const was = st.note;
    if (e.t === "checked" && !busy(st.main)) {
      st = { ...st, checkedAt: Date.now(), lastAvailable: e.update?.version ?? null, stale: false };
    } else if (e.t === "checkFailed") {
      st = { ...st, stale: st.checkedAt !== null };
    }
    st = step(st, e);
    if (st.note !== was) {
      clearTimeout(noteTimer);
      const ms = st.note.k === "latest" ? LATEST_MS : st.note.k === "updated" ? UPDATED_MS : 0;
      if (ms) noteTimer = setTimeout(() => set({ t: "noteGone" }), ms);
    }
    for (const f of subs) f();
  };

  const store = () => deps.storage();
  const skipped = () => {
    try {
      return store()?.getItem(SKIP_KEY) ?? null;
    } catch {
      return null;
    }
  };

  const runDownload = () => {
    const m = st.main;
    if (m.k !== "downloading") return;
    const n = ++dl;
    const live = () => n === dl && st.main.k === "downloading";
    m.update
      .download((p) => live() && set({ t: "progress", done: p.done, total: p.total }))
      .then(() => live() && set({ t: "downloaded" }))
      .catch((e: unknown) => live() && set({ t: "downloadFailed", error: shortError(e) }));
  };

  const checked = (u: PendingUpdate | null, manual: boolean) => {
    set({ t: "checked", update: u, manual, skipped: skipped(), held, again, lost });
    if (u && held === u.version) held = null;
    // said once, with the first answer: the same version shows the failure, any other answer drops it
    lost = null;
    if (st.main.k === "downloading" && st.main.again) {
      again = null;
      runDownload();
    }
  };

  const boot = async (host: UpdateHost) => {
    // each answer the host cannot give reads as its safe default, and the checks still start
    const ask = <T,>(f: () => Promise<T>, fallback: T) => Promise.resolve().then(f).catch(() => fallback);
    const current = await ask<string | null>(() => host.version(), null);
    if (current !== null) set({ t: "version", version: current });
    // a copy whose mode cannot be read installs nothing at quit
    set({ t: "mode", mode: await ask<UpdateMode>(() => host.mode(), "restart") });
    const failed = await ask(() => host.failed(), null);
    const p = readPending(store());
    let justUpdated = false;
    if (p) {
      write(store(), PENDING_KEY, null);
      if (current !== null && compareVersions(current, p.to) >= 0) {
        justUpdated = true;
        set({ t: "updated", version: current });
      } else if (p.how === "quit" && !failed) {
        again = p.to;
      }
    }
    if (current !== null) deps.onLaunchVersion?.(current, { updated: justUpdated });
    if (failed && (current === null || compareVersions(current, failed.version) < 0)) {
      lost = { version: failed.version, error: t("upd.installFailed", { version: failed.version, reason: failed.message || failed.code }) };
    }
    held = await ask(() => host.held(), null);
    if (users === 0 || stopWatch) return;
    stopWatch = watchForUpdates(host, (u) => checked(u, false), () => busy(st.main),
      () => set({ t: "checkFailed", manual: false, error: "" }));
  };

  const api = {
    get: () => st,
    subscribe(f: () => void) {
      subs.add(f);
      return () => void subs.delete(f);
    },
    /** One per mounted update control; the first starts the checks, the last one gone stops them. */
    start(): () => void {
      users += 1;
      if (users === 1) {
        const host = deps.host();
        if (host) {
          void boot(host);
          if (!menu && deps.listenMenu) {
            menu = true;
            deps.listenMenu(() => void api.checkNow());
          }
        }
      }
      let gone = false;
      return () => {
        if (gone) return;
        gone = true;
        users -= 1;
        if (users === 0) {
          stopWatch?.();
          stopWatch = null;
        }
      };
    },
    /** Check for updates, by the person's hand: shows a skipped version too, and answers either way. */
    async checkNow(): Promise<void> {
      const host = deps.host();
      if (!host) return;
      if (busy(st.main)) return checked(null, true);
      set({ t: "checking" });
      try {
        checked(await host.check(), true);
      } catch (e) {
        set({ t: "checkFailed", manual: true, error: shortError(e) });
      }
    },
    download() {
      const m = st.main;
      if (m.k !== "found" && !(m.k === "failed" && m.stage === "download")) return;
      set({ t: "download" });
      runDownload();
    },
    cancel() {
      const m = st.main;
      if (m.k !== "downloading") return;
      dl += 1;
      set({ t: "cancel" });
      void m.update.cancel().catch(() => {});
    },
    later() {
      const m = st.main;
      if (m.k === "ready" && !m.atQuit && st.mode === "full") {
        write(store(), PENDING_KEY, JSON.stringify({ to: m.update.version, how: "quit" } satisfies Pending));
        void m.update.later().catch(() => {});
      }
      set({ t: "later" });
    },
    skip() {
      const m = st.main;
      if (m.k !== "found") return;
      write(store(), SKIP_KEY, m.update.version);
      set({ t: "skip" });
    },
    /** Restart to update (installs first), or one more restart attempt of an update already installed. */
    restart() {
      const host = deps.host();
      const m = st.main;
      if (!host) return;
      stopWait?.();
      stopWait = null;
      const stuck = () => set({ t: "stuck" });
      if (m.k === "waiting" || m.k === "installed") {
        set({ t: "restart" });
        stopWait = relaunchOrWait(host, deps.save, stuck);
        return;
      }
      if (m.k !== "ready" && !(m.k === "failed" && m.stage === "install")) return;
      write(store(), PENDING_KEY, JSON.stringify({ to: m.update.version, how: "restart" } satisfies Pending));
      set({ t: "restart" });
      installAndRestart(m.update, host, deps.save, stuck).then(
        (stop) => {
          stopWait = stop;
        },
        (e: unknown) => {
          write(store(), PENDING_KEY, null);
          set({ t: "installFailed", error: shortError(e) });
        },
      );
    },
    /** Later on "Waiting to restart". */
    closeCard() {
      set({ t: "closeCard" });
    },
  };
  return api;
}
