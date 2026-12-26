// What the approval, question and secure cards share: the folded line, the word for a card that closed without an answer,
// and the focus the Needs-you strip asks for.
import { useEffect, type RefObject } from "react";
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
