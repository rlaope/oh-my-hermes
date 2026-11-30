// "Send this to <thread>?" (#3280): the card's Send there must reach a thread that is only in the sidebar list, one
// never opened in this run (an idle thread after omher started again). The bridge sends only to a thread connected in
// this run and refused the card's chat.send with `not_found: no such folder chat`, so nothing moved. The card now opens
// the thread first (thread.open, as a click on the row does) and sends once that open landed; an open that fails sends
// nothing and says so on the card, whose button stays for another try.
import { expect, it } from "vitest";
import { createStore, type BridgeLike } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { threadKey } from "../threads/types";

const TH = "th-og";
const tick = () => new Promise((r) => setTimeout(r, 0));
const ticks = async (n = 10) => {
  for (let i = 0; i < n; i++) await tick();
};

function fixture(opts: { openFails?: number } = {}) {
  const calls: { op: string; params: any }[] = [];
  let anyH: ((e: BridgeEvent) => void) | null = null;
  let openFails = opts.openFails ?? 0;
  // the bridge's rule: chat.send to a thread goes only to one connected in this run (thread.open)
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
          return { session_id: "s-kami", messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "high" };
        case "thread.list":
          return { threads: [{ thread: TH, title: "OG 502", cwd: "/w", started_at: 1, running: false, needs: false, message_count: 2, last: 1 }] };
        case "thread.open":
          await new Promise((r) => setTimeout(r, 15));
          if (openFails > 0) {
            openFails -= 1;
            throw { code: "failed", message: "gateway timeout" };
          }
          connected.add(params.thread);
          return { thread: params.thread, session_id: params.thread, title: "OG 502", cwd: "/w", running: false, messages: [{ id: "m1", role: "user", text: "502 again", ts: 1 }, { id: "m2", role: "assistant", text: "looking", ts: 2 }] };
        case "chat.send":
          if (params.session && !connected.has(params.session)) throw { code: "not_found", message: "no such folder chat" };
          return { input_id: "i" };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  return {
    store,
    emit: (e: unknown) => anyH!(e as BridgeEvent),
    ops: () => calls.filter((c) => c.op === "thread.open" || (c.op === "chat.send" && c.params.session === TH)).map((c) => c.op),
    threadSends: () => calls.filter((c) => c.op === "chat.send" && c.params.session === TH).map((c) => c.params),
  };
}

const TEXT = "keep-alive resets pile up from 14:31";

/** Kami's main chat read, the thread only listed; the person said TEXT and the bot answered with a route block. */
async function routeCard(opts: { openFails?: number; open?: boolean } = {}) {
  const f = fixture(opts);
  await f.store.actions.init();
  await ticks();
  expect(f.store.getState().threads.kami?.map((r) => r.thread)).toEqual([TH]);
  if (opts.open) await f.store.actions.openThread("kami", TH);
  f.store.dispatch({ type: "local.user", bot: "kami", id: "local-u", text: TEXT, now: Date.now() });
  f.emit({ event: "thread.route", bot: "kami", thread: TH, title: "OG 502", message: "a1" });
  const card = () => f.store.getState().chats.kami.items.find((i) => i.kind === "threadRoute") as any;
  expect(card()).toBeTruthy();
  return { f, card };
}
const users = (f: ReturnType<typeof fixture>) =>
  (f.store.getState().chats[threadKey("kami", TH)]?.items ?? []).filter((i) => i.kind === "user").map((i) => (i as { text: string }).text);

it("Send there to a thread only in the list opens it first, then sends once", async () => {
  const { f, card } = await routeCard();
  expect(f.store.getState().chats[threadKey("kami", TH)]?.loaded).toBeFalsy();
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.ops()).toEqual(["thread.open", "chat.send"]);
  expect(f.threadSends()).toEqual([{ bot: "kami", session: TH, text: TEXT }]);
  expect(card().done).toBe("sent");
  expect(card().error).toBeFalsy();
  // the thread holds its history and the moved message once
  expect(users(f)).toEqual(["502 again", TEXT]);
});

it("a thread already open is not opened again: one chat.send", async () => {
  const { f, card } = await routeCard({ open: true });
  expect(f.ops()).toEqual(["thread.open"]);
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.ops()).toEqual(["thread.open", "chat.send"]);
  expect(card().done).toBe("sent");
  expect(users(f)).toEqual(["502 again", TEXT]);
});

it("an open that fails sends nothing and says so on the card; pressing again opens and sends", async () => {
  const { f, card } = await routeCard({ openFails: 1 });
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.ops()).toEqual(["thread.open"]);
  expect(card().done).toBeUndefined();
  expect(card().openError).toBe("gateway timeout");
  expect(users(f).filter((t) => t === TEXT)).toEqual([]);
  // the button is still there: the second press opens again and sends
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.ops()).toEqual(["thread.open", "thread.open", "chat.send"]);
  expect(card().done).toBe("sent");
  expect(card().openError).toBeFalsy();
  expect(users(f)).toEqual(["502 again", TEXT]);
});

it("pressing Send there several times while it opens sends once", async () => {
  const { f, card } = await routeCard();
  const id = card().id;
  await Promise.all([f.store.actions.answerRoute("kami", id, "send"), f.store.actions.answerRoute("kami", id, "send"), f.store.actions.answerRoute("kami", id, "send")]);
  await f.store.actions.answerRoute("kami", id, "send");
  expect(f.ops()).toEqual(["thread.open", "chat.send"]);
  expect(card().done).toBe("sent");
  expect(users(f).filter((t) => t === TEXT)).toHaveLength(1);
});
