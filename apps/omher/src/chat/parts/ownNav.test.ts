import { describe, expect, it } from "vitest";
import { OWN_SLACK, ownTarget } from "./ownNav";

// four own messages whose rows' middles sit at these heights of the column
const MIDS = [100, 600, 1400, 2200];

describe("ownTarget", () => {
  it("from the reading position: up is the last above the view's middle, down the first below it", () => {
    expect(ownTarget(MIDS, 1000, -1, false)).toBe(1);
    expect(ownTarget(MIDS, 1000, -1, true)).toBe(2);
    // at the bottom of the chat, the newest above the middle first
    expect(ownTarget(MIDS, 2400, -1, false)).toBe(3);
  });

  it("a message already in the middle is the one being read: up and down go past it", () => {
    expect(ownTarget(MIDS, 1400, -1, false)).toBe(1);
    expect(ownTarget(MIDS, 1400, -1, true)).toBe(3);
    expect(ownTarget(MIDS, 1400 + OWN_SLACK - 1, -1, false)).toBe(1);
  });

  it("at either end it stays put", () => {
    expect(ownTarget(MIDS, 50, -1, false)).toBeNull();
    expect(ownTarget(MIDS, 2300, -1, true)).toBeNull();
    expect(ownTarget(MIDS, 100, 0, false)).toBeNull();
    expect(ownTarget(MIDS, 2200, 3, true)).toBeNull();
    expect(ownTarget([], 500, -1, false)).toBeNull();
    expect(ownTarget([], 500, -1, true)).toBeNull();
  });

  it("steps from the message the last move went to, wherever the scroll is mid-way", () => {
    // the view is still on its way to message 2 (its middle reads 900): the next press goes on from 2
    expect(ownTarget(MIDS, 900, 2, false)).toBe(1);
    expect(ownTarget(MIDS, 900, 2, true)).toBe(3);
    // a stale index past the list reads the position instead
    expect(ownTarget(MIDS, 1000, 9, true)).toBe(2);
  });
});
