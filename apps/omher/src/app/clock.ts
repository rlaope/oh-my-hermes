// One timer per display cadence. Only elapsed-time labels subscribe here. Network polling,
// approval handling, terminal output and one-shot deadlines keep their own lifetimes.
import { useEffect, useState } from "react";

type Clock = { now: number; subs: Set<() => void>; timer?: ReturnType<typeof setInterval> };
const clocks = new Map<number, Clock>();

function tick(clock: Clock) {
  clock.now = Date.now();
  clock.subs.forEach((refresh) => refresh());
}

function start(clock: Clock, ms: number) {
  if (clock.timer === undefined && !globalThis.document?.hidden) {
    clock.timer = setInterval(() => tick(clock), ms);
  }
}

function visibilityChanged() {
  for (const [ms, clock] of clocks) {
    if (document.hidden) {
      clearInterval(clock.timer);
      clock.timer = undefined;
    } else if (clock.timer === undefined) {
      start(clock, ms);
      tick(clock);
    }
  }
}

/** Refresh while visible. Views of the same running task can read the same sampled instant. */
export function useDisplayClock(on: boolean, ms: number): number {
  const [, set] = useState(0);
  useEffect(() => {
    if (!on) return;
    let clock = clocks.get(ms);
    if (!clock) {
      if (!clocks.size) globalThis.document?.addEventListener("visibilitychange", visibilityChanged);
      clock = { now: Date.now(), subs: new Set() };
      clocks.set(ms, clock);
      start(clock, ms);
    }
    const refresh = () => set((n) => n + 1);
    clock.subs.add(refresh);
    return () => {
      clock.subs.delete(refresh);
      if (!clock.subs.size) {
        clearInterval(clock.timer);
        clocks.delete(ms);
        if (!clocks.size) globalThis.document?.removeEventListener("visibilitychange", visibilityChanged);
      }
    };
  }, [on, ms]);
  return (on && clocks.get(ms)?.now) || Date.now();
}

export function useClock(on: boolean): number {
  return useDisplayClock(on, 250);
}
