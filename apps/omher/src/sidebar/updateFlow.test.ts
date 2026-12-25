import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  busy,
  compareVersions,
  createUpdates,
  hides,
  LATEST_MS,
  PENDING_KEY,
  releaseUrl,
  sizeParts,
  SKIP_KEY,
  START,
  step,
  UPDATED_MS,
  type UpdEvent,
  type UpdState,
} from "./updateFlow";
import type { FailedInstall, PendingUpdate, UpdateHost, UpdateMode, UpdateProgress } from "./updater";

const upd = (version: string): PendingUpdate => ({
  version,
  download: async () => {},
  cancel: async () => {},
  install: async () => {},
  later: async () => {},
});
const checked = (u: PendingUpdate | null, o: Partial<Extract<UpdEvent, { t: "checked" }>> = {}): UpdEvent => ({
  t: "checked",
  update: u,
  manual: false,
  skipped: null,
  held: null,
  again: null,
  ...o,
});
const run = (s: UpdState, ...es: UpdEvent[]) => es.reduce(step, s);
const kind = (s: UpdState) => s.main.k;

describe("versions", () => {
  it("compares numerically, and a release is newer than its own pre-release", () => {
    expect(compareVersions("1.2.10", "1.2.9")).toBe(1);
    expect(compareVersions("1.2.4", "1.2.4")).toBe(0);
    expect(compareVersions("1.2", "1.2.0")).toBe(0);
    expect(compareVersions("1.3.0", "1.10.0")).toBe(-1);
    expect(compareVersions("1.2.5", "1.2.5-rc.1")).toBe(1);
    expect(compareVersions("v2.0.0", "1.9.9")).toBe(1);
  });

  it("a skipped version hides itself and older ones, never a newer one", () => {
    expect(hides("1.2.5", "1.2.5")).toBe(true);
    expect(hides("1.2.4", "1.2.5")).toBe(true);
    expect(hides("1.2.6", "1.2.5")).toBe(false);
    expect(hides("1.2.5", null)).toBe(false);
  });

  it("shows sizes in MB with one decimal, and the percent only when the size is known", () => {
    expect(sizeParts(20_160_000, 48_000_000)).toEqual({ done: "20.2", total: "48.0", pct: 42 });
    expect(sizeParts(5_000_000, null)).toEqual({ done: "5.0", total: null, pct: null });
    expect(sizeParts(60_000_000, 48_000_000).pct).toBe(100);
  });

  it("links a version to its release page", () => {
    expect(releaseUrl("1.2.5")).toBe("https://github.com/rlaope/oh-my-hermes/releases/tag/omher-v1.2.5");
  });
});

