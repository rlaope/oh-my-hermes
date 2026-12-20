import { describe, expect, it } from "vitest";
import { expire, moving, nextMotion, SETTLE_MS, still, SWAP_MS, type Motion } from "./faceMotion";

describe("nextMotion: a face never swaps or stops in one frame", () => {
  it("keeps the outgoing pose for a cross-fade when the pose changes", () => {
    const b = nextMotion(still("run"), "read");
    expect(b).toEqual({ pose: "read", out: ["run"], rest: undefined, n: 1 });
    expect(nextMotion(b, "read")).toBe(b);
  });

  it("turns a pose that comes back mid-fade around instead of stacking a second copy", () => {
    expect(nextMotion(nextMotion(still("run"), "read"), "run")).toEqual({ pose: "run", out: ["read"], rest: undefined, n: 2 });
    // quick changes keep every half-faded pose until the fade ends
    expect(nextMotion(nextMotion(still("run"), "read"), "write").out).toEqual(["run", "read"]);
  });

  it("lets the last pose settle into the resting face when the work ends", () => {
    const done = nextMotion(still("write"), undefined);
    expect(done).toEqual({ out: ["write"], rest: "in", n: 1 });
    expect(nextMotion(done, undefined)).toBe(done);
  });

  it("brings the same pose back during the settle without doubling it", () => {
    expect(nextMotion(nextMotion(still("run"), undefined), "run")).toEqual({ pose: "run", out: [], rest: "out", n: 2 });
    expect(nextMotion(nextMotion(still("search"), undefined), "run")).toEqual({ pose: "run", out: ["search"], rest: "out", n: 2 });
  });

  it("does nothing for a face that never worked, and fades the first pose in over the resting face", () => {
    const idle = still();
    expect(nextMotion(idle, undefined)).toBe(idle);
    expect(nextMotion(idle, "focus")).toEqual({ pose: "focus", out: [], rest: "out", n: 1 });
    // a change during that first fade keeps the resting face fading out
    expect(nextMotion(nextMotion(idle, "focus"), "run").rest).toBe("out");
  });

  it("drops the outgoing layers only for the change that made them", () => {
    const m: Motion = { pose: "read", out: ["run"], n: 5 };
    expect(expire(m, 5)).toEqual({ pose: "read", out: [], n: 5 });
    expect(expire(m, 4)).toBe(m);
    expect(expire({ out: ["run"], rest: "in", n: 2 }, 2)).toEqual({ pose: undefined, out: [], n: 2 });
    expect(moving(m)).toBe(true);
    expect(moving(still("run"))).toBe(false);
    expect(SWAP_MS).toBeLessThan(SETTLE_MS);
  });
});
