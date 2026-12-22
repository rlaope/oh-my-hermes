import { describe, expect, it } from "vitest";
import { change, makeItem, type OutboxItem } from "../chat/offlineOutbox";
import { earlierTarget, formatScheduleClock, isQueueItemReady, mergeTermQueue, parseScheduleClock, queueIdentity, queueScope } from "./termQueue";
import type { SessionRec } from "./agents";

describe("TermChat pending queue & scheduler helpers (Wave 9)", () => {
  it("isolates independent records with the same page ID, and different runs on a link", async () => {
    const rec: SessionRec = { id: "s1", agent: "claude", linkId: "abcdefghij", cwd: "/synthetic",
      startedAt: 10, status: "running", view: "terminal", agentSession: "00000000-0000-4000-8000-000000000001" };
    const front = { agent: "claude", run: 1, conv: rec.agentSession };
    const identity = queueIdentity(rec, front)!;
    const target = await queueScope(identity, rec.linkId!);
    expect(target.length).toBeLessThanOrEqual(128);
    expect(target).not.toContain("synthetic");
    expect(await queueScope(queueIdentity({ ...rec, id: "s2" }, front)!, rec.linkId!)).toBe(target);
    const other = await queueScope(queueIdentity({ ...rec, linkId: "klmnopqrst" }, front)!, "klmnopqrst");
    expect(other).not.toBe(target);
    expect(earlierTarget(other, target)).toBe(false);
    expect(earlierTarget(target, target)).toBe(false);
    expect(earlierTarget("s12", target)).toBe(true);
    const previous = await queueScope(queueIdentity(rec, { ...front, run: 2 })!, rec.linkId!);
    expect(earlierTarget(previous, target)).toBe(true);
    expect(queueIdentity(rec, { ...front, run: 2 })).not.toBe(identity);
    expect(queueIdentity(rec, { ...front, conv: "changed" })).not.toBe(identity);
    expect(queueIdentity({ ...rec, linkId: undefined }, front)).toBeNull();
    expect(queueIdentity({ ...rec, on: "elsewhere" }, front)).toBeNull();
    expect(queueIdentity({ ...rec, agentSession: undefined }, front)).toBeNull();
  });

  it("keeps local prompts separate and only discards the matching session and attempt", () => {
    const a = makeItem({ kind: "term", target: "s1", text: "run tests", scheduledAt: null });
    const b = makeItem({ kind: "term", target: "s2", text: "check lint", scheduledAt: null });
    const rows = [a, b];
    expect(mergeTermQueue([], rows, "s1").map(it => it.text)).toEqual(["run tests"]);
    expect(mergeTermQueue([], rows, "s2").map(it => it.text)).toEqual(["check lint"]);
    expect(change(rows, { ...a, target: "s2" }, null)).toBe(false);
    expect(change(rows, a, null)).toBe(true);
    expect(mergeTermQueue([], rows, "s1")).toEqual([]);
    expect(mergeTermQueue([], rows, "s2").map(it => it.id)).toEqual([b.id]);
  });

  it("orders by time, showing an unresolved claim only as a review copy", () => {
    const first = { id: "srv-1", session_id: "s1", text: "first", created_at: 100, scheduled_at: null };
    const saved: OutboxItem = {
      ...makeItem({ kind: "term", target: "s1", text: "first", scheduledAt: null, serverId: first.id }),
      createdAt: 100, phase: "unknown",
    };
    const local = { ...makeItem({ kind: "term", target: "s1", text: "second", scheduledAt: null }), createdAt: 200 };
    const merged = mergeTermQueue([first, { ...first, id: "srv-2", session_id: "s2" }], [local, saved], "s1");
    expect(merged.map(x => [x.id, x.review])).toEqual([[first.id, true], [local.id, false]]);
  });

  it("parses HH:MM schedules into the next future timestamp and formats clocks", () => {
    const base = new Date(2026, 5, 10, 14, 30, 0).getTime();
    const laterToday = parseScheduleClock("16:45", base);
    expect(laterToday).not.toBeNull();
    expect(formatScheduleClock(laterToday!)).toBe("16:45");
    expect(laterToday!).toBeGreaterThan(base);

    const tomorrow = parseScheduleClock("09:15", base);
    expect(tomorrow).not.toBeNull();
    expect(tomorrow! - base).toBeGreaterThan(12 * 3600 * 1000);
    expect(parseScheduleClock("99:99", base)).toBeNull();
  });

  it("marks items ready only when connected, not busy, and scheduled time has arrived", () => {
    const now = 1_700_000_000_000;
    expect(isQueueItemReady({ scheduled_at: null }, false, true, now)).toBe(true);
    expect(isQueueItemReady({ scheduled_at: null }, true, true, now)).toBe(false);
    expect(isQueueItemReady({ scheduled_at: null }, false, false, now)).toBe(false);
    expect(isQueueItemReady({ scheduled_at: now + 60_000 }, false, true, now)).toBe(false);
    expect(isQueueItemReady({ scheduled_at: now - 1000 }, false, true, now)).toBe(true);
  });
});
