import type { RefObject } from "react";

/** Focus the menu's first action and dismiss on an outside mouse press. */
export function watchMenu(ref: RefObject<HTMLElement | null>, dismiss: () => void, selector = "button") {
  ref.current?.querySelector<HTMLButtonElement>(selector)?.focus();
  const onDown = (e: MouseEvent) => {
    if (ref.current && !ref.current.contains(e.target as Node)) dismiss();
  };
  document.addEventListener("mousedown", onDown);
  return () => document.removeEventListener("mousedown", onDown);
}

/** Chat popovers also close on touch or pen and on Escape, without moving focus. */
export function watchChatPopover(wrapRef: RefObject<HTMLElement | null>, setOpen: (open: boolean) => void) {
  const onDown = (e: PointerEvent) => {
    if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape") setOpen(false);
  };
  document.addEventListener("pointerdown", onDown);
  document.addEventListener("keydown", onKey);
  return () => {
    document.removeEventListener("pointerdown", onDown);
    document.removeEventListener("keydown", onKey);
  };
}
