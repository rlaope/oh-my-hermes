// A message the person sent from another page or another device shows here too (`chat.said`).
// Each device runs its own bridge, and only the bot's answer reached the ones that did not send: a phone's messages
// left the desktop chat reading as answers with no questions. The bridge now says the person's message once, before
// its turn; these pin how the chat draws it and that a later read never draws it twice.
import { describe, expect, it } from "vitest";
import { createStore, folderKey, initialState, reduce, type Action, type AppState, type BridgeLike, type MessageItem } from "./store";
import type { BridgeEvent, ChatOpenResult } from "../lib/protocol";

const T0 = 1_800_000_000_000;
const INPUT = "5b0c7c1e-7d0a-4c63-9a55-0d3f3f2f9a01";

const said = (over: Partial<Extract<BridgeEvent, { event: "chat.said" }>> = {}): BridgeEvent => ({
  event: "chat.said",
  bot: "kami",
  id: "q-a1",
  input_id: INPUT,
  text: "하나, 둘, 셋. 내 목소리 들려?",
  ...over,
});
const event = (s: AppState, ev: BridgeEvent, now: number) => reduce(s, { type: "event", ev, now } as Action);
const opened = (messages: ChatOpenResult["messages"], running = false): ChatOpenResult => ({
  session_id: "s1",
  messages,
  running,
  model: "m",
  provider: "p",
  reasoning: "high",
});
const start = () => reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened([]), now: T0 - 5000, since: T0 - 6000 });
const rows = (s: AppState, key = "kami") => (s.chats[key]?.items ?? []).map((i) => (i.kind === "user" || i.kind === "assistant" ? `${i.kind}: ${i.text}` : i.kind));
const users = (s: AppState, key = "kami") => (s.chats[key]?.items ?? []).filter((i): i is MessageItem => i.kind === "user");

