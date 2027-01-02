import { memo, useState, type ReactNode } from "react";
import { useNarrow } from "../../app/narrow";
import type { MessageItem } from "../../state/store";
import type { Bot } from "../../lib/protocol";
import { useReadAloud } from "../voice/ReadAloud";
import { AV, Avatar, LiveRing, SourceIcon } from "../../ui";
import { Markdown } from "./Markdown";
import { MediaList } from "./Media";
import { splitMedia } from "./mediaLines";
import { SentFiles } from "./Attach";
import { SkillText } from "./Skills";
import { ReplyAction, ReplyTag } from "./MessageReply";
import { CopyButton } from "./Copy";
import { PeerChips } from "../../peers/PeerChip";
import { peerDraftsAllowed, stripPeerDrafts } from "../../peers/draft";
import { AgentChips } from "./AgentChip";
import { draftsAllowed, stripDrafts } from "./agentDraft";
import { t } from "../../i18n";
import { hhmm } from "../../app/time";
import type { Quote } from "./answers";
import { koText } from "./textLang";
import { extractDesignContexts, type ParsedDesignContext } from "../../preview/designPick";

const DesignCrosshair = () => (
  <svg className="bdc-ic" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <circle cx="12" cy="12" r="7" />
    <line x1="12" y1="2" x2="12" y2="6" />
    <line x1="12" y1="18" x2="12" y2="22" />
    <line x1="2" y1="12" x2="6" y2="12" />
    <line x1="18" y1="12" x2="22" y2="12" />
  </svg>
);

/** Compact clickable chips for Design Mode `[UI Element from Preview]` blocks inside a user bubble.
 *  Details (selector, source, text, bounds, styles) stay collapsed by default and toggle on click. */
