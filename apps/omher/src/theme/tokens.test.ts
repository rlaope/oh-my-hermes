// The "hermes" colour set changes the surfaces, so every promise the base tokens make about contrast has to be
// kept again on its navy (dark) and its grays (light). This reads tokens.css itself: a value edited there is the
// value checked here.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const css = readFileSync(fileURLToPath(new URL("./tokens.css", import.meta.url)), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** The custom properties a rule with exactly this selector declares. */
function block(selector: string): Record<string, string> {
  const at = css.split("\n").findIndex((line) => line.trim() === `${selector} {`);
  if (at < 0) throw new Error(`no rule "${selector}" in tokens.css`);
  const out: Record<string, string> = {};
  for (const line of css.split("\n").slice(at + 1)) {
    if (line.trim() === "}") break;
    const m = /^\s*(--[\w-]+):\s*(.+?);?\s*$/.exec(line);
    if (m) out[m[1]] = m[2];
  }
  return out;
}

const ACCENT = block('[data-palette="hermes"]');
const SHAPE = block(':root[data-palette="hermes"]');
const DARK = block(':root[data-palette="hermes"]:not([data-theme="light"])');
const LIGHT = block(':root[data-theme="light"][data-palette="hermes"]');

// what <html> ends up with: the base, then light's own, then the set's accent, shape and surfaces
const TOKENS = {
  dark: { ...block(":root"), ...ACCENT, ...SHAPE, ...DARK },
  light: { ...block(":root"), ...block('[data-theme="light"]'), ...ACCENT, ...SHAPE, ...LIGHT },
};
type Mode = keyof typeof TOKENS;

type Rgb = [number, number, number];
function rgb(mode: Mode, name: string): Rgb {
  let v = TOKENS[mode][name];
  for (let hop = 0; hop < 8 && v?.startsWith("var("); hop++) v = TOKENS[mode][v.slice(4, -1).trim()];
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(v ?? "");
  if (!m) throw new Error(`${mode} ${name} is not a hex colour: ${v}`);
  const hex = m[1].length === 3 ? [...m[1]].map((c) => c + c).join("") : m[1];
  return [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16)) as Rgb;
}
const mix = (a: Rgb, pct: number, b: Rgb): Rgb => a.map((c, i) => (c * pct + b[i] * (100 - pct)) / 100) as Rgb;
function lum([r, g, b]: Rgb): number {
  const f = (c: number) => (c / 255 <= 0.03928 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4);
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}
function contrast(a: Rgb, b: Rgb): number {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const MODES: Mode[] = ["dark", "light"];

describe("the hermes colour set", () => {
  it("sets every surface and text colour in both themes, so nothing of another set's shows through", () => {
    const surfaces = ["--page", "--bg", "--side", "--raise", "--raise2", "--line", "--line-soft", "--line-strong", "--active-row", "--search-bg"];
    const text = ["--ink", "--body", "--muted", "--quiet", "--ok", "--danger", "--accent", "--bub-bot", "--user", "--scrollbar", "--shadow", "--pop-shadow"];
    for (const name of [...surfaces, ...text]) {
      expect(DARK[name], `dark ${name}`).toBeTruthy();
      expect(LIGHT[name], `light ${name}`).toBeTruthy();
    }
    // light's link, bubble and spinner are its own: the accent block's are the dark ones, and that block comes
    // after the base light rule in the file, so what light does not restate it gets from dark
    for (const name of Object.keys(ACCENT).filter((n) => !/^--a\d$/.test(n))) expect(LIGHT[name], `light ${name}`).toBeTruthy();
  });

  it("keeps the accent in the block the Settings swatch reads, and the surfaces out of it", () => {
    expect(Object.keys(ACCENT).sort()).toEqual(["--a1", "--a2", "--a3", "--bub-me", "--link", "--spin"]);
    expect(ACCENT["--a1"]).toBe("#0000f2");
  });

  it.each(MODES)("%s: text reads at 4.5:1 on the chat, the sidebar and a raised surface", (mode) => {
    for (const fg of ["--ink", "--body", "--muted"]) {
      for (const bg of ["--bg", "--side", "--raise", "--raise2", "--bub-bot", "--bub-me"]) {
        expect(contrast(rgb(mode, fg), rgb(mode, bg)), `${fg} on ${bg}`).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it.each(MODES)("%s: the faintest gray carries 11px text on the sidebar and the chat", (mode) => {
    for (const bg of ["--side", "--bg"]) expect(contrast(rgb(mode, "--quiet"), rgb(mode, bg)), `--quiet on ${bg}`).toBeGreaterThanOrEqual(4.5);
  });

  it.each(MODES)("%s: links, the accent ink and the status colours read on the chat", (mode) => {
    for (const fg of ["--link", "--accent", "--ok", "--danger"]) expect(contrast(rgb(mode, fg), rgb(mode, "--bg")), fg).toBeGreaterThanOrEqual(4.5);
    // a link inside either bubble
    for (const bg of ["--bub-bot", "--bub-me"]) expect(contrast(rgb(mode, "--link"), rgb(mode, bg)), `--link on ${bg}`).toBeGreaterThanOrEqual(4.5);
  });

  it.each(MODES)("%s: a spinner, a mark a pixel or two thick, reads at 4.5:1 on the chat and the sidebar", (mode) => {
    for (const bg of ["--bg", "--side"]) expect(contrast(rgb(mode, "--spin"), rgb(mode, bg)), `--spin on ${bg}`).toBeGreaterThanOrEqual(4.5);
  });

  it.each(MODES)("%s: the ink on the accent reads on every stop of its gradient", (mode) => {
    for (const stop of ["--a1", "--a2", "--a3"]) expect(contrast(rgb(mode, "--on-accent"), rgb(mode, stop)), stop).toBeGreaterThanOrEqual(4.5);
  });

  it.each(MODES)("%s: the 16 terminal colours keep 4.5:1 on the chat, a bot bubble and a code block", (mode) => {
    // a code block's own surface (chat.css `.md pre`)
    const code = mix(rgb(mode, "--ink"), 5, rgb(mode, "--page"));
    for (let n = 0; n < 16; n++) {
      const fg = rgb(mode, `--ansi-${n}`);
      expect(contrast(fg, rgb(mode, "--bg")), `--ansi-${n} on --bg`).toBeGreaterThanOrEqual(4.5);
      expect(contrast(fg, rgb(mode, "--bub-bot")), `--ansi-${n} on --bub-bot`).toBeGreaterThanOrEqual(4.5);
      expect(contrast(fg, code), `--ansi-${n} on a code block`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("dark: a live dot in the accent's lightest stop is told from the stage at 3:1", () => {
    expect(contrast(rgb("dark", "--a3"), rgb("dark", "--bg"))).toBeGreaterThanOrEqual(3);
  });
});
