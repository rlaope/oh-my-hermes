// Post-update "What's new" modal (whatsNew.ts): shown once after startup when omher launches into a new version,
// and re-openable from Settings › General at any time. Never interrupts BridgeGate, FirstLight, RestorePicker,
// or running chats. Keyboard: focus starts on "Got it", Tab/Shift+Tab stay inside, Esc or backdrop click closes
// and returns focus to whatever held it before.
import { useCallback, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { useBackLayer } from "../app/backLayers";
import { useNarrow } from "../app/narrow";
import { useRestoreAsk } from "../app/restoreAsk";
import { lang, t } from "../i18n";
import { openExternal } from "../lib/openExternal";
import { isTopDialog } from "../lib/topDialog";
import { releaseUrl } from "./updateFlow";
import { dismissWhatsNew, useWhatsNew, whatsNewItems } from "./whatsNew";

const FOCUSABLE = "button:not([disabled]), [href], input:not([disabled]), [tabindex]:not([tabindex='-1'])";

export function WhatsNewContent({
  version,
  onClose,
  boxRef,
  primaryRef,
}: {
  version: string;
  onClose: () => void;
  boxRef?: React.RefObject<HTMLDivElement | null>;
  primaryRef?: React.RefObject<HTMLButtonElement | null>;
}) {
  const items = whatsNewItems(version, lang());
  return (
    <div className="upd-veil" data-testid="whats-new-veil" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={boxRef}
        className="upd-dlg wn-dlg"
        role="dialog"
        aria-modal="true"
        aria-labelledby="wn-dlg-t"
        aria-describedby="wn-dlg-b"
        data-testid="whats-new-dialog"
      >
        <h2 id="wn-dlg-t" className="upd-dlg-t">
          {t("wn.title", { version })}
        </h2>
        <div id="wn-dlg-b" className="upd-dlg-b">
          {items.length > 0 ? (
            <ul className="wn-list" data-testid="whats-new-list">
              {items.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          ) : (
            <p className="wn-empty" data-testid="whats-new-empty">
              {t("wn.empty", { version })}
            </p>
          )}
        </div>
        <div className="upd-dlg-f wn-f">
          <button
            type="button"
            className="upd-link"
            data-testid="whats-new-release-notes"
            onClick={() => void openExternal(releaseUrl(version)).catch(() => {})}
          >
            {t("wn.releaseNotes")}
          </button>
          <button
            ref={primaryRef}
            type="button"
            className="upd-dlg-btn primary"
            data-testid="whats-new-dismiss"
            onClick={onClose}
          >
            {t("wn.gotIt")}
          </button>
        </div>
      </div>
    </div>
  );
}

function WhatsNewCard({ version, onClose }: { version: string; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const primary = useRef<HTMLButtonElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const narrow = useNarrow();
  useBackLayer(narrow, onClose);

  // Remember who held focus before opening, move keyboard to "Got it", and restore focus cleanly on unmount.
  useEffect(() => {
    const prev = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    primary.current?.focus();
    return () => {
      if (prev && prev.isConnected) prev.focus();
    };
  }, []);

  useEffect(() => {
    const onFocus = (e: FocusEvent) => {
      if (!isTopDialog(box.current)) return;
      if (box.current && !box.current.contains(e.target as Node)) primary.current?.focus();
    };
    const onKey = (e: KeyboardEvent) => {
      if ((e.key !== "Escape" && e.key !== "Tab") || !isTopDialog(box.current)) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        closeRef.current();
        return;
      }
      if (!box.current) return;
      const els = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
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
    };
    document.addEventListener("focusin", onFocus);
    // Capture on window ahead of the app's own Escape handler (which aborts a running chat turn).
    window.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("focusin", onFocus);
      window.removeEventListener("keydown", onKey, true);
    };
  }, []);

  return createPortal(
    <WhatsNewContent version={version} onClose={onClose} boxRef={box} primaryRef={primary} />,
    document.body,
  );
}

export function WhatsNewDialog() {
  const wn = useWhatsNew();
  const restoreAsk = useRestoreAsk();
  const close = useCallback(() => dismissWhatsNew(), []);
  // Manual opens from Settings show immediately; automatic post-update display waits until RestorePicker closes.
  const version = wn.manual ?? (restoreAsk?.open ? null : wn.pendingAuto);
  if (!version || typeof document === "undefined") return null;
  return <WhatsNewCard version={version} onClose={close} />;
}
