import { useCallback, useEffect, useState } from "react";
import type { Bot, OpMap } from "../lib/protocol";
import { getStore } from "../state/store";
import { t } from "../i18n";

type DisplayStatus = OpMap["display.status"]["result"];

/** Compact Bot Desktop status & preview card in the Details tab when Hermes display is active (rule 87). */
export function BotDesktopCard({ bot }: { bot: Bot }) {
  const [status, setStatus] = useState<DisplayStatus | null>(null);
  const [thumb, setThumb] = useState<string>("");

  const load = useCallback(async () => {
    if (bot.status !== "online") return;
    try {
      const st = await getStore().actions.displayStatus(bot.name);
      setStatus(st);
    } catch {
      setStatus(null);
    }
  }, [bot.name, bot.status]);

  useEffect(() => {
    setStatus(null);
    setThumb("");
    void load();
  }, [load]);

  const loadThumb = async () => {
    try {
      const res = await getStore().actions.displayThumbnail(bot.name);
      if (!res.suppressed && res.data_url) setThumb(res.data_url);
    } catch {
      /* ignore */
    }
  };

  if (!status || !status.supported || !status.running) return null;

  return (
    <div className="pn-card" style={{ marginTop: 10 }} data-testid="bot-desktop-card">
      <div className="pn-head-row">
        <span className="pn-h">{t("desk.title")}</span>
        <button type="button" className="pn-btn" onClick={() => void loadThumb()}>
          {t("desk.refresh")}
        </button>
      </div>
      <div className="pn-sub">{t("desk.running", { geo: status.geometry || status.display || "active" })}</div>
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
