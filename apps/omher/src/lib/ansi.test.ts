import { describe, expect, it } from "vitest";
import { applySgr, color256, hasEscapes, headLines, lineCount, parseAnsi, readableRgb, RGB_CONTRAST, rgbContrast, stripAnsi, type AnsiSpan } from "./ansi";

const E = "\x1b";
const spans = (t: string, cap?: number): AnsiSpan[] => parseAnsi(t, cap).spans;

describe("parseAnsi", () => {
  it("plain text is one span with no style", () => {
    expect(parseAnsi("hello\nworld")).toEqual({ spans: [{ text: "hello\nworld", style: {} }], cut: false });
    expect(parseAnsi("")).toEqual({ spans: [], cut: false });
  });

  it("reads the 16 colours, bright ones as 8–15, and backgrounds", () => {
    expect(spans(`${E}[31mred${E}[0m ${E}[92mgreen${E}[44mon blue`)).toEqual([
      { text: "red", style: { fg: { i: 1 } } },
      { text: " ", style: {} },
      { text: "green", style: { fg: { i: 10 } } },
      { text: "on blue", style: { fg: { i: 10 }, bg: { i: 4 } } },
    ]);
    expect(spans(`${E}[103mx`)).toEqual([{ text: "x", style: { bg: { i: 11 } } }]);
  });

  it("nests styles: each code adds to what is set, a partial reset clears only its own", () => {
    expect(spans(`${E}[1mb${E}[3mbi${E}[4mbiu${E}[22mi u${E}[23m${E}[24mplain? no${E}[39m`)).toEqual([
      { text: "b", style: { bold: true } },
      { text: "bi", style: { bold: true, italic: true } },
      { text: "biu", style: { bold: true, italic: true, underline: true } },
      { text: "i u", style: { italic: true, underline: true } },
      { text: "plain? no", style: {} },
    ]);
    expect(spans(`${E}[2;33mdim yellow${E}[22mbright`)).toEqual([
      { text: "dim yellow", style: { dim: true, fg: { i: 3 } } },
      { text: "bright", style: { fg: { i: 3 } } },
    ]);
  });

  it("reads 38;5;n through the theme's 16, the cube and the gray ramp", () => {
    expect(spans(`${E}[38;5;9mx`)[0].style).toEqual({ fg: { i: 9 } });
    expect(spans(`${E}[38;5;196mx`)[0].style).toEqual({ fg: { rgb: "rgb(255,0,0)" } });
    expect(spans(`${E}[48;5;21mx`)[0].style).toEqual({ bg: { rgb: "rgb(0,0,255)" } });
    expect(spans(`${E}[38;5;232mx`)[0].style).toEqual({ fg: { rgb: "rgb(8,8,8)" } });
    expect(spans(`${E}[38;5;255mx`)[0].style).toEqual({ fg: { rgb: "rgb(238,238,238)" } });
    expect(color256(256)).toBeNull();
  });

  it("reads 38;2;r;g;b, and the colon forms", () => {
    expect(spans(`${E}[38;2;12;200;99mx`)[0].style).toEqual({ fg: { rgb: "rgb(12,200,99)" } });
    expect(spans(`${E}[48;2;1;2;3;1mx`)[0].style).toEqual({ bg: { rgb: "rgb(1,2,3)" }, bold: true });
    expect(spans(`${E}[38:2::10:20:30mx`)[0].style).toEqual({ fg: { rgb: "rgb(10,20,30)" } });
    expect(spans(`${E}[38:5:4mx`)[0].style).toEqual({ fg: { i: 4 } });
    // malformed colours change nothing and do not eat the codes after them as colours
    expect(spans(`${E}[38;2;300;0;0mx`)[0].style).toEqual({});
    expect(applySgr({}, "38;5")).toEqual({});
  });

  it("a reset leaves no colour behind: nothing bleeds past it", () => {
    const got = spans(`${E}[1;31;44;3;4mall${E}[0mnone${E}[mnone too`);
    expect(got).toEqual([
      { text: "all", style: { bold: true, fg: { i: 1 }, bg: { i: 4 }, italic: true, underline: true } },
      { text: "nonenone too", style: {} },
    ]);
  });

  it("drops every other escape sequence and control character rather than showing it", () => {
    const t = `a${E}[2Kb${E}[1;5Hc${E}]0;window title\x07d${E}]8;;https://x.example${E}\\e${E}]8;;${E}\\f${E}(Bg${E}7h${E}Pq#data${E}\\i\x07\x08\rj\tk${E}[?25lm`;
    expect(stripAnsi(t)).toBe("abcdefghij\tkm");
    expect(spans(`${E}[31;1;5;7mx`)[0].style).toEqual({ fg: { i: 1 }, bold: true });
    // a private CSI ending in m is not a colour code
    expect(spans(`${E}[>4;2mx`)).toEqual([{ text: "x", style: {} }]);
    // C1 controls and a C1 CSI
    expect(stripAnsi("a\x85b\x9b31mc")).toBe("abc");
    expect(spans("\x9b32mok")).toEqual([{ text: "ok", style: { fg: { i: 2 } } }]);
  });

  it("parses only up to the cap; a sequence split across it is dropped whole", () => {
    const t = `abc${E}[38;5;196mdef`;
    // the cap falls inside the sequence: what precedes it, nothing of the sequence
    for (let cap = 4; cap < 3 + 11; cap++) expect(parseAnsi(t, cap)).toEqual({ spans: [{ text: "abc", style: {} }], cut: true });
    expect(parseAnsi(t, 3 + 11 + 2)).toEqual({ spans: [{ text: "abc", style: {} }, { text: "de", style: { fg: { rgb: "rgb(255,0,0)" } } }], cut: true });
    expect(parseAnsi("x".repeat(10), 4)).toEqual({ spans: [{ text: "xxxx", style: {} }], cut: true });
    // an ESC as the last character before the cap
    expect(parseAnsi(`ab${E}[0m`, 3).spans).toEqual([{ text: "ab", style: {} }]);
    // a sequence cut by the end of the text is dropped too
    expect(stripAnsi(`ok${E}[38;5`)).toBe("ok");
  });

  it("a string sequence that never ends loses only its introducer; the rest is read on", () => {
    // a result clipped inside an OSC 8 link: what follows, up to the clip line, stays
    expect(stripAnsi(`see ${E}]8;;https://x.example/docs\n… (812 more bytes)`)).toBe("see 8;;https://x.example/docs\n… (812 more bytes)");
    // another escape ends it (as a terminal does): the colour after it and the clip line stay
    const clipped = `see ${E}]8;;https://x.example/docs\n${E}[31mred${E}[0m\n… (812 more bytes)`;
    expect(stripAnsi(clipped)).toBe("see red\n… (812 more bytes)");
    expect(spans(clipped).find((x) => x.text === "red")?.style).toEqual({ fg: { i: 1 } });
    // no other escape after it at all
    expect(stripAnsi(`a${E}]0;title with no end`)).toBe("a0;title with no end");
    for (const intro of ["P", "X", "^", "_"]) expect(stripAnsi(`a${E}${intro}data`), intro).toBe("adata");
    // one that does end is still dropped whole, and one split by the cap too
    expect(stripAnsi(`a${E}]0;t\x07b`)).toBe("ab");
    expect(parseAnsi(`a${E}]0;title${E}\\b`, 6).spans).toEqual([{ text: "a", style: {} }]);
  });

  it("an ESC with no final byte keeps the character after it: a newline, a non-ASCII letter", () => {
    expect(stripAnsi(`one${E}\ntwo`)).toBe("one\ntwo");
    expect(stripAnsi(`${E}한글`)).toBe("한글");
    expect(stripAnsi(`a${E} \nb`)).toBe("a \nb");
    expect(lineCount(spans(`x${E}\ny`))).toBe(2);
    // a real two-byte escape still goes
    expect(stripAnsi(`a${E}7b${E}=c`)).toBe("abc");
    // an ESC at the very end of the text
    expect(stripAnsi(`ok${E}`)).toBe("ok");
  });

  it("merges neighbours of the same style", () => {
    expect(spans(`${E}[31ma${E}[31mb${E}[0m${E}[0mc`)).toEqual([
      { text: "ab", style: { fg: { i: 1 } } },
      { text: "c", style: {} },
    ]);
  });
});

