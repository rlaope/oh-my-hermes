import { afterEach, describe, expect, it, vi } from "vitest";
import { ageOf } from "./SessionsSection";
import { HOLD_MS, NEWEST_MS, type Beat } from "./workSignal";
import { ageBucket, ageChangeAt, createTermActivity, faceKey, flowing, flowingShown, nextBusySince, nextFaceAt, watchFlowing } from "./termActivity";

describe("termActivity store", () => {
  it("notifies only the session that changed", () => {
    const s = createTermActivity();
    const heard: string[] = [];
    const offA = s.subscribe("a", () => heard.push("a"));
    s.subscribe("b", () => heard.push("b"));
    s.patch("a", { lastOut: 1 });
    expect(heard).toEqual(["a"]);
    expect(s.get("a")).toEqual({ lastOut: 1 });
    expect(s.get("b")).toEqual({});
    offA();
    s.patch("a", { lastOut: 2 });
    expect(heard).toEqual(["a"]);
    expect(s.get("a").lastOut).toBe(2);
  });

  it("an unchanged value notifies no one and keeps the same object", () => {
    const s = createTermActivity();
    let n = 0;
    s.subscribe("a", () => n++);
    s.patch("a", { lastLine: "Reading src/app.ts", oscTitle: "claude" });
    const before = s.get("a");
    s.patch("a", { lastLine: "Reading src/app.ts" });
    s.patch("a", { oscTitle: "claude", lastLine: "Reading src/app.ts" });
    expect(n).toBe(1);
    expect(s.get("a")).toBe(before);
    // clearing a field is a change
    s.patch("a", { lastLine: undefined });
    expect(n).toBe(2);
    expect(s.get("a")).toEqual({ lastLine: undefined, oscTitle: "claude" });
  });

  it("drops a closed terminal's output and spinner once without touching the other rows", () => {
    const s = createTermActivity();
    s.patch("gone", { progress: true, cwd: "/work", lastLine: "building", oscTitle: "codex" });
    s.patch("open", { progress: true, lastLine: "testing" });
    const before = s.get("open");
    const changes: string[][] = [];
    const off = watchFlowing(["gone", "open"], s, (active) => changes.push([...active.keys()]));
    s.forget("gone");
    s.forget("gone");
    expect(changes).toEqual([["gone", "open"], ["open"]]);
    expect(s.get("gone")).toBe(s.get("unknown"));
    expect(s.get("open")).toBe(before);
    off();
  });

  it("an unknown session reads as nothing, the same object every time", () => {
    const s = createTermActivity();
    expect(s.get("x")).toBe(s.get("y"));
  });
});

