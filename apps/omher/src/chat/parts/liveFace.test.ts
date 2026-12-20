import { describe, expect, it } from "vitest";
import { initialState, reduce, selectTimeline, type Action, type AppState, type TimelineItem } from "../../state/store";
import type { BridgeEvent } from "../../lib/protocol";
import { awaitingFirstToken } from "./Typing";
import { foldApprovalReceipts, isAnswerLog, liveFaceRow, midTurnFace, orderTimeline, progressShowsFace } from "./liveFace";
import { quoteFor } from "./answers";
import { ringDelay } from "../../ui/Live";

const T0 = 1_800_000_000_000;
const at = (s: AppState, ev: BridgeEvent, i: number) => reduce(s, { type: "event", ev, now: T0 + i * 100 } as Action);
const row = (s: AppState) => {
  const chat = s.chats.kami;
  return liveFaceRow(selectTimeline(s, "kami"), chat?.turn, awaitingFirstToken(chat));
};

describe("liveFaceRow: one row of the live run holds the face", () => {
  it("stays on the typing dots through statuses and tools, moves to the line once a line of the answer shows, gone at the end", () => {
    let s = reduce(initialState(), { type: "local.user", bot: "kami", id: "l1", text: "why?", now: T0 - 10 });
    const seen: (string | null)[] = [];
    const evs: BridgeEvent[] = [
      { event: "turn.start", bot: "kami" },
      { event: "thinking", bot: "kami" },
      { event: "status", bot: "kami", text: "◫ OMH — recalled 2 memories" },
      { event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "ls" },
      { event: "tool.end", bot: "kami", tool_id: "t1", name: "terminal", ok: true, ms: 40 },
      { event: "thinking", bot: "kami" },
      { event: "delta", bot: "kami", text: "It is" },
      { event: "message", bot: "kami", id: "a1", text: "It is fine." },
      { event: "turn.end", bot: "kami", outcome: "done" },
    ];
    evs.forEach((ev, i) => {
      s = at(s, ev, i);
      seen.push(row(s));
    });
    // the dots hold the face until the live line has something to say ("recalled 2 memories"); from then the line
    // holds it through the tool and "It is" (not a whole line yet); the answer landing, then the turn's end, take it away
    expect(seen).toEqual(["typing", "typing", "activity", "activity", "activity", "activity", "activity", null, null]);
  });

  it("leaves the face to a bot bubble that landed after the line; keeps it on the line beside an open ask", () => {
    let s = initialState();
    [
      { event: "turn.start", bot: "kami" },
      { event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "ls" },
      { event: "message", bot: "kami", id: "a1", text: "First part." },
    ].forEach((ev, i) => (s = at(s, ev as BridgeEvent, i)));
    expect(row(s)).toBeNull();
    s = initialState();
    [
      { event: "turn.start", bot: "kami" },
      { event: "approval.request", bot: "kami", request_id: "r1", title: "Run", command: "rm -rf x", choices: ["once", "deny"] },
    ].forEach((ev, i) => (s = at(s, ev as BridgeEvent, i)));
    // the line says "Waiting for approval" beside the card, with the face; once the turn is over, no live face
    expect(row(s)).toBe("activity");
    expect(row({ ...s, chats: { ...s.chats, kami: { ...s.chats.kami, turn: null } } })).toBeNull();
  });
});

describe("midTurnFace: an answer mid-turn carries the live face while the turn goes on", () => {
  const live = (s: AppState) => {
    const chat = s.chats.kami;
    const items = selectTimeline(s, "kami");
    return midTurnFace(items, chat?.turn, row(s));
  };
  it("names the face bubble of the last bot answer after the live line, until the turn ends", () => {
    let s = initialState();
    [
      { event: "turn.start", bot: "kami" },
      { event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "ls" },
      { event: "message", bot: "kami", id: "a1", text: "First part." },
      { event: "tool.start", bot: "kami", tool_id: "t2", name: "read_file", detail: "x" },
    ].forEach((ev, i) => (s = at(s, ev as BridgeEvent, i)));
    expect(live(s)).toBe("a1");
    s = at(s, { event: "message", bot: "kami", id: "a2", text: "Second part." } as BridgeEvent, 9);
    // a run of bot bubbles shows the face on its first one only
    expect(live(s)).toBe("a1");
    s = at(s, { event: "turn.end", bot: "kami", outcome: "done" } as BridgeEvent, 10);
    expect(live(s)).toBeUndefined();
  });
  it("is none while the live line or the streamed answer holds the face", () => {
    let s = initialState();
    [
      { event: "turn.start", bot: "kami" },
      { event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "ls" },
    ].forEach((ev, i) => (s = at(s, ev as BridgeEvent, i)));
    expect(live(s)).toBeUndefined();
  });
  // the same face rule the transcript draws by: a watch, command or preview bubble draws its own still face
  const turn = { id: "t", startedAt: 1, steps: [], skills: [], status: "", streaming: "" };
  const line: TimelineItem = { kind: "activity", id: "t", ts: 1, turn };
  const said = (id: string, extra: object = {}): TimelineItem => ({ kind: "assistant", id, text: id, ts: 2, ...extra });
  const pick = (items: TimelineItem[]) => midTurnFace(items, turn, null);
  it.each([
    ["a watch answer", { watch: { name: "deploy", ts: 2 } }],
    ["a preview", { watch: { name: "deploy", ts: 2 }, previewOnly: true }],
  ])("comes alive on the plain answer after %s, never on a bubble that hides its face", (_, extra) => {
    expect(pick([line, said("w", extra), said("a")])).toBe("a");
    expect(pick([line, said("a"), said("w", extra)])).toBe("a");
    expect(pick([line, said("w", extra)])).toBeUndefined();
  });
  it("stops a run at a command answer, and wakes no older turn's bubble when the window lost this turn's start", () => {
    expect(pick([line, said("a"), said("c", { command: "/status" }), said("b")])).toBe("b");
    expect(pick([said("old"), said("older")])).toBeUndefined();
  });
});

