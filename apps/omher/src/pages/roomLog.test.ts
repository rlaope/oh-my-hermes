import { describe, expect, it, vi } from "vitest";
import type { Bot } from "../lib/protocol";
import type { Actions } from "../state/store";
import { affectsRoom, createRoomRefresh, emptyRoomTimeline, mergeRoomTimeline, readRoomDetail, sameMembers, type RoomEvent } from "./roomLog";

function msg(seq: number, text = String(seq)): RoomEvent {
  return { seq, text, sender: "kami", kind: "message.member" };
}

function history(total: number, pageCap = Infinity) {
  const roomsState = vi.fn<Actions["roomsState"]>(async (_, room_id) => ({
    room_id, name: room_id, members: ["kami", "fri"], driver_status: "idle",
  }));
  const roomsLog = vi.fn<Actions["roomsLog"]>(async (_, _id, since = 0, limit = 200) => {
    const cursor = Math.min(total, since + Math.min(limit, pageCap));
    const events = Array.from({ length: cursor - since }, (_, i) => msg(since + i + 1));
    return { events, cursor, latest_seq: total, has_more: cursor < total };
  });
  return { roomsState, roomsLog };
}

describe("room history reads", () => {
  it("opens a 600-event room in two reads and reuses the ordered result", async () => {
    const host = history(600);
    const page = (await readRoomDetail(host, "local", "mine", 0, () => true))!;
    expect(host.roomsState.mock.calls).toEqual([["local", "mine"]]);
    expect(host.roomsLog.mock.calls).toEqual([["local", "mine", undefined, 500], ["local", "mine", 500, 500]]);
    expect(page.cursor).toBe(600);
    expect(page.events.map((e) => e.seq)).toEqual(Array.from({ length: 600 }, (_, i) => i + 1));
    expect(mergeRoomTimeline(emptyRoomTimeline(), page.events).items).toBe(page.events);
    expect((await host.roomsLog.mock.results[0].value).events).toHaveLength(500);
  });

  it("uses the actual cursor on byte-bounded pages and polls incrementally", async () => {
    const host = history(608, 3);
    const page = (await readRoomDetail(host, "local", "mine", 600, () => true))!;
    expect(host.roomsLog.mock.calls.map((c) => c.slice(2))).toEqual([[600, 200], [603, 500], [606, 500]]);
    expect(page.events.map((e) => e.seq)).toEqual([601, 602, 603, 604, 605, 606, 607, 608]);
    expect(page.cursor).toBe(608);
  });

  it("reconciles overlaps even without a cursor and stops when the cursor stalls", async () => {
    const host = history(5);
    host.roomsLog
      .mockResolvedValueOnce({ events: [msg(3), msg(2)], latest_seq: 5, has_more: true })
      .mockResolvedValueOnce({ events: [msg(3, "changed")], cursor: 2, latest_seq: 5, has_more: true });
    const page = (await readRoomDetail(host, "local", "mine", 1, () => true))!;
    expect(host.roomsLog.mock.calls.map((c) => c[2])).toEqual([1, 3]);
    expect(page.cursor).toBe(3);
    expect(mergeRoomTimeline(mergeRoomTimeline(emptyRoomTimeline(), [msg(1)]), page.events).items).toEqual([msg(1), msg(2), msg(3, "changed")]);
  });

  it("does not load or return additional pages after a room switch or denied state read", async () => {
    const host = history(1200);
    const cancelled = await readRoomDetail(host, "local", "mine", 0, () => host.roomsLog.mock.calls.length < 2);
    expect(cancelled).toBeUndefined();
    expect(host.roomsLog).toHaveBeenCalledTimes(2);
    host.roomsState.mockRejectedValueOnce(new Error("not found"));
    await expect(readRoomDetail(host, "other", "mine", 0, () => true)).rejects.toThrow("not found");
    expect(host.roomsLog).toHaveBeenCalledTimes(3);
  });

  it("bounds each refresh by page and event counts and resumes at the last event read", async () => {
    for (const [pageCap, cursor, reads] of [[1, 51, 51], [500, 10_200, 21]]) {
      const host = history(cursor + 1, pageCap);
      const page = (await readRoomDetail(host, "local", "mine", 0, () => true))!;
      expect(page.events).toHaveLength(cursor);
      expect(page.cursor).toBe(cursor);
      expect(host.roomsLog).toHaveBeenCalledTimes(reads);
      const more = await readRoomDetail(host, "local", "mine", page.cursor, () => true);
      expect(more?.events).toEqual([msg(cursor + 1)]);
    }
  });
});

