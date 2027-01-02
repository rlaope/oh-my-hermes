// Space detail page (#4112): a filtered view over existing store state (never a new store).
// Shows header with Space name + [New thread], then Waiting for you (with inline approval/clarify answers that
// update the thread, Needs you, and the sidebar), Running, Finished, and secondary Tasks & changed files.
import { useEffect, useMemo, useRef, useState } from "react";
import Cards from "../chat/cards/Cards.slot";
import { useServerMode } from "../app/remote";
import { t } from "../i18n";
import { shortTime } from "../app/time";
import { isTerminalRec, tildePath } from "../sessions/agents";
import { addedFolders, useFolderPrefs } from "../sessions/folders";
import { gitFace, useFolderGit } from "../sessions/folderGit";
import { isRemote } from "../sessions/rterm";
import { useSessions } from "../sessions/sessions";
import { usePendingRequests } from "../sessions/termShare";
import { useTermAsks } from "../sessions/termAsks";
import { AgentMark } from "../sessions/AgentMark";
import { TermAskActs } from "../sidebar/Needs";
import { selectSidebarBots, useStore } from "../state/store";
import { RemoveThreadButton } from "../threads/ThreadTree";
import { StatusGlyph } from "../threads/StatusGlyph";
import { AV, Avatar, PlusIcon } from "../ui";
import { MoveToProjectButton } from "./MoveToProjectMenu";
import { buildSpaces, canMoveThread, defaultSpaceBot, newThreadBots, spaceThreadOptions, type SpaceThreadEntry } from "./spaceModel";
import "../pages/pages.css";
import "./spaces.css";

