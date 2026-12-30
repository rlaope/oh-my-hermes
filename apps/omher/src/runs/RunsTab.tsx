// Plans tab: the bot's plans (OMH dag runs, Hermes delegate fan-outs) as a list of plain text rows, and the
// selected one as plain text and a read-only graph (frontiers of outlined boxes joined by lines), plus the same
// drawing at full size, pan and zoom, when the panel is maximised in place (⌘⇧G). Below the bot's own, the CLI agents' on this machine (Claude Code subagents,
// Codex sub-agents) in the same list style. A plan is a run in the code and the protocol (`runs.list`); only the
// words on screen say "plan". Nothing here retries, settles or cancels.
import { useWidth } from "../lib/useWidth";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Bot } from "../lib/protocol";
import { clockEnd, cliName, lengthOf, originKind, sortRuns, span, type AgentRunSummary, type NodePr, type RunDetail, type RunOrigin } from "../lib/runs";
import { getStore, useBridgeConnection, useStore } from "../state/store";
import { Refresh } from "../elsewhere/PanelTabs";
import { ExpandIcon, ModelIcon, Spinner } from "../ui";
import { isMac } from "../app/shortcuts";
import { useNow } from "../elsewhere/useNow";
import { locale, t, tx } from "../i18n";
import { frontiers } from "./boxView";
import { RunGraph } from "./RunGraph";
import { NodeDrawer } from "./NodeDrawer";
import { PlanHeader } from "./PlanHeader";
import { PanelBlobs } from "./PanelBlobs";
import { pickRun, sameThread } from "./pick";
import { withPrs } from "./pr";
import { isLive, LIVE_POLL_MS, refreshRuns, useBotRuns } from "./live";
import { pollAfterAnswer } from "./cliPoll";
import { platformName } from "../platforms/platforms";
import { hermesOnly } from "../sessions/agents";
import { useSessions } from "../sessions/sessions";
import "./runs.css";

const act = () => getStore().actions;

/** How many runs a list shows before "Show all (N)": the newest, running ones first (the list comes sorted). */
export const LIST_CAP = 12;

/** The runs a list shows: the first `LIST_CAP` (running first, then newest), plus the open run when it is further
 *  down, so the selected row is always on screen. */
export function shownRuns<T extends { id: string }>(sorted: T[], all: boolean, selected: string | undefined): T[] {
  if (all || sorted.length <= LIST_CAP) return sorted;
  const head = sorted.slice(0, LIST_CAP);
  const sel = selected === undefined ? undefined : sorted.find((r) => r.id === selected);
  return sel && !head.includes(sel) ? [...head, sel] : head;
}

/** Which of the bot's runs the list shows: the ones started from the conversation on screen (its main chat, or the
 *  open thread), or all. A run whose origin is unknown shows under All only. A thread Hermes compressed is one
 *  conversation over several session ids (`origin.lineage`): a run started on any of them matches the open thread,
 *  whichever of them the app holds. */
export type RunScope = "here" | "all";
export function scopeRuns<T extends { origin?: RunOrigin }>(runs: T[], scope: RunScope, thread: string | null): T[] {
  if (scope === "all") return runs;
  return runs.filter((r) => {
    const o = r.origin;
    if (!thread) return o?.kind === "main";
    return o?.kind === "thread" && (o.session === thread || !!o.lineage?.includes(thread));
  });
}

/** The origin chip's words: "Main chat", the thread's title, "Room", "Automation", "Subagent", or the other
 *  channel's name. */
export function originLabel(o: RunOrigin): string {
  if (o.kind === "main") return t("origin.main");
  if (o.kind === "thread") return o.title || t("origin.thread");
  const kind = originKind(o);
  if (kind === "room") return t("origin.room");
  if (kind === "cron") return t("origin.auto");
  if (kind === "subagent") return t("origin.subagent");
  return platformName(o.source ?? "") || t("origin.other");  // a kind this app does not know: never an empty chip
}

/** The bot's own runs come from the shared reader (live.ts), which re-reads them while one is live; the CLI
 *  agents' runs (`runs.cli`, seconds on a cold read) are read when the tab opens, on Refresh, and every LIVE_POLL_MS
 *  after each answer while one of them is live (never while the window is hidden, one read at a time, the next only
 *  after an answer: a read slower than the interval still lands); with none live, no poll. */
