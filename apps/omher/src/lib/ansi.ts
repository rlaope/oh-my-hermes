// Colour codes in a step's text (a command's output, a failed step's error): ANSI SGR read into styled spans the page
// draws as elements, never as HTML. 16 colours (the theme's own `--ansi-0`…`--ansi-15`, so both themes read well),
// the 256-colour table (its first 16 the same theme colours, the 6×6×6 cube and the gray ramp as rgb), truecolor,
// bold, dim, italic, underline and their resets. Every other escape sequence (cursor moves, erase, window titles,
// links, device strings) and every control character but tab and newline is removed, never shown; a string sequence
// that never ends loses only its introducer, and an ESC with no final byte only itself. Only the first `cap`
// characters are read: a sequence that starts inside the cap and ends past it is dropped whole, and nothing past the
// cap is parsed. An exact (256-colour or truecolor) foreground is drawn with enough contrast for the theme
// (`readableRgb`). Behaviour after 2rami/kasaterm (MIT) `AnsiText`, code written fresh.

/** One of the 16 theme colours (`i` 0–15) or an exact colour (`rgb`, a CSS `rgb()`). */
export type AnsiColor = { i: number } | { rgb: string };

export interface AnsiStyle {
  fg?: AnsiColor;
  bg?: AnsiColor;
  bold?: true;
  dim?: true;
  italic?: true;
  underline?: true;
}

export interface AnsiSpan {
  text: string;
  style: AnsiStyle;
}

export interface AnsiParsed {
  spans: AnsiSpan[];
  /** The text was longer than the cap; what is past it was not read. */
  cut: boolean;
}

const ESC = "\x1b";
const CUBE = [0, 95, 135, 175, 215, 255];

/** A 256-colour index as a colour: 0–15 the theme's, 16–231 the cube, 232–255 the gray ramp; null when out of range. */
export function color256(n: number): AnsiColor | null {
  if (!Number.isInteger(n) || n < 0 || n > 255) return null;
  if (n < 16) return { i: n };
  if (n >= 232) {
    const v = 8 + (n - 232) * 10;
    return { rgb: `rgb(${v},${v},${v})` };
  }
  const k = n - 16;
  return { rgb: `rgb(${CUBE[Math.floor(k / 36)]},${CUBE[Math.floor(k / 6) % 6]},${CUBE[k % 6]})` };
}

const byte = (s: string | undefined): number | null => {
  if (s === undefined || s === "" || !/^\d{1,3}$/.test(s)) return null;
  const n = Number(s);
  return n <= 255 ? n : null;
};

/** `38`/`48` and what follows: `5;n` or `2;r;g;b` (also written with colons, `38:2::r:g:b` with an empty colour
 *  space). Returns the colour (null when malformed) and how many of `rest` it used. */
function extColor(rest: string[]): { color: AnsiColor | null; used: number } {
  const kind = rest[0];
  if (kind === "5") {
    const n = byte(rest[1]);
    return { color: n === null ? null : color256(n), used: 2 };
  }
  if (kind === "2") {
    const [r, g, b] = [byte(rest[1]), byte(rest[2]), byte(rest[3])];
    return { color: r === null || g === null || b === null ? null : { rgb: `rgb(${r},${g},${b})` }, used: 4 };
  }
  return { color: null, used: 1 };
}

/** The style after one SGR sequence's parameters (`params`, the text between `ESC[` and `m`). */
export function applySgr(style: AnsiStyle, params: string): AnsiStyle {
  const s: AnsiStyle = { ...style };
  const parts = params === "" ? ["0"] : params.split(";");
  for (let k = 0; k < parts.length; k++) {
    const part = parts[k];
    if (part.includes(":")) {
      // a colon form carries its own sub-parameters: `38:5:n`, `38:2::r:g:b` (`38:2:r:g:b` too), `4:0`
      const sub = part.split(":");
      const head = sub[0];
      if (head === "38" || head === "48") {
        const args = sub.slice(1);
        if (args[0] === "2" && args.length === 5) args.splice(1, 1); // drop the colour-space id
        const { color } = extColor(args);
        if (color) s[head === "38" ? "fg" : "bg"] = color;
      } else if (head === "4") {
        if (sub[1] === "0") delete s.underline;
        else s.underline = true;
      }
      continue;
    }
    const c = part === "" ? 0 : Number(part);
    if (!Number.isInteger(c)) continue;
    if (c === 0) {
      delete s.fg;
      delete s.bg;
      delete s.bold;
      delete s.dim;
      delete s.italic;
      delete s.underline;
    } else if (c === 1) s.bold = true;
    else if (c === 2) s.dim = true;
    else if (c === 3) s.italic = true;
    else if (c === 4 || c === 21) s.underline = true;
    else if (c === 22) {
      delete s.bold;
      delete s.dim;
    } else if (c === 23) delete s.italic;
    else if (c === 24) delete s.underline;
    else if (c >= 30 && c <= 37) s.fg = { i: c - 30 };
    else if (c === 39) delete s.fg;
    else if (c >= 40 && c <= 47) s.bg = { i: c - 40 };
    else if (c === 49) delete s.bg;
    else if (c >= 90 && c <= 97) s.fg = { i: c - 90 + 8 };
    else if (c >= 100 && c <= 107) s.bg = { i: c - 100 + 8 };
    else if (c === 38 || c === 48) {
      const { color, used } = extColor(parts.slice(k + 1));
      if (color) s[c === 38 ? "fg" : "bg"] = color;
      k += used;
    }
    // anything else (blink, inverse, fonts, …) changes nothing shown
  }
  return s;
}

