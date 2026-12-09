// Every harness mark file must read on both themes without a plate of its own: a PNG has transparent corners and no
// near-opaque box or flat colour slab behind the glyph; an SVG has no shape covering its whole viewBox and is either
// drawn in currentColor or painted in colours that reach 3:1 against the dark and the light background (read from
// the theme tokens). Plus: every registry file exists, and the optical scales stay in range.
import { describe, expect, it } from "vitest";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { inflateSync } from "node:zlib";
import { HARNESSES } from "./registry";
import { OPTICAL_FILES, opticalScale } from "./optical";

const ASSETS = join(__dirname, "..", "assets", "agents");
const TOKENS = readFileSync(join(__dirname, "..", "theme", "tokens.css"), "utf8");

/** `--bg` in the first block that starts with `selector {`. */
function token(selector: string, name: string): string {
  const at = TOKENS.indexOf(`${selector} {`);
  expect(at, selector).toBeGreaterThanOrEqual(0);
  const block = TOKENS.slice(at, TOKENS.indexOf("}", at));
  const hit = new RegExp(`${name}:\\s*(#[0-9a-fA-F]{3,6})\\b`).exec(block);
  expect(hit, `${selector} ${name}`).not.toBeNull();
  return hit![1];
}
const BG = { dark: token(":root", "--bg"), light: token('[data-theme="light"]', "--bg") };

function rgb(hex: string): [number, number, number] {
  let h = hex.replace("#", "");
  if (h.length === 3) h = [...h].map((c) => c + c).join("");
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)) as [number, number, number];
}
function luminance([r, g, b]: [number, number, number]): number {
  const f = (c: number) => (c / 255 <= 0.03928 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4);
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}
function contrast(a: string, b: string): number {
  const [x, y] = [luminance(rgb(a)), luminance(rgb(b))];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

// ---------------------------------------------------------------- PNG: a small decoder (8-bit, not interlaced)
function decodePng(buf: Buffer): { w: number; h: number; rgba: Uint8Array } {
  expect(buf.subarray(1, 4).toString()).toBe("PNG");
  let off = 8;
  let w = 0, h = 0, depth = 0, type = 0, interlace = 0;
  let palette: Buffer | null = null;
  let trns: Buffer | null = null;
  const idat: Buffer[] = [];
  while (off < buf.length) {
    const len = buf.readUInt32BE(off);
    const kind = buf.subarray(off + 4, off + 8).toString();
    const data = buf.subarray(off + 8, off + 8 + len);
    if (kind === "IHDR") [w, h, depth, type, interlace] = [data.readUInt32BE(0), data.readUInt32BE(4), data[8], data[9], data[12]];
    else if (kind === "PLTE") palette = data;
    else if (kind === "tRNS") trns = data;
    else if (kind === "IDAT") idat.push(data);
    off += 12 + len;
  }
  expect([depth, interlace], "8-bit, not interlaced").toEqual([8, 0]);
  const ch = ({ 0: 1, 2: 3, 3: 1, 4: 2, 6: 4 } as Record<number, number>)[type];
  const raw = inflateSync(Buffer.concat(idat));
  const stride = w * ch;
  const px = new Uint8Array(h * stride);
  for (let y = 0; y < h; y++) {
    const ft = raw[y * (stride + 1)];
    for (let x = 0; x < stride; x++) {
      const v = raw[y * (stride + 1) + 1 + x];
      const a = x >= ch ? px[y * stride + x - ch] : 0;
      const b = y > 0 ? px[(y - 1) * stride + x] : 0;
      const c = x >= ch && y > 0 ? px[(y - 1) * stride + x - ch] : 0;
      const p = a + b - c;
      const pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
      const pred = [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][ft];
      px[y * stride + x] = (v + pred) & 255;
    }
  }
  const rgba = new Uint8Array(w * h * 4);
  for (let i = 0; i < w * h; i++) {
    const s = px.subarray(i * ch, i * ch + ch);
    const o = i * 4;
    if (type === 6) rgba.set(s, o);
    else if (type === 2) rgba.set([s[0], s[1], s[2], 255], o);
    else if (type === 4) rgba.set([s[0], s[0], s[0], s[1]], o);
    else if (type === 0) rgba.set([s[0], s[0], s[0], 255], o);
    else rgba.set([palette![s[0] * 3], palette![s[0] * 3 + 1], palette![s[0] * 3 + 2], trns && s[0] < trns.length ? trns[s[0]] : 255], o);
  }
  return { w, h, rgba };
}

/** Why a PNG mark has a plate, or null: opaque corners, a near-opaque box, or one flat colour over a third of it. */
function pngPlate(file: string): string | null {
  const { w, h, rgba } = decodePng(readFileSync(join(ASSETS, file)));
  const alpha = (x: number, y: number) => rgba[(y * w + x) * 4 + 3];
  const corners = [alpha(0, 0), alpha(w - 1, 0), alpha(0, h - 1), alpha(w - 1, h - 1)];
  if (corners.some((a) => a !== 0)) return `corners not transparent (${corners})`;
  let opaque = 0;
  const flat = new Map<number, number>();
  for (let i = 0; i < w * h; i++) {
    if (rgba[i * 4 + 3] < 240) continue;
    opaque++;
    const key = ((rgba[i * 4] >> 4) << 8) | ((rgba[i * 4 + 1] >> 4) << 4) | (rgba[i * 4 + 2] >> 4);
    flat.set(key, (flat.get(key) ?? 0) + 1);
  }
  if (opaque / (w * h) >= 0.9) return `near-opaque box (${Math.round((opaque / (w * h)) * 100)}% opaque)`;
  const slab = Math.max(0, ...flat.values()) / (w * h);
  if (slab >= 0.35) return `one flat colour covers ${Math.round(slab * 100)}% of the box`;
  return null;
}

// ---------------------------------------------------------------- SVG: shapes, their boxes and their paints
type M = [number, number, number, number, number, number]; // a b c d e f
const mul = (p: M, q: M): M => [p[0] * q[0] + p[2] * q[1], p[1] * q[0] + p[3] * q[1], p[0] * q[2] + p[2] * q[3], p[1] * q[2] + p[3] * q[3], p[0] * q[4] + p[2] * q[5] + p[4], p[1] * q[4] + p[3] * q[5] + p[5]];
function transformOf(attr: string): M {
  let m: M = [1, 0, 0, 1, 0, 0];
  for (const [, fn, args] of attr.matchAll(/(\w+)\(([^)]*)\)/g)) {
    const n = args.split(/[\s,]+/).filter(Boolean).map(Number);
    if (fn === "translate") m = mul(m, [1, 0, 0, 1, n[0], n[1] ?? 0]);
    else if (fn === "scale") m = mul(m, [n[0], 0, 0, n[1] ?? n[0], 0, 0]);
    else if (fn === "matrix") m = mul(m, n as M);
    else throw new Error(`transform ${fn} not handled`);
  }
  return m;
}
const apply = (m: M, x: number, y: number): [number, number] => [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];

