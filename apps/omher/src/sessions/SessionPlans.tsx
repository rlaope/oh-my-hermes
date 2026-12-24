// Session right panel: 7 tabs (Details / Terminal / Worktrees / Diff / PR / Files / Plans) and panel maximize.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import type { AgentRun, AgentRunSummary, CliAgent, RunDetail, RunNode } from "../lib/runs";
import { countsOf, sortRuns } from "../lib/runs";
import { getStore, lostWithSocket, normalizeSessionTab, subagentEnded, useBridgeOpen, useStore, type Chat, type SubagentRow } from "../state/store";
import { CloseIcon, IconButton, Spinner } from "../ui";
import { useNow } from "../elsewhere/useNow";
import { useNarrow } from "../app/narrow";
import { putPlanDraft } from "../app/drafts";
import { FilesTab } from "../files/FilesTab";
import { PullRequestTab } from "../elsewhere/PullRequestTab";
import { isMac } from "../app/shortcuts";
import { t } from "../i18n";
import {
  DiffTab,
  onPanelRowDoubleClick,
  onPanelRowPointerDown,
  PanelMaxButton,
  TAB_ICON,
  TABS,
  TerminalTab,
  usePanelRowSweep,
  usePanelTabStrip,
  WorktreesTab,
  type PanelSessionSource,
  type PanelTab,
} from "../elsewhere/PanelTabs";
import { markTabPicked } from "../chat/parts/PanelButton";
import { parentsOf } from "../runs/parentsOf";
import { runName } from "../runs/format";
import { RunGraph } from "../runs/RunGraph";
import { NodeDrawer } from "../runs/NodeDrawer";
import { PlanHeader } from "../runs/PlanHeader";
import { PanelBlobs } from "../runs/PanelBlobs";
import { isLive, LIVE_POLL_MS } from "../runs/live";
import { SubagentLine, waitingSubs } from "../chat/activity/Subagents";
import { getSessions, useSessions } from "./sessions";
import { phonePage, useServerMode } from "../app/remote";
import type { SessionRec } from "./agents";
import { termDraftKey } from "./termConv";
import { folderName, splitPaneName, termMarkAgent } from "./agents";
import { TermRowMark, fgName } from "./TermRowMark";
import { focusSplitPane } from "./SplitView";
import { groupOf, sessionOf, useSplit } from "./splitState";
import { paneRects } from "../terminal/layout";
import { pickTitle } from "./titles";
import { paneHarness } from "./paneHarness";
import { SessionDetails } from "./SessionDetails";
import { termActs } from "./termActivity";
import "../elsewhere/elsewhere.css";
import "../runs/runs.css";

const SESSION_TABS = TABS.filter(
  (tab) => tab.id === "details" || tab.id === "terminal" || tab.id === "worktrees" || tab.id === "diff" || tab.id === "pr" || tab.id === "files" || tab.id === "runs",
);

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setW(el.clientWidth);
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

function ChevronSvg({ up }: { up: boolean }) {
  return (
    <svg width="10" height="10" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={up ? "M3 7.5 6 4.5 9 7.5" : "M3 4.5 6 7.5 9 4.5"} />
    </svg>
  );
}

function ExpandSvg() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M10 2.5h3.5V6M6 13.5H2.5V10M13.5 2.5 9.2 6.8M2.5 13.5l4.3-4.3" />
    </svg>
  );
}

function RefreshSvg() {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M13.5 8a5.5 5.5 0 1 1-1.4-3.7M13.5 2.5v2.6h-2.6" />
    </svg>
  );
}

/** Returns true when this session has an OMH (`omh` / `hermes`) terminal link. */
export function isOmhSession(rec: Pick<SessionRec, "agent" | "fgAgent" | "linkId">): boolean {
  if (!rec.linkId) return false;
  const h = paneHarness({ agent: rec.agent, fgAgent: rec.fgAgent });
  return rec.agent === "omh" || h.cli === "omh" || h.cli === "hermes";
}

