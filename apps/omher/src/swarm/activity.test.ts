import { afterEach, expect, it, vi } from "vitest";
import { assignments, publishActivity, watchSwarmActivity } from "./activity";
import type { SwarmParams, SwarmRun, SwarmSummary } from "./types";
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

function activeRun(id: string, updated = 1): SwarmRun {
  return {
    ...row, id, updated, bots: ["kami", "qa"], messages: [],
    tickets: [{...row.activity![0], title: "Measure " + updated, attempt: 1, depends: []}],
  };
}

let stop: (() => void) | undefined;
function clock(hidden = false, restore = true) {
  const storage = new Map<string, string>();
  if (restore) storage.set("omher.swarm.unfinished", "on");
  vi.stubGlobal("localStorage", { getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value) });
  vi.useFakeTimers();
  vi.stubGlobal("window", globalThis);
  const doc = Object.assign(new EventTarget(), {hidden});
  vi.stubGlobal("document", doc);
  return (next: boolean) => {
    doc.hidden = next;
    doc.dispatchEvent(new Event("visibilitychange"));
  };
}
afterEach(() => {
  stop?.();
  stop = undefined;
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("keeps polling other runs when the open board publishes every two seconds", async () => {
  clock();
  const reads: string[] = [];
  let count = 0;
  const renders = vi.fn();
  stop = watchSwarmActivity(async (request: SwarmParams) => {
    if (request.action === "list") return {runs: ["open", "bad", "slow", "other"].map(id => ({...row, id}))};
    reads.push(request.run!);
    if (request.run === "bad") throw new Error("disconnected");
    if (request.run === "slow") return new Promise<never>(() => {});
    return {run: activeRun(request.run!, ++count + 1)};
  }, renders);
  const board = window.setInterval(() => publishActivity(activeRun("open")), 2000);
  try {
    await vi.advanceTimersByTimeAsync(9100);
    expect(reads.filter(id => id === "other")).toHaveLength(3);
    expect(reads.filter(id => id === "bad")).toHaveLength(3);
    expect(reads.filter(id => id === "slow")).toHaveLength(1);
    expect(reads).not.toContain("open");
    expect(renders.mock.lastCall?.[0]).toContainEqual(expect.objectContaining({run: "other", title: "Measure 4"}));
  } finally {
    window.clearInterval(board);
  }
});

it("does not poll a hidden window or an idle board and stops after cleanup", async () => {
  const hide = clock(true);
  const control = vi.fn(async (request: SwarmParams) => request.action === "list"
    ? {runs: [{...row, status:"blocked" as const}, {...row, id:"paused", paused:true}]}
    : {run: activeRun(request.run!)});
  stop = watchSwarmActivity(control, vi.fn());
  await vi.advanceTimersByTimeAsync(6000);
  expect(control).not.toHaveBeenCalled();
  hide(false);
  await vi.advanceTimersByTimeAsync(10000);
  expect(control).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
  publishActivity(activeRun("open"));
  hide(true);
  await vi.advanceTimersByTimeAsync(6000);
  expect(control).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
  hide(false);
  await vi.advanceTimersByTimeAsync(0);
  expect(control).toHaveBeenLastCalledWith({action: "get", run: "open"});
  publishActivity({...activeRun("open", 2), status: "done"});
  expect(vi.getTimerCount()).toBe(0);
  stop();
  publishActivity(activeRun("other"));
  hide(false);
  await vi.advanceTimersByTimeAsync(10000);
  expect(control).toHaveBeenCalledTimes(2);
});

it("leaves ordinary chat alone and only discovers unfinished work on reconnect", async () => {
  clock(false, false);
  const control = vi.fn(async () => ({runs: [row]}));
  const renders = vi.fn();
  stop = watchSwarmActivity(control, renders);
  await vi.advanceTimersByTimeAsync(30000);
  expect(control).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
  publishActivity(activeRun("a"));
  expect(renders.mock.lastCall?.[0]).toContainEqual(expect.objectContaining({run: "a", bot: "kami"}));
  stop();
  stop = watchSwarmActivity(control, renders);
  await vi.advanceTimersByTimeAsync(0);
  expect(control).toHaveBeenCalledExactlyOnceWith({action: "list"});
  publishActivity({...activeRun("a", 3), status: "done"});
  stop();
  stop = watchSwarmActivity(control, renders);
  await vi.advanceTimersByTimeAsync(30000);
  expect(control).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});
