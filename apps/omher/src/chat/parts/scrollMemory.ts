// Rule 104. The absence of a bookmark means "follow the latest message", including
// messages that arrived while the app was closed. Storage is optional in a WebView.
export type SavedScroll = { top: number; pinned: boolean; anchor?: string; offset?: number };
const STORAGE = "omher.reading.v1";
const LIMIT = 100;
const validId = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{16}$/.test(v);

// A compact lookup key, not a security boundary. Never store a raw workspace path,
// room, profile or message ID. The two namespaces cannot share a bookmark.
export function readingId(value: string): string {
  let a = 0x811c9dc5;
  let b = 0x9747b28c;
  for (let i = 0; i < value.length; i++) {
    a = Math.imul(a ^ value.charCodeAt(i), 0x01000193);
    b = Math.imul(b ^ value.charCodeAt(i), 0x5bd1e995);
  }
  return [a, b].map((n) => (n >>> 0).toString(16).padStart(8, "0")).join("");
}

export const chatScrollKey = (chat: string) => "chat:" + chat;
export const roomScrollKey = (host: string | null, room: string) => JSON.stringify(["room", host, room]);

function read(): Map<string, SavedScroll> {
  const entries = new Map<string, SavedScroll>();
  try {
    const raw = localStorage.getItem(STORAGE);
    if (!raw || raw.length > 32768) return entries;
    const rows: unknown = JSON.parse(raw);
    if (!Array.isArray(rows)) return entries;
    for (const row of rows.slice(-LIMIT)) {
      if (!Array.isArray(row)) continue;
      const [id, top, anchor, offset] = row;
      if (!validId(id) || !Number.isFinite(top) || top < 0) continue;
      if (anchor == null) entries.set(id, { top, pinned: false });
      else if (validId(anchor) && Number.isFinite(offset)) entries.set(id, { top, pinned: false, anchor, offset });
    }
  } catch { /* Corrupt or unavailable storage starts at the tail. */ }
  return entries;
}

const saved = read();
let pending: ReturnType<typeof setTimeout> | undefined;

export function flushScroll() {
  if (pending === undefined) return;
  clearTimeout(pending);
  pending = undefined;
  try {
    const rows = [];
    for (const [id, pos] of saved) {
      if (!pos.pinned) rows.push([id, pos.top, pos.anchor, pos.offset]);
    }
    if (rows.length) localStorage.setItem(STORAGE, JSON.stringify(rows));
    else localStorage.removeItem(STORAGE);
  } catch { /* Keep the in-memory positions even when storage is full. */ }
}

export function getScroll(key: string): SavedScroll | undefined {
  return saved.get(readingId(key));
}

export function saveScroll(key: string, pos: SavedScroll): void {
  if (!Number.isFinite(pos.top) || pos.top < 0) return;
  const id = readingId(key);
  const prev = saved.get(id);
  if (prev?.pinned === pos.pinned && (pos.pinned ||
      (prev.top === pos.top && prev.anchor === pos.anchor && prev.offset === pos.offset))) return;
  saved.delete(id);
  saved.set(id, pos);
  if (saved.size > LIMIT) saved.delete(saved.keys().next().value!);
  // Bound synchronous writes during a long scroll, even if the host exits without pagehide.
  pending ??= setTimeout(flushScroll, 150);
  if (pos.pinned || !prev || prev.pinned) flushScroll();
}

export function forgetScroll(key: string): void {
  if (!saved.delete(readingId(key))) return;
  pending ??= setTimeout(flushScroll, 0);
  flushScroll();
}

/** Forget every conversation (tests only). */
export function clearScroll(): void {
  saved.clear();
  pending ??= setTimeout(flushScroll, 0);
  flushScroll();
}

// Find the first visible row without forcing a layout read on every preceding message.
export function rememberScroll(key: string, el: HTMLElement, pinned: boolean) {
  const top = Math.max(0, el.scrollTop);
  if (pinned) return forgetScroll(key);
  const rows = el.querySelectorAll<HTMLElement>("[data-reading-id]");
  const edge = el.getBoundingClientRect().top;
  let lo = 0, hi = rows.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (rows[mid].getBoundingClientRect().bottom <= edge) lo = mid + 1;
    else hi = mid;
  }
  const row = rows[lo];
  const anchor = row?.dataset.readingId;
  saveScroll(key, anchor ? { top, pinned, anchor, offset: row.getBoundingClientRect().top - edge } : { top, pinned });
}

/** Prefer the message over a pixel count when wrapping or the history above it changed. */
export function restoreScroll(el: HTMLElement, pos: SavedScroll) {
  const row = validId(pos.anchor) ? el.querySelector<HTMLElement>('[data-reading-id="' + pos.anchor + '"]') : null;
  let top = pos.top;
  if (row && pos.offset !== undefined) {
    const rect = row.getBoundingClientRect();
    const offset = Math.max(1 - rect.height, Math.min(pos.offset, el.clientHeight - 1));
    top = el.scrollTop + rect.top - el.getBoundingClientRect().top - offset;
  }
  el.scrollTop = Math.max(0, Math.min(top, el.scrollHeight - el.clientHeight));
}
