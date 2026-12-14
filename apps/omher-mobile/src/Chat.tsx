import { memo, useMemo, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowLeft, ArrowUp, StopIcon } from "../../omher/src/ui/icons";
import { useVoiceCall } from "../../omher/src/chat/voice/useVoiceCall";
import { useVoiceMic } from "../../omher/src/chat/voice/useVoiceMic";
import { useReadAloud } from "../../omher/src/chat/voice/ReadAloud";
import { insertTranscript } from "../../omher/src/chat/voice/voice";
import { composing } from "../../omher/src/lib/ime";
import { locale, t } from "../../omher/src/i18n";
import type { Bot, VoiceSendOptions } from "../../omher/src/lib/protocol";
import type { MessageItem } from "../../omher/src/state/store";
import { AskCard } from "./AskCard";
import { displayName, mobileStore, type Route, type ServerView } from "./model";
import { Avatar, Status, botStatus } from "./present";
import { m } from "./strings";
import { VoiceModeSheet, voiceModeProps } from "./VoiceModeSheet";

const gfm = [[remarkGfm, { singleTilde: false }]] satisfies NonNullable<Parameters<typeof ReactMarkdown>[0]["remarkPlugins"]>;
const markdown = {
  a: ({ children }: { children?: React.ReactNode }) => <span className="text-link">{children}</span>,
};

// Parse a finished reply once: a message re-renders for its byline or read-aloud control, not its text.
const MarkdownText = memo(function MarkdownText({ text }: { text: string }) {
  return <ReactMarkdown remarkPlugins={gfm} components={markdown} disallowedElements={["img"]}>{text}</ReactMarkdown>;
});

// A streamed reply re-parses its partial Markdown at most this often. The finished answer
// replaces the stream as a message at once, so the throttle never delays the final text.
const streamParseMs = 120;

function useThrottledText(text: string, wait: number) {
  const [shown, setShown] = useState(text);
  const last = useRef(0);
  useEffect(() => {
    if (text === shown) return;
    const show = () => { last.current = performance.now(); setShown(text); };
    const due = last.current + wait - performance.now();
    if (due <= 0) { show(); return; }
    const timer = setTimeout(show, due);
    return () => clearTimeout(timer);
  }, [text, shown, wait]);
  return shown;
}

function StreamText({ text }: { text: string }) {
  return <div className="bubble"><MarkdownText text={useThrottledText(text, streamParseMs)} /></div>;
}

function ReadAloud({ bot, text }: { bot: Bot; text: string }) {
  const speech = useReadAloud(bot, text);
  return <div className="read-aloud">{speech.button}{speech.note}</div>;
}

const MessageTime = memo(function MessageTime({ timestamp, language }: { timestamp: number; language: string }) {
  const date = new Date(timestamp * 1000);
  if (!Number.isFinite(date.getTime())) return null;
  const today = new Date();
  const earlier = date.toDateString() !== today.toDateString();
  const options: Intl.DateTimeFormatOptions = { hour: "numeric", minute: "2-digit" };
  if (earlier) {
    options.month = "short";
    options.day = "numeric";
    if (date.getFullYear() !== today.getFullYear()) options.year = "numeric";
  }
  return <time dateTime={date.toISOString()}>{date.toLocaleString(language, options)}</time>;
});

// Where a scrolled-up reader was: the first message at least partly inside the panel, its
// distance from the panel's top edge, and the scrollTop to fall back to if it leaves the DOM.
type Anchor = { node: Element; id: string | null; offset: number; top: number };

// The chat's children stack in one column, so their bottoms grow with the index and a binary
// search finds the first visible one in O(log n) layout reads.
function readAnchor(panel: HTMLElement, content: HTMLElement | null): Anchor | null {
  const items = content?.children;
  if (!items?.length) return null;
  const edge = panel.getBoundingClientRect().top;
  let low = 0;
  let high = items.length - 1;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (items[mid].getBoundingClientRect().bottom > edge) high = mid;
    else low = mid + 1;
  }
  const node = items[low];
  return { node, id: node.getAttribute("data-message-id"), offset: node.getBoundingClientRect().top - edge, top: panel.scrollTop };
}

// Put the anchor back at its offset after the panel or its content changed width or height.
function restoreAnchor(panel: HTMLElement, content: HTMLElement | null, anchor: Anchor): Anchor | null {
  let node: Element | null = content?.contains(anchor.node) ? anchor.node : null;
  if (!node && anchor.id) node = content?.querySelector(`[data-message-id="${CSS.escape(anchor.id)}"]`) ?? null;
  if (!node) {
    panel.scrollTop = anchor.top;
    return readAnchor(panel, content);
  }
  panel.scrollTop += node.getBoundingClientRect().top - panel.getBoundingClientRect().top - anchor.offset;
  return node === anchor.node ? anchor : { ...anchor, node };
}

