// A bot's question cards in the store: what is sent, and what the card says when Hermes no longer waits.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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
  const sent: unknown[] = [];
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h) => ((anyH = h), () => {}),
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>) => {
      if (op.startsWith("clarify.")) {
        calls.push({ op, params });
        return answer(op, params);
      }
      if (op === "chat.send") sent.push(params.text);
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
  return { store, emit, calls, sent, card };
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

describe("kept picks the bridge handed over when time ran out", () => {
  it("are the answer, a question left out too, and cannot be sent a second time", async () => {
    const { store, emit, sent, calls, card } = await open();
    emit(ASK);
    store.actions.draftClarify("srq-1", { picks: { q0: { chosen: ["Users"], other: "" } }, done: [] }, "kami");
    emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "resolved", answers: { q0: "Users", q1: null } });
    expect(card()).toMatchObject({ answer: "1 of 2", answers: { q0: "Users", q1: null } });
    expect(card().expired).toBeUndefined();
    expect(selectAsks(store.getState())).toEqual([]);
    await store.actions.answerLate("srq-1", "kami");
    await store.actions.respondClarify("srq-1", { q0: "Users", q1: "x" }, "kami");
    expect([sent, calls]).toEqual([[], []]);
  });

  it("of a single question are its answer", async () => {
    const { emit, card } = await open();
    emit({ event: "clarify.request", bot: "kami", request_id: "srq-1", question: "Which?", choices: ["a", "b"], qid: "q0" } as BridgeEvent);
    emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "resolved", answers: { q0: "b" } });
    expect(card()).toMatchObject({ answer: "b" });
    expect(card().answers).toBeUndefined();
  });
});

describe("an answer after the time ran out", () => {
  const ask = {
    event: "clarify.request", bot: "kami", request_id: "srq-1", question: "Who reads it?",
    questions: [
      { qid: "q0", question: "Who reads it?", choices: ["Users (Recommended)", "Team"] },
      { qid: "q1", question: "Anything to leave out?" },
      { qid: "q2", question: "What is your GitHub token?" },
    ],
  } as BridgeEvent;
  const picks = { q0: { chosen: ["Users (Recommended)"], other: "" }, q1: { chosen: [], other: " the beta " }, q2: { chosen: [], other: "made-up" } };
  const late = async (reason: string, draft = picks) => {
    const h = await open();
    h.emit(ask);
    h.store.actions.draftClarify("srq-1", { picks: draft, done: [] }, "kami");
    await h.store.actions.answerLate("srq-1", "kami"); // still open: that is what Submit is for
    expect(h.sent).toEqual([]);
    h.emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason } as BridgeEvent);
    h.emit({ event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent);
    return h;
  };

  it("goes as one ordinary message with question and answer, never what was typed for a secret", async () => {
    const { store, sent, calls, card } = await late("timeout");
    expect(sent).toEqual([]); // nothing goes by itself
    await Promise.all([store.actions.answerLate("srq-1", "kami"), store.actions.answerLate("srq-1", "kami")]);
    expect(sent).toEqual(["My answers to your questions:\n- Who reads it?\n  → Users\n- Anything to leave out?\n  → the beta"]);
    expect(calls).toEqual([]);
    expect(card()).toMatchObject({ expired: "timeout", late: true });
    expect(card().answer).toBeUndefined();
  });

  it("is not offered with nothing to say, or for a question the bot took back", async () => {
    const none = await late("timeout", { ...picks, q0: { chosen: [], other: "" }, q1: { chosen: [], other: " " } });
    await none.store.actions.answerLate("srq-1", "kami");
    expect(none.sent).toEqual([]);
    expect(none.card().late).toBeUndefined();
    const back = await late("cancelled");
    await back.store.actions.answerLate("srq-1", "kami");
    expect(back.sent).toEqual([]);
  });
});