/** The Plans graph's run id of a session: `<agent>:<its agent session id>`, for the agents whose records omher
 *  reads (rule 16); for a Shell row, the CLI in its front and the conversation the shell named (paneHarness). */
export function sessionRunId(rec: Pick<SessionRec, "agent" | "agentSession" | "fgAgent" | "fgSession">): string | null {
  return paneHarness(rec).runId;
}

/** The subagents a session's chat has seen, newest fan-out last. */
export function chatSubagents(chat: Chat | undefined): SubagentRow[] {
  if (!chat) return [];
  return chat.items.flatMap((i) => (i.kind === "activity" ? (i.turn.fanouts ?? []).flatMap((f) => f.subs) : []));
}

/** How many of a session's subagents are at work now (the header button's live dot). */
export const workingSubagents = (chat: Chat | undefined) => chatSubagents(chat).filter((s) => !subagentEnded(s)).length;

type RunReader = Pick<ReturnType<typeof getStore>["actions"], "runsGet" | "runsCli">;
type OmhRunReader = Pick<ReturnType<typeof getStore>["actions"], "runsSessionList" | "runsSessionGet">;

/** A session's run: read by its own id (`runs.get`; a CLI run needs no bot), so a resumed conversation older than any
 *  list window keeps its subagents; only when that read fails, looked up in its folder's list (`runs.cli`, from
 *  `since`) and read from there. Null when neither has it. */
export async function readSessionRun(
  a: RunReader,
  runId: string,
  agent: CliAgent,
  cwd: string,
  since?: number,
): Promise<{ id: string; summary: AgentRunSummary; detail: RunDetail } | null> {
  try {
    const detail = await a.runsGet("", runId);
    const { nodes, ...run } = detail.run;
    return { id: runId, summary: { ...run, counts: countsOf({ nodes }) }, detail };
  } catch {
    const r = await a.runsCli({ agent, cwd, ...(since !== undefined ? { since } : {}) });
    const summary = r.runs.find((x) => x.id === runId);
    if (!summary) return null;
    return { id: runId, summary, detail: await a.runsGet("", runId) };
  }
}

/** Loads OMH terminal (`linkId`) DAG/delegation runs and reads details for the selected run. */
export async function readOmhSessionRun(
  a: OmhRunReader,
  linkId: string,
  preferredRunId?: string | null,
): Promise<{ runs: AgentRunSummary[]; selected: AgentRunSummary | null; detail: RunDetail | null }> {
  const listRes = await a.runsSessionList(linkId);
  const runs = sortRuns(listRes.runs ?? []);
  const selected =
    (preferredRunId ? runs.find((r) => r.id === preferredRunId || runName(r.id) === preferredRunId) : undefined) ??
    runs[0] ??
    null;
  if (!selected) return { runs, selected: null, detail: null };
  try {
    const detail = await a.runsSessionGet(linkId, selected.id);
    return { runs, selected, detail };
  } catch (e) {
    if (lostWithSocket(e)) throw e;
    return { runs, selected, detail: null };
  }
}

/** Collects and sorts OmO session DAG/standalone runs, falling back to `runsGet` when outside `since`. */
export async function readOmoSessionRuns(
  a: RunReader,
  sessionId: string,
  cwd: string,
  since?: number,
  preferredRunId?: string | null,
): Promise<{ runs: AgentRunSummary[]; selected: AgentRunSummary | null; detail: RunDetail | null }> {
  const runId = `omo:${sessionId}`;
  const res = await a.runsCli({ agent: "omo", cwd, ...(since !== undefined ? { since } : {}) });
  const runs = sortRuns(
    (res.runs ?? []).filter((r) => r.owner?.id === sessionId || r.id === runId || r.id.startsWith(`${runId}/`)),
  );
  if (runs.length === 0) {
    try {
      const detail = await a.runsGet("", runId);
      const { nodes, ...run } = detail.run;
      const summary: AgentRunSummary = { ...run, counts: countsOf({ nodes }) };
      return { runs: [summary], selected: summary, detail };
    } catch (e) {
      if (lostWithSocket(e)) throw e;
      return { runs: [], selected: null, detail: null };
    }
  }
  const selected =
    (preferredRunId ? runs.find((r) => r.id === preferredRunId || runName(r.id) === preferredRunId) : undefined) ??
    runs[0] ??
    null;
  if (!selected) return { runs, selected: null, detail: null };
  try {
    const detail = await a.runsGet("", selected.id);
    return { runs, selected, detail };
  } catch (e) {
    if (lostWithSocket(e)) throw e;
    return { runs, selected, detail: null };
  }
}