describe("the update's states", () => {
  const u = upd("1.2.5");
  const found = run(START, checked(u));

  it("found: offered, nothing downloads by itself", () => {
    expect(found.main).toEqual({ k: "found", update: u });
    expect(busy(found.main)).toBe(false);
  });

  it("download, progress, downloaded: ready, and busy so no check replaces it", () => {
    const s = run(found, { t: "download" }, { t: "progress", done: 10, total: 100 });
    expect(s.main).toMatchObject({ k: "downloading", done: 10, total: 100, again: false });
    const r = step(s, { t: "downloaded" });
    expect(r.main).toEqual({ k: "ready", update: u, atQuit: false });
    expect(busy(r.main)).toBe(true);
    expect(step(r, checked(upd("1.2.6")))).toBe(r);
  });

  it("cancel goes back to found with the same update; failure at download offers a retry that downloads again", () => {
    const d = step(found, { t: "download" });
    expect(step(d, { t: "cancel" }).main).toEqual({ k: "found", update: u });
    const f = step(d, { t: "downloadFailed", error: "offline" });
    expect(f.main).toMatchObject({ k: "failed", stage: "download", error: "offline" });
    expect(busy(f.main)).toBe(false);
    expect(kind(step(f, { t: "download" }))).toBe("downloading");
    // a later check that finds it again shows it as found
    expect(kind(step(f, checked(u)))).toBe("found");
  });

  it("progress or a result after a cancel changes nothing", () => {
    expect(step(found, { t: "progress", done: 1, total: 2 })).toBe(found);
    expect(step(found, { t: "downloaded" })).toBe(found);
    expect(step(found, { t: "downloadFailed", error: "x" })).toBe(found);
  });

  it("Later on found hides it from timed checks until a newer version or a manual check", () => {
    const l = step(found, { t: "later" });
    expect(kind(l)).toBe("none");
    expect(l.dismissed).toBe("1.2.5");
    expect(kind(step(l, checked(upd("1.2.5"))))).toBe("none");
    expect(kind(step(l, checked(upd("1.2.6"))))).toBe("found");
    const m = step(l, checked(upd("1.2.5"), { manual: true }));
    expect(kind(m)).toBe("found");
    expect(m.dismissed).toBeNull();
  });

  it("Later on ready keeps it ready, to install at quit", () => {
    const r = run(found, { t: "download" }, { t: "downloaded" }, { t: "later" });
    expect(r.main).toEqual({ k: "ready", update: u, atQuit: true });
  });

  it("skip hides that version; a newer one is offered again; a manual check shows the skipped one", () => {
    const s = step(found, { t: "skip" });
    expect(kind(s)).toBe("none");
    const fresh = { ...START };
    expect(kind(step(fresh, checked(upd("1.2.5"), { skipped: "1.2.5" })))).toBe("none");
    expect(kind(step(fresh, checked(upd("1.2.4"), { skipped: "1.2.5" })))).toBe("none");
    expect(kind(step(fresh, checked(upd("1.2.6"), { skipped: "1.2.5" })))).toBe("found");
    expect(kind(step(fresh, checked(upd("1.2.5"), { skipped: "1.2.5", manual: true })))).toBe("found");
  });

  it("restart from ready; a failed install offers Retry, which restarts (installs) again; a stuck relaunch waits", () => {
    const r = run(found, { t: "download" }, { t: "downloaded" });
    const go = step(r, { t: "restart" });
    expect(kind(go)).toBe("restarting");
    const bad = step(go, { t: "installFailed", error: "permission denied" });
    expect(bad.main).toMatchObject({ k: "failed", stage: "install", error: "permission denied" });
    expect(busy(bad.main)).toBe(true);
    expect(kind(step(bad, { t: "download" }))).toBe("failed");
    expect(kind(step(bad, { t: "restart" }))).toBe("restarting");
    const w = step(go, { t: "stuck" });
    expect(kind(w)).toBe("waiting");
    const i = step(w, { t: "closeCard" });
    expect(kind(i)).toBe("installed");
    expect(kind(step(i, { t: "restart" }))).toBe("restarting");
  });

  it("found cannot restart, and ready cannot download again", () => {
    expect(step(found, { t: "restart" })).toBe(found);
    const r = run(found, { t: "download" }, { t: "downloaded" });
    expect(step(r, { t: "download" })).toBe(r);
  });

  it("a check that finds nothing clears an offer; one that fails stays quiet unless the person asked", () => {
    expect(kind(step(found, checked(null)))).toBe("none");
    expect(step(found, { t: "checkFailed", manual: false, error: "x" })).toBe(found);
    expect(step(found, { t: "checkFailed", manual: true, error: "offline" }).note).toEqual({ k: "checkFailed", error: "offline" });
  });

  it("manual check: checking, then up to date; or what it found", () => {
    const c = step(START, { t: "checking" });
    expect(c.note).toEqual({ k: "checking" });
    expect(step(c, checked(null, { manual: true })).note).toEqual({ k: "latest" });
    const f = step(c, checked(u, { manual: true }));
    expect(f.note).toEqual({ k: "none" });
    expect(kind(f)).toBe("found");
  });

  it("an update the shell still holds downloaded goes straight to ready", () => {
    expect(step(START, checked(u, { held: "1.2.5" })).main).toEqual({ k: "ready", update: u, atQuit: false });
  });

  it("an install that failed out of sight is shown as a failure whose Retry downloads again", () => {
    const lost = { version: "1.2.5", error: "omher could not install 1.2.5: permission denied" };
    const s = step(START, checked(u, { lost, again: "1.2.5" }));
    expect(s.main).toEqual({ k: "failed", update: u, stage: "download", error: lost.error });
    expect(kind(step(s, { t: "download" }))).toBe("downloading");
    // a newer version than the one that failed is just offered
    expect(kind(step(START, checked(upd("1.2.6"), { lost })))).toBe("found");
  });

  it("manual mode offers no download; restart mode never installs at quit", () => {
    const manual = step({ ...START, mode: "manual" }, checked(u));
    expect(kind(manual)).toBe("found");
    expect(step(manual, { t: "download" })).toBe(manual);
    // a macOS copy on its disk image or a translocated folder: no download either, the card says to move it first
    const move = step({ ...START, mode: "move" }, checked(u));
    expect(kind(move)).toBe("found");
    expect(step(move, { t: "download" })).toBe(move);
    const ready = run({ ...START, mode: "restart" }, checked(u), { t: "download" }, { t: "downloaded" });
    expect(step(ready, { t: "later" })).toBe(ready);
    expect(kind(step(ready, { t: "restart" }))).toBe("restarting");
  });

  it("an update a quit was to install but did not: downloads again by itself and says so", () => {
    const s = step(START, checked(u, { again: "1.2.5" }));
    expect(s.main).toMatchObject({ k: "downloading", again: true });
    // a different version is just found
    expect(kind(step(START, checked(upd("1.2.6"), { again: "1.2.5" })))).toBe("found");
  });
});

