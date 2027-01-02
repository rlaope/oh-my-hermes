// Details panel: who the bot is, where it is right now (this chat + read-only sessions elsewhere),
// and its routines from cron. Nothing here writes to another session.
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { SlotProps } from "../features";
import type { ReactNode as JSXChild } from "react";
import type { Away, Bot, Routine } from "../lib/protocol";
import { replyChipFor, useStore } from "../state/store";
import { openExternal } from "../lib/openExternal";
import { shortTime } from "../app/time";
import { AV, Avatar, CloseIcon, IconButton, OmherMark, SourceIcon } from "../ui";
import { awayTime, cadence, isFailure, nextRun, sourceList, sourceName, statusText } from "./format";
import {
  DiffTab,
  onPanelRowDoubleClick,
  onPanelRowPointerDown,
  PanelMaxButton,
  usePanelRowSweep,
  ScheduleTab,
  TAB_ICON,
  TABS,
  TerminalTab,
  WorktreesTab,
  type PanelTab,
} from "./PanelTabs";
import { useNow } from "./useNow";
import { RunsTab } from "../runs/RunsTab";
import { RollbackTab } from "./RollbackTab";
import { SubagentsTab } from "./SubagentsTab";
import { BotDesktopCard } from "./BotDesktopCard";
import { DetailsOverview, type DetailsToolKind } from "./DetailsOverview";
import { FilesTab } from "../files/FilesTab";
import { CodeGraphTab } from "../codegraph/CodeGraphTab";
import { PullRequestTab } from "./PullRequestTab";
import { useNarrow } from "../app/narrow";
import { SessionToolsBar } from "../chat/parts/SessionToolsBar";
import { NeedsTab, useNeedsCount } from "../needs/NeedsTab";
import { useHerPrefs } from "../her/prefs";
import { markTabPicked } from "../chat/parts/PanelButton";
import "./elsewhere.css";
import { t as tr } from "../i18n";
import { useLinger } from "../app/useLinger";

// oh-my-her's tab: its own chunk (three.js loads inside it, the first time she is drawn)
const HerTab = lazy(() => import("../her/HerDock").then((m) => ({ default: m.HerTab })));

export const slot = "detailsPanel";

const SHOW = 6;
const DOCKED_KEY = "omher.panelDocked";

function readDocked(): boolean {
  try {
    return typeof sessionStorage !== "undefined" && sessionStorage.getItem(DOCKED_KEY) === "1";
  } catch {
    return false;
  }
}

function writeDocked(v: boolean): void {
  try {
    if (typeof sessionStorage === "undefined") return;
    if (v) sessionStorage.setItem(DOCKED_KEY, "1");
    else sessionStorage.removeItem(DOCKED_KEY);
  } catch {
    /* ignore storage errors */
  }
}

