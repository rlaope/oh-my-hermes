// Under a bot's main-chat answer: what its ```omher-thread``` / ```omher-thread-route``` blocks became.
// - ThreadLinkLine: "→ thread: <title>", one per thread the bot opened (or a message the person sent there); a click
//   opens the thread. It is live: the sidebar row's state mark (rowStatus + StatusGlyph: spinner while it runs, amber
//   dot when it waits on the person, check, x) and the same second line the row shows (rowPreview), in gray.
// - ThreadRouteCard: "Send this to <title>?" [Send there] [Keep here]. Nothing moves until Send there; Keep here only
//   closes the card. Once answered it collapses to one gray line. A thread not opened in this run is opened first;
//   when that open fails the card says so and Send there stays for another try.
import "./cards.css";
import { useState } from "react";
import { useStore, type ThreadLinkItem, type ThreadRouteItem } from "../../state/store";
import { t, tx } from "../../i18n";
import { koText } from "../parts/textLang";
import { StatusGlyph } from "../../threads/StatusGlyph";
import { rowPreview, rowStatus } from "../../threads/ThreadTree";
import { useNow } from "../../elsewhere/useNow";
import { threadKey } from "../../threads/types";

export function ThreadLinkLine({ item }: { item: ThreadLinkItem }) {
  const s = useStore();
  const row = (s.threads[item.bot] ?? []).find((r) => r.thread === item.thread);
  const nowMs = useNow(!!s.chats[threadKey(item.bot, item.thread)]?.turn, 10_000);
  const pv = row ? rowPreview(s, item.bot, row, nowMs) : null;
  return (
    <button
      type="button"
      className="line card-line th-link"
      data-testid="thread-link"
      data-thread={item.thread}
      onClick={() => void s.openThread(item.bot, item.thread)}
      title={t("thread.linkOpen", { title: item.title })}
    >
      <span className="line-ic" aria-hidden="true">
        →
      </span>
      <span className="line-t">
        {t("thread.link")} <span className="th-link-t">{item.title}</span>
      </span>
      {row && <StatusGlyph status={rowStatus(s, item.bot, row)} />}
      {pv && pv.kind !== "none" && (
        <span className={`th-link-sub th-sub-${pv.kind}`} data-testid="thread-link-sub">
          {pv.text}
        </span>
      )}
    </button>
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
        <span className="th-route-text" title={item.text}>
          “{item.text}”
        </span>
      </div>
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
