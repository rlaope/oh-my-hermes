import { useSyncExternalStore } from "react";
import { maskSecrets } from "../lib/secrets";
import { t } from "../i18n";
import type { ReplyChip } from "../state/store";

export interface BotMessage {
  kind: "bot";
  target: string;
  session: string;
  /** Missing on rows saved before the bridge could identify a cleared conversation. */
  historyId?: string;
  host: string;
  text: string;
  wire: string;
  reply: ReplyChip | null;
}

export interface TermMessage {
  kind: "term";
  target: string;
  text: string;
  scheduledAt: number | null;
  serverId?: string;
}

interface LegacyMessage {
  kind: "legacy";
  source: "bot" | "term";
  target: string;
  text: string;
  /** `text` is masked. The original stays in its V1 key until this row is discarded. */
  masked?: true;
}

export type Phase = "pending" | "sending" | "unknown" | "failed" | "paused";
type Entry = { id: string; createdAt: number; attempt: number; phase: Phase };
export type OutboxItem = Entry & (BotMessage | TermMessage | LegacyMessage);

export const OUTBOX_STORAGE_KEY = "omher.offline.outbox.v1";
const TERM_KEY = "omher.term.queue.local.v1";
const OUTBOX_BOTS_KEY = "omher.outbox.bots";
const OUTBOX_TERM_MARK_KEY = "omher.outbox.term";
const OUTBOX_CLEARED_KEY = "omher.outbox.cleared";
const DATABASE = "omher.outbox";
const LIMIT = 100;

export const forBot = (row: OutboxItem, name: string) =>
  row.target === name && (row.kind === "bot" || (row.kind === "legacy" && row.source === "bot"));

export function makeItem(message: BotMessage | TermMessage): OutboxItem {
  return { ...message, id: crypto.randomUUID(), createdAt: Date.now(), phase: "pending", attempt: 0 };
}

type Queue = { items: OutboxItem[]; imported: string[] };
const nonempty = (value: unknown): value is string => typeof value === "string" && !!value.trim();
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object";

function validItem(v: unknown): v is OutboxItem {
  if (!object(v) || !nonempty(v.id) || !nonempty(v.target) || !nonempty(v.text) || !Number.isFinite(v.createdAt) ||
      !Number.isSafeInteger(v.attempt) || typeof v.phase !== "string" ||
      !["pending", "sending", "unknown", "failed", "paused"].includes(v.phase)) return false;
  if (v.kind === "legacy") return v.phase === "unknown" && (v.source === "bot" || v.source === "term") &&
    (v.masked === undefined || v.masked === true);
  if (v.kind === "term") return (v.scheduledAt === null || Number.isFinite(v.scheduledAt)) && (v.serverId === undefined || nonempty(v.serverId));
  const r = v.reply;
  return v.kind === "bot" && nonempty(v.host) && nonempty(v.session) && nonempty(v.wire) &&
    (v.historyId === undefined || nonempty(v.historyId)) &&
    (r === null || (object(r) && nonempty(r.session_id) && typeof r.place === "string" &&
      typeof r.source === "string" && (r.kind === "channel" || r.kind === "thread")));
}

function parse(v: unknown): Queue {
  if (v === undefined) return { items: [], imported: [] };
  if (!object(v) || !Array.isArray(v.items) || !v.items.every(validItem) ||
      !Array.isArray(v.imported) || !v.imported.every(nonempty) ||
      new Set(v.items.map(it => it.id)).size !== v.items.length) throw new Error(t("oob.storage"));
  return { items: v.items, imported: v.imported };
}

const legacyPrefix = (terminal: boolean) => terminal ? "local:" : "v1:";

// V1 saved neither destination identity nor delivery state. It can only be copied or discarded.
export function importLegacy(queue: Queue, raw: string, terminal: boolean) {
  const values: unknown = JSON.parse(raw);
  if (!Array.isArray(values)) throw new Error(t("oob.storage"));
  for (const v of values) {
    if (!object(v)) throw new Error(t("oob.storage"));
    const source = terminal ? "term" : v.kind;
    const target = terminal ? v.session_id : v.target;
    const createdAt = terminal ? v.created_at : v.createdAt;
    if (!nonempty(v.id) || !nonempty(target) || !nonempty(v.text) ||
        (source !== "term" && source !== "bot") || typeof createdAt !== "number") throw new Error(t("oob.storage"));
    const id = legacyPrefix(terminal) + v.id;
    if (queue.imported.includes(id)) continue;
    const text = maskSecrets(v.text);
    queue.items.push({ id, kind: "legacy", target, source, text, createdAt, phase: "unknown", attempt: 0,
      ...(text !== v.text && { masked: true as const }) });
    queue.imported.push(id);
  }
}

