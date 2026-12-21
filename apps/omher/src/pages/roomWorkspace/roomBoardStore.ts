// Lightweight shared reactive cache of each Room's latest computed board summary so the left sidebar's
// RoomsSection can display `Board · 2 working · 1 needs you` without spawning extra polls.
import { useSyncExternalStore } from "react";
import type { RoomBoardSummary } from "./roomBoardModel";

const map = new Map<string, RoomBoardSummary>();
const listeners = new Set<() => void>();
let snapshot: ReadonlyMap<string, RoomBoardSummary> = new Map();

function emit() {
  snapshot = new Map(map);
  for (const fn of listeners) fn();
}

export function setRoomBoardSummary(roomId: string, summary: RoomBoardSummary): void {
  const prev = map.get(roomId);
  if (
    prev &&
    prev.todo === summary.todo &&
    prev.working === summary.working &&
    prev.checking === summary.checking &&
    prev.needs_you === summary.needs_you &&
    prev.done === summary.done
  ) {
    return;
  }
  map.set(roomId, summary);
  emit();
}

export function useRoomBoardSummaries(): ReadonlyMap<string, RoomBoardSummary> {
  return useSyncExternalStore(
    (fn) => {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
    () => snapshot,
    () => snapshot,
  );
}
