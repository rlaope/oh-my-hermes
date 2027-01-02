import { useEffect } from "react";
import { selectAsks, selectSidebarBots, useStore } from "../state/store";
import { FaceMark, plain, preview } from "../sidebar/BotRow";
import { SshMarker } from "../peers/SshMarker";
import { AV, Avatar } from "../ui";
import { shortTime } from "../app/time";
import { t } from "../i18n";
import { threadKey } from "../threads/types";
import { ConnectionLine } from "./Connection";
import { askLine } from "./NeedsList";
import { unreadOf } from "./reports";
import { openChat, openRoom } from "./PhoneApp";

/** Every bot of the computer's list: what it last said, whether it works, waits or has something unread. Rooms under it. */
export function BotList() {
  const s = useStore();
  const bots = selectSidebarBots(s);
  const asks = selectAsks(s);
  const { conn, botsRead, loadRooms } = s;
  useEffect(() => {
    if (conn === "open" && botsRead) void loadRooms(undefined, { quiet: true });
  }, [conn, botsRead, loadRooms]);
  const rooms = s.rooms.filter((r) => !r.disbanded && r.origin !== "elsewhere");
  return (
    <>
      <ConnectionLine />
      {s.computerGone && <p className="ph-empty" role="status" data-testid="phone-computer-gone">{t("home.computerGone", { name: s.computerGone })}</p>}
      {botsRead && !bots.length && <p className="ph-empty" data-testid="phone-no-bots">{t("phone.noBots")}</p>}
      <ul className="ph-list" data-testid="phone-bots">
        {bots.map((b) => {
          const chat = s.chats[b.name];
          const said = preview(b, chat);
          const threads = s.threads[b.name] ?? [];
          const waiting = asks.filter((a) => a.bot === b.name || threads.some((r) => a.bot === threadKey(b.name, r.thread)));
          const waits = waiting.length;
          // the bridge connects a bot of this computer when its chat opens: it is not out of reach, only not started
          const opens = b.status === "offline" && !b.host;
          const working = !!chat?.turn || threads.some((r) => r.running);
          const unread = unreadOf(s, b.name);
          const state = [
            waits ? (waits === 1 ? t("needs.one") : t("needs.many", { n: waits })) : "",
            working ? t("phone.working") : "",
            unread ? t("thread.unread", { n: unread }) : "",
          ].filter(Boolean);
          return (
            <li key={b.name}>
              <button type="button" className="ph-row" onClick={() => openChat(b.name)} data-testid={`phone-bot-${b.name}`}>
                <span className="ph-face">
                  <Avatar bot={b.name} size={AV.lg} />
                  <FaceMark unread={waits ? 0 : unread} typing={working} />
                  {waits > 0 && <span className="ph-wait" aria-hidden="true" />}
                </span>
                <span className="ph-main">
                  <span className="ph-l1">
                    <span className="ph-name">{b.display_name}</span>
                    {b.host && <SshMarker bot={b} testId="phone-ssh" />}
                    {!said.live && said.ts !== null && <span className="ph-time">{shortTime(said.ts)}</span>}
                  </span>
                  <span className={`ph-l2${waits ? " needs" : ""}`}>{waits ? askLine(waiting[0].item) : opens ? t("phone.connectsOnOpen") : plain(said.text)}</span>
                </span>
                {state.length > 0 && <span className="sr">{state.join(", ")}</span>}
              </button>
            </li>
          );
        })}
      </ul>
      {rooms.length > 0 && (
        <section aria-labelledby="ph-rooms">
          <h2 className="ph-h" id="ph-rooms">{t("nav.rooms")}</h2>
          <ul className="ph-list" data-testid="phone-rooms">
            {rooms.map((r) => (
              <li key={r.room_id}>
                <button type="button" className="ph-row" onClick={() => openRoom(r.room_id)} data-testid={`phone-room-${r.room_id}`}>
                  <span className="ph-main">
                    <span className="ph-name">{r.name}</span>
                    <span className="ph-l2">{r.members.join(", ")}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
