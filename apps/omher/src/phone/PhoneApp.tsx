import "../theme/tokens.css";
import "../theme/base.css";
import "../theme/hermes.css";
import "../app/app.css";
import "../app/phone-touch.css";
import "./phone-app.css";
import { useEffect, useMemo, useSyncExternalStore } from "react";
import { Chat } from "../chat/Chat";
import { MentionContext, type Mentions } from "../chat/parts/Mention";
import { botResolver } from "../chat/parts/mentions";
import { closeTopOverlay, overlayCount, subscribeOverlays } from "../app/backLayers";
import { useViewportPin } from "../app/keyboard";
import { usePhoneBack } from "../app/phoneBack";
import { useLookAttributes, useThemeAttribute } from "../app/theme";
import { onNotificationBot, onNotificationSession, phoneNotice } from "../lib/notifyClick";
import { getStore, selectAsks, useStore } from "../state/store";
import { Region } from "../ui/Region";
import { t } from "../i18n";
import { closeThreads, lastMove, move, phoneScreens, showTab, useNav, type Tab } from "./nav";
import { AskSheet } from "./AskSheet";
import { BotList } from "./BotList";
import { NeedsList } from "./NeedsList";
import { openLinks } from "./links";
import { PhoneNotice, say } from "./PhoneNotice";
import { PhoneRoom } from "./PhoneRoom";
import { PhoneSettings } from "./PhoneSettings";
import { ThreadSheet } from "./ThreadSheet";
import { listUnread, useIconCount, useSeenChat } from "./reports";

const TABS: readonly { tab: Tab; label: "nav.bots" | "nd.tab" | "set.title"; path: string }[] = [
  { tab: "bots", label: "nav.bots", path: "M4 5h16v11H9l-5 4z" },
  { tab: "needs", label: "nd.tab", path: "M12 4a5 5 0 0 1 5 5v4l2 3H5l2-3V9a5 5 0 0 1 5-5zM10 19h4" },
  { tab: "settings", label: "set.title", path: "M4 7h9m4 0h3M4 17h3m4 0h9M13 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0M7 17a2 2 0 1 0 4 0 2 2 0 1 0-4 0" },
];

/** Opens a bot's chat, or one thread of it, from a notification, a row or a card: at once, so the message box is that
 *  chat's before anything can be typed. An id the thread list does not have yet may be a chat in a folder on the computer
 *  (rule 113), which a phone does not open: no chat is open until the list answers, and an answer that comes after the
 *  person went somewhere else moves nothing. */
export function openChat(bot: string, thread?: string | null): void {
  const { getState, actions } = getStore();
  const turn = move();
  closeThreads();
  const listed = () => (getState().threads[bot] ?? []).some((r) => r.thread === thread);
  if (!thread) return void actions.selectBot(bot);
  if (listed()) return void actions.openThread(bot, thread);
  actions.showHome();
  const before = getState().threads[bot];
  void actions.loadThreads(bot).then(() => {
    if (!lastMove(turn) || getState().ui.view !== "home") return;
    if (listed()) return actions.openThread(bot, thread);
    // a list that was read is a new one, an empty one too; a failed read keeps the old
    if (getState().threads[bot] === before) return phoneNotice("conversationOffline");
    showTab("needs"); // what a folder chat asks is answered here
  });
}

export function openRoom(id: string): void {
  move();
  getStore().actions.openRooms(id);
}

