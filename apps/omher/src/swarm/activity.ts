import { useEffect, useState } from "react";
import { getStore, useBridgeConnection, type Actions } from "../state/store";
import { t } from "../i18n";
import { readPreference, saveSwitch } from "../lib/localPrefs";
import type { SwarmActivityTicket, SwarmRun, SwarmSummary } from "./types";

type Snapshot = Pick<SwarmSummary, "id" | "status" | "paused" | "updated" | "activity">;
export type Assignment = SwarmActivityTicket & { run: string; phase: ReturnType<typeof phaseOf> };
function phaseOf(ticket: SwarmActivityTicket) {
  if (ticket.status === "blocked") return "blocked";
  if (ticket.role === "plan") return "planning";
  if (ticket.role === "review") return "reviewing";
  if (ticket.role === "synthesis") return "synthesizing";
  return "working";
}

export const activityLabel = (a: Assignment) => t(`swarm.${a.phase}`);
export function assignmentDetail(a: Assignment) {
  if (a.role === "work") return activityLabel(a) + " · " + a.title;
  return a.phase === "blocked" ? activityLabel(a) + " · " + t(`swarm.${a.role}`) : activityLabel(a);
}
export function assignments(rows: Snapshot[]) {
  const items: Assignment[] = [];
  for (const run of [...rows].sort((a, b) => b.updated - a.updated)) {
    if (run.paused || run.status === "done" || run.status === "cancelled") continue;
    for (const ticket of run.activity ?? []) {
      if (ticket.status === "running" || ticket.status === "blocked") {
        items.push({ ...ticket, run: run.id, phase: phaseOf(ticket) });
      }
    }
  }
  return items.sort((a, b) => Number(b.phase === "blocked") - Number(a.phase === "blocked"));
}

const listeners = new Set<(row: Snapshot) => void>();
function summary(run: SwarmRun): Snapshot {
  const { id, updated, status, paused } = run;
  const activity = run.tickets.map(({ id, title, bot, role, status }) => ({ id, title, bot, role, status }));
  return { id, updated, status, paused, activity };
}

export function publishActivity(run: SwarmRun) {
  for (const listener of listeners) listener(summary(run));
}

function live(row: Snapshot) {
  return !row.paused && row.status !== "done" && row.status !== "cancelled" && row.status !== "blocked";
}

// Only discover work on reconnect when the sidebar has actually seen unfinished work.
// The flag contains no run identifiers or chat data. Opening Swarm always reads its own list.
const ACTIVITY_KEY = "omher.swarm.unfinished";

// An open board supplies its own updates. Only a live run
// missing those updates needs a background read. No idle or hidden-window polling.
export function useSwarmActivity(enabled: boolean) {
  const connection = useBridgeConnection();
  const [items, setItems] = useState<Assignment[]>([]);
  useEffect(() => {
    setItems([]);
    if (!enabled || connection === null) return;
    return watchSwarmActivity(getStore().actions.swarm, setItems);
  }, [enabled, connection]);
  return enabled && connection !== null ? items : [];
}

export function watchSwarmActivity(control: Actions["swarm"], setItems: (items: Assignment[]) => void) {
  const rows = new Map<string, Snapshot>();
  const seen = new Map<string, number>();
  const inFlight = new Set<string>();
  let stopped = false;
  let listing = false;
  let unfinished = readPreference(ACTIVITY_KEY, raw => raw === "on", () => false);
  let listed = !unfinished;
  let timer: number | undefined;

  function receive(row: Snapshot) {
    if (stopped || (rows.get(row.id)?.updated ?? -1) > row.updated) return;
    if (listed && !live(row) && row.status !== "blocked") {
      rows.delete(row.id);
      seen.delete(row.id);
      return;
    }
    seen.set(row.id, Date.now());
    rows.set(row.id, row);
  }

  function cancelTimer() {
    window.clearTimeout(timer);
    timer = undefined;
  }

  function schedule() {
    if (stopped || listing || document.hidden || (listed && ![...rows.values()].some(live))) {
      cancelTimer();
    } else if (timer === undefined) {
      // Board snapshots arrive every two seconds. Never move an existing deadline
      // when one arrives or another run may never get its three-second refresh.
      timer = window.setTimeout(refresh, listed ? 3000 : 10000);
    }
  }

  function render() {
    if (stopped) return;
    const values = [...rows.values()];
    const pending = values.some(row => live(row) || row.status === "blocked");
    if (listed && pending !== unfinished) {
      unfinished = pending;
      saveSwitch(ACTIVITY_KEY, pending);
    }
    setItems(assignments(values));
    schedule();
  }

  async function read(row: Snapshot) {
    const id = row.id;
    inFlight.add(id);
    seen.set(id, Date.now());
    try {
      const { run } = await control({ action: "get", run: id });
      if (!stopped && run?.id === id && rows.get(id) === row) {
        receive(summary(run));
        render();
      }
    } catch {
      // A failed read only affects this run. Retry it on the next tick.
    } finally {
      inFlight.delete(id);
    }
  }

  async function refresh() {
    cancelTimer();
    if (stopped || listing || document.hidden) return;
    if (!listed) {
      listing = true;
      try {
        const { runs } = await control({ action: "list" });
        for (const run of runs ?? []) if (!rows.has(run.id) && (live(run) || run.status === "blocked")) receive(run);
        listed = true;
      } catch {
        // Retry connection setup with a longer delay than normal refreshes.
      } finally {
        listing = false;
        render();
      }
      return;
    }
    // Keep a slow or disconnected peer from holding up healthy runs. Bound
    // the bridge load and give the oldest unobserved run the next free slot.
    const last = (r: Snapshot) => seen.get(r.id) ?? 0;
    for (const row of [...rows.values()].sort((a, b) => last(a) - last(b))) {
      if (inFlight.size >= 4) break;
      if (live(row) && !inFlight.has(row.id) && Date.now() - last(row) >= 2500) void read(row);
    }
    schedule();
  }

  const observe = (row: Snapshot) => { receive(row); render(); };
  listeners.add(observe);
  document.addEventListener("visibilitychange", refresh);
  void refresh();
  return () => {
    stopped = true;
    cancelTimer();
    listeners.delete(observe);
    document.removeEventListener("visibilitychange", refresh);
  };
}
