import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { OpMap } from "../lib/protocol";
import { composing } from "../lib/ime";
import { getStore, selectSidebarBots, useStore } from "../state/store";
import { t } from "../i18n";
import { Avatar, PlusIcon } from "../ui";
import { PageBack } from "../app/PageBack";
import { Markdown } from "../chat/parts/Markdown";
import { resolveRoomBot } from "../sidebar/RoomsSection";
import { errorLine } from "./kit";

type RoomEvent = OpMap["rooms.log"]["result"]["events"][number];

const INTERNAL_EVENT_KINDS = new Set([
  "room.activity",
  "room.routed",
  "room.continued",
  "room.assignment",
  "turn.settled",
  "turn.deferred",
]);

function isUserEvent(ev: RoomEvent): boolean {
  return ev.kind === "message.user" || ev.sender === "user" || ev.profile === "user";
}

function isBotMessage(ev: RoomEvent): boolean {
  return ev.kind === "message.member" || (!isUserEvent(ev) && !INTERNAL_EVENT_KINDS.has(ev.kind) && !!ev.text.trim());
}

/** Single-pane hosted Multi-Bot Rooms workspace backed by Hermes `groups.*` RPCs (rule 87).
 *  Room switching lives in the main left sidebar (`RoomsSection`), eliminating double sidebars. */
