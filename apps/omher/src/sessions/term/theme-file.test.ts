import { describe, expect, it } from "vitest";
import { TERM_CUSTOM_KEYS } from "./settings";
import { parseThemeFile, THEME_FILE_MAX } from "./theme-file";

const base = { version: 1, id: "night-harbour", name: "Night harbour", author: "Someone", license: "CC-BY-4.0", kind: "dark", background: { type: "none" } };
const image = { type: "image", file: "harbour.webp", fit: "cover", soften: "light", veil: 0.8 };
const gradient = { type: "gradient", from: "#101020", to: "#402060", angle: 135 };
const parse = (v: unknown) => parseThemeFile(JSON.stringify(v));
const at = (v: unknown) => {
  const r = parse(v);
  return r.ok ? "taken" : r.at;
};

describe("theme.json", () => {
  it("takes each kind of background and gives back what it holds", () => {
    for (const background of [{ type: "none" }, gradient, { ...gradient, veil: 0.5 }, image]) expect(parse({ ...base, background })).toEqual({ ok: true, theme: { ...base, background } });
    const colors = Object.fromEntries(TERM_CUSTOM_KEYS.map((k) => [k, "#0A0b0C"]));
    const r = parse({ ...base, colors });
    expect(r.ok && r.theme.colors).toEqual(Object.fromEntries(TERM_CUSTOM_KEYS.map((k) => [k, "#0a0b0c"])));
    expect(at({ ...base, colors: { foreground: "#ffffff" } })).toBe("taken");
    expect(at({ ...base, name: "밤 항구", author: "김 작가" })).toBe("taken");
  });

  it("refuses a missing or an unknown field, wherever it is, and says which", () => {
    for (const k of Object.keys(base)) {
      const { [k as keyof typeof base]: _, ...rest } = base;
      expect(at(rest), k).toBe(k === "background" ? "background" : k);
    }
    expect(at({ ...base, script: "x" })).toBe("script");
    expect(at({ ...base, colors: { blurple: "#ffffff" } })).toBe("colors.blurple");
    expect(at({ ...base, background: { type: "none", file: "a.png" } })).toBe("background.file");
    expect(at({ ...base, background: { ...gradient, soften: "none" } })).toBe("background.soften");
    const { veil: _, ...noVeil } = image;
    expect(at({ ...base, background: noVeil })).toBe("background.veil");
  });

  it("refuses a value of the wrong type or out of range", () => {
    const bad: [string, unknown][] = [
      ["version", { ...base, version: 2 }],
      ["version", { ...base, version: "1" }],
      ["id", { ...base, id: "Night Harbour" }],
      ["id", { ...base, id: "../x" }],
      ["name", { ...base, name: "" }],
      ["name", { ...base, name: "a\u202eb" }],
      ["author", { ...base, author: "x".repeat(81) }],
      ["license", { ...base, license: "<b>" }],
      ["kind", { ...base, kind: "dim" }],
      ["colors", { ...base, colors: [] }],
      ["colors.red", { ...base, colors: { red: "red" } }],
      ["colors.red", { ...base, colors: { red: "ff0000" } }],
      ["background.type", { ...base, background: { type: "video" } }],
      ["background.type", { ...base, background: null }],
      ["background.from", { ...base, background: { ...gradient, from: "url(x)" } }],
      ["background.angle", { ...base, background: { ...gradient, angle: 361 } }],
      ["background.angle", { ...base, background: { ...gradient, angle: 1.5 } }],
      ["background.fit", { ...base, background: { ...image, fit: "stretch" } }],
      ["background.soften", { ...base, background: { ...image, soften: 3 } }],
      ["background.veil", { ...base, background: { ...image, veil: 1 } }],
    ];
    for (const [where, v] of bad) expect(at(v), JSON.stringify(v)).toBe(where);
  });

  it("takes a picture only by a bare file name", () => {
    const file = (f: unknown) => at({ ...base, background: { ...image, file: f } });
    for (const good of ["a.png", "Harbour_2.final.JPG", "x-1.jpeg", "9.webp"]) expect(file(good), good).toBe("taken");
    for (const bad of ["../a.png", "a/b.png", "a\\b.png", "/a.png", "C:a.png", ".a.png", "a.svg", "a.png ", "a", "", "https://x.y/a.png", "a.png\u0000", "a%2fb.png", "NUL.png", "com1.jpg", `${"a".repeat(120)}.png`, 7, null])
      expect(file(bad), String(bad)).toBe("background.file");
  });

  it("refuses what is not one JSON object, and a file far too long", () => {
    for (const text of ["", "{", "[]", "null", "7", `"x"`]) expect(parseThemeFile(text)).toEqual({ ok: false, at: "" });
    expect(parseThemeFile(JSON.stringify(base) + " ".repeat(THEME_FILE_MAX))).toEqual({ ok: false, at: "" });
    // a key of the object's own only
    expect(parseThemeFile(`{"__proto__": ${JSON.stringify(base)}}`)).toEqual({ ok: false, at: "version" });
  });
});
