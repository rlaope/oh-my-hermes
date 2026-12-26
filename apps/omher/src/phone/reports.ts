// What the phone page tells the system: the count on the installed app's icon. The desktop's own counts are in
// app/badge.ts, which also reads terminals.
import { useEffect } from "react";
import { selectAsks, selectSidebarBots, type AppState } from "../state/store";
import { threadKey } from "../threads/types";

/** What waits in this page's own lists: open asks, and unread answers of the listed bots and their threads. An unread
 *  chat the page cannot open (one in a folder on the computer) is not counted: nothing here could clear it. */
export const waiting = (s: AppState): number =>
  selectAsks(s).length +
  selectSidebarBots(s).reduce(
    (n, b) => n + (s.unread[b.name] ?? 0) + (s.threads[b.name] ?? []).reduce((m, r) => m + (s.unread[threadKey(b.name, r.thread)] ?? 0), 0),
    0,
  );

/** The icon and the title carry `waiting`. A push changes the icon too (remote/pwa/sw.js), so it is set again when the page
 *  comes back to the front, and never from lists that are not read or whose link is down. */
export function useIconCount(s: AppState): void {
  const n = Math.min(waiting(s), 99);
  const known = s.conn === "open" && s.botsRead;
  useEffect(() => {
    if (!known) return;
    const nav = navigator as Navigator & { setAppBadge?: (count: number) => Promise<void>; clearAppBadge?: () => Promise<void> };
    const show = () => {
      document.title = n ? `(${n}) omher` : "omher";
      void (n ? nav.setAppBadge?.(n) : nav.clearAppBadge?.())?.catch(() => undefined);
    };
    show();
    document.addEventListener("visibilitychange", show);
    return () => document.removeEventListener("visibilitychange", show);
  }, [n, known]);
}
