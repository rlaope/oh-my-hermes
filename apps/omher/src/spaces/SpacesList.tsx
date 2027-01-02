// Spaces sidebar tab (#4112): shows each project/folder Space with its bot threads alongside its terminals.
// Collapsed, one line tells the state ("1 waiting, 3 running"; narrow width keeps only the single most important
// state like "1 waiting"). Waiting Spaces come first, `No project` last. Clicking a Space's name opens its Space
// overview page; clicking the chevron expands/collapses; `+` starts a new thread in that Space's folder.
import { useMemo } from "react";
import { useServerMode } from "../app/remote";
import { t } from "../i18n";
import { isTerminalRec, tildePath } from "../sessions/agents";
import {
  addedFolders,
  allCollapsed,
  getFolderPrefs,
  isCollapsed,
  setAllFolders,
  setFolderPrefs,
  spaceBadge,
  toggleFolder,
  useFolderPrefs,
} from "../sessions/folders";
import { isRemote } from "../sessions/rterm";
import { useSessions } from "../sessions/sessions";
import { toggleNewSessionMenu, useNewSessionMenuOpen } from "../sessions/newMenu";
import { usePendingRequests } from "../sessions/termShare";
import { useTermAsks } from "../sessions/termAsks";
import { selectSidebarBots, useStore } from "../state/store";
import { RemoveThreadButton } from "../threads/ThreadTree";
import { StatusGlyph } from "../threads/StatusGlyph";
import { AV, Avatar, ChevronDown, ChevronRight, PlusIcon } from "../ui";
import { AgentMark } from "../sessions/AgentMark";
import { MoveToProjectButton } from "./MoveToProjectMenu";
import {
  buildSpaces,
  canMoveThread,
  defaultSpaceBot,
  formatSpaceSummary,
  newThreadBots,
  spaceThreadOptions,
  type SpaceSummaryLabels,
} from "./spaceModel";
import "./spaces.css";

function SpaceGlyph() {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="2.25" y="2.75" width="11.5" height="10.5" rx="2.5" />
      <path d="M2.25 6.25h11.5" />
      <path d="M6.25 6.25v7" />
    </svg>
  );
}

