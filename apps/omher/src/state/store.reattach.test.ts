// A bot's gateway that went away without omher restarting it (`hermes update` pausing it, a crash and relaunch, a
// restart from a terminal) comes back as `bot.restarted`, which the bridge now sends for that too. The open chat
// then reads its history again and drops the error it showed while the gateway was away: the 2026-11-21 run showed
// only the message sent after the update and kept "Kami is not reachable (… Gateway draining: update_paused)".
import { expect, it, vi } from "vitest";
import { CHAT_READ_MS, createStore, selectSidebarBots, selectTimeline, type BridgeLike } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";

const HISTORY = [
  { id: "m1", role: "user", text: "earlier question", ts: 100 },
  { id: "m2", role: "assistant", text: "earlier answer", ts: 101 },
];

function fixture() {
  let event!: (e: BridgeEvent) => void;
  let draining = false;
  let messages = HISTORY;
  let opening: (() => Promise<void>) | null = null;
  const calls: string[] = [];
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h) => {
      event = h;
      return () => {};
    },
    onStatus: () => () => {},
    request: (async (op: string, params: any) => {
      calls.push(`${op}:${params?.bot ?? ""}`);
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
      if (op === "chat.open") {
        if (draining) throw { code: "bot_offline", message: "kami is offline: Gateway draining: update_paused" };
        await opening?.();
        return { session_id: "s-kami", messages, running: false, model: "m", provider: "p", reasoning: "high" };
      }
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "thread.list") return { threads: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  return {
    store,
    calls,
    event: (e: BridgeEvent) => event(e),
    draining: (d: boolean) => {
      draining = d;
    },
    messages: (m: typeof HISTORY) => {
      messages = m;
    },
    /** what every chat.open does before it answers */
    opening: (fn: () => Promise<void>) => {
      opening = fn;
    },
  };
}
const settle = () => new Promise((r) => setTimeout(r, 30));
const texts = (f: ReturnType<typeof fixture>) =>
  selectTimeline(f.store.getState(), "kami").flatMap((i) => (i.kind === "user" || i.kind === "assistant" ? [i.text] : []));

it("a chat first opened while the gateway drained loads its history and drops the error once the bot is back", async () => {
  const f = fixture();
  f.draining(true);
  await f.store.actions.init();
  await settle();
  expect(f.store.getState().chats.kami.openError).toContain("update_paused");
  expect(texts(f)).toEqual([]);
  f.draining(false);
  f.event({ event: "bot.status", bot: "kami", status: "online", running: false } as BridgeEvent);
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  expect(f.store.getState().chats.kami.openError).toBeNull();
  expect(texts(f)).toEqual(["earlier question", "earlier answer"]);
});

it("the old error goes when the bot is back, not only when the slow first read has answered", async () => {
  const f = fixture();
  f.draining(true);
  await f.store.actions.init();
  await settle();
  expect(f.store.getState().chats.kami.openError).toContain("update_paused");
  f.draining(false);
  let answer!: () => void;
  f.opening(() => new Promise((r) => (answer = r)));
  f.event({ event: "bot.status", bot: "kami", status: "online", running: false } as BridgeEvent);
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  // never read: the chat loads, it does not greet as an empty one would
  expect(f.store.getState().chats.kami).toMatchObject({ openError: null, loaded: false });
  answer();
  await settle();
  expect(f.store.getState().chats.kami).toMatchObject({ openError: null, loaded: true });
  expect(texts(f)).toEqual(["earlier question", "earlier answer"]);
});

it("the first read after a start that times out runs once more, and no more than once", async () => {
  for (const failures of [1, 9]) {
    const f = fixture();
    f.draining(true);
    await f.store.actions.init();
    await settle();
    f.draining(false);
    let left = failures;
    f.opening(async () => {
      if (left-- > 0) throw { code: "timeout", message: "the gateway did not answer in time" };
    });
    const before = f.calls.filter((c) => c === "chat.open:kami").length;
    f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
    await settle();
    expect(f.calls.filter((c) => c === "chat.open:kami").length - before).toBe(2);
    expect(f.store.getState().chats.kami.openError).toBe(failures === 1 ? null : "the gateway did not answer in time");
    expect(texts(f)).toEqual(failures === 1 ? ["earlier question", "earlier answer"] : []);
  }
});

it("a read that never answers puts an error back on a chat it took one from, so a click reads it again", async () => {
  vi.useFakeTimers();
  try {
    const wait = (ms = 30) => vi.advanceTimersByTimeAsync(ms);
    const f = fixture();
    void f.store.actions.init();
    await wait();
    expect(texts(f)).toEqual(["earlier question", "earlier answer"]);
    f.draining(true);
    f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
    await wait();
    expect(f.store.getState().chats.kami.openError).toContain("update_paused");
    f.draining(false);
    f.opening(() => new Promise(() => {}));
    f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
    await wait();
    // its messages stay while the read runs
    expect(f.store.getState().chats.kami).toMatchObject({ openError: null, loaded: true });
    await wait(2 * CHAT_READ_MS + 200); // the read and its one retry are both given up
    expect(f.store.getState().chats.kami.openError).toBe("no answer from Hermes");
    expect(texts(f)).toEqual(["earlier question", "earlier answer"]);
    f.opening(async () => {});
    void f.store.actions.selectBot("kami");
    await wait();
    expect(f.store.getState().chats.kami.openError).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it("an open chat re-reads after its gateway came back, with no row twice", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  expect(texts(f)).toEqual(["earlier question", "earlier answer"]);
  f.event({ event: "bot.status", bot: "kami", status: "offline", running: false } as BridgeEvent);
  // what the bot said while omher was not attached is in the history it reads again
  f.messages([...HISTORY, { id: "m3", role: "user", text: "sent from Slack meanwhile", ts: 102 }, { id: "m4", role: "assistant", text: "answered", ts: 103 }]);
  f.event({ event: "bot.status", bot: "kami", status: "online", running: false } as BridgeEvent);
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  expect(texts(f)).toEqual(["earlier question", "earlier answer", "sent from Slack meanwhile", "answered"]);
});

// ---- Windows cold-boot & offline-recovery thread listing ----

function coldBootFixture(opts: {
  bots: { name: string; status: "online" | "offline" }[];
  offlineThreads?: string[];
  threadsByBot?: Record<string, { thread: string; title: string; cwd: string; started_at: number; running: boolean; needs: boolean; message_count: number }[]>;
}) {
  let event!: (e: BridgeEvent) => void;
  let status!: (s: BridgeStatus) => void;
  const botStatuses = new Map(opts.bots.map((b) => [b.name, b.status]));
  const offlineThreads = new Set(opts.offlineThreads ?? []);
  const threadsByBot = opts.threadsByBot ?? {};
  const calls: string[] = [];
  const bridge: BridgeLike = {
    connect: async () => {
      status?.("open");
    },
    onAny: (h) => {
      event = h;
      return () => {};
    },
    onStatus: (h) => {
      status = h;
      return () => {};
    },
    request: (async (op: string, params: any) => {
      calls.push(`${op}:${params?.bot ?? ""}`);
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return {
          bots: opts.bots.map((b) => ({
            name: b.name,
            display_name: b.name,
            is_default: b.name === opts.bots[0]?.name,
            model: "m",
            provider: "p",
            description: "",
            status: botStatuses.get(b.name) ?? "offline",
            running: false,
          })),
        };
      if (op === "chat.open") {
        if (offlineThreads.has(String(params?.bot))) throw { code: "bot_offline", message: "gateway starting" };
        return { session_id: `s-${params.bot}`, messages: [], running: false, model: "m", provider: "p", reasoning: "high" };
      }
      if (op === "thread.list") {
        const b = String(params?.bot ?? "");
        if (offlineThreads.has(b)) throw { code: "bot_offline", message: `${b} is offline` };
        return { threads: threadsByBot[b] ?? [] };
      }
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  // Seed all bots in the sidebar roster before init (as persisted across reboot in localStorage)
  for (const b of opts.bots) store.actions.listBot(b.name, true);
  return {
    store,
    calls,
    event: (e: BridgeEvent) => event(e),
    status: (s: BridgeStatus) => status(s),
    setBotOnline: (bot: string) => {
      offlineThreads.delete(bot);
      botStatuses.set(bot, "online");
    },
  };
}

const ROW = (thread: string, title: string) => ({
  thread,
  title,
  cwd: "/work",
  started_at: 1000,
  running: false,
  needs: false,
  message_count: 2,
});

it("cold boot: thread.list failure with bot_offline recovers automatically on bot.status(online)", async () => {
  const f = coldBootFixture({
    bots: [{ name: "kami", status: "offline" }],
    offlineThreads: ["kami"],
    threadsByBot: { kami: [ROW("th-1", "Survived reboot")] },
  });
  await f.store.actions.init();
  await settle();
  expect(f.store.getState().threads.kami).toBeUndefined();

  f.setBotOnline("kami");
  f.event({ event: "bot.status", bot: "kami", status: "online", running: false } as BridgeEvent);
  await settle();
  expect(f.store.getState().threads.kami?.map((t) => t.thread)).toEqual(["th-1"]);
});

it("cold boot: thread.list failure with bot_offline recovers automatically on bot.restarted(ok=true)", async () => {
  const f = coldBootFixture({
    bots: [{ name: "kami", status: "offline" }],
    offlineThreads: ["kami"],
    threadsByBot: { kami: [ROW("th-r", "After restart")] },
  });
  await f.store.actions.init();
  await settle();
  expect(f.store.getState().threads.kami).toBeUndefined();

  f.setBotOnline("kami");
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  expect(f.store.getState().threads.kami?.map((t) => t.thread)).toEqual(["th-r"]);
});

it("cold boot: bot.status(online) followed immediately by bot.restarted(ok=true) sends only one recovery thread.list", async () => {
  const f = coldBootFixture({
    bots: [{ name: "kami", status: "offline" }],
    offlineThreads: ["kami"],
    threadsByBot: { kami: [ROW("th-dedup", "Recovered once")] },
  });
  await f.store.actions.init();
  await settle();
  expect(f.store.getState().threads.kami).toBeUndefined();

  const before = f.calls.filter((c) => c === "thread.list:kami").length;
  f.setBotOnline("kami");
  f.event({ event: "bot.status", bot: "kami", status: "online", running: false } as BridgeEvent);
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  expect(f.store.getState().threads.kami?.map((t) => t.thread)).toEqual(["th-dedup"]);
  expect(f.calls.filter((c) => c === "thread.list:kami").length - before).toBe(1);
});

it("cold boot multi-bot: every listed sidebar bot loads threads even when bots.list starts offline, and recovers after offline failure", async () => {
  const f = coldBootFixture({
    bots: [
      { name: "kami", status: "offline" },
      { name: "friren", status: "offline" },
      { name: "lin", status: "offline" },
    ],
    // friren succeeds on demand at cold start; lin is temporarily offline until later
    offlineThreads: ["lin"],
    threadsByBot: {
      kami: [ROW("th-k", "Kami thread")],
      friren: [ROW("th-f", "Friren thread")],
      lin: [ROW("th-l", "Lin thread")],
    },
  });
  await f.store.actions.init();
  await settle();
  expect(selectSidebarBots(f.store.getState()).map((b) => b.name)).toEqual(["kami", "friren", "lin"]);
  // Both first (kami) and non-first (friren) loaded their threads on cold boot despite bots.list reporting offline
  expect(f.store.getState().threads.kami?.map((t) => t.thread)).toEqual(["th-k"]);
  expect(f.store.getState().threads.friren?.map((t) => t.thread)).toEqual(["th-f"]);
  expect(f.store.getState().threads.lin).toBeUndefined();

  // When lin later recovers via bots.update (reloadBots), its threads load automatically
  f.setBotOnline("lin");
  f.event({ event: "bots.update", bot: "lin" } as BridgeEvent);
  await settle();
  expect(f.store.getState().threads.lin?.map((t) => t.thread)).toEqual(["th-l"]);
});

it("resync recovers threads for sidebar bots whose initial thread.list failed before reconnect", async () => {
  const f = coldBootFixture({
    bots: [
      { name: "kami", status: "online" },
      { name: "friren", status: "offline" },
    ],
    offlineThreads: ["friren"],
    threadsByBot: {
      kami: [ROW("th-k", "Kami thread")],
      friren: [ROW("th-f", "Friren thread")],
    },
  });
  await f.store.actions.init();
  await settle();
  expect(f.store.getState().threads.friren).toBeUndefined();

  f.setBotOnline("friren");
  f.status("connecting");
  f.status("open"); // triggers resync()
  await settle();
  expect(f.store.getState().threads.friren?.map((t) => t.thread)).toEqual(["th-f"]);
});
