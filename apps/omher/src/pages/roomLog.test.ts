import { describe, expect, it } from "vitest";
import type { Bot } from "../lib/protocol";
import { affectsRoom, createRoomRefresh, mergeEventsBySeq, sameMembers, type RoomEvent } from "./roomLog";

function msg(seq: number, text = String(seq)): RoomEvent {
  return { seq, text, sender: "kami", kind: "message.member" };
}

describe("room log pages", () => {
  it("appends a strictly newer page without inspecting old rows or mutating either page", () => {
    let reads = 0;
    const first = { ...msg(1), get seq() { reads++; return 1; } };
    const prev = [first, msg(2)];
    const next = [msg(3), msg(4)];
    const merged = mergeEventsBySeq(prev, next);
    expect(reads).toBe(0);
    expect(merged).toEqual([...prev, ...next]);
    expect(merged[0]).toBe(first);
    expect(prev).toHaveLength(2);
    expect(next).toHaveLength(2);
    expect(mergeEventsBySeq(merged, [])).toBe(merged);
  });

  it("reconciles overlaps, duplicates and out-of-order pages while retaining unsequenced events at the end", () => {
    const prev = mergeEventsBySeq([], [msg(3), msg(0, "first"), msg(1), msg(1, "latest")]);
    const next = mergeEventsBySeq(prev, [msg(5), msg(4), msg(2), msg(3, "changed"), msg(0, "second")]);
    expect(next.map((e) => e.text)).toEqual(["latest", "2", "changed", "4", "5", "first", "second"]);
    expect(mergeEventsBySeq(next, [msg(6)]).map((e) => e.seq)).toEqual([1, 2, 3, 4, 5, 6, 0, 0]);
    expect(mergeEventsBySeq([msg(1)], [msg(4), msg(2), msg(4, "last")])).toEqual([msg(1), msg(2), msg(4, "last")]);
  });

  it("keeps the member list stable only when all display and routing fields agree", () => {
    const member = { member_id: "m1", profile: "kami", handle: "k", display_name: "Kami" };
    const other = { ...member, member_id: "m2" };
    expect(sameMembers([member], [{ ...member }])).toBe(true);
    for (const field of Object.keys(member)) expect(sameMembers([member], [{ ...member, [field]: "new" }])).toBe(false);
    expect(sameMembers([member], [])).toBe(false);
    expect(sameMembers([member, other], [other, member])).toBe(false);
  });
});

describe("room refresh", () => {
  it("reads again after a burst during the idle snapshot", async () => {
    const calls: number[] = [];
    let cursor = 0;
    const reads = createRoomRefresh(async () => {
      calls.push(cursor);
      await Promise.resolve();
      cursor++;
    });
    const first = reads.load({ full: true });
    for (let i = 0; i < 20; i++) void reads.load();
    expect(calls).toEqual([0]);
    await first;
    expect(calls).toEqual([0, 1]);
  });

  it("does not queue polls behind slow requests", async () => {
    let count = 0;
    const reads = createRoomRefresh(async () => { count++; });
    const first = reads.load({ poll: true });
    void reads.load({ poll: true });
    await first;
    expect(count).toBe(1);
  });

  it("accepts the active room or a list change on this host, including a sibling's grant", () => {
    const bots = [{ name: "host" }, { name: "sibling" }, { name: "other:bot", host: { kind: "ssh" } }] as Bot[];
    const matches = (bot: string, room_ids: string[]) => affectsRoom({ bot, room_ids }, "mine", bots);
    expect(matches("host", [])).toBe(true);
    expect(matches("sibling", ["a", "mine"])).toBe(true);
    expect(matches("host", ["a"])).toBe(false);
    expect(matches("other:bot", ["mine"])).toBe(false);
    expect(matches("unknown", [])).toBe(false);
  });

  it("retains a manual reload ahead of queued changes", async () => {
    const full: boolean[] = [];
    const reads = createRoomRefresh(async (opts) => { full.push(!!opts.full); });
    const first = reads.load();
    void reads.load({ full: true, showBusy: true });
    void reads.load();
    await first;
    expect(full).toEqual([false, true]);
  });

  it("drops an old room's trailing read and ignores its late reply after switching", async () => {
    const resolved: number[] = [];
    let calls = 0;
    const reads = createRoomRefresh(async (_, current) => {
      const turn = ++calls;
      await Promise.resolve();
      if (current()) resolved.push(turn);
    });
    const old = reads.load();
    void reads.load();
    reads.cancel();
    const next = reads.load({ full: true });
    void reads.load();
    await Promise.all([old, next]);
    expect(calls).toBe(3);
    expect(resolved).toEqual([2, 3]);
  });
});