describe("awaitingFirstToken: the typing dots show only while nothing else says the bot works", () => {
  it("before the first token with no activity line: the dots stay", () => {
    let s = initialState();
    s = at(s, { event: "turn.start", bot: "kami" }, 0);
    s = at(s, { event: "thinking", bot: "kami" }, 1);
    expect(awaitingFirstToken(s.chats.kami)).toBe(true);
    expect(row(s)).toBe("typing");
  });

  it("go once the activity line shows (a status, a tool), stay gone through an ask and after it", () => {
    let s = initialState();
    const seen: boolean[] = [];
    const evs: BridgeEvent[] = [
      { event: "turn.start", bot: "kami" },
      { event: "status", bot: "kami", text: "OMH — recalled 2 memories" },
      { event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "ls" },
      { event: "tool.end", bot: "kami", tool_id: "t1", name: "terminal", ok: true, ms: 40 },
      { event: "approval.request", bot: "kami", request_id: "r1", title: "Run", command: "rm x", choices: ["once", "deny"] },
    ];
    evs.forEach((ev, i) => {
      s = at(s, ev, i);
      seen.push(awaitingFirstToken(s.chats.kami));
    });
    s = reduce(s, { type: "approval.resolved", bot: "kami", request_id: "r1", choice: "once" } as Action);
    seen.push(awaitingFirstToken(s.chats.kami));
    s = at(s, { event: "delta", bot: "kami", text: "It is" }, 9);
    seen.push(awaitingFirstToken(s.chats.kami));
    s = at(s, { event: "delta", bot: "kami", text: " fine.\n" }, 10);
    seen.push(awaitingFirstToken(s.chats.kami));
    // turn.start: dots; the status line takes over from then on, so the dots never show beside it
    expect(seen).toEqual([true, false, false, false, false, false, false, false]);
    // once a whole line of the answer shows, it carries the one ringed face
    expect(row(s)).toBe("streaming");
  });
});

describe("ringDelay: a ring that moves to another row keeps its angle", () => {
  it("is a negative delay within one 1.2s turn that follows the page clock", () => {
    for (const now of [0, 333, 1199, 50_000.5]) {
      const d = ringDelay("kami", now);
      expect(d).toBeLessThanOrEqual(0);
      expect(d).toBeGreaterThan(-1.2);
    }
    // mounted 400 ms later, its delay is 400 ms further back (mod one turn): the arc is at the same angle
    const a = ringDelay("kami", 1000);
    const b = ringDelay("kami", 1400);
    expect((((a - b) * 1000) % 1200 + 1200) % 1200).toBeCloseTo(400, 6);
    // two bots still start apart
    expect(ringDelay("kami", 0)).not.toBe(ringDelay("friren", 0));
  });
});

