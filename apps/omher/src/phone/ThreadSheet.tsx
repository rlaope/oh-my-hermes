import { useEffect, useRef } from "react";
import type { Bot } from "../lib/protocol";
import { useStore } from "../state/store";
import { rowPreview, rowStatus } from "../threads/ThreadTree";
import { StatusGlyph } from "../threads/StatusGlyph";
import { threadKey } from "../threads/types";
import { shortTime } from "../app/time";
import { CloseIcon } from "../ui";
import { t } from "../i18n";
import { closeThreads } from "./nav";
import { openChat } from "./PhoneApp";

/** A bot's threads over its chat: the main chat first, then each thread, then a new one. */
export function ThreadSheet({ bot }: { bot: Bot }) {
  const s = useStore();
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  const rows = s.threads[bot.name] ?? [];
  return (
    <dialog
      ref={ref}
      className="ph-sheet"
      aria-labelledby="ph-sheet-t"
      data-testid="phone-thread-sheet"
      onCancel={(e) => {
        e.preventDefault();
        closeThreads();
      }}
      onClick={(e) => e.target === ref.current && closeThreads()}
    >
      <div className="ph-sheet-b">
        <header>
          <h2 id="ph-sheet-t">{t("phone.threads")}</h2>
          <button type="button" className="ph-b" aria-label={t("page.close")} onClick={closeThreads} data-testid="phone-threads-close">
            <CloseIcon />
          </button>
        </header>
        <ul className="ph-list">
          <li>
            <button type="button" className="ph-row slim" aria-current={!s.ui.thread || undefined} onClick={() => openChat(bot.name)} data-testid="phone-thread-main">
              <span className="ph-main"><span className="ph-name">{t("phone.mainChat")}</span></span>
            </button>
          </li>
          {rows.map((r) => {
            const said = rowPreview(s, bot.name, r, Date.now());
            const unread = s.unread[threadKey(bot.name, r.thread)] ?? 0;
            return (
              <li key={r.thread}>
                <button type="button" className="ph-row slim" aria-current={s.ui.thread === r.thread || undefined} onClick={() => openChat(bot.name, r.thread)} data-testid={`phone-thread-${r.thread}`}>
                  <StatusGlyph status={rowStatus(s, bot.name, r)} />
                  <span className="ph-main">
                    <span className="ph-l1">
                      <span className="ph-name">{r.title || t("thread.untitled")}</span>
                      <span className="ph-time">{shortTime(said.ts)}</span>
                    </span>
                    {said.text && <span className={`ph-l2${said.kind === "ask" ? " needs" : ""}`}>{said.text}</span>}
                  </span>
                  {unread > 0 && <span className="ph-n" aria-label={t("thread.unread", { n: unread })}>{unread > 9 ? "9+" : unread}</span>}
                </button>
              </li>
            );
          })}
        </ul>
        {bot.status !== "offline" && (
          <button
            type="button"
            className="ph-b wide"
            onClick={() => {
              closeThreads();
              void s.newThread(bot.name);
            }}
            data-testid="phone-thread-new"
          >
            {t("space.newThread")}
          </button>
        )}
      </div>
    </dialog>
  );
}
