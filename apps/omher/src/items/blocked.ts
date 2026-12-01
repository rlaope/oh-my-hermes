// Blocked Kanban tasks in Needs you (K5): a task Hermes marked `blocked`, assigned to a bot of this computer, that waits
// on the person by the kind Hermes typed it with (board.ts `waitsOnPerson`), joins the asks wherever they show: the
// sidebar's strip and list, the right panel's Needs you, ⌘J and the Dock count. Its entry opens Tasks › Items on that bot
// with the item page open, where Unblock and the comment box are. Read from the one shared board read (board.ts, rule
// 77), lazily (never at boot), never on a server (remote-only mode, rule 47) and never for a bot of another computer.
import { useEffect, useMemo, useSyncExternalStore } from "react";
import { getStore, KANBAN_ASK, setKanbanAskOpen, useStore } from "../state/store";
import { remoteOnly, useServerMode } from "../app/remote";
import { poolWaitFor } from "../settings/accounts/poolWait";
import { setItemsView, setScope } from "../tasks/state";
import { BOARD_POLL_MS, blockedAsks, boardNow, readBoard, useBoard, type BlockedAsk } from "./board";

export type { BlockedAsk } from "./board";

const localNames = (bots: readonly { name: string; host?: unknown }[]) => new Set(bots.filter((b) => !b.host).map((b) => b.name));
const pool = (bot: string) => poolWaitFor(bot);

/** The blocked tasks waiting on the person now (for ⌘J, outside React). */
export function blockedNow(): BlockedAsk[] {
  if (remoteOnly()) return [];
  return blockedAsks(boardNow(), localNames(getStore().getState().bots), pool);
}

/** The blocked tasks waiting on the person, oldest first. */
export function useBlockedAsks(): BlockedAsk[] {
  const read = useBoard();
  const bots = useStore().bots;
  const mode = useServerMode().mode;
  return useMemo(() => (mode === "remote" ? [] : blockedAsks(read, localNames(bots), pool)), [read, bots, mode]);
}

/** The key a blocked task goes by in ⌘J's order and `jumpToAsk`: `kanban:<bot>`, the task id as the ask's id. */
export const blockedKey = (a: Pick<BlockedAsk, "bot">) => `${KANBAN_ASK}${a.bot}`;

/** Whether Needs you may read the board now: the bridge on this computer is connected, a bot of this computer is
 *  listed, and the app is not in remote-only mode (rule 47). */
export function useBoardOn(): boolean {
  const s = useStore();
  const mode = useServerMode().mode;
  return s.conn === "open" && mode === "local" && s.bots.some((b) => !b.host);
}

/** Read the board for Needs you, lazily: nothing at boot; the first read is the first minute's poll (or `useBoardNow`,
 *  when a Needs-you list shows first), then every minute while the window shows, and when the window comes back to
 *  the front once a board was read. The shared read keeps each answer 30 s, so the board view open beside it asks no
 *  second time. */
export function useBoardPoll(on: boolean): void {
  useEffect(() => {
    if (!on) return;
    const id = setInterval(() => {
      if (document.visibilityState !== "hidden") void readBoard();
    }, BOARD_POLL_MS);
    const back = () => {
      if (boardNow()) void readBoard();
    };
    window.addEventListener("focus", back);
    return () => {
      clearInterval(id);
      window.removeEventListener("focus", back);
    };
  }, [on]);
}

/** A Needs-you list shows (the panel's tab, the strip's open list): read the board now if it was not read yet. */
export function useBoardNow(show: boolean): void {
  const on = useBoardOn();
  useEffect(() => {
    if (show && on) void readBoard();
  }, [show, on]);
}

// ---- the item to open in Tasks › Items --------------------------------------------------------------------------------

let target: { bot: string; task: string } | null = null;
const subs = new Set<() => void>();
const changed = () => subs.forEach((fn) => fn());

/** The item page Tasks › Items should open next (set by a Needs-you entry or ⌘J). */
export function useItemsTarget(): { bot: string; task: string } | null {
  return useSyncExternalStore(
    (fn) => {
      subs.add(fn);
      return () => void subs.delete(fn);
    },
    () => target,
    () => target,
  );
}

/** Take the task to open for `bot`, once: null when none waits for that bot. */
export function takeItemsTarget(bot: string | undefined): string | null {
  if (!target || target.bot !== bot) return null;
  const task = target.task;
  target = null;
  changed();
  return task;
}

/** Open Tasks › Items › This bot on `bot` with the item page of `task`. */
export function openItem(bot: string, task: string): void {
  target = { bot, task };
  changed();
  setScope("items");
  setItemsView("bot");
  getStore().actions.openTasks();
}

setKanbanAskOpen(openItem);