export interface SessionRunsState {
  runs: AgentRunSummary[];
  selected: AgentRunSummary | null;
  detail: RunDetail | null;
  planRun: AgentRun | null;
  working: number;
  error: string | null;
}

const EMPTY_RUNS_STATE: SessionRunsState = { runs: [], selected: null, detail: null, planRun: null, working: 0, error: null };
interface RunEntry {
  scope: string;
  state: SessionRunsState;
  pending?: Promise<void>;
}
const sessionRunsMap = new Map<string, RunEntry>();
const sessionRunListeners = new Map<string, Set<() => void>>();

function subscribeRuns(id: string, fn: () => void) {
  const listeners = sessionRunListeners.get(id) ?? new Set();
  sessionRunListeners.set(id, listeners);
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
    if (!listeners.size) {
      sessionRunListeners.delete(id);
      // A replacement view can take over this same row in the same commit.
      queueMicrotask(() => {
        if (!sessionRunListeners.has(id)) sessionRunsMap.delete(id);
      });
    }
  };
}

function runScope(rec: SessionRec, cwd: string, preferred: string | null) {
  return JSON.stringify([rec.id, rec.linkId, rec.startedAt, rec.agent, rec.agentSession, rec.fgAgent, rec.fgSession, cwd, preferred]);
}

const isDocHidden = () => typeof document !== "undefined" && document.visibilityState === "hidden";

const activeNodeCount = (runs: AgentRunSummary[], detail: RunDetail | null, selected: AgentRunSummary | null) => {
  const liveSum = runs.reduce((n, r) => n + (isLive(r) ? r.counts.running : 0), 0);
  if (liveSum > 0) return liveSum;
  if (detail?.run && selected && isLive(selected)) {
    return detail.run.nodes.filter((n) => n.state === "running").length;
  }
  return 0;
};

/** Deduplicates one refresh of session runs (OMH DAG/delegation or CLI subagent runs) and notifies subscribers. */
export function refreshSessionRuns(
  rec: SessionRec,
  preferredRunId: string | null = null,
): Promise<void> {
  const omh = isOmhSession(rec);
  const h = paneHarness(rec);
  if (!omh && (!h.runId || !h.runAgent)) {
    if (sessionRunsMap.delete(rec.id)) sessionRunListeners.get(rec.id)?.forEach((fn) => fn());
    return Promise.resolve();
  }
  const cwd = h.inShell ? (termActs.get(rec.id).cwd ?? rec.cwd) : rec.cwd;
  const scope = runScope(rec, cwd, preferredRunId);
  const old = sessionRunsMap.get(rec.id);
  const entry: RunEntry = old?.scope === scope ? old : { scope, state: EMPTY_RUNS_STATE };
  if (entry.pending) return entry.pending;
  sessionRunsMap.set(rec.id, entry);
  const publish = (next: SessionRunsState) => {
    if (sessionRunsMap.get(rec.id) !== entry) return;
    entry.state = next;
    sessionRunListeners.get(rec.id)?.forEach((fn) => fn());
  };
  const a = getStore().actions;
  const since = h.inShell ? undefined : Math.floor(rec.startedAt / 1000) - 60;

  const task = (async () => {
    try {
      if (omh && rec.linkId) {
        const got = await readOmhSessionRun(a, rec.linkId, preferredRunId);
        const planRun = got.detail?.run ?? null;
        publish({
          runs: got.runs,
          selected: got.selected,
          detail: got.detail,
          planRun,
          working: activeNodeCount(got.runs, got.detail, got.selected),
          error: null,
        });
      } else if (h.runAgent === "omo" && h.session) {
        const got = await readOmoSessionRuns(a, h.session, cwd, since, preferredRunId);
        const planRun = got.detail?.run ?? null;
        publish({
          runs: got.runs,
          selected: got.selected,
          detail: got.detail,
          planRun,
          working: activeNodeCount(got.runs, got.detail, got.selected),
          error: null,
        });
      } else if (h.runId && h.runAgent) {
        const got = await readSessionRun(a, h.runId, h.runAgent, cwd, since);
        if (!got) {
          publish(EMPTY_RUNS_STATE);
          return;
        }
        const runs = [got.summary];
        publish({
          runs,
          selected: got.summary,
          detail: got.detail,
          planRun: got.detail.run,
          working: activeNodeCount(runs, got.detail, got.summary),
          error: null,
        });
      }
    } catch (e) {
      if (!lostWithSocket(e)) {
        const prev = entry.state;
        publish({ ...prev, error: String((e as { message?: string })?.message ?? e) });
      }
    }
  })().finally(() => {
    entry.pending = undefined;
  });
  entry.pending = task;
  return task;
}

