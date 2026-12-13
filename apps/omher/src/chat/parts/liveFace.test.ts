import { describe, expect, it } from "vitest";
import { initialState, reduce, selectTimeline, type Action, type AppState, type TimelineItem } from "../../state/store";
import type { BridgeEvent } from "../../lib/protocol";
import { awaitingFirstToken } from "./Typing";
import { liveFaceRow, orderTimeline, progressShowsFace } from "./liveFace";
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

  it("places a turn's activity row directly beneath its interim progress notes and before the final answer", () => {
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

    // after final answer + turn.end: activity sits between progress notes and final answer, progress notes stay faceless
    s = at(s, { event: "message", bot: "kami", id: "a1", text: "All green." }, 5);
    s = at(s, { event: "turn.end", bot: "kami", outcome: "done" }, 6);
    const doneOrder = orderTimeline(selectTimeline(s, "kami"));
    expect(doneOrder.map((i) => i.kind)).toEqual(["user", "progress", "progress", "activity", "assistant"]);
    expect(progressShowsFace(doneOrder, 1, undefined, null)).toBe(false);
    expect(progressShowsFace(doneOrder, 2, undefined, null)).toBe(false);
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
