import { describe, expect, it } from "vitest";
import { needsShown } from "./Needs";

describe("what the Needs list shows before +N more", () => {
  it("shows three entries in all, the restore question's entry among them, and counts the rest exactly", () => {
    // three asks and the restore entry: two asks fit beside it, one is left
    expect(needsShown(true, ["a", "b", "c"], [], [], false)).toEqual({ shown: ["a", "b"], shownOverlaps: [], shownPrs: [], more: 1 });
    // without it, the three fit
    expect(needsShown(false, ["a", "b", "c"], [], [], false)).toEqual({ shown: ["a", "b", "c"], shownOverlaps: [], shownPrs: [], more: 0 });
    // the restore entry, one ask, one pair, one pull request: the pull request waits
    expect(needsShown(true, ["a"], ["p"], ["r"], false)).toEqual({ shown: ["a"], shownOverlaps: ["p"], shownPrs: [], more: 1 });
    // two things beside it fit whole
    expect(needsShown(true, ["a"], [], ["r"], false)).toEqual({ shown: ["a"], shownOverlaps: [], shownPrs: ["r"], more: 0 });
    // "+N more" pressed: everything
    expect(needsShown(true, ["a", "b", "c"], ["p"], ["r"], true).more).toBe(0);
  });
});
