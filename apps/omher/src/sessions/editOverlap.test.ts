// The same-file warning (rule 64): paths made absolute against the row's folder and compared by `pathKey`; two rows
// overlap only on the same path within the window while both run; two worktrees of one repository never do; a
// dismissed pair stays quiet for its files and comes back for a new one; three rows on one file are three pairs,
// capped; the setting off clears everything at once.
import { afterEach, describe, expect, it } from "vitest";
import {
  absPath,
  clearOverlaps,
  dismissOverlap,
  EDITS_MAX,
  findOverlaps,
  marksOf,
  mergeEdits,
  noteEdits,
  OVERLAP_WINDOW_MS,
  overlapPairs,
  PAIRS_MAX,
  shownFiles,
  type HeldEdit,
} from "./editOverlap";
import { pathKey } from "./folders";
import { resetTermSettings, writeTermSettings } from "./term/settings";

const NOW = 1_800_000_000_000;
const MIN = 60_000;
const held = (cwd: string, edits: { path: string; at: number }[]): HeldEdit[] => mergeEdits([], edits, cwd, NOW);

afterEach(() => {
  clearOverlaps();
  resetTermSettings();
});

describe("absPath", () => {
  it("joins a relative path to the row's folder and folds . and ..", () => {
    expect(absPath("/home/u/proj", "src/app.ts")).toBe("/home/u/proj/src/app.ts");
    expect(absPath("/home/u/proj/", "./src/../lib//util.ts")).toBe("/home/u/proj/lib/util.ts");
    expect(absPath("/home/u/proj", "../other/x.ts")).toBe("/home/u/other/x.ts");
    expect(absPath("/home/u/proj", "/etc/../home/u/a.ts")).toBe("/home/u/a.ts");
    // never above the root
    expect(absPath("/", "../../a.ts")).toBe("/a.ts");
  });

  it("spells a Windows path with backslashes, and its key ignores case as Windows does", () => {
    expect(absPath("C:\\Users\\u\\proj", "src/app.ts")).toBe("C:\\Users\\u\\proj\\src\\app.ts");
    expect(absPath("C:\\Users\\u\\proj", "c:/users/U/proj/src/./app.ts")).toBe("c:\\users\\U\\proj\\src\\app.ts");
    expect(pathKey(absPath("C:\\Users\\u\\proj", "src/app.ts")!)).toBe(pathKey(absPath("D:\\x", "c:/users/U/proj/src/app.ts")!));
    expect(absPath("\\\\srv\\share\\proj", "..\\..\\a.ts")).toBe("\\\\srv\\share\\a.ts");
  });

  it("drops a relative path with no absolute folder, and an empty one (no guess)", () => {
    expect(absPath("", "src/app.ts")).toBeNull();
    expect(absPath("~/proj", "src/app.ts")).toBeNull();
    expect(absPath("/home/u", "")).toBeNull();
  });
});

describe("mergeEdits", () => {
  it("keeps one entry per file at its latest time, the newest 32, inside the window", () => {
    const many = Array.from({ length: 40 }, (_, i) => ({ path: `src/f${i}.ts`, at: NOW - i * 1000 }));
    const got = mergeEdits([], many, "/home/u/proj", NOW);
    expect(got).toHaveLength(EDITS_MAX);
    expect(got[0].path).toBe("/home/u/proj/src/f0.ts");
    // the same file again, later: one entry, the later time
    const again = mergeEdits(got, [{ path: "/home/u/proj/src/f5.ts", at: NOW }], "/home/u/proj", NOW);
    expect(again.filter((e) => e.path.endsWith("/f5.ts"))).toEqual([expect.objectContaining({ at: NOW })]);
    // older than the window: gone
    expect(mergeEdits([], [{ path: "a.ts", at: NOW - OVERLAP_WINDOW_MS }], "/p", NOW)).toEqual([]);
    // a time from a clock ahead counts as now
    expect(mergeEdits([], [{ path: "a.ts", at: NOW + 5 * MIN }], "/p", NOW)[0].at).toBe(NOW);
  });
});

