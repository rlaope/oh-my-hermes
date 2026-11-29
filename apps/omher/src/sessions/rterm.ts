// A TERMINALS row on another computer (BOUNDARY rule 68): the person's own `ssh` to a computer of Remote machines, or
// to the server of remote-only mode, attached to a tmux session there named by the row's link id
// (src-tauri/src/rterm.rs). The page sends the shell only where the row runs (`on`: the computer's id, or `server`),
// the link id and a size. Because the session lives in tmux there, a dropped connection does not lose it: the page
// starts the same argv again, after the waits below, and the row shows how that goes. These helpers are pure.

import type { SessionRec } from "./agents";

/** The agent id of such a row. Not an id the shell's allow-list or a custom agent can have (`@` is outside the agent
 *  id shape), so no other path of an agent's takes it. */
export const RTERM = "@ssh";
/** `on` for the server of remote-only mode. */
export const SERVER = "server";

/** What the shell's `rterm.rs` `NO_TMUX` exit code says: tmux is not on that computer. */
export const NO_TMUX = 97;
/** `ssh`'s own failure (it cannot connect or log in, or the link dropped): the exit code that is tried again. */
export const SSH_FAILED = 255;
/** A start that ran this long was a healthy connection, so its drop counts as the first failure again (rule 31's
 *  `HEALTHY_LIFE`). */
export const HEALTHY_MS = 30_000;
/** After this many starts in a row that each ran less than HEALTHY_MS the row stops trying and offers Reconnect. */
export const MAX_TRIES = 10;
/** The wait before the next try grows from this... */
export const FIRST_WAIT_MS = 1_000;
/** ...doubling up to this (rule 31's 60 s). kasaterm doubles its wait from 0.5 s to 5 s; omher starts at 1 s and stops
 *  doubling at 60 s, since each try here is a new `ssh` and an `ssh -G` look. */
export const MAX_WAIT_MS = 60_000;

/** How the row's connection stands, as the row shows it. */
/** `refused`: its start was refused before any `ssh` ran or by the shell (the reason is the row's `error`). */
export type RemoteState = "connecting" | "connected" | "waiting" | "ended" | "stopped" | "notmux" | "refused";

/** What a row on another computer keeps of its connection: its state, how many tries in a row failed, and when the
 *  next try starts (ms since the epoch) while it waits. */
export interface RemoteLink {
  state: RemoteState;
  attempt?: number;
  retryAt?: number;
}

/** A row on another computer: its agent is RTERM and it names where it runs. */
export const isRemote = (rec: Pick<SessionRec, "agent" | "on"> | null | undefined): boolean => !!rec && rec.agent === RTERM && !!rec.on;

/** `server`, or a Remote machines id as the shell checks it (`peers::valid_id`: `^[a-z0-9][a-z0-9-]{0,31}$`, not `fold`
 *  or `agent`). Anything else is not a place a row can run. */
export function isOn(v: unknown): v is string {
  return typeof v === "string" && (v === SERVER || (/^[a-z0-9][a-z0-9-]{0,31}$/.test(v) && v !== "fold" && v !== "agent"));
}

/** The wait before try `attempt` (1-based): 1, 2, 4, 8, 16, 32, then 60 s. */
export function retryWait(attempt: number): number {
  const n = Math.max(1, Math.floor(attempt));
  return Math.min(MAX_WAIT_MS, FIRST_WAIT_MS * 2 ** Math.min(n - 1, 16));
}

/** What follows a row's `ssh` that ended with `code` (null: a signal) after running `ranMs`, when `attempt` tries in
 *  a row had failed before it:
 *  - 255 or a signal: try again, after `retryWait`; a start that ran HEALTHY_MS counts as the first failure again, and
 *    the MAX_TRIES-th failure in a row, each shorter than that, stops.
 *  - 97: tmux is not on that computer; never tried again.
 *  - anything else (0: the tmux session ended or was detached from inside it): the row ends. */
export function afterRemoteExit(code: number | null, ranMs: number, attempt: number): { kind: "retry"; attempt: number; waitMs: number } | { kind: "ended" | "notmux" | "stopped" } {
  if (code === NO_TMUX) return { kind: "notmux" };
  if (code !== null && code !== SSH_FAILED) return { kind: "ended" };
  const next = ranMs >= HEALTHY_MS ? 1 : attempt + 1;
  if (next >= MAX_TRIES) return { kind: "stopped" };
  return { kind: "retry", attempt: next, waitMs: retryWait(next) };
}
