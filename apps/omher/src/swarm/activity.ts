import { useEffect, useState } from "react";
import { getStore, useBridgeConnection } from "../state/store";
import { t } from "../i18n";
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

// One list per connection. An open board supplies its own updates. Only a live run
// missing those updates needs a background read. No idle or hidden-window polling.
export function useSwarmActivity(enabled: boolean) {
  const connection = useBridgeConnection();
  const [items, setItems] = useState<Assignment[]>([]);
  useEffect(() => {
    setItems([]);
    if (!enabled || connection === null) return;
    const rows = new Map<string, Snapshot>();
    const seen = new Map<string, number>();
    let stopped = false;
    let loading = false;
    let listed = false;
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
    function render() {
      if (stopped) return;
      window.clearTimeout(timer);
      const values = [...rows.values()];
      setItems(assignments(values));
      if (!document.hidden && (!listed || values.some(live))) {
        timer = window.setTimeout(refresh, listed ? 3000 : 10000);
      }
    }
    const observe = (row: Snapshot) => { receive(row); render(); };
    async function refresh() {
      if (stopped || loading || document.hidden) return;
      loading = true;
      const control = getStore().actions.swarm;
      try {
        if (!listed) {
          const { runs } = await control({ action: "list" });
          for (const run of runs ?? []) if (!rows.has(run.id) && (live(run) || run.status === "blocked")) receive(run);
          listed = true;
        } else {
          for (const [id, row] of rows) {
            if (stopped || document.hidden) break;
            if (!live(row) || Date.now() - (seen.get(id) ?? 0) < 2500) continue;
            const { run } = await control({ action: "get", run: id });
            if (run?.id === id && rows.get(id) === row) receive(summary(run));
          }
        }
      } catch {
        // Connection changes clear stale rows. A transient read can recover on the next tick.
      } finally {
        loading = false;
        render();
      }
    }
    listeners.add(observe);
    document.addEventListener("visibilitychange", refresh);
    void refresh();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      listeners.delete(observe);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [enabled, connection]);
  return enabled && connection !== null ? items : [];
}
