import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { RestartAction, RestartLine } from "../../sidebar/RestartLine";
import type { Bot } from "../../lib/protocol";
import { answerSlot, answerSoFar, askOpen, timelineRevision, turnHasActivity, useStore, type Actions, type Chat, type TimelineItem, type Turn } from "../../state/store";
import { slots } from "../../features";
import { dayLabel, hhmm, sameDay } from "../../app/time";
import { phonePage } from "../../app/remote";
import { Bubble } from "./Bubble";
import type { MessageItem } from "../../state/store";
import { SelectionQuote } from "./SelectionQuote";
import { lastItem, quoteFor } from "./answers";
import { LiveFace, TypingRow, awaitingFirstToken } from "./Typing";
import { foldApprovalReceipts, isAnswerLog, liveFaceRow, midTurnFace, orderTimeline, progressShowsFace } from "./liveFace";
import { ActivityFallback, CardFallback, RoutineFallback } from "./fallbacks";
import { PluginAddedCard, RoutineAddedCard } from "../../pages/ChatCards";
import { ThreadLinkLine, ThreadRouteCard } from "../cards/ThreadNotes";
import { BotAskCard, BotInBubble, BotReplyLine, ProcessDoneLine } from "../cards/BotMessages";
import { SplitTaskCard } from "../cards/SplitTask";
import { BriefNotice, WatchLine } from "../../routines/WatchLine";
import { lang, t } from "../../i18n";
import { timelineRows } from "./timelineRows";
import { ConversationAvatar, PoseAvatar } from "../../ui/LiveAvatar";
import { SETTLE_MS } from "../../ui/faceMotion";
import { AV } from "../../ui";
import { useBotReady } from "../connect/ready";
import { isMac } from "../../app/shortcuts";
import { JumpPill, PinnedOwn, useTimelineNav } from "./TimelineJump";
import { NowLine } from "./NowLine";
import { timelineRowRef } from "./timelineRowRef";
import { FallbackNotice } from "./FallbackNotice";
import { chatScrollKey, getScroll, readingId, rememberScroll, restoreScroll, type SavedScroll } from "./scrollMemory";

/** A time label goes in when the day changes, or after a quiet gap within the same day. */
const GAP = 30 * 60;
// how long a click inside the timeline pauses the stick-to-bottom pull while what it opened is drawn
const HOLD_MS = 1000;

function divider(prev: TimelineItem | undefined, cur: TimelineItem): string | null {
  if (!prev || !sameDay(prev.ts, cur.ts)) return dayLabel(cur.ts);
  if (cur.ts - prev.ts > GAP) return hhmm(new Date(cur.ts * 1000));
  return null;
}

/** A bot bubble right above: the next bot bubble keeps the indent but not the face (one face per run).
 *  Interim `progress` notes are muted lines rather than completed bubbles, so the final answer still carries its face. */
const botSpoke = (it?: TimelineItem) => it?.kind === "assistant" && !it.command;

/** `value`, kept for `ms` after it goes away (unless another value takes its place). */
function useLinger<T>(value: T | undefined, ms: number): T | undefined {
  const [kept, setKept] = useState<T | undefined>(value);
  if (value !== undefined && value !== kept) setKept(value);
  useEffect(() => {
    if (value !== undefined || kept === undefined) return;
    const timer = setTimeout(() => setKept(undefined), ms);
    return () => clearTimeout(timer);
  }, [value, kept, ms]);
  return value ?? kept;
}

/** A finished turn that ran no tool and has nothing else to show under its line (thinking, a plan, a fan-out): it
 *  leaves no row at all, never a "Worked for <1s" line. A stopped, ended or failed turn keeps its line. */
const bareTurn = (t: Turn) =>
  (t.outcome === undefined || t.outcome === "done") && t.steps.length === 0 && !t.thinking && !t.plan?.length && !t.fanouts?.length;

/** `face` stands in for the bot's picture beside its bubbles and the typing bubble (a SESSIONS chat: its
 *  agent's mark). Pass a stable element (useMemo): the bubbles are memoized on it. */
