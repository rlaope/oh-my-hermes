import { describe, expect, it } from "vitest";
import { ageOf } from "./SessionsSection";
import { HOLD_MS, NEWEST_MS, type Beat } from "./workSignal";
import { ageBucket, ageChangeAt, createTermActivity, faceKey, flowing, flowingShown, nextBusySince, nextFaceAt } from "./termActivity";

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

  it("an unknown session reads as nothing, the same object every time", () => {
    const s = createTermActivity();
    expect(s.get("x")).toBe(s.get("y"));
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
