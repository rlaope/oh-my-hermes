import { useCallback, useEffect, useState } from "react";
import type { Bot, OpMap } from "../lib/protocol";
import { getStore } from "../state/store";
import { t } from "../i18n";

type DisplayStatus = OpMap["display.status"]["result"];

/** Compact Bot Desktop status & preview card in the Details tab when Hermes display is active (rule 87). */
export function BotDesktopCard({ bot }: { bot: Bot }) {
  const [status, setStatus] = useState<DisplayStatus | null>(null);
  const [thumb, setThumb] = useState<string>("");

  const loadThumb = useCallback(
    async (cancelled?: () => boolean) => {
      try {
        const res = await getStore().actions.displayThumbnail(bot.name);
        if (!cancelled?.() && !res.suppressed && res.data_url) setThumb(res.data_url);
      } catch {
        /* ignore */
      }
    },
    [bot.name],
  );

  useEffect(() => {
    let dead = false;
    setStatus(null);
    setThumb("");
    if (bot.status !== "online") return () => {
      dead = true;
    };
    void (async () => {
      try {
        const st = await getStore().actions.displayStatus(bot.name);
        if (dead) return;
        setStatus(st);
        if (st.supported && st.running) void loadThumb(() => dead);
      } catch {
        if (!dead) setStatus(null);
      }
    })();
    return () => {
      dead = true;
    };
  }, [bot.name, bot.status, loadThumb]);

  if (!status) return null;

  return (
    <div className="pn-card" style={{ marginTop: 10 }} data-testid="bot-desktop-card">
      <div className="pn-head-row">
        <span className="pn-h">{t("desk.title")}</span>
        {status.supported && status.running && (
          <button type="button" className="pn-btn" onClick={() => void loadThumb()}>
            {t("desk.refresh")}
          </button>
        )}
      </div>
      <div className="pn-sub">
        {status.supported && status.running
          ? t("desk.running", { geo: status.geometry || status.display || "active" })
          : status.blocker || t("space.inboxIdle")}
      </div>
      {thumb && (
        <img
          src={thumb}
          alt={t("desk.title")}
          style={{ width: "100%", borderRadius: 6, border: "1px solid var(--line)" }}
        />
      )}
    </div>
  );
}
