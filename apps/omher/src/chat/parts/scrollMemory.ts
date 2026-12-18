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

type Row = [id: string, top: number, anchor: string | null, offset: number | null];
type StorageHost = { load(): Promise<unknown>; save(rows: Row[]): Promise<void> };

function decode(rows: unknown): Map<string, SavedScroll> {
  const entries = new Map<string, SavedScroll>();
  if (!Array.isArray(rows)) return entries;
  for (const row of rows.slice(-LIMIT)) {
    if (!Array.isArray(row)) continue;
    const [id, top, anchor, offset] = row;
    if (!validId(id) || !Number.isFinite(top) || top < 0) continue;
    if (anchor == null && offset == null) entries.set(id, { top, pinned: false });
    else if (validId(anchor) && Number.isFinite(offset)) entries.set(id, { top, pinned: false, anchor, offset });
  }
  return entries;
}

function readLocal() {
  try {
    const raw = localStorage.getItem(STORAGE);
    if (raw && raw.length <= 32768) return decode(JSON.parse(raw));
  } catch { /* Storage is optional. */ }
  return new Map<string, SavedScroll>();
}

let saved = readLocal();
let host: StorageHost | undefined;
let pending: ReturnType<typeof setTimeout> | undefined;
let writing: Promise<void> | undefined;
let queued: Row[] | undefined;
let lastWrite = -Infinity;

// WebKit can drop its most recent localStorage changes on a fast quit. Read the
// shell snapshot alongside the first bridge connection, before choosing a chat.
// A saved empty list is authoritative too. Never wait indefinitely on an old shell.
export async function loadScroll(hostStore?: StorageHost): Promise<void> {
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    const source = hostStore ?? await nativeStorage();
    if (!source) return;
    const rows = await Promise.race([
      source.load(),
      new Promise<undefined>((resolve) => { timeout = setTimeout(() => resolve(undefined), 500); }),
    ]);
    if (rows !== null && !Array.isArray(rows)) return;
    if (rows !== null) {
      saved = decode(rows);
      writeLocal(snapshot());
    }
    host = source;
  } catch { /* Use the WebView copy when the native store is unavailable. */ }
  finally { clearTimeout(timeout); }
}

async function nativeStorage(): Promise<StorageHost | undefined> {
  if (typeof window === "undefined" || !("__TAURI_INTERNALS__" in window)) return;
  const { invoke } = await import("@tauri-apps/api/core");
  return {
    load: () => invoke("reading_positions_load"),
    save: (rows) => invoke("reading_positions_save", { rows }),
  };
}

// Keep at most one write in flight and one newer snapshot. In particular a late
// write of an old position must never resurrect a bookmark after Jump to bottom.
async function drain(target: StorageHost) {
  while (queued) {
    const rows = queued;
    queued = undefined;
    try { await target.save(rows); }
    catch { /* The WebView copy is still available. Retry on the next change. */ }
  }
  writing = undefined;
}

function snapshot(): Row[] {
  const rows: Row[] = [];
  for (const [id, pos] of saved) {
    if (!pos.pinned) rows.push([id, pos.top, pos.anchor ?? null, pos.offset ?? null]);
  }
  return rows;
}

function writeLocal(rows: Row[]) {
  try {
    if (rows.length) localStorage.setItem(STORAGE, JSON.stringify(rows));
    else localStorage.removeItem(STORAGE);
  } catch { /* Keep the in-memory positions even when storage is full. */ }
}

export function flushScroll(): Promise<void> | undefined {
  if (pending === undefined) return writing;
  clearTimeout(pending);
  pending = undefined;
  lastWrite = Date.now();
  const rows = snapshot();
  if (host) {
    queued = rows;
    writing ??= drain(host);
  }
  writeLocal(rows);
  return writing;
}

function schedule(immediate: boolean) {
  const remaining = 80 - (Date.now() - lastWrite);
  pending ??= setTimeout(flushScroll, Math.min(80, Math.max(0, remaining)));
  if (immediate || remaining <= 0 || globalThis.document?.hidden) void flushScroll();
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
  schedule(pos.pinned || !prev || prev.pinned);
}

export function forgetScroll(key: string): void {
  if (!saved.delete(readingId(key))) return;
  schedule(true);
}

/** Forget every conversation (tests only). */
export function clearScroll(): void {
  saved.clear();
  schedule(true);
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
