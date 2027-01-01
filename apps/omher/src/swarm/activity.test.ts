import { expect, it } from "vitest";
import { assignments } from "./activity";
import type { SwarmSummary } from "./types";
const row: SwarmSummary = { id: "a", goal: "Report", status: "working", updated: 1, activity: [
  { id: "A", title: "Measure", bot: "kami", role: "work", status: "running" },
  { id: "B", title: "Inspect", bot: "lab:kami", role: "work", status: "blocked" },
  { id: "C", title: "Check", bot: "qa", role: "review", status: "pending" },
] };
it("keeps peer identity and puts the ticket needing help first", () => {
  expect(assignments([row]).map(a => [a.run, a.id, a.phase, a.bot])).toEqual([
    ["a", "B", "blocked", "lab:kami"], ["a", "A", "working", "kami"],
  ]);
});
it("never marks restored, closed or cancelled runs as working", () => {
  expect(assignments([{...row, paused:true}, {...row, status:"done"}, {...row, status:"cancelled"}])).toEqual([]);
});
it("distinguishes planning, verification and synthesis across runs", () => {
  const stages = (["plan", "review", "synthesis"] as const).map((role, updated) => ({
    ...row, updated, id: role, activity: [{ ...row.activity![0], role }],
  }));
  expect(assignments(stages).map(a => a.phase)).toEqual(["synthesizing", "reviewing", "planning"]);
});
