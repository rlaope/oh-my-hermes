import { useCallback, useEffect, useState } from "react";
import type { Bot, OpMap } from "../../lib/protocol";
import { getStore, useStore } from "../../state/store";
import { t } from "../../i18n";

type ContextSnap = OpMap["session.context"]["result"];

/** Header session controls: live context/prompt-cache badge + popover for /btw, /compress, /reload-mcp, and branch. */
export function SessionToolsBar({ bot, session }: { bot: Bot; session?: string }) {
  const s = useStore();
  const [ctx, setCtx] = useState<ContextSnap | null>(null);
  const [open, setOpen] = useState(false);
  const [btwOpen, setBtwOpen] = useState(false);
  const [btwText, setBtwText] = useState("");
  const [busy, setBusy] = useState(false);
  const [statusLine, setStatusLine] = useState<string | null>(null);

  const loadCtx = useCallback(async () => {
    if (bot.status !== "online" || s.conn !== "open") return;
    try {
      const res = await getStore().actions.sessionContext(bot.name, session);
      setCtx(res);
    } catch {
      /* gateway may be older than v0.23.6; keep badge hidden cleanly */
    }
  }, [bot.name, bot.status, s.conn, session]);

  useEffect(() => {
    setCtx(null);
    setOpen(false);
    setBtwOpen(false);
    setStatusLine(null);
    void loadCtx();
  }, [loadCtx]);

  const runAction = async (fn: () => Promise<string>) => {
    setBusy(true);
    setStatusLine(null);
    try {
      setStatusLine(await fn());
      void loadCtx();
    } catch (e) {
      setStatusLine(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const sendBtw = async () => {
    const text = btwText.trim();
    if (!text) return;
    await runAction(async () => {
      const res = await getStore().actions.chatBtw(bot.name, text, session);
      setBtwText("");
      return t("ctx.btwSent", { id: (res.task_id || "ok").slice(0, 8) });
    });
  };

  if (bot.status !== "online") return null;

  const pct = ctx ? Math.round(ctx.context_percent) : null;
  const cachePct = ctx?.prompt_cache ? Math.round(ctx.prompt_cache.hit_rate * 100) : null;

  return (
    <div className="sess-tools" data-testid="session-tools">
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
        {cachePct !== null && cachePct > 0 && <span className="sess-cache-tag">{t("ctx.cacheHit", { pct: cachePct })}</span>}
      </button>

      {open && (
        <div className="sess-popover" role="dialog" aria-label={t("ctx.title")} data-testid="session-tools-popover">
          <div className="sess-pop-head">{t("ctx.title")}</div>
          {ctx && ctx.context_max > 0 && (
            <div className="sess-pop-meta">
              {t("ctx.used", { used: ctx.context_used.toLocaleString(), max: ctx.context_max.toLocaleString() })}
            </div>
          )}
          {ctx && ctx.categories.length > 0 && (
            <div className="sess-cats">
              {ctx.categories.slice(0, 5).map((c) => (
                <div key={c.name} className="sess-cat-row">
                  <span>{c.name}</span>
                  <span>{c.tokens.toLocaleString()}</span>
                </div>
              ))}
            </div>
          )}
          <div className="sess-pop-actions">
            <button type="button" className="pn-btn" onClick={() => setBtwOpen((v) => !v)} data-testid="sess-btw-toggle">
              {t("ctx.btw")}
            </button>
            <button
              type="button"
              className="pn-btn"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  const res = await getStore().actions.chatCompress(bot.name, session);
                  return res.output || t("ctx.done");
                })
              }
              data-testid="sess-compress-btn"
            >
              {t("ctx.compress")}
            </button>
            <button
              type="button"
              className="pn-btn"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  const res = await getStore().actions.mcpReload(bot.name, session);
                  return res.output || t("ctx.done");
                })
              }
              data-testid="sess-reload-mcp-btn"
            >
              {t("ctx.reloadMcp")}
            </button>
            <button
              type="button"
              className="pn-btn"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  const res = await getStore().actions.chatBranch(bot.name, { session });
                  return t("ctx.branched", { title: res.title || res.session_id });
                })
              }
              data-testid="sess-branch-btn"
            >
              {t("ctx.branch")}
            </button>
          </div>
          {btwOpen && (
            <div className="sess-btw-box" data-testid="sess-btw-drawer">
              <input
                type="text"
                className="pn-input"
                value={btwText}
                onChange={(e) => setBtwText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void sendBtw();
                }}
                placeholder={t("ctx.btwPh")}
                data-testid="sess-btw-input"
              />
              <button
                type="button"
                className="pn-btn"
                disabled={busy || !btwText.trim()}
                onClick={() => void sendBtw()}
                data-testid="sess-btw-send"
              >
                {t("ctx.btwSend")}
              </button>
            </div>
          )}
          {statusLine && (
            <div className="pn-note" role="status" data-testid="sess-tools-status">
              {statusLine}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
