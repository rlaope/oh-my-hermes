import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useClock } from "./clock";
import { useNow, useWakeAt } from "../elsewhere/useNow";

const effects = vi.hoisted(() => ({ stops: [] as (() => void)[], update: vi.fn() }));
vi.mock("react", () => ({
  useState: () => [0, effects.update],
  useEffect: (fn: () => void | (() => void)) => {
    const stop = fn();
    if (stop) effects.stops.push(stop);
  },
}));

let page: EventTarget & { hidden: boolean };
beforeEach(() => {
  vi.useFakeTimers();
  page = Object.assign(new EventTarget(), { hidden: false });
  vi.stubGlobal("document", page);
});
afterEach(() => {
  for (const stop of effects.stops.splice(0)) stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("shares timers across busy rows and stops the last timer on unmount", () => {
  for (let i = 0; i < 50; i++) useNow(true, 1000);
  useNow(false, 5000);
  useNow(true, 250);
  useClock(true);
  expect(vi.getTimerCount()).toBe(2);
  vi.advanceTimersByTime(1000);
  expect(effects.update).toHaveBeenCalledTimes(58);
  for (const stop of effects.stops.splice(0, 50)) stop();
  expect(vi.getTimerCount()).toBe(1);
  for (const stop of effects.stops.splice(0)) stop();
  expect(vi.getTimerCount()).toBe(0);
  page.dispatchEvent(new Event("visibilitychange"));
  expect(vi.getTimerCount()).toBe(0);
});

it("pauses elapsed labels while hidden and refreshes once on return without replaying missed ticks", () => {
  useClock(true);
  useNow(true, 1000);
  page.hidden = true;
  page.dispatchEvent(new Event("visibilitychange"));
  useNow(true, 5000);
  expect(vi.getTimerCount()).toBe(0);
  vi.advanceTimersByTime(60000);
  expect(effects.update).not.toHaveBeenCalled();
  page.hidden = false;
  page.dispatchEvent(new Event("visibilitychange"));
  expect(effects.update).toHaveBeenCalledTimes(3);
  vi.advanceTimersByTime(1000);
  expect(effects.update).toHaveBeenCalledTimes(8);
});

it("refreshes once when a deadline computed during render has passed by effect time", () => {
  const at = Date.now() + 1;
  vi.advanceTimersByTime(5);
  useWakeAt(at);
  useWakeAt(null);
  vi.runAllTimers();
  expect(effects.update).toHaveBeenCalledTimes(1);
});
