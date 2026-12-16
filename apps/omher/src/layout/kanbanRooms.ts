import type { Bot, OpMap } from "../lib/protocol";
import { affectsRoom, createRoomRefresh } from "../pages/roomLog";
import type { Actions } from "../state/store";

type RoomState = OpMap["rooms.state"]["result"];

/** Keep only the fields displayed on the board. Room notes and task identifiers stay out of the cards. */
export function roomSummary(st: RoomState) {
  const pending = st.pending_actions?.[0];
  const busy = st.member_activity?.find((m) => m.status === "running" || m.status === "queued");
  const needsAction = pending || st.driver_status === "blocked" || (st.pending_actions_count ?? 0) > 0;
  const status = needsAction ? "needs_you" : st.driver_status === "working" || busy ? "running" : "done";
  return {
    name: st.name, members: st.members, status,
    action: pending?.command || pending?.description || pending?.reason,
    member: busy?.display_name,
  } as const;
}

export type RoomSummary = ReturnType<typeof roomSummary>;

/** One read and at most one follow-up per room. A slow room cannot hold the whole board behind it. */
export function watchKanbanRooms(
  host: string,
  ids: string[],
  actions: Pick<Actions, "roomsState" | "onBridgeEvent">,
  bots: () => readonly Bot[],
  publish: (id: string, summary: RoomSummary | null) => void,
) {
  let available = 4;
  const waiting: (() => void)[] = [];
  const active = new Set<string>();
  const legacy = new Set<string>();
  const jobs = new Map<string, ReturnType<typeof createRoomRefresh>>();
  for (const id of ids) {
    const job = createRoomRefresh(async (_, current) => {
      if (available) available--;
      else await new Promise<void>((resolve) => waiting.push(resolve));
      try {
        if (!current()) return;
        const st = await actions.roomsState(host, id);
        if (!current()) return;
        const summary = roomSummary(st);
        if (summary.status === "done") active.delete(id);
        else active.add(id);
        if (st.change_events) legacy.delete(id);
        else legacy.add(id);
        publish(id, summary);
      } catch {
        if (!current()) return;
        active.delete(id);
        legacy.add(id);
        publish(id, null);
      } finally {
        const next = waiting.shift();
        if (next) next();
        else available++;
      }
    });
    jobs.set(id, job);
    void job.load();
  }

  const off = actions.onBridgeEvent((ev) => {
    if (ev.event !== "rooms.changed") return;
    const local = bots();
    for (const [id, job] of jobs) if (affectsRoom(ev, id, local)) void job.load();
  });
  // Backstop live work every five seconds. An idle gateway without pushes needs only an occasional check.
  let ticks = 0;
  const timer = setInterval(() => {
    for (const id of active) void jobs.get(id)?.load({ poll: true });
    if (++ticks % 6 === 0) {
      for (const id of legacy) if (!active.has(id)) void jobs.get(id)?.load({ poll: true });
    }
  }, 5000);
  return () => {
    clearInterval(timer);
    off();
    for (const job of jobs.values()) job.cancel();
    waiting.length = 0;
  };
}
