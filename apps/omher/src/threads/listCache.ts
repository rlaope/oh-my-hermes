// Each bot's last listed threads, kept on this computer (`omher.threadList`), so a reload draws the rows at once
// instead of an empty tree until the bridge's `thread.list` answers (seconds on a real profile). Only what a row needs
// to be drawn is kept (id, title, split, start, last activity); the bridge's answer replaces it, so a row the bridge
// no longer lists goes away then. Versioned (another version is ignored and overwritten), pruned to the bots that
// exist, capped in bots and rows per bot.
import type { ThreadRow } from "./types";

export const THREAD_CACHE_KEY = "omher.threadList";
export const THREAD_CACHE_VERSION = 1;
/** Rows kept per bot: more than the tree shows folded (THREADS_SHOWN) and an open one further down. */
export const CACHE_ROWS = 30;
export const CACHE_BOTS = 24;
const MAX_TITLE = 200;

export type CachedRow = Pick<ThreadRow, "thread" | "title" | "started_at"> & { split?: boolean; last?: number };
export type ThreadCacheMap = Record<string, CachedRow[]>;

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : undefined);

function parseRow(v: unknown): CachedRow | null {
  if (!isObj(v) || typeof v.thread !== "string" || !v.thread || v.thread.length > 200) return null;
  const started = num(v.started_at);
  if (started === undefined) return null;
  const last = num(v.last);
  return {
    thread: v.thread,
    title: typeof v.title === "string" ? v.title.slice(0, MAX_TITLE) : "",
    started_at: started,
    ...(v.split === true ? { split: true } : {}),
    ...(last !== undefined ? { last } : {}),
  };
}

/** The saved rows of the bots in `bots` (all others dropped); {} for nothing saved, a bad value or another version. */
export function parseThreadCache(raw: string | null | undefined, bots: readonly string[]): ThreadCacheMap {
  if (!raw) return {};
  let v: unknown;
  try {
    v = JSON.parse(raw);
  } catch {
    return {};
  }
  if (!isObj(v) || v.v !== THREAD_CACHE_VERSION || !isObj(v.bots)) return {};
  const out: ThreadCacheMap = {};
  for (const [bot, rows] of Object.entries(v.bots)) {
    if (!bots.includes(bot) || !Array.isArray(rows)) continue;
    const kept: CachedRow[] = [];
    for (const r of rows.map(parseRow)) if (r && !kept.some((k) => k.thread === r.thread)) kept.push(r);
    out[bot] = kept.slice(0, CACHE_ROWS);
  }
  return out;
}

/** The value to save for `map`: rows cut to what a row needs, CACHE_ROWS per bot, CACHE_BOTS bots. */
export function buildThreadCache(map: Record<string, readonly ThreadRow[] | readonly CachedRow[]>): string {
  const bots: ThreadCacheMap = {};
  for (const [bot, rows] of Object.entries(map).slice(0, CACHE_BOTS)) {
    bots[bot] = rows.slice(0, CACHE_ROWS).map((r) => ({
      thread: r.thread,
      title: (r.title ?? "").slice(0, MAX_TITLE),
      started_at: r.started_at,
      ...(r.split ? { split: true } : {}),
      ...(r.last ? { last: r.last } : {}),
    }));
  }
  return JSON.stringify({ v: THREAD_CACHE_VERSION, bots });
}

/** A cached row drawn as a listed one until the bridge answers (nothing running, no question, no folder yet). */
export const fromCache = (r: CachedRow): ThreadRow => ({ ...r, cwd: "", running: false, needs: false, message_count: 0 });

/** The store's view of the saved list: read once at boot (pruned to the bots there), then one bot at a time saved. */
export interface ThreadCache {
  read(bots: readonly string[]): ThreadCacheMap;
  save(bot: string, rows: readonly ThreadRow[]): void;
}

/** localStorage-backed cache; writes are batched a moment after the last change. */
export function localThreadCache(delayMs = 400): ThreadCache {
  let map: ThreadCacheMap = {};
  let timer: ReturnType<typeof setTimeout> | null = null;
  const flushCache = () => {
    timer = null;
    try {
      localStorage.setItem(THREAD_CACHE_KEY, buildThreadCache(map));
    } catch {
      /* no storage, or full: the next boot waits for thread.list as before */
    }
  };
  return {
    read(bots) {
      try {
        map = parseThreadCache(localStorage.getItem(THREAD_CACHE_KEY), bots);
      } catch {
        map = {};
      }
      // the bots gone since are dropped from the saved value too
      flushCache();
      return map;
    },
    save(bot, rows) {
      map = { ...map, [bot]: rows.slice(0, CACHE_ROWS).map((r) => parseRow(r)).filter((r): r is CachedRow => !!r) };
      if (timer === null) timer = setTimeout(flushCache, delayMs);
    },
  };
}
