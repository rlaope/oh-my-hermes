// The colours of a SESSIONS terminal. A catalog of named themes (xterm `ITheme`), and which one a terminal uses:
// the person's pick for the app theme in force (Settings), else omher's own. omher's two come first; the rest are
// Orca's palettes, carried over by scripts/import-orca-themes.mjs into themes-orca.ts.
import type { ITheme } from "@xterm/xterm";
import { readTermSettings, TERM_FONT_SIZE, TERM_LINE_HEIGHT, TERM_PADDING, writeTermSettings, type TermCustomTheme, type TermSettings } from "./settings";
import { editThemeFile, themeFile, type FileBackground, type FileLook, type FileTheme, type ThemeFile } from "./theme-files";
import { ORCA_TERM_THEMES } from "./themes-orca";
import { pagePalette } from "../../theme/pagePalette";

export interface TermTheme {
  id: string;
  /** The theme's own name, shown as it is (never translated). */
  name: string;
  kind: "dark" | "light";
  theme: ITheme;
  /** An edited theme (Customize colours): the theme its edits started from. */
  base?: TermTheme;
}

// Matched to omher's deep neutral charcoal tokens (--bg, --body, --ink, --line-strong, --ansi-*) so the terminal feels native.
const OMHER_DARK: ITheme = {
  background: "#0d0e11",
  foreground: "#d6d9e0",
  cursor: "#f3f4f6",
  cursorAccent: "#0d0e11",
  selectionBackground: "#3e424e66",
  selectionInactiveBackground: "#3e424e44",
  black: "#191b20",
  red: "#f28286",
  green: "#5ed49b",
  yellow: "#e6bc5c",
  blue: "#7eaaf8",
  magenta: "#d28ce8",
  cyan: "#67cfd8",
  white: "#d6d9e0",
  brightBlack: "#767b87",
  brightRed: "#ff9d9f",
  brightGreen: "#8ee6b7",
  brightYellow: "#f2d27d",
  brightBlue: "#9ec2ff",
  brightMagenta: "#e4aaf5",
  brightCyan: "#8ce2e8",
  brightWhite: "#f3f4f6",
};
const OMHER_LIGHT: ITheme = {
  background: "#ffffff",
  foreground: "#272b35",
  cursor: "#111318",
  cursorAccent: "#ffffff",
  selectionBackground: "#c0c5d088",
  selectionInactiveBackground: "#c0c5d055",
  black: "#111318",
  red: "#b52b22",
  green: "#126d3e",
  yellow: "#705200",
  blue: "#1d52bd",
  magenta: "#8d2c8d",
  cyan: "#096772",
  white: "#e4e7ec",
  brightBlack: "#656b78",
  brightRed: "#cf3f36",
  brightGreen: "#1d8a52",
  brightYellow: "#916b08",
  brightBlue: "#3468d6",
  brightMagenta: "#b32872",
  brightCyan: "#15828e",
  brightWhite: "#ffffff",
};

// omher's own two under the Hermes colour set (theme/tokens.css "hermes"), matched to its tokens the same way: the
// stage's navy and the page's white, its ink, its status colours and the inks Hermes gives its accents.
const HERMES_DARK: ITheme = {
  background: "#0e0e23",
  foreground: "#dcdce0",
  cursor: "#f2f2f2",
  cursorAccent: "#0e0e23",
  selectionBackground: "#4d4dff66",
  selectionInactiveBackground: "#4d4dff3a",
  black: "#171635",
  red: "#ff7373",
  green: "#3fd68a",
  yellow: "#f2c230",
  blue: "#8585ff",
  magenta: "#ff80b0",
  cyan: "#4fd8e0",
  white: "#dcdce0",
  brightBlack: "#7c7c8c",
  brightRed: "#ff9a9a",
  brightGreen: "#6fe6a8",
  brightYellow: "#f7d766",
  brightBlue: "#a8a8ff",
  brightMagenta: "#ffa6c8",
  brightCyan: "#7fe9ee",
  brightWhite: "#f2f2f2",
};
const HERMES_LIGHT: ITheme = {
  background: "#ffffff",
  foreground: "#303037",
  cursor: "#171719",
  cursorAccent: "#ffffff",
  selectionBackground: "#0000f233",
  selectionInactiveBackground: "#0000f21f",
  black: "#171719",
  red: "#b3293d",
  green: "#0f6d4a",
  yellow: "#8a4b00",
  blue: "#0000f2",
  magenta: "#b0124f",
  cyan: "#00696b",
  white: "#e5e5e5",
  brightBlack: "#6a6a74",
  brightRed: "#d0384d",
  brightGreen: "#16855b",
  brightYellow: "#a86a00",
  brightBlue: "#2b2bff",
  brightMagenta: "#c9306a",
  brightCyan: "#0b858a",
  brightWhite: "#ffffff",
};

