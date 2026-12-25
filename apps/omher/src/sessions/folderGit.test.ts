import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { DICT, LANGS } from "../i18n";
import type { FolderGitState } from "../lib/protocol";
import { agentWorking, createFolderGit, gitFace, gitWaitMs, middleTruncate, planGitReads, GIT_BACKOFF_MAX_MS, GIT_BACKOFF_MS, GIT_FLOOR_MS, GIT_LOOK_MAX, GIT_READS_PER_LOOK, GIT_SAFETY_MS, type FolderMem } from "./folderGit";

const S: FolderGitState = { branch: "main", commit: "3e3f4c1", upstream: "origin/main", ahead: 0, behind: 0, changed: 0, more: false };
const mem = (o: Partial<FolderMem> = {}): FolderMem => ({ stamp: "s1", readAt: 0, fails: 0, nudged: false, state: S, ...o });
const T = 1_000_000;

describe("planGitReads: when a folder is read", () => {
  it("reads a folder in a repository the first time it is shown, never one outside a repository", () => {
    const stamps = new Map([["/a", "s1"], ["/plain", null]]);
    expect(planGitReads(T, ["/a", "/plain", "/unasked"], stamps, new Map())).toEqual(["/a"]);
  });

  it("reads again when the stamp changed, not when it is unchanged", () => {
    const m = new Map([["/a", mem({ readAt: T - 10_000 })]]);
    expect(planGitReads(T, ["/a"], new Map([["/a", "s1"]]), m)).toEqual([]);
    expect(planGitReads(T, ["/a"], new Map([["/a", "s2"]]), m)).toEqual(["/a"]);
  });

  it("reads again after a terminal there stopped working (nudged), and after the safety interval", () => {
    const stamps = new Map([["/a", "s1"]]);
    expect(planGitReads(T, ["/a"], stamps, new Map([["/a", mem({ readAt: T - GIT_FLOOR_MS, nudged: true })]]))).toEqual(["/a"]);
    expect(planGitReads(T, ["/a"], stamps, new Map([["/a", mem({ readAt: T - GIT_SAFETY_MS + 1 })]]))).toEqual([]);
    expect(planGitReads(T, ["/a"], stamps, new Map([["/a", mem({ readAt: T - GIT_SAFETY_MS })]]))).toEqual(["/a"]);
  });

  it("never reads a folder within the floor of its last read, whatever changed", () => {
    const m = new Map([["/a", mem({ readAt: T - GIT_FLOOR_MS + 1, nudged: true })]]);
    expect(planGitReads(T, ["/a"], new Map([["/a", "s2"]]), m)).toEqual([]);
    expect(planGitReads(T + 1, ["/a"], new Map([["/a", "s2"]]), m)).toEqual(["/a"]);
  });

  it("backs off after failed or slow reads: 60 s, doubling, at most 10 minutes", () => {
    expect([0, 1, 2, 3, 4, 5, 9].map(gitWaitMs)).toEqual([GIT_FLOOR_MS, 60_000, 120_000, 240_000, 480_000, 600_000, 600_000]);
    expect([GIT_BACKOFF_MS, GIT_BACKOFF_MAX_MS]).toEqual([60_000, 600_000]);
    const failed = (readAt: number, fails: number) => new Map([["/big", mem({ readAt, fails, state: null })]]);
    const stamps = new Map([["/big", "s2"]]);
    expect(planGitReads(T, ["/big"], stamps, failed(T - 59_999, 1))).toEqual([]);
    expect(planGitReads(T, ["/big"], stamps, failed(T - 60_000, 1))).toEqual(["/big"]);
    expect(planGitReads(T, ["/big"], stamps, failed(T - 119_999, 2))).toEqual([]);
    // due again after the back-off even with nothing changed
    expect(planGitReads(T, ["/big"], new Map([["/big", "s1"]]), failed(T - 600_000, 9))).toEqual(["/big"]);
  });

  it("reads at most the cap a look: first-shown folders, then changed, then the safety re-reads, in list order", () => {
    const folders = ["/old1", "/chg1", "/new1", "/old2", "/chg2", "/new2"];
    const stamps = new Map(folders.map((f) => [f, f.startsWith("/chg") ? "s2" : "s1"]));
    const m = new Map([
      ["/old1", mem({ readAt: T - GIT_SAFETY_MS })],
      ["/old2", mem({ readAt: T - GIT_SAFETY_MS })],
      ["/chg1", mem({ readAt: T - GIT_FLOOR_MS })],
      ["/chg2", mem({ readAt: T - GIT_FLOOR_MS })],
    ]);
    expect(GIT_READS_PER_LOOK).toBe(4);
    expect(planGitReads(T, folders, stamps, m)).toEqual(["/new1", "/new2", "/chg1", "/chg2"]);
    expect(planGitReads(T, folders, stamps, m, 6)).toEqual(["/new1", "/new2", "/chg1", "/chg2", "/old1", "/old2"]);
  });
});

