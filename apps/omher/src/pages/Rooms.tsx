import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { OpMap } from "../lib/protocol";
import { composing } from "../lib/ime";
import { getStore, pickRoomHost, selectSidebarBots, useStore } from "../state/store";
import { t } from "../i18n";
import { Avatar, PlusIcon } from "../ui";
import { PageBack } from "../app/PageBack";
import { Markdown } from "../chat/parts/Markdown";
import { resolveRoomBot } from "../sidebar/RoomsSection";
import { errorLine } from "./kit";

type RoomEvent = OpMap["rooms.log"]["result"]["events"][number];
type MemberActivity = NonNullable<OpMap["rooms.state"]["result"]["member_activity"]>[number];
type RoomMemberMeta = NonNullable<OpMap["rooms.state"]["result"]["room_members"]>[number];

function isCronPost(ev: RoomEvent): boolean {
  const aid = ev.actor_id || "";
  return aid.startsWith("cron:") || aid.startsWith("cron-notice:");
}

function isUserEvent(ev: RoomEvent): boolean {
  if (isCronPost(ev)) return false;
  return ev.kind === "message.user" || ev.sender === "user" || ev.profile === "user";
}

function isBotMessage(ev: RoomEvent): boolean {
  if (isCronPost(ev)) return !!ev.text.trim();
  return ev.kind === "message.member" || (ev.kind === "message" && !isUserEvent(ev) && !!ev.text.trim());
}

function isTurnOutcomeEvent(ev: RoomEvent): boolean {
  return (
    isBotMessage(ev) ||
    ev.kind === "turn.settled" ||
    ev.kind === "turn.failed" ||
    ev.kind === "member.unavailable" ||
    (ev.kind === "room.activity" && ev.status === "bounded")
  );
}

function maxEventSeq(list: RoomEvent[]): number {
  let m = 0;
  for (const e of list) {
    if (e.seq > m) m = e.seq;
  }
  return m;
}

function mergeEventsBySeq(prev: RoomEvent[], incoming: RoomEvent[]): RoomEvent[] {
  if (incoming.length === 0) return prev;
  const bySeq = new Map<number, RoomEvent>();
  const unsequenced: RoomEvent[] = [];
  for (const e of prev) {
    if (e.seq > 0) bySeq.set(e.seq, e);
    else unsequenced.push(e);
  }
  for (const e of incoming) {
    if (e.seq > 0) bySeq.set(e.seq, e);
    else unsequenced.push(e);
  }
  const sequenced = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
  return unsequenced.length > 0 ? [...sequenced, ...unsequenced] : sequenced;
}

function formatElapsed(startedAt: number | undefined, nowSec: number): string {
  if (!startedAt || startedAt <= 0) return "";
  const secs = Math.max(0, Math.floor(nowSec - startedAt));
  if (secs < 60) return `${secs}s`;
  const m = Math.floor(secs / 60);
  const s = secs % 60;
  return `${m}m ${s}s`;
}

/** Single-pane hosted Multi-Bot Rooms workspace backed by Hermes `groups.*` RPCs (rule 87).
 *  Room switching lives in the main left sidebar (`RoomsSection`), eliminating double sidebars. */
