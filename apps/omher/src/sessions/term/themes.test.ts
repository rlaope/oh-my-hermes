import { afterEach, describe, expect, it } from "vitest";
import { setPagePalette } from "../../theme/pagePalette";
import { TERM_DEFAULTS } from "./settings";
import { ANSI_BRIGHT, ANSI_NORMAL, brightIsBrighter, isLightBackground, luminance, TERM_THEMES, termTheme, termThemeAsDrawn, termThemeById, termThemePick } from "./themes";
import { ORCA_TERM_THEMES } from "./themes-orca";

// Every palette in Orca's five theme files (in its catalog's order), then the five its GitHub theme plugin names.
const ORCA_NAMES = [
  "Ghostty Default Style Dark",
  "Builtin Tango Light",
  "Dracula",
  "One Dark",
  "Nord",
  "Monokai",
  "Tokyo Night",
  "Gruvbox Dark",
  "Catppuccin Mocha",
  "Solarized Dark",
  "Material Dark",
  "Ayu Dark",
  "Nightfox",
  "Kanagawa",
  "Rose Pine",
  "Everforest Dark",
  "Palenight",
  "Horizon Dark",
  "Night Owl",
  "Slatewave",
  "Solarized Light",
  "One Light",
  "Catppuccin Latte",
  "GitHub Light",
  "Rose Pine Dawn",
  "Gruvbox Light",
  "Tokyo Night Light",
  "Everforest Light",
  "Tango Dark",
  "Homebrew",
  "Snazzy",
  "GitHub Light Default",
  "GitHub Light High Contrast",
  "GitHub Dark Default",
  "GitHub Dark High Contrast",
  "GitHub Dark Dimmed",
];
const HEX = /^#(?:[0-9a-f]{6}|[0-9a-f]{8})$/;