describe("orderTimeline & progressShowsFace: live activity follows below interim notes with one avatar per turn", () => {
  it("folds only accepted command receipts with a matching finished answer and accessible log", () => {
    const request = { kind: "approval", ts: 2, turnId: "t", request_id: "r", title: "Run?", command: "pwd", choices: ["once"], resolved: "once", id: "yes" } satisfies TimelineItem;
    const items: TimelineItem[] = [
      { kind: "activity", id: "t", ts: 1, turn: { id: "t", startedAt: 1, status: "", streaming: "", skills: [], outcome: "done",
        answerId: "reply", steps: [{ id: "s", name: "terminal", detail: "pwd", startedAt: 1, endedAt: 3, ok: true }] } },
      request, { ...request, id: "deny", resolved: "deny" }, { ...request, id: "pending", resolved: undefined },
      { ...request, id: "other", turnId: "u" }, { ...request, id: "plan", plan: "Build" },
      { kind: "assistant", id: "reply", text: "Done", ts: 4 },
    ];
    const result = foldApprovalReceipts(orderTimeline(items));
    expect(result.items.map((it) => it.id)).toEqual(["deny", "pending", "other", "plan", "reply", "t"]);
    expect(result.receipts.get("t")).toEqual([request]);
    expect(foldApprovalReceipts(orderTimeline(items.slice(0, -1))).receipts.size).toBe(0);
    expect(items[1]).toBe(request);
  });

  it("does not copy a history without any progress to move", () => {
    const rows = [{ kind: "user", id: "u", text: "hi", ts: 1 }] satisfies TimelineItem[];
    const tracked = new Proxy(rows, {
      get(target, key, receiver) {
        if (key === Symbol.iterator || key === "slice") throw new Error("copied the whole history");
        return Reflect.get(target, key, receiver);
      },
    });
    expect(orderTimeline(tracked)).toBe(tracked);
  });

  it("moves only the local block, preserving unrelated notes, intervening rows and source identities", () => {
    const activity = (id: string): TimelineItem => ({
      kind: "activity", id, ts: 1, turn: { id, startedAt: 1, steps: [], skills: [], status: "", streaming: "" },
    });
    const progress = (turnId: string, id: string): TimelineItem => ({ kind: "progress", id, turnId, text: "note", ts: 1 });
    const rows: TimelineItem[] = [
      activity("a"), progress("a", "p1"), { kind: "system", id: "s", ts: 1, text: "working" },
      progress("a", "p2"), progress("other", "p3"), activity("b"), progress("b", "p4"),
      { kind: "user", id: "u", ts: 2, text: "next" }, progress("b", "p5"),
    ];
    const before = rows.slice();
    const ordered = orderTimeline(rows);
    expect(rows).toEqual(before);
    const positions = [1, 2, 3, 0, 4, 6, 5, 7, 8];
    expect(ordered).toHaveLength(positions.length);
    positions.forEach((original, i) => expect(ordered[i]).toBe(before[original]));
    expect(orderTimeline(ordered)).toBe(ordered);
  });

  it("keeps live activity below progress, then moves the same log below its own answer on completion", () => {
    let s = reduce(initialState(), { type: "local.user", bot: "kami", id: "u1", text: "build", now: T0 - 10 });
    const evs: BridgeEvent[] = [
      { event: "turn.start", bot: "kami" },
      { event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "pnpm test" },
      { event: "progress", bot: "kami", id: "p1", text: "Checking build.", already_streamed: false },
      { event: "progress", bot: "kami", id: "p2", text: "Running unit tests.", already_streamed: false },
    ];
    evs.forEach((ev, i) => (s = at(s, ev, i)));
    const ordered = orderTimeline(selectTimeline(s, "kami"));
    expect(ordered.map((i) => i.kind)).toEqual(["user", "progress", "progress", "activity"]);
    // live turn has one face on activity, never on progress notes
    const faceRow = liveFaceRow(ordered, s.chats.kami.turn, awaitingFirstToken(s.chats.kami));
    expect(faceRow).toBe("activity");
    expect(progressShowsFace(ordered, 1, s.chats.kami.turn?.id, faceRow)).toBe(false);
    expect(progressShowsFace(ordered, 2, s.chats.kami.turn?.id, faceRow)).toBe(false);

    s = at(s, { event: "message", bot: "kami", id: "a1", text: "All green." }, 5);
    expect(orderTimeline(selectTimeline(s, "kami")).map((i) => i.kind)).toEqual(["user", "progress", "progress", "activity", "assistant"]);
    s = at(s, { event: "turn.end", bot: "kami", outcome: "done" }, 6);
    const source = selectTimeline(s, "kami");
    const doneOrder = orderTimeline(source);
    expect(doneOrder.map((i) => i.kind)).toEqual(["user", "progress", "progress", "assistant", "activity"]);
    expect(doneOrder[4]).toBe(source[1]);
    expect(isAnswerLog(doneOrder, 4)).toBe(true);
    expect(orderTimeline(doneOrder)).toBe(doneOrder);
    expect(orderTimeline(source, false).map((i) => i.kind)).toEqual(["user", "progress", "progress", "activity", "assistant"]);
    expect(progressShowsFace(doneOrder, 1, undefined, null)).toBe(false);
    expect(progressShowsFace(doneOrder, 2, undefined, null)).toBe(false);
  });

  it("binds across a command, approval and steer, before the next queued request, without altering quotes or files", () => {
    const bot = "kami";
    let s = reduce(initialState(), { type: "local.user", bot, id: "u1", text: "Check this", now: T0 - 10 });
    s = at(s, { event: "turn.start", bot }, 0);
    s = at(s, { event: "progress", bot, id: "p", text: "Checking.", already_streamed: false }, 1);
    s = at(s, { event: "tool.start", bot, tool_id: "t1", name: "terminal", detail: "pnpm test" }, 1);
    s = at(s, { event: "command.output", bot, id: "status", command: "/status", text: "Ready" }, 2);
    s = at(s, { event: "approval.request", bot, request_id: "r", title: "Run", command: "pnpm test", choices: ["once", "deny"] }, 3);
    s = reduce(s, { type: "approval.resolved", bot, request_id: "r", choice: "once" });
    const files = [{ name: "notes.txt", kind: "file" as const, size: 8, url: null }];
    s = reduce(s, { type: "local.user", bot, id: "u2", text: "", files, steer: true, now: T0 + 400 });
    s = at(s, { event: "delta", bot, text: "Checked.\n" }, 5);
    s = reduce(s, { type: "local.user", bot, id: "next", text: "And next?", held: true, now: T0 + 600 });
    s = at(s, { event: "message", bot, id: "answer", text: "Checked." }, 7);
    s = at(s, { event: "turn.end", bot, outcome: "done" }, 8);
    const items = orderTimeline(selectTimeline(s, bot));
    expect(items.map((it) => it.id)).toEqual(["u1", "p", "command-status", "approval-r", "u2", "answer", "kami-t1", "next"]);
    expect(progressShowsFace(items, 1, undefined, null)).toBe(false);
    expect(items[4]).toMatchObject({ files });
    expect(quoteFor(items, 5)?.lines).toEqual([{ id: "u1", text: "Check this" }, { id: "u2", text: "notes.txt" }]);
    expect(isAnswerLog(items, 6)).toBe(true);
    expect(isAnswerLog(items, 7)).toBe(false);
  });

  it("matches a thread's stream-only answer and leaves the following unanswered turn in place", () => {
    const scope = { bot: "kami", session: "build" };
    let s = at(initialState(), { ...scope, event: "turn.start" }, 0);
    s = at(s, { ...scope, event: "tool.start", tool_id: "step", name: "terminal", detail: "pwd" }, 1);
    s = at(s, { ...scope, event: "delta", text: "Here.\n" }, 2);
    s = at(s, { ...scope, event: "turn.end", outcome: "done" }, 3);
    s = at(s, { ...scope, event: "turn.start" }, 4);
    s = at(s, { ...scope, event: "command.output", id: "status", text: "Ready" }, 5);
    s = at(s, { ...scope, event: "turn.end", outcome: "done" }, 6);
    s = at(s, { ...scope, event: "message", id: "elsewhere", text: "Other answer." }, 7);
    const items = orderTimeline(selectTimeline(s, "fold:kami:build"));
    expect(items.map((it) => it.kind)).toEqual(["assistant", "activity", "activity", "assistant", "assistant"]);
    expect(isAnswerLog(items, 1)).toBe(true);
    expect(isAnswerLog(items, 2)).toBe(false);
  });

  it.each(["interrupted", "error"] as const)("never promotes a partial result after a turn was %s", (outcome) => {
    const bot = "kami";
    let s = at(initialState(), { event: "turn.start", bot }, 0);
    s = at(s, { event: "message", bot, id: "partial", text: "In progress." }, 1);
    s = at(s, { event: "turn.end", bot, outcome }, 2);
    const source = selectTimeline(s, bot);
    expect(orderTimeline(source)).toBe(source);
    expect(source.map((it) => it.kind)).toEqual(["activity", "assistant"]);
  });

  it("gives the first progress note a face only when a turn ends with progress notes and no final answer", () => {
    let s = reduce(initialState(), { type: "local.user", bot: "kami", id: "u1", text: "go", now: T0 - 10 });
    s = at(s, { event: "turn.start", bot: "kami" }, 0);
    s = at(s, { event: "progress", bot: "kami", id: "p1", text: "Step one.", already_streamed: false }, 1);
    s = at(s, { event: "progress", bot: "kami", id: "p2", text: "Step two.", already_streamed: false }, 2);
    s = at(s, { event: "turn.end", bot: "kami", outcome: "interrupted" }, 3);
    const ordered = orderTimeline(selectTimeline(s, "kami"));
    expect(progressShowsFace(ordered, 1, undefined, null)).toBe(true);
    expect(progressShowsFace(ordered, 2, undefined, null)).toBe(false);
  });
});
