import { createContext, useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";
import { t } from "../i18n";
import { useBoard } from "../items/board";
import { useBlockedAsks, useBoardNow, useBoardOn } from "../items/blocked";
import { DEFAULT_LEAD, getLayoutSnapshot, writeLayout, type LayoutConfig, type LeadConfig } from "../layout/layoutConfig";
import { buildSpaces } from "../spaces/spaceModel";
import { getStore, selectAsks, setLeadFocus, type AppState } from "../state/store";
import { threadStatus, type ThreadStatus } from "../threads/status";
import { anchor, bucketUpdates, spaceKey, threadCompletions } from "./model";

export interface Lane {
  bot: string;
  title: string;
  thread?: string;
  task?: string;
  status: ThreadStatus;
  ts: number;
  context?: string;
  project?: string;
}

export const states = ["needs_you", "running", "failed", "done"] as const;
export const focusLead = () => requestAnimationFrame(() =>
  document.querySelector<HTMLElement>('[data-testid="lead-chat"] [data-testid="composer"]')?.focus({ preventScroll: true }));

export function useLead(s: AppState, config: LayoutConfig) {
  const prefs = config.lead ?? DEFAULT_LEAD;
  const name = config.view === "lead" ? anchor(s.bots, prefs.pinnedBot) : null;
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState<Lane | null>(null);
  const [filter, setFilter] = useState<ThreadStatus | null>(null);
  const on = useBoardOn();
  useBoardNow(!!name && on);
  const read = useBoard();
  const blocked = useBlockedAsks();
  const board = on && read?.board?.state === "ok" ? read.board : null;
  const spaces = useMemo(() => name ? buildSpaces(s, [], [], [], { noProjectLabel: t("space.noProject") }) : [],
    [name, s.bots, s.projects, s.threads, s.chats, s.unread, s.ui.lang, s.ui.roster, s.ui.pinned]);
  const muted = useMemo(() => new Set(spaces.filter(sp => prefs.untrackedSpaces.includes(spaceKey(sp.id)))
    .flatMap(sp => sp.threads.map(entry => entry.key))), [spaces, prefs]);
  useLayoutEffect(() => {
    if (!name) return;
    setLeadFocus({ name, prefs, muted });
    return () => setLeadFocus(null);
  }, [name, prefs, muted]);

  // Selection owns the adjacent route. The primary chat is keyed only by its explicit pin.
  const close = useCallback(() => {
    if (!name) return;
    const store = getStore();
    if (store.getState().ui.panelOpen) store.actions.togglePanel(false);
    store.dispatch({ type: "select", bot: name });
    focusLead();
  }, [name]);
  useLayoutEffect(() => {
    if (!name) return;
    const store = getStore();
    const state = store.getState();
    if (state.selectedBot !== name || state.ui.view !== "chat" || state.ui.thread || !state.chats[name]?.loaded) {
      void store.actions.selectBot(name);
    }
  }, [name]);
  const peek = !!name && (s.ui.view !== "chat" || !!s.ui.thread || s.selectedBot !== name || s.ui.kanbanBoard);
  const showBoard = s.ui.view === "chat" && s.ui.kanbanBoard;
  const wasOpen = useRef(false);
  useLayoutEffect(() => {
    if (wasOpen.current && !peek && name) focusLead();
    wasOpen.current = peek;
    if (!showBoard) { setSelected(null); setFilter(null); }
  }, [showBoard, peek, name]);
  if (!name) return null;

  const tracked = new Set(s.bots.filter(bot => !prefs.untrackedBots.includes(bot.name) &&
    (bot.name === name || (!bot.host && prefs.multiBotScope === "all-tracked-local"))).map(bot => bot.name));
  const lanes: Lane[] = [];
  const updates: Lane[] = [];
  const asks = selectAsks(s);
  for (const bot of tracked) {
    const chat = s.chats[bot];
    const status = threadStatus({ running: !!chat?.turn || (!chat?.loaded && !!s.bots.find(b => b.name === bot)?.running),
      asks: asks.filter(a => a.bot === bot).length, lastOutcome: chat?.lastTurn?.outcome ?? null });
    if (status !== "idle") lanes.push({ bot, status, title: `@${bot}`, ts: 0 });
  }
  for (const sp of spaces) {
    for (const { key, bot, row, status, chat, previewTs } of sp.threads) {
      if (!tracked.has(bot.name) || muted.has(key)) continue;
      const lane = { bot: bot.name, title: row.title || t("thread.untitled"), thread: row.thread, project: sp.name };
      if (status !== "idle") lanes.push({ ...lane, status: status === "waiting" ? "running" : status, ts: previewTs });
      // Keep distinct completions even when the same thread has started another turn.
      if (chat) for (const ts of threadCompletions(chat.items)) updates.push({ ...lane, status: "done", ts });
    }
  }
  const waiting = new Set(blocked.map(a => a.task));
  if (board && !prefs.untrackedSpaces.includes(board.board)) {
    for (const task of board.tasks) {
      if (!tracked.has(task.assignee) || task.status === "archived") continue;
      const status = waiting.has(task.id) ? "needs_you" : task.evidence === "failed" ? "failed"
        : task.status === "done" || task.status === "running" ? task.status : "idle";
      lanes.push({ bot: task.assignee, title: task.title, task: task.id, status, project: board.board,
        context: task.block_reason, ts: task.completed_at ?? task.updated_at ?? 0 });
    }
  }
  for (const lane of lanes) if (lane.status === "done" && lane.task && lane.ts > 0) updates.push(lane);
  const groups = bucketUpdates(s.chats[name]?.items ?? [], updates);
  const briefs = lanes.filter(l => l.task && l.status === "needs_you");
  const counts = states.map(status => ({ status, n: lanes.filter(l => l.status === status).length })).filter(c => c.n);
  function save(change: Partial<LeadConfig>) {
    const current = getLayoutSnapshot().config;
    if (current.view !== "lead") return;
    setFailed(false);
    void writeLayout({ ...current, lead: { ...(current.lead ?? DEFAULT_LEAD), ...change } }).catch(() => setFailed(true));
  }
  function openBoard(status: ThreadStatus | null = null, task: Lane | null = null) {
    setFilter(status);
    setSelected(task);
    const a = getStore().actions;
    a.showWorkspace();
    a.setKanbanBoard(true);
  }
  function open(lane: Lane) {
    const a = getStore().actions;
    if (lane.task) openBoard(null, lane);
    else if (lane.thread) void a.openThread(lane.bot, lane.thread);
    else void a.selectBot(lane.bot);
  }
  return { name, peek, showBoard, prefs, save, failed, close, openBoard, open, spaces, tracked, muted,
    lanes, groups, briefs, counts, filter, selected: selected && lanes.find(l => l.task === selected.task && l.project === selected.project) };
}

export type Lead = NonNullable<ReturnType<typeof useLead>>;
export const LeadContext = createContext<Lead | null>(null);
