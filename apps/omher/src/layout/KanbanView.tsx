// Live 3-column Kanban board (Working / Needs you / Done) for Shape by Asking (`view: "kanban"`).
// Built from real store bots/threads/asks via `buildOverview`, and from the hosted Rooms' own state
// (`rooms.state`), so clicking any card jumps straight to that chat or room.
import { useEffect, useMemo, useState } from "react";
import { askText, getStore, pickRoomHost, selectAsks, selectSidebarBots, useStore } from "../state/store";
import { buildOverview, folderLeaf } from "../threads/overviewModel";
import { StatusGlyph } from "../threads/StatusGlyph";
import type { ThreadStatus } from "../threads/status";
import { shortTime } from "../app/time";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { plain } from "../sidebar/BotRow";
import { resolveRoomBot } from "../sidebar/RoomsSection";
import { AV, Avatar, LiveRing } from "../ui";
import { t, type Key } from "../i18n";
import type { KanbanColumn, LayoutConfig } from "./layoutConfig";
import { useServerMode } from "../app/remote";
import { kanbanVersionOk } from "../items/items";
import { RoomTask } from "./RoomTask";
import { watchKanbanRooms, type RoomSummary } from "./kanbanRooms";

interface BaseCardItem {
  id: string;
  column: KanbanColumn;
  status: ThreadStatus;
  title: string;
  subtitle: string;
  ts: number;
}

interface BotCardItem extends BaseCardItem {
  kind: "bot";
  botName: string;
  botDisplay: string;
  threadId: string | null;
  folder: string;
}

interface RoomCardItem extends BaseCardItem {
  kind: "room";
  roomId: string;
  members: string[];
}

type KanbanCardItem = BotCardItem | RoomCardItem;

/** An idle room older than this stays off the board, so old group chats do not pile up under Done. */
const ROOM_DONE_WINDOW_S = 24 * 60 * 60;

/** The room card's member stack shows this many faces; the rest collapse into a +N count. */
const ROOM_CARD_AVATARS = 3;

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
  onOpenRoom: (roomId: string) => void;
  onSwitchDefault: () => void;
}

