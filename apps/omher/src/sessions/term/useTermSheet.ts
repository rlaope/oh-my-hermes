import { useLayoutEffect, useRef } from "react";
import { composing } from "../../lib/ime";
import { isTopDialog } from "../../lib/topDialog";

/** The top terminal sheet owns Tab and Escape. Restore focus only if the previous control is still there. */
export function useTermSheet(close: (() => void) | undefined, initial = ".kbe-close") {
  const box = useRef<HTMLDivElement>(null);
  const dismiss = useRef(close);
  dismiss.current = close;
  useLayoutEffect(() => {
    const sheet = box.current;
    if (!sheet) return;
    const previous = document.activeElement;
    const focus = () => sheet.querySelector<HTMLElement>(initial)?.focus();
    const keep = (e: FocusEvent) => {
      if (isTopDialog(sheet) && !sheet.contains(e.target as Node)) focus();
    };
    const key = (e: KeyboardEvent) => {
      if ((e.key !== "Escape" && e.key !== "Tab") || !isTopDialog(sheet) || composing(e)) return;
      e.stopImmediatePropagation();
      if (e.key === "Escape") {
        e.preventDefault();
        dismiss.current?.();
        return;
      }
      const controls = sheet.querySelectorAll<HTMLElement>("button:enabled,input:enabled");
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (!first || !last) return;
      if (!sheet.contains(document.activeElement) || document.activeElement === (e.shiftKey ? first : last)) {
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      }
    };
    if (isTopDialog(sheet)) focus();
    document.addEventListener("focusin", keep);
    window.addEventListener("keydown", key, true);
    return () => {
      document.removeEventListener("focusin", keep);
      window.removeEventListener("keydown", key, true);
      if (isTopDialog(sheet) && sheet.contains(document.activeElement) && previous instanceof HTMLElement && previous.isConnected && !document.hidden) {
        previous.focus({ preventScroll: true });
      }
    };
  }, [initial]);
  return box;
}
