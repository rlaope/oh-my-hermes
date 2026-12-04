// The colour set in force, for what draws outside CSS: a terminal's own theme is a set of colours handed to xterm,
// so it cannot read `<html data-palette>` the way a stylesheet does. The store writes it when it starts and on every
// change (state/store.ts), before any effect runs, so a terminal made in the same tick already has the right set.
let current = "omh";

export const pagePalette = (): string => current;

export function setPagePalette(palette: string): void {
  current = palette;
}
