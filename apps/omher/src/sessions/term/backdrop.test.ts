import { afterEach, describe, expect, it, vi } from "vitest";
import { backdropFor, onBackdrop, pictureFailed, resetBackdrop } from "./backdrop";
import { contrastRatio, findColors } from "./find-colors";
import { applyLook, termOptions } from "./look";
import { TERM_DEFAULTS } from "./settings";
import { solidBackground, termThemeById, type TermBackground, type TermLook } from "./themes";
import type { Terminal } from "@xterm/xterm";

// no canvas here: a picture decodes, or does not, and is one grey pixel
const decode = vi.hoisted(() => vi.fn());
vi.mock("./picture", async (real) => ({ ...(await real<object>()), decodePicture: decode, pixelsOf: () => [[90, 90, 90, 255]] }));

const dark = termThemeById("omher-dark")!.theme;
const light = termThemeById("omher-light")!.theme;
const withBg = (background: TermBackground): TermLook => ({ ...TERM_DEFAULTS, background });
const bg = { type: "gradient", from: "#ffffff", to: "#000000", angle: 90, veil: 0.8 } as const;
const gradient = withBg(bg);

afterEach(() => {
  resetBackdrop();
  vi.unstubAllGlobals();
});

describe("no background", () => {
  it("changes nothing: the theme object itself, and no option of its own", () => {
    expect(backdropFor(dark, withBg({ type: "none" }))).toBeNull();
    expect(backdropFor(dark, TERM_DEFAULTS)).toBeNull();
    const o = termOptions(dark, TERM_DEFAULTS);
    expect(o.theme).toBe(dark);
    expect("allowTransparency" in o).toBe(false);
  });

  it("is what a picture that cannot be had is: no shell, or one that cannot be read", async () => {
    const image: TermBackground = { type: "image", id: "mine", picture: "a1", file: "p.jpg", fit: "cover", soften: "none", veil: 0.8 };
    expect(backdropFor(dark, withBg(image))).toBeNull(); // no shell here
    const picture = vi.fn(async () => Promise.reject(new Error("gone")));
    vi.stubGlobal("window", { __omherThemeHost: { picture } });
    const told = vi.fn();
    const off = onBackdrop(told);
    expect(backdropFor(dark, withBg(image))).toBeNull();
    expect(pictureFailed(image)).toBe(false); // on its way
    await vi.waitFor(() => expect(told).toHaveBeenCalledTimes(1));
    off();
    expect(backdropFor(dark, withBg(image))).toBeNull();
    expect(pictureFailed(image)).toBe(true);
    expect(picture).toHaveBeenCalledTimes(1);
    // another picture in its place is another try
    backdropFor(dark, withBg({ ...image, picture: "b2" }));
    await vi.waitFor(() => expect(picture).toHaveBeenCalledTimes(2));
  });
});

describe("a picture behind the terminals", () => {
  it("that could not be used is forgotten when the one before it comes back", async () => {
    vi.stubGlobal("window", { __omherThemeHost: { picture: async () => new Uint8Array([0xff, 0xd8, 0xff]).buffer } });
    const image = (picture: string): TermBackground => ({ type: "image", id: "mine", picture, file: "p.jpg", fit: "cover", soften: "none", veil: 0.8 });
    const told = vi.fn();
    const off = onBackdrop(told);
    decode.mockResolvedValue({ naturalWidth: 8, naturalHeight: 8 });
    backdropFor(dark, withBg(image("good")));
    await vi.waitFor(() => expect(told).toHaveBeenCalledTimes(1));
    const good = backdropFor(dark, withBg(image("good")))!.css;
    decode.mockRejectedValueOnce(new Error("not a picture"));
    expect(backdropFor(dark, withBg(image("broken")))!.css).toBe(good); // the old one stays
    await vi.waitFor(() => expect(told).toHaveBeenCalledTimes(2));
    expect(pictureFailed(image("broken"))).toBe(true);
    expect(backdropFor(dark, withBg(image("good")))!.css).toBe(good);
    expect(pictureFailed(image("good"))).toBe(false);
    // the broken one again is another try
    decode.mockRejectedValueOnce(new Error("not a picture"));
    backdropFor(dark, withBg(image("broken")));
    await vi.waitFor(() => expect(told).toHaveBeenCalledTimes(3));
    expect(pictureFailed(image("broken"))).toBe(true);
    off();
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
    expect(backdropFor(dark, withBg({ ...bg, veil: 0.9 }))!.theme).not.toBe(b.theme);
  });

  it("raises a veil too thin for the text, on a dark and on a light theme", () => {
    for (const th of [dark, light]) {
      const b = backdropFor(th, withBg({ ...bg, veil: 0 }))!;
      expect(b.veil).toBe(b.floor);
      expect(b.floor).toBeGreaterThan(0.4);
    }
    // a dark gradient under light text needs no veil at all
    expect(backdropFor(dark, withBg({ ...bg, from: "#000000", to: "#0a0a20", veil: 0.1 }))).toMatchObject({ veil: 0.1, floor: 0 });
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
