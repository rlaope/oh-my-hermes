// A bot's question cards in the store: what is sent, and what the card says when Hermes no longer waits.
import { describe, expect, it } from "vitest";
import { createStore, selectAsks, type BridgeLike, type ClarifyItem } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";

const T0 = 1_800_000_000_000;
const ASK: BridgeEvent = {
  event: "clarify.request", bot: "kami", request_id: "srq-1", question: "Who reads it?",
  questions: [{ qid: "q0", question: "Who reads it?", choices: ["Users", "Team"] }, { qid: "q1", question: "Anything to leave out?" }],
};

async function open(answer: (op: string, params: Record<string, unknown>) => unknown = () => ({})) {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h) => ((anyH = h), () => {}),
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      if (op.startsWith("clarify.")) {
        calls.push({ op, params });
        return answer(op, params);
      }
      if (op === "hello") return { bridge: "mock", version: "0", hermes: { home: "/h" } };
      if (op === "bots.list")
        return { bots: [{ name: "kami", display_name: "kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
      if (op === "chat.open") return { session_id: "s", messages: [], running: false, model: "m", provider: "p", reasoning: "high" };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge, { now: () => T0 });
  await store.actions.init();
  const emit = (ev: BridgeEvent) => anyH!(ev);
  emit({ event: "turn.start", bot: "kami" });
  const card = () => store.getState().chats.kami!.items.find((i): i is ClarifyItem => i.kind === "clarify")!;
  return { store, emit, calls, card };
}

describe("a question Hermes no longer waits for", () => {
  it("is never shown as answered, and says so in the person's language", async () => {
    const { store, emit, card } = await open(() => {
      emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "cancelled" });
      throw Object.assign(new Error("This request is no longer pending."), { code: "already_resolved" });
    });
    emit(ASK);
    await store.actions.respondClarify("srq-1", { q0: "Users", q1: null }, "kami");
    expect(card()).toMatchObject({ expired: "cancelled" });
    expect(card().answer).toBeUndefined();
    expect(selectAsks(store.getState())).toEqual([]);
    expect(store.getState().lastError).toBe("this question is no longer open");
  });
});
