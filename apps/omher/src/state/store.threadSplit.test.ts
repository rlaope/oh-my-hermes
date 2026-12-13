// A thread the bot opens from its main chat (bridge `thread.split`, sent once its task is Hermes'):
// - what the person types there before the task's turn starts is held and steered into that turn, never sent ahead
//   of the task (P0-4c);
// - the task reads back as the bot's card (`splitTask`), never the person's bubble with "Read" (P0-3), and the
//   sidebar preview names the bot;
// - a block past the turn's three threads says so in the main chat (`thread.split_failed` stage limit, P1-5).
import { describe, expect, it } from "vitest";
import { createStore, type BridgeLike } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { threadKey } from "../threads/types";
import { rowPreview } from "../threads/ThreadTree";
import { setLang } from "../i18n";

const T0 = 1_800_000_000_000;
const tick = () => new Promise((r) => setTimeout(r, 0));
const TASK = "요청자가 원하는 것: 채팅 전반의 UI 개선안을 도출한다. 코드는 고치지 않는다.";
const ASKED = "이런것들 ui 개선안 도출좀 채팅 전반적으로 봇기능 전부";

function fake() {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h) => ((anyH = h), () => {}),
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      calls.push({ op, params });
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "0", hermes: { home: "/h" } };
        case "bots.list":
          return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
        case "chat.open":
          return { session_id: "s-kami", messages: [], running: false, model: "m", provider: "p", reasoning: "high" };
        case "thread.list":
          return { threads: [] };
        case "thread.open":
          return {
            thread: params.thread,
            session_id: params.thread,
            title: "봇 채팅 UI 개선안 도출",
            cwd: "/w",
            running: false,
            model: "m",
            provider: "p",
            reasoning: "high",
            messages: [
              { id: "1", role: "user", text: "", ts: 100, kind: "split_task", split_task: { task: TASK, asked: ASKED } },
              { id: "2", role: "assistant", text: "먼저 스크린샷을 보고 최신 main을 받습니다.", ts: 101 },
            ],
          };
        case "chat.send":
          return { input_id: "i" };
        case "chat.steer":
          return { status: "queued" };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  return { bridge, emit: (ev: BridgeEvent) => anyH!(ev), ops: (op: string) => calls.filter((c) => c.op === op).map((c) => c.params) };
}

async function started() {
  const f = fake();
  let clock = T0;
  const store = createStore(f.bridge, { now: () => (clock += 10) });
  await store.actions.init();
  await tick();
  return { f, store, a: store.actions };
}

const split = (thread = "th1") =>
  ({ event: "thread.split", bot: "kami", thread, title: "봇 채팅 UI 개선안 도출", message: "77", task: TASK, asked: ASKED }) as unknown as BridgeEvent;

