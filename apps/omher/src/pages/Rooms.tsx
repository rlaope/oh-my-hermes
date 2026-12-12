import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { OpMap } from "../lib/protocol";
import { composing } from "../lib/ime";
import { getStore, pickRoomHost, selectSidebarBots, useStore } from "../state/store";
import { t } from "../i18n";
import { Avatar, GearIcon, LiveRing, PlusIcon } from "../ui";
import { PageBack } from "../app/PageBack";
import { Markdown } from "../chat/parts/Markdown";
import { OPEN_ROOM_SETTINGS_EVENT, resolveRoomBot, takePendingRoomSettings } from "../sidebar/RoomsSection";
import { errorLine } from "./kit";
import { activeMentionAt, applyMention, filterMentionOptions, splitMentions, type ActiveMention } from "./roomMentions";
import { RoomSettingsPopover } from "./RoomSettingsPopover";

type RoomEvent = OpMap["rooms.log"]["result"]["events"][number];
type MemberActivity = NonNullable<OpMap["rooms.state"]["result"]["member_activity"]>[number];
type RoomMemberMeta = NonNullable<OpMap["rooms.state"]["result"]["room_members"]>[number];
type RoomContext = NonNullable<OpMap["rooms.state"]["result"]["context"]>;
type PendingAction = NonNullable<OpMap["rooms.state"]["result"]["pending_actions"]>[number];
type RoomAttachment = NonNullable<OpMap["rooms.send"]["params"]["attachments"]>[number];

const DEFAULT_CONTEXT: RoomContext = { purpose: "", notes: "", routing: "everyone", lead_member_id: "" };
const MAX_UPLOAD_BYTES = 4 * 1024 * 1024;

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

/** Client-side preview handle matching bridge `_room_member_handle` for the Create Room composer. */
function deriveHandle(profile: string, displayName: string | undefined, used: Set<string>): string {
  const candidates: string[] = [];
  for (const raw of [displayName || "", profile]) {
    const slug = raw
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9._-]+/g, "-")
      .replace(/^[-._]+|[-._]+$/g, "");
    if (slug && /^[a-z0-9]/.test(slug)) candidates.push(slug.slice(0, 48));
  }
  const base = candidates.find((c) => c !== "all" && c !== "everyone") || "bot";
  if (!used.has(base)) {
    used.add(base);
    return base;
  }
  let i = 2;
  while (used.has(`${base}-${i}`)) i += 1;
  const out = `${base}-${i}`;
  used.add(out);
  return out;
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("read failed"));
    reader.onload = () => {
      const result = String(reader.result || "");
      const idx = result.indexOf(",");
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.readAsDataURL(file);
  });
}

