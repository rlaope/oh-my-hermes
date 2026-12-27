// In place of the desktop's account sign-in: the phone says the bot cannot answer yet and where that is fixed.
import { useEffect } from "react";
import { useBotReady, getReady } from "../../chat/connect/ready";
import type { Bot } from "../../lib/protocol";
import { useStore } from "../../state/store";
import { t } from "../../i18n";

export function ConnectBlock({ bot }: { bot: Bot }) {
  const { status, stale } = useBotReady(bot.name);
  const conn = useStore().conn;
  useEffect(() => {
    if (conn === "open" && bot.status !== "offline") void getReady().ensure(bot.name);
  }, [conn, bot.name, bot.status, stale]);
  if (status !== "not" || bot.status === "offline") return null;
  return <p className="ph-line" role="status" data-testid="phone-connect">{t("phone.connectBot", { name: bot.display_name })}</p>;
}
