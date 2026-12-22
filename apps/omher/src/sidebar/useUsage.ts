import { useEffect, useSyncExternalStore } from "react";
import type { UsageProvider } from "../lib/protocol";
import { getStore } from "../state/store";
import { readUsagePrefs } from "./usagePrefs";

const REFRESH_MS = 60_000;

export interface UsageSnapshot {
  providers: UsageProvider[];
  loading: boolean;
  checkedAt: number | null;
  fetchedAt: number;
}

let snap: UsageSnapshot = { providers: [], loading: false, checkedAt: null, fetchedAt: Date.now() / 1000 };
const listeners = new Set<() => void>();
let activeConsumers = 0;
let pollTimer: ReturnType<typeof setInterval> | null = null;
let inflight: Promise<void> | null = null;
let reqSeq = 0;

function emit() {
  for (const fn of listeners) fn();
}

function latestCheckedAt(providers: UsageProvider[], fallback: number): number | null {
  let latest = 0;
  for (const p of providers) {
    const ts = typeof p.checked_at === "number" ? p.checked_at : typeof p.source_mtime === "number" ? p.source_mtime : 0;
    if (ts > latest) latest = ts;
  }
  if (latest > 0) return latest;
  return providers.length > 0 ? fallback : null;
}

function setSnap(next: UsageSnapshot) {
  snap = next;
  emit();
}

export function fetchUsage(refresh = false): Promise<void> {
  if (inflight && !refresh) return inflight;
  const seq = ++reqSeq;
  setSnap({ ...snap, loading: true });
  const prefs = readUsagePrefs();
  const src = Object.keys(prefs.sources).length > 0 ? prefs.sources : undefined;
  const run = getStore()
    .actions.usage(src, refresh)
    .then(
      (r) => {
        if (seq !== reqSeq) return;
        const fetchedAt = Date.now() / 1000;
        const providers = Array.isArray(r?.providers) ? r.providers : snap.providers;
        setSnap({
          providers,
          loading: false,
          checkedAt: latestCheckedAt(providers, fetchedAt),
          fetchedAt,
        });
      },
      () => {
        if (seq !== reqSeq) return;
        setSnap({ ...snap, loading: false });
      },
    )
    .finally(() => {
      if (inflight === run) inflight = null;
    });
  inflight = run;
  return run;
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function getUsageSnapshot(): UsageSnapshot {
  return snap;
}

export function resetUsageStore() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  activeConsumers = 0;
  inflight = null;
  reqSeq += 1;
  snap = { providers: [], loading: false, checkedAt: null, fetchedAt: Date.now() / 1000 };
  emit();
}

export function useUsageStore(conn: string): UsageSnapshot & { refresh: () => Promise<void> } {
  const state = useSyncExternalStore(subscribe, getUsageSnapshot, getUsageSnapshot);

  useEffect(() => {
    if (conn !== "open") return;
    activeConsumers += 1;
    if (activeConsumers === 1) {
      void fetchUsage(false);
      pollTimer = setInterval(() => {
        void fetchUsage(false);
      }, REFRESH_MS);
    } else if (snap.providers.length === 0 && !snap.loading) {
      void fetchUsage(false);
    }
    return () => {
      activeConsumers = Math.max(0, activeConsumers - 1);
      if (activeConsumers === 0 && pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };
  }, [conn]);

  return {
    ...state,
    refresh: () => fetchUsage(true),
  };
}
