import { askText, selectAsks, selectSidebarBots, type AppState, type Chat, type Step } from "../state/store";
import type { Bot, PlanItem } from "../lib/protocol";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { plain } from "../sidebar/BotRow";
import { t } from "../i18n";
import type { HarnessFacts } from "../harness/registry";
import { liveSubagents, threadEmptyText, threadHarness, threadHasLiveWork, threadLiveStartedAt, threadWaitingBg } from "./ThreadTree";
import { threadStatus, type ThreadStatus } from "./status";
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
  /** Epoch ms when the running turn started; null when idle. Drives an isolated 1s timer component. */
  startedAtMs: number | null;
  previewText: string;
  previewTs: number;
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
  emptyBots: Bot[];
  counts: OverviewCounts;
  visibleKey: string;
};

const STATUS_RANK: Record<ThreadStatus, number> = {
  needs_you: 0,
  running: 1,
  waiting: 2,
  failed: 3,
  done: 4,
  idle: 5,
};

function latestSteps(chat: Chat | undefined): Step[] {
  const turn = chat?.turn ?? chat?.lastTurn;
  if (!turn?.steps?.length) return [];
  return turn.steps.slice(-8);
}

function currentLiveStep(chat: Chat | undefined): string | null {
  const turn = chat?.turn;
  if (turn) {
    if (turn.status?.trim()) return plain(turn.status);
    for (let i = turn.steps.length - 1; i >= 0; i -= 1) {
      const step = turn.steps[i]!;
      if (step.endedAt === undefined) {
        return step.detail ? `${step.name}: ${plain(step.detail)}` : step.name;
      }
    }
  }
  const subs = liveSubagents(chat);
  if (subs.length > 0) {
    let freshest = subs[0]!;
    for (let i = 1; i < subs.length; i += 1) {
      const cur = subs[i]!;
      if ((cur.lastAt ?? cur.startedAt) >= (freshest.lastAt ?? freshest.startedAt)) freshest = cur;
    }
    const label = freshest.step?.trim() || freshest.tool?.trim() || freshest.goal?.trim();
    if (label) return plain(label);
  }
  return null;
}

function planSummary(chat: Chat | undefined): PlanSummary | null {
  const plan = chat?.turn?.plan ?? chat?.lastTurn?.plan;
  if (!plan?.length) return null;
  let done = 0;
  for (const p of plan) if (p.status === "completed") done += 1;
  return { done, total: plan.length, items: plan };
}

