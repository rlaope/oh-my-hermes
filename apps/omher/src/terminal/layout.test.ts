import { describe, expect, it } from "vitest";
import { AUTO_SPLIT_ASPECT, autoSplitDir, clampRatio, equalize, MAX_PANES, moveToEdge, neighbor, paneKey, panesOf, paneRects, parseLayout, removePane, resizePane, setRatioAt, splitLayout, stepPane, swapPanes, type Layout } from "./layout";

const key = (k: Partial<{ key: string; code: string; metaKey: boolean; ctrlKey: boolean; altKey: boolean; shiftKey: boolean; getModifierState: (m: string) => boolean }>) => ({ key: "", metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...k });

describe("a panel tab's pane layout", () => {
  it("splits a pane right or down, half each, and keeps reading order", () => {
    let l: Layout = { pane: 1 };
    l = splitLayout(l, 1, "row", 2)!;
    expect(l).toEqual({ dir: "row", ratio: 0.5, a: { pane: 1 }, b: { pane: 2 } });
    l = splitLayout(l, 2, "col", 3)!;
    expect(l).toEqual({ dir: "row", ratio: 0.5, a: { pane: 1 }, b: { dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } });
    expect(panesOf(l)).toEqual([1, 2, 3]);
    expect(splitLayout(l, 9, "row", 4)).toBeNull(); // no such pane
    expect(splitLayout(l, 1, "row", 3)).toBeNull(); // id already used
    expect(splitLayout({ pane: 1 }, 1, "col", 2, true)).toEqual({ dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 1 } }); // over it
  });

  it("holds at most four panes", () => {
    let l: Layout = { pane: 1 };
    for (let id = 2; id <= MAX_PANES; id++) l = splitLayout(l, id - 1, id % 2 ? "row" : "col", id)!;
    expect(panesOf(l)).toHaveLength(4);
    expect(splitLayout(l, 1, "row", 5)).toBeNull();
  });

  it("closing a pane gives its room to the part beside it, and names who takes the keyboard", () => {
    const l: Layout = { dir: "row", ratio: 0.3, a: { pane: 1 }, b: { dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
    expect(removePane(l, 1)).toEqual({ layout: { dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } }, heir: 2 });
    expect(removePane(l, 3)).toEqual({ layout: { dir: "row", ratio: 0.3, a: { pane: 1 }, b: { pane: 2 } }, heir: 2 });
    expect(removePane(l, 2).layout).toEqual({ dir: "row", ratio: 0.3, a: { pane: 1 }, b: { pane: 3 } });
    expect(removePane({ pane: 1 }, 1)).toEqual({ layout: null, heir: null });
    expect(removePane(l, 7)).toEqual({ layout: l, heir: null });
  });

  it("equalizes along each line of splits (three side by side get a third each)", () => {
    const l: Layout = { dir: "row", ratio: 0.8, a: { pane: 1 }, b: { dir: "row", ratio: 0.2, a: { pane: 2 }, b: { pane: 3 } } };
    const e = equalize(l);
    const r = paneRects(e);
    for (const id of [1, 2, 3]) expect(r.get(id)!.w).toBeCloseTo(1 / 3);
    // a split the other way stays half and half
    const m = equalize({ dir: "row", ratio: 0.9, a: { pane: 1 }, b: { dir: "col", ratio: 0.1, a: { pane: 2 }, b: { pane: 3 } } });
    expect(m).toMatchObject({ ratio: 0.5, b: { ratio: 0.5 } });
  });

  it("moves a divider by its path", () => {
    const l: Layout = { dir: "row", ratio: 0.5, a: { pane: 1 }, b: { dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
    expect(setRatioAt(l, "", 0.7)).toMatchObject({ ratio: 0.7, b: { ratio: 0.5 } });
    expect(setRatioAt(l, "b", 0.25)).toMatchObject({ ratio: 0.5, b: { ratio: 0.25 } });
  });

  it("keeps each side of a divider at its least size", () => {
    expect(clampRatio(0.01, 1000, 120)).toBeCloseTo(0.12);
    expect(clampRatio(0.99, 1000, 120)).toBeCloseTo(0.88);
    expect(clampRatio(0.4, 1000, 120)).toBe(0.4);
    expect(clampRatio(0.1, 200, 120)).toBe(0.5); // no room for both
    expect(clampRatio(NaN, 1000, 120)).toBe(0.5);
  });

  it("finds the pane beside the focused one in each direction", () => {
    // 1 | 2
    //   | 3
    const l: Layout = { dir: "row", ratio: 0.5, a: { pane: 1 }, b: { dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
    expect(neighbor(l, 1, "right")).toBe(2);
    expect(neighbor(l, 3, "left")).toBe(1);
    expect(neighbor(l, 2, "down")).toBe(3);
    expect(neighbor(l, 3, "up")).toBe(2);
    expect(neighbor(l, 1, "left")).toBeNull();
    expect(neighbor(l, 2, "right")).toBeNull();
  });

  it("reads the pane keys: ⌘D / ⌘⇧D / ⌘W / ⌘⌥arrows on macOS, Ctrl+Shift+D / Alt+Shift+D / Ctrl+Shift+W / Ctrl+Alt+arrows elsewhere", () => {
    expect(paneKey(key({ key: "d", code: "KeyD", metaKey: true }), true)).toEqual({ kind: "split", dir: "right" });
    expect(paneKey(key({ key: "D", code: "KeyD", metaKey: true, shiftKey: true }), true)).toEqual({ kind: "split", dir: "down" });
    expect(paneKey(key({ key: "ㅇ", code: "KeyD", metaKey: true }), true)).toEqual({ kind: "split", dir: "right" }); // Korean layout
    expect(paneKey(key({ key: "w", code: "KeyW", metaKey: true }), true)).toEqual({ kind: "close" });
    expect(paneKey(key({ key: "ArrowLeft", metaKey: true, altKey: true }), true)).toEqual({ kind: "focus", dir: "left" });
    expect(paneKey(key({ key: "d", code: "KeyD", ctrlKey: true }), true)).toBeNull(); // Ctrl+D is the shell's
    expect(paneKey(key({ key: "k", code: "KeyK", metaKey: true }), true)).toBeNull();
    expect(paneKey(key({ key: "d", code: "KeyD", ctrlKey: true }), false)).toBeNull(); // Ctrl+D off macOS: the shell's
    expect(paneKey(key({ key: "w", code: "KeyW", ctrlKey: true }), false)).toBeNull(); // Ctrl+W: the shell's
    expect(paneKey(key({ key: "D", code: "KeyD", ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "split", dir: "right" });
    expect(paneKey(key({ key: "D", code: "KeyD", altKey: true, shiftKey: true }), false)).toEqual({ kind: "split", dir: "down" });
    expect(paneKey(key({ key: "W", code: "KeyW", ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "close" });
    expect(paneKey(key({ key: "ArrowUp", ctrlKey: true, altKey: true }), false)).toEqual({ kind: "focus", dir: "up" });
  });

  it("reads the other pane keys: step, move, zoom, equalize (⌘] ⌘[ ⌘⇧⌥arrows ⌘⇧↩ ⌘⌃= / Ctrl+Tab Ctrl+Alt+Shift+arrows Ctrl+Shift+Enter Ctrl+Alt+=)", () => {
    expect(paneKey(key({ key: "]", code: "BracketRight", metaKey: true }), true)).toEqual({ kind: "step", step: 1 });
    expect(paneKey(key({ key: "[", code: "BracketLeft", metaKey: true }), true)).toEqual({ kind: "step", step: -1 });
    expect(paneKey(key({ key: "}", code: "BracketRight", metaKey: true, shiftKey: true }), true)).toBeNull(); // ⌘⇧] is the next session
    expect(paneKey(key({ key: "ArrowRight", metaKey: true, altKey: true, shiftKey: true }), true)).toEqual({ kind: "move", dir: "right" });
    expect(paneKey(key({ key: "Enter", metaKey: true, shiftKey: true }), true)).toEqual({ kind: "zoom" });
    expect(paneKey(key({ key: "Enter", metaKey: true }), true)).toBeNull();
    expect(paneKey(key({ key: "=", code: "Equal", metaKey: true, ctrlKey: true }), true)).toEqual({ kind: "equalize" });
    expect(paneKey(key({ key: "=", code: "Equal", metaKey: true }), true)).toBeNull(); // ⌘= stays the page's
    expect(paneKey(key({ key: "Tab", ctrlKey: true }), false)).toEqual({ kind: "step", step: 1 });
    expect(paneKey(key({ key: "Tab", ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "step", step: -1 });
    expect(paneKey(key({ key: "ArrowLeft", ctrlKey: true, altKey: true, shiftKey: true }), false)).toEqual({ kind: "move", dir: "left" });
    expect(paneKey(key({ key: "Enter", ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "zoom" });
    expect(paneKey(key({ key: "=", code: "Equal", ctrlKey: true, altKey: true }), false)).toEqual({ kind: "equalize" });
    expect(paneKey(key({ key: "Tab" }), false)).toBeNull();
    expect(paneKey(key({ key: "]", code: "BracketRight", ctrlKey: true }), false)).toBeNull(); // Ctrl+] is the program's
  });

  it("AltGr (read as Ctrl+Alt off macOS) types its character: } on French AZERTY, ~ Swiss, | Danish, never equalize", () => {
    const altGr = (k: string, code: string) => ({ ...key({ key: k, code, ctrlKey: true, altKey: true }), getModifierState: (m: string) => m === "AltGraph" });
    expect(paneKey(altGr("}", "Equal"), false)).toBeNull();
    expect(paneKey(altGr("~", "Equal"), false)).toBeNull();
    expect(paneKey(altGr("|", "Equal"), false)).toBeNull();
    // the layout's Ctrl+Alt on that key still types a character (no AltGraph state reported): not equalize either
    expect(paneKey(key({ key: "}", code: "Equal", ctrlKey: true, altKey: true }), false)).toBeNull();
    // AltGr itself on a key that says =: still the layout's
    expect(paneKey(altGr("=", "Equal"), false)).toBeNull();
    // a US layout's Ctrl+Alt+= (or +) evens them out as before
    expect(paneKey(key({ key: "=", code: "Equal", ctrlKey: true, altKey: true }), false)).toEqual({ kind: "equalize" });
    expect(paneKey({ ...key({ key: "+", code: "Equal", ctrlKey: true, altKey: true }), getModifierState: () => false }, false)).toEqual({ kind: "equalize" });
  });

  it("swaps two panes, steps through them in reading order, and reads a saved layout back checked", () => {
    const l: Layout = { dir: "row", ratio: 0.3, a: { pane: 1 }, b: { dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
    expect(panesOf(swapPanes(l, 1, 3))).toEqual([3, 2, 1]);
    expect(swapPanes(l, 1, 9)).toBe(l);
    expect(stepPane(l, 3, 1)).toBe(1);
    expect(stepPane(l, 1, -1)).toBe(3);
    expect(stepPane({ pane: 1 }, 1, 1)).toBeNull();
    expect(parseLayout(JSON.parse(JSON.stringify(l)))).toEqual(l);
    expect(parseLayout({ dir: "row", ratio: 0.5, a: { pane: 1 }, b: { pane: 1 } })).toBeNull();
    expect(parseLayout({ pane: 1.5 })).toBeNull();
    expect(parseLayout("x")).toBeNull();
  });

  describe("a pane moved to an edge of the whole layout", () => {
    /** Each pane's rect, rounded, for comparing shapes. */
    const shape = (l: Layout) => Object.fromEntries([...paneRects(l)].map(([id, r]) => [id, [r.x, r.y, r.w, r.h].map((v) => Math.round(v * 1000) / 1000)]));
    const row3: Layout = { dir: "row", ratio: 1 / 3, a: { pane: 1 }, b: { dir: "row", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };

    it("two panes: each side, and a no-op where it already is", () => {
      const two: Layout = { dir: "row", ratio: 0.5, a: { pane: 1 }, b: { pane: 2 } };
      expect(moveToEdge(two, 2, "down")).toEqual({ dir: "col", ratio: 0.5, a: { pane: 1 }, b: { pane: 2 } });
      expect(moveToEdge(two, 2, "up")).toEqual({ dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 1 } });
      expect(moveToEdge(two, 2, "left")).toEqual({ dir: "row", ratio: 0.5, a: { pane: 2 }, b: { pane: 1 } });
      expect(moveToEdge(two, 2, "right")).toBe(two);
      expect(moveToEdge(two, 1, "left")).toBe(two);
      expect(moveToEdge(two, 1, "right")).toEqual({ dir: "row", ratio: 0.5, a: { pane: 2 }, b: { pane: 1 } });
    });

    it("three columns: the middle one dragged down lies under the other two at full width, a third of the height", () => {
      const l = moveToEdge(row3, 2, "down");
      expect(shape(l)).toEqual({ 1: [0, 0, 0.5, 0.667], 3: [0.5, 0, 0.5, 0.667], 2: [0, 0.667, 1, 0.333] });
      expect(shape(moveToEdge(row3, 2, "up"))).toEqual({ 2: [0, 0, 1, 0.333], 1: [0, 0.333, 0.5, 0.667], 3: [0.5, 0.333, 0.5, 0.667] });
      expect(shape(moveToEdge(row3, 2, "left"))).toEqual({ 2: [0, 0, 0.333, 1], 1: [0.333, 0, 0.333, 1], 3: [0.667, 0, 0.333, 1] });
      expect(shape(moveToEdge(row3, 2, "right"))).toEqual({ 1: [0, 0, 0.333, 1], 3: [0.333, 0, 0.333, 1], 2: [0.667, 0, 0.333, 1] });
      // the first and last columns already are the whole left and right
      expect(moveToEdge(row3, 1, "left")).toBe(row3);
      expect(moveToEdge(row3, 3, "right")).toBe(row3);
    });

    it("the rest keeps its proportions: the room the pane left is shared, not given to one neighbour", () => {
      // 1 | 2 | 3 at a half, a quarter and a quarter: 2 goes down, 1 and 3 keep 2 : 1
      const l: Layout = { dir: "row", ratio: 0.5, a: { pane: 1 }, b: { dir: "row", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
      expect(shape(moveToEdge(l, 2, "down"))).toEqual({ 1: [0, 0, 0.667, 0.667], 3: [0.667, 0, 0.333, 0.667], 2: [0, 0.667, 1, 0.333] });
    });

    it("four panes in a 2x2 grid: one goes to each side at a quarter, the others keep their grid", () => {
      const grid: Layout = { dir: "row", ratio: 0.5, a: { dir: "col", ratio: 0.5, a: { pane: 1 }, b: { pane: 3 } }, b: { dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 4 } } };
      expect(shape(moveToEdge(grid, 4, "down"))).toEqual({ 1: [0, 0, 0.5, 0.375], 3: [0, 0.375, 0.5, 0.375], 2: [0.5, 0, 0.5, 0.75], 4: [0, 0.75, 1, 0.25] });
      expect(shape(moveToEdge(grid, 1, "up"))).toEqual({ 1: [0, 0, 1, 0.25], 3: [0, 0.25, 0.5, 0.75], 2: [0.5, 0.25, 0.5, 0.375], 4: [0.5, 0.625, 0.5, 0.375] });
      expect(shape(moveToEdge(grid, 1, "left"))).toEqual({ 1: [0, 0, 0.25, 1], 3: [0.25, 0, 0.375, 1], 2: [0.625, 0, 0.375, 0.5], 4: [0.625, 0.5, 0.375, 0.5] });
      expect(shape(moveToEdge(grid, 2, "right"))).toEqual({ 1: [0, 0, 0.375, 0.5], 3: [0, 0.5, 0.375, 0.5], 4: [0.375, 0, 0.375, 1], 2: [0.75, 0, 0.25, 1] });
      expect(panesOf(moveToEdge(grid, 3, "down"))).toHaveLength(4);
    });

    it("a pane along a whole edge deeper in the tree is already there; a missing pane or a lone one changes nothing", () => {
      // 1 | (2 | 3): 3 runs the whole right edge though the root's right part is not 3 alone
      const nested: Layout = { dir: "row", ratio: 0.5, a: { pane: 1 }, b: { dir: "row", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
      expect(moveToEdge(nested, 3, "right")).toBe(nested);
      // a full-width bottom row that is itself split is not one pane along the edge: its panes can still move there
      const bottom: Layout = { dir: "col", ratio: 0.5, a: { pane: 1 }, b: { dir: "row", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
      expect(shape(moveToEdge(bottom, 3, "down"))).toEqual({ 1: [0, 0, 1, 0.333], 2: [0, 0.333, 1, 0.333], 3: [0, 0.667, 1, 0.333] });
      expect(moveToEdge(nested, 9, "down")).toBe(nested);
      const one: Layout = { pane: 1 };
      expect(moveToEdge(one, 1, "down")).toBe(one);
    });
  });

  it("autoSplitDir picks row for wide panes and col for tall/square panes, falling back to row for invalid sizes", () => {
    expect(AUTO_SPLIT_ASPECT).toBe(1.25);
    expect(autoSplitDir({ w: 1250, h: 1000 })).toBe("row"); // exact aspect threshold
    expect(autoSplitDir({ w: 1600, h: 900 })).toBe("row"); // wide
    expect(autoSplitDir({ w: 1000, h: 1000 })).toBe("col"); // square
    expect(autoSplitDir({ w: 1249, h: 1000 })).toBe("col"); // just under threshold
    expect(autoSplitDir({ w: 600, h: 900 })).toBe("col"); // tall
    // degenerate / invalid dimensions fall back safely to "row"
    for (const bad of [{ w: 0, h: 500 }, { w: 500, h: 0 }, { w: 0, h: 0 }, { w: -100, h: 500 }, { w: 500, h: -100 }, { w: NaN, h: 500 }, { w: 500, h: Infinity }]) {
      expect(autoSplitDir(bad)).toBe("row");
    }
  });

  it("resizePane nudges the nearest matching-axis ancestor in the pressed direction, clamped to [0.15, 0.85]", () => {
    const twoRow: Layout = { dir: "row", ratio: 0.5, a: { pane: 1 }, b: { pane: 2 } };
    // right increases ratio, left decreases ratio regardless of whether target is in a or b
    expect(resizePane(twoRow, 1, "right")).toMatchObject({ ratio: expect.closeTo(0.56) });
    expect(resizePane(twoRow, 2, "right")).toMatchObject({ ratio: expect.closeTo(0.56) });
    expect(resizePane(twoRow, 1, "left")).toMatchObject({ ratio: expect.closeTo(0.44) });
    expect(resizePane(twoRow, 2, "left")).toMatchObject({ ratio: expect.closeTo(0.44) });
    // no matching vertical ancestor -> unchanged reference
    expect(resizePane(twoRow, 1, "up")).toBe(twoRow);
    expect(resizePane(twoRow, 1, "down")).toBe(twoRow);

    // nested: 1 | (2 / 3)
    const nested: Layout = { dir: "row", ratio: 0.5, a: { pane: 1 }, b: { dir: "col", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
    expect(resizePane(nested, 2, "down")).toMatchObject({ ratio: 0.5, b: { ratio: expect.closeTo(0.56) } });
    expect(resizePane(nested, 3, "up")).toMatchObject({ ratio: 0.5, b: { ratio: expect.closeTo(0.44) } });
    // horizontal resize on pane 2 walks past the inner col split to the outer row split
    expect(resizePane(nested, 2, "right")).toMatchObject({ ratio: expect.closeTo(0.56), b: { ratio: 0.5 } });
    expect(resizePane(nested, 1, "down")).toBe(nested);

    // same-axis nesting: 1 | (2 | 3) — pane 2 adjusts the nearest (inner) row split, not the outer
    const row3: Layout = { dir: "row", ratio: 0.4, a: { pane: 1 }, b: { dir: "row", ratio: 0.5, a: { pane: 2 }, b: { pane: 3 } } };
    expect(resizePane(row3, 2, "left", 0.1)).toMatchObject({ ratio: 0.4, b: { ratio: expect.closeTo(0.4) } });
    expect(resizePane(row3, 1, "right", 0.1)).toMatchObject({ ratio: expect.closeTo(0.5), b: { ratio: 0.5 } });

    // clamping to [0.15, 0.85]
    expect(resizePane({ dir: "row", ratio: 0.83, a: { pane: 1 }, b: { pane: 2 } }, 1, "right")).toMatchObject({ ratio: 0.85 });
    expect(resizePane({ dir: "col", ratio: 0.17, a: { pane: 1 }, b: { pane: 2 } }, 2, "up")).toMatchObject({ ratio: 0.15 });
    const atMax: Layout = { dir: "row", ratio: 0.85, a: { pane: 1 }, b: { pane: 2 } };
    expect(resizePane(atMax, 1, "right")).toBe(atMax);

    // missing target, lone pane, zero or non-finite delta -> unchanged
    expect(resizePane(twoRow, 9, "right")).toBe(twoRow);
    const lone: Layout = { pane: 1 };
    expect(resizePane(lone, 1, "right")).toBe(lone);
    expect(resizePane(twoRow, 1, "right", 0)).toBe(twoRow);
    expect(resizePane(twoRow, 1, "right", Number.NaN)).toBe(twoRow);
  });

  it("reads auto-split (⌘⇧\\ / Ctrl+Shift+\\) and keyboard resize (⌘⌃arrows / Alt+Shift+arrows)", () => {
    // macOS auto-split
    expect(paneKey(key({ key: "|", code: "Backslash", metaKey: true, shiftKey: true }), true)).toEqual({ kind: "auto-split" });
    expect(paneKey(key({ key: "₩", code: "Backslash", metaKey: true, shiftKey: true }), true)).toEqual({ kind: "auto-split" }); // Korean layout
    expect(paneKey(key({ key: "\\", metaKey: true, shiftKey: true }), true)).toEqual({ kind: "auto-split" });
    expect(paneKey(key({ key: "|", metaKey: true, shiftKey: true }), true)).toEqual({ kind: "auto-split" });
    expect(paneKey(key({ key: "\\", code: "Backslash", metaKey: true }), true)).toBeNull(); // needs Shift
    expect(paneKey(key({ key: "|", code: "IntlBackslash", metaKey: true, shiftKey: true }), true)).toBeNull();

    // Win/Linux auto-split
    expect(paneKey(key({ key: "|", code: "Backslash", ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "auto-split" });
    expect(paneKey(key({ key: "\\", ctrlKey: true, shiftKey: true }), false)).toEqual({ kind: "auto-split" });
    expect(paneKey(key({ key: "|", code: "Backslash", ctrlKey: true, altKey: true, shiftKey: true }), false)).toBeNull();

    // macOS resize: ⌘⌃←↑↓→
    expect(paneKey(key({ key: "ArrowLeft", metaKey: true, ctrlKey: true }), true)).toEqual({ kind: "resize", dir: "left" });
    expect(paneKey(key({ key: "ArrowRight", metaKey: true, ctrlKey: true }), true)).toEqual({ kind: "resize", dir: "right" });
    expect(paneKey(key({ key: "ArrowUp", metaKey: true, ctrlKey: true }), true)).toEqual({ kind: "resize", dir: "up" });
    expect(paneKey(key({ key: "ArrowDown", metaKey: true, ctrlKey: true }), true)).toEqual({ kind: "resize", dir: "down" });
    expect(paneKey(key({ key: "ArrowRight", metaKey: true, ctrlKey: true, shiftKey: true }), true)).toBeNull();
    expect(paneKey(key({ key: "ArrowRight", metaKey: true, ctrlKey: true, altKey: true }), true)).toBeNull();

    // Win/Linux resize: Alt+Shift+←↑↓→ (skipping AltGraph)
    expect(paneKey(key({ key: "ArrowLeft", altKey: true, shiftKey: true }), false)).toEqual({ kind: "resize", dir: "left" });
    expect(paneKey(key({ key: "ArrowDown", altKey: true, shiftKey: true }), false)).toEqual({ kind: "resize", dir: "down" });
    expect(paneKey(key({ key: "ArrowUp", altKey: true, shiftKey: true, ctrlKey: true }), false)).toEqual({ kind: "move", dir: "up" });
    expect(paneKey(key({ key: "ArrowRight", altKey: true, shiftKey: true, metaKey: true }), false)).toBeNull();
    expect(paneKey(key({ key: "ArrowRight", altKey: true, shiftKey: true, getModifierState: (m) => m === "AltGraph" }), false)).toBeNull();
  });

  it("optional Vim H/J/K/L pane focus and move keys work only when vimKeys is enabled, honor physical e.code, and skip AltGraph", () => {
    // OFF by default and when explicitly false
    expect(paneKey(key({ key: "h", code: "KeyH", metaKey: true, altKey: true }), true)).toBeNull();
    expect(paneKey(key({ key: "h", code: "KeyH", metaKey: true, altKey: true }), true, { vimKeys: false })).toBeNull();
    expect(paneKey(key({ key: "l", code: "KeyL", ctrlKey: true, altKey: true }), false)).toBeNull();
    expect(paneKey(key({ key: "L", code: "KeyL", ctrlKey: true, altKey: true, shiftKey: true }), false, { vimKeys: false })).toBeNull();

    // macOS ON: ⌘⌥H/J/K/L focus, ⌘⇧⌥H/J/K/L move
    const macDirs = [
      ["h", "KeyH", "left"],
      ["j", "KeyJ", "down"],
      ["k", "KeyK", "up"],
      ["l", "KeyL", "right"],
    ] as const;
    for (const [k, code, dir] of macDirs) {
      expect(paneKey(key({ key: k, code, metaKey: true, altKey: true }), true, { vimKeys: true })).toEqual({ kind: "focus", dir });
      expect(paneKey(key({ key: k.toUpperCase(), code, metaKey: true, altKey: true, shiftKey: true }), true, { vimKeys: true })).toEqual({ kind: "move", dir });
    }
    // Korean layout / macOS Option dead-key glyph via physical e.code
    expect(paneKey(key({ key: "ㅗ", code: "KeyH", metaKey: true, altKey: true }), true, { vimKeys: true })).toEqual({ kind: "focus", dir: "left" });
    expect(paneKey(key({ key: "∆", code: "KeyJ", metaKey: true, altKey: true, shiftKey: true }), true, { vimKeys: true })).toEqual({ kind: "move", dir: "down" });
    // fallback without e.code
    expect(paneKey(key({ key: "k", metaKey: true, altKey: true }), true, { vimKeys: true })).toEqual({ kind: "focus", dir: "up" });

    // Win/Linux ON: Ctrl+Alt+H/J/K/L focus, Ctrl+Alt+Shift+H/J/K/L move
    for (const [k, code, dir] of macDirs) {
      expect(paneKey(key({ key: k, code, ctrlKey: true, altKey: true }), false, { vimKeys: true })).toEqual({ kind: "focus", dir });
      expect(paneKey(key({ key: k.toUpperCase(), code, ctrlKey: true, altKey: true, shiftKey: true }), false, { vimKeys: true })).toEqual({ kind: "move", dir });
    }
    // Korean layout on Win/Linux
    expect(paneKey(key({ key: "ㅣ", code: "KeyL", ctrlKey: true, altKey: true }), false, { vimKeys: true })).toEqual({ kind: "focus", dir: "right" });
    // AltGraph rejected on Win/Linux (including European AltGr Latin characters when AltGraph flag is absent)
    const altGr = (k: string, code: string, shiftKey = false) =>
      key({ key: k, code, ctrlKey: true, altKey: true, shiftKey, getModifierState: (m) => m === "AltGraph" });
    expect(paneKey(altGr("h", "KeyH"), false, { vimKeys: true })).toBeNull();
    expect(paneKey(altGr("L", "KeyL", true), false, { vimKeys: true })).toBeNull();
    expect(paneKey(key({ key: "ł", code: "KeyL", ctrlKey: true, altKey: true }), false, { vimKeys: true })).toBeNull();
  });

  it("does not misinterpret non-QWERTY Latin letters (AZERTY ⌘Z / Dvorak ⌘E) via physical e.code", () => {
    // French AZERTY: physical KeyW produces 'z' — ⌘Z (Undo) / Ctrl+Shift+Z (Redo) must never close a pane
    expect(paneKey(key({ key: "z", code: "KeyW", metaKey: true }), true)).toBeNull();
    expect(paneKey(key({ key: "Z", code: "KeyW", ctrlKey: true, shiftKey: true }), false)).toBeNull();
    // Dvorak: physical KeyD produces 'e' — ⌘E must never split right
    expect(paneKey(key({ key: "e", code: "KeyD", metaKey: true }), true)).toBeNull();
  });
});
