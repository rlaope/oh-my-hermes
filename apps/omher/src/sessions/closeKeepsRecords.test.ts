// Closing a row whose program asked to be restarted removes only that row's Program Resume record: the records of the
// rows the restore question still holds (app/restoreAsk.ts) and of the bottom-panel panes put back stay.
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SavedSession } from "../app/resume";

const T = 1_800_000_000_000;
const LIVE = "bbbbbbbbbb";
const HELD = "aaaaaaaaaa";

function memoryStorage(seed: Record<string, string>): Storage {
  const m = new Map(Object.entries(seed));
  return {
    get length() {
      return m.size;
    },
    clear: () => m.clear(),
    getItem: (k) => m.get(k) ?? null,
    key: (i) => [...m.keys()][i] ?? null,
    removeItem: (k) => void m.delete(k),
    setItem: (k, v) => void m.set(k, String(v)),
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("closing a row with a Program Resume record", () => {
  it("keeps the held rows' records and the panel panes', and the held row offers its program once restored", async () => {
    const ls = memoryStorage({
      // a bottom-panel tab put back, and the records the mock computer keeps per row link
      "omher.termpanel.tabs": JSON.stringify({ tabs: [{ key: 7, cwd: "/w" }], active: 7 }),
      __omherMockResume: JSON.stringify({ [LIVE]: "npm run dev", [HELD]: "vim", "panel-7": "htop" }),
    });
    vi.stubGlobal("localStorage", ls);
    vi.resetModules();
    const { createSessions } = await import("./sessions");
    const { MockHost } = await import("./host");
    const { createStore } = await import("../state/store");
    const store = createStore({ connect: async () => {}, onAny: () => () => {}, onStatus: () => () => {}, request: (async () => ({})) as never });
    const ss = createSessions(new MockHost({}), () => store);
    const held: SavedSession = { id: "s3", linkId: HELD, agent: "shell", cwd: "/w/a", startedAt: T, view: "terminal", running: true };
    const live: SavedSession = { id: "s1", linkId: LIVE, agent: "shell", cwd: "/w/b", startedAt: T, view: "terminal", running: true };
    ss.hold([held]);
    ss.restore([live]);
    await vi.waitFor(() => expect(ss.getState().list.find((r) => r.id === "s1")?.resumeProgram).toBe("npm run dev"));
    ss.close("s1");
    await vi.waitFor(() => expect(JSON.parse(ls.getItem("__omherMockResume")!)).not.toHaveProperty(LIVE));
    // only the closed row's record went
    expect(JSON.parse(ls.getItem("__omherMockResume")!)).toEqual({ [HELD]: "vim", "panel-7": "htop" });
    // the held row, restored now, still offers its program
    ss.restoreHeld([held]);
    await vi.waitFor(() => expect(ss.getState().list.find((r) => r.id === "s3")?.resumeProgram).toBe("vim"));
  });
});
