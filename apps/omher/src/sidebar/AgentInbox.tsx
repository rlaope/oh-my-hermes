// Unified Herdr-style Agent Inbox for the sidebar's "Agents" mode:
// priority-sorted view of both BOTS and active TERMINALS CLI sessions across
// Blocked (Needs you) -> Working -> Done -> Idle.
import { useEffect, useMemo, useState } from "react";
import { botNames, chatTarget, selectAsks, selectSidebarBots, useStore } from "../state/store";
import { doneMark } from "../state/workStatus";
import { threadKey } from "../threads/types";
import { useSessions } from "../sessions/sessions";
import { useNarrow } from "../app/narrow";
import { agentLabel, folderName, isTerminalRec, termDisplayTitle, termMarkAgent, termOfficialName } from "../sessions/agents";
import { isRemote } from "../sessions/rterm";
import { usePendingRequests } from "../sessions/termShare";
import { useTermAsks } from "../sessions/termAsks";
import { agentStateOf, needsYou, stateLine, stoppedWrong, useAgentStatesVersion } from "../sessions/agentState";
import { flowingShown, termActs } from "../sessions/termActivity";
import { workChangeAt } from "../sessions/workSignal";
import { revealFolder } from "../sessions/folders";
import { sessionMatches } from "../sessions/SessionsSection";
import { revealBotTop } from "./revealBot";
import { useNow } from "../elsewhere/useNow";
import { matchesSearch } from "../lib/textMatch";
import { t, type Key } from "../i18n";

type BucketId = "blocked" | "working" | "done" | "idle";

interface InboxItem {
  key: string;
  id: string;
  kind: "bot" | "term";
  name: string;
  meta: string;
  active: boolean;
  onOpen: () => void;
}

const SECTIONS: readonly { id: BucketId; labelKey: Key }[] = [
  { id: "blocked", labelKey: "space.inboxBlocked" },
  { id: "working", labelKey: "space.inboxWorking" },
  { id: "done", labelKey: "space.inboxDone" },
  { id: "idle", labelKey: "space.inboxIdle" },
];

