// Each bot's last `plugins.list`, kept in memory for the life of the page (never written anywhere), so opening
// Plugins again or switching back to a bot shows that list at once while one read refreshes it. Every read for a bot
// lands on that bot's own entry, so a late answer never reaches another bot's rows; one bot has at most one read
// running and at most one more queued behind it. Nothing here gives up on a read the bridge still serves: a second
// `plugins.list` would queue behind the first on the bot's gateway connection and ask Hermes for the same work twice.
import type { PluginRow } from "../lib/protocol";

/** One bot's list as the page knows it. */
export interface PluginList {
  /** The last list Hermes gave; null before the first answer. Kept through a failure. */
  rows: PluginRow[] | null;
  /** The last read failed (its error in `error`); cleared by the next answer. */
  failed: boolean;
  error: unknown;
  /** When the read now running started (ms since epoch); null while none runs. */
  since: number | null;
}

/** How long a burst of change events for one bot waits before its one read: a bridge-side install sends
 *  `plugin.added` and `plugins.update` back to back, as separate frames. */
export const CHANGE_WINDOW_MS = 250;

const NONE: PluginList = { rows: null, failed: false, error: null, since: null };

export interface PluginLists {
  get(bot: string): PluginList;
  subscribe(fn: () => void): () => void;
  /** The page shows this bot: read unless a read already runs (its answer is as fresh). */
  show(bot: string): void;
  /** Something changed for this bot (a write the page made): read now, or once more after the read running. */
  reread(bot: string): void;
  /** A change event: one `reread` for a burst of them. */
  changed(bot: string): void;
  /** The bot came online or the bridge came back: read again only when the last read failed and none runs. */
  retry(bot: string): void;
  /** The bot is no longer shown: drop its change still waiting for a read and the read queued behind the one running
   *  (that one still lands on its entry). Shown again, it is read anyway. */
  cancel(bot: string): void;
  /** Forget every bot outside `names` (no longer listed), except one whose read still runs. */
  keepOnly(names: Set<string>): void;
}

export function createPluginLists(read: (bot: string) => Promise<PluginRow[]>, now: () => number = Date.now): PluginLists {
  const lists = new Map<string, PluginList>();
  const queued = new Set<string>();
  const bursts = new Map<string, ReturnType<typeof setTimeout>>();
  const fns = new Set<() => void>();

  const get = (bot: string) => lists.get(bot) ?? NONE;
  const put = (bot: string, next: PluginList) => {
    lists.set(bot, next);
    for (const f of [...fns]) f();
  };

  const start = (bot: string) => {
    put(bot, { ...get(bot), since: now() });
    read(bot).then(
      (rows) => settle(bot, { rows, failed: false, error: null, since: null }),
      (error: unknown) => settle(bot, { rows: get(bot).rows, failed: true, error, since: null }),
    );
  };
  const settle = (bot: string, next: PluginList) => {
    put(bot, next);
    if (queued.delete(bot)) start(bot);
  };

  const reread = (bot: string) => {
    if (get(bot).since === null) start(bot);
    else queued.add(bot);
  };

  return {
    get,
    subscribe(fn) {
      fns.add(fn);
      return () => fns.delete(fn);
    },
    show(bot) {
      if (get(bot).since === null) start(bot);
    },
    reread,
    changed(bot) {
      if (bursts.has(bot)) return;
      bursts.set(
        bot,
        setTimeout(() => {
          bursts.delete(bot);
          reread(bot);
        }, CHANGE_WINDOW_MS),
      );
    },
    retry(bot) {
      const l = get(bot);
      if (l.failed && l.since === null) start(bot);
    },
    cancel(bot) {
      clearTimeout(bursts.get(bot));
      bursts.delete(bot);
      queued.delete(bot);
    },
    keepOnly(names) {
      let gone = false;
      for (const bot of [...lists.keys()]) {
        if (names.has(bot)) continue;
        queued.delete(bot);
        clearTimeout(bursts.get(bot));
        bursts.delete(bot);
        // a read still running keeps its entry, so the bot never gets a second read beside it; the next prune drops it
        if (get(bot).since !== null) continue;
        lists.delete(bot);
        gone = true;
      }
      if (gone) for (const f of [...fns]) f();
    },
  };
}
