import { askText, selectAsks, selectSidebarBots, type AppState, type Chat, type Step } from "../state/store";
import type { Bot, PlanItem } from "../lib/protocol";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { isStalled, quietMinutes } from "../state/workStatus";
import { plain } from "../sidebar/BotRow";
import type { HarnessFacts } from "../harness/registry";
import { rowPreview, rowStatus, threadHarness } from "./ThreadTree";
import type { ThreadStatus } from "./status";
import { threadKey, type ThreadRow } from "./types";

export type OverviewFilter = "all" | "active" | "needs_you" | "unread" | "done";

export type OverviewMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  ts: number;
};

export type PlanSummary = {
  done: number;
  total: number;
  items: PlanItem[];
};

export type ThreadOverviewEntry = {
  bot: Bot;
  row: ThreadRow;
  key: string;
  status: ThreadStatus;
  chat: Chat | undefined;
  unread: number;
  ask: string | null;
  liveStep: string | null;
  elapsedSec: number | null;
  stalled: boolean;
  quietMin: number;
  preview: { text: string; kind: "ask" | "live" | "said" | "none"; ts: number };
  plan: PlanSummary | null;
  steps: Step[];
  recent: OverviewMessage[];
  harnesses: HarnessFacts[];
};

export type BotOverviewGroup = {
  bot: Bot;
  mainRunning: boolean;
  entries: ThreadOverviewEntry[];
  totalThreads: number;
  workingCount: number;
  needsCount: number;
};

export type OverviewCounts = {
  total: number;
  working: number;
  needs: number;
  unread: number;
  done: number;
};

export type OverviewData = {
  groups: BotOverviewGroup[];
  counts: OverviewCounts;
  anyRunning: boolean;
};

const STATUS_RANK: Record<ThreadStatus, number> = {
  needs_you: 0,
  running: 1,
  failed: 2,
  done: 3,
  idle: 4,
};

function latestSteps(chat: Chat | undefined): Step[] {
  const turn = chat?.turn ?? chat?.lastTurn;
  if (!turn?.steps?.length) return [];
  return turn.steps.slice(-8);
}

function currentLiveStep(chat: Chat | undefined): string | null {
  const turn = chat?.turn;
  if (!turn) return null;
  if (turn.status?.trim()) return plain(turn.status);
  for (let i = turn.steps.length - 1; i >= 0; i -= 1) {
    const step = turn.steps[i]!;
    if (step.endedAt === undefined) {
      return step.detail ? `${step.name}: ${plain(step.detail)}` : step.name;
    }
  }
  return null;
}

function planSummary(chat: Chat | undefined): PlanSummary | null {
  const plan = chat?.turn?.plan ?? chat?.lastTurn?.plan;
  if (!plan?.length) return null;
  const done = plan.filter((p) => p.status === "completed").length;
  return { done, total: plan.length, items: plan };
}

function recentMessages(chat: Chat | undefined, limit = 5): OverviewMessage[] {
  const items = chat?.items ?? [];
  const out: OverviewMessage[] = [];
  for (let i = items.length - 1; i >= 0 && out.length < limit; i -= 1) {
    const it = items[i]!;
    if (it.kind === "assistant" || it.kind === "user" || it.kind === "splitTask") {
      const text = plain(it.kind === "splitTask" ? it.task : it.text);
      if (!text) continue;
      out.push({
        id: it.id,
        role: it.kind === "user" ? "user" : "assistant",
        text,
        ts: it.ts,
      });
    }
  }
  return out.reverse();
}

function matchesFilter(entry: ThreadOverviewEntry, filter: OverviewFilter): boolean {
  switch (filter) {
    case "all":
      return true;
    case "active":
      return entry.status === "running" || entry.status === "needs_you";
    case "needs_you":
      return entry.status === "needs_you";
    case "unread":
      return entry.unread > 0 || entry.status === "needs_you";
    case "done":
      return entry.status === "done" || entry.status === "failed" || entry.status === "idle";
  }
}

function matchesQuery(entry: ThreadOverviewEntry, needle: string): boolean {
  if (!needle) return true;
  return matchesSearch(
    needle,
    entry.bot.display_name || entry.bot.name,
    entry.bot.name,
    entry.row.title,
    entry.row.cwd,
    entry.row.preview,
    entry.preview.text,
    entry.ask,
    entry.liveStep,
  );
}

