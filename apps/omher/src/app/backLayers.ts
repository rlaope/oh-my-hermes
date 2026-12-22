// The overlays a phone's Back closes before the screen under them: a full-screen surface drawn over the app by the
// component that opened it rather than by the store's screens (phoneBack.ts). Registered, each on a phone only
// (useNarrow) and while open, with its own close: a picture (Media.tsx Lightbox), the terminal media viewer
// (TermMediaViewer.tsx), a subagent's session sheet (Subagents.tsx FanoutCard), a plan node's full-screen session
// (NodeDrawer.tsx), the Add bot surface (AddBot.slot.tsx AddBot: one entry for both its views, the New bot dialog and
// the list of this computer's bots) and a Kanban item page (ItemsView.tsx ItemPage, from the list and the board). The
// phone's history keeps one entry for each, above the screens, and a Back closes the newest first. A desktop window
// registers nothing.
import { useEffect, useRef } from "react";

type Overlay = { id: number; close: () => void };

let open: Overlay[] = [];
let seq = 0;
const subs = new Set<() => void>();
const changed = () => subs.forEach((f) => f());

/** Register an open overlay; the returned function takes it out (it closed by itself). */
export function addOverlay(close: () => void): () => void {
  const o: Overlay = { id: ++seq, close };
  open = [...open, o];
  changed();
  return () => {
    if (!open.includes(o)) return;
    open = open.filter((x) => x !== o);
    changed();
  };
}

/** How many overlays are open now. */
export const overlayCount = (): number => open.length;

/** Back: the newest overlay is taken out at once (a second Back in the same turn reaches the one under it) and closed. */
export function closeTopOverlay(): void {
  const top = open[open.length - 1];
  if (!top) return;
  open = open.slice(0, -1);
  changed();
  top.close();
}

export function subscribeOverlays(fn: () => void): () => void {
  subs.add(fn);
  return () => void subs.delete(fn);
}

/** While `on`, this component's overlay is one Back deep; Back runs `close`. */
export function useBackLayer(on: boolean, close: () => void): void {
  const fn = useRef(close);
  fn.current = close;
  useEffect(() => {
    if (!on) return;
    return addOverlay(() => fn.current());
  }, [on]);
}
