// How much of the bottom of the page a phone's soft keyboard covers. Chrome on Android leaves the layout viewport as
// it was and only the visual viewport shrinks (and Safari on iOS pans it), so a bar at the bottom of the page is hidden
// behind the keyboard until the page makes room for it by that much.
import { useEffect, useState } from "react";

/** The height at the bottom of the layout viewport (`layoutH` tall) that the visual viewport (`height` tall, its top
 *  `offsetTop` down) does not show. Zero with no keyboard (a pinch zoom shows less of the page but covers nothing at its
 *  bottom, which the small jitter threshold leaves alone too). */
export function keyboardInset(layoutH: number, vv: { height: number; offsetTop: number; scale?: number }): number {
  if ((vv.scale ?? 1) > 1.01) return 0;
  const covered = layoutH - (vv.height + vv.offsetTop);
  return covered > 40 ? Math.round(covered) : 0;
}

/** The top of the visual viewport when mobile Safari pans the page up for a soft keyboard. */
export function viewportTopInset(vv: { offsetTop: number; scale?: number }): number {
  if ((vv.scale ?? 1) > 1.01) return 0;
  return vv.offsetTop > 0 ? Math.round(vv.offsetTop) : 0;
}

/** Keep narrow mobile views pinned against browser document scroll and iOS visualViewport pan. */
export function syncViewportVars(
  style: Pick<CSSStyleDeclaration, "setProperty" | "removeProperty">,
  layoutH: number,
  vv: { height: number; offsetTop: number; scale?: number } | null | undefined,
): void {
  const top = vv ? viewportTopInset(vv) : 0;
  if (top) style.setProperty("--vv-top", `${top}px`);
  else style.removeProperty("--vv-top");
  const bottom = vv ? keyboardInset(layoutH, vv) : 0;
  if (bottom) style.setProperty("--vv-bottom", `${bottom}px`);
  else style.removeProperty("--vv-bottom");
}

export function useViewportPin(on = true): void {
  useEffect(() => {
    const root = document.documentElement;
    if (!on) {
      root.style.removeProperty("--vv-top");
      root.style.removeProperty("--vv-bottom");
      return;
    }
    const vv = window.visualViewport;
    const sync = () => {
      if (window.scrollY !== 0 || window.scrollX !== 0) window.scrollTo(0, 0);
      syncViewportVars(root.style, window.innerHeight, vv);
    };
    sync();
    vv?.addEventListener("resize", sync);
    vv?.addEventListener("scroll", sync);
    window.addEventListener("scroll", sync, { passive: true });
    window.addEventListener("resize", sync);
    return () => {
      vv?.removeEventListener("resize", sync);
      vv?.removeEventListener("scroll", sync);
      window.removeEventListener("scroll", sync);
      window.removeEventListener("resize", sync);
      root.style.removeProperty("--vv-top");
      root.style.removeProperty("--vv-bottom");
    };
  }, [on]);
}

/** The soft keyboard's height, following the visual viewport. 0 where there is none or the browser has no
 *  `visualViewport`. */
export function useKeyboardInset(on = true): number {
  const [inset, setInset] = useState(0);
  useEffect(() => {
    const vv = window.visualViewport;
    if (!on || !vv) return setInset(0);
    const read = () => setInset(keyboardInset(window.innerHeight, vv));
    read();
    vv.addEventListener("resize", read);
    vv.addEventListener("scroll", read);
    window.addEventListener("resize", read);
    return () => {
      vv.removeEventListener("resize", read);
      vv.removeEventListener("scroll", read);
      window.removeEventListener("resize", read);
    };
  }, [on]);
  return inset;
}