// omher's own two under the Amethyst colour set (theme/tokens.css "amethyst"): obsidian void dark and crisp white
// light, aligned with its ink, amethyst cursor/magenta, warm gold yellow and WCAG AA ANSI ladder.
const AMETHYST_DARK: ITheme = {
  background: "#08070d",
  foreground: "#ddd7e9",
  cursor: "#b9a3e9",
  cursorAccent: "#08070d",
  selectionBackground: "#6c48b555",
  selectionInactiveBackground: "#6c48b533",
  black: "#13111a",
  red: "#ee868e",
  green: "#6fd1a0",
  yellow: "#eaaf55",
  blue: "#8db4f5",
  magenta: "#c696e8",
  cyan: "#70ced6",
  white: "#ddd7e9",
  brightBlack: "#7a708c",
  brightRed: "#f7a4ab",
  brightGreen: "#95e2ba",
  brightYellow: "#f4ca82",
  brightBlue: "#aecbff",
  brightMagenta: "#dcb8f5",
  brightCyan: "#96e0e6",
  brightWhite: "#f5f2f8",
};
const AMETHYST_LIGHT: ITheme = {
  background: "#ffffff",
  foreground: "#27222e",
  cursor: "#6a48b0",
  cursorAccent: "#ffffff",
  selectionBackground: "#6441ab33",
  selectionInactiveBackground: "#6441ab1f",
  black: "#13111a",
  red: "#bf3844",
  green: "#166c44",
  yellow: "#8b5808",
  blue: "#2e54b5",
  magenta: "#883f80",
  cyan: "#0d6b75",
  white: "#e5dfee",
  brightBlack: "#685e7a",
  brightRed: "#d8525e",
  brightGreen: "#228558",
  brightYellow: "#a66c12",
  brightBlue: "#456cd1",
  brightMagenta: "#a4549c",
  brightCyan: "#188590",
  brightWhite: "#ffffff",
};

/** Every theme a person can pick. omher's own two come first and are the defaults. */
export const TERM_THEMES: readonly TermTheme[] = [
  { id: "omher-dark", name: "omher Dark", kind: "dark", theme: OMHER_DARK },
  { id: "omher-light", name: "omher Light", kind: "light", theme: OMHER_LIGHT },
  ...ORCA_TERM_THEMES,
];

/** The eight normal ANSI colours, in their order (a theme's swatch shows them). */
export const ANSI_NORMAL = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"] as const;
/** The eight bright ones, in the same order. */
export const ANSI_BRIGHT = ["brightBlack", "brightRed", "brightGreen", "brightYellow", "brightBlue", "brightMagenta", "brightCyan", "brightWhite"] as const;

export const termThemeById = (id: string): TermTheme | undefined => TERM_THEMES.find((t) => t.id === id);

/** A catalog theme as it is drawn now. omher's own two are "the page's own colours", so under surface-redefining
 *  colour sets ("hermes", "amethyst") they take that set's pair; they keep their id and name, and every other theme
 *  (a pick from the catalog, an import, an edit) is drawn as it is. */
