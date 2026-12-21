// The whole Kanban board (rule 77's `bots.kanban_board`) as Tasks › Items › All bots and Needs you use it: one shared
// read, kept 30 s, so the board view and the Needs-you strip never ask twice for the same answer; a read already on its
// way is joined. It rides the app's own bridge connection (the store's client, as every other read does), never a
// socket of its own. Pure helpers beside it: the board's columns, a done card's evidence word, and which blocked tasks
// wait on the person (Needs you), by the kind Hermes typed the block with. Reads only: nothing here writes to a board.
import { useSyncExternalStore } from "react";
import type { Key } from "../i18n";
import { BridgeClient } from "../lib/bridge";
import { loadKanbanBoard, parseKanbanBoardRead, type KanbanAsk, type KanbanBoardRead, type KanbanStatus, type KanbanTask as BoardTask } from "../lib/kanbanBoard";
import { getStore } from "../state/store";

/** How long one board answer is shared before the next read asks again (ms). */
export const BOARD_TTL_MS = 30_000;
/** How often a shown board, and the Needs-you strip, read again (ms). */
export const BOARD_POLL_MS = 60_000;

// ---- the shared read ------------------------------------------------------------------------------------------------

const bridgeAsk: KanbanAsk = () => getStore().actions.kanbanBoard();
let ask: KanbanAsk = bridgeAsk;
let kept: { read: KanbanBoardRead; at: number } | null = null;
let inflight: Promise<KanbanBoardRead> | null = null;
const subs = new Set<() => void>();

/** The board, from the last answer when it is younger than `BOARD_TTL_MS` (unless `fresh`), else one new read; a
 *  read on its way is joined, never doubled. A failed read is `unavailable` (loadKanbanBoard never rejects). */
export function readBoard(fresh = false): Promise<KanbanBoardRead> {
  if (inflight) return inflight;
  if (!fresh && kept && Date.now() - kept.at < BOARD_TTL_MS) return Promise.resolve(kept.read);
  const p = loadKanbanBoard(ask).then((read) => {
    kept = { read, at: Date.now() };
    inflight = null;
    for (const fn of subs) fn();
    return read;
  });
  inflight = p;
  return p;
}

/** The last board answer (null before the first). */
export const boardNow = (): KanbanBoardRead | null => kept?.read ?? null;

export function useBoard(): KanbanBoardRead | null {
  return useSyncExternalStore(
    (fn) => {
      subs.add(fn);
      return () => void subs.delete(fn);
    },
    boardNow,
    boardNow,
  );
}

const SLUG_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
let namedClient: BridgeClient | null = null;

/** Read one named Hermes Kanban board slug for a room-linked board (BOUNDARY rule 111). */
export async function readNamedBoard(slug: string): Promise<KanbanBoardRead> {
  const clean = slug.trim();
  if (!SLUG_RE.test(clean)) return { omh: "unavailable", board: null };
  try {
    if (!namedClient) namedClient = new BridgeClient();
    await namedClient.connect();
    const raw = await (namedClient.request.bind(namedClient) as unknown as (
      op: string,
      params: Record<string, unknown>,
    ) => Promise<unknown>)("bots.kanban_board_named", { board: clean });
    return parseKanbanBoardRead(raw);
  } catch {
    return { omh: "unavailable", board: null };
  }
}

/** Tests: forget the kept answer, and ask through `fn` (the bridge again when omitted). */
export function resetBoard(fn?: KanbanAsk): void {
  kept = null;
  inflight = null;
  ask = fn ?? bridgeAsk;
  for (const s of subs) s();
}

// ---- the board's columns --------------------------------------------------------------------------------------------

/** The columns All bots draws, in order. Scheduled folds into To do, archived is not shown, and a status this build
 *  does not know waits in Triage, where a person sorts it. */
export const BOARD_COLUMNS = ["triage", "todo", "ready", "running", "blocked", "review", "done"] as const;
export type BoardColumn = (typeof BOARD_COLUMNS)[number];
export const COLUMN_KEY: Record<BoardColumn, Key> = {
  triage: "kv.col.triage",
  todo: "kv.col.todo",
  ready: "kv.col.ready",
  running: "kv.col.running",
  blocked: "kv.col.blocked",
  review: "kv.col.review",
  done: "kv.col.done",
};

export function columnOf(status: KanbanStatus | string): BoardColumn | null {
  if (status === "archived") return null;
  if (status === "scheduled") return "todo";
  return (BOARD_COLUMNS as readonly string[]).includes(status) ? (status as BoardColumn) : "triage";
}

