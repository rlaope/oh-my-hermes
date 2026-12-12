import { describe, expect, it } from "vitest";
import { QUIET_ROOM_DAYS, quietDaysOf, quietRoomIds } from "./roomCleanup";

const NOW_MS = 1_800_000_000_000;
const NOW_SEC = NOW_MS / 1000;
const DAY = 86_400;

describe("roomCleanup", () => {
  it("marks a room quiet only once it reaches the day threshold", () => {
    expect(quietDaysOf({ updated_at: NOW_SEC - (QUIET_ROOM_DAYS * DAY - 1) }, NOW_MS)).toBeNull();
    expect(quietDaysOf({ updated_at: NOW_SEC - QUIET_ROOM_DAYS * DAY }, NOW_MS)).toBe(QUIET_ROOM_DAYS);
    expect(quietDaysOf({ updated_at: NOW_SEC - 14.9 * DAY }, NOW_MS)).toBe(14);
  });

  it("ignores missing, future, zero, or non-finite timestamps", () => {
    expect(quietDaysOf({}, NOW_MS)).toBeNull();
    expect(quietDaysOf({ updated_at: undefined }, NOW_MS)).toBeNull();
    expect(quietDaysOf({ updated_at: 0 }, NOW_MS)).toBeNull();
    expect(quietDaysOf({ updated_at: -100 }, NOW_MS)).toBeNull();
    expect(quietDaysOf({ updated_at: Number.NaN }, NOW_MS)).toBeNull();
    expect(quietDaysOf({ updated_at: Number.POSITIVE_INFINITY }, NOW_MS)).toBeNull();
    expect(quietDaysOf({ updated_at: NOW_SEC + 3600 }, NOW_MS)).toBeNull();
  });

  it("returns only quiet room ids in their existing order", () => {
    const rooms = [
      { room_id: "r-fresh", updated_at: NOW_SEC - 2 * DAY },
      { room_id: "r-old-1", updated_at: NOW_SEC - 9 * DAY },
      { room_id: "r-none" },
      { room_id: "r-old-2", updated_at: NOW_SEC - 30 * DAY },
    ];
    expect(quietRoomIds(rooms, NOW_MS)).toEqual(["r-old-1", "r-old-2"]);
  });
});
