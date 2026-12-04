// Review fixes for threads the bot opens (#3355):
// - the task card Hermes had not saved yet (`s-<admission>`) goes once the saved row comes back, never two cards;
// - a card names the exact main-chat message it quotes (`asked_id` / `asked_input`), and with neither it links to
//   nothing: the same words sent twice never move the link to the newer message.
import { describe, expect, it } from "vitest";
import { createStore, type BridgeLike, type SplitTaskItem } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { threadKey } from "../threads/types";
import { askedMessageId } from "../chat/cards/SplitTask";

const tick = () => new Promise((r) => setTimeout(r, 0));
const TASK = "로그에서 502 원인을 찾는다.";
const ASK = "같은 요청을 다시 보냄";

function fake(opens: Record<string, unknown>[], main: Record<string, unknown>[] = []) {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  let sends = 0;
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h) => ((anyH = h), () => {}),
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "0", hermes: { home: "/h" } };
        case "bots.list":
          return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
        case "chat.open":
          return { session_id: "rt-main", messages: main, running: false, model: "m", provider: "p", reasoning: "high" };
        case "thread.list":
          return { threads: [{ thread: "th1", title: "502 원인", cwd: "/w", started_at: 1, running: false, needs: false, message_count: 1, split: true }] };
        case "thread.open": {
          const next = opens.length > 1 ? opens.shift()! : opens[0]!;
          return { thread: params.thread, session_id: params.thread, title: "502 원인", cwd: "/w", model: "m", provider: "p", reasoning: "high", running: false, ...next };
        }
        case "chat.send":
          return { input_id: `in-${++sends}` };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  return { bridge, emit: (ev: BridgeEvent) => anyH!(ev) };
}

async function started(opens: Record<string, unknown>[], main: Record<string, unknown>[] = []) {
  const f = fake(opens, main);
  let clock = 1_800_000_000_000;
  const store = createStore(f.bridge, { now: () => (clock += 10) });
  await store.actions.init();
  await tick();
  await store.actions.selectBot("kami");
  await tick();
  return { f, store, a: store.actions };
}

const card = (id: string, extra: Record<string, unknown> = {}) => ({ id, role: "user", text: "", ts: 100, kind: "split_task", split_task: { task: TASK, ...extra } });

describe("a thread the bot opened, read again", () => {
  it("drops the unsaved task card once the saved row comes back", async () => {
    const { f, store, a } = await started([
      { messages: [card("s-adm1")], running: true },
      { messages: [card("1")], running: true }, // Hermes saved the task's row; its turn still runs
    ]);
    await a.openThread("kami", "th1");
    await tick();
    const key = threadKey("kami", "th1");
    const cards = () => store.getState().chats[key]!.items.filter((i) => i.kind === "splitTask").map((i) => i.id);
    expect(cards()).toEqual(["s-adm1"]);
    f.emit({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent); // every open thread is read again
    await tick();
    await tick();
    expect(cards()).toEqual(["1"]);
  });
});

describe("the main-chat message a task card quotes", () => {
  const twice = [
    { id: "u1", role: "user", text: ASK, ts: 10 },
    { id: "a1", role: "assistant", text: "첫 스레드를 열었어요.", ts: 11 },
    { id: "u2", role: "user", text: ASK, ts: 20 },
    { id: "a2", role: "assistant", text: "둘째 스레드를 열었어요.", ts: 21 },
  ];

  it("keeps the ids the bridge sent and points at that message, not the newest with the same words", async () => {
    const { store, a } = await started([{ messages: [card("1", { asked: ASK, asked_id: "u1", asked_input: "x-1", parent: "main-stored" })] }], twice);
    await a.openThread("kami", "th1");
    await tick();
    const item = store.getState().chats[threadKey("kami", "th1")]!.items[0] as SplitTaskItem;
    expect(item).toMatchObject({ kind: "splitTask", askedId: "u1", askedInput: "x-1", parent: "main-stored" });
    expect(askedMessageId(store.getState(), "kami", item)).toBe("u1");
  });

  it("links to nothing when the bridge named no message, even when the words match one", async () => {
    const { store, a } = await started([{ messages: [card("1", { asked: ASK })] }], twice);
    await a.openThread("kami", "th1");
    await tick();
    const item = store.getState().chats[threadKey("kami", "th1")]!.items[0] as SplitTaskItem;
    expect(askedMessageId(store.getState(), "kami", item)).toBeNull();
  });

  it("finds a message this app sent by its input id before the main chat is read again", async () => {
    const { store, a } = await started([{ messages: [card("1", { asked: ASK, asked_input: "in-1" })] }]);
    await a.send(ASK);
    await tick();
    const sent = store.getState().chats.kami!.items.find((i) => i.kind === "user")!;
    await a.openThread("kami", "th1");
    await tick();
    const item = store.getState().chats[threadKey("kami", "th1")]!.items[0] as SplitTaskItem;
    expect(askedMessageId(store.getState(), "kami", item)).toBe(sent.id);
  });
});