function recentMessages(chat: Chat | undefined, limit = 5): OverviewMessage[] {
  const items = chat?.items;
  if (!items?.length) return [];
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

function previewFrom(
  botName: string,
  row: ThreadRow,
  chat: Chat | undefined,
  recent: OverviewMessage[],
  ask: string | null,
): { text: string; ts: number } {
  const lastMsg = recent.length ? recent[recent.length - 1]! : undefined;
  const ts = Math.max(row.last ?? 0, row.started_at ?? 0, lastMsg?.ts ?? 0);
  if (ask) return { text: ask, ts };
  if (lastMsg) {
    return {
      text: t("thread.said", { name: lastMsg.role === "user" ? t("thread.you") : botName, text: lastMsg.text }),
      ts,
    };
  }
  const preview = row.preview ? plain(row.preview) : "";
  if (preview) {
    return { text: t("thread.said", { name: row.split ? botName : t("thread.you"), text: preview }), ts };
  }
  return { text: threadEmptyText(chat) || t("threads.ov.notLoaded"), ts };
}

function matchesFilter(entry: ThreadOverviewEntry, filter: OverviewFilter): boolean {
  switch (filter) {
    case "all":
      return true;
    case "active":
      return entry.status === "running" || entry.status === "waiting" || entry.status === "needs_you";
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
    entry.previewText,
    entry.ask,
    entry.liveStep,
  );
}

/** O(A + B*T) sidebar status across all bots' threads: drives the tiny dot on the TasksBar overview icon. */
export function threadsBadgeState(state: AppState): "needs" | "running" | "idle" {
  const askKeys = new Set<string>();
  for (const a of selectAsks(state)) askKeys.add(a.bot);
  let running = false;
  for (const bot of selectSidebarBots(state)) {
    const rows = state.threads[bot.name];
    if (!rows?.length) continue;
    for (const row of rows) {
      const key = threadKey(bot.name, row.thread);
      const chat = state.chats[key];
      const hasAsk = chat ? askKeys.has(key) : row.needs;
      if (hasAsk) return "needs";
      if ((chat ? threadHasLiveWork(chat) : row.running) || threadWaitingBg(chat, row) > 0) running = true;
    }
  }
  return running ? "running" : "idle";
}

/** Build the grouped, filtered, priority-sorted at-a-glance overview across every listed bot in O(A + N log N).
 *  Independent of wall-clock ticks: elapsed timers live in an isolated component so the board never recomputes every second. */
export function buildOverview(
  state: AppState,
  filter: OverviewFilter,
  query: string,
): OverviewData {
  const bots = selectSidebarBots(state);
  const asksByKey = new Map<string, string>();
  for (const a of selectAsks(state)) asksByKey.set(a.bot, plain(askText(a.item)));

  const needle = searchKey(query.trim());
  const counts: OverviewCounts = { total: 0, working: 0, needs: 0, unread: 0, done: 0 };
  const groups: BotOverviewGroup[] = [];
  const emptyBots: Bot[] = [];

  for (const bot of bots) {
    const rows = state.threads[bot.name] ?? [];
    const botDisplay = bot.display_name || bot.name;
    // Only mark main chat working when the bot's main chat itself has an active turn or live subagent (not because a thread runs).
    const mainRunning = threadHasLiveWork(state.chats[bot.name]);
    let workingCount = 0;
    let needsCount = 0;
    const allEntries: ThreadOverviewEntry[] = [];

    for (const row of rows) {
      const key = threadKey(bot.name, row.thread);
      const chat = state.chats[key];
      const ask = asksByKey.get(key) ?? null;
      const status = threadStatus({
        running: chat ? threadHasLiveWork(chat) : row.running,
        waitingBg: threadWaitingBg(chat, row),
        asks: chat ? (ask !== null ? 1 : 0) : row.needs ? 1 : 0,
        lastOutcome: chat?.lastTurn?.outcome ?? null,
      });
      const unread = status === "needs_you" ? 0 : (state.unread[key] ?? 0);
      const recent = recentMessages(chat);
      const pv = previewFrom(botDisplay, row, chat, recent, ask);
      const startedAtMs = threadLiveStartedAt(chat);

      if (status === "running" || status === "waiting") workingCount += 1;
      if (status === "needs_you") needsCount += 1;
      counts.total += 1;
      if (status === "running" || status === "waiting") counts.working += 1;
      else if (status === "needs_you") counts.needs += 1;
      else counts.done += 1;
      if (unread > 0 || status === "needs_you") counts.unread += 1;

      allEntries.push({
        bot,
        row,
        key,
        status,
        chat,
        unread,
        ask,
        liveStep: currentLiveStep(chat),
        startedAtMs,
        previewText: pv.text,
        previewTs: pv.ts,
        plan: planSummary(chat),
        steps: latestSteps(chat),
        recent,
        harnesses: threadHarness(chat),
      });
    }

    const filtered = allEntries
      .filter((e) => matchesFilter(e, filter) && matchesQuery(e, needle))
      .sort((a, b) => {
        const rank = STATUS_RANK[a.status] - STATUS_RANK[b.status];
        if (rank !== 0) return rank;
        const au = a.unread > 0 ? 1 : 0;
        const bu = b.unread > 0 ? 1 : 0;
        if (bu !== au) return bu - au;
        return b.previewTs - a.previewTs;
      });

    if (filtered.length > 0) {
      groups.push({
        bot,
        mainRunning,
        entries: filtered,
        totalThreads: rows.length,
        workingCount,
        needsCount,
      });
    } else if (filter === "all" && rows.length === 0 && bot.status !== "offline") {
      if (!needle || matchesSearch(needle, botDisplay, bot.name)) emptyBots.push(bot);
    }
  }

  groups.sort((a, b) => {
    const aHot = a.needsCount > 0 ? 0 : a.workingCount > 0 ? 1 : 2;
    const bHot = b.needsCount > 0 ? 0 : b.workingCount > 0 ? 1 : 2;
    if (aHot !== bHot) return aHot - bHot;
    return b.entries.length - a.entries.length;
  });

  const visibleParts: string[] = [];
  for (const g of groups) for (const e of g.entries) visibleParts.push(e.key);

  return { groups, emptyBots, counts, visibleKey: visibleParts.join("\n") };
}

export function folderLeaf(cwd: string | undefined): string {
  if (!cwd) return "";
  const trimmed = cwd.replace(/[\\/]+$/, "");
  const parts = trimmed.split(/[\\/]/);
  return parts[parts.length - 1] || trimmed;
}
