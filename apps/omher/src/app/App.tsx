import { lazy, memo, Suspense, useCallback, useEffect, useMemo, useRef, useState, useLayoutEffect, useSyncExternalStore, type CSSProperties, type MouseEvent as ReactMouseEvent } from "react";
import { useLinger } from "./useLinger";
import "../theme/tokens.css";
import "../theme/base.css";
import "../theme/hermes.css";
import "./app.css";
import "./phone-panel.css";
import "./phone-touch.css";
import "./phone-desktop.css";
import "../layout/layout.css";
import { getStore, useStore } from "../state/store";
import { Region } from "../ui/Region";
import { MentionContext, type Mentions } from "../chat/parts/Mention";
import { botResolver } from "../chat/parts/mentions";
import { slots } from "../features";
import { Sidebar } from "../sidebar/Sidebar";
import { SpaceRail, useSpaceJump } from "../sidebar/SpaceRail";
import { LeadContext, useLead } from "../lead/useLead";
import { LeadBoard, LeadPeek, LeadStrip, LeadUpdates } from "../lead/Lead";
import { Chat } from "../chat/Chat";
import { HomePage } from "../home/HomePage";
import { DetailsFallback } from "./DetailsFallback";
import { PanelResizer } from "./PanelResizer";
import { TermMenu } from "../sessions/term/TermMenu";
import { TermMediaHost } from "../sessions/TermMediaViewer";
import { SettingsView } from "./SettingsView";
import { AutomationsPage } from "../pages/Automations";
import { PluginsPage } from "../pages/Plugins";
import { RoomsPage } from "../pages/Rooms";
import { AppsPage } from "../apps/AppsPage";
import { TasksPage } from "../tasks/TasksPage";
import { threadFolderHere } from "../threads/folder";
import { ThreadsOverview } from "../threads/ThreadsOverview";
import { SpacePage } from "../spaces/SpacePage";
import { useLookAttributes, useThemeAttribute } from "./theme";
import { applyDocumentZoom, useUiZoom } from "./zoom";
import { useShortcuts } from "./shortcuts";
import { useAsksBadge } from "./badge";
import { useMruTracker } from "./mru";
import { GotoPicker } from "./GotoPicker";
import { startPeers } from "../peers/links";
import { ForwardAsk } from "../peers/ForwardAsk";
import { DeviceAuthorizeHost } from "../chat/cards/DeviceAuthorizeCard";
import { useServerMode } from "./remote";
import { AppNotices } from "./PhoneNotices";
import { drawerCloses, useNarrow } from "./narrow";
import { chatCovered, phoneLayers, usePhoneBack } from "./phoneBack";
import { closeTopOverlay, overlayCount, subscribeOverlays } from "./backLayers";
import { useViewportPin } from "./keyboard";
import { startPower } from "../lib/power";
import { setTerminalCwd, useTermPanel } from "../terminal/state";
import { RestorePicker } from "./RestorePicker";
import { LateNotice } from "../connections/vault/LateNotice";
import { WhatsNewDialog } from "../sidebar/WhatsNewDialog";
import { useNeedsAutoOpen } from "../needs/NeedsTab";
import { t } from "../i18n";
import { useLayoutConfig } from "../layout/layoutConfig";
import { OpsTopBar } from "../layout/OpsTopBar";
import { KanbanView } from "../layout/KanbanView";
import { usePreview } from "../preview/state";
import { onTermSettings, readTermSettings } from "../sessions/term/settings";