/** Shared live session-run hook used by the header badge (`PanelToggle`), `TermChat` card, and right panel. */
export function useSessionRuns(rec: SessionRec | null, chatWorking = 0, moved = "", enabled = true): SessionRunsState & { reload: () => void } {
  const open = useBridgeOpen();
  const store = getStore();
  const preferredRunId = useSyncExternalStore(
    store.subscribeView,
    () => store.getState().ui.runId,
    () => store.getState().ui.runId,
  );
  const h = rec ? paneHarness(rec) : null;
  const trackable = enabled && !!rec && (isOmhSession(rec) || !!(h?.runId && h?.runAgent));
  const id = trackable ? rec.id : null;
  const shell = h?.inShell ? id : null;
  const liveCwd = useSyncExternalStore(
    useCallback((fn) => shell ? termActs.subscribe(shell, fn) : () => {}, [shell]),
    () => shell ? termActs.get(shell).cwd : undefined,
    () => shell ? termActs.get(shell).cwd : undefined,
  );
  const cwd = liveCwd ?? rec?.cwd ?? "";
  const scope = trackable ? runScope(rec, cwd, preferredRunId) : null;
  const read = () => {
    const current = id ? sessionRunsMap.get(id) : undefined;
    return current && current.scope === scope ? current.state : EMPTY_RUNS_STATE;
  };
  const snap = useSyncExternalStore(
    useCallback((fn) => id ? subscribeRuns(id, fn) : () => {}, [id]),
    read, read,
  );
  const [n, setN] = useState(0);

  useEffect(() => {
    if (!rec || !open || !trackable) return;
    void refreshSessionRuns(rec, preferredRunId);
  }, [scope, open, moved, n]);

  const live = trackable && (snap.runs.some(isLive) || chatWorking > 0 || (!!rec && rec.status === "running" && !rec.paused));
  useEffect(() => {
    if (!rec || !open || !live) return;
    const timer = setInterval(() => {
      if (!isDocHidden()) void refreshSessionRuns(rec, preferredRunId);
    }, LIVE_POLL_MS);
    return () => clearInterval(timer);
  }, [scope, open, live]);

  const totalWorking = snap.working > 0 ? snap.working : chatWorking;
  return {
    ...snap,
    working: totalWorking,
    reload: () => setN((x) => x + 1),
  };
}

