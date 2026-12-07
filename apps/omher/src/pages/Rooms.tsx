import { useCallback, useEffect, useMemo, useState } from "react";
import type { OpMap } from "../lib/protocol";
import { getStore, useStore } from "../state/store";
import { t } from "../i18n";
import { errorLine, PageHead } from "./kit";

type RoomRow = OpMap["rooms.list"]["result"]["rooms"][number];
type RoomEvent = OpMap["rooms.log"]["result"]["events"][number];

/** Hosted Multi-Bot Rooms page backed by Hermes `groups.*` RPCs (rule 87). */
export function RoomsPage() {
  const s = useStore();
  const localBots = useMemo(() => s.bots.filter((b) => !b.host), [s.bots]);
  const hostBot = localBots.find((b) => b.name === s.selectedBot) ?? localBots[0] ?? null;
  const hostName = hostBot?.name ?? null;
  const hostLabel = hostBot?.display_name ?? hostBot?.name ?? "Hermes";

  const [rooms, setRooms] = useState<RoomRow[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [events, setEvents] = useState<RoomEvent[]>([]);
  const [driverStatus, setDriverStatus] = useState<string>("idle");
  const [nameDraft, setNameDraft] = useState("");
  const [pickedMembers, setPickedMembers] = useState<string[]>([]);
  const [msgDraft, setMsgDraft] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const loadRooms = useCallback(
    async (cancelled?: () => boolean) => {
      if (!hostName) return;
      setLoading(true);
      setErr(null);
      try {
        const res = await getStore().actions.roomsList(hostName);
        if (cancelled?.()) return;
        setRooms(res.rooms);
        setSelectedId((prev) => (prev && res.rooms.some((r) => r.room_id === prev) ? prev : (res.rooms[0]?.room_id ?? null)));
      } catch (e) {
        if (!cancelled?.()) setErr(errorLine(e, hostLabel));
      } finally {
        if (!cancelled?.()) setLoading(false);
      }
    },
    [hostName, hostLabel],
  );

  const loadRoomDetail = useCallback(
    async (cancelled?: () => boolean) => {
      if (!hostName || !selectedId) return;
      try {
        const [st, lg] = await Promise.all([
          getStore().actions.roomsState(hostName, selectedId),
          getStore().actions.roomsLog(hostName, selectedId),
        ]);
        if (cancelled?.()) return;
        setDriverStatus(st.driver_status);
        setEvents(lg.events);
      } catch (e) {
        if (!cancelled?.()) setErr(errorLine(e, hostLabel));
      }
    },
    [hostName, hostLabel, selectedId],
  );

  useEffect(() => {
    let dead = false;
    setRooms([]);
    setSelectedId(null);
    setEvents([]);
    setDriverStatus("idle");
    setErr(null);
    void loadRooms(() => dead);
    return () => {
      dead = true;
    };
  }, [loadRooms]);

  useEffect(() => {
    let dead = false;
    setEvents([]);
    setDriverStatus("idle");
    void loadRoomDetail(() => dead);
    return () => {
      dead = true;
    };
  }, [loadRoomDetail]);

  const driverActive = driverStatus === "running" || driverStatus === "working";
  useEffect(() => {
    if (!hostName || !selectedId || !driverActive) return;
    let dead = false;
    const timer = window.setInterval(() => {
      void loadRoomDetail(() => dead);
    }, 2500);
    return () => {
      dead = true;
      window.clearInterval(timer);
    };
  }, [hostName, selectedId, driverActive, loadRoomDetail]);

  const canCreate = !!hostName && !!nameDraft.trim() && pickedMembers.length >= 2 && pickedMembers.length <= 6;

  const create = async () => {
    if (!hostName || !nameDraft.trim()) return;
    if (pickedMembers.length < 2 || pickedMembers.length > 6) {
      setErr(t("rooms.needMembers"));
      return;
    }
    setErr(null);
    try {
      const created = await getStore().actions.roomsCreate(hostName, nameDraft.trim(), pickedMembers);
      setNameDraft("");
      setSelectedId(created.room_id);
      await loadRooms();
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    }
  };

  const send = async () => {
    if (!hostName || !selectedId || !msgDraft.trim()) return;
    setErr(null);
    try {
      const res = await getStore().actions.roomsSend(hostName, selectedId, msgDraft.trim());
      setMsgDraft("");
      if (res.driver_started) setDriverStatus("running");
      await loadRoomDetail();
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    }
  };

  const stop = async () => {
    if (!hostName || !selectedId) return;
    try {
      await getStore().actions.roomsStop(hostName, selectedId);
      await loadRoomDetail();
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    }
  };

  const toggleMember = (botName: string) =>
    setPickedMembers((prev) =>
      prev.includes(botName) ? prev.filter((x) => x !== botName) : prev.length < 6 ? [...prev, botName] : prev,
    );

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
                disabled={!canCreate}
                onClick={() => void create()}
                data-testid="room-create-btn"
              >
                {t("rooms.create")}
              </button>
              <button type="button" className="pn-btn" disabled={loading} onClick={() => void loadRooms()}>
                {t("rooms.refresh")}
              </button>
            </div>
            {localBots.length > 0 && (
              <div className="pn-actions">
                {localBots.map((b) => (
                  <button
                    key={b.name}
                    type="button"
                    className={`pg-chip${pickedMembers.includes(b.name) ? " on" : ""}`}
                    onClick={() => toggleMember(b.name)}
                    data-testid={`room-member-${b.name}`}
                  >
                    {b.display_name}
                  </button>
                ))}
              </div>
            )}
            <div className="pn-sub">{t("rooms.needMembers")}</div>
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