// What a V1 key must still hold after an import: the originals of masked rows not yet discarded,
// plus any entries another tab wrote after this transaction read the key.
// Returns `raw` when nothing can go and null when everything can.
export function keptLegacy(items: OutboxItem[], raw: string, terminal: boolean, imported?: readonly string[]): string | null {
  const masked = new Set(items.flatMap(it => it.kind === "legacy" && it.masked ? [it.id] : []));
  const seen = imported && new Set(imported);
  let values: unknown;
  try { values = JSON.parse(raw); } catch { return raw; }
  if (!Array.isArray(values) || !values.every((v): v is Record<string, unknown> & { id: string } => object(v) && nonempty(v.id)))
    return raw;
  const kept = values.filter(v => {
    const id = legacyPrefix(terminal) + v.id;
    return masked.has(id) || (!!seen && !seen.has(id));
  });
  return kept.length === values.length ? raw : kept.length ? JSON.stringify(kept) : null;
}

// A masked row's original is read from its V1 key at the moment it is copied.
export function originalText(item: OutboxItem): string {
  if (item.kind !== "legacy" || !item.masked) return item.text;
  const terminal = item.id.startsWith(legacyPrefix(true));
  try {
    const raw = localStorage.getItem(terminal ? TERM_KEY : OUTBOX_STORAGE_KEY);
    const values: unknown = raw === null ? [] : JSON.parse(raw);
    const found: unknown = Array.isArray(values) &&
      values.find(v => object(v) && nonempty(v.id) && legacyPrefix(terminal) + v.id === item.id);
    if (object(found) && nonempty(found.text)) return found.text;
  } catch { /* Reported below. */ }
  throw new Error(t("oob.storage"));
}

export const copyOutbox = async (item: OutboxItem) => navigator.clipboard.writeText(originalText(item));

export function append(rows: OutboxItem[], entry: OutboxItem) {
  if (rows.some(it => it.id === entry.id)) return;
  if (rows.length >= LIMIT) throw new Error(t("oob.full"));
  if (!validItem(entry)) throw new Error(t("oob.target"));
  const parts = [entry.text, entry.target];
  if (entry.kind === "bot") {
    parts.push(entry.wire, entry.host, entry.session);
    if (entry.historyId) parts.push(entry.historyId);
    if (entry.reply) parts.push(entry.reply.place, entry.reply.source, entry.reply.session_id);
  }
  if (parts.some(text => maskSecrets(text) !== text))
    throw new Error(t("oob.secret"));
  rows.push(entry);
}

export function matches(it: OutboxItem, seen: OutboxItem) {
  return it.id === seen.id && it.target === seen.target && it.kind === seen.kind && it.attempt === seen.attempt && it.phase === seen.phase;
}

export function change(rows: OutboxItem[], seen: OutboxItem, phase: Phase | null) {
  const at = rows.findIndex(it => matches(it, seen));
  if (at < 0) return false;
  if (phase === null) rows.splice(at, 1);
  else rows[at] = { ...rows[at], phase, attempt: seen.attempt + Number(phase === "sending") };
  return true;
}

/** Forgets the messages kept for terminals, and leaves those kept for bots. */
export const dropTermOutbox = () =>
  editOutbox(rows => {
    for (let i = rows.length - 1; i >= 0; i -= 1) if (!forBot(rows[i], rows[i].target)) rows.splice(i, 1);
  }, () => true);

export interface OutboxSnapshot {
  rows: OutboxItem[];
  error: string | null;
  openError: string | null;
  failedBot: string | null;
}

const listeners = new Set<() => void>();
let snapshot: OutboxSnapshot = { rows: [], error: null, openError: null, failedBot: null };
let channel: BroadcastChannel | undefined;
function publish(next: OutboxSnapshot) {
  snapshot = next;
  for (const listener of listeners) listener();
}

const OPEN_TIMEOUT_MS = 3_000;
const TRANSACTION_WAIT_MS = 10_000;

