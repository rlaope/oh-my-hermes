import { useId } from "react";
import { t } from "../../i18n";
import type { MessageReply } from "../../lib/protocol";
import { useStore } from "../../state/store";
import "./messageReply.css";

export function ReplyAction({ id, stamp, onReply }: { id: string; stamp: string; onReply: (id: string, stamp: string) => void }) {
  return (
    <button
      type="button"
      className="copy-btn mr-action"
      title={t("mr.reply")}
      aria-label={t("mr.reply")}
      data-testid="message-reply"
      onClick={() => onReply(id, stamp)}
    >
      ↩
    </button>
  );
}

export function ReplyTag({ bot, target, clear }: { bot: string; target: MessageReply; clear?: () => void }) {
  const store = useStore();
  const tipId = useId();
  const row = store.chats[bot]?.items.find((i) => i.kind === "assistant" && i.id === target.id && i.replyStamp === target.stamp);
  const text = row?.kind === "assistant" ? row.text : "";
  // A heading is a display label only. Never infer a task or a destination from it.
  const heading = /^\*\*([^\n]+?)\*\*\s*\n/.exec(text);
  const label = heading?.[1] || store.bots.find((b) => b.name === bot)?.display_name || bot;
  const preview = target.excerpt || text.slice(heading?.[0].length ?? 0).trim() || text || t("mr.missing");
  const detail = target.excerpt || text;
  return (
    <div className="mr-tag" data-testid={clear ? "reply-tag" : "sent-reply"} data-excerpt={target.excerpt && clear ? "" : undefined}>
      <button
        type="button"
        disabled={!text}
        aria-describedby={detail ? tipId : undefined}
        onClick={(e) => {
          const root = e.currentTarget.closest("[data-pane]");
          const node = root?.querySelector<HTMLElement>(`[data-answer="${CSS.escape(target.id)}"]`);
          if (!node) return;
          node.scrollIntoView({ block: "center" });
          node.classList.remove("lit");
          void node.offsetWidth;
          node.classList.add("lit");
        }}
      >
        <span aria-hidden="true">↩</span>
        {target.excerpt && clear ? <strong>{t("mr.oneQuote")}</strong> : <><strong>{label}</strong> · <span>{preview}</span></>}
      </button>
      {detail && <div id={tipId} role="tooltip">{detail}</div>}
      {clear && <button type="button" aria-label={t("mr.clear")} data-testid="reply-remove" onClick={clear}>×</button>}
    </div>
  );
}
