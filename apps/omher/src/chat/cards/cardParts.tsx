// What the approval, question and secure cards share: the folded line, the word for a card that closed without an answer,
// and the focus the Needs-you strip asks for.
import { useEffect, useState, type RefObject } from "react";
import { useStore, type AskExpiry } from "../../state/store";
import type { Key } from "../../i18n";

export const EXPIRED_LABEL: Record<AskExpiry, Key> = {
  timeout: "card.timedOut",
  resolved: "card.answeredElsewhere",
  cancelled: "card.notAnswered",
};

/** Cards already scrolled to for a given focus request, so a re-mount does not steal focus again. */
const handled = new Set<number>();

/** Scrolls the card into view and focuses it when the Needs-you strip or ⌘J asked for it. */
export function useFocusRequest(bot: string, id: string, ref: RefObject<HTMLElement | null>, open: boolean) {
  const req = useStore().ui.focusAsk;
  useEffect(() => {
    if (!open || !req || req.bot !== bot || req.id !== id || handled.has(req.seq)) return;
    const el = ref.current;
    if (!el) return;
    handled.add(req.seq);
    el.scrollIntoView({ block: "center" });
    el.focus({ preventScroll: true });
  }, [req, bot, id, open, ref]);
}

export function Line({ icon, text, detail, testid }: { icon: string; text: string; detail?: string; testid: string }) {
  return (
    <div className="line card-line" data-testid={testid}>
      <span className="line-ic">{icon}</span>
      <span className="line-t">
        {text}
        {detail && <span className="card-line-d"> · {detail}</span>}
      </span>
    </div>
  );
}

/** Whole seconds Hermes still waits, for the eye only: the card closes when the bridge says so, since this page's clock can
 *  jump (sleep, a corrected time). Undefined when the bridge does not know. */
export function useLeft(until: number | undefined, open: boolean): number | undefined {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (until === undefined || !open) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [until, open]);
  return until === undefined ? undefined : Math.max(0, Math.ceil((until - now) / 1000));
}

export const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
