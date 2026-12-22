import { describe, expect, it, vi } from "vitest";
import * as termKeysMod from "./TermKeys";

const inputTarget = vi.hoisted(() => vi.fn());
vi.mock("../sessions", async original => ({
  ...await original<typeof import("../sessions")>(),
  getSessions: () => ({ inputTarget }),
}));

describe("TermKeys mobile repeat and session-switch regressions", () => {
  it("repeat timer invokes the latest go callback via a live ref rather than a stale closure", () => {
    const createRepeatController = (termKeysMod as Record<string, unknown>).createRepeatController as
      | ((
          getGo: () => () => void,
          afterMs: number,
          everyMs: number,
        ) => { start: () => void; stop: () => void; wasRepeated: () => boolean; clearRepeated: () => void })
      | undefined;
    expect(typeof createRepeatController).toBe("function");

    vi.useFakeTimers();
    try {
      let ctrl = true;
      const fired: boolean[] = [];
      const currentGo = () => {
        fired.push(ctrl);
        ctrl = false;
      };
      // Simulate React re-render providing a fresh closure each time ctrl changes
      let latest = () => {
        const snap = ctrl;
        fired.push(snap);
        ctrl = false;
        latest = () => {
          fired.push(ctrl);
        };
      };
      const rep = createRepeatController!(() => latest, 420, 70);
      rep.start();
      vi.advanceTimersByTime(420 + 140);
      rep.stop();
      expect(rep.wasRepeated()).toBe(true);
      // First repeat fires with ctrl=true, subsequent repeats must see ctrl=false (not stale true)
      expect(fired).toEqual([true, false, false]);
      void currentGo;
    } finally {
      vi.useRealTimers();
    }
  });

  it("remounts the keyboard on a different session, PTY, run or foreground program", () => {
    // phone-terminal-input.spec.ts exercises the resulting Ctrl, draft and open state in the browser.
    const dock = (id: string, pty: number, run: number, revision: number) => {
      inputTarget.mockReturnValue({ pty, run, revision, runKey: {} });
      const node = termKeysMod.TermKeys({ id, wrap: { current: null }, lift: 0 });
      expect(inputTarget).toHaveBeenLastCalledWith(id);
      expect(node?.key).toBeTruthy();
      return node!.key;
    };
    const current = dock("one", 4, 1, 0);
    expect(dock("one", 4, 1, 0)).toBe(current);
    expect(dock("two", 4, 1, 0)).not.toBe(current);
    expect(dock("one", 5, 1, 0)).not.toBe(current);
    expect(dock("one", 4, 2, 0)).not.toBe(current);
    expect(dock("one", 4, 1, 1)).not.toBe(current);
    inputTarget.mockReturnValue(undefined);
    expect(termKeysMod.TermKeys({ id: "one", wrap: { current: null }, lift: 0 })).toBeNull();
  });
});
