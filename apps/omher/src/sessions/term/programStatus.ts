// A program's own report of what it is doing, OSC 7501 (the Program Status Protocol, revision 0.4 of 2026-10-10), read
// for its TERMINALS row (rule 79): any program that speaks it, not only Claude Code and Codex, can say it works, waits
// for the person, finished or failed, with no per-program code. omher reads the escape from the output it already
// draws, as it reads OSC 9;4, 133 and 7; it puts nothing into the program and writes nothing back, not even the
// answer to the `?` query. Pure: the parser and the mapping to a row's state; the wiring is sessions.ts.
//
// The grammar implemented, as the proposal gives it (xterm hands `parseProgramStatus` what lies between `7501;` and
// the terminator, ST `ESC \` or BEL):
//
//   OSC 7501 ; pairs ST          a report
//   OSC 7501 ; ? ST              feature detection: never answered here
//   pairs    := pair (":" pair)*
//   pair     := key "=" value
//   key      := [a-z]+                       at most 16 bytes (a longer one drops the report)
//   value    := [A-Za-z0-9_.,+/=-]*
//
// - whitespace around keys and values is removed; a malformed pair (no `=`, empty key, a byte outside the value set)
//   is skipped and the rest still counts; an unknown key is ignored; a repeated key: the last one wins.
// - `state` := idle | working | done | blocked | error | clear, required; a report without it or with another value is
//   ignored. `clear` without `id` removes every record.
// - `kind` := permission | question | auth, with `blocked` only (else none). `progress` := an integer 0..100, with
//   `working` or `blocked` only (else none). `app` := [A-Za-z0-9_.+-]{1,32}, else none; omher keeps only
//   [a-z0-9._-] (lower-cased), a `+` makes it none.
// - `title`, `msg` := standard base64 of UTF-8, padding optional. A report whose base64 does not decode or whose text
//   holds a control character (U+0000-U+001F, U+007F-U+009F) is dropped whole, as the proposal says.
// - `id` := segment ("/" segment)*: a record other than the program's own. A row shows only the program's own (root)
//   record, so a report with an `id`, a `clear` with one included, changes nothing here.
// - limits, each dropping the report whole: the report 4096 bytes, `msg` 2732 encoded / 2048 decoded, `title` 256 /
//   192.
//
// What omher keeps of a text is one line of at most TEXT_MAX characters, invisible formatting characters (direction
// overrides, zero-width marks) removed: the proposal lets a terminal shorten it.
import type { AgentState } from "../agentState";

export const REPORT_MAX = 4096;
export const KEY_MAX = 16;
export const MSG_ENC_MAX = 2732;
export const MSG_DEC_MAX = 2048;
export const TITLE_ENC_MAX = 256;
export const TITLE_DEC_MAX = 192;
export const APP_MAX = 32;
/** Characters of a report's `msg` or `title` omher keeps and shows. */
export const TEXT_MAX = 200;

export type ReportState = "idle" | "working" | "done" | "blocked" | "error";
export type ReportKind = "permission" | "question" | "auth";

/** One report about the program's own record. */
export interface ProgramStatus {
  state: ReportState;
  kind?: ReportKind;
  app?: string;
  title?: string;
  msg?: string;
  progress?: number;
}

export type ProgramReport = ProgramStatus | { clear: true };

const STATES: readonly string[] = ["idle", "working", "done", "blocked", "error"];
const KINDS: readonly string[] = ["permission", "question", "auth"];
const KEY = /^[a-z]+$/;
const VALUE = /^[A-Za-z0-9_.,+/=-]*$/;
const APP = new RegExp(`^[A-Za-z0-9._-]{1,${APP_MAX}}$`);
const B64 = /^[A-Za-z0-9+/]*={0,2}$/;
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/;
const INVISIBLE = /[\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]/g;