/** Where an escape sequence starting at `i` (an ESC, or a C1 CSI 0x9b, which reads as ESC [) ends, exclusive, and
 *  its SGR parameters when it is one; `end` null when it does not end before `limit`. */
function readEscape(text: string, i: number, limit: number): { end: number | null; sgr?: string } {
  const c1 = text.charCodeAt(i) === 0x9b;
  if (!c1 && i + 1 >= limit) return { end: null };
  const next = text[i + 1];
  if (c1 || next === "[") {
    const from = c1 ? i + 1 : i + 2;
    let j = from;
    while (j < limit && text.charCodeAt(j) >= 0x30 && text.charCodeAt(j) <= 0x3f) j++;
    const params = text.slice(from, j);
    while (j < limit && text.charCodeAt(j) >= 0x20 && text.charCodeAt(j) <= 0x2f) j++;
    if (j >= limit) return { end: null };
    const fin = text.charCodeAt(j);
    if (fin < 0x40 || fin > 0x7e) return { end: j }; // not a CSI after all: drop what was read, keep the rest
    const plain = j === from + params.length && /^[0-9;:]*$/.test(params);
    return text[j] === "m" && plain ? { end: j + 1, sgr: params } : { end: j + 1 };
  }
  if (next === "]" || next === "P" || next === "X" || next === "^" || next === "_") {
    // a string: an OSC ends at BEL or ST (ESC \), the others at ST; one that another escape starts ends before it
    for (let j = i + 2; j < limit; j++) {
      if (next === "]" && text[j] === "\x07") return { end: j + 1 };
      if (text[j] === ESC) return j + 1 < limit ? { end: text[j + 1] === "\\" ? j + 2 : j } : { end: null };
    }
    // no end before the cap: when the text ends there too it never ends (a result clipped inside a link), so only
    // the introducer goes and what follows is read as text; otherwise it ends past the cap and is dropped whole
    return limit >= text.length ? { end: i + 2 } : { end: null };
  }
  // ESC, any intermediates, one final byte (`ESC 7`, `ESC ( B`, `ESC =`); without a final byte (a newline, a
  // non-ASCII character, …) only the ESC goes, and what follows it is text
  let j = i + 1;
  while (j < limit && text.charCodeAt(j) >= 0x20 && text.charCodeAt(j) <= 0x2f) j++;
  if (j >= limit) return limit >= text.length ? { end: i + 1 } : { end: null };
  const fin = text.charCodeAt(j);
  return fin >= 0x30 && fin <= 0x7e ? { end: j + 1 } : { end: i + 1 };
}

/** The least contrast a 256-colour or truecolor foreground keeps on a step block, the terminal's own automatic
 *  levels (Settings › Terminal): 3:1 on the dark theme, 4.5:1 on the light one. */
export const RGB_CONTRAST = { dark: 3, light: 4.5 } as const;
/** The background a step block is drawn on (it has none of its own): the theme's `--bg` (src/theme/tokens.css). */
const THEME_BG: Record<"dark" | "light", [number, number, number]> = { dark: [11, 9, 13], light: [255, 255, 255] };

