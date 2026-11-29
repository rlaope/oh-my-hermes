// The rows an answer lets go are not removed while the session ends: the snapshot saved for the end still lists them,
// so they stay held and the question stays open; an end that is called off lets them go.
import { afterEach, describe, expect, it, vi } from "vitest";
import { askView, startAsk, startFresh, ENDING_RETRY_MS } from "./restoreAsk";
import { onEndNotice } from "./sessionEnd";
import { getSessions } from "../sessions/sessions";
import type { SavedSession } from "./resume";

const T = 1_800_000_000_000;
const rows: SavedSession[] = [
  { id: "s1", agent: "shell", cwd: "/w/a", startedAt: T, view: "terminal", running: true },
  { id: "s2", agent: "shell", cwd: "/w/b", startedAt: T, view: "terminal", running: false, exitCode: 0 },
];

afterEach(() => {
  vi.useRealTimers();
});

describe("the rows not brought back, while the session ends", () => {
  it("stay held through the end and go once it is called off", async () => {
    vi.useFakeTimers();
    expect(startAsk({ v: 1, launch: T, pending: true, loop: false, from: null }, rows)).toEqual(new Set(["s1", "s2"]));
    startFresh();
    expect(askView()?.goneUntil).not.toBeNull();
    // the tray's Quit: the page saved, and from now on the automatic saves are off
    await onEndNotice({ ending: true, ttlMs: 120_000 });
    await vi.advanceTimersByTimeAsync(30_000);
    expect([...getSessions().held()].sort()).toEqual(["s1", "s2"]);
    expect(askView()).not.toBeNull();
    // the quit was called off: they go as closed rows go
    await onEndNotice({ ending: false, ttlMs: 0 });
    await vi.advanceTimersByTimeAsync(ENDING_RETRY_MS);
    expect(getSessions().held().size).toBe(0);
    expect(askView()).toBeNull();
  });
});
