import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { pollAfterAnswer } from "./cliPoll";

// runs.cli can take longer than the 3 s poll (a cold read of every CLI transcript): the answer must still land, and
// the next read is planned only after it.
type Runs = { live: boolean; n: number };

describe("pollAfterAnswer", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("keeps a 4 s answer and stops once nothing is live", async () => {
    let calls = 0;
    const read = vi.fn(() => {
      const n = ++calls;
      // the first two reads see a live run, the third sees it finished
      return new Promise<Runs | null>((res) => setTimeout(() => res({ live: n < 3, n }), 4_000));
    });
    const got: number[] = [];
    pollAfterAnswer(read, { every: 3_000, live: (r) => r.live, hidden: () => false, onRuns: (r) => got.push(r?.n ?? -1) });
    await vi.advanceTimersByTimeAsync(4_000);
    expect(got).toEqual([1]);
    // one read at a time: none goes out while one is still out
    await vi.advanceTimersByTimeAsync(2_000);
    expect(read).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1_000 + 4_000);
    expect(got).toEqual([1, 2]);
    await vi.advanceTimersByTimeAsync(3_000 + 4_000);
    expect(got).toEqual([1, 2, 3]);
    // the finished answer ends the poll
    await vi.advanceTimersByTimeAsync(30_000);
    expect(read).toHaveBeenCalledTimes(3);
  });

  it("drops nothing on a failed read, waits while hidden, and a stop drops what is still out", async () => {
    let hidden = false;
    const answers: (Runs | null)[] = [{ live: true, n: 1 }, null, { live: true, n: 3 }, { live: false, n: 4 }];
    const read = vi.fn(() => Promise.resolve(answers.shift() ?? null));
    const got: (number | null)[] = [];
    const stop = pollAfterAnswer(read, { every: 3_000, live: (r) => r.live, hidden: () => hidden, onRuns: (r) => got.push(r?.n ?? null) });
    await vi.advanceTimersByTimeAsync(0);
    expect(got).toEqual([1]);
    // a failed read (null) says so and the poll goes on as the last answer was live
    await vi.advanceTimersByTimeAsync(3_000);
    expect(got).toEqual([1, null]);
    hidden = true;
    await vi.advanceTimersByTimeAsync(9_000);
    expect(read).toHaveBeenCalledTimes(2);
    hidden = false;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(got).toEqual([1, null, 3]);
    stop();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(read).toHaveBeenCalledTimes(3);
  });
});
