// One answer to an approval or question, from the chat card or the Needs-you panel.
import { getStore } from "../../state/store";
import { t } from "../../i18n";

/** Runs a respond action. The store only marks the ask answered after the bridge said ok, so an ask that is still
 *  open afterwards failed; returns the store's error text then (null when it went through). */
export async function respond(bot: string, id: string, run: () => Promise<void>): Promise<string | null> {
  await run();
  const st = getStore().getState();
  const it = st.chats[bot]?.items.find((i) => i.id === id);
  const done = it?.kind === "approval" ? !!it.resolved : it?.kind === "clarify" ? it.answer !== undefined : true;
  return done ? null : st.lastError || t("card.notTaken");
}
