// At-a-glance multi-bot threads overview: every bot's threads grouped side-by-side with live progress, hover peek,
// right-side detail inspector on click, and direct jump into the thread conversation on double-click / Enter / Open.
// Read-only over existing store state (no new bridge RPCs). Elapsed timers are isolated so the board never recomputes on 1s ticks.
import { memo, useCallback, useEffect, useMemo, useState, type KeyboardEvent, type MouseEvent } from "react";
import { useStore } from "../state/store";
import { shortTime } from "../app/time";
import { liveSpan } from "../lib/runs";
import { useNow } from "../elsewhere/useNow";
import { DoneMark } from "../sidebar/BotRow";
import { doneMark, isStalled, quietMinutes } from "../state/workStatus";
import { t } from "../i18n";
import { AV, Avatar, CloseIcon, IconButton } from "../ui";
import { HarnessStack } from "../harness/HarnessMark";
import { StatusGlyph } from "./StatusGlyph";
import { PrMark, shownPrs, useThreadPrs } from "./ThreadPrs";
import type { ThreadPr } from "./prs";
import { buildOverview, folderLeaf, type OverviewCounts, type OverviewFilter, type ThreadOverviewEntry } from "./overviewModel";
import type { ThreadStatus } from "./status";
import "../pages/pages.css";
import "../tasks/tasks.css";
import "./overview.css";

const FILTERS = [
  { id: "all", label: "threads.ov.filterAll" },
  { id: "active", label: "threads.ov.filterActive" },
  { id: "needs_you", label: "threads.ov.filterNeeds" },
  { id: "unread", label: "threads.ov.filterUnread" },
  { id: "done", label: "threads.ov.filterDone" },
] as const satisfies readonly { id: OverviewFilter; label: Parameters<typeof t>[0] }[];

function filterCount(counts: OverviewCounts, id: OverviewFilter): number {
  switch (id) {
    case "all":
      return counts.total;
    case "active":
      return counts.working + counts.needs;
    case "needs_you":
      return counts.needs;
    case "unread":
      return counts.unread;
    case "done":
      return counts.done;
  }
}

function statusLabel(st: ThreadStatus): string {
  switch (st) {
    case "needs_you":
      return t("thread.st.needs");
    case "running":
      return t("thread.st.running");
    case "waiting":
      return t("thread.st.waiting");
    case "done":
      return t("thread.st.done");
    case "failed":
      return t("thread.st.failed");
    default:
      return t("thread.st.idle");
  }
}

function stepMark(step: { endedAt?: number; ok?: boolean; error?: string }): { glyph: string; cls: string } {
  if (step.endedAt === undefined) return { glyph: "○", cls: "run" };
  if (step.error || step.ok === false) return { glyph: "✗", cls: "err" };
  return { glyph: "✓", cls: "ok" };
}

function ArrowRightIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3.5 8h9M8.5 4l4 4-4 4" />
    </svg>
  );
}

function PlusIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
      <path d="M8 3.5v9M3.5 8h9" />
    </svg>
  );
}

/** Isolated 1-second timer so live ticking never re-renders sibling cards or rebuilds the overview model. */
const ElapsedSpan = memo(function ElapsedSpan({ startedAt, className }: { startedAt: number; className?: string }) {
  const nowMs = useNow(true, 1_000);
  return <span className={className}>{liveSpan(Math.max(0, (nowMs - startedAt) / 1000))}</span>;
});

/** Isolated stall badge ticking every 30s only for running threads. */
const StallNote = memo(function StallNote({ chat }: { chat: ThreadOverviewEntry["chat"] }) {
  const nowMs = useNow(!!chat?.turn, 30_000);
  if (!chat || !isStalled(chat, nowMs)) return null;
  return <span className="th-ov-stalled">{t("work.nowQuiet", { m: quietMinutes(chat, nowMs) })}</span>;
});

type HoverState = { key: string; x: number; y: number };