/** The points of a path's subpaths (end points and control points). */
function subpathPoints(d: string): [number, number][][] {
  const out: [number, number][][] = [];
  const toks = d.match(/[a-zA-Z]|-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?/g) ?? [];
  const ARGS: Record<string, number> = { m: 2, l: 2, h: 1, v: 1, c: 6, s: 4, q: 4, t: 2, a: 7, z: 0 };
  let i = 0, cmd = "", x = 0, y = 0, sx = 0, sy = 0;
  let pts: [number, number][] = [];
  const add = (px: number, py: number) => pts.push([px, py]);
  while (i < toks.length) {
    if (/[a-zA-Z]/.test(toks[i])) cmd = toks[i++];
    const lc = cmd.toLowerCase();
    const rel = cmd === lc;
    if (lc === "z") {
      [x, y] = [sx, sy];
      continue;
    }
    const n = toks.slice(i, i + ARGS[lc]).map(Number);
    i += ARGS[lc];
    if (lc === "m") {
      if (pts.length) out.push(pts);
      pts = [];
      [x, y] = rel ? [x + n[0], y + n[1]] : [n[0], n[1]];
      [sx, sy] = [x, y];
      add(x, y);
      cmd = rel ? "l" : "L";
      continue;
    }
    if (lc === "h") x = rel ? x + n[0] : n[0];
    else if (lc === "v") y = rel ? y + n[0] : n[0];
    else if (lc === "a") [x, y] = rel ? [x + n[5], y + n[6]] : [n[5], n[6]];
    else {
      for (let k = 0; k + 2 < n.length; k += 2) add(rel ? x + n[k] : n[k], rel ? y + n[k + 1] : n[k + 1]);
      [x, y] = rel ? [x + n[n.length - 2], y + n[n.length - 1]] : [n[n.length - 2], n[n.length - 1]];
    }
    add(x, y);
  }
  if (pts.length) out.push(pts);
  return out;
}

