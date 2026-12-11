import type { ITheme } from "@xterm/xterm";
import type { SplashColors } from "../splash/LaunchSplash";

// omher's "amethyst" dark terminal theme (apps/omher/src/sessions/term/themes.ts, AMETHYST_DARK), so the phone's
// terminal looks like omher's.
export const TERM_THEME: ITheme = {
  background: "#08070d",
  foreground: "#ddd7e9",
  cursor: "#b79cff",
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

export const MONO = `"SF Mono", ui-monospace, Menlo, "Cascadia Mono", Consolas, "Roboto Mono", monospace`;

const MUTED = "#a39bb3";
// the omh TUI's own launch colours (src/tui/theme.py, LAUNCH_PALETTES["spectrum"]): its frames' muted violet, its
// labels' soft violet and its wordmark's rose, so the splash lands on the TUI in the TUI's colours
const EDGE = "#6e5a9e";
const ACCENT = "#b79cff";
const BRAND = "#f778ba";
const BORDER = "#3b3350";

// LaunchSplash.kt draws its ramp from the app palette (dim → bright) and the scramble glyphs in the border colour.
// Here the ramp runs edge violet → label violet → wordmark rose → --ink, so the shaded side of the torus sits deep and
// its lit side passes through the TUI's rose to near white.
export const SPLASH_COLORS: SplashColors = {
  background: TERM_THEME.background!,
  ramp: [EDGE, ACCENT, BRAND, "#f5f2f8"],
  scramble: BORDER,
  accent: ACCENT,
  muted: MUTED,
};

// The Hermes Agent TUI's own gold (hermes-agent ui-tui/src/theme.ts, DARK_SEEDS: border bronze, accent amber, primary
// gold, text cornsilk), for the splash that opens it: the ramp runs dark goldenrod → bronze → amber → gold → cornsilk,
// and the brighter glyphs glow amber over a bronze bloom. The background stays the terminal's, so the flight lands on
// the TUI without a seam.
export const HERMES_SPLASH_COLORS: SplashColors = {
  background: TERM_THEME.background!,
  ramp: ["#B8860B", "#CD7F32", "#FFBF00", "#FFD700", "#FFF8DC"],
  scramble: "#5C4314",
  accent: "#FFD700",
  muted: "#D8C48E",
  glow: "#FFBF00",
  bloom: "#CD7F32",
};

const ANSI: (keyof ITheme)[] = [
  "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
  "brightBlack", "brightRed", "brightGreen", "brightYellow", "brightBlue", "brightMagenta", "brightCyan", "brightWhite",
];

/** xterm's 256-colour palette entry `i` as `#rrggbb` (0–15 from the theme). */
export function paletteColor(i: number, theme: ITheme = TERM_THEME): string {
  if (i < 16) return (theme[ANSI[i]] as string | undefined) ?? "#ffffff";
  const hex = (n: number) => n.toString(16).padStart(2, "0");
  if (i < 232) {
    const v = i - 16;
    const level = (n: number) => (n === 0 ? 0 : 55 + n * 40);
    return `#${hex(level(Math.floor(v / 36)))}${hex(level(Math.floor(v / 6) % 6))}${hex(level(v % 6))}`;
  }
  const g = 8 + (i - 232) * 10;
  return `#${hex(g)}${hex(g)}${hex(g)}`;
}
