// Rule 101. A page-local s1 can name unrelated terminals across clients. Bind to the
// permanent link and the process and conversation observed there. Never persist a cwd.
import type { TermQueueItem } from "../lib/protocol";
import type { SessionRec } from "./agents";
import { convChatRef } from "./termConv";
import type { Front } from "./termDeliver";
import { isLinkId } from "./termLink";
import type { OutboxItem } from "../chat/offlineOutbox";

export function queueIdentity(rec: SessionRec, front?: Front): string | null {
  const conv = convChatRef(rec);
  if (!isLinkId(rec.linkId) || !conv || conv.pending || rec.remote || rec.on ||
      !front || front.run < 0 || front.agent !== conv.agent) return null;
  return JSON.stringify([rec.linkId, "local", rec.startedAt, conv.agent, conv.ref, front.run, front.conv]);
}

async function digest(text: string) {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
}

export async function queueOwner(link: string) {
  const owner = await digest("local:" + link);
  return "term:v2:" + owner.slice(0, 24) + ":";
}

export async function queueScope(identity: string, link: string) {
  return await queueOwner(link) + await digest(identity);
}

export function earlierTarget(target: string, scope: string) {
  if (/^s[0-9]+$/.test(target)) return true; // no V1 owner information, review only
  const prefix = scope.slice(0, scope.lastIndexOf(":") + 1);
  return !!prefix && target !== scope && target.startsWith(prefix);
}

export interface QueueRow extends TermQueueItem {
  local?: OutboxItem;
  review?: boolean;
}

export function serverRows(items: TermQueueItem[], scope: string) {
  return items.filter(it => it.session_id === scope && typeof it.id === "string" && it.id.trim() &&
    typeof it.text === "string" && it.text.trim() && Number.isFinite(it.created_at) &&
    (it.scheduled_at === null || Number.isFinite(it.scheduled_at)));
}

export function mergeTermQueue(server: TermQueueItem[], saved: OutboxItem[], scope: string) {
  const rows = new Map<string, QueueRow>();
  for (const it of serverRows(server, scope)) rows.set(it.id, it);
  for (const it of saved) {
    if (it.kind !== "term" || it.target !== scope) continue;
    // A copy made before claiming an item on the server takes precedence until resolved.
    const id = it.serverId ?? it.id;
    rows.set(id, { id, session_id: scope, text: it.text, created_at: it.createdAt,
      scheduled_at: it.scheduledAt, local: it, review: it.phase === "unknown" });
  }
  return [...rows.values()].sort((a, b) => a.created_at - b.created_at);
}

/** Parse "HH:MM" (24h) into the next future epoch timestamp in milliseconds, or null when invalid. */
export function parseScheduleClock(hhmm: string, nowMs = Date.now()): number | null {
  const m = /^(\d{1,2}):(\d{2})$/.exec(hhmm.trim());
  if (!m) return null;
  const hh = Number(m[1]);
  const mm = Number(m[2]);
  if (!Number.isInteger(hh) || !Number.isInteger(mm) || hh < 0 || hh > 23 || mm < 0 || mm > 59) return null;
  const d = new Date(nowMs);
  d.setSeconds(0, 0);
  d.setHours(hh, mm, 0, 0);
  if (d.getTime() <= nowMs) d.setDate(d.getDate() + 1);
  return d.getTime();
}

export function formatScheduleClock(tsMs: number): string {
  const d = new Date(tsMs);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

/** True when the turn has settled (or scheduled time arrived) and the user can 1-tap "Send now". */
export function isQueueItemReady(item: Pick<TermQueueItem, "scheduled_at">, busy: boolean, connOpen: boolean, nowMs = Date.now()): boolean {
  if (!connOpen) return false;
  if (typeof item.scheduled_at === "number" && item.scheduled_at > nowMs) return false;
  return !busy;
}
