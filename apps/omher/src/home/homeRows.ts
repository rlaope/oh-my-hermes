import type { AgentRunSummary } from "../lib/runs";

export const RECENT_MS = 24 * 3_600_000;
export const RUNNING_SHOWN = 5;
export const NEXT_SHOWN = 3;
export const RECENT_SHOWN = 5;

export type HomeOpen =
  | { to: "bot"; bot: string }
  | { to: "thread"; bot: string; thread: string }
  | { to: "chat"; key: string }
  | { to: "ask"; key: string; id: string }
  | { to: "term"; session: string }
  | { to: "plan"; bot: string; run: string }
  | { to: "routine"; bot: string; job: string };

export interface TimedText {
  id: string;
  text: string;
  ts: number;
}

export interface ChatFact {
  key: string;
  bot: string;
  name: string;
  from?: string;
  open: HomeOpen;
  asks: TimedText[];
  turn: { startedAt: number; step: string } | null;
  listedRunning?: boolean;
  last: { outcome: "done" | "interrupted" | "ended" | "error"; at: number; text: string } | null;
}

export interface TermFact {
  id: string;
  name: string;
  agent: string | null;
  state: "waiting" | "working" | "ok" | "idle";
  since: number;
  line: string;
  ask?: TimedText;
}

export interface PlanFact {
  bot: string;
  botName: string;
  run: AgentRunSummary;
}

export interface RoutineFact {
  key: string;
  bot: string;
  botName: string;
  name: string;
  next: number | null;
  last: { status: "ok" | "failed" | "never"; at: number | null };
}

export interface HomeBreakdown {
  waiting: { chats: number; terms: number };
  failed: { chats: number; plans: number };
  running: { chats: number; terms: number; plans: number };
}

export type HomeBotStatus = "waiting" | "failed" | "running" | "online" | "offline";

export interface HomeBotRow {
  name: string;
  displayName: string;
  model: string;
  status: HomeBotStatus;
  unread: number;
  threads: number;
  line: string;
  at: number | null;
  open: HomeOpen;
}

export type HomeTermState = "waiting" | "working" | "idle" | "paused" | "done" | "failed";

export interface HomeTermRow {
  id: string;
  name: string;
  agent: string | null;
  folder: string;
  state: HomeTermState;
  since: number;
  line: string;
  ports: number[];
  overlapFiles: string[];
  open: HomeOpen;
}

export interface HomeOverview {
  botsOnline: number;
  botsTotal: number;
  termsLive: number;
  termsTotal: number;
  threadsRunning: number;
  plansLive: number;
}

export interface HomeInput {
  chats: ChatFact[];
  terms: TermFact[];
  plans: PlanFact[];
  routines: RoutineFact[];
  bots?: HomeBotRow[];
  terminals?: HomeTermRow[];
}

export type HomeMark = "waiting" | "failed" | "running" | "done" | "scheduled";

export interface HomeRow {
  key: string;
  kind: "chat" | "term" | "plan" | "routine";
  mark: HomeMark;
  name: string;
  from?: string;
  agent?: string | null;
  bot?: string;
  line: string;
  at: number | null;
  more?: number;
  nodes?: { done: number; total: number; failed: number };
  result?: "ok" | "failed" | "never";
  lastAt?: number | null;
  open: HomeOpen;
}

export interface HomeModel {
  counts: { waiting: number; failed: number; running: number };
  breakdown: HomeBreakdown;
  waiting: HomeRow[];
  failed: HomeRow[];
  running: HomeRow[];
  runningMore: HomeRow[];
  next: HomeRow[];
  recent: HomeRow[];
  bots: HomeBotRow[];
  terminals: HomeTermRow[];
  overview: HomeOverview;
  quiet: boolean;
}

const byAt = (dir: 1 | -1) => (a: HomeRow, b: HomeRow) => {
  if (a.at === b.at) return 0;
  if (a.at === null) return 1;
  if (b.at === null) return -1;
  return (a.at - b.at) * dir;
};

const nodesOf = (r: AgentRunSummary) => ({ done: r.counts.done, total: r.counts.nodes, failed: r.counts.failed });
const liveRun = (r: AgentRunSummary) => r.state === "running" && !r.stale;

const botRank = (b: HomeBotRow): number => {
  if (b.status === "waiting") return 0;
  if (b.status === "failed") return 1;
  if (b.status === "running") return 2;
  if (b.status === "online" && b.unread > 0) return 3;
  if (b.status === "online") return 4;
  return 5;
};

const termRank = (t: HomeTermRow): number => {
  if (t.state === "waiting") return 0;
  if (t.state === "working") return 1;
  if (t.overlapFiles.length > 0 && t.state === "idle") return 2;
  if (t.state === "idle") return 3;
  if (t.state === "paused") return 4;
  return 5;
};

