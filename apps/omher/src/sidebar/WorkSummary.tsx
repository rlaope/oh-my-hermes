// The overview line at the top of BOTS: how many bots work now ("● 2 working · 1 quiet"), hidden when none does. A
// bot works while its main chat or any of its threads runs; it is quiet when every chat of it that runs has had no
// news for STALL_MS (workStatus.ts). A click opens the next working bot's chat (its running thread when only a thread
// runs), through the same select / openThread path as its row. The Needs-you strip below keeps its own count.
import { getStore, selectSidebarBots, useStore } from "../state/store";
import { nextWorking, workCounts, workingBots } from "../state/workStatus";
import { threadKey } from "../threads/types";
import { useNow } from "../elsewhere/useNow";
import { revealBotTop } from "./revealBot";
import { t } from "../i18n";

export function WorkSummary() {
  const s = useStore();
  const order = selectSidebarBots(s).map((b) => b.name);
  const any = order.some((n) => s.bots.find((b) => b.name === n)?.running || s.chats[n]?.turn || (s.threads[n] ?? []).some((r) => s.chats[threadKey(n, r.thread)]?.turn));
  // quiet comes with time, not with an event: a tick while anything works
  const now = useNow(any, 5_000);
  const list = workingBots(s, order, now);
  if (!list.length) return null;
  const { working, quiet } = workCounts(list);
  const parts = [working > 0 ? t("work.working", { n: working }) : "", quiet > 0 ? t("work.quietN", { n: quiet }) : ""].filter(Boolean);
  const open = () => {
    const st = getStore().getState();
    const current = st.ui.view === "chat" && st.selectedBot ? (st.ui.thread ? threadKey(st.selectedBot, st.ui.thread) : st.selectedBot) : null;
    const next = nextWorking(list, current);
    if (!next) return;
    revealBotTop(next.bot);
    // the bot's main chat when it runs (or nothing of it is open here yet), else its first running thread
    const thread = next.keys.includes(next.bot) || !next.keys.length ? null : next.keys[0].slice(`fold:${next.bot}:`.length);
    if (thread) void s.openThread(next.bot, thread);
    else void s.selectBot(next.bot);
  };
  return (
    <button
      type="button"
      className={`work-sum${working === 0 ? " all-quiet" : ""}`}
      data-testid="work-summary"
      data-working={working}
      data-quiet={quiet}
      onClick={open}
      title={t("work.next")}
      aria-label={`${parts.join(" · ")} · ${t("work.next")}`}
    >
      <span className="work-sum-dot" aria-hidden />
      <span className="work-sum-t">{parts.join(" · ")}</span>
    </button>
  );
}
