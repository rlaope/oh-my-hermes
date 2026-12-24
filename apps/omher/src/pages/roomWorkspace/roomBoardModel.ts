// Pure projection of a Room's live factory board: merges Room pending_actions, member-filtered (or linked-board)
// Hermes Kanban tasks, and member /dag run nodes into five compact columns:
//   To do · Working · Checking · Needs you · Done (the board draws Needs you first while something is in it)
// Strictly observed data only: never fabricates cross-model checks, recall hits, or verification badges.
import type { OpMap } from "../../lib/protocol";
import type { KanbanBoard, KanbanTask } from "../../lib/kanbanBoard";
import type { AgentRun, RunNode, RunOrigin } from "../../lib/runs";
import { SECRET_MASK } from "../../lib/secrets";
import { t, type Key } from "../../i18n";
import { riskOf } from "../../chat/cards/risk";
import { doneEvidence, waitsOnPerson } from "../../items/board";

export type RoomBoardColumn = "todo" | "working" | "checking" | "needs_you" | "done";

export const ROOM_BOARD_COLUMNS: readonly RoomBoardColumn[] = [
  "todo",
  "working",
  "checking",
  "needs_you",
  "done",
];

export type RoomPendingAction = NonNullable<OpMap["rooms.state"]["result"]["pending_actions"]>[number];
export type RoomMemberActivity = NonNullable<OpMap["rooms.state"]["result"]["member_activity"]>[number];

export interface RoomBoardCard {
  id: string;
  column: RoomBoardColumn;
  source: "pending" | "kanban" | "dag";
  title: string;
  /** Short monospace badge (task id, PR owner/repo#n, or node id). */
  code: string;
  /** Profile name of the assigned bot (used for Avatar lookup). */
  assignee: string;
  assigneeLabel: string;
  /** Observed model label (never guessed). */
  model: string;
  /** Short live step or detail line. */
  step: string;
  /** Sub-badge (e.g., "Triage", "Scheduled", "DAG", "Cross-model"). */
  badge?: string;
  /** Observed cross-model checker label (only when verifier model != builder model). */
  crossModel?: boolean;
  /** Observed failure/rejection/block reason box text. */
  alert?: string;
  /** Observed done evidence line + whether Hermes/OMH verified it. */
  evidence?: { text: string; verified: boolean };
  /** Sort timestamp (epoch seconds). */
  ts: number;
  /** Original payload refs for click/inline actions. */
  pending?: RoomPendingAction;
  kanban?: { task: KanbanTask; board: string; canUnblock: boolean };
  dag?: { bot: string; runId: string; runTitle: string; node: RunNode };
}

export interface RoomBoardSummary {
  todo: number;
  working: number;
  checking: number;
  needs_you: number;
  done: number;
  total: number;
}

const SLUG_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const GROUP_TITLE_RE = /^Group:\s*(\S+)$/i;
const ROOM_BOARD_PREFIX = "omher.roomBoard.";
const ROOM_SPLIT_KEY = "omher.roomSplit";
const ROOM_WORKBENCH_KEY = "omher.roomWorkbenches";
/** Completed /dag runs older than 24h stay off the live Room board so finished plans don't pile up forever. */
const DAG_DONE_WINDOW_S = 24 * 60 * 60;
const RISKY_CMD_RE = /\b(rm\s+-rf|git\s+push|gh\s+release|deploy|publish|drop\s+table|sudo|chmod|chown|kill|terraform\s+apply)\b/i;

export function isRiskyApproval(pa: Pick<RoomPendingAction, "command" | "description" | "reason">): boolean {
  const hay = [pa.command, pa.description, pa.reason].filter(Boolean).join(" ");
  return RISKY_CMD_RE.test(hay) || riskOf(hay).length > 0;
}

/** Why this approval can only be denied, or null when it can be allowed. */
export function denyOnlyWhy(pa: Pick<RoomPendingAction, "command" | "description" | "reason" | "deny_only">): Key | null {
  if (!pa.command) return "rooms.denyNoText";
  if (!pa.deny_only) return null;
  return [pa.command, pa.description, pa.reason].some((text) => text?.includes(SECRET_MASK)) ? "rooms.denyHidden" : "rooms.denyOnly";
}

export function readRoomBoardSlug(roomId: string): string | null {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(`${ROOM_BOARD_PREFIX}${roomId}`) : null;
    return raw && SLUG_RE.test(raw) ? raw : null;
  } catch {
    return null;
  }
}

