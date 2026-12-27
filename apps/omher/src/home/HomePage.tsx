import "./home.css";
import { useEffect, useRef, useState } from "react";
import type { AccountCli, UsageProvider } from "../lib/protocol";
import { useStore, chatRoute, ROSTER_KEY } from "../state/store";
import { readStored, saveStored } from "../lib/storage";
import { LAUNCH_BOT_PARAM, LAUNCH_SESSION_PARAM } from "../lib/notifyClick";
import { prettyModelName } from "../sessions/termSlash";
import { getSessions, useSessions } from "../sessions/sessions";
import { isTerminalRec } from "../sessions/agents";
import { groupOf, useSplit } from "../sessions/splitState";
import { convChatRef } from "../sessions/termConv";
import { useAgentStatesVersion } from "../sessions/agentState";
import { useTermAsks } from "../sessions/termAsks";
import { useOverlapPairs } from "../sessions/editOverlap";
import { TermRowMark } from "../sessions/TermRowMark";
import { useNow } from "../elsewhere/useNow";
import { AgentIcon, Avatar, IconButton, PlusIcon } from "../ui";
import { busyFor } from "../app/time";
import { atWords, nextWords } from "../pages/kit";
import {
  PROVIDER_NAME,
  barLevel,
  checkedAtText,
  planText,
  problemText,
  stateText,
  topPercent,
  windowRow,
} from "../sidebar/usageFormat";
import { useUsageStore } from "../sidebar/useUsage";
import { chooseForNewSessions, useAccounts } from "../settings/accounts/useAccounts";
import { CLI_NAME, accountName, isCpa } from "../settings/accounts/rules";
import { openNewSessionMenu } from "../sessions/newMenu";
import { t } from "../i18n";
import { useNarrow } from "../app/narrow";
import { phonePage, useServerMode } from "../app/remote";
import { sortRuns } from "../lib/runs";
import { botFacts, chatFacts, routineFacts, termFacts, termOverviewFacts, useHomePlans, visibleBots } from "./homeFacts";
import { PhoneStart } from "./PhoneStart";
import { buildHome, type HomeBotRow, type HomeBreakdown, type HomeMark, type HomeOpen, type HomeRow, type HomeTermRow } from "./homeRows";

type Group = "waiting" | "failed" | "running";
const GROUPS: Group[] = ["waiting", "failed", "running"];
const TERMS_SHOWN = 6;
const WELCOME_SESSION_KEY = "omher.phone.welcome.v1";

function readWelcomeSession(): boolean {
  try { return typeof sessionStorage !== "undefined" && sessionStorage.getItem(WELCOME_SESSION_KEY) === "1"; } catch { return false; }
}

function setWelcomeSession(active: boolean): void {
  try {
    if (typeof sessionStorage === "undefined") return;
    if (active) sessionStorage.setItem(WELCOME_SESSION_KEY, "1");
    else sessionStorage.removeItem(WELCOME_SESSION_KEY);
  } catch { /* ignore storage errors */ }
}
/** Each list row's divider is a 0.5px background image (home.css), which the frontend contrast check reads as the
 *  fill under the row's text; the waiver and the measured pairs are in DESIGN.md, "Checker waivers". */
const LIST = { className: "hm-list", "data-detect-ignore": "low-contrast" } as const;

function RefreshGlyph() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path d="M13.5 8a5.5 5.5 0 1 1-1.4-3.7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <path d="M13.5 2.5v2.8h-2.8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function GraphGlyph() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="6" cy="6" r="2.5" />
      <circle cx="6" cy="18" r="2.5" />
      <circle cx="18" cy="12" r="2.5" />
      <path d="M8.3 7.3 15.7 10.7M8.3 16.7l7.4-3.4" />
    </svg>
  );
}

function BoardGlyph() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="M9 4v16M15 4v16" />
    </svg>
  );
}

export function span(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  if (s < 3600) return busyFor(ms);
  const m = Math.floor((s % 3600) / 60);
  const h = t("unit.h", { n: Math.floor(s / 3600) });
  return m ? `${h} ${t("unit.m", { n: m })}` : h;
}