export function termThemeAsDrawn(t: TermTheme): TermTheme {
  const pal = pagePalette();
  if (pal === "hermes") return HERMES_OWN[t.id] ?? t;
  if (pal === "amethyst") return AMETHYST_OWN[t.id] ?? t;
  return t;
}
// made once: a caller that holds the entry (Settings > Terminal's preview redraws when its theme object changes)
// gets the same object on every call, as it does from the catalog
const HERMES_OWN: Record<string, TermTheme> = {
  "omher-dark": { ...TERM_THEMES[0], theme: HERMES_DARK },
  "omher-light": { ...TERM_THEMES[1], theme: HERMES_LIGHT },
};
const AMETHYST_OWN: Record<string, TermTheme> = {
  "omher-dark": { ...TERM_THEMES[0], theme: AMETHYST_DARK },
  "omher-light": { ...TERM_THEMES[1], theme: AMETHYST_LIGHT },
};

/** The id the person's own theme (Settings › Terminal › Import from…) is picked by. */
export const CUSTOM_THEME_ID = "custom";

/** The person's own theme as a catalog entry: a slot it leaves out takes omher's own colour of its kind (dark or
 *  light, read from its background); the cursor's text is the background. */
export function customTermTheme(c: TermCustomTheme): TermTheme {
  const kind = isLightBackground(c.colors.background ?? "#000000") ? "light" : "dark";
  return { id: CUSTOM_THEME_ID, name: c.name, kind, theme: colorsOver(kind === "light" ? OMHER_LIGHT : OMHER_DARK, c.colors) };
}

function colorsOver(base: ITheme, colors: ITheme): ITheme {
  const theme: ITheme = { ...base, ...colors };
  if (!colors.cursorAccent) theme.cursorAccent = theme.background;
  // a selection given as #rrggbb is opaque; the inactive one is it, fainter
  if (colors.selectionBackground) theme.selectionInactiveBackground = `${colors.selectionBackground}99`;
  return theme;
}

/** The id the colours edited by hand (Customize colours) are picked by, one set per app theme. */
export const EDITED_THEME_ID = "edited";

const borders = new WeakMap<ITheme, string>();
/** The pane border (split dividers) an edited theme sets; undefined: the page's own line colour. */
export const themeBorder = (theme: ITheme): string | undefined => borders.get(theme);

/** What the settings hold for a theme kept as a file (theme-files.ts): this and its folder's name. */
export const FILE_PREFIX = "file:";
export const fileThemeId = (folder: string): string => FILE_PREFIX + folder;

const drawn = new Map<string, { key: string; made: TermTheme }>();
/** A theme kept as a file, as a catalog entry: a colour it leaves out is omher's own of its kind, as drawn now. The same
 *  object while its colours are the same: a terminal handed a new one draws all its glyphs again. */
export function fileTermTheme(f: ThemeFile): TermTheme | null {
  const t = f.theme;
  if (!t) return null;
  const key = JSON.stringify([t.name, t.kind, t.colors, pagePalette()]);
  const had = drawn.get(f.id);
  if (had?.key === key) return had.made;
  const { border, ...colors } = t.colors ?? {};
  const theme = colorsOver(termThemeAsDrawn(termThemeById(`omher-${t.kind}`)!).theme, colors);
  if (border) borders.set(theme, border);
  const made: TermTheme = { id: fileThemeId(f.id), name: t.name, kind: t.kind, theme };
  drawn.set(f.id, { key, made });
  return made;
}

/** The name, kind and colours a theme has when it is written to a file. omher's own colours are left out, so a theme
 *  made from them goes on following the colour set. */
export function themeForFile(mode: "dark" | "light", t: TermTheme, s: TermSettings): Pick<FileTheme, "name" | "kind"> & { colors: NonNullable<FileTheme["colors"]> } {
  if (t.base) {
    const base = themeForFile(mode, t.base, s);
    return { ...base, colors: { ...base.colors, ...s.edits[mode]?.colors } };
  }
  if (t.id === CUSTOM_THEME_ID) return { name: t.name, kind: t.kind, colors: { ...s.custom?.colors } };
  if (t.id === "omher-dark" || t.id === "omher-light") return { name: t.name, kind: t.kind, colors: {} };
  // what its file says: as drawn it has omher's colours and a fainter selection too, which a file has no field for
  const file = t.id.startsWith(FILE_PREFIX) ? themeFile(t.id.slice(FILE_PREFIX.length))?.theme : undefined;
  if (file) return { name: t.name, kind: t.kind, colors: { ...file.colors } };
  return { name: t.name, kind: t.kind, colors: { ...(t.theme as NonNullable<FileTheme["colors"]>) } };
}