/** Quick sidebar status across all bots' threads: drives the tiny indicator dot on the overview icon. */
export function threadsBadgeState(state: AppState): "needs" | "running" | "idle" {
  let running = false;
  for (const bot of selectSidebarBots(state)) {
    for (const row of state.threads[bot.name] ?? []) {
      const st = rowStatus(state, bot.name, row);
      if (st === "needs_you") return "needs";
      if (st === "running") running = true;
    }
  }
  return running ? "running" : "idle";
}

/** Build the grouped, filtered, priority-sorted at-a-glance overview across every listed bot. */
export function buildOverview(
  state: AppState,
  nowMs: number,
  filter: OverviewFilter,
  query: string,
): OverviewData {
  const bots = selectSidebarBots(state);
  const allAsks = selectAsks(state);
  const asksByKey = new Map<string, string>();
  for (const a of allAsks) asksByKey.set(a.bot, plain(askText(a.item)));

  const needle = searchKey(query.trim());
  const counts: OverviewCounts = { total: 0, working: 0, needs: 0, unread: 0, done: 0 };
  let anyRunning = false;
  const groups: BotOverviewGroup[] = [];

  for (const bot of bots) {
    const rows = state.threads[bot.name] ?? [];
    const mainRunning = !!state.chats[bot.name]?.turn || bot.running;
    let workingCount = 0;
    let needsCount = 0;
    const allEntries: ThreadOverviewEntry[] = [];

    for (const row of rows) {
      const key = threadKey(bot.name, row.thread);
      const chat = state.chats[key];
      const status = rowStatus(state, bot.name, row);
      const unread = status === "needs_you" ? 0 : (state.unread[key] ?? 0);
      const preview = rowPreview(state, bot.name, row, nowMs);
      const elapsedSec = chat?.turn ? Math.max(0, (nowMs - chat.turn.startedAt) / 1000) : null;
      if (status === "running") {
        workingCount += 1;
        anyRunning = true;
      }
      if (status === "needs_you") needsCount += 1;
      counts.total += 1;
      if (status === "running") counts.working += 1;
      else if (status === "needs_you") counts.needs += 1;
      else if (status === "done" || status === "failed" || status === "idle") counts.done += 1;
      if (unread > 0 || status === "needs_you") counts.unread += 1;

      allEntries.push({
        bot,
        row,
        key,
        status,
        chat,
        unread,
        ask: asksByKey.get(key) ?? null,
        liveStep: currentLiveStep(chat),
        elapsedSec,
        stalled: chat ? isStalled(chat, nowMs) : false,
        quietMin: chat ? quietMinutes(chat, nowMs) : 0,
        preview,
        plan: planSummary(chat),
        steps: latestSteps(chat),
        recent: recentMessages(chat),
        harnesses: threadHarness(chat),
      });
    }

    const filtered = allEntries
      .filter((e) => matchesFilter(e, filter) && matchesQuery(e, needle))
      .sort((a, b) => {
        const rank = STATUS_RANK[a.status] - STATUS_RANK[b.status];
        if (rank !== 0) return rank;
        if ((b.unread > 0 ? 1 : 0) !== (a.unread > 0 ? 1 : 0)) return (b.unread > 0 ? 1 : 0) - (a.unread > 0 ? 1 : 0);
        return b.preview.ts - a.preview.ts;
      });

    const botMatchesQuery = !needle || matchesSearch(needle, bot.display_name || bot.name, bot.name);
    if (filtered.length > 0 || (filter === "all" && botMatchesQuery && (rows.length > 0 || bot.status !== "offline"))) {
      groups.push({
        bot,
        mainRunning,
        entries: filtered,
        totalThreads: rows.length,
        workingCount,
        needsCount,
      });
    }
  }

  groups.sort((a, b) => {
    const aHot = a.needsCount > 0 ? 0 : a.workingCount > 0 ? 1 : a.entries.length > 0 ? 2 : 3;
    const bHot = b.needsCount > 0 ? 0 : b.workingCount > 0 ? 1 : b.entries.length > 0 ? 2 : 3;
    if (aHot !== bHot) return aHot - bHot;
    return b.entries.length - a.entries.length;
  });

  return { groups, counts, anyRunning };
}

export function folderLeaf(cwd: string | undefined): string {
  if (!cwd) return "";
  const trimmed = cwd.replace(/[\\/]+$/, "");
  const parts = trimmed.split(/[\\/]/);
  return parts[parts.length - 1] || trimmed;
}
