// What the person opened while the app was still starting stays open: the last view comes back only over nothing.
import { describe, expect, it } from "vitest";
import type { Bot } from "../lib/protocol";
import type { ResumeSnap } from "../app/resume";
import { createStore, type BridgeLike } from "./store";

const tick = () => new Promise((r) => setTimeout(r, 0));
const bot = (name: string): Bot => ({
  name, display_name: name, is_default: name === "kami", model: "m", provider: "p", description: "", status: "online", running: false,
});

/** A store whose bot list is held until `release`; the app was closed in friren's thread `t-last` or in session `s-last`. */
function starting(last: { thread?: string; session?: string }) {
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  const bridge: BridgeLike = {
    connect: async () => {},
    onStatus: () => () => {},
    onAny: () => () => {},
    request: (async (op: string, params: Record<string, unknown> = {}) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/tmp/demo" } };
      if (op === "bots.list") return gate.then(() => ({ bots: [bot("kami"), bot("friren")] }));
      if (op === "chat.open") return { session_id: `s-${params.bot}`, messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "" };
      if (op === "thread.list") return { threads: params.bot === "friren" ? [{ thread: "t-last", title: "Last", last: 1, count: 1 }] : [] };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const snap = {
    bot: "friren", view: "chat", thread: last.thread ?? null, session: last.session ?? null,
    panelOpen: true, panelTab: "schedule", runsFull: false, runId: null, drafts: {}, sessions: [],
  } as unknown as ResumeSnap;
  const store = createStore(bridge, { resume: () => snap });
  const init = store.actions.init();
  return { store, a: store.actions, ui: () => store.getState().ui, finish: async () => { await tick(); release(); await init; await tick(); } };
}

describe("a view opened while the app is starting", () => {
  it("nothing opened: the last bot, thread, session and panel come back", async () => {
    const t = starting({ thread: "t-last" });
    await t.finish();
    expect(t.store.getState().selectedBot).toBe("friren");
    expect(t.ui()).toMatchObject({ view: "chat", thread: "t-last", panelOpen: true, panelTab: "schedule" });
    const s = starting({ session: "s-last" });
    await s.finish();
    expect(s.ui()).toMatchObject({ view: "session", session: "s-last" });
  });

  it.each(["thread", "session"] as const)("Settings, a page or a room stays over a last %s, with the last bot behind it", async (kind) => {
    for (const [view, open] of [
      ["settings", (a) => a.openSettings()],
      ["automations", (a) => a.openAutomations()],
      ["rooms", (a) => a.openRooms("r-1")],
    ] as [string, (a: ReturnType<typeof starting>["a"]) => void][]) {
      const t = starting({ [kind]: `${kind[0]}-last` });
      open(t.a);
      await t.finish();
      expect(t.ui().view).toBe(view);
      expect(t.store.getState().selectedBot).toBe("friren");
    }
  });

  it("another bot, its thread, or a session (a link) stays", async () => {
    const b = starting({ session: "s-last" });
    void b.a.selectBot("kami");
    await b.finish();
    expect(b.store.getState().selectedBot).toBe("kami");
    expect(b.ui().view).toBe("chat");

    const th = starting({ thread: "t-last" });
    void th.a.openThread("kami", "t-mine");
    await th.finish();
    expect(th.store.getState().selectedBot).toBe("kami");
    expect(th.ui()).toMatchObject({ view: "chat", thread: "t-mine" });

    const s = starting({ session: "s-last" });
    s.a.openSession("s-mine");
    await s.finish();
    expect(s.ui()).toMatchObject({ view: "session", session: "s-mine" });
  });

  it("Settings opened and closed again before the bots are known: a plain start", async () => {
    const t = starting({ thread: "t-last" });
    t.a.openSettings();
    t.a.closeSettings();
    await t.finish();
    expect(t.ui()).toMatchObject({ view: "chat", thread: "t-last" });
  });
});
