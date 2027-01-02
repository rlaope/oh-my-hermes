import { useLayoutEffect, useRef } from "react";

type Position = { x: number; y: number; lane: string };

// One snapshot per *placement* change. The bridge also sends identical snapshots,
// elapsed times and message updates, none of which should force a layout.
export function trackBoard(board: HTMLDivElement) {
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const active = new Set<Animation>();
  let previous = new Map<string, Position>();
  let signature: string | undefined;
  let width = 0;
  let focused: HTMLElement | null = null;

  function stop() {
    for (const animation of active) animation.cancel();
    active.clear();
  }

  // React replaces a button when it moves between sections. Retain focus only
  // if that button disappeared during this commit and nothing else took focus.
  function onFocus(event: FocusEvent) {
    focused = (event.target as HTMLElement).closest("[data-ticket]");
  }
  function onBlur() {
    const old = focused;
    queueMicrotask(() => { if (focused === old) focused = null; });
  }
  board.addEventListener("focusin", onFocus);
  board.addEventListener("focusout", onBlur);
  document.addEventListener("visibilitychange", stop);
  reduced?.addEventListener("change", stop);

  function update() {
    const cards = Array.from(board.querySelectorAll<HTMLElement>("[data-ticket]"), el => ({
      el, id: el.dataset.ticket!, lane: el.closest<HTMLElement>("[data-column]")!.dataset.column!,
    }));
    const next = cards.map(c => c.lane + ":" + c.id).join("|");
    if (next === signature) return;
    signature = next;
    stop();

    const origin = board.getBoundingClientRect();
    const animate = !document.hidden && !reduced?.matches && origin.width > 0 && origin.width === width;
    width = origin.width;
    const last = previous;
    previous = new Map();
    // Use board content coordinates so scrolling never contributes to a delta.
    // Read all final positions before adding any transforms.
    for (const {el, id, lane} of cards) {
      const rect = el.getBoundingClientRect();
      previous.set(id, {lane, x: rect.left - origin.left + board.scrollLeft, y: rect.top - origin.top + board.scrollTop});
    }
    if (focused && !focused.isConnected && document.activeElement === document.body) {
      const moved = cards.find(c => c.id === focused?.dataset.ticket);
      moved?.el.focus({preventScroll: true});
    }
    if (!animate) return;
    // The planner is replaced by new IDs. Introduce this batch once, never
    // on opening an existing board or on a repeated bridge snapshot.
    const planned = last.size === 1 && last.has("plan") && !previous.has("plan");
    let order = 0;
    for (const {el, id, lane} of cards) {
      const before = last.get(id);
      if (typeof el.animate !== "function") continue;
      if (!before) {
        if (planned) {
          const arrival = el.animate([
            {opacity: 0, transform: "translateY(10px)"},
            {opacity: 1, transform: "translateY(0)"},
          ], {duration: 270, delay: Math.min(order++, 5) * 35, fill: "backwards", easing: "ease-out"});
          active.add(arrival);
          arrival.onfinish = arrival.oncancel = () => active.delete(arrival);
        }
        continue;
      }
      const after = previous.get(id)!;
      const x = before.x - after.x;
      const y = before.y - after.y;
      if (Math.abs(x) < 1 && Math.abs(y) < 1) continue;
      const moved = lane !== before.lane;
      const animation = el.animate([
        {transform: `translate3d(${x}px,${y}px,0)`, zIndex: moved ? 2 : 1},
        {transform: "translate3d(0,0,0)", zIndex: moved ? 2 : 1},
      ], {duration: moved ? 360 : 240, easing: "cubic-bezier(0.22, 1, 0.36, 1)"});
      active.add(animation);
      animation.onfinish = animation.oncancel = () => active.delete(animation);
    }
  }

  function dispose() {
    stop();
    board.removeEventListener("focusin", onFocus);
    board.removeEventListener("focusout", onBlur);
    document.removeEventListener("visibilitychange", stop);
    reduced?.removeEventListener("change", stop);
  }

  return {update, dispose};
}

export function useBoardMotion(runId: string) {
  const board = useRef<HTMLDivElement>(null);
  const motion = useRef<ReturnType<typeof trackBoard> | null>(null);
  useLayoutEffect(() => {
    if (!board.current) return;
    const tracker = trackBoard(board.current);
    motion.current = tracker;
    return () => {
      tracker.dispose();
      motion.current = null;
    };
  }, [runId]);
  useLayoutEffect(() => motion.current?.update());
  return board;
}