export function PhoneApp() {
  const s = useStore();
  const nav = useNav();
  useViewportPin(true);
  useThemeAttribute(s.ui.theme);
  useLookAttributes(s.ui.look);
  useEffect(openLinks, []);
  useIconCount(s);
  useSeenChat(s);
  useEffect(() => {
    void s.init();
    onNotificationBot(openChat);
    // a notice about a terminal, from an omher before this one: the bot list is where it lands
    onNotificationSession(() => {
      move();
      s.showHome();
    });
    // run once: init is idempotent in the store
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const bot = s.bots.find((b) => b.name === s.selectedBot) ?? null;
  const view = s.ui.view === "chat" && bot ? "chat" : s.ui.view === "rooms" && s.ui.roomId ? "rooms" : "home";
  const overlays = useSyncExternalStore(subscribeOverlays, overlayCount, overlayCount);
  usePhoneBack(true, phoneScreens({ tab: nav.tab, view, thread: s.ui.thread, threads: nav.threads, overlays }), {
    overlay: closeTopOverlay,
    drawer: closeThreads,
    max: () => bot && void s.openThread(bot.name, null),
    view: () => s.showHome(),
    page: () => showTab("bots"),
    panel: () => undefined,
  });
  const mentions = useMemo<Mentions>(() => {
    const names = new Map(s.bots.map((b) => [b.name, b.display_name || b.name]));
    return {
      resolve: botResolver(s.bots),
      nameOf: (b) => names.get(b) ?? b,
      current: view === "chat" ? s.selectedBot : null,
      open: (b) => openChat(b),
    };
  }, [s.bots, s.selectedBot, view]);

  // a control of the shared chat that leads to a page or a panel only the computer has: stay, and say where it is
  const away = s.ui.panelOpen || !["home", "chat", "rooms"].includes(s.ui.view);
  useEffect(() => {
    if (!away) return;
    const { getState, actions } = getStore();
    if (getState().ui.panelOpen) actions.togglePanel(false);
    if (!["home", "chat", "rooms"].includes(getState().ui.view)) actions.closeSettings();
    say("phone.onComputer");
  }, [away]);

  const asks = selectAsks(s).length;
  const unread = listUnread(s);
  const title = TABS.find((x) => x.tab === nav.tab)!.label;
  return (
    <MentionContext.Provider value={mentions}>
      <div className="window narrow phone" data-testid="phone" data-view={view} lang={s.ui.lang}>
        <PhoneNotice />
        {view !== "home" && (
          <button
            type="button"
            className="menu-b"
            data-testid="phone-back"
            aria-label={t("page.back")}
            onClick={() => (view === "chat" && s.ui.thread && bot ? void s.openThread(bot.name, null) : s.showHome())}
          >
            <svg className="ic" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M15 5l-7 7 7 7" />
            </svg>
          </button>
        )}
        <main className="main">
          <Region name="main" resetKey={`${view}|${nav.tab}|${s.selectedBot}|${s.ui.thread}|${s.ui.roomId}`}>
            {view === "chat" ? (
              <Chat />
            ) : view === "rooms" ? (
              <PhoneRoom key={s.ui.roomId} id={s.ui.roomId!} />
            ) : (
              <>
                <header className="ph-top">
                  <h1>{t(title)}</h1>
                </header>
                <div className="ph-scroll" key={nav.tab}>
                  {nav.tab === "bots" ? <BotList /> : nav.tab === "needs" ? <NeedsList /> : <PhoneSettings />}
                </div>
                <nav className="ph-tabs" aria-label={t("phone.places")}>
                  {TABS.map(({ tab, label, path }) => {
                    const n = tab === "needs" ? asks : tab === "bots" ? unread : 0;
                    return (
                      <button
                        key={tab}
                        type="button"
                        aria-current={nav.tab === tab ? "page" : undefined}
                        aria-label={n ? `${t(label)}, ${tab === "needs" ? (n === 1 ? t("needs.one") : t("needs.many", { n })) : t("thread.unread", { n })}` : undefined}
                        onClick={() => showTab(tab)}
                        data-testid={`phone-tab-${tab}`}
                      >
                        <span className="ph-tab-i">
                          <svg className="ic" viewBox="0 0 24 24" aria-hidden="true">
                            <path d={path} />
                          </svg>
                          {n > 0 && <span className={`ph-n${tab === "needs" ? " needs" : ""}`}>{n > 9 ? "9+" : n}</span>}
                        </span>
                        {t(label)}
                      </button>
                    );
                  })}
                </nav>
              </>
            )}
          </Region>
        </main>
        {view === "chat" && bot && nav.threads && <ThreadSheet bot={bot} />}
        <AskSheet />
      </div>
    </MentionContext.Provider>
  );
}
