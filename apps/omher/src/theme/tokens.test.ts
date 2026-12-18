// Surface-redefining colour sets ("hermes" and "amethyst") replace the surfaces, so every promise the base tokens
// make about contrast has to be kept again in both dark and light modes. This reads tokens.css itself: a value edited
// there is the value checked here.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { PALETTES } from "../state/store";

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

function maybeBlock(selector: string): Record<string, string> {
  const at = css.split("\n").findIndex((line) => line.trim() === `${selector} {`);
  return at < 0 ? {} : block(selector);
}

type Mode = "dark" | "light";
type Rgb = [number, number, number];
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

function resolveRgb(TOKENS: Record<Mode, Record<string, string>>) {
  return function rgb(mode: Mode, token: string): Rgb {
    let v = TOKENS[mode][token];
    for (let hop = 0; hop < 8 && v?.startsWith("var("); hop++) v = TOKENS[mode][v.slice(4, -1).trim()];
    const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(v ?? "");
    if (!m) throw new Error(`${mode} ${token} is not a hex colour: ${v}`);
    const hex = m[1].length === 3 ? [...m[1]].map((c) => c + c).join("") : m[1];
    return [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16)) as Rgb;
  };
}

describe.each(PALETTES)("%s interactive surfaces", (name) => {
  const p = `[data-palette="${name}"]`;
  const accent = { ...block(p), ...maybeBlock(`:root${p}`) };
  const tokens = {
    dark: { ...block(":root"), ...accent, ...maybeBlock(`:root${p}:not([data-theme="light"])`) },
    light: {
      ...block(":root"), ...block('[data-theme="light"]'), ...accent,
      ...maybeBlock(`[data-theme="light"]${p}`), ...maybeBlock(`:root[data-theme="light"]${p}`),
    },
  };
  const rgb = resolveRgb(tokens);

  it.each(MODES)("%s: the focus ring shows on both the sidebar and the dialog", (mode) => {
    for (const bg of ["--side", "--pop", "--raise", "--raise2"]) {
      expect(contrast(rgb(mode, "--focus-ring"), rgb(mode, bg)), bg).toBeGreaterThanOrEqual(3);
    }
  });

  it.each(MODES)("%s: badge, solid bubble and inline code text read over each fill stop", (mode) => {
    const fg = rgb(mode, "--on-accent");
    const fill = tokens[mode]["--accent-fill"];
    const stops = fill === "var(--g-accent)" ? ["--a1", "--a2", "--a3"] : ["--accent-fill"];
    const overlay = /^rgba\((\d+), (\d+), (\d+), ([.\d]+)\)$/.exec(tokens[mode]["--accent-code"]);
    if (!overlay) throw new Error("Expected an rgba code background");
    for (const stop of stops) {
      const bg = rgb(mode, stop);
      const code = mix(overlay.slice(1, 4).map(Number) as Rgb, Number(overlay[4]) * 100, bg);
      expect(contrast(fg, bg), stop).toBeGreaterThanOrEqual(4.5);
      expect(contrast(fg, code), `inline code on ${stop}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

function suite(name: string, expectedA1: string) {
  const ACCENT = block(`[data-palette="${name}"]`);
  const SHAPE = maybeBlock(`:root[data-palette="${name}"]`);
  const DARK = block(`:root[data-palette="${name}"]:not([data-theme="light"])`);
  const LIGHT = block(`:root[data-theme="light"][data-palette="${name}"]`);
  const TOKENS: Record<Mode, Record<string, string>> = {
    dark: { ...block(":root"), ...ACCENT, ...SHAPE, ...DARK },
    light: { ...block(":root"), ...block('[data-theme="light"]'), ...ACCENT, ...SHAPE, ...LIGHT },
  };
  const rgb = resolveRgb(TOKENS);

  describe(`the ${name} colour set`, () => {
    it("sets every surface and text colour in both themes, so nothing of another set's shows through", () => {
      const surfaces = ["--page", "--bg", "--side", "--raise", "--raise2", "--line", "--line-soft", "--line-strong", "--active-row", "--search-bg"];
      const text = ["--ink", "--body", "--muted", "--quiet", "--ok", "--danger", "--accent", "--bub-bot", "--user", "--scrollbar", "--shadow", "--pop-shadow"];
      for (const t of [...surfaces, ...text]) {
        expect(DARK[t], `dark ${t}`).toBeTruthy();
        expect(LIGHT[t], `light ${t}`).toBeTruthy();
      }
      for (const t of Object.keys(ACCENT).filter((n) => !/^--a\d$/.test(n))) expect(LIGHT[t], `light ${t}`).toBeTruthy();
    });

    it("keeps the accent in the block the Settings swatch reads, and the surfaces out of it", () => {
      expect(Object.keys(ACCENT).sort()).toEqual(["--a1", "--a2", "--a3", "--bub-me", "--link", "--spin"]);
      expect(ACCENT["--a1"]).toBe(expectedA1);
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
      for (const bg of ["--bub-bot", "--bub-me"]) expect(contrast(rgb(mode, "--link"), rgb(mode, bg)), `--link on ${bg}`).toBeGreaterThanOrEqual(4.5);
    });

    it.each(MODES)("%s: a spinner, a mark a pixel or two thick, reads at 4.5:1 on the chat and the sidebar", (mode) => {
      for (const bg of ["--bg", "--side"]) expect(contrast(rgb(mode, "--spin"), rgb(mode, bg)), `--spin on ${bg}`).toBeGreaterThanOrEqual(4.5);
    });

    it.each(MODES)("%s: the ink on the accent reads on every stop of its gradient", (mode) => {
      for (const stop of ["--a1", "--a2", "--a3"]) expect(contrast(rgb(mode, "--on-accent"), rgb(mode, stop)), stop).toBeGreaterThanOrEqual(4.5);
    });

    it.each(MODES)("%s: the 16 terminal colours keep 4.5:1 on the chat, a bot bubble and a code block", (mode) => {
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
}

describe("the default omh cool-slate colour set", () => {
  const TOKENS: Record<Mode, Record<string, string>> = {
    dark: { ...block(":root"), ...block('[data-palette="omh"]') },
    light: { ...block(":root"), ...block('[data-theme="light"]'), ...block('[data-palette="omh"]'), ...block('[data-theme="light"][data-palette="omh"]') },
  };
  const rgb = resolveRgb(TOKENS);

  it("uses deep neutral charcoal-slate surfaces with zero purple cast (blue >= red, tightly balanced)", () => {
    for (const s of ["--page", "--bg", "--side", "--raise", "--raise2", "--active-row", "--pop", "--line", "--line-soft", "--line-strong"]) {
      const [r, g, b] = rgb("dark", s);
      expect(b, `dark ${s} blue >= red`).toBeGreaterThanOrEqual(r);
      expect(b, `dark ${s} blue >= green`).toBeGreaterThanOrEqual(g);
      expect(b - r, `dark ${s} stays neutral (no heavy navy cast)`).toBeLessThanOrEqual(16);
    }
  });

  it("adapts the top-left brand mark gradient (--g-mark) between dark and light themes and across colour sets", () => {
    expect(TOKENS.dark["--g-mark"]).toBeTruthy();
    expect(TOKENS.light["--g-mark"]).toBeTruthy();
    expect(TOKENS.light["--g-mark"]).not.toBe(TOKENS.dark["--g-mark"]);
    for (const pal of ["graphite", "ocean", "forest", "sunset", "rose"]) {
      const darkMark = block(`[data-palette="${pal}"]`)["--g-mark"];
      const lightMark = block(`[data-theme="light"][data-palette="${pal}"]`)["--g-mark"];
      expect(darkMark, `${pal} dark --g-mark`).toBeTruthy();
      expect(lightMark, `${pal} light --g-mark`).toBeTruthy();
      expect(lightMark, `${pal} light != dark --g-mark`).not.toBe(darkMark);
    }
  });

  it("declares unified semantic status and running tokens on :root and [data-theme=light]", () => {
    for (const mode of MODES) {
      for (const tok of ["--term-run", "--needs", "--needs-ink", "--needs-text", "--usage-amber", "--usage-red", "--pr-open", "--pr-merged", "--pr-closed", "--pr-draft"]) {
        expect(TOKENS[mode][tok], `${mode} ${tok}`).toBeTruthy();
      }
    }
  });

  it.each(MODES)("%s: text reads at 4.5:1 on the chat, the sidebar and raised surfaces", (mode) => {
    for (const fg of ["--ink", "--body", "--muted"]) {
      for (const bg of ["--bg", "--side", "--raise", "--raise2", "--bub-bot", "--bub-me"]) {
        expect(contrast(rgb(mode, fg), rgb(mode, bg)), `${fg} on ${bg}`).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it.each(MODES)("%s: quiet 11px text reads at 4.5:1 on --side and --bg", (mode) => {
    for (const bg of ["--side", "--bg"]) {
      expect(contrast(rgb(mode, "--quiet"), rgb(mode, bg)), `--quiet on ${bg}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it.each(MODES)("%s: links, accent ink, and status colours read at 4.5:1 on the chat", (mode) => {
    for (const fg of ["--link", "--accent", "--ok", "--ok-text", "--danger", "--needs-text", "--warn-text"]) {
      expect(contrast(rgb(mode, fg), rgb(mode, "--bg")), fg).toBeGreaterThanOrEqual(4.5);
    }
    for (const bg of ["--bub-bot", "--bub-me"]) {
      expect(contrast(rgb(mode, "--link"), rgb(mode, bg)), `--link on ${bg}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it.each(MODES)("%s: spinner and --term-run read at 4.5:1 on --bg and --side", (mode) => {
    for (const fg of ["--spin", "--term-run"]) {
      for (const bg of ["--bg", "--side"]) {
        expect(contrast(rgb(mode, fg), rgb(mode, bg)), `${fg} on ${bg}`).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it.each(MODES)("%s: --on-accent reads at 4.5:1 on every stop of the OMH pink-violet gradient", (mode) => {
    for (const stop of ["--a1", "--a2", "--a3"]) {
      expect(contrast(rgb(mode, "--on-accent"), rgb(mode, stop)), stop).toBeGreaterThanOrEqual(4.5);
    }
  });

  it.each(MODES)("%s: the 16 ANSI colours keep 4.5:1 on --bg, --bub-bot and code blocks", (mode) => {
    const code = mix(rgb(mode, "--ink"), 5, rgb(mode, "--page"));
    for (let n = 0; n < 16; n++) {
      const fg = rgb(mode, `--ansi-${n}`);
      expect(contrast(fg, rgb(mode, "--bg")), `--ansi-${n} on --bg`).toBeGreaterThanOrEqual(4.5);
      expect(contrast(fg, rgb(mode, "--bub-bot")), `--ansi-${n} on --bub-bot`).toBeGreaterThanOrEqual(4.5);
      expect(contrast(fg, code), `--ansi-${n} on code`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("dark: a live dot in --a3 is told from the stage at 3:1", () => {
    expect(contrast(rgb("dark", "--a3"), rgb("dark", "--bg"))).toBeGreaterThanOrEqual(3);
  });
});

suite("hermes", "#0000f2");
suite("amethyst", "#6c48b5");
