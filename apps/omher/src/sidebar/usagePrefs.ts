// User preferences for sidebar usage meters: which meters show, optional custom order, and per-provider quota source.
// Stored in localStorage under `omher.usage.prefs`; empty/default matches automatic behavior.
import { useSyncExternalStore } from "react";
import { API_METER_ID } from "./usageFormat";

export const USAGE_PREFS_KEY = "omher.usage.prefs";

export const ALL_USAGE_METER_IDS = ["codex", "claude", "agy", "gemini", "grok", API_METER_ID] as const;
export type UsageMeterId = (typeof ALL_USAGE_METER_IDS)[number];
export type UsageSourcePref = "auto" | "local" | "ocx" | "cli";

export interface UsagePrefs {
  /** Meter IDs explicitly hidden from the sidebar footer (e.g. ["gemini"]). */
  hidden: string[];
  /** Optional custom display order; empty means default automatic order. */
  order: string[];
  /** Per-provider quota source override ("auto" | "local" | "ocx" | "cli"). */
  sources: Record<string, UsageSourcePref>;
}

const DEFAULT_PREFS: UsagePrefs = { hidden: [], order: [], sources: {} };
const VALID_METERS = new Set<string>(ALL_USAGE_METER_IDS);
const VALID_SOURCES = new Set<string>(["auto", "local", "ocx", "cli"]);

const listeners = new Set<() => void>();
let cached: UsagePrefs | null = null;

function sanitize(raw: unknown): UsagePrefs {
  if (!raw || typeof raw !== "object") return DEFAULT_PREFS;
  const obj = raw as Record<string, unknown>;
  const hidden = Array.isArray(obj.hidden)
    ? [...new Set(obj.hidden.filter((x): x is string => typeof x === "string" && VALID_METERS.has(x)))]
    : [];
  const order = Array.isArray(obj.order)
    ? [...new Set(obj.order.filter((x): x is string => typeof x === "string" && VALID_METERS.has(x)))]
    : [];
  const sources: Record<string, UsageSourcePref> = {};
  if (obj.sources && typeof obj.sources === "object") {
    for (const [k, v] of Object.entries(obj.sources as Record<string, unknown>)) {
      if (VALID_METERS.has(k) && typeof v === "string" && VALID_SOURCES.has(v) && v !== "auto") {
        sources[k] = v as UsageSourcePref;
      }
    }
  }
  return { hidden, order, sources };
}

export function readUsagePrefs(): UsagePrefs {
  if (cached) return cached;
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(USAGE_PREFS_KEY) : null;
    cached = raw ? sanitize(JSON.parse(raw)) : DEFAULT_PREFS;
  } catch {
    cached = DEFAULT_PREFS;
  }
  return cached;
}

export function writeUsagePrefs(next: UsagePrefs): void {
  const clean = sanitize(next);
  cached = clean;
  try {
    if (typeof localStorage !== "undefined") {
      if (clean.hidden.length === 0 && clean.order.length === 0 && Object.keys(clean.sources).length === 0) {
        localStorage.removeItem(USAGE_PREFS_KEY);
      } else {
        localStorage.setItem(USAGE_PREFS_KEY, JSON.stringify(clean));
      }
    }
  } catch {
    /* ignore storage quota errors */
  }
  for (const fn of listeners) fn();
}

export function setMeterVisible(id: string, visible: boolean): void {
  const cur = readUsagePrefs();
  const hidden = visible ? cur.hidden.filter((x) => x !== id) : [...new Set([...cur.hidden, id])];
  writeUsagePrefs({ ...cur, hidden });
}

export function moveMeterOrder(id: string, dir: -1 | 1): void {
  const cur = readUsagePrefs();
  const base = cur.order.length > 0
    ? [...cur.order, ...ALL_USAGE_METER_IDS.filter((m) => !cur.order.includes(m))]
    : [...ALL_USAGE_METER_IDS];
  const idx = base.indexOf(id);
  const nextIdx = idx + dir;
  if (idx < 0 || nextIdx < 0 || nextIdx >= base.length) return;
  const copy = [...base];
  [copy[idx], copy[nextIdx]] = [copy[nextIdx]!, copy[idx]!];
  writeUsagePrefs({ ...cur, order: copy });
}

export function setProviderSource(providerId: string, source: UsageSourcePref): void {
  const cur = readUsagePrefs();
  const sources = { ...cur.sources };
  if (source === "auto") delete sources[providerId];
  else sources[providerId] = source;
  writeUsagePrefs({ ...cur, sources });
}

export function resetUsagePrefs(): void {
  writeUsagePrefs(DEFAULT_PREFS);
}

export function resetUsagePrefsCacheForTest(): void {
  cached = null;
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useUsagePrefs(): UsagePrefs {
  return useSyncExternalStore(subscribe, readUsagePrefs, () => DEFAULT_PREFS);
}
