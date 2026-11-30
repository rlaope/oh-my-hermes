// The Hermes Kanban board as OMH reads it: `bots.kanban_board` -> the bridge's one `omh hermes kanban` (BOUNDARY
// rule 77), `omh_kanban_board/v1`, every field already checked and clipped by the bridge. Store-free: the caller hands
// in its own request function, so this file names no bridge and keeps no answer. `status` is Hermes' own word;
// `evidence` is OMH's (`reported done` is the worker's report about itself, `verified` only Hermes' own exact-head PR
// acceptance), the same words the OMH TUI and `omh coding status` print for the same board.

export const KANBAN_BOARD_OP = "bots.kanban_board" as const;

/** Hermes' board statuses in the order a board draws its columns. */
export const KANBAN_STATUSES = ["triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done", "archived"] as const;
export type KanbanStatus = (typeof KANBAN_STATUSES)[number] | "unknown";
export type KanbanEvidence = "not run" | "running" | "reported done" | "verified" | "failed" | "blocked" | "cancelled";
export type KanbanState = "ok" | "no_board" | "needs_hermes" | "unreadable" | "refused";

/** The PR completion contract Hermes keeps on the task, and the CI word of its own acceptance receipt ("" before one). */
export interface KanbanContract {
  kind: "local" | "repo" | "pr" | "unknown";
  repo: string;
  pr_url: string;
  pr_number: number | null;
  ci: string;
}

/** The worker's own Hermes session, when OMH could link it to the task. */
export interface KanbanWorker {
  model: string;
  effort: string;
  tokens: number;
  turns: number;
  tools: number;
  cost_usd?: number;
}

export interface KanbanTask {
  id: string;
  title: string;
  status: KanbanStatus;
  /** The OMH HUD's verdict for the status. */
  lane: "queued" | "running" | "stale" | "blocked" | "done";
  evidence: KanbanEvidence;
  /** The profile the task is assigned to ("" for none). */
  assignee: string;
  parents: string[];
  children: string[];
  created_at: number | null;
  updated_at: number | null;
  started_at: number | null;
  completed_at: number | null;
  runs: number;
  retry_pending: boolean;
  contract: KanbanContract | null;
  worker: KanbanWorker | null;
  /** Blocked (or sent to triage by Hermes' unblock-loop breaker): what is in the way, and where that text came from. */
  block_reason?: string;
  block_reason_source?: string;
  block_kind?: string;
}

export interface KanbanBoard {
  state: KanbanState;
  board: string;
  boards: string[];
  /** false with `needs_hermes`: the board predates the PR contract and typed blocks; `min` is the Hermes to update to. */
  hermes_version_ok: boolean;
  min: string;
  dispatcher_presence: "observed" | "not_observed" | "unknown";
  selection_capped: boolean;
  tasks: KanbanTask[];
}

/** `bots.kanban_board`: `missing` when no `omh` is on this computer, `unavailable` when it gave no board answer. */
export interface KanbanBoardRead {
  omh: "ok" | "missing" | "unavailable";
  board: KanbanBoard | null;
}

export type KanbanAsk = (op: typeof KANBAN_BOARD_OP, params: Record<string, never>) => Promise<unknown>;

const UNAVAILABLE: KanbanBoardRead = { omh: "unavailable", board: null };
const STATES = new Set<string>(["ok", "no_board", "needs_hermes", "unreadable", "refused"]);

/** The op's answer as a `KanbanBoardRead`, or `unavailable` for anything that is not one. */
export function parseKanbanBoardRead(value: unknown): KanbanBoardRead {
  if (!value || typeof value !== "object") return UNAVAILABLE;
  const v = value as { omh?: unknown; board?: unknown };
  if (v.omh === "missing") return { omh: "missing", board: null };
  if (v.omh !== "ok" || !v.board || typeof v.board !== "object") return UNAVAILABLE;
  const b = v.board as Partial<KanbanBoard>;
  if (typeof b.state !== "string" || !STATES.has(b.state) || !Array.isArray(b.tasks)) return UNAVAILABLE;
  return { omh: "ok", board: b as KanbanBoard };
}

/** Ask the bridge once (the caller's own request function) and parse the answer; a failed ask is `unavailable`. */
export async function loadKanbanBoard(ask: KanbanAsk): Promise<KanbanBoardRead> {
  try {
    return parseKanbanBoardRead(await ask(KANBAN_BOARD_OP, {}));
  } catch {
    return UNAVAILABLE;
  }
}

function emptyColumns<T>(make: () => T): Record<KanbanStatus, T> {
  const out = {} as Record<KanbanStatus, T>;
  for (const s of [...KANBAN_STATUSES, "unknown" as const]) out[s] = make();
  return out;
}

/** The bot's own tasks, by status in board order: an assignee match on its profile name. A bot on another computer
 *  (`<peer>:<profile>`) has none here: this board is this computer's. */
export function groupForBot(board: KanbanBoard | null, bot: string | { name: string }): Record<KanbanStatus, KanbanTask[]> {
  const columns = emptyColumns<KanbanTask[]>(() => []);
  const name = (typeof bot === "string" ? bot : bot.name).trim().toLowerCase();
  if (!board || !name || name.includes(":")) return columns;
  for (const task of board.tasks) {
    if (task.assignee !== name) continue;
    (columns[task.status] ?? columns.unknown).push(task);
  }
  return columns;
}

export function countsByStatus(tasks: readonly KanbanTask[]): Record<KanbanStatus, number> {
  const counts = emptyColumns(() => 0);
  for (const task of tasks) counts[task.status in counts ? task.status : "unknown"] += 1;
  return counts;
}

/** The two words a card shows: Hermes' status and OMH's evidence word, as the OMH TUI and `omh coding status` say
 *  them for the same task. */
export function taskWords(task: KanbanTask): { status: KanbanStatus; evidence: KanbanEvidence } {
  return { status: task.status, evidence: task.evidence };
}

/** One line for a card: the status, and the evidence word when it says more (`done · reported done`). */
export function taskLabel(task: KanbanTask): string {
  const { status, evidence } = taskWords(task);
  return status === evidence ? status : `${status} · ${evidence}`;
}
