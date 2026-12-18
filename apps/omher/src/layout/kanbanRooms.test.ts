import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Bot, BridgeEvent, OpMap } from "../lib/protocol";
import type { Actions } from "../state/store";
import { roomSummary, watchKanbanRooms } from "./kanbanRooms";

type State = OpMap["rooms.state"]["result"];
const state = (room_id: string, driver_status = "idle"): State =>
  ({ room_id, name: room_id, members: ["a", "b"], driver_status, change_events: true });

function board(ids: string[], roomsState: Actions["roomsState"]) {
  const bots = [{ name: "a" }, { name: "b" }, { name: "peer:a", host: { kind: "ssh" } }] as Bot[];
  let send: (ev: BridgeEvent) => void;
  const off = vi.fn();
  const onBridgeEvent: Actions["onBridgeEvent"] = (fn) => { send = fn; return off; };
  const publish = vi.fn();
  const stop = watchKanbanRooms("a", ids, { roomsState, onBridgeEvent }, () => bots, publish);
  const push = (bot: string, ...room_ids: string[]) => send({ event: "rooms.changed", bot, room_ids });
  return { publish, stop, off, push };
}

describe("Kanban room state", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("keeps blocked drivers and pending actions in Needs you, including older replies", () => {
    expect(roomSummary(state("r", "blocked")).status).toBe("needs_you");
    expect(roomSummary({ ...state("r"), pending_actions_count: 1 }).status).toBe("needs_you");
    expect(roomSummary({
      ...state("r", "working"),
      pending_actions: [{ kind: "approval", member_id: "b", display_name: "B", task_id: "t", execution_generation: 1, description: "Review" }],
    })).toMatchObject({ status: "needs_you", action: "Review" });
    expect(roomSummary({ ...state("r"), member_activity: [
      { member_id: "a", profile: "a", display_name: "A", status: "queued" },
    ] })).toMatchObject({ status: "running", member: "A" });
  });

  it("publishes ready rooms independently and coalesces targeted local pushes during a slow read", async () => {
    let finish!: (value: State) => void;
    const slow = new Promise<State>((resolve) => { finish = resolve; });
    const read = vi.fn<Actions["roomsState"]>(async (_, id) => state(id)).mockReturnValueOnce(slow);
    const b = board(["slow", "ready"], read);
    await vi.advanceTimersByTimeAsync(0);
    expect(b.publish.mock.calls.map(([id]) => id)).toEqual(["ready"]);
    b.push("peer:a", "ready");
    b.push("b", "slow");
    b.push("b", "slow");
    await vi.advanceTimersByTimeAsync(0);
    expect(read).toHaveBeenCalledTimes(2);
    finish(state("slow", "working"));
    await vi.advanceTimersByTimeAsync(0);
    expect(read.mock.calls).toEqual([["a", "slow"], ["a", "ready"], ["a", "slow"]]);
    expect(b.publish).toHaveBeenLastCalledWith("slow", expect.objectContaining({ status: "done" }));
    b.stop();
    expect(b.off).toHaveBeenCalledOnce();
  });

  it("checks active rooms without pushes and clears failed reads while leaving other cards alone", async () => {
    const read = vi.fn<Actions["roomsState"]>(async (_, id) => state(id))
      .mockResolvedValueOnce({ ...state("busy", "working"), change_events: false });
    const b = board(["busy", "quiet"], read);
    await vi.advanceTimersByTimeAsync(5000);
    expect(read.mock.calls).toEqual([["a", "busy"], ["a", "quiet"], ["a", "busy"]]);
    expect(b.publish).toHaveBeenLastCalledWith("busy", expect.objectContaining({ status: "done" }));
    read.mockRejectedValueOnce(new Error("room no longer readable"));
    b.push("a", "busy");
    await vi.advanceTimersByTimeAsync(0);
    expect(b.publish).toHaveBeenLastCalledWith("busy", null);
    b.stop();
  });

  it("bounds concurrent reads and ignores queued or late responses after leaving", async () => {
    let finish!: (value: State) => void;
    const slow = new Promise<State>((resolve) => { finish = resolve; });
    const read = vi.fn<Actions["roomsState"]>(() => slow);
    const b = board(Array.from({ length: 20 }, (_, i) => String(i)), read);
    await vi.advanceTimersByTimeAsync(0);
    expect(read).toHaveBeenCalledTimes(4);
    b.stop();
    finish(state("0"));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(read).toHaveBeenCalledTimes(4);
    expect(b.publish).not.toHaveBeenCalled();
  });
});
