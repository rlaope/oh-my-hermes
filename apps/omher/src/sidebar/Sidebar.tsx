import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { getRestarts } from "./restart";
import "./sidebar.css";
import { getStore, selectAsks, selectSidebarBots, useStore } from "../state/store";
import { slots } from "../features";
import { CalendarIcon, GearIcon, GridIcon, IconButton, OmherMark, PlugIcon, PlusIcon, SearchIcon } from "../ui";
import { BotRow } from "./BotRow";
import { useRowDrag } from "./useRowDrag";
import { AttachCard } from "../peers/AttachCard";
import { Usage } from "./Usage";
import { AccountsWatcher } from "../settings/accounts/useAccounts";
import "../sessions/sessions.css";
import { SessionList, SessionsHeader } from "../sessions/SessionsSection";
import { SessionBackgroundMenu } from "../sessions/SessionBackgroundMenu";
import { SESSIONS_ENTRY } from "../sessions/entry";
import { NeedsStrip } from "./Needs";
import { WorkSummary } from "./WorkSummary";
import { useBoardOn, useBoardPoll } from "../items/blocked";
import { useThreadPrs } from "../threads/ThreadPrs";
import { UpdateButton } from "./UpdateButton";
import { FirstRunHint } from "../onboarding/FirstRun";
import { OmhNotice } from "./OmhNotice";
import { t } from "../i18n";
import { hiddenThreadUnread, ThreadsFailed, ThreadTree } from "../threads/ThreadTree";
import { Dock } from "./Dock";
import { useBotsAbove } from "./dockState";
import { revealBotTop, revealPending, wholeTopOf } from "./revealBot";
import { useEdgeFade } from "./edgeFade";
import { SplitDivider, useOpenBotRoom, useSideSplit } from "./SideSplit";

/** The chevron's words for n threads of a cut bot below BOTS' edge (one function, so the list's ref stays put). */
const hiddenBelowLabel = (n: number) => t("thread.hiddenBelow", { n });
import { SidebarResizer } from "./SidebarResizer";
import { useAutoSplit } from "./autoSplit";
import { GhDashBar, TasksBar } from "../tasks/TasksBar";
import { DiskChip } from "./DiskChip";
import { CpuChip } from "./CpuChip";
import { PLATFORMS_POLL_MS } from "../platforms/platforms";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { getLayoutSnapshot, useLayoutConfig, writeLayout } from "../layout/layoutConfig";
import { RoomsSection } from "./RoomsSection";
import { serverLabel, useServerMode } from "../app/remote";
import { usePeers } from "../peers/links";
import { linkText, SshIcon } from "../peers/SshMarker";

const sessionBackground = (target: EventTarget) => target instanceof Element && !target.closest(".ss-row, .tg-h, button, input, textarea, select, a, [contenteditable], [role=menu], [role=menuitem]");

