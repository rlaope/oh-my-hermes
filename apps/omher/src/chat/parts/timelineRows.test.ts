import { expect, it, vi } from "vitest";
import type { TimelineItem } from "../../state/store";
import { timelineRows } from "./timelineRows";

const user = (id: string): TimelineItem => ({ kind: "user", id, ts: 10, text: id });
const active = (streaming: string): TimelineItem => ({
  kind: "activity", id: "t", ts: 11,
  turn: { id: "t", startedAt: 11_000, steps: [], skills: [], status: "", streaming },
});

it("keeps the settled rows in one keyed list and renders a changed turn and its queued message", () => {
  const rows = timelineRows("t", "next");
  const history = Array.from({ length: 500 }, (_, i) => user(String(i)));
  const queued = user("next");
  const render = vi.fn((item: TimelineItem, i: number) =>
    item.kind === "activity" ? [item.turn.streaming] : [i + ":" + item.id]);
  rows([...history, active("first"), queued], render);
  render.mockClear();
  const result = rows([...history, active("second"), queued], render);
  expect(render).toHaveBeenCalledTimes(2);
  expect(result).toHaveLength(502);
  expect(result.slice(-3)).toEqual(["499:499", "second", "501:next"]);
});

it("updates a live insert before the activity, including when the anchor has not changed", () => {
  const rows = timelineRows("t", "next");
  const history = user("prior");
  const anchor = user("next");
  let writing = "first";
  const render = (item: TimelineItem) => item === anchor ? [writing, item.id] : [item.id];
  const items = [history, anchor, active("")];
  expect(rows(items, render)).toEqual(["prior", "first", "next", "t"]);
  writing = "second";
  expect(rows(items, render)).toEqual(["prior", "second", "next", "t"]);
});

it("rebuilds settled rows when a same-id message changes, the order changes, or an answer changes a former progress face", () => {
  const rows = timelineRows("t");
  const one = user("one");
  const two = user("two");
  const render = (item: TimelineItem) => [item.kind === "user" ? item.text : item.id];
  rows([one, two, active("")], render);
  expect(rows([one, { kind: "user", id: "two", ts: 10, text: "edited" }, active("")], render)).toEqual(["one", "edited", "t"]);
  expect(rows([two, one, active("")], render)).toEqual(["two", "one", "t"]);
  const note: TimelineItem = { kind: "progress", id: "p", turnId: "old", ts: 12, text: "wait" };
  const answer: TimelineItem = { kind: "assistant", id: "a", ts: 13, text: "done" };
  const activity = active("");
  const face = (items: TimelineItem[]) => rows(items, (item) => [item === note && !items.includes(answer) ? "face" : item.id]);
  expect(face([one, note, activity, two])).toEqual(["one", "face", "t", "two"]);
  expect(face([one, note, activity, answer])).toEqual(["one", "p", "t", "a"]);
  expect(face([])).toEqual([]);
});