describe("a thread the bot just opened", () => {
  it("holds what the person types before the task's turn starts, then steers it into that turn", async () => {
    const { f, store, a } = await started();
    f.emit(split());
    const key = threadKey("kami", "th1");
    expect(store.getState().chats[key]?.pendingTurn).toBe("split:th1");
    await a.threadSend("kami", "th1", "스크린샷은 shots 폴더에 있어");
    await tick();
    // nothing went to the thread ahead of the task
    expect(f.ops("chat.send").filter((p) => p.session === "th1")).toEqual([]);
    expect(f.ops("chat.steer")).toEqual([]);
    const row = store.getState().chats[key]!.items.find((i) => i.kind === "user");
    expect(row && row.kind === "user" && row.held && row.autoSteer).toBe(true);
    // the task's turn starts: the held message is steered into it
    f.emit({ event: "turn.start", bot: "kami", session: "th1" } as BridgeEvent);
    await tick();
    expect(f.ops("chat.steer")).toEqual([{ bot: "kami", session: "th1", text: "스크린샷은 shots 폴더에 있어" }]);
    expect(f.ops("chat.send").filter((p) => p.session === "th1")).toEqual([]);
  });

  it("does not hold when the task's turn already started before the split event", async () => {
    const { f, store } = await started();
    f.emit({ event: "turn.start", bot: "kami", session: "th2" } as BridgeEvent);
    f.emit(split("th2"));
    expect(store.getState().chats[threadKey("kami", "th2")]?.pendingTurn ?? null).toBeNull();
  });

  it("marks the row as the bot's and reads the task back as the bot's card, never a Read bubble", async () => {
    setLang("ko");
    const { f, store, a } = await started();
    f.emit(split());
    expect(store.getState().threads.kami?.[0]?.split).toBe(true);
    await a.openThread("kami", "th1");
    await tick();
    const items = store.getState().chats[threadKey("kami", "th1")]!.items;
    expect(items.map((i) => i.kind)).toEqual(["splitTask", "assistant"]);
    expect(items[0]).toMatchObject({ kind: "splitTask", task: TASK, asked: ASKED });
    expect(items.some((i) => i.kind === "user")).toBe(false);
    const row = store.getState().threads.kami![0]!;
    // the preview names the bot for its task, and for Hermes' preview of a bot-opened thread
    const onlyTask = { ...store.getState(), chats: { ...store.getState().chats, [threadKey("kami", "th1")]: { ...store.getState().chats[threadKey("kami", "th1")]!, items: [items[0]!] } } };
    expect(rowPreview(onlyTask, "kami", row, T0).text).toBe(`Kami: ${TASK}`);
    const unread = { ...store.getState(), chats: {} };
    expect(rowPreview(unread, "kami", { ...row, preview: "요청자가 원하는 것" }, T0).text).toBe("Kami: 요청자가 원하는 것");
    expect(rowPreview(unread, "kami", { ...row, split: false, preview: "내가 친 말" }, T0).text).toBe("나: 내가 친 말");
    setLang("en");
  });

  it("says in the main chat which block was not opened past the turn's three threads", async () => {
    setLang("ko");
    const { f, store } = await started();
    f.emit({ event: "thread.split_failed", bot: "kami", title: "네 번째 일", message: "77", stage: "limit", error: "" } as unknown as BridgeEvent);
    const lines = store.getState().chats.kami!.items.filter((i) => i.kind === "system").map((i) => (i as { text: string }).text);
    expect(lines).toEqual(["스레드 3개 제한으로 열지 않음: “네 번째 일”"]);
    setLang("en");
  });
});

describe("per-bot Thread mode toggle and inline thread peek", () => {
  it("omits auto_thread when ON (default), sends auto_thread:false on main chat when OFF, and never touches thread sends", async () => {
    const { f, store, a } = await started();
    expect(store.getState().ui.threadModeOff).toEqual([]);
    await a.send("hello on");
    expect(f.ops("chat.send").at(-1)).toEqual({ bot: "kami", text: "hello on" });

    a.setThreadMode("kami", false);
    expect(store.getState().ui.threadModeOff).toEqual(["kami"]);
    await a.send("hello off");
    expect(f.ops("chat.send").at(-1)).toEqual({ bot: "kami", text: "hello off", auto_thread: false });

    // main-chat steer carries auto_thread: false while Thread mode is OFF
    f.emit({ event: "turn.start", bot: "kami" } as BridgeEvent);
    await a.send("steer off");
    await tick();
    expect(f.ops("chat.steer").at(-1)).toEqual({ bot: "kami", text: "steer off", auto_thread: false });
    f.emit({ event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent);

    // sending inside an existing manual/split thread never sets auto_thread
    f.emit(split("th-manual"));
    f.emit({ event: "turn.start", bot: "kami", session: "th-manual" } as BridgeEvent);
    f.emit({ event: "turn.end", bot: "kami", session: "th-manual", outcome: "done" } as BridgeEvent);
    await a.threadSend("kami", "th-manual", "inside thread");
    expect(f.ops("chat.send").at(-1)).toEqual({ bot: "kami", session: "th-manual", text: "inside thread" });

    // turning back ON restores default wire payload
    a.setThreadMode("kami", true);
    expect(store.getState().ui.threadModeOff).toEqual([]);
    await a.send("hello on again");
    expect(f.ops("chat.send").at(-1)).toEqual({ bot: "kami", text: "hello on again" });
  });

  it("peekThread loads a thread's answer into state without switching away from the main chat", async () => {
    const { store, a } = await started();
    expect(store.getState().ui.thread).toBeNull();
    await a.peekThread("kami", "th-peek");
    expect(store.getState().ui.thread).toBeNull();
    const items = store.getState().chats[threadKey("kami", "th-peek")]?.items ?? [];
    expect(items.some((i) => i.kind === "assistant" && i.text.includes("먼저 스크린샷"))).toBe(true);
  });
});
