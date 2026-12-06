import { beforeEach, describe, expect, it } from "vitest";
import { lastSessionForSpace, latestMru, previousMru, recentMru, recordMru, resetMruForTest } from "./mru";

describe("MRU & per-Space history", () => {
  beforeEach(() => {
    resetMruForTest();
  });

  it("records newest first, dedupes same bot+thread or same session, and caps at 24", () => {
    recordMru({ kind: "bot", bot: "kami", thread: null });
    recordMru({ kind: "bot", bot: "kami", thread: "t1" });
    recordMru({ kind: "session", session: "s1", cwd: "/work/app" });
    recordMru({ kind: "bot", bot: "kami" }); // matches bot=kami, thread=null

    const list = recentMru();
    expect(list.map((e) => (e.kind === "bot" ? `${e.bot}:${e.thread ?? ""}` : e.session))).toEqual([
      "kami:",
      "s1",
      "kami:t1",
    ]);

    for (let i = 0; i < 30; i++) {
      recordMru({ kind: "session", session: `s${i + 10}`, cwd: `/work/p${i}` });
    }
    expect(recentMru()).toHaveLength(24);
    expect(recentMru(3)).toHaveLength(3);
    expect(recentMru()[0]).toMatchObject({ kind: "session", session: "s39" });
  });

  it("returns the top entry via latestMru() (index 0)", () => {
    expect(latestMru()).toBeNull();
    recordMru({ kind: "bot", bot: "kami" });
    expect(latestMru()).toMatchObject({ kind: "bot", bot: "kami" });

    recordMru({ kind: "session", session: "s1", cwd: "/work/app" });
    expect(latestMru()).toMatchObject({ kind: "session", session: "s1", cwd: "/work/app" });
  });

  it("toggles cleanly via previousMru() (index 1)", () => {
    expect(previousMru()).toBeNull();
    recordMru({ kind: "bot", bot: "kami" });
    expect(previousMru()).toBeNull();

    recordMru({ kind: "session", session: "s1", cwd: "/work/app" });
    expect(previousMru()).toMatchObject({ kind: "bot", bot: "kami" });

    // Switching to previous puts it on top; previousMru() now points back to s1
    const prev = previousMru()!;
    if (prev.kind === "bot") recordMru({ kind: "bot", bot: prev.bot, thread: prev.thread });
    expect(previousMru()).toMatchObject({ kind: "session", session: "s1" });
  });

  it("tracks lastSessionForSpace normalized by pathKey (trailing slashes and Unicode NFD/NFC)", () => {
    const nfc = "/work/프로젝트";
    const nfd = nfc.normalize("NFD");
    recordMru({ kind: "session", session: "s1", cwd: `${nfd}/` });
    expect(lastSessionForSpace(nfc)).toBe("s1");

    recordMru({ kind: "session", session: "s2", cwd: nfc });
    expect(lastSessionForSpace(`${nfd}/`)).toBe("s2");
    expect(lastSessionForSpace("/work/other")).toBeNull();
  });
});