/** A store over fake bridge answers, recording every call. */
function harness(o: { enabled?: boolean; hidden?: boolean; stamps?: Record<string, string | null>; states?: Record<string, FolderGitState | null | "later"> } = {}) {
  const calls: { op: string; arg: unknown }[] = [];
  const h = {
    enabled: o.enabled ?? true,
    hidden: o.hidden ?? false,
    ending: false,
    now: T,
    stamps: { ...(o.stamps ?? {}) } as Record<string, string | null>,
    states: { ...(o.states ?? {}) } as Record<string, FolderGitState | null | "later">,
    calls,
  };
  const store = createFolderGit({
    enabled: () => h.enabled,
    hidden: () => h.hidden,
    ending: () => h.ending,
    now: () => h.now,
    async stamps(folders) {
      calls.push({ op: "stamps", arg: folders });
      return Object.fromEntries(folders.map((f) => [f, h.stamps[f] ?? null]));
    },
    async status(folder) {
      calls.push({ op: "status", arg: folder });
      const s = h.states[folder] ?? null;
      return s === "later" ? { state: null, later: true } : { state: s };
    },
  });
  return { h, store };
}

describe("createFolderGit: what a look asks", () => {
  it("asks nothing at all while switched off (no stamp, no read), and drops what was shown", async () => {
    const { h, store } = harness({ stamps: { "/a": "s1" }, states: { "/a": S } });
    store.show("/a");
    await store.look();
    expect(store.get("/a")).toEqual(S);
    h.enabled = false;
    h.calls.length = 0;
    let heard = 0;
    store.subscribe("/a", () => heard++);
    await store.look();
    expect(h.calls).toEqual([]);
    expect(store.get("/a")).toBeNull();
    expect(heard).toBe(1);
  });

  it("asks nothing while the window is hidden or no header is on screen", async () => {
    const { h, store } = harness({ hidden: true, stamps: { "/a": "s1" }, states: { "/a": S } });
    await store.look();
    const off = store.show("/a");
    await store.look();
    expect(h.calls).toEqual([]);
    h.hidden = false;
    off();
    await store.look();
    expect(h.calls).toEqual([]);
  });

  it("asks nothing for a header with no folder of this computer", async () => {
    const { h, store } = harness({});
    const off = store.show("");
    await store.look();
    expect(h.calls).toEqual([]);
    expect(store.shownCount()).toBe(0);
    off();
  });

  it("asks nothing while the session ends (omher quitting, a logoff), and keeps what it showed", async () => {
    const { h, store } = harness({ stamps: { "/a": "s1" }, states: { "/a": S } });
    store.show("/a");
    await store.look();
    h.calls.length = 0;
    h.ending = true;
    h.stamps["/a"] = "s2";
    h.now += GIT_SAFETY_MS;
    await store.look();
    expect(h.calls).toEqual([]);
    expect(store.get("/a")).toEqual(S);
    h.ending = false;
    await store.look();
    expect(h.calls.map((c) => c.op)).toEqual(["stamps", "status"]);
  });

  it("the bridge's own \"not now\" (its floor or its pool) changes nothing: no failure, no back-off, asked again next look", async () => {
    const { h, store } = harness({ stamps: { "/a": "s1" }, states: { "/a": S } });
    store.show("/a");
    await store.look();
    h.stamps["/a"] = "s2";
    h.states["/a"] = "later";
    h.now += GIT_FLOOR_MS;
    await store.look();
    expect(store.get("/a")).toEqual(S);
    h.calls.length = 0;
    h.states["/a"] = { ...S, changed: 2 };
    h.now += 1_500;
    await store.look();
    expect(h.calls.filter((c) => c.op === "status")).toEqual([{ op: "status", arg: "/a" }]);
    expect(store.get("/a")?.changed).toBe(2);
  });

  it("reads once on first sight, then only on a change, after the floor", async () => {
    const { h, store } = harness({ stamps: { "/a": "s1" }, states: { "/a": S } });
    store.show("/a");
    await store.look();
    expect(h.calls.map((c) => c.op)).toEqual(["stamps", "status"]);
    h.calls.length = 0;
    h.now += 1_500;
    await store.look();
    expect(h.calls.map((c) => c.op)).toEqual(["stamps"]);
    h.stamps["/a"] = "s2";
    h.now = T + GIT_FLOOR_MS - 1;
    await store.look();
    expect(h.calls.filter((c) => c.op === "status")).toEqual([]);
    h.now = T + GIT_FLOOR_MS;
    h.states["/a"] = { ...S, changed: 3 };
    await store.look();
    expect(h.calls.filter((c) => c.op === "status")).toEqual([{ op: "status", arg: "/a" }]);
    expect(store.get("/a")?.changed).toBe(3);
  });

  it("a terminal turning idle reads again at the next look after the floor", async () => {
    const { h, store } = harness({ stamps: { "/a": "s1" }, states: { "/a": S } });
    store.show("/a");
    await store.look();
    store.nudge("/a/");
    h.calls.length = 0;
    h.now += GIT_FLOOR_MS;
    await store.look();
    expect(h.calls.map((c) => c.op)).toEqual(["stamps", "status"]);
  });

  it("asks for at most 32 folders' stamps and starts at most 4 reads a look", async () => {
    const folders = Array.from({ length: 40 }, (_, i) => `/f${i}`);
    const { h, store } = harness({ stamps: Object.fromEntries(folders.map((f) => [f, "s"])), states: Object.fromEntries(folders.map((f) => [f, S])) });
    for (const f of folders) store.show(f);
    await store.look();
    expect(GIT_LOOK_MAX).toBe(32);
    expect((h.calls[0]!.arg as string[]).length).toBe(32);
    expect(h.calls.filter((c) => c.op === "status").length).toBe(4);
  });

  it("a folder outside a repository, or whose read failed, shows nothing; a failed one backs off", async () => {
    const { h, store } = harness({ stamps: { "/a": "s1", "/plain": null }, states: { "/a": null } });
    store.show("/a");
    store.show("/plain");
    await store.look();
    expect(store.get("/a")).toBeNull();
    expect(store.get("/plain")).toBeNull();
    expect(h.calls.filter((c) => c.op === "status")).toEqual([{ op: "status", arg: "/a" }]);
    h.calls.length = 0;
    h.stamps["/a"] = "s2";
    h.now += GIT_SAFETY_MS;
    await store.look();
    expect(h.calls.filter((c) => c.op === "status")).toEqual([]);
    h.now = T + GIT_BACKOFF_MS;
    h.states["/a"] = S;
    await store.look();
    expect(store.get("/a")).toEqual(S);
  });

  it("no bridge (a refused or failed stamps request) shows nothing and keeps nothing", async () => {
    const store = createFolderGit({
      enabled: () => true,
      hidden: () => false,
      ending: () => false,
      now: () => T,
      stamps: () => Promise.reject({ code: "remote_only" }),
      status: () => Promise.reject(new Error("never asked")),
    });
    store.show("/a");
    await expect(store.look()).resolves.toBeUndefined();
    expect(store.get("/a")).toBeNull();
  });

  it("one key per folder however a header spells it", async () => {
    const { h, store } = harness({ stamps: { "/a/b/": "s1" }, states: { "/a/b/": S } });
    const off1 = store.show("/a/b/");
    const off2 = store.show("/a/b");
    await store.look();
    expect(store.get("/a/b")).toEqual(S);
    expect((h.calls[0]!.arg as string[]).length).toBe(1);
    off1();
    expect(store.shownCount()).toBe(1);
    off2();
    expect(store.shownCount()).toBe(0);
  });
});