export function UserDesignChips({
  elements,
  defaultExpanded,
}: {
  elements: readonly ParsedDesignContext[];
  defaultExpanded?: readonly number[];
}) {
  const [open, setOpen] = useState<ReadonlySet<number>>(() => new Set(defaultExpanded));
  const toggle = (idx: number) => {
    setOpen((cur) => {
      const next = new Set(cur);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  };
  return (
    <div className="b-design-wrap">
      <div className="b-design-chips">
        {elements.map((el, idx) => {
          const expanded = open.has(idx);
          return (
            <button
              key={`${el.selector ?? el.element}-${idx}`}
              type="button"
              className={`b-design-chip${expanded ? " open" : ""}`}
              aria-expanded={expanded}
              onClick={() => toggle(idx)}
              title={el.selector || el.element}
              data-testid="bubble-design-chip"
            >
              <DesignCrosshair />
              <span className="bdc-el">&lt;{el.element}&gt;</span>
              {el.source && <span className="bdc-src">{el.source}</span>}
              <span className="bdc-chev" aria-hidden="true">
                {expanded ? "▾" : "▸"}
              </span>
            </button>
          );
        })}
      </div>
      {elements.map((el, idx) => {
        if (!open.has(idx)) return null;
        const hasExtra = !!(el.selector || el.source || el.text || el.bounds || el.styles);
        return (
          <dl key={`d-${el.selector ?? el.element}-${idx}`} className="b-design-details" data-testid="bubble-design-details">
            {!hasExtra && (
              <div className="bdd-row">
                <dt>{t("preview.fieldElement")}</dt>
                <dd>&lt;{el.element}&gt;</dd>
              </div>
            )}
            {el.selector && (
              <div className="bdd-row">
                <dt>{t("preview.fieldSelector")}</dt>
                <dd>{el.selector}</dd>
              </div>
            )}
            {el.source && (
              <div className="bdd-row">
                <dt>{t("preview.fieldSource")}</dt>
                <dd>{el.source}</dd>
              </div>
            )}
            {el.text && (
              <div className="bdd-row">
                <dt>{t("preview.fieldText")}</dt>
                <dd>{el.text}</dd>
              </div>
            )}
            {el.bounds && (
              <div className="bdd-row">
                <dt>{t("preview.fieldBounds")}</dt>
                <dd>{el.bounds}</dd>
              </div>
            )}
            {el.styles && (
              <div className="bdd-row">
                <dt>{t("preview.fieldStyles")}</dt>
                <dd>{el.styles}</dd>
              </div>
            )}
          </dl>
        );
      })}
    </div>
  );
}

/** Messenger bubble, filled on both sides. Bot text renders markdown; user text stays plain. Files the bot
 * sent (`MEDIA:` lines) leave the text and show under it in the same column as the bubble, in order; while
 * streaming the lines are only hidden. Files the person sent sit under their own bubble, on the right.
 * Memoized: a store change elsewhere (a streamed token) must not re-render every bubble and its face. */
export const Bubble = memo(function Bubble({
  item,
  streaming,
  passive: previewOnly,
  bot,
  author,
  chatKey,
  face,
  faceEl,
  live,
  onEdit,
  editKeepsFiles,
  from,
  turnIndex,
  last,
  paused,
  quote,
  onQuote,
  onReplyTarget,
  onRestore,
  heldWhy,
  onRetry,
  onQueueSend,
  onQueueEdit,
  onQueueDrop,
  speak,
  speakFallback,
  genuiBot,
}: {
  item: (Pick<MessageItem, "kind" | "text" | "error" | "target" | "replyStamp" | "reply" | "files" | "skills" | "wait" | "held" | "steered" | "readAt" | "steerReply" | "steerUnknown" | "steerUnused" | "unsure" | "autoSteer" | "waiting"> & { id?: string })
    | { kind: "progress"; text: string; id?: string; replyStamp?: string };
  streaming?: boolean;
  /** Interim text does not activate final reply actions, even if Hermes settles it without a final body. */
  passive?: boolean;
  /** The bot whose face sits beside its bubble; `face` false keeps the indent without repeating it. */
  bot?: string;
  /** Optional author label for structured agent transcripts. */
  author?: string;
  /** A user bubble's chat (its key): the pictures Hermes saved with it are read in that chat's bot. */
  chatKey?: string;
  face?: boolean;
  /** Drawn in the face column instead of the bot's picture (a SESSIONS chat's agent mark). */
  faceEl?: ReactNode;
  /** The answer being written: its face wears the live ring (the bot is still working). */
  live?: boolean;
  /** A user bubble the agent can take back (a SESSIONS chat's last message): its Edit control. */
  onEdit?: () => void;
  onRetry?: () => void;
  /** Actions on a message waiting in omher's local queue: send/steer now, edit back into composer, or delete. */
  onQueueSend?: () => void;
  onQueueEdit?: () => void;
  onQueueDrop?: () => void;
  /** The turn Edit takes back changed files: a quiet line beside it says they stay as they are. */
  editKeepsFiles?: boolean;
  /** A user bubble someone else sent (a parent agent, in a read-only agent-to-agent chat): their small mark and name
   *  above it. */
  from?: ReactNode;
  /** Optional turn index used by the mobile ChatMinimap scroll target. */
  turnIndex?: number;
  /** Why a held message waits, when the turn is not the reason (the chat is being read again after a reconnect): its
   *  clock's tooltip. */
  heldWhy?: string;
  /** The person's last message in the chat: it carries the "Read" mark. */
  last?: boolean;
  /** The chat is paused on a turn Hermes lost: a row waiting in Hermes' queue says it runs after that is discarded. */
  paused?: boolean;
  /** A bot answer: the message of the person's it replies to, when that is not plain from where it sits; a click
   *  scrolls to that message. */
  quote?: Quote | null;
  onReplyTarget?: (id: string, stamp: string) => void;
  onRestore?: () => void;
  onQuote?: (id: string) => void;
  /** A bot answer in that bot's main chat or one of its threads: read aloud through this bot's own Hermes (rule 54). */
  speak?: Bot;
  /** Allow browser speechSynthesis fallback when server TTS is unavailable. */
  speakFallback?: boolean;
  /** Local desktop bot name for read-only GenUI task cards (BOUNDARY rule 129); unset for peers, servers, phones and SESSIONS. */
  genuiBot?: string;
}) {
  const narrow = useNarrow();
  if (item.kind === "user") {
    // one being steered into the running answer reads as a plain sent message (messenger style), not a held one
    const held = !!item.held && !item.autoSteer;
    const design = extractDesignContexts(item.text);
    const hasDesign = design.elements.length > 0;
    const bodyText = hasDesign ? design.body : item.text;
    // copy the prompt, as typed (on hover; it takes no room). Not a held one: it is not sent yet; one whose steer
    // never answered may have reached the bot, so it has it (promptHistory.ts)
    const copy = item.text.trim() && !(held && !item.steerUnknown) && (
      <CopyButton className="msg-prompt" text={() => item.text} testId="copy-prompt" />
    );
    // messenger-style receipt: the bot has it (sent, its turn started, or the steer was queued). Under the last
    // message only, small and muted beside the bubble's bottom-left corner, as KakaoTalk shows time and read state
    const read = item.readAt !== undefined && last && (
      <span className="msg-read" data-testid="bubble-read">
        {item.readAt ? t("bub.readAt", { time: hhmm(new Date(item.readAt)) }) : t("bub.read")}
      </span>
    );
    // a message that waits (held for after the turn, or in Hermes' queue behind it) says so with one small grey clock
    // beside its bubble, the reason in its tooltip; no line under it (owner: no waiting lines). Behind a lost turn the
    // line stays: the person has to press Discard for it to run
    const clockWhy = held && heldWhy ? heldWhy : t("bub.queued");
    const clock = !item.error && item.wait !== "dropped" && !item.steerUnknown && (held || (!!item.waiting && !paused)) && (
      <span className="msg-clock" data-testid="bubble-clock" role="img" aria-label={clockWhy} title={clockWhy}>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="9" />
          <path d="M12 7v5l3 2" />
        </svg>
      </span>
    );
    const queueActs =
      held && !item.error && !item.steerUnknown && (onQueueSend || onQueueEdit || onQueueDrop) ? (
        <span className="msg-qacts" data-testid="queue-acts">
          {onQueueSend && (
            <button type="button" className="msg-qact" data-testid="queue-send" aria-label={t("sq.sendNow")} title={t("sq.sendNow")} onClick={onQueueSend}>
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <polyline points="9 10 4 15 9 20" />
                <path d="M20 4v7a4 4 0 0 1-4 4H4" />
              </svg>
            </button>
          )}
          {onQueueEdit && (
            <button type="button" className="msg-qact" data-testid="queue-edit" aria-label={t("sq.edit")} title={t("sq.edit")} onClick={onQueueEdit}>
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 20h9" />
                <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4 12.5-12.5z" />
              </svg>
            </button>
          )}
          {onQueueDrop && (
            <button type="button" className="msg-qact" data-testid="queue-drop" aria-label={t("sq.drop")} title={t("sq.drop")} onClick={onQueueDrop}>
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          )}
        </span>
      ) : null;
    const bubbleContent = hasDesign ? (
      <>
        <UserDesignChips elements={design.elements} />
        {bodyText && (
          <div className="b-design-body">
            <SkillText text={bodyText} skills={item.skills} />
          </div>
        )}
      </>
    ) : (
      <SkillText text={item.text} skills={item.skills} />
    );
    return (
      <div
        className={`msg u${item.wait ? ` ${item.wait}` : ""}${held ? " held" : ""}`}
        data-testid="bubble-user"
        data-turn-index={turnIndex}
        data-wait={item.wait}
        data-held={held || undefined}
        data-steered={item.steered || undefined}
      >
        {from && (
          <div className="msg-from" data-testid="bubble-from">
            {from}
          </div>
        )}
        {(item.text || !item.files?.length) &&
          (read || clock || queueActs ? (
            // the read mark (or the waiting clock and queue actions) beside the bubble's bottom edge; the copy button
            // before it, so the two never overlap
            <div className="msg-line msg-line-read">
              <span className="msg-side">
                {copy}
                {queueActs}
                {clock}
                {read}
              </span>
              <div className={`b${hasDesign ? " has-design" : ""}`} lang={koText(bodyText)}>
                {bubbleContent}
              </div>
            </div>
          ) : (
            <div className={`b${hasDesign ? " has-design" : ""}`} lang={koText(bodyText)}>
              {bubbleContent}
              {copy}
            </div>
          ))}
        {item.files?.length ? <SentFiles files={item.files} chatKey={chatKey} /> : null}
        {item.target && chatKey && <ReplyTag bot={chatKey} target={item.target} />}
        {item.reply && (
          <div className="msg-reply" data-testid="bubble-reply">
            {t("bub.replyTarget")} <SourceIcon source={item.reply.source} size={11} /> {item.reply.label}
          </div>
        )}
        {/* files only: the read mark (or the clock and queue actions) goes under them */}
        {!(item.text || !item.files?.length) && (queueActs || clock) && (
          <span className="msg-side">
            {queueActs}
            {clock}
          </span>
        )}
        {!(item.text || !item.files?.length) && read}
        {item.steered && item.steerReply && (
          <div className="msg-wait msg-steer-reply" data-testid="bubble-steer-reply">
            <span className="msg-steer-arrow" aria-hidden>
              ↳
            </span>
            {item.steerReply}
          </div>
        )}
        {item.steerUnknown && (
          <div className="msg-wait" data-testid="bubble-steer-unknown">
            {item.steerUnused ? t("sq.unused") : t("sq.unknown")}
          </div>
        )}
        {item.waiting && paused && (
          <div className="msg-wait" data-testid="bubble-waiting">
            {t("bub.waiting")}
          </div>
        )}
        {item.wait === "dropped" && (
          <div className="msg-wait" data-testid="bubble-dropped">
            {t("ctl.dropped")}
          </div>
        )}
        {item.error && <div className="msg-err">{item.unsure ? t("bub.unsure") : t("bub.notSent", { error: item.error })}</div>}
        {onRestore && <button type="button" className="msg-retry" data-testid="restore-reply" onClick={onRestore}>{t("mr.restore")}</button>}
        {onRetry && <button className="msg-retry" type="button" data-testid="bubble-retry" onClick={onRetry}>{t("bub.retry")}</button>}
        {onEdit && (
          <button type="button" className="msg-edit" onClick={onEdit} title={t("rw.tip")} data-testid="bubble-edit">
            {t("rw.edit")}
          </button>
        )}
        {onEdit && editKeepsFiles && (
          <div className="msg-edit-note" data-testid="bubble-edit-note">
            {t("rw.filesStay")}
          </div>
        )}
      </div>
    );
  }
  const progress = item.kind === "progress";
  const passive = progress || previewOnly;
  const { text, paths } = passive ? { text: item.text, paths: [] } : splitMedia(item.text);
  // a draft block shows only as its chip under the reply (where the chip can show); the chips still read `text`
  const shown = bot ? draftless(text, bot, !!streaming || !!passive) : text;
  const faceNode =
    bot &&
    (faceEl ? (
      <span className={`msg-face${face === false ? " blank" : ""}`}>{faceEl}</span>
    ) : (
      <Avatar bot={bot} size={AV.md} className={`msg-face${face === false ? " blank" : ""}`} />
    ));
  const body = (
    <div className={`msg a${streaming ? " streaming" : ""}${progress ? " progress" : ""}${bot ? " face" : ""}`} data-testid={progress ? "bubble-progress" : streaming ? "bubble-streaming" : "bubble-bot"}>
      {bot && live && face !== false ? (
        <LiveRing on size={AV.md} gap={3} testId="face-ring" seed={bot}>
          {faceNode}
        </LiveRing>
      ) : (
        faceNode
      )}
      {narrow && bot && face !== false && author && (
        <span className="msg-author" data-testid="msg-author">
          {author}
        </span>
      )}
      {/* one column beside the face: the caption, then the files under it, both on the bubble's left edge; a reply that
          was only a draft block shows its chip alone */}
      <div className="msg-col">
        {(shown || streaming || (paths.length === 0 && shown === text)) && (
          <AnswerText
            replyId={!passive && !streaming ? item.id : undefined}
            replyStamp={!passive && !streaming ? item.replyStamp : undefined}
            onReplyTarget={!passive && !streaming ? onReplyTarget : undefined}
            text={shown}
            streaming={!!streaming}
            allowImages={!passive}
            speak={streaming || passive ? undefined : speak}
            speakFallback={streaming || passive ? false : speakFallback}
            genuiBot={!passive && !streaming ? genuiBot : undefined}
          />
        )}
        {bot && !streaming && paths.length > 0 && <MediaList bot={bot} paths={paths} />}
        {/* an `omher-peer` draft in a finished reply: its Connect over SSH chip (a bot's main chat only) */}
        {bot && !streaming && !passive && <PeerChips chatKey={bot} text={text} />}
        {/* an `omher-agent` draft in a finished reply: its Add agent chip (main and folder chats only; `bot` is the chat) */}
        {bot && !streaming && !passive && <AgentChips chatKey={bot} text={text} />}
      </div>
    </div>
  );
  if (!quote) return body;
  // what this answer replies to, above it in the bubbles' column (the face stays beside the bubble): each message's
  // first line, a click brings that message into view
  return (
    <>
      <div className={`msg-quotes${bot ? " face" : ""}`} data-testid="bubble-quote">
        <span className="msg-quote-h" data-testid="bubble-quote-head">
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M9 14 4 9l5-5" />
            <path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11" />
          </svg>
          {t("bub.repliedTo", { n: quote.lines.length + quote.more })}
        </span>
        {quote.more > 0 && <span className="msg-quote-n">{t("bub.quoteMore", { n: quote.more })}</span>}
        {quote.lines.map((l) => (
          <button key={l.id} type="button" className="msg-quote" onClick={() => onQuote?.(l.id)} title={t("bub.quoteTip")} data-testid="bubble-quote-line">
            {l.text}
          </button>
        ))}
      </div>
      {body}
    </>
  );
});

/** An answer's text in its bubble, with its quiet copy control and, in a bot's main chat or thread (`speak`), its read
 *  aloud control (BOUNDARY rule 54), whose notice and state go under the bubble. */
function AnswerText({
  text,
  streaming,
  allowImages,
  speak,
  speakFallback,
  genuiBot,
  replyId,
  replyStamp,
  onReplyTarget,
}: {
  text: string;
  streaming: boolean;
  allowImages: boolean;
  speak?: Bot;
  speakFallback?: boolean;
  genuiBot?: string;
  replyId?: string;
  replyStamp?: string;
  onReplyTarget?: (id: string, stamp: string) => void;
}) {
  const voice = useReadAloud(speak && text.trim() ? speak : undefined, text, { allowBrowserFallback: Boolean(speakFallback) && Boolean(text.trim()) });
  return (
    <>
      <div className="b md" lang={koText(text)} data-quotable-answer={replyId && onReplyTarget ? replyStamp : undefined}>
        <Markdown text={text} allowImages={allowImages} genuiBot={genuiBot} />
        {/* copy the answer: beside the bubble's last line, on hover; it takes no room */}
        {!streaming && text.trim() && <CopyButton className="msg-copy" text={() => text} testId="copy-answer" />}
        {voice.button}
        {!streaming && replyId && replyStamp && onReplyTarget && (
          <ReplyAction id={replyId} stamp={replyStamp} onReply={onReplyTarget} />
        )}
      </div>
      {voice.note}
    </>
  );
}

/** The reply text the bubble shows: without the omher-peer / omher-agent blocks of a chat that turns them into chips. */
function draftless(text: string, chatKey: string, streaming: boolean): string {
  let out = text;
  if (peerDraftsAllowed(chatKey)) out = stripPeerDrafts(out, streaming);
  if (draftsAllowed(chatKey)) out = stripDrafts(out, streaming);
  return out;
}
