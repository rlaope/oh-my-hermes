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

// One answer xterm.js sends on its own to a query from the remote: device attributes (CSI ? … c, CSI > … c), cursor
// position (CSI row ; col R), status and colour scheme (CSI … n, CSI ? 997 ; Ps n), mode reports (CSI … $ y), focus (CSI I, CSI O), window reports
// (CSI … t), and OSC or DCS replies. No key the person presses produces one of these.
const REPORT = /\x1b\[(?:\?[\d;]*c|>[\d;]*c|\d+;\d+R|\??[\d;]*n|\??[\d;]*\$y|[IO]|[\d;]+t)|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1bP[^\x1b]*\x1b\\/y;

/** True when `d` is made only of answers the terminal sent itself (see REPORT), so not something typed. */
export function isTerminalReport(d: string): boolean {
  if (!d.startsWith("\x1b")) return false;
  let at = 0;
  while (at < d.length) {
    REPORT.lastIndex = at;
    const m = REPORT.exec(d);
    if (!m) return false;
    at = REPORT.lastIndex;
  }
  return true;
}
