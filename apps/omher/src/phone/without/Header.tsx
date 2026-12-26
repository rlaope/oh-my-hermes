// In place of the bot chat's header: the desktop's opens the side panel, a phone's shows who this is and the threads.
import type { Bot } from "../../lib/protocol";
import { SshMarker } from "../../peers/SshMarker";
import { useStore } from "../../state/store";
import { Avatar } from "../../ui";
import { t } from "../../i18n";
import { openThreads } from "../nav";

export function Header({ bot }: { bot: Bot }) {
  const n = useStore().threads[bot.name]?.length ?? 0;
  return (
    <header className="head" data-testid="header">
      <div className="who-btn" data-testid="who">
        <Avatar bot={bot.name} size={26} />
        <h1 className="head-title">{bot.display_name}</h1>
      </div>
      {bot.host && <SshMarker bot={bot} full testId="head-ssh" />}
      <div className="head-right">
        <button type="button" className="ph-b" onClick={openThreads} aria-haspopup="dialog" data-testid="phone-threads">
          {t("phone.threads")}
          {n > 0 && <span className="ph-n">{n}</span>}
        </button>
      </div>
    </header>
  );
}
