// The Dock (macOS) or launcher (Linux desktops that show counts) count of what waits on the person: approvals and
// questions open in any bot's chat or SESSIONS chat (the Needs-you strip), bots' requests to type into a terminal, a
// terminal agent's permission or choice dialog (termAsks.ts), a Kanban task blocked on the person (items/blocked.ts),
// plus every bot's unread count (an
// automation's answer that came in counts here until its bot is opened). Windows has no count, so
// the shell lays a small dot over the taskbar button instead (src-tauri/src/lib.rs `asks_badge`).
import { useEffect } from "react";
import { selectAsks, selectSidebarBots, selectUnreadTotal, useStore } from "../state/store";
import { workingBots } from "../state/workStatus";
import { getHost } from "../sessions/host";
import { usePendingRequests } from "../sessions/termShare";
import { useTermAsks } from "../sessions/termAsks";
import { useBlockedAsks } from "../items/blocked";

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
    void getHost()
      .badge(n)
      .catch(() => undefined);
  }, [n]);
  // the tray says how many bots work and how many asks wait (its own line; the Dock count above keeps its meaning)
  const working = workingBots(s, selectSidebarBots(s).map((b) => b.name), Date.now()).length;
  const needs = selectAsks(s).length + bots + terms + blocked;
  useEffect(() => {
    void getHost()
      .trayStatus({ working, needs })
      .catch(() => undefined);
  }, [working, needs, s.ui.lang]);
}