export function RoomsPage() {
  const s = useStore();
  const localBots = useMemo(() => s.bots.filter((b) => !b.host), [s.bots]);
  const sidebarNames = useMemo(() => new Set(selectSidebarBots(s).map((b) => b.name)), [s]);
  const hostBot =
    localBots.find((b) => b.name === s.selectedBot && b.status === "online") ??
    localBots.find((b) => b.status === "online") ??
    localBots[0] ??
    null;
  const hostName = hostBot?.name ?? null;
  const hostLabel = hostBot?.display_name ?? hostBot?.name ?? "Hermes";

  const rooms = s.rooms;
  const seatable = s.roomsSeatable;
  const selectedId = s.ui.roomId;
  const creating = s.ui.roomsCreating;

  const [showAllBots, setShowAllBots] = useState(false);
  const [events, setEvents] = useState<RoomEvent[]>([]);
  const [driverStatus, setDriverStatus] = useState<string>("idle");
  const [nameDraft, setNameDraft] = useState("");
  const [pickedMembers, setPickedMembers] = useState<string[]>([]);
  const [msgDraft, setMsgDraft] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [creatingBusy, setCreatingBusy] = useState(false);
  const [sending, setSending] = useState(false);
  const logEndRef = useRef<HTMLDivElement>(null);

  // Generation + active-target refs prevent stale detail/send/stop responses from overwriting a newly selected room.
  const detailSeqRef = useRef(0);
  const activeRef = useRef<{ host: string | null; roomId: string | null }>({ host: hostName, roomId: selectedId });
  activeRef.current = { host: hostName, roomId: selectedId };

  // Prefer bots the gateway reports as seatable; fall back to local bots when capabilities aren't reported.
  const eligibleBots = useMemo(() => {
    const seatSet = seatable && seatable.length > 0 ? new Set(seatable) : null;
    const base = seatSet ? localBots.filter((b) => seatSet.has(b.name)) : localBots;
    return [...base].sort((a, b) => {
      const ar = sidebarNames.has(a.name) ? 0 : 1;
      const br = sidebarNames.has(b.name) ? 0 : 1;
      if (ar !== br) return ar - br;
      const ao = a.status === "online" ? 0 : 1;
      const bo = b.status === "online" ? 0 : 1;
      if (ao !== bo) return ao - bo;
      return a.display_name.localeCompare(b.display_name);
    });
  }, [localBots, seatable, sidebarNames]);

  const primaryBots = useMemo(() => {
    const roster = eligibleBots.filter((b) => sidebarNames.has(b.name));
    if (roster.length >= 2) return roster;
    return eligibleBots.slice(0, 6);
  }, [eligibleBots, sidebarNames]);

  const extraBotsCount = Math.max(0, eligibleBots.length - primaryBots.length);
  const shownPickerBots = showAllBots ? eligibleBots : primaryBots;

  const refreshRooms = useCallback(async () => {
    if (!hostName) return;
    setLoading(true);
    setErr(null);
    try {
      await getStore().actions.loadRooms(hostName, { quiet: false });
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    } finally {
      setLoading(false);
    }
  }, [hostName, hostLabel]);

  const loadRoomDetail = useCallback(
    async (opts?: { showBusy?: boolean }) => {
      const targetHost = hostName;
      const targetRoom = selectedId;
      if (!targetHost || !targetRoom) return;
      const seq = ++detailSeqRef.current;
      if (opts?.showBusy) setLoading(true);
      try {
        const [st, lg] = await Promise.all([
          getStore().actions.roomsState(targetHost, targetRoom),
          getStore().actions.roomsLog(targetHost, targetRoom),
        ]);
        if (seq !== detailSeqRef.current) return;
        if (activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) return;
        setDriverStatus(st.driver_status);
        setEvents(lg.events);
      } catch (e) {
        if (seq !== detailSeqRef.current) return;
        if (activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) return;
        setErr(errorLine(e, hostLabel));
      } finally {
        if (opts?.showBusy && seq === detailSeqRef.current) setLoading(false);
      }
    },
    [hostName, hostLabel, selectedId],
  );

  useEffect(() => {
    void refreshRooms();
  }, [refreshRooms]);

  useEffect(() => {
    detailSeqRef.current += 1;
    setEvents([]);
    setDriverStatus("idle");
    setErr(null);
    setLoading(false);
    if (!creating && selectedId) {
      void loadRoomDetail();
    }
    return () => {
      detailSeqRef.current += 1;
    };
  }, [loadRoomDetail, creating, selectedId]);

  const driverAlive = driverStatus === "running" || driverStatus === "working" || driverStatus === "blocked";
  const botThinking = driverStatus === "working";
  useEffect(() => {
    if (!hostName || !selectedId || creating || !driverAlive) return;
    const timer = window.setInterval(() => {
      void loadRoomDetail();
    }, 2000);
    return () => {
      window.clearInterval(timer);
    };
  }, [hostName, selectedId, creating, driverAlive, loadRoomDetail]);

  const visibleEvents = useMemo(
    () => events.filter((ev) => isUserEvent(ev) || isBotMessage(ev)),
    [events],
  );

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [visibleEvents.length, botThinking]);

  const canCreate = !creatingBusy && !!hostName && !!nameDraft.trim() && pickedMembers.length >= 2 && pickedMembers.length <= 6;

  const create = async () => {
    if (creatingBusy || !hostName || !nameDraft.trim()) return;
    if (pickedMembers.length < 2 || pickedMembers.length > 6) {
      setErr(t("rooms.needMembers"));
      return;
    }
    setCreatingBusy(true);
    setErr(null);
    try {
      const created = await getStore().actions.roomsCreate(hostName, nameDraft.trim(), pickedMembers);
      setNameDraft("");
      setPickedMembers([]);
      await getStore().actions.loadRooms(hostName, { quiet: true });
      if (getStore().getState().ui.view === "rooms") {
        s.openRooms(created.room_id, { create: false });
      }
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    } finally {
      setCreatingBusy(false);
    }
  };

  const send = async () => {
    const targetHost = hostName;
    const targetRoom = selectedId;
    const body = msgDraft.trim();
    if (!targetHost || !targetRoom || !body || sending) return;
    setSending(true);
    setErr(null);
    try {
      const res = await getStore().actions.roomsSend(targetHost, targetRoom, body);
      if (activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) return;
      setMsgDraft("");
      if (res.driver_started) setDriverStatus("working");
      await loadRoomDetail();
    } catch (e) {
      if (activeRef.current.host === targetHost && activeRef.current.roomId === targetRoom) {
        setErr(errorLine(e, hostLabel));
      }
    } finally {
      setSending(false);
    }
  };

  const stop = async () => {
    const targetHost = hostName;
    const targetRoom = selectedId;
    if (!targetHost || !targetRoom) return;
    try {
      await getStore().actions.roomsStop(targetHost, targetRoom);
      if (activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) return;
      await loadRoomDetail();
    } catch (e) {
      if (activeRef.current.host === targetHost && activeRef.current.roomId === targetRoom) {
        setErr(errorLine(e, hostLabel));
      }
    }
  };

  const toggleMember = (botName: string) =>
    setPickedMembers((prev) =>
      prev.includes(botName) ? prev.filter((x) => x !== botName) : prev.length < 6 ? [...prev, botName] : prev,
    );

  const selectedRoom = rooms.find((r) => r.room_id === selectedId) ?? null;
  const waitingColdLoad = !s.roomsLoaded && !creating && (!!selectedId || loading);
  const showCreate = !waitingColdLoad && (creating || !selectedRoom);

  return (
    <div className="pg rm-page" data-testid="rooms-page">
      <header className="rm-top">
        <div className="rm-top-who">
          <PageBack />
          {showCreate || !selectedRoom ? (
            <div className="rm-top-meta">
              <div className="rm-chat-title">{t("rooms.title")}</div>
              <div className="rm-chat-sub">{t("rooms.sub")}</div>
            </div>
          ) : (
            <>
              <div className="rm-row-avatars">
                {selectedRoom.members.slice(0, 4).map((m) => (
                  <Avatar key={m} bot={resolveRoomBot(m, localBots)} size={24} />
                ))}
              </div>
              <div className="rm-top-meta">
                <div className="rm-chat-title">{selectedRoom.name}</div>
                <div className="rm-chat-sub">
                  {t("rooms.members", { list: selectedRoom.members.join(" · ") || "-" })}
                </div>
              </div>
            </>
          )}
        </div>
        <div className="rm-chat-ctrl">
          {!showCreate && selectedRoom && (
            <>
              <span className={`rm-status${driverAlive ? " live" : ""}${driverStatus === "blocked" ? " blocked" : ""}`}>
                <i aria-hidden="true" />
                {driverStatus}
              </span>
              {driverAlive && (
                <button type="button" className="pg-btn danger" onClick={() => void stop()}>
                  {t("rooms.stop")}
                </button>
              )}
            </>
          )}
          <button
            type="button"
            className="pg-btn"
            disabled={loading}
            onClick={() => void (showCreate || !selectedRoom ? refreshRooms() : loadRoomDetail({ showBusy: true }))}
          >
            {t("rooms.refresh")}
          </button>
          <button
            type="button"
            className={`pg-btn${showCreate ? " on" : ""}`}
            onClick={() => {
              if (showCreate && selectedRoom) {
                s.openRooms(selectedRoom.room_id, { create: false });
              } else {
                s.openRooms(undefined, { create: true });
              }
            }}
            data-testid="room-new-toggle"
          >
            <PlusIcon size={12} />
            {t("rooms.create")}
          </button>
        </div>
      </header>

      <section className="rm-main">
        {err && (
          <div className="pn-err rm-err" role="alert">
            {err}
          </div>
        )}

        {waitingColdLoad ? (
          <div className="rm-timeline-empty">{t("rooms.title")}…</div>
        ) : showCreate ? (
          <div className="rm-create-wrap">
            <div className="rm-create-card">
              <div className="rm-create-title">{t("rooms.create")}</div>
              <div className="rm-create-sub">{t("rooms.needMembers")}</div>
              <input
                type="text"
                className="rm-name-input"
                value={nameDraft}
                onChange={(e) => setNameDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !composing(e) && canCreate) void create();
                }}
                placeholder={t("rooms.namePh")}
                aria-label={t("rooms.namePh")}
                data-testid="room-name-input"
              />
              <div className="rm-bot-grid" role="group" aria-label={t("rooms.needMembers")}>
                {shownPickerBots.map((b) => {
                  const picked = pickedMembers.includes(b.name);
                  return (
                    <button
                      key={b.name}
                      type="button"
                      className={`rm-bot-pill${picked ? " on" : ""}`}
                      aria-pressed={picked}
                      onClick={() => toggleMember(b.name)}
                      data-testid={`room-member-${b.name}`}
                    >
                      <Avatar bot={b.name} size={20} />
                      <span className="rm-bot-pill-name">{b.display_name}</span>
                      <span className={`rm-dot${b.status === "online" ? " live" : ""}`} aria-hidden="true" />
                    </button>
                  );
                })}
                {extraBotsCount > 0 && (
                  <button
                    type="button"
                    className="rm-bot-more"
                    onClick={() => setShowAllBots((v) => !v)}
                    data-testid="room-members-more"
                  >
                    {showAllBots ? "−" : `+${extraBotsCount}`}
                  </button>
                )}
              </div>
              <div className="rm-create-foot">
                <span className="rm-count">{pickedMembers.length} / 6</span>
                <div className="rm-head-actions">
                  {selectedRoom && (
                    <button
                      type="button"
                      className="pg-btn"
                      onClick={() => s.openRooms(selectedRoom.room_id, { create: false })}
                    >
                      {t("page.cancel")}
                    </button>
                  )}
                  <button
                    type="button"
                    className="rm-primary-btn"
                    disabled={!canCreate}
                    onClick={() => void create()}
                    data-testid="room-create-btn"
                  >
                    {t("rooms.create")}
                  </button>
                </div>
              </div>
            </div>
          </div>
        ) : (
          <div className="rm-chat" data-testid="room-detail">
            <div className="rm-timeline" data-testid="room-timeline">
              <div className="rm-timeline-in">
                {visibleEvents.length === 0 ? (
                  <div className="rm-timeline-empty">{t("rooms.sendPh")}</div>
                ) : (
                  visibleEvents.map((ev) => {
                    const user = isUserEvent(ev);
                    const botKey = resolveRoomBot(ev.profile || ev.sender, localBots);
                    return (
                      <div key={ev.seq} className={`rm-msg${user ? " u" : " b"}`} data-testid={`room-msg-${ev.seq}`}>
                        {!user && <Avatar bot={botKey} size={26} />}
                        <div className="rm-bubble-wrap">
                          {!user && <div className="rm-sender">{ev.sender}</div>}
                          <div className={`rm-bubble${user ? "" : " md"}`}>
                            {user ? ev.text : <Markdown text={ev.text} allowImages={false} />}
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}
                {botThinking && (
                  <div className="rm-typing" data-testid="room-typing">
                    <span className="rm-typing-dots" aria-hidden="true">
                      <i />
                      <i />
                      <i />
                    </span>
                    <span>{driverStatus}…</span>
                  </div>
                )}
                <div ref={logEndRef} />
              </div>
            </div>

            <div className="rm-composer">
              <div className="rm-composer-in">
                <input
                  type="text"
                  className="rm-composer-input"
                  value={msgDraft}
                  onChange={(e) => setMsgDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey && !composing(e)) {
                      e.preventDefault();
                      void send();
                    }
                  }}
                  placeholder={t("rooms.sendPh")}
                  aria-label={t("rooms.sendPh")}
                  data-testid="room-msg-input"
                />
                <button
                  type="button"
                  className="rm-send-btn"
                  disabled={sending || !msgDraft.trim()}
                  onClick={() => void send()}
                  data-testid="room-send-btn"
                >
                  {t("rooms.send")}
                </button>
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
