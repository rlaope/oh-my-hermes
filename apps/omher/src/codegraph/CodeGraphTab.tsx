// Interactive Code Graph tab for omher (rule 133): visualises static local file/symbol
// import dependencies (`omh_codegraph_view/v1`), reverse-import affected tests, working-tree
// changes, and git co-change coupling. Read-only; chat actions only fill the composer draft.
import { useCallback, useEffect, useMemo, useState, type RefObject } from "react";
import type { Bot, CodeGraphNode, CodeGraphResult } from "../lib/protocol";
import { getStore, useBridgeOpen, useStore } from "../state/store";
import { isLive, useBotRuns } from "../runs/live";
import { appendTextToDraft } from "../app/drafts";
import { useWidth } from "../lib/useWidth";
import { useServerMode } from "../app/remote";
import { threadKey } from "../threads/types";
import { Spinner } from "../ui";
import { t } from "../i18n";
import {
  computeImpactCone,
  filterCodeGraphNodes,
  formatAddToChatSnippet,
  formatAskAboutSnippet,
  layoutCodeGraph,
  pickInitialNode,
  type CodeGraphFilter,
} from "./layoutCodeGraph";
import { CodeGraphCanvas } from "./CodeGraphCanvas";
import { CodeGraphInspector } from "./CodeGraphInspector";
import "./codegraph.css";

export interface CodeGraphTabProps {
  bot?: Bot;
  cwd?: string;
  draftKey?: string;
  onOpenDiff?: (path: string) => void;
}

const RAIL_TONES = [
  "var(--accent)",
  "var(--link)",
  "var(--ok)",
  "var(--a1)",
  "var(--warn)",
  "var(--a3)",
];

function focusComposer() {
  const input = document.querySelector<HTMLTextAreaElement>('[data-testid="composer"]');
  input?.focus();
}

/** True when a repo lives on a WSL Windows-host mount (`/mnt/<drive>/...`), where 9p metadata I/O is slow. */
export function isWslWindowsMount(repoRoot: string | null | undefined): boolean {
  return Boolean(repoRoot && /^\/mnt\/[a-z](?:\/|$)/i.test(repoRoot.trim()));
}