export function writeRoomBoardSlug(roomId: string, slug: string | null): void {
  try {
    if (typeof localStorage === "undefined") return;
    const key = `${ROOM_BOARD_PREFIX}${roomId}`;
    if (!slug) localStorage.removeItem(key);
    else if (SLUG_RE.test(slug)) localStorage.setItem(key, slug);
  } catch {
    /* storage unavailable */
  }
}

export function readRoomSplitPref(): boolean {
  try {
    if (typeof localStorage === "undefined") return true;
    const raw = localStorage.getItem(ROOM_SPLIT_KEY);
    return raw === null ? true : raw === "1";
  } catch {
    return true;
  }
}

export function writeRoomSplitPref(open: boolean): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(ROOM_SPLIT_KEY, open ? "1" : "0");
  } catch {
    /* storage unavailable */
  }
}

export function readWorkbenchesOpen(): boolean {
  try {
    if (typeof localStorage === "undefined") return true;
    const raw = localStorage.getItem(ROOM_WORKBENCH_KEY);
    return raw === null ? true : raw === "1";
  } catch {
    return true;
  }
}

export function writeWorkbenchesOpen(open: boolean): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(ROOM_WORKBENCH_KEY, open ? "1" : "0");
  } catch {
    /* storage unavailable */
  }
}

function modelFamily(model: string): string {
  const clean = model.trim().toLowerCase();
  if (!clean) return "";
  const leaf = clean.includes("/") ? clean.slice(clean.lastIndexOf("/") + 1) : clean;
  return leaf.replace(/[@:].*$/, "");
}

function kanbanColumn(task: KanbanTask, poolWait: (bot: string) => string | null): RoomBoardColumn | null {
  switch (task.status) {
    case "archived":
      return null;
    case "triage":
    case "todo":
    case "ready":
    case "scheduled":
      return "todo";
    case "running":
      return "working";
    case "review":
      return "checking";
    case "blocked":
      return waitsOnPerson(task, poolWait) ? "needs_you" : "working";
    case "done":
      return "done";
    default:
      return "todo";
  }
}

function dagNodeColumn(node: RunNode): RoomBoardColumn | null {
  if (node.state === "cancelled") return null;
  if (node.state === "waiting") return "todo";
  if (node.state === "done") return "done";
  if (node.state === "blocked") return "needs_you";
  if (node.state === "failed" || node.state === "parked") return "working";
  if (node.role === "verify") return "checking";
  return "working";
}

function dagNodeModel(node: RunNode): string {
  if (node.model) return node.model;
  for (let i = node.attempts.length - 1; i >= 0; i -= 1) {
    if (node.attempts[i]?.model) return node.attempts[i].model!;
  }
  return node.planned?.model ?? "";
}

function dagNodeAlert(node: RunNode): string | undefined {
  if (node.state === "failed" || node.state === "blocked" || node.state === "parked") {
    const lastReason = [...node.attempts].reverse().find((a) => a.reason)?.reason;
    return lastReason || node.summary || undefined;
  }
  // If a running node previously failed an attempt, surface the failure reason it is fixing.
  if (node.state === "running" && node.attempts.length > 1) {
    const prevFail = [...node.attempts].reverse().find((a) => a.outcome === "failed" || a.outcome === "retry");
    if (prevFail?.reason) return prevFail.reason;
  }
  return undefined;
}

function dagDoneEvidence(node: RunNode, run: AgentRun): { text: string; verified: boolean } {
  const lastCrit = [...node.attempts].reverse().find((a) => a.criteria && a.criteria.length > 0)?.criteria;
  if (lastCrit && lastCrit.length > 0) {
    const met = lastCrit.filter((c) => c.status === "met").length;
    return {
      text: `${met}/${lastCrit.length} criteria met`,
      verified: met === lastCrit.length,
    };
  }
  if (node.role === "verify") {
    return { text: node.summary ? node.summary.slice(0, 72) : "Check passed", verified: true };
  }
  if (run.criteriaCount && run.criteriaCount.total > 0 && run.criteriaCount.met === run.criteriaCount.total) {
    return { text: `${run.criteriaCount.met}/${run.criteriaCount.total} criteria met`, verified: true };
  }
  if (node.pr?.number) {
    return {
      text: node.pr.state === "merged" ? `PR #${node.pr.number} merged` : `PR #${node.pr.number}`,
      verified: node.pr.state === "merged",
    };
  }
  return { text: node.summary ? node.summary.slice(0, 72) : "Completed", verified: false };
}

