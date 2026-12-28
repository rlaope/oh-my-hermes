import { t } from "../../i18n";
import type { MessageReply } from "../../lib/protocol";
import { useStore } from "../../state/store";
import "./messageReply.css";

export function ReplyAction({ bot, id, stamp }: { bot: string; id: string; stamp: string }) {
  const store = useStore();
  return <button type="button" className="copy-btn mr-action" title={t("mr.reply")} aria-label={t("mr.reply")}
    data-testid="message-reply" onClick={() => store.targetReply(bot, { id, stamp, request: crypto.randomUUID() })}>↩</button>;
}

export function ReplyTag({ bot, target, clear }: { bot: string; target: MessageReply; clear?: () => void }) {
  const store = useStore();
  const row = store.chats[bot]?.items.find(i => i.kind === "assistant" && i.id === target.id && i.replyStamp === target.stamp);
  const text = row?.kind === "assistant" ? row.text : "";
  // A heading is a display label only. Never infer a task or a destination from it.
  const heading = /^\*\*([^\n]+?)\*\*\s*\n/.exec(text);
  const label = heading?.[1] || store.bots.find(b => b.name === bot)?.display_name || bot;
  const preview = text.slice(heading?.[0].length ?? 0).trim() || text || t("mr.missing");
  return <div className="mr-tag" data-testid={clear ? "reply-tag" : "sent-reply"}>
    <button type="button" disabled={!text} onClick={e => {
      const root = e.currentTarget.closest("[data-pane]");
      const node = root?.querySelector(`[data-answer="${CSS.escape(target.id)}"]`);
      node?.scrollIntoView({ block: "center" });
      node?.classList.add("lit");
    }}>
      <span aria-hidden="true">↩</span><strong>{label}</strong> · <span>{preview}</span>
    </button>
    {text && <div role="tooltip">{text}</div>}
    {clear && <button type="button" aria-label={t("mr.clear")} data-testid="reply-remove" onClick={clear}>×</button>}
  </div>;
}