describe("findOverlaps", () => {
  it("two rows in one folder that edited the same file overlap, each marked with the other", () => {
    const a = { id: "a", edits: held("/home/u/proj", [{ path: "src/app.ts", at: NOW - 2 * MIN }, { path: "src/only-a.ts", at: NOW - MIN }]) };
    const b = { id: "b", edits: held("/home/u/proj", [{ path: "/home/u/proj/src/app.ts", at: NOW - MIN }]) };
    for (const rows of [[a, b], [b, a]]) {
      const { pairs } = findOverlaps(rows, NOW);
      expect(pairs).toEqual([{ key: "a|b", a: "a", b: "b", files: [{ key: pathKey("/home/u/proj/src/app.ts"), path: "/home/u/proj/src/app.ts", aAt: NOW - 2 * MIN, bAt: NOW - MIN }], at: NOW - MIN }]);
      expect(marksOf(pairs, "a")).toEqual([{ path: "/home/u/proj/src/app.ts", other: "b", otherAt: NOW - MIN }]);
      expect(marksOf(pairs, "b")).toEqual([{ path: "/home/u/proj/src/app.ts", other: "a", otherAt: NOW - 2 * MIN }]);
    }
  });

  it("the same relative file in two worktrees of one repository is no overlap", () => {
    const a = { id: "a", edits: held("/home/u/proj", [{ path: "src/app.ts", at: NOW - MIN }]) };
    const b = { id: "b", edits: held("/home/u/proj-wt/feature", [{ path: "src/app.ts", at: NOW - MIN }]) };
    expect(findOverlaps([a, b], NOW).pairs).toEqual([]);
  });

  it("an edit outside the window counts for neither side", () => {
    const a = { id: "a", edits: held("/p", [{ path: "x.ts", at: NOW - MIN }]) };
    const b = { id: "b", edits: held("/p", [{ path: "x.ts", at: NOW - 9 * MIN }]) };
    expect(findOverlaps([a, b], NOW).pairs).toHaveLength(1);
    expect(findOverlaps([a, b], NOW + 2 * MIN).pairs).toEqual([]);
    expect(findOverlaps([b, a], NOW + 2 * MIN).pairs).toEqual([]);
  });

  it("three rows on one file are three pairs; many rows are capped at the latest pairs", () => {
    const rows = ["a", "b", "c"].map((id, i) => ({ id, edits: held("/p", [{ path: "x.ts", at: NOW - i * 1000 }]) }));
    expect(findOverlaps(rows, NOW).pairs.map((p) => p.key)).toEqual(["a|b", "a|c", "b|c"]);
    const lots = Array.from({ length: 10 }, (_, i) => ({ id: `r${i}`, edits: held("/p", [{ path: "x.ts", at: NOW - i * 1000 }]) }));
    const { pairs, live } = findOverlaps(lots, NOW);
    expect(pairs).toHaveLength(PAIRS_MAX);
    expect(live.size).toBe(45);
    expect(pairs[0].key).toBe("r0|r1");
  });

  it("a dismissed file stays out of its pair; a new file between the same pair shows alone", () => {
    const a = { id: "a", edits: held("/p", [{ path: "x.ts", at: NOW - MIN }, { path: "y.ts", at: NOW - MIN }]) };
    const b = { id: "b", edits: held("/p", [{ path: "x.ts", at: NOW - MIN }]) };
    const quiet = new Map([["a|b", new Set([pathKey("/p/x.ts")])]]);
    expect(findOverlaps([a, b], NOW, quiet).pairs).toEqual([]);
    const b2 = { id: "b", edits: held("/p", [{ path: "x.ts", at: NOW - MIN }, { path: "y.ts", at: NOW }]) };
    expect(findOverlaps([a, b2], NOW, quiet).pairs.map((p) => p.files.map((f) => f.path))).toEqual([["/p/y.ts"]]);
  });

  it("names three files and how many more", () => {
    expect(shownFiles([{ path: "/p/a.ts" }, { path: "C:\\p\\b.ts" }, { path: "/p/c.ts" }, { path: "/p/d.ts" }, { path: "/p/e.ts" }])).toEqual({ names: ["a.ts", "b.ts", "c.ts"], more: 2 });
    expect(shownFiles([{ path: "/p/a.ts" }])).toEqual({ names: ["a.ts"], more: 0 });
  });
});

describe("the store", () => {
  const rowsAt = (now: number, ...rows: { id: string; edits?: { path: string; at: number }[] }[]) =>
    noteEdits(rows.map((r) => ({ id: r.id, agent: "claude", cwd: "/p", edits: r.edits ?? [] })), now);
  const pairsNow = () => overlapPairs();

  it("keeps a row's edits across ticks, drops a row that ended, and clears when the setting goes off", () => {
    rowsAt(NOW, { id: "a", edits: [{ path: "x.ts", at: NOW - MIN }] }, { id: "b" });
    expect(pairsNow()).toEqual([]);
    // b edits x.ts on a later tick; a's earlier edit is still held although this tick sent none for it
    rowsAt(NOW + 1000, { id: "a" }, { id: "b", edits: [{ path: "/p/x.ts", at: NOW }] });
    expect(pairsNow().map((p) => p.key)).toEqual(["a|b"]);
    // dismissed: quiet for x.ts, on later ticks too
    dismissOverlap("a|b");
    expect(pairsNow()).toEqual([]);
    rowsAt(NOW + 2000, { id: "a" }, { id: "b" });
    expect(pairsNow()).toEqual([]);
    // a new file between the same pair: listed again, with that file only
    rowsAt(NOW + 3000, { id: "a", edits: [{ path: "y.ts", at: NOW + 3000 }] }, { id: "b", edits: [{ path: "y.ts", at: NOW + 2500 }] });
    expect(pairsNow().map((p) => p.files.map((f) => f.path))).toEqual([["/p/y.ts"]]);
    // the window passes: gone
    rowsAt(NOW + OVERLAP_WINDOW_MS + 5000, { id: "a" }, { id: "b" });
    expect(pairsNow()).toEqual([]);
    // b ended (no longer among the rows): gone
    rowsAt(NOW + 4000, { id: "a", edits: [{ path: "w.ts", at: NOW + 4000 }] }, { id: "b", edits: [{ path: "w.ts", at: NOW + 4000 }] });
    expect(pairsNow()).toHaveLength(1);
    rowsAt(NOW + 4500, { id: "a" });
    expect(pairsNow()).toEqual([]);
    // the setting off: nothing kept, nothing listed, even when edits keep coming
    rowsAt(NOW + 5000, { id: "a", edits: [{ path: "z.ts", at: NOW + 5000 }] }, { id: "c", edits: [{ path: "z.ts", at: NOW + 5000 }] });
    expect(pairsNow()).toHaveLength(1);
    writeTermSettings({ overlapWarn: false });
    expect(pairsNow()).toEqual([]);
    rowsAt(NOW + 6000, { id: "a", edits: [{ path: "z.ts", at: NOW + 6000 }] }, { id: "c", edits: [{ path: "z.ts", at: NOW + 6000 }] });
    expect(pairsNow()).toEqual([]);
  });
});