const lum = ([r, g, b]: number[]) => {
  const [x, y, z] = [r, g, b].map((c) => {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * x + 0.7152 * y + 0.0722 * z;
};
/** WCAG contrast of two colours given as channels 0–255. */
export const rgbContrast = (a: number[], b: number[]) => {
  const [x, y] = [lum(a), lum(b)];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
};

function toHsl([r, g, b]: number[]): [number, number, number] {
  const [x, y, z] = [r / 255, g / 255, b / 255];
  const max = Math.max(x, y, z);
  const min = Math.min(x, y, z);
  const l = (max + min) / 2;
  const d = max - min;
  if (d === 0) return [0, 0, l];
  const h = max === x ? ((y - z) / d) % 6 : max === y ? (z - x) / d + 2 : (x - y) / d + 4;
  return [(h * 60 + 360) % 360, d / (1 - Math.abs(2 * l - 1)), l];
}
function fromHsl(h: number, s: number, l: number): number[] {
  const c = (1 - Math.abs(2 * l - 1)) * s;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = l - c / 2;
  const [r, g, b] = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
  return [r, g, b].map((v) => Math.round((v + m) * 255));
}

/** An exact foreground (`rgb(r,g,b)`) as the theme draws it: kept when it has RGB_CONTRAST on the theme's background,
 *  else its lightness moved (up on dark, down on light, its hue and saturation kept) until it has; so black output
 *  reads on the dark theme and white on the light one. Anything that is not `rgb(r,g,b)` is returned as it is. */
export function readableRgb(rgb: string, theme: "dark" | "light"): string {
  const m = /^rgb\((\d{1,3}),(\d{1,3}),(\d{1,3})\)$/.exec(rgb);
  if (!m) return rgb;
  const bg = THEME_BG[theme];
  const want = RGB_CONTRAST[theme];
  let c = [Number(m[1]), Number(m[2]), Number(m[3])];
  if (rgbContrast(c, bg) >= want) return rgb;
  const [h, s, l0] = toHsl(c);
  for (let k = 1; k <= 100; k++) {
    const l = theme === "dark" ? Math.min(1, l0 + k / 100) : Math.max(0, l0 - k / 100);
    c = fromHsl(h, s, l);
    if (rgbContrast(c, bg) >= want || l === 0 || l === 1) break;
  }
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

const sameColor = (a?: AnsiColor, b?: AnsiColor) =>
  a === b || (!!a && !!b && ("i" in a ? "i" in b && a.i === b.i : "rgb" in b && a.rgb === b.rgb));
const sameStyle = (a: AnsiStyle, b: AnsiStyle) =>
  sameColor(a.fg, b.fg) && sameColor(a.bg, b.bg) && a.bold === b.bold && a.dim === b.dim && a.italic === b.italic && a.underline === b.underline;

/** `text` read into styled spans, up to `cap` characters (see the file's comment). */
export function parseAnsi(text: string, cap: number = Infinity): AnsiParsed {
  const limit = Math.min(text.length, Math.max(0, cap));
  const spans: AnsiSpan[] = [];
  let style: AnsiStyle = {};
  let buf = "";
  const flush = () => {
    if (!buf) return;
    const last = spans[spans.length - 1];
    if (last && sameStyle(last.style, style)) last.text += buf;
    else spans.push({ text: buf, style });
    buf = "";
  };
  let i = 0;
  while (i < limit) {
    const ch = text[i];
    const code = text.charCodeAt(i);
    if (ch === ESC || code === 0x9b) {
      const seq = readEscape(text, i, limit);
      if (seq.end === null) break; // cut by the cap or the end: dropped whole
      if (seq.sgr !== undefined) {
        const next = applySgr(style, seq.sgr);
        if (!sameStyle(next, style)) {
          flush();
          style = next;
        }
      }
      i = seq.end;
      continue;
    }
    if (code < 0x20 && ch !== "\n" && ch !== "\t") {
      i++;
      continue;
    }
    if (code >= 0x7f && code <= 0x9f) {
      i++;
      continue;
    }
    buf += ch;
    i++;
  }
  flush();
  return { spans, cut: text.length > limit };
}

/** The text as it reads, with every escape sequence and control character but tab and newline removed. */
export function stripAnsi(text: string, cap: number = Infinity): string {
  return parseAnsi(text, cap)
    .spans.map((s) => s.text)
    .join("");
}

/** Whether the text holds anything the plain view would draw differently from the raw one. */
export const hasEscapes = (text: string): boolean => /[\x00-\x08\x0b-\x1f\x7f-\x9f]/.test(text);

/** How many lines `spans` hold (a final newline starts no new line). */
export function lineCount(spans: AnsiSpan[]): number {
  const text = spans.map((s) => s.text).join("").replace(/\n$/, "");
  return text ? text.split("\n").length : 0;
}

/** The first `n` lines of `spans`, styles kept (a colour set on an earlier line still colours a later one). */
export function headLines(spans: AnsiSpan[], n: number): AnsiSpan[] {
  const out: AnsiSpan[] = [];
  let left = n;
  for (const s of spans) {
    if (left <= 0) break;
    const parts = s.text.split("\n");
    if (parts.length - 1 < left) {
      out.push(s);
      left -= parts.length - 1;
      continue;
    }
    const text = parts.slice(0, left).join("\n");
    if (text) out.push({ text, style: s.style });
    break;
  }
  return out;
}