describe("group activity", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("reads only the changed session and signals only membership changes", () => {
    const s = createTermActivity();
    const ids = Array.from({ length: 100 }, (_, i) => String(i));
    const get = vi.spyOn(s, "get");
    const changes: string[][] = [];
    const off = watchFlowing(ids, s, (active) => changes.push([...active.keys()]));
    expect(get).toHaveBeenCalledTimes(ids.length);
    get.mockClear();
    for (let i = 0; i < 1_000; i++) {
      s.patch("0", i % 2 ? { keyAt: i } : { oscTitle: String(i) });
    }
    expect(get).toHaveBeenCalledTimes(1_000);
    expect(changes).toEqual([[]]);
    s.patch("1", { progress: true });
    s.patch("0", { progress: true });
    s.patch("1", { keyAt: Date.now() });
    s.patch("1", { progress: false });
    expect(changes).toEqual([[], ["1"], ["1", "0"], ["0"]]);
    off();
    get.mockClear();
    s.patch("0", { progress: false });
    expect(get).not.toHaveBeenCalled();
  });

  it("shares one timer, notices quiet extensions and expires only due sessions", () => {
    vi.useFakeTimers();
    const s = createTermActivity();
    const t = Date.now();
    const log = (end: number) => [end - 900, end].map((at) => ({ at, line: true }));
    s.patch("a", { beats: log(t) });
    s.patch("c", { progress: true });
    const changes: string[][] = [];
    const off = watchFlowing(["a", "b", "c"], s, (active) => changes.push([...active.keys()]));
    s.patch("b", { beats: log(t - HOLD_MS + 500) });
    expect(vi.getTimerCount()).toBe(1);
    const get = vi.spyOn(s, "get");
    vi.advanceTimersByTime(505);
    expect(get.mock.calls).toEqual([["b"]]);
    vi.advanceTimersByTime(495);
    s.patch("a", { beats: log(t + 1_000) }, true);
    vi.advanceTimersByTime(HOLD_MS - 1);
    expect(changes).toEqual([["a", "c"], ["a", "c", "b"], ["a", "c"]]);
    vi.advanceTimersByTime(6);
    expect(changes.at(-1)).toEqual(["c"]);
    expect(vi.getTimerCount()).toBe(0);
    s.patch("b", { beats: log(Date.now()) });
    s.patch("b", { keyAt: Date.now() });
    expect(changes.slice(-2)).toEqual([["c", "b"], ["c"]]);
    s.patch("a", { beats: log(Date.now()) });
    off();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("row face timing", () => {
  const at = Date.UTC(2026, 10, 17, 9, 0, 0);
  it("the age bucket changes exactly when ageOf's label does", () => {
    for (const d of [0, 59_999, 60_000, 119_999, 3_599_999, 3_600_000, 86_399_999, 86_400_000, 200_000_000]) {
      const now = at + d;
      const next = ageChangeAt(at, now);
      expect(next).toBeGreaterThan(now);
      // the label is the same until `next` and different at it
      expect(ageOf(at / 1000, next - 1)).toBe(ageOf(at / 1000, now));
      expect(ageOf(at / 1000, next)).not.toBe(ageOf(at / 1000, now));
      expect(ageBucket(at, next - 1)).toBe(ageBucket(at, now));
      expect(ageBucket(at, next)).not.toBe(ageBucket(at, now));
    }
  });

  // a log printing every 300 ms up to `at` (workSignal.ts): working until HOLD_MS after its last line
  const log = (to: number): readonly Beat[] => [0, 300, 600, 900, 1_200].map((d) => ({ at: to - 1_200 + d, line: true }));

  it("the spinner runs while the output means work; the face changes when it stops", () => {
    const a = { lastOut: at, beats: log(at) };
    // decisions read the raw signal, off NEWEST_MS after the last line; the row shows it held until HOLD_MS
    expect(flowing(a, at + NEWEST_MS - 1)).toBe(true);
    expect(flowing(a, at + NEWEST_MS)).toBe(false);
    expect(flowingShown(a, at + NEWEST_MS)).toBe(true);
    expect(flowingShown(a, at + HOLD_MS - 1)).toBe(true);
    expect(flowingShown(a, at + HOLD_MS)).toBe(false);
    expect(nextFaceAt(a, at - 10_000, at + 100)).toBe(at + NEWEST_MS);
    expect(faceKey(a, 0, at + HOLD_MS - 1)).not.toBe(faceKey(a, 0, at + HOLD_MS));
    // output that is not work (one line, the echo of a key) never lights it
    expect(flowing({ lastOut: at, beats: [{ at, line: true }] }, at + 10)).toBe(false);
    expect(flowing({ lastOut: at, beats: log(at), keyAt: at - 100 }, at + 10)).toBe(false);
    // a new beat within the same age label and line, spinner on both: the same face (no re-render)
    expect(faceKey({ lastOut: at + 500, beats: log(at + 500) }, 0, at + 600)).toBe(faceKey(a, 0, at + 100));
    // the second line is part of the face
    expect(faceKey({ lastOut: at, lastLine: "x" }, 0, at)).not.toBe(faceKey({ lastOut: at, lastLine: "y" }, 0, at));
  });
});

describe("busy streak", () => {
  const log = (to: number): readonly Beat[] => [0, 300, 600, 900, 1_200].map((d) => ({ at: to - 1_200 + d, line: true }));
  it("starts when work is first seen, holds while it works and starts over after a break", () => {
    const t0 = 1_000_000;
    expect(nextBusySince({}, t0)).toBe(t0);
    let a = { beats: log(t0), busySince: nextBusySince({}, t0) };
    // still working at the next beat: the same streak
    a = { beats: log(t0 + 300), busySince: nextBusySince(a, t0 + 300) };
    a = { beats: log(t0 + 600), busySince: nextBusySince(a, t0 + 600) };
    expect(a.busySince).toBe(t0);
    // no longer working by the next beat: a new streak
    const later = t0 + 600 + HOLD_MS;
    expect(nextBusySince(a, later)).toBe(later);
  });

  it("holds through progress and starts one when progress had none", () => {
    expect(nextBusySince({ progress: true, busySince: 5, lastOut: 1 }, 100_000)).toBe(5);
    expect(nextBusySince({ progress: true }, 100_000)).toBe(100_000);
  });
});
