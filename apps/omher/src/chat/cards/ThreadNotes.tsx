// Under a bot's main-chat answer: what its ```omher-thread``` / ```omher-thread-route``` blocks became.
// - ThreadLinkLine: "→ thread: <title>", one per thread the bot opened (or a message the person sent there); a click
//   opens the thread. It is live: the sidebar row's state mark (rowStatus + StatusGlyph: spinner while it runs, amber
//   dot when it waits on the person, check, x) and the same second line the row shows (rowPreview), in gray.
//   Reply opens a small box under the link for a plain-text message to that same thread; Escape closes it and keeps
//   the text, an unconnected listed thread opens first, and the status line reports only what the send observed.
// - ThreadRouteCard: "Send this to <title>?" [Send there] [Keep here], with the message's words and files, which go
//   together. Nothing moves until Send there; Keep here only closes the card. Once answered it collapses to one gray line. A thread not opened in this run is opened first;
//   when that open fails the card says so and Send there stays for another try.
import "./cards.css";
import { useEffect, useRef, useState } from "react";
import { useStore, type Chat, type ThreadLinkItem, type ThreadRouteItem } from "../../state/store";
import { t, tx } from "../../i18n";
import { composing, holdImeEnter } from "../../lib/ime";
import { koText } from "../parts/textLang";
import { StatusGlyph } from "../../threads/StatusGlyph";
import { rowPreview, rowStatus } from "../../threads/ThreadTree";
import { useNow } from "../../elsewhere/useNow";
import { threadKey } from "../../threads/types";
import { SentFiles } from "../parts/Attach";
import { Markdown } from "../parts/Markdown";
import { Spinner } from "../../ui";

/** Latest assistant answer text in a thread's loaded chat, or null when none has arrived yet. */
function latestThreadAnswer(chat: Chat | undefined): string | null {
  const items = chat?.items ?? [];
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const it = items[i];
    if (it && it.kind === "assistant" && it.text.trim()) return it.text.trim();
  }
  return null;
}