export function KanbanView({ config, onOpenCard, onOpenRoom, onSwitchDefault }: KanbanViewProps) {
  const s = useStore();
  const [query, setQuery] = useState("");
  const host = useMemo(() => pickRoomHost(s.bots), [s.bots]);
  const hostName = s.conn === "open" && host?.status === "online" ? host.name : null;
  const localBots = useMemo(() => new Set(s.bots.filter((b) => !b.host).map((b) => b.name)), [s.bots]);
  const hello = useServerMode().mode === "local" && hostName && kanbanVersionOk(s.hello?.hermes.version) ? s.hello : null;
  const [roomStates, setRoomStates] = useState<Map<string, RoomSummary>>(() => new Map());

  // The Spaces tab does not mount the sidebar's RoomsSection, which normally loads the room list.
  useEffect(() => {
    if (hostName && config.sidebar.mode === "spaces-agents" && !s.roomsLoaded) {
      void getStore().actions.loadRooms(hostName, { quiet: true });
    }
  }, [hostName, config.sidebar.mode, s.roomsLoaded]);

  useEffect(() => {
    setRoomStates(new Map());
    if (!hostName || !s.rooms.length) return;
    const store = getStore();
    return watchKanbanRooms(hostName, s.rooms.map((r) => r.room_id), store.actions, () => store.getState().bots,
      (id, summary) => setRoomStates((old) => {
        const next = new Map(old);
        if (summary) next.set(id, summary);
        else next.delete(id);
        return next;
      }));
  }, [hostName, s.rooms]);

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
          kind: "bot",
          id: entry.key,
          column: col,
          status: entry.status,
          botName: group.bot.name,
          botDisplay,
          threadId: entry.row.thread,
          title: entry.row.title || t("thread.untitled"),
          subtitle,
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
        kind: "bot",
        id: `bot:${bot.name}`,
        column: col,
        status,
        botName: bot.name,
        botDisplay,
        threadId: null,
        title: botDisplay,
        subtitle,
        folder: "",
        ts: lastItem?.ts ?? 0,
      });
    }

    // 3. Hosted Multi-Bot Rooms: each room is one card in its own state (working / waiting on a person / idle).
    const nowSec = Date.now() / 1000;
    for (const r of s.rooms) {
      const st = roomStates.get(r.room_id);
      if (!st || r.disbanded) continue;
      const { status } = st;
      if (status === "done" && typeof r.updated_at === "number" && nowSec - r.updated_at > ROOM_DONE_WINDOW_S) continue;
      const roomTitle = st.name || r.name;
      const members = st.members.length > 0 ? st.members : r.members;
      const subtitle = status === "needs_you"
        ? st.action || t("rooms.blockedIdle")
        : st.member
          ? `${st.member} · ${t("rooms.statusWorking")}`
          : status === "done"
            ? t("rooms.statusReady")
            : t("rooms.statusWorking");
      if (needle && !matchesSearch(needle, roomTitle, subtitle)) {
        const memberMatch = members.some((member) => {
          const profile = resolveRoomBot(member, s.bots);
          const bot = s.bots.find((b) => b.name === profile);
          return matchesSearch(needle, member, profile, bot?.display_name);
        });
        if (!memberMatch) continue;
      }
      const col = statusToColumn(status);
      out[col].push({
        kind: "room",
        id: `room:${r.room_id}`,
        column: col,
        status,
        roomId: r.room_id,
        members,
        title: roomTitle,
        subtitle,
        ts: typeof r.updated_at === "number" ? r.updated_at : 0,
      });
    }

    for (const col of Object.keys(out) as KanbanColumn[]) {
      out[col].sort((a, b) => b.ts - a.ts);
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s.bots, s.ui.roster, s.threads, s.chats, s.unread, query, s.rooms, roomStates, s.ui.lang]);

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
                        data-kind={card.kind}
                        data-testid={`kanban-card-${card.id}`}
                        onClick={() =>
                          card.kind === "room" ? onOpenRoom(card.roomId) : onOpenCard(card.botName, card.threadId)
                        }
                      >
                        <div className="kb-card-top">
                          <StatusGlyph status={card.status} />
                          <span className="kb-card-title">{card.title}</span>
                          {card.ts > 0 && <span className="kb-card-time">{shortTime(card.ts)}</span>}
                        </div>
                        <div className={`kb-card-sub${card.status === "needs_you" ? " ask" : ""}`}>{card.subtitle}</div>
                        <div className="kb-card-foot">
                          {card.kind === "room" ? (
                            <>
                              {card.members.length > 0 && (
                                <span className="kb-avatars" data-testid="kb-card-avatars" aria-hidden="true">
                                  {card.members.slice(0, ROOM_CARD_AVATARS).map((m, idx) => {
                                    const bot = resolveRoomBot(m, s.bots);
                                    const key = `${m}-${idx}`;
                                    // LiveRing reserves one square. Keep the other faces in the stack's layout.
                                    return idx === 0 && card.status === "running" ? (
                                      <LiveRing key={key} on size={AV.xs} gap={2} testId="kb-room-ring" seed={card.roomId}>
                                        <Avatar bot={bot} size={AV.xs} />
                                      </LiveRing>
                                    ) : (
                                      <Avatar key={key} bot={bot} size={AV.xs} />
                                    );
                                  })}
                                </span>
                              )}
                              {card.members.length > ROOM_CARD_AVATARS && (
                                <span className="kb-av-more">+{card.members.length - ROOM_CARD_AVATARS}</span>
                              )}
                              <span className="kb-card-bot">{t("layout.kanbanRoomMembers", { n: card.members.length })}</span>
                              <span className="kb-card-folder">{t("layout.kanbanRoomTag")}</span>
                            </>
                          ) : (
                            <>
                              <Avatar bot={card.botName} size={AV.xs} />
                              <span className="kb-card-bot">{card.botDisplay}</span>
                              {card.folder && <span className="kb-card-folder">{card.folder}</span>}
                            </>
                          )}
                        </div>
                      </button>
                      {card.kind === "room" && hello?.hermes.home && (
                        <RoomTask key={JSON.stringify([hello.bridge, hello.hermes.home, card.roomId])}
                          bridge={hello.bridge} home={hello.hermes.home} room={card.roomId} title={card.title} localBots={localBots} />
                      )}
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