describe("terminal theme catalog", () => {
  it("holds omher's own two first, then every Orca theme by name: 38 in all", () => {
    expect(ORCA_NAMES).toHaveLength(36);
    expect(ORCA_TERM_THEMES.map((t) => t.name)).toEqual(ORCA_NAMES);
    expect(TERM_THEMES.map((t) => t.name)).toEqual(["omher Dark", "omher Light", ...ORCA_NAMES]);
    expect(TERM_THEMES).toHaveLength(38);
    expect(TERM_THEMES.filter((t) => t.kind === "dark")).toHaveLength(26);
    expect(TERM_THEMES.filter((t) => t.kind === "light")).toHaveLength(12);
  });

  it("gives every theme its own id and name", () => {
    expect(new Set(TERM_THEMES.map((t) => t.id)).size).toBe(TERM_THEMES.length);
    expect(new Set(TERM_THEMES.map((t) => t.name)).size).toBe(TERM_THEMES.length);
    for (const t of TERM_THEMES) expect(t.id, t.name).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/);
  });

  it("gives every theme a background, a foreground and all 16 ANSI colours as hex, and no colour that is not hex", () => {
    for (const t of TERM_THEMES) {
      const colours = t.theme as Record<string, unknown>;
      for (const k of ["background", "foreground", ...ANSI_NORMAL, ...ANSI_BRIGHT]) expect(colours[k], `${t.name} ${k}`).toMatch(HEX);
      for (const [k, v] of Object.entries(colours)) expect(v, `${t.name} ${k}`).toMatch(HEX);
    }
    expect([...ANSI_NORMAL, ...ANSI_BRIGHT]).toHaveLength(16);
  });

  it("calls a theme light or dark by its background's luminance", () => {
    for (const t of TERM_THEMES) expect(isLightBackground(t.theme.background) ? "light" : "dark", t.name).toBe(t.kind);
  });

  it("keeps the colour keys Orca gives beyond the palette: the cursor, its accent and the selection's two", () => {
    const orca = (name: string) => ORCA_TERM_THEMES.find((t) => t.name === name)!.theme;
    expect(orca("Dracula")).toMatchObject({ background: "#282a36", foreground: "#f8f8f2", cursor: "#f8f8f2", cursorAccent: "#282a36", selectionBackground: "#44475a", selectionForeground: "#f8f8f2" });
    expect(orca("Solarized Light")).toMatchObject({ background: "#fdf6e3" });
    // each of the 31 catalog themes carries all four; the GitHub palettes carry what their files do
    for (const t of ORCA_TERM_THEMES.slice(0, 31)) for (const k of ["cursor", "cursorAccent", "selectionBackground", "selectionForeground"]) expect((t.theme as Record<string, unknown>)[k], `${t.name} ${k}`).toMatch(HEX);
    expect(orca("GitHub Dark Default")).toMatchObject({ background: "#010409", cursor: "#2f81f7" });
    expect(orca("GitHub Dark Default").selectionBackground).toBeUndefined();
    expect(orca("GitHub Light High Contrast")).toMatchObject({ selectionBackground: "#0e1116" });
  });

  it("a terminal uses the pick for the app theme in force, and omher's own when the pick is unknown", () => {
    expect(termThemePick("dark", TERM_DEFAULTS).id).toBe("omher-dark");
    expect(termThemePick("light", TERM_DEFAULTS).id).toBe("omher-light");
    const s = { ...TERM_DEFAULTS, themeDark: "dracula", themeLight: "solarized-light" };
    expect(termTheme("dark", s).background).toBe("#282a36");
    expect(termTheme("light", s).background).toBe("#fdf6e3");
    // either pick may be a theme of the other kind
    expect(termTheme("light", { ...s, themeLight: "dracula" }).background).toBe("#282a36");
    expect(termThemePick("dark", { ...s, themeDark: "gone" }).id).toBe("omher-dark");
    expect(termThemePick("light", { ...s, themeLight: "gone" }).id).toBe("omher-light");
    expect(termThemeById("gone")).toBeUndefined();
  });

  it("reads luminance from 3, 6 and 8 digit hex and nothing else", () => {
    expect(luminance("#000000")).toBe(0);
    expect(luminance("#ffffff")).toBeCloseTo(1, 6);
    expect(luminance("#fff")).toBeCloseTo(1, 6);
    expect(luminance("#ffffff80")).toBeCloseTo(1, 6);
    for (const bad of [undefined, "", "white", "#12", "rgb(0 0 0)"]) expect(luminance(bad)).toBeNull();
    // the split is where black text and white text contrast equally (luminance about 0.179)
    expect(isLightBackground("#777777")).toBe(true);
    expect(isLightBackground("#757575")).toBe(false);
    expect(isLightBackground(undefined)).toBe(false);
  });

  it("knows the themes whose bright colours are not their normal ones, brighter: the two Solarized, and no other", () => {
    expect(TERM_THEMES.filter((t) => !brightIsBrighter(t.theme)).map((t) => t.id)).toEqual(["solarized-dark", "solarized-light"]);
    // Solarized's bright green is a grey; Dracula's is a brighter green
    expect(termThemeById("solarized-light")!.theme.brightGreen).toBe("#586e75");
    // one grey bright slot is not enough (Gruvbox Dark's bright blue, Kanagawa's bright magenta)
    expect(brightIsBrighter(termThemeById("gruvbox-dark")!.theme)).toBe(true);
    expect(brightIsBrighter(termThemeById("kanagawa")!.theme)).toBe(true);
    // a theme with no palette at all draws bold as xterm always did
    expect(brightIsBrighter({})).toBe(true);
  });
});