export function matchesRoomOrigin(origin: RunOrigin | undefined, roomId?: string, roomName?: string): boolean {
  if (!origin || origin.kind !== "room") return false;
  const targetId = (roomId ?? "").trim();
  const targetName = (roomName ?? "").trim().toLowerCase();
  if (!targetId && !targetName) return true;

  const title = (origin.title ?? "").trim();
  const groupMatch = GROUP_TITLE_RE.exec(title);
  if (groupMatch) {
    return !!targetId && groupMatch[1] === targetId;
  }
  const session = (origin.session ?? "").trim();
  if (targetId && session && (session === targetId || session.includes(targetId))) {
    return true;
  }
  if (targetName && title && title.toLowerCase() === targetName) {
    return true;
  }
  return false;
}

export interface BuildRoomBoardInput {
  roomId?: string;
  roomName?: string;
  memberProfiles: readonly string[];
  displayNameOf: (profile: string) => string;
  localBots: ReadonlySet<string>;
  linkedBoardSlug: string | null;
  kanbanBoard: KanbanBoard | null;
  pendingActions: readonly RoomPendingAction[];
  runsByBot: Readonly<Record<string, readonly AgentRun[]>>;
  poolWait?: (bot: string) => string | null;
  nowSec?: number;
}

export function buildRoomBoard(input: BuildRoomBoardInput): Record<RoomBoardColumn, RoomBoardCard[]> {
  const buckets: Record<RoomBoardColumn, RoomBoardCard[]> = {
    todo: [],
    working: [],
    checking: [],
    needs_you: [],
    done: [],
  };
  const poolWait = input.poolWait ?? (() => null);
  const nowSec = input.nowSec ?? Date.now() / 1000;
  const memberSet = new Set(input.memberProfiles.map((m) => m.toLowerCase()));

  // 1. Room pending_actions -> Needs you (inline Approve/Deny or Retry/Discard)
  input.pendingActions.forEach((pa, idx) => {
    const assignee = (pa.member_id || "").toLowerCase();
    const isApproval = !!pa.request_id;
    // The card itself shows the command, whole (RoomAsk).
    const title = pa.description || (pa.command ? t("card.runCommand") : t("rooms.blockedIdle"));
    buckets.needs_you.push({
      id: `pending:${pa.task_id}:${pa.request_id || idx}`,
      column: "needs_you",
      source: "pending",
      title,
      code: pa.task_id,
      assignee,
      assigneeLabel: pa.display_name || input.displayNameOf(assignee),
      model: "",
      step: "",
      badge: isApproval ? t("rmw.badgeApproval") : t("rmw.badgeAction"),
      alert: pa.reason,
      ts: nowSec + 1000 - idx,
      pending: pa,
    });
  });

  // 2. Hermes Kanban tasks: all tasks when linked to a dedicated board slug, else member-assigned tasks
  const board = input.kanbanBoard?.state === "ok" ? input.kanbanBoard : null;
  if (board) {
    for (const task of board.tasks) {
      const assignee = (task.assignee || "").toLowerCase();
      if (!input.linkedBoardSlug && (!assignee || !memberSet.has(assignee))) continue;
      const col = kanbanColumn(task, poolWait);
      if (!col) continue;
      const ev = doneEvidence(task);
      const prCode = task.contract?.pr_number
        ? `${task.contract.repo ? `${task.contract.repo.split("/").pop()}#` : "#"}${task.contract.pr_number}`
        : task.id;
      const wait = col === "needs_you" || col === "working"
        ? task.block_reason || (task.status === "running" && assignee ? poolWait(assignee) : null) || ""
        : "";
      const alert =
        (task.status === "blocked" && task.block_reason) ||
        (task.retry_pending && task.block_reason) ||
        (task.contract?.ci && ["failed", "error", "changes_requested"].includes(task.contract.ci)
          ? `CI ${task.contract.ci}`
          : undefined) ||
        undefined;
      const step =
        col === "checking" && task.contract?.ci
          ? `CI · ${task.contract.ci}`
          : col === "working" && task.worker?.turns
            ? `${task.worker.turns} turns · ${task.worker.tools} tools`
            : wait && !alert
              ? wait
              : "";
      const subBadge =
        task.status === "triage"
          ? t("rmw.badgeTriage")
          : task.status === "scheduled"
            ? t("rmw.badgeScheduled")
            : task.runs > 1 && col === "working"
              ? t("rmw.badgeRun", { n: task.runs })
              : undefined;
      buckets[col].push({
        id: `kanban:${board.board}:${task.id}`,
        column: col,
        source: "kanban",
        title: task.title,
        code: prCode,
        assignee,
        assigneeLabel: assignee ? input.displayNameOf(assignee) : "",
        model: task.worker?.model ?? "",
        step,
        badge: subBadge,
        alert,
        evidence: ev
          ? {
              text: ev.verified
                ? task.contract?.pr_number
                  ? t("rmw.evPrVerified", { n: task.contract.pr_number })
                  : t("rmw.evVerified")
                : t("rmw.evReported"),
              verified: ev.verified,
            }
          : undefined,
        ts: task.completed_at ?? task.updated_at ?? task.started_at ?? task.created_at ?? 0,
        kanban: {
          task,
          board: board.board,
          canUnblock: col === "needs_you" && !!assignee && input.localBots.has(assignee),
        },
      });
    }
  }

  // 3. Member /dag runs -> project only runs observed to originate from this Room onto the 5 columns
  const seenRunIds = new Set<string>();
  for (const profile of input.memberProfiles) {
    const runs = input.runsByBot[profile] ?? [];
    for (const run of runs) {
      if (run.kind !== "dag" || seenRunIds.has(run.id)) continue;
      if (!matchesRoomOrigin(run.origin, input.roomId, input.roomName)) continue;
      const isLive = run.state === "running" && !run.stale;
      const isRecent = nowSec - (run.ended ?? run.updated ?? run.started ?? 0) <= DAG_DONE_WINDOW_S;
      if (!isLive && !isRecent) continue;
      seenRunIds.add(run.id);

      // Collect observed non-verify builder model families in this run so we only flag cross-model checks truthfully.
      const builderFamilies = new Set(
        run.nodes
          .filter((n) => n.role !== "verify")
          .map((n) => modelFamily(dagNodeModel(n)))
          .filter(Boolean),
      );

      for (const node of run.nodes) {
        const col = dagNodeColumn(node);
        if (!col) continue;
        const model = dagNodeModel(node);
        const fam = modelFamily(model);
        const crossModel =
          node.role === "verify" && !!fam && builderFamilies.size > 0 && ![...builderFamilies].every((bf) => bf === fam);
        const alert = dagNodeAlert(node);
        const code = node.pr?.number ? `#${node.pr.number}` : node.id;
        const step =
          node.repairOf
            ? `Repairing ${node.repairOf}`
            : col === "checking"
              ? crossModel
                ? t("rmw.checkingOtherModel")
                : t("rmw.verifyingChanges")
              : col === "working"
                ? node.route || node.category || t("rmw.working")
                : "";
        buckets[col].push({
          id: `dag:${profile}:${run.id}:${node.id}`,
          column: col,
          source: "dag",
          title: node.label || node.id,
          code,
          assignee: profile.toLowerCase(),
          assigneeLabel: input.displayNameOf(profile),
          model,
          step,
          badge: node.role === "verify" ? t("rmw.badgeVerify") : "DAG",
          crossModel,
          alert,
          evidence: col === "done" ? dagDoneEvidence(node, run) : undefined,
          ts: node.ended ?? node.started ?? run.updated ?? run.started ?? 0,
          dag: { bot: profile, runId: run.id, runTitle: run.title, node },
        });
      }
    }
  }

  for (const col of ROOM_BOARD_COLUMNS) {
    buckets[col].sort((a, b) => b.ts - a.ts);
  }
  return buckets;
}

export function summarizeRoomBoard(buckets: Record<RoomBoardColumn, RoomBoardCard[]>): RoomBoardSummary {
  const todo = buckets.todo.length;
  const working = buckets.working.length;
  const checking = buckets.checking.length;
  const needs_you = buckets.needs_you.length;
  const done = buckets.done.length;
  return { todo, working, checking, needs_you, done, total: todo + working + checking + needs_you + done };
}

/** Compact one-line board status for the sidebar Room row (e.g. "2 working · 1 needs you"). */
export function formatBoardMeta(summary: RoomBoardSummary): string {
  if (summary.total === 0) return "";
  const parts: string[] = [];
  const active = summary.working + summary.checking;
  if (active > 0) parts.push(t("rmw.metaWorking", { count: active }));
  if (summary.needs_you > 0) parts.push(t("rmw.metaNeeds", { count: summary.needs_you }));
  if (parts.length === 0 && summary.todo > 0) parts.push(t("rmw.metaTodo", { count: summary.todo }));
  if (summary.done > 0 && parts.length < 2) parts.push(t("rmw.metaDone", { count: summary.done }));
  return parts.join(" · ");
}