function open() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1);
    let closed = false;
    const fail = () => {
      if (closed) return;
      closed = true;
      clearTimeout(timer);
      reject();
    };
    const timer = setTimeout(fail, OPEN_TIMEOUT_MS);
    request.onblocked = fail;
    request.onerror = fail;
    request.onupgradeneeded = () => request.result.createObjectStore("queue");
    request.onsuccess = () => {
      clearTimeout(timer);
      if (closed) request.result.close();
      else {
        closed = true;
        resolve(request.result);
      }
    };
  });
}

export function hasKnownBotRow(target: string): boolean {
  if (snapshot.rows.some(it => forBot(it, target))) return true;
  try {
    const rawBots = localStorage.getItem(OUTBOX_BOTS_KEY);
    if (rawBots !== null) {
      const bots: unknown = JSON.parse(rawBots);
      if (!Array.isArray(bots) || !bots.every((b): b is string => typeof b === "string")) return true;
      if (bots.includes(target)) return true;
    }
    const rawLegacy = localStorage.getItem(OUTBOX_STORAGE_KEY);
    if (rawLegacy === null) return false;
    const probe: Queue = { items: [], imported: [] };
    importLegacy(probe, rawLegacy, false);
    return probe.items.some(it => forBot(it, target));
  } catch {
    return true;
  }
}

function hasKnownOutbox(): boolean {
  if (snapshot.rows.length > 0) return true;
  try {
    if (localStorage.getItem(OUTBOX_TERM_MARK_KEY) !== null) return true;
    const rawBots = localStorage.getItem(OUTBOX_BOTS_KEY);
    if (rawBots !== null) {
      const bots: unknown = JSON.parse(rawBots);
      if (!Array.isArray(bots) || !bots.every((b): b is string => typeof b === "string") || bots.length > 0) return true;
    }
    for (const [key, terminal] of [[OUTBOX_STORAGE_KEY, false], [TERM_KEY, true]] as const) {
      const raw = localStorage.getItem(key);
      if (raw === null) continue;
      const probe: Queue = { items: [], imported: [] };
      importLegacy(probe, raw, terminal);
      if (probe.items.length > 0) return true;
    }
    return false;
  } catch {
    return true;
  }
}

function hasKnownTermOutbox(): boolean {
  if (snapshot.rows.some(it => !forBot(it, it.target))) return true;
  try {
    if (localStorage.getItem(OUTBOX_TERM_MARK_KEY) !== null) return true;
    for (const [key, terminal] of [[OUTBOX_STORAGE_KEY, false], [TERM_KEY, true]] as const) {
      const raw = localStorage.getItem(key);
      if (raw === null) continue;
      const probe: Queue = { items: [], imported: [] };
      importLegacy(probe, raw, terminal);
      if (probe.items.some(it => !forBot(it, it.target))) return true;
    }
    return false;
  } catch {
    return true;
  }
}

export function botOutboxError(snap: OutboxSnapshot, target: string): string | null {
  if (snap.openError) return snap.failedBot === target || hasKnownBotRow(target) ? snap.openError : null;
  return snap.error;
}

function readValidBotMarkers(): string[] | null {
  try {
    const raw = localStorage.getItem(OUTBOX_BOTS_KEY);
    if (raw === null) return null;
    const bots: unknown = JSON.parse(raw);
    return Array.isArray(bots) && bots.every((b): b is string => typeof b === "string") ? bots : null;
  } catch {
    return null;
  }
}

export function hasUnreadableBotMarker(snap: OutboxSnapshot, target: string): boolean {
  if (!snap.openError || snap.rows.some(it => forBot(it, target))) return false;
  return !!readValidBotMarkers()?.includes(target);
}

function writeBotMarkersAhead(addedBots: readonly string[]) {
  let raw: string | null;
  try {
    raw = localStorage.getItem(OUTBOX_BOTS_KEY);
  } catch {
    throw new Error(t("oob.storage"));
  }
  let existing: string[] = [];
  if (raw !== null) {
    try {
      const parsed: unknown = JSON.parse(raw);
      if (!Array.isArray(parsed) || !parsed.every((b): b is string => typeof b === "string")) return;
      existing = parsed;
    } catch {
      return;
    }
  }
  try {
    localStorage.setItem(OUTBOX_BOTS_KEY, JSON.stringify([...new Set([...existing, ...addedBots])]));
  } catch {
    throw new Error(t("oob.storage"));
  }
}