describe("the controller", () => {
  type Calls = string[];
  let calls: Calls;
  let mem: Map<string, string>;
  const storage = () =>
    ({
      getItem: (k: string) => mem.get(k) ?? null,
      setItem: (k: string, v: string) => void mem.set(k, v),
      removeItem: (k: string) => void mem.delete(k),
    }) as unknown as Storage;

  /** A host whose check answers `answers` in order (then the last), and whose update records each call. */
  function make(
    o: {
      answers?: (string | null)[];
      current?: string;
      held?: string | null;
      install?: "returns" | "exits" | "fails";
      download?: "hold" | "fail";
      mode?: UpdateMode;
      failed?: FailedInstall;
      onLaunchVersion?: (version: string, info: { updated: boolean }) => void;
    } = {},
  ) {
    const left = [...(o.answers ?? ["1.2.5"])];
    let go: () => void = () => {};
    let progress: (p: UpdateProgress) => void = () => {};
    const update = (version: string): PendingUpdate => ({
      version,
      download: (onProgress) => {
        calls.push(`download ${version}`);
        progress = onProgress;
        onProgress({ done: 0, total: 1000 });
        if (o.download === "fail") return Promise.reject(new Error("signature mismatch\nat x"));
        if (o.download === "hold") return new Promise<void>((r) => (go = r));
        return Promise.resolve();
      },
      cancel: async () => void calls.push("cancel"),
      // the shell's install first has the page save, as the tray's Quit does (session_end.rs; sessionEnd.test.ts)
      install: () => {
        calls.push("install");
        if (o.install === "exits") return new Promise<void>(() => {});
        if (o.install === "fails") return Promise.reject(new Error("permission denied"));
        return Promise.resolve();
      },
      later: async () => void calls.push("later"),
    });
    const host: UpdateHost = {
      check: async () => {
        calls.push("check");
        const a = left.length > 1 ? left.shift()! : left[0];
        if (a === "fail") throw new Error("network down");
        return a === null ? null : update(a);
      },
      relaunch: async () => void calls.push("relaunch"),
      held: async () => o.held ?? null,
      version: async () => o.current ?? "1.2.4",
      mode: async () => o.mode ?? "full",
      failed: async () => o.failed ?? null,
    };
    let menu: () => void = () => {};
    const ctl = createUpdates({
      host: () => host,
      save: () => calls.push("save"),
      storage,
      listenMenu: (f) => (menu = f),
      onLaunchVersion: o.onLaunchVersion,
    });
    return { ctl, go: () => go(), progress: (p: UpdateProgress) => progress(p), menu: () => menu() };
  }
  const settle = () => vi.advanceTimersByTimeAsync(0);

  beforeEach(() => {
    calls = [];
    mem = new Map();
    vi.useFakeTimers();
    vi.stubGlobal("window", Object.assign(new EventTarget(), {}));
    vi.stubGlobal("document", Object.assign(new EventTarget(), { visibilityState: "visible" }));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("found: nothing downloads until Download; progress, then ready", async () => {
    const { ctl, go, progress } = make({ download: "hold" });
    ctl.start();
    await settle();
    expect(calls).toEqual(["check"]);
    expect(ctl.get().main.k).toBe("found");
    ctl.download();
    progress({ done: 420, total: 1000 });
    expect(ctl.get().main).toMatchObject({ k: "downloading", done: 420, total: 1000 });
    go();
    await settle();
    expect(ctl.get().main.k).toBe("ready");
    expect(ctl.get().current).toBe("1.2.4");
  });

  it("cancel: back to found, the shell is told, and the late result counts for nothing", async () => {
    const { ctl, go, progress } = make({ download: "hold" });
    ctl.start();
    await settle();
    ctl.download();
    ctl.cancel();
    expect(ctl.get().main.k).toBe("found");
    progress({ done: 900, total: 1000 });
    go();
    await settle();
    expect(ctl.get().main.k).toBe("found");
    expect(calls).toEqual(["check", "download 1.2.5", "cancel"]);
  });

  it("a failed download says why in one line, and Retry downloads again", async () => {
    const { ctl } = make({ download: "fail" });
    ctl.start();
    await settle();
    ctl.download();
    await settle();
    expect(ctl.get().main).toMatchObject({ k: "failed", stage: "download", error: "signature mismatch" });
    ctl.download();
    await settle();
    expect(calls.filter((c) => c.startsWith("download"))).toHaveLength(2);
  });

  it("Windows: Restart to update installs, and nothing runs after the install ends omher", async () => {
    const { ctl } = make({ install: "exits" });
    ctl.start();
    await settle();
    ctl.download();
    await settle();
    ctl.restart();
    await vi.advanceTimersByTimeAsync(60_000);
    // the save is the shell's, inside the install, before it stops anything; the page adds none of its own
    expect(calls).toEqual(["check", "download 1.2.5", "install"]);
    expect(JSON.parse(mem.get(PENDING_KEY)!)).toEqual({ to: "1.2.5", how: "restart" });
  });

  it("macOS and Linux: install, then relaunch (saving again), and Waiting to restart when it does not", async () => {
    const { ctl } = make();
    ctl.start();
    await settle();
    ctl.download();
    await settle();
    ctl.restart();
    await settle();
    expect(calls).toEqual(["check", "download 1.2.5", "install", "save", "relaunch"]);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(ctl.get().main.k).toBe("waiting");
    // Restart again relaunches only, and Later on the card leaves a button that relaunches only
    ctl.restart();
    ctl.closeCard();
    await settle();
    expect(calls.slice(-2)).toEqual(["save", "relaunch"]);
    expect(calls.filter((c) => c === "install")).toHaveLength(1);
  });

  it("a failed install says why, forgets the restart marker, and Retry installs the same bytes again", async () => {
    const { ctl } = make({ install: "fails" });
    ctl.start();
    await settle();
    ctl.download();
    await settle();
    ctl.restart();
    await settle();
    expect(ctl.get().main).toMatchObject({ k: "failed", stage: "install", error: "permission denied" });
    expect(mem.has(PENDING_KEY)).toBe(false);
    ctl.restart();
    await settle();
    expect(calls.filter((c) => c === "install")).toHaveLength(2);
    expect(calls.filter((c) => c.startsWith("download"))).toHaveLength(1);
  });

  it("Later on ready: the shell installs at quit, and the next launch knows it was meant to", async () => {
    const { ctl } = make();
    ctl.start();
    await settle();
    ctl.download();
    await settle();
    ctl.later();
    await settle();
    expect(ctl.get().main).toMatchObject({ k: "ready", atQuit: true });
    expect(calls).toEqual(["check", "download 1.2.5", "later"]);
    expect(JSON.parse(mem.get(PENDING_KEY)!)).toEqual({ to: "1.2.5", how: "quit" });
    // a second Later asks nothing more
    ctl.later();
    expect(calls.filter((c) => c === "later")).toHaveLength(1);
  });

  it("the launch after the quit installed it says Updated to, for 6 s, once", async () => {
    mem.set(PENDING_KEY, JSON.stringify({ to: "1.2.5", how: "quit" }));
    const launched: { version: string; updated: boolean }[] = [];
    const { ctl } = make({ current: "1.2.5", answers: [null], onLaunchVersion: (version, { updated }) => launched.push({ version, updated }) });
    ctl.start();
    await settle();
    expect(ctl.get().note).toEqual({ k: "updated", version: "1.2.5" });
    expect(launched).toEqual([{ version: "1.2.5", updated: true }]);
    expect(mem.has(PENDING_KEY)).toBe(false);
    await vi.advanceTimersByTimeAsync(UPDATED_MS - 1);
    expect(ctl.get().note.k).toBe("updated");
    await vi.advanceTimersByTimeAsync(1);
    expect(ctl.get().note.k).toBe("none");
  });

  it("the launch after a quit that did not install: downloads the same version again by itself, once", async () => {
    mem.set(PENDING_KEY, JSON.stringify({ to: "1.2.5", how: "quit" }));
    const { ctl } = make({ current: "1.2.4" });
    ctl.start();
    await settle();
    expect(calls).toEqual(["check", "download 1.2.5"]);
    expect(ctl.get().main).toMatchObject({ k: "ready" });
    expect(mem.has(PENDING_KEY)).toBe(false);
  });

  it("an install that failed at quit (or on Windows after everything stopped) is said as a failure, never downloaded again by itself", async () => {
    mem.set(PENDING_KEY, JSON.stringify({ to: "1.2.5", how: "quit" }));
    const { ctl } = make({ failed: { version: "1.2.5", code: "permission", message: "Permission denied (os error 13)" } });
    ctl.start();
    await settle();
    expect(ctl.get().main).toMatchObject({ k: "failed", stage: "download", error: "omher could not install 1.2.5: Permission denied (os error 13)" });
    expect(calls).toEqual(["check"]);
    ctl.download();
    await settle();
    expect(calls).toEqual(["check", "download 1.2.5"]);
    expect(ctl.get().main.k).toBe("ready");
  });

  it("a failure record for a version already installed says nothing", async () => {
    const { ctl } = make({ current: "1.2.5", answers: [null], failed: { version: "1.2.5", code: "other", message: "x" } });
    ctl.start();
    await settle();
    expect(ctl.get().main.k).toBe("none");
  });

  it("restart mode: Later on ready asks the shell nothing and leaves no quit marker", async () => {
    const { ctl } = make({ mode: "restart" });
    ctl.start();
    await settle();
    ctl.download();
    await settle();
    ctl.later();
    expect(calls).toEqual(["check", "download 1.2.5"]);
    expect(mem.has(PENDING_KEY)).toBe(false);
    expect(ctl.get().main).toMatchObject({ k: "ready", atQuit: false });
  });

  it("manual mode: Download does nothing", async () => {
    const { ctl } = make({ mode: "manual" });
    ctl.start();
    await settle();
    ctl.download();
    await settle();
    expect(calls).toEqual(["check"]);
  });

  it("a page that reloaded while the shell holds the download goes straight to ready, without downloading", async () => {
    const { ctl } = make({ held: "1.2.5" });
    ctl.start();
    await settle();
    expect(ctl.get().main).toMatchObject({ k: "ready", atQuit: false });
    expect(calls).toEqual(["check"]);
  });

  it("skip is kept on this computer: the next launch does not offer it, a manual check does, a newer one is offered", async () => {
    const a = make();
    const stop = a.ctl.start();
    await settle();
    a.ctl.skip();
    expect(mem.get(SKIP_KEY)).toBe("1.2.5");
    expect(a.ctl.get().main.k).toBe("none");
    stop();
    const b = make({ answers: ["1.2.5"] });
    b.ctl.start();
    await settle();
    expect(b.ctl.get().main.k).toBe("none");
    await b.ctl.checkNow();
    expect(b.ctl.get().main.k).toBe("found");
    const c = make({ answers: ["1.2.6"] });
    c.ctl.start();
    await settle();
    expect(c.ctl.get().main).toMatchObject({ k: "found", update: { version: "1.2.6" } });
  });

  it("manual check from the app menu: up to date for 4 s; a failed one says why", async () => {
    const { ctl, menu } = make({ answers: [null, null, "fail"] });
    ctl.start();
    await settle();
    menu();
    expect(ctl.get().note.k).toBe("checking");
    await settle();
    expect(ctl.get().note.k).toBe("latest");
    const checkedAt = ctl.get().checkedAt;
    expect(checkedAt).toEqual(expect.any(Number));
    await vi.advanceTimersByTimeAsync(LATEST_MS);
    expect(ctl.get().note.k).toBe("none");
    await ctl.checkNow();
    expect(ctl.get().note).toEqual({ k: "checkFailed", error: "network down" });
    expect(ctl.get()).toMatchObject({ checkedAt, stale: true, lastAvailable: null });
  });

  it("a manual check while an update is ready asks nothing", async () => {
    const { ctl } = make();
    ctl.start();
    await settle();
    ctl.download();
    await settle();
    await ctl.checkNow();
    expect(calls).toEqual(["check", "download 1.2.5"]);
    expect(ctl.get().main.k).toBe("ready");
  });
});
