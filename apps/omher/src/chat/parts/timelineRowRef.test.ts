import { afterEach, expect, it, vi } from "vitest";
import { timelineRowRef } from "./timelineRowRef";

afterEach(() => vi.unstubAllGlobals());

it("reuses one observer as live rows arrive and releases only the removed row", () => {
  const active = new Set<Element>();
  const made = vi.fn();
  vi.stubGlobal("ResizeObserver", class {
    constructor(cb: ResizeObserverCallback) { made(cb); }
    observe(row: Element) { active.add(row); }
    unobserve(row: Element) { active.delete(row); }
  });
  const resize = vi.fn();
  const watch = timelineRowRef(resize);
  const answer = {} as HTMLDivElement;
  const activity = {} as HTMLDivElement;
  const detachAnswer = watch(answer);
  const detachActivity = watch(activity);
  expect(made).toHaveBeenCalledExactlyOnceWith(resize);
  expect([...active]).toEqual([answer, activity]);
  detachActivity!();
  expect([...active]).toEqual([answer]);
  detachAnswer!();
  expect(active.size).toBe(0);
});

it("leaves rows usable without ResizeObserver", () => {
  vi.stubGlobal("ResizeObserver", undefined);
  expect(timelineRowRef(vi.fn())({} as HTMLDivElement)).toBeUndefined();
});
