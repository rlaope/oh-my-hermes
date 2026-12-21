// Starting a thread: one press makes one thread, and a refused create says so where the person acted.
import { expect, it } from "vitest";
import { createStore, type BridgeLike } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";

function fixture(opts: { refuse?: string; waitForCreate?: (bot: string) => Promise<void> } = {}) {
  const calls: { op: string; params: any }[] = [];
  let made = 0;
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (_h: (e: BridgeEvent) => void) => () => {},
    onStatus: (_h: (s: BridgeStatus) => void) => () => {},
    request: (async (op: string, params: any) => {
      calls.push({ op, params });
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return { bots: ["kami", "friren"].map((name) => ({ name, display_name: name, is_default: false, model: "m", provider: "p", description: "", status: "online", running: false })) };
      if (op === "chat.open") return { session_id: `s-${params.bot}`, messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "high" };
      if (op === "thread.list") return { threads: [] };
      if (op === "thread.create") {
        if (opts.waitForCreate) await opts.waitForCreate(params.bot);
        else await new Promise((r) => setTimeout(r, 20));
        if (opts.refuse) throw { code: "thread_limit", message: opts.refuse };
        return { thread: `th${(made += 1)}`, title: "", cwd: "/w", started_at: 1, running: false, needs: false, message_count: 0, model: "m", provider: "p", reasoning: "" };
      }
      if (op === "chat.interrupt" && opts.refuse) throw { code: "failed", message: opts.refuse };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  return { store, sends: () => calls.filter((c) => c.op === "chat.send").map((c) => c.params), creates: () => calls.filter((c) => c.op === "thread.create") };
}
const settle = (ms = 80) => new Promise((r) => setTimeout(r, ms));
const lines = (f: ReturnType<typeof fixture>, key: string) =>
  (f.store.getState().chats[key]?.items ?? []).filter((i) => i.kind === "system").map((i) => (i as { text: string }).text);

it("opens the main-chat ask of the same bot and returns to the thread for a thread ask", async () => {
  const { store } = fixture();
  await store.actions.init();
  const thread = await store.actions.newThread("kami");
  expect(thread).toBe("th1");
  await store.actions.jumpToAsk("kami", "main-ask");
  expect(store.getState().ui).toMatchObject({ thread: null, view: "chat", focusAsk: { bot: "kami", id: "main-ask" } });
  await store.actions.jumpToAsk("fold:kami:th1", "thread-ask");
  expect(store.getState().ui).toMatchObject({ thread, view: "chat", focusAsk: { bot: "fold:kami:th1", id: "thread-ask" } });
  store.dispose();
});

it("only marks a sidebar thread read when leaving the Kanban board for its chat", async () => {
  const { store } = fixture();
  await store.actions.init();
  const thread = await store.actions.newThread("kami");
  store.actions.setKanbanBoard(true);
  store.dispatch({ type: "event", now: 50, ev: { event: "message", bot: "kami", session: "th1", id: "m", text: "done" } });
  expect(store.getState().unread["fold:kami:th1"]).toBe(1);
  await store.actions.openThread("kami", thread);
  expect(store.getState().ui).toMatchObject({ view: "chat", thread, kanbanBoard: false });
  expect(store.getState().unread["fold:kami:th1"]).toBe(0);
  store.actions.setKanbanBoard(true);
  await store.actions.jumpToAsk("kami", "main-ask");
  expect(store.getState().ui).toMatchObject({ thread: null, kanbanBoard: false });
  store.dispose();
});

it("a second press while the create is out reuses it: one thread", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  const [a, b] = await Promise.all([f.store.actions.newThread("kami"), f.store.actions.newThread("kami")]);
  expect(f.creates()).toHaveLength(1);
  expect(a).toBe("th1");
  expect(b).toBe("th1");
  expect(f.store.getState().threads.kami).toHaveLength(1);
  // once it landed, the next press is a new thread
  await f.store.actions.newThread("kami");
  expect(f.creates()).toHaveLength(2);
});

function heldCreates(refuse?: string) {
  const release = new Map<string, () => void>();
  const f = fixture({ refuse, waitForCreate: (bot) => new Promise<void>((done) => release.set(bot, done)) });
  return { ...f, finish: (bot: string) => release.get(bot)!() };
}

it("a later main chat selection supersedes a create, even after returning to the original bot", async () => {
  const f = heldCreates();
  await f.store.actions.init();
  const made = f.store.actions.newThread("kami");
  await f.store.actions.selectBot("friren");
  await f.store.actions.selectBot("kami");
  f.finish("kami");
  const thread = await made;
  expect(f.store.getState()).toMatchObject({ selectedBot: "kami", ui: { thread: null } });
  expect(f.store.getState().threads.kami).toMatchObject([{ thread }]);
});

it("a delayed refusal leaves the newer selection in place", async () => {
  const f = heldCreates("thread limit");
  await f.store.actions.init();
  const made = f.store.actions.newThread("kami");
  await f.store.actions.selectBot("friren");
  f.finish("kami");
  expect(await made).toBeNull();
  expect(f.store.getState()).toMatchObject({ selectedBot: "friren", ui: { thread: null } });
  expect(lines(f, "kami").some((l) => l.includes("thread limit"))).toBe(true);
});

for (const first of ["kami", "friren"]) {
  it(`the later + opens its thread even when ${first} finishes first`, async () => {
    const f = heldCreates();
    await f.store.actions.init();
    const kami = f.store.actions.newThread("kami");
    const friren = f.store.actions.newThread("friren");
    f.finish(first);
    if (first === "kami") {
      await kami;
      // friren's thread already shows at the press (its pending row), and kami's reply does not take it away
      expect(f.store.getState()).toMatchObject({ selectedBot: "friren" });
      expect(f.store.getState().ui.thread).toMatch(/^pending-/);
      f.finish("friren");
    } else {
      await friren;
      f.finish("kami");
    }
    const [a, b] = await Promise.all([kami, friren]);
    expect(f.store.getState()).toMatchObject({
      selectedBot: "friren", ui: { thread: b },
      threads: { kami: [{ thread: a }], friren: [{ thread: b }] },
    });
  });
}

it("a refused create shows a line in the bot's chat and returns null", async () => {
  const f = fixture({ refuse: "48 threads are open" });
  await f.store.actions.init();
  await settle();
  expect(await f.store.actions.newThread("kami")).toBeNull();
  await settle();
  expect(lines(f, "kami").some((l) => l.includes("48 threads are open"))).toBe(true);
  // a failed create does not wedge the guard
  expect(await f.store.actions.newThread("kami")).toBeNull();
  expect(f.creates()).toHaveLength(2);
});

it("a refused task thread and a refused Stop show a line too", async () => {
  const f = fixture({ refuse: "gateway down" });
  await f.store.actions.init();
  await settle();
  expect(await f.store.actions.startTaskThread("kami", "Fix", "do it")).toBeNull();
  await f.store.actions.threadInterrupt("kami", "th1");
  await settle();
  expect(lines(f, "kami").filter((l) => l.includes("gateway down"))).toHaveLength(2);
});

it("two newThreadWith calls while the first create is out make two threads, each with its own text", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  const [a, b] = await Promise.all([f.store.actions.newThreadWith("kami", "A"), f.store.actions.newThreadWith("kami", "B")]);
  expect(f.creates()).toHaveLength(2);
  expect(a).not.toBe(b);
  const sends = f.sends();
  expect(sends).toContainEqual({ bot: "kami", session: a, text: "A" });
  expect(sends).toContainEqual({ bot: "kami", session: b, text: "B" });
});

it("a block the bridge could not open as a thread says so in the bot's main chat", async () => {
  let emit: (e: BridgeEvent) => void = () => {};
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h: (e: BridgeEvent) => void) => ((emit = h), () => {}),
    onStatus: (_h: (s: BridgeStatus) => void) => () => {},
    request: (async (op: string) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
      if (op === "chat.open") return { session_id: "s-kami", messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "high" };
      if (op === "thread.list") return { threads: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  await store.actions.init();
  await settle();
  const said = () =>
    (store.getState().chats.kami?.items ?? []).filter((i) => i.kind === "system").map((i) => (i as { text: string }).text);
  emit({ event: "thread.split_failed", bot: "kami", title: "릴리스", message: "230080", stage: "create", error: "gateway refused" } as unknown as BridgeEvent);
  emit({ event: "thread.split_failed", bot: "kami", title: "노트", message: "230080", stage: "send", error: "no such folder chat", thread: "th9" } as unknown as BridgeEvent);
  await settle();
  expect(said().some((l) => l.includes("릴리스") && l.includes("gateway refused"))).toBe(true);
  expect(said().some((l) => l.includes("노트") && l.includes("no such folder chat") && /task|작업/.test(l))).toBe(true);
});
