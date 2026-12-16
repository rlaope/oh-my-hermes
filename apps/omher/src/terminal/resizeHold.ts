// When a terminal's new size goes to its program (the PTY). The terminal itself fits its box on every change, so the
// screen follows the pointer; the program hears the size once per continuous resize, because each size it hears
// makes it redraw (SIGWINCH: a full-screen CLI clears and repaints its whole screen, which reads as flicker when it
// happens many times a second).
//
// - While a pointer drag that changes terminals' boxes is in progress (the sidebar's edge, the side panel's edge, a
//   divider between panes, the bottom panel's edge: `beginResizeDrag`), a terminal whose size changes waits, and its
//   size goes out when the drag ends: pointer up or cancel anywhere, a lost pointer capture, a move with the button
//   up (let go outside the window), or the window losing focus. A terminal whose size did not change sends nothing.
// - Any other resize (the window, a panel opening or closing, zoom, font size) goes out once it has held still for
//   RESIZE_SETTLE_MS.
// - A pane taken off the page sends what was waiting at once (`flush`); a terminal that is gone sends nothing
//   (`cancel`). The last size always goes out.

/** A resize outside a drag goes to the program once the size has held this long. Columns change only every ~7 px,
 *  so what matters is the time between column changes, not between frames. Measured with the window narrowed at an
 *  even hand's pace (a change every 100 ms at 80 px/s, every 34 ms at 200 px/s): a 32 ms wait sent 31 of 31 changes
 *  at 80 px/s and 30 of 31 at 200 px/s; 150 ms sent one at either. Only a very slow 40 px/s (a change every 200 ms)
 *  needs 250 ms, and a quarter second before a program redraws after the window comes to rest is felt. */
export const RESIZE_SETTLE_MS = 150;

export interface ResizeHold {
  /** a resize drag is in progress */
  held(): boolean;
  /** `fn` runs once when the drag in progress ends; the function returned forgets it */
  onRelease(fn: () => void): () => void;
  /** A pointer drag that changes terminals' boxes begins; it ends at any pointer up or cancel, a lost pointer capture,
   *  a move with no button down, or the window losing focus, or when the function returned is called. Ending it twice
   *  is ending it once. */
  begin(): () => void;
  /** A programmatic transition hold (e.g. a FLIP layout animation): held until the returned disposer is called
   *  (idempotent), with no pointer/blur listeners so stray mouse movement never drops it prematurely. */
  hold(): () => void;
}

type Win = Pick<Window, "addEventListener" | "removeEventListener">;

export function createResizeHold(win: Win | undefined): ResizeHold {
  let open = 0;
  const waiting = new Set<() => void>();
  const releaseAll = () => {
    const fns = [...waiting];
    waiting.clear();
    for (const fn of fns) fn();
  };
  return {
    held: () => open > 0,
    onRelease(fn) {
      waiting.add(fn);
      return () => void waiting.delete(fn);
    },
    begin() {
      open++;
      let done = false;
      const end = () => {
        if (done) return;
        done = true;
        win?.removeEventListener("pointerup", end, true);
        win?.removeEventListener("pointercancel", end, true);
        win?.removeEventListener("lostpointercapture", end, true);
        win?.removeEventListener("pointermove", moved, true);
        win?.removeEventListener("blur", end);
        open--;
        if (open === 0) releaseAll();
      };
      const moved = (e: Event) => {
        if (((e as PointerEvent).buttons & 1) === 0) end();
      };
      win?.addEventListener("pointerup", end, true);
      win?.addEventListener("pointercancel", end, true);
      win?.addEventListener("lostpointercapture", end, true);
      win?.addEventListener("pointermove", moved, true);
      win?.addEventListener("blur", end);
      return end;
    },
    hold() {
      open++;
      let done = false;
      return () => {
        if (done) return;
        done = true;
        open--;
        if (open === 0) releaseAll();
      };
    },
  };
}

/** The page's one hold: every resizer begins its drags on it, every terminal's size waits on it. */
export const resizeHold = createResizeHold(typeof window === "undefined" ? undefined : window);
export const beginResizeDrag = (): (() => void) => resizeHold.begin();
export const beginTransitionHold = (): (() => void) => resizeHold.hold();

export interface Timers {
  set(fn: () => void, ms: number): unknown;
  clear(id: unknown): void;
}
const realTimers: Timers = { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id as ReturnType<typeof setTimeout>) };

export interface SizeSender {
  /** the terminal's size changed (xterm resized): its program hears it after the drag, or after the settle */
  changed(): void;
  /** a size is waiting to go out */
  pending(): boolean;
  /** send what is waiting now (the pane leaves the page); nothing when nothing waits */
  flush(): void;
  /** drop what is waiting (the terminal is gone) */
  cancel(): void;
}

/** One terminal's size to its program: `send` tells it the terminal's size as it is when called. */
export function sizeSender(send: () => void, hold: ResizeHold = resizeHold, settleMs = RESIZE_SETTLE_MS, timers: Timers = realTimers): SizeSender {
  let timer: unknown = null;
  let off: (() => void) | null = null;
  const cancel = () => {
    if (timer !== null) timers.clear(timer);
    timer = null;
    off?.();
    off = null;
  };
  const go = () => {
    cancel();
    send();
  };
  return {
    changed() {
      if (hold.held()) {
        if (timer !== null) timers.clear(timer);
        timer = null;
        off ??= hold.onRelease(() => {
          off = null;
          send();
        });
        return;
      }
      if (off) return;
      if (timer !== null) timers.clear(timer);
      timer = timers.set(() => {
        timer = null;
        send();
      }, settleMs);
    },
    pending: () => timer !== null || off !== null,
    flush() {
      if (timer !== null || off !== null) go();
    },
    cancel,
  };
}

/** The bottom panel may finish fitting while the shell is still starting. Keep that size even
 *  after the settle timer fires, then reconcile it with the dimensions used to start the shell. */
export function panelSizeSender(send: (cols: number, rows: number) => void, hold: ResizeHold = resizeHold, timers: Timers = realTimers) {
  type Size = { cols: number; rows: number };
  let wanted: Size | undefined;
  let told: Size | undefined;
  const deliver = () => {
    if (!told || !wanted || (told.cols === wanted.cols && told.rows === wanted.rows)) return;
    told = wanted;
    send(told.cols, told.rows);
  };
  const size = sizeSender(deliver, hold, RESIZE_SETTLE_MS, timers);
  return {
    resized(cols: number, rows: number) {
      wanted = { cols, rows };
      size.changed();
    },
    started(cols: number, rows: number) {
      told = { cols, rows };
      if (!wanted) return;
      if (hold.held()) size.changed();
      else if (!size.pending()) deliver();
    },
    flush: size.flush,
    pending: size.pending,
    cancel() {
      size.cancel();
      wanted = undefined;
    },
  };
}