function useRuns(bot: string, n = 0) {
  const connection = useBridgeConnection();
  const seenOpen = useRef(false);
  const prevConn = useRef(connection);
  const own = useBotRuns(bot);
  const [cli, setCli] = useState<{ bot: string; runs: AgentRunSummary[] } | null>(null);
  useEffect(() => {
    const reconnected = connection !== null && prevConn.current !== connection;
    prevConn.current = connection;
    if (connection !== null) seenOpen.current = true;
    else if (seenOpen.current) return;
    const staleError = connection !== null && own.runs === null && own.error !== null;
    if (n > 0 || reconnected || staleError) void refreshRuns(bot);
    let first = true;
    // the CLI list is extra: a bridge without `runs.cli` (or a failed read) leaves the bot's own runs showing
    return pollAfterAnswer(() => act().runsCli().then((r) => sortRuns(r.runs), () => null), {
      every: LIVE_POLL_MS,
      live: (runs) => runs.some(isLive),
      hidden: () => document.visibilityState === "hidden",
      onRuns: (runs) => {
        const keep = !first;
        first = false;
        setCli((prev) => ({ bot, runs: runs ?? (keep && prev?.bot === bot ? prev.runs : []) }));
      },
    });
  }, [bot, n, connection]);
  const ready = own.runs !== null && cli?.bot === bot;
  return { runs: ready ? own.runs : null, cli: ready ? cli!.runs : [], error: own.runs ? null : own.error };
}

/** "Dec 30, 14:02:33" in the current language. */
const startedAt = (ts: number) =>
  new Date(ts * 1000).toLocaleString(locale(), { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

/** One plan in the list, as plain text: a small state dot, its goal (its title when it has none), then "3/7 · 12m".
 *  No pills. A CLI agent's row names the agent before the text. */
function RunRow({ r, on, nowS, onPick, testId = "run-row", origin = false, choice = false }: { r: AgentRunSummary; on: boolean; nowS: number; onPick: () => void; testId?: string; origin?: boolean; choice?: boolean }) {
  const s = useStore();
  const live = isLive(r);
  return (
    <li>
      <button
        type="button"
        className={`rn-row${on ? " on" : ""}${r.stale ? " stale" : ""}`}
        data-testid={testId}
        data-state={r.state}
        data-stale={r.stale ? "true" : undefined}
        data-kind={r.kind}
        data-agent={r.agent}
        aria-current={on ? "true" : undefined}
        onClick={() => {
          s.openRun(r.id);
          onPick();
        }}
        title={[r.title, r.goal, r.cwd, choice && r.id].filter(Boolean).join(" · ")}
      >
        <i className={live ? "rn-live" : `rn-dot ${r.stale ? "stale" : r.state}${r.state === "done" && r.counts.failed > 0 ? " mixed" : ""}`} aria-label={t(`graph.run.${r.state}`)} />
        {r.agent && (
          <span className="rn-agent" data-testid="run-agent">
            <ModelIcon model={r.agent} size={11} />
            {cliName(r.agent)}
          </span>
        )}
        {/* where it was started, under All only (under This chat every row would say the same) */}
        {origin && r.origin && (
          <span className={`rn-origin k-${r.origin.kind}`} data-testid="run-origin" data-kind={r.origin.kind} title={t("origin.tip", { where: originLabel(r.origin) })}>
            {originLabel(r.origin)}
          </span>
        )}
        {/* the plan's title, the name its header uses; two plans with one goal read apart (the goal is in the tooltip) */}
        <span className="rn-title" data-testid="run-row-text">
          {r.title || r.goal}
        </span>
        <span className="rn-n">
          {/* runs to choose between can share a name, a title and a chat: when each started tells them apart */}
          {choice ? (
            <span data-testid="run-row-started">{startedAt(r.started)}</span>
          ) : r.stale ? (
            <span data-testid="run-row-stale">{t("plans.stale", { t: span(nowS - r.updated) })}</span>
          ) : (
            <>
              {r.counts.done}/{r.counts.nodes} · {lengthOf(r.started, clockEnd(r), nowS)}
            </>
          )}
        </span>
      </button>
    </li>
  );
}

function useDetail(bot: string, summary: AgentRunSummary | null, n = 0) {
  const connection = useBridgeConnection();
  const seenOpen = useRef(false);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (connection !== null) seenOpen.current = true;
    else if (seenOpen.current) return;
    if (!summary) return;
    let live = true;
    setError(null);
    act()
      .runsGet(bot, summary.id)
      .then(
        (d) => {
          if (!live) return;
          setError(null);
          setDetail(d);
        },
        (e) => live && setError(String(e?.message ?? e)),
      );
    return () => {
      live = false;
    };
    // re-read when the list shows the run changed: its state, its time, its counts (a fan-out's task that finishes moves no
    // time of the run), or which helpers are quiet or have ended (neither moves a time or a count of its own)
  }, [bot, summary?.id, summary?.state, summary?.updated, summary && JSON.stringify(summary.counts), summary && JSON.stringify([summary.quiet ?? null, summary.returned ?? null]), n, connection]);
  // the PRs' GitHub states come apart from the run (the bridge asks `gh`, cached, 3 s at most): the graph is drawn
  // with the numbers first and takes their state marks when they come; a bridge that cannot say leaves them plain
  const [prs, setPrs] = useState<{ run: string; prs: Record<string, NodePr> } | null>(null);
  useEffect(() => {
    if (!detail || !detail.run.nodes.some((n) => n.pr)) return;
    let live = true;
    const run = detail.run.id;
    act()
      .runsPrs(bot, run)
      .then(
        (r) => live && setPrs({ run, prs: r.prs }),
        () => undefined,
      );
    return () => {
      live = false;
    };
  }, [bot, detail]);
  const mine = detail && detail.run.id === summary?.id ? detail : null;
  const shown = useMemo(() => (mine && prs?.run === mine.run.id ? { ...mine, run: withPrs(mine.run, prs.prs) } : mine), [mine, prs]);
  return { detail: shown, error };
}

