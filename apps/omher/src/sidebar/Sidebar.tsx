import { LeadContext } from "../lead/useLead";
import { LeadHome, LeadList } from "../lead/Lead";
import { useContext, useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { getRestarts } from "./restart";
import "./sidebar.css";
import { getStore, selectAsks, selectSidebarBots, useStore } from "../state/store";
import { slots } from "../features";
import { CalendarIcon, CloseIcon, GearIcon, GridIcon, IconButton, OmherMark, PlugIcon, PlusIcon, SearchIcon } from "../ui";
import { botWork, workWake } from "../state/avatarScene";
import { useWakeAt } from "../elsewhere/useNow";
import { activityLabel, assignmentDetail, useSwarmActivity } from "../swarm/activity";
import { Avatar } from "../ui";
import { BotRow } from "./BotRow";
import { useRowDrag } from "./useRowDrag";
import { AttachCard } from "../peers/AttachCard";
import { Usage } from "./Usage";
import { AccountsWatcher } from "../settings/accounts/useAccounts";
import "../sessions/sessions.css";
import { SessionList, SessionsHeader } from "../sessions/SessionsSection";
import { SessionBackgroundMenu } from "../sessions/SessionBackgroundMenu";
import { SESSIONS_ENTRY } from "../sessions/entry";
import { closeNewSessionMenu } from "../sessions/newMenu";
import { NeedsStrip } from "./Needs";
import { WorkSummary } from "./WorkSummary";
import { useBoardOn, useBoardPoll } from "../items/blocked";
import { useThreadPrs } from "../threads/ThreadPrs";
import { UpdateButton } from "./UpdateButton";
import { FirstRunHint } from "../onboarding/FirstRun";
import { OmhNotice } from "./OmhNotice";
import { t, type Key } from "../i18n";
import { hiddenThreadUnread, ThreadsFailed, ThreadTree } from "../threads/ThreadTree";
import { Dock } from "./Dock";
import { useBotsAbove } from "./dockState";
import { revealBotTop, revealPending, wholeTopOf } from "./revealBot";
import { useEdgeFade } from "./edgeFade";
import { SplitDivider, useSideSplit, useSplitMins } from "./SideSplit";

/** The chevron's words for n threads of a cut bot below BOTS' edge (one function, so the list's ref stays put). */
const hiddenBelowLabel = (n: number) => t("thread.hiddenBelow", { n });
import { SidebarResizer } from "./SidebarResizer";
import { useAutoSplit } from "./autoSplit";
import { GhDashBar, TasksBar } from "../tasks/TasksBar";
import { DiskChip } from "./DiskChip";
import { CpuChip } from "./CpuChip";
import { TelemetryChip } from "./TelemetryPopover";
import { AgentInbox } from "./AgentInbox";
import { SpacesList } from "../spaces/SpacesList";
import { PLATFORMS_POLL_MS } from "../platforms/platforms";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { getLayoutSnapshot, useLayoutConfig, writeLayout } from "../layout/layoutConfig";
import { RoomsSection } from "./RoomsSection";
import { phonePage, useServerMode } from "../app/remote";
import { useLow, useNarrow } from "../app/narrow";

const sessionBackground = (target: EventTarget) => target instanceof Element && !target.closest(".ss-row, .tg-h, button, input, textarea, select, a, [contenteditable], [role=menu], [role=menuitem]");

/** The open bot or thread row scrolls into view inside BOTS (never moving TERMINALS). */
function useRevealBot(bot: string | null, thread: string | null, inChat: boolean) {
  useEffect(() => {
    if (!inChat || !bot) return;
    // a bot clicked in the sidebar or the dock rises to the top on its own (revealBot): no nearest-scroll under it
    if (!thread && revealPending(bot)) return;
    const sel = thread ? `[data-testid="thread-row-${CSS.escape(thread)}"]` : `[data-testid="bot-${CSS.escape(bot)}"]`;
    document.querySelector(sel)?.scrollIntoView({ block: "nearest" });
    // then the top edge on a whole row, once the list has its final size (a jump from the Needs strip closes the
    // strip's list above it): a jump to an ask lands the row at the bottom edge, which cut the row at the top
    let raf = requestAnimationFrame(() => {
      raf = requestAnimationFrame(() => {
        const row = document.querySelector<HTMLElement>(sel);
        const list = row?.closest<HTMLElement>(".bot-list");
        if (!row || !list) return;
        row.scrollIntoView({ block: "nearest" });
        list.scrollTop = wholeTopOf(list, row, list.scrollTop);
      });
    });
    return () => cancelAnimationFrame(raf);
  }, [bot, thread, inChat]);
}

function modeTab(testId: string, label: Key, selected: boolean, onClick: () => void) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={selected}
      className={selected ? "side-mode-btn active" : "side-mode-btn"}
      onClick={onClick}
      data-testid={testId}
    >
      {t(label)}
    </button>
  );
}