export default function DetailsPanel({ bot, open, onClose }: SlotProps["detailsPanel"]) {
  const s = useStore();
  const her = useHerPrefs();
  const narrow = useNarrow();
  const tab = !narrow && (s.ui.panelTab === "files" || s.ui.panelTab === "pr") ? "details" : s.ui.panelTab;
  // a tab's content stays mounted while the panel narrows shut (app.css --dur-panel) and fades with it, so the graph
  // does not vanish a frame before an empty panel slides away
  const shown = useLinger(open, 320);
  const [diffPath, setDiffPath] = useState<string | null>(null);
  const [docked, setDockedState] = useState<boolean>(readDocked);
  const setDocked = useCallback((v: boolean) => {
    writeDocked(v);
    setDockedState(v);
  }, []);
  const panelRef = useRef<HTMLDivElement>(null);
  const morphFrom = useRef<{ rect: DOMRect; mode: "overview" | "sidebar" } | null>(null);
  const mode: "overview" | "sidebar" = tab === "details" && !docked && !s.ui.panelMax ? "overview" : "sidebar";

  const captureMorph = useCallback(() => {
    const aside = panelRef.current?.closest(".details") as HTMLElement | null;
    if (!aside) return;
    const rect = aside.getBoundingClientRect();
    if (rect.width > 20 && rect.height > 20) {
      morphFrom.current = { rect, mode };
    }
  }, [mode]);

  // FLIP morph between the standalone floating Overview card and the docked full-height sidebar.
  useLayoutEffect(() => {
    const from = morphFrom.current;
    morphFrom.current = null;
    if (!from || from.mode === mode || !open) return;
    if (typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const aside = panelRef.current?.closest(".details") as HTMLElement | null;
    if (!aside || typeof aside.animate !== "function") return;
    const last = aside.getBoundingClientRect();
    if (last.width < 20 || last.height < 20) return;
    const dx = from.rect.left - last.left;
    const dy = from.rect.top - last.top;
    const sx = from.rect.width / last.width;
    const sy = from.rect.height / last.height;
    aside.animate(
      [
        {
          transformOrigin: "top left",
          transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`,
          borderRadius: from.mode === "overview" ? "14px" : "0px",
        },
        {
          transformOrigin: "top left",
          transform: "none",
          borderRadius: mode === "overview" ? "14px" : "0px",
        },
      ],
      { duration: 240, easing: "cubic-bezier(0.22, 1, 0.36, 1)" },
    );
  }, [mode, open]);

  const prevBot = useRef(bot.name);
  useEffect(() => {
    if (prevBot.current === bot.name) return;
    prevBot.current = bot.name;
    setDiffPath(null);
  }, [bot.name]);

  // Reset back to floating Overview only when the panel actually transitions from open -> closed,
  // so reloading the app while a docked sidebar is open preserves the docked state and saved width.
  const wasOpen = useRef(open);
  useEffect(() => {
    if (wasOpen.current && !open) setDocked(false);
    wasOpen.current = open;
  }, [open, setDocked]);

  // Escape closes the standalone floating Overview window unless an inner menu/dialog handled it.
  useEffect(() => {
    if (!open || mode !== "overview") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, mode, onClose]);

  // If oh-my-her is hidden from Settings while its tab is open, switch cleanly back to Details
  useEffect(() => {
    if (her.hidden && tab === "her") s.setPanelTab("details");
  }, [her.hidden, tab, s.setPanelTab]);
  const row = useRef<HTMLDivElement>(null);
  usePanelRowSweep(() => row.current, s.ui.panelMax);
  // Needs you is a tab only while a question waits (or while it is the one open)
  const needs = useNeedsCount(bot.name);
  const head = (
    <div
      ref={row}
      className="details-h pn-tabs"
      role="tablist"
      aria-label={tr("pn.panel")}
      onPointerDown={onPanelRowPointerDown}
      onDoubleClick={onPanelRowDoubleClick}
      data-testid="panel-tabs"
    >
      <button
        type="button"
        className="pn-back-ov"
        title={tr("ov.title")}
        aria-label={tr("ov.title")}
        data-testid="panel-back-overview"
        onClick={() => {
          captureMorph();
          s.setPanelTab("details");
          setDocked(false);
        }}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m15 18-6-6 6-6" />
        </svg>
      </button>
      {TABS.filter(
        (t) =>
          (t.id !== "needs" || needs > 0 || tab === "needs") &&
          (t.id !== "her" || !her.hidden) &&
          (t.id !== "files" || narrow) &&
          (t.id !== "pr" || narrow),
      ).map((t) => (
        <button
          key={t.id}
          type="button"
          role="tab"
          aria-selected={tab === t.id}
          aria-label={t.label}
          title={tab === t.id ? undefined : t.label}
          className={`pn-tab${tab === t.id ? " on" : ""}`}
          onClick={() => {
            markTabPicked();
            setDocked(true);
            s.setPanelTab(t.id);
          }}
          data-testid={`panel-tab-${t.id}`}
        >
          {TAB_ICON[t.id]}
          {tab === t.id && <span>{t.label}</span>}
        </button>
      ))}
      <PanelMaxButton />
      <IconButton label={tr("pn.close")} onClick={onClose}>
        <CloseIcon />
      </IconButton>
    </div>
  );
  if (tab !== "details") {
    const openDiff = (p: string) => {
      setDiffPath(p);
      s.setPanelTab("diff");
    };
    return (
      <div ref={panelRef} className="details-in ew-panel pn-wide" data-testid="details-panel" data-tab={tab} data-mode="sidebar">
        {head}
        <div className={`pn-scroll${tab === "codegraph" ? " pn-scroll-fill" : ""}`}>
          {shown && tab === "terminal" && <TerminalTab bot={bot} />}
          {shown && tab === "schedule" && <ScheduleTab bot={bot} />}
          {/* keyed: what was created or removed here, and a create still running, belong to that bot's list alone */}
          {shown && tab === "worktrees" && <WorktreesTab key={bot.name} bot={bot} onOpenDiff={openDiff} />}
          {shown && tab === "diff" && <DiffTab bot={bot} path={diffPath} onPick={setDiffPath} />}
          {shown && narrow && tab === "pr" && <PullRequestTab bot={bot} path={diffPath} />}
          {shown && narrow && tab === "files" && <FilesTab bot={bot} />}
          {shown && tab === "codegraph" && <CodeGraphTab bot={bot} onOpenDiff={openDiff} />}
          {shown && tab === "runs" && <RunsTab bot={bot} />}
          {shown && tab === "needs" && <NeedsTab bot={bot} />}
          {shown && tab === "her" && !her.hidden && (
            <Suspense fallback={null}>
              <HerTab bot={bot} open={open} />
            </Suspense>
          )}
        </div>
      </div>
    );
  }
  return (
    <DetailsTab
      panelRef={panelRef}
      bot={bot}
      open={open}
      head={head}
      mode={mode}
      needs={needs}
      onDock={() => {
        captureMorph();
        setDocked(true);
      }}
      onMorphStart={captureMorph}
      onClose={onClose}
    />
  );
}

function DetailsTab({
  panelRef,
  bot,
  open,
  head,
  mode,
  needs,
  onDock,
  onMorphStart,
  onClose,
}: {
  panelRef: React.RefObject<HTMLDivElement | null>;
  bot: Bot;
  open: boolean;
  head: JSXChild;
  mode: "overview" | "sidebar";
  needs: number;
  onDock: () => void;
  onMorphStart: () => void;
  onClose: () => void;
}) {
  const s = useStore();
  const away: Away[] = s.elsewhere[bot.name] ?? [];
  // Undefined until `routines.list` has answered for this bot: the panel then says nothing about routines, instead of
  // "No routines" and a count of 0 for the frames before the list is back (it read as a flash on every bot switch).
  const known: Routine[] | undefined = s.routines[bot.name];
  const routines: Routine[] = known ?? [];
  const chat = s.chats[bot.name];
  const now = useNow(open && away.some((a) => a.running));
  const [all, setAll] = useState(false);
  const [tool, setTool] = useState<DetailsToolKind | null>(null);
  useEffect(() => {
    setTool(null);
  }, [bot.name]);
  // Running sessions first, then most recent; a short list keeps Routines on screen.
  const sorted = [...away].sort((x, y) => Number(y.running) - Number(x.running) || y.last_active - x.last_active);
  const shown = all ? sorted : sorted.slice(0, SHOW);

  // Fresh lists each time the panel opens. While open, the store itself re-reads the elsewhere list on
  // `elsewhere.update` and the routines on `routine.ran`, and this panel re-renders from that state.
  useEffect(() => {
    if (!open) return;
    void s.loadElsewhere(bot.name);
    void s.loadRoutines(bot.name);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, bot.name]);

  const model = chat?.model || bot.model;
  const last = chat?.messages[chat.messages.length - 1];
  const hereTime = chat?.turn ? tr("act.dag.working") : last ? shortTime(last.ts, now) : tr("time.now");
  const sources = sourceList(away.map((a) => a.source));

  const toolDrawer =
    open && tool ? (
      <div className="ov-drawer">
        <div className="ov-drawer-bar">
          <span className="ov-title">
            {tool === "session"
              ? tr("ctx.title")
              : tool === "rollback"
                ? tr("pn.rollback")
                : tool === "subagents"
                  ? tr("pn.subagents")
                  : tr("desk.title")}
          </span>
          <button
            type="button"
            className="ov-drawer-close"
            aria-label={tr("pn.close")}
            onClick={() => setTool(null)}
          >
            <CloseIcon />
          </button>
        </div>
        {tool === "session" && <SessionToolsBar bot={bot} session={s.ui.thread ?? undefined} inline />}
        {tool === "rollback" && <RollbackTab bot={bot} />}
        {tool === "subagents" && <SubagentsTab bot={bot} />}
        {tool === "desktop" && <BotDesktopCard bot={bot} />}
      </div>
    ) : null;

  if (mode === "overview") {
    return (
      <div ref={panelRef} className="details-in ew-panel" data-testid="details-panel" data-tab="details" data-mode="overview">
        <div className="ew-scroll">
          <DetailsOverview
            bot={bot}
            activeTool={tool}
            onSelectTool={setTool}
            onOpenDetails={onDock}
            onMorphStart={onMorphStart}
            onClose={onClose}
            awayCount={away.length + 1}
            needsCount={needs}
            toolDrawer={toolDrawer}
          />
        </div>
      </div>
    );
  }

  return (
    <div ref={panelRef} className="details-in ew-panel" data-testid="details-panel" data-tab="details" data-mode="sidebar">
      {head}
      <div className="details-id">
        <Avatar bot={bot.name} size={AV.lg} />
        <div>
          <b>{bot.display_name}</b>
          <span className="details-sub">{tr("pn.profile", { name: bot.name })}</span>
          <span className="details-sub mono" title={model}>
            {model}
          </span>
        </div>
        <button
          type="button"
          className="details-edit"
          onClick={() => s.openSettings(`bot:${bot.name}`)}
          title={tr("pn.editTip")}
          data-testid="details-edit"
        >
          {tr("pn.edit")}
        </button>
      </div>
      <div className="ew-scroll">
        {/* the docked sidebar reaches the same tools as the floating Overview's ⋮ menu, as one plain row */}
        <div className="ov-sec ov-tools-row">
          <div className="pn-actions" data-testid="details-tools">
            {(
              [
                ["session", tr("ctx.btw")],
                ["rollback", tr("pn.rollback")],
                ["subagents", tr("pn.subagents")],
                ["desktop", tr("desk.title")],
              ] as const
            ).map(([kind, label]) => (
              <button
                key={kind}
                type="button"
                className={`pn-btn${tool === kind ? " on" : ""}`}
                aria-expanded={tool === kind}
                onClick={() => setTool((cur) => (cur === kind ? null : kind))}
                data-testid={`details-tool-${kind}`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        {toolDrawer && <div className="ov-sec ov-tool-slot">{toolDrawer}</div>}
        <div className="ov-sec">
          <div className="ov-head ov-title" data-testid="where-sec">
            {tr("pn.where", { bot: bot.display_name })}
            <span className="ov-badge">{away.length + 1}</span>
          </div>
          <ul className="ew-sess" data-testid="where-list">
            <li className="ew-ss here" data-testid="where-row" data-session="main">
              <span className="t1">{tr("pn.thisChat")}</span>
              <span className="st">{hereTime}</span>
              <span className="t2">
                <span className="ew-src">
                  <OmherMark className="ew-logo" size={11} />
                  omher
                </span>
              </span>
            </li>
            {shown.map((a) => {
              const src = sourceName(a.source);
              // "Reply there" lives here now that these sessions are not in the chat: it points the next message at
              // that thread (the chip above the composer), and sends nothing by itself
              const chip = replyChipFor(a);
              const reply = chip && (
                <button
                  type="button"
                  className="ew-reply"
                  data-testid="where-reply"
                  title={tr("aw.replyTip")}
                  onClick={() => s.setReplyTo(chip, bot.name)}
                >
                  {tr("aw.reply")}
                </button>
              );
              const hostedRoomId =
                a.source === "bot_room"
                  ? ([a.id, a.place, a.title, a.label]
                      .map((v) => (v ? /\b(room-[a-z0-9_-]+)/i.exec(v)?.[1] : null))
                      .find((v): v is string => !!v) ?? null)
                  : null;
              const name = a.label?.trim() || a.title?.trim() || tr("aw.session", { app: src });
              const row = (
                <>
                  <span className="t1" title={name}>
                    {name}
                  </span>
                  <span className={`st${a.running ? " run" : ""}`}>
                    {a.running && <i className="ew-live" aria-hidden />}
                    {awayTime(a, now)}
                  </span>
                  {/* the Reply there button's room in the row's own layout (elsewhere.css), so it never covers text */}
                  {reply && (
                    <span className="ew-reply-room" aria-hidden>
                      {tr("aw.reply")}
                    </span>
                  )}
                  <span className="t2">
                    <span className="ew-src">
                      <SourceIcon source={a.source} size={12} />
                      {a.place ? `${src} ${a.place}` : src}
                    </span>
                    {(a.url || hostedRoomId) && <span className="ew-go">↗</span>}
                  </span>
                </>
              );
              return (
                <li key={a.id} className={reply ? "ew-has-reply" : undefined} data-testid="where-row" data-session={a.id}>
                  {hostedRoomId ? (
                    <button
                      type="button"
                      className="ew-ss link ew-ss-btn"
                      title={tr("rooms.title")}
                      onClick={() => s.openRooms(hostedRoomId, { create: false })}
                    >
                      {row}
                    </button>
                  ) : a.url ? (
                    <a
                      className="ew-ss link"
                      href={a.url}
                      title={tr("pn.openIn", { app: src })}
                      onClick={(e) => {
                        e.preventDefault();
                        void openExternal(a.url!);
                      }}
                    >
                      {row}
                    </a>
                  ) : (
                    <div className="ew-ss" title={tr("pn.readOnly", { app: src })}>
                      {row}
                    </div>
                  )}
                  {reply}
                </li>
              );
            })}
            {sorted.length > SHOW && (
              <li>
                <button type="button" className="ew-more" data-testid="where-more" onClick={() => setAll((v) => !v)}>
                  {all ? tr("pn.fewer") : tr("pn.all", { n: sorted.length })}
                </button>
              </li>
            )}
          </ul>
          <div className="ew-note" data-testid="where-note">
            {/* nothing elsewhere yet: no thread to reply to and nothing to open, so the note does not talk about them */}
            {away.length
              ? tr("pn.note", { bot: bot.display_name, places: sources || tr("pn.slackDiscord") })
              : tr("pn.noteHere", { bot: bot.display_name })}
          </div>
        </div>
        <div className="ov-sec">
          <div className="ov-head ov-title" data-testid="routines-sec">
            {tr("pn.routines")}
            {known && <span className="ov-badge">{routines.length}</span>}
          </div>
          {!known ? null : routines.length === 0 ? (
            <div className="ew-empty">{tr("pn.noRoutines")}</div>
          ) : (
            <ul className="ew-sess" data-testid="routine-list">
              {routines.map((r) => (
                <li key={r.id} className={`ew-ss${r.enabled ? "" : " off"}`} data-testid="routine-row" title={r.schedule}>
                  <span className="t1">{r.name}</span>
                  <span className="st">{nextRun(r, now)}</span>
                  <span className="t2">
                    <span className="ew-src">{cadence(r.schedule)}</span>
                    {r.last_status && isFailure(r.last_status) && <span className="st bad">{tr("pn.lastRun", { status: statusText(r.last_status) })}</span>}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
