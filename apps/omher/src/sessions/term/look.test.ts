import { describe, expect, it } from "vitest";
import type { Terminal } from "@xterm/xterm";
import { applyLook, DARK_BG_MIN_CONTRAST, emptyCanvas, GPU_OPTIONS, LIGHT_BG_MIN_CONTRAST, seeThroughCells, snapBlockGlyphs, termContrast, termFont, termOptions, trueOpacity } from "./look";
import { SAMPLE_COLS, SAMPLE_ROWS, SAMPLE_SELECT, SAMPLE_WIDE_COLS, termSample } from "./look-sample";
import { TERM_DEFAULTS, type TermSettings } from "./settings";
import { TERM_THEMES, termThemeById } from "./themes";

const dark = termThemeById("omher-dark")!.theme;
const light = termThemeById("omher-light")!.theme;

describe("a terminal's look", () => {
  it("with nothing changed, a terminal starts in the bundled JetBrains Mono at 13px (Otty's), the other options as before", () => {
    expect(termOptions(dark, TERM_DEFAULTS)).toEqual({
      fontFamily: '"JetBrains Mono", "Symbols Nerd Font Mono", monospace',
      fontSize: 13,
      lineHeight: 1.2,
      cursorStyle: "block",
      cursorInactiveStyle: "outline",
      cursorBlink: true,
      allowProposedApi: true,
      scrollback: 5000,
      minimumContrastRatio: 4.5,
      drawBoldTextInBrightColors: true,
      macOptionIsMeta: true,
      macOptionClickForcesSelection: true,
      rescaleOverlappingGlyphs: true,
      vtExtensions: { kittyKeyboard: true },
      theme: dark,
    });
  });

  it("Option+drag selects inside a program that reports the mouse; wide glyphs fit their cell; the GPU renderer draws box and Powerline glyphs itself", () => {
    expect(termOptions(dark, TERM_DEFAULTS)).toMatchObject({ macOptionClickForcesSelection: true, rescaleOverlappingGlyphs: true });
    // both whatever Option sends
    expect(termOptions(dark, { ...TERM_DEFAULTS, optionIsMeta: false })).toMatchObject({ macOptionClickForcesSelection: true, macOptionIsMeta: false });
    expect(GPU_OPTIONS).toEqual({ customGlyphs: true });
  });

  it("the GPU renderer's block elements are filled on whole device pixels: a 7 px cell's halves tile with no half-covered column", () => {
    const calls: number[][] = [];
    const ctx = { fillRect: (...a: number[]) => void calls.push(a) };
    const addon = { _renderer: { _charAtlas: { _tmpCtx: ctx } } };
    expect(snapBlockGlyphs(addon)).toBe(true);
    // ▐ then ▌ in a 7 px cell (the add-on fills x at eighths: 3.5 px)
    ctx.fillRect(2 + 4 * (7 / 8), 2, 4 * (7 / 8), 20);
    ctx.fillRect(2, 2, 4 * (7 / 8), 20);
    expect(calls).toEqual([
      [6, 2, 3, 20],
      [2, 2, 4, 20],
    ]);
    // the two halves meet on one whole pixel edge and together fill the cell
    expect(calls[1]![0]! + calls[1]![2]!).toBe(calls[0]![0]);
    // an eighth of a narrow cell is never drawn away
    calls.length = 0;
    ctx.fillRect(2, 2, 7 / 8, 20);
    expect(calls[0]![2]).toBe(1);
    // once per canvas; another xterm (no such fields) is left alone
    expect(snapBlockGlyphs(addon)).toBe(false);
    expect(snapBlockGlyphs({})).toBe(false);
  });

  it("the GPU renderer adds up a letter's opacity once", () => {
    const set: number[][] = [];
    const gl = { SRC_ALPHA: 770, ONE_MINUS_SRC_ALPHA: 771, ONE: 1, blendFuncSeparate: (...by: number[]) => void set.push(by) };
    trueOpacity({ _renderer: { _gl: gl } });
    expect(set).toEqual([[770, 771, 1, 771]]);
    // another xterm, without the field, is left alone
    for (const other of [{}, { _renderer: {} }, { _renderer: { _gl: {} } }]) expect(() => trueOpacity(other)).not.toThrow();
  });

  it("the GPU renderer starts each drawing on an empty canvas", () => {
    const did: unknown[] = [];
    const gl = { COLOR_BUFFER_BIT: 16384, clearColor: (...c: number[]) => void did.push(c), clear: (what: number) => void did.push(what) };
    const rects = { renderBackgrounds: () => void did.push("backgrounds") };
    emptyCanvas({ _renderer: { _gl: gl, _rectangleRenderer: { value: rects } } });
    rects.renderBackgrounds();
    expect(did).toEqual([[0, 0, 0, 0], 16384, "backgrounds"]);
    // another xterm, without the fields, is left alone
    for (const other of [{}, { _renderer: { _gl: gl } }, { _renderer: { _gl: {}, _rectangleRenderer: { value: { renderBackgrounds: 1 } } } }]) expect(() => emptyCanvas(other)).not.toThrow();
  });

  it("the GPU renderer fills no box behind a dim, italic or underlined cell while the terminal's background is clear", () => {
    const [INVERSE, DIM, RGB] = [0x4000000, 0x8000000, 0x3000000];
    const rects = {
      _bgFloat: new Float32Array([0.1, 0.1, 0.1, 0]),
      // as the add-on writes a rectangle: its eighth number is the opacity, always 1
      _updateRectangle: (v: { attributes: Float32Array }, offset: number, ..._: number[]) => void v.attributes.fill(1, offset, offset + 8),
    };
    const own = rects._updateRectangle;
    const addon = { _renderer: { _rectangleRenderer: { value: rects } } };
    seeThroughCells(addon);
    const hooked = rects._updateRectangle;
    expect(hooked).not.toBe(own);
    seeThroughCells(addon);
    expect(rects._updateRectangle).toBe(hooked); // once
    const opacity = (fg: number, bg: number) => {
      const v = { attributes: new Float32Array(24) };
      rects._updateRectangle(v, 8, fg, bg, 0, 4, 0);
      expect([...v.attributes.slice(8, 15)]).toEqual([1, 1, 1, 1, 1, 1, 1]);
      return v.attributes[15];
    };
    expect(opacity(0, DIM)).toBe(0);
    expect(opacity(RGB | 0xff0000, DIM)).toBe(0);
    // a background of the cell's own (a program's, the selection's) and an inverse cell stay filled
    expect([opacity(0, DIM | RGB | 0x203040), opacity(0, DIM | 0x1000004), opacity(INVERSE, DIM)]).toEqual([1, 1, 1]);
    // no gradient or picture: the terminal's background is opaque, and so is everything on it
    rects._bgFloat = new Float32Array([0.1, 0.1, 0.1, 1]);
    expect(opacity(0, DIM)).toBe(1);
    // another xterm, without these fields, is left alone
    for (const other of [{}, { _renderer: { _rectangleRenderer: {} } }, { _renderer: { _rectangleRenderer: { value: { _updateRectangle: 1 } } } }]) {
      const was = JSON.stringify(other);
      seeThroughCells(other);
      expect(JSON.stringify(other)).toBe(was);
    }
    const noColour = { _updateRectangle: own };
    seeThroughCells({ _renderer: { _rectangleRenderer: { value: noColour } } });
    expect(noColour._updateRectangle).toBe(own);
  });

  it("the Kitty keyboard protocol follows its setting, on a new terminal and on an open one", () => {
    expect(termOptions(dark, { ...TERM_DEFAULTS, kittyKeys: false }).vtExtensions).toEqual({ kittyKeyboard: false });
    const options: Record<string, unknown> = {};
    const term = { options } as unknown as Terminal;
    applyLook(term, dark, { ...TERM_DEFAULTS, kittyKeys: false });
    expect(options.vtExtensions).toEqual({ kittyKeyboard: false });
    applyLook(term, dark, TERM_DEFAULTS);
    expect(options.vtExtensions).toEqual({ kittyKeyboard: true });
  });

  it("bold text takes the theme's bright colour, except on a theme whose bright slots are greys (Solarized), where it keeps its own", () => {
    for (const th of TERM_THEMES) {
      const keeps = th.id === "solarized-dark" || th.id === "solarized-light";
      expect(termOptions(th.theme, TERM_DEFAULTS).drawBoldTextInBrightColors, th.name).toBe(!keeps);
    }
    // an open terminal takes it with the theme
    const options: Record<string, unknown> = {};
    const term = { options } as unknown as Terminal;
    applyLook(term, termThemeById("solarized-light")!.theme, TERM_DEFAULTS);
    expect(options.drawBoldTextInBrightColors).toBe(false);
    applyLook(term, termThemeById("dracula")!.theme, TERM_DEFAULTS);
    expect(options.drawBoldTextInBrightColors).toBe(true);
  });

  it("maps every setting to its xterm option", () => {
    const s: TermSettings = {
      ...TERM_DEFAULTS,
      fontFamily: "Menlo",
      fontSize: 16,
      lineHeight: 1.5,
      cursorStyle: "bar",
      cursorBlink: false,
      scrollback: 25000,
      contrast: "theme",
      optionIsMeta: false,
    };
    expect(termOptions(light, s)).toMatchObject({
      fontFamily: '"Menlo", "JetBrains Mono", "Symbols Nerd Font Mono", monospace',
      fontSize: 16,
      lineHeight: 1.5,
      cursorStyle: "bar",
      cursorInactiveStyle: "bar",
      cursorBlink: false,
      scrollback: 25000,
      minimumContrastRatio: 1,
      macOptionIsMeta: false,
      theme: light,
    });
    expect(termOptions(dark, { ...s, cursorStyle: "underline" })).toMatchObject({ cursorStyle: "underline", cursorInactiveStyle: "underline" });
  });

  it("minimum contrast follows the background: 4.5 on a light one, 3 on a dark one; High is 4.5 and As the theme is 1", () => {
    expect([LIGHT_BG_MIN_CONTRAST, DARK_BG_MIN_CONTRAST]).toEqual([4.5, 3]);
    expect(termContrast("#ffffff", "auto")).toBe(4.5);
    expect(termContrast("#fdf6e3", "auto")).toBe(4.5);
    expect(termContrast("#0b090d", "auto")).toBe(3);
    expect(termContrast("#282a36", "auto")).toBe(3);
    // a background that cannot be read counts as dark
    expect(termContrast(undefined, "auto")).toBe(3);
    for (const bg of ["#ffffff", "#0b090d", undefined]) {
      expect(termContrast(bg, "high")).toBe(4.5);
      expect(termContrast(bg, "theme")).toBe(1);
    }
    // by the theme's background, not by the app theme: every catalog theme gets the floor its kind calls for
    for (const t of TERM_THEMES) expect(termOptions(t.theme, { ...TERM_DEFAULTS, contrast: "auto" }).minimumContrastRatio, t.name).toBe(t.kind === "light" ? 4.5 : 3);
  });

  it("puts the person's fonts first, each quoted, then the bundled fonts, with the app's monospace stack behind", () => {
    expect(termFont("", "M")).toBe('"JetBrains Mono", "Symbols Nerd Font Mono", M');
    expect(termFont("   ", "M")).toBe('"JetBrains Mono", "Symbols Nerd Font Mono", M');
    // a bundled name the person typed is not repeated
    expect(termFont("jetbrains mono", "M")).toBe('"jetbrains mono", "Symbols Nerd Font Mono", M');
    expect(termFont(`'Fira  Code' , "Menlo",monospace,`, "M")).toBe('"Fira Code", "Menlo", monospace, "JetBrains Mono", "Symbols Nerd Font Mono", M');
    // a half-typed list is still a valid one
    expect(termFont('"Fira Co', "M")).toBe('"Fira Co", "JetBrains Mono", "Symbols Nerd Font Mono", M');
  });

  it("applies the look again to an open terminal: every option, the scrollback limit too", () => {
    const options: Record<string, unknown> = { scrollback: 5000 };
    const term = { options } as unknown as Terminal;
    const s: TermSettings = { ...TERM_DEFAULTS, fontFamily: "Menlo", fontSize: 18, lineHeight: 1.4, cursorStyle: "underline", cursorBlink: false, scrollback: 50000, contrast: "auto", optionIsMeta: false };
    applyLook(term, light, s);
    expect(options).toEqual({
      scrollback: 50000,
      theme: light,
      fontFamily: '"Menlo", "JetBrains Mono", "Symbols Nerd Font Mono", monospace',
      fontSize: 18,
      lineHeight: 1.4,
      cursorStyle: "underline",
      cursorInactiveStyle: "underline",
      cursorBlink: false,
      minimumContrastRatio: 4.5,
      drawBoldTextInBrightColors: true,
      macOptionIsMeta: false,
      vtExtensions: { kittyKeyboard: true },
    });
    applyLook(term, dark, { ...s, contrast: "auto" });
    expect(options.minimumContrastRatio).toBe(3);
  });

  it("sets the padding and the theme's background on the box the terminal sits in", () => {
    const vars = new Map<string, string>();
    const wrap = { style: { setProperty: (k: string, v: string) => void vars.set(k, v), removeProperty: (k: string) => void vars.delete(k) } };
    const term = { options: {}, element: { closest: (sel: string) => (sel.includes(".term-wrap") ? wrap : null) } } as unknown as Terminal;
    applyLook(term, termThemeById("dracula")!.theme, { ...TERM_DEFAULTS, padding: 8 });
    expect(Object.fromEntries(vars)).toEqual({ "--term-pad": "8px", "--term-bg": "#282a36" });
    applyLook(term, {}, { ...TERM_DEFAULTS, padding: 0 });
    expect(Object.fromEntries(vars)).toEqual({ "--term-pad": "0px" });
  });
});

