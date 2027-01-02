import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { getStore, pickRoomHost, useStore } from "../state/store";
import { affectsRoom, createRoomRefresh, emptyRoomTimeline, isUserEvent, mergeRoomTimeline, readRoomDetail } from "../pages/roomLog";
import { resolveRoomBot } from "../sidebar/RoomsSection";
import { Markdown } from "../chat/parts/Markdown";
import { AV, Avatar } from "../ui";
import { getDraft, onDraftChange, roomDraftKey, setDraft } from "../app/drafts";
import { t } from "../i18n";
import { bridgeErrorText } from "../lib/bridge";
import { ConnectionLine } from "./Connection";
import { say } from "./PhoneNotice";

/** A room on a phone: read it and reply. Who sits in it, how it answers and making one are set on the computer. */
export function PhoneRoom({ id }: { id: string }) {
  const s = useStore();
  const host = useMemo(() => pickRoomHost(s.bots)?.name ?? null, [s.bots]);
  const [log, setLog] = useState(emptyRoomTimeline);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const key = roomDraftKey(id);
  // the box is the saved draft itself: words a refused send puts back show even in a room that was left and opened again
  const text = useSyncExternalStore(onDraftChange, () => getDraft(key));
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => void (here.current = false);
  }, []);
  const cursor = useRef(0);
  const list = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true); // the newest message is on the screen, or the person has just sent one
  const refresh = useMemo(
    () =>
      createRoomRefresh(async (_, current) => {
        if (!host) return;
        try {
          const read = await readRoomDetail(getStore().actions, host, id, cursor.current, current);
          if (!read || !current()) return;
          cursor.current = read.cursor;
          setLog((prev) => mergeRoomTimeline(prev, read.events));
          setError(null);
        } catch (e) {
          if (current()) setError(bridgeErrorText(e));
        }
      }),
    [host, id],
  );
  useEffect(() => refresh.cancel, [refresh]);
  const load = useCallback(() => void refresh.load(), [refresh]);
  useEffect(() => {
    if (s.conn !== "open") return;
    load();
    return getStore().actions.onBridgeEvent((ev) => {
      if (ev.event === "rooms.changed" && affectsRoom(ev, id, getStore().getState().bots)) load();
    });
  }, [s.conn, id, load]);
  useLayoutEffect(() => {
    if (atEnd.current && list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [log]);
  const send = async () => {
    const words = text.trim();
    if (!host || !words || sending) return;
    setSending(true);
    setDraft(key, "");
    let restored = false; // the store puts a refused message back itself when nothing was typed since
    const onRestore = () => void (restored = true);
    try {
      const res = await s.roomsSend(host, id, words, { onRestore });
      if (!res.accepted) throw new Error(t("botmsg.notSent"));
      atEnd.current = true;
      setError(null);
      load();
    } catch (e) {
      const since = getDraft(key); // typed while it went out
      if (!restored) setDraft(key, since ? `${words}\n${since}` : words);
      if (here.current) setError(bridgeErrorText(e));
      else say("botmsg.notSent"); // the person left the room: its own error line is gone
    } finally {
      setSending(false);
    }
  };
  const room = s.rooms.find((r) => r.room_id === id);
  return (
    <>
      <header className="ph-top back">
        <h1>{room?.name ?? t("nav.rooms")}</h1>
      </header>
      <ConnectionLine />
      <div
        className="ph-scroll ph-room"
        data-testid="phone-room"
        role="log"
        aria-label={room?.name}
        ref={list}
        onScroll={({ currentTarget: e }) => {
          atEnd.current = e.scrollHeight - e.scrollTop - e.clientHeight < 80;
        }}
      >
        {log.items.map((ev) => {
          const mine = isUserEvent(ev);
          return (
            <article key={ev.event_id || ev.seq} className={mine ? "me" : undefined}>
              {!mine && (
                <span className="ph-said">
                  <Avatar bot={resolveRoomBot(ev.profile || ev.sender, s.bots)} size={AV.sm} />
                  {ev.sender}
                </span>
              )}
              <div className="ph-bubble md">{mine ? ev.text : <Markdown text={ev.text} allowImages={false} />}</div>
            </article>
          );
        })}
      </div>
      {error && <p className="ph-err" role="alert">{t("page.failed", { error })}</p>}
      <form
        className="ph-reply"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <textarea rows={1} value={text} placeholder={t("rooms.sendPh")} aria-label={t("rooms.sendPh")} onChange={(e) => setDraft(key, e.target.value)} data-testid="phone-room-input" />
        <button type="submit" className="ph-b on" disabled={!text.trim() || sending || s.conn !== "open"} data-testid="phone-room-send">
          {t("rooms.send")}
        </button>
      </form>
    </>
  );
}
