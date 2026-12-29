import type { ITheme } from "@xterm/xterm";
import type { TermTheme } from "./themes";

// The eight ANSI slots in terminal order. Both banks use the same order.
type AnsiBank = [
  black: string, red: string, green: string, yellow: string,
  blue: string, magenta: string, cyan: string, white: string,
];

export function withAnsiPalette(
  base: ITheme,
  [black, red, green, yellow, blue, magenta, cyan, white]: AnsiBank,
  [brightBlack, brightRed, brightGreen, brightYellow, brightBlue, brightMagenta, brightCyan, brightWhite]: AnsiBank,
): ITheme {
  return {
    ...base,
    black, red, green, yellow, blue, magenta, cyan, white,
    brightBlack, brightRed, brightGreen, brightYellow, brightBlue, brightMagenta, brightCyan, brightWhite,
  };
}

/** Full Orca palettes use an inverted cursor and regular selection text unless a slot is overridden. */
export function orcaTheme(
  id: string,
  name: string,
  kind: TermTheme["kind"],
  background: string,
  foreground: string,
  selectionBackground: string,
  normal: AnsiBank,
  bright: AnsiBank,
  overrides?: Pick<ITheme, "cursor" | "cursorAccent" | "selectionForeground">,
): TermTheme {
  const base = {
    background,
    foreground,
    cursor: foreground,
    cursorAccent: background,
    selectionBackground,
    selectionForeground: foreground,
    ...overrides,
  };
  return { id, name, kind, theme: withAnsiPalette(base, normal, bright) };
}
