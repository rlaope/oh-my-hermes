// Continue a TERMINALS Claude Code conversation on another computer (BOUNDARY rule 70). The row menu's "Continue on
// another computer…" opens a dialog (MoveConv.tsx) that has the shell check that computer (src-tauri/src/conv_move.rs
// `check`, read-only) and says what will happen; Move stops the row here, copies the conversation's own file there and
// opens a terminal row there (rule 68) whose tmux runs `claude --resume <id>` in the same folder (sessions.ts `moveTo`).
// Nothing moves without the person's click on Move. These helpers are pure.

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