function readClearedBots(raw: string | null): Record<string, number> {
  // Profile names such as "constructor" must only match an explicit discard.
  const out: Record<string, number> = Object.create(null);
  if (raw === null) return out;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!object(parsed)) return out;
    for (const [k, v] of Object.entries(parsed)) {
      if (nonempty(k) && typeof v === "number" && Number.isFinite(v)) out[k] = v;
    }
  } catch { /* An unreadable marker cannot authorize a discard. */ }
  return out;
}

export function discardBotMarker(target: string, confirm: () => boolean): boolean {
  if (!hasUnreadableBotMarker(snapshot, target) || !confirm()) return false;
  const bots = readValidBotMarkers();
  if (!bots?.includes(target)) return false;
  const cleared = readClearedBots(localStorage.getItem(OUTBOX_CLEARED_KEY));
  cleared[target] = Date.now();
  localStorage.setItem(OUTBOX_CLEARED_KEY, JSON.stringify(cleared));
  const next = bots.filter(b => b !== target);
  if (next.length) localStorage.setItem(OUTBOX_BOTS_KEY, JSON.stringify(next));
  else localStorage.removeItem(OUTBOX_BOTS_KEY);
  const nextFailedBot = snapshot.failedBot === target ? null : snapshot.failedBot;
  const stillKnown = hasKnownOutbox();
  publish({
    rows: snapshot.rows,
    error: stillKnown && hasKnownTermOutbox() ? snapshot.openError : null,
    openError: stillKnown || nextFailedBot ? snapshot.openError : null,
    failedBot: nextFailedBot,
  });
  return true;
}