interface ThreadCardProps {
  entry: ThreadOverviewEntry;
  pr: ThreadPr | undefined;
  remote: boolean;
  isSelected: boolean;
  onSelect: (key: string) => void;
  onOpen: (entry: ThreadOverviewEntry) => void;
  onHover: (entry: ThreadOverviewEntry, e: MouseEvent<HTMLElement>) => void;
  onLeave: (key: string) => void;
}

const ThreadCard = memo(function ThreadCard({
  entry,
  pr,
  remote,
  isSelected,
  onSelect,
  onOpen,
  onHover,
  onLeave,
}: ThreadCardProps) {
  const title = entry.row.title || t("thread.untitled");
  const done = entry.status === "needs_you" || entry.startedAtMs !== null ? null : doneMark(entry.chat, Date.now());
  const leaf = folderLeaf(entry.row.cwd);
  const subText =
    entry.status === "needs_you" && entry.ask
      ? entry.ask
      : entry.status === "running" && entry.liveStep
        ? entry.liveStep
        : entry.previewText;
  const subCls = entry.status === "needs_you" ? "ask" : entry.status === "running" ? "live" : "";

  const onKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === "Enter") {
      e.preventDefault();
      onOpen(entry);
    }
  };

  return (
    <li>
      <div
        role="button"
        tabIndex={0}
        className={`th-ov-card${isSelected ? " selected" : ""}`}
        data-state={entry.status}
        data-testid={`threads-ov-card-${entry.row.thread}`}
        onClick={() => onSelect(entry.key)}
        onDoubleClick={() => onOpen(entry)}
        onKeyDown={onKeyDown}
        onMouseEnter={(e) => onHover(entry, e)}
        onMouseLeave={() => onLeave(entry.key)}
      >
        <div className="th-ov-card-top">
          <StatusGlyph status={entry.status} />
          <span className="th-ov-card-title">{title}</span>
          {entry.status === "needs_you" ? (
            <span className="th-ov-needs-pill">{t("thread.st.needs")}</span>
          ) : entry.unread > 0 ? (
            <span className="th-ov-unread" aria-label={t("thread.unread", { n: entry.unread })}>
              {entry.unread}
            </span>
          ) : null}
          {entry.status !== "needs_you" && entry.startedAtMs !== null ? (
            <ElapsedSpan startedAt={entry.startedAtMs} className="th-ov-card-time" />
          ) : done ? (
            <DoneMark
              done={done}
              testId={`threads-ov-done-${entry.row.thread}`}
              slotId={`ov:${entry.key}`}
              className="th-ov-card-time"
            />
          ) : entry.status !== "needs_you" && entry.previewTs > 0 ? (
            <span className="th-ov-card-time">{shortTime(entry.previewTs)}</span>
          ) : null}
          <button
            type="button"
            className="th-ov-jump"
            aria-label={t("threads.ov.openChat")}
            title={t("threads.ov.openChat")}
            data-testid={`threads-ov-jump-${entry.row.thread}`}
            onClick={(e) => {
              e.stopPropagation();
              onOpen(entry);
            }}
          >
            <ArrowRightIcon />
          </button>
        </div>

        <div className={`th-ov-card-sub ${subCls}`}>{subText}</div>

        {(leaf || entry.plan || pr || entry.harnesses.length > 0 || entry.startedAtMs !== null) && (
          <div className="th-ov-card-foot">
            {leaf && <span className="th-ov-folder" title={entry.row.cwd}>{leaf}</span>}
            {entry.plan && (
              <span className="th-ov-plan" data-testid={`threads-ov-plan-${entry.row.thread}`}>
                <span className="th-ov-plan-track" aria-hidden="true">
                  <span
                    className="th-ov-plan-fill"
                    style={{ width: `${Math.round((entry.plan.done / Math.max(entry.plan.total, 1)) * 100)}%` }}
                  />
                </span>
                <span>{entry.plan.done}/{entry.plan.total}</span>
              </span>
            )}
            {entry.startedAtMs !== null && <StallNote chat={entry.chat} />}
            {entry.harnesses.length > 0 && <HarnessStack items={entry.harnesses} />}
            {pr && <PrMark pr={pr} remote={remote} />}
          </div>
        )}
      </div>
    </li>
  );
});

