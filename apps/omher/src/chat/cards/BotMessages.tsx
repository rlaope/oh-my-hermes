// A bot's message to another bot (BOUNDARY rule 57), as omher shows what the bots did by themselves; omher sends
// nothing here.
// - BotAskCard: under a `message_agent` step, "<Sender> asked <Target>": the message, what it expects back, and how it
//   stands (sent, working while the teammate's own chat shows its turn, answered with the reply, or no answer with
//   Hermes' outcome). A link opens the teammate's chat.
// - BotReplyLine: where the delivery's wake came in, one quiet line before the bot's follow-up answer.
// - BotInBubble: a teammate's message in the bot it reached, drawn as a message from that bot, never the person's.
// - ProcessDoneLine: any other background process that finished, one quiet line.
import "./cards.css";
import { useState } from "react";
import type { Bot } from "../../lib/protocol";
import { botAskState, teammateKey, useStore, type BotAskItem, type BotAskState, type BotInItem, type BotReplyItem, type ProcessDoneItem } from "../../state/store";
import { t, type Key } from "../../i18n";
import { Avatar } from "../../ui";
import { Markdown } from "../parts/Markdown";
import { koText } from "../parts/textLang";

/** Past this, a message or a reply shows its start and Show more. */
const CLAMP_CHARS = 280;
const CLAMP_LINES = 4;
const long = (text: string) => text.length > CLAMP_CHARS || text.split("\n").length > CLAMP_LINES;

const STATE_KEY: Record<BotAskState, Key> = {
  sent: "botmsg.sent",
  working: "botmsg.working",
  answered: "botmsg.answered",
  failed: "botmsg.failed",
  expired: "botmsg.expired",
};

/** A bot's face: its own picture when omher has that bot, else a neutral mark with the first letter of its name. */
function Face({ botKey, name, size }: { botKey: string | null; name: string; size: number }) {
  if (botKey) return <Avatar bot={botKey} size={size} className="bm-face" />;
  return (
    <span className="bm-face bm-face-none" style={{ width: size, height: size }} aria-hidden="true" data-testid="bot-face-none">
      {[...name.trim()][0]?.toUpperCase() ?? "?"}
    </span>
  );
}

/** A text clamped to its first lines, with Show more / Show less. */
function Clamped({ text, testId }: { text: string; testId: string }) {
  const [open, setOpen] = useState(false);
  const more = long(text);
  return (
    <>
      <div className={`bm-text${more && !open ? " clamped" : ""}`} lang={koText(text)} data-testid={testId}>
        {text}
      </div>
      {more && (
        <button type="button" className="bm-more" onClick={() => setOpen(!open)} data-testid={`${testId}-more`}>
          {open ? t("botmsg.less") : t("botmsg.more")}
        </button>
      )}
    </>
  );
}

function OpenChat({ botKey, name, testId }: { botKey: string; name: string; testId: string }) {
  const s = useStore();
  return (
    <button type="button" className="line card-line th-link bm-open" onClick={() => void s.selectBot(botKey)} title={t("botmsg.openTip", { name })} data-testid={testId}>
      <span className="line-ic" aria-hidden="true">
        →
      </span>
      <span className="line-t">
        <span className="th-link-t">{t("botmsg.open", { name })}</span>
      </span>
    </button>
  );
}

export function BotAskCard({ bot, item }: { bot: Bot; item: BotAskItem }) {
  const s = useStore();
  const key = teammateKey(s.bots, bot.name, item.targetBot);
  const name = (key && s.bots.find((b) => b.name === key)?.display_name) || item.target;
  const state = botAskState(item, key ? s.chats[key] : undefined);
  const reply = item.result?.reply;
  return (
    <div className="card bm-ask" data-testid="bot-ask" data-state={state} data-delivery={item.delivery} data-target={key ?? undefined}>
      <div className="bm-head">
        <Face botKey={key} name={name} size={20} />
        <span className="card-title" data-testid="bot-ask-title">
          {t("botmsg.asked", { from: bot.display_name, to: name })}
        </span>
        <span className={`bm-state ${state}`} data-testid="bot-ask-state">
          {t(STATE_KEY[state], { name })}
        </span>
      </div>
      <Clamped text={item.message} testId="bot-ask-text" />
      {item.expecting && (
        <div className="bm-expect" data-testid="bot-ask-expect">
          {t("botmsg.replyNeeded", { what: item.expecting })}
        </div>
      )}
      {state === "answered" && (
        <div className="bm-reply" data-testid="bot-ask-reply">
          {reply ? (
            <>
              <span className="bm-reply-l">{t("botmsg.reply")}</span>
              <Clamped text={reply} testId="bot-ask-reply-text" />
            </>
          ) : (
            <span className="bm-reply-l">{t("botmsg.noReply")}</span>
          )}
        </div>
      )}
      {(state === "failed" || state === "expired") && (
        <div className="bm-outcome" data-testid="bot-ask-outcome">
          {item.result?.outcome || (item.ack === "error" ? t("botmsg.notSent") : t(STATE_KEY[state], { name }))}
        </div>
      )}
      {key && <OpenChat botKey={key} name={name} testId="bot-ask-open" />}
    </div>
  );
}

export function BotReplyLine({ bot, item }: { bot: Bot; item: BotReplyItem }) {
  const s = useStore();
  const card = s.chats[bot.name]?.items.find((i): i is BotAskItem => i.kind === "botAsk" && i.delivery === item.delivery);
  const ref = item.targetBot ?? card?.targetBot;
  const key = teammateKey(s.bots, bot.name, ref);
  const name = (key && s.bots.find((b) => b.name === key)?.display_name) || item.target || card?.target || t("botmsg.someone");
  return (
    <div className="line sys" data-testid="bot-reply-line" data-delivery={item.delivery}>
      <span className="line-t">{t(item.status === "settled" ? "botmsg.replied" : "botmsg.notReplied", { name })}</span>
    </div>
  );
}

export function BotInBubble({ bot, item }: { bot: Bot; item: BotInItem }) {
  const s = useStore();
  const key = teammateKey(s.bots, bot.name, item.fromBot);
  const name = (key && s.bots.find((b) => b.name === key)?.display_name) || item.fromName;
  return (
    <div className="msg a face bm-in" data-testid="bot-in" data-from={key ?? undefined} data-delivery={item.delivery} title={t("botmsg.fromTip", { name })}>
      <Face botKey={key} name={name} size={28} />
      <div className="msg-col">
        <div className="msg-from bm-from" data-testid="bot-in-from">
          <span className="bm-from-n">{name}</span>
          <span className="bm-tag">{t("botmsg.bot")}</span>
        </div>
        <div className="b md bm-in-b" lang={koText(item.text)} data-testid="bot-in-text">
          <Markdown text={item.text} />
        </div>
        {item.expecting && (
          <div className="bm-expect" data-testid="bot-in-expect">
            {t("botmsg.replyNeeded", { what: item.expecting })}
          </div>
        )}
        {key && <OpenChat botKey={key} name={name} testId="bot-in-open" />}
      </div>
    </div>
  );
}

export function ProcessDoneLine({ item }: { item: ProcessDoneItem }) {
  const text =
    item.state === "failed"
      ? typeof item.exit === "number"
        ? t("botmsg.procFailed", { code: item.exit })
        : t("botmsg.procFailedBare")
      : item.state === "stopped"
        ? t("botmsg.procStopped")
        : item.state === "lost"
          ? t("botmsg.procLost")
          : t("botmsg.procOk");
  return (
    <div className="line sys" data-testid="process-done-line" data-state={item.state || "unknown"}>
      <span className="line-t">{text}</span>
    </div>
  );
}