// At most 100 messages. Their array positions are the FIFO sequence. A transaction reads the
// current head and applies one synchronous edit. No socket or Web Lock waits inside it.
export async function editOutbox<T>(
  edit: (rows: OutboxItem[]) => T,
  quietWhen?: (openFailed: boolean) => boolean,
  failedTarget?: string,
): Promise<T> {
  const legacy: [string, string][] = [];
  let rawCleared: string | null = null;
  let reason: string | null = null;
  let editing = false;
  let openFailed = false;
  let db: IDBDatabase | undefined;
  try {
    let storageReadable = true;
    try {
      for (const key of [OUTBOX_STORAGE_KEY, TERM_KEY]) {
        const raw = localStorage.getItem(key);
        if (raw !== null) legacy.push([key, raw]);
      }
      rawCleared = localStorage.getItem(OUTBOX_CLEARED_KEY);
    } catch {
      storageReadable = false;
    }
    try {
      db = await open();
    } catch (openError) {
      openFailed = true;
      throw openError;
    }
    if (!storageReadable) throw new Error(t("oob.storage"));
    const tx = db.transaction("queue", "readwrite", { durability: "strict" });
    return await new Promise<T>((resolve, reject) => {
      const store = tx.objectStore("queue");
      const read = store.get("outbox");
      let queue: Queue;
      let result: T;
      let changed = false;
      const cleared = readClearedBots(rawCleared);
      let expired = false;
      const timer = setTimeout(() => {
        // Once a write has started, a late completion can still be a successful
        // commit. Keep its ownership and warn instead of offering a duplicate.
        if (changed) {
          publish({ ...snapshot, error: t("oob.slow"), openError: null });
          return;
        }
        // No write was scheduled. A late read must never run the edit callback.
        expired = true;
        try { tx.abort(); } catch { /* already finishing */ }
        reject();
      }, TRANSACTION_WAIT_MS);
      read.onsuccess = () => {
        if (expired) return;
        try {
          queue = parse(read.result);
          const before = queue.items.slice();
          for (const [key, raw] of legacy) importLegacy(queue, raw, key === TERM_KEY);
          if (Object.keys(cleared).length) {
            queue.items = queue.items.filter(it => {
              const at = forBot(it, it.target) ? cleared[it.target] : undefined;
              return at === undefined || it.createdAt > at || it.phase === "paused";
            });
          }
          const priorBots = new Set(queue.items.flatMap(it => forBot(it, it.target) ? [it.target] : []));
          editing = true;
          result = edit(queue.items);
          editing = false;
          changed = before.length !== queue.items.length || before.some((row, i) => row !== queue.items[i]);
          if (changed) {
            const addedBots = [...new Set(queue.items.flatMap(it => forBot(it, it.target) ? [it.target] : []))]
              .filter(b => !priorBots.has(b));
            if (addedBots.length) writeBotMarkersAhead(addedBots);
            store.put(queue, "outbox");
          }
        } catch (error) {
          if (error instanceof Error && !(error instanceof DOMException) && !(error instanceof SyntaxError)) reason = error.message;
          tx.abort();
        }
      };
      tx.onabort = () => {
        clearTimeout(timer);
        reject();
      };
      tx.oncomplete = () => {
        clearTimeout(timer);
        if (expired) return;
        publish({ rows: queue.items, error: null, openError: null, failedBot: null });
        try {
          const bots = [...new Set(queue.items.flatMap(it => forBot(it, it.target) ? [it.target] : []))];
          if (bots.length) localStorage.setItem(OUTBOX_BOTS_KEY, JSON.stringify(bots));
          else localStorage.removeItem(OUTBOX_BOTS_KEY);
          if (queue.items.some(it => !forBot(it, it.target))) localStorage.setItem(OUTBOX_TERM_MARK_KEY, "1");
          else localStorage.removeItem(OUTBOX_TERM_MARK_KEY);
          if (rawCleared !== null) {
            const latest = readClearedBots(localStorage.getItem(OUTBOX_CLEARED_KEY));
            const rest = Object.fromEntries(Object.entries(latest).filter(([k, v]) => cleared[k] === undefined || v > cleared[k]));
            if (Object.keys(rest).length) localStorage.setItem(OUTBOX_CLEARED_KEY, JSON.stringify(rest));
            else localStorage.removeItem(OUTBOX_CLEARED_KEY);
          }
        } catch { /* Cross-tab marker is best-effort when storage is read-only or full. */ }
        try { if (changed) channel?.postMessage(null); } catch { /* Readers recheck before mutation. */ }
        for (const [key] of legacy) {
          try {
            const current = localStorage.getItem(key);
            if (current === null) continue;
            const rest = keptLegacy(queue.items, current, key === TERM_KEY, queue.imported);
            if (rest !== current) {
              if (rest === null) localStorage.removeItem(key);
              else localStorage.setItem(key, rest);
            }
          } catch { /* The same IDs cannot be imported twice. */ }
        }
        resolve(result);
      };
    });
  } catch {
    const error = reason ?? t("oob.storage");
    if (!editing) {
      const quiet = !!quietWhen?.(openFailed);
      if (!quiet) {
        if (openFailed && (hasKnownOutbox() || failedTarget)) {
          publish({
            rows: snapshot.rows,
            error: hasKnownTermOutbox() ? error : null,
            openError: error,
            failedBot: failedTarget ?? snapshot.failedBot,
          });
        } else {
          publish({ rows: snapshot.rows, error, openError: null, failedBot: null });
        }
      } else if (openFailed && (snapshot.error || snapshot.openError)) {
        const stillKnown = hasKnownOutbox();
        const nextFailedBot = failedTarget && snapshot.failedBot === failedTarget ? null : (stillKnown ? snapshot.failedBot : null);
        publish({
          rows: snapshot.rows,
          error: stillKnown && hasKnownTermOutbox() ? (snapshot.openError ?? error) : null,
          openError: stillKnown || nextFailedBot ? (snapshot.openError ?? error) : null,
          failedBot: nextFailedBot,
        });
      }
    }
    throw new Error(error);
  } finally {
    db?.close();
  }
}

export const listOutbox = () => editOutbox(rows => rows, openFailed => openFailed && !hasKnownOutbox());
export const enqueueOutbox = (item: OutboxItem) => editOutbox(rows => append(rows, item));
export const removeOutbox = (item: OutboxItem) => editOutbox(rows => item.phase !== "sending" && change(rows, item, null));

export function refreshOutbox() {
  void listOutbox().catch(() => {});
}

function subscribe(fn: () => void) {
  if (!listeners.size) {
    try {
      channel = new BroadcastChannel(DATABASE);
      channel.onmessage = refreshOutbox;
    } catch { /* Foreground and reconnect also re-read storage. */ }
    window.addEventListener("pageshow", refreshOutbox);
    window.addEventListener("focus", refreshOutbox);
    document.addEventListener("visibilitychange", refreshOutbox);
    refreshOutbox();
  }
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
    if (!listeners.size) {
      channel?.close();
      channel = undefined;
      window.removeEventListener("pageshow", refreshOutbox);
      window.removeEventListener("focus", refreshOutbox);
      document.removeEventListener("visibilitychange", refreshOutbox);
    }
  };
}

const ignore = () => () => {};
export function useOfflineOutbox(active: boolean) {
  return useSyncExternalStore(active ? subscribe : ignore, () => snapshot, () => snapshot);
}
