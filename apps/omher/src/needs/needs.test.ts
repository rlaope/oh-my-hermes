// Needs-you panel and chat card share one answer state: the store's clarify item. One send per ask, whichever place
// answers and however often; a withdrawn ask sends nothing; several questions step one line at a time.
import { describe, expect, it } from "vitest";
import { createStore, type BridgeLike } from "../state/store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { ANSWERED_MAX, answerLine, changeLine, EMPTY_DRAFT, openLine, questionsOf, recommendedAt, selectAnswered, selectNeeds, stepAnswers } from "./asks";
import { threadKey } from "../threads/types";

const T0 = 1_800_000_000_000;

function fake() {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];
  let release: (() => void) | null = null;
  let hold = false;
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
          return { bots: [{ name: "kami", display_name: "Kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false }] };
        case "chat.open":
          return { session_id: "s-kami", messages: [], running: false, model: "m", provider: "p", reasoning: "high" };
        case "elsewhere.list":
          return { sessions: [] };
        case "routines.list":
          return { routines: [] };
        case "thread.list":
          return { threads: [] };
        case "models.options":
          return { providers: [], current: { model: "m", provider: "p", reasoning: "high" }, reasoning_levels: [] };
        case "clarify.respond":
          if (hold) await new Promise<void>((r) => (release = r));
          return {};
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  return {
    bridge,
    emit: (ev: BridgeEvent) => anyH!(ev),
    responds: () => calls.filter((c) => c.op === "clarify.respond").map((c) => c.params),
    hold: () => (hold = true),
    release: () => release?.(),
  };
}

const INTERVIEW = [
  { qid: "q1", question: "Who is it for?", choices: ["Users", "Developers"] },
  { qid: "q2", question: "Which sections?", choices: ["Highlights", "Fixes"], multi_select: true },
  { qid: "q3", question: "Anything to leave out?" },
];

async function started() {
  const f = fake();
  const store = createStore(f.bridge, { now: () => T0 });
  await store.actions.init();
  f.emit({ event: "turn.start", bot: "kami" } as BridgeEvent);
  f.emit({ event: "delta", bot: "kami", text: "I can deploy now.\nStaging is safer." } as BridgeEvent);
  f.emit({ event: "tool.start", bot: "kami", tool_id: "t1", name: "clarify", detail: "" } as BridgeEvent);
  f.emit({ event: "clarify.request", bot: "kami", request_id: "c1", question: "Which environment?", choices: ["staging", "production"] } as BridgeEvent);
  const item = () => store.getState().chats.kami.items.find((i) => i.kind === "clarify" && i.request_id === "c1");
  return { f, store, item };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

describe("Needs-you panel answer state", () => {
  it("lists the bot's open question with the words before it; answering from the panel folds the chat card", async () => {
    const { f, store, item } = await started();
    const needs = selectNeeds(store.getState(), "kami");
    expect(needs.map((n) => [n.key, n.item.request_id, n.note])).toEqual([["kami", "c1", "I can deploy now.\nStaging is safer."]]);
    // the panel answers through the same store call the card uses
    await store.actions.respondClarify("c1", "staging", needs[0].key);
    expect(f.responds()).toEqual([{ bot: "kami", request_id: "c1", answer: "staging" }]);
    expect(item()).toMatchObject({ answer: "staging" }); // the chat card reads this: it folds
    expect(selectNeeds(store.getState(), "kami")).toEqual([]);
    // the panel keeps it, folded as the chat card folds
    expect(selectAnswered(store.getState(), "kami").map((n) => [n.key, n.item.request_id, n.item.answer])).toEqual([["kami", "c1", "staging"]]);
  });

  it("keeps the newest answered asks of the bot and its threads, at most ANSWERED_MAX, never an open one", async () => {
    const { f, store } = await started();
    expect(selectAnswered(store.getState(), "kami")).toEqual([]);
    await store.actions.respondClarify("c1", "staging", "kami");
    store.dispatch({ type: "threads", bot: "kami", threads: [{ thread: "t1", title: "Release", cwd: "", started_at: 1, running: true, needs: true, message_count: 1 }] } as never);
    const key = threadKey("kami", "t1");
    for (let n = 0; n < ANSWERED_MAX + 2; n++) {
      store.dispatch({ type: "event", ev: { event: "turn.start", bot: key } as BridgeEvent, now: T0 + (n + 1) * 1000 });
      store.dispatch({ type: "event", ev: { event: "clarify.request", bot: key, request_id: `t${n}`, question: `Tag ${n}?`, choices: ["yes", "no"] } as BridgeEvent, now: T0 + (n + 1) * 1000 });
      store.dispatch({ type: "clarify.resolved", bot: key, request_id: `t${n}`, answer: "yes" });
    }
    // one more, still open: it is a need, not an answered row
    store.dispatch({ type: "event", ev: { event: "turn.start", bot: key } as BridgeEvent, now: T0 + 60_000 });
    store.dispatch({ type: "event", ev: { event: "clarify.request", bot: key, request_id: "open", question: "Push?", choices: ["yes", "no"] } as BridgeEvent, now: T0 + 60_000 });
    const answered = selectAnswered(store.getState(), "kami");
    expect(answered).toHaveLength(ANSWERED_MAX);
    expect(ANSWERED_MAX).toBe(10);
    expect(answered.map((n) => n.item.request_id)).toEqual(Array.from({ length: ANSWERED_MAX }, (_, i) => `t${ANSWERED_MAX + 1 - i}`));
    expect(answered[0].thread?.title).toBe("Release");
    expect(selectNeeds(store.getState(), "kami").map((n) => n.item.request_id)).toEqual(["open"]);
    void f;
  });

  it("an answer from the chat card takes the question off the panel", async () => {
    const { store } = await started();
    expect(selectNeeds(store.getState(), "kami")).toHaveLength(1);
    await store.actions.respondClarify("c1", "production", "kami");
    expect(selectNeeds(store.getState(), "kami")).toEqual([]);
  });

  it("mashing, or the panel and the card at once, sends exactly once; both show it sending meanwhile", async () => {
    const { f, store, item } = await started();
    f.hold();
    const a = store.actions.respondClarify("c1", "staging", "kami");
    const b = store.actions.respondClarify("c1", "staging", "kami");
    const c = store.actions.respondClarify("c1", "production", "kami");
    await tick();
    expect(item()).toMatchObject({ sending: true });
    f.release();
    await Promise.all([a, b, c]);
    expect(f.responds()).toEqual([{ bot: "kami", request_id: "c1", answer: "staging" }]);
    expect(item()).toMatchObject({ answer: "staging" });
    expect(item()).not.toHaveProperty("sending");
    // a click that lands after the answer went sends nothing more
    await store.actions.respondClarify("c1", "production", "kami");
    expect(f.responds()).toHaveLength(1);
  });

  it("a withdrawn ask leaves the panel, and a late click sends nothing and says it is no longer open", async () => {
    const { f, store } = await started();
    f.emit({ event: "prompt.expired", bot: "kami", request_id: "c1", reason: "cancelled" } as BridgeEvent);
    expect(selectNeeds(store.getState(), "kami")).toEqual([]);
    await store.actions.respondClarify("c1", "staging", "kami");
    expect(f.responds()).toEqual([]);
    expect(store.getState().lastError).toBe("this question is no longer open");
  });

  it("an ask whose turn ended (interrupted) sends nothing either", async () => {
    const { f, store } = await started();
    f.emit({ event: "turn.end", bot: "kami", outcome: "interrupted" } as BridgeEvent);
    expect(selectNeeds(store.getState(), "kami")).toEqual([]);
    await store.actions.respondClarify("c1", "staging", "kami");
    expect(f.responds()).toEqual([]);
  });

  it("a thread's question is listed with the bot's, newest first", async () => {
    const { f, store } = await started();
    store.dispatch({ type: "threads", bot: "kami", threads: [{ thread: "t1", title: "Release", cwd: "", started_at: 1, running: true, needs: true, message_count: 1 }] } as never);
    const key = threadKey("kami", "t1");
    store.dispatch({ type: "event", ev: { event: "turn.start", bot: key } as BridgeEvent, now: T0 + 5_000 });
    store.dispatch({ type: "event", ev: { event: "clarify.request", bot: key, request_id: "c2", question: "Tag it?", choices: ["yes", "no"] } as BridgeEvent, now: T0 + 5_000 });
    const needs = selectNeeds(store.getState(), "kami");
    expect(needs.map((n) => [n.key, n.item.request_id, n.thread?.title ?? null])).toEqual([
      [key, "c2", "Release"],
      ["kami", "c1", null],
    ]);
    void f;
  });

  it("several questions: one line at a time, Change reopens a line, the last answer sends all at once", async () => {
    const f = fake();
    const store = createStore(f.bridge, { now: () => T0 });
    await store.actions.init();
    f.emit({ event: "turn.start", bot: "kami" } as BridgeEvent);
    f.emit({ event: "clarify.request", bot: "kami", request_id: "iv", question: INTERVIEW[0].question, questions: INTERVIEW } as BridgeEvent);
    const it = () => store.getState().chats.kami.items.find((i) => i.kind === "clarify" && i.request_id === "iv")!;
    const qs = questionsOf(it() as never);
    let d = EMPTY_DRAFT;
    expect(openLine(qs, d)?.qid).toBe("q1");
    d = answerLine(d, "q1", { chosen: ["Users"], other: "" });
    expect(openLine(qs, d)?.qid).toBe("q2");
    d = answerLine(d, "q2", { chosen: ["Highlights", "Fixes"], other: "" });
    // Change on q1: it opens again with its pick kept, q2 stays answered
    d = changeLine(d, "q1");
    expect(openLine(qs, d)?.qid).toBe("q1");
    expect(d.picks.q1).toEqual({ chosen: ["Users"], other: "" });
    d = answerLine(d, "q1", { chosen: ["Developers"], other: "" });
    expect(openLine(qs, d)?.qid).toBe("q3");
    // the panel keeps the steps on the ask: the chat card reads the same picks
    store.actions.draftClarify("iv", d, "kami");
    expect((it() as { draft?: unknown }).draft).toEqual(d);
    // Send now: what is picked, the line with no pick as no answer (null)
    expect(stepAnswers(qs, d)).toEqual({ q1: "Developers", q2: JSON.stringify(["Highlights", "Fixes"]), q3: null });
    // a line reopened with Change keeps its pick: it is still sent, as the chat card would send it
    expect(stepAnswers(qs, changeLine(d, "q1")).q1).toBe("Developers");
    d = answerLine(d, "q3", { chosen: [], other: "the old icons" });
    expect(openLine(qs, d)).toBeNull();
    await store.actions.respondClarify("iv", stepAnswers(qs, d), "kami");
    expect(f.responds()).toEqual([{ bot: "kami", request_id: "iv", answers: { q1: "Developers", q2: JSON.stringify(["Highlights", "Fixes"]), q3: "the old icons" } }]);
    expect(it()).toMatchObject({ answer: "3 of 3", answers: { q3: "the old icons" } });
  });

  it("marks the first choice Recommended, or the one Hermes marked", () => {
    expect(recommendedAt(["staging", "production"])).toBe(0);
    expect(recommendedAt(["staging", "production (Recommended)"])).toBe(1);
    expect(recommendedAt(["only"])).toBe(-1);
  });
});
