import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { phoneScreens } from "./nav";
import { withoutTerminals } from "./saved";
import { parseResume, RESUME_KEY } from "../app/resume";

describe("a phone's Back", () => {
  const at = (p: Partial<Parameters<typeof phoneScreens>[0]>) => phoneScreens({ tab: "bots", view: "home", thread: null, threads: false, overlays: 0, ...p });
  it("leaves the app from the bot list and closes one screen at a time above it", () => {
    expect(at({})).toEqual([]);
    expect(at({ tab: "settings" })).toEqual(["page"]);
    expect(at({ view: "chat" })).toEqual(["view"]);
    expect(at({ view: "rooms" })).toEqual(["view"]);
    expect(at({ view: "chat", thread: "t1", threads: true, overlays: 1 })).toEqual(["view", "max", "drawer", "overlay"]);
    expect(at({ tab: "needs", view: "chat" })).toEqual(["page", "view"]);
  });
});

describe("a phone's saved state from an older omher", () => {
  it("loses its terminals and what was typed to them, and keeps the bots' unsent text", () => {
    const old = parseResume(
      JSON.stringify({
        v: 1, at: 1, bot: "kami", view: "session", session: "s1", thread: null, panelOpen: true, panelTab: "runs", runsFull: true, runId: "r1",
        drafts: { kami: "hello", "agent:s1": "rm -rf", "term::s1": "ls", "room/r1": "hi" },
        sessions: [{ id: "s1", agent: "claude", view: "term", cwd: "/w", title: "work", createdAt: 1 }],
      }),
    )!;
    const now = withoutTerminals(old);
    expect(now).toMatchObject({ bot: "kami", view: "chat", session: null, panelOpen: false, sessions: [] });
    expect(now.drafts).toEqual({ kami: "hello", "room/r1": "hi" });
  });
});

