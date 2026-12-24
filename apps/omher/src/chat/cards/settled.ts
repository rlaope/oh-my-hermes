// A press on an answer counts only when that answer stood under the pointer for the last half second: the second click of
// a double click must not answer the request that just took the first one's place. The person's own scroll is no such move.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type RefObject } from "react";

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

/** How far everything around `el` is scrolled, and how large it is. */
function around(el: HTMLElement | null) {
  let x = 0, y = 0, size = "";
  for (let p = el?.parentElement; p; p = p.parentElement) {
    x += p.scrollLeft;
    y += p.scrollTop;
    size += `${p.scrollHeight},${p.clientHeight} `;
  }
  return { x, y, size };
}

/** Follows the buttons in `row` while `what` is asked. `fresh` is true in the first half second of it; `takes` says
 *  whether a click counts. After one that did not, `missed` counts it for a
 *  while and `off` is true until a press counts again; `miss` does the same for a key. */
export function useSettled(row: RefObject<HTMLElement | null>, what: string | null) {
  const places = useRef(new Map<Element, Place[]>());
  const scroll = useRef({ x: 0, y: 0, size: "", grew: 0, hand: 0 });
  const [settled, setSettled] = useState<string | null>(null);
  const missedAt = useRef(0);
  const [missed, setMissed] = useState(0);
  const [off, setOff] = useState(false);
  useEffect(() => {
    if (!missed) return;
    const timer = setTimeout(() => setMissed(0), 3000);
    return () => clearTimeout(timer);
  }, [missed]);
  const look = useCallback(() => {
    const now = performance.now();
    const s = scroll.current;
    const { x, y, size } = around(row.current);
    // at another app zoom a scroll moves things by more or fewer pixels than its own number
    const card = row.current?.parentElement;
    const zoom = card?.offsetWidth ? card.getBoundingClientRect().width / card.offsetWidth : 1;
    const [dx, dy] = [(s.x - x) * zoom, (s.y - y) * zoom];
    if (size !== s.size) s.grew = now;
    // the chat also scrolls by itself, right after its content changed and until that glide ends
    const own = s.hand > s.grew || now - s.grew > SETTLE_MS;
    if ((dx || dy) && !own) s.grew = now;
    Object.assign(s, { x, y, size });
    let since = missedAt.current;
    for (const button of row.current?.querySelectorAll("button") ?? []) {
      const { left, top, right, bottom } = button.getBoundingClientRect();
      let past = places.current.get(button) ?? [];
      // the person's own scroll takes the places along
      if (own && (dx || dy)) past = past.map((p) => ({ since: p.since, left: p.left + dx, top: p.top + dy, right: p.right + dx, bottom: p.bottom + dy }));
      const last = past[past.length - 1];
      const stays = last && [last.left - left, last.top - top, last.right - right, last.bottom - bottom].every((d) => Math.abs(d) < 1);
      places.current.set(button, stays ? past
        : [...past.filter((_, i) => (past[i + 1]?.since ?? now) > now - SETTLE_MS), { since: now, left, top, right, bottom }]);
      since = Math.max(since, stays ? last.since : now);
    }
    if (now - since >= SETTLE_MS) setOff(false);
  }, [row]);
  useLayoutEffect(() => {
    if (what === null) return;
    places.current = new Map();
    look();
    const hand = () => { scroll.current.hand = performance.now(); };
    window.addEventListener("wheel", hand, { passive: true });
    window.addEventListener("touchmove", hand, { passive: true });
    // A clock, not an event: a transition moves a card with no change of the page. A move seen late only holds longer.
    const clock = setInterval(look, 100);
    const timer = setTimeout(() => setSettled(what), SETTLE_MS);
    return () => {
      window.removeEventListener("wheel", hand);
      window.removeEventListener("touchmove", hand);
      clearInterval(clock);
      clearTimeout(timer);
    };
  }, [look, what]);
  const fresh = settled !== what;
  const miss = () => {
    missedAt.current = performance.now();
    setMissed((n) => n + 1);
    setOff(true);
  };
  const takes = (e: MouseEvent<HTMLElement>) => {
    look();
    const own = places.current.get(e.currentTarget);
    // a button outside the row (the menu of more answers) opens only from the card
    const counts = own ? wasThere(own, performance.now(), e.detail ? { x: e.clientX, y: e.clientY } : null) : !fresh;
    if (!counts) miss();
    return counts;
  };
  return { fresh, takes, missed, off, miss };
}