function Mark({ mark }: { mark: HomeMark }) {
  return (
    <span className={`hm-mark hm-m-${mark}`} data-testid="home-mark" data-mark={mark} aria-hidden="true">
      <svg width="14" height="14" viewBox="0 0 14 14">
        {mark === "running" && (
          <path d="M4.4 3.25a.75.75 0 0 1 1.15-.63l5.75 3.75a.75.75 0 0 1 0 1.26l-5.75 3.75a.75.75 0 0 1-1.15-.63Z" fill="currentColor" />
        )}
        {mark === "waiting" && (
          <>
            <circle cx="7" cy="7" r="6" fill="none" stroke="currentColor" strokeOpacity="0.4" strokeWidth="1" />
            <circle cx="7" cy="7" r="3.4" fill="currentColor" />
          </>
        )}
        {mark === "failed" && <path d="M3.4 3.4 10.6 10.6M10.6 3.4 3.4 10.6" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />}
        {mark === "done" && <path d="M2.8 7.3 5.8 10.2 11.2 4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />}
        {mark === "scheduled" && (
          <>
            <circle cx="7" cy="7" r="5.2" fill="none" stroke="currentColor" strokeWidth="1.3" />
            <path d="M7 4.2V7l1.9 1.3" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
          </>
        )}
      </svg>
    </span>
  );
}

export function timeOf(r: HomeRow, now: number): string {
  if (r.at === null) return "";
  if (r.mark === "waiting") return busyFor(now - r.at);
  if (r.mark === "running") return span(now - r.at);
  if (r.mark === "scheduled") return nextWords(r.at / 1000, now);
  return now - r.at < 60_000 ? t("time.nowShort") : t("home.ago", { t: busyFor(now - r.at) });
}

export function lineOf(r: HomeRow, now: number): string {
  const parts: string[] = [];
  if (r.from) parts.push(r.from);
  if (r.kind === "routine") {
    if (r.result === "never") parts.push(t("auto.st.never"));
    else parts.push(t(r.result === "ok" ? "auto.st.ok" : "auto.st.failed", { at: lastAt(r, now) }));
  } else if (r.nodes) {
    const n = r.nodes;
    parts.push(
      r.mark === "failed"
        ? n.failed
          ? t(n.failed === 1 ? "home.stepFailed" : "home.stepsFailed", { n: n.failed })
          : t("home.sum.failed")
        : r.mark === "done"
          ? t("home.stepsDone", { n: n.total })
          : t("home.steps", { done: n.done, total: n.total }),
    );
  } else if (r.line) parts.push(r.line);
  else if (r.mark === "done") parts.push(t("home.finished"));
  if (r.more) parts.push(t("needs.more", { n: r.more }));
  return parts.join(" · ");
}
const lastAt = (r: HomeRow, now: number) => (r.lastAt ? atWords(r.lastAt / 1000, now) : "");

function countLabel(one: "home.sub.chat" | "home.sub.term" | "home.sub.plan", many: "home.sub.chats" | "home.sub.terms" | "home.sub.plans", n: number): string {
  return t(n === 1 ? one : many, { n });
}

function breakdownParts(g: Group, b: HomeBreakdown): string[] {
  const parts: string[] = [];
  if (g === "waiting") {
    if (b.waiting.chats > 0) parts.push(countLabel("home.sub.chat", "home.sub.chats", b.waiting.chats));
    if (b.waiting.terms > 0) parts.push(countLabel("home.sub.term", "home.sub.terms", b.waiting.terms));
  } else if (g === "failed") {
    if (b.failed.chats > 0) parts.push(countLabel("home.sub.chat", "home.sub.chats", b.failed.chats));
    if (b.failed.plans > 0) parts.push(countLabel("home.sub.plan", "home.sub.plans", b.failed.plans));
  } else {
    if (b.running.chats > 0) parts.push(countLabel("home.sub.chat", "home.sub.chats", b.running.chats));
    if (b.running.terms > 0) parts.push(countLabel("home.sub.term", "home.sub.terms", b.running.terms));
    if (b.running.plans > 0) parts.push(countLabel("home.sub.plan", "home.sub.plans", b.running.plans));
  }
  return parts.length ? parts : [t("home.sub.none")];
}

function Row({ r, now, go }: { r: HomeRow; now: number; go: (o: HomeOpen) => void }) {
  const line = lineOf(r, now);
  const failedPlan = !!(r.nodes && (r.mark === "failed" || r.nodes.failed > 0));
  return (
    <li>
      <button type="button" className={`hm-row hm-row-${r.mark}`} data-testid="home-row" data-kind={r.kind} data-group={r.mark} data-key={r.key} onClick={() => go(r.open)}>
        <Mark mark={r.mark} />
        <span className="hm-body">
          <span className="hm-r1">
            {r.kind === "term" ? <TermRowMark agent={r.agent ?? null} size={16} /> : r.bot && r.kind === "chat" ? <Avatar bot={r.bot} size={18} /> : null}
            <span className="hm-name" title={r.name}>{r.name}</span>
            <span className="hm-time" data-testid="home-time">
              {timeOf(r, now)}
            </span>
          </span>
          {line && (
            <span className="hm-line" data-testid="home-line">
              {line}
            </span>
          )}
          {r.nodes && r.mark !== "done" && r.nodes.total > 0 && (
            <span className={`hm-bar${failedPlan ? " is-failed" : " is-running"}`} role="presentation">
              <i style={{ transform: `scaleX(${Math.min(1, r.nodes.done / r.nodes.total)})` }} />
            </span>
          )}
        </span>
      </button>
    </li>
  );
}

function BotFleetRow({ b, go }: { b: HomeBotRow; go: (o: HomeOpen) => void }) {
  const narrow = useNarrow();
  const statusLabel = t(`home.bot.${b.status}`);
  const meta: string[] = [];
  if (b.line) meta.push(b.line);
  if (b.threads > 0) meta.push(t("home.bot.threads", { n: b.threads }));
  return (
    <li>
      <button type="button" className={`hm-row hm-bot-row hm-st-${b.status}`} data-testid="home-bot-row" data-bot={b.name} onClick={() => go(b.open)}>
        <span className={`hm-dot hm-dot-${b.status}`} aria-hidden="true" />
        <span className="hm-bot-av">
          <Avatar bot={b.name} size={28} />
        </span>
        <span className="hm-body">
          <span className="hm-r1">
            <span className="hm-name-wrap">
              <span className="hm-name" title={b.displayName}>{b.displayName}</span>
              {b.model && <span className="hm-model">{narrow ? prettyModelName(b.model, "", "toolbar") : b.model}</span>}
            </span>
            <span className={`hm-state hm-st-t-${b.status}`}>
              {statusLabel}
              {b.unread > 0 ? ` · ${t("home.bot.unread", { n: b.unread })}` : ""}
            </span>
          </span>
          {meta.length > 0 && <span className="hm-line">{meta.join(" · ")}</span>}
        </span>
      </button>
    </li>
  );
}

function TermSessionRow({ r, now, go }: { r: HomeTermRow; now: number; go: (o: HomeOpen) => void }) {
  const stateLabel = t(`home.term.${r.state}`);
  const elapsed = r.state === "waiting" || r.state === "working" ? span(now - r.since) : "";
  const statusText = elapsed ? `${stateLabel} · ${elapsed}` : stateLabel;
  return (
    <li>
      <button type="button" className={`hm-row hm-term-row hm-ts-${r.state}`} data-testid="home-term-row" data-session={r.id} onClick={() => go(r.open)}>
        <span className={`hm-dot hm-dot-${r.state}`} aria-hidden="true" />
        <span className="hm-term-ic">
          <TermRowMark agent={r.agent} size={18} />
        </span>
        <span className="hm-body">
          <span className="hm-r1">
            <span className="hm-name-wrap">
              <span className="hm-name" title={r.name}>{r.name}</span>
              {r.folder && r.folder !== r.name && <span className="hm-model">{r.folder}</span>}
            </span>
            <span className={`hm-state hm-ts-t-${r.state}`}>{statusText}</span>
          </span>
          {r.line && <span className="hm-line">{r.line}</span>}
          {r.ports.length > 0 && <span className="hm-ports">{r.ports.map((p) => `:${p}`).join(" ")}</span>}
          {r.overlapFiles.length > 0 && <span className="hm-overlap">{t("home.term.overlap", { files: r.overlapFiles.join(", ") })}</span>}
        </span>
      </button>
    </li>
  );
}

function resetCountdownText(p: UsageProvider, nowMs: number): string | null {
  if (p.state !== "limited") return null;
  const nowSec = nowMs / 1000;
  const resets = p.windows
    .filter((w) => !w.stale && !w.model && typeof w.resets_at === "number" && w.resets_at > nowSec)
    .map((w) => w.resets_at as number);
  if (resets.length === 0) return null;
  const soonest = Math.min(...resets);
  const leftMs = Math.max(0, soonest * 1000 - nowMs);
  return t("home.resetCountdown", { left: span(leftMs) });
}

function visibleUsageWindows(p: UsageProvider) {
  const active = p.windows.filter((w) => {
    const pct = typeof w.used_percent === "number" ? Math.round(w.used_percent) : null;
    const unused = pct === 0 && !w.stale && typeof w.resets_at !== "number";
    return !unused;
  });
  return active.length > 0 ? active : p.windows;
}

function UsageRow({ p, now, onOpen }: { p: UsageProvider; now: number; onOpen: () => void }) {
  const nowSec = now / 1000;
  const pct = topPercent(p);
  const lvl = pct === null ? (p.state === "limited" ? "high" : p.state === "near" ? "warn" : "ok") : barLevel(pct);
  const plan = planText(p.plan);
  const prob = problemText(p.problem);
  const countdown = resetCountdownText(p, now);
  const shownWindows = visibleUsageWindows(p);
  return (
    <li>
      <button type="button" className="hm-row hm-use-row" data-testid="home-usage-row" data-provider={p.id} onClick={onOpen}>
        <span className="hm-use-ic">
          <AgentIcon id={p.id} size={16} />
        </span>
        <span className="hm-body">
          <span className="hm-r1">
            <span className="hm-name-wrap">
              <span className="hm-name">{PROVIDER_NAME[p.id] ?? p.id}</span>
              {plan && <span className="hm-use-plan">{plan}</span>}
            </span>
            <span className={`hm-use-val lv-${lvl}`}>{pct === null ? stateText(p) : `${Math.round(pct)}%`}</span>
          </span>
          {countdown && (
            <span className="hm-handover-cd" data-testid="home-usage-countdown">
              {countdown}
            </span>
          )}
          {p.account && (
            <span className="hm-use-acct" title={p.account}>
              {p.account}
            </span>
          )}
          {prob && <span className="hm-use-prob">{prob}</span>}
          {shownWindows.length > 0 ? (
            <span className="hm-use-wins">
              {shownWindows.map((w, idx) => {
                const [label, pctText, note] = windowRow(p, w, nowSec);
                const hasPct = pctText !== "";
                const wLv = hasPct ? barLevel(w.used_percent!) : p.state === "limited" ? "high" : "ok";
                const unused = hasPct && !w.stale && typeof w.resets_at !== "number" && Math.round(w.used_percent!) === 0;
                return (
                  <span className={`hm-use-win${unused ? " is-unused" : ""}`} key={w.id ?? `${w.label}-${idx}`} data-testid="home-usage-window">
                    <span className="hm-use-wr1">
                      <span className="hm-use-wl">{label}</span>
                      <span className={`hm-use-wp lv-${wLv}`}>{hasPct ? `${Math.round(w.used_percent!)}%` : note}</span>
                    </span>
                    {hasPct && (
                      <span className="hm-bar hm-use-bar" role="presentation">
                        <i className={`lv-${wLv}`} style={{ transform: `scaleX(${Math.max(0, Math.min(1, w.used_percent! / 100))})` }} />
                      </span>
                    )}
                    {hasPct && note && <span className={`hm-use-wn${unused ? " is-unused" : ""}`}>{note}</span>}
                  </span>
                );
              })}
            </span>
          ) : (
            <span className="hm-line">{stateText(p)}</span>
          )}
        </span>
      </button>
    </li>
  );
}

function firstPhoneVisit() {
  if (!phonePage() || readStored("omher.onboarded") !== null) return false;
  if (readStored(ROSTER_KEY) !== null && !readWelcomeSession()) return false;
  const query = new URLSearchParams(location.search);
  return ![LAUNCH_BOT_PARAM, LAUNCH_SESSION_PARAM, "omherPage", "omherAnswer"].some(key => query.has(key));
}

export function HomePage({ onBoard }: { onBoard: () => void }) {
  const s = useStore();
  const ss = useSessions();
  const narrow = useNarrow();
  const [welcome, setWelcome] = useState(() => {
    const show = narrow && firstPhoneVisit();
    if (show) setWelcomeSession(true);
    return show;
  });
  const splits = useSplit();
  const remote = useServerMode().mode === "remote";
  useAgentStatesVersion();
  useTermAsks();
  useOverlapPairs();
  const now = useNow(true, 1000);
  const bots = visibleBots(s);
  const plans = useHomePlans(bots);
  const { providers: usage, loading: usageLoading, checkedAt: usageCheckedAt, refresh: refreshUsage } = useUsageStore(s.conn);
  const accountsSnap = useAccounts();
  const [handoverMsg, setHandoverMsg] = useState<string | null>(null);
  const [switching, setSwitching] = useState(false);
  const usageUpdated = checkedAtText(usageCheckedAt, now / 1000);
  const [all, setAll] = useState(false);
  const [allTerms, setAllTerms] = useState(false);
  const [focusGroup, setFocusGroup] = useState<Group | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onTop = () => {
      if (scrollRef.current) scrollRef.current.scrollTop = 0;
    };
    window.addEventListener("omher:home-scroll-top", onTop);
    return () => window.removeEventListener("omher:home-scroll-top", onTop);
  }, []);

  const model = buildHome(
    {
      chats: chatFacts(s),
      terms: termFacts(ss.list, ss.agents, now),
      plans,
      routines: routineFacts(s.automations, bots),
      bots: botFacts(s),
      terminals: termOverviewFacts(ss.list, ss.agents, now),
    },
    now,
  );

  const go = (o: HomeOpen) => {
    switch (o.to) {
      case "bot":
        return void s.selectBot(o.bot);
      case "thread":
        return void s.openThread(o.bot, o.thread);
      case "chat":
        return chatRoute(o.key)?.open();
      case "ask":
        return void s.jumpToAsk(o.key, o.id);
      case "term":
        return s.openSession(o.session);
      case "plan":
        void s.selectBot(o.bot);
        return s.openRun(o.run);
      case "routine":
        return s.openAutomations(o.job, o.bot);
    }
  };
  // a phone's one-tap ways on from Home: the run graph of the live or latest plan (a bot's Runs when it has none), and
  // the board, the workspace view that stands where a chat does
  const openRunGraph = () => {
    const plan = sortRuns(plans.map((p) => ({ state: p.run.state, updated: p.run.updated, stale: p.run.stale, p })))[0]?.p;
    const bot = plan?.bot ?? bots[0]?.name;
    if (!bot) return;
    void s.selectBot(bot);
    s.openRun(plan?.run.id ?? null);
  };
  const openBoard = () => {
    if (!bots.length) return;
    onBoard();
    if (bots.some((b) => b.name === s.selectedBot)) s.showWorkspace();
    else void s.selectBot(bots[0].name);
  };
  const activeGroup = narrow && focusGroup && model.counts[focusGroup] > 0 ? focusGroup : null;
  const jump = (g: Group) => {
    if (narrow) {
      setFocusGroup((prev) => (prev === g ? null : g));
      return;
    }
    const el = document.getElementById(`hm-sec-${g}`);
    const calm = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el?.scrollIntoView({ block: "start", behavior: calm ? "auto" : "smooth" });
  };

  const rows = (list: HomeRow[]) => (
    <ul {...LIST}>
      {list.map((r) => (
        <Row key={r.key} r={r} now={now} go={go} />
      ))}
    </ul>
  );
  const section = (g: "waiting" | "failed" | "running" | "next" | "recent", list: HomeRow[], more?: HomeRow[]) =>
    list.length === 0 ? null : (
      <section id={`hm-sec-${g}`} className="hm-sec" data-testid={`home-sec-${g}`} aria-labelledby={`hm-h-${g}`}>
        <div className="hm-sec-head">
          <h2 id={`hm-h-${g}`} className="hm-h">
            {t(`home.sec.${g}`)}
          </h2>
          {/* a phone's tiles above already count the three tiled groups: one number, one place */}
          {!(narrow && GROUPS.some((x) => x === g)) && <span className="hm-sec-meta">{more ? list.length + more.length : list.length}</span>}
        </div>
        {rows(all && more ? [...list, ...more] : list)}
        {more && more.length > 0 && (
          <button type="button" className="hm-more" data-testid="home-more" aria-expanded={all} onClick={() => setAll((v) => !v)}>
            {all ? t("home.lessRunning") : t("home.moreRunning", { n: more.length })}
          </button>
        )}
      </section>
    );

  const noBots = s.conn === "open" && s.bots.length === 0;
  const briefText =
    model.counts.waiting > 0
      ? t("home.brief.waiting", { n: model.counts.waiting })
      : model.counts.failed > 0
        ? t("home.brief.failed", { n: model.counts.failed })
        : model.counts.running > 0
          ? t("home.brief.running", { n: model.counts.running })
          : t("home.brief.quiet", { bots: model.overview.botsOnline, terms: model.overview.termsTotal });
  const briefTone =
    model.counts.waiting > 0 ? "waiting" : model.counts.failed > 0 ? "failed" : model.counts.running > 0 ? "running" : "quiet";

  const readyUnits = Math.max(
    1,
    model.overview.botsOnline + model.overview.termsLive - model.counts.waiting - model.counts.failed - model.counts.running,
  );
  const shownTerms = allTerms ? model.terminals : model.terminals.slice(0, TERMS_SHOWN);
  const extraTerms = Math.max(0, model.terminals.length - TERMS_SHOWN);

  // Only a known account and a single eligible TermChat give the phone an unambiguous destination.
  const phoneResume = (cli: AccountCli, account: string) => {
    if (remote && !phonePage()) return;
    const chats = ss.list.filter(r =>
      r.status === "running" && r.account === account && (r.fgAgent ?? r.agent) === cli &&
      isTerminalRec(ss.agents, r) && !groupOf(splits.groups, r.id) && convChatRef(r)?.agent === cli,
    );
    return chats.length === 1 ? chats[0] : undefined;
  };

  // Wave 9: Detect limited active account with a healthier backup for 1-tap handover on Home
  const handoverOffer = (() => {
    const groups = accountsSnap.groups ?? [];
    for (const g of groups) {
      const cur = g.accounts.find((a) => a.id === g.active && !isCpa(a));
      if (!cur || cur.state === "login") continue;
      const limitedUsage = cur.id === "default" && !cur.usage
        ? usage.find(u => u.id === g.cli && u.state === "limited" && !u.account)
        : undefined;
      const isCurLimited = cur?.state === "limited" || !!limitedUsage;
      if (!isCurLimited) continue;
      const backupIdx = g.accounts.findIndex(
        (a) => a.id !== g.active && !isCpa(a) && a.state !== "login" && a.state !== "limited",
      );
      const backup = backupIdx >= 0 ? g.accounts[backupIdx] : null;
      const resetsAt =
        cur?.resets_at ??
        limitedUsage?.windows.find((w) => !w.stale && !w.model && typeof w.resets_at === "number")?.resets_at ??
        null;
      const resumeSession = narrow
        ? phoneResume(g.cli, cur.id)
        : ss.list.find((r) => (r.fgAgent ?? r.agent) === g.cli && r.status === "running");
      if (!backup && !resumeSession) continue;
      return {
        cli: g.cli,
        group: g,
        cliName: CLI_NAME[g.cli] ?? g.cli,
        backupId: backup?.id ?? null,
        backupName: backup ? accountName(backup, backupIdx) : null,
        resetsAt,
        resumeSessionId: resumeSession?.id ?? null,
      };
    }
    return null;
  })();

  const resumeSessionId = handoverOffer?.resumeSessionId;
  const switchToBackup = async () => {
    if (switching || !handoverOffer?.backupId || !handoverOffer.backupName) return;
    setSwitching(true);
    setHandoverMsg(null);
    try {
      await chooseForNewSessions(handoverOffer.group, handoverOffer.backupId);
      setHandoverMsg(t("home.handoverSwitched", { cli: handoverOffer.cliName, name: handoverOffer.backupName }));
    } catch {
      setHandoverMsg(t("acc.switchFailed"));
    } finally {
      setSwitching(false);
    }
  };

  return (
    <div className="home" data-testid="home">
      <header className="head hm-head">
        <h1 className="head-title">{t("home.title")}</h1>
        {narrow && (
          <div className="head-right" role="group" aria-label={t("home.quickAria")}>
            <IconButton label={t("home.quick.runGraph")} onClick={openRunGraph} disabled={!bots.length} data-testid="home-jump-runs">
              <GraphGlyph />
            </IconButton>
            <IconButton label={t("home.quick.board")} onClick={openBoard} disabled={!bots.length} data-testid="home-jump-board">
              <BoardGlyph />
            </IconButton>
          </div>
        )}
      </header>
      <div ref={scrollRef} className="hm-scroll">
        {welcome && narrow ? (
          <PhoneStart conn={s.conn} botsRead={s.botsRead} bots={bots} onEnter={() => {
            saveStored("omher.onboarded", "1");
            setWelcomeSession(false);
            setWelcome(false);
            scrollRef.current?.scrollTo(0, 0);
          }} />
        ) : <div className="hm-grid">
          <div className="hm-col">
            {s.computerGone && (
              <p className="hm-line" role="status" data-testid="home-computer-gone">
                {t("home.computerGone", { name: s.computerGone })}
              </p>
            )}
            {s.conn === "closed" && (
              <p className="hm-conn" role="status" data-testid="home-offline">
                {t("home.offline")}
              </p>
            )}
            {(handoverOffer || handoverMsg) && (
              <section className="hm-handover" aria-label={t("home.handoverTitle")} data-testid="home-quota-handover">
                <div className="hm-handover-head">
                  <strong>{handoverOffer ? handoverOffer.cliName : t("home.handoverTitle")}</strong>
                  {handoverOffer?.resetsAt && (
                    <span className="hm-handover-cd" data-testid="home-handover-countdown">
                      {handoverOffer.resetsAt * 1000 <= now
                        ? t("home.resetReady")
                        : t("home.resetCountdown", { left: span(handoverOffer.resetsAt * 1000 - now) })}
                    </span>
                  )}
                </div>
                {handoverMsg && (
                  <p className="tel-note" role="status" data-testid="home-handover-status">
                    {handoverMsg}
                  </p>
                )}
                <div className="hm-handover-acts">
                  {handoverOffer?.backupId && handoverOffer.backupName && (
                    <button
                      type="button"
                      className="hm-handover-btn"
                      data-testid="home-handover-switch"
                      disabled={switching}
                      onClick={() => void switchToBackup()}
                    >
                      {t("home.handoverSwitch", { name: handoverOffer.backupName })}
                    </button>
                  )}
                  {resumeSessionId && (
                    <button
                      type="button"
                      className="hm-handover-btn secondary"
                      data-testid="home-handover-resume"
                      onClick={() => {
                        if (narrow) getSessions().setTermChat(resumeSessionId, true);
                        s.openSession(resumeSessionId);
                      }}
                    >
                      {t("home.handoverResume")}
                    </button>
                  )}
                </div>
              </section>
            )}
            <section className="hm-pulse" aria-label={t("home.sumAria")}>
              {noBots ? (
                <p className="hm-brief" data-testid="home-nobots">
                  {t(narrow ? "chat.noBotsHintPhone" : "chat.noBotsHint")}
                </p>
              ) : (
                <p className={`hm-brief hm-brief-${briefTone}`} data-testid={model.quiet ? "home-quiet" : "home-brief"}>
                  {briefText}
                </p>
              )}
              <div className="hm-spectrum" data-testid="home-spectrum" aria-hidden="true">
                {model.counts.waiting > 0 && <span className="hm-sp-waiting" style={{ flexGrow: model.counts.waiting }} />}
                {model.counts.failed > 0 && <span className="hm-sp-failed" style={{ flexGrow: model.counts.failed }} />}
                {model.counts.running > 0 && <span className="hm-sp-running" style={{ flexGrow: model.counts.running }} />}
                <span className="hm-sp-ready" style={{ flexGrow: readyUnits }} />
              </div>
              <nav className="hm-sum" aria-label={t("home.sumAria")} data-testid="home-summary">
                {GROUPS.map((g) => (
                  <button
                    key={g}
                    type="button"
                    className={`hm-n hm-n-${g}${model.counts[g] === 0 ? " zero" : " active"}${activeGroup === g ? " on" : ""}`}
                    data-testid={`home-count-${g}`}
                    data-n={model.counts[g]}
                    aria-pressed={narrow ? activeGroup === g : undefined}
                    disabled={model.counts[g] === 0}
                    onClick={() => jump(g)}
                  >
                    <span className="hm-n-top">
                      <b className="hm-n-num">{model.counts[g]}</b>
                      <Mark mark={g} />
                    </span>
                    <span className="hm-n-label">{t(`home.sum.${g}`)}</span>
                    <span className="hm-n-sub">
                      {breakdownParts(g, model.breakdown).map((part) => (
                        <span key={part} className="hm-n-part">
                          {part}
                        </span>
                      ))}
                    </span>
                  </button>
                ))}
              </nav>
            </section>
            {(!activeGroup || activeGroup === "waiting") && section("waiting", model.waiting)}
            {(!activeGroup || activeGroup === "failed") && section("failed", model.failed)}
            {(!activeGroup || activeGroup === "running") && section("running", model.running, model.runningMore)}
            {!activeGroup && section("next", model.next)}
            {!activeGroup && section("recent", model.recent)}
            {model.bots.length > 0 && (
              <section className="hm-sec" data-testid="home-sec-bots" aria-labelledby="hm-h-bots">
                <div className="hm-sec-head">
                  <h2 id="hm-h-bots" className="hm-h">
                    {t("home.sec.bots")}
                  </h2>
                  <span className="hm-sec-meta">{t("home.botsOnline", { online: model.overview.botsOnline, total: model.overview.botsTotal })}</span>
                </div>
                <ul {...LIST}>
                  {model.bots.map((b) => (
                    <BotFleetRow key={b.name} b={b} go={go} />
                  ))}
                </ul>
              </section>
            )}
          </div>
          <aside className="hm-rail" aria-label={t("home.sec.terminals")}>
            <section className="hm-sec" data-testid="home-sec-terminals" aria-labelledby="hm-h-terminals">
              <div className="hm-sec-head">
                <div className="hm-use-htitle">
                  <h2 id="hm-h-terminals" className="hm-h">
                    {t("home.sec.terminals")}
                  </h2>
                  {model.terminals.length > 0 && <span className="hm-sec-meta">{t("home.termsLive", { n: model.overview.termsLive })}</span>}
                </div>
                {narrow && (
                  <button
                    type="button"
                    className="hm-use-ref"
                    data-testid="home-new-session"
                    aria-label={t("term.new")}
                    title={t("term.new")}
                    onClick={() => openNewSessionMenu()}
                  >
                    <PlusIcon size={14} />
                  </button>
                )}
              </div>
              {model.terminals.length === 0 ? (
                <p className="hm-empty">{t("home.termsEmpty")}</p>
              ) : (
                <>
                  <ul {...LIST}>
                    {shownTerms.map((tr) => (
                      <TermSessionRow key={tr.id} r={tr} now={now} go={go} />
                    ))}
                  </ul>
                  {extraTerms > 0 && (
                    <button type="button" className="hm-more" data-testid="home-terms-more" aria-expanded={allTerms} onClick={() => setAllTerms((v) => !v)}>
                      {allTerms ? t("home.lessTerms") : t("home.moreTerms", { n: extraTerms })}
                    </button>
                  )}
                </>
              )}
            </section>
            {usage.length > 0 && (
              <section className="hm-sec" data-testid="home-sec-usage" aria-labelledby="hm-h-usage">
                <div className="hm-sec-head hm-use-head">
                  <div className="hm-use-htitle">
                    <h2 id="hm-h-usage" className="hm-h">
                      {t("home.sec.usage")}
                    </h2>
                    {usageUpdated && (
                      <span className="hm-sec-meta" data-testid="home-usage-updated">
                        {usageUpdated}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    className={`hm-use-ref${usageLoading ? " spinning" : ""}`}
                    data-testid="home-usage-refresh"
                    aria-label={usageLoading ? t("use.refreshing") : t("use.refresh")}
                    title={usageLoading ? t("use.refreshing") : t("use.refresh")}
                    aria-busy={usageLoading}
                    disabled={usageLoading}
                    onClick={() => void refreshUsage()}
                  >
                    <RefreshGlyph />
                  </button>
                </div>
                <ul {...LIST}>
                  {usage.map((p) => (
                    <UsageRow
                      key={p.id}
                      p={p}
                      now={now}
                      onOpen={() => s.openSettings(Object.hasOwn(CLI_NAME, p.id) ? "accounts" : "usage")}
                    />
                  ))}
                </ul>
              </section>
            )}
          </aside>
        </div>}
      </div>
    </div>
  );
}