export function buildHome(input: HomeInput, now: number): HomeModel {
  const fresh = (at: number) => at >= now - RECENT_MS;
  const waiting: HomeRow[] = [];
  const failed: HomeRow[] = [];
  const running: HomeRow[] = [];
  const recent: HomeRow[] = [];
  const breakdown: HomeBreakdown = {
    waiting: { chats: 0, terms: 0 },
    failed: { chats: 0, plans: 0 },
    running: { chats: 0, terms: 0, plans: 0 },
  };
  let threadsRunning = 0;

  for (const c of input.chats) {
    const base = { key: c.key, kind: "chat" as const, name: c.name, from: c.from, bot: c.bot };
    if (c.asks.length) {
      const [first, ...rest] = [...c.asks].sort((a, b) => a.ts - b.ts);
      waiting.push({ ...base, mark: "waiting", line: first.text, at: first.ts, ...(rest.length ? { more: rest.length } : {}), open: { to: "ask", key: c.key, id: first.id } });
      breakdown.waiting.chats++;
    } else if (c.turn || c.listedRunning) {
      running.push({ ...base, mark: "running", line: c.turn?.step ?? "", at: c.turn?.startedAt ?? null, open: c.open });
      breakdown.running.chats++;
      if (c.open.to === "thread") threadsRunning++;
    } else if (c.last && fresh(c.last.at)) {
      if (c.last.outcome === "error") {
        failed.push({ ...base, mark: "failed", line: c.last.text, at: c.last.at, open: c.open });
        breakdown.failed.chats++;
      } else if (c.last.outcome !== "interrupted") recent.push({ ...base, mark: "done", line: c.last.text, at: c.last.at, open: c.open });
    }
  }

  for (const t of input.terms) {
    const base = { key: `term:${t.id}`, kind: "term" as const, name: t.name, agent: t.agent };
    if (t.state === "waiting") {
      waiting.push({ ...base, mark: "waiting", line: t.ask?.text ?? "", at: t.ask?.ts ?? t.since, open: { to: "ask", key: `term:${t.id}`, id: t.ask?.id ?? "" } });
      breakdown.waiting.terms++;
    } else if (t.state === "working") {
      running.push({ ...base, mark: "running", line: t.line, at: t.since, open: { to: "term", session: t.id } });
      breakdown.running.terms++;
    } else if (t.state === "ok" && fresh(t.since)) recent.push({ ...base, mark: "done", line: t.line, at: t.since, open: { to: "term", session: t.id } });
  }

  for (const p of input.plans) {
    const r = p.run;
    const base = { key: `plan:${p.bot}:${r.id}`, kind: "plan" as const, name: r.title || r.goal || r.id, from: p.botName, bot: p.bot, line: "", nodes: nodesOf(r), open: { to: "plan" as const, bot: p.bot, run: r.id } };
    const at = (r.ended ?? r.updated) * 1000;
    if (r.state === "cancelled" || r.state === "paused") continue;
    if (liveRun(r)) {
      if (r.counts.failed > 0) {
        failed.push({ ...base, mark: "failed", at });
        breakdown.failed.plans++;
      } else {
        running.push({ ...base, mark: "running", at: r.started * 1000 });
        breakdown.running.plans++;
      }
    } else if (r.state === "running") continue;
    else if (r.state !== "done" || r.counts.failed > 0) {
      if (fresh(at)) {
        failed.push({ ...base, mark: "failed", at });
        breakdown.failed.plans++;
      }
    } else if (fresh(at)) recent.push({ ...base, mark: "done", at });
  }

  const next: HomeRow[] = input.routines
    .filter((r) => r.next !== null)
    .map((r) => ({
      key: r.key,
      kind: "routine" as const,
      mark: "scheduled" as const,
      name: r.name,
      from: r.botName,
      bot: r.bot,
      line: "",
      at: r.next,
      result: r.last.status,
      lastAt: r.last.at,
      open: { to: "routine" as const, bot: r.bot, job: r.key },
    }))
    .sort(byAt(1))
    .slice(0, NEXT_SHOWN);

  waiting.sort(byAt(1));
  failed.sort(byAt(-1));
  running.sort(byAt(1));
  recent.sort(byAt(-1));

  const bots = [...(input.bots ?? [])].sort((a, b) => {
    const diff = botRank(a) - botRank(b);
    if (diff !== 0) return diff;
    if (a.unread !== b.unread) return b.unread - a.unread;
    if (a.at !== b.at) {
      if (a.at === null) return 1;
      if (b.at === null) return -1;
      return b.at - a.at;
    }
    return a.displayName.localeCompare(b.displayName);
  });

  const terminals = [...(input.terminals ?? [])].sort((a, b) => {
    const diff = termRank(a) - termRank(b);
    if (diff !== 0) return diff;
    return b.since - a.since;
  });

  const overview: HomeOverview = {
    botsOnline: bots.filter((b) => b.status !== "offline").length,
    botsTotal: bots.length,
    termsLive: terminals.filter((t) => t.state === "waiting" || t.state === "working" || t.state === "idle").length,
    termsTotal: terminals.length,
    threadsRunning,
    plansLive: breakdown.running.plans,
  };

  return {
    counts: { waiting: waiting.length, failed: failed.length, running: running.length },
    breakdown,
    waiting,
    failed,
    running: running.slice(0, RUNNING_SHOWN),
    runningMore: running.slice(RUNNING_SHOWN),
    next,
    recent: recent.slice(0, RECENT_SHOWN),
    bots,
    terminals,
    overview,
    quiet: !waiting.length && !failed.length && !running.length,
  };
}