export type TimelineUpdates = (props: { before: string | null }) => ReactNode;
type TimelineProps = {
  Updates?: TimelineUpdates;
  bot: Bot;
  face?: ReactNode;
  onEditLast?: () => void;
  connectionNotice?: boolean;
  /** what an empty chat says instead of "Say hi to <bot>" (a new thread asks what it is about): one line, not two */
  emptyHint?: ReactNode;
  /** An empty main chat offers a few first messages; choosing one writes it in the composer and never sends it. */
  onStarter?: (text: string) => void;
  /** what goes under a bot answer (a thread's pull request cards) */
  afterAnswer?: (it: MessageItem) => ReactNode;
  /** A bot's main chat or thread: its answers can be read aloud through this bot's own Hermes (BOUNDARY rule 54). */
  speak?: Bot;
  /** The matching composer sends same-chat message replies (rule 130). */
  messageReply?: boolean;
  /** Local desktop bot name for read-only GenUI task cards (BOUNDARY rule 129); unset for peers, servers, phones and SESSIONS. */
  genuiBot?: string;
};

export function Timeline(props: TimelineProps) {
  const s = useStore();
  const current = s.chats[props.bot.name];
  const writing = useMemo(() => current?.turn ? answerSoFar(current.turn) : "", [current?.turn]);
  // The transcript shows whole lines. An incomplete token changes the raw turn and
  // its heartbeat, but not any row. Keep the last rendered chat only in this view.
  const revision = timelineRevision(current);
  const chat = useMemo(() => current, [revision, writing]);
  return (
    <Transcript
      {...props}
      chat={chat}
      writing={writing}
      retryMessage={s.retryMessage}
      targetReply={s.targetReply}
      queueSteer={s.queueSteer}
      queueEdit={s.queueEdit}
      queueDrop={s.queueDrop}
      language={lang()}
      today={new Date().toDateString()}
    />
  );
}