const boxOf = (pts: [number, number][]): [number, number, number, number] => [
  Math.min(...pts.map((p) => p[0])),
  Math.min(...pts.map((p) => p[1])),
  Math.max(...pts.map((p) => p[0])),
  Math.max(...pts.map((p) => p[1])),
];

/** The boxes of a path's subpaths (a box at least as large as each drawn subpath). */
function subpathBoxes(d: string): [number, number, number, number][] {
  return subpathPoints(d).map(boxOf);
}

interface Shape {
  /** Its subpaths' points in viewBox units. */
  subpaths: [number, number][][];
  /** Its paint: a colour, "currentColor", a gradient id, or "none". */
  fill: string;
}

function svgShapes(raw: string): { viewBox: number[]; rootFill: string; shapes: Shape[]; gradients: Map<string, { color: string; opacity: number }[]> } {
  const root = /<svg\b([^>]*)>/.exec(raw)![1];
  const viewBox = (/viewBox="([^"]+)"/.exec(root)?.[1] ?? "0 0 24 24").split(/[\s,]+/).map(Number);
  const attr = (a: string, k: string) => new RegExp(`(?:^|\\s)${k}="([^"]*)"`).exec(a)?.[1] ?? new RegExp(`${k}:\\s*([^;"]+)`).exec(/style="([^"]*)"/.exec(a)?.[1] ?? "")?.[1];
  const rootFill = attr(root, "fill") ?? "#000";
  const stack: { m: M; fill: string; tag: string }[] = [{ m: [1, 0, 0, 1, 0, 0], fill: rootFill, tag: "svg" }];
  const shapes: Shape[] = [];
  const gradients = new Map<string, { color: string; opacity: number }[]>();
  let grad: string | null = null;
  let defs = 0;
  for (const [, close, tag, a, self] of raw.slice(raw.indexOf(">", raw.indexOf("<svg")) + 1).matchAll(/<(\/?)([\w:]+)([^>]*?)(\/?)>/g)) {
    const name = tag.replace(/^\w+:/, "");
    if (close) {
      if (name === "defs" || name === "mask" || name === "clipPath") defs--;
      if (name.endsWith("Gradient")) grad = null;
      if (stack.length > 1 && stack[stack.length - 1].tag === name) stack.pop();
      continue;
    }
    if (name === "defs" || name === "mask" || name === "clipPath") {
      if (!self) defs++;
      continue;
    }
    if (name.endsWith("Gradient")) {
      grad = attr(a, "id") ?? null;
      if (grad) gradients.set(grad, []);
      continue;
    }
    if (name === "stop" && grad) {
      gradients.get(grad)!.push({ color: attr(a, "stop-color") ?? "#000", opacity: Number(attr(a, "stop-opacity") ?? 1) });
      continue;
    }
    const top = stack[stack.length - 1];
    const m = mul(top.m, transformOf(attr(a, "transform") ?? ""));
    const fill = attr(a, "fill") ?? top.fill;
    if (name === "g" && !self) stack.push({ m, fill, tag: "g" });
    if (defs > 0 || !["path", "rect", "circle", "ellipse", "polygon"].includes(name)) continue;
    let subpaths: [number, number][][] = [];
    if (name === "path") subpaths = subpathPoints(attr(a, "d") ?? "");
    else if (name === "rect") {
      const [x, y, w, h] = ["x", "y", "width", "height"].map((k) => Number(attr(a, k) ?? 0));
      subpaths = [[[x, y], [x + w, y], [x + w, y + h], [x, y + h]]];
    } else if (name === "circle" || name === "ellipse") {
      const [cx, cy] = [Number(attr(a, "cx") ?? 0), Number(attr(a, "cy") ?? 0)];
      const rx = Number(attr(a, "rx") ?? attr(a, "r") ?? 0), ry = Number(attr(a, "ry") ?? attr(a, "r") ?? 0);
      subpaths = [[[cx - rx, cy], [cx, cy - ry], [cx + rx, cy], [cx, cy + ry]]];
    }
    subpaths = subpaths.map((pts) => pts.map(([x, y]) => apply(m, x, y)));
    shapes.push({ subpaths, fill });
  }
  return { viewBox, rootFill, shapes, gradients };
}