/** A catalog or imported theme, or one kept as a file, by id; omher's own for `mode` when it is not there. */
function basePick(mode: "dark" | "light", id: string, s: TermSettings): TermTheme {
  const file = id.startsWith(FILE_PREFIX) ? themeFile(id.slice(FILE_PREFIX.length)) : undefined;
  const kept = file && fileTermTheme(file);
  if (kept) return kept;
  if (id === CUSTOM_THEME_ID && s.custom) return customTermTheme(s.custom);
  return termThemeById(id) ?? termThemeById(mode === "light" ? "omher-light" : "omher-dark")!;
}

/** The theme edited by hand for app theme `mode`: its base theme with each changed colour; null when none. */
export function editedTermTheme(mode: "dark" | "light", s: TermSettings): TermTheme | null {
  const e = s.edits[mode];
  if (!e) return null;
  // an edit that started from omher's own theme started from it as drawn: changing one colour under the Hermes
  // colour set keeps the rest of that set's pair
  const base = termThemeAsDrawn(basePick(mode, e.base, s));
  const { border, ...colors } = e.colors;
  const theme: ITheme = { ...base.theme, ...colors };
  // a picked selection is opaque; the inactive one is it, fainter
  if (colors.selectionBackground) theme.selectionInactiveBackground = `${colors.selectionBackground}99`;
  if (border) borders.set(theme, border);
  return { id: EDITED_THEME_ID, name: base.name, kind: isLightBackground(theme.background) ? "light" : "dark", theme, base };
}

/** The catalog entry a terminal uses under app theme `mode`: the pick for that mode, else omher's own for it. */
export function termThemePick(mode: "dark" | "light", s: TermSettings): TermTheme {
  const id = mode === "light" ? s.themeLight : s.themeDark;
  if (id === EDITED_THEME_ID) return editedTermTheme(mode, s) ?? termThemeAsDrawn(basePick(mode, "", s));
  return termThemeAsDrawn(basePick(mode, id, s));
}

/** The theme a terminal uses under app theme `mode`. */
export function termTheme(mode: "dark" | "light", s: TermSettings): ITheme {
  return termThemePick(mode, s).theme;
}

/** What is behind the terminals (backdrop.ts): the picked file's background, a picture with whose it is and which. */
export type TermBackground = Exclude<FileBackground, { type: "image" }> | (Extract<FileBackground, { type: "image" }> & { id: string; picture: string });
/** The settings a terminal is drawn with: the person's, with what the picked theme's file sets over them. */
export type TermLook = TermSettings & { background?: TermBackground };

const LOOK_KEYS = ["fontFamily", "fontSize", "lineHeight", "cursorStyle", "cursorBlink", "padding"] as const satisfies readonly (keyof FileLook)[];

/** The file of the theme picked for app theme `mode`; undefined when that is not a file, or it cannot be drawn. */
export function pickedFile(mode: "dark" | "light", s: TermSettings): (ThemeFile & { theme: FileTheme }) | undefined {
  const id = mode === "light" ? s.themeLight : s.themeDark;
  const f = id.startsWith(FILE_PREFIX) ? themeFile(id.slice(FILE_PREFIX.length)) : undefined;
  return f?.theme ? (f as ThemeFile & { theme: FileTheme }) : undefined;
}

export function termLook(mode: "dark" | "light", s: TermSettings): TermLook {
  const f = pickedFile(mode, s);
  if (!f) return s;
  const set = Object.fromEntries(LOOK_KEYS.filter((k) => f.theme[k] !== undefined).map((k) => [k, f.theme[k]])) as FileLook;
  const b = f.theme.background;
  return { ...s, ...set, background: b.type === "image" ? { ...b, id: f.id, picture: f.picture } : b };
}

