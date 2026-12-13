import { useLayoutEffect, useRef, type ReactNode } from "react";
import { CloseIcon } from "../../omher/src/ui/icons";
import { m } from "./strings";

export function Dialog({ title, children, onClose, busy = false, sheet = false, testId }: {
  title: string; children: ReactNode; onClose: () => void; busy?: boolean; sheet?: boolean; testId?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current;
    const focused = document.activeElement;
    if (sheet && focused instanceof HTMLTextAreaElement) focused.blur();
    dialog?.showModal();
    return () => { dialog?.close(); };
  }, [sheet]);
  return (
    <dialog ref={ref} className={sheet ? "mobile-dialog voice-mode-sheet" : "mobile-dialog"} aria-label={title} data-testid={testId} onCancel={(event) => {
      event.preventDefault();
      if (!busy) onClose();
    }}>
      <header><h2>{title}</h2><button type="button" className="icon-button" disabled={busy} aria-label={m("close")} onClick={onClose}><CloseIcon /></button></header>
      {children}
    </dialog>
  );
}