export function ThreadLinkLine({ item }: { item: ThreadLinkItem }) {
  const s = useStore();
  const key = threadKey(item.bot, item.thread);
  const tChat = s.chats[key];
  const row = (s.threads[item.bot] ?? []).find((r) => r.thread === item.thread);
  const status = row ? rowStatus(s, item.bot, row) : null;
  const nowMs = useNow(!!tChat?.turn, 10_000);
  const pv = row ? rowPreview(s, item.bot, row, nowMs) : null;
  const answer = latestThreadAnswer(tChat);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [replyOpen, setReplyOpen] = useState(false);
  const [replyText, setReplyText] = useState("");
  const [replyBusy, setReplyBusy] = useState(false);
  const [replyError, setReplyError] = useState<string | null>(null);
  const [replyNotice, setReplyNotice] = useState<"sent" | "queued" | null>(null);
  const replyBusyRef = useRef(false);
  const wasReplyOpen = useRef(false);
  const replyInputRef = useRef<HTMLInputElement>(null);
  const replyBtnRef = useRef<HTMLButtonElement>(null);
  const replyId = `thread-reply-${item.id}`;
  const inputId = `${replyId}-input`;
  const canPreview =
    status !== "running" &&
    status !== "needs_you" &&
    (answer !== null || (!!row && (status === "done" || status === "failed" || (row.message_count ?? 0) > 1)));

  const togglePreview = async () => {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    if (!tChat?.loaded || tChat.openError) {
      setLoading(true);
      try {
        await s.peekThread(item.bot, item.thread);
      } finally {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    // Wait until the controls are enabled again. Leave focus alone if the person moved elsewhere during the send.
    if (replyBusy) return;
    const lostFocus = document.activeElement === document.body;
    if (replyOpen && (!wasReplyOpen.current || lostFocus)) replyInputRef.current?.focus();
    if (!replyOpen && wasReplyOpen.current && lostFocus) replyBtnRef.current?.focus();
    wasReplyOpen.current = replyOpen;
  }, [replyOpen, replyBusy]);

  const submitReply = async () => {
    const text = replyText.trim();
    if (!text || replyBusyRef.current || !row) return;
    replyBusyRef.current = true;
    setReplyBusy(true);
    setReplyError(null);
    try {
      const opened = !tChat?.loaded || tChat.openError ? await s.peekThread(item.bot, item.thread) : ({ ok: true } as const);
      if (opened && !opened.ok) {
        setReplyError(t("thread.replyOpenFailed", { error: opened.error || t("thread.replyNoConfirm") }));
        return;
      }
      const r = await s.threadSend(item.bot, item.thread, text);
      if (r?.status === "sent" || r?.status === "queued" || r?.status === "ran") {
        setReplyText("");
        setReplyOpen(false);
        setReplyNotice(r.status === "ran" ? null : r.status);
      } else {
        const error = r?.error || t("thread.replyNoConfirm");
        setReplyError(r?.status === "open-failed" ? t("thread.replyOpenFailed", { error }) : t("card.notSent", { error }));
      }
    } catch (e) {
      setReplyError(t("card.notSent", { error: e instanceof Error ? e.message : String(e) }));
    } finally {
      replyBusyRef.current = false;
      setReplyBusy(false);
    }
  };

  return (
    <div className="th-link-w">
      <div className="th-link-card">
        <button
          type="button"
          className="line card-line th-link"
          data-testid="thread-link"
          data-thread={item.thread}
          onClick={() => void s.openThread(item.bot, item.thread)}
          title={t("thread.linkOpen", { title: item.title })}
        >
          <span className="th-link-head">
            <span className="line-ic" aria-hidden="true">
              →
            </span>
            <span className="line-t">
              {t("thread.link")} <span className="th-link-t">{item.title}</span>
            </span>
            {status && <StatusGlyph status={status} />}
          </span>
          {pv && pv.kind !== "none" && !open && (
            <span className={`th-link-sub th-sub-${pv.kind}`} data-testid="thread-link-sub">
              {pv.text}
            </span>
          )}
        </button>
        {(!!row || canPreview || open) && (
          <div className="th-link-acts">
            {row && (
              <button
                ref={replyBtnRef}
                type="button"
                className={`th-link-pv${replyOpen ? " open" : ""}`}
                aria-expanded={replyOpen}
                aria-controls={replyId}
                disabled={replyBusy}
                onClick={() => {
                  if (replyOpen) {
                    setReplyOpen(false);
                    return;
                  }
                  setReplyNotice(null);
                  setReplyError(null);
                  setReplyOpen(true);
                }}
                data-testid="thread-link-reply-btn"
              >
                {t("thread.replyAction")}
              </button>
            )}
            {(canPreview || open) && (
              <button
                type="button"
                className={`th-link-pv${open ? " open" : ""}`}
                aria-expanded={open}
                aria-label={open ? t("thread.previewHide") : t("thread.previewShow")}
                title={open ? t("thread.previewHide") : t("thread.previewShow")}
                onClick={() => void togglePreview()}
                data-testid="thread-link-preview-btn"
              >
                {open ? t("thread.previewHide") : t("thread.previewShow")}
              </button>
            )}
          </div>
        )}
      </div>
      {replyNotice && !replyOpen && (
        <div className="th-reply-status" role="status" data-testid="thread-link-reply-status">
          {replyNotice === "sent"
            ? t("thread.routeSent", { title: item.title })
            : t("thread.replyQueued", { title: item.title })}
        </div>
      )}
      {replyOpen && row && (
        <form
          className="th-reply"
          id={replyId}
          data-testid="thread-link-reply"
          onSubmit={(e) => {
            e.preventDefault();
            void submitReply();
          }}
          onKeyDown={(e) => {
            holdImeEnter(e);
            if (e.key === "Escape") {
              e.stopPropagation();
              if (composing(e)) return;
              e.preventDefault();
              setReplyOpen(false);
            }
          }}
        >
          <label className="th-reply-to" htmlFor={inputId}>
            {tx("thread.replyTo", { title: <span lang={koText(item.title)}>{item.title}</span> })}
          </label>
          <div className="th-reply-row">
            <input
              ref={replyInputRef}
              id={inputId}
              className="card-in th-reply-in"
              type="text"
              value={replyText}
              onChange={(e) => setReplyText(e.target.value)}
              placeholder={t("thread.replyPlaceholder")}
              disabled={replyBusy}
              autoComplete="off"
              data-testid="thread-link-reply-input"
            />
            <button
              type="submit"
              className="card-btn primary th-reply-send"
              disabled={replyBusy || !replyText.trim()}
              data-testid="thread-link-reply-send"
            >
              {t("thread.replySend")}
            </button>
          </div>
          {replyError && (
            <div className="card-err th-reply-err" role="alert" data-testid="thread-link-reply-error">
              {replyError}
            </div>
          )}
        </form>
      )}
      {open && (
        <div className="th-link-drawer" data-testid="thread-link-preview">
          {loading && !answer ? (
            <div className="th-link-empty">
              <Spinner size={12} label={t("thread.previewLoading")} />
              <span>{t("thread.previewLoading")}</span>
            </div>
          ) : answer ? (
            <div className="th-link-body md">
              <Markdown text={answer} />
            </div>
          ) : tChat?.openError ? (
            <div className="th-link-empty" role="alert">
              {tChat.openError}
            </div>
          ) : (
            <div className="th-link-empty">{t("thread.previewEmpty")}</div>
          )}
          <div className="th-link-foot">
            <button
              type="button"
              className="th-link-full"
              onClick={() => void s.openThread(item.bot, item.thread)}
              data-testid="thread-link-open-full"
            >
              {t("thread.previewOpen")} →
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function ThreadRouteCard({ item }: { item: ThreadRouteItem }) {
  const s = useStore();
  const [busy, setBusy] = useState(false);
  if (item.done) {
    return (
      <div className="line card-line" data-testid="thread-route-done">
        <span className="line-ic">{item.done === "sent" ? "→" : "·"}</span>
        <span className="line-t">{item.done === "sent" ? t("thread.routeSent", { title: item.title }) : t("thread.routeKept")}</span>
      </div>
    );
  }
  const answer = async (choice: "send" | "keep") => {
    if (busy) return;
    setBusy(true);
    await s.answerRoute(item.bot, item.id, choice);
    setBusy(false);
  };
  return (
    <div className="card th-route" role="group" aria-label={t("thread.routeAsk", { title: item.title })} data-testid="thread-route" data-thread={item.thread}>
      <div className="card-title">{tx("thread.routeAsk", { title: <span lang={koText(item.title)}>{item.title}</span> })}</div>
      <div className="th-route-q" data-testid="thread-route-quote">
        <span className="th-route-l">{t("thread.routeYours")}</span>
        {item.text && (
          <span className="th-route-text" title={item.text}>
            “{item.text}”
          </span>
        )}
      </div>
      {item.files && <SentFiles files={item.files} chatKey={item.bot} />}
      <div className="card-acts">
        <button type="button" className="card-btn primary" disabled={busy} onClick={() => void answer("send")} data-testid="thread-route-send">
          {t("thread.routeSend")}
        </button>
        <button type="button" className="card-btn soft" disabled={busy} onClick={() => void answer("keep")} data-testid="thread-route-keep">
          {t("thread.routeKeep")}
        </button>
        {item.openError ? (
          <span className="card-err" data-testid="thread-route-open-failed">
            {t("thread.routeOpenFailed", { error: item.openError })}
          </span>
        ) : (
          item.error && <span className="card-err">{t("card.notSent", { error: item.error })}</span>
        )}
      </div>
    </div>
  );
}