/** The nodes `id` has a line from in the graph, for its detail's "after …" line. Worked out once a run as it was
 *  read: an open node's detail renders every second. */
const PARENTS = new WeakMap<object, Map<string, string[]>>();
function parentsOf(run: RunDetail["run"], id: string) {
  const byId = new Map(run.nodes.map((n) => [n.id, n]));
  let all = PARENTS.get(run.nodes);
  if (!all) PARENTS.set(run.nodes, (all = frontiers(run.nodes).parents));
  return (all.get(id) ?? []).map((p) => byId.get(p)!);
}

const Chevron = ({ up }: { up: boolean }) => (
  <svg viewBox="0 0 24 24" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={up ? "M6 15l6-6 6 6" : "M6 9l6 6 6-6"} />
  </svg>
);

export function RunsTab({ bot }: { bot: Bot }) {
  const s = useStore();
  const [n, setN] = useState(0);
  const [all, setAll] = useState(false);
  const [allCli, setAllCli] = useState(false);
  // with a run selected the lists fold into the run's header ("All runs ▾"), so its graph starts high in the panel
  const [listOpen, setListOpen] = useState(false);
  const { runs: every, cli: cliAll, error } = useRuns(bot.name, n);
  const [scope, setScope] = useState<RunScope>("here");
  const omhMissing = hermesOnly(useSessions().agents);
  // the run asked for in the conversation on screen, whichever conversation or CLI agent's it is (a row under All, a
  // fan-out that opened the panel). It is that conversation's selection: another one opens on its own first plan, and
  // coming back finds this one open again
  const { runId, runLink, thread } = s.ui;
  const asked = every && runId !== null && runLink?.on.bot === bot.name && sameThread(every, runLink.on.thread, thread);
  // a pinned lead chat can link a run of a bot that is not the panel's: none of this bot's plans answers its name
  const link = !asked ? null
    : runLink!.from.bot === bot.name ? pickRun([...every, ...cliAll], runId, runLink!.from.thread, s.chats[bot.name]?.sessionId)
    : { run: null, matches: [] };
  // not listed, or not surely: say so, never show another in its place
  const unsure = link && !link.run ? link : null;
  const lost = !!unsure;
  useEffect(() => {
    if (lost) void refreshRuns(bot.name); // it may have started since the last read
  }, [lost, runId, bot.name]);
  const nowMs = useNow(!!every?.some(isLive) || cliAll.some(isLive), 1_000);
  if (!every) {
    if (error) {
      return (
        <div className="pn-empty bad">
          <span>{error}</span>
          <Refresh onClick={() => setN((x) => x + 1)} label={t("plans.refresh")} />
        </div>
      );
    }
    return (
      <div className="pn-empty">
        <Spinner size={12} label={t("pn.loading")} />
      </div>
    );
  }
  // the This chat / All switch only where the bridge says where runs came from (an older bridge: everything, as before)
  const scoped = every.some((r) => r.origin);
  const here = scoped && scope === "here";
  const runs = scoped ? scopeRuns(every, scope, s.ui.thread) : every;
  // the CLI agents' runs are this computer's, not this conversation's: under All only
  const cli = here ? [] : cliAll;
  // a run named from the chat (a fan-out card, a dag line) opens whatever the switch shows; else the bot's first own
  // run. A CLI agent's run is never picked unasked: a bot with no runs of its own opens on its empty state
  const selected = link?.run ?? (unsure ? null : (runs[0] ?? null));
  const nowS = nowMs / 1000;
  const lists = !selected || listOpen;
  const picked = () => setListOpen(false);
  return (
    <div className="pn-body rn" data-testid="panel-runs" data-list={lists ? "open" : "closed"}>
      <div className="pn-sec">
        <span className="pn-of">{tx("plans.of", { bot: <span className="pn-name">{bot.display_name}</span> })}</span>
        {selected ? (
          <button type="button" className="rn-toggle" data-testid="run-list-toggle" aria-expanded={listOpen} onClick={() => setListOpen((v) => !v)}>
            {runs.length ? t("plans.all", { n: runs.length + cli.length }) : t("plans.cliAll", { n: cli.length })}
            <Chevron up={listOpen} />
          </button>
        ) : (
          <span className="rn-count">{runs.length}</span>
        )}
        <button type="button" className="pn-ref" onClick={() => setN((x) => x + 1)} title={t("plans.refresh")} aria-label={t("plans.refresh")}>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" width="12" height="12">
            <path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7" />
          </svg>
        </button>
      </div>
      {scoped && lists && (
        <div className="rn-scope" role="radiogroup" aria-label={t("plans.scope")} data-testid="run-scope">
          {(["here", "all"] as const).map((k) => (
            <button key={k} type="button" role="radio" aria-checked={scope === k} className={scope === k ? "on" : ""} data-testid={`run-scope-${k}`} onClick={() => setScope(k)}>
              {k === "here" ? t("plans.here") : t("plans.everywhere")}
              <span className="rn-scope-n">{k === "here" ? scopeRuns(every, "here", s.ui.thread).length : every.length}</span>
            </button>
          ))}
        </div>
      )}
      {unsure && (
        <div className="pn-empty rn-empty" role="status" data-testid={unsure.matches.length ? "run-which" : "run-missing"}>
          <span>{unsure.matches.length ? t("plans.which", { name: runId! }) : t("plans.missing")}</span>
        </div>
      )}
      {!!unsure?.matches.length && (
        <ul className="rn-list" data-testid="run-matches">
          {unsure.matches.map((r) => (
            <RunRow key={r.id} r={r} on={false} nowS={nowS} onPick={picked} testId="run-match" origin choice />
          ))}
        </ul>
      )}
      {here && runs.length === 0 && every.length > 0 && !selected && (
        <div className="pn-empty rn-empty" data-testid="plans-here-none">
          {t("plans.hereNone")}
        </div>
      )}
      {runs.length === 0 && every.length === 0 && !selected && (
        <div className="pn-empty rn-empty" data-testid="plans-empty">
          <div>{t("plans.none")}</div>
          <div>{t("plans.noneHint")}</div>
          {/* without oh-my-hermes a bot has no `/dag`: only its own subagents (delegate_task) show here */}
          <div data-testid="plans-none-how">{omhMissing ? t("plans.noneHowHermes") : tx("plans.noneHow", { cmd: <code>/dag</code> })}</div>
        </div>
      )}
      {lists && runs.length > 0 && (
        <ul className={`rn-list${all ? " all" : ""}`} data-testid="run-list">
          {shownRuns(runs, all, selected?.id).map((r) => (
            <RunRow key={r.id} r={r} on={r.id === selected?.id} nowS={nowS} onPick={picked} origin={scoped && !here} />
          ))}
        </ul>
      )}
      {lists && runs.length > LIST_CAP && (
        <button type="button" className="rn-more" data-testid="run-list-more" onClick={() => setAll((v) => !v)}>
          {all ? t("plans.fewer") : t("plans.showAll", { n: runs.length })}
        </button>
      )}
      {lists && cli.length > 0 && (
        <>
          <div className="pn-sec rn-sec2">
            {t("plans.cli")}
            <span>{cli.length}</span>
          </div>
          <ul className={`rn-list${allCli ? " all" : ""}`} data-testid="cli-run-list">
            {shownRuns(cli, allCli, selected?.id).map((r) => (
              <RunRow key={r.id} r={r} on={r.id === selected?.id} nowS={nowS} onPick={picked} testId="cli-run-row" />
            ))}
          </ul>
          {cli.length > LIST_CAP && (
            <button type="button" className="rn-more" data-testid="cli-run-list-more" onClick={() => setAllCli((v) => !v)}>
              {allCli ? t("plans.fewer") : t("plans.showAll", { n: cli.length })}
            </button>
          )}
        </>
      )}
      {selected && <PanelRun key={selected.id} bot={bot} summary={selected} nowS={nowS} />}
    </div>
  );
}

