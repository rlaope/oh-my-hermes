// A TERMINALS session's terminal frame (SessionView's `term-wrap`, `data-testid="terminal"`), found by its session id.
// The split view's one shared key row (TermKeys) lives outside every pane, so it reaches the frame of the pane that
// has the keyboard through this instead of a ref of its own.
import type { RefObject } from "react";

type Root = Pick<ParentNode, "querySelector">;

/** Session ids are `s` and digits; a quote or backslash is escaped all the same, so an id cannot widen the selector. */
const quoteAttr = (s: string) => s.replace(/["\\]/g, "\\$&");

/** The frame of session `id`'s terminal, if it is on the page. */
export function termFrameOf(id: string, root: Root | null = typeof document !== "undefined" ? document : null): HTMLElement | null {
  return root?.querySelector<HTMLElement>(`[data-testid="terminal"][data-session="${quoteAttr(id)}"]`) ?? null;
}

/** A ref whose `current` is session `id`'s terminal frame at the time it is read (the page's document by default). */
export function termFrameRef(id: string, root?: Root | null): RefObject<HTMLElement | null> {
  return {
    get current() {
      return root === undefined ? termFrameOf(id) : termFrameOf(id, root);
    },
  };
}