describe("unsent text with the page open in two tabs", () => {
  let kept: Map<string, string>;
  /** Runs before each read and write of the storage. */
  let step: () => void;
  beforeEach(() => {
    vi.useFakeTimers();
    kept = new Map();
    step = () => undefined;
    vi.stubGlobal("localStorage", {
      get length() { return kept.size; },
      key: (i: number) => [...kept.keys()][i] ?? null,
      getItem: (k: string) => (step(), kept.get(k) ?? null),
      setItem: (k: string, v: string) => (step(), void kept.set(k, v)),
      removeItem: (k: string) => void kept.delete(k),
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  /** One tab: its own copy of the page's modules on the storage they share. `bots` is what its list shows. */
  const open = async (bots = ["kami", "build"]) => (await load(bots))();
  const load = async (bots = ["kami", "build"]) => {
    vi.resetModules();
    const { keepDrafts, openSaved } = await import("./saved");
    const { getDraft, setDraft } = await import("../app/drafts");
    return () => {
      openSaved();
      const events = { addEventListener: () => undefined, removeEventListener: () => undefined };
      vi.stubGlobal("window", events);
      vi.stubGlobal("document", events);
      const stop = keepDrafts(() => ({ selected: "kami", names: bots }));
      vi.stubGlobal("window", undefined);
      vi.stubGlobal("document", undefined);
      return {
        text: getDraft,
        type: (key: string, text: string) => {
          setDraft(key, text);
          vi.advanceTimersByTime(500);
        },
        close: () => {
          vi.stubGlobal("window", events);
          vi.stubGlobal("document", events);
          stop();
          vi.stubGlobal("window", undefined);
          vi.stubGlobal("document", undefined);
        },
      };
    };
  };
  const today = (drafts: Record<string, string>) =>
    kept.set(RESUME_KEY, JSON.stringify({ v: 1, at: 1, bot: "kami", view: "chat", session: null, panelOpen: false, panelTab: "details", runsFull: false, runId: null, drafts, sessions: [] }));

  it("typing in one leaves the other's text, also when both are closed", async () => {
    const a = await open();
    const b = await open();
    a.type("kami", "typed in A");
    a.type("room/r1", "to the room in A");
    b.type("build", "typed in B");
    b.type("fold:kami:t1", "a thread in B");
    a.type("kami", "typed in A, more");
    a.close();
    b.close();
    const next = await open();
    expect(["kami", "room/r1", "build", "fold:kami:t1"].map(next.text)).toEqual(["typed in A, more", "to the room in A", "typed in B", "a thread in B"]);
  });

  it("the same bot in both keeps the last text typed, whatever the other tab does next", async () => {
    const a = await open();
    const b = await open();
    a.type("kami", "first");
    b.type("kami", "last");
    a.type("build", "elsewhere");
    a.close();
    expect((await open()).text("kami")).toBe("last");
  });

  it("text an earlier version saved is there, and once sent or cleared it does not come back", async () => {
    today({ kami: "old", build: "old too", "room/r1": "old room" });
    const a = await open();
    const b = await open();
    expect(["kami", "build", "room/r1"].map(a.text)).toEqual(["old", "old too", "old room"]);
    a.type("kami", "");
    a.type("room/r1", "");
    b.type("build", "old too, more"); // B still has the text A cleared
    b.close();
    a.close();
    const next = await open();
    expect(["kami", "build", "room/r1"].map(next.text)).toEqual(["", "old too, more", ""]);
  });

  it("a tab whose list lacks a bot leaves that bot's text", async () => {
    const b = await open(["kami", "build:mini"]);
    b.type("build:mini", "typed in B");
    const a = await open(["kami"]);
    a.type("kami", "typed in A");
    a.close();
    b.close();
    expect((await open()).text("build:mini")).toBe("typed in B");
  });

  it("text for a bot that left the list before it was saved is kept over an earlier send, and can be cleared", async () => {
    const list = ["kami", "build:mini"];
    const a = await open(list);
    a.type("build:mini", "sent");
    a.type("build:mini", "");
    list.pop(); // its computer goes offline
    a.type("build:mini", "not sent");
    const b = await open(["kami"]);
    expect(b.text("build:mini")).toBe("not sent");
    b.type("build:mini", "");
    expect((await open()).text("build:mini")).toBe("");
  });

  it("a tab of the version before, still open, has the last word on what it changed and on nothing else", async () => {
    today({ kami: "old", build: "old too", "room/r1": "old room" });
    const a = await open();
    a.type("kami", "v1");
    a.type("room/r1", "typed in A");
    today({ kami: "v2", build: "old too", "room/r1": "old room" }); // the older tab types to kami
    expect(["kami", "build", "room/r1"].map((await open()).text)).toEqual(["v2", "old too", "typed in A"]);
    a.type("build", "typed in A"); // A saves again and still has v1
    expect((await open()).text("kami")).toBe("v2");
    today({ build: "old too", "room/r1": "old room" }); // the older tab sends it
    a.type("room/r1", "more in A"); // seen by a tab that saves, not by one that opens
    a.close();
    expect(["kami", "build", "room/r1"].map((await open()).text)).toEqual(["", "typed in A", "more in A"]);
    today({ kami: "v3", build: "old too", "room/r1": "old room" });
    expect((await open()).text("kami")).toBe("v3");
  });

  for (const [snapshot, before] of [["first", null], ["next", { kami: "older", build: "old too" }]] as const)
    it(`two tabs that take the ${snapshot} snapshot of the version before at once leave each other's text`, async () => {
      for (const typed of ["typed in B", ""]) {
        // B opens, types and closes between any two steps of A
        for (let at = 0, reached = true; reached; at++) {
          kept.clear();
          if (before) {
            today(before);
            (await open()).close();
          }
          today({ kami: "old", build: "old too" });
          const [a, b] = [await load(), await load()];
          let steps = 0;
          reached = false;
          step = () => {
            if (steps++ !== at) return;
            reached = true;
            const tab = b();
            tab.type("kami", typed);
            tab.close();
          };
          const tab = a();
          step = () => undefined;
          if (!reached) break;
          tab.type("build", "typed in A");
          tab.close();
          const next = await open();
          expect([at, next.text("kami"), next.text("build")]).toEqual([at, typed, "typed in A"]);
        }
      }
    });

  it("a record of the version before that cannot be read empties nothing, and that version's next text counts", async () => {
    today({ kami: "old", build: "old too" });
    const a = await open();
    today({ kami: "v2", build: "old too" });
    (await open()).close();
    a.type("kami", "typed in A");
    for (const broken of ["{", '{"kami":1}']) {
      kept.set(RESUME_KEY + ".older", broken);
      today({ kami: "v2", build: "old too" });
      const next = await open();
      expect([broken, next.text("kami"), next.text("build")]).toEqual([broken, "typed in A", "old too"]);
    }
    today({ kami: "v3", build: "old too" });
    expect((await open()).text("kami")).toBe("v3");
  });

  it("text an earlier version saved for a bot that is not in the list right now is kept too", async () => {
    today({ "build:mini": "old" });
    const a = await open(["kami"]);
    a.type("kami", "typed");
    a.close();
    expect((await open()).text("build:mini")).toBe("old");
  });
});
