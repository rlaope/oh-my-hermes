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
