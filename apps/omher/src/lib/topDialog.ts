// Two modal dialogs can be open at once (the restore question after a crash, the update confirm, Report a problem),
// each portalled to the end of the page, so the one opened last is drawn on top. Each listens for Esc and Tab on the
// page itself, so without this one Esc would act in every open dialog at once, and a focus trap under another dialog
// would pull the keyboard to a button the person cannot see. Only the topmost acts on a key or on the focus: it
// checks this first, and stops the key there.

/** Whether `box` is the topmost modal dialog: the last modal `dialog` or `alertdialog` in the page. A modal's focus
 *  trap (a `focusin` that pulls the focus back) asks this too, or a dialog under another would take the keyboard from
 *  the one the person sees. */
export function isTopDialog(box: Element | null): boolean {
  if (!box) return false;
  const all = document.querySelectorAll('[role="dialog"][aria-modal="true"], [role="alertdialog"][aria-modal="true"]');
  return all[all.length - 1] === box;
}

const BOT_FOCUSABLE = "button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex='-1'])";

/** Bot dialogs own both keys in window capture, including Escape while Delete is busy.
 *  Tab wraps at an endpoint only. Unlike the other modals, these do not pull outside focus back. */
export function captureBotDialogKeys(box: React.RefObject<HTMLElement | null>, close: React.RefObject<() => void>, busy = false) {
  const onKey = (e: KeyboardEvent) => {
    if ((e.key !== "Escape" && e.key !== "Tab") || !isTopDialog(box.current)) return;
    e.stopImmediatePropagation();
    if (e.key === "Escape") {
      e.preventDefault();
      if (!busy) close.current();
      return;
    }
    const els = box.current?.querySelectorAll<HTMLElement>(BOT_FOCUSABLE);
    if (!els?.length) return;
    const at = document.activeElement;
    if (e.shiftKey && at === els[0]) {
      e.preventDefault();
      els[els.length - 1]!.focus();
    } else if (!e.shiftKey && at === els[els.length - 1]) {
      e.preventDefault();
      els[0]!.focus();
    }
  };
  window.addEventListener("keydown", onKey, true);
  return () => window.removeEventListener("keydown", onKey, true);
}

/** Wrap Tab at the ends, or bring focus back inside after a click left it outside the dialog. */
export function trapDialogTab(e: KeyboardEvent, box: React.RefObject<HTMLElement | null>, selector: string): void {
  if (!box.current) return;
  const els = box.current.querySelectorAll<HTMLElement>(selector);
  if (!els.length) return;
  const first = els[0];
  const last = els[els.length - 1];
  const at = document.activeElement;
  const inside = !!at && box.current.contains(at);
  if (e.shiftKey && (at === first || !inside)) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && (at === last || !inside)) {
    e.preventDefault();
    first.focus();
  }
}