describe("the preview's sample output", () => {
  // SGR codes the sample uses, by line
  const sample = termSample();
  const codes = new Set([...sample.matchAll(/\x1b\[([\d;]+)m/g)].flatMap((m) => m[1].split(";").map(Number)));

  it("uses all eight normal and all eight bright colours, bold and dim", () => {
    for (let i = 0; i < 8; i++) {
      expect(codes.has(40 + i), `normal ${i}`).toBe(true);
      expect(codes.has(100 + i), `bright ${i}`).toBe(true);
    }
    expect(codes.has(1)).toBe(true);
    expect(codes.has(2)).toBe(true);
  });

  it("selects text that is where it says: inside the sample, on the row and column named", () => {
    const rows = sample.split("\r\n").map((l) => l.replace(/\x1b\[[\d;]*m/g, ""));
    expect(rows).toHaveLength(SAMPLE_ROWS);
    expect(rows[SAMPLE_SELECT.row].slice(SAMPLE_SELECT.col, SAMPLE_SELECT.col + SAMPLE_SELECT.length)).toBe("src/theme.ts");
    // no line is wider than the width the preview says it needs
    expect(Math.max(...rows.map((r) => [...r].length))).toBeLessThanOrEqual(SAMPLE_COLS);
  });

  it("a wide preview gets a second pane beside the same lines: nothing wraps, the selection stays where it was", () => {
    expect(termSample(SAMPLE_WIDE_COLS - 1)).toBe(sample);
    const wide = termSample(SAMPLE_WIDE_COLS);
    const rows = wide.split("\r\n");
    expect(rows).toHaveLength(SAMPLE_ROWS);
    const plain = (s: string) => s.replace(/\x1b\[[\d;]*m/g, "").replace(/\x1b[78]/g, "");
    const narrow = sample.split("\r\n");
    let widest = 0;
    for (const [i, row] of rows.entries()) {
      // the first pane is the narrow sample's line, untouched; the second starts at one fixed column
      const [left, right, ...more] = row.split(/\x1b\[(?:\d+)G/);
      expect(more).toEqual([]);
      expect(left.replace(/\x1b7$/, "")).toBe(narrow[i]);
      const col = Number(/\x1b\[(\d+)G/.exec(row)![1]);
      expect(col).toBeGreaterThan(SAMPLE_COLS + 1);
      expect(plain(right).startsWith("│")).toBe(true);
      widest = Math.max(widest, col - 1 + [...plain(right)].length);
    }
    expect(widest).toBeLessThanOrEqual(SAMPLE_WIDE_COLS);
    // the second pane uses the width: its longest line ends in the last tenth of the columns it asks for
    expect(widest).toBeGreaterThanOrEqual(SAMPLE_WIDE_COLS * 0.9);
    // the cursor is put back on the prompt after the last divider
    expect(wide.endsWith("\x1b8")).toBe(true);
  });
});
