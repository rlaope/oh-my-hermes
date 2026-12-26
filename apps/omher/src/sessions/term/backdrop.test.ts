import { afterEach, describe, expect, it, vi } from "vitest";
import { backdropFor, onBackdrop, pictureMissing, resetBackdrop } from "./backdrop";
import { contrastRatio, findColors } from "./find-colors";
import { applyLook, termOptions } from "./look";
import { parseTermSettings, TERM_DEFAULTS, type TermBackground, type TermSettings } from "./settings";
import { solidBackground, termThemeById } from "./themes";
import type { Terminal } from "@xterm/xterm";

const dark = termThemeById("omher-dark")!.theme;
const light = termThemeById("omher-light")!.theme;
const withBg = (b: Partial<TermBackground>): TermSettings => ({ ...TERM_DEFAULTS, background: { ...TERM_DEFAULTS.background, ...b } });
const gradient = withBg({ kind: "gradient", from: "#ffffff", to: "#000000", angle: 90 });
const ID = "0123456789abcdef0123456789abcdef";

afterEach(() => {
  resetBackdrop();
  vi.unstubAllGlobals();
});

describe("no background", () => {
  it("changes nothing: the theme object itself, and no option of its own", () => {
    expect(TERM_DEFAULTS.background.kind).toBe("none");
    expect(backdropFor(dark, TERM_DEFAULTS)).toBeNull();
    const o = termOptions(dark, TERM_DEFAULTS);
    expect(o.theme).toBe(dark);
    expect("allowTransparency" in o).toBe(false);
  });

  it("is what a picture that cannot be had is: no shell, none picked, a copy that is gone", async () => {
    expect(backdropFor(dark, withBg({ kind: "image", image: ID }))).toBeNull(); // no shell here
    const read = vi.fn(async () => Promise.reject(new Error("gone")));
    vi.stubGlobal("window", { __omherPictureHost: { read } });
    expect(backdropFor(dark, withBg({ kind: "image" }))).toBeNull();
    expect(read).not.toHaveBeenCalled();
    const s = withBg({ kind: "image", image: ID });
    const told = vi.fn();
    const off = onBackdrop(told);
    expect(backdropFor(dark, s)).toBeNull();
    expect(pictureMissing(s.background)).toBe(false); // on its way
    await vi.waitFor(() => expect(told).toHaveBeenCalledTimes(1));
    off();
    expect(backdropFor(dark, s)).toBeNull();
    expect(pictureMissing(s.background)).toBe(true);
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("is what a phone's page draws for a picture, whose copy is the server's", () => {
    vi.stubGlobal("window", { __OMHER_RELAY__: "ws://x", __TAURI_INTERNALS__: {} });
    expect(backdropFor(dark, withBg({ kind: "image", image: ID }))).toBeNull();
    expect(backdropFor(dark, gradient)).not.toBeNull();
  });
});

describe("a gradient behind the terminals", () => {
  it("gives xterm the colour the text stands on, clear, and the page the veil over the gradient", () => {
    const b = backdropFor(dark, gradient)!;
    expect(b.theme).toEqual({ ...dark, background: `${b.solid}00` });
    expect(b.solid).not.toBe(dark.background);
    expect(b.css).toBe("linear-gradient(rgba(13, 14, 17, 0.8), rgba(13, 14, 17, 0.8)), linear-gradient(90deg, #ffffff, #000000), #0d0e11");
    expect(termOptions(dark, gradient)).toMatchObject({ allowTransparency: true, theme: b.theme, minimumContrastRatio: 4.5 });
    // the same object while nothing changed: a new one would make every terminal draw its glyphs again
    expect(backdropFor(dark, { ...gradient, fontSize: 20 })!.theme).toBe(b.theme);
    expect(backdropFor(dark, withBg({ ...gradient.background, veil: 0.9 }))!.theme).not.toBe(b.theme);
  });

  it("raises a veil too thin for the text, on a dark and on a light theme", () => {
    for (const th of [dark, light]) {
      const b = backdropFor(th, withBg({ ...gradient.background, veil: 0 }))!;
      expect(b.veil).toBe(b.floor);
      expect(b.floor).toBeGreaterThan(0.4);
    }
    // a dark gradient under light text needs no veil at all
    expect(backdropFor(dark, withBg({ kind: "gradient", from: "#000000", to: "#0a0a20", veil: 0.1 }))).toMatchObject({ veil: 0.1, floor: 0 });
  });

  it("goes on and off on an open terminal, and leaves nothing behind", () => {
    const props = new Map<string, string>();
    const attrs = new Set<string>();
    const wrap = {
      style: { setProperty: (k: string, v: string) => void props.set(k, v), removeProperty: (k: string) => void props.delete(k), getPropertyValue: (k: string) => props.get(k) ?? "" },
      setAttribute: (k: string) => void attrs.add(k),
      removeAttribute: (k: string) => void attrs.delete(k),
      hasAttribute: (k: string) => attrs.has(k),
    };
    const term = { options: { allowTransparency: false }, element: { closest: () => wrap } } as unknown as Terminal;
    applyLook(term, dark, TERM_DEFAULTS);
    const before = { options: { ...term.options }, props: new Map(props) };
    applyLook(term, dark, gradient);
    expect(term.options.allowTransparency).toBe(true);
    expect(props.get("--term-bg")).toBe(backdropFor(dark, gradient)!.solid);
    expect(props.get("--term-backdrop")).toBe(backdropFor(dark, gradient)!.css);
    expect([...attrs]).toEqual(["data-term-backdrop"]);
    applyLook(term, dark, TERM_DEFAULTS);
    expect({ options: term.options, props }).toEqual(before);
    expect(attrs.size).toBe(0);
  });

  it("keeps an opaque colour for what covers a cell, and find's fills made from it", () => {
    const b = backdropFor(dark, gradient)!;
    expect(solidBackground(b.theme)).toBe(b.solid);
    expect(solidBackground(dark)).toBe(dark.background);
    const c = findColors(b.theme);
    expect(c).toEqual(findColors({ ...dark, background: b.solid }));
    expect(contrastRatio(dark.foreground!, c.matchBackground)).toBeGreaterThanOrEqual(4.4);
  });
});

describe("the saved choice", () => {
  it("holds ids only, and falls back field by field", () => {
    const b = (background: unknown) => parseTermSettings({ background }).background;
    const d = TERM_DEFAULTS.background;
    for (const bad of [undefined, null, 7, "image", [], {}]) expect(b(bad)).toEqual(d);
    expect(b({ kind: "video", from: "red", to: "#FFFFFF", angle: 999, image: "/etc/passwd", source: "data:image/png;base64,AA", fit: "stretch", soften: true, veil: 7 })).toEqual({ ...d, to: "#ffffff", angle: 360, veil: 0.95 });
    const good: TermBackground = { kind: "image", from: "#010203", to: "#040506", angle: 45, image: ID, source: ID.replace("0", "f"), fit: "tile", soften: "strong", veil: 0.65 };
    expect(b(good)).toEqual(good);
  });
});