describe("a message sent from another device", () => {
  it("reads as the person's, above the turn that answers it", () => {
    let s = event(start(), said(), T0);
    s = event(s, { event: "turn.start", bot: "kami" }, T0 + 50);
    s = event(s, { event: "message", bot: "kami", id: "m1", text: "응, 잘 들려." }, T0 + 900);
    s = event(s, { event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent, T0 + 950);
    expect(rows(s)).toEqual(["user: 하나, 둘, 셋. 내 목소리 들려?", "activity", "assistant: 응, 잘 들려."]);
    expect(users(s)[0]).toMatchObject({ id: "q-a1", inputId: INPUT, readAt: T0, saidAt: T0 });
    expect(users(s)[0].waiting).toBeUndefined();
  });

  it("is drawn once however often the bridge says it", () => {
    let s = event(start(), said(), T0);
    s = event(s, said(), T0 + 10);
    // a bridge that attached again names the same admission by its started id
    s = event(s, said({ id: "s-a1" }), T0 + 20);
    expect(users(s)).toHaveLength(1);
  });

  it("is not a second bubble on the page that sent it", () => {
    let s = reduce(start(), { type: "local.user", bot: "kami", id: "local-1", text: "hi", now: T0 });
    s = reduce(s, { type: "send.ok", bot: "kami", id: "local-1", now: T0 + 5, inputId: INPUT });
    s = event(s, said({ text: "hi" }), T0 + 10);
    expect(users(s).map((u) => u.id)).toEqual(["local-1"]);
  });

  it("goes above the work of a turn whose start came first", () => {
    let s = event(start(), { event: "turn.start", bot: "kami" }, T0);
    s = event(s, said({ id: "s-a1" }), T0 + 30);
    expect(rows(s)).toEqual(["user: 하나, 둘, 셋. 내 목소리 들려?", "activity"]);
  });

  it("waits under a running turn, and reads as taken when its own turn starts", () => {
    let s = event(start(), said(), T0);
    s = event(s, { event: "turn.start", bot: "kami" }, T0 + 50);
    s = event(s, said({ id: "q-a2", input_id: "9f1d2a44-0b6e-4f0e-8a51-6f2f6c1f7b02", text: "그리고 하나 더", queued: true }), T0 + 400);
    expect(rows(s)).toEqual(["user: 하나, 둘, 셋. 내 목소리 들려?", "activity", "user: 그리고 하나 더"]);
    expect(users(s)[1]).toMatchObject({ waiting: true });
    expect(users(s)[1].readAt).toBeUndefined();
    s = event(s, { event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent, T0 + 900);
    s = event(s, { event: "turn.start", bot: "kami" }, T0 + 950);
    expect(users(s)[1].waiting).toBeUndefined();
    expect(users(s)[1].readAt).toBe(T0 + 950);
  });

  it("reads under the answer of the turn it waits behind", () => {
    let s = reduce(start(), { type: "local.user", bot: "kami", id: "local-1", text: "first", now: T0 });
    s = event(s, { event: "turn.start", bot: "kami" }, T0 + 50);
    s = event(s, said({ id: "q-a2", text: "second, from the phone", queued: true }), T0 + 400);
    s = event(s, { event: "message", bot: "kami", id: "m1", text: "answer to the first" }, T0 + 900);
    s = event(s, { event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent, T0 + 950);
    expect(rows(s)).toEqual(["user: first", "activity", "assistant: answer to the first", "user: second, from the phone"]);
  });

  it("keeps the place the person pointed the bot at", () => {
    const s = event(start(), said({ reply_to: { target: "slack:C1:171.5", label: "#ops" } }), T0);
    expect(users(s)[0].reply).toEqual({ source: "slack", label: "#ops" });
  });

  it("lands in the thread it was sent to, and counts as nothing unread", () => {
    const s = event(start(), said({ session: "th-1" }), T0);
    expect(users(s)).toHaveLength(0);
    expect(users(s, folderKey("kami", "th-1"))).toHaveLength(1);
    expect(s.unread).toEqual({});
  });

  it("ignores an event without its fields", () => {
    const s0 = start();
    for (const bad of [{ id: 3 }, { input_id: undefined }, { text: "" }, { text: undefined }])
      expect(users(event(s0, said(bad as never), T0))).toHaveLength(0);
  });
});

describe("a read after a message from another device", () => {
  const read = (s: AppState, messages: ChatOpenResult["messages"], since: number, running = false) =>
    reduce(s, { type: "chat.opened", bot: "kami", res: opened(messages, running), now: since + 200, since });

  it("shows it once while Hermes still holds it under the same id", () => {
    const s = read(event(start(), said(), T0), [{ id: "q-a1", role: "user", text: "하나, 둘, 셋. 내 목소리 들려?", ts: T0 / 1000, queued: true }], T0 + 1000);
    expect(users(s).map((u) => u.id)).toEqual(["q-a1"]);
  });

  it("shows it once when its turn started and Hermes names it by the started id", () => {
    const s = read(event(start(), said(), T0), [{ id: "s-a1", role: "user", text: "하나, 둘, 셋. 내 목소리 들려?", ts: T0 / 1000 }], T0 + 1000, true);
    expect(users(s).map((u) => u.id)).toEqual(["s-a1"]);
  });

  it("shows the saved row in its place", () => {
    const history = [
      { id: "41", role: "user" as const, text: "하나, 둘, 셋. 내 목소리 들려?", ts: T0 / 1000 },
      { id: "42", role: "assistant" as const, text: "응, 잘 들려.", ts: T0 / 1000 + 1 },
    ];
    // a read asked for after the message, and one that was already on its way when the message came
    for (const since of [T0 + 5000, T0 - 100]) {
      const s = read(event(start(), said(), T0), history, since);
      expect(users(s).map((u) => u.id)).toEqual(["41"]);
    }
  });

  it("keeps it when the read was asked for before Hermes took the message", () => {
    const s = read(event(start(), said(), T0), [{ id: "40", role: "assistant", text: "이전 답", ts: T0 / 1000 - 60 }], T0 - 100);
    expect(rows(s)).toEqual(["assistant: 이전 답", "user: 하나, 둘, 셋. 내 목소리 들려?"]);
  });

  it("shows it once when the reply names its admission, whatever the two clocks say", () => {
    // the page's clock runs ten minutes ahead of the server's: the rows' times say nothing, the admission does
    const behind = T0 / 1000 - 600;
    const s = read(event(start(), said(), T0), [{ id: "s-a1", role: "user", text: "하나, 둘, 셋. 내 목소리 들려?", ts: behind }], T0 - 100, true);
    expect(users(s).map((u) => u.id)).toEqual(["s-a1"]);
  });

  it("keeps it beside an older message that reads the same", () => {
    const older = [
      { id: "41", role: "user" as const, text: "ok", ts: T0 / 1000 - 30 },
      { id: "42", role: "assistant" as const, text: "done", ts: T0 / 1000 - 20 },
    ];
    let s = reduce(initialState(), { type: "chat.opened", bot: "kami", res: opened(older), now: T0 - 5000, since: T0 - 6000 });
    s = event(s, said({ id: "q-a9", text: "ok" }), T0);
    // a read that was on its way when the second "ok" was sent: it has the first one only
    s = read(s, older, T0 - 100);
    expect(rows(s)).toEqual(["user: ok", "assistant: done", "user: ok"]);
  });

  it("drops it when a later read no longer has it", () => {
    // cancelled on the other device before its turn: Hermes holds nothing and saved nothing
    const s = read(event(start(), said({ queued: true }), T0), [], T0 + 5000);
    expect(users(s)).toHaveLength(0);
  });
});

describe("two reads of one chat at once", () => {
  it("keep a message that came after the first was asked for: the bridge answers both with that one's snapshot", async () => {
    let emit!: (e: BridgeEvent) => void;
    let clock = T0;
    const waiting: ((res: ChatOpenResult) => void)[] = [];
    let hold = false;
    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: (h) => {
        emit = h;
        return () => {};
      },
      onStatus: () => () => {},
      request: (async (op: string) => {
        if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        if (op === "bots.list")
          return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
        if (op === "chat.open") return hold ? new Promise<ChatOpenResult>((res) => waiting.push(res)) : opened([]);
        if (op === "elsewhere.list") return { sessions: [] };
        if (op === "routines.list") return { routines: [] };
        if (op === "automations.list") return { automations: [] };
        if (op === "thread.list") return { threads: [] };
        if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        return {};
      }) as BridgeLike["request"],
    };
    const store = createStore(bridge, { now: () => clock } as never);
    const settle = () => new Promise((r) => setTimeout(r, 30));
    await store.actions.init();
    await settle();
    hold = true;
    const first = store.actions.discardLost("kami"); // a read of the chat, asked for before the message
    await settle();
    clock += 1000;
    emit(said());
    clock += 1000;
    const second = store.actions.discardLost("kami"); // asked for after it, answered with the first one's snapshot
    await settle();
    expect(waiting).toHaveLength(2);
    for (const answer of waiting) answer(opened([]));
    await Promise.all([first, second]);
    expect(users(store.getState()).map((u) => u.text)).toEqual(["하나, 둘, 셋. 내 목소리 들려?"]);
    // a read asked for once both are done no longer counts from the first one's start
    hold = false;
    clock += 1000;
    await store.actions.discardLost("kami");
    expect(users(store.getState())).toHaveLength(0);
  });
});