// The terminal view (and xterm with it) loads when a session is first opened.
const SessionView = lazy(() => import("../sessions/SessionView").then((m) => ({ default: m.SessionView })));
const SessionPanel = lazy(() => import("../sessions/SessionPlans").then((m) => ({ default: m.SessionPanel })));
// The bottom terminal panel (Ctrl+`) loads the first time it opens, then stays mounted so hidden shells keep running.
const TerminalPanel = lazy(() => import("../terminal/Panel").then((m) => ({ default: m.TerminalPanel })));
// Opt-in Built-in Preview & Design Mode pane (default OFF): loads only when enabled and a local port chip is opened.
const ChatPreviewPane = lazy(() => import("../preview/ChatPreviewPane"));
const PreviewPane = lazy(() => import("../preview/PreviewPane").then((m) => ({ default: m.PreviewPane })));
const MemoHomePage = memo(HomePage);

const EDGE_PX = 24;
const SWIPE_PX = 60;

export function escapeIsTheirs(target: Element | null): boolean {
  if (document.querySelector(".ui-pop, .usage-pop-backdrop")) return true;
  if (!target) return false;
  if (target instanceof HTMLInputElement && target.value) return true;
  if (target.closest("[role='menu'], [role='dialog'], [role='alertdialog'], [role='listbox']")) return true;
  for (let n: Element | null = target; n && n !== document.body; n = n.parentElement) {
    if (n.matches("[aria-haspopup][aria-expanded='true']") || n.querySelector(":scope > [aria-haspopup][aria-expanded='true']")) return true;
  }
  return false;
}

function ownsSideways(el: Element): boolean {
  for (let n: Element | null = el; n && n !== document.body; n = n.parentElement) {
    if (n.matches(".xterm, pre, code, textarea, input")) return true;
    const ox = getComputedStyle(n).overflowX;
    if ((ox === "auto" || ox === "scroll") && n.scrollWidth > n.clientWidth) return true;
  }
  return false;
}

