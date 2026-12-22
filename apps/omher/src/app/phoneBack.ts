// A phone's Back walks down the app one screen at a time and leaves from Home or chat.
// omher's screens live in the store, not in the address, so this keeps the two in step: there is one
// entry of ours for each screen over the base view. A Back lands on a shallower entry and every screen over
// it closes at once, top first; a screen closed with its own button takes its entry back with it.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { Ui } from "../state/store";

/** A screen over the phone's base view: a terminal session (view), a page such as Settings over it (page),
 *  the side panel (panel), the panel's full view (max), the drawer over everything (drawer), and a
 *  full-screen overlay a component drew over all of them (overlay, backLayers.ts; one each). */
export type PhoneLayer = "view" | "page" | "panel" | "max" | "drawer" | "overlay";

export interface PhonePlace {
  view: Ui["view"] | "home";
  back: Ui["back"] | "home";
  /** the panel as drawn: open over a chat or session that can show it */
  panel: boolean;
  max: boolean;
  drawer: boolean;
  /** how many overlays are open (backLayers.ts) */
  overlays?: number;
}

// Home must not push a copy of the launch URL before the notification target is consumed.
const UNDER_PAGES: readonly (Ui["view"] | "home")[] = ["home", "chat", "session"];

/** The screens over the base view, bottom first: one Back takes off the last. */
export function phoneLayers(p: PhonePlace): PhoneLayer[] {
  const page = !UNDER_PAGES.includes(p.view);
  const base = page ? p.back : p.view;
  const out: PhoneLayer[] = [];
  if (base === "session") out.push("view");
  if (page) out.push("page");
  if (p.panel) out.push("panel");
  if (p.panel && p.max) out.push("max");
  if (p.drawer) out.push("drawer");
  for (let n = 0; n < (p.overlays ?? 0); n++) out.push("overlay");
  return out;
}

/** Whether a screen covers the chat column (<main>) whole, so it leaves Tab order and the accessibility tree: the
 *  panel's full view on any window, and on a phone the drawer or the panel, which is full screen there. */
export function chatCovered(narrow: boolean, p: Pick<PhonePlace, "panel" | "max" | "drawer">): boolean {
  return (p.panel && p.max) || (narrow && (p.drawer || p.panel));
}

const KEY = "omherScreens";
/** How many of our entries are at and under one, from its history state (0: an entry this app did not push). */
const depthOf = (state: unknown): number => {
  const n = state && typeof state === "object" ? (state as Record<string, unknown>)[KEY] : undefined;
  return typeof n === "number" && n > 0 ? n : 0;
};

/** Keeps one history entry per screen over the base view while `on` (a phone). A Back closes every screen over
 *  the entry it lands on, top first, each with its own `close`. */
export function usePhoneBack(on: boolean, layers: PhoneLayer[], close: Record<PhoneLayer, () => void>): void {
  const pushed = useRef(depthOf(history.state));
  const moving = useRef(false);
  const depth = on ? layers.length : 0;
  const depthRef = useRef(depth);
  depthRef.current = depth;
  const drawn = useRef({ layers: on ? layers : [], close });
  useLayoutEffect(() => {
    drawn.current = { layers: on ? layers : [], close };
  });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const onPop = (e: PopStateEvent) => {
      pushed.current = depthOf(e.state);
      if (moving.current) {
        moving.current = false;
        if (depthRef.current !== pushed.current) setTick((n) => n + 1);
        return;
      }
      const { layers, close } = drawn.current;
      for (const layer of layers.slice(pushed.current).reverse()) close[layer]();
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  useEffect(() => {
    if (moving.current) return;
    if (depth > pushed.current) {
      const manual = history.state?.omherHeldManual ? { omherHeldManual: true } : {};
      for (let n = pushed.current + 1; n <= depth; n++) history.pushState({ ...manual, [KEY]: n }, "");
      pushed.current = depth;
    } else if (depth < pushed.current) {
      moving.current = true;
      history.go(depth - pushed.current);
    }
  }, [depth, tick]);
}