export function AgentInbox({ needle = "" }: { needle?: string }) {
  const narrow = useNarrow();
  const s = useStore();
  const ss = useSessions();
  const asks = selectAsks(s);
  const pending = usePendingRequests();
  const tAsks = useTermAsks();
  useAgentStatesVersion();

  const terms = useMemo(
    () => ss.list.filter((r) => isTerminalRec(ss.agents, r)),
    [ss.list, ss.agents],
  );
  const liveTermIds = useMemo(
    () => terms.filter((r) => (r.status === "running" || r.status === "starting") && termMarkAgent(r) !== null).map((r) => r.id),
    [terms],
  );
  const liveIdsKey = liveTermIds.join("\n");

  // Re-render only when the set of flowing live terminals changes (signature string avoids re-renders on keystrokes/steady output).
  const [, setFlowSig] = useState(() =>
    liveTermIds.filter((id) => flowingShown(termActs.get(id), Date.now())).join("\n"),
  );
  useEffect(() => {
    const ids = liveIdsKey ? liveIdsKey.split("\n") : [];
    let timer: ReturnType<typeof setTimeout> | null = null;
    const check = () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      const now = Date.now();
      const flowingIds: string[] = [];
      let nextChange = Infinity;
      for (const id of ids) {
        const a = termActs.get(id);
        if (flowingShown(a, now)) {
          flowingIds.push(id);
          if (!a.progress) {
            const at = workChangeAt(a.beats, a.keyAt, now);
            if (at < nextChange) nextChange = at;
          }
        }
      }
      setFlowSig(flowingIds.join("\n"));
      if (flowingIds.length > 0 && nextChange !== Infinity) {
        timer = setTimeout(check, Math.max(0, nextChange - now) + 5);
      }
    };
    check();
    if (!ids.length) return;
    const offs = ids.map((id) => termActs.subscribe(id, check));
    return () => {
      for (const off of offs) off();
      if (timer !== null) clearTimeout(timer);
    };
  }, [liveIdsKey]);

  const listedBots = selectSidebarBots(s);
  const anyLive =
    liveTermIds.length > 0 ||
    listedBots.some(
      (b) =>
        b.running ||
        !!s.chats[b.name]?.turn ||
        (s.threads[b.name] ?? []).some((tr) => !!s.chats[threadKey(b.name, tr.thread)]?.turn),
    );
  const now = useNow(anyLive, 3_000);

  // One row per bot. Open the oldest unanswered item in its original thread, including on an SSH peer.
  const firstAsk = useMemo(() => {
    const byBot = new Map<string, (typeof asks)[number]>();
    const known = botNames(s);
    for (const ask of asks) {
      const owner = chatTarget(ask.bot, known).bot;
      if (!byBot.has(owner)) byBot.set(owner, ask);
    }
    return byBot;
  }, [asks, s.bots, s.threads]);
  const pendingSet = useMemo(() => new Set(pending.map((p) => p.sessionId)), [pending]);
  const termAskSet = useMemo(() => new Set(tAsks.map((a) => a.session)), [tAsks]);

  const buckets: Record<BucketId, InboxItem[]> = {
    blocked: [],
    working: [],
    done: [],
    idle: [],
  };

  // 1. Bots
  for (const bot of listedBots) {
    if (needle && !matchesSearch(needle, bot.display_name, bot.name)) continue;
    const chat = s.chats[bot.name];
    const threads = s.threads[bot.name] ?? [];
    const threadTurn = threads.some((tr) => !!s.chats[threadKey(bot.name, tr.thread)]?.turn);
    const ask = firstAsk.get(bot.name);
    const isWorking = !!chat?.turn || threadTurn || !!bot.running;
    const isDone =
      !!doneMark(chat, now) ||
      (s.unread[bot.name] ?? 0) > 0 ||
      threads.some((tr) => !!doneMark(s.chats[threadKey(bot.name, tr.thread)], now));
    const isOnline = bot.status !== "offline";

    let bucket: BucketId | null = null;
    if (ask) bucket = "blocked";
    else if (isWorking) bucket = "working";
    else if (isDone) bucket = "done";
    else if (isOnline) bucket = "idle";
    if (!bucket) continue;

    const thread = ask && threads.find(tr => threadKey(bot.name, tr.thread) === ask.bot);
    const active = s.ui.view === "chat" && s.selectedBot === bot.name && (thread ? s.ui.thread === thread.thread : !s.ui.thread);
    const name = bot.display_name || bot.name;
    const meta = thread?.title || bot.host?.label || bot.model || t("nav.bots");

    buckets[bucket].push({
      key: `bot:${bot.name}`,
      id: bot.name,
      kind: "bot",
      name,
      meta,
      active,
      onOpen: () => {
        revealBotTop(bot.name);
        if (ask) void s.jumpToAsk(ask.bot, ask.item.id);
        else void s.selectBot(bot.name);
      },
    });
  }

  // 2. AI Agent CLI sessions (plus any terminal actively blocked, ringing, or errored)
  for (const rec of terms) {
    if (needle && !sessionMatches(rec, needle)) continue;
    const live = rec.status === "running" || rec.status === "starting";
    const unseen = ss.unseen[rec.id];
    const agentSt = live ? agentStateOf(rec.id) : undefined;
    const act = termActs.get(rec.id);
    const markAgent = termMarkAgent(rec);
    const failed =
      rec.status === "failed" ||
      (rec.status === "exited" && typeof rec.exitCode === "number" && rec.exitCode !== 0);
    const asked =
      pendingSet.has(rec.id) ||
      termAskSet.has(rec.id) ||
      unseen === "bell" ||
      failed ||
      (live && (needsYou(agentSt) || stoppedWrong(agentSt)));
    // Bare shells stay in Spaces & Recent; Agents lists AI agents plus any terminal needing attention.
    if (!markAgent && !asked) continue;
    const working = live && (flowingShown(act, now) || agentSt?.state === "working");
    const done =
      unseen === "quiet" ||
      unseen === "end" ||
      (rec.status === "exited" && rec.exitCode === 0 && !!unseen) ||
      (live && agentSt?.state === "done");

    let bucket: BucketId | null = null;
    if (asked) bucket = "blocked";
    else if (working) bucket = "working";
    else if (done) bucket = "done";
    else if (live) bucket = "idle";
    if (!bucket) continue;

    const active = s.ui.view === "session" && s.ui.session === rec.id;
    const name = termDisplayTitle(rec, ss.agents, act.oscTitle, narrow).title;
    const where = isRemote(rec) ? (rec.onLabel || rec.on || "") : folderName(rec.cwd);
    const cli = narrow ? termOfficialName(rec, ss.agents) ?? t("term.shell")
      : markAgent ? agentLabel(markAgent, ss.agents) : t("term.shell");
    const why = live ? stateLine(agentSt) : "";
    const meta = [where, cli, why].filter(Boolean).join(" · ");

    buckets[bucket].push({
      key: `term:${rec.id}`,
      id: rec.id,
      kind: "term",
      name,
      meta,
      active,
      onOpen: () => {
        revealFolder(isRemote(rec) ? `remote:${rec.on}` : rec.cwd);
        s.openSession(rec.id);
      },
    });
  }

  const total =
    buckets.blocked.length +
    buckets.working.length +
    buckets.done.length +
    buckets.idle.length;

  return (
    <div className="agent-inbox" data-testid="agent-inbox" role="region" aria-label={t("space.tabAgents")}>
      {total === 0 ? (
        <div className="ai-empty" data-testid="agent-inbox-empty">
          {t("space.inboxEmpty")}
        </div>
      ) : (
        SECTIONS.map((sec) => {
          const items = buckets[sec.id];
          if (items.length === 0) return null;
          return (
            <section key={sec.id} className="ai-sec" data-testid={`agent-inbox-${sec.id}`}>
              <div className="ai-sec-h">
                <span>{t(sec.labelKey)}</span>
                <span className="ai-sec-n">{items.length}</span>
              </div>
              {items.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  className={`ai-row${item.active ? " active" : ""}`}
                  data-testid={`ai-row-${item.kind}-${item.id}`}
                  data-kind={item.kind}
                  data-bucket={sec.id}
                  aria-current={item.active ? "page" : undefined}
                  onClick={item.onOpen}
                  title={item.meta ? `${item.name} · ${item.meta}` : item.name}
                >
                  <span className={`ai-dot ${sec.id}`} aria-hidden="true" />
                  <span className="ai-body">
                    <span className="ai-name">{item.name}</span>
                    {item.meta && <span className="ai-meta">{item.meta}</span>}
                  </span>
                </button>
              ))}
            </section>
          );
        })
      )}
    </div>
  );
}
