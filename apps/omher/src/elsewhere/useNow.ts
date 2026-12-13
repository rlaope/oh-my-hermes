import { useEffect, useState } from "react";
import { useDisplayClock } from "../app/clock";

/** Current time in ms; re-renders every `ms` while `on` (for "working · 4m" labels). Read at render time,
 *  so every view of the same session shows the same value. */
export function useNow(on: boolean, ms = 10_000): number {
  useDisplayClock(on, ms);
  return Date.now();
}

/** Callers pass the next deadline or null. A deadline can pass between render and the effect.
 *  In that case refresh once immediately so the label never waits for unrelated activity. */
export function useWakeAt(at: number | null): void {
  const [, tick] = useState(0);
  useEffect(() => {
    if (at === null) return;
    const left = at - Date.now();
    const h = setTimeout(() => tick((n) => n + 1), Math.max(0, left + 1));
    return () => clearTimeout(h);
  }, [at]);
}
