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

  it("leaves out what the bot already got, unless it was changed", async () => {
    const h = await open();
    h.emit(ask);
    h.emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "timeout", got: { q0: "Users (Recommended)", q1: "all" } });
    h.emit({ event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent);
    h.store.actions.draftClarify("srq-1", { picks, done: [] }, "kami");
    await h.store.actions.answerLate("srq-1", "kami");
    expect(h.sent).toEqual(["My answers to your questions:\n- Anything to leave out?\n  → the beta"]);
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
  const to = { bot: "kami", request_id: "srq-1" };
  /** The bridge's side of clarify.save, as in op_clarify_save. */
  const keeper = () => {
    const at: Record<string, { answer: string | null; rev: number }> = {};
    const of = (q: string) => (at[q] ??= { answer: null, rev: 0 });
    const answer = (op: string, p: Record<string, unknown>) => {
      if (op !== "clarify.save") return {};
      const it = of(p.question_id as string);
      if (p.rev !== it.rev) return { saved: false, ...it };
      Object.assign(it, { answer: p.answer, rev: it.rev + 1 });
      return { saved: true, rev: it.rev };
    };
    return { of, answer };
  };

  it("are handed to the bridge a moment after a change, only what changed, and not once Submit is out", async () => {
    const { store, emit, calls } = await open(keeper().answer);
    emit({ ...ASK, ...saves } as BridgeEvent);
    const draft = (picks: Record<string, { chosen: string[]; other: string }>) => store.actions.draftClarify("srq-1", { picks, done: [] }, "kami");
    draft({ q0: pick(["Users"]) });
    for (const other of ["t", "th", "the beta"]) draft({ q0: pick(["Users"]), q1: pick([], other) });
    expect(calls).toEqual([]);
    await vi.advanceTimersByTimeAsync(500);
    expect(calls).toEqual([
      { op: "clarify.save", params: { ...to, question_id: "q0", answer: "Users", rev: 0 } },
      { op: "clarify.save", params: { ...to, question_id: "q1", answer: "the beta", rev: 0 } },
    ]);
    draft({ q0: pick([]), q1: pick([], "the beta") });
    await vi.advanceTimersByTimeAsync(500);
    expect(calls.slice(2)).toEqual([{ op: "clarify.save", params: { ...to, question_id: "q0", answer: null, rev: 1 } }]);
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

  it("come back when the chat is read again; one that did not get through stays, says so, and is not sent by itself", async () => {
    let up = true;
    const k = keeper();
    const { store, emit, calls, card } = await open((op, p) => {
      if (!up) throw new Error("the link is down");
      return k.answer(op, p);
    });
    const again = { ...ASK, ...saves, answers: { q0: "Users", q1: "the beta" }, revs: { q0: 1, q1: 1 } } as BridgeEvent;
    Object.assign(k.of("q0"), { answer: "Users", rev: 1 });
    emit(again); // a fresh page
    expect(card().until).toBe(T0 + 90_000);
    expect(card().draft).toEqual({ picks: { q0: pick(["Users"]), q1: pick([], "the beta") }, done: ["q0", "q1"] });
    up = false;
    store.actions.draftClarify("srq-1", { picks: { ...card().draft!.picks, q0: pick(["Team"]) }, done: [] }, "kami");
    await vi.advanceTimersByTimeAsync(500);
    expect(card().unsaved).toEqual(["q0"]);
    up = true;
    emit(again);
    await vi.advanceTimersByTimeAsync(500);
    expect(card().draft!.picks).toEqual({ q0: pick(["Team"]), q1: pick([], "the beta") });
    expect([card().unsaved, calls.length]).toEqual([["q0"], 1]);
    // the next change there goes, on top of what the bridge has
    store.actions.draftClarify("srq-1", { picks: { ...card().draft!.picks, q0: pick([]) }, done: [] }, "kami");
    await vi.advanceTimersByTimeAsync(500);
    expect(calls[1].params).toMatchObject({ question_id: "q0", answer: null, rev: 1 });
    expect(card().unsaved).toEqual([]);
  });

  it("changed on another page are shown here, a taken-back one too, whether this page was told or slept", async () => {
    const k = keeper();
    const { store, emit, calls, card } = await open(k.answer);
    emit({ ...ASK, ...saves } as BridgeEvent);
    const draft = (picks: Record<string, { chosen: string[]; other: string }>) => store.actions.draftClarify("srq-1", { picks: { ...card().draft?.picks, ...picks }, done: [] }, "kami");
    draft({ q0: pick(["Users"]) });
    draft({ q1: pick([], "the beta") });
    await vi.advanceTimersByTimeAsync(500);
    emit({ event: "clarify.saved", ...to, question_id: "q0", answer: "Team", rev: 2 });
    emit({ event: "clarify.saved", ...to, question_id: "q0", answer: "Users", rev: 1 }); // its own, late
    expect(card().draft!.picks.q0).toEqual(pick(["Team"]));
    // the page sleeps; the other one takes q1 back
    emit({ ...ASK, ...saves, answers: { q0: "Team" }, revs: { q0: 2, q1: 2 } } as BridgeEvent);
    expect(card().draft!.picks).toEqual({ q0: pick(["Team"]), q1: pick([]) });
    await vi.advanceTimersByTimeAsync(500);
    expect(calls).toHaveLength(2);
    // a change made on an old view is refused, and the newer pick is shown
    Object.assign(k.of("q0"), { answer: "Users", rev: 5 });
    draft({ q0: pick([]) });
    await vi.advanceTimersByTimeAsync(500);
    expect(card().draft!.picks.q0).toEqual(pick(["Users"]));
    expect(card().kept!.q0).toEqual({ answer: "Users", rev: 5 });
  });

  it("changed again while a save is out: the last one gets there, and nothing jumps back", async () => {
    const k = keeper();
    let let1 = () => {};
    const { store, emit, calls, card } = await open((op, p) => (calls.length === 1 ? new Promise((r) => (let1 = () => r(k.answer(op, p)))) : k.answer(op, p)));
    emit({ ...ASK, ...saves } as BridgeEvent);
    for (const c of ["Users", "Team"]) {
      store.actions.draftClarify("srq-1", { picks: { q0: pick([c]) }, done: [] }, "kami");
      await vi.advanceTimersByTimeAsync(500);
    }
    expect(calls).toHaveLength(1);
    let1();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls.map((c) => [c.params.answer, c.params.rev])).toEqual([["Users", 0], ["Team", 1]]);
    expect([card().draft!.picks.q0, k.of("q0").answer]).toEqual([pick(["Team"]), "Team"]);
  });

  it("stay, marked as not saved, when the bridge has forgotten them", async () => {
    const { store, emit, calls, card } = await open(keeper().answer);
    emit({ ...ASK, ...saves } as BridgeEvent);
    store.actions.draftClarify("srq-1", { picks: { q0: pick(["Users"]) }, done: [] }, "kami");
    await vi.advanceTimersByTimeAsync(500);
    expect(card().kept!.q0).toEqual({ answer: "Users", rev: 1 });
    emit({ ...ASK, ...saves, revs: {} } as BridgeEvent); // the bridge started again
    expect(card().draft!.picks.q0).toEqual(pick(["Users"]));
    expect([card().unsaved, card().kept!.q0]).toEqual([["q0"], { answer: null, rev: 0 }]);
    await vi.advanceTimersByTimeAsync(500);
    expect(calls).toHaveLength(1);
    store.actions.draftClarify("srq-1", { picks: { q0: pick(["Team"]) }, done: [] }, "kami");
    await vi.advanceTimersByTimeAsync(500);
    expect(calls[1].params).toMatchObject({ answer: "Team", rev: 0 });
    // one taken back before has nothing to mark
    store.actions.draftClarify("srq-1", { picks: { q0: pick([]) }, done: [] }, "kami");
    await vi.advanceTimersByTimeAsync(500);
    emit({ ...ASK, ...saves, revs: {} } as BridgeEvent);
    expect(card().unsaved).toEqual([]);
  });

  it("a field that is left saves its text and keeps what else changed since", async () => {
    const { store, emit, calls, card } = await open(keeper().answer);
    emit({ ...ASK, ...saves } as BridgeEvent);
    store.actions.draftClarify("srq-1", { picks: { q1: pick([], "the beta") }, done: ["q0"], typing: "q1" }, "kami");
    store.actions.leaveClarify("srq-1", "q0", "kami"); // another field
    expect(card().draft!.typing).toBe("q1");
    store.actions.leaveClarify("srq-1", "q1", "kami");
    expect(card().draft).toEqual({ picks: { q1: pick([], "the beta") }, done: ["q0"], typing: undefined });
    await vi.advanceTimersByTimeAsync(500);
    expect(calls.map((c) => c.params.answer)).toEqual(["the beta"]);
  });

  it("typed on an older view never replace a newer answer: the text stays, not saved, until it is changed again", async () => {
    const k = keeper();
    const { store, emit, calls, card } = await open(k.answer);
    emit({ ...ASK, ...saves } as BridgeEvent);
    const type = (other: string) => store.actions.draftClarify("srq-1", { picks: { ...card().draft?.picks, q1: pick([], other) }, done: [], typing: "q1" }, "kami");
    type("old words");
    Object.assign(k.of("q1"), { answer: "newer words", rev: 1 });
    emit({ event: "clarify.saved", ...to, question_id: "q1", answer: "newer words", rev: 1 });
    type("old words, and more"); // begun before the other answer
    store.actions.leaveClarify("srq-1", "q1", "kami");
    await vi.advanceTimersByTimeAsync(500);
    expect(calls.map((c) => [c.params.answer, c.params.rev])).toEqual([["old words, and more", 0]]);
    expect(k.of("q1").answer).toBe("newer words");
    expect([card().draft!.picks.q1.other, card().unsaved, card().kept!.q1.answer]).toEqual(["old words, and more", ["q1"], "newer words"]);
    type("my last word"); // begun with the other answer in view
    store.actions.leaveClarify("srq-1", "q1", "kami");
    await vi.advanceTimersByTimeAsync(500);
    expect([k.of("q1").answer, card().unsaved]).toEqual(["my last word", []]);
  });

  it("just made give way to a newer one that comes before they are saved", async () => {
    const k = keeper();
    const { store, emit, card } = await open(k.answer);
    emit({ ...ASK, ...saves } as BridgeEvent);
    store.actions.draftClarify("srq-1", { picks: { q0: pick(["Users"]) }, done: [] }, "kami");
    Object.assign(k.of("q0"), { answer: "Team", rev: 1 });
    emit({ event: "clarify.saved", ...to, question_id: "q0", answer: "Team", rev: 1 });
    await vi.advanceTimersByTimeAsync(500);
    expect([k.of("q0").answer, card().draft!.picks.q0]).toEqual(["Team", pick(["Team"])]);
  });

  it("of a field that is only drawn again are not sent; of one the person left they are", async () => {
    const { store, emit, calls, card } = await open(keeper().answer);
    emit({ ...ASK, ...saves } as BridgeEvent);
    const type = (other: string) => store.actions.draftClarify("srq-1", { picks: { q1: pick([], other) }, done: [], typing: "q1" }, "kami");
    type("the beta");
    store.actions.clarifyFieldGone("srq-1", "q1", "kami", true);
    store.actions.clarifyFieldGone("srq-1", "q1", "kami", false);
    await vi.advanceTimersByTimeAsync(2000);
    expect([calls, card().unsaved, card().draft!.typing]).toEqual([[], ["q1"], undefined]);
    type("the beta notes");
    store.actions.clarifyFieldGone("srq-1", "q1", "kami", true);
    await vi.advanceTimersByTimeAsync(2000);
    expect(calls.map((c) => c.params.answer)).toEqual(["the beta notes"]);
  });

  it("typed text is saved only once the person left its field", async () => {
    const { store, emit, calls, card } = await open(keeper().answer);
    emit({ ...ASK, ...saves } as BridgeEvent);
    const typed = (other: string, typing?: string) => store.actions.draftClarify("srq-1", { picks: { q1: pick([], other) }, done: [], typing }, "kami");
    typed("the b", "q1");
    await vi.advanceTimersByTimeAsync(5000);
    emit({ ...ASK, ...saves } as BridgeEvent); // another page opened the chat
    expect([calls, card().draft!.picks.q1.other]).toEqual([[], "the b"]);
    typed("the beta", "q1");
    typed("the beta");
    await vi.advanceTimersByTimeAsync(500);
    expect(calls.map((c) => c.params.answer)).toEqual(["the beta"]);
  });

  it("of a single question use its own id at the bridge", async () => {
    const { store, emit, calls, card } = await open();
    emit({ event: "clarify.request", bot: "kami", request_id: "srq-1", question: "Sections?", choices: ["Fixes", "Thanks"], multi_select: true, qid: "q0", saves: "timeout", answers: { q0: '["Fixes"]' } });
    expect(card().draft!.picks).toEqual({ q: pick(["Fixes"]) });
    store.actions.draftClarify("srq-1", { picks: { q: pick(["Fixes", "Thanks"]) }, done: [] }, "kami");
    await vi.advanceTimersByTimeAsync(500);
    expect(calls[0].params).toMatchObject({ question_id: "q0", answer: '["Fixes","Thanks"]' });
  });
});
