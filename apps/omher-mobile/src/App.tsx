import { useCallback, useEffect, useLayoutEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from "react";
import { LANG_NAMES, LANGS, locale, type Lang } from "../../omher/src/i18n";
import { ChatIcon, ChevronRight, GearIcon, PlusIcon, SearchIcon } from "../../omher/src/ui/icons";
import mark from "../../omher/src/assets/omher-mark-glyph.png";
import { AskCard } from "./AskCard";
import {
  appUpdates,
  dismissUpdateVersion,
  formatCheckedTime,
  formatUpdateSize,
  isUpdateDismissed,
  readDismissedUpdate,
  type UpdateState,
} from "./appUpdates";
import { Chat } from "./Chat";
import { Dialog } from "./Dialog";
import { displayName, mobileStore, routeKey, type Ask, type Route, type ServerView } from "./model";
import { Avatar, Status, botStatus } from "./present";
import { changeLanguage, changeTheme, mobileLanguage, mobileTheme, type Theme } from "./preferences";
import { ServerForm } from "./ServerForm";
import { useMobileShortcut, type MobileShortcut } from "./shortcuts";
import { m } from "./strings";
import type { ManualServer, Server } from "./tunnel";
import { useMobileChatHistory, useVisibleViewport } from "./viewport";

const tabs = ["bots", "activity", "needs", "settings"] as const;
type Tab = typeof tabs[number];

function Mark({ className }: { className?: string }) {
  return <span className={`mobile-mark ${className ?? ""}`} aria-hidden="true" style={{ maskImage: `url(${mark})` }} />;
}

function TabIcon({ tab }: { tab: Tab }) {
  if (tab === "bots") return <ChatIcon size={23} />;
  if (tab === "settings") return <GearIcon size={23} />;
  return <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {tab === "activity" ? <path d="M3 12h4l3-7 4 14 3-7h4" /> : <><path d="M9 18h6M10 21h4M6 15h12l-1.5-3V9a4.5 4.5 0 1 0-9 0v3L6 15Z" /><path d="M12 8v3" /></>}
  </svg>;
}

function filterName(view: ServerView, name: string, query: string) {
  return [view.server.label, view.server.host, name].some((value) => value.toLocaleLowerCase(locale()).includes(query));
}

function AddServer({ onAdd, icon = false }: { onAdd: () => void; icon?: boolean }) {
  return <button type="button" className={icon ? "icon-button add-icon" : "primary add-button"} aria-label={m("addServer")} data-testid="add-server" onClick={onAdd}>
    <PlusIcon size={19} />{!icon && m("addServer")}
  </button>;
}

function Empty({ tab, title, body }: { tab: Tab; title: string; body?: string }) {
  return <div className="empty-view"><span className="empty-icon"><TabIcon tab={tab} /></span><h2>{title}</h2>{body && <p>{body}</p>}</div>;
}

function needsIn(servers: readonly ServerView[]) {
  const all: { view: ServerView; route: Route; item: Ask }[] = [];
  for (const view of servers) {
    for (const bot of view.turnState.bots) {
      for (const item of mobileStore.activeAsks(view, bot.name)) all.push({ view, route: { serverId: view.server.id, bot: bot.name }, item });
    }
  }
  return all.sort((a, b) => b.item.ts - a.item.ts);
}

/** The open chat, with the generation it was opened in (MobileStore.chatKey). */
type OpenChat = Route & { key: string };

export function App() {
  const { servers, activity } = useSyncExternalStore(mobileStore.subscribe, mobileStore.getSnapshot);
  const [tab, setTab] = useState<Tab>("bots");
  const [opened, setOpened] = useState<OpenChat | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [filter, setFilter] = useState("");
  const [setup, setSetup] = useState<true | ManualServer | null>(null);
  const [removing, setRemoving] = useState<Server | null>(null);
  const [theme, setTheme] = useState(mobileTheme);
  const [language, setLanguage] = useState(mobileLanguage);
  const [visible, setVisible] = useState(() => !document.hidden);
  const [shortcutNotice, setShortcutNotice] = useState<MobileShortcut | null>(null);
  const [pickVoice, setPickVoice] = useState(false);
  const [openVoice, setOpenVoice] = useState(false);
  const [callIndicator, setCallIndicator] = useState<HTMLDivElement | null>(null);
  const [callActive, setCallActive] = useState(false);
  const updates = useMemo(() => appUpdates(), []);
  const [updateState, setUpdateState] = useState<UpdateState | null>(null);
  const [dismissedUpdate, setDismissedUpdate] = useState<string | null>(() => readDismissedUpdate());
  const [confirmUpdate, setConfirmUpdate] = useState(false);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [installingUpdate, setInstallingUpdate] = useState(false);

  // Recomputed when a server publishes, not on each draft keystroke. Every change to an ask publishes.
  const needs = useMemo(() => needsIn(servers), [servers]);
  // A chat whose bot left the roster stays closed, even when a bot with the same name is listed again later.
  const route = opened && mobileStore.chatKey(opened) === opened.key ? opened : null;
  const selected = route && servers.find((view) => view.server.id === route.serverId);
  const bot = selected && selected.turnState.bots.find((b) => b.name === route?.bot);
  const showChat = !!(selected && route && bot && tab === "bots");
  const focusedRoute = showChat && visible ? route : null;
  const unread = servers.reduce((total, view) => total + Object.values(view.turnState.unread).reduce((a, b) => a + b, 0), 0);

  const closeChat = useCallback(() => {
    setOpened(null);
    setOpenVoice(false);
  }, []);

  // Forget the open chat and drafts of bots that left the roster and of removed servers. A disconnect, a reconnect
  // or a rename keeps them.
  useEffect(() => {
    if (opened && !route) closeChat();
    setDrafts((prev) => {
      const kept = Object.entries(prev).filter(([key]) => mobileStore.isCurrentChat(key));
      return kept.length === Object.keys(prev).length ? prev : Object.fromEntries(kept);
    });
  }, [servers, opened, route, closeChat]);

  useVisibleViewport();
  useMobileChatHistory(showChat, closeChat);
  useLayoutEffect(() => { mobileStore.focus(focusedRoute); }, [focusedRoute]);

  useEffect(() => {
    const media = matchMedia("(prefers-color-scheme: light)");
    const sync = () => {
      const resolved = theme === "system" ? (media.matches ? "light" : "dark") : theme;
      document.documentElement.dataset.theme = resolved;
      document.querySelector('meta[name="theme-color"]')?.setAttribute("content", resolved === "light" ? "#f6f3fc" : "#100d14");
    };
    sync();
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, [theme]);

  useEffect(() => {
    function visibility() {
      setVisible(!document.hidden);
      if (!document.hidden) mobileStore.resumeNetwork();
    }
    const hide = () => setVisible(false);
    const resume = () => { visibility(); };
    const online = () => { if (!document.hidden) mobileStore.resumeNetwork(); };
    const offline = () => mobileStore.suspendNetwork();
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", resume);
    window.addEventListener("online", online);
    window.addEventListener("offline", offline);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", resume);
      window.removeEventListener("online", online);
      window.removeEventListener("offline", offline);
    };
  }, []);

  useEffect(() => {
    if (!updates || !visible) return;
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    const sync = async () => {
      if (updates.auto) {
        timer = setInterval(() => {
          void updates.state().then((next) => {
            if (!cancelled) setUpdateState(next);
          }).catch(() => {});
        }, 500);
      }
      try {
        const next = await (updates.auto ? updates.auto() : updates.state());
        if (!cancelled) setUpdateState(next);
      } catch {
        /* Transient update check failures stay silent until checked manually. */
      } finally {
        clearInterval(timer);
      }
    };
    void sync();
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [updates, visible]);

  useEffect(() => {
    if (confirmUpdate && updateState?.kind !== "ready" && updateState?.kind !== "needsPermission") {
      setConfirmUpdate(false);
    }
  }, [confirmUpdate, updateState]);

  async function runUpdateCheck() {
    if (!updates || checkingUpdates || updateState?.kind === "checking" || updateState?.kind === "downloading") return;
    setCheckingUpdates(true);
    setUpdateState((prev) => (prev ? { kind: "checking", current: prev.current } : prev));
    const timer = setInterval(() => {
      void updates.state().then((next) => setUpdateState(next)).catch(() => {});
    }, 500);
    try {
      setUpdateState(await updates.check());
    } catch {
      setUpdateState((prev) => (prev ? { kind: "failed", current: prev.current, reason: "network" } : prev));
    } finally {
      clearInterval(timer);
      setCheckingUpdates(false);
    }
  }

  async function confirmInstallUpdate() {
    if (!updates || installingUpdate || updateState?.kind !== "ready") return;
    setInstallingUpdate(true);
    try {
      const result = await updates.install();
      const next = result ?? await updates.state();
      setUpdateState(next);
      if (next.kind !== "needsPermission") setConfirmUpdate(false);
    } catch {
      const next = await updates.state().catch(() => null);
      if (next) setUpdateState(next);
      setConfirmUpdate(false);
    } finally {
      setInstallingUpdate(false);
    }
  }

  async function openUpdateSettings() {
    if (!updates || installingUpdate) return;
    setInstallingUpdate(true);
    try {
      const result = await updates.openInstallSettings();
      const next = result ?? await updates.state();
      setUpdateState(next);
    } catch {
      /* User can reopen install settings from the row button. */
    } finally {
      setInstallingUpdate(false);
      setConfirmUpdate(false);
    }
  }

  function dismissReadyNotice(version: string) {
    dismissUpdateVersion(version);
    setDismissedUpdate(version);
  }

  function updateStatusText(state: UpdateState): string {
    switch (state.kind) {
      case "idle":
        return state.checkedAt !== undefined
          ? m("upToDate", { time: formatCheckedTime(state.checkedAt) })
          : m("upToDatePlain");
      case "checking":
        return m("checking");
      case "downloading":
        return typeof state.percent === "number"
          ? m("downloadingUpdate", { version: state.version, percent: state.percent })
          : m("downloadingUpdatePlain", { version: state.version });
      case "ready":
        return m("updateReady", { version: state.version });
      case "needsPermission":
        return m("needsInstallPermission");
      case "failed":
        if (state.reason === "verify") return m("updateVerify");
        if (state.reason === "storage") return m("updateStorage");
        return m("updateNetwork");
    }
  }

  function navigate(next: Tab) {
    setTab(next);
    setShortcutNotice(null);
  }

  function applyShortcut(shortcut: MobileShortcut) {
    closeChat();
    setTab("bots");
    setFilter("");
    setPickVoice(shortcut === "voice");
    setShortcutNotice(null);
  }

  useMobileShortcut((shortcut) => {
    if (route || tab === "needs" || setup || removing) setShortcutNotice(shortcut);
    else applyShortcut(shortcut);
  });

  function open(next: Route) {
    setTab("bots");
    setOpened({ ...next, key: mobileStore.chatKey(next) });
    setOpenVoice(pickVoice);
    setPickVoice(false);
    void mobileStore.open(next);
  }

  function reconnect(server: Server) {
    if (server.kind === "manual") setSetup(server);
    else void mobileStore.connect(server).catch(() => {});
  }

  const trimmed = filter.trim();
  const query = trimmed && trimmed.toLocaleLowerCase(locale());
  const shortcutAction = shortcutNotice && <>
    <span>{m("newShortcut")}</span>
    <button type="button" onClick={() => applyShortcut(shortcutNotice)}>{m(shortcutNotice === "voice" ? "shortcutVoice" : "shortcutBots")}</button>
    <button type="button" onClick={() => setShortcutNotice(null)}>{m("close")}</button>
  </>;
  const matches = !query ? servers.map((view) => ({ view, bots: view.turnState.bots })) : servers.flatMap((view) => {
    const bots = view.turnState.bots.filter((bot) => filterName(view, `${displayName(bot)} ${bot.name}`, query));
    return bots.length || filterName(view, "", query) ? [{ view, bots }] : [];
  });

  let content: ReactNode;
  if (tab === "bots") {
    content = !servers.length ? (
      <section className="welcome">
        <Mark className="welcome-mark" />
        <h2>{m("connectFirst")}</h2><p>{m("firstBody")}</p>
        <AddServer onAdd={() => setSetup(true)} />
      </section>
    ) : (
      <>
        <div className="bots-search">
          <SearchIcon />
          <input type="search" value={filter} data-testid="bot-filter" aria-label={m("filter")} placeholder={m("filter")} onChange={(event) => setFilter(event.target.value)} />
        </div>
        {pickVoice && <p className="shortcut-hint" role="status">{m("shortcutVoice")}</p>}
        <div className="server-groups">
          {!matches.length && <Empty tab="bots" title={m("noMatch")} />}
          {matches.map(({ view, bots }) => (
            <section className="bot-group" key={view.server.id} data-testid="server-group">
              <header className="group-header">
                <div><h2>{view.server.label}</h2><small>{m(bots.length === 1 ? "oneBot" : "botCount", { count: bots.length })}</small></div>
                <Status state={view.status} />
              </header>
              {!bots.length && <p className="group-empty">{m(view.status === "online" ? "noBots" : view.status)}</p>}
              {bots.map((bot) => {
                const next = { serverId: view.server.id, bot: bot.name };
                const active = route && routeKey(route) === routeKey(next);
                const count = view.turnState.unread[bot.name] ?? 0;
                return (
                  <button type="button" className="bot-row" data-testid="bot-row" data-server={view.server.id} data-bot={bot.name}
                    aria-current={active ? "true" : undefined} disabled={view.status !== "online"}
                    key={bot.name} onClick={() => open(next)}>
                    <Avatar name={displayName(bot)} />
                    <span className="bot-row-main"><strong>{displayName(bot)}</strong><Status state={botStatus(view, bot)} /></span>
                    {count > 0 && <span className="count" aria-label={m("unread", { count })}>{count}</span>}
                    <span className="row-chevron" aria-hidden="true"><ChevronRight size={14} /></span>
                  </button>
                );
              })}
              {view.status === "offline" && <button className="group-reconnect" type="button" onClick={() => reconnect(view.server)}>{m("reconnect")}</button>}
            </section>
          ))}
        </div>
      </>
    );
  } else if (tab === "activity") {
    content = activity.length ? (
      <ol className="activity-list">
        {activity.map((event) => {
          const view = servers.find((item) => item.server.id === event.serverId);
          if (!view) return null;
          const current = view.turnState.bots.find((b) => b.name === event.bot);
          return (
            <li key={event.id} className="activity-entry">
              <div className="activity-mark" aria-hidden="true"><TabIcon tab={event.kind === "question" || event.kind === "approval" ? "needs" : "activity"} /></div>
              <div className="activity-text">
                <strong>{m(event.kind)}</strong>
                <span>{view.server.label}{current && ` · ${displayName(current)}`}</span>
              </div>
              <time dateTime={new Date(event.at).toISOString()}>{new Date(event.at).toLocaleTimeString(locale(), { hour: "numeric", minute: "2-digit" })}</time>
            </li>
          );
        })}
      </ol>
    ) : <Empty tab="activity" title={m("noActivity")} body={m("noActivityBody")} />;
  } else if (tab === "needs") {
    content = needs.length ? (
      <div className="needs-list">
        {needs.map(({ view, route, item }) => (
          <article className="needs-entry" key={JSON.stringify([routeKey(route), item.id])}>
            <div className="needs-source"><Avatar name={route.bot} /><div><strong>{displayName(view.turnState.bots.find((b) => b.name === route.bot)!)}</strong><span>{view.server.label}</span></div></div>
            <AskCard route={route} view={view} item={item} />
          </article>
        ))}
      </div>
    ) : <Empty tab="needs" title={m("noNeeds")} body={m("noNeedsBody")} />;
  } else {
    content = (
      <div className="settings-content">
        <section className="settings-section">
          <div className="settings-heading"><h2>{m("yourServers")}</h2><AddServer onAdd={() => setSetup(true)} /></div>
          {servers.map((view) => (
            <article className="server-settings" key={view.server.id} data-testid="server-settings">
              <div className="group-header">
                <div><h3>{view.server.label}</h3><p>{view.server.kind === "ssh" ? `${view.server.user}@${view.server.host}:${view.server.port}` : view.server.host}</p></div>
                <Status state={view.status} />
              </div>
              {view.server.kind === "ssh" && <details><summary>{m("fingerprint")}</summary><code>{view.server.pinned}</code></details>}
              {view.failure && <p className="error" role="status">{m(view.failure)}</p>}
              <div className="server-controls">
                {view.status === "offline" ? <button type="button" data-testid="server-reconnect" onClick={() => reconnect(view.server)}>{m("reconnect")}</button>
                  : <button type="button" data-testid="server-disconnect" onClick={() => mobileStore.disconnect(view.server.id)}>{m("disconnect")}</button>}
                <button type="button" data-testid="server-remove" onClick={() => setRemoving(view.server)}>{m("remove")}</button>
              </div>
            </article>
          ))}
        </section>
        <section className="settings-section appearance">
          <h2>{m("appearance")}</h2>
          <label>{m("theme")}<select data-testid="setting-theme" value={theme} onChange={(event) => {
            const value = event.target.value as Theme;
            changeTheme(value);
            setTheme(value);
          }}>
            {(["system", "dark", "light"] as const).map((value) => <option key={value} value={value}>{m(value)}</option>)}
          </select></label>
          <label>{m("language")}<select data-testid="setting-language" value={language} onChange={(event) => {
            const value = event.target.value as Lang;
            changeLanguage(value);
            setLanguage(value);
          }}>
            {LANGS.map((value) => <option key={value} value={value}>{LANG_NAMES[value]}</option>)}
          </select></label>
        </section>
        {updates && updateState && (
          <section className="settings-section" data-testid="update-section">
            <h2>{m("updates")}</h2>
            <div className="settings-row">
              <span>{m("version")}</span>
              <span className="muted update-version">{updateState.current}</span>
            </div>
            <div className="settings-row update-status-row">
              <span className="muted update-status" role="status" data-testid="update-status">{updateStatusText(updateState)}</span>
              {updateState.kind === "idle" && (
                <button type="button" data-testid="update-action" disabled={checkingUpdates} onClick={() => void runUpdateCheck()}>{m("checkNow")}</button>
              )}
              {updateState.kind === "checking" && (
                <button type="button" data-testid="update-action" disabled>{m("checkNow")}</button>
              )}
              {updateState.kind === "ready" && (
                <button type="button" className="primary" data-testid="update-action" onClick={() => setConfirmUpdate(true)}>{m("install")}</button>
              )}
              {updateState.kind === "needsPermission" && (
                <button type="button" data-testid="update-action" disabled={installingUpdate} onClick={() => void openUpdateSettings()}>{m("openSettings")}</button>
              )}
              {updateState.kind === "failed" && (
                <button type="button" data-testid="update-action" disabled={checkingUpdates} onClick={() => void runUpdateCheck()}>{m("retry")}</button>
              )}
            </div>
          </section>
        )}
      </div>
    );
  }

  const showUpdateNotice = !!(
    updates &&
    updateState?.kind === "ready" &&
    tab !== "settings" &&
    !callActive &&
    !isUpdateDismissed(updateState.version, dismissedUpdate)
  );

  return (
    <div className="app" data-tab={tab} data-chat={showChat}>
      <div className="rail-brand"><Mark /></div>
      <main className="main-view">
        <header className="main-header">
          <div className="wordmark"><Mark /><span>omher</span></div>
          <div className="page-title"><h1>{m(tab)}</h1>{tab === "bots" && servers.length > 0 && <span>{m("liveCount", { count: servers.filter((item) => item.status === "online").length })}</span>}</div>
          {tab === "bots" && servers.length > 0 && <AddServer icon onAdd={() => setSetup(true)} />}
        </header>
        <div className="call-indicator-slot" ref={setCallIndicator} />
        {showUpdateNotice && updateState?.kind === "ready" && (
          <div className="banner update-notice" data-testid="update-notice" role="region" aria-label={m("updates")}>
            <span>{m("updateNotice", { version: updateState.version })}</span>
            <div className="update-notice-actions">
              <button type="button" className="primary" data-testid="update-notice-install" onClick={() => setConfirmUpdate(true)}>{m("install")}</button>
              <button type="button" data-testid="update-notice-later" onClick={() => dismissReadyNotice(updateState.version)}>{m("later")}</button>
            </div>
          </div>
        )}
        <div className="main-scroll">{content}</div>
      </main>
      <div className="chat-stage" hidden={tab !== "bots"}>
        {route && bot && selected ? (
          <Chat key={route.key} route={route} view={selected} bot={bot}
            draft={drafts[route.key] ?? ""} setDraft={(text) => setDrafts((prev) => ({ ...prev, [route.key]: text }))}
            onBack={closeChat} onReconnect={() => reconnect(selected.server)} visible={visible} active={showChat}
            callIndicator={callIndicator} onReturnToCall={() => navigate("bots")} onCallActive={setCallActive}
            voiceShortcut={openVoice} onVoiceShortcut={() => setOpenVoice(false)}
            shortcutNotice={shortcutAction && <div className="shortcut-in-sheet" role="status">{shortcutAction}</div>} />
        ) : <Empty tab="bots" title={m("openChat")} />}
      </div>
      <nav className="tab-bar" aria-label="omher">
        {tabs.map((item) => {
          const count = item === "needs" ? needs.length : item === "bots" ? unread : 0;
          return <button type="button" key={item} data-testid={`tab-${item}`} aria-current={tab === item ? "page" : undefined}
            aria-label={m(item)} title={m(item)} onClick={() => navigate(item)}>
            <span className="tab-icon"><TabIcon tab={item} />{count > 0 && <span className="count">{count}</span>}</span>
            <span className="tab-name">{m(item)}</span>
          </button>;
        })}
      </nav>
      {shortcutAction && <div className="shortcut-notice" role="status">{shortcutAction}</div>}
      {setup && <ServerForm existing={setup === true ? undefined : setup} onClose={() => setSetup(null)} />}
      {removing && <Dialog title={m("removeServer", { server: removing.label })} onClose={() => setRemoving(null)}>
        <p>{m("removeBody")}</p>
        <div className="dialog-actions">
          <button type="button" onClick={() => setRemoving(null)}>{m("cancel")}</button>
          <button type="button" className="primary" onClick={() => { mobileStore.remove(removing.id); setRemoving(null); }}>{m("remove")}</button>
        </div>
      </Dialog>}
      {confirmUpdate && updates && (updateState?.kind === "ready" || updateState?.kind === "needsPermission") && (
        <Dialog title={m("installTitle", { version: updateState.version })} testId="update-confirm" busy={installingUpdate}
          onClose={() => { if (!installingUpdate) setConfirmUpdate(false); }}>
          {updateState.kind === "ready" ? (
            <>
              <div className="update-confirm-body">
                <p>{m("installVerified", { size: formatUpdateSize(updateState.bytes) })}</p>
                <p>{m("installBody")}</p>
              </div>
              <div className="dialog-actions">
                <button type="button" data-testid="update-confirm-cancel" disabled={installingUpdate} onClick={() => setConfirmUpdate(false)}>{m("cancel")}</button>
                <button type="button" className="primary" data-testid="update-confirm-install" disabled={installingUpdate} onClick={() => void confirmInstallUpdate()}>{m("install")}</button>
              </div>
            </>
          ) : (
            <>
              <div className="update-confirm-body">
                <p>{m("needsInstallPermission")}</p>
              </div>
              <div className="dialog-actions">
                <button type="button" data-testid="update-confirm-cancel" disabled={installingUpdate} onClick={() => setConfirmUpdate(false)}>{m("cancel")}</button>
                <button type="button" className="primary" data-testid="update-confirm-settings" disabled={installingUpdate} onClick={() => void openUpdateSettings()}>{m("openSettings")}</button>
              </div>
            </>
          )}
        </Dialog>
      )}
    </div>
  );
}