/** Every column with its tasks, newest first (done by when it finished). Empty columns stay: the board keeps its shape. */
export function boardColumns(tasks: readonly BoardTask[]): { column: BoardColumn; tasks: BoardTask[] }[] {
  const by = new Map<BoardColumn, BoardTask[]>(BOARD_COLUMNS.map((c) => [c, []]));
  for (const task of tasks) {
    const c = columnOf(task.status);
    if (c) by.get(c)!.push(task);
  }
  const when = (x: BoardTask) => x.completed_at ?? x.updated_at ?? x.started_at ?? x.created_at ?? 0;
  return BOARD_COLUMNS.map((column) => ({ column, tasks: by.get(column)!.sort((a, b) => when(b) - when(a)) }));
}

/** Which sides of the board's sideways scroll hold columns out of view (the edge cue fades those sides). */
export function sideOf(el: { scrollLeft: number; clientWidth: number; scrollWidth: number }): "left" | "right" | "both" | null {
  const left = el.scrollLeft > 1;
  const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
  return left && right ? "both" : left ? "left" : right ? "right" : null;
}

/** A done card's evidence: a green check only for `verified` (Hermes' own exact-head PR acceptance); anything else is
 *  the worker's own report, said in gray. Null for a card that is not done. */
export function doneEvidence(task: Pick<BoardTask, "status" | "evidence">): { verified: boolean; key: Key } | null {
  if (task.status !== "done") return null;
  return task.evidence === "verified" ? { verified: true, key: "kv.ev.verified" } : { verified: false, key: "kv.ev.reported" };
}

/** The one waiting line on a card: what a blocked task waits on (Hermes' block reason), or for a running task the
 *  assignee's spent subscription (`pool`, rule 73). */
export function boardWaitLine(task: Pick<BoardTask, "status" | "block_reason" | "assignee">, pool: (bot: string) => string | null): string | null {
  if (task.status === "blocked" || task.status === "triage") return task.block_reason || null;
  if (task.status === "running" && task.assignee) return pool(task.assignee);
  return null;
}

// ---- blocked tasks in Needs you -------------------------------------------------------------------------------------

/** The block kinds Hermes (`kanban_db.VALID_BLOCK_KINDS`) routes to a person: a question for them (`needs_input`) or
 *  something only they can grant (`capability`). `transient` clears with time and `dependency` waits on another task. */
const PERSON_KINDS = new Set(["needs_input", "capability"]);
/** Hermes' own PR-acceptance receipt line (kanban_pr_acceptance_store: `PR acceptance <classification>: …`), which the
 *  board reader gives as the reason of a card the failure breaker parked untyped: it waits on checks, then a retry. */
const PR_ACCEPTANCE = /^PR acceptance [a-z]+:/;

/** Whether a blocked task waits on the person, by what Hermes recorded, never by the reason's words: its kind is
 *  `needs_input` or `capability`, or it has no kind (a legacy block, listed so the person can look); never a retry
 *  Hermes will make itself (`retry_pending`, or its PR-acceptance receipt), and never while its assignee's subscriptions
 *  are spent (the pool's wait, rule 73). */
export function waitsOnPerson(
  task: Pick<BoardTask, "block_kind" | "block_reason" | "block_reason_source" | "retry_pending" | "assignee">,
  pool: (bot: string) => string | null,
): boolean {
  if (task.retry_pending) return false;
  if (task.block_reason_source === "last_failure_error" && PR_ACCEPTANCE.test(task.block_reason ?? "")) return false;
  if (task.block_kind && !PERSON_KINDS.has(task.block_kind)) return false;
  return !task.assignee || pool(task.assignee) === null;
}

/** One blocked task waiting on the person, as Needs you lists it. */
export interface BlockedAsk {
  /** the assignee bot (a bot on this computer) */
  bot: string;
  task: string;
  title: string;
  reason: string;
  /** false for a legacy block Hermes kept no kind for: listed as "Blocked · reason not typed" */
  typed: boolean;
  /** seconds since epoch: when the task last changed (its block) */
  ts: number;
}

/** The board's blocked tasks the person can act on, oldest first: status `blocked`, assigned to a bot of this computer
 *  (`local`: never a bot of another computer, never an unassigned task), and waiting on the person (`waitsOnPerson`).
 *  Only from a board Hermes answered `ok`. */
export function blockedAsks(read: KanbanBoardRead | null, local: ReadonlySet<string>, pool: (bot: string) => string | null): BlockedAsk[] {
  const board = read?.omh === "ok" ? read.board : null;
  if (!board || board.state !== "ok") return [];
  return board.tasks
    .filter((x) => x.status === "blocked" && !!x.assignee && local.has(x.assignee) && waitsOnPerson(x, pool))
    .map((x) => ({ bot: x.assignee, task: x.id, title: x.title, reason: x.block_reason ?? "", typed: !!x.block_kind, ts: x.updated_at ?? x.created_at ?? 0 }))
    .sort((a, b) => a.ts - b.ts);
}
