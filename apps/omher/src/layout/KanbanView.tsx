// Live 3-column Kanban board (Working / Needs you / Done) for Shape by Asking (`view: "kanban"`).
// Built from real store bots/threads/asks via `buildOverview` so clicking any card jumps straight to that chat.
import { useMemo, useState } from "react";
import { askText, selectAsks, selectSidebarBots, useStore } from "../state/store";
import { buildOverview, folderLeaf } from "../threads/overviewModel";
import { StatusGlyph } from "../threads/StatusGlyph";
import type { ThreadStatus } from "../threads/status";
import { shortTime } from "../app/time";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { plain } from "../sidebar/BotRow";
import { Avatar } from "../ui";
import { t, type Key } from "../i18n";
import type { KanbanColumn, LayoutConfig } from "./layoutConfig";

interface KanbanCardItem {
  id: string;
  column: KanbanColumn;
  status: ThreadStatus;
  botName: string;
  botDisplay: string;
  threadId: string | null;
  title: string;
  subtitle: string;
  isAsk: boolean;
  folder: string;
  ts: number;
}

const COLUMN_LABEL: Record<KanbanColumn, Key> = {
  working: "layout.kanbanColWorking",
  needs_you: "layout.kanbanColNeeds",
  done: "layout.kanbanColDone",
};

function statusToColumn(st: ThreadStatus): KanbanColumn {
  if (st === "needs_you") return "needs_you";
  if (st === "running" || st === "waiting") return "working";
  return "done";
}

interface KanbanViewProps {
  config: LayoutConfig;
  onOpenCard: (botName: string, threadId: string | null) => void;
  onSwitchDefault: () => void;
}

export function KanbanView({ config, onOpenCard, onSwitchDefault }: KanbanViewProps) {
  const s = useStore();
  const [query, setQuery] = useState("");

  const columns = config.kanban.columns.length > 0 ? config.kanban.columns : (["working", "needs_you", "done"] as KanbanColumn[]);

  const buckets = useMemo(() => {
    const out: Record<KanbanColumn, KanbanCardItem[]> = {
      working: [],
      needs_you: [],
      done: [],
    };
    const needle = searchKey(query.trim());

    // 1. All live threads from `buildOverview` (reuses exact status, ask, liveStep & preview computation).
    const overview = buildOverview(s, "all", query);
    const botsWithThreadCards = new Set<string>();
    for (const group of overview.groups) {
      botsWithThreadCards.add(group.bot.name);
      const botDisplay = group.bot.display_name || group.bot.name;
      for (const entry of group.entries) {
        const col = statusToColumn(entry.status);
        const subtitle =
          entry.status === "needs_you" && entry.ask
            ? entry.ask
            : entry.status === "running" && entry.liveStep
              ? entry.liveStep
              : entry.previewText;
        out[col].push({
          id: entry.key,
          column: col,
          status: entry.status,
          botName: group.bot.name,
          botDisplay,
          threadId: entry.row.thread,
          title: entry.row.title || t("thread.untitled"),
          subtitle,
          isAsk: entry.status === "needs_you",
          folder: folderLeaf(entry.row.cwd),
          ts: entry.previewTs,
        });
      }
    }

    // 2. Bots' main chats (when running, awaiting answer, or bots that have no threads yet).
    const asksByBot = new Map<string, string>();
    for (const a of selectAsks(s)) {
      if (!a.bot.startsWith("fold:")) asksByBot.set(a.bot, plain(askText(a.item)));
    }
    for (const bot of selectSidebarBots(s)) {
      const chat = s.chats[bot.name];
      const ask = asksByBot.get(bot.name) ?? null;
      const mainRunning = !!chat?.turn || (!!bot.running && !botsWithThreadCards.has(bot.name));
      const mainWaiting = !mainRunning && (chat?.bgWaiting ?? 0) > 0;
      const hasThreads = (s.threads[bot.name]?.length ?? 0) > 0;
      if (!ask && !mainRunning && !mainWaiting && hasThreads) continue;

      const botDisplay = bot.display_name || bot.name;
      const status: ThreadStatus = ask
        ? "needs_you"
        : mainRunning
          ? "running"
          : mainWaiting
            ? "waiting"
            : chat?.lastTurn?.outcome === "error"
              ? "failed"
              : chat?.lastTurn
                ? "done"
                : "idle";
      const lastItem = chat?.items?.length ? chat.items[chat.items.length - 1] : undefined;
      const rawPreview =
        ask ??
        (chat?.turn?.status ? plain(chat.turn.status) : "") ??
        "";
      const fallbackPreview =
        lastItem && (lastItem.kind === "assistant" || lastItem.kind === "user")
          ? plain(lastItem.text)
          : t("layout.kanbanMainChat");
      const subtitle = rawPreview || fallbackPreview;
      if (needle && !matchesSearch(needle, botDisplay, bot.name, subtitle)) continue;

      const col = statusToColumn(status);
      out[col].push({
        id: `bot:${bot.name}`,
        column: col,
        status,
        botName: bot.name,
        botDisplay,
        threadId: null,
        title: botDisplay,
        subtitle,
        isAsk: status === "needs_you",
        folder: "",
        ts: lastItem?.ts ?? 0,
      });
    }

    for (const col of Object.keys(out) as KanbanColumn[]) {
      out[col].sort((a, b) => b.ts - a.ts);
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s.bots, s.ui.roster, s.threads, s.chats, s.unread, query]);

  return (
    <section className="kb" data-testid="kanban-view">
      <header className="kb-head">
        <span className="kb-head-title">{t("layout.kanbanTitle")}</span>
        <span className="kb-head-sub">{t("layout.kanbanSub")}</span>
        <input
          type="search"
          className="kb-search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t("layout.kanbanSearch")}
          aria-label={t("layout.kanbanSearch")}
          data-testid="kanban-search"
        />
        <button
          type="button"
          className="kb-switch-btn"
          onClick={onSwitchDefault}
          data-testid="kanban-default-btn"
        >
          {t("layout.kanbanDefault")}
        </button>
      </header>

      <div
        className="kb-board"
        style={{ ["--kb-cols" as string]: String(columns.length) }}
        data-testid="kanban-board"
      >
        {columns.map((col) => {
          const cards = buckets[col];
          return (
            <div key={col} className="kb-col" data-testid={`kanban-col-${col}`}>
              <div className="kb-col-head">
                <span className={`kb-col-dot ${col}`} aria-hidden="true" />
                <span>{t(COLUMN_LABEL[col])}</span>
                <span className="kb-col-count">{cards.length}</span>
              </div>
              {cards.length === 0 ? (
                <div className="kb-empty">{t("layout.kanbanEmpty")}</div>
              ) : (
                <ul className="kb-list">
                  {cards.map((card) => (
                    <li key={card.id}>
                      <button
                        type="button"
                        className="kb-card"
                        data-col={col}
                        data-testid={`kanban-card-${card.id}`}
                        onClick={() => onOpenCard(card.botName, card.threadId)}
                      >
                        <div className="kb-card-top">
                          <StatusGlyph status={card.status} />
                          <span className="kb-card-title">{card.title}</span>
                          {card.ts > 0 && <span className="kb-card-time">{shortTime(card.ts)}</span>}
                        </div>
                        <div className={`kb-card-sub${card.isAsk ? " ask" : ""}`}>{card.subtitle}</div>
                        <div className="kb-card-foot">
                          <Avatar bot={card.botName} size={15} />
                          <span className="kb-card-bot">{card.botDisplay}</span>
                          {card.folder && <span className="kb-card-folder">{card.folder}</span>}
                        </div>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