function triggerBase64Download(name: string, mime: string, b64: string): void {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  const blob = new Blob([bytes], { type: mime || "application/octet-stream" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name || "file";
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 5000);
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
  const [settingsOpen, setSettingsOpen] = useState(false);
  const pendingSettingsRoomRef = useRef<string | null>(null);

  useEffect(() => {
    const onOpenSettings = (e: Event) => {
      const rid = (e as CustomEvent<string>).detail;
      if (!rid) return;
      if (rid === selectedId) {
        takePendingRoomSettings(rid);
        setSettingsOpen(true);
      } else {
        pendingSettingsRoomRef.current = rid;
      }
    };
    window.addEventListener(OPEN_ROOM_SETTINGS_EVENT, onOpenSettings);
    return () => window.removeEventListener(OPEN_ROOM_SETTINGS_EVENT, onOpenSettings);
  }, [selectedId]);
  const [events, setEvents] = useState<RoomEvent[]>([]);
  const [driverStatus, setDriverStatus] = useState<string>("idle");
  const [memberActivity, setMemberActivity] = useState<MemberActivity[]>([]);
  const [roomMembers, setRoomMembers] = useState<RoomMemberMeta[]>([]);
  const [roomRevision, setRoomRevision] = useState<number | null>(null);
  const [roomContext, setRoomContext] = useState<RoomContext>(DEFAULT_CONTEXT);
  const [routingModes, setRoutingModes] = useState<string[]>(["everyone", "auto", "lead"]);
  const [maxRounds, setMaxRounds] = useState<number | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const [pendingActions, setPendingActions] = useState<PendingAction[]>([]);
  const [changeEvents, setChangeEvents] = useState(false);
  const [awaitingStart, setAwaitingStart] = useState(false);
  const [optimisticText, setOptimisticText] = useState<string | null>(null);
  const [nameDraft, setNameDraft] = useState("");
  const [pickedMembers, setPickedMembers] = useState<string[]>([]);
  const [firstMsgDraft, setFirstMsgDraft] = useState("");
  const [msgDraft, setMsgDraft] = useState("");
  const [replyTarget, setReplyTarget] = useState<{
    seq: number;
    sender: string;
    handle?: string;
    threadId: string;
  } | null>(null);
  const [stagedAtts, setStagedAtts] = useState<RoomAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [mentionAnchor, setMentionAnchor] = useState<ActiveMention | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [creatingBusy, setCreatingBusy] = useState(false);
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [actionBusyKey, setActionBusyKey] = useState<string | null>(null);
  const [continuingId, setContinuingId] = useState<string | null>(null);
  const [copiedSeq, setCopiedSeq] = useState<number | null>(null);
  const [nowSec, setNowSec] = useState(() => Date.now() / 1000);

  const timelineRef = useRef<HTMLDivElement>(null);
  const logEndRef = useRef<HTMLDivElement>(null);
  const nameInputRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const settingsBtnRef = useRef<HTMLButtonElement>(null);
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
  const lastSeenChangedSeqRef = useRef(s.roomsChangedSeq);
  const pendingFirstMsgRef = useRef<{ roomId: string; text: string } | null>(null);
  const failedFirstByRoomRef = useRef<Map<string, { text: string; error: string }>>(new Map());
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
    async (opts?: { showBusy?: boolean; full?: boolean; keepErr?: boolean }) => {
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
        if (!opts?.keepErr) setErr(null);
        setDriverStatus(st.driver_status);
        setMemberActivity(st.member_activity ?? []);
        if (typeof st.revision === "number") setRoomRevision(st.revision);
        if (st.room_members) setRoomMembers(st.room_members);
        if (st.context) setRoomContext(st.context);
        if (st.routing_modes && st.routing_modes.length > 0) setRoutingModes(st.routing_modes);
        setMaxRounds(st.max_rounds ?? null);
        setLastError(st.last_error ?? null);
        setPendingActions(st.pending_actions ?? []);
        setChangeEvents(!!st.change_events);

        if (opts?.full) {
          setEvents(mergeEventsBySeq([], allIncoming));
        } else if (allIncoming.length > 0) {
          setEvents((prev) => mergeEventsBySeq(prev, allIncoming));
        }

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

        const hasActivity = (st.member_activity && st.member_activity.length > 0) || st.driver_status !== "idle";
        const hasNewOutcome = allIncoming.some((e) => e.seq > preSendSeqRef.current && isTurnOutcomeEvent(e));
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
    if ((pendingSettingsRoomRef.current && pendingSettingsRoomRef.current === selectedId) || takePendingRoomSettings(selectedId)) {
      pendingSettingsRoomRef.current = null;
      setSettingsOpen(true);
    } else {
      setSettingsOpen(false);
    }
    setReplyTarget(null);
    setStagedAtts([]);
    setMentionAnchor(null);

    const pendingFirst =
      !creating && selectedId && pendingFirstMsgRef.current?.roomId === selectedId
        ? pendingFirstMsgRef.current
        : null;
    if (pendingFirst) pendingFirstMsgRef.current = null;

    const stashedFail = !creating && selectedId ? failedFirstByRoomRef.current.get(selectedId) ?? null : null;
    if (stashedFail && selectedId) failedFirstByRoomRef.current.delete(selectedId);

    setEvents([]);
    setMemberActivity([]);
    setRoomMembers([]);
    setRoomRevision(null);
    setRoomContext(DEFAULT_CONTEXT);
    setMaxRounds(null);
    setLastError(null);
    setPendingActions([]);
    setChangeEvents(false);
    preSendSeqRef.current = 0;
    setErr(stashedFail ? stashedFail.error : null);
    if (stashedFail) setMsgDraft(stashedFail.text);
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
          const errText = errorLine(e, hostLabel);
          if (!activeRef.current.creating && activeRef.current.host === targetHost && activeRef.current.roomId === targetRoom) {
            optimisticTextRef.current = null;
            awaitingSinceRef.current = 0;
            setOptimisticText(null);
            setAwaitingStart(false);
            setDriverStatus("idle");
            setMsgDraft(pendingFirst.text);
            setErr(errText);
            void loadRoomDetail({ full: true, keepErr: true });
          } else {
            failedFirstByRoomRef.current.set(targetRoom, { text: pendingFirst.text, error: errText });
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
        void loadRoomDetail({ full: true, keepErr: !!stashedFail });
      }
    }
    return () => {
      detailSeqRef.current += 1;
      inFlightRef.current = false;
    };
  }, [loadRoomDetail, creating, selectedId, hostName, hostLabel]);

  // Real-time push refresh ONLY when `roomsChangedSeq` actually increments (never spuriously on room switch).
  useEffect(() => {
    if (s.roomsChangedSeq === lastSeenChangedSeqRef.current) return;
    lastSeenChangedSeqRef.current = s.roomsChangedSeq;
    if (!hostName || !selectedId || creating) return;
    if (s.roomsChangedIds.length > 0 && !s.roomsChangedIds.includes(selectedId)) return;
    void loadRoomDetail();
  }, [s.roomsChangedSeq, s.roomsChangedIds, hostName, selectedId, creating, loadRoomDetail]);

  const driverAlive =
    driverStatus === "working" || driverStatus === "blocked" || memberActivity.length > 0 || awaitingStart;
  useEffect(() => {
    if (!hostName || !selectedId || creating || !driverAlive) return;
    setNowSec(Date.now() / 1000);
    // When gateway pushes live `groups.changed` events, keep a gentle 5s backstop; otherwise poll every 1s.
    const pollMs = changeEvents ? 5000 : 1000;
    const poll = window.setInterval(() => {
      void loadRoomDetail();
    }, pollMs);
    const tick = window.setInterval(() => {
      setNowSec(Date.now() / 1000);
    }, 1000);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(tick);
    };
  }, [hostName, selectedId, creating, driverAlive, changeEvents, loadRoomDetail]);

  // Auto-focus room name input only when Create opens (never on unrelated store updates).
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
    setMentionAnchor(null);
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

  const memberHandleMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const rm of roomMembers) {
      m.set(rm.member_id, rm.handle);
      m.set(rm.profile, rm.handle);
    }
    return m;
  }, [roomMembers]);

  // Mention candidates: actual roomMembers in an active room, or derived clean handles on the Create canvas.
  const mentionSourceMembers = useMemo(() => {
    if (!showCreate && roomMembers.length > 0) return roomMembers;
    const used = new Set<string>(["all", "everyone"]);
    return pickedMembers.map((name) => {
      const bot = localBots.find((b) => b.name === name);
      const displayName = bot?.display_name || name;
      return {
        member_id: name,
        profile: name,
        handle: deriveHandle(name, displayName, used),
        display_name: displayName,
      };
    });
  }, [showCreate, roomMembers, pickedMembers, localBots]);

  const knownHandles = useMemo(() => {
    const set = new Set<string>();
    for (const rm of mentionSourceMembers) set.add(rm.handle.toLowerCase());
    return set;
  }, [mentionSourceMembers]);

  const mentionOptions = useMemo(
    () => (mentionAnchor ? filterMentionOptions(mentionSourceMembers, mentionAnchor.query, t("rooms.mentionAll")) : []),
    [mentionAnchor, mentionSourceMembers],
  );

  useEffect(() => {
    setMentionIndex((i) => (mentionOptions.length === 0 ? 0 : Math.min(i, mentionOptions.length - 1)));
  }, [mentionOptions.length]);

  const continuedLatestSeqByDiscussion = useMemo(() => {
    const map = new Map<string, number>();
    for (const ev of events) {
      if (ev.kind === "room.continued" && ev.discussion_event_id) {
        const prev = map.get(ev.discussion_event_id) ?? 0;
        if (ev.seq > prev) map.set(ev.discussion_event_id, ev.seq);
      }
    }
    return map;
  }, [events]);

  const timelineItems = useMemo(() => {
    return events.filter((ev) => {
      if (isUserEvent(ev) || isBotMessage(ev)) return true;
      if (ev.kind === "room.routed" || ev.kind === "room.assignment") return (ev.member_ids?.length ?? 0) > 0;
      if (ev.kind === "turn.settled" && ev.passed) return true;
      if (ev.kind === "turn.failed" || ev.kind === "member.unavailable") return true;
      if (ev.kind === "room.activity" && ev.status === "bounded") return true;
      if (ev.kind === "room.continued") return true;
      if (ev.kind === "members.updated" || ev.kind === "room.members_updated" || ev.kind === "members.changed") return true;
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

  // Auto-grow textarea composer up to 160px.
  const resizeComposer = useCallback(() => {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, Math.max(30, el.scrollHeight))}px`;
  }, []);

  useEffect(() => {
    resizeComposer();
  }, [msgDraft, firstMsgDraft, showCreate, resizeComposer]);

  const syncMentionFromCaret = (val: string, caret: number | null) => {
    if (caret === null) {
      setMentionAnchor(null);
      return;
    }
    const found = activeMentionAt(val, caret);
    setMentionAnchor(found);
    if (!found) setMentionIndex(0);
  };

  const selectMention = (handle: string, isCreateDraft: boolean) => {
    if (!mentionAnchor) return;
    const current = isCreateDraft ? firstMsgDraft : msgDraft;
    const { nextText, nextCaret } = applyMention(current, mentionAnchor.start, mentionAnchor.end, handle);
    if (isCreateDraft) setFirstMsgDraft(nextText);
    else setMsgDraft(nextText);
    setMentionAnchor(null);
    setMentionIndex(0);
    window.requestAnimationFrame(() => {
      const el = composerRef.current;
      if (el) {
        el.focus();
        el.setSelectionRange(nextCaret, nextCaret);
      }
    });
  };

  const handleComposerKeyDown = (
    e: React.KeyboardEvent<HTMLTextAreaElement>,
    isCreateDraft: boolean,
    onSubmit: () => void,
  ) => {
    if (mentionAnchor && mentionOptions.length > 0 && !composing(e)) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setMentionIndex((i) => (i + 1) % mentionOptions.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setMentionIndex((i) => (i - 1 + mentionOptions.length) % mentionOptions.length);
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        selectMention(mentionOptions[mentionIndex].handle, isCreateDraft);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setMentionAnchor(null);
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey && !composing(e)) {
      e.preventDefault();
      onSubmit();
    }
  };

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
      setMentionAnchor(null);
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
    const atts = stagedAtts;
    const replySnapshot = replyTarget;
    const targetThread = replySnapshot?.threadId;
    if (!targetHost || !targetRoom || (!body && atts.length === 0) || sending || uploading) return;
    setSending(true);
    setErr(null);
    stickyBottomRef.current = true;
    setMsgDraft("");
    setStagedAtts([]);
    setReplyTarget(null);
    setMentionAnchor(null);
    preSendSeqRef.current = latestSeqRef.current;
    optimisticTextRef.current = body || atts.map((a) => a.name).join(", ");
    awaitingSinceRef.current = Date.now();
    setOptimisticText(optimisticTextRef.current);
    setAwaitingStart(true);
    try {
      const res = await getStore().actions.roomsSend(targetHost, targetRoom, body, {
        ...(targetThread ? { threadId: targetThread } : {}),
        ...(atts.length > 0 ? { attachments: atts } : {}),
      });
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
        setStagedAtts(atts);
        setReplyTarget(replySnapshot);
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

  const continueDiscussion = async (discussionEventId: string) => {
    if (!hostName || !selectedId || continuingId) return;
    setContinuingId(discussionEventId);
    setErr(null);
    try {
      await getStore().actions.roomsContinue(hostName, selectedId, discussionEventId);
      setDriverStatus("working");
      setAwaitingStart(true);
      awaitingSinceRef.current = Date.now();
      await loadRoomDetail();
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    } finally {
      setContinuingId(null);
    }
  };

  const resolvePendingApproval = async (pa: PendingAction, choice: "once" | "deny") => {
    if (!hostName || !selectedId || !pa.request_id || actionBusyKey) return;
    const key = `${pa.task_id}:${pa.request_id}`;
    setActionBusyKey(key);
    setErr(null);
    try {
      await getStore().actions.roomsApprove(hostName, selectedId, {
        member_id: pa.member_id,
        task_id: pa.task_id,
        execution_generation: pa.execution_generation,
        choice,
        request_id: pa.request_id,
      });
      await loadRoomDetail();
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    } finally {
      setActionBusyKey(null);
    }
  };

  const resolvePendingTask = async (pa: PendingAction, verb: "retry" | "discard") => {
    if (!hostName || !selectedId || actionBusyKey) return;
    const key = `${pa.task_id}:${verb}`;
    setActionBusyKey(key);
    setErr(null);
    try {
      const payload = {
        task_id: pa.task_id,
        ...(pa.member_id ? { member_id: pa.member_id } : {}),
        execution_generation: pa.execution_generation,
      };
      if (verb === "retry") {
        await getStore().actions.roomsRetry(hostName, selectedId, payload);
        setDriverStatus("working");
      } else {
        await getStore().actions.roomsDiscard(hostName, selectedId, payload);
      }
      await loadRoomDetail();
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    } finally {
      setActionBusyKey(null);
    }
  };

  const onFilesPicked = async (files: FileList | null) => {
    if (!files || files.length === 0 || !hostName || !selectedId) return;
    setUploading(true);
    setErr(null);
    try {
      const uploaded: RoomAttachment[] = [];
      for (const f of Array.from(files).slice(0, 5)) {
        if (f.size > MAX_UPLOAD_BYTES) {
          setErr(t("rooms.attachTooBig"));
          continue;
        }
        const b64 = await fileToBase64(f);
        const res = await getStore().actions.roomsAttachUpload(hostName, selectedId, {
          name: f.name,
          mime: f.type || "application/octet-stream",
          kind: f.type.startsWith("image/") ? "image" : f.type === "application/pdf" ? "pdf" : "file",
          data_base64: b64,
        });
        if (res.attachment_id) uploaded.push(res);
      }
      if (uploaded.length > 0) setStagedAtts((prev) => [...prev, ...uploaded]);
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const downloadAttachment = async (eventId: string, att: RoomAttachment) => {
    if (!hostName || !selectedId || !eventId) return;
    try {
      const res = await getStore().actions.roomsAttachDownload(hostName, selectedId, eventId, att.attachment_id);
      if (res.data_base64) triggerBase64Download(res.name || att.name, res.mime || att.mime, res.data_base64);
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    }
  };

  const startReplyTo = (ev: RoomEvent) => {
    const user = isUserEvent(ev);
    const handle = !user ? memberHandleMap.get(ev.profile || "") || memberHandleMap.get(ev.member_id || "") : undefined;
    const threadId = ev.thread_id && ev.thread_id !== "main" ? ev.thread_id : `t-${ev.seq}`;
    setReplyTarget({ seq: ev.seq, sender: ev.sender, handle, threadId });
    if (handle) {
      setMsgDraft((prev) => (prev.trim().startsWith(`@${handle}`) ? prev : `@${handle} ${prev}`));
    }
    composerRef.current?.focus();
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

  const routingBadge =
    roomContext.routing === "auto"
      ? t("rooms.routingAuto")
      : roomContext.routing === "lead"
        ? t("rooms.routingBadgeLead", {
            who: memberNameMap.get(roomContext.lead_member_id) || roomContext.lead_member_id || "-",
          })
        : null;

  const renderMentionPopover = (isCreateDraft: boolean) =>
    mentionAnchor && mentionOptions.length > 0 ? (
      <div className="rm-mention-pop" role="listbox" data-testid="room-mention-pop">
        {mentionOptions.map((opt, idx) => (
          <button
            key={opt.handle}
            type="button"
            role="option"
            aria-selected={idx === mentionIndex}
            className={`rm-mention-opt${idx === mentionIndex ? " on" : ""}`}
            onMouseDown={(e) => {
              e.preventDefault();
              selectMention(opt.handle, isCreateDraft);
            }}
            data-testid={`room-mention-opt-${opt.handle}`}
          >
            {opt.isAll ? (
              <span className="rm-mention-all-dot" aria-hidden="true">@</span>
            ) : (
              <Avatar bot={resolveRoomBot(opt.profile || opt.displayName, localBots)} size={18} />
            )}
            <span className="rm-mention-opt-name">{opt.displayName}</span>
            <span className="rm-mention-opt-handle">@{opt.handle}</span>
          </button>
        ))}
      </div>
    ) : null;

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
                <div className="rm-chat-title-row">
                  <span className="rm-chat-title">{selectedRoom.name}</span>
                  {routingBadge && <span className="rm-mode-tag">{routingBadge}</span>}
                  {selectedRoom.origin === "elsewhere" && (
                    <span className="rm-mode-tag" data-testid="room-elsewhere-badge">
                      {t("rooms.elsewhereBadge")}
                    </span>
                  )}
                </div>
                <div className="rm-chat-sub">
                  {roomContext.purpose || t("rooms.members", { list: selectedRoom.members.join(" · ") || "-" })}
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
              <div className="rm-set-wrap">
                <button
                  ref={settingsBtnRef}
                  type="button"
                  className={`pg-btn rm-icon-btn${settingsOpen ? " on" : ""}`}
                  aria-label={t("rooms.settings")}
                  title={t("rooms.settings")}
                  onClick={() => setSettingsOpen((v) => !v)}
                  data-testid="room-settings-btn"
                >
                  <GearIcon size={14} />
                </button>
                {settingsOpen && hostName && (
                  <RoomSettingsPopover
                    roomName={selectedRoom.name}
                    roomMembers={
                      roomMembers.length > 0
                        ? roomMembers
                        : selectedRoom.members.map((m) => ({
                            member_id: m,
                            profile: m,
                            handle: m,
                            display_name: localBots.find((b) => b.name === m)?.display_name ?? m,
                          }))
                    }
                    localBots={localBots}
                    eligibleBots={eligibleBots}
                    canEditMembers={s.roomsCanEditMembers}
                    driverBusy={driverAlive}
                    context={roomContext}
                    routingModes={routingModes}
                    triggerRef={settingsBtnRef}
                    onError={(e) => setErr(errorLine(e, hostLabel))}
                    onUpdateMembers={async (nextMembers) => {
                      const expectedRev = roomRevision ?? selectedRoom.revision ?? 0;
                      try {
                        const updated = await getStore().actions.roomsUpdateMembers(
                          hostName,
                          selectedRoom.room_id,
                          expectedRev,
                          nextMembers,
                        );
                        setRoomRevision(updated.revision);
                        setRoomMembers(updated.room_members);
                        await getStore().actions.loadRooms(hostName, { quiet: true });
                        await loadRoomDetail({ keepErr: false });
                      } catch (e) {
                        await getStore().actions.loadRooms(hostName, { quiet: true });
                        await loadRoomDetail({ keepErr: true });
                        throw e;
                      }
                    }}
                    onRename={async (nextName) => {
                      await getStore().actions.roomsRename(hostName, selectedRoom.room_id, nextName);
                      await getStore().actions.loadRooms(hostName, { quiet: true });
                    }}
                    onSaveContext={async (patch) => {
                      const saved = await getStore().actions.roomsContext(hostName, selectedRoom.room_id, patch);
                      setRoomContext(saved);
                    }}
                    onDisband={async () => {
                      await getStore().actions.roomsDisband(hostName, selectedRoom.room_id);
                      await getStore().actions.loadRooms(hostName, { quiet: true });
                    }}
                    onClose={() => setSettingsOpen(false)}
                  />
                )}
              </div>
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
                  autoCapitalize="off"
                  autoCorrect="off"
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
              <div className="rm-composer-stack">
                {renderMentionPopover(true)}
                <div className={`rm-composer-box${firstMsgDraft.trim() ? " has" : ""}`}>
                  <div className="rm-composer-in">
                    <textarea
                      ref={composerRef}
                      rows={1}
                      className="rm-composer-input"
                      autoCapitalize="off"
                      autoCorrect="off"
                      value={firstMsgDraft}
                      onChange={(e) => {
                        setFirstMsgDraft(e.target.value);
                        syncMentionFromCaret(e.target.value, e.target.selectionStart);
                      }}
                      onClick={(e) => syncMentionFromCaret(e.currentTarget.value, e.currentTarget.selectionStart)}
                      onKeyUp={(e) => {
                        if (!["ArrowUp", "ArrowDown", "Enter", "Tab", "Escape"].includes(e.key)) {
                          syncMentionFromCaret(e.currentTarget.value, e.currentTarget.selectionStart);
                        }
                      }}
                      onKeyDown={(e) =>
                        handleComposerKeyDown(e, true, () => {
                          if (canCreate && firstMsgDraft.trim()) void create(firstMsgDraft);
                        })
                      }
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
                    <div className="rm-empty-sub">{roomContext.purpose || t("rooms.sendPh")}</div>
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
                          <span>
                            {ev.kind === "room.assignment"
                              ? t("rooms.assignedTo", { names })
                              : t("rooms.routedTo", { names })}
                          </span>
                        </div>
                      );
                    }
                    if (ev.kind === "room.continued") {
                      return (
                        <div key={key} className="rm-sys-pill muted" data-testid={`room-sys-${ev.seq}`}>
                          <span>{t("rooms.continued")}</span>
                        </div>
                      );
                    }
                    if (ev.kind === "members.updated" || ev.kind === "room.members_updated" || ev.kind === "members.changed") {
                      const names = (ev.member_ids ?? []).map((id) => memberNameMap.get(id) || id).join(", ");
                      return (
                        <div key={key} className="rm-sys-pill muted" data-testid={`room-sys-${ev.seq}`}>
                          <span>{ev.text.trim() || (names ? t("rooms.membersUpdated", { names }) : t("rooms.membersUpdatedPlain"))}</span>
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
                      const did = ev.discussion_event_id || "";
                      const alreadyContinued = !!did && (continuedLatestSeqByDiscussion.get(did) ?? 0) > ev.seq;
                      return (
                        <div key={key} className="rm-sys-pill warn" data-testid={`room-sys-${ev.seq}`}>
                          <span>{t("rooms.bounded")}</span>
                          {did && !alreadyContinued && !driverAlive && (
                            <button
                              type="button"
                              className="rm-continue-btn"
                              disabled={continuingId === did}
                              onClick={() => void continueDiscussion(did)}
                              data-testid="room-continue-btn"
                            >
                              {t("rooms.continue")}
                            </button>
                          )}
                        </div>
                      );
                    }
                    const user = isUserEvent(ev);
                    const botKey = resolveRoomBot(ev.profile || ev.sender, localBots);
                    const subThread = !!ev.thread_id && ev.thread_id !== "main";
                    return (
                      <div key={key} className={`rm-msg${user ? " u" : " b"}`} data-testid={`room-msg-${ev.seq}`}>
                        {!user && <Avatar bot={botKey} size={26} />}
                        <div className="rm-bubble-wrap">
                          <div className={`rm-sender-row${user ? " u" : ""}`}>
                            {!user && <span className="rm-sender">{ev.sender}</span>}
                            {typeof ev.round_index === "number" && ev.round_index > 0 && (
                              <span className="rm-round-tag">R{ev.round_index + 1}</span>
                            )}
                            {subThread && <span className="rm-round-tag">{t("rooms.threadTag")}</span>}
                            <span className="rm-msg-acts">
                              <button
                                type="button"
                                className="rm-copy-btn"
                                onClick={() => startReplyTo(ev)}
                                data-testid={`room-reply-${ev.seq}`}
                              >
                                {t("rooms.reply")}
                              </button>
                              {!user && (
                                <button
                                  type="button"
                                  className="rm-copy-btn"
                                  onClick={() => copyText(ev.seq, ev.text)}
                                  aria-label={t("rooms.copyLabel")}
                                >
                                  {copiedSeq === ev.seq ? "✓" : t("rooms.copy")}
                                </button>
                              )}
                            </span>
                          </div>
                          <div className={`rm-bubble${user ? "" : " md"}`}>
                            {user ? (
                              splitMentions(ev.text, knownHandles).map((seg, i) =>
                                seg.mention ? (
                                  <span key={i} className="rm-mention-hi">
                                    {seg.text}
                                  </span>
                                ) : (
                                  <span key={i}>{seg.text}</span>
                                ),
                              )
                            ) : (
                              <Markdown text={ev.text} allowImages={false} />
                            )}
                            {ev.attachments && ev.attachments.length > 0 && (
                              <div className="rm-att-list">
                                {ev.attachments.map((att) => (
                                  <button
                                    key={att.attachment_id}
                                    type="button"
                                    className="rm-att-chip"
                                    onClick={() => ev.event_id && void downloadAttachment(ev.event_id, att)}
                                  >
                                    <span>{att.name}</span>
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })
                )}

                {optimisticText && (
                  <div className="rm-msg u is-optimistic" data-testid="room-msg-optimistic">
                    <div className="rm-bubble-wrap">
                      <div className="rm-bubble">
                        {splitMentions(optimisticText, knownHandles).map((seg, i) =>
                          seg.mention ? (
                            <span key={i} className="rm-mention-hi">
                              {seg.text}
                            </span>
                          ) : (
                            <span key={i}>{seg.text}</span>
                          ),
                        )}
                      </div>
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
                          const metaParts = [roundText, elapsed].filter(Boolean);
                          return (
                            <div key={act.member_id} className="rm-live-row" data-testid={`room-act-${act.member_id}`}>
                              <LiveRing on size={26} gap={2} seed={act.member_id}>
                                <Avatar bot={resolveRoomBot(act.profile || act.display_name, localBots)} size={26} />
                              </LiveRing>
                              <div className="rm-live-line">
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
                                {metaParts.length > 0 && (
                                  <span className="rm-live-meta">{metaParts.join(" · ")}</span>
                                )}
                              </div>
                            </div>
                          );
                        })}
                        {queuedActs.length > 0 && (
                          <div className="rm-live-queue">
                            <span className="rm-live-qlabel">{t("rooms.upNext")}</span>
                            <span className="rm-live-qnames">{queuedActs.map((q) => q.display_name).join(", ")}</span>
                          </div>
                        )}
                      </div>
                    ) : driverStatus === "blocked" ? (
                      <div className="rm-live-row rm-live-row-indent">
                        <span className="rm-live-dot blocked" aria-hidden="true" />
                        <span className="rm-live-action">
                          {pendingActions.length > 0
                            ? t("rooms.blockedWaiting", { count: pendingActions.length })
                            : t("rooms.blockedIdle")}
                        </span>
                      </div>
                    ) : (
                      <div className="rm-live-row rm-live-row-indent">
                        <LiveRing on size={8} gap={2} seed={selectedId || "room"}>
                          <span className="rm-live-ring-c" />
                        </LiveRing>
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

            {pendingActions.length > 0 && (
              <div className="rm-pending-stack" data-testid="room-pending-actions">
                {pendingActions.map((pa, i) => {
                  const isApproval = !!pa.request_id;
                  const busy = !!actionBusyKey && actionBusyKey.startsWith(`${pa.task_id}:`);
                  return (
                    <div key={`${pa.task_id}-${pa.request_id || i}`} className="rm-pending-card">
                      <Avatar bot={resolveRoomBot(pa.member_id || pa.display_name, localBots)} size={22} />
                      <div className="rm-pending-copy">
                        <div className="rm-pending-who">{pa.display_name}</div>
                        <div className="rm-pending-desc">{pa.command || pa.description || pa.reason || t("rooms.blockedIdle")}</div>
                      </div>
                      <div className="rm-pending-acts">
                        {isApproval ? (
                          <>
                            <button
                              type="button"
                              className="pg-btn pri"
                              disabled={busy}
                              onClick={() => void resolvePendingApproval(pa, "once")}
                              data-testid="room-approve-once"
                            >
                              {t("rooms.allowOnce")}
                            </button>
                            <button
                              type="button"
                              className="pg-btn danger"
                              disabled={busy}
                              onClick={() => void resolvePendingApproval(pa, "deny")}
                              data-testid="room-approve-deny"
                            >
                              {t("rooms.deny")}
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="pg-btn pri"
                              disabled={busy}
                              onClick={() => void resolvePendingTask(pa, "retry")}
                              data-testid="room-retry-btn"
                            >
                              {t("rooms.retry")}
                            </button>
                            {!pa.task_id.startsWith("prepare-stall:") && (
                              <button
                                type="button"
                                className="pg-btn"
                                disabled={busy}
                                onClick={() => void resolvePendingTask(pa, "discard")}
                                data-testid="room-discard-btn"
                              >
                                {t("rooms.discard")}
                              </button>
                            )}
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <div className="rm-composer">
              <div className="rm-composer-stack">
                {renderMentionPopover(false)}
                <div className={`rm-composer-box${msgDraft.trim() || stagedAtts.length > 0 ? " has" : ""}`}>
                  {(replyTarget || stagedAtts.length > 0 || uploading) && (
                    <div className="rm-composer-meta">
                      {replyTarget && (
                        <span className="rm-reply-chip" data-testid="room-reply-banner">
                          <span>{t("rooms.replyingTo", { who: replyTarget.sender })}</span>
                          <button
                            type="button"
                            className="rm-chip-x"
                            onClick={() => setReplyTarget(null)}
                            aria-label={t("page.cancel")}
                          >
                            ×
                          </button>
                        </span>
                      )}
                      {stagedAtts.map((att) => (
                        <span key={att.attachment_id} className="rm-att-chip staged">
                          <span>{att.name}</span>
                          <button
                            type="button"
                            className="rm-chip-x"
                            onClick={() => setStagedAtts((prev) => prev.filter((x) => x.attachment_id !== att.attachment_id))}
                            aria-label={t("page.cancel")}
                          >
                            ×
                          </button>
                        </span>
                      ))}
                      {uploading && <span className="rm-att-chip muted">{t("rooms.uploading")}</span>}
                    </div>
                  )}
                  <div className="rm-composer-in">
                    <input
                      ref={fileInputRef}
                      type="file"
                      multiple
                      className="vh"
                      onChange={(e) => void onFilesPicked(e.target.files)}
                    />
                    <button
                      type="button"
                      className="rm-attach-btn"
                      disabled={uploading}
                      onClick={() => fileInputRef.current?.click()}
                      aria-label={t("rooms.attach")}
                      title={t("rooms.attach")}
                      data-testid="room-attach-btn"
                    >
                      <PlusIcon size={15} />
                    </button>
                    <textarea
                      ref={composerRef}
                      rows={1}
                      className="rm-composer-input"
                      autoCapitalize="off"
                      autoCorrect="off"
                      value={msgDraft}
                      onChange={(e) => {
                        setMsgDraft(e.target.value);
                        syncMentionFromCaret(e.target.value, e.target.selectionStart);
                      }}
                      onClick={(e) => syncMentionFromCaret(e.currentTarget.value, e.currentTarget.selectionStart)}
                      onKeyUp={(e) => {
                        if (!["ArrowUp", "ArrowDown", "Enter", "Tab", "Escape"].includes(e.key)) {
                          syncMentionFromCaret(e.currentTarget.value, e.currentTarget.selectionStart);
                        }
                      }}
                      onKeyDown={(e) => handleComposerKeyDown(e, false, () => void send())}
                      placeholder={t("rooms.sendPh")}
                      aria-label={t("rooms.sendPh")}
                      data-testid="room-msg-input"
                    />
                    <button
                      type="button"
                      className="rm-send-btn"
                      disabled={sending || uploading || (!msgDraft.trim() && stagedAtts.length === 0)}
                      onClick={() => void send()}
                      data-testid="room-send-btn"
                    >
                      {t("rooms.send")}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
