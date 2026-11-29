// Rows whose programs kept running across Restart to update (BOUNDARY rule 69): what the page takes from the shell's
// initialization script, and how the restore treats them (attached, never started, continued, typed into or paused).
import { afterEach, describe, expect, it } from "vitest";
import { dropKept, isKept, parseKept, resetKept } from "./kept";
import { createSessions } from "./sessions";
import { MockHost } from "./host";
import { createStore, type BridgeLike } from "../state/store";
import { parseTermSettings } from "./term/settings";
import type { SavedSession } from "../app/resume";

const T = 1_800_000_000_000;
const KEPT = "abcdefgh23";
const OTHER = "bcdefgh234";
const CONV = "22222222-2222-4333-8444-555555555555";

const g = globalThis as { __OMHER_KEPT__?: unknown };

function quietBridge(): BridgeLike {
  return {
    connect: async () => {},
    onAny: () => () => {},
    onStatus: () => () => {},
    request: (async () => ({})) as BridgeLike["request"],
  };
}

afterEach(() => {
  delete g.__OMHER_KEPT__;
  resetKept();
});

describe("what the shell said came back", () => {
  it("takes link ids of rule 22's shape only, each once, at most 64", () => {
    expect(parseKept(null)).toEqual([]);
    expect(parseKept("abcdefgh23")).toEqual([]);
    expect(parseKept([KEPT, KEPT, "ABCDEFGH23", "abcdefgh1", 7, "../etc/x", OTHER])).toEqual([KEPT, OTHER]);
    const many = Array.from({ length: 80 }, (_, i) => `abcdefg${"abcdefghijklmnopqrstuvwxyz234567"[i % 32]}${"abcdefghijklmnopqrstuvwxyz234567"[Math.floor(i / 32)]}a`);
    expect(parseKept(many)).toHaveLength(64);
  });

  it("is read from the initialization script once, and a row attached no longer counts", () => {
    g.__OMHER_KEPT__ = [KEPT];
    expect(isKept(KEPT)).toBe(true);
    expect(isKept(OTHER)).toBe(false);
    expect(isKept(undefined)).toBe(false);
    // set later (another script): not read again in this page load
    g.__OMHER_KEPT__ = [KEPT, OTHER];
    expect(isKept(OTHER)).toBe(false);
    dropKept(KEPT);
    expect(isKept(KEPT)).toBe(false);
  });

  it("nothing came back when the script said nothing (every system but macOS, a restart without the switch)", () => {
    expect(isKept(KEPT)).toBe(false);
  });

  it("the switch is on by default and can be turned off", () => {
    expect(parseTermSettings({}).keepOnUpdate).toBe(true);
    expect(parseTermSettings({ keepOnUpdate: false }).keepOnUpdate).toBe(false);
    expect(parseTermSettings({ keepOnUpdate: "no" }).keepOnUpdate).toBe(true);
  });
});

describe("the restore of a kept row", () => {
  const saved: SavedSession[] = [
    // a Shell row with Claude Code in front: without the keeper it would start a fresh shell and type `claude --resume`
    { id: "s1", linkId: KEPT, agent: "shell", cwd: "/w/a", startedAt: T, view: "terminal", running: true, fgCli: "claude", fgSession: CONV },
    // a plain Shell row that was running: without the keeper it comes back paused
    { id: "s2", linkId: OTHER, agent: "shell", cwd: "/w/b", startedAt: T, view: "terminal", running: true },
  ];

  it("comes back running to be attached, with no restore line and not paused; the others restore as before", () => {
    g.__OMHER_KEPT__ = [KEPT];
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost({}), () => store);
    ss.restore(saved);
    const [a, b] = ["s1", "s2"].map((id) => ss.getState().list.find((r) => r.id === id)!);
    expect(a.status).toBe("starting");
    expect(a.paused).toBeUndefined();
    expect(a.fgBack).toBeUndefined();
    expect(a.linkId).toBe(KEPT);
    expect(b.status).toBe("exited");
    expect(b.paused).toBe(true);
  });

  it("without the keeper's word the same rows restore exactly as before", () => {
    const store = createStore(quietBridge());
    const ss = createSessions(new MockHost({}), () => store);
    ss.restore(saved);
    const a = ss.getState().list.find((r) => r.id === "s1")!;
    expect(a.status).toBe("starting");
    expect(a.fgBack).toEqual({ cli: "claude", session: CONV });
  });
});