const Transcript = memo(function Transcript({
  Updates,
  bot,
  face,
  onEditLast,
  connectionNotice = true,
  emptyHint,
  onStarter,
  afterAnswer,
  speak,
  messageReply,
  genuiBot,
  chat,
  writing,
  retryMessage,
  targetReply,
  queueSteer,
  queueEdit,
  queueDrop,
  language,
  today,
}: TimelineProps & {
  chat?: Chat;
  writing: string;
  retryMessage: Actions["retryMessage"];
  targetReply: Actions["targetReply"];
  queueSteer: Actions["queueSteer"];
  queueEdit: Actions["queueEdit"];
  queueDrop: Actions["queueDrop"];
  language: string;
  today: string;
}) {
  // Main chat and threads pass their owning bot. SESSIONS agents can send many separate text
  // blocks per turn and keep the activity at its original position.
  const botChat = !!speak;
  const { items, receipts } = useMemo(() => {
    const ordered = orderTimeline(chat?.items ?? [], botChat);
    return botChat && slots.activity && slots.cards ? foldApprovalReceipts(ordered) : { items: ordered, receipts: undefined };
  }, [chat?.items, botChat]);
  const notReady = useBotReady(bot.name).status === "not";
  const writingItem = useMemo(() => ({ kind: "assistant" as const, text: writing }), [writing]);
  const typing = awaitingFirstToken(chat, writing);
  // the one row of the live run that carries the bot's ringed face
  const faceRow = liveFaceRow(items, chat?.turn, typing, writing);
  // an approval or a question waits on the person: the turn is blocked, not busy, so the face's ring stops
  const asking = chat?.turn && chat.items.find((i) => (i.kind === "approval" || i.kind === "clarify" || i.kind === "secure") && askOpen(chat.items, i));
  // an answer landed mid-turn and the bot works on: that bubble keeps the live face (no live row holds it then); a
  // turn waiting on the person shows no live face, as its live line does
  // when the turn ends that face settles in place (SETTLE_MS) before the still face takes over, as in the sidebar
  const midFace = useLinger(speak && !asking ? midTurnFace(items, chat?.turn, faceRow) : undefined, SETTLE_MS);
  const ref = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const lastTop = useRef(0);
  const lastBot = useRef<string | null>(null);
  // a reading position still to be restored once the returned-to chat has its rows laid out
  const pendingRestore = useRef<SavedScroll | null>(null);
  const scrollKey = chatScrollKey(bot.name);
  const historyReady = botChat ? !!chat?.loaded && !chat.openError : items.length > 0;
  // how many messages the person had sent here (`Chat.sends`) when the rows were last drawn: more means a fresh send
  const sends = chat?.sends ?? 0;
  const lastSends = useRef(0);
  // the person's last message, when the chat can take it back (a SESSIONS agent's own rewind)
  const lastUser = onEditLast ? lastItem(items, (i) => i.kind === "user") : undefined;
  // taking it back rewinds the conversation only: when its turn changed files, the Edit control says they stay
  const lastUserAt = lastUser ? items.indexOf(lastUser) : -1;
  // the person's last message that went out: it carries the messenger-style "Read" mark
  const lastSent = lastItem(items, (i) => i.kind === "user" && (!i.held || i.autoSteer) && !i.error && !i.steerUnknown)?.id;
  // the way back: the Jump to bottom pill and the pinned own message (TimelineJump.tsx)
  const nav = useTimelineNav(ref, items, bot.name, pinned);
  const keptFiles =
    lastUserAt >= 0 && items.slice(lastUserAt + 1).some((i) => i.kind === "activity" && i.turn.steps.some((st) => st.diff?.length));

  // What the person just clicked open or shut (the work log, a step, a card's details, a raw/plain switch): for a
  // moment the stick-to-bottom pull leaves the view alone while rows change size, and when rows ABOVE the clicked
  // control grow or shrink the view follows by that much, so the control stays under the pointer. A scroll that moves
  // nothing above it (a diff bringing itself into view: DiffView) is left as it is.
  // `missed`: new content arrived below while the hold paused the pull; the hold's end catches up with it
  const held = useRef<{ el: HTMLElement; off: number; top: number; until: number; missed: boolean } | null>(null);
  const keepHeld = () => {
    const h = held.current;
    const box = ref.current;
    if (!h || !box) return false;
    if (!h.el.isConnected || performance.now() > h.until) {
      held.current = null;
      return false;
    }
    const top = h.el.getBoundingClientRect().top - box.getBoundingClientRect().top;
    const off = top + box.scrollTop;
    const grew = off - h.off;
    const drift = top - h.top;
    // only the part of the drift the rows above caused
    if (Math.abs(grew) >= 1 && Math.abs(drift) >= 1 && Math.sign(grew) === Math.sign(drift)) box.scrollTop += Math.sign(drift) * Math.min(Math.abs(drift), Math.abs(grew));
    h.top = h.el.getBoundingClientRect().top - box.getBoundingClientRect().top;
    h.off = h.top + box.scrollTop;
    return true;
  };

  // The message the person is reading while scrolled up: the first row that starts inside the view (or, when one row
  // fills the view, the row across its top edge and how far into it the edge is), at the column width it was read at.
  // When the width changes (the window is resized, the side panel opens or closes) every row rewraps to a new height;
  // the browser's own scroll anchoring keeps the row across the top edge, so the row being read below it moved by
  // that row's growth (40-100 px), and WebKit keeps nothing. holdReading puts the row back where it was.
  const reading = useRef<{ row: HTMLElement; off: number; height: number; width: number } | null>(null);
  const markReading = () => {
    const el = ref.current;
    if (!el || pinned.current || pendingRestore.current) {
      reading.current = null;
      return;
    }
    const rows = el.querySelectorAll<HTMLElement>("[data-reading-id]");
    const box = el.getBoundingClientRect();
    let lo = 0, hi = rows.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (rows[mid].getBoundingClientRect().top < box.top - 1) lo = mid + 1;
      else hi = mid;
    }
    const inView = rows[lo] && rows[lo].getBoundingClientRect().top < box.bottom ? rows[lo] : undefined;
    const row = inView ?? rows[lo - 1];
    if (!row) {
      reading.current = null;
      return;
    }
    const r = row.getBoundingClientRect();
    reading.current = { row, off: r.top - box.top, height: r.height, width: el.clientWidth };
  };
  const holdReading = () => {
    const el = ref.current;
    const r = reading.current;
    if (!el || !r || pinned.current || pendingRestore.current || !r.row.isConnected || el.clientWidth === r.width) return false;
    const now = r.row.getBoundingClientRect();
    // a row across the top edge keeps the same share of it above the edge
    const off = r.off < 0 && r.height > 0 ? (r.off * now.height) / r.height : r.off;
    el.scrollTop += now.top - el.getBoundingClientRect().top - off;
    lastTop.current = el.scrollTop;
    markReading();
    return true;
  };

  // Stick to the bottom unless the person scrolled up; jump to the bottom on bot switch. A chat left while the
  // person was reading older messages (not pinned) comes back at that reading position instead (scrollMemory.ts).
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (lastBot.current !== bot.name) {
      held.current = null;
      const saved = getScroll(scrollKey);
      pendingRestore.current = saved && !saved.pinned ? saved : null;
      pinned.current = !pendingRestore.current;
      lastSends.current = sends;
    }
    // Cold opens may draw a live event or an error before chat.open supplies the
    // transcript. A user row at the end of that transcript is not a fresh send.
    // Sending before the open reply clears the bookmark, even across a remount.
    if (pendingRestore.current && !getScroll(scrollKey)) {
      pendingRestore.current = null;
      pinned.current = true;
    }
    const pending = pendingRestore.current;
    if (pending) {
      if (historyReady) {
        pendingRestore.current = null;
        restoreScroll(el, pending);
        lastTop.current = el.scrollTop;
        pinned.current = el.scrollHeight - el.clientHeight - el.scrollTop < 40;
        nav.letGo(!pinned.current);
        rememberScroll(scrollKey, el, pinned.current);
      }
    } else {
      // sending goes to the bottom, and ends the hold of a log opened just before it
      if (sends > lastSends.current) {
        held.current = null;
        if (!pinned.current) {
          pinned.current = true;
          nav.letGo(false);
        }
      }
      if (keepHeld()) held.current!.missed = true;
      else if (pinned.current) {
        el.scrollTop = el.scrollHeight;
        lastTop.current = el.scrollTop;
        if (historyReady) rememberScroll(scrollKey, el, true);
      }
    }
    lastSends.current = sends;
    lastBot.current = bot.name;
    markReading();
    nav.measure();
  }, [bot.name, items, writing, typing, nav.measure, sends, historyReady, scrollKey]);

  // the column changed width: the rows rewrapped, put the message being read back where it was (before paint).
  // It got shorter (the bottom terminal opened): the browser keeps the top, so a chat that was at its end goes back
  // there, at a click's hold's end if one runs. A log opened with rows below it keeps its place
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let height = el.clientHeight;
    const ro = new ResizeObserver(() => {
      const wasAtEnd = el.scrollHeight - el.scrollTop - height < 40;
      height = el.clientHeight;
      if (holdReading()) nav.measure();
      else if (pinned.current && wasAtEnd) {
        if (keepHeld()) held.current!.missed = true;
        else el.scrollTop = el.scrollHeight;
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [nav.measure]);

  // Files and fan-out cards can grow after a row is drawn. Keep observing those rows across streamed chunks.
  const watchRow = useMemo(
    () => timelineRowRef((rows) => {
      const el = ref.current;
      if (!el) return;
      const h = held.current;
      if (keepHeld()) {
        // a row other than the clicked one grew (the answer, a file loading): the pull it missed comes at the hold's end
        if (rows.some((r) => !r.target.contains(h!.el))) h!.missed = true;
      } else if (pinned.current) el.scrollTop = el.scrollHeight;
    }),
    [],
  );

  // a quote's click: the message it answers, brought into view and lit for a moment
  // Stable: the bubbles are memoized on `onQuote`, so a new function on every render made every answer bubble (and
  // the Markdown under it) render again on every streamed token of another answer.
  const showMessage = useCallback((id: string) => {
    const el = ref.current?.querySelector<HTMLElement>(`[data-item="${CSS.escape(id)}"]`);
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.remove("lit");
    void el.offsetWidth;
    el.classList.add("lit");
  }, []);

  const handleReplyTarget = useCallback(
    (id: string, stamp: string) => targetReply(bot.name, { id, stamp, request: crypto.randomUUID() }),
    [targetReply, bot.name],
  );
  const onReplyTarget = !phonePage() && (messageReply || (speak && bot.name === speak.name)) ? handleReplyTarget : undefined;

  const render = (it: TimelineItem, prev?: TimelineItem, at = -1, approvalAdjacent = false): ReactNode => {
    switch (it.kind) {
      case "user": {
        const queuedControls = !!speak && !!it.held && !it.autoSteer && !it.steerUnknown && chat?.steering !== it.id;
        return (
          <Bubble
            item={it}
            chatKey={bot.name}
            onRestore={it.target && it.error && !it.unsure ? () => queueEdit(it.id, bot.name) : undefined}
            onEdit={!it.target && it === lastUser && !it.error && !it.wait && !it.held ? onEditLast : undefined}
            editKeepsFiles={it === lastUser && keptFiles}
            heldWhy={it.held && chat?.stale ? t("sq.heldReread") : undefined}
            onRetry={speak && (it.error || it.steerUnknown) && !(it.unsure && chat?.stale) && !it.filesLost && (!it.files?.length || it.target) ? () => void retryMessage(bot.name, it.id) : undefined}
            onQueueSend={queuedControls ? () => void queueSteer(it.id, bot.name) : undefined}
            onQueueEdit={queuedControls && !it.reply && (!it.files?.length || it.target) ? () => queueEdit(it.id, bot.name) : undefined}
            onQueueDrop={queuedControls ? () => queueDrop(it.id, bot.name) : undefined}
            last={it.id === lastSent}
            paused={!!chat?.lost?.length}
          />
        );
      }
      case "progress":
        // Keep the original note so the memoized bubble can skip later chunks of this answer.
        return (
          <Bubble
            item={it}
            bot={bot.name}
            face={progressShowsFace(items, at, chat?.turn?.id, faceRow)}
            faceEl={face}
          />
        );
      case "assistant":
        // the face shows on the first bot bubble after something else (the user, a day line, a card); an automation's
        // answer has its "Watch · <name>" line above it
        // the answer to a /usage or /status run mid-turn: under its command's line, with the face, never quoting
        if (it.command)
          return (
            <>
              <div className="line sys" data-testid="command-line">
                <span className="line-t">{it.command}</span>
              </div>
              <Bubble item={it} bot={bot.name} face faceEl={face} speak={speak} genuiBot={genuiBot} />
            </>
          );
        if (it.watch)
          return (
            <>
              <WatchLine name={it.watch.name} ts={it.watch.ts} text={it.text} />
              <Bubble item={it} bot={bot.name} face faceEl={face} speak={speak} genuiBot={genuiBot} onReplyTarget={onReplyTarget} passive={it.previewOnly} />
              {!it.previewOnly && afterAnswer?.(it)}
            </>
          );
        return (
          <>
            <Bubble item={it} bot={bot.name} face={it.id === midFace || !botSpoke(prev)} faceEl={it.id === midFace && speak
              ? <ConversationAvatar bot={speak.name} chatKey={bot.name} size={AV.md} className="msg-face" /> : face}
              onReplyTarget={onReplyTarget}
              quote={quoteFor(items, at)} onQuote={showMessage} speak={speak} genuiBot={genuiBot} passive={it.previewOnly} />
            {!it.previewOnly && afterAnswer?.(it)}
          </>
        );
      case "activity": {
        const C = slots.activity ?? ActivityFallback;
        const Card = slots.cards;
        return (
          <C bot={bot.name} item={it} live={chat?.turn?.id === it.turn.id} botChat={botChat} approvalAdjacent={approvalAdjacent}
            receipts={Card && receipts?.get(it.turn.id)?.map((approval) => <Card key={approval.id} bot={bot.name} item={approval} />)}
          />
        );
      }
      case "receipt":
      case "approval":
      case "secure":
      case "clarify": {
        const C = slots.cards ?? CardFallback;
        return <C bot={bot.name} item={it} />;
      }
      case "routine": {
        const C = slots.routineLine ?? RoutineFallback;
        return <C bot={bot.name} item={it} />;
      }
      case "routineAdded":
        return <RoutineAddedCard bot={bot.name} item={it} />;
      case "pluginAdded":
        return <PluginAddedCard bot={bot.name} item={it} />;
      case "threadLink":
        return <ThreadLinkLine item={it} />;
      case "threadRoute":
        return <ThreadRouteCard item={it} />;
      case "briefNotice":
        return <BriefNotice bot={bot} />;
      case "system":
        if (it.notice === "fallback") {
          return <FallbackNotice detail={it.detail ?? ""} />;
        }
        return (
          <div
            className={`line sys${it.detail ? " sys-d" : ""}`}
            data-testid="system-line"
          >
            {it.detail ? (
              <span className="sys-b">
                <span className="line-t">{it.text}</span>
                <span className="sys-detail" data-testid="system-detail">
                  {it.detail}
                </span>
              </span>
            ) : (
              <span className="line-t">{it.text}</span>
            )}
          </div>
        );
      case "botAsk":
        return <BotAskCard bot={bot} item={it} />;
      case "botReply":
        return <BotReplyLine bot={bot} item={it} />;
      case "botIn":
        return <BotInBubble bot={bot} item={it} />;
      case "processDone":
        return <ProcessDoneLine item={it} />;
      case "splitTask":
        return <SplitTaskCard bot={bot} item={it} />;
    }
  };

  // the answer as it is written, a whole line or paragraph at a time (answerSoFar), in the one bubble the whole answer
  // then takes: never word by word, never the bot's commentary beside its tool calls. It sits where the answer will
  // land (answerSlot): above a message the person sent while it was being written, which is answered next.
  const slotId = chat?.turn ? chat.items[answerSlot(chat)]?.id : undefined;
  // Reuse settled rows while the live activity streams. Every non-item input to the settled
  // rows can invalidate them, including the day labels and the actions under an answer.
  const turnId = chat?.turn?.id;
  const rows = useMemo(() => timelineRows(turnId, slotId), [
    Updates, turnId, slotId, bot, face, speak, onReplyTarget, afterAnswer, showMessage, watchRow, retryMessage,
    lastSent, lastUser, onEditLast, keptFiles, chat?.stale, chat?.lost?.length, faceRow, midFace, language, today,
  ]);
  // The live rows (the answer being written, the typing dots) are siblings of the timeline rows in ONE keyed list, so
  // when their anchor changes (the first status line shows, a message is steered in) React moves them instead of
  // making them again: a remade typing row restarted its dots and ring and redrew the face (a blink).
  const workingFace = speak && chat?.turn && !asking
    ? <ConversationAvatar bot={speak.name} chatKey={bot.name} size={AV.md} className="msg-face" />
    : face;
  const writingRow = writing ? (
    <div key="live-writing" ref={watchRow} className="row row-assistant" data-kind="streaming">
      <Bubble
        item={writingItem}
        streaming
        bot={bot.name}
        face={!botSpoke(slotId ? items[items.findIndex((i) => i.id === slotId) - 1] : items[items.length - 1])}
        faceEl={faceRow === "streaming" ? workingFace : face}
        live={faceRow === "streaming" && !asking}
        quote={quoteFor(items, slotId ? items.findIndex((i) => i.id === slotId) : items.length)}
        onQuote={showMessage}
      />
    </div>
  ) : null;
  // the typing dots with the ringed face until the answer starts: where the answer will land, or, once the live
  // activity line shows ("OMH — recalled 2 memories", "Running cd …"), directly above it, the line under the dots in
  // the text column (owner 2026-11-19: the dots stay put and the lines come under them)
  const liveId = chat?.turn && turnHasActivity(chat.turn) ? chat.turn.id : undefined;
  const aboveLine = !!liveId && items.some((i) => i.kind === "activity" && i.id === liveId);
  const typingRow = typing ? (
    <div key="live-typing" ref={watchRow} className={`row row-assistant row-typing${aboveLine ? " above-line" : ""}`} data-kind="typing">
      <TypingRow bot={bot.name} name={bot.display_name} face={workingFace} />
    </div>
  ) : null;

  return (
    <div
      className={`thread${nav.pin ? " pin-on" : ""}`}
      ref={ref}
      data-testid="timeline"
      // focusable by a click, so End / ⌘↓ (Ctrl+End off macOS) can take the view back to the bottom, and Alt+ArrowUp /
      // Alt+ArrowDown move between the person's own messages (in the composer arrows stay for caret movement and pickers)
      tabIndex={-1}
      onClickCapture={(e) => {
        const el = ref.current;
        // A jump may open a long log before focusing a step. Give its explicit scroll
        // the same hold as a disclosure so the row observer cannot pull it back down.
        const x = (e.target as HTMLElement).closest<HTMLElement>("[aria-expanded], [aria-pressed], [data-timeline-anchor]");
        if (!el || !x || !el.contains(x)) return;
        const top = x.getBoundingClientRect().top - el.getBoundingClientRect().top;
        const hold = { el: x, top, off: top + el.scrollTop, until: performance.now() + HOLD_MS, missed: false };
        held.current = hold;
        const row = x.closest<HTMLElement>(".row") ?? x;
        // the hold ends: a person still at the bottom catches up with what streamed in meanwhile
        setTimeout(() => {
          if (held.current !== hold) return;
          held.current = null;
          if (hold.missed && pinned.current) el.scrollTop = el.scrollHeight;
          nav.measure();
        }, HOLD_MS);
        // once the rows are drawn: opened details that reach below the view let go of the bottom (the pill shows);
        // a small change at the bottom, or rows below the clicked one growing (a streaming answer), keep sticking there.
        // Only the person scrolling up (onScroll) lets go otherwise.
        requestAnimationFrame(() =>
          requestAnimationFrame(() => {
            const was = pinned.current;
            const ownBelow = row.getBoundingClientRect().bottom - el.getBoundingClientRect().bottom >= 40;
            pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40 || (was && !ownBelow);
            lastTop.current = el.scrollTop;
            if (was !== pinned.current) nav.letGo(!pinned.current);
            nav.measure();
          }),
        );
      }}
      onKeyDown={(e) => {
        const tgt = e.target as HTMLElement;
        if (tgt.closest("input, textarea, select, [contenteditable]")) return;
        if ((e.key === "ArrowUp" || e.key === "ArrowDown") && e.altKey && !e.shiftKey && !e.metaKey && !e.ctrlKey) {
          e.preventDefault();
          nav.own(e.key === "ArrowDown");
          return;
        }
        const plainEnd = e.key === "End" && !e.altKey && !e.shiftKey && !e.metaKey && !e.ctrlKey;
        const modEnd = isMac() ? e.key === "ArrowDown" && e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey : e.key === "End" && e.ctrlKey && !e.altKey && !e.shiftKey && !e.metaKey;
        if (!plainEnd && !modEnd) return;
        e.preventDefault();
        nav.jump();
      }}
      onScroll={(e) => {
        const el = e.currentTarget;
        // The empty loading view can emit a scroll when switching conversations.
        if (pendingRestore.current) return;
        // the person (or a scroll of the page's own) moved the view while a click holds: that move is theirs, so the
        // hold measures from here on
        const h = held.current;
        if (h?.el.isConnected) {
          h.top = h.el.getBoundingClientRect().top - el.getBoundingClientRect().top;
          h.off = h.top + el.scrollTop;
        }
        // a width change can deliver its scroll before the resize observer: hold the reading row first
        holdReading();
        const was = pinned.current;
        // only the person scrolling up lets go of the bottom: a reflow (the side panel opening narrows the column)
        // also fires scroll, with the bottom moved away but the position not moved up
        if (el.scrollHeight - el.scrollTop - el.clientHeight < 40) pinned.current = true;
        else if (el.scrollTop < lastTop.current) pinned.current = false;
        lastTop.current = el.scrollTop;
        if (was !== pinned.current) nav.letGo(!pinned.current);
        if (historyReady) rememberScroll(scrollKey, el, pinned.current);
        markReading();
        nav.measure();
      }}
    >
      {/* what the bot is doing while the live line is out of view; it stacks above the pinned own message (nowline.css) */}
      <NowLine chatKey={bot.name} scroller={ref} onJump={nav.jump} rows={items} />
      <PinnedOwn nav={nav} />
      {!chat?.loaded && items.length === 0 && <div className="day">{t("tl.loading")}</div>}
      {chat?.openError && (
        <div className="day note" data-testid="chat-error">
          {t("tl.unreachable", { bot: bot.display_name, error: chat.openError })}
        </div>
      )}
      {connectionNotice && bot.status === "offline" && (
        <div className="day note rs-note" data-testid="chat-offline">
          <span>{t("tl.offline", { bot: bot.display_name })}</span> <RestartAction bot={bot} start testId="chat-start" />
          <RestartLine bot={bot} testId="chat-restart-line" />
        </div>
      )}
      {/* A Hermes installed from the setup screen has no model yet: the first chat screen says where to pick one,
          never a terminal command. */}
      {chat?.loaded && !chat.openError && !(chat.model || bot.model) && !(connectionNotice && notReady) && (
        <div className="day note" data-testid="chat-no-model">
          {t("tl.noModel", { bot: bot.display_name })}
        </div>
      )}
      {chat?.loaded && !chat.openError && items.length === 0 &&
        (emptyHint ?? (
          // a chat with nothing in it yet: the bot's face and one line, in the middle of the empty column (as a date
          // divider at the top it left the rest of the column blank)
          <div className="chat-empty chat-hi" data-testid="chat-hello">
            {face ?? <PoseAvatar bot={bot.name} size={AV.hero} pose={bot.status === "offline" ? undefined : "hello"} />}
            <span>{t("tl.sayHi", { bot: bot.display_name })}</span>
            {onStarter && <div className="chat-starters" role="group" aria-label={t("tl.starters")} data-testid="chat-starters">
              {(["tl.start.can", "tl.start.folder", "tl.start.plan"] as const).map((key) => (
                <button key={key} type="button" onClick={() => onStarter(t(key))}>{t(key)}</button>
              ))}
            </div>}
          </div>
        ))}
      {rows(items, (it, i) => {
        // the live activity line with nothing to say yet: the typing bubble below stands in for it
        if (it.kind === "activity" && chat?.turn?.id === it.turn.id && !turnHasActivity(it.turn)) return [];
        const log = botChat && isAnswerLog(items, i);
        const previous = botChat && isAnswerLog(items, i - 1) ? items[i - 2] : items[i - 1];
        const label = log ? null : divider(previous, it);
        // the live activity line holds the face between the typing bubble and the answer, and keeps the typing
        // bubble's height until the turn ends, so neither hand-over moves it
        const liveLine = it.kind === "activity" && chat?.turn?.id === it.turn.id && (faceRow === "activity" || faceRow === "streaming");
        const liveFace = liveLine && faceRow === "activity";
        // Only an adjacent, open command card can stand in for the live waiting line.
        const awaitingApproval = botChat && liveFace && !!slots.cards && asking?.kind === "approval" &&
          !asking.plan && !!asking.command?.trim() && items[i + 1] === asking;
        const rowKind = it.kind === "progress" ? "assistant" : it.kind === "receipt" ? "approval" : it.kind;
        const rowClass = `row row-${rowKind}${liveLine ? " live-line" : ""}${log ? " after-answer" : ""}${awaitingApproval ? " awaiting-approval" : ""}`;
        const out: ReactNode[] = [];
        if (Updates && it.kind === "user") out.push(<Updates key={`updates-${it.id}`} before={it.id} />);
        if (it.id === slotId && writingRow) out.push(writingRow);
        if (it.id === slotId && !aboveLine && typingRow) out.push(typingRow);
        if (it.kind === "activity" && chat?.turn?.id !== it.turn.id && bareTurn(it.turn)) return out;
        if (label)
          out.push(
            <div key={`day-${it.id}`} className="day">
              {label}
            </div>,
          );
        if (aboveLine && it.id === liveId && typingRow) out.push(typingRow);
        out.push(
          <div key={it.id} ref={it.kind === "assistant" || it.kind === "progress" || it.kind === "activity" ? watchRow : undefined}
            className={rowClass} data-reading-id={readingId(it.id)} data-kind={it.kind} {...(it.kind === "user" ? { "data-item": it.id } : it.kind === "assistant" ? { "data-answer": it.id } : {})}>
            {liveFace && <LiveFace bot={bot.name} face={workingFace} on={!asking} />}
            {render(it, label ? undefined : items[i - 1], i, awaitingApproval)}
          </div>,
        );
        return out;
      }).concat(slotId ? [] : [writingRow, aboveLine ? null : typingRow].filter((r) => !!r))}
      {Updates && <Updates before={null} />}
      {onReplyTarget && <SelectionQuote key={bot.name} bot={bot.name} timeline={ref} />}
      <JumpPill nav={nav} />
    </div>
  );
});
