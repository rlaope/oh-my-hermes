import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { endSteps, onEndCleared, onEndNotice, onEndSave, sessionEnding } from "./sessionEnd";

const T = 1_800_000_000_000;

describe("endSteps", () => {
  it("saves before it stops the automatic saves, for the time the shell gives", () => {
    expect(endSteps({ ending: true, ttlMs: 120_000, save: 1 }, 0, T)).toEqual({ saveFirst: true, until: T + 120_000, saveAfter: false });
  });
  it("re-arms without a save (the logoff is confirmed)", () => {
    expect(endSteps({ ending: true, ttlMs: 120_000 }, T + 5_000, T)).toEqual({ saveFirst: false, until: T + 120_000, saveAfter: false });
  });
  it("a cancel resumes saving with one save", () => {
    expect(endSteps({ ending: false, ttlMs: 0 }, T + 5_000, T)).toEqual({ saveFirst: false, until: 0, saveAfter: true });
  });
  it("the time-to-live running out resumes saving with one save too", () => {
    expect(endSteps({ ending: false, ttlMs: 0 }, T, T + 1)).toEqual({ saveFirst: false, until: 0, saveAfter: true });
  });
  it("an installer closing only omher saves without a stop", () => {
    expect(endSteps({ ending: false, ttlMs: 0, save: 4 }, 0, T)).toEqual({ saveFirst: true, until: 0, saveAfter: false });
  });
});

describe("onEndNotice", () => {
  const order: string[] = [];
  onEndSave(() => {
    order.push(sessionEnding() ? "save-while-stopped" : "save");
  });
  onEndCleared(() => {
    order.push("cleared");
  });
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(T);
    order.length = 0;
    // the mock host's answers (no shell here)
    vi.stubGlobal("window", { __omherSessionEndAcks: [] });
  });
  afterEach(async () => {
    await onEndNotice({ ending: false, ttlMs: 0 });
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  const acks = () => (window as unknown as { __omherSessionEndAcks: number[] }).__omherSessionEndAcks;

  it("stops the automatic saves, then saves and answers; a cancel saves once and resumes", async () => {
    await onEndNotice({ ending: true, ttlMs: 120_000, save: 7 });
    // the requested save already runs with the automatic ones stopped
    expect(order).toEqual(["save-while-stopped"]);
    expect(acks()).toEqual([7]);
    expect(sessionEnding()).toBe(true);
    await onEndNotice({ ending: false, ttlMs: 0 });
    expect(sessionEnding()).toBe(false);
    expect(order).toEqual(["save-while-stopped", "cleared", "save"]);
  });

  it("no automatic save can land after the requested one: they stop before it starts and while it waits", async () => {
    let release: () => void = () => {};
    const slow = new Promise<void>((r) => (release = r));
    const writes: string[] = [];
    // the requested save waits on the shell (a history write in flight)
    let asked = false;
    onEndSave(async () => {
      if (!asked) return;
      writes.push("requested");
      await slow;
    });
    asked = true;
    const done = onEndNotice({ ending: true, ttlMs: 120_000, save: 9 });
    // meanwhile a pty the system killed sets off the 400 ms debounce, the history tick and a row's removal: each asks
    // sessionEnding() first, as resumeBoot.ts and history.ts do, and writes nothing
    for (const auto of ["debounce", "tick", "remove"]) if (!sessionEnding()) writes.push(auto);
    release();
    await done;
    expect(writes).toEqual(["requested"]);
    expect(acks()).toEqual([9]);
    asked = false;
  });

  it("stops saving no longer than the time-to-live, then saves once", async () => {
    await onEndNotice({ ending: true, ttlMs: 120_000, save: 1 });
    vi.advanceTimersByTime(119_000);
    expect(sessionEnding()).toBe(true);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(sessionEnding()).toBe(false);
    expect(order).toEqual(["save-while-stopped", "cleared", "save"]);
  });

  it("a confirmation keeps it stopped and saves nothing", async () => {
    await onEndNotice({ ending: true, ttlMs: 120_000, save: 2 });
    vi.advanceTimersByTime(60_000);
    await onEndNotice({ ending: true, ttlMs: 120_000 });
    vi.advanceTimersByTime(100_000);
    expect(sessionEnding()).toBe(true);
    expect(order).toEqual(["save-while-stopped"]);
  });
});
