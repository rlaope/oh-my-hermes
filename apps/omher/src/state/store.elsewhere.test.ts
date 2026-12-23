import { expect, it } from "vitest";
import { createStore, type BridgeLike } from "./store";
import type { BridgeEvent } from "../lib/protocol";

it("shares foreground reads and rejects superseded replies across change and disconnect", async () => {
  let event!: (ev: BridgeEvent) => void;
  const reads: { params: unknown; resolve: (value: unknown) => void }[] = [];
  const bridge: BridgeLike = {
    connect: async () => {},
    onStatus: () => () => {},
    onAny: (cb) => { event = cb; return () => {}; },
    request: (async (op: string, params: unknown) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list") return { bots: [] };
      if (op === "elsewhere.list") return new Promise<unknown>((resolve) => reads.push({ params, resolve }));
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  await store.actions.init();
  const old = [store.actions.loadElsewhere("kami"), store.actions.loadElsewhere("kami")];
  expect(reads).toHaveLength(1);
  event({ event: "elsewhere.update", bot: "kami", snapshot: "current" });
  expect(reads[1].params).toEqual({ bot: "kami", snapshot: "current" });
  reads[1].resolve({ sessions: [{ id: "new" }] });
  reads[0].resolve({ sessions: [{ id: "old" }] });
  await Promise.all(old);
  expect(store.getState().elsewhere.kami[0].id).toBe("new");
  const late = store.actions.loadElsewhere("kami");
  event({ event: "bot.status", bot: "kami", status: "offline", running: false });
  reads[2].resolve({ sessions: [] });
  await late;
  expect(store.getState().elsewhere.kami[0].id).toBe("new");
  event({ event: "bot.status", bot: "kami", status: "online", running: false });
  event({ event: "bot.restarted", bot: "kami", ok: true });
  expect(reads).toHaveLength(3);
  for (let i = 0; i < 5; i++) event({ event: "elsewhere.update", bot: "kami", snapshot: "recovered" });
  expect(reads).toHaveLength(4);
  expect(reads[3].params).toEqual({ bot: "kami", snapshot: "recovered" });
  reads[3].resolve({ sessions: [{ id: "while-offline" }] });
  await expect.poll(() => store.getState().elsewhere.kami[0].id).toBe("while-offline");
  expect(reads).toHaveLength(4);
});

const settle = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

it.each(["success", "error"])("restart replaces unfinished chat.open and ignores its late %s", async (late) => {
  let event!: (ev: BridgeEvent) => void;
  const reads: { resolve: (value: unknown) => void; reject: (error: unknown) => void }[] = [];
  const opened = (session_id: string) => ({ session_id, messages: [], running: false, model: "m", provider: "p", reasoning: "high" });
  let delay = false;
  const bridge: BridgeLike = {
    connect: async () => {},
    onStatus: () => () => {},
    onAny: (cb) => { event = cb; return () => {}; },
    request: (async (op: string) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list") return { bots: [{ name: "kami", display_name: "Kami", status: "online", running: false }] };
      if (op === "chat.open") return delay ? new Promise<unknown>((resolve, reject) => reads.push({ resolve, reject })) : opened("initial");
      if (op === "thread.list") return { threads: [] };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  await store.actions.init();
  expect(store.getState().chats.kami.sessionId).toBe("initial");
  delay = true;
  event({ event: "bot.restarted", bot: "kami", ok: true });
  expect(reads).toHaveLength(1);
  if (late === "error") event({ event: "bot.status", bot: "kami", status: "offline", running: false });
  event({ event: "bot.status", bot: "kami", status: "online", running: false });
  event({ event: "bot.restarted", bot: "kami", ok: true });
  reads[1]?.resolve(opened("replacement"));
  await settle();
  if (late === "success") reads[0].resolve(opened("obsolete"));
  else reads[0].reject({ code: "lost", message: "old gateway" });
  await settle();
  expect(reads).toHaveLength(2);
  expect(store.getState().chats.kami.sessionId).toBe("replacement");
  expect(store.getState().chats.kami.openError).toBeNull();
});
