// On `chat.resync` (emitted after the bridge recovers from `session.replay_gap`), loaded main chats, threads,
// and oh-my-her chats re-read their transcripts without duplicating messages or affecting other chats.
import { expect, it } from "vitest";
import { createStore, folderKey, selectTimeline, type BridgeLike } from "./store";
import { threadKey } from "../threads/types";
import type { BridgeEvent } from "../lib/protocol";

function fixture() {
  let event!: (e: BridgeEvent) => void;
  const calls: string[] = [];
  let mainMessages = [
    { id: "m1", role: "user", text: "hi", ts: 100 },
    { id: "m2", role: "assistant", text: "hello", ts: 101 },
  ];
  let threadMessages = [
    { id: "t1", role: "user", text: "thread hi", ts: 200 },
    { id: "t2", role: "assistant", text: "thread hello", ts: 201 },
  ];
  let herMessages = [
    { id: "h1", role: "user", text: "her hi", ts: 300 },
    { id: "h2", role: "assistant", text: "her hello", ts: 301 },
  ];

  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h) => {
      event = h;
      return () => {};
    },
    onStatus: () => () => {},
    request: (async (op: string, params: Record<string, unknown>) => {
      calls.push(`${op}:${String(params?.bot ?? "")}:${String(params?.thread ?? "")}`);
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list") {
        return {
          bots: [
            { name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false },
            { name: "friren", display_name: "Friren", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false },
          ],
        };
      }
      if (op === "chat.open") {
        return { session_id: "s-kami", messages: params.bot === "kami" ? mainMessages : [], running: false, model: "m", provider: "p", reasoning: "high" };
      }
      if (op === "thread.list") {
        return {
          threads: params.bot === "kami"
            ? [{ thread: "th-1", title: "One", cwd: "/repo", started_at: 200, running: false, needs: false, message_count: 2 }]
            : [],
        };
      }
      if (op === "thread.open") {
        return { thread: "th-1", session_id: "th-1", title: "One", cwd: "/repo", messages: threadMessages, running: false, model: "m", provider: "p", reasoning: "high" };
      }
      if (op === "her.open") {
        return { session: "her-1", session_id: "her-1", messages: herMessages, running: false, model: "m", provider: "p", reasoning: "high" };
      }
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };

  const store = createStore(bridge);
  return {
    store,
    calls,
    emit: (e: BridgeEvent) => event(e),
    setMainMessages: (m: typeof mainMessages) => (mainMessages = m),
    setThreadMessages: (m: typeof threadMessages) => (threadMessages = m),
    setHerMessages: (m: typeof herMessages) => (herMessages = m),
  };
}

const settle = () => new Promise((r) => setTimeout(r, 30));
const texts = (f: ReturnType<typeof fixture>, key: string) =>
  selectTimeline(f.store.getState(), key).flatMap((i) => (i.kind === "user" || i.kind === "assistant" ? [i.text] : []));

it("reloads a loaded main chat on chat.resync without duplicating messages or touching other bots", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  f.calls.length = 0;

  f.emit({ event: "message", bot: "kami", id: "m3", text: "missed answer" });
  f.setMainMessages([
    { id: "m1", role: "user", text: "hi", ts: 100 },
    { id: "m2", role: "assistant", text: "hello", ts: 101 },
    { id: "m3", role: "assistant", text: "missed answer", ts: 102 },
  ]);
  f.emit({ event: "chat.resync", bot: "kami" });
  await settle();

  expect(f.calls).toContain("chat.open:kami:");
  expect(f.calls).not.toContain("chat.open:friren:");
  expect(texts(f, "kami")).toEqual(["hi", "hello", "missed answer"]);
});

it("reloads a loaded thread and oh-my-her chat on scoped chat.resync", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  await f.store.actions.openThread("kami", "th-1");
  await f.store.actions.openHer("kami");
  await settle();
  f.calls.length = 0;

  f.setThreadMessages([
    { id: "t1", role: "user", text: "thread hi", ts: 200 },
    { id: "t2", role: "assistant", text: "thread hello", ts: 201 },
    { id: "t3", role: "assistant", text: "thread recovered", ts: 202 },
  ]);
  f.emit({ event: "chat.resync", bot: "kami", session: "th-1" });
  await settle();
  expect(f.calls).toContain("thread.open:kami:th-1");
  expect(texts(f, threadKey("kami", "th-1"))).toEqual(["thread hi", "thread hello", "thread recovered"]);

  f.calls.length = 0;
  f.setHerMessages([
    { id: "h1", role: "user", text: "her hi", ts: 300 },
    { id: "h2", role: "assistant", text: "her hello", ts: 301 },
    { id: "h3", role: "assistant", text: "her recovered", ts: 302 },
  ]);
  f.emit({ event: "chat.resync", bot: "kami", session: "her-1" });
  await settle();
  expect(f.calls).toContain("her.open:kami:");
  expect(texts(f, folderKey("kami", "her-1"))).toEqual(["her hi", "her hello", "her recovered"]);
});

it("schedules a follow-up reload when a second chat.resync arrives while a reload is in flight", async () => {
  let event!: (e: BridgeEvent) => void;
  let openCount = 0;
  let releaseFirst!: () => void;
  const firstPending = new Promise<void>((r) => {
    releaseFirst = r;
  });
  let firstStarted!: () => void;
  const sawFirst = new Promise<void>((r) => {
    firstStarted = r;
  });
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h) => {
      event = h;
      return () => {};
    },
    onStatus: () => () => {},
    request: (async (op: string, params: Record<string, unknown>) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list") {
        return {
          bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }],
        };
      }
      if (op === "chat.open" && params.bot === "kami") {
        openCount += 1;
        if (openCount === 1) {
          return { session_id: "s-kami", messages: [{ id: "m1", role: "user", text: "hi", ts: 100 }], running: false, model: "m", provider: "p", reasoning: "high" };
        }
        if (openCount === 2) {
          firstStarted();
          await firstPending;
          return { session_id: "s-kami", messages: [{ id: "m1", role: "user", text: "hi", ts: 100 }], running: true, model: "m", provider: "p", reasoning: "high" };
        }
        return {
          session_id: "s-kami",
          messages: [
            { id: "m1", role: "user", text: "hi", ts: 100 },
            { id: "m2", role: "assistant", text: "final after second resync", ts: 105 },
          ],
          running: false,
          model: "m",
          provider: "p",
          reasoning: "high",
        };
      }
      if (op === "thread.list") return { threads: [] };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };

  const store = createStore(bridge);
  await store.actions.init();
  await settle();
  expect(openCount).toBe(1);

  event({ event: "chat.resync", bot: "kami" });
  await sawFirst;
  event({ event: "chat.resync", bot: "kami" });
  releaseFirst();
  await settle();

  expect(openCount).toBe(3);
  const items = selectTimeline(store.getState(), "kami").flatMap((i) => (i.kind === "user" || i.kind === "assistant" ? [i.text] : []));
  expect(items).toEqual(["hi", "final after second resync"]);
});
