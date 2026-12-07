import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { OpMap } from "../lib/protocol";
import { getStore, selectSidebarBots, useStore } from "../state/store";
import { t } from "../i18n";
import { Avatar, PlusIcon } from "../ui";
import { Markdown } from "../chat/parts/Markdown";
import { errorLine, PageHead } from "./kit";

type RoomRow = OpMap["rooms.list"]["result"]["rooms"][number];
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

/** Hosted Multi-Bot Rooms workspace backed by Hermes `groups.*` RPCs (rule 87). */
export function RoomsPage() {
  const s = useStore();
  const localBots = useMemo(() => s.bots.filter((b) => !b.host), [s.bots]);
  const sidebarNames = useMemo(() => new Set(selectSidebarBots(s).map((b) => b.name)), [s]);
  const hostBot = localBots.find((b) => b.name === s.selectedBot) ?? localBots[0] ?? null;
  const hostName = hostBot?.name ?? null;
  const hostLabel = hostBot?.display_name ?? hostBot?.name ?? "Hermes";

  const [rooms, setRooms] = useState<RoomRow[]>([]);
  const [seatable, setSeatable] = useState<string[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [showAllBots, setShowAllBots] = useState(false);
  const [events, setEvents] = useState<RoomEvent[]>([]);
  const [driverStatus, setDriverStatus] = useState<string>("idle");
  const [nameDraft, setNameDraft] = useState("");
  const [pickedMembers, setPickedMembers] = useState<string[]>([]);
  const [msgDraft, setMsgDraft] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [sending, setSending] = useState(false);
  const logEndRef = useRef<HTMLDivElement>(null);

  const botByName = useMemo(() => new Map(localBots.map((b) => [b.name, b])), [localBots]);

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

  const loadRooms = useCallback(
    async (cancelled?: () => boolean) => {
      if (!hostName) return;
      setLoading(true);
      setErr(null);
      try {
        const res = await getStore().actions.roomsList(hostName);
        if (cancelled?.()) return;
        const activeRooms = res.rooms.filter((r) => !r.disbanded);
        setRooms(activeRooms);
        if (Array.isArray(res.seatable)) setSeatable(res.seatable);
        setSelectedId((prev) => {
          if (prev && activeRooms.some((r) => r.room_id === prev)) return prev;
          return activeRooms[0]?.room_id ?? null;
        });
        if (activeRooms.length === 0) setCreating(true);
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
    }, 2000);
    return () => {
      dead = true;
      window.clearInterval(timer);
    };
  }, [hostName, selectedId, driverActive, loadRoomDetail]);

  const visibleEvents = useMemo(
    () => events.filter((ev) => isUserEvent(ev) || isBotMessage(ev)),
    [events],
  );

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [visibleEvents.length, driverActive]);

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
      setPickedMembers([]);
      setCreating(false);
      setSelectedId(created.room_id);
      await loadRooms();
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    }
  };

  const send = async () => {
    if (!hostName || !selectedId || !msgDraft.trim() || sending) return;
    setSending(true);
    setErr(null);
    try {
      const res = await getStore().actions.roomsSend(hostName, selectedId, msgDraft.trim());
      setMsgDraft("");
      if (res.driver_started) setDriverStatus("running");
      await loadRoomDetail();
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    } finally {
      setSending(false);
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

  const resolveMemberBot = (label: string): string => {
    if (botByName.has(label)) return label;
    const lower = label.toLowerCase();
    for (const b of localBots) {
      if (b.name.toLowerCase() === lower || b.display_name.toLowerCase() === lower) return b.name;
    }
    return label;
  };

  return (
    <div className="pg rm-page" data-testid="rooms-page">
      <PageHead
        title={t("rooms.title")}
        sub={t("rooms.sub")}
        right={
          <div className="rm-head-actions">
            <button
              type="button"
              className={`pg-btn${creating ? " on" : ""}`}
              onClick={() => setCreating((v) => !v)}
              data-testid="room-new-toggle"
            >
              <PlusIcon size={12} />
              {t("rooms.create")}
            </button>
            <button type="button" className="pg-btn" disabled={loading} onClick={() => void loadRooms()}>
              {t("rooms.refresh")}
            </button>
          </div>
        }
      />
      <div className="rm-layout">
        <aside className="rm-rail" aria-label={t("rooms.title")}>
          <div className="rm-rail-head">
            <span>{t("rooms.title")}</span>
            <span className="pg-n">{rooms.length}</span>
          </div>
          {rooms.length === 0 ? (
            <div className="rm-rail-empty">{t("rooms.empty")}</div>
          ) : (
            <ul className="rm-rail-list">
              {rooms.map((r) => {
                const active = r.room_id === selectedId && !creating;
                return (
                  <li key={r.room_id}>
                    <button
                      type="button"
                      className={`rm-row${active ? " on" : ""}`}
                      onClick={() => {
                        setCreating(false);
                        setSelectedId(r.room_id);
                      }}
                      data-testid={`room-chip-${r.room_id}`}
                    >
                      <div className="rm-row-avatars">
                        {r.members.slice(0, 3).map((m) => (
                          <Avatar key={m} bot={resolveMemberBot(m)} size={20} />
                        ))}
                      </div>
                      <div className="rm-row-meta">
                        <span className="rm-row-name">{r.name}</span>
                        <span className="rm-row-members">{r.members.join(", ")}</span>
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </aside>

        <main className="rm-main">
          {err && (
            <p className="pg-err rm-err" role="alert">
              {err}
            </p>
          )}

          {creating || !selectedRoom ? (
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
                    if (e.key === "Enter" && canCreate) void create();
                  }}
                  placeholder={t("rooms.namePh")}
                  data-testid="room-name-input"
                />
                <div className="rm-bot-grid">
                  {shownPickerBots.map((b) => {
                    const on = pickedMembers.includes(b.name);
                    return (
                      <button
                        key={b.name}
                        type="button"
                        className={`rm-bot-pill${on ? " on" : ""}`}
                        onClick={() => toggleMember(b.name)}
                        aria-pressed={on}
                        data-testid={`room-member-${b.name}`}
                      >
                        <Avatar bot={b.name} size={22} />
                        <span className="rm-bot-pill-name">{b.display_name}</span>
                        <span className={`rm-dot${b.status === "online" ? " live" : ""}`} aria-hidden="true" />
                      </button>
                    );
                  })}
                  {extraBotsCount > 0 && !showAllBots && (
                    <button
                      type="button"
                      className="rm-bot-more"
                      onClick={() => setShowAllBots(true)}
                      data-testid="room-members-more"
                    >
                      +{extraBotsCount}
                    </button>
                  )}
                </div>
                <div className="rm-create-foot">
                  <span className="rm-count">{pickedMembers.length} / 6</span>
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
          ) : (
            <div className="rm-chat" data-testid="room-detail">
              <div className="rm-chat-head">
                <div className="rm-chat-who">
                  <div className="rm-row-avatars">
                    {selectedRoom.members.slice(0, 4).map((m) => (
                      <Avatar key={m} bot={resolveMemberBot(m)} size={24} />
                    ))}
                  </div>
                  <div>
                    <div className="rm-chat-title">{selectedRoom.name}</div>
                    <div className="rm-chat-sub">
                      {t("rooms.members", { list: selectedRoom.members.join(" · ") || "-" })}
                    </div>
                  </div>
                </div>
                <div className="rm-chat-ctrl">
                  <span className={`rm-status${driverActive ? " live" : ""}`}>
                    <i aria-hidden="true" />
                    {driverStatus}
                  </span>
                  {driverActive && (
                    <button type="button" className="pn-btn pn-btn-danger" onClick={() => void stop()}>
                      {t("rooms.stop")}
                    </button>
                  )}
                  <button type="button" className="pn-btn" onClick={() => void loadRoomDetail()}>
                    {t("rooms.refresh")}
                  </button>
                </div>
              </div>

              <div className="rm-timeline" data-testid="room-timeline">
                {visibleEvents.length === 0 ? (
                  <div className="rm-timeline-empty">{t("rooms.sendPh")}</div>
                ) : (
                  visibleEvents.map((ev) => {
                    const user = isUserEvent(ev);
                    const botKey = resolveMemberBot(ev.profile || ev.sender);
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
                {driverActive && (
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

              <div className="rm-composer">
                <input
                  type="text"
                  className="rm-composer-input"
                  value={msgDraft}
                  onChange={(e) => setMsgDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.nativeEvent.isComposing) void send();
                  }}
                  placeholder={t("rooms.sendPh")}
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
          )}
        </main>
      </div>
    </div>
  );
}