describe("hasEscapes", () => {
  it("tells text with codes from plain text", () => {
    expect(hasEscapes("plain\ttext\n")).toBe(false);
    expect(hasEscapes(`${E}[31mx`)).toBe(true);
    expect(hasEscapes("a\rb")).toBe(true);
  });
});

describe("headLines", () => {
  it("keeps the first n lines and the styles that reach them", () => {
    const all = parseAnsi(`one\n${E}[31mtwo\nthree${E}[0m\nfour\n`).spans;
    expect(lineCount(all)).toBe(4);
    expect(headLines(all, 1)).toEqual([{ text: "one", style: {} }]);
    expect(headLines(all, 3)).toEqual([
      { text: "one\n", style: {} },
      { text: "two\nthree", style: { fg: { i: 1 } } },
    ]);
    expect(headLines(all, 9)).toEqual(all);
    expect(lineCount([])).toBe(0);
  });
});

describe("readableRgb", () => {
  const ch = (rgb: string) => rgb.match(/\d+/g)!.map(Number);
  const BG = { dark: [11, 9, 13], light: [255, 255, 255] } as const;
  const fg = (sgr: string) => {
    const c = spans(`${E}[${sgr}mx`)[0].style.fg;
    return c && "rgb" in c ? c.rgb : "";
  };

  it("lifts black on the dark theme and keeps it on the light one", () => {
    for (const sgr of ["38;5;16", "38;2;0;0;0"]) {
      const dark = readableRgb(fg(sgr), "dark");
      expect(dark, sgr).not.toBe("rgb(0,0,0)");
      expect(rgbContrast(ch(dark), [...BG.dark]), sgr).toBeGreaterThanOrEqual(RGB_CONTRAST.dark);
      expect(readableRgb(fg(sgr), "light"), sgr).toBe("rgb(0,0,0)");
    }
  });

  it("darkens white on the light theme and keeps it on the dark one", () => {
    const white = fg("38;5;231");
    expect(white).toBe("rgb(255,255,255)");
    expect(readableRgb(white, "dark")).toBe(white);
    const light = readableRgb(white, "light");
    expect(rgbContrast(ch(light), [...BG.light])).toBeGreaterThanOrEqual(RGB_CONTRAST.light);
  });

  it("every grey of the ramp reads in both themes; one that already did is unchanged", () => {
    for (let n = 232; n <= 255; n++) {
      const grey = fg(`38;5;${n}`);
      for (const theme of ["dark", "light"] as const) {
        const got = readableRgb(grey, theme);
        const before = rgbContrast(ch(grey), [...BG[theme]]);
        expect(rgbContrast(ch(got), [...BG[theme]]), `${n} ${theme}`).toBeGreaterThanOrEqual(RGB_CONTRAST[theme]);
        if (before >= RGB_CONTRAST[theme]) expect(got, `${n} ${theme}`).toBe(grey);
        // still a grey
        expect(new Set(ch(got)).size, `${n} ${theme}`).toBe(1);
      }
    }
  });

  it("keeps a colour's hue when it moves it, and leaves what is not rgb() alone", () => {
    const orange = readableRgb("rgb(255,135,0)", "light");
    const [r, g, b] = ch(orange);
    expect(r).toBeGreaterThan(g);
    expect(g).toBeGreaterThan(b);
    expect(rgbContrast([r, g, b], [...BG.light])).toBeGreaterThanOrEqual(RGB_CONTRAST.light);
    expect(readableRgb("rgb(255,135,0)", "dark")).toBe("rgb(255,135,0)");
    expect(readableRgb("var(--ansi-1)", "dark")).toBe("var(--ansi-1)");
  });
});
