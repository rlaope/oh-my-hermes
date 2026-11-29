// Two modal dialogs can be open at once (the restore question after a crash, the update confirm, Report a problem),
// each portalled to the end of the page, so the one opened last is drawn on top. Each listens for Esc and Tab on the
// page itself, so without this one Esc would act in every open dialog at once. Only the topmost acts on a key: it
// checks this first, and stops the key there.

/** Whether `box` is the topmost modal dialog: the last `[role="dialog"][aria-modal="true"]` in the page. */
export function isTopDialog(box: Element | null): boolean {
  if (!box) return false;
  const all = document.querySelectorAll('[role="dialog"][aria-modal="true"]');
  return all[all.length - 1] === box;
}
