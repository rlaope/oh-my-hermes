// A press on an answer counts only when that answer stood under the pointer for the last half second: the second click of
// a double click must not answer the request that just took the first one's place.
import { useCallback, useLayoutEffect, useRef, useState, type MouseEvent, type RefObject } from "react";

const SETTLE_MS = 500;

/** Where a button stood from `since` on, until the next place in its list. */
export interface Place { since: number; left: number; top: number; right: number; bottom: number }

/** Whether a button was there long enough to be pressed at `at` (null for a key, which has no place). */
export function wasThere(places: readonly Place[], now: number, at: { x: number; y: number } | null): boolean {
  const from = now - SETTLE_MS;
  if (!places.length || places[0].since > from) return false;
  return !at || places.every((p, i) => (places[i + 1]?.since ?? Infinity) <= from
    || (at.x >= p.left && at.x <= p.right && at.y >= p.top && at.y <= p.bottom));
}

/** Follows the buttons in `row` while `what` is asked. `fresh` is true in the first half second of it; `takes` says
 *  whether a click counts. */
export function useSettled(row: RefObject<HTMLElement | null>, what: string | null) {
  const places = useRef(new Map<Element, Place[]>());
  const [settled, setSettled] = useState<string | null>(null);
  const look = useCallback(() => {
    const now = performance.now();
    for (const button of row.current?.querySelectorAll("button") ?? []) {
      const { left, top, right, bottom } = button.getBoundingClientRect();
      const past = places.current.get(button) ?? [];
      const last = past[past.length - 1];
      if (last && last.left === left && last.top === top && last.right === right && last.bottom === bottom) continue;
      places.current.set(button, [...past.filter((_, i) => (past[i + 1]?.since ?? now) > now - SETTLE_MS), { since: now, left, top, right, bottom }]);
    }
  }, [row]);
  useLayoutEffect(() => {
    if (what === null) return;
    places.current = new Map();
    look();
    // A clock, not an event: a transition moves a card with no change of the page. A move seen late only holds longer.
    const clock = setInterval(look, 100);
    const timer = setTimeout(() => setSettled(what), SETTLE_MS);
    return () => {
      clearInterval(clock);
      clearTimeout(timer);
    };
  }, [look, what]);
  const fresh = settled !== what;
  const takes = (e: MouseEvent<HTMLElement>) => {
    look();
    const own = places.current.get(e.currentTarget);
    // a button outside the row (the menu of more answers) opens only from the card
    return own ? wasThere(own, performance.now(), e.detail ? { x: e.clientX, y: e.clientY } : null) : !fresh;
  };
  return { fresh, takes };
}