/** The open bot or thread row scrolls into view inside BOTS (never moving TERMINALS). */
function useRevealBot(bot: string | null, thread: string | null, inChat: boolean) {
  useEffect(() => {
    if (!inChat || !bot) return;
    // a bot clicked in the sidebar or the dock rises to the top on its own (revealBot): no nearest-scroll under it
    if (!thread && revealPending(bot)) return;
    const name = CSS.escape(bot);
    const sel = thread
      ? `[data-testid="bot-row-${name}"] [data-testid="thread-row-${CSS.escape(thread)}"]`
      : `[data-testid="bot-${name}"]`;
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

export function Sidebar() {
  const s = useStore();
  const [q, setQ] = useState("");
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
  const server = useServerMode();
  const peers = usePeers();
  const grouped = server.mode === "remote" && peers.length > 0;
  const listed = selectSidebarBots(s);
  const bots = needle
    ? listed.filter((b) => matchesSearch(needle, b.display_name, b.name))
    : listed;
  const groups = grouped
    ? ["", ...peers.map((p) => p.id)].map((id) => ({
        id,
        rows: bots.filter((b) => (b.host?.peer ?? "") === id),
      })).filter((group) => !needle || group.rows.length > 0)
    : [{ id: "", rows: bots }];
  const order = groups.flatMap((group) => group.rows.map((b) => b.name));
  const asks = selectAsks(s);
  // the Kanban board (rule 77), for the tasks blocked on the person: polled once a minute while the bridge on this
  // computer is up and a bot of this computer is listed, never at boot and never in remote-only mode
  useBoardPoll(useBoardOn());
  // threads whose pull request is open with failing checks, still listed (rule 40: shown, never acted on)
  const failing = useThreadPrs()
    .failing()
    .filter((f) => (s.threads[f.bot] ?? []).some((r) => r.thread === f.thread));
  // hold a row to drag it; off while searching, where a row's place in the filtered list is not its sidebar place
  const drag = useRowDrag(
    order,
    s.ui.pinned,
    !needle,
    (bot, to) => s.moveBot(bot, listed.findIndex((b) => b.name === order[to])),
    grouped ? groups.flatMap((group) => group.rows.map(() => group.id)) : undefined,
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
  const above = useBotsAbove(botList);
  // BOTS | TERMINALS: auto (each takes what its rows need and they share the rest) or the share the person dragged
  const botSec = useRef<HTMLElement>(null);
  const termSec = useRef<HTMLElement>(null);
  // a saved share never hides the open bot's threads: BOTS keeps room for its row and up to 3 of them
  const openRoom = useOpenBotRoom(botSec, termSec, botList, s.selectedBot);
  const split = useSideSplit(botSec, termSec, openRoom);
  const layout = useLayoutConfig();
  const focusTerminals = layout.config.view === "focus-terminals";
  const sidebarHidden = layout.config.sidebar.hidden;
  const [saTab, setSaTab] = useState<"spaces" | "bots">("spaces");
  const mode: "classic" | "spaces" | "bots" =
    !SESSIONS_ENTRY || focusTerminals
      ? "classic"
      : layout.config.sidebar.mode === "spaces-agents"
        ? saTab
        : "classic";
  const switchMode = useCallback((next: "classic" | "spaces" | "bots") => {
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
  // auto (nothing dragged, no search, not in focus-terminals, classic split mode): each region as tall as its rows, or cut on a whole row
  useAutoSplit(botSec, termSec, mode === "classic" && SESSIONS_ENTRY && !needle && !focusTerminals && split.share === null, [s.rooms.length, roomsCollapsed, peers.length]);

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
        <div className="brand">
          <OmherMark size={20} />
          {s.ui.look.palette === "hermes" ? <b data-testid="brand-hermes">Oh-My-Hermes</b> : <b>omher</b>}
        </div>
        <div className="side-add">
          <OmhNotice />
          <IconButton label={t("nav.addBot")} onClick={() => AddBot && setAdding((v) => !v)} aria-expanded={adding} disabled={!AddBot}>
            <PlusIcon />
          </IconButton>
          {AddBot && adding && <AddBot onClose={() => setAdding(false)} onSsh={() => setSsh(true)} />}
          {ssh && <AttachCard seed={{}} onClose={() => setSsh(false)} />}
        </div>
      </div>
      <label className="search">
        <SearchIcon />
        <input
          type="search"
          placeholder={t("nav.search")}
          aria-label={t("nav.searchBots")}
          data-testid="bot-search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === "Escape" && setQ("")}
        />
      </label>
      {SESSIONS_ENTRY && !focusTerminals && (
        <div className="side-mode" role="tablist" aria-label={t("set.sidebar")} data-testid="sidebar-mode">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "classic"}
            className={`side-mode-btn${mode === "classic" ? " active" : ""}`}
            onClick={() => switchMode("classic")}
            data-testid="sidebar-mode-all"
          >
            {t("space.tabAll")}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "spaces"}
            className={`side-mode-btn${mode === "spaces" ? " active" : ""}`}
            onClick={() => switchMode("spaces")}
            data-testid="sidebar-mode-spaces"
          >
            {t("space.tabSpaces")}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "bots"}
            className={`side-mode-btn${mode === "bots" ? " active" : ""}`}
            onClick={() => switchMode("bots")}
            data-testid="sidebar-mode-bots"
          >
            {t("space.tabBots")}
          </button>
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
      <NeedsStrip asks={asks} prs={failing} />
      {(mode === "classic" || mode === "bots") && (
      <section ref={botSec} className={`side-sec${mode === "bots" ? " side-sec-full" : ""}${needle && bots.length === 0 ? " side-sec-fit" : ""}`} data-testid="side-bots" style={mode === "bots" || needle || focusTerminals ? undefined : split.bots}>
        {/* the overview (working · quiet) sits on the BOTS header's right: it adds no height, so the sidebar's two
            regions keep the sizes their rows give them (autoSplit) */}
        <div className="side-sh side-sh-bots">
          <span>{t("nav.bots")}</span>
          <WorkSummary />
        </div>
        <nav ref={botNav} className={`bot-list${grouped ? " bot-list-servers" : ""}`} aria-label={t("nav.bots")} role="tree">
          {groups.map(({ id, rows }) => {
            const peer = peers.find((p) => p.id === id);
            const label = peer?.label ?? (serverLabel(server) || t("remote.server"));
            const host = peer?.host ?? server.host;
            const status = peer ? linkText(peer, true) || t("peer.connected")
              : t(s.conn === "open" ? "peer.connected" : s.conn === "connecting" ? "peer.connecting" : "bot.offline");
            const manage = () => {
              s.openSettings("general");
              requestAnimationFrame(() => {
                const selector = id ? `[data-testid="remote-${CSS.escape(id)}"]` : '[data-testid="server-block"]';
                const row = document.querySelector<HTMLElement>(selector);
                row?.scrollIntoView({ block: "nearest" });
                row?.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
              });
            };
            return <Fragment key={id}>
              {grouped && (
                <div className="bot-server" data-testid={`bot-server-${id || "primary"}`} role="presentation">
                  <SshIcon size={12} />
                  <div className="bot-server-text">
                    <span className="bot-server-name" title={host && host !== label ? `${label} · ${host}` : label}>{label}</span>
                    <span className="bot-server-state" title={status}>{status}</span>
                  </div>
                  <span className="bot-server-count" aria-label={t("remote.serverBots", { n: rows.length })}>{rows.length}</span>
                  <IconButton className="bot-server-more" label={t("remote.manageServer", { label })} onClick={manage}>
                    <span aria-hidden="true">⋯</span>
                  </IconButton>
                </div>
              )}
              {rows.map((b) => {
                const pinned = s.ui.pinned.includes(b.name);
                const threadMode = !s.ui.threadModeOff.includes(b.name);
                const hasThreads = (s.threads[b.name]?.length ?? 0) > 0;
                // a new thread on a bot that is up; a bot on another computer gets it too (its thread is a session on its
                // own gateway, made by that computer's bridge); an offline bot gets none, as in the menu
                const onNew = b.status === "offline" ? undefined : () => void s.newThread(b.name);
                const groupId = `threads-of-${encodeURIComponent(b.name)}`;
                const allShown = allThreads.includes(b.name);
                return (
                  <BotRow
                    key={b.name}
                    bot={b}
                    chat={s.chats[b.name]}
                    unread={(s.unread[b.name] ?? 0) + hiddenThreadUnread(s, b.name, allShown)}
                    active={inChat && s.selectedBot === b.name && !s.ui.thread}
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
            </Fragment>;
          })}
          {needle && bots.length === 0 && <div className="bot-empty">{t("side.noBot", { q: q.trim() })}</div>}
          {!needle && listed.length === 0 && <FirstRunHint text={t("onb.botsHint")} testId="onb-hint-bots" />}
        </nav>
      </section>
      )}
      {(mode === "classic" || mode === "bots") && !focusTerminals && <RoomsSection needle={needle} onCollapsedChange={setRoomsCollapsed} />}
      {mode === "classic" && SESSIONS_ENTRY && <SplitDivider share={split.share} onDrag={split.onDrag} onReset={split.reset} onKey={split.onKey} />}
      {SESSIONS_ENTRY && (mode === "classic" || mode === "spaces") && (
      <section
        ref={termSec}
        className={`side-sec${mode === "spaces" ? " side-sec-full" : ""}`}
        data-testid="side-sessions"
        style={mode === "spaces" || needle || focusTerminals ? undefined : split.terms}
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
      {(mode === "classic" || mode === "bots") && <Dock above={needle ? [] : above} />}
      <div className="side-foot">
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
          <Usage />
        </div>
        <AccountsWatcher />
        <div className={`me${inSettings && s.ui.settingsPage === "accounts" ? " on" : ""}`} data-testid="me">
          <button type="button" className="me-btn" onClick={() => s.openSettings("accounts")} title={t("nav.accounts")}>
            <span className="me-i" aria-hidden="true">
              Y
            </span>
            <span>{t("nav.you")}</span>
          </button>
          <UpdateButton />
        </div>
      </div>
      <SidebarResizer />
    </aside>
  );
}
