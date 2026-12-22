import { lazy, Suspense, useEffect, useMemo, useRef, useLayoutEffect, useSyncExternalStore, type CSSProperties } from "react";
import { useLinger } from "./useLinger";
import "../theme/tokens.css";
import "../theme/base.css";
import "../theme/hermes.css";
import "./app.css";
import "../layout/layout.css";
import { getStore, useStore } from "../state/store";
import { MentionContext, type Mentions } from "../chat/parts/Mention";
import { botResolver } from "../chat/parts/mentions";
import { slots } from "../features";
import { Sidebar } from "../sidebar/Sidebar";
import { SpaceRail, useSpaceJump } from "../sidebar/SpaceRail";
import { Chat } from "../chat/Chat";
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
import { ThreadsOverview } from "../threads/ThreadsOverview";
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
import { startPower } from "../lib/power";
import { setTerminalCwd, useTermPanel } from "../terminal/state";
import { RestorePicker } from "./RestorePicker";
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

export function App() {
  const s = useStore();
  const layout = useLayoutConfig();
  const remote = useServerMode().mode === "remote";
  const uiZoom = useUiZoom();
  const effectiveZoom = layout.config.zoom ?? uiZoom;
  useThemeAttribute(s.ui.theme);
  useLookAttributes(s.ui.look);
  useEffect(() => applyDocumentZoom(effectiveZoom), [effectiveZoom]);
  useShortcuts();
  useAsksBadge();
  useMruTracker();
  useSpaceJump();
  const term = useTermPanel();
  const preview = usePreview();
  const termSettings = useSyncExternalStore(onTermSettings, readTermSettings, readTermSettings);
  const previewOpen = !!preview && termSettings.preview;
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
  // the terminal panel's next tab starts in the open thread's folder (the bot's main chat: home)
  const threadCwd = s.ui.view === "chat" && bot && s.ui.thread ? ((s.threads[bot.name] ?? []).find((r) => r.thread === s.ui.thread)?.cwd ?? null) : null;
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
  const close = () => s.togglePanel(false);
  const exitFocusTerminals = () => void layout.writeLayout({ ...layout.config, view: "default" });
  const showSidebarAgain = () =>
    void layout.writeLayout({ ...layout.config, sidebar: { ...layout.config.sidebar, hidden: false } });
  const showKanban = layout.config.view === "kanban" && s.ui.view === "chat" && s.ui.kanbanBoard;
  // Rooms is a separate page over the board or a focused chat. Only a board card owns the room's return bar.
  const showKanbanReturn = layout.config.view === "kanban" &&
    ((s.ui.view === "chat" && !s.ui.kanbanBoard) || (s.ui.view === "rooms" && s.ui.roomFromKanban));
  const showFocusBar = focusTerminals && !layout.config.topBar.enabled;
  const showSidebarEscape = layout.config.sidebar.hidden && !layout.config.topBar.enabled;
  const winStyle: CSSProperties | undefined = layout.config.accent
    ? ({ "--omher-custom-accent": layout.config.accent } as CSSProperties)
    : undefined;

  return (
    <MentionContext.Provider value={mentions}>
    <div
      className={`window${panelOpen ? " panel-open" : ""}${panelMax ? " panel-max" : ""}`}
      data-testid="window"
      data-layout-view={layout.config.view}
      data-sidebar-compact={layout.config.sidebar.compact ? "true" : undefined}
      data-sidebar-hidden={layout.config.sidebar.hidden ? "true" : undefined}
      data-space-rail={layout.config.sidebar.rail ? "true" : undefined}
      data-custom-accent={layout.config.accent ? "true" : undefined}
      style={winStyle}
      lang={s.ui.lang}
    >
      {layout.config.sidebar.rail && <SpaceRail />}
      <Sidebar />
      <main className="main" inert={panelMax} aria-hidden={panelMax || undefined}>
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
        <div className="main-split">
          <div className="main-primary">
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
            {s.ui.view === "settings" ? <SettingsView /> : s.ui.view === "automations" ? (
              <AutomationsPage />
            ) : s.ui.view === "plugins" ? (
              <PluginsPage />
            ) : s.ui.view === "apps" ? (
              <AppsPage />
            ) : s.ui.view === "tasks" ? (
              <TasksPage />
            ) : s.ui.view === "threads" ? (
              <ThreadsOverview />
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
            ) : <Chat />}
          </div>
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
      </aside>
      <GotoPicker />
    </div>
    </MentionContext.Provider>
  );
}
