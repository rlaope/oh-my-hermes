// A streamed answer must show once after the chat is read again.
// Hermes ends a streamed local turn with `text: null`, so the bridge sends no `message`; the app keeps the streamed
// text as `${turn.id}-a` at turn.end. A later chat.open returns the saved row under its own id, and the local copy
// used to stay when its ts (the client clock at turn.end) was >= the last saved row's ts: the answer drew twice.
import { expect, it } from "vitest";
import { createStore, selectTimeline, type BridgeLike } from "./store";
import type { BridgeEvent } from "../lib/protocol";

function fixture() {
  let event!: (e: BridgeEvent) => void;
  let messages: { id: string; role: string; text: string; ts: number }[] = [{ id: "u1", role: "user", text: "왜 두 번 나와", ts: 1000 }];
  let clock = 1000_500;
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h) => {
      event = h;
      return () => {};
    },
    onStatus: () => () => {},
    request: (async (op: string) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
      if (op === "chat.open") return { session_id: "s-kami", messages, running: false, model: "m", provider: "p", reasoning: "high" };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "thread.list") return { threads: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge, { now: () => clock } as never);
  return {
    store,
    event: (e: BridgeEvent) => event(e),
    setMessages: (m: typeof messages) => (messages = m),
    tick: (ms: number) => (clock += ms),
  };
}
const settle = () => new Promise((r) => setTimeout(r, 30));
const answers = (f: ReturnType<typeof fixture>) =>
  selectTimeline(f.store.getState(), "kami").flatMap((i) => (i.kind === "assistant" ? [`${i.id}: ${i.text}`] : []));
const ANSWER = "화면이 그렇게 깨지면 답을 믿고 읽기 어렵습니다.";

async function streamedTurn(f: ReturnType<typeof fixture>) {
  await f.store.actions.init();
  await settle();
  f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.tick(9000);
  f.event({ event: "delta", bot: "kami", text: ANSWER } as BridgeEvent);
  // Hermes saved the row a moment before the turn ended (row ts 1009.124, turn.end seen at 1009.6)
  f.tick(100);
  f.event({ event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent);
  f.setMessages([
    { id: "u1", role: "user", text: "왜 두 번 나와", ts: 1000 },
    { id: "260033", role: "assistant", text: ANSWER, ts: 1009.124 },
  ]);
}

it("a streamed answer shows once after the chat is read again", async () => {
  const f = fixture();
  await streamedTurn(f);
  expect(answers(f)).toEqual([expect.stringMatching(/-a: /)]);
  // anything that reads the chat again: a gateway restart notice, a reconnect, a thread switch
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  expect(answers(f)).toEqual([`260033: ${ANSWER}`]);
});

it("it stays once when a newer saved row arrives (the person's next message)", async () => {
  const f = fixture();
  await streamedTurn(f);
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  const first = answers(f).length;
  f.setMessages([
    { id: "u1", role: "user", text: "왜 두 번 나와", ts: 1000 },
    { id: "260033", role: "assistant", text: ANSWER, ts: 1009.124 },
    { id: "260041", role: "user", text: "다음 말", ts: 1040 },
  ]);
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  expect([first, answers(f).length]).toEqual([1, 1]);
});

it("a streamed answer the history does not have yet stays (nothing is lost before Hermes saves it)", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  f.event({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.tick(9000);
  f.event({ event: "delta", bot: "kami", text: ANSWER } as BridgeEvent);
  f.tick(100);
  f.event({ event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent);
  f.event({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await settle();
  expect(answers(f)).toEqual([expect.stringMatching(/-a: /)]);
});
