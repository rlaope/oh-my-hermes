// A bot's Hermes Kanban items (BOUNDARY rule 74): the tasks Hermes keeps for the bot, as the bridge reads them through
// `hermes -p <bot> kanban list|show --json`. Pure helpers here: grouping, the status mark, "Done means", the PR chip
// and the one waiting line. Nothing here talks to the bridge (client.ts does).
import type { Key } from "../i18n";
import { poolWaitFor } from "../settings/accounts/poolWait";

export type KanbanStatus = "triage" | "todo" | "scheduled" | "ready" | "running" | "blocked" | "review" | "done" | "archived";

export interface KanbanPr {
  url: string;
  repo: string;
  number: number;
}

/** One task as `kanban.list` gives it (the bridge's `kanban_task`). */
export interface KanbanTask {
  id: string;
  title: string;
  status: KanbanStatus;
  assignee: string;
  /** Hermes' task body: the opening post, which is where a task says what "done" means. */
  body: string;
  result: string;
  created_at: number | null;
  started_at: number | null;
  completed_at: number | null;
  /** The chat or agent session the task was created from, when Hermes recorded one. */
  session_id: string | null;
  error: string | null;
  /** The completion contract's PR, else a run's `metadata.published_pr`. */
  pr: KanbanPr | null;
  /** A blocked or scheduled task: the reason of its newest block or schedule. */
  waiting: string | null;
}

export interface KanbanEvent {
  kind: string;
  line: string;
  at: number | null;
}
export interface KanbanComment {
  author: string;
  body: string;
  at: number | null;
}
/** One task as `kanban.show` gives it. */
export interface KanbanDetail extends KanbanTask {
  summary: string | null;
  parents: string[];
  children: string[];
  comments: KanbanComment[];
  events: KanbanEvent[];
}

/** The list's groups, in order. Blocked splits by who can move it: a person (Needs you) or time (Waiting). */
export type ItemGroup = "running" | "blocked" | "review" | "todo" | "done";
export const GROUPS: readonly ItemGroup[] = ["running", "blocked", "review", "todo", "done"];
export const GROUP_KEY: Record<ItemGroup, Key> = {
  running: "items.g.running",
  blocked: "items.g.blocked",
  review: "items.g.review",
  todo: "items.g.todo",
  done: "items.g.done",
};

export function groupOf(status: KanbanStatus): ItemGroup | null {
  switch (status) {
    case "running":
      return "running";
    case "blocked":
    case "scheduled":
      return "blocked";
    case "review":
      return "review";
    case "triage":
    case "todo":
    case "ready":
      return "todo";
    case "done":
      return "done";
    default:
      return null; // archived: not shown
  }
}

/** Tasks by group, each group newest first; empty groups are left out. */
export function grouped(tasks: readonly KanbanTask[]): { group: ItemGroup; tasks: KanbanTask[] }[] {
  const by = new Map<ItemGroup, KanbanTask[]>();
  for (const t of tasks) {
    const g = groupOf(t.status);
    if (!g) continue;
    by.set(g, [...(by.get(g) ?? []), t]);
  }
  const when = (t: KanbanTask) => t.completed_at ?? t.started_at ?? t.created_at ?? 0;
  return GROUPS.filter((g) => by.has(g)).map((group) => ({ group, tasks: [...by.get(group)!].sort((a, b) => when(b) - when(a)) }));
}

/** The status mark: a spinner (amber) while running, a check (green) when done, an x when archived, else a dot. */
export type StatusMark = "spin" | "check" | "x" | "wait" | "you" | "dot";
export function markOf(status: KanbanStatus): StatusMark {
  if (status === "running") return "spin";
  if (status === "done") return "check";
  if (status === "archived") return "x";
  if (status === "scheduled") return "wait";
  if (status === "blocked") return "you";
  return "dot";
}

export const STATUS_KEY: Record<KanbanStatus, Key> = {
  triage: "items.st.triage",
  todo: "items.st.todo",
  scheduled: "items.st.scheduled",
  ready: "items.st.ready",
  running: "items.st.running",
  blocked: "items.st.blocked",
  review: "items.st.review",
  done: "items.st.done",
  archived: "items.st.archived",
};

/** "Done means": the task's body, without a leading `Done means:` the bot already wrote. Empty when none. */
export function doneMeans(t: Pick<KanbanTask, "body">): string {
  return t.body.replace(/^\s*done means\s*:\s*/i, "").trim();
}

/** The PR chip's label: `owner/repo#n`. */
export const prLabel = (pr: KanbanPr) => `${pr.repo}#${pr.number}`;

/** The waiting text of a bot whose provider's credential pool is spent, e.g. "waiting on usage limit · back at 18:00",
 *  from the bot's last `accounts.pool` read (rule 73; settings/accounts/poolWait.ts); null when none says so. */
export function poolWaitText(bot: string): string | null {
  return poolWaitFor(bot);
}

/** The one waiting line under an item: Hermes' block or schedule reason; for a running item, the pool's word. */
export function waitingLine(t: Pick<KanbanTask, "status" | "waiting">, bot: string, pool: (bot: string) => string | null = poolWaitText): string | null {
  if (t.status === "blocked" || t.status === "scheduled") return t.waiting || null;
  if (t.status === "running") return pool(bot);
  return null;
}

/** Whether a Hermes version is one omher reads Kanban from (0.21.4+, the commands omher runs are unchanged since; an unknown version is let through). */
export function kanbanVersionOk(version: string | undefined | null): boolean {
  const m = /^(\d+)\.(\d+)\.(\d+)/.exec(version ?? "");
  if (!m) return true;
  const v = [Number(m[1]), Number(m[2]), Number(m[3])];
  if (v.every((n) => n === 0)) return true;
  for (const [i, want] of [0, 21, 4].entries()) if (v[i] !== want) return v[i] > want;
  return true;
}

export const COMMENT_MAX = 4000;