/** The app theme in force, as the page has it (app/theme.ts). */
const pageMode = (): "dark" | "light" => (typeof document !== "undefined" && document.documentElement?.dataset?.theme === "light" ? "light" : "dark");
export const termLookNow = (): TermLook => termLook(pageMode(), readTermSettings());

const LIMITS = { fontSize: TERM_FONT_SIZE, lineHeight: TERM_LINE_HEIGHT, padding: TERM_PADDING };
/** Change the look: what the picked theme's file sets is changed there, the rest in the person's settings. A font
 *  emptied in a theme leaves the theme, and the person's own holds again. */
export function writeTermLook(patch: FileLook, mode: "dark" | "light" = pageMode()): void {
  const f = pickedFile(mode, readTermSettings());
  const theirs = (k: string) => f?.theme[k as keyof FileLook] !== undefined;
  const part = (inFile: boolean) => Object.entries(patch).filter(([k]) => theirs(k) === inFile);
  // a size past the limits stops at them, as writeTermSettings has it for the person's own: the shell refuses the file
  const file = part(true).map(([k, v]) => {
    const limit = LIMITS[k as keyof typeof LIMITS];
    return [k, v === "" ? undefined : limit && typeof v === "number" ? Math.min(limit.max, Math.max(limit.min, v)) : v];
  });
  if (f && file.length) void editThemeFile(f.id, Object.fromEntries(file));
  const own = part(false);
  if (own.length) writeTermSettings(Object.fromEntries(own));
}

/** `#rgb`, `#rrggbb` or `#rrggbbaa` as channels 0..255; null for anything else. */
function hexRgb(color: string | undefined): [number, number, number] | null {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.exec((color ?? "").trim());
  if (!m) return null;
  const h = m[1].length === 3 ? [...m[1]].map((c) => c + c).join("") : m[1];
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}

/** The theme's background with no alpha: over a gradient or a picture (backdrop.ts) a terminal's background is
 *  transparent, and what has to cover a cell takes the colour under it. */
export const solidBackground = (theme: ITheme | undefined): string | undefined => theme?.background?.slice(0, 7);

/** WCAG relative luminance of a hex colour, 0 (black) to 1 (white); null when it is not a hex colour. */
export function luminance(color: string | undefined): number | null {
  const rgb = hexRgb(color);
  if (!rgb) return null;
  const [r, g, b] = rgb.map((c) => {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** How much colour a hex colour has, 0 (a grey) to 1 (HSL saturation); 0 when it is not a hex colour. */
function saturation(color: string | undefined): number {
  const rgb = hexRgb(color);
  if (!rgb) return 0;
  const [r, g, b] = rgb.map((c) => c / 255);
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const l = (max + min) / 2;
  return max === min ? 0 : (max - min) / (1 - Math.abs(2 * l - 1));
}

const HUES = ["Red", "Green", "Yellow", "Blue", "Magenta", "Cyan"] as const;
/** Below this a colour reads as a grey. */
const GREY_BELOW = 0.25;

/** Whether a theme's bright colours are its normal ones, brighter. In Solarized they are not: four of its six
 *  bright slots hold the theme's grey tones (its green's bright slot is a grey). A terminal that draws bold text in
 *  the bright slot, as xterm does by default, then shows a program's bold green as grey. False when half or more
 *  of the six coloured slots have a grey in their bright slot. */
export function brightIsBrighter(theme: ITheme): boolean {
  const t = theme as Record<string, string | undefined>;
  const greys = HUES.filter((h) => saturation(t[h.toLowerCase()]) >= GREY_BELOW && saturation(t[`bright${h}`]) < GREY_BELOW);
  return greys.length < HUES.length / 2;
}

/** A light background is one black text contrasts with at least as well as white text does (Orca's rule). A
 *  colour that cannot be read counts as dark. */
export function isLightBackground(color: string | undefined): boolean {
  const l = luminance(color);
  return l !== null && (l + 0.05) / 0.05 >= 1.05 / (l + 0.05);
}