describe("picks of an open question", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());
  const saves = { saves: "timeout" as const, left_s: 90 };
  const pick = (chosen: string[], other = "") => ({ chosen, other });

  it("are handed to the bridge a moment after a change, only what changed, and not once Submit is out", async () => {
    const { store, emit, calls } = await open();
    emit({ ...ASK, ...saves } as BridgeEvent);
    const draft = (picks: Record<string, { chosen: string[]; other: string }>) => store.actions.draftClarify("srq-1", { picks, done: [] }, "kami");
    draft({ q0: pick(["Users"]) });
    for (const other of ["t", "th", "the beta"]) draft({ q0: pick(["Users"]), q1: pick([], other) });
    expect(calls).toEqual([]);
    vi.advanceTimersByTime(500);
    const to = { bot: "kami", request_id: "srq-1" };
    expect(calls).toEqual([
      { op: "clarify.save", params: { ...to, question_id: "q0", answer: "Users" } },
      { op: "clarify.save", params: { ...to, question_id: "q1", answer: "the beta" } },
    ]);
    draft({ q0: pick([]), q1: pick([], "the beta") });
    vi.advanceTimersByTime(500);
    expect(calls.slice(2)).toEqual([{ op: "clarify.save", params: { ...to, question_id: "q0", answer: null } }]);
    draft({ q0: pick(["Team"]), q1: pick([], "the beta") });
    await store.actions.respondClarify("srq-1", { q0: "Team", q1: "the beta" }, "kami");
    vi.advanceTimersByTime(500);
    expect(calls.slice(3).map((c) => c.op)).toEqual(["clarify.respond"]);
  });

  it("stay in the page for a question that seems to ask for a secret, and where the bridge keeps none", async () => {
    for (const ask of [
      { ...ASK, ...saves, questions: [{ qid: "q0", question: "What is your GitHub token?" }, { qid: "q1", question: "Which repo?" }] },
      ASK,
    ]) {
      const { store, emit, calls } = await open();
      emit(ask as BridgeEvent);
      store.actions.draftClarify("srq-1", { picks: { q0: pick([], "made-up-value") }, done: [] }, "kami");
      vi.advanceTimersByTime(500);
      expect(calls).toEqual([]);
    }
  });

  it("come back when the chat is read again, under what the page already has, which is then saved", async () => {
    const { store, emit, calls, card } = await open();
    const again = { ...ASK, ...saves, answers: { q0: "Users", q1: "the beta" } } as BridgeEvent;
    emit(again); // a fresh page
    expect(card().until).toBe(T0 + 90_000);
    expect(card().draft).toEqual({ picks: { q0: pick(["Users"]), q1: pick([], "the beta") }, done: ["q0", "q1"] });
    store.actions.draftClarify("srq-1", { picks: { ...card().draft!.picks, q0: pick(["Team"]) }, done: [] }, "kami");
    emit(again); // the link was gone before that change was saved
    expect(card().draft!.picks).toEqual({ q0: pick(["Team"]), q1: pick([], "the beta") });
    vi.advanceTimersByTime(500);
    expect(calls).toEqual([{ op: "clarify.save", params: { bot: "kami", request_id: "srq-1", question_id: "q0", answer: "Team" } }]);
  });

  it("of a single question use its own id at the bridge", async () => {
    const { store, emit, calls, card } = await open();
    emit({ event: "clarify.request", bot: "kami", request_id: "srq-1", question: "Sections?", choices: ["Fixes", "Thanks"], multi_select: true, qid: "q0", saves: "timeout", answers: { q0: '["Fixes"]' } });
    expect(card().draft!.picks).toEqual({ q: pick(["Fixes"]) });
    store.actions.draftClarify("srq-1", { picks: { q: pick(["Fixes", "Thanks"]) }, done: [] }, "kami");
    vi.advanceTimersByTime(500);
    expect(calls[0].params).toMatchObject({ question_id: "q0", answer: '["Fixes","Thanks"]' });
  });
});
