// What the person opened while the app was still starting stays open: the last view comes back only over nothing.
import { describe, expect, it } from "vitest";
import type { BridgeStatus } from "../lib/bridge";
import type { Bot, BridgeEvent } from "../lib/protocol";
import type { ResumeSnap } from "../app/resume";
import { createStore, type BridgeLike } from "./store";

const tick = () => new Promise((r) => setTimeout(r, 0));
const bot = (name: string): Bot => ({
  name, display_name: name, is_default: name === "kami", model: "m", provider: "p", description: "", status: "online", running: false,
});

type Held = "hello" | "bots.list" | "reading";

/** A store whose start waits at `held` (its first bot list) until `finish`; the app was closed in friren's thread
 *  `t-last` or in session `s-last`. A bot list asked for later is answered at once. */
function starting(last: { thread?: string; session?: string }, held: Held = "bots.list", saved: Partial<ResumeSnap> = {}) {
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  const waits = new Set<Held>([held]);
  const at = async (step: Held) => {
    if (waits.delete(step)) await gate;
  };
  let names = ["kami", "friren"];
  let status!: (s: BridgeStatus) => void;
  let emit!: (ev: BridgeEvent) => void;
  const bridge: BridgeLike = {
    connect: async () => status("open"),
    onStatus: (h) => ((status = h), () => {}),
    onAny: (h) => ((emit = h), () => {}),
    request: (async (op: string, params: Record<string, unknown> = {}) => {
      if (op === "hello") await at("hello");
      if (op === "bots.list") await at("bots.list");
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/tmp/demo" } };
      if (op === "bots.list") return { bots: names.map(bot) };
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
    panelOpen: true, panelTab: "schedule", runsFull: false, runId: null, drafts: {}, sessions: [], ...saved,
  } as unknown as ResumeSnap;
  const store = createStore(bridge, { resume: () => snap, ...(held === "reading" ? { readingReady: gate } : {}) });
  const init = store.actions.init();
  return {
    store,
    a: store.actions,
    ui: () => store.getState().ui,
    /** The bots become known, and the last one is picked, before the start itself got that far. */
    pickedEarly: async (by: "event" | "reconnect") => {
      await tick();
      if (by === "event") emit({ event: "bots.update" } as BridgeEvent);
      else {
        status("closed");
        status("open");
      }
      await tick();
      expect(store.getState().selectedBot).toBe("friren");
    },
    /** The bridge now lists `next`, and says so. */
    list: async (...next: string[]) => {
      await tick();
      names = next;
      emit({ event: "bots.update" } as BridgeEvent);
      await tick();
    },
    finish: async () => {
      await tick();
      release();
      await init;
      await tick();
    },
  };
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

  const early: [string, Held, "event" | "reconnect"][] = [
    ["a bots.update during hello", "hello", "event"],
    ["a bots.update during the bot list", "bots.list", "event"],
    ["a bots.update while the reading places load", "reading", "event"],
    ["a reconnect during the bot list", "bots.list", "reconnect"],
  ];

  it.each(early)("%s picks the last bot by itself: still a plain start", async (_name, held, by) => {
    const t = starting({ thread: "t-last" }, held);
    await t.pickedEarly(by);
    await t.finish();
    expect(t.store.getState().selectedBot).toBe("friren");
    expect(t.ui()).toMatchObject({ view: "chat", thread: "t-last", panelOpen: true });
    const s = starting({ session: "s-last" }, held);
    await s.pickedEarly(by);
    await s.finish();
    expect(s.ui()).toMatchObject({ view: "session", session: "s-last" });
  });

  it.each([
    ["their own thread of that bot", { bot: "friren", view: "chat", thread: "t-mine" }, (a) => a.openThread("friren", "t-mine")],
    ["the other bot", { bot: "kami", view: "chat", thread: null }, (a) => a.selectBot("kami")],
    ["the same bot's main chat", { bot: "friren", view: "chat", thread: null }, (a) => a.selectBot("friren")],
    ["Settings", { bot: "friren", view: "settings" }, (a) => a.openSettings()],
    ["a session", { bot: "friren", view: "session", session: "s-mine" }, (a) => a.openSession("s-mine")],
  ] as [string, { bot: string; view: string }, (a: ReturnType<typeof starting>["a"]) => unknown][])(
    "after the last bot was picked early, %s opened by the person stays",
    async (_name, want, open) => {
      for (const last of [{ thread: "t-last" }, { session: "s-last" }]) {
        const t = starting(last);
        await t.pickedEarly("event");
        void open(t.a);
        await t.finish();
        const { bot: picked, ...ui } = want;
        expect(t.store.getState().selectedBot).toBe(picked);
        expect(t.ui()).toMatchObject(ui);
      }
    },
  );

  // the open bot is gone: its chat closes to Home by itself, and the store picks another one behind it
  it("Home shown because an automatically picked bot is gone does not keep the last thread or terminal away", async () => {
    const t = starting({ thread: "t-last" });
    await t.list("kami");
    await t.list("friren");
    expect(t.ui().view).toBe("home");
    await t.finish();
    expect(t.store.getState().selectedBot).toBe("friren");
    expect(t.ui()).toMatchObject({ view: "chat", thread: "t-last" });
    const s = starting({ session: "s-last" });
    await s.list("friren");
    await s.list("kami");
    expect(s.ui().view).toBe("home");
    await s.finish();
    expect(s.ui()).toMatchObject({ view: "session", session: "s-last" });
  });

  it("a bot list that reads empty for a moment is still a plain start", async () => {
    const t = starting({ thread: "t-last" });
    for (const l of [["friren"], [], ["friren", "kami"]]) await t.list(...l);
    await t.finish();
    expect(t.store.getState().selectedBot).toBe("friren");
    expect(t.ui()).toMatchObject({ view: "chat", thread: "t-last" });
  });

  it("Home stays when the last bot is gone for good, or when the person had picked the bot that is gone", async () => {
    const gone = starting({ thread: "t-last" });
    await gone.list("friren");
    await gone.list("kami");
    await gone.finish();
    expect(gone.store.getState().selectedBot).toBe("kami");
    expect(gone.ui().view).toBe("home");

    const theirs = starting({ thread: "t-last" });
    await theirs.list("friren", "kami");
    void theirs.a.selectBot("kami");
    await theirs.list("friren");
    await theirs.finish();
    expect(theirs.store.getState().selectedBot).toBe("friren");
    expect(theirs.ui().view).toBe("home");
  });

  it("a view the person opened after that Home stays", async () => {
    const t = starting({ thread: "t-last" });
    await t.list("kami");
    await t.list("friren");
    t.a.openSettings();
    await t.finish();
    expect(t.ui().view).toBe("settings");
  });
});

it("a saved plan comes back as the restored conversation's, also from a snapshot that did not say whose it was", async () => {
  const last = { bot: "friren", thread: "t-last" };
  const main = { bot: "friren", thread: null };
  const back = async (saved: Partial<ResumeSnap>, where: Parameters<typeof starting>[0] = { thread: "t-last" }) => {
    const s = starting(where, "bots.list", { runId: "dag:gone/build", ...saved });
    await s.finish();
    return s.ui();
  };
  expect(await back({})).toMatchObject({ thread: "t-last", runId: "dag:gone/build", runLink: { from: last, on: last } });
  const runLink = { from: main, on: last };
  expect((await back({ runLink })).runLink).toEqual(runLink);
  expect((await back({ view: "session" }, { session: "s-last" })).runLink).toBeNull();
});
