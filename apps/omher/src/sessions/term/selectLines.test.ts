import { describe, expect, it } from "vitest";
import { collectSelectLines, type BufferLike } from "./selectLines";

function makeBuffer(entries: { text: string; wrapped?: boolean }[], viewportY: number): BufferLike {
  return {
    viewportY,
    length: entries.length,
    getLine(y: number) {
      const entry = entries[y];
      if (!entry) return undefined;
      return {
        isWrapped: Boolean(entry.wrapped),
        translateToString(trimRight = false) {
          return trimRight ? entry.text.replace(/\s+$/, "") : entry.text;
        },
      };
    },
  };
}

describe("collectSelectLines", () => {
  it("unwraps long lines split across narrow phone columns and preserves boundary spaces", () => {
    const buf = makeBuffer(
      [
        { text: "https://example.test/very/long/" },
        { text: "path/with/wrapped-segments   ", wrapped: true },
        { text: "word1 " },
        { text: "word2   ", wrapped: true },
        { text: "plain   " },
      ],
      0,
    );
    expect(collectSelectLines(buf, 5)).toEqual({
      lines: [
        "https://example.test/very/long/path/with/wrapped-segments",
        "word1 word2",
        "plain",
      ],
      moreAbove: 0,
    });
  });

  it("completes wrapped lines crossing the viewport edges and loads extra scrollback on demand", () => {
    const entries = Array.from({ length: 12 }, (_, i) => ({
      text: `row-${i}`,
      wrapped: i === 6 || i === 10,
    }));
    const initial = collectSelectLines(makeBuffer(entries, 6), 4, 0);
    // viewport starts on wrapped row-6 so it pulls row-5, and ends on row-9 whose continuation is row-10
    expect(initial).toEqual({
      lines: ["row-5row-6", "row-7", "row-8", "row-9row-10"],
      moreAbove: 0,
    });
    const expanded = collectSelectLines(makeBuffer(entries, 6), 4, 5);
    expect(expanded.moreAbove).toBe(4);
    expect(expanded.lines.slice(expanded.moreAbove)).toEqual(initial.lines);
    expect(expanded.lines[0]).toBe("row-1");
    expect(expanded.lines.at(-1)).toBe("row-9row-10");
  });

  it("only offers as much history as was frozen, even with a deeper live buffer", () => {
    const entries = Array.from({ length: 330 }, (_, i) => ({ text: `row-${i}` }));
    const snapshot = collectSelectLines(makeBuffer(entries, 310), 20, 200);
    expect(snapshot.moreAbove).toBe(200);
    expect(snapshot.lines[snapshot.moreAbove]).toBe("row-310");
  });

  it("handles empty buffers safely", () => {
    expect(collectSelectLines(makeBuffer([], 0), 20)).toEqual({ lines: [], moreAbove: 0 });
  });
});