describe("omher's own themes under the Hermes colour set", () => {
  afterEach(() => setPagePalette("omh"));
  const contrast = (a: string | undefined, b: string | undefined) => {
    const [hi, lo] = [luminance(a)!, luminance(b)!].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };

  it("are that set's pair, under their own id and name; every other set leaves them as they are", () => {
    const own = { dark: termTheme("dark", TERM_DEFAULTS), light: termTheme("light", TERM_DEFAULTS) };
    for (const set of ["graphite", "ocean", "forest", "sunset", "rose"]) {
      setPagePalette(set);
      expect(termTheme("dark", TERM_DEFAULTS), set).toBe(own.dark);
      expect(termTheme("light", TERM_DEFAULTS), set).toBe(own.light);
    }
    setPagePalette("hermes");
    const dark = termThemePick("dark", TERM_DEFAULTS);
    const light = termThemePick("light", TERM_DEFAULTS);
    expect([dark.id, dark.name, dark.kind]).toEqual(["omher-dark", "omher Dark", "dark"]);
    expect([light.id, light.name, light.kind]).toEqual(["omher-light", "omher Light", "light"]);
    // the stage's navy and the page's white (theme/tokens.css "hermes" --bg)
    expect(dark.theme).toMatchObject({ background: "#0e0e23", foreground: "#dcdce0" });
    expect(light.theme).toMatchObject({ background: "#ffffff", foreground: "#303037" });
    expect(isLightBackground(dark.theme.background)).toBe(false);
    expect(isLightBackground(light.theme.background)).toBe(true);
    // a pick that is gone falls back to the same pair
    expect(termTheme("dark", { ...TERM_DEFAULTS, themeDark: "gone" }).background).toBe("#0e0e23");
    // omher Dark picked for the light app theme is still the dark one of the pair
    expect(termTheme("light", { ...TERM_DEFAULTS, themeLight: "omher-dark" }).background).toBe("#0e0e23");
  });

  it("leave a theme picked from the catalog, and the catalog itself, as they are", () => {
    setPagePalette("hermes");
    expect(termTheme("dark", { ...TERM_DEFAULTS, themeDark: "dracula" }).background).toBe("#282a36");
    expect(termThemeById("omher-dark")!.theme.background).toBe("#0d0e11");
    const dracula = termThemeById("dracula")!;
    expect(termThemeAsDrawn(dracula)).toBe(dracula);
    expect(termThemeAsDrawn(termThemeById("omher-light")!).theme.background).toBe("#ffffff");
    expect(termThemeAsDrawn(termThemeById("omher-light")!).theme.blue).toBe("#0000f2");
  });

  it("stay the set's pair when one colour is edited, and an edit made under another set joins the pair", () => {
    // what Customize colours stores for one changed colour of the theme in force (settings/terminal/TermColors.tsx)
    const edited = { ...TERM_DEFAULTS, themeDark: "edited", edits: { dark: { base: "omher-dark", colors: { cursor: "#ff0000" } }, light: null } };
    expect(termTheme("dark", edited)).toMatchObject({ background: "#0d0e11", foreground: "#d6d9e0", cursor: "#ff0000" });
    setPagePalette("hermes");
    expect(termTheme("dark", edited)).toMatchObject({ background: "#0e0e23", foreground: "#dcdce0", blue: "#8585ff", cursor: "#ff0000" });
    expect(termThemePick("dark", edited)).toMatchObject({ id: "edited", name: "omher Dark", kind: "dark" });
    // an edit that started from a catalog theme is that theme's, whatever the set
    const dracula = { ...edited, edits: { dark: { base: "dracula", colors: { cursor: "#ff0000" } }, light: null } };
    expect(termTheme("dark", dracula)).toMatchObject({ background: "#282a36", cursor: "#ff0000" });
  });

  it("are the same object on every call, as a catalog theme is, so a preview holding one is not redrawn", () => {
    setPagePalette("hermes");
    expect(termThemePick("dark", TERM_DEFAULTS)).toBe(termThemePick("dark", TERM_DEFAULTS));
    expect(termTheme("light", TERM_DEFAULTS)).toBe(termTheme("light", TERM_DEFAULTS));
    expect(termThemeAsDrawn(termThemeById("omher-dark")!)).toBe(termThemePick("dark", TERM_DEFAULTS));
  });

  it("give every slot a hex colour, bright colours that are the normal ones brighter, and text that reads", () => {
    setPagePalette("hermes");
    for (const mode of ["dark", "light"] as const) {
      const th = termTheme(mode, TERM_DEFAULTS) as Record<string, string | undefined>;
      for (const key of ["background", "foreground", "cursor", "cursorAccent", ...ANSI_NORMAL, ...ANSI_BRIGHT]) expect(th[key], `${mode} ${key}`).toMatch(/^#[0-9a-f]{6}$/);
      expect(brightIsBrighter(th)).toBe(true);
      expect(contrast(th.foreground, th.background), `${mode} foreground`).toBeGreaterThanOrEqual(7);
      // the six hues a program writes text in (black and white are a terminal's own grays)
      for (const hue of ["red", "green", "yellow", "blue", "magenta", "cyan"]) expect(contrast(th[hue], th.background), `${mode} ${hue}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe("omher's own themes under the Amethyst colour set", () => {
  afterEach(() => setPagePalette("omh"));
  const contrast = (a: string | undefined, b: string | undefined) => {
    const [hi, lo] = [luminance(a)!, luminance(b)!].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };

  it("switches omher Dark and omher Light to the Amethyst obsidian/white pair with stable object identity", () => {
    setPagePalette("amethyst");
    const dark = termThemePick("dark", TERM_DEFAULTS);
    const light = termThemePick("light", TERM_DEFAULTS);
    expect([dark.id, dark.name, dark.kind]).toEqual(["omher-dark", "omher Dark", "dark"]);
    expect([light.id, light.name, light.kind]).toEqual(["omher-light", "omher Light", "light"]);
    expect(dark.theme).toMatchObject({ background: "#08070d", foreground: "#ddd7e9", cursor: "#b9a3e9" });
    expect(light.theme).toMatchObject({ background: "#ffffff", foreground: "#27222e", cursor: "#6a48b0" });
    expect(termThemePick("dark", TERM_DEFAULTS)).toBe(dark);
    expect(termThemePick("light", TERM_DEFAULTS)).toBe(light);
    expect(termTheme("dark", { ...TERM_DEFAULTS, themeDark: "dracula" }).background).toBe("#282a36");
  });

  it("gives every slot a hex colour, brighter brights, and WCAG AA contrast on both modes", () => {
    setPagePalette("amethyst");
    for (const mode of ["dark", "light"] as const) {
      const th = termTheme(mode, TERM_DEFAULTS) as Record<string, string | undefined>;
      for (const key of ["background", "foreground", "cursor", "cursorAccent", ...ANSI_NORMAL, ...ANSI_BRIGHT]) expect(th[key], `${mode} ${key}`).toMatch(/^#[0-9a-f]{6}$/);
      expect(brightIsBrighter(th)).toBe(true);
      expect(contrast(th.foreground, th.background), `${mode} foreground`).toBeGreaterThanOrEqual(7);
      for (const hue of ["red", "green", "yellow", "blue", "magenta", "cyan"]) expect(contrast(th[hue], th.background), `${mode} ${hue}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe("omher's default cool-slate themes (omh)", () => {
  afterEach(() => setPagePalette("omh"));
  const contrast = (a: string | undefined, b: string | undefined) => {
    const [hi, lo] = [luminance(a)!, luminance(b)!].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };

  it("matches cool-slate tokens and meets WCAG AA contrast on both modes", () => {
    setPagePalette("omh");
    const dark = termTheme("dark", TERM_DEFAULTS) as Record<string, string | undefined>;
    const light = termTheme("light", TERM_DEFAULTS) as Record<string, string | undefined>;
    expect(dark).toMatchObject({ background: "#0d0e11", foreground: "#d6d9e0", cursor: "#f3f4f6" });
    expect(light).toMatchObject({ background: "#ffffff", foreground: "#272b35", cursor: "#111318" });
    for (const [mode, th] of [["dark", dark], ["light", light]] as const) {
      for (const key of ["background", "foreground", "cursor", "cursorAccent", ...ANSI_NORMAL, ...ANSI_BRIGHT]) expect(th[key], `${mode} ${key}`).toMatch(/^#[0-9a-f]{6}$/);
      expect(brightIsBrighter(th)).toBe(true);
      expect(contrast(th.foreground, th.background), `${mode} foreground`).toBeGreaterThanOrEqual(7);
      for (const hue of ["red", "green", "yellow", "blue", "magenta", "cyan"]) expect(contrast(th[hue], th.background), `${mode} ${hue}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});
