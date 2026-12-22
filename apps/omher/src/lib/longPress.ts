// A long press with a finger opens the menu a right-click opens. iOS Safari sends no `contextmenu` for it and Android
// Chrome sends one at about the same moment, so the press is watched here and the two never open the menu twice:
// whichever comes first opens it, and the other is swallowed. A pointer that is not a touch is never watched (the mouse
// has its right button).
//
// 500 ms still, and it is cancelled by a move of 10px or more, by the browser taking the touch for a scroll
// (`pointercancel`), by a second finger, and by the finger lifting. After a long press the click that follows the
// release is swallowed, so the row under the finger does not also open. A sidebar bot row also uses `useLongPress`
// (sidebar/BotRow.tsx) when it cannot lift for a drag, and skips whenever `body.row-dragging` is active.
import { useEffect, useRef, type RefObject } from "react";

export const LONG_PRESS_MS = 500;
export const LONG_PRESS_SLOP = 10;
/** How long after a long press opened the menu a `contextmenu` from the same touch is still that touch's. */
const SAME_TOUCH_MS = 1200;

export interface LongPress {
  x: number;
  y: number;
  target: Element;
}

/** Call `onLong` when a finger rests on `el` for LONG_PRESS_MS. `skip` names targets that keep their own press (a
 *  button, an open menu). Returns what undoes the watch. */
export function watchLongPress(el: HTMLElement, onLong: (p: LongPress) => void, skip?: (target: Element) => boolean): () => void {
  let timer: ReturnType<typeof setTimeout> | 0 = 0;
  let id = -1;
  let sx = 0;
  let sy = 0;
  let firedAt = -Infinity;
  const stopWatching: (() => void)[] = [];

  const cancel = () => {
    if (timer) globalThis.clearTimeout(timer);
    timer = 0;
    id = -1;
    while (stopWatching.length) stopWatching.pop()!();
  };
  // the mouse events a touch sends when it lifts (mousedown, mouseup, click) are not a tap on whatever is under the
  // finger, and a mousedown there would close the menu the press just opened
  const swallowClick = () => {
    const swallow = (e: Event) => {
      e.preventDefault();
      e.stopPropagation();
    };
    const kinds = ["mousedown", "mouseup", "click"];
    for (const k of kinds) window.addEventListener(k, swallow, true);
    let off = 0;
    // done at most 400ms after the lift, and at once when the next finger comes down: a quick tap on the menu's
    // first item is a real tap
    const stop = () => {
      window.clearTimeout(off);
      kinds.forEach((k) => window.removeEventListener(k, swallow, true));
      window.removeEventListener("pointerup", end, true);
      window.removeEventListener("pointercancel", end, true);
      window.removeEventListener("pointerdown", next, true);
    };
    const end = () => {
      window.clearTimeout(off);
      off = window.setTimeout(stop, 400);
      window.addEventListener("pointerdown", next, true);
    };
    const next = () => stop();
    window.addEventListener("pointerup", end, { once: true, capture: true });
    window.addEventListener("pointercancel", end, { once: true, capture: true });
  };

  const down = (e: PointerEvent) => {
    if (e.pointerType !== "touch") return;
    // a second finger is a pinch or a scroll, not a press
    if (!e.isPrimary || (id !== -1 && e.pointerId !== id)) return cancel();
    const target = e.target instanceof Element ? e.target : null;
    if (!target || skip?.(target)) return;
    cancel();
    id = e.pointerId;
    sx = e.clientX;
    sy = e.clientY;
    timer = globalThis.setTimeout(() => {
      timer = 0;
      firedAt = Date.now();
      swallowClick();
      onLong({ x: sx, y: sy, target });
    }, LONG_PRESS_MS);
    const move = (ev: PointerEvent) => {
      if (ev.pointerId === id && Math.hypot(ev.clientX - sx, ev.clientY - sy) >= LONG_PRESS_SLOP) cancel();
    };
    const end = (ev: PointerEvent) => {
      if (ev.pointerId === id) cancel();
    };
    window.addEventListener("pointermove", move, true);
    window.addEventListener("pointerup", end, true);
    window.addEventListener("pointercancel", end, true);
    stopWatching.push(
      () => window.removeEventListener("pointermove", move, true),
      () => window.removeEventListener("pointerup", end, true),
      () => window.removeEventListener("pointercancel", end, true),
    );
  };

  // Android's own `contextmenu` for the same press: first, it opens the menu and ours stands down; after ours, it is
  // swallowed so the menu does not open twice
  const context = (e: Event) => {
    if (timer) {
      cancel();
      swallowClick();
      return;
    }
    if (Date.now() - firedAt < SAME_TOUCH_MS) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  };

  el.addEventListener("pointerdown", down, true);
  el.addEventListener("contextmenu", context, true);
  return () => {
    cancel();
    el.removeEventListener("pointerdown", down, true);
    el.removeEventListener("contextmenu", context, true);
  };
}

/** `watchLongPress` on the element `ref` holds, for as long as the component shows it. */
export function useLongPress(ref: RefObject<HTMLElement | null>, onLong: (p: LongPress) => void, skip?: (target: Element) => boolean, on = true): void {
  const last = useRef({ onLong, skip });
  last.current = { onLong, skip };
  useEffect(() => {
    const el = ref.current;
    if (!el || !on) return;
    return watchLongPress(el, (p) => last.current.onLong(p), (t) => last.current.skip?.(t) ?? false);
  }, [ref, on]);
}
