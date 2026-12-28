import type { ITheme } from "@xterm/xterm";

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