export function SpacesList({ needle = "", query = "" }: { needle?: string; query?: string }) {
  const s = useStore();
  const server = useServerMode().mode === "remote";
  const ss = useSessions();
  const folders = useFolderPrefs();
  const pendingReqs = usePendingRequests();
  const termAsks = useTermAsks();
  const menuOpen = useNewSessionMenuOpen();

  const localTerms = useMemo(
    () => ss.list.filter((r) => isTerminalRec(ss.agents, r) && !isRemote(r)),
    [ss.list, ss.agents],
  );
  const waitingTermIds = useMemo(() => {
    const ids = new Set<string>();
    for (const req of pendingReqs) ids.add(req.sessionId);
    for (const ask of termAsks) ids.add(ask.session);
    return ids;
  }, [pendingReqs, termAsks]);
  const failedTermIds = useMemo(
    () => new Set(localTerms.filter((r) => r.status === "failed").map((r) => r.id)),
    [localTerms],
  );

  const spaces = useMemo(
    () =>
      buildSpaces(s, localTerms, addedFolders(folders), folders.order, {
        noProjectLabel: t("space.noProject"),
        needle,
        waitingTermIds,
        failedTermIds,
      }),
    [s, localTerms, folders, needle, waitingTermIds, failedTermIds],
  );

  const summaryLabels = useMemo<SpaceSummaryLabels>(
    () => ({
      waiting: (n) => t("space.sumWaiting", { n }),
      failed: (n) => t("space.sumFailed", { n }),
      done: (n) => t("space.sumDone", { n }),
      running: (n) => t("space.sumRunning", { n }),
      threads: (n) => t("space.sumThreads", { n }),
      sessions: (n) => t("space.sumSessions", { n }),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [s.ui.lang],
  );

  const onlineBots = useMemo(() => selectSidebarBots(s).filter((b) => b.status !== "offline"), [s]);
  const spaceKeys = useMemo(() => spaces.map((sp) => sp.cwd ?? sp.id), [spaces]);
  const allShut = allCollapsed(folders, spaceKeys);
  const activeSpaceId = s.ui.view === "space" ? s.ui.spaceId : null;
  const openThread = s.ui.view === "chat" ? s.ui.thread : null;
  const openBot = s.ui.view === "chat" ? s.selectedBot : null;
  const currentSession = s.ui.view === "session" ? s.ui.session : null;

  return (
    <div className="sp-wrap" data-testid="spaces-list-wrap">
      <div className="side-sh side-sh-row">
        <span>{t("space.tabSpaces")}</span>
        <span className="ss-add">
          {spaceKeys.length >= 2 && (
            <button
              type="button"
              className="ss-plus ss-fold-all"
              aria-label={allShut ? t("term.expandAll") : t("term.collapseAll")}
              title={allShut ? t("term.expandAll") : t("term.collapseAll")}
              data-testid="spaces-collapse-all"
              onClick={() => setFolderPrefs(setAllFolders(getFolderPrefs(), spaceKeys, !allShut))}
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                {allShut ? <path d="m7 9 5-5 5 5M7 15l5 5 5-5" /> : <path d="m7 4 5 5 5-5M7 20l5-5 5 5" />}
              </svg>
            </button>
          )}
          <button
            type="button"
            className="ss-plus"
            aria-label={t("term.new")}
            title={t("term.new")}
            aria-haspopup="dialog"
            aria-expanded={menuOpen}
            data-testid="spaces-new-terminal"
            onClick={(e) => toggleNewSessionMenu({ trigger: e.currentTarget })}
          >
            <PlusIcon size={14} />
          </button>
        </span>
      </div>

      <nav className="bot-list sp-list" aria-label={t("space.tabSpaces")} data-testid="spaces-list">
        {spaces.length === 0 && (
          <div className="bot-empty" data-testid="spaces-empty">
            {needle ? t("side.noSession", { q: query }) : t("space.emptyList")}
          </div>
        )}
        {spaces.map((sp) => {
          const collapseKey = sp.cwd ?? sp.id;
          const shut = !needle && isCollapsed(folders, collapseKey);
          const sum = formatSpaceSummary(sp.counts, summaryLabels);
          const badge = spaceBadge(sp.cwd ?? sp.name);
          const targetBot = defaultSpaceBot(sp, newThreadBots(sp, onlineBots, server), s.selectedBot);
          const selected = activeSpaceId === sp.id;

          return (
            <div
              key={sp.id}
              className={`sp-group${shut ? " shut" : ""}${selected ? " on" : ""}`}
              role="group"
              aria-label={sp.name}
              data-testid="space-group"
              data-space-id={sp.id}
              data-cwd={sp.cwd ?? ""}
              data-collapsed={shut ? "true" : undefined}
              data-waiting={sp.counts.waiting > 0 ? String(sp.counts.waiting) : undefined}
            >
              <div className="sp-head" title={sp.cwd ? tildePath(sp.cwd, ss.home) : sp.name}>
                <button
                  type="button"
                  className="sp-chev-btn"
                  aria-expanded={!shut}
                  aria-label={t(shut ? "term.folderOpen" : "term.folderClose", { name: sp.name })}
                  data-testid="space-toggle"
                  onClick={() => setFolderPrefs(toggleFolder(getFolderPrefs(), collapseKey))}
                >
                  {shut ? <ChevronRight size={9} /> : <ChevronDown size={9} />}
                </button>
                <button
                  type="button"
                  className="sp-name-btn"
                  aria-current={selected ? "page" : undefined}
                  aria-label={t("space.openPage", { name: sp.name })}
                  data-testid="space-open"
                  onClick={() => s.openSpace(sp.id)}
                >
                  <span className="tg-space-badge sp-badge" data-tone={badge.tone} aria-hidden="true">
                    <SpaceGlyph />
                  </span>
                  <span className="sp-name">{sp.name}</span>
                  {sum.full && (
                    <span className={`sp-sum tone-${sum.tone}`} data-testid="space-summary" title={sum.full}>
                      <span className="sp-sum-primary" data-testid="space-summary-primary">
                        {sum.primary}
                      </span>
                      {sum.rest && (
                        <span className="sp-sum-rest" data-testid="space-summary-rest">
                          {sum.rest}
                        </span>
                      )}
                    </span>
                  )}
                </button>
                {targetBot && (
                  <button
                    type="button"
                    className="sp-plus"
                    aria-label={t("space.newThreadIn", { name: sp.name })}
                    title={t("space.newThreadIn", { name: sp.name })}
                    data-testid="space-new-thread"
                    onClick={() => void s.newThread(targetBot, spaceThreadOptions(sp, targetBot, server))}
                  >
                    <PlusIcon size={12} />
                  </button>
                )}
              </div>

              {!shut && (
                <div className="sp-body">
                  {sp.threads.map((entry) => {
                    const isOpen = openBot === entry.bot.name && openThread === entry.row.thread;
                    const title = entry.row.title || t("thread.untitled");
                    const sub = entry.askText ?? entry.liveStep ?? entry.previewText;
                    return (
                      <div
                        key={entry.key}
                        className={`sp-row sp-thread${isOpen ? " on" : ""}`}
                        data-state={entry.status}
                        data-testid={`space-thread-${entry.row.thread}`}
                      >
                        <button
                          type="button"
                          className="sp-row-open"
                          onClick={() => void s.openThread(entry.bot.name, entry.row.thread)}
                        >
                          <span className="sp-row-ic">
                            <Avatar bot={entry.bot.name} size={AV.xs} />
                            <StatusGlyph status={entry.status} />
                          </span>
                          <span className="sp-row-text">
                            <span className="sp-row-title">{title}</span>
                            {sub && <span className={`sp-row-sub state-${entry.status}`}>{sub}</span>}
                          </span>
                          {entry.unread > 0 && <span className="badge sp-row-unread">{entry.unread}</span>}
                        </button>
                        {canMoveThread(entry.bot, server) && (
                          <MoveToProjectButton
                            bot={entry.bot.name}
                            thread={entry.row.thread}
                            currentCwd={entry.row.cwd}
                            compact
                          />
                        )}
                        <RemoveThreadButton bot={entry.bot.name} row={entry.row} status={entry.status} />
                      </div>
                    );
                  })}

                  {[...sp.terminals, ...sp.worktrees.flatMap((w) => w.rows)].map((rec) => {
                    const active = currentSession === rec.id;
                    const waiting = waitingTermIds.has(rec.id);
                    const running = rec.status === "running" || rec.status === "starting";
                    return (
                      <div
                        key={rec.id}
                        className={`sp-row sp-term${active ? " on" : ""}`}
                        data-testid={`space-term-${rec.id}`}
                      >
                        <button
                          type="button"
                          className="sp-row-open"
                          onClick={() => s.openSession(rec.id)}
                        >
                          <span className="sp-row-ic">
                            <AgentMark agent={rec.agent} size={13} />
                          </span>
                          <span className="sp-row-text">
                            <span className="sp-row-title">{rec.title || rec.agent}</span>
                            <span className="sp-row-sub">
                              {waiting ? t("space.sumWaiting", { n: 1 }) : running ? t("space.sectionRunning") : tildePath(rec.cwd, ss.home)}
                            </span>
                          </span>
                        </button>
                      </div>
                    );
                  })}

                  {sp.threads.length === 0 && sp.terminals.length === 0 && sp.worktrees.length === 0 && (
                    <div className="sp-empty">{t("space.empty")}</div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </nav>
    </div>
  );
}
