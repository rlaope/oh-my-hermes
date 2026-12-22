import { useEffect, useState } from "react";
import type { Automation, Bot } from "../lib/protocol";
import { sortRuns, type AgentRunSummary } from "../lib/runs";
import { botNames, chatRoute, chatTarget, askText, getStore, liveLabel, selectAsks, selectSidebarBots, type AppState, type Chat } from "../state/store";
import { threadKey, type ThreadRow } from "../threads/types";
import { folderName, isTerminalRec, termActivity, termFallbackName, termMarkAgent, type AgentInfo, type SessionRec } from "../sessions/agents";
import { agentStateOf } from "../sessions/agentState";
import { termAsks, type TermAsk } from "../sessions/termAsks";
import { flowingShown, termActs } from "../sessions/termActivity";
import { portsOf } from "../sessions/termPorts";
import { overlapPairs } from "../sessions/editOverlap";
import { pickTitle } from "../sessions/titles";
import { statusOf } from "../pages/Automations";
import { isBrief } from "../pages/watch";
import { toSec } from "../pages/kit";
import { t } from "../i18n";
import type { ChatFact, HomeBotRow, HomeBotStatus, HomeTermRow, HomeTermState, PlanFact, RoutineFact, TermFact } from "./homeRows";

const LINE_MAX = 140;
const SUMMARY_MAX = 110;

