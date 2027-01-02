// In place of the bot chat's header: the desktop's opens the side panel, a phone's shows who this is and the threads.
import type { Bot } from "../../lib/protocol";
import { SshMarker } from "../../peers/SshMarker";
import { useStore } from "../../state/store";
import { AV, Avatar } from "../../ui";
import { t } from "../../i18n";
import { openThreads } from "../nav";
import { threadsUnread } from "../reports";

export function Header({ bot }: { bot: Bot }) {
  const s = useStore();
  const n = s.threads[bot.name]?.length ?? 0;
  const unread = threadsUnread(s, bot.name);
  return (
    <header className="head" data-testid="header">
      <div className="who-btn" data-testid="who">
        <Avatar bot={bot.name} size={AV.md} />
        <h1 className="head-title">{bot.display_name}</h1>
      </div>
      {bot.host && <SshMarker bot={bot} full testId="head-ssh" />}
      <div className="head-right">
        <button type="button" className="ph-b" onClick={openThreads} aria-haspopup="dialog" data-testid="phone-threads">
          {t("phone.threads")}
          {n > 0 && ` ${n}`}
          {unread > 0 && (
            <span className="ph-n" role="img" aria-label={t("thread.unread", { n: unread })}>
              {unread > 9 ? "9+" : unread}
            </span>
          )}
        </button>
      </div>
    </header>
  );
}