// Keep completed Markdown and voice controls stable while the draft, the streaming turn, the
// bot's status or another bot's name changes: every prop is a primitive or a stable reference.
const Message = memo(function Message({ item, label, readBot, visible, language }: {
  item: MessageItem; label: string; readBot: Bot; visible: boolean; language: string;
}) {
  const fromBot = item.kind === "assistant";
  return (
    <div className={`message ${fromBot ? "received" : "sent"}`} data-testid="chat-message" data-role={item.kind} data-message-id={item.id}>
      <div className="message-byline">
        {fromBot && <Avatar name={label} />}
        <strong>{fromBot ? label : m("you")}</strong>
        {item.ts > 0 && <MessageTime timestamp={item.ts} language={language} />}
      </div>
      <div className="bubble">
        {fromBot ? <MarkdownText text={item.text} /> : <p className="user-text">{item.text}</p>}
      </div>
      {item.error && <p className="error message-error">{m("sendFailed")}</p>}
      {fromBot && visible && !item.previewOnly && <ReadAloud bot={readBot} text={item.text} />}
    </div>
  );
});

export function Chat({ view, bot, route, draft, setDraft, onBack, onReconnect, visible, active, callIndicator, onReturnToCall, onCallActive, voiceShortcut, onVoiceShortcut, shortcutNotice }: {
  view: ServerView; bot: Bot; route: Route; draft: string; setDraft: (text: string) => void;
  onBack: () => void; onReconnect: () => void; visible: boolean; active: boolean;
  callIndicator: HTMLDivElement | null; onReturnToCall: () => void; onCallActive?: (active: boolean) => void;
  voiceShortcut: boolean; onVoiceShortcut: () => void; shortcutNotice: ReactNode;
}) {
  const chat = view.turnState.chats[bot.name];
  const loading = view.status === "online" && view.opening.has(bot.name);
  const busy = view.sending.has(bot.name);
  const offline = view.status !== "online" || !chat?.loaded || !!chat.stale || !!chat.openError;
  const [actionError, setActionError] = useState<"sendFailed" | "stopFailed" | null>(null);
  const [stopping, setStopping] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const pinned = useRef(true);
  const scrollTop = useRef(0);
  const anchor = useRef<Anchor | null>(null);
  // The panel size the last pin or observer pass saw. A rotation or split-view change
  // clamps scrollTop before the observer runs; its scroll events must not release the pin.
  const size = useRef("");
  const voiceKey = mobileStore.voiceKey(route);
  const voiceBot = useMemo(() => ({ ...bot, name: voiceKey }), [bot, voiceKey]);
  // Read aloud speaks as the route's voice key and names the bot; nothing else it reads changes
  // with a status update or a rename elsewhere, and the key changes with each connection epoch.
  const label = displayName(bot);
  const voiceLabel = bot.display_name;
  const readBot = useMemo(() => ({ ...bot, name: voiceKey }), [voiceKey, voiceLabel]);
  const language = locale();

  useLayoutEffect(() => {
    const el = panel.current;
    if (!active || !el) return;
    title.current?.focus({ preventScroll: true });
    // A resize, a split-view or tablet layout change, the keyboard, a reply or a return
    // from another tab moves the reader's message; put it back where the reader left it.
    const settle = () => {
      if (!el.clientHeight) return;
      if (pinned.current) el.scrollTop = el.scrollHeight;
      else if (anchor.current) anchor.current = restoreAnchor(el, content.current, anchor.current);
      else el.scrollTop = scrollTop.current;
      scrollTop.current = el.scrollTop;
      size.current = `${el.clientWidth}x${el.clientHeight}`;
    };
    settle();
    const observer = new ResizeObserver(settle);
    observer.observe(el);
    if (content.current) observer.observe(content.current);
    return () => observer.disconnect();
  }, [active]);

  return (
    <section className="chat" aria-label={displayName(bot)} data-testid="chat-pane">
      <header className="chat-header">
        <button type="button" className="icon-button chat-back" aria-label={m("back")} data-testid="chat-back" onClick={onBack}><ArrowLeft size={22} /></button>
        <Avatar name={displayName(bot)} />
        <div className="chat-title">
          <h1 ref={title} tabIndex={-1}>{displayName(bot)}</h1>
          <span>{view.server.label}</span>
        </div>
        <Status state={botStatus(view, bot)} />
      </header>
      <div
        ref={panel} className="chat-scroll" data-testid="chat-history"
        onScroll={(event) => {
          const el = event.currentTarget;
          if (!active || !el.clientHeight) return;
          // A pin's scroll event arrives a frame later, possibly after the reply grew below it.
          // Growth never lowers scrollTop, so only an upward move releases the pin.
          if (`${el.clientWidth}x${el.clientHeight}` !== size.current) return;
          const top = el.scrollTop;
          const moved = top !== scrollTop.current;
          if (el.scrollHeight - top - el.clientHeight <= 2) pinned.current = true;
          else if (top < scrollTop.current) pinned.current = false;
          scrollTop.current = top;
          // Only the reader's own scroll moves the anchor; a restore lands on the top it recorded.
          if (pinned.current) anchor.current = null;
          else if (moved) anchor.current = readAnchor(el, content.current);
        }}
      >
        <div className="chat-content" ref={content}>
          {view.status !== "online" && <div className="banner" role="status">
            <span>{m(view.status === "connecting" ? "connecting" : "reconnectChat")}</span>
            {view.status === "offline" && <button type="button" onClick={onReconnect}>{m("reconnect")}</button>}
          </div>}
          {loading && !chat?.loaded && <p className="chat-empty muted" role="status">{m("loading")}</p>}
          {view.status === "online" && chat?.openError && <div className="banner" role="status">
            <span>{m("chatError")}</span>
            <button type="button" onClick={() => void mobileStore.open(route)}>{m("retry")}</button>
          </div>}
          {chat?.loaded && !chat.openError && !chat.items.length && !chat.turn && <p className="chat-empty muted">{m("chatEmpty")}</p>}
          {chat?.lost?.length ? <p className="banner warning">{m("paused")}</p> : null}
          {chat?.items.map((item) => {
            if (item.kind === "user" || item.kind === "assistant") return <Message key={item.id} language={language} item={item} label={label} readBot={readBot} visible={active && visible} />;
            if (item.kind === "approval" || item.kind === "clarify") return <AskCard key={item.id} item={item} route={route} view={view} />;
            if (item.kind === "progress") return <div className="chat-progress" key={item.id}>{item.text}</div>;
            return null;
          })}
          {chat?.turn && (
            <div className="message received" data-testid="chat-stream">
              <div className="message-byline"><Avatar name={displayName(bot)} /><strong>{displayName(bot)}</strong><Status state="working" /></div>
              {chat.turn.streaming.slice(chat.turn.cut ?? 0)
                ? <StreamText text={chat.turn.streaming.slice(chat.turn.cut ?? 0)} />
                : <div className="chat-progress">{chat.turn.status || m("working")}</div>}
            </div>
          )}
        </div>
      </div>
      {actionError && <p className="composer-error error" role="alert">{m(actionError)}</p>}
      {visible ? (
        <Composer key={voiceKey} bot={voiceBot} draft={draft} setDraft={setDraft} offline={offline}
          active={active} botLabel={displayName(bot)} serverLabel={view.server.label} callIndicator={callIndicator} onReturnToCall={onReturnToCall} onCallActive={onCallActive}
          busy={busy} stopping={stopping} running={!!chat?.turn} shortcut={voiceShortcut} onShortcut={onVoiceShortcut} shortcutNotice={shortcutNotice}
          onSend={async (text, opts) => {
            setActionError(null);
            try { await mobileStore.send(route, text, opts); }
            catch (error) {
              setActionError("sendFailed");
              throw error;
            }
          }}
          onStop={() => {
            if (stopping) return;
            setActionError(null);
            setStopping(true);
            void mobileStore.interrupt(route).catch(() => setActionError("stopFailed")).finally(() => setStopping(false));
          }} />
      ) : <div className="composer-placeholder" />}
    </section>
  );
}

