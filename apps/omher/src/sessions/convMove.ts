// Continue a TERMINALS Claude Code conversation on another computer (BOUNDARY rule 70). The row menu's "Continue on
// another computer…" opens a dialog (MoveConv.tsx) that has the shell check that computer (src-tauri/src/conv_move.rs
// `check`, read-only) and says what will happen; Move stops the row here, copies the conversation's own file there and
// opens a terminal row there (rule 68) whose tmux runs `claude --resume <id>` in the same folder (sessions.ts `moveTo`).
// Nothing moves without the person's click on Move. These helpers are pure.

import { t } from "../i18n";
import { needsYou, type AgentState } from "./agentState";
import type { SessionRec } from "./agents";
import { isUuid } from "./fgResume";

/** What a row moved to another computer keeps: its Claude Code conversation id and the folder it continues in there
 *  (the same path as here). Sent with `rterm_start`; the shell checks both again. */
export interface MovedConv {
  conv: string;
  cwd: string;
}

/** What the shell's check found (conv_move.rs `Checked`). */
export interface MoveChecked {
  cwd: string;
  bytes: number;
  here: string;
  there: string;
}

/** What the copy did (conv_move.rs `Sent`). */
export interface MoveSent {
  cwd: string;
  bytes: number;
}

/** Why a check or a move did not go through (conv_move.rs `Refusal`): a code the page words in the person's language
 *  ([`REFUSAL_WORDS`]), its values, the shell's English line for a code the page does not know, whether the row's
 *  terminal had been stopped, and whether the copy may have landed there all the same. */
export interface MoveRefusal {
  code: string;
  why: string;
  folder?: string;
  here?: string;
  there?: string;
  mb?: number;
  line?: string;
  stopped: boolean;
  maybeThere: boolean;
}

/** What `moveTo` came to when it did not move the conversation: the reason in the person's words, whether the row's
 *  terminal had been stopped (else nothing changed and the row still runs), and whether the copy may be there. */
export interface MoveOutcome {
  why: string;
  stopped: boolean;
  maybeThere: boolean;
}

/** A refusal from the shell (an object with a code), or anything else thrown (an error, a string): `other`, nothing
 *  stopped, unless it says otherwise. */
export function asRefusal(e: unknown): MoveRefusal {
  if (e && typeof e === "object" && typeof (e as { code?: unknown }).code === "string") {
    const o = e as Partial<MoveRefusal> & { code: string };
    return { ...o, code: o.code, why: typeof o.why === "string" ? o.why : "", stopped: o.stopped === true, maybeThere: o.maybeThere === true };
  }
  return { code: "other", why: e instanceof Error ? e.message : String(e), stopped: false, maybeThere: false };
}

/** The person's words for each code the shell sends (conv_move.rs `Refusal`), with its values; a code whose value did
 *  not come has wording that stands without it (no empty slot). */
