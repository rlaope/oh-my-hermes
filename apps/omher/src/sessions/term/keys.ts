// The bytes a terminal's key row (TermKeys.tsx, on a phone with no hardware keyboard) types. They are what xterm itself
// sends for the same key, so the program cannot tell the row from a keyboard: an arrow is `ESC [ A`, or `ESC O A` once
// the program turned application cursor keys on (DECCKM, `term.modes.applicationCursorKeysMode`), and with Ctrl held
// `ESC [ 1 ; 5 A`. Ctrl with a character is the control code a keyboard sends (Ctrl+C is 0x03).

export type NamedKey =
  | "esc"
  | "tab"
  | "enter"
  | "up"
  | "down"
  | "left"
  | "right"
  | "home"
  | "end"
  | "pgup"
  | "pgdn"
  | "f1"
  | "f2"
  | "f3"
  | "f4"
  | "f5"
  | "f6"
  | "f7"
  | "f8"
  | "f9"
  | "f10"
  | "f11"
  | "f12";

const ARROW: Record<"up" | "down" | "left" | "right", string> = { up: "A", down: "B", right: "C", left: "D" };
const TILDE_KEY: Partial<Record<NamedKey, number>> = {
  pgup: 5,
  pgdn: 6,
  f5: 15,
  f6: 17,
  f7: 18,
  f8: 19,
  f9: 20,
  f10: 21,
  f11: 23,
  f12: 24,
};
const SS3_FKEY: Partial<Record<NamedKey, string>> = { f1: "P", f2: "Q", f3: "R", f4: "S" };

/** What the key row asks the terminal to type. */
export type KeyPress =
  | { kind: "named"; key: NamedKey; ctrl: boolean; alt?: boolean; shift?: boolean }
  | { kind: "text"; text: string; ctrl: boolean; alt?: boolean; shift?: boolean }
  | { kind: "paste"; text: string };

function modifierParam(ctrl?: boolean, alt?: boolean, shift?: boolean): number {
  let m = 1;
  if (shift) m += 1;
  if (alt) m += 2;
  if (ctrl) m += 4;
  return m;
}

/** The control code of `ch` with Ctrl held (a keyboard's own: Ctrl+A is 0x01, Ctrl+[ is Esc), or null when it has none
 *  (a digit, a letter of another script): then the character goes as it is. */
export function ctrlCode(ch: string): string | null {
  if (ch.length !== 1) return null;
  if (/^[a-z]$/i.test(ch)) return String.fromCharCode(ch.toLowerCase().charCodeAt(0) - 96);
  switch (ch) {
    case " ":
    case "@":
      return "\x00";
    case "[":
      return "\x1b";
    case "\\":
      return "\x1c";
    case "]":
      return "\x1d";
    case "^":
      return "\x1e";
    case "_":
    case "/":
      return "\x1f";
    case "?":
      return "\x7f";
    default:
      return null;
  }
}

/** The text typed for `press`. `appCursor`: the program turned application cursor keys on. */
export function keyText(press: Exclude<KeyPress, { kind: "paste" }>, appCursor: boolean): string {
  const ctrl = Boolean(press.ctrl);
  const alt = Boolean(press.alt);
  const shift = Boolean(press.shift);
  if (press.kind === "text") {
    let raw = press.text;
    if (shift && !ctrl && raw.length === 1 && /^[a-z]$/.test(raw)) raw = raw.toUpperCase();
    const out = (ctrl && ctrlCode(raw)) || raw;
    return alt ? `\x1b${out}` : out;
  }
  const mod = modifierParam(ctrl, alt, shift);
  switch (press.key) {
    case "esc":
      return "\x1b";
    case "tab":
      if (shift && !ctrl && !alt) return "\x1b[Z";
      return alt ? "\x1b\t" : "\t";
    case "enter":
      if (shift && !ctrl && !alt) return "\x1b[13;2u";
      return alt ? "\x1b\r" : "\r";
    case "home":
      return mod > 1 ? `\x1b[1;${mod}H` : `${appCursor ? "\x1bO" : "\x1b["}H`;
    case "end":
      return mod > 1 ? `\x1b[1;${mod}F` : `${appCursor ? "\x1bO" : "\x1b["}F`;
    case "up":
    case "down":
    case "left":
    case "right":
      if (mod > 1) return `\x1b[1;${mod}${ARROW[press.key]}`;
      return `${appCursor ? "\x1bO" : "\x1b["}${ARROW[press.key]}`;
    default: {
      const f = SS3_FKEY[press.key];
      if (f) return mod > 1 ? `\x1b[1;${mod}${f}` : `\x1bO${f}`;
      const tilde = TILDE_KEY[press.key];
      if (tilde !== undefined) return mod > 1 ? `\x1b[${tilde};${mod}~` : `\x1b[${tilde}~`;
      return "";
    }
  }
}