/** The graph, measured once it is on screen (it mounts when the agent's record is found). */
function SessionGraph({ run, handoffs, nowS, max, onRequest }: { run: AgentRun; onRequest: (text: string) => boolean; handoffs?: Record<string, string>; nowS: number; max?: boolean }) {
  const [open, setOpen] = useState<string | null>(null);
  const [ref, width] = useWidth<HTMLDivElement>();
  const drawer = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open) drawer.current?.scrollIntoView({ block: "nearest" });
  }, [open]);
  const node: RunNode | null = run.nodes.find((x) => x.id === open) ?? null;
  return (
    <div className="rn-gwrap" ref={ref} data-narrow={max && width > 0 && width <= 720 ? "" : undefined}>
      {!width ? (
        <div className="pn-empty">
          <Spinner size={12} label={t("pn.loading")} />
        </div>
      ) : (
        <RunGraph
          run={run}
          mode={max ? "full" : "panel"}
          width={width}
          open={open}
          onOpen={setOpen}
          nowS={nowS}
          detail={
            !max &&
            node && (
              <div ref={drawer}>
                <NodeDrawer run={run} onRequest={onRequest} node={node} parents={parentsOf(run, node.id)} text={handoffs?.[node.id]} nowS={nowS} onClose={() => setOpen(null)} />
              </div>
            )
          }
        />
      )}
      {max && node && (
        <div className="rf-drawer">
          <NodeDrawer run={run} onRequest={onRequest} node={node} parents={parentsOf(run, node.id)} text={handoffs?.[node.id]} nowS={nowS} onClose={() => setOpen(null)} />
        </div>
      )}
    </div>
  );
}

