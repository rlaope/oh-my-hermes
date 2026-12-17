// Reply from a thread link in Bot Chat (#3749): uses the thread's own send path, opens a listed
// thread first, reports the observed result, and never touches the main chat.
import { expect, it } from "vitest";
import { createStore, type BridgeLike } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { threadKey } from "../threads/types";

const TH = "th-reply";
const TITLE = "Translate errors";
const TEXT = "also translate the error message";
const tick = () => new Promise((r) => setTimeout(r, 0));
const ticks = async (n = 10) => {
  for (let i = 0; i < n; i++) await tick();
};

function fixture(opts: { openFails?: number; sendFails?: number; running?: boolean } = {}) {
  const calls: { op: string; params: any }[] = [];
  let anyH: ((e: BridgeEvent) => void) | null = null;
  let openFails = opts.openFails ?? 0;
  let sendFails = opts.sendFails ?? 0;
  const connected = new Set<string>();
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h: (e: BridgeEvent) => void) => ((anyH = h), () => {}),
    onStatus: (_h: (s: BridgeStatus) => void) => () => {},
    request: (async (op: string, params: any) => {
      calls.push({ op, params });
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        case "bots.list":
          return { bots: [{ name: "kami", display_name: "Kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false }] };
        case "chat.open":
          return { session_id: "s-kami", messages: [{ id: "m-main", role: "user", text: "main words", ts: 1 }], running: false, lost: [], model: "m", provider: "p", reasoning: "high" };
        case "thread.list":
          return { threads: [{ thread: TH, title: TITLE, cwd: "/w", started_at: 1, running: !!opts.running, needs: false, message_count: 2, last: 1 }] };
        case "thread.open":
          await new Promise((r) => setTimeout(r, 10));
          if (openFails > 0) {
            openFails -= 1;
            throw { code: "failed", message: "gateway timeout" };
          }
          connected.add(params.thread);
          return {
            thread: params.thread,
            session_id: params.thread,
            title: TITLE,
            cwd: "/w",
            running: !!opts.running,
            messages: [{ id: "h1", role: "user", text: "start", ts: 1 }],
            model: "m",
            provider: "p",
            reasoning: "high",
          };
        case "chat.send":
          if (params.session && !connected.has(params.session)) throw { code: "not_found", message: "no such folder chat" };
          if (sendFails > 0) {
            sendFails -= 1;
            throw { code: "failed", message: "send refused" };
          }
          return { input_id: "i1" };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  return {
    store,
    emit: (e: unknown) => anyH!(e as BridgeEvent),
    calls,
    threadSends: () => calls.filter((c) => c.op === "chat.send" && c.params.session === TH).map((c) => c.params),
    mainSends: () => calls.filter((c) => c.op === "chat.send" && !c.params.session).map((c) => c.params),
    threadUsers: () => (store.getState().chats[threadKey("kami", TH)]?.items ?? []).filter((i) => i.kind === "user").map((i) => (i as { text: string }).text),
    mainUsers: () => (store.getState().chats.kami?.items ?? []).filter((i) => i.kind === "user").map((i) => (i as { text: string }).text),
  };
}

it("opens a listed but unconnected thread first, then sends only there and reports sent", async () => {
  const f = fixture();
  await f.store.actions.init();
  await ticks();
  expect(f.store.getState().chats[threadKey("kami", TH)]?.loaded).toBeFalsy();

  const opened = await f.store.actions.peekThread("kami", TH);
  expect(opened).toEqual({ ok: true });
  const result = await f.store.actions.threadSend("kami", TH, TEXT);

  expect(f.calls.filter((c) => c.op === "thread.open" || (c.op === "chat.send" && c.params.session === TH)).map((c) => c.op)).toEqual(["thread.open", "chat.send"]);
  expect(f.threadSends()).toEqual([{ bot: "kami", session: TH, text: TEXT }]);
  expect(f.mainSends()).toEqual([]);
  expect(f.mainUsers()).toEqual(["main words"]);
  expect(f.threadUsers()).toEqual(["start", TEXT]);
  expect(result).toEqual({ status: "sent" });
});

it("reports a queued reply while the thread turn runs and sends nothing yet", async () => {
  const f = fixture({ running: true });
  await f.store.actions.init();
  await ticks();

  await f.store.actions.peekThread("kami", TH);
  const result = await f.store.actions.threadSend("kami", TH, TEXT);

  expect(result).toEqual({ status: "queued" });
  expect(f.threadSends()).toEqual([]);
  const chat = f.store.getState().chats[threadKey("kami", TH)];
  const row = chat?.items.find((i) => i.kind === "user" && i.text === TEXT);
  expect(row && "held" in row && row.held).toBe(true);
  expect(chat?.queue?.length).toBe(1);
});

it("opens first and reports an open failure without sending or adding a user row", async () => {
  const f = fixture({ openFails: 1 });
  await f.store.actions.init();
  await ticks();

  const opened = await f.store.actions.peekThread("kami", TH);
  expect(opened).toEqual({ ok: false, error: "gateway timeout" });
  expect(f.calls.filter((c) => c.op === "thread.open" || c.op === "chat.send").map((c) => c.op)).toEqual(["thread.open"]);
  expect(f.threadSends()).toEqual([]);
  expect(f.mainSends()).toEqual([]);
  expect(f.threadUsers()).toEqual([]);
  expect(f.store.getState().chats[threadKey("kami", TH)]?.openError).toBe("gateway timeout");
});

it("reports a failed send and leaves the failed row in the thread, never sent", async () => {
  const f = fixture({ sendFails: 1 });
  await f.store.actions.init();
  await ticks();

  await f.store.actions.peekThread("kami", TH);
  const result = await f.store.actions.threadSend("kami", TH, TEXT);

  expect(result).toEqual({ status: "failed", error: "send refused" });
  expect(f.threadSends()).toEqual([{ bot: "kami", session: TH, text: TEXT }]);
  expect(f.mainSends()).toEqual([]);
  const row = f.store.getState().chats[threadKey("kami", TH)]?.items.find((i) => i.kind === "user" && i.text === TEXT);
  expect(row && "error" in row && row.error).toBe("send refused");
  expect(row && "readAt" in row ? row.readAt : undefined).toBeUndefined();
});
