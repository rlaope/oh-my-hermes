import { useEffect, useState } from "react";

/** Current time in ms; re-renders every `ms` while `on` (for "working · 4m" labels). Read at render time,
 *  so every view of the same session shows the same value. */
export function useNow(on: boolean, ms = 10_000): number {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!on) return;
    const h = setInterval(() => tick((n) => n + 1), ms);
    return () => clearInterval(h);
  }, [on, ms]);
  return Date.now();
}

/** Re-renders once at `at` (ms), e.g. when a mark lapses; nothing runs while `at` is null or past. One timeout, no
 *  ticking interval. */
export function useWakeAt(at: number | null): void {
  const [, tick] = useState(0);
  useEffect(() => {
    if (at === null) return;
    const left = at - Date.now();
    if (left < 0) return;
    const h = setTimeout(() => tick((n) => n + 1), left + 1);
    return () => clearTimeout(h);
  }, [at]);
}
