// A thread's first row when the bot opened it from its main chat (bridge `split_task`): the task it handed over, drawn
// as the bot's card on the left, never as the person's bubble (no "Read" either; the task was the bot's words).
//   "<Bot> handed this over from the main chat · 23:29"
//   "You asked: “<the person's words in the main chat>”"  (a click shows that message there; no words known: no line)
//   the thread's title, one line
//   "Full task · 2,021 characters ›"  (expands to the whole task)
import "./splitTask.css";
import { useState } from "react";
import type { Bot } from "../../lib/protocol";
import { botNames, chatTarget, useStore, type AppState, type SplitTaskItem } from "../../state/store";
import { hhmm } from "../../app/time";
import { t } from "../../i18n";
import { Avatar } from "../../ui";
import { Markdown } from "../parts/Markdown";
import { koText } from "../parts/textLang";

const fold = (s: string) => s.replace(/\s+/g, " ").trim();

/** The person's message in `bot`'s main chat that `asked` quotes (the bridge clips it to one line), newest first. */
export function askedMessageId(state: AppState, bot: string, asked: string): string | null {
  const want = fold(asked);
  if (!want) return null;
  const cut = want.endsWith("…") ? want.slice(0, -1) : null;
  const items = state.chats[bot]?.items ?? [];
  for (let k = items.length - 1; k >= 0; k--) {
    const i = items[k]!;
    if (i.kind !== "user") continue;
    for (const said of [i.text, i.sent ?? ""].map(fold)) if (said && (said === want || (cut && said.startsWith(cut)))) return i.id;
  }
  return null;
}

export function SplitTaskCard({ bot, item }: { bot: Bot; item: SplitTaskItem }) {
  const s = useStore();
  const [open, setOpen] = useState(false);
  const to = chatTarget(bot.name, botNames(s));
  const owner = s.bots.find((b) => b.name === to.bot);
  const name = owner?.display_name ?? to.bot;
  const row = to.session ? (s.threads[to.bot] ?? []).find((r) => r.thread === to.session) : undefined;
  const title = row?.title || fold(item.task.split("\n").find((l) => l.trim()) ?? "");
  const mid = item.asked ? askedMessageId(s, to.bot, item.asked) : null;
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
        <Avatar bot={to.bot} size={16} />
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
