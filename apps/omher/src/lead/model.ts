import type { ChatItem } from "../state/store";
import type { LeadConfig } from "../layout/layoutConfig";

export function anchor(bots: readonly { name: string; host?: unknown }[], pin?: string) {
  return bots.find(b => b.name === pin)?.name ?? bots.find(b => !b.host && b.name === "default")?.name
    ?? bots.find(b => !b.host)?.name ?? null;
}

// Folder fallback Spaces use absolute paths as their in-memory IDs. Persist a stable,
// opaque display preference instead. This fingerprint confers no read or write authority.
export function spaceKey(id: string): string {
  if (/^project:[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(id)) return id.slice(8);
  let a = 2166136261, b = 5381;
  for (const c of id) {
    const n = c.codePointAt(0)!;
    a = Math.imul(a ^ n, 16777619);
    b = Math.imul(b, 33) ^ n;
  }
  return `space-${(a >>> 0).toString(36)}-${(b >>> 0).toString(36)}`;
}

export function shouldNotify(p: LeadConfig, lead: string | null, bot: string, background: boolean, urgent: boolean) {
  return urgent || (!p.untrackedBots.includes(bot) && (!p.quietThreadToasts || (bot === lead && !background)));
}

// Insert a fold just before the next human turn; null is the open interval at the end.
export function bucketUpdates<T extends { ts: number }>(items: readonly { id: string; kind: string; ts?: number }[], updates: T[]) {
  const groups = new Map<string | null, T[]>();
  const turns = items.filter(item => item.kind === "user" && item.ts);
  let index = 0;
  for (const update of [...updates].sort((a, b) => a.ts - b.ts)) {
    while (index < turns.length && turns[index]!.ts! <= update.ts) index++;
    const key = turns[index]?.id ?? null;
    const group = groups.get(key);
    if (group) group.push(update);
    else groups.set(key, [update]);
  }
  return groups;
}

// The store removes the otherwise empty activity after a quiet process wake.
// Use the typed process record in its place. Never classify assistant prose.
const byHistory = new WeakMap<ChatItem[], number[]>();
export function threadCompletions(items: ChatItem[]) {
  const cached = byHistory.get(items);
  if (cached) return cached;
  const times: number[] = [];
  let pendingWake = false;
  for (const item of items) {
    if (item.kind === "processDone" && item.quiet && item.state === "ok") {
      for (let n = item.times ?? 1; n > 0; n--) times.push(item.ts);
      pendingWake = true;
    } else if (item.kind === "activity") {
      if (!pendingWake && item.turn.outcome === "done" && item.turn.endedAt) times.push(item.turn.endedAt / 1000);
      pendingWake = false;
    } else if (item.kind !== "botReply") pendingWake = false;
  }
  byHistory.set(items, times);
  return times;
}
