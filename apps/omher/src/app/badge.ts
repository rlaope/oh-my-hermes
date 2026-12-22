// The Dock (macOS) or launcher (Linux desktops that show counts) count of what waits on the person: approvals and
// questions open in any bot's chat or SESSIONS chat (the Needs-you strip), bots' requests to type into a terminal, a
// terminal agent's permission or choice dialog (termAsks.ts), a Kanban task blocked on the person (items/blocked.ts),
// plus every bot's unread count (an
// automation's answer that came in counts here until its bot is opened). Windows has no count, so
// the shell lays a small dot over the taskbar button instead (src-tauri/src/lib.rs `asks_badge`).
import { useEffect, useSyncExternalStore } from "react";
import { selectAsks, selectSidebarBots, selectUnreadTotal, useStore } from "../state/store";
import { workingBots } from "../state/workStatus";
import { getHost } from "../sessions/host";
import { usePendingRequests } from "../sessions/termShare";
import { useTermAsks } from "../sessions/termAsks";
import { getSessions } from "../sessions/sessions";
import { useBlockedAsks } from "../items/blocked";
import { phonePage } from "./remote";
import { getPushBridge } from "../settings/PushSettings";

/** The number shown: every open ask, at most 99 (the Dock cuts longer labels). */
export const badgeCount = (asks: number) => Math.min(Math.max(0, asks), 99);

export function useAsksBadge(): void {
  const s = useStore();
  // a bot waiting to type into a terminal waits on the person too
  const bots = usePendingRequests().length;
  // a terminal agent stopped on its permission dialog or a choice menu
  const terms = useTermAsks().length;
  // a Kanban task blocked on the person
  const blocked = useBlockedAsks().length;
  const n = badgeCount(selectAsks(s).length + selectUnreadTotal(s) + bots + terms + blocked);
  useEffect(() => {
    if (typeof document !== "undefined") {
      const baseTitle = "omher";
      document.title = n > 0 ? `(${n}) ${baseTitle}` : baseTitle;
    }
    // an installed phone app shows the count on its own icon (the server's Dock is not the phone's)
    if (phonePage()) {
      const nav = navigator as Navigator & { setAppBadge?: (count?: number) => Promise<void>; clearAppBadge?: () => Promise<void> };
      void (n > 0 ? nav.setAppBadge?.(n) : nav.clearAppBadge?.())?.catch(() => undefined);
      return;
    }
    void getHost()
      .badge(n)
      .catch(() => undefined);
  }, [n]);
  const ssStore = getSessions();
  const activeSessionKey = useSyncExternalStore(
    ssStore.subscribe,
    () => {
      if (s.ui.view === "chat") return s.ui.thread ?? "";
      if (s.ui.view === "session" && s.ui.session) {
        return ssStore.getState().list.find((r) => r.id === s.ui.session)?.linkId ?? "";
      }
      return "";
    },
    () => "",
  );
  // Report active focus target to the remote push server so visible chats suppress redundant Web Push.
  useEffect(() => {
    const push = getPushBridge();
    if (!push || typeof document === "undefined" || typeof window === "undefined") return;
    const report = () => {
      const focused = document.visibilityState === "visible" && document.hasFocus() && !s.ui.panelOpen;
      const bot = s.ui.view === "chat" ? (s.selectedBot ?? "") : "";
      const session = activeSessionKey;
      void push.focus({ bot, session, focused });
    };
    const onHide = () => {
      void push.focus({ bot: "", session: "", focused: false });
    };
    report();
    const timer = window.setInterval(report, 30_000);
    window.addEventListener("focus", report);
    window.addEventListener("blur", onHide);
    window.addEventListener("pagehide", onHide);
    document.addEventListener("visibilitychange", report);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", report);
      window.removeEventListener("blur", onHide);
      window.removeEventListener("pagehide", onHide);
      document.removeEventListener("visibilitychange", report);
    };
  }, [s.ui.view, s.selectedBot, activeSessionKey, s.ui.panelOpen]);
  // the tray says how many bots work and how many asks wait (its own line; the Dock count above keeps its meaning)
  const working = workingBots(s, selectSidebarBots(s).map((b) => b.name), Date.now()).length;
  const needs = selectAsks(s).length + bots + terms + blocked;
  useEffect(() => {
    void getHost()
      .trayStatus({ working, needs })
      .catch(() => undefined);
  }, [working, needs, s.ui.lang]);
}
