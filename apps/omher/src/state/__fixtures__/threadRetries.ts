import { expect, onTestFinished, vi } from "vitest";
import type { Store } from "../store";

/** Run the real thread listing through its retry deadlines, including the millisecond just before each one. */
export async function initWithThreadRetries(store: Store, listCalls: () => number, retries = 2) {
  vi.useFakeTimers();
  onTestFinished(() => { vi.useRealTimers(); });
  const ready = store.actions.init();
  for (const [index, delay] of [800, 2_000].slice(0, retries).entries()) {
    await vi.advanceTimersByTimeAsync(delay - 1);
    expect(listCalls()).toBe(index + 1);
    await vi.advanceTimersByTimeAsync(1);
    expect(listCalls()).toBe(index + 2);
  }
  await ready;
}
