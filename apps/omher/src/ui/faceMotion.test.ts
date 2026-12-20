import { describe, expect, it } from "vitest";
import { expire, nextMotion, SETTLE_MS, SWAP_MS, type Motion } from "./faceMotion";

describe("nextMotion: a face never swaps or stops in one frame", () => {
  it("keeps the outgoing pose for a cross-fade when the pose changes", () => {
    const a: Motion = { pose: "run", n: 0 };
    const b = nextMotion(a, "read");
    expect(b).toEqual({ pose: "read", prev: "run", n: 1 });
    expect(nextMotion(b, "read")).toBe(b);
  });

  it("lets the last pose settle into the resting face when the work ends", () => {
    const done = nextMotion({ pose: "write", n: 3 }, undefined);
    expect(done).toEqual({ leaving: "write", n: 4 });
    expect(nextMotion(done, undefined)).toBe(done);
  });

  it("cross-fades from a settling pose when new work starts during the settle", () => {
    expect(nextMotion({ leaving: "search", n: 2 }, "run")).toEqual({ pose: "run", prev: "search", n: 3 });
  });

  it("does nothing for a face that never worked", () => {
    const idle: Motion = { n: 0 };
    expect(nextMotion(idle, undefined)).toBe(idle);
    expect(nextMotion(idle, "focus")).toEqual({ pose: "focus", prev: undefined, n: 1 });
  });

  it("drops the outgoing layers only for the change that made them", () => {
    const m: Motion = { pose: "read", prev: "run", n: 5 };
    expect(expire(m, 5)).toEqual({ pose: "read", n: 5 });
    expect(expire(m, 4)).toBe(m);
    expect(expire({ leaving: "run", n: 2 }, 2)).toEqual({ n: 2 });
    expect(SWAP_MS).toBeLessThan(SETTLE_MS);
  });
});