export function ThreadsOverview() {
  const s = useStore();
  const prs = useThreadPrs();
  const [filter, setFilter] = useState<OverviewFilter>("all");
  const [query, setQuery] = useState("");
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [hover, setHover] = useState<HoverState | null>(null);

  const data = useMemo(
    () => buildOverview(s, filter, query),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [s.bots, s.ui.roster, s.threads, s.chats, s.unread, filter, query],
  );

  const entriesByKey = useMemo(() => {
    const map = new Map<string, ThreadOverviewEntry>();
    for (const g of data.groups) for (const e of g.entries) map.set(e.key, e);
    return map;
  }, [data.groups]);

  // Trigger PR cache reads only when the set of visible threads actually changes.
  useEffect(() => {
    if (!data.visibleKey) return;
    for (const g of data.groups) {
      for (const e of g.entries) prs.show(g.bot.name, e.row.thread);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.visibleKey, prs]);

  const selected = selectedKey ? (entriesByKey.get(selectedKey) ?? null) : null;
  const hovered = hover && hover.key !== selectedKey ? (entriesByKey.get(hover.key) ?? null) : null;

  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        if (selectedKey) {
          setSelectedKey(null);
          e.preventDefault();
        } else {
          s.closeSettings();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedKey, s]);

  const handleSelect = useCallback((key: string) => {
    setSelectedKey((prev) => (prev === key ? null : key));
  }, []);

  const openThread = useCallback(
    (entry: ThreadOverviewEntry) => {
      setHover(null);
      void s.openThread(entry.bot.name, entry.row.thread);
    },
    [s],
  );

  const onCardHover = useCallback((entry: ThreadOverviewEntry, e: MouseEvent<HTMLElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const peekW = 320;
    const x = rect.right + 12 + peekW < window.innerWidth ? rect.right + 10 : Math.max(12, rect.left - peekW - 10);
    const y = Math.min(Math.max(12, rect.top), Math.max(12, window.innerHeight - 250));
    setHover({ key: entry.key, x, y });
  }, []);

  const onCardLeave = useCallback((key: string) => {
    setHover((h) => (h?.key === key ? null : h));
  }, []);

  const toggleStatFilter = (target: OverviewFilter) => {
    setFilter((prev) => (prev === target ? "all" : target));
  };

  const selectedMsgCount = selected ? Math.max(selected.row.message_count, selected.recent.length) : 0;

  return (
    <section className="pg" data-testid="threads-overview">
      <header className="head pg-head th-ov-head">
        <span className="head-name">{t("threads.ov.title")}</span>
        <span className="th-ov-stats">
          <button
            type="button"
            className={`th-ov-stat${filter === "all" ? " active" : ""}`}
            onClick={() => setFilter("all")}
          >
            {t("threads.ov.count", { n: data.counts.total })}
          </button>
          {data.counts.working > 0 && (
            <button
              type="button"
              className={`th-ov-stat working${filter === "active" ? " active" : ""}`}
              onClick={() => toggleStatFilter("active")}
              data-testid="threads-ov-working"
            >
              <span className="th-ov-dot" aria-hidden="true" />
              {t("threads.ov.workingCount", { n: data.counts.working })}
            </button>
          )}
          {data.counts.needs > 0 && (
            <button
              type="button"
              className={`th-ov-stat needs${filter === "needs_you" ? " active" : ""}`}
              onClick={() => toggleStatFilter("needs_you")}
              data-testid="threads-ov-needs"
            >
              <span className="th-ov-dot" aria-hidden="true" />
              {t("threads.ov.needsCount", { n: data.counts.needs })}
            </button>
          )}
        </span>
        <span className="th-ov-head-spacer" />
        <IconButton label={t("tasks.close")} onClick={() => s.closeSettings()} data-testid="threads-ov-close">
          <CloseIcon />
        </IconButton>
      </header>

      <div className="th-ov-bar">
        <div className="tk-seg" role="tablist" aria-label={t("threads.ov.title")}>
          {FILTERS.map((f) => {
            const n = filterCount(data.counts, f.id);
            return (
              <button
                key={f.id}
                type="button"
                role="tab"
                aria-selected={filter === f.id}
                className={filter === f.id ? "on" : ""}
                onClick={() => setFilter(f.id)}
                data-testid={`threads-ov-filter-${f.id}`}
              >
                {t(f.label)}
                {n > 0 && <span className="th-ov-tab-n">{n}</span>}
              </button>
            );
          })}
        </div>
        <input
          type="search"
          className="th-ov-search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t("threads.ov.search")}
          aria-label={t("threads.ov.search")}
          data-testid="threads-ov-search"
        />
      </div>

      <div className={`th-ov-body${selected ? " has-detail" : ""}`}>
        <div className="th-ov-scroll">
          {data.counts.total === 0 ? (
            <div className="th-ov-empty" data-testid="threads-ov-empty">{t("threads.ov.empty")}</div>
          ) : data.groups.length === 0 ? (
            <div className="th-ov-empty" data-testid="threads-ov-nomatch">{t("threads.ov.noMatch")}</div>
          ) : (
            <div className="th-ov-grid">
              {data.groups.map((group) => {
                const botName = group.bot.display_name || group.bot.name;
                const remote = !!group.bot.host;
                return (
                  <div key={group.bot.name} className="th-ov-bot" data-testid={`threads-ov-bot-${group.bot.name}`}>
                    <div className="th-ov-bot-head">
                      <button
                        type="button"
                        className="th-ov-bot-btn"
                        title={t("threads.ov.openMain")}
                        onClick={() => void s.selectBot(group.bot.name)}
                      >
                        <Avatar bot={group.bot.name} size={AV.sm} />
                        <span className="th-ov-bot-name">{botName}</span>
                        <span className={`th-ov-online${group.bot.status === "offline" ? " off" : ""}`} aria-hidden="true" />
                      </button>
                      <span className="th-ov-bot-meta">
                        {group.mainRunning && <span className="th-ov-main-live">{t("threads.ov.mainLive")}</span>}
                        <span>{group.entries.length}</span>
                      </span>
                      {group.bot.status !== "offline" && (
                        <button
                          type="button"
                          className="th-ov-add"
                          aria-label={t("thread.newWith", { name: botName })}
                          title={t("thread.newWith", { name: botName })}
                          onClick={() => void s.newThread(group.bot.name)}
                        >
                          <PlusIcon />
                        </button>
                      )}
                    </div>

                    <ul className="th-ov-list">
                      {group.entries.map((entry) => (
                        <ThreadCard
                          key={entry.key}
                          entry={entry}
                          pr={shownPrs(entry.chat?.items, prs.get(group.bot.name, entry.row.thread))[0]}
                          remote={remote}
                          isSelected={selectedKey === entry.key}
                          onSelect={handleSelect}
                          onOpen={openThread}
                          onHover={onCardHover}
                          onLeave={onCardLeave}
                        />
                      ))}
                    </ul>
                  </div>
                );
              })}
            </div>
          )}

          {data.emptyBots.length > 0 && (
            <div className="th-ov-idle-strip" data-testid="threads-ov-idle-bots">
              <span className="th-ov-idle-label">{t("threads.ov.idleBots")}</span>
              {data.emptyBots.map((b) => {
                const name = b.display_name || b.name;
                return (
                  <span key={b.name} className="th-ov-idle-chip">
                    <button
                      type="button"
                      className="th-ov-idle-chip-btn"
                      title={t("threads.ov.openMain")}
                      onClick={() => void s.selectBot(b.name)}
                    >
                      <Avatar bot={b.name} size={AV.xs} />
                      <span>{name}</span>
                    </button>
                    <button
                      type="button"
                      className="th-ov-add"
                      aria-label={t("thread.newWith", { name })}
                      title={t("thread.newWith", { name })}
                      onClick={() => void s.newThread(b.name)}
                    >
                      <PlusIcon />
                    </button>
                  </span>
                );
              })}
            </div>
          )}
        </div>

        {selected && (
          <aside className="th-ov-detail" data-testid="threads-ov-detail">
            <div className="th-ov-detail-head">
              <div className="th-ov-detail-top">
                <StatusGlyph status={selected.status} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="th-ov-detail-title">{selected.row.title || t("thread.untitled")}</div>
                  <div className="th-ov-detail-bot">
                    <Avatar bot={selected.bot.name} size={AV.xs} />
                    <span>{selected.bot.display_name || selected.bot.name}</span>
                    <span>·</span>
                    <span>{statusLabel(selected.status)}</span>
                    {selected.startedAtMs !== null && (
                      <>
                        <span>·</span>
                        <ElapsedSpan startedAt={selected.startedAtMs} />
                      </>
                    )}
                  </div>
                </div>
                <IconButton label={t("threads.ov.closeDetail")} onClick={() => setSelectedKey(null)}>
                  <CloseIcon />
                </IconButton>
              </div>
              <div className="th-ov-detail-actions">
                <button
                  type="button"
                  className="th-ov-primary"
                  onClick={() => openThread(selected)}
                  data-testid="threads-ov-open-chat"
                >
                  <span>{t("threads.ov.openChat")}</span>
                  <ArrowRightIcon />
                </button>
                {selected.status === "running" && (
                  <button
                    type="button"
                    className="th-ov-secondary danger"
                    onClick={() => void s.threadInterrupt(selected.bot.name, selected.row.thread)}
                    data-testid="threads-ov-stop"
                  >
                    {t("threads.ov.stop")}
                  </button>
                )}
              </div>
            </div>

            <div className="th-ov-detail-body">
              <dl className="th-ov-kv">
                {selected.row.cwd && (
                  <>
                    <dt>{t("threads.ov.folder")}</dt>
                    <dd title={selected.row.cwd}>{selected.row.cwd}</dd>
                  </>
                )}
                {(selected.chat?.model || selected.bot.model) && (
                  <>
                    <dt>{t("threads.ov.model")}</dt>
                    <dd>{selected.chat?.model || selected.bot.model}</dd>
                  </>
                )}
                {selectedMsgCount > 0 && (
                  <>
                    <dt>{t("threads.ov.messageCount")}</dt>
                    <dd>{t("threads.ov.messages", { n: selectedMsgCount })}</dd>
                  </>
                )}
              </dl>

              {selected.status === "needs_you" && selected.ask && (
                <div className="th-ov-sec">
                  <span className="th-ov-sec-h">{t("threads.ov.pendingAsk")}</span>
                  <div className="th-ov-ask-box">{selected.ask}</div>
                </div>
              )}

              {selected.plan && (
                <div className="th-ov-sec">
                  <div className="th-ov-sec-row">
                    <span className="th-ov-sec-h">
                      {t("threads.ov.planProgress", { done: selected.plan.done, total: selected.plan.total })}
                    </span>
                    <span className="th-ov-plan-track" aria-hidden="true">
                      <span
                        className="th-ov-plan-fill"
                        style={{ width: `${Math.round((selected.plan.done / Math.max(selected.plan.total, 1)) * 100)}%` }}
                      />
                    </span>
                  </div>
                  <ul className="th-ov-plan-list">
                    {selected.plan.items.map((item, idx) => (
                      <li key={idx} className={`th-ov-plan-item${item.status === "completed" ? " done" : ""}`}>
                        <span>{item.status === "completed" ? "✓" : item.status === "in_progress" ? "●" : "○"}</span>
                        <span>{item.text}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {selected.steps.length > 0 && (
                <div className="th-ov-sec">
                  <span className="th-ov-sec-h">{t("threads.ov.steps")}</span>
                  {selected.steps.map((step) => {
                    const m = stepMark(step);
                    return (
                      <div key={step.id} className="th-ov-step">
                        <span className={`th-ov-step-mark ${m.cls}`}>{m.glyph}</span>
                        <span className="th-ov-step-text">
                          {step.detail ? `${step.name} · ${step.detail}` : step.name}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}

              {selected.harnesses.length > 0 && (
                <div className="th-ov-sec">
                  <span className="th-ov-sec-h">{t("threads.ov.subagents")}</span>
                  <HarnessStack items={selected.harnesses} />
                </div>
              )}

              <div className="th-ov-sec">
                <span className="th-ov-sec-h">{t("threads.ov.recent")}</span>
                {selected.recent.length > 0 ? (
                  selected.recent.map((msg) => (
                    <div key={msg.id} className="th-ov-msg">
                      <div className="th-ov-msg-head">
                        <span>{msg.role === "user" ? t("thread.you") : selected.bot.display_name || selected.bot.name}</span>
                        {msg.ts > 0 && <span>{shortTime(msg.ts)}</span>}
                      </div>
                      <div className="th-ov-msg-text">{msg.text}</div>
                    </div>
                  ))
                ) : (
                  <div className="th-ov-card-sub">
                    {selected.chat?.loaded ? t("thread.empty") : t("threads.ov.notLoaded")}
                  </div>
                )}
              </div>
            </div>
          </aside>
        )}
      </div>

      {hovered && hover && (
        <div
          className="th-ov-peek"
          style={{ left: hover.x, top: hover.y }}
          role="tooltip"
          data-testid="threads-ov-peek"
        >
          <div className="th-ov-peek-head">
            <StatusGlyph status={hovered.status} />
            <span className="th-ov-peek-title">{hovered.row.title || t("thread.untitled")}</span>
          </div>
          <div className="th-ov-peek-meta">
            <span>{hovered.bot.display_name || hovered.bot.name}</span>
            <span>·</span>
            <span>{statusLabel(hovered.status)}</span>
            {hovered.startedAtMs !== null && (
              <>
                <span>·</span>
                <ElapsedSpan startedAt={hovered.startedAtMs} />
              </>
            )}
            {hovered.row.cwd && (
              <>
                <span>·</span>
                <span className="th-ov-folder">{folderLeaf(hovered.row.cwd)}</span>
              </>
            )}
          </div>
          {hovered.plan && (
            <div className="th-ov-plan">
              <span className="th-ov-plan-track" aria-hidden="true">
                <span
                  className="th-ov-plan-fill"
                  style={{ width: `${Math.round((hovered.plan.done / Math.max(hovered.plan.total, 1)) * 100)}%` }}
                />
              </span>
              <span>{t("threads.ov.planProgress", { done: hovered.plan.done, total: hovered.plan.total })}</span>
            </div>
          )}
          <div className={`th-ov-peek-line${hovered.status === "needs_you" ? " ask" : ""}`}>
            {hovered.status === "needs_you" && hovered.ask
              ? hovered.ask
              : hovered.liveStep || hovered.previewText}
          </div>
          {hovered.steps.length > 0 && (
            <div className="th-ov-peek-steps">
              {hovered.steps.slice(-3).map((step) => {
                const m = stepMark(step);
                return (
                  <div key={step.id} className="th-ov-step">
                    <span className={`th-ov-step-mark ${m.cls}`}>{m.glyph}</span>
                    <span className="th-ov-step-text">
                      {step.detail ? `${step.name} · ${step.detail}` : step.name}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
          <div className="th-ov-peek-hint">{t("threads.ov.dblClickHint")}</div>
        </div>
      )}
    </section>
  );
}