describe("what the header shows", () => {
  it("cuts a long branch name in the middle, by whole characters", () => {
    expect(middleTruncate("main")).toBe("main");
    expect(middleTruncate("feature/very-long-branch-name-for-checkout", 15)).toBe("feature…heckout");
    const cut = middleTruncate("기능/아주-긴-한글-브랜치-이름-입니다-정말로-길어요", 12);
    expect(Array.from(cut).length).toBe(12);
    expect(cut).toContain("…");
  });

  it("branch, ±N, ↑a ↓b only when not zero, and a hover that spells them out", () => {
    expect(gitFace(S)).toMatchObject({ name: "main", changed: null, ahead: null, behind: null });
    expect(gitFace(S).tip).toBe("Branch main\nNo changed files\n0 ahead, 0 behind origin/main as of the last fetch");
    const busy = gitFace({ ...S, changed: 3, ahead: 2, behind: 1 });
    expect([busy.changed, busy.ahead, busy.behind]).toEqual(["±3", "↑2", "↓1"]);
    expect(busy.tip).toBe("Branch main\n3 changed files\n2 ahead, 1 behind origin/main as of the last fetch");
    expect(gitFace({ ...S, changed: 1 }).tip).toContain("1 changed file\n");
  });

  it("detached: the short commit; no upstream; a cut count", () => {
    const d = gitFace({ ...S, branch: null, upstream: null, ahead: null, behind: null });
    expect(d.name).toBe("3e3f4c1");
    expect(d.tip).toBe("Detached HEAD at 3e3f4c1\nNo changed files\nNo upstream");
    const cut = gitFace({ ...S, changed: 9000, more: true });
    expect(cut.changed).toBe("±9000+");
    expect(cut.tip).toContain("At least 9000 changed files");
  });

  it("says detached the way its neighbour lines read, in every language", () => {
    // a sentence like "Branch {name}" (capitalised), and translated where the others are: only HEAD stays as git names it
    expect(DICT.en["term.git.detached"]).toMatch(/^[A-Z]/);
    for (const l of LANGS) {
      expect(DICT[l]["term.git.detached"], l).toContain("HEAD");
      if (l !== "en") expect(DICT[l]["term.git.detached"], l).not.toMatch(/detached/i);
    }
  });

  it("a terminal counts as working for the re-read only by its agent's own state, never by output flowing", () => {
    expect(agentWorking([undefined, { state: "idle" }, { state: "done" }])).toBe(false);
    expect(agentWorking([{ state: "done" }, { state: "working" }])).toBe(true);
    expect(agentWorking([{ state: "waiting" }, { state: "limited" }])).toBe(false);
    expect(agentWorking([])).toBe(false);
  });

  it("the header keeps the HEAD branch when there is no git state, and the toggle defaults on", () => {
    const src = readFileSync(join(__dirname, "SessionsSection.tsx"), "utf-8").replace(/\r\n/g, "\n");
    // the nudge follows the members' agent state only (a logging dev server's output is not a turn ending)
    expect(src).toContain("const git = useFolderGit(cwd, headRef, agentWork);");
    expect(src).toContain("agentWork={agentWorking(members.filter((r) => r.status === \"running\" || r.status === \"starting\").map((r) => agentStateOf(r.id)))}");
    expect(src).not.toContain("useAnyFlowing(workIds)");
    expect(src).toMatch(/\{face \? \([\s\S]*?\) : \(\n\s+branch && \(/);
    const settings = readFileSync(join(__dirname, "term", "settings.ts"), "utf-8").replace(/\r\n/g, "\n");
    expect(settings).toContain("  folderGit: true,\n");
  });
});
