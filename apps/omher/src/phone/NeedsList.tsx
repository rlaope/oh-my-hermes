import { askText, chatTarget, selectAsks, useStore } from "../state/store";
import { Avatar } from "../ui";
import { slots } from "../features";
import { t } from "../i18n";
import { ConnectionLine } from "./Connection";
import { openChat } from "./PhoneApp";

/** What the bots wait for the person to answer, oldest first: the same card as in the chat, answered here or there. */
export function NeedsList() {
  const s = useStore();
  const asks = selectAsks(s);
  const Cards = slots.cards;
  const names = s.bots.map((b) => b.name);
  return (
    <>
      <ConnectionLine />
      {!asks.length && s.botsRead && <p className="ph-empty" data-testid="phone-needs-none">{t("phone.needsNone")}</p>}
      <ul className="ph-needs" data-testid="phone-needs">
        {asks.map((a) => {
          const to = chatTarget(a.bot, names);
          const who = s.bots.find((b) => b.name === to.bot)?.display_name ?? to.bot;
          const thread = to.session && (s.threads[to.bot] ?? []).find((r) => r.thread === to.session);
          return (
            <li key={`${a.bot} ${a.item.request_id}`} data-testid="phone-need">
              <button type="button" className="ph-need-who" onClick={() => openChat(to.bot, to.session)} aria-label={`${who}: ${askText(a.item)}`}>
                <Avatar bot={to.bot} size={26} />
                <span className="ph-name">{who}</span>
                {thread && <span className="ph-time">{thread.title || t("thread.untitled")}</span>}
                <svg className="ic" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M9 5l7 7-7 7" />
                </svg>
              </button>
              {Cards && <Cards bot={a.bot} item={a.item} />}
            </li>
          );
        })}
      </ul>
    </>
  );
}
