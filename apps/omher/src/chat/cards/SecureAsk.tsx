// A login or a code in a chat (rule 121). On a computer it is the card with its fields. On a phone the fields are in a
// sheet over the page (phone/AskSheet.tsx) that only a tap opens, so nothing takes the keyboard while the person types.
import { phonePage } from "../../app/remote";
import { t } from "../../i18n";
import { openAsk } from "../../phone/nav";
import { askOpen, secureTitle, type SecureItem } from "../../state/store";
import { clock, useLeft } from "./cardParts";
import { SecureCard } from "./SecureCard";

export function SecureAsk({ bot, item }: { bot: string; item: SecureItem }) {
  const open = askOpen([], item);
  const left = useLeft(item.until, open);
  if (!open || item.waiting || item.ask.computer_only || !phonePage()) return <SecureCard bot={bot} item={item} />;
  return (
    <div className="card card-secure" data-testid="secure-ask" data-kind={item.ask.kind}>
      <div className="secure-head">
        <div className="card-title">{secureTitle(item.ask)}</div>
        {!!left && <span className="secure-left" role="timer" aria-label={t("secure.left", { time: clock(left) })}>{clock(left)}</span>}
      </div>
      <div className="card-acts">
        <button type="button" className="card-btn primary" aria-haspopup="dialog" onClick={() => openAsk({ bot, id: item.id })} data-testid="secure-open">
          {t("card.answer")}
        </button>
      </div>
    </div>
  );
}