export function App() {
  const narrow = useNarrow();
  useViewportPin(narrow);
  const s = useStore();
  const layout = useLayoutConfig();
  const remote = useServerMode().mode === "remote";
  const uiZoom = useUiZoom();
  const effectiveZoom = layout.config.zoom ?? uiZoom;
  useThemeAttribute(s.ui.theme);
  useLookAttributes(s.ui.look);
  useEffect(() => applyDocumentZoom(effectiveZoom), [effectiveZoom]);
  const lead = useLead(s, layout.config);
  const split = useRef<HTMLDivElement>(null);
  const [small, setSmall] = useState(false);
  const anchored = !!lead;
  useLayoutEffect(() => {
    if (!anchored || !split.current) return;
    const el = split.current;
    const update = () => setSmall(el.clientWidth < 840 || window.innerWidth < 1100);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [anchored]);
  const sheet = lead?.peek && (small || narrow || lead.prefs.openTarget === "replace" ||
    !["space", "chat", "rooms", "session", "tasks", "threads"].includes(s.ui.view));
  useAsksBadge(lead);
  useMruTracker();
  useSpaceJump();
  const term = useTermPanel();
  const preview = usePreview();
  const termSettings = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings);
  const previewOpen = !!preview && (termSettings.preview || narrow);
  const focusTerminals = layout.config.view === "focus-terminals";
  useLayoutEffect(() => {
    getStore().actions.setKanbanBoard(layout.config.view === "kanban");
    if (layout.config.view === "focus-terminals") {
      const st = getStore();
      if (st.getState().ui.panelMax) st.actions.setPanelMax(false);
      if (st.getState().ui.panelOpen) st.actions.togglePanel(false);
    }
  }, [layout.config.view]);
  const prevCustomSideW = useRef<number | undefined>(undefined);
  useEffect(() => {
    const win = document.querySelector<HTMLElement>('[data-testid="window"]');
    if (!win) return;
    const nextW = layout.config.sidebar.width;
    if (nextW !== undefined) {
      win.style.setProperty("--side-w", `${nextW}px`);
    } else if (prevCustomSideW.current !== undefined) {
      win.style.removeProperty("--side-w");
    }
    prevCustomSideW.current = nextW;
  }, [layout.config.sidebar.width]);
  useEffect(() => {
    void s.init();
    void startPeers();
    // close = hide to the tray, keep awake while agents work (Settings › General)
    void startPower();
    // init is idempotent in the store; run once on mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const bot = s.bots.find((b) => b.name === s.selectedBot) ?? null;
  // a new question of this bot turns an open panel to Needs you (a closed one stays closed)
  useNeedsAutoOpen(bot?.name ?? "");
  // the terminal panel's next tab starts in the open thread's folder (the bot's main chat, a folder on another computer: home)
  const threadCwd = s.ui.view === "chat" && bot ? threadFolderHere(s, bot.name, s.ui.thread) : null;
  useEffect(() => setTerminalCwd(threadCwd), [threadCwd]);
  // `@name` in any chat text opens that bot's chat; the open chat's own bot is not a link
  const current = s.ui.view === "chat" ? s.selectedBot : null;
  const mentions = useMemo<Mentions>(() => {
    const names = new Map(s.bots.map((b) => [b.name, b.display_name || b.name]));
    return {
      resolve: botResolver(s.bots),
      nameOf: (b) => names.get(b) ?? b,
      current,
      open: (b) => {
        const st = getStore();
        if (st.getState().ui.panelMax) st.actions.setPanelMax(false);
        void st.actions.selectBot(b);
      },
    };
  }, [s.bots, current]);
  // a bot's chat shows its Details and Plans; a SESSIONS chat shows Plans for that session alone
  // on a server (rule 47) a session of this computer has no Plans panel: its agent's records are here, not there
  const onSession = s.ui.view === "session" && !!s.ui.session;
  const panelOpen = !focusTerminals && s.ui.panelOpen && ((s.ui.view === "chat" && !!bot) || (onSession && !remote));
  // maximised in place: the panel takes the chat column's room; the chat stays mounted (draft, scroll, stream)
  const panelMax = panelOpen && !onSession && s.ui.panelMax;
  // the session panel stays mounted while the panel narrows shut, so its content leaves with it (useLinger)
  const panelShown = useLinger(panelOpen, 320);
  const Details = slots.detailsPanel;
  const close = useCallback(() => getStore().actions.togglePanel(false), []);
  const [drawer, setDrawer] = useState(false);
  const dismissPeek = lead?.peek ? lead.close : undefined;
  const closePeek = useCallback((event: KeyboardEvent) => {
    if (drawer || escapeIsTheirs(event.target as Element | null) || overlayCount() || document.querySelector("[aria-modal=true]")) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!event.repeat) dismissPeek?.();
  }, [drawer, dismissPeek]);
  useShortcuts(dismissPeek ? closePeek : undefined);
  const shown = `${s.ui.view}|${s.selectedBot}|${s.ui.thread}|${s.ui.session}`;
  useEffect(() => setDrawer(false), [s.ui.view, s.ui.thread, s.ui.session, narrow]);
  const lastBot = useRef(s.selectedBot);
  useEffect(() => {
    if (lastBot.current !== null) setDrawer(false);
    lastBot.current = s.selectedBot;
  }, [s.selectedBot]);
  const covered = chatCovered(narrow, { panel: panelOpen, max: panelMax, drawer });
  const overlays = useSyncExternalStore(subscribeOverlays, overlayCount, overlayCount);
  usePhoneBack(narrow, phoneLayers({ view: lead?.peek ? "session" : s.ui.view, back: s.ui.back, panel: panelOpen, max: panelMax, drawer, overlays }), {
    overlay: closeTopOverlay,
    drawer: () => setDrawer(false),
    max: () => s.setPanelMax(false),
    panel: () => s.togglePanel(false),
    page: () => s.closeSettings(),
    view: lead?.close ?? (() => s.openSession(null)),
  });
  const sideWrap = useRef<HTMLDivElement>(null);
  const menuB = useRef<HTMLButtonElement>(null);
  const maxed = useRef(panelMax);
  maxed.current = panelMax;
  useEffect(() => {
    const wrap = sideWrap.current;
    if (!drawer) {
      if (wrap?.contains(document.activeElement)) menuB.current?.focus();
      return;
    }
    wrap?.focus({ preventScroll: true });
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (escapeIsTheirs(e.target as Element | null)) return;
      setDrawer(false);
    };
    window.addEventListener("keydown", key, true);
    return () => window.removeEventListener("keydown", key, true);
  }, [drawer]);
  const pressed = useRef<Element | null>(null);
  const chose = (e: ReactMouseEvent) => {
    const button = pressed.current;
    pressed.current = null;
    const target = e.target as Element;
    if (narrow && e.detail && button && !button.contains(target)) {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    if (narrow && drawerCloses(target)) setDrawer(false);
  };
  useEffect(() => {
    if (!narrow) return;
    let from: { x: number; y: number; open: boolean; close: boolean } | null = null;
    const down = (e: TouchEvent) => {
      const t0 = e.touches[0];
      const at = e.target instanceof Element ? e.target : null;
      if (e.touches.length !== 1 || !at || !t0) {
        from = null;
        return;
      }
      const onDrawer = !!at.closest("[data-testid='side-wrap'], [data-testid='drawer-scrim']");
      const open = t0.clientX <= EDGE_PX && !onDrawer && !maxed.current;
      from = (open || onDrawer) && !ownsSideways(at) ? { x: t0.clientX, y: t0.clientY, open, close: onDrawer } : null;
    };
    const up = (e: TouchEvent) => {
      const t1 = e.changedTouches[0];
      if (!from || !t1) return;
      const dx = t1.clientX - from.x;
      const dy = Math.abs(t1.clientY - from.y);
      if (Math.abs(dx) >= SWIPE_PX && Math.abs(dx) > dy * 1.5) {
        if (dx > 0 && from.open) setDrawer(true);
        if (dx < 0 && from.close) setDrawer(false);
      }
      from = null;
    };
    window.addEventListener("touchstart", down, { passive: true });
    window.addEventListener("touchend", up, { passive: true });
    return () => {
      window.removeEventListener("touchstart", down);
      window.removeEventListener("touchend", up);
    };
  }, [narrow]);
  const exitFocusTerminals = () => void layout.writeLayout({ ...layout.config, view: "default" });
  const showSidebarAgain = () =>
    void layout.writeLayout({ ...layout.config, sidebar: { ...layout.config.sidebar, hidden: false } });
  const showKanban = layout.config.view === "kanban" && s.ui.view === "chat" && s.ui.kanbanBoard;
  // Rooms is a separate page over the board or a focused chat. Only a board card owns the room's return bar.
  const showKanbanReturn = layout.config.view === "kanban" &&
    ((s.ui.view === "chat" && !s.ui.kanbanBoard) || (s.ui.view === "rooms" && s.ui.roomFromKanban));
  const showFocusBar = focusTerminals && !layout.config.topBar.enabled;
  const showSidebarEscape = !narrow && layout.config.sidebar.hidden && !layout.config.topBar.enabled;
  const winStyle: CSSProperties | undefined = layout.config.accent
    ? ({ "--omher-custom-accent": layout.config.accent } as CSSProperties)
    : undefined;

  const primaryMentions = useMemo(() => lead ? { ...mentions, current: lead.name } : mentions, [mentions, lead?.name]);
  const route = lead?.showBoard ? <LeadBoard lead={lead} /> : s.ui.view === "home" ? (
      <MemoHomePage
        onBoard={() => {
          s.setKanbanBoard(true);
          s.showWorkspace();
        }}
      />
    ) : s.ui.view === "settings" ? <SettingsView /> : s.ui.view === "automations" ? (
      <AutomationsPage />
    ) : s.ui.view === "plugins" ? (
      <PluginsPage />
    ) : s.ui.view === "apps" ? (
      <AppsPage />
    ) : s.ui.view === "tasks" ? (
      <TasksPage />
    ) : s.ui.view === "threads" ? (
      <ThreadsOverview />
    ) : s.ui.view === "space" && s.ui.spaceId ? (
      <SpacePage spaceId={s.ui.spaceId} onOpenThread={lead ? s.openThread : undefined} />
    ) : s.ui.view === "rooms" ? (
      <RoomsPage />
    ) : s.ui.view === "session" ? (
      <Suspense fallback={null}>
        <SessionView />
      </Suspense>
    ) : showKanban ? (
      <KanbanView
        config={layout.config}
        onOpenCard={(botName, threadId) => {
          if (threadId) void s.openThread(botName, threadId);
          else void s.selectBot(botName);
        }}
        onOpenRoom={(roomId) => s.openRooms(roomId, { fromKanban: true })}
        onSwitchDefault={() => void layout.writeLayout({ ...layout.config, view: "default" })}
      />
    ) : <Chat role={lead ? "peek" : undefined} />;
  return (
    <LeadContext.Provider value={lead}>
    <MentionContext.Provider value={mentions}>
    <div
      className={`window${panelOpen ? " panel-open" : ""}${panelMax ? " panel-max" : ""}${narrow ? " narrow" : ""}${drawer ? " drawer-open" : ""}`}
      data-testid="window"
      data-layout-view={layout.config.view}
      data-sidebar-compact={!narrow && layout.config.sidebar.compact ? "true" : undefined}
      data-sidebar-hidden={layout.config.sidebar.hidden ? "true" : undefined}
      data-space-rail={!narrow && layout.config.sidebar.rail ? "true" : undefined}
      data-custom-accent={layout.config.accent ? "true" : undefined}
      style={winStyle}
      lang={s.ui.lang}
    >
      {narrow && !panelMax && !panelOpen && (
        <button ref={menuB} type="button" className="menu-b" data-testid="menu" aria-label={t("nav.menu")} aria-expanded={drawer} onClick={() => setDrawer((v) => !v)}>
          <svg className="ic" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M4 7h16M4 12h16M4 17h16" />
          </svg>
        </button>
      )}
      {narrow && drawer && <div className="drawer-scrim" data-testid="drawer-scrim" onClick={() => setDrawer(false)} />}
      {!narrow && layout.config.sidebar.rail && <SpaceRail />}
      <div
        ref={sideWrap}
        className="side-wrap"
        tabIndex={narrow ? -1 : undefined}
        inert={narrow && !drawer}
        data-testid="side-wrap"
        onPointerDownCapture={(e) => {
          pressed.current = narrow && e.pointerType === "touch" ? (e.target as Element).closest("button, [role=button]") : null;
        }}
        onPointerCancelCapture={() => {
          pressed.current = null;
        }}
        onClickCapture={chose}
      >
        <Region name="sidebar">
          <Sidebar drawerOpen={drawer} />
        </Region>
      </div>
      <main className="main" inert={covered} aria-hidden={covered || undefined}>
        <Region name="main" resetKey={shown}>
        <AppNotices />
        {layout.error && (
          <div className="layout-err-banner" role="alert" data-testid="layout-error-banner">
            <span className="layout-err-text">{t("layout.errBanner", { error: layout.error })}</span>
            <button
              type="button"
              className="layout-err-reset"
              onClick={() => void layout.resetLayout()}
              data-testid="layout-error-reset"
            >
              {t("layout.resetShort")}
            </button>
          </div>
        )}
        {layout.config.topBar.enabled && (
          <OpsTopBar
            config={layout.config}
            onReset={() => void layout.resetLayout()}
            onJumpChat={() => s.setKanbanBoard(false)}
            onExitFocus={exitFocusTerminals}
          />
        )}
        {showFocusBar && (
          <div className="focus-bar" role="region" aria-label={t("layout.viewFocus")} data-testid="focus-terminals-bar">
            <span className="focus-bar-label">
              <span className="ops-bar-dot" aria-hidden="true" />
              {t("layout.viewFocus")}
            </span>
            <button
              type="button"
              className="focus-bar-exit"
              onClick={exitFocusTerminals}
              data-testid="focus-terminals-exit"
            >
              {t("layout.focusExit")}
            </button>
          </div>
        )}
        <div ref={split} className="main-split" data-lead-sheet={sheet || undefined}>
          <div className="main-primary" data-testid={lead ? "lead-chat" : undefined} inert={sheet}
            onClickCapture={lead?.peek ? e => {
              // The inspector follows selection. A click in the pinned header must not inspect a sibling.
              if ((e.target as Element).closest("[data-testid=header]")) lead.close();
            } : undefined}>
            {showKanbanReturn && (
              <div className="kb-return-bar" data-testid="kanban-return-bar">
                <button
                  type="button"
                  className="kb-return-btn"
                  onClick={s.ui.view === "rooms" ? s.closeSettings : () => s.setKanbanBoard(true)}
                  data-testid="kanban-return-btn"
                >
                  {t("layout.kanbanBack")}
                </button>
              </div>
            )}
            {lead ? <>
              <LeadStrip lead={lead} />
              <MentionContext.Provider value={primaryMentions}>
                <Chat key={lead.name} botName={lead.name} role="lead" Updates={LeadUpdates} />
              </MentionContext.Provider>
            </> : route}
          </div>
          {lead?.peek && <LeadPeek lead={lead}>{route}</LeadPeek>}
          {previewOpen && (
            <Suspense fallback={null}>
              <PreviewPane target={preview} />
            </Suspense>
          )}
        </div>
        {term.mounted && (
          <Suspense fallback={null}>
            <TerminalPanel />
          </Suspense>
        )}
        <TermMenu />
        <TermMediaHost />
        <ForwardAsk />
        <DeviceAuthorizeHost />
        {/* after an unclean end: which saved terminals come back (restoreAsk.ts) */}
        <RestorePicker />
        <LateNotice />
        {/* once after an update into a new version, or on demand from Settings › General (whatsNew.ts) */}
        <WhatsNewDialog />
        </Region>
      </main>
      {showSidebarEscape && (
        <div className="layout-escape" data-testid="layout-escape-pill">
          <button
            type="button"
            className="layout-escape-btn"
            onClick={showSidebarAgain}
            data-testid="layout-escape-sidebar"
          >
            {t("layout.showSidebar")}
          </button>
          <button
            type="button"
            className="layout-escape-btn"
            onClick={() => void layout.resetLayout()}
            data-testid="layout-escape-reset"
          >
            {t("layout.resetShort")}
          </button>
        </div>
      )}
      {/* inert while closed: the off-screen panel takes no focus and no clicks */}
      <aside className="details" aria-hidden={!panelOpen} inert={!panelOpen} data-testid="details">
        <Region name="panel" resetKey={shown}>
        <PanelResizer open={panelOpen} tab={onSession ? "runs" : s.ui.chatPreview ? "diff" : s.ui.panelTab} max={panelMax} />
        {s.ui.chatPreview && panelOpen ? (
          <Suspense fallback={null}>
            <ChatPreviewPane target={s.ui.chatPreview} onClose={close} />
          </Suspense>
        ) : onSession ? (
          // mounted only while open: a closed panel reads nothing, and reopening it reads the session's run afresh
          panelShown && (
            <Suspense fallback={null}>
              <SessionPanel onClose={close} />
            </Suspense>
          )
        ) : bot &&
          (Details ? (
            <Details bot={bot} open={panelOpen} onClose={close} />
          ) : (
            <DetailsFallback bot={bot} onClose={close} />
          ))}
        </Region>
      </aside>
      <GotoPicker />
    </div>
    </MentionContext.Provider>
    </LeadContext.Provider>
  );
}