export function Sidebar({ drawerOpen: _drawerOpen }: { drawerOpen?: boolean } = {}) {
  const s = useStore();
  const narrow = useNarrow();
  const localDesktop = useServerMode().mode === "local" && !phonePage();
  // BOTS, Rooms and TERMINALS under one another in one scrolled column: the phone's drawer, a window under 520px tall
  const low = useLow();
  const column = narrow || low;
  const [q, setQ] = useState("");
  const search = useRef<HTMLInputElement>(null);
  const [sessionMenu, setSessionMenu] = useState<{ x: number; y: number; focus: HTMLElement } | null>(null);
  const closeSessionMenu = useCallback(() => setSessionMenu(null), []);
  const [adding, setAdding] = useState(false);
  // ⌘⇧N / Ctrl+Shift+N (shortcuts.ts) opens the + on New bot, as a click does
  useEffect(() => {
    const open = () => setAdding(true);
    window.addEventListener("omher:new-bot", open);
    return () => window.removeEventListener("omher:new-bot", open);
  }, []);
  const [ssh, setSsh] = useState(false);
  // the bots whose threads all show ("Show N more" pressed): the rest of a bot's threads are out of view, so their
  // unread answers count on its row
  const [allThreads, setAllThreads] = useState<readonly string[]>([]);
  const AddBot = slots.addBot;
  const needle = searchKey(q.trim());
  const listed = selectSidebarBots(s);
  const bots = needle
    ? listed.filter((b) => matchesSearch(needle, b.display_name, b.name))
    : listed;
  const asks = selectAsks(s);
  const workTime = Date.now();
  const work = botWork(s, asks, workTime);
  useWakeAt(workWake(work, workTime));
  // the Kanban board (rule 77), for the tasks blocked on the person: polled once a minute while the bridge on this
  // computer is up and a bot of this computer is listed, never at boot and never in remote-only mode
  useBoardPoll(useBoardOn());
  // threads whose pull request is open with failing checks, still listed (rule 40: shown, never acted on)
  const failing = useThreadPrs()
    .failing()
    .filter((f) => (s.threads[f.bot] ?? []).some((r) => r.thread === f.thread));
  // hold a row to drag it; off while searching, where a row's place in the filtered list is not its sidebar place
  const drag = useRowDrag(
    listed.map((b) => b.name),
    s.ui.pinned,
    !needle,
    (bot, to) => s.moveBot(bot, to),
  );
  const inSettings = s.ui.view === "settings";
  const automations = s.automations?.length ?? 0;
  const inChat = s.ui.view === "chat";
  useRevealBot(s.selectedBot, s.ui.thread, inChat);
  // each bot's messaging platforms (rule 43): read with the bots when the bridge connects, then once a minute
  useEffect(() => {
    const id = setInterval(() => void getStore().actions.loadPlatforms(), PLATFORMS_POLL_MS);
    return () => clearInterval(id);
  }, []);
  const botList = useRef<HTMLElement>(null);
  // the chevron under BOTS says how many of a cut bot's threads wait below it ("2 more")
  const botNav = useEdgeFade<HTMLElement>(botList, hiddenBelowLabel);
  // the dock: the bots scrolled out of view at the top of BOTS (none at the top: no dock)
  const above = useBotsAbove(botList, column);
  const scroller = useRef<HTMLDivElement>(null);
  // another search is another list: its first match shows, however far down the column was
  useLayoutEffect(() => {
    if (scroller.current) scroller.current.scrollTop = 0;
  }, [needle]);
  const oneList = (rows: ReactNode) =>
    column ? (
      <div ref={scroller} className="side-scroll" data-testid="side-scroll">
        {rows}
      </div>
    ) : (
      rows
    );
  // BOTS | TERMINALS: auto (each takes what its rows need and they share the rest) or the share the person dragged
  const botSec = useRef<HTMLElement>(null);
  const termSec = useRef<HTMLElement>(null);
  const layout = useLayoutConfig();
  const lead = useContext(LeadContext);
  const focusTerminals = layout.config.view === "focus-terminals";
  const sidebarHidden = layout.config.sidebar.hidden;
  const [saTab, setSaTab] = useState<"spaces" | "bots" | "agents">("spaces");
  const mode: "classic" | "spaces" | "bots" | "agents" =
    !SESSIONS_ENTRY || focusTerminals
      ? "classic"
      : layout.config.sidebar.mode === "spaces-agents"
        ? saTab
        : "classic";
  const assignments = useSwarmActivity(localDesktop);
  const first = assignments[0];
  const extra = assignments.filter((a, i) =>
    lead || (mode !== "classic" && mode !== "bots") || !listed.some(b => b.name === a.bot) ||
    assignments.findIndex(item => item.bot === a.bot) !== i);
  const prevMode = useRef(mode);
  useEffect(() => {
    if (prevMode.current !== mode) {
      prevMode.current = mode;
      closeNewSessionMenu();
    }
  }, [mode]);
  // a saved share never hides the open bot's threads: BOTS keeps room for its row and up to 3 of them
  const mins = useSplitMins(botSec, termSec, botList, s.selectedBot, `${mode} ${column}`);
  const split = useSideSplit(botSec, termSec, mins);
  const switchMode = useCallback((next: "classic" | "spaces" | "bots" | "agents") => {
    const cur = getLayoutSnapshot().config;
    if (next === "classic") {
      if (cur.sidebar.mode !== "classic") {
        void writeLayout({ ...cur, sidebar: { ...cur.sidebar, mode: "classic" } });
      }
      return;
    }
    setSaTab(next);
    if (cur.sidebar.mode !== "spaces-agents") {
      void writeLayout({ ...cur, sidebar: { ...cur.sidebar, mode: "spaces-agents" } });
    }
  }, []);
  useEffect(() => {
    const onMode = (e: Event) => {
      const detail = (e as CustomEvent<string>).detail;
      if (detail === "classic" || detail === "spaces" || detail === "bots") {
        switchMode(detail);
      } else if (detail === "agents") {
        switchMode("bots");
      }
    };
    const onTab = (e: Event) => {
      const detail = (e as CustomEvent<string>).detail;
      if (detail === "spaces" || detail === "bots") {
        setSaTab(detail);
      } else if (detail === "agents") {
        setSaTab("bots");
      }
    };
    window.addEventListener("omher:sidebar-mode", onMode);
    window.addEventListener("omher:sidebar-tab", onTab);
    return () => {
      window.removeEventListener("omher:sidebar-mode", onMode);
      window.removeEventListener("omher:sidebar-tab", onTab);
    };
  }, [switchMode]);
  const toggleRail = () => {
    const cur = getLayoutSnapshot().config;
    void writeLayout({ ...cur, sidebar: { ...cur.sidebar, rail: !cur.sidebar.rail } });
  };
  const [roomsCollapsed, setRoomsCollapsed] = useState(false);
  // auto (nothing dragged, no search, not in focus-terminals, classic split mode): each region as tall as its rows, or cut on a whole row.
  // Not in the one scrolled column, where each section is as tall as its rows.
  useAutoSplit(botSec, termSec, !column && mode === "classic" && SESSIONS_ENTRY && !needle && !focusTerminals && split.share === null, [s.rooms.length, roomsCollapsed]);

  return (
    <aside
      className="side"
      data-testid="sidebar"
      data-searching={needle ? "true" : undefined}
      data-mode={mode}
      aria-hidden={sidebarHidden || undefined}
      inert={sidebarHidden}
    >
      <div className="side-top">
        {narrow ? (
          <button
            type="button"
            className="brand"
            data-detect-ignore="low-contrast gradient-text"
            data-testid="nav-home"
            aria-current={s.ui.view === "home" ? "page" : undefined}
            onClick={() => {
              if (s.ui.view === "home") window.dispatchEvent(new Event("omher:home-scroll-top"));
              else s.showHome();
            }}
          >
            <OmherMark size={20} />
            {s.ui.look.palette === "hermes" ? <b data-testid="brand-hermes">Oh-My-Hermes</b> : <b>omher</b>}
          </button>
        ) : (
          <div className="brand" data-detect-ignore="low-contrast gradient-text">
            <OmherMark size={20} />
            {s.ui.look.palette === "hermes" ? <b data-testid="brand-hermes">Oh-My-Hermes</b> : <b>omher</b>}
          </div>
        )}
        <div className="side-add">
          <OmhNotice />
          <IconButton
            className="side-add-bot"
            title={undefined}
            onPointerEnter={(e) => {
              const label = e.currentTarget.querySelector("span");
              if (label?.offsetWidth) e.currentTarget.removeAttribute("title");
              else e.currentTarget.title = t("nav.addBot");
            }}
            label={t("nav.addBot")}
            aria-haspopup="dialog"
            onClick={() => AddBot && setAdding((v) => !v)}
            aria-expanded={adding}
            disabled={!AddBot}
          >
            <PlusIcon />
            <span>{t("nav.addBot")}</span>
          </IconButton>
          {AddBot && adding && <AddBot onClose={() => setAdding(false)} onSsh={() => setSsh(true)} />}
          {ssh && <AttachCard seed={{}} onClose={() => setSsh(false)} />}
        </div>
      </div>
      {lead && <LeadHome lead={lead} />}
      <div className="search">
        <SearchIcon />
        <input
          ref={search}
          type="search"
          placeholder={t("nav.search")}
          aria-label={t("nav.searchBots")}
          data-testid="bot-search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === "Escape" && setQ("")}
        />
        {q && (
          <IconButton className="search-clear" label={t("nav.clearSearch")} onClick={() => {
            setQ("");
            search.current?.focus();
          }}>
            <CloseIcon />
          </IconButton>
        )}
      </div>
      {SESSIONS_ENTRY && !focusTerminals && !lead && (
        <div className="side-mode" role="tablist" aria-label={t("set.sidebar")} data-testid="sidebar-mode">
          {modeTab("sidebar-mode-all", "space.tabAll", mode === "classic", () => switchMode("classic"))}
          {modeTab("sidebar-mode-spaces", "space.tabSpaces", mode === "spaces", () => switchMode("spaces"))}
          {modeTab("sidebar-mode-bots", "space.tabBots", mode === "bots", () => switchMode("bots"))}
          {modeTab("sidebar-mode-agents", "space.tabAgents", mode === "agents", () => switchMode("agents"))}
          <button
            type="button"
            className={`side-rail-btn${layout.config.sidebar.rail ? " active" : ""}`}
            aria-pressed={layout.config.sidebar.rail}
            aria-label={t("space.railToggle")}
            title={t("space.railToggle")}
            onClick={toggleRail}
            data-testid="sidebar-rail-toggle"
          >
            <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
              <rect x="1.5" y="2" width="13" height="12" rx="2" />
              <path d="M5.5 2v12" />
            </svg>
          </button>
        </div>
      )}
      <TasksBar />
      <GhDashBar />
      {localDesktop && (
        <button
          type="button"
          className="side-swarm"
          onClick={() => first ? s.openSwarm(first.run, first.phase === "blocked" ? first.id : undefined) : s.openSwarm()}
          aria-current={s.ui.view === "swarm" ? "page" : undefined}
          data-testid="nav-swarm"
        >
          <svg width="18" height="15" viewBox="0 0 20 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
            <path d="M8.5 5.5 5 11.8m6.5-6.3 3.5 6.3m-8.5 2h7"/>
            <circle cx="10" cy="3.8" r="2.4"/><circle cx="4" cy="13.8" r="2.4"/><circle cx="16" cy="13.8" r="2.4"/>
          </svg>
          {t("swarm.title")}
          {first && <span className="side-swarm-state" data-phase={first.phase} role="status">
            {activityLabel(first)}{assignments.length > 1 && first.phase !== "blocked" ? " · " + assignments.length : ""}
          </span>}
        </button>
      )}
      {extra.length > 0 && !needle && <div className="side-swarm-extra">
        {extra.map(a => {
          const bot = s.bots.find(b => b.name === a.bot);
          const name = bot?.display_name || a.bot;
          const detail = assignmentDetail(a);
          return <button key={a.run + "/" + a.id} type="button" title={name + " · " + detail}
            data-testid={`swarm-extra-${a.bot}`} onClick={() => s.openSwarm(a.run, a.id)}>
            <Avatar bot={a.bot} size={24} />
            <span><strong>{name}{bot?.host && " · " + (bot.host.label || bot.host.peer)}</strong>
              <span className="side-swarm-state" data-phase={a.phase}>{detail}</span>
            </span>
          </button>;
        })}
      </div>}
      {lead ? <>
        <LeadList lead={lead} needle={needle} />
        {s.bots.length > 1 && <RoomsSection needle={needle} column={column} onCollapsedChange={setRoomsCollapsed} />}
        {SESSIONS_ENTRY && <section className="side-sec lead-sessions">
          <SessionsHeader /><SessionList needle={needle} query={q.trim()} />
        </section>}
      </> : <>
      <NeedsStrip asks={asks} prs={failing} />
      {oneList(
        <>
      {(mode === "classic" || mode === "bots") && (
      <section ref={botSec} className={`side-sec${mode === "bots" ? " side-sec-full" : ""}${needle && bots.length === 0 ? " side-sec-fit" : ""}`} data-testid="side-bots" style={mode === "bots" || needle || column || focusTerminals ? undefined : split.bots}>
        {/* the overview (working · quiet) sits on the BOTS header's right: it adds no height, so the sidebar's two
            regions keep the sizes their rows give them (autoSplit) */}
        <div className="side-sh side-sh-bots">
          <span>{t("nav.bots")}</span>
          <WorkSummary />
        </div>
        <nav ref={botNav} className="bot-list" aria-label={t("nav.bots")} role="tree">
          {bots.map((b) => {
            const pinned = s.ui.pinned.includes(b.name);
            const threadMode = !s.ui.threadModeOff.includes(b.name);
            const hasThreads = (s.threads[b.name]?.length ?? 0) > 0;
            // a new thread on a bot that is up; a bot on another computer gets it too (its thread is a session on its
            // own gateway, made by that computer's bridge); an offline bot gets none, as in the menu
            const onNew = b.status === "offline" ? undefined : () => void s.newThread(b.name);
            const groupId = `threads-of-${b.name.replace(/[^A-Za-z0-9_-]/g, "_")}`;
            const allShown = allThreads.includes(b.name);
            return (
            <BotRow
              key={b.name}
              bot={b}
              chat={s.chats[b.name]}
              unread={(s.unread[b.name] ?? 0) + hiddenThreadUnread(s, b.name, allShown)}
              active={inChat && s.selectedBot === b.name && !s.ui.thread}
              work={work.get(b.name)}
              assignment={assignments.find(a => a.bot === b.name)}
              openTicket={s.openSwarm}
              connected={s.conn === "open"}
              asks={asks.filter((a) => a.bot === b.name)}
              pinned={pinned}
              onSelect={() => {
                revealBotTop(b.name);
                void s.selectBot(b.name);
              }}
              drag={drag.row(b.name)}
              groupId={hasThreads ? groupId : undefined}
              platforms={s.platforms}
              menu={{
                onNewThread: onNew,
                threadMode,
                onToggleThreadMode: () => s.setThreadMode(b.name, !threadMode),
                pinned,
                onPin: () => s.pinBot(b.name, !pinned),
                onEdit: () => s.openSettings(`bot:${b.name}`),
                onRestart: b.host ? undefined : () => void getRestarts().press(b.name),
                offline: b.status === "offline",
                onRemove: listed.length > 1 ? () => s.listBot(b.name, false) : undefined,
              }}
            >
              {/* its threads; a new one opens from the row's + (hover), its menu, or ./thread */}
              {hasThreads && (
                <ThreadTree
                  bot={b.name}
                  id={groupId}
                  all={allShown}
                  onAll={(on) => setAllThreads((was) => (on ? [...was, b.name] : was.filter((n) => n !== b.name)))}
                />
              )}
              {s.threadsFailed[b.name] && <ThreadsFailed bot={b.name} name={b.display_name} />}
            </BotRow>
            );
          })}
          {needle && bots.length === 0 && <div className="bot-empty">{t("side.noBot", { q: q.trim() })}</div>}
          {!needle && listed.length === 0 && <FirstRunHint text={t("onb.botsHint")} testId="onb-hint-bots" />}
        </nav>
      </section>
      )}
      {(mode === "classic" || mode === "bots") && !focusTerminals && <RoomsSection needle={needle} column={column} onCollapsedChange={setRoomsCollapsed} />}
      {mode === "classic" && SESSIONS_ENTRY && !column && <SplitDivider share={split.share} onDrag={split.onDrag} onReset={split.reset} onKey={split.onKey} />}
      {SESSIONS_ENTRY && mode === "classic" && (
      <section
        ref={termSec}
        className="side-sec"
        data-testid="side-sessions"
        style={needle || column || focusTerminals ? undefined : split.terms}
        tabIndex={-1}
        onPointerDown={(e) => {
          // Keep the previous focus available for Escape, before the right press can blur it.
          if (e.button === 2 && sessionBackground(e.target)) e.preventDefault();
        }}
        onContextMenu={(e) => {
          // Rows own their menu; controls and text fields keep their native context menu.
          if (!sessionBackground(e.target)) return;
          e.preventDefault();
          const focus = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : e.currentTarget;
          const box = e.currentTarget.getBoundingClientRect();
          setSessionMenu({ x: e.clientX || box.left + 8, y: e.clientY || box.top + 8, focus });
        }}
      >
        <SessionsHeader />
        <SessionList needle={needle} query={q.trim()} />
        {sessionMenu && <SessionBackgroundMenu at={sessionMenu} onClose={closeSessionMenu} />}
      </section>
      )}
      {SESSIONS_ENTRY && mode === "spaces" && (
      <section className="side-sec side-sec-full" data-testid="side-spaces">
        <SpacesList needle={needle} query={q.trim()} />
      </section>
      )}
      {mode === "agents" && (
      <section className="side-sec side-sec-full" data-testid="side-agents">
        <AgentInbox needle={needle} />
      </section>
      )}
        </>,
      )}
      {!narrow && (mode === "classic" || mode === "bots") && <Dock above={needle ? [] : above} work={work} />}
      </>}
      <div className="side-foot">
        {!lead && narrow && (mode === "classic" || mode === "bots") && <Dock above={needle ? [] : above} work={work} />}
        {/* little disk space left on the home folder's volume (src/lib/disk.ts); nothing while it is fine */}
        <DiskChip />
        {/* another app keeping a CPU core busy (src/lib/cpu.ts); nothing while none does */}
        <CpuChip />
        {/* one compact row: Automations, Plugins, Apps and Settings as icon buttons (their names in the tooltip and to a
            screen reader), the usage marks after them */}
        <div className="foot-row" data-testid="foot-row">
          <button
            type="button"
            className={`nav nav-i${s.ui.view === "automations" ? " on" : ""}`}
            aria-current={s.ui.view === "automations" ? "page" : undefined}
            title={automations > 0 ? `${t("nav.automations")} · ${automations}` : t("nav.automations")}
            onClick={() => s.openAutomations()}
            data-testid="nav-automations"
          >
            <CalendarIcon />
            <span className="vh">{t("nav.automations")}</span>
            {automations > 0 && <span className="nav-count">{automations}</span>}
          </button>
          <button
            type="button"
            className={`nav nav-i${s.ui.view === "plugins" ? " on" : ""}`}
            aria-current={s.ui.view === "plugins" ? "page" : undefined}
            title={t("nav.plugins")}
            onClick={() => s.openPlugins()}
            data-testid="nav-plugins"
          >
            <GridIcon />
            <span className="vh">{t("nav.plugins")}</span>
          </button>
          <button
            type="button"
            className={`nav nav-i${s.ui.view === "apps" ? " on" : ""}`}
            aria-current={s.ui.view === "apps" ? "page" : undefined}
            title={t("nav.apps")}
            onClick={() => s.openApps()}
            data-testid="nav-apps"
          >
            <PlugIcon />
            <span className="vh">{t("nav.apps")}</span>
          </button>
          <button
            type="button"
            className={`nav nav-i${inSettings && s.ui.settingsPage !== "accounts" ? " on" : ""}`}
            title={t("nav.settings")}
            onClick={() => (inSettings ? s.closeSettings() : s.openSettings())}
            data-testid="nav-settings"
          >
            <GearIcon />
            <span className="vh">{t("nav.settings")}</span>
          </button>
          {!narrow && <Usage />}
          {narrow && <UpdateButton />}
        </div>
        <AccountsWatcher />
        <div className={`me${inSettings && s.ui.settingsPage === "accounts" ? " on" : ""}`} data-testid="me">
          <button type="button" className="me-btn" onClick={() => s.openSettings("accounts")} title={t("nav.accounts")}>
            <span className="me-i" aria-hidden="true">
              Y
            </span>
            <span>{t("nav.you")}</span>
          </button>
          {narrow && <TelemetryChip />}
          {narrow && <Usage />}
          {!narrow && <UpdateButton />}
        </div>
      </div>
      {!narrow && <SidebarResizer />}
    </aside>
  );
}
