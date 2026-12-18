import type { OpMap } from "../lib/protocol";

export type SidebarRoom = OpMap["rooms.list"]["result"]["rooms"][number];

/** A room with no updates for at least this many days is marked quiet in the sidebar. */
export const QUIET_ROOM_DAYS = 7;

const DAY_SEC = 86_400;

/** Whole days since `room.updated_at` when the room has been quiet for at least `QUIET_ROOM_DAYS`, else null. */
export function quietDaysOf(room: Pick<SidebarRoom, "updated_at">, nowMs = Date.now()): number | null {
  const ts = room.updated_at;
  if (typeof ts !== "number" || !Number.isFinite(ts) || ts <= 0) return null;
  const elapsedSec = nowMs / 1000 - ts;
  if (!Number.isFinite(elapsedSec) || elapsedSec < QUIET_ROOM_DAYS * DAY_SEC) return null;
  return Math.floor(elapsedSec / DAY_SEC);
}

/** Room ids among `rooms` that have been quiet for at least `QUIET_ROOM_DAYS`. */
export function quietRoomIds(rooms: readonly Pick<SidebarRoom, "room_id" | "updated_at">[], nowMs = Date.now()): string[] {
  const out: string[] = [];
  for (const r of rooms) {
    if (quietDaysOf(r, nowMs) !== null) out.push(r.room_id);
  }
  return out;
}