/** Base64 `v` as UTF-8 text of at most `max` bytes, or null (not base64, not UTF-8, too long, a control character). */
function decode(v: string, max: number): string | null {
  if (!B64.test(v)) return null;
  const bare = v.replace(/=+$/, "");
  if (bare.length % 4 === 1) return null;
  let bin: string;
  try {
    bin = atob(bare + "=".repeat((4 - (bare.length % 4)) % 4));
  } catch {
    return null;
  }
  if (bin.length > max) return null;
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    return null;
  }
  return CONTROL.test(text) ? null : text;
}

/** One line of at most TEXT_MAX characters (never half a surrogate pair), invisible formatting removed. */
const line = (text: string): string => Array.from(text.replace(INVISIBLE, "").replace(/\s+/g, " ").trim()).slice(0, TEXT_MAX).join("");

function parse(data: string): ProgramReport | null {
  if (typeof data !== "string" || data.length > REPORT_MAX) return null;
  const pairs = new Map<string, string>();
  for (const raw of data.split(":")) {
    const eq = raw.indexOf("=");
    if (eq < 0) continue;
    const k = raw.slice(0, eq).trim();
    const v = raw.slice(eq + 1).trim();
    if (!KEY.test(k) || !VALUE.test(v)) continue;
    if (k.length > KEY_MAX) return null;
    pairs.set(k, v);
  }
  const state = pairs.get("state");
  if (state === undefined || pairs.has("id")) return null;
  if (state === "clear") return { clear: true };
  if (!STATES.includes(state)) return null;
  const out: ProgramStatus = { state: state as ReportState };
  for (const [key, enc, dec] of [["title", TITLE_ENC_MAX, TITLE_DEC_MAX], ["msg", MSG_ENC_MAX, MSG_DEC_MAX]] as const) {
    const v = pairs.get(key);
    if (v === undefined) continue;
    if (v.length > enc) return null;
    const text = decode(v, dec);
    if (text === null) return null;
    const one = line(text);
    if (one) out[key] = one;
  }
  const kind = pairs.get("kind");
  if (state === "blocked" && kind !== undefined && KINDS.includes(kind)) out.kind = kind as ReportKind;
  const progress = pairs.get("progress");
  if ((state === "working" || state === "blocked") && progress !== undefined && /^\d{1,3}$/.test(progress) && Number(progress) <= 100) out.progress = Number(progress);
  const app = pairs.get("app");
  if (app !== undefined && APP.test(app)) out.app = app.toLowerCase();
  return out;
}

/** The report in OSC 7501's payload `data`, `{ clear: true }`, or null when it is not one that changes the row (a
 *  query, another record's, malformed, over a limit). Never throws. */
export function parseProgramStatus(data: string): ProgramReport | null {
  try {
    return parse(data);
  } catch {
    return null;
  }
}

/** A report as the row's state (agentState.ts `AgentState`, `by: "report"`): working; blocked as a wait for the person
 *  (`question` and `auth` want typing, so they read as a question; `permission` or none as an approval) with its line;
 *  done; error with its line. `idle` is null: the row goes back to what its output shows. Only the line that shows
 *  (a wait's Needs-you text, a failure's second line) is kept. */
export function reportState(p: ProgramStatus): AgentState | null {
  const text = p.msg ?? p.title;
  const said = text ? { reason: text } : {};
  if (p.state === "working") return { state: "working", by: "report" };
  if (p.state === "blocked") return { state: "waiting", wait: p.kind === "question" || p.kind === "auth" ? "question" : "permission", ...said, by: "report" };
  if (p.state === "done") return { state: "done", by: "report" };
  if (p.state === "error") return { state: "error", ...said, by: "report" };
  return null;
}

/** The person's Enter in the row ends a reported wait, finish or failure: they answered it or moved on, so an older
 *  report never stands over the turn the Enter starts. A reported `working` holds (the program still runs). */
export const endsAtEnter = (s: AgentState): boolean => s.state === "waiting" || s.state === "done" || s.state === "error";

/** A new shell prompt (OSC 133 `A`) ends a reported `working` or `blocked`, as the proposal requires; `done` and
 *  `error` survive it. */
export const endsAtPrompt = (s: AgentState): boolean => s.state === "working" || s.state === "waiting";
