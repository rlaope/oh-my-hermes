import { clippedTitle } from "../ui/clippedTitle";
// Antigravity-style unified Overview card in the Details tab:
// single outer border, crisp 1px horizontal section dividers, borderless vertical nav rows,
// collapsible Subagents & Background Tasks rows with count badges, and an overflow ⋮ menu for secondary tools.
import { useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import type { Bot } from "../lib/protocol";
import { getStore, subagentEnded, useStore } from "../state/store";
import { useSessions } from "../sessions/sessions";
import { isTerminalRec } from "../sessions/agents";
import { isLive, useBotRuns } from "../runs/live";
import { runName } from "../runs/format";
import { shownPrs, useThreadPrs } from "../threads/ThreadPrs";
import { threadKey } from "../threads/types";
import type { ThreadPr } from "../threads/prs";
import { splitMedia } from "../chat/parts/mediaLines";
import { openLink } from "../chat/parts/LinkChip";
import { showChatPreview, websiteUrl } from "../preview/chatPreview";
import { remoteOnly } from "../app/remote";
import { viewFile } from "../chat/parts/Media";
import { TAB_ICON } from "./PanelTabs";
import { PrIcon } from "../ui/PrIcon";
import { t as tr } from "../i18n";

const SHOW_PR_ROWS = 4;
const SHOW_ROWS = 3;

export type DetailsToolKind = "session" | "rollback" | "subagents" | "desktop";

const I = {
  width: 15,
  height: 15,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.75,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true as const,
};

interface BgTaskRow {
  id: string;
  label: string;
  live: boolean;
  kind: "run" | "terminal";
  onClick: () => void;
}

interface SubagentItem {
  id: string;
  label: string;
  live: boolean;
}

interface ArtifactRow {
  id: string;
  label: string;
  title: string;
  onClick: (event: ReactMouseEvent<HTMLButtonElement>) => void;
}

const baseName = (p: string) => p.split(/[\\/]/).filter(Boolean).pop() ?? p;

export function DetailsOverview({
  bot,
  activeTool,
  onSelectTool,
  onOpenDetails,
  onMorphStart,
  onClose,
  awayCount,
  needsCount,
  toolDrawer,
  children,
}: {
  bot: Bot;
  activeTool: DetailsToolKind | null;
  onSelectTool: (tool: DetailsToolKind | null) => void;
  onOpenDetails?: () => void;
  onMorphStart?: () => void;
  onClose?: () => void;
  awayCount?: number;
  needsCount?: number;
  toolDrawer?: ReactNode;
  children?: ReactNode;
}) {
  const s = useStore();
  const sess = useSessions();
  const { runs } = useBotRuns(bot.name);
  const threadPrs = useThreadPrs();
  const [menuOpen, setMenuOpen] = useState(false);
  const [allPrs, setAllPrs] = useState(false);
  const [subsOpen, setSubsOpen] = useState(false);
  const [tasksOpen, setTasksOpen] = useState(false);
  const [allTasks, setAllTasks] = useState(false);
  const [allArtifacts, setAllArtifacts] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setMenuOpen(false);
    setSubsOpen(false);
    setTasksOpen(false);
  }, [bot.name]);

  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

  const chat = s.chats[bot.name];
  const items = chat?.items;

  // Diff stats and terminal step count from already-loaded activity items in this chat
  const { added, removed, fileCount, termSteps } = useMemo(() => {
    let add = 0;
    let del = 0;
    let term = 0;
    const files = new Set<string>();
    for (const it of items ?? []) {
      if (it.kind !== "activity") continue;
      for (const st of it.turn.steps) {
        if (st.name === "terminal") term += 1;
        for (const d of st.diff ?? []) {
          add += d.added;
          del += d.removed;
          if (d.path) files.add(d.path);
        }
      }
    }
    return { added: add, removed: del, fileCount: files.size, termSteps: term };
  }, [items]);

  // Pull Requests mentioned in this bot's main chat or threads (deduped by URL)
  const prs = useMemo(() => {
    const seen = new Set<string>();
    const out: ThreadPr[] = [];
    const push = (list: readonly ThreadPr[]) => {
      for (const pr of list) {
        if (seen.has(pr.url)) continue;
        seen.add(pr.url);
        out.push(pr);
      }
    };
    push(shownPrs(items, undefined));
    for (const th of s.threads[bot.name] ?? []) {
      const thChat = s.chats[threadKey(bot.name, th.thread)];
      push(shownPrs(thChat?.items, threadPrs.get(bot.name, th.thread)));
    }
    return out;
  }, [bot.name, items, s.chats, s.threads, threadPrs]);

  // Subagents in this chat (shown in their own Antigravity-style collapsible section)
  const subagents = useMemo<SubagentItem[]>(() => {
    const seen = new Set<string>();
    const out: SubagentItem[] = [];
    for (const it of [...(items ?? [])].reverse()) {
      if (it.kind !== "activity") continue;
      for (const f of it.turn.fanouts ?? []) {
        for (const sub of f.subs) {
          if (seen.has(sub.id)) continue;
          seen.add(sub.id);
          out.push({
            id: sub.id,
            label: sub.goal?.trim() || sub.id,
            live: !subagentEnded(sub),
          });
        }
      }
    }
    out.sort((a, b) => Number(b.live) - Number(a.live));
    return out;
  }, [items]);

  // Background tasks: bot plans/runs and running terminal sessions
  const tasks = useMemo<BgTaskRow[]>(() => {
    const out: BgTaskRow[] = [];
    for (const r of runs ?? []) {
      const live = isLive(r);
      const label = r.goal?.trim() || runName(r.id);
      out.push({
        id: `run:${r.id}`,
        label,
        live,
        kind: "run",
        onClick: () => s.openRun(r.id),
      });
    }
    for (const rec of sess.list) {
      if (!isTerminalRec(sess.agents, rec)) continue;
      if (rec.status !== "running") continue;
      out.push({
        id: `term:${rec.id}`,
        label: rec.title?.trim() || baseName(rec.cwd || rec.agent),
        live: true,
        kind: "terminal",
        onClick: () => s.openSession(rec.id),
      });
    }
    out.sort((a, b) => Number(b.live) - Number(a.live));
    return out;
  }, [runs, sess.list, sess.agents, s]);

  const request = useRef(0);
  const thread = s.ui.thread;
  const artifactItems = thread ? s.chats[threadKey(bot.name, thread)]?.items : items;
  // Artifacts use the chat's same file and modifier-click handling. A slow metadata
  // response cannot replace a newer selection, a different thread or a closed panel.
  const openArtifact = async (e: ReactMouseEvent<HTMLButtonElement>, source: string) => {
    const id = ++request.current;
    const button = e.currentTarget;
    const store = getStore();
    const current = () => {
      const { ui, selectedBot } = store.getState();
      return button.isConnected && id === request.current && selectedBot === bot.name && ui.thread === thread &&
        ui.view === "chat" && ui.panelOpen && ui.panelTab === "details" && !ui.chatPreview;
    };
    try {
      const file = await store.actions.readMedia(bot.name, source, true);
      if (!current()) return;
      if (file.remote || remoteOnly()) {
        store.dispatch({ type: "error", message: tr("peer.fileThere") });
        return;
      }
      viewFile(e, file.path, { kind: "file", bot: bot.name, source, path: file.path, name: file.name, size: file.size, tooBig: !!file.too_big });
    } catch {
      if (current()) store.dispatch({ type: "error", message: tr("md.failed") });
    }
  };

  // Artifacts: media files produced by the bot + files shared in the conversation
  const artifacts = useMemo<ArtifactRow[]>(() => {
    const seen = new Set<string>();
    const out: ArtifactRow[] = [];
    for (const it of [...(artifactItems ?? [])].reverse()) {
      if (it.kind === "assistant") {
        const { paths } = splitMedia(it.text);
        for (const p of paths) {
          if (seen.has(p)) continue;
          seen.add(p);
          out.push({
            id: `media:${p}`,
            label: baseName(p),
            title: p,
            onClick: (e) => void openArtifact(e, p),
          });
        }
      } else if (it.kind === "user" && it.files?.length) {
        for (const f of it.files) {
          const key = f.name;
          if (!key || seen.has(key)) continue;
          seen.add(key);
          out.push({
            id: `file:${key}`,
            label: baseName(key),
            title: key,
            onClick: () => {
              request.current++;
              document.querySelector<HTMLElement>(`[data-item="${CSS.escape(it.id)}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
            },
          });
        }
      }
    }
    return out;
  }, [artifactItems, bot.name, thread]);

  const shownPrList = allPrs ? prs : prs.slice(0, SHOW_PR_ROWS);
  const shownTaskList = allTasks ? tasks : tasks.slice(0, SHOW_ROWS);
  const shownArtifactList = allArtifacts ? artifacts : artifacts.slice(0, SHOW_ROWS);
  const hasLiveTask = tasks.some((t) => t.live);
  const hasLiveSub = subagents.some((sub) => sub.live);

  const pickTool = (kind: DetailsToolKind) => {
    setMenuOpen(false);
    onSelectTool(activeTool === kind ? null : kind);
  };

  return (
    <section className="ov-card" data-testid="details-overview" aria-label={tr("ov.title")}>
      <div className="ov-sec ov-sec-top">
        <div className="ov-head">
          <span className="ov-title">{tr("ov.title")}</span>
          <div className="ov-head-actions">
            <div className="ov-menu-wrap" ref={menuRef}>
              <button
                type="button"
                className={`ov-kebab${menuOpen || activeTool ? " on" : ""}`}
                aria-label={tr("pn.tools")}
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                title={tr("pn.tools")}
                onClick={() => setMenuOpen((v) => !v)}
                data-testid="details-tools-menu"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <circle cx="12" cy="5" r="1.6" />
                  <circle cx="12" cy="12" r="1.6" />
                  <circle cx="12" cy="19" r="1.6" />
                </svg>
              </button>
              {menuOpen && (
                <div className="ov-menu" role="menu" data-testid="details-tools">
                  <button
                    type="button"
                    role="menuitemradio"
                    aria-checked={activeTool === "session"}
                    className={`ov-menu-item${activeTool === "session" ? " on" : ""}`}
                    onClick={() => pickTool("session")}
                    data-testid="details-tool-session"
                  >
                    <span>{tr("ctx.title")}</span>
                    {activeTool === "session" && <span className="ov-menu-chk">✓</span>}
                  </button>
                  <button
                    type="button"
                    role="menuitemradio"
                    aria-checked={activeTool === "rollback"}
                    className={`ov-menu-item${activeTool === "rollback" ? " on" : ""}`}
                    onClick={() => pickTool("rollback")}
                    data-testid="details-tool-rollback"
                  >
                    <span>{tr("pn.rollback")}</span>
                    {activeTool === "rollback" && <span className="ov-menu-chk">✓</span>}
                  </button>
                  <button
                    type="button"
                    role="menuitemradio"
                    aria-checked={activeTool === "subagents"}
                    className={`ov-menu-item${activeTool === "subagents" ? " on" : ""}`}
                    onClick={() => pickTool("subagents")}
                    data-testid="details-tool-subagents"
                  >
                    <span>{tr("pn.subagents")}</span>
                    {activeTool === "subagents" && <span className="ov-menu-chk">✓</span>}
                  </button>
                  <button
                    type="button"
                    role="menuitemradio"
                    aria-checked={activeTool === "desktop"}
                    className={`ov-menu-item${activeTool === "desktop" ? " on" : ""}`}
                    onClick={() => pickTool("desktop")}
                    data-testid="details-tool-desktop"
                  >
                    <span>{tr("desk.title")}</span>
                    {activeTool === "desktop" && <span className="ov-menu-chk">✓</span>}
                  </button>
                  {onOpenDetails && (
                    <button
                      type="button"
                      role="menuitem"
                      className="ov-menu-item"
                      onClick={() => {
                        setMenuOpen(false);
                        onOpenDetails();
                      }}
                      data-testid="overview-menu-details"
                    >
                      <span>{tr("pn.details")}</span>
                    </button>
                  )}
                </div>
              )}
            </div>
            {onClose && (
              <button
                type="button"
                className="ov-kebab"
                aria-label={tr("pn.close")}
                title={tr("pn.close")}
                onClick={onClose}
                data-testid="overview-close"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                  <path d="M18 6 6 18M6 6l12 12" />
                </svg>
              </button>
            )}
          </div>
        </div>
        <div className="ov-nav">
          {typeof needsCount === "number" && needsCount > 0 && (
            <button
              type="button"
              className="ov-row"
              onClick={() => {
                onMorphStart?.();
                s.setPanelTab("needs");
              }}
              data-testid="overview-needs"
            >
              <svg {...I}>
                <circle cx="12" cy="12" r="9" />
                <path d="M12 8v5M12 16h.01" />
              </svg>
              <span className="ov-label">{tr("nd.tab")}</span>
              <span className="ov-badge">{needsCount}</span>
              <span className="ov-chev" aria-hidden="true">›</span>
            </button>
          )}
          <button
            type="button"
            className="ov-row"
            onClick={() => {
              onMorphStart?.();
              s.setPanelTab("diff");
            }}
            data-testid="overview-review"
          >
            <svg {...I}>
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
              <path d="M14 2v6h6M9 14h6M12 11v6" />
            </svg>
            <span className="ov-label">{tr("ov.review")}</span>
            {(added > 0 || removed > 0) && (
              <span className="ov-diff" data-testid="overview-diff-stats">
                <i className="ov-add">+{added}</i> <i className="ov-del">-{removed}</i>
              </span>
            )}
          </button>
          <button
            type="button"
            className="ov-row"
            onClick={() => {
              onMorphStart?.();
              s.setPanelTab("worktrees");
            }}
            data-testid="overview-files"
          >
            <svg {...I}>
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
              <path d="M14 2v6h6" />
            </svg>
            <span className="ov-label">{tr("ov.files")}</span>
            {fileCount > 0 && <span className="ov-count">{fileCount}</span>}
          </button>
          <button
            type="button"
            className="ov-row"
            onClick={() => {
              onMorphStart?.();
              s.setPanelTab("terminal");
            }}
            data-testid="overview-terminal"
          >
            <svg {...I}>
              <rect x="3" y="4" width="18" height="16" rx="2" />
              <path d="m7 9 3 3-3 3M13 15h4" />
            </svg>
            <span className="ov-label">{tr("ov.terminal")}</span>
            {termSteps > 0 && <span className="ov-count">{termSteps}</span>}
          </button>
          <button type="button" className="ov-row" onClick={() => s.openPlugins()} data-testid="overview-plugins">
            <svg {...I}>
              <path d="M12 2v4M8 6h8a2 2 0 0 1 2 2v3a6 6 0 0 1-12 0V8a2 2 0 0 1 2-2zM12 17v5" />
            </svg>
            <span className="ov-label">{tr("ov.plugins")}</span>
            <span className="ov-chev" aria-hidden="true">›</span>
          </button>
        </div>
      </div>

      {toolDrawer && <div className="ov-sec ov-tool-slot">{toolDrawer}</div>}

      {prs.length > 0 && (
        <div className="ov-sec" data-testid="overview-prs">
          <div className="ov-head">
            <span className="ov-title">{tr("ov.prs")}</span>
            <span className="ov-badge">{prs.length}</span>
          </div>
          <div className="ov-list">
            {shownPrList.map((pr) => (
              <button
                key={pr.url}
                type="button"
                className="ov-item"
                title={pr.url}
                onClick={(e) => {
                  request.current++;
                  const url = websiteUrl(pr.url);
                  if (url && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && showChatPreview({ kind: "web", url })) return;
                  void openLink(pr.url);
                }}
                data-testid="overview-pr-row"
              >
                <PrIcon state={pr.state} size={13} />
                <span className="ov-item-num">#{pr.number}</span>
                <span className="ov-item-t">{pr.repo}</span>
              </button>
            ))}
          </div>
          {prs.length > SHOW_PR_ROWS && (
            <button type="button" className="ov-more" onClick={() => setAllPrs((v) => !v)}>
              {allPrs ? tr("ov.showLess") : tr("ov.seeAll")}
            </button>
          )}
        </div>
      )}

      {subagents.length > 0 && (
        <div className={`ov-sec${subsOpen ? "" : " ov-sec-compact"}`} data-testid="overview-subagents">
          <button
            type="button"
            className="ov-head-btn"
            aria-expanded={subsOpen}
            onClick={() => setSubsOpen((v) => !v)}
          >
            <span className="ov-title">{tr("pn.subagents")}</span>
            <span className="ov-badge">{subagents.length}</span>
            {hasLiveSub && <i className="ov-live-dot" aria-hidden="true" />}
          </button>
          {subsOpen && (
            <div className="ov-list ov-list-gap">
              {subagents.map((sub) => (
                <button
                  key={sub.id}
                  type="button"
                  className="ov-item"
                  onClick={() => onSelectTool("subagents")}
                  data-testid="overview-subagent-row"
                >
                  <span className={`ov-task-ic${sub.live ? " live" : ""}`} aria-hidden="true">
                    <svg {...I}><circle cx="12" cy="8" r="3.5" /><path d="M5 20a7 6 0 0 1 14 0" /></svg>
                  </span>
                  <span className="ov-item-t" onMouseEnter={clippedTitle}>{sub.label}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {tasks.length > 0 && (
        <div className={`ov-sec${tasksOpen ? "" : " ov-sec-compact"}`} data-testid="overview-tasks">
          <button
            type="button"
            className="ov-head-btn"
            aria-expanded={tasksOpen}
            onClick={() => setTasksOpen((v) => !v)}
            data-testid="overview-tasks-toggle"
          >
            <span className="ov-title">{tr("ov.bgTasks")}</span>
            <span className="ov-badge">{tasks.length}</span>
            {hasLiveTask && <i className="ov-live-dot" aria-hidden="true" />}
          </button>
          {tasksOpen && (
            <>
              <div className="ov-list ov-list-gap">
                {shownTaskList.map((task) => (
                  <button key={task.id} type="button" className="ov-item" onClick={task.onClick} data-testid="overview-task-row">
                    <span className={`ov-task-ic${task.live ? " live" : ""}`} aria-hidden="true">
                      {TAB_ICON[task.kind === "terminal" ? "terminal" : "runs"]}
                    </span>
                    <span className="ov-item-t" onMouseEnter={clippedTitle}>{task.label}</span>
                  </button>
                ))}
              </div>
              {tasks.length > SHOW_ROWS && (
                <button type="button" className="ov-more" onClick={() => setAllTasks((v) => !v)}>
                  {allTasks ? tr("ov.showLess") : tr("ov.seeAll")}
                </button>
              )}
            </>
          )}
        </div>
      )}

      {artifacts.length > 0 && (
        <div className="ov-sec" data-testid="overview-artifacts">
          <div className="ov-head">
            <span className="ov-title">{tr("ov.artifacts")}</span>
            <span className="ov-badge">{artifacts.length}</span>
          </div>
          <div className="ov-list">
            {shownArtifactList.map((art) => (
              <button key={art.id} type="button" className="ov-item" title={art.title === art.label ? undefined : art.title} onClick={art.onClick} data-testid="overview-artifact-row">
                <svg {...I}>
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <path d="M14 2v6h6M8 13h8M8 17h5" />
                </svg>
                <span className="ov-item-t" onMouseEnter={art.title === art.label ? clippedTitle : undefined}>{art.label}</span>
              </button>
            ))}
          </div>
          {artifacts.length > SHOW_ROWS && (
            <button type="button" className="ov-more" onClick={() => setAllArtifacts((v) => !v)}>
              {allArtifacts ? tr("ov.showLess") : tr("ov.seeAll")}
            </button>
          )}
        </div>
      )}

      {onOpenDetails && (
        <div className="ov-sec ov-sec-compact">
          <button
            type="button"
            className="ov-details-btn"
            onClick={onOpenDetails}
            data-testid="overview-details"
          >
            <span className="ov-title">{tr("pn.details")}</span>
            {typeof awayCount === "number" && awayCount > 0 && <span className="ov-badge">{awayCount}</span>}
            <span className="ov-details-meta">{bot.display_name}</span>
            <span className="ov-chev" aria-hidden="true">›</span>
          </button>
        </div>
      )}

      {children}
    </section>
  );
}
