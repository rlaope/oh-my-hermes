import { useCallback, useEffect, useRef, useState } from "react";
import type { Bot, OpMap } from "../../lib/protocol";
import { bridgeErrorText } from "../../lib/bridge";
import { composing } from "../../lib/ime";
import { usePromptDrafts } from "../../state/promptDrafts";
import { folderKey, getStore, useStore } from "../../state/store";
import { t, type Key } from "../../i18n";

type ContextSnap = OpMap["session.context"]["result"];

function formatTtl(seconds: number | null): string {
  if (seconds === null || seconds <= 0) return "cold";
  if (seconds < 60) return `${seconds}s`;
  const mins = Math.round(seconds / 60);
  if (mins < 60) return `${mins}m`;
  return `${Math.round(mins / 60)}h`;
}

function sessionAction(testId: string, label: Key, disabled: boolean, onClick: () => void) {
  return (
    <button
      type="button"
      className="pn-btn"
      disabled={disabled}
      onClick={onClick}
      data-testid={testId}
    >
      {t(label)}
    </button>
  );
}

/** Session controls: live context/prompt-cache breakdown + /btw (with live answer), /compress, /reload-mcp, and branch. */
export function SessionToolsBar({ bot, session, inline = false }: { bot: Bot; session?: string; inline?: boolean }) {
  const s = useStore();
  const chatKey = session ? folderKey(bot.name, session) : bot.name;
  const chat = s.chats[chatKey];
  const chatLoaded = !!chat?.loaded;
  const chatRunning = !!chat?.turn;
  const resetSeq = chat?.resetSeq ?? 0;
  const btwAnswer = chat?.btw;
  const rootRef = useRef<HTMLDivElement>(null);
  const [ctx, setCtx] = useState<ContextSnap | null>(null);
  const [open, setOpen] = useState(inline);
  const [btwOpen, setBtwOpen] = useState(false);
  const btw = usePromptDrafts(bot.name, session);
  const [acting, setBusy] = useState(false);
  const busy = acting || btw.sending("btw");
  const [confirmReset, setConfirmReset] = useState(false);
  const [statusLine, setStatusLine] = useState<string | null>(null);

  const loadCtx = useCallback(
    async (cancelled?: () => boolean) => {
      if (bot.status !== "online" || s.conn !== "open") return;
      try {
        const res = await getStore().actions.sessionContext(bot.name, session);
        if (!cancelled?.()) setCtx(res);
      } catch {
        /* gateway may be older than v0.23.6; keep context breakdown hidden cleanly */
      }
    },
    [bot.name, bot.status, s.conn, session, chatLoaded],
  );

  useEffect(() => {
    let dead = false;
    setCtx(null);
    setOpen(inline);
    setBtwOpen(false);
    setConfirmReset(false);
    setStatusLine(null);
    void loadCtx(() => dead);
    return () => {
      dead = true;
    };
  }, [loadCtx, inline]);

  useEffect(() => {
    if (resetSeq === 0) return;
    let dead = false;
    setConfirmReset(false);
    void loadCtx(() => dead);
    return () => {
      dead = true;
    };
  }, [resetSeq, loadCtx]);

  useEffect(() => {
    if (!open) setConfirmReset(false);
  }, [open]);

  useEffect(() => {
    if (inline || !open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    const onDown = (e: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [inline, open]);

  const runAction = async (fn: () => Promise<string>, opts?: { skipReload?: boolean }) => {
    setBusy(true);
    setStatusLine(null);
    try {
      setStatusLine(await fn());
      if (!opts?.skipReload) void loadCtx();
    } catch (e) {
      setStatusLine(bridgeErrorText(e));
    } finally {
      setBusy(false);
    }
  };

  const sendBtw = async () => {
    if (busy) return;
    await btw.submit(
      "btw",
      async (text) => {
        const res = await getStore().actions.chatBtw(bot.name, text, session);
        void loadCtx(() => !btw.shown());
        return { sent: true, note: t("ctx.btwSent", { id: (res.task_id || "ok").slice(0, 8) }) };
      },
      setStatusLine,
    );
  };

  if (bot.status !== "online") return null;

  const effectiveUsed = ctx ? (ctx.context_used > 0 ? ctx.context_used : ctx.estimated_total) : 0;
  const pct = ctx && ctx.context_max > 0
    ? ctx.context_percent > 0
      ? Math.round(ctx.context_percent)
      : effectiveUsed > 0
        ? Math.max(1, Math.round((effectiveUsed / ctx.context_max) * 100))
        : 0
    : null;
  const ctxBadge =
    pct !== null
      ? t("ctx.badge", { pct })
      : effectiveUsed > 0
        ? t("skills.tokens", { n: effectiveUsed.toLocaleString() })
        : null;
  const cacheLabel =
    ctx?.prompt_cache && ctx.prompt_cache.confidence !== "unknown" && !ctx.prompt_cache.warming_off
      ? t("ctx.cacheWarm", {
          tier: ctx.prompt_cache.tier || ctx.prompt_cache.confidence,
          ttl: formatTtl(ctx.prompt_cache.ttl_seconds),
        })
      : null;

  const panelBody = (
    <>
      <div className="sess-pop-head">
        <span>{t("ctx.title")}</span>
        {ctxBadge && <span className="pn-badge">{ctxBadge}</span>}
      </div>
      {pct !== null && (
        <div className="sess-bar" aria-hidden="true">
          <div className="sess-bar-fill" style={{ width: `${Math.max(2, Math.min(100, pct))}%` }} />
        </div>
      )}
      {((ctx && ctx.context_max > 0) || cacheLabel) && (
        <div className="sess-pop-meta">
          <span>
            {ctx && ctx.context_max > 0
              ? t("ctx.used", { used: effectiveUsed.toLocaleString(), max: ctx.context_max.toLocaleString() })
              : ""}
          </span>
          {cacheLabel && <span className="sess-cache-tag">{cacheLabel}</span>}
        </div>
      )}
      {ctx && ctx.categories.length > 0 && (
        <div className="sess-cats">
          {ctx.categories.slice(0, 5).map((c) => (
            <div key={c.name} className="sess-cat-row">
              <span>{c.name}</span>
              <span>
                {c.tokens.toLocaleString()} ({Math.round(c.percent)}%)
              </span>
            </div>
          ))}
        </div>
      )}
      <div className="sess-pop-actions">
        <button type="button" className="pn-btn" onClick={() => setBtwOpen((v) => !v)} data-testid="sess-btw-toggle">
          {t("ctx.btw")}
        </button>
        {sessionAction("sess-compress-btn", "ctx.compress", busy, () =>
          void runAction(async () => {
            const res = await getStore().actions.chatCompress(bot.name, session);
            return res.output || t("ctx.done");
          }),
        )}
        {sessionAction("sess-branch-btn", "ctx.branch", busy, () =>
          void runAction(async () => {
            const res = await getStore().actions.chatBranch(bot.name, { session });
            return t("ctx.branched", { title: res.title || res.session_id });
          }),
        )}
        {confirmReset ? (
          <>
            {sessionAction("sess-reset-confirm", "ctx.resetConfirm", busy || chatRunning, () => {
              setConfirmReset(false);
              void runAction(
                async () => {
                  await getStore().actions.chatReset(bot.name, session);
                  return t("ctx.resetDone");
                },
                { skipReload: true },
              );
            })}
            {sessionAction("sess-reset-cancel", "ctx.resetCancel", busy, () => setConfirmReset(false))}
          </>
        ) : (
          sessionAction("sess-reset-btn", "ctx.reset", busy || chatRunning, () => setConfirmReset(true))
        )}
      </div>
      {btwOpen && (
        <div
          className="sess-btw-box"
          onKeyDown={(e) => {
            // a held Enter presses the focused button again and again
            if (e.key === "Enter" && e.repeat) e.preventDefault();
          }}
          data-testid="sess-btw-drawer"
        >
          <input
            type="text"
            className="pn-input"
            value={btw.text("btw")}
            onChange={(e) => btw.edit("btw", e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.repeat && !composing(e)) void sendBtw();
            }}
            placeholder={t("ctx.btwPh")}
            data-testid="sess-btw-input"
          />
          {sessionAction("sess-btw-send", "ctx.btwSend", busy || !btw.text("btw").trim(), () => void sendBtw())}
        </div>
      )}
      {btwAnswer && (btwAnswer.text || btwAnswer.error) && (
        <div className="pn-note" role="status" data-testid="sess-btw-answer">
          {btwAnswer.question && <div className="pn-sub">{btwAnswer.question}</div>}
          <div>{btwAnswer.error || btwAnswer.text}</div>
        </div>
      )}
      {statusLine && (
        <div className="pn-note" role="status" data-testid="sess-tools-status">
          {statusLine}
        </div>
      )}
    </>
  );

  if (inline) {
    return (
      <div className="pn-card" data-testid="session-tools">
        {panelBody}
      </div>
    );
  }

  return (
    <div ref={rootRef} className="sess-tools" data-testid="session-tools">
      <button
        type="button"
        className="sess-ctx-pill"
        onClick={() => {
          setOpen((v) => !v);
          if (!open) void loadCtx();
        }}
        aria-expanded={open}
        title={t("ctx.title")}
        data-testid="session-ctx-btn"
      >
        <span>{pct !== null ? t("ctx.badge", { pct }) : t("ctx.btw")}</span>
        {cacheLabel && <span className="sess-cache-tag">{cacheLabel}</span>}
      </button>

      {open && (
        <div className="sess-popover" role="dialog" aria-label={t("ctx.title")} data-testid="session-tools-popover">
          {panelBody}
        </div>
      )}
    </div>
  );
}