export function CodeGraphTab({ bot, cwd, draftKey, onOpenDiff }: CodeGraphTabProps) {
  const s = useStore();
  const online = useBridgeOpen();
  const serverMode = useServerMode();
  const remote = serverMode.mode === "remote";
  const wsl = serverMode.mode === "wsl";
  const [hostRef, width] = useWidth();
  const wide = width >= 760 || s.ui.panelMax;

  const [data, setData] = useState<CodeGraphResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<CodeGraphFilter>("all");
  const [selectedGroup, setSelectedGroup] = useState<string | null>(null);
  const [railOpen, setRailOpen] = useState(true);
  const [query, setQuery] = useState("");
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [traceMode, setTraceMode] = useState(false);
  const [focusReq, setFocusReq] = useState<{ path: string; seq: number } | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);
  const { runs: botRuns } = useBotRuns(bot?.name ?? "");
  const activeRun = useMemo(() => {
    const list = botRuns ?? [];
    return list.find(isLive) ?? list[0] ?? null;
  }, [botRuns]);

  const target = useMemo(
    () => (cwd ? { cwd } : bot ? { bot: bot.name } : null),
    [bot?.name, cwd],
  );
  const targetKey = cwd ? `cwd:${cwd}` : bot ? `bot:${bot.name}` : "";

  const resolvedDraftKey = useMemo(() => {
    if (draftKey) return draftKey;
    if (!bot) return "";
    return s.ui.thread ? threadKey(bot.name, s.ui.thread) : bot.name;
  }, [draftKey, bot, s.ui.thread]);

  // Files touched by diffs in this bot's currently loaded chat activity (live highlight on map!)
  const activePaths = useMemo(() => {
    const out = new Set<string>();
    if (!bot) return out;
    const chat = s.chats[resolvedDraftKey] ?? s.chats[bot.name];
    for (const it of chat?.items ?? []) {
      if (it.kind !== "activity") continue;
      for (const st of it.turn.steps) {
        for (const d of st.diff ?? []) {
          if (d.path) out.add(d.path.replace(/^\.\//, ""));
        }
      }
    }
    return out;
  }, [bot, s.chats, resolvedDraftKey]);

  const loadGraph = useCallback(
    async (force: boolean) => {
      if (!online || !target || remote || bot?.host) return;
      setLoading(true);
      setError(null);
      try {
        const res = await getStore().actions.filesCodegraph({
          ...target,
          max_nodes: 560,
          include_cochange: true,
          force,
        });
        setData(res);
        setSelectedPath((prev) => {
          if (prev && res.nodes.some((n) => n.path === prev)) return prev;
          return pickInitialNode(res.nodes);
        });
      } catch (e) {
        setError(e instanceof Error && e.message ? e.message : t("cg.errorGeneric"));
      } finally {
        setLoading(false);
      }
    },
    [online, target, remote, bot?.host],
  );

  useEffect(() => {
    setData(null);
    setSelectedPath(null);
    setSelectedGroup(null);
    setTraceMode(false);
    setFilter("all");
    void loadGraph(false);
  }, [targetKey, reloadSeq]); // eslint-disable-line react-hooks/exhaustive-deps

  const layout = useMemo(
    () => (data ? layoutCodeGraph(data.nodes, data.edges) : layoutCodeGraph([], [])),
    [data],
  );

  const selectedNode = useMemo(
    () => (data && selectedPath ? data.nodes.find((n) => n.path === selectedPath) ?? null : null),
    [data, selectedPath],
  );

  const traceCone = useMemo(() => {
    if (!traceMode || !selectedPath || !data) return null;
    return computeImpactCone(selectedPath, data.nodes, data.edges);
  }, [traceMode, selectedPath, data]);

  const visiblePaths = useMemo(() => {
    if (!data) return new Set<string>();
    return filterCodeGraphNodes(data, { filter, group: selectedGroup, query, traceCone });
  }, [data, filter, selectedGroup, query, traceCone]);

  const selectAndCenter = useCallback((path: string) => {
    setSelectedPath(path);
    setFocusReq((prev) => ({ path, seq: (prev?.seq ?? 0) + 1 }));
  }, []);

  const handleAddToChat = useCallback(
    (node: CodeGraphNode): boolean => {
      if (!resolvedDraftKey) return false;
      const ok = appendTextToDraft(resolvedDraftKey, formatAddToChatSnippet(node)) !== null;
      if (ok && s.ui.panelMax) s.setPanelMax(false);
      if (ok) focusComposer();
      return ok;
    },
    [resolvedDraftKey, s],
  );

  const handleAskAbout = useCallback(
    (node: CodeGraphNode): boolean => {
      if (!resolvedDraftKey) return false;
      const ok = appendTextToDraft(resolvedDraftKey, formatAskAboutSnippet(node)) !== null;
      if (ok && s.ui.panelMax) s.setPanelMax(false);
      if (ok) focusComposer();
      return ok;
    },
    [resolvedDraftKey, s],
  );

  const handleOpenFile = useCallback(
    (path: string) => {
      if (onOpenDiff) onOpenDiff(path);
    },
    [onOpenDiff],
  );

  const groupIndexMap = useMemo(() => {
    const map = new Map<string, number>();
    layout.clusters.forEach((c) => map.set(c.name, c.groupIndex));
    return map;
  }, [layout.clusters]);

  if (remote || bot?.host) {
    return (
      <div className="cg-root cg-empty-wrap" ref={hostRef as RefObject<HTMLDivElement | null>} data-testid="panel-codegraph">
        <div className="cg-empty">{t("cg.localOnly")}</div>
      </div>
    );
  }

  if (!target) {
    return (
      <div className="cg-root cg-empty-wrap" ref={hostRef as RefObject<HTMLDivElement | null>} data-testid="panel-codegraph">
        <div className="cg-empty">{t("cg.noWorkspace")}</div>
      </div>
    );
  }

  return (
    <div ref={hostRef as RefObject<HTMLDivElement | null>} className={`cg-root${wide ? " wide" : " compact"}`} data-testid="panel-codegraph">
      {/* Slim top toolbar */}
      <div className="cg-toolbar" data-testid="cg-toolbar">
        {wide && (
          <button
            type="button"
            className={`cg-icon-btn${railOpen ? " on" : ""}`}
            onClick={() => setRailOpen((v) => !v)}
            title={t("cg.toggleRail")}
            aria-label={t("cg.toggleRail")}
            aria-pressed={railOpen}
            data-testid="cg-toggle-rail"
          >
            ☰
          </button>
        )}

        <div className="cg-segs" role="group" aria-label={t("cg.filterAria")}>
          <button
            type="button"
            className={`cg-seg${filter === "all" && !traceMode ? " on" : ""}`}
            onClick={() => {
              setFilter("all");
              setTraceMode(false);
            }}
            data-testid="cg-filter-all"
          >
            {t("cg.filterAll")}
          </button>
          <button
            type="button"
            className={`cg-seg${filter === "changed" ? " on" : ""}`}
            onClick={() => {
              setFilter("changed");
              setTraceMode(false);
            }}
            data-testid="cg-filter-changed"
          >
            {t("cg.filterChanged")}
            {(data?.stats.changed_count ?? 0) > 0 && (
              <span className="cg-seg-n">{data?.stats.changed_count}</span>
            )}
          </button>
          <button
            type="button"
            className={`cg-seg${filter === "tests" ? " on" : ""}`}
            onClick={() => {
              setFilter("tests");
              setTraceMode(false);
            }}
            data-testid="cg-filter-tests"
          >
            {t("cg.filterTests")}
          </button>
        </div>

        <input
          type="search"
          className="cg-search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t("cg.searchPh")}
          aria-label={t("cg.searchPh")}
          data-testid="cg-search"
        />

        {selectedGroup && (
          <button
            type="button"
            className="cg-chip-clear subtle"
            onClick={() => setSelectedGroup(null)}
            data-testid="cg-clear-group"
          >
            {selectedGroup} ×
          </button>
        )}

        {traceMode && selectedNode && (
          <button
            type="button"
            className="cg-chip-clear"
            onClick={() => setTraceMode(false)}
            data-testid="cg-clear-trace"
          >
            {t("cg.tracing", { name: selectedNode.name })} ×
          </button>
        )}

        {bot && activeRun && (
          <button
            type="button"
            className={`cg-dag-pill${isLive(activeRun) ? " live" : ""}`}
            onClick={() => {
              if (s.ui.panelMax) s.setPanelMax(false);
              s.openRun(activeRun.id);
            }}
            title={activeRun.title || activeRun.goal}
            data-testid="cg-dag-pill"
          >
            <i className="cg-dag-dot" aria-hidden="true" />
            <span>
              {t("cg.dagPill", {
                done: activeRun.counts.done,
                total: activeRun.counts.nodes,
              })}
            </span>
          </button>
        )}

        <button
          type="button"
          className="cg-refresh"
          onClick={() => void loadGraph(true)}
          disabled={loading}
          title={t("cg.refresh")}
          aria-label={t("cg.refresh")}
          data-testid="cg-refresh"
        >
          ↻
        </button>
      </div>

      {/* Main workspace body */}
      {loading && !data ? (
        <div className="cg-empty-wrap">
          <div className="cg-loading" role="status">
            <Spinner />
            <span>{t("cg.loading")}</span>
          </div>
        </div>
      ) : error && !data ? (
        <div className="cg-empty-wrap">
          <div className="cg-err" role="alert">
            <span>{error}</span>
            <button type="button" className="cg-btn" onClick={() => setReloadSeq((n) => n + 1)}>
              {t("files.retry")}
            </button>
          </div>
        </div>
      ) : data && data.nodes.length === 0 ? (
        <div className="cg-empty-wrap">
          <div className="cg-empty">{t("cg.empty")}</div>
        </div>
      ) : data ? (
        <div className="cg-body">
          {/* Collapsible Left Modules Rail (wide / maximised view) */}
          {wide && railOpen && (
            <aside className="cg-rail" data-testid="cg-groups-rail" aria-label={t("cg.groupsAria")}>
              <div className="cg-rail-head">
                <span>{t("cg.groupsTitle")}</span>
                <span className="cg-rail-count">
                  {t("cg.filesCount", { n: data.stats.total_files.toLocaleString() })}
                </span>
              </div>
              <div className="cg-rail-list">
                <button
                  type="button"
                  className={`cg-group-row${selectedGroup === null ? " on" : ""}`}
                  onClick={() => setSelectedGroup(null)}
                  data-testid="cg-group-all"
                >
                  <span className="cg-group-dot all" />
                  <span className="cg-group-name">{t("cg.allGroups")}</span>
                  <span className="cg-group-n">{data.stats.shown_files}</span>
                </button>
                {data.groups.map((g) => {
                  const idx = groupIndexMap.get(g.name) ?? 0;
                  const tone = RAIL_TONES[idx % RAIL_TONES.length];
                  return (
                    <button
                      key={g.name}
                      type="button"
                      className={`cg-group-row${selectedGroup === g.name ? " on" : ""}`}
                      onClick={() => setSelectedGroup((cur) => (cur === g.name ? null : g.name))}
                      data-testid={`cg-group-${g.name}`}
                    >
                      <span className="cg-group-dot" style={{ background: tone }} />
                      <span className="cg-group-name" title={g.name}>{g.name}</span>
                      <span className="cg-group-n">{g.total}</span>
                    </button>
                  );
                })}
              </div>
            </aside>
          )}

          {/* Center 60fps Canvas 2D constellation stage */}
          <div className="cg-stage">
            <CodeGraphCanvas
              layout={layout}
              edges={data.edges}
              visiblePaths={visiblePaths}
              selectedPath={selectedPath}
              activePaths={activePaths}
              traceMode={traceMode}
              query={query}
              onSelect={setSelectedPath}
              focusRequest={focusReq}
            />
          </div>

          {/* Right / bottom Understanding Inspector */}
          <CodeGraphInspector
            node={selectedNode}
            botLabel={bot?.display_name || bot?.name}
            canDraft={Boolean(resolvedDraftKey)}
            traceActive={traceMode}
            onSelectPath={selectAndCenter}
            onSelectGroup={(g) => setSelectedGroup((cur) => (cur === g ? null : g))}
            onAddToChat={handleAddToChat}
            onAskAbout={handleAskAbout}
            onToggleTrace={() => setTraceMode((v) => !v)}
            onOpenFile={onOpenDiff ? handleOpenFile : undefined}
            claimBoundary={data.claim_boundary}
          />
        </div>
      ) : null}

      {/* Compact bottom telemetry strip */}
      {data && (
        <div className="cg-foot" data-testid="cg-stats-bar">
          <span>
            {t("cg.statsShown", {
              shown: visiblePaths.size.toLocaleString(),
              total: data.stats.total_files.toLocaleString(),
            })}
          </span>
          <span className="cg-foot-sep">·</span>
          <span>{t("cg.statsEdges", { n: data.stats.total_edges.toLocaleString() })}</span>
          <span className="cg-foot-sep">·</span>
          <span>{t("cg.statsSymbols", { n: data.stats.symbol_count.toLocaleString() })}</span>
          <span className="cg-foot-spacer" />
          {wsl && isWslWindowsMount(data.repo_root) && (
            <span className="cg-foot-warn" data-testid="cg-wsl-mnt-hint" title={data.repo_root}>
              {t("cg.wslMntHint")}
            </span>
          )}
          <span className="cg-foot-hint">{t("cg.staticHintTag")}</span>
        </div>
      )}
    </div>
  );
}