describe("room log pages", () => {
  it("appends a strictly newer page without inspecting old rows or mutating either page", () => {
    let reads = 0;
    const first = { ...msg(1), get seq() { reads++; return 1; } };
    const prev = mergeRoomTimeline(emptyRoomTimeline(), [first, msg(2)]);
    reads = 0;
    const next = [msg(3), msg(4)];
    const merged = mergeRoomTimeline(prev, next);
    expect(reads).toBe(0);
    expect(merged.items).toEqual([...prev.items, ...next]);
    expect(merged.items[0]).toBe(first);
    expect(prev.items).toHaveLength(2);
    expect(next).toHaveLength(2);
    expect(mergeRoomTimeline(merged, [])).toBe(merged);
  });

  it("reconciles overlaps, duplicates and out-of-order pages while retaining unsequenced events at the end", () => {
    const prev = mergeRoomTimeline(emptyRoomTimeline(), [msg(3), msg(0, "first"), msg(1), msg(1, "latest")]);
    const next = mergeRoomTimeline(prev, [msg(5), msg(4), msg(2), msg(3, "changed"), msg(0, "second")]);
    expect(next.items.map((e) => e.text)).toEqual(["latest", "2", "changed", "4", "5", "first", "second"]);
    expect(mergeRoomTimeline(next, [msg(6)]).items.map((e) => e.seq)).toEqual([1, 2, 3, 4, 5, 6, 0, 0]);
    const first = mergeRoomTimeline(emptyRoomTimeline(), [msg(1)]);
    expect(mergeRoomTimeline(first, [msg(4), msg(2), msg(4, "last")]).items).toEqual([msg(1), msg(2), msg(4, "last")]);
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

describe("room timeline", () => {
  const background = (seq: number) => ({ ...msg(seq), kind: "room.activity", status: "running" });
  const continued = (seq: number) => ({ ...msg(seq), kind: "room.continued", discussion_event_id: "discussion" });

  it("does not revisit settled messages or rebuild the transcript for background activity", () => {
    let reads = 0;
    const events = Array.from({ length: 500 }, (_, i) => ({
      ...msg(i + 1), get kind() { reads++; return "message.member"; },
    }));
    const before = mergeRoomTimeline(emptyRoomTimeline(), events);
    expect(before.items).toHaveLength(500);
    reads = 0;
    const quiet = mergeRoomTimeline(before, [background(501), background(502)]);
    const next = mergeRoomTimeline(quiet, [background(503), msg(504)]);
    expect(reads).toBe(0);
    expect(quiet).toBe(before);
    expect(next.continued).toBe(before.continued);
    expect(next.items).toHaveLength(501);
    expect(next.items.at(-1)).toEqual(msg(504));
    expect(before.items).toHaveLength(500);
  });

  it("reconciles corrections before filtering and updates continuation buttons without changing older snapshots", () => {
    const bounded = { ...background(1), status: "bounded", discussion_event_id: "discussion" };
    const first = mergeRoomTimeline(emptyRoomTimeline(), [bounded, continued(2), msg(3), msg(4)]);
    const second = mergeRoomTimeline(first, [continued(5)]);
    expect(first.continued.get("discussion")).toBe(2);
    expect(second.continued.get("discussion")).toBe(5);
    const corrected = mergeRoomTimeline(second, [background(5), background(4), msg(3, "changed"), msg(0, "tail")]);
    expect(corrected.items).toEqual([bounded, continued(2), msg(3, "changed"), msg(0, "tail")]);
    expect(corrected.continued.get("discussion")).toBe(2);
    const restored = mergeRoomTimeline(corrected, [msg(5), background(2), msg(4), background(4)]);
    expect(restored.items).toEqual([bounded, msg(3, "changed"), msg(5), msg(0, "tail")]);
    expect(restored.continued.size).toBe(0);
    expect(second.continued.get("discussion")).toBe(5);
  });

  it("keeps messages, attachments, cron posts, routing, passes, membership and failures", () => {
    const rows: RoomEvent[] = [
      { ...msg(1, ""), kind: "message.user", attachments: [{ attachment_id: "a", name: "a", mime: "text/plain", kind: "file", size_bytes: 2 }] },
      msg(2), { ...msg(3), actor_id: "cron:job", kind: "notice" },
      { ...msg(4), kind: "room.routed", member_ids: ["kami"] },
      { ...msg(5), kind: "turn.settled", passed: true },
      { ...msg(6), kind: "members.changed" }, { ...msg(7), kind: "turn.failed" },
    ];
    const incoming = [...rows, { ...msg(8), kind: "turn.settled" }, { ...msg(9), kind: "room.routed" }];
    expect(mergeRoomTimeline(emptyRoomTimeline(), incoming).items).toEqual(rows);
    expect(incoming).toHaveLength(9);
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
