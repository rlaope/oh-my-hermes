import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getStore, pickRoomHost, useStore } from "../state/store";
import { affectsRoom, createRoomRefresh, emptyRoomTimeline, isUserEvent, mergeRoomTimeline, readRoomDetail } from "../pages/roomLog";
import { resolveRoomBot } from "../sidebar/RoomsSection";
import { Markdown } from "../chat/parts/Markdown";
import { Avatar } from "../ui";
import { getDraft, roomDraftKey, setDraft } from "../app/drafts";
import { t } from "../i18n";

/** A room on a phone: read it and reply. Who sits in it, how it answers and making one are set on the computer. */
export function PhoneRoom({ id }: { id: string }) {
  const s = useStore();
  const host = useMemo(() => pickRoomHost(s.bots)?.name ?? null, [s.bots]);
  const [log, setLog] = useState(emptyRoomTimeline);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const key = roomDraftKey(id);
  const [text, setText] = useState(() => getDraft(key));
  const cursor = useRef(0);
  const end = useRef<HTMLDivElement>(null);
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
          if (current()) setError(e instanceof Error ? e.message : String(e));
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
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [log]);
  const change = (v: string) => {
    setText(v);
    setDraft(key, v);
  };
  const send = async () => {
    const words = text.trim();
    if (!host || !words || sending) return;
    setSending(true);
    try {
      await s.roomsSend(host, id, words);
      change("");
      setError(null);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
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
      <div className="ph-scroll ph-room" data-testid="phone-room" role="log" aria-label={room?.name}>
        {log.items.map((ev) => {
          const mine = isUserEvent(ev);
          return (
            <article key={ev.event_id || ev.seq} className={mine ? "me" : undefined}>
              {!mine && (
                <span className="ph-said">
                  <Avatar bot={resolveRoomBot(ev.profile || ev.sender, s.bots)} size={18} />
                  {ev.sender}
                </span>
              )}
              <div className="ph-bubble md">{mine ? ev.text : <Markdown text={ev.text} allowImages={false} />}</div>
            </article>
          );
        })}
        <div ref={end} />
      </div>
      {error && <p className="ph-err" role="alert">{t("page.failed", { error })}</p>}
      <form
        className="ph-reply"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <textarea rows={1} value={text} placeholder={t("rooms.sendPh")} aria-label={t("rooms.sendPh")} onChange={(e) => change(e.target.value)} data-testid="phone-room-input" />
        <button type="submit" className="ph-b on" disabled={!text.trim() || sending || s.conn !== "open"} data-testid="phone-room-send">
          {t("rooms.send")}
        </button>
      </form>
    </>
  );
}
