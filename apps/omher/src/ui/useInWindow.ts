import { useLayoutEffect, type RefObject } from "react";

export interface ViewportRect {
  width: number;
  height: number;
  vv?: { height: number; offsetTop: number; scale?: number } | null;
}

/** Pure clamp math for fixed overlays. Desktop (`narrow === false`) keeps its exact legacy formula untouched;
 *  narrow mobile views clamp inside the visible visualViewport (accounting for soft keyboard and top pan). */
export function clampInWindow(
  at: { x: number; y: number },
  size: { width: number; height: number },
  vp: ViewportRect,
  narrow: boolean,
): { dx: number; dy: number } {
  const edge = 6;
  if (!narrow) {
    const dx = at.x + size.width > vp.width - edge ? Math.max(edge, vp.width - edge - size.width) - at.x : 0;
    const dy = at.y + size.height > vp.height - edge ? Math.max(edge, vp.height - edge - size.height) - at.y : 0;
    return { dx, dy };
  }
  const vv = vp.vv && (vp.vv.scale ?? 1) <= 1.01 && vp.vv.height > 0 ? vp.vv : null;
  const topEdge = (vv ? Math.max(0, vv.offsetTop) : 0) + edge;
  const bottomEdge = (vv ? Math.max(0, vv.offsetTop) + vv.height : vp.height) - edge;
  const maxX = Math.max(edge, vp.width - edge - size.width);
  const clampedX = Math.min(Math.max(at.x, edge), maxX);
  const maxY = Math.max(topEdge, bottomEdge - size.height);
  const clampedY = Math.min(Math.max(at.y, topEdge), maxY);
  return { dx: clampedX - at.x, dy: clampedY - at.y };
}

/**
 * Keeps a fixed menu placed at `at` inside the window, from the size it is drawn at. Its caller places it from a
 * guess (a desktop row's height); a phone's rows are a finger tall, so the real menu is measured before it is painted
 * and moved back inside, 6px from the window's edge, with `translate` (which composes with its opening animation).
 */
export function useInWindow(ref: RefObject<HTMLElement | null>, at: { x: number; y: number }): void {
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    // its laid-out size at its placed corner: the opening animation scales it, so its drawn box is smaller at first
    const [width, height] = [el.offsetWidth, el.offsetHeight];
    const narrow = document.documentElement.dataset.narrow === "true" || Boolean(el.closest(".window.narrow"));
    // The phone drawer contains paint: fixed menus are clipped at its right edge,
    // even when the remaining window would have room for them.
    const drawer = narrow ? el.closest(".side-wrap") : null;
    const viewportWidth = drawer?.clientWidth || document.documentElement.clientWidth;
    const { dx, dy } = clampInWindow(
      at,
      { width, height },
      { width: viewportWidth, height: innerHeight, vv: window.visualViewport },
      narrow,
    );
    el.style.translate = "";
    if (dx || dy) el.style.translate = `${Math.round(dx)}px ${Math.round(dy)}px`;
  }, [ref, at.x, at.y]);
}