export function RoomsPage() {
  const s = useStore();
  const localBots = useMemo(() => s.bots.filter((b) => !b.host), [s.bots]);
  const sidebarNames = useMemo(() => new Set(selectSidebarBots(s).map((b) => b.name)), [s]);
  const hostBot = useMemo(() => pickRoomHost(s.bots), [s.bots]);
  const hostName = hostBot?.name ?? null;
  const hostLabel = hostBot?.display_name ?? hostBot?.name ?? "Hermes";

  const rooms = s.rooms;
  const seatable = s.roomsSeatable;
  const selectedId = s.ui.roomId;
  const creating = s.ui.roomsCreating;

  const [showAllBots, setShowAllBots] = useState(false);
  const [events, setEvents] = useState<RoomEvent[]>([]);
  const [driverStatus, setDriverStatus] = useState<string>("idle");
  const [memberActivity, setMemberActivity] = useState<MemberActivity[]>([]);
  const [roomMembers, setRoomMembers] = useState<RoomMemberMeta[]>([]);
  const [maxRounds, setMaxRounds] = useState<number | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const [pendingActionsCount, setPendingActionsCount] = useState(0);
  const [awaitingStart, setAwaitingStart] = useState(false);
  const [optimisticText, setOptimisticText] = useState<string | null>(null);
  const [nameDraft, setNameDraft] = useState("");
  const [pickedMembers, setPickedMembers] = useState<string[]>([]);
  const [firstMsgDraft, setFirstMsgDraft] = useState("");
  const [msgDraft, setMsgDraft] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [creatingBusy, setCreatingBusy] = useState(false);
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [copiedSeq, setCopiedSeq] = useState<number | null>(null);
  const [nowSec, setNowSec] = useState(() => Date.now() / 1000);

  const timelineRef = useRef<HTMLDivElement>(null);
  const logEndRef = useRef<HTMLDivElement>(null);
  const nameInputRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const stickyBottomRef = useRef(true);
  const initialScrolledRef = useRef(false);

  // Generation + active-target + delta-seq + in-flight refs prevent stale overwrites, 50-event freezes, and overlapping polls.
  const detailSeqRef = useRef(0);
  const latestSeqRef = useRef(0);
  const inFlightRef = useRef(false);
  const preSendSeqRef = useRef(0);
  const optimisticTextRef = useRef<string | null>(null);
  const awaitingSinceRef = useRef(0);
  const autoSeededRef = useRef(false);
  const pendingFirstMsgRef = useRef<{ roomId: string; text: string } | null>(null);
  const activeRef = useRef<{ host: string | null; roomId: string | null; creating: boolean }>({
    host: hostName,
    roomId: selectedId,
    creating,
  });
  activeRef.current = { host: hostName, roomId: selectedId, creating };

  // Bots already active in existing rooms count as primary alongside the sidebar roster so benchmark/sub-profiles stay hidden.
  const roomBotNames = useMemo(() => {
    const set = new Set<string>();
    for (const r of rooms) {
      for (const m of r.members) {
        const resolved = resolveRoomBot(m, localBots);
        if (resolved) set.add(resolved);
      }
    }
    return set;
  }, [rooms, localBots]);

  // Prefer bots the gateway reports as seatable; fall back to local bots when capabilities aren't reported.
  const eligibleBots = useMemo(() => {
    const seatSet = seatable && seatable.length > 0 ? new Set(seatable) : null;
    const base = seatSet ? localBots.filter((b) => seatSet.has(b.name)) : localBots;
    return [...base].sort((a, b) => {
      const ar = sidebarNames.has(a.name) ? 0 : roomBotNames.has(a.name) ? 1 : 2;
      const br = sidebarNames.has(b.name) ? 0 : roomBotNames.has(b.name) ? 1 : 2;
      if (ar !== br) return ar - br;
      const ao = a.status === "online" ? 0 : 1;
      const bo = b.status === "online" ? 0 : 1;
      if (ao !== bo) return ao - bo;
      return a.display_name.localeCompare(b.display_name);
    });
  }, [localBots, seatable, sidebarNames, roomBotNames]);

  // Prune pickedMembers if host/capabilities change.
  useEffect(() => {
    const valid = new Set(eligibleBots.map((b) => b.name));
    setPickedMembers((prev) => {
      const next = prev.filter((m) => valid.has(m));
      return next.length === prev.length ? prev : next;
    });
  }, [eligibleBots]);

  const primaryBots = useMemo(() => {
    const active = eligibleBots.filter((b) => sidebarNames.has(b.name) || roomBotNames.has(b.name));
    if (active.length >= 2) return active;
    return eligibleBots.slice(0, Math.min(4, eligibleBots.length));
  }, [eligibleBots, sidebarNames, roomBotNames]);

  const shownPickerBots = useMemo(() => {
    if (showAllBots) return eligibleBots;
    const pickedSet = new Set(pickedMembers);
    const primarySet = new Set(primaryBots.map((b) => b.name));
    const extrasPicked = eligibleBots.filter((b) => pickedSet.has(b.name) && !primarySet.has(b.name));
    return extrasPicked.length > 0 ? [...primaryBots, ...extrasPicked] : primaryBots;
  }, [showAllBots, eligibleBots, primaryBots, pickedMembers]);
  const extraBotsCount = Math.max(0, eligibleBots.length - (showAllBots ? primaryBots.length : shownPickerBots.length));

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
    async (opts?: { showBusy?: boolean; full?: boolean }) => {
      const targetHost = hostName;
      const targetRoom = selectedId;
      if (!targetHost || !targetRoom) return;
      if (!opts?.full && !opts?.showBusy && inFlightRef.current) return;
      const seq = ++detailSeqRef.current;
      inFlightRef.current = true;
      if (opts?.showBusy) setLoading(true);
      try {
        const since = opts?.full ? 0 : latestSeqRef.current;
        const [st, lg] = await Promise.all([
          getStore().actions.roomsState(targetHost, targetRoom),
          getStore().actions.roomsLog(targetHost, targetRoom, since > 0 ? since : undefined, 200),
        ]);
        if (seq !== detailSeqRef.current) return;
        if (activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) return;

        let allIncoming = lg.events;
        // Advance page cursor ONLY from returned page cursor / returned event seqs (never `latest_seq`, which is tip-of-log).
        let cursor = Math.max(lg.cursor ?? 0, maxEventSeq(lg.events));
        let hasMore = lg.has_more;
        let pages = 0;
        while (hasMore && pages < 50 && seq === detailSeqRef.current) {
          const nextPage = await getStore().actions.roomsLog(targetHost, targetRoom, cursor, 200);
          if (seq !== detailSeqRef.current) return;
          if (!nextPage.events.length) break;
          allIncoming = [...allIncoming, ...nextPage.events];
          const nextCursor = Math.max(nextPage.cursor ?? 0, maxEventSeq(nextPage.events));
          if (nextCursor <= cursor) break;
          cursor = nextCursor;
          hasMore = nextPage.has_more;
          pages += 1;
        }

        if (cursor > latestSeqRef.current) latestSeqRef.current = cursor;
        setErr(null);
        setDriverStatus(st.driver_status);
        setMemberActivity(st.member_activity ?? []);
        if (st.room_members) setRoomMembers(st.room_members);
        setMaxRounds(st.max_rounds ?? null);
        setLastError(st.last_error ?? null);
        setPendingActionsCount(st.pending_actions_count ?? 0);

        if (opts?.full) {
          setEvents(mergeEventsBySeq([], allIncoming));
        } else if (allIncoming.length > 0) {
          setEvents((prev) => mergeEventsBySeq(prev, allIncoming));
        }

        // Clear optimistic bubble only when the newly sent user event is confirmed (matching seq or text).
        const pendingOpt = optimisticTextRef.current;
        if (
          pendingOpt !== null &&
          allIncoming.some(
            (e) => isUserEvent(e) && (e.seq > preSendSeqRef.current || e.text.trim() === pendingOpt.trim()),
          )
        ) {
          optimisticTextRef.current = null;
          setOptimisticText(null);
        }

        // Clear awaitingStart once live activity starts, any turn outcome arrives after send, or grace window expires.
        const hasActivity = (st.member_activity && st.member_activity.length > 0) || st.driver_status !== "idle";
        const hasNewOutcome = allIncoming.some(
          (e) => e.seq > preSendSeqRef.current && isTurnOutcomeEvent(e),
        );
        const graceExpired =
          st.driver_status === "idle" &&
          awaitingSinceRef.current > 0 &&
          Date.now() - awaitingSinceRef.current > 8000;
        if (hasActivity || hasNewOutcome || graceExpired) {
          awaitingSinceRef.current = 0;
          setAwaitingStart(false);
        }
      } catch (e) {
        if (seq !== detailSeqRef.current) return;
        if (activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) return;
        setErr(errorLine(e, hostLabel));
      } finally {
        if (seq === detailSeqRef.current) {
          inFlightRef.current = false;
          if (opts?.showBusy) setLoading(false);
        }
      }
    },
    [hostName, hostLabel, selectedId],
  );

  // Only fetch rooms once if store hasn't loaded them yet (avoids duplicate handshake on open).
  useEffect(() => {
    if (!s.roomsLoaded) void refreshRooms();
  }, [s.roomsLoaded, refreshRooms]);

  useEffect(() => {
    detailSeqRef.current += 1;
    latestSeqRef.current = 0;
    inFlightRef.current = false;
    initialScrolledRef.current = false;
    stickyBottomRef.current = true;
    const pendingFirst = !creating && selectedId && pendingFirstMsgRef.current?.roomId === selectedId
      ? pendingFirstMsgRef.current
      : null;
    if (pendingFirst) pendingFirstMsgRef.current = null;

    setEvents([]);
    setMemberActivity([]);
    setRoomMembers([]);
    setMaxRounds(null);
    setLastError(null);
    setPendingActionsCount(0);
    preSendSeqRef.current = 0;
    setErr(null);
    setLoading(false);

    if (pendingFirst && hostName) {
      const targetHost = hostName;
      const targetRoom = pendingFirst.roomId;
      optimisticTextRef.current = pendingFirst.text;
      awaitingSinceRef.current = Date.now();
      setOptimisticText(pendingFirst.text);
      setDriverStatus("working");
      setAwaitingStart(true);
      setSending(true);
      void (async () => {
        try {
          const res = await getStore().actions.roomsSend(targetHost, targetRoom, pendingFirst.text);
          if (activeRef.current.creating || activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) {
            return;
          }
          if (!res.driver_started) {
            awaitingSinceRef.current = 0;
            setAwaitingStart(false);
          }
          await loadRoomDetail({ full: true });
        } catch (e) {
          if (!activeRef.current.creating && activeRef.current.host === targetHost && activeRef.current.roomId === targetRoom) {
            optimisticTextRef.current = null;
            awaitingSinceRef.current = 0;
            setOptimisticText(null);
            setAwaitingStart(false);
            setDriverStatus("idle");
            setMsgDraft(pendingFirst.text);
            setErr(errorLine(e, hostLabel));
            void loadRoomDetail({ full: true });
          }
        } finally {
          if (!activeRef.current.creating && activeRef.current.host === targetHost && activeRef.current.roomId === targetRoom) {
            setSending(false);
          }
        }
      })();
    } else {
      optimisticTextRef.current = null;
      awaitingSinceRef.current = 0;
      setDriverStatus("idle");
      setAwaitingStart(false);
      setOptimisticText(null);
      setSending(false);
      if (!creating && selectedId) {
        void loadRoomDetail({ full: true });
      }
    }
    return () => {
      detailSeqRef.current += 1;
      inFlightRef.current = false;
    };
  }, [loadRoomDetail, creating, selectedId, hostName, hostLabel]);

  const driverAlive = driverStatus === "working" || driverStatus === "blocked" || memberActivity.length > 0 || awaitingStart;
  useEffect(() => {
    if (!hostName || !selectedId || creating || !driverAlive) return;
    setNowSec(Date.now() / 1000);
    const poll = window.setInterval(() => {
      void loadRoomDetail();
    }, 1000);
    const tick = window.setInterval(() => {
      setNowSec(Date.now() / 1000);
    }, 1000);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(tick);
    };
  }, [hostName, selectedId, creating, driverAlive, loadRoomDetail]);

  // Auto-focus room name input only when Create card opens (never on unrelated store updates).
  const selectedRoom = rooms.find((r) => r.room_id === selectedId) ?? null;
  const selectedRoomId = selectedRoom?.room_id ?? null;
  const waitingColdLoad = !s.roomsLoaded && !creating && (!!selectedId || loading) && !err;
  const showCreate = !waitingColdLoad && (creating || (!selectedRoom && !err));

  useEffect(() => {
    if (!showCreate) {
      autoSeededRef.current = false;
      return;
    }
    setShowAllBots(false);
    setFirstMsgDraft("");
    const id = window.setTimeout(() => nameInputRef.current?.focus(), 40);
    return () => window.clearTimeout(id);
  }, [showCreate]);

  // Pre-seat the user's top 2 primary bots at most once per Create open so deselection is never fought.
  useEffect(() => {
    if (!showCreate || autoSeededRef.current || primaryBots.length < 2) return;
    autoSeededRef.current = true;
    setPickedMembers((prev) => (prev.length > 0 ? prev : primaryBots.slice(0, 2).map((b) => b.name)));
  }, [showCreate, primaryBots]);

  useEffect(() => {
    if (!showCreate || !selectedRoomId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return;
      if (e.key === "Escape") {
        getStore().actions.openRooms(selectedRoomId, { create: false });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [showCreate, selectedRoomId]);

  const memberNameMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const rm of roomMembers) {
      m.set(rm.member_id, rm.display_name);
      m.set(rm.profile, rm.display_name);
    }
    for (const b of localBots) m.set(b.name, b.display_name);
    return m;
  }, [roomMembers, localBots]);

  const timelineItems = useMemo(() => {
    return events.filter((ev) => {
      if (isUserEvent(ev) || isBotMessage(ev)) return true;
      if (ev.kind === "room.routed" || ev.kind === "room.assignment") return (ev.member_ids?.length ?? 0) > 0;
      if (ev.kind === "turn.settled" && ev.passed) return true;
      if (ev.kind === "turn.failed" || ev.kind === "member.unavailable") return true;
      if (ev.kind === "room.activity" && ev.status === "bounded") return true;
      return false;
    });
  }, [events]);

  // Sticky auto-scroll: instant on initial load, smooth only if user is near bottom.
  useEffect(() => {
    if (!timelineRef.current) return;
    if (!initialScrolledRef.current && timelineItems.length > 0) {
      initialScrolledRef.current = true;
      logEndRef.current?.scrollIntoView({ behavior: "auto", block: "end" });
      return;
    }
    if (stickyBottomRef.current) {
      const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      logEndRef.current?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "end" });
    }
  }, [timelineItems.length, memberActivity.length, awaitingStart, optimisticText]);

  const onTimelineScroll = () => {
    const el = timelineRef.current;
    if (!el) return;
    stickyBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  // Auto-grow textarea composer up to 140px.
  const resizeComposer = useCallback(() => {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(140, Math.max(40, el.scrollHeight))}px`;
  }, []);

  useEffect(() => {
    resizeComposer();
  }, [msgDraft, firstMsgDraft, showCreate, resizeComposer]);

  const autoRoomName = useMemo(() => {
    if (pickedMembers.length === 0) return "";
    return pickedMembers.map((m) => memberNameMap.get(m) || m).join(", ");
  }, [pickedMembers, memberNameMap]);

  const canCreate = !creatingBusy && !!hostName && pickedMembers.length >= 2 && pickedMembers.length <= 6;

  const create = async (firstMessage?: string) => {
    if (creatingBusy || !hostName) return;
    if (pickedMembers.length < 2 || pickedMembers.length > 6) {
      setErr(t("rooms.needMembers"));
      return;
    }
    const finalName = nameDraft.trim() || autoRoomName;
    if (!finalName) return;
    const body = firstMessage?.trim() || "";
    setCreatingBusy(true);
    setErr(null);
    try {
      const created = await getStore().actions.roomsCreate(hostName, finalName, pickedMembers);
      if (body) {
        pendingFirstMsgRef.current = { roomId: created.room_id, text: body };
      }
      await getStore().actions.loadRooms(hostName, { quiet: true });
      setNameDraft("");
      setFirstMsgDraft("");
      setPickedMembers([]);
      if (getStore().getState().ui.view === "rooms") {
        getStore().actions.openRooms(created.room_id, { create: false });
      }
    } catch (e) {
      pendingFirstMsgRef.current = null;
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
    stickyBottomRef.current = true;
    setMsgDraft("");
    preSendSeqRef.current = latestSeqRef.current;
    optimisticTextRef.current = body;
    awaitingSinceRef.current = Date.now();
    setOptimisticText(body);
    setAwaitingStart(true);
    try {
      const res = await getStore().actions.roomsSend(targetHost, targetRoom, body);
      if (activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) return;
      if (res.driver_started) {
        setDriverStatus("working");
      } else {
        awaitingSinceRef.current = 0;
        setAwaitingStart(false);
      }
      await loadRoomDetail();
    } catch (e) {
      if (activeRef.current.host === targetHost && activeRef.current.roomId === targetRoom) {
        optimisticTextRef.current = null;
        awaitingSinceRef.current = 0;
        setOptimisticText(null);
        setAwaitingStart(false);
        setMsgDraft(body);
        setErr(errorLine(e, hostLabel));
      }
    } finally {
      setSending(false);
    }
  };

  const stop = async () => {
    const targetHost = hostName;
    const targetRoom = selectedId;
    if (!targetHost || !targetRoom || stopping) return;
    setStopping(true);
    try {
      await getStore().actions.roomsStop(targetHost, targetRoom);
      if (activeRef.current.host !== targetHost || activeRef.current.roomId !== targetRoom) return;
      setAwaitingStart(false);
      await loadRoomDetail();
    } catch (e) {
      if (activeRef.current.host === targetHost && activeRef.current.roomId === targetRoom) {
        setErr(errorLine(e, hostLabel));
      }
    } finally {
      setStopping(false);
    }
  };

  const toggleMember = (botName: string) =>
    setPickedMembers((prev) =>
      prev.includes(botName) ? prev.filter((x) => x !== botName) : prev.length < 6 ? [...prev, botName] : prev,
    );

  const insertMention = (handle: string) => {
    setMsgDraft((prev) => {
      const prefix = prev && !prev.endsWith(" ") ? `${prev} ` : prev;
      return `${prefix}@${handle} `;
    });
    composerRef.current?.focus();
  };

  const copyText = (seq: number, text: string) => {
    void navigator.clipboard?.writeText(text);
    setCopiedSeq(seq);
    window.setTimeout(() => setCopiedSeq((cur) => (cur === seq ? null : cur)), 1400);
  };

  const runningActs = memberActivity.filter((a) => a.status === "running" || a.status === "stopping");
  const queuedActs = memberActivity.filter((a) => a.status === "queued");
  const atMaxMembers = pickedMembers.length >= 6;
  const headerOverflow = selectedRoom ? Math.max(0, selectedRoom.members.length - 4) : 0;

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
                {selectedRoom.members.slice(0, 4).map((m, idx) => (
                  <Avatar key={`${m}-${idx}`} bot={resolveRoomBot(m, localBots)} size={24} />
                ))}
                {headerOverflow > 0 && <span className="rm-av-more">+{headerOverflow}</span>}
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
                {driverAlive
                  ? driverStatus === "blocked"
                    ? t("rooms.statusBlocked")
                    : t("rooms.statusWorking")
                  : t("rooms.statusReady")}
              </span>
              {driverAlive && (
                <button type="button" className="pg-btn danger" disabled={stopping} onClick={() => void stop()}>
                  {t("rooms.stop")}
                </button>
              )}
            </>
          )}
          <button
            type="button"
            className="pg-btn"
            disabled={loading}
            onClick={() => void (showCreate || !selectedRoom ? refreshRooms() : loadRoomDetail({ showBusy: true, full: true }))}
          >
            {t("rooms.refresh")}
          </button>
          {!showCreate && (
            <button
              type="button"
              className="pg-btn"
              onClick={() => s.openRooms(undefined, { create: true })}
              data-testid="room-new-toggle"
            >
              <PlusIcon size={12} />
              {t("rooms.create")}
            </button>
          )}
        </div>
      </header>

      <section className="rm-main">
        {(err || lastError) && (
          <div className="pn-err rm-err" role="alert">
            {err || lastError}
          </div>
        )}

        {waitingColdLoad ? (
          <div className="rm-timeline-empty">{t("rooms.title")}…</div>
        ) : showCreate ? (
          <div className="rm-chat" data-testid="room-create-card">
            <div className="rm-new-wrap">
              <div className="rm-new-stage">
                <div className="rm-stage-avatars" aria-hidden="true">
                  {pickedMembers.map((m) => (
                    <span key={m} className="rm-stage-av">
                      <Avatar bot={m} size={40} />
                    </span>
                  ))}
                </div>

                <input
                  ref={nameInputRef}
                  type="text"
                  className="rm-title-in"
                  value={nameDraft}
                  onChange={(e) => setNameDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !composing(e) && canCreate) void create(firstMsgDraft);
                  }}
                  placeholder={autoRoomName || t("rooms.namePh")}
                  aria-label={t("rooms.namePh")}
                  data-testid="room-name-input"
                />

                <div className="rm-member-row" role="group" aria-label={t("rooms.needMembers")}>
                  {shownPickerBots.map((b) => {
                    const picked = pickedMembers.includes(b.name);
                    const disabledPick = !picked && atMaxMembers;
                    return (
                      <button
                        key={b.name}
                        type="button"
                        className={`rm-bot-pill${picked ? " on" : ""}`}
                        aria-pressed={picked}
                        disabled={disabledPick}
                        onClick={() => toggleMember(b.name)}
                        data-testid={`room-member-${b.name}`}
                      >
                        <Avatar bot={b.name} size={18} />
                        <span className="rm-bot-pill-name">{b.display_name}</span>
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

                <div className="rm-new-actions">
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
                    className="pg-btn pri rm-create-submit"
                    disabled={!canCreate}
                    onClick={() => void create(firstMsgDraft)}
                    data-testid="room-create-btn"
                  >
                    {t("rooms.create")}
                  </button>
                </div>
              </div>
            </div>

            <div className="rm-composer">
              <div className="rm-composer-in">
                <textarea
                  ref={composerRef}
                  rows={1}
                  className="rm-composer-input"
                  value={firstMsgDraft}
                  onChange={(e) => setFirstMsgDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey && !composing(e)) {
                      e.preventDefault();
                      if (canCreate && firstMsgDraft.trim()) void create(firstMsgDraft);
                    }
                  }}
                  placeholder={t("rooms.sendPh")}
                  aria-label={t("rooms.sendPh")}
                  data-testid="room-msg-input"
                />
                <button
                  type="button"
                  className="rm-send-btn"
                  disabled={!canCreate || !firstMsgDraft.trim()}
                  onClick={() => void create(firstMsgDraft)}
                  data-testid="room-send-btn"
                >
                  {t("rooms.send")}
                </button>
              </div>
            </div>
          </div>
        ) : (
          <div className="rm-chat" data-testid="room-detail">
            <div ref={timelineRef} className="rm-timeline" data-testid="room-timeline" onScroll={onTimelineScroll}>
              <div className="rm-timeline-in">
                {timelineItems.length === 0 && !optimisticText ? (
                  <div className="rm-empty-stage">
                    <div className="rm-empty-avatars">
                      {selectedRoom!.members.slice(0, 6).map((m, idx) => (
                        <Avatar key={`${m}-${idx}`} bot={resolveRoomBot(m, localBots)} size={36} />
                      ))}
                    </div>
                    <div className="rm-empty-title">{selectedRoom!.name}</div>
                    <div className="rm-empty-sub">{t("rooms.sendPh")}</div>
                    {roomMembers.length > 0 && (
                      <div className="rm-mention-row">
                        {roomMembers.map((rm) => (
                          <button
                            key={rm.member_id}
                            type="button"
                            className="rm-mention-chip"
                            onClick={() => insertMention(rm.handle)}
                          >
                            @{rm.handle}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                ) : (
                  timelineItems.map((ev, idx) => {
                    const key = ev.seq > 0 ? `seq-${ev.seq}` : `idx-${idx}`;
                    if (ev.kind === "room.routed" || ev.kind === "room.assignment") {
                      const names = (ev.member_ids ?? []).map((id) => memberNameMap.get(id) || id).join(", ");
                      return (
                        <div key={key} className="rm-sys-pill" data-testid={`room-sys-${ev.seq}`}>
                          <span className="rm-sys-dot" aria-hidden="true" />
                          <span>
                            {ev.kind === "room.assignment"
                              ? t("rooms.assignedTo", { names })
                              : t("rooms.routedTo", { names })}
                          </span>
                        </div>
                      );
                    }
                    if (ev.kind === "turn.settled" && ev.passed) {
                      const who = memberNameMap.get(ev.member_id || ev.profile || "") || ev.sender;
                      return (
                        <div key={key} className="rm-sys-pill muted" data-testid={`room-sys-${ev.seq}`}>
                          <span>{t("rooms.passed", { who })}</span>
                        </div>
                      );
                    }
                    if (ev.kind === "turn.failed" || ev.kind === "member.unavailable") {
                      const who = memberNameMap.get(ev.member_id || ev.profile || "") || ev.sender;
                      return (
                        <div key={key} className="rm-sys-pill err" role="alert" data-testid={`room-sys-${ev.seq}`}>
                          <span>{who}: {ev.error || ev.reason || t("rooms.turnFailed")}</span>
                        </div>
                      );
                    }
                    if (ev.kind === "room.activity" && ev.status === "bounded") {
                      return (
                        <div key={key} className="rm-sys-pill warn" data-testid={`room-sys-${ev.seq}`}>
                          <span>{t("rooms.bounded")}</span>
                        </div>
                      );
                    }
                    const user = isUserEvent(ev);
                    const botKey = resolveRoomBot(ev.profile || ev.sender, localBots);
                    return (
                      <div key={key} className={`rm-msg${user ? " u" : " b"}`} data-testid={`room-msg-${ev.seq}`}>
                        {!user && <Avatar bot={botKey} size={26} />}
                        <div className="rm-bubble-wrap">
                          {!user && (
                            <div className="rm-sender-row">
                              <span className="rm-sender">{ev.sender}</span>
                              {typeof ev.round_index === "number" && ev.round_index > 0 && (
                                <span className="rm-round-tag">R{ev.round_index + 1}</span>
                              )}
                              <button
                                type="button"
                                className="rm-copy-btn"
                                onClick={() => copyText(ev.seq, ev.text)}
                                aria-label={t("rooms.copyLabel")}
                              >
                                {copiedSeq === ev.seq ? "✓" : t("rooms.copy")}
                              </button>
                            </div>
                          )}
                          <div className={`rm-bubble${user ? "" : " md"}`}>
                            {user ? ev.text : <Markdown text={ev.text} allowImages={false} />}
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}

                {optimisticText && (
                  <div className="rm-msg u is-optimistic" data-testid="room-msg-optimistic">
                    <div className="rm-bubble-wrap">
                      <div className="rm-bubble">{optimisticText}</div>
                    </div>
                  </div>
                )}

                {driverAlive && (
                  <div className="rm-live-bar" role="status" aria-live="polite" data-testid="room-typing">
                    {runningActs.length > 0 ? (
                      <div className="rm-live-rows">
                        {runningActs.map((act) => {
                          const elapsed = formatElapsed(act.started_at, nowSec);
                          const roundText =
                            typeof act.round_index === "number"
                              ? maxRounds
                                ? t("rooms.roundOf", { n: act.round_index + 1, max: maxRounds })
                                : t("rooms.round", { n: act.round_index + 1 })
                              : "";
                          return (
                            <div key={act.member_id} className="rm-live-row" data-testid={`room-act-${act.member_id}`}>
                              <Avatar bot={resolveRoomBot(act.profile || act.display_name, localBots)} size={22} />
                              <span className="rm-live-who">{act.display_name}</span>
                              <span className="rm-live-action">
                                {act.status === "stopping" ? (
                                  t("rooms.stopping")
                                ) : act.tool ? (
                                  <>
                                    {t("rooms.runningTool")} <code className="rm-live-tool">{act.tool}</code>
                                  </>
                                ) : (
                                  t("rooms.thinking")
                                )}
                              </span>
                              <span className="rm-live-meta">
                                {roundText && <span className="rm-round-tag">{roundText}</span>}
                                {elapsed && <span className="rm-live-elapsed">{elapsed}</span>}
                              </span>
                            </div>
                          );
                        })}
                        {queuedActs.length > 0 && (
                          <div className="rm-live-queue">
                            <span className="rm-live-qlabel">{t("rooms.upNext")}</span>
                            {queuedActs.map((q) => (
                              <span key={q.member_id} className="rm-live-qchip">
                                <Avatar bot={resolveRoomBot(q.profile || q.display_name, localBots)} size={15} />
                                {q.display_name}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ) : driverStatus === "blocked" ? (
                      <div className="rm-live-row">
                        <span className="rm-live-action">
                          {pendingActionsCount > 0
                            ? t("rooms.blockedWaiting", { count: pendingActionsCount })
                            : t("rooms.blockedIdle")}
                        </span>
                      </div>
                    ) : (
                      <div className="rm-live-row">
                        <span className="rm-typing-dots" aria-hidden="true">
                          <i />
                          <i />
                          <i />
                        </span>
                        <span className="rm-live-action">
                          {t("rooms.routingTo", {
                            names:
                              queuedActs.length > 0
                                ? queuedActs.map((q) => q.display_name).join(", ")
                                : selectedRoom?.members.join(", ") || t("nav.rooms"),
                          })}
                        </span>
                      </div>
                    )}
                  </div>
                )}
                <div ref={logEndRef} />
              </div>
            </div>

            <div className="rm-composer">
              <div className="rm-composer-in">
                <textarea
                  ref={composerRef}
                  rows={1}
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