function PanelRun({ bot, summary, nowS }: { bot: Bot; summary: AgentRunSummary; nowS: number }) {
  const s = useStore();
  const [detailN, setDetailN] = useState(0);
  const { detail, error } = useDetail(bot.name, summary, detailN);
  const [open, setOpen] = useState<string | null>(null);
  const [ref, width] = useWidth<HTMLDivElement>();
  const run = detail?.run;
  const node = run?.nodes.find((x) => x.id === open) ?? null;
  // the open node's detail sits under the graph: bring it into view
  const drawer = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open) drawer.current?.scrollIntoView({ block: "nearest" });
  }, [open]);
  const fullKey = isMac() ? "⌘⇧G" : "Ctrl+Shift+G";
  // the panel maximised in place: the same graph at full size, panned and zoomed, the node's detail over its right
  const max = s.ui.panelMax;
  const fullLabel = `${max ? t("panel.restore") : t("graph.full")} ${fullKey}`;
  return (
    <div className={`rn-run${max ? " max" : ""}`} data-testid="run-graph-box" data-run={summary.id} data-state={summary.state}>
      <PlanHeader
        summary={summary}
        run={run}
        bot={bot}
        nowS={nowS}
        action={
          <button
            type="button"
            className="ph-full"
            onClick={() => s.setPanelMax(!max)}
            data-testid="graph-expand"
            aria-pressed={max}
            title={fullLabel}
            aria-label={fullLabel}
          >
            <ExpandIcon />
          </button>
        }
      />
      <div className="rn-gwrap" ref={ref}>
        {!run || !width ? (
          error ? (
            <div className="pn-empty bad">
              <span>{error}</span>
              <Refresh onClick={() => setDetailN((x) => x + 1)} label={t("plans.refresh")} />
            </div>
          ) : (
            <div className="pn-empty">
              <Spinner size={12} label={t("pn.loading")} />
            </div>
          )
        ) : (
          <RunGraph
            run={run}
            mode={max ? "full" : "panel"}
            width={width}
            open={open}
            onOpen={setOpen}
            nowS={nowS}
            bot={bot}
            detail={
              !max &&
              node && (
                <div ref={drawer}>
                  <NodeDrawer run={run} node={node} parents={parentsOf(run, node.id)} bot={bot} text={detail!.handoffs[node.id]} nowS={nowS} onClose={() => setOpen(null)} />
                </div>
              )
            }
          />
        )}
        {max && run && node && (
          <div className="rf-drawer">
            <NodeDrawer run={run} node={node} parents={parentsOf(run, node.id)} bot={bot} text={detail!.handoffs[node.id]} nowS={nowS} onClose={() => setOpen(null)} />
          </div>
        )}
      </div>
      {/* the blobs in the empty room under a short plan (Settings › General › Blobs in Plans); not in the full view */}
      {!max && run && s.ui.look.blobs && <PanelBlobs run={run} />}
    </div>
  );
}