/** Why an SVG mark has a plate or fails a theme, or null. */
function svgProblem(file: string): string | null {
  const raw = readFileSync(join(ASSETS, file), "utf8");
  const { viewBox: [, , vw, vh], rootFill, shapes, gradients } = svgShapes(raw);
  for (const s of shapes) {
    if (s.fill === "none") continue;
    const boxes = s.subpaths.map(boxOf);
    const covers = (b: number[], k: number) => b[2] - b[0] >= vw * k && b[3] - b[1] >= vh * k;
    // a plate: a subpath over nearly the whole viewBox whose every point sits on its rim (a rectangle, a rounded
    // tile), not a glyph that only spans the box (an arch, a star, whose points reach inside)
    const plate = s.subpaths.filter((pts, i) => {
      const b = boxes[i];
      if (!covers(b, 0.9)) return false;
      const rim = 0.2 * Math.min(b[2] - b[0], b[3] - b[1]);
      return pts.every(([x, y]) => Math.min(x - b[0], b[2] - x, y - b[1], b[3] - y) <= rim);
    });
    // a frame (the plate with a hole of nearly its size, e.g. Gemini CLI's or Kilo Code's ring) is a glyph
    const hole = boxes.some((b, i) => covers(b, 0.75) && !plate.includes(s.subpaths[i]));
    if (plate.length && !hole) return `a shape covers the whole viewBox (fill ${s.fill})`;
  }
  if (rootFill === "currentColor" && shapes.every((s) => s.fill === "currentColor" || s.fill === "none")) return null;
  for (const s of shapes) {
    if (s.fill === "none" || s.fill === "currentColor") continue;
    const ref = /url\(#([^)]+)\)/.exec(s.fill)?.[1];
    let colours: string[];
    if (ref) {
      // a gradient: its median opaque stop is what the eye reads
      const stops = (gradients.get(ref) ?? []).filter((x) => x.opacity > 0.5).map((x) => x.color);
      colours = stops.length ? [stops.sort((p, q) => luminance(rgb(p)) - luminance(rgb(q)))[Math.floor((stops.length - 1) / 2)]] : [];
    } else colours = [s.fill];
    for (const c of colours) {
      if (!/^#[0-9a-f]{3,6}$/i.test(c)) return `paint ${c} not checked`;
      for (const [theme, bg] of Object.entries(BG)) {
        const r = contrast(c, bg);
        if (r < 3) return `${c} is ${r.toFixed(2)}:1 on the ${theme} background ${bg}`;
      }
    }
  }
  return null;
}

const FILES = [...new Set(HARNESSES.flatMap((h) => [h.mark, h.character ?? ""]).filter(Boolean))];

describe("harness mark files", () => {
  it("the theme backgrounds were read from tokens.css", () => {
    expect(BG.dark).toMatch(/^#/);
    expect(BG.light).toMatch(/^#/);
    expect(contrast(BG.dark, BG.light)).toBeGreaterThan(10);
  });

  it("every registry row's mark and character file exists", () => {
    for (const h of HARNESSES) {
      if (h.mark) expect(existsSync(join(ASSETS, h.mark)), `${h.id} -> ${h.mark}`).toBe(true);
      if (h.character) expect(existsSync(join(ASSETS, h.character)), `${h.id} -> ${h.character}`).toBe(true);
    }
  });

  it.each(FILES)("%s has no plate and reads on dark and light", (file) => {
    const problem = file.endsWith(".png") ? pngPlate(file) : svgProblem(file);
    expect(problem, file).toBeNull();
  });

  it("the checks catch a plate: a full-box rect, a dark-only fill", () => {
    const tmp = (body: string) => svgShapes(`<svg viewBox="0 0 24 24">${body}</svg>`);
    expect(boxOf(tmp('<rect width="24" height="24" fill="#fff"/>').shapes[0].subpaths[0])).toEqual([0, 0, 24, 24]);
    expect(subpathBoxes("M0 0h24v24H0z")).toEqual([[0, 0, 24, 24]]);
    expect(subpathBoxes("M0 0v24h24V0H0zm2 2h20v20H2z")).toHaveLength(2);
    expect(contrast("#000", BG.dark)).toBeLessThan(3);
  });

  it("optical scales name real files and stay between 0.8 and 1.2", () => {
    for (const f of OPTICAL_FILES) {
      expect(existsSync(join(ASSETS, f)), f).toBe(true);
      expect(opticalScale(f), f).toBeGreaterThanOrEqual(0.8);
      expect(opticalScale(f), f).toBeLessThanOrEqual(1.2);
    }
    expect(opticalScale("no-such.svg")).toBe(1);
  });
});