export function SpacePage({ spaceId, onOpenThread }: {
  spaceId: string;
  onOpenThread?: (bot: string, thread: string) => void;
}) {
  const s = useStore();
  const ss = useSessions();
  const folders = useFolderPrefs();
  const pendingReqs = usePendingRequests();
  const termAsks = useTermAsks();
  const server = useServerMode().mode === "remote";
  const headRef = useRef<HTMLElement>(null);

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
        waitingTermIds,
        failedTermIds,
      }),
    [s, localTerms, folders, waitingTermIds, failedTermIds],
  );
  const space = useMemo(() => spaces.find((sp) => sp.id === spaceId) ?? null, [spaces, spaceId]);

  const onlineBots = useMemo(() => selectSidebarBots(s).filter((b) => b.status !== "offline"), [s]);
  const startBots = useMemo(() => (space ? newThreadBots(space, onlineBots, server) : []), [space, onlineBots, server]);
  const defaultBot = useMemo(() => (space && defaultSpaceBot(space, startBots, s.selectedBot)) ?? "", [space, startBots, s.selectedBot]);
  const [pickedBot, setPickedBot] = useState<string>(defaultBot);
  const picked = startBots.some((b) => b.name === pickedBot);
  useEffect(() => {
    if (!picked) setPickedBot(defaultBot);
  }, [defaultBot, picked]);

  // Ensure any waiting thread in this Space has its messages/ask cards loaded so the user can answer inline.
  useEffect(() => {
    if (!space) return;
    for (const entry of space.threads) {
      if (entry.status === "needs_you" && !entry.chat?.loaded) {
        void s.peekThread(entry.bot.name, entry.row.thread);
      }
    }
  }, [space, s]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!onOpenThread && !e.defaultPrevented && e.key === "Escape") s.closeSettings();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [s]);

  // a path on another computer means nothing to this one's git, or names some other folder here
  const folderAway = !!space?.cwd && (server || !space.cwdHere);
  const git = useFolderGit((!folderAway && space?.cwd) || "", headRef, false);
  const gitSummary = git ? gitFace(git) : null;

  if (!space) {
    return (
      <section className="pg sp-page" data-testid="space-page">
        <header className="head pg-head sp-page-head">
          <span className="head-name">{t("space.tabSpaces")}</span>
        </header>
        <div className="sp-page-body">
          <div className="sp-page-empty" data-testid="space-page-missing">
            {t("space.notFound")}
          </div>
        </div>
      </section>
    );
  }

  const waitingThreads = space.threads.filter((e) => e.status === "needs_you");
  const runningThreads = space.threads.filter((e) => e.status === "running" || e.status === "waiting");
  const finishedThreads = space.threads.filter((e) => e.status === "done" || e.status === "failed" || e.status === "idle");

  const spaceTerms = [...space.terminals, ...space.worktrees.flatMap((w) => w.rows)];
  const spaceTermIds = new Set(spaceTerms.map((r) => r.id));
  const waitingTerms = termAsks.filter((a) => spaceTermIds.has(a.session));
  const runningTerms = spaceTerms.filter((r) => (r.status === "running" || r.status === "starting") && !waitingTerms.some((w) => w.session === r.id));

  const openPlans = space.threads.flatMap((entry) =>
    (entry.plan?.items ?? []).map((item, idx) => ({
      id: `${entry.key}:${idx}`,
      thread: entry,
      item,
    })),
  );
  const hasSecondary = openPlans.length > 0 || (git && git.changed > 0);
  // a bot picked in another Space may not work in this one's folder
  const activeBot = picked ? pickedBot : defaultBot;

  const renderThreadRow = (entry: SpaceThreadEntry) => {
    const title = entry.row.title || t("thread.untitled");
    const detail = entry.liveStep || entry.previewText;
    return (
      <div
        key={entry.key}
        className="sp-card-row"
        data-state={entry.status}
        data-testid={`space-page-thread-${entry.row.thread}`}
      >
        <button
          type="button"
          className="sp-card-open"
          onClick={() => void (onOpenThread ?? s.openThread)(entry.bot.name, entry.row.thread)}
        >
          <Avatar bot={entry.bot.name} size={AV.sm} />
          <StatusGlyph status={entry.status} />
          <span className="sp-card-title">{title}</span>
          {detail && <span className="sp-card-detail">{detail}</span>}
          {entry.previewTs > 0 && <span className="sp-card-time">{shortTime(entry.previewTs)}</span>}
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
  };

  return (
    <section className="pg sp-page" data-testid="space-page" data-space-id={space.id}>
      <header ref={headRef} className="head pg-head sp-page-head">
        <div className="sp-page-title-wrap">
          <span className="head-name" data-testid="space-page-title">
            {space.name}
          </span>
          {space.cwd && (
            <span className="sp-page-path" title={space.cwd} data-testid="space-page-path">
              {tildePath(space.cwd, ss.home)}
              {gitSummary ? ` · ${gitSummary.name}` : ""}
            </span>
          )}
        </div>
        <div className="sp-page-actions">
          {startBots.length > 1 && (
            <select
              className="sp-bot-select"
              aria-label={t("space.pickBot")}
              value={activeBot}
              onChange={(e) => setPickedBot(e.target.value)}
              data-testid="space-page-bot-select"
            >
              {startBots.map((b) => (
                <option key={b.name} value={b.name}>
                  {b.display_name || b.name}
                </option>
              ))}
            </select>
          )}
          <button
            type="button"
            className="sp-new-btn"
            disabled={!activeBot}
            title={!activeBot && folderAway ? t("space.folderAway") : undefined}
            data-testid="space-page-new-thread"
            onClick={() => {
              if (!activeBot) return;
              void s.newThread(activeBot, spaceThreadOptions(space, activeBot, server));
            }}
          >
            <PlusIcon size={13} />
            <span>{t("space.newThread")}</span>
          </button>
        </div>
      </header>

      <div className="sp-page-body">
        {(waitingThreads.length > 0 || waitingTerms.length > 0) && (
          <section className="sp-sec" data-testid="space-section-waiting">
            <h2 className="sp-sec-h sp-sec-h-wait">{t("space.sectionWaiting")}</h2>
            <div className="sp-sec-list">
              {waitingThreads.map((entry) => {
                const title = entry.row.title || t("thread.untitled");
                return (
                  <div
                    key={entry.key}
                    className="sp-wait-item"
                    data-testid={`space-wait-thread-${entry.row.thread}`}
                  >
                    <div className="sp-wait-head">
                      <button
                        type="button"
                        className="sp-wait-link"
                        onClick={() => void (onOpenThread ?? s.openThread)(entry.bot.name, entry.row.thread)}
                      >
                        <Avatar bot={entry.bot.name} size={AV.sm} />
                        <span className="sp-wait-title">{title}</span>
                      </button>
                      <RemoveThreadButton bot={entry.bot.name} row={entry.row} status={entry.status} />
                    </div>
                    <div className="sp-wait-cards">
                      {entry.asks.length > 0 ? (
                        entry.asks.map((ask) => (
                          <Cards key={ask.item.id} bot={entry.key} item={ask.item} />
                        ))
                      ) : (
                        <button
                          type="button"
                          className="sp-card-open"
                          onClick={() => void (onOpenThread ?? s.openThread)(entry.bot.name, entry.row.thread)}
                        >
                          <span className="sp-card-detail">{entry.previewText || t("threads.ov.pendingAsk")}</span>
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}

              {waitingTerms.map((ask) => (
                <div key={ask.session} className="sp-wait-item" data-testid={`space-wait-term-${ask.session}`}>
                  <div className="sp-wait-head">
                    <button
                      type="button"
                      className="sp-wait-link"
                      onClick={() => s.openSession(ask.session)}
                    >
                      <AgentMark agent={ask.agent} size={14} />
                      <span className="sp-wait-title">{ask.name}</span>
                    </button>
                  </div>
                  <div className="sp-wait-cards">
                    <div className="sp-wait-term-title">{ask.title}</div>
                    <TermAskActs x={ask} />
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {(runningThreads.length > 0 || runningTerms.length > 0) && (
          <section className="sp-sec" data-testid="space-section-running">
            <h2 className="sp-sec-h">{t("space.sectionRunning")}</h2>
            <div className="sp-sec-list">
              {runningThreads.map(renderThreadRow)}
              {runningTerms.map((rec) => (
                <div key={rec.id} className="sp-card-row" data-testid={`space-page-term-${rec.id}`}>
                  <button type="button" className="sp-card-open" onClick={() => s.openSession(rec.id)}>
                    <AgentMark agent={rec.agent} size={14} />
                    <span className="sp-card-title">{rec.title || rec.agent}</span>
                    <span className="sp-card-detail">{tildePath(rec.cwd, ss.home)}</span>
                  </button>
                </div>
              ))}
            </div>
          </section>
        )}

        {finishedThreads.length > 0 && (
          <section className="sp-sec" data-testid="space-section-finished">
            <h2 className="sp-sec-h">{t("space.sectionFinished")}</h2>
            <div className="sp-sec-list">{finishedThreads.map(renderThreadRow)}</div>
          </section>
        )}

        {space.threads.length === 0 && spaceTerms.length === 0 && (
          <div className="sp-page-empty" data-testid="space-page-empty">
            {t("space.empty")}
          </div>
        )}

        {hasSecondary && (
          <details className="sp-secondary" data-testid="space-section-secondary">
            <summary className="sp-sec-h">{t("space.sectionDetails")}</summary>
            <div className="sp-secondary-body">
              {git && git.changed > 0 && (
                <div className="sp-sec-meta" data-testid="space-changed-files">
                  <span>{t("space.changedFiles", { n: git.changed })}</span>
                  {gitSummary?.name && <span className="sp-sec-branch">{gitSummary.name}</span>}
                </div>
              )}
              {openPlans.length > 0 && (
                <div className="sp-sec-tasks" data-testid="space-tasks">
                  <div className="sp-sec-subh">{t("space.tasks")}</div>
                  <ul>
                    {openPlans.map(({ id, item }) => (
                      <li key={id} className={`sp-task-item st-${item.status}`}>
                        <span className="sp-task-mark" aria-hidden="true">
                          {item.status === "completed" ? "✓" : item.status === "in_progress" ? "●" : "○"}
                        </span>
                        <span>{item.text}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </details>
        )}
      </div>
    </section>
  );
}
