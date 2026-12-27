import { useEffect, useRef } from "react";
import { useBackLayer } from "../app/backLayers";
import { closed, DONE, SecureCard } from "../chat/cards/SecureCard";
import { t } from "../i18n";
import { chatTarget, useStore, type SecureItem } from "../state/store";
import { CloseIcon } from "../ui";
import { closeAsk, useNav } from "./nav";
import { say } from "./PhoneNotice";

/** The card a person tapped, with its fields. Closing it answers nothing: the bot goes on waiting. When the request ends,
 *  here or on another page, the sheet goes and one line says how. */
export function AskSheet() {
  const s = useStore();
  const { ask } = useNav();
  const item = ask && s.chats[ask.bot]?.items.find((i): i is SecureItem => i.kind === "secure" && i.id === ask.id);
  // `cancelled` is also what a lost link makes of it (the person went to read the code in another app): the sheet stays
  // with the card's own line, and the bridge raises the request again if Hermes still waits. While an answer is on its way, that it ended is this answer's doing
  const on = !!item && !item.waiting && !item.outcome && (!item.expired || !!item.sending || item.expired === "cancelled");
  const ref = useRef<HTMLDialogElement>(null);
  useBackLayer(on, closeAsk);
  useEffect(() => {
    if (!on) return;
    const el = ref.current;
    el?.showModal();
    el?.focus(); // the page, not the first field: the keyboard comes when the person taps one
    return () => el?.close();
  }, [on]);
  useEffect(() => {
    if (!ask || on) return;
    if (item && !item.waiting) say(item.outcome ? DONE[item.outcome].text : closed(item.expired));
    closeAsk();
  }, [ask, on, item]);
  if (!on || !item || !ask) return null;
  const { bot } = chatTarget(ask.bot, s.bots.map((b) => b.name));
  return (
    <dialog
      ref={ref}
      tabIndex={-1}
      className="ph-sheet ph-ask"
      aria-labelledby="ph-ask-t"
      data-testid="phone-ask-sheet"
      onCancel={(e) => {
        e.preventDefault();
        closeAsk();
      }}
      onClick={(e) => e.target === ref.current && closeAsk()}
    >
      <div className="ph-sheet-b">
        <header>
          <h2 id="ph-ask-t">{s.bots.find((b) => b.name === bot)?.display_name ?? bot}</h2>
          <button type="button" className="ph-b" aria-label={t("page.close")} onClick={closeAsk} data-testid="phone-ask-close">
            <CloseIcon />
          </button>
        </header>
        <SecureCard bot={ask.bot} item={item} />
      </div>
    </dialog>
  );
}
