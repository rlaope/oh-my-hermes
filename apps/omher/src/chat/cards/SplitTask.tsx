// A thread's first row when the bot opened it from its main chat (bridge `split_task`): the task it handed over, drawn
// as the bot's card on the left, never as the person's bubble (no "Read" either; the task was the bot's words).
//   "<Bot> handed this over from the main chat · 23:29"
//   "You asked: “<the person's words in the main chat>”"  (a click shows that message there; no words known: no line)
//   the pictures of that message, which went to the thread with the task
//   the thread's title, one line
//   "Full task · 2,021 characters ›"  (expands to the whole task)
import "./splitTask.css";
import { useState } from "react";
import type { Bot } from "../../lib/protocol";
import { botNames, chatTarget, useStore, type AppState, type SplitTaskItem } from "../../state/store";
import { hhmm } from "../../app/time";
import { t } from "../../i18n";
import { AV, Avatar } from "../../ui";
import { SentFiles } from "../parts/Attach";
import { Markdown } from "../parts/Markdown";
import { koText } from "../parts/textLang";

const fold = (s: string) => s.replace(/\s+/g, " ").trim();

/** The person's message in `bot`'s main chat that the card quotes: the row whose id the bridge named (`askedId`,
 *  Hermes' row id) or, before the main chat was read again, the one this app sent with that input id (`askedInput`).
 *  Never matched by its words: the same request sent twice would move the link to the newer message. */
export function askedMessageId(state: AppState, bot: string, item: SplitTaskItem): string | null {
  if (!item.asked || (!item.askedId && !item.askedInput)) return null;
  const items = state.chats[bot]?.items ?? [];
  const byRow = item.askedId ? items.find((i) => i.kind === "user" && i.id === item.askedId) : undefined;
  const byInput = item.askedInput ? items.find((i) => i.kind === "user" && i.inputId === item.askedInput) : undefined;
  return (byRow ?? byInput)?.id ?? null;
}

export function SplitTaskCard({ bot, item }: { bot: Bot; item: SplitTaskItem }) {
  const s = useStore();
  const [open, setOpen] = useState(false);
  const to = chatTarget(bot.name, botNames(s));
  const owner = s.bots.find((b) => b.name === to.bot);
  const name = owner?.display_name ?? to.bot;
  const row = to.session ? (s.threads[to.bot] ?? []).find((r) => r.thread === to.session) : undefined;
  const title = row?.title || fold(item.task.split("\n").find((l) => l.trim()) ?? "");
  const mid = askedMessageId(s, to.bot, item);
  const show = async () => {
    if (!mid) return;
    await s.openThread(to.bot, null);
    requestAnimationFrame(() => {
      const el = document.querySelector<HTMLElement>(`[data-item="${CSS.escape(mid)}"]`);
      if (!el) return;
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.classList.remove("lit");
      void el.offsetWidth;
      el.classList.add("lit");
    });
  };
  return (
    <div className="card stk-card" data-testid="split-task" data-from={to.bot}>
      <div className="stk-head" data-testid="split-task-from">
        <Avatar bot={to.bot} size={AV.xs} />
        <span>{t("thread.taskFrom", { name })}</span>
        {item.ts > 0 && <span className="stk-time">· {hhmm(new Date(item.ts * 1000))}</span>}
      </div>
      {item.asked && (
        <div className="stk-asked" data-testid="split-task-asked">
          <span className="stk-asked-l">{t("thread.taskAsked")}</span>
          {mid ? (
            <button type="button" className="stk-asked-t stk-link" onClick={() => void show()} title={t("thread.taskAskedTip")} data-testid="split-task-asked-open">
              “{item.asked}”
            </button>
          ) : (
            <span className="stk-asked-t" lang={koText(item.asked)}>
              “{item.asked}”
            </span>
          )}
        </div>
      )}
      {item.files && <SentFiles files={item.files} chatKey={bot.name} />}
      {title && (
        <div className="stk-title" lang={koText(title)} data-testid="split-task-title">
          {title}
        </div>
      )}
      {open && (
        <div className="b md stk-body" lang={koText(item.task)} data-testid="split-task-body">
          <Markdown text={item.task} />
        </div>
      )}
      <button type="button" className="stk-more" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="split-task-more">
        {open ? t("thread.taskLess") : t("thread.taskMore", { n: item.task.length.toLocaleString() })} <span aria-hidden="true">{open ? "‹" : "›"}</span>
      </button>
    </div>
  );
}
