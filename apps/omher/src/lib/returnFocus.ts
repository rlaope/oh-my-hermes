import { useLayoutEffect, useRef, useState, type RefObject } from "react";

/** Gives the keyboard back when the modal dialog `box` closes: to what held it when the dialog opened, or to
 *  `opener()` when nothing did (WebKit does not focus a button on a mouse press). A focus that already moved out of the
 *  dialog, to a chat's composer for example, stays where it is. When what opened the dialog goes away with it (the row
 *  of a deleted bot), the keyboard goes to `next()`, read while that is still on the page. */
export function useReturnFocus(box: RefObject<HTMLElement | null>, opener?: () => HTMLElement | null, next?: () => HTMLElement | null): void {
  // read while rendering: a field with autoFocus takes the keyboard before any effect runs
  const [was] = useState(() => document.activeElement as HTMLElement | null);
  const latest = useRef({ opener, next });
  latest.current = { opener, next };
  useLayoutEffect(() => {
    const dialog = box.current;
    return () => {
      const now = document.activeElement;
      if (now && now !== document.body && !dialog?.contains(now)) return;
      const to = was && was !== document.body && was.isConnected ? was : latest.current.opener?.();
      const after = latest.current.next?.();
      to?.focus();
      // this runs before React takes the old elements off the page; a microtask runs after
      if (after) queueMicrotask(() => document.activeElement === document.body && after.focus());
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}
