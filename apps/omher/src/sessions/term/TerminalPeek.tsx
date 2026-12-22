// Slide-over live Terminal Peek overlay for mobile TermChat (BOUNDARY rule 96).
// Lets phone users inspect and interact with the running raw terminal without leaving TermChat,
// and return to the conversation with 1 tap.
import { useEffect, useRef } from "react";
import { t } from "../../i18n";
import { useStore } from "../../state/store";
import { useResolvedTheme } from "../../app/theme";
import { useKeyboardInset } from "../../app/keyboard";
import { getSessions } from "../sessions";
import { TermKeys } from "./TermKeys";

export function TerminalPeek({
  sessionId,
  title,
  onClose,
}: {
  sessionId: string;
  title: string;
  onClose: () => void;
}) {
  const s = useStore();
  const mode = useResolvedTheme(s.ui.theme);
  const boxRef = useRef<HTMLDivElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const lift = useKeyboardInset(true);

  useEffect(() => {
    if (!boxRef.current) return;
    return getSessions().attach(sessionId, boxRef.current, mode);
    // Re-attach only when session changes while peek is open
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId]);

  return (
    <div className="term-peek-scrim" role="dialog" aria-modal="true" aria-label={t("tkeys.peekTitle")} data-testid="terminal-peek">
      <div className="term-peek-head">
        <span className="term-peek-title">{title || t("tkeys.peekTitle")}</span>
        <button type="button" className="kbe-btn kbe-primary" onClick={onClose} data-testid="terminal-peek-close">
          {t("tkeys.peekClose")}
        </button>
      </div>
      <div className="term-wrap term-peek-wrap" ref={wrapRef}>
        <div className="term-box" ref={boxRef} />
      </div>
      <TermKeys id={sessionId} wrap={wrapRef} lift={lift} />
    </div>
  );
}
