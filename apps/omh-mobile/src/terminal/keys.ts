// What the extra-keys bar sends.

/** A control character for `d` typed with the sticky ctrl key, or null when `d` has none. */
export function withCtrl(d: string): string | null {
  if (d.length !== 1) return null;
  if (d === " " || d === "@") return "\x00";
  if (d === "?") return "\x7f";
  const c = d.toUpperCase().charCodeAt(0);
  return c >= 64 && c <= 95 ? String.fromCharCode(c & 0x1f) : null;
}

/** An arrow key: `ESC O A` in the application cursor mode (vim, less, tmux copy mode), `ESC [ A` otherwise, and
 *  `ESC [ 1;5 A` with ctrl. */
export function arrowSeq(dir: "A" | "B" | "C" | "D", applicationMode: boolean, ctrl: boolean): string {
  if (ctrl) return `\x1b[1;5${dir}`;
  return `\x1b${applicationMode ? "O" : "["}${dir}`;
}