export function SessionPlans({ rec, chat, onClose }: { rec: SessionRec; chat: Chat | undefined; onClose: () => void }) {
  const s = useStore();
  const narrow = useNarrow();
  const rawTab: PanelTab = normalizeSessionTab(s.ui.sessionPanelTab);
  const tab: PanelTab = !narrow && (rawTab === "files" || rawTab === "pr") ? "runs" : rawTab;
  const visibleSessionTabs = SESSION_TABS.filter((tb) => narrow || (tb.id !== "files" && tb.id !== "pr"));
  const [diffPath, setDiffPath] = useState<string | null>(null);
  const [listOpen, setListOpen] = useState(false);
  useEffect(() => {
    setDiffPath(null);
    setListOpen(false);
  }, [rec.id]);

  const row = useRef<HTMLDivElement>(null);
  usePanelRowSweep(() => row.current, s.ui.panelMax);
  const tabRow = usePanelTabStrip(tab, narrow);

  const subs = chatSubagents(chat);
  const waiting = waitingSubs(chat?.items);
  const chatWorking = subs.filter((x) => !subagentEnded(x)).length;
  const moved = subs.map((x) => `${x.id}:${x.state}`).join(",");
  const { runs, selected, detail, reload } = useSessionRuns(rec, chatWorking, moved);

  const nowMs = useNow(chatWorking > 0 || runs.some(isLive) || selected?.state === "running", 250);
  const nowS = nowMs / 1000;
  const h = paneHarness(rec);
  const omh = isOmhSession(rec);
  const cwd = h.inShell ? (termActs.get(rec.id).cwd ?? rec.cwd) : rec.cwd;
  const name = pickTitle(rec, folderName(rec.cwd)).title;
  const sessionSource: PanelSessionSource = {
    id: rec.id,
    draftKey: termDraftKey(rec),
    label: name,
    cwd,
    linkId: omh ? rec.linkId : undefined,
    running: rec.status === "running" && !rec.paused,
  };

  const head = (
    <div ref={row} className="details-h pn-tabs" onPointerDown={onPanelRowPointerDown} onDoubleClick={onPanelRowDoubleClick} data-testid="panel-tabs">
      <div className="pn-tab-list" role="tablist" aria-label={t("pn.panel")} {...tabRow}>
        {visibleSessionTabs.map((tb) => (
          <button
            key={tb.id}
            type="button"
            role="tab"
            aria-selected={tab === tb.id}
            title={tb.label}
            className={`pn-tab${tab === tb.id ? " on" : ""}`}
            onClick={() => {
              markTabPicked();
              s.setPanelTab(tb.id);
            }}
            data-testid={`panel-tab-${tb.id}`}
          >
            {TAB_ICON[tb.id]}
            <span>{tb.label}</span>
          </button>
        ))}
      </div>
      <PanelMaxButton />
      <IconButton label={t("pn.close")} onClick={onClose}>
        <CloseIcon />
      </IconButton>
    </div>
  );

  if (tab !== "runs") {
    const openDiff = (p: string) => {
      setDiffPath(p);
      s.setPanelTab("diff");
    };
    return (
      <div className={`details-in ew-panel${tab === "details" ? "" : " pn-wide"}`} data-testid="details-panel" data-tab={tab}>
        {head}
        <div className="pn-scroll">
          {tab === "details" && (
            <div className="pn-body" data-testid="panel-details">
              <SplitMap rec={rec} />
              <SessionDetails rec={rec} />
            </div>
          )}
          {tab === "terminal" && <TerminalTab session={sessionSource} />}
          {tab === "worktrees" && <WorktreesTab key={JSON.stringify([rec.id, cwd])} session={sessionSource} onOpenDiff={openDiff} />}
          {tab === "diff" && <DiffTab session={sessionSource} path={diffPath} onPick={setDiffPath} />}
          {narrow && tab === "pr" && <PullRequestTab cwd={cwd} sessionId={rec.id} path={diffPath} />}
          {narrow && tab === "files" && <FilesTab cwd={cwd} sessionId={rec.id} />}
        </div>
      </div>
    );
  }

  const keepSummaryTitle =
    omh ||
    selected?.kind === "dag" ||
    (selected?.agent === "omo" && !!selected.title && selected.title !== "OmO session");
  const activeSummary = selected ? (keepSummaryTitle ? selected : { ...selected, title: name }) : null;
  const keepRunTitle =
    omh ||
    detail?.run.kind === "dag" ||
    (detail?.run.agent === "omo" && !!detail.run.title && detail.run.title !== "OmO session");
  const activeRun: AgentRun | undefined = detail?.run ? (keepRunTitle ? detail.run : { ...detail.run, title: name }) : undefined;
  const max = s.ui.panelMax;
  const fullKey = isMac() ? "⌘⇧G" : "Ctrl+Shift+G";
  const fullLabel = `${max ? t("panel.restore") : t("graph.full")} ${fullKey}`;
  const multiRun = omh || runs.length > 1;
  const lists = multiRun && (!activeSummary || listOpen);
  const draftRequest = (text: string) => {
    const ui = getStore().getState().ui;
    const target = getSessions().getState().list.find(r => r.id === rec.id);
    if (!activeRun || ui.view !== "session" || ui.session !== rec.id || !target ||
        target.linkId !== rec.linkId || termDraftKey(target) !== sessionSource.draftKey) return false;
    return putPlanDraft(sessionSource.draftKey, activeRun.id, text) !== null;
  };

  return (
    <div className="details-in ew-panel pn-wide" data-testid="details-panel" data-tab="runs">
      {head}
      <div className="pn-scroll">
        <div className="pn-body rn" data-testid="panel-runs" data-session={rec.id} data-list={lists ? "open" : "closed"}>
          <SplitMap rec={rec} />
          <SessionDetails rec={rec} />
          <div className="pn-sec">
            <span className="pn-of">{t("plans.session")}</span>
            {multiRun && runs.length > 1 && (
              <button type="button" className="rn-toggle" data-testid="run-list-toggle" aria-expanded={listOpen} onClick={() => setListOpen((v) => !v)}>
                {t("plans.all", { n: runs.length })}
                <ChevronSvg up={listOpen} />
              </button>
            )}
            {(omh || h.runAgent === "omo") && (
              <button type="button" className="pn-ref" onClick={reload} aria-label={t("plans.refresh")} title={t("plans.refresh")}>
                <RefreshSvg />
              </button>
            )}
          </div>
          {lists && (
            <ul className="rn-list" data-testid="run-list">
              {runs.map((r) => {
                const on = r.id === activeSummary?.id;
                const rowLive = isLive(r);
                return (
                  <li key={r.id}>
                    <button
                      type="button"
                      className={`rn-row${on ? " on" : ""}${r.stale ? " stale" : ""}`}
                      data-testid="run-row"
                      data-state={r.state}
                      aria-current={on ? "true" : undefined}
                      onClick={() => {
                        s.openRun(r.id);
                        setListOpen(false);
                      }}
                    >
                      <i className={rowLive ? "rn-live" : `rn-dot ${r.stale ? "stale" : r.state}`} aria-label={r.state} />
                      <span className="rn-title" data-testid="run-row-text">
                        {r.title || r.goal}
                      </span>
                      <span className="rn-n">
                        {r.counts.done}/{r.counts.nodes}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          {activeSummary && activeRun ? (
            <div className={`rn-run${max ? " max" : ""}`} data-testid="run-graph-box" data-run={activeSummary.id} data-state={activeSummary.state}>
              <PlanHeader
                summary={activeSummary}
                onRequest={draftRequest}
                run={activeRun}
                model={rec.model ?? ""}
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
                    <ExpandSvg />
                  </button>
                }
              />
              <SessionGraph run={activeRun} onRequest={draftRequest} handoffs={detail?.handoffs} nowS={nowS} max={max} />
              {!max && s.ui.look.blobs && <PanelBlobs run={activeRun} />}
            </div>
          ) : subs.length ? (
            // the agent has not written its record yet (or keeps none omher reads): the chat's own rows
            <div className="sa-rows ss-plans-rows" data-testid="session-plans-rows">
              {subs.map((x) => (
                <SubagentLine key={x.id} sub={x} now={nowMs} live={!!chat?.turn || !subagentEnded(x)} waiting={waiting.has(x.id)} />
              ))}
            </div>
          ) : (
            <div className="pn-empty rn-empty" data-testid="plans-empty">
              <div>
                {h.inShell && h.cli
                  ? h.runAgent || omh
                    ? t("plans.harnessNone", { name: fgName(h.cli) })
                    : t("plans.harnessUnread", { name: fgName(h.cli) })
                  : t("plans.sessionNone")}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/** The split the session is in, drawn small: a box per pane in the layout's proportions (CLI mark and title), the
 *  focused one filled; a click focuses that pane. Nothing when the session is not in a split. */
function SplitMap({ rec }: { rec: SessionRec }) {
  const sp = useSplit();
  const ss = useSessions();
  const g = groupOf(sp.groups, rec.id);
  if (!g) return null;
  const rects = [...paneRects(g.layout)];
  return (
    <>
      <div className="pn-sec">{t("split.map")}</div>
      <div className="ss-map" data-testid="split-map" data-panes={rects.length}>
        {rects.map(([n, r]) => {
          const id = sessionOf(n);
          const row = ss.list.find((x) => x.id === id);
          if (!row) return null;
          const name = splitPaneName(row, ss.agents);
          const on = id === rec.id;
          return (
            <button
              key={id}
              type="button"
              className={`ss-map-box${on ? " on" : ""}`}
              style={{ left: `${r.x * 100}%`, top: `${r.y * 100}%`, width: `${r.w * 100}%`, height: `${r.h * 100}%` }}
              aria-pressed={on}
              aria-label={t("split.mapFocus", { name })}
              title={name}
              data-testid="split-map-box"
              data-session={id}
              data-focused={on ? "true" : "false"}
              onClick={() => focusSplitPane(id)}
            >
              <span className="ss-map-in">
                <TermRowMark agent={termMarkAgent(row)} size={12} />
                <span className="ss-map-name">{name}</span>
              </span>
            </button>
          );
        })}
      </div>
    </>
  );
}

/** The panel for the session on screen, or nothing. */
export function SessionPanel({ onClose }: { onClose: () => void }) {
  const s = useStore();
  const ss = useSessions();
  // on a server (rule 47) a session of this computer has no Plans: the server cannot read its agent's records here
  const remote = useServerMode().mode === "remote";
  const rec = ss.list.find((r) => r.id === s.ui.session) ?? null;
  if (!rec || (remote && !phonePage())) return null;
  const key = getSessions().chatKey(rec.id);
  return <SessionPlans key={rec.id} rec={rec} chat={key ? s.chats[key] : undefined} onClose={onClose} />;
}