export function oneLine(s: string, max = LINE_MAX): string {
  const line = s.split("\n").map((l) => l.replace(/^[#>*\-\s`]+/, "").trim()).find(Boolean) ?? "";
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

export function shortModelName(model: string): string {
  const trimmed = (model || "").trim();
  if (!trimmed) return "";
  const slash = trimmed.lastIndexOf("/");
  return slash >= 0 ? trimmed.slice(slash + 1) : trimmed;
}

const stepOf = (c: Chat): string => {
  if (!c.turn) return "";
  const l = liveLabel(c.turn);
  return l.code ? `${l.verb} ${l.code}` : l.verb;
};

function lastOf(c: Chat): ChatFact["last"] {
  const l = c.lastTurn;
  if (!l?.outcome) return null;
  const answer = [...c.messages].reverse().find((m) => m.role === "assistant");
  return { outcome: l.outcome, at: l.endedAt ?? l.startedAt, text: l.outcome === "error" ? oneLine(l.error ?? "") : oneLine(answer?.text ?? "") };
}

export function visibleBots(s: AppState): Bot[] {
  return s.ui.roster === null ? s.bots : selectSidebarBots(s);
}

export function chatFacts(s: AppState): ChatFact[] {
  const bots = visibleBots(s);
  const visible = new Set(bots.map((b) => b.name));
  const names = botNames(s);
  const nameOf = (bot: string) => bots.find((b) => b.name === bot)?.display_name || bot;
  const asks = selectAsks(s);
  const out: ChatFact[] = [];
  const fact = (key: string, p: Pick<ChatFact, "bot" | "name" | "open"> & { from?: string }, c: Chat | undefined, listedRunning = false): ChatFact => ({
    key,
    ...p,
    asks: asks.filter((a) => a.bot === key).map((a) => ({ id: a.item.id, text: askText(a.item), ts: a.ts * 1000 })),
    turn: c?.turn ? { startedAt: c.turn.startedAt, step: stepOf(c) } : null,
    listedRunning,
    last: c ? lastOf(c) : null,
  });
  const seen = new Set<string>();
  for (const [key, c] of Object.entries(s.chats)) {
    seen.add(key);
    if (!key.startsWith("fold:")) {
      if (visible.has(key)) out.push(fact(key, { bot: key, name: nameOf(key), open: { to: "bot", bot: key } }, c));
      continue;
    }
    const { bot, session } = chatTarget(key, names);
    if (!visible.has(bot)) continue;
    const row = (s.threads[bot] ?? []).find((r) => r.thread === session);
    if (row) {
      out.push(fact(key, { bot, name: row.title || t("home.untitled"), from: nameOf(bot), open: { to: "thread", bot, thread: row.thread } }, c, row.running && !c.loaded));
    } else {
      const route = chatRoute(key);
      if (route) out.push(fact(key, { bot, name: route.label, from: nameOf(bot), open: { to: "chat", key } }, c));
    }
  }
  for (const [bot, rows] of Object.entries(s.threads) as [string, ThreadRow[]][]) {
    if (!visible.has(bot)) continue;
    for (const row of rows) {
      const key = threadKey(bot, row.thread);
      if (!seen.has(key) && row.running) out.push(fact(key, { bot, name: row.title || t("home.untitled"), from: nameOf(bot), open: { to: "thread", bot, thread: row.thread } }, undefined, true));
    }
  }
  return out;
}

interface TermSnapshot {
  rec: SessionRec;
  agent: string | null;
  name: string;
  live: boolean;
  working: boolean;
  ask: TermAsk | undefined;
  rawLine: string;
  busySince: number;
  lastOut: number;
}

function readTerminalSnapshots(list: readonly SessionRec[], agents: AgentInfo[] | null, now: number): TermSnapshot[] {
  const asked = new Map(termAsks().map((a) => [a.session, a]));
  const out: TermSnapshot[] = [];
  for (const rec of list) {
    if (!isTerminalRec(agents, rec)) continue;
    const agent = termMarkAgent(rec);
    const name = pickTitle(rec, termFallbackName(rec, agents)).title;
    const act = termActs.get(rec.id);
    const live = rec.status === "running" || rec.status === "starting";
    const working = live && agent !== null && (flowingShown(act, now) || agentStateOf(rec.id)?.state === "working");
    const rawLine = termActivity({ agent: rec.agent, fgAgent: rec.fgAgent, lastLine: act.lastLine, oscTitle: act.oscTitle }).line;
    out.push({
      rec,
      agent,
      name,
      live,
      working,
      ask: asked.get(rec.id),
      rawLine,
      busySince: act.busySince ?? act.lastOut ?? rec.startedAt,
      lastOut: act.lastOut ?? rec.startedAt,
    });
  }
  return out;
}

export function termFacts(list: readonly SessionRec[], agents: AgentInfo[] | null, now: number): TermFact[] {
  const out: TermFact[] = [];
  for (const snap of readTerminalSnapshots(list, agents, now)) {
    const base = { id: snap.rec.id, name: snap.name, agent: snap.agent, line: snap.rawLine };
    if (snap.live && snap.ask) {
      out.push({ ...base, state: "waiting", since: snap.ask.ts * 1000, ask: { id: snap.ask.id, text: snap.ask.title, ts: snap.ask.ts * 1000 } });
    } else if (snap.working) {
      out.push({ ...base, state: "working", since: snap.busySince });
    } else if (snap.rec.status === "exited" && snap.rec.exitCode === 0 && snap.agent !== null) {
      out.push({ ...base, state: "ok", since: snap.lastOut });
    }
  }
  return out;
}

export function botFacts(s: AppState): HomeBotRow[] {
  const asks = selectAsks(s);
  return visibleBots(s).map((b) => {
    const chat = s.chats[b.name];
    const threads = s.threads[b.name] ?? [];
    const botAsks = asks
      .filter((a) => a.bot === b.name || threads.some((th) => threadKey(b.name, th.thread) === a.bot))
      .sort((a, x) => a.ts - x.ts);
    const threadUnread = threads.reduce((acc, th) => acc + (s.unread[threadKey(b.name, th.thread)] ?? 0), 0);
    const unread = (s.unread[b.name] ?? 0) + threadUnread;
    const threadRunning = threads.some((th) => th.running || !!s.chats[threadKey(b.name, th.thread)]?.turn);
    const liveStep = chat?.turn ? stepOf(chat) : "";
    const last = chat ? lastOf(chat) : null;
    let status: HomeBotStatus;
    if (botAsks.length > 0) status = "waiting";
    else if (b.status === "offline") status = "offline";
    else if (chat?.turn || b.running || threadRunning) status = "running";
    else if (last?.outcome === "error") status = "failed";
    else status = "online";

    let line = "";
    let at: number | null = null;
    if (botAsks.length > 0) {
      line = oneLine(askText(botAsks[0].item), SUMMARY_MAX);
      at = botAsks[0].ts * 1000;
    } else if (chat?.turn) {
      line = oneLine(liveStep, SUMMARY_MAX);
      at = chat.turn.startedAt;
    } else if (last) {
      line = oneLine(last.text, SUMMARY_MAX);
      at = last.at;
    } else if (chat?.messages.length) {
      const m = chat.messages[chat.messages.length - 1];
      line = oneLine(m.text, SUMMARY_MAX);
      at = m.ts ? m.ts * 1000 : null;
    }
    const open = botAsks.length > 0
      ? { to: "ask" as const, key: botAsks[0].bot, id: botAsks[0].item.id }
      : { to: "bot" as const, bot: b.name };
    return {
      name: b.name,
      displayName: b.display_name || b.name,
      model: shortModelName(chat?.model || b.model),
      status,
      unread,
      threads: threads.length,
      line,
      at,
      open,
    };
  });
}

export function termOverviewFacts(list: readonly SessionRec[], agents: AgentInfo[] | null, now: number): HomeTermRow[] {
  const overlaps = overlapPairs();
  const out: HomeTermRow[] = [];
  for (const snap of readTerminalSnapshots(list, agents, now)) {
    const { rec, agent, name, live, working, ask } = snap;
    const folder = rec.cwd ? folderName(rec.cwd) : "";
    let state: HomeTermState;
    let since = snap.lastOut;
    let line = oneLine(snap.rawLine, SUMMARY_MAX);
    if (live && ask) {
      state = "waiting";
      since = ask.ts * 1000;
      line = oneLine(ask.title, SUMMARY_MAX);
    } else if (rec.paused) {
      state = "paused";
    } else if (working) {
      state = "working";
      since = snap.busySince;
    } else if (live) {
      state = "idle";
    } else if (rec.status === "failed" || (rec.status === "exited" && typeof rec.exitCode === "number" && rec.exitCode !== 0)) {
      state = "failed";
      if (rec.error) line = oneLine(rec.error, SUMMARY_MAX);
    } else {
      state = "done";
    }
    const ports = portsOf(rec.id).map((p) => p.port);
    const overlapFiles: string[] = [];
    for (const pair of overlaps) {
      if (pair.a !== rec.id && pair.b !== rec.id) continue;
      for (const f of pair.files) {
        const base = f.path.split(/[\\/]/).pop() || f.path;
        if (!overlapFiles.includes(base)) overlapFiles.push(base);
      }
    }
    out.push({
      id: rec.id,
      name,
      agent,
      folder,
      state,
      since,
      line,
      ports,
      overlapFiles,
      open: live && ask ? { to: "ask", key: `term:${rec.id}`, id: ask.id } : { to: "term", session: rec.id },
    });
  }
  return out;
}

export function routineFacts(automations: readonly Automation[] | null, bots: readonly Bot[]): RoutineFact[] {
  const visible = new Set(bots.map((b) => b.name));
  return (automations ?? [])
    .filter((a) => visible.has(a.bot) && !a.paused && a.enabled !== false && !isBrief(a))
    .map((a) => {
      const next = toSec(a.next_run_at);
      const at = toSec(a.last_run_at);
      return {
        key: `${a.bot}:${a.id}`,
        bot: a.bot,
        botName: bots.find((b) => b.name === a.bot)?.display_name || a.bot,
        name: a.name,
        next: next === null ? null : next * 1000,
        last: { status: statusOf(a), at: at === null ? null : at * 1000 } as RoutineFact["last"],
      };
    });
}

export const PLANS_LIVE_MS = 4_000;
export const PLANS_IDLE_MS = 20_000;

export function useHomePlans(bots: readonly Bot[]): PlanFact[] {
  const names = bots.filter((b) => b.status !== "offline").map((b) => b.name);
  const key = names.join("\n");
  const [runs, setRuns] = useState<Record<string, AgentRunSummary[]>>({});
  const live = Object.values(runs).some((rs) => rs.some((r) => r.state === "running" && !r.stale));
  useEffect(() => {
    let on = true;
    const read = () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      for (const bot of key ? key.split("\n") : [])
        getStore()
          .actions.runsList(bot)
          .then((r) => on && setRuns((was) => ({ ...was, [bot]: sortRuns(r.runs) })))
          .catch(() => {});
    };
    read();
    const h = setInterval(read, live ? PLANS_LIVE_MS : PLANS_IDLE_MS);
    document.addEventListener("visibilitychange", read);
    return () => {
      on = false;
      clearInterval(h);
      document.removeEventListener("visibilitychange", read);
    };
  }, [key, live]);
  return names.flatMap((bot) => (runs[bot] ?? []).map((run) => ({ bot, botName: bots.find((b) => b.name === bot)?.display_name || bot, run })));
}