export const REFUSAL_WORDS: Record<string, (r: MoveRefusal) => string> = {
  no_tmux: () => t("cmove.r.no_tmux"),
  no_claude: () => t("cmove.r.no_claude"),
  config_dir: () => t("cmove.r.config_dir"),
  not_yours: () => t("cmove.r.not_yours"),
  no_projects: () => t("cmove.r.no_projects"),
  not_same_folder: (r) => (r.folder ? t("cmove.r.not_same_folder", { folder: r.folder }) : t("cmove.r.not_same_folder0")),
  already_there: () => t("cmove.r.already_there"),
  no_version: () => t("cmove.r.no_version"),
  no_hash: () => t("cmove.r.no_hash"),
  write_failed: () => t("cmove.r.write_failed"),
  arrived_wrong: () => t("cmove.r.arrived_wrong"),
  ssh: (r) => (r.line ? t("cmove.r.ssh", { line: r.line }) : t("cmove.r.ssh0")),
  signal: () => t("cmove.r.signal"),
  older: (r) => (r.here && r.there ? t("cmove.r.older", { here: r.here, there: r.there }) : t("cmove.r.older0")),
  no_check: () => t("cmove.r.no_check"),
  timeout: () => t("cmove.r.timeout"),
  unconfirmed: () => t("cmove.r.unconfirmed"),
  not_id: () => t("cmove.r.not_id"),
  no_file: () => t("cmove.r.no_file"),
  two_files: () => t("cmove.r.two_files"),
  linked: () => t("cmove.r.linked"),
  empty: () => t("cmove.r.empty"),
  too_big: (r) => (typeof r.mb === "number" ? t("cmove.r.too_big", { mb: r.mb }) : t("cmove.r.too_big0")),
  no_cwd: () => t("cmove.r.no_cwd"),
  bang: (r) => (r.folder ? t("cmove.r.bang", { folder: r.folder }) : t("cmove.r.bang0")),
  not_posix: (r) => (r.folder ? t("cmove.r.not_posix", { folder: r.folder }) : t("cmove.r.not_posix0")),
  odd_name: (r) => (r.folder ? t("cmove.r.odd_name", { folder: r.folder }) : t("cmove.r.odd_name0")),
  renamed: () => t("cmove.r.renamed"),
  no_file_version: () => t("cmove.r.no_file_version"),
  grew: () => t("cmove.r.grew"),
  unreadable: () => t("cmove.r.unreadable"),
  unknown_start: () => t("cmove.r.unknown_start"),
  other_conv: () => t("cmove.r.other_conv"),
  list_silent: () => t("cmove.r.list_silent"),
  list_missing: () => t("cmove.r.list_missing"),
  now_other: () => t("cmove.r.now_other"),
  open_silent: () => t("cmove.r.open_silent"),
  open_here: () => t("cmove.r.open_here"),
  not_running: () => t("cmove.r.not_running"),
  did_not_stop: () => t("cmove.r.did_not_stop"),
  busy: () => t("cmove.r.busy"),
  no_ssh: () => t("cmove.r.no_ssh"),
  not_peer: () => t("cmove.r.not_peer"),
  no_row: () => t("cmove.r.no_row"),
};

/** Refusal `r` in the person's words: its code's sentence, else the shell's English line. */
export function refusalText(r: MoveRefusal): string {
  const w = REFUSAL_WORDS[r.code];
  return w ? w(r) : r.why;
}

/** The longest folder the shell takes (conv_move.rs `FOLDER_MAX`). */
export const FOLDER_MAX = 1024;

/** A conversation id as the shell takes it: a lowercase UUID. */
export const isConvId = (v: unknown): v is string => typeof v === "string" && isUuid(v) && v === v.toLowerCase();

/** A folder the shell could take (conv_move.rs `valid_folder`): absolute POSIX, no empty, `.` or `..` part, no `\`
 *  and no `!` (a csh or tcsh login shell there reads it as history). */
export function isMoveFolder(v: unknown): v is string {
  if (typeof v !== "string" || v.length < 2 || v.length > FOLDER_MAX || !v.startsWith("/") || v.endsWith("/")) return false;
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f\\!]/.test(v)) return false;
  return v
    .slice(1)
    .split("/")
    .every((p) => p !== "" && p !== "." && p !== "..");
}

/** A saved `moved` that is one, else undefined. */
export function parseMoved(v: unknown): MovedConv | undefined {
  if (!v || typeof v !== "object") return undefined;
  const o = v as Record<string, unknown>;
  return isConvId(o.conv) && isMoveFolder(o.cwd) ? { conv: o.conv, cwd: o.cwd } : undefined;
}

/** Whether row `rec` can be offered "Continue on another computer…": a Claude Code row opened as a terminal, with its
 *  conversation id, on this computer, whose program runs (the shell ties the move to that running terminal); with the
 *  switch and rule 68's switch on and somewhere to go. */
export function canMove(rec: Pick<SessionRec, "agent" | "open" | "agentSession" | "on" | "status">, o: { moveConv: boolean; remoteTerms: boolean; places: number; remoteOnly: boolean }): boolean {
  if (!o.moveConv || !o.remoteTerms || o.remoteOnly || o.places < 1) return false;
  return rec.agent === "claude" && rec.open === "terminal" && !rec.on && isConvId(rec.agentSession) && rec.status === "running";
}

/** Why Move is not offered now from the row's Claude Code state (rule 58, with rule 66's hooks), or null: working,
 *  or waiting for an approval or an answer (a bare wait that names nothing is a prompt at rest). */
export function busyState(state: AgentState | null | undefined): "working" | "waiting" | null {
  return state?.state === "working" ? "working" : needsYou(state) ? "waiting" : null;
}

/** A size the dialog shows: bytes, KB or MB, one decimal from 10 KB. */
export function sizeText(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb < 10 ? kb.toFixed(1) : Math.round(kb)} KB`;
  const mb = kb / 1024;
  return `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB`;
}