function fitDraft(box: HTMLTextAreaElement) {
  box.style.height = "auto";
  box.style.height = `${box.scrollHeight}px`;
}

function Composer({ bot, draft, setDraft, offline, busy, running, stopping, onSend, onStop, shortcut, onShortcut, shortcutNotice,
  active, botLabel, serverLabel, callIndicator, onReturnToCall, onCallActive }: {
  bot: Bot; draft: string; setDraft: (text: string) => void; offline: boolean; busy: boolean;
  running: boolean; stopping: boolean; onSend: (text: string, opts?: VoiceSendOptions) => Promise<void>;
  onStop: () => void; shortcut: boolean; onShortcut: () => void; shortcutNotice: ReactNode;
  active: boolean; botLabel: string; serverLabel: string; callIndicator: HTMLDivElement | null; onReturnToCall: () => void; onCallActive?: (active: boolean) => void;
}) {
  const input = useRef<HTMLTextAreaElement>(null);
  const composer = useRef<HTMLFormElement>(null);
  const latestDraft = useRef(draft);
  latestDraft.current = draft;
  const mic = useVoiceMic({
    bot: active ? bot : undefined, offline,
    insert(words) {
      const box = input.current;
      const prior = latestDraft.current;
      const next = insertTranscript(prior, box?.selectionStart ?? prior.length, box?.selectionEnd ?? prior.length, words);
      setDraft(next.text);
      requestAnimationFrame(() => box?.setSelectionRange(next.caret, next.caret));
    },
    focusBox: () => input.current?.focus(),
  });
  const call = useVoiceCall({ bot, chatKey: bot.name, offline, onVoiceSend: onSend, onStop, cancelDictation: mic.cancel });
  const voiceModes = voiceModeProps(call.strip);
  const callStatus = voiceModes ? null : call.strip;

  useEffect(() => {
    onCallActive?.(call.active);
    return () => onCallActive?.(false);
  }, [call.active, onCallActive]);

  useLayoutEffect(() => {
    if (active || call.active) return;
    // Cancel pending consent or a status request that could otherwise open a call while hidden.
    call.end();
    if (call.cardOpen) call.closeCard();
  }, [active, call.active, call.cardOpen]);

  useEffect(() => {
    if (!active || !shortcut || offline) return;
    // Opening the mode selector always presents the shared consent card.
    const button = composer.current?.querySelector<HTMLButtonElement>("[data-testid=voice-call-mode]");
    button?.click();
    onShortcut();
  }, [active, shortcut, offline, onShortcut]);

  useLayoutEffect(() => {
    const box = input.current;
    if (active && box) fitDraft(box);
  }, [active, draft]);

  useLayoutEffect(() => {
    const box = input.current;
    if (!active || !box) return;
    let width = box.clientWidth;
    const observer = new ResizeObserver(() => {
      const next = box.clientWidth;
      if (next === width || !next) return;
      width = next;
      fitDraft(box);
    });
    observer.observe(box);
    return () => observer.disconnect();
  }, [active]);

  const blocked = offline || busy || running || call.active || mic.busy;
  function submit(event?: FormEvent) {
    event?.preventDefault();
    const value = latestDraft.current;
    if (blocked || !value.trim()) return;
    setDraft("");
    void onSend(value).catch((error: unknown) => {
      if (typeof error === "object" && error && "sent" in error && error.sent === false && !latestDraft.current) setDraft(value);
    });
  }

  function keyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (composing(event)) return;
    if (event.key === "Escape" && mic.busy) { event.preventDefault(); mic.cancel(); }
    if (event.key === "Escape" && call.cardOpen) { event.preventDefault(); call.closeCard(); }
    if (event.key !== "Enter" || event.shiftKey) return;
    event.preventDefault();
    if (mic.recording) mic.stop();
    else submit();
  }

  return (
    <>
      <form className="composer-wrap" onSubmit={submit} ref={composer}>
        {(mic.line || callStatus) && <div className="composer-voice">
          {mic.recording ? <div className="mobile-recording">{mic.line}<p>{m("recordingHint")}</p></div> : mic.line}
          {callStatus}
        </div>}
        <div className="composer">
          <textarea ref={input} data-testid="chat-input" aria-label={m("prompt", { bot: botLabel })}
            placeholder={m("prompt", { bot: botLabel })} value={draft}
            rows={1} enterKeyHint="send" onChange={(event) => setDraft(event.target.value)} onKeyDown={keyDown} />
          <div className="composer-actions">
            {mic.button}
            {call.button}
            {running ? (
              <button className="icon-button stop-button" type="button" aria-label={m("stop")} data-testid="chat-stop" disabled={offline || stopping} onClick={onStop}><StopIcon /></button>
            ) : (
              <button className="icon-button primary send-button" type="submit" aria-label={m("send")} data-testid="chat-send" disabled={blocked || !draft.trim()}><ArrowUp /></button>
            )}
          </div>
        </div>
      </form>
      {active && voiceModes && <VoiceModeSheet {...voiceModes} shortcutNotice={shortcutNotice} />}
      {!active && call.active && callIndicator && createPortal(
        <div className="call-indicator" data-testid="in-call-indicator">
          <div className="call-indicator-status" role="status">
            <span className="call-indicator-dot" aria-hidden="true" />
            <div><strong>{m("inCall", { bot: botLabel })}</strong><span>{serverLabel}</span></div>
          </div>
          <button type="button" data-testid="in-call-return" onClick={onReturnToCall}>{m("returnToCall")}</button>
          <button type="button" className="in-call-end" aria-label={t("voice.callEnd")} data-testid="in-call-end" onClick={call.end}>{t("voice.callEndShort")}</button>
        </div>, callIndicator,
      )}
    </>
  );
}
