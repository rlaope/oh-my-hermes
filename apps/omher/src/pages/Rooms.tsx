import { useCallback, useEffect, useState } from "react";
import type { OpMap } from "../lib/protocol";
import { getStore, useStore } from "../state/store";
import { t } from "../i18n";
import { PageHead } from "./kit";

type RoomRow = OpMap["rooms.list"]["result"]["rooms"][number];
type RoomEvent = OpMap["rooms.log"]["result"]["events"][number];

/** Hosted Multi-Bot Rooms page backed by Hermes `groups.*` RPCs (rule 87). */
export function RoomsPage() {
  const s = useStore();
  const hostBot = s.bots.find((b) => b.name === s.selectedBot) ?? s.bots[0] ?? null;
  const [rooms, setRooms] = useState<RoomRow[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [events, setEvents] = useState<RoomEvent[]>([]);
  const [driverStatus, setDriverStatus] = useState<string>("idle");
  const [nameDraft, setNameDraft] = useState("");
  const [pickedMembers, setPickedMembers] = useState<string[]>([]);
  const [msgDraft, setMsgDraft] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const loadRooms = useCallback(async () => {
    if (!hostBot) return;
    setLoading(true);
    setErr(null);
    try {
      const res = await getStore().actions.roomsList(hostBot.name);
      setRooms(res.rooms);
      if (!selectedId && res.rooms[0]) setSelectedId(res.rooms[0].room_id);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [hostBot, selectedId]);

  const loadRoomDetail = useCallback(async () => {
    if (!hostBot || !selectedId) return;
    try {
      const [st, lg] = await Promise.all([
        getStore().actions.roomsState(hostBot.name, selectedId),
        getStore().actions.roomsLog(hostBot.name, selectedId),
      ]);
      setDriverStatus(st.driver_status);
      setEvents(lg.events);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, [hostBot, selectedId]);

  useEffect(() => {
    void loadRooms();
  }, [loadRooms]);

  useEffect(() => {
    void loadRoomDetail();
  }, [loadRoomDetail]);

  const create = async () => {
    if (!hostBot || !nameDraft.trim()) return;
    const members = pickedMembers.length > 0 ? pickedMembers : [hostBot.name];
    setErr(null);
    try {
      const created = await getStore().actions.roomsCreate(hostBot.name, nameDraft.trim(), members);
      setNameDraft("");
      setSelectedId(created.room_id);
      await loadRooms();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  const send = async () => {
    if (!hostBot || !selectedId || !msgDraft.trim()) return;
    setErr(null);
    try {
      await getStore().actions.roomsSend(hostBot.name, selectedId, msgDraft.trim());
      setMsgDraft("");
      await loadRoomDetail();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  const stop = async () => {
    if (!hostBot || !selectedId) return;
    try {
      await getStore().actions.roomsStop(hostBot.name, selectedId);
      await loadRoomDetail();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  const toggleMember = (botName: string) =>
    setPickedMembers((prev) => (prev.includes(botName) ? prev.filter((x) => x !== botName) : [...prev, botName]));

  const selectedRoom = rooms.find((r) => r.room_id === selectedId) ?? null;

  return (
    <div className="pg" data-testid="rooms-page">
      <PageHead title={t("rooms.title")} sub={t("rooms.sub")} />
      <div className="pg-body">
        <div className="pg-scroll">
          {err && (
            <p className="pg-err" role="alert">
              {err}
            </p>
          )}
          <div className="pn-card">
            <div className="pn-steer-row">
              <input
                type="text"
                className="pn-input"
                value={nameDraft}
                onChange={(e) => setNameDraft(e.target.value)}
                placeholder={t("rooms.namePh")}
                data-testid="room-name-input"
              />
              <button
                type="button"
                className="pn-btn"
                disabled={!hostBot || !nameDraft.trim()}
                onClick={() => void create()}
                data-testid="room-create-btn"
              >
                {t("rooms.create")}
              </button>
              <button type="button" className="pn-btn" disabled={loading} onClick={() => void loadRooms()}>
                {t("rooms.refresh")}
              </button>
            </div>
            {s.bots.length > 0 && (
              <div className="pn-actions">
                {s.bots.map((b) => (
                  <button
                    key={b.name}
                    type="button"
                    className={`pg-chip${pickedMembers.includes(b.name) ? " on" : ""}`}
                    onClick={() => toggleMember(b.name)}
                  >
                    {b.display_name}
                  </button>
                ))}
              </div>
            )}
          </div>

          {rooms.length === 0 ? (
            <div className="pg-empty">{t("rooms.empty")}</div>
          ) : (
            <div className="pn-actions" style={{ marginTop: 10 }}>
              {rooms.map((r) => (
                <button
                  key={r.room_id}
                  type="button"
                  className={`pg-chip${r.room_id === selectedId ? " on" : ""}`}
                  onClick={() => setSelectedId(r.room_id)}
                  data-testid={`room-chip-${r.room_id}`}
                >
                  {r.name}
                </button>
              ))}
            </div>
          )}

          {selectedRoom && (
            <div className="pn-card" style={{ marginTop: 10 }} data-testid="room-detail">
              <div className="pn-head-row">
                <div>
                  <div className="pn-card-title">{selectedRoom.name}</div>
                  <div className="pn-sub">
                    {t("rooms.members", { list: selectedRoom.members.join(", ") || "-" })} · {driverStatus}
                  </div>
                </div>
                <div className="pn-actions">
                  <button type="button" className="pn-btn" onClick={() => void loadRoomDetail()}>
                    {t("rooms.refresh")}
                  </button>
                  <button type="button" className="pn-btn pn-btn-danger" onClick={() => void stop()}>
                    {t("rooms.stop")}
                  </button>
                </div>
              </div>
              <ul className="pn-list">
                {events.map((ev) => (
                  <li key={ev.seq} className="pn-note">
                    <strong>{ev.sender}</strong>: {ev.text || `[${ev.kind}]`}
                  </li>
                ))}
              </ul>
              <div className="pn-steer-row">
                <input
                  type="text"
                  className="pn-input"
                  value={msgDraft}
                  onChange={(e) => setMsgDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void send();
                  }}
                  placeholder={t("rooms.sendPh")}
                  data-testid="room-msg-input"
                />
                <button
                  type="button"
                  className="pn-btn"
                  disabled={!msgDraft.trim()}
                  onClick={() => void send()}
                  data-testid="room-send-btn"
                >
                  {t("rooms.send")}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
