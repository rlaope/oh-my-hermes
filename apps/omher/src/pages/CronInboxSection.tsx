import { useCallback, useEffect, useState } from "react";
import type { Bot, OpMap } from "../lib/protocol";
import { getStore } from "../state/store";
import { t } from "../i18n";

type InboxItem = OpMap["inbox.list"]["result"]["items"][number];

/** Cron Inbox section embedded inside Automations: lists delivered runs via `inbox.list` and marks read (rule 87). */
export function CronInboxSection({ bot }: { bot: Bot | undefined }) {
  const botName = bot?.name ?? null;
  const botOnline = bot?.status === "online";
  const [items, setItems] = useState<InboxItem[]>([]);
  const [unread, setUnread] = useState(0);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(
    async (cancelled?: () => boolean) => {
      if (!botName || !botOnline) {
        if (!cancelled?.()) {
          setItems([]);
          setUnread(0);
          setLoaded(false);
        }
        return;
      }
      try {
        const res = await getStore().actions.inboxList(botName, 25);
        if (cancelled?.()) return;
        setItems(res.items);
        setUnread(res.unread_count);
        setLoaded(true);
      } catch {
        /* older gateway without inbox.list: stay quietly hidden */
        if (!cancelled?.()) {
          setItems([]);
          setUnread(0);
          setLoaded(false);
        }
      }
    },
    [botName, botOnline],
  );

  useEffect(() => {
    let dead = false;
    setItems([]);
    setUnread(0);
    setLoaded(false);
    void load(() => dead);
    return () => {
      dead = true;
    };
  }, [load]);

  const markRead = async (sessionId: string) => {
    if (!botName) return;
    try {
      await getStore().actions.inboxRead(botName, sessionId, true);
      await load();
    } catch {
      /* ignore transient error */
    }
  };

  if (!loaded) return null;

  return (
    <section className="pn-card" style={{ marginTop: 12 }} data-testid="cron-inbox-section">
      <div className="pn-head-row">
        <span className="pn-h">
          {t("inbox.title")} {unread > 0 ? `· ${t("inbox.unread", { n: unread })}` : ""}
        </span>
        <button type="button" className="pn-btn" onClick={() => void load()}>
          {t("rooms.refresh")}
        </button>
      </div>
      {items.length === 0 ? (
        <div className="pn-sub">{t("inbox.empty")}</div>
      ) : (
        <ul className="pn-list">
          {items.map((it) => (
            <li key={it.session_id} className="pn-note" data-testid={`inbox-item-${it.session_id}`}>
              <div className="pn-head-row">
                <strong>
                  {it.unread ? "● " : ""}
                  {it.job_name}
                </strong>
                <div className="pg-btns">
                  {it.job_id && (
                    <button
                      type="button"
                      className="pn-btn"
                      data-testid={`inbox-inspect-${it.session_id}`}
                      onClick={() =>
                        getStore().actions.openAutomations(`${botName}:${it.job_id}`, botName, {
                          openProof: true,
                          proofApprox: false,
                        })
                      }
                    >
                      {t("inbox.inspectRun")}
                    </button>
                  )}
                  {it.unread && (
                    <button type="button" className="pn-btn" onClick={() => void markRead(it.session_id)}>
                      {t("inbox.markRead")}
                    </button>
                  )}
                </div>
              </div>
              {it.preview && <div className="pn-sub">{it.preview}</div>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
