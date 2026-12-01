// Bridge-owned chat/thread read lifetime (#3281):
// The bridge owns the read's phase budget (attach + RPCs, or peer forward) and coalesces overlapping opens.
// The store trusts the bridge's answer across multi-phase reads (37 s main recovery, 39 s cold thread reattach,
// reclick at 35.1 s) and keeps CHAT_READ_MS strictly as a far-out safety net for a dead link.
import { afterEach, expect, it, vi } from "vitest";
import { CHAT_READ_MS, createStore, TURN_QUIET_MAX_MS, TURN_QUIET_MS, type BridgeLike } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";

const bot = "kami";
const thread = "th1";
const key = `fold:${bot}:${thread}`;
const snap = (model: string, running = false) => ({ session_id: "main", messages: [], running, model });
const threadSnap = (model: string, running = false) => ({ thread, title: "Slow thread", messages: [], running, model, cwd: "/fixture" });

const defer = () => {
  let resolve!: (r: unknown) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<unknown>((ok, err) => {
    resolve = ok;
    reject = err;
  });
  return { promise, resolve, reject };
};

afterEach(() => vi.useRealTimers());

async function setup() {
  let status!: (s: BridgeStatus) => void;
  let event!: (e: BridgeEvent) => void;
  const mains: ReturnType<typeof defer>[] = [];
  const threads: ReturnType<typeof defer>[] = [];
  const sends: Record<string, unknown>[] = [];
  let holdMain = false;
  const bridge: BridgeLike = {
    connect: async () => status("open"),
    onStatus: (fn) => {
      status = fn;
      return () => {};
    },
    onAny: (fn) => {
      event = fn;
      return () => {};
    },
    request: (async (op: string, p: Record<string, unknown>) => {
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "0", hermes: { home: "/fixture" } };
        case "bots.list":
          return { bots: [{ name: bot, display_name: "Kami", model: "initial", is_default: true, status: "online", running: false }] };
        case "chat.open": {
          if (!holdMain) return snap("initial");
          const d = defer();
          mains.push(d);
          return d.promise;
        }
        case "thread.list":
          return { threads: [{ thread, title: "Slow thread", cwd: "/fixture", started_at: 1, running: false, needs: false, message_count: 1 }] };
        case "thread.open": {
          const d = defer();
          threads.push(d);
          return d.promise;
        }
        case "chat.steer":
          return { status: "rejected" };
        case "chat.send":
          sends.push(p);
          return { input_id: "i" };
        case "elsewhere.list":
          return { sessions: [] };
        case "routines.list":
          return { routines: [] };
        case "automations.list":
          return { automations: [] };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  let now = 1_800_000_000_000;
  const { actions: a, getState } = createStore(bridge, { now: () => (now += 10) });
  await a.init();
  await a.loadThreads(bot);
  vi.useFakeTimers();
  return {
    a,
    getState,
    mains,
    threads,
    sends,
    mainChat: () => getState().chats[bot],
    threadChat: () => getState().chats[key],
    mainBusy() {
      holdMain = true;
      event({ event: "turn.start", bot });
    },
    threadBusy() {
      event({ event: "turn.start", bot, session: thread } as BridgeEvent);
    },
  };
}

it("held main-chat follow-up goes out when recovery chat.open takes 37 s (18 s list + 19 s resume)", async () => {
  const f = await setup();
  f.mainBusy();
  await f.a.send("after 37s recovery");
  await vi.advanceTimersByTimeAsync(TURN_QUIET_MS);
  expect(f.mains).toHaveLength(1);
  await vi.advanceTimersByTimeAsync(37_000);
  f.mains[0].resolve(snap("recovered-37s", false));
  await vi.advanceTimersByTimeAsync(0);
  expect(f.mainChat()).toMatchObject({ model: "recovered-37s", openError: null, turn: null });
  expect(f.sends).toEqual([expect.objectContaining({ bot, text: "after 37s recovery" })]);
});

it("cold thread click loads valid history at 39 s instead of claiming Hermes is unreachable at 35 s", async () => {
  const f = await setup();
  const pending = f.a.openThread(bot, thread);
  expect(f.threads).toHaveLength(1);
  await vi.advanceTimersByTimeAsync(35_500);
  expect(f.threadChat()?.openError ?? null).toBeNull();
  await vi.advanceTimersByTimeAsync(3_500);
  f.threads[0].resolve(threadSnap("reattached-39s", false));
  await pending;
  expect(f.threadChat()).toMatchObject({ loaded: true, openError: null, model: "reattached-39s" });
});

it("reclick at 35.1 s does not send a second thread.open while the first is still pending", async () => {
  const f = await setup();
  const first = f.a.openThread(bot, thread);
  expect(f.threads).toHaveLength(1);
  await vi.advanceTimersByTimeAsync(35_100);
  const second = f.a.openThread(bot, thread);
  expect(f.threads).toHaveLength(1);
  await vi.advanceTimersByTimeAsync(3_900);
  f.threads[0].resolve(threadSnap("coalesced-39s", false));
  await Promise.all([first, second]);
  expect(f.threads).toHaveLength(1);
  expect(f.threadChat()).toMatchObject({ loaded: true, openError: null, model: "coalesced-39s" });
});

it("definite bridge timeout at 30 s surfaces immediately and quiet watch recovers on the next read", async () => {
  const f = await setup();
  f.mainBusy();
  await f.a.send("retry after bridge timeout");
  await vi.advanceTimersByTimeAsync(TURN_QUIET_MS);
  expect(f.mains).toHaveLength(1);
  await vi.advanceTimersByTimeAsync(30_000);
  f.mains[0].reject({ code: "timeout", message: "the gateway did not answer in time" });
  await vi.advanceTimersByTimeAsync(TURN_QUIET_MS * 2);
  expect(f.mains).toHaveLength(2);
  f.mains[1].resolve(snap("recovered", false));
  await vi.advanceTimersByTimeAsync(0);
  expect(f.sends).toEqual([expect.objectContaining({ bot, text: "retry after bridge timeout" })]);
  expect(TURN_QUIET_MS + 30_000 + TURN_QUIET_MS * 2).toBeLessThan(TURN_QUIET_MAX_MS * 3);
});

it("store safety net exceeds the bridge's 240 s peer forward budget", () => {
  expect(CHAT_READ_MS).toBeGreaterThan(240_000);
});
