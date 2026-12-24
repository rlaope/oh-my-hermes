import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties, type PointerEvent as ReactPointerEvent } from "react";
import type { Bot, OpMap } from "../lib/protocol";
import { composing } from "../lib/ime";
import { getStore, pickRoomHost, selectSidebarBots, useStore, type Actions, type AppState } from "../state/store";
import { t, type Lang } from "../i18n";
import { Avatar, GearIcon, LiveRing, PlusIcon, Popover } from "../ui";
import { PoseAvatar } from "../ui/LiveAvatar";
import { poseForTool } from "../state/avatarScene";
import { PageBack } from "../app/PageBack";
import { useNarrow } from "../app/narrow";
import { useLayoutConfig } from "../layout/layoutConfig";
import { Markdown } from "../chat/parts/Markdown";
import { filesFromTransfer, useDropZone } from "../chat/parts/Attach";
import "../chat/parts/attach.css";
import { OPEN_ROOM_SETTINGS_EVENT, resolveRoomBot, takePendingRoomSettings } from "../sidebar/RoomsSection";
import { cancelRoomDraftRestore, getDraft, onDraftChange, roomDraftKey, setDraft } from "../app/drafts";
import { forgetScroll, getScroll, readingId, rememberScroll, restoreScroll, roomScrollKey, type SavedScroll } from "../chat/parts/scrollMemory";
import { errorLine } from "./kit";
import { DotsIcon } from "./icons";
import { activeMentionAt, applyMention, filterMentionOptions, splitMentions, type ActiveMention } from "./roomMentions";
import { RoomHistory } from "./RoomHistory";
import { RoomSettingsPopover } from "./RoomSettingsPopover";
import {
  affectsRoom, createRoomRefresh, emptyRoomTimeline, isTurnOutcomeEvent, isUserEvent,
  mergeRoomTimeline, readRoomDetail, sameMembers, type RoomEvent,
} from "./roomLog";
import type { AgentRun } from "../lib/runs";
import type { KanbanBoardRead } from "../lib/kanbanBoard";
import { readBoard, readNamedBoard, useBoard } from "../items/board";
import { poolWaitFor } from "../settings/accounts/poolWait";
import {
  buildRoomBoard,
  isRiskyApproval,
  matchesRoomOrigin,
  readRoomBoardSlug,
  readRoomSplitPref,
  summarizeRoomBoard,
  writeRoomBoardSlug,
  writeRoomSplitPref,
} from "./roomWorkspace/roomBoardModel";
import { setRoomBoardSummary } from "./roomWorkspace/roomBoardStore";
import { RoomMemoryCard } from "./roomWorkspace/RoomMemoryCard";
import { RoomBoard } from "./roomWorkspace/RoomBoard";
import { RoomWorkbenches } from "./roomWorkspace/RoomWorkbenches";
import "./roomWorkspace/roomWorkspace.css";

type MemberActivity = NonNullable<OpMap["rooms.state"]["result"]["member_activity"]>[number];
type RoomMemberMeta = NonNullable<OpMap["rooms.state"]["result"]["room_members"]>[number];
type RoomContext = NonNullable<OpMap["rooms.state"]["result"]["context"]>;
type PendingAction = NonNullable<OpMap["rooms.state"]["result"]["pending_actions"]>[number];
type RoomAttachment = NonNullable<OpMap["rooms.send"]["params"]["attachments"]>[number];

const DEFAULT_CONTEXT: RoomContext = { purpose: "", notes: "", routing: "everyone", lead_member_id: "" };
const MAX_UPLOAD_BYTES = 4 * 1024 * 1024;
// Split-room chat column: the CSS default is 420px; a dragged width is stored as a bounded pixel value.
const ROOM_CHAT_W_KEY = "omher.roomChatW";
const ROOM_CHAT_MIN_W = 300;
const ROOM_CHAT_MAX_W = 560;

function readRoomChatWidth(): number | null {
  try {
    if (typeof localStorage === "undefined") return null;
    const raw = Number(localStorage.getItem(ROOM_CHAT_W_KEY));
    return Number.isFinite(raw) && raw >= ROOM_CHAT_MIN_W && raw <= ROOM_CHAT_MAX_W ? raw : null;
  } catch {
    return null;
  }
}

const roomRowId = (ev: RoomEvent) => readingId(ev.event_id || String(ev.seq));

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

// Incremental pages keep old event objects. Only new or amended messages need new bubbles,
// unless a visible input (language, mention handles, member identity or copy state) changed.
const RoomMessage = memo(function RoomMessage({
  ev, localBots, knownHandles, language, copied, copyText, startReplyTo, downloadAttachment,
}: {
  ev: RoomEvent;
  localBots: readonly Bot[];
  knownHandles: ReadonlySet<string>;
  language: Lang;
  copied: boolean;
  copyText: (seq: number, text: string) => void;
  startReplyTo: (ev: RoomEvent) => void;
  downloadAttachment: (eventId: string, att: RoomAttachment) => Promise<void>;
}) {
  const user = isUserEvent(ev);
  const botKey = user ? "" : resolveRoomBot(ev.profile || ev.sender, localBots);
  const subThread = !!ev.thread_id && ev.thread_id !== "main";
  return (
    <div className={`rm-msg${user ? " u" : " b"}`} data-reading-id={roomRowId(ev)} data-testid={`room-msg-${ev.seq}`}>
      {!user && <Avatar bot={botKey} size={26} />}
      <div className="rm-bubble-wrap">
        <div className={`rm-sender-row${user ? " u" : ""}`}>
          {!user && <span className="rm-sender">{ev.sender}</span>}
          {typeof ev.round_index === "number" && ev.round_index > 0 && (
            <span className="rm-round-tag">R{ev.round_index + 1}</span>
          )}
          {subThread && <span className="rm-round-tag">{t("rooms.threadTag", undefined, language)}</span>}
          <span className="rm-msg-acts">
            <button
              type="button"
              className="rm-copy-btn"
              onClick={() => startReplyTo(ev)}
              data-testid={`room-reply-${ev.seq}`}
            >
              {t("rooms.reply", undefined, language)}
            </button>
            {!user && (
              <button
                type="button"
                className="rm-copy-btn"
                onClick={() => copyText(ev.seq, ev.text)}
                aria-label={t("rooms.copyLabel", undefined, language)}
              >
                {copied ? "✓" : t("rooms.copy", undefined, language)}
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
});

/** Single-pane hosted Multi-Bot Rooms workspace backed by Hermes `groups.*` RPCs (rule 87).
 *  Room switching lives in the main left sidebar (`RoomsSection`), eliminating double sidebars. */
export function RoomsPage() {
  const s = useStore();
  return <RoomWorkspace
    bots={s.bots} sidebarBots={selectSidebarBots(s)} ui={s.ui} openRooms={s.openRooms}
    rooms={s.rooms} roomsSeatable={s.roomsSeatable} roomsLoaded={s.roomsLoaded}
    roomsCanEditMembers={s.roomsCanEditMembers}
  />;
}

// Background bot tokens update the global store. The room subscribes to its
// own bridge events below and only needs these stable parts of that snapshot.
type RoomProps = Pick<AppState, "bots" | "ui" | "rooms" | "roomsSeatable" | "roomsLoaded" | "roomsCanEditMembers">
  & Pick<Actions, "openRooms"> & { sidebarBots: Bot[] };

const RoomWorkspace = memo(function RoomWorkspace(s: RoomProps) {
  const localBots = useMemo(() => s.bots.filter((b) => !b.host), [s.bots]);
  const sidebarBots = s.sidebarBots;
  const sidebarNames = useMemo(() => new Set(sidebarBots.map((b) => b.name)), [sidebarBots]);
  const hostBot = useMemo(() => pickRoomHost(s.bots), [s.bots]);
  const hostName = hostBot?.name ?? null;
  const hostLabel = hostBot?.display_name ?? hostBot?.name ?? "Hermes";

  const rooms = s.rooms;
  const seatable = s.roomsSeatable;
  const selectedId = s.ui.roomId;
  const creating = s.ui.roomsCreating;
  const scrollKey = !creating && selectedId ? roomScrollKey(hostName, selectedId) : null;

  const layout = useLayoutConfig();
  const narrow = useNarrow();
  const [showAllBots, setShowAllBots] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const pendingSettingsRoomRef = useRef<string | null>(null);
  const [splitOpen, setSplitOpen] = useState<boolean>(() => readRoomSplitPref());
  // null = the CSS default (420px, roomWorkspace.css); a number only when the person dragged the splitter
  const [chatWidth, setChatWidth] = useState<number | null>(() => readRoomChatWidth());
  const [resizingSplit, setResizingSplit] = useState(false);
  const [narrowTab, setNarrowTab] = useState<"chat" | "board">("chat");
  const [linkedBoardSlug, setLinkedBoardSlug] = useState<string | null>(() =>
    selectedId ? readRoomBoardSlug(selectedId) : null,
  );
  const defaultBoardRead = useBoard();
  const [namedBoardRead, setNamedBoardRead] = useState<KanbanBoardRead | null>(null);
  const namedBoardSeq = useRef(0);
  const [runsByBot, setRunsByBot] = useState<Record<string, AgentRun[]>>({});
  const [memRefreshToken, setMemRefreshToken] = useState(0);
  const prevMemRoomTimeline = useRef<{ roomId: string | null; len: number }>({ roomId: null, len: 0 });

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
  const [{ items: timelineItems, continued: continuedLatestSeqByDiscussion }, setTimeline] = useState(emptyRoomTimeline);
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
  // Read the selected room's text during render. There is no frame with the previous room's draft.
  const draftKey = !creating && selectedId ? roomDraftKey(selectedId) : null;
  const msgDraft = useSyncExternalStore(onDraftChange, () => draftKey ? getDraft(draftKey) : "");
  const setMsgDraft = useCallback((value: string | ((prev: string) => string)) => {
    if (draftKey) setDraft(draftKey, typeof value === "function" ? value(getDraft(draftKey)) : value);
  }, [draftKey]);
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
  const [actionBusy, setActionBusy] = useState(false);
  const [continuingId, setContinuingId] = useState<string | null>(null);
  const [copiedSeq, setCopiedSeq] = useState<number | null>(null);
  const [nowSec, setNowSec] = useState(() => Date.now() / 1000);
  // bumped whenever the selected room changes, so the scroll layout effect runs again for the reset timeline
  const [roomEpoch, setRoomEpoch] = useState(0);

  const timelineRef = useRef<HTMLDivElement>(null);
  const chatRef = useRef<HTMLDivElement>(null);
  const copyRef = useRef<symbol | null>(null);
  const copyTimerRef = useRef<number | undefined>(undefined);
  const lastScrollTop = useRef(0);
  const lastPull = useRef(0);
  const nameInputRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const uploadRef = useRef<symbol | null>(null);
  const sendRef = useRef<symbol | null>(null);
  const mainRef = useRef<HTMLElement>(null);
  const settingsBtnRef = useRef<HTMLButtonElement>(null);
  const moreBtnRef = useRef<HTMLButtonElement>(null);
  const closeMore = useCallback((why: "escape" | "outside") => {
    setMoreOpen(false);
    if (why === "escape") moreBtnRef.current?.focus();
  }, []);
  const stickyBottomRef = useRef(true);
  const initialScrolledRef = useRef(false);
  // a reading position still to be restored once the returned-to room's timeline has its rows laid out
  const pendingRestoreRef = useRef<(SavedScroll & { key: string }) | null>(null);
  // the room-reset effect has run for this mount; before that the saved entry must not be overwritten by a first paint
  const roomReadyRef = useRef<string | null>(null);

  // Only the active room advances this cursor. A send remembers where to look for its reply.
  const latestSeqRef = useRef(0);
  const preSendSeqRef = useRef(0);
  const optimisticTextRef = useRef<string | null>(null);
  const awaitingSinceRef = useRef(0);
  const autoSeededRef = useRef(false);
  const pendingFirstMsgRef = useRef<{ roomId: string; text: string } | null>(null);
  const failedFirstByRoomRef = useRef(new Map<string, string>());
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

  const { load: loadRoomDetail, cancel: cancelRoomDetail } = useMemo(
    () => createRoomRefresh(async (opts, current) => {
      const targetHost = hostName;
      const targetRoom = selectedId;
      const here = () => current() && activeRef.current.host === targetHost &&
        activeRef.current.roomId === targetRoom && !activeRef.current.creating;
      if (!targetHost || !targetRoom || !here()) return;
      if (opts.showBusy) setLoading(true);
      try {
        const since = opts.full ? 0 : latestSeqRef.current;
        const detail = await readRoomDetail(getStore().actions, targetHost, targetRoom, since, here);
        if (!detail || !here()) return;
        const { state: st, events: allIncoming, cursor } = detail;
        // A full reload replaces the log, including its cursor if the room was reset.
        latestSeqRef.current = cursor;
        if (!opts.keepErr) setErr(null);
        setDriverStatus(st.driver_status);
        setMemberActivity(st.member_activity ?? []);
        if (typeof st.revision === "number") setRoomRevision(st.revision);
        const members = st.room_members;
        if (members) setRoomMembers((prev) => sameMembers(prev, members) ? prev : members);
        if (st.context) setRoomContext(st.context);
        if (st.routing_modes && st.routing_modes.length > 0) setRoutingModes(st.routing_modes);
        setMaxRounds(st.max_rounds ?? null);
        setLastError(st.last_error ?? null);
        setPendingActions(st.pending_actions ?? []);
        setChangeEvents(!!st.change_events);

        if (opts.full) {
          setTimeline(mergeRoomTimeline(emptyRoomTimeline(), allIncoming));
          if (allIncoming.length === 0 && pendingRestoreRef.current?.key === roomScrollKey(targetHost, targetRoom)) {
            // an empty room has no reading position to put back: follow the bottom when messages arrive
            pendingRestoreRef.current = null;
            stickyBottomRef.current = true;
          }
        } else if (allIncoming.length > 0) {
          setTimeline((prev) => mergeRoomTimeline(prev, allIncoming));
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
        if (!here()) return;
        setErr(errorLine(e, hostLabel));
      } finally {
        if (opts.showBusy && here()) setLoading(false);
      }
    }),
    [hostName, hostLabel, selectedId],
  );

  // Only fetch rooms once if store hasn't loaded them yet (avoids duplicate handshake on open).
  useEffect(() => {
    if (!s.roomsLoaded) void refreshRooms();
  }, [s.roomsLoaded, refreshRooms]);

  // Observe each push directly: React may batch a change to this room and one to a different room.
  useEffect(() => {
    if (!hostName || !selectedId || creating) return;
    const store = getStore();
    return store.actions.onBridgeEvent((ev) => {
      if (ev.event === "rooms.changed" && affectsRoom(ev, selectedId, store.getState().bots)) void loadRoomDetail();
    });
  }, [hostName, selectedId, creating, loadRoomDetail]);

  // Leaving the room invalidates pending actions even if we return before they finish.
  useLayoutEffect(() => {
    setCopiedSeq(null);
    setStagedAtts([]);
    setUploading(false);
    if (fileInputRef.current) fileInputRef.current.value = "";
    return () => {
      copyRef.current = null;
      window.clearTimeout(copyTimerRef.current);
      uploadRef.current = null;
      sendRef.current = null;
    };
  }, [hostName, selectedId, creating]);

  useEffect(() => {
    latestSeqRef.current = 0;
    const saved = scrollKey ? getScroll(scrollKey) : undefined;
    pendingRestoreRef.current = scrollKey && saved && !saved.pinned ? { ...saved, key: scrollKey } : null;
    initialScrolledRef.current = false;
    lastScrollTop.current = lastPull.current = 0;
    stickyBottomRef.current = !pendingRestoreRef.current;
    roomReadyRef.current = scrollKey;
    setRoomEpoch((n) => n + 1);
    if ((pendingSettingsRoomRef.current && pendingSettingsRoomRef.current === selectedId) || takePendingRoomSettings(selectedId)) {
      pendingSettingsRoomRef.current = null;
      setSettingsOpen(true);
    } else {
      setSettingsOpen(false);
    }
    setReplyTarget(null);
    setMentionAnchor(null);

    const pendingFirst =
      !creating && selectedId && pendingFirstMsgRef.current?.roomId === selectedId
        ? pendingFirstMsgRef.current
        : null;
    if (pendingFirst) pendingFirstMsgRef.current = null;

    const stashedFail = !creating && selectedId ? failedFirstByRoomRef.current.get(selectedId) ?? null : null;
    if (stashedFail && selectedId) failedFirstByRoomRef.current.delete(selectedId);

    setTimeline(emptyRoomTimeline());
    setMemberActivity([]);
    setRoomMembers([]);
    setRoomRevision(null);
    setRoomContext(DEFAULT_CONTEXT);
    setMaxRounds(null);
    setLastError(null);
    setPendingActions([]);
    setChangeEvents(false);
    preSendSeqRef.current = 0;
    setErr(stashedFail);
    setLoading(false);

    if (pendingFirst && hostName) {
      const targetHost = hostName;
      const targetRoom = pendingFirst.roomId;
      const request = Symbol();
      sendRef.current = request;
      optimisticTextRef.current = pendingFirst.text;
      awaitingSinceRef.current = Date.now();
      setOptimisticText(pendingFirst.text);
      setDriverStatus("working");
      setAwaitingStart(true);
      setSending(true);
      void (async () => {
        try {
          const res = await getStore().actions.roomsSend(targetHost, targetRoom, pendingFirst.text);
          if (!res.accepted) throw new Error(t("botmsg.notSent"));
          if (sendRef.current !== request) return;
          if (!res.driver_started) {
            awaitingSinceRef.current = 0;
            setAwaitingStart(false);
          }
          await loadRoomDetail({ full: true });
        } catch (e) {
          const errText = errorLine(e, hostLabel);
          if (sendRef.current === request) {
            optimisticTextRef.current = null;
            awaitingSinceRef.current = 0;
            setOptimisticText(null);
            setAwaitingStart(false);
            setDriverStatus("idle");
            setErr(errText);
            void loadRoomDetail({ full: true, keepErr: true });
          } else {
            failedFirstByRoomRef.current.set(targetRoom, errText);
          }
        } finally {
          if (sendRef.current === request) {
            sendRef.current = null;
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
    return cancelRoomDetail;
  }, [loadRoomDetail, cancelRoomDetail, creating, selectedId, hostName, hostLabel, scrollKey]);

  const driverAlive =
    driverStatus === "working" || driverStatus === "blocked" || memberActivity.length > 0 || awaitingStart;
  useEffect(() => {
    if (!hostName || !selectedId || creating || !driverAlive) return;
    setNowSec(Date.now() / 1000);
    // When gateway pushes live `groups.changed` events, keep a gentle 5s backstop; otherwise poll every 1s.
    const pollMs = changeEvents ? 5000 : 1000;
    const poll = window.setInterval(() => {
      void loadRoomDetail({ poll: true });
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

  // A smooth pull also fires scroll events while still far from the bottom. Only a
  // move back up releases the tail. During a burst, settle before the next paint
  // instead of continually restarting an unfinished animation.
  useLayoutEffect(() => {
    const el = timelineRef.current;
    if (!el || !scrollKey || roomReadyRef.current !== scrollKey) return;
    const pending = pendingRestoreRef.current;
    if (scrollKey && pending?.key === scrollKey) {
      // a room left while reading older messages: put the view back there once its rows exist, and stay off the tail
      if (timelineItems.length > 0) {
        restoreScroll(el, pending);
        lastScrollTop.current = el.scrollTop;
        stickyBottomRef.current = el.scrollHeight - el.clientHeight - el.scrollTop < 80;
        initialScrolledRef.current = true;
        pendingRestoreRef.current = null;
        rememberScroll(scrollKey, el, stickyBottomRef.current);
      }
      return;
    }
    if (!stickyBottomRef.current) return;
    const initial = !initialScrolledRef.current;
    if (timelineItems.length) initialScrolledRef.current = true;
    const top = el.scrollHeight;
    const gap = top - el.scrollTop - el.clientHeight;
    if (gap < 1) {
      if (timelineItems.length) rememberScroll(scrollKey, el, true);
      return;
    }
    const now = performance.now();
    const instant = initial || gap > el.clientHeight || now - lastPull.current < 250 ||
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    lastPull.current = now;
    el.scrollTo({ top, behavior: instant ? "instant" : "smooth" });
    lastScrollTop.current = el.scrollTop;
    if (timelineItems.length) rememberScroll(scrollKey, el, true);
  }, [timelineItems.length, memberActivity.length, awaitingStart, optimisticText, roomEpoch]);

  // Mount the saved page immediately, including when old pages would otherwise be spacers.
  const initialRoomRow = useCallback(() => {
    const anchor = pendingRestoreRef.current?.anchor;
    return anchor ? timelineItems.findIndex((ev) => roomRowId(ev) === anchor) : -1;
  }, [timelineItems]);

  const onTimelineScroll = () => {
    const el = timelineRef.current;
    if (!el || !scrollKey || roomReadyRef.current !== scrollKey) return;
    // the pending restore has not been laid out yet: scrolls from the room reset are not the person's reading
    if (scrollKey && pendingRestoreRef.current?.key === scrollKey) return;
    const top = el.scrollTop;
    if (el.scrollHeight - top - el.clientHeight < 80) stickyBottomRef.current = true;
    else if (top < lastScrollTop.current) stickyBottomRef.current = false;
    lastScrollTop.current = top;
    if (timelineItems.length) rememberScroll(scrollKey, el, stickyBottomRef.current);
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
    const request = Symbol();
    sendRef.current = request;
    setSending(true);
    setErr(null);
    // A send made before rooms.log returns supersedes the saved reading position.
    pendingRestoreRef.current = null;
    forgetScroll(roomScrollKey(targetHost, targetRoom));
    stickyBottomRef.current = true;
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
        onRestore: () => {
          if (sendRef.current !== request) return;
          setStagedAtts(atts);
          setReplyTarget(replySnapshot);
        },
      });
      if (sendRef.current !== request) return;
      if (!res.accepted) throw new Error(t("botmsg.notSent"));
      if (res.driver_started) {
        setDriverStatus("working");
      } else {
        awaitingSinceRef.current = 0;
        setAwaitingStart(false);
      }
      await loadRoomDetail();
    } catch (e) {
      if (sendRef.current === request) {
        optimisticTextRef.current = null;
        awaitingSinceRef.current = 0;
        setOptimisticText(null);
        setAwaitingStart(false);
        setErr(errorLine(e, hostLabel));
      }
    } finally {
      if (sendRef.current === request) {
        sendRef.current = null;
        setSending(false);
      }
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

  const continueDiscussion = useCallback(async (discussionEventId: string) => {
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
  }, [hostName, selectedId, continuingId, hostLabel, loadRoomDetail]);

  const resolvePendingApproval = async (pa: PendingAction, choice: "once" | "deny") => {
    if (!hostName || !selectedId || !pa.request_id || actionBusy) return;
    setActionBusy(true);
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
      setActionBusy(false);
    }
  };

  const resolvePendingTask = async (pa: PendingAction, verb: "retry" | "discard") => {
    if (!hostName || !selectedId || actionBusy) return;
    setActionBusy(true);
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
      setActionBusy(false);
    }
  };

  const onFilesPicked = async (files: FileList | File[] | null) => {
    if (!files || files.length === 0 || !hostName || !selectedId || creating || uploadRef.current) return;
    cancelRoomDraftRestore(selectedId);
    const batch = Symbol();
    uploadRef.current = batch;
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
        if (uploadRef.current !== batch) return;
        const res = await getStore().actions.roomsAttachUpload(hostName, selectedId, {
          name: f.name,
          mime: f.type || "application/octet-stream",
          kind: f.type.startsWith("image/") ? "image" : f.type === "application/pdf" ? "pdf" : "file",
          data_base64: b64,
        });
        if (uploadRef.current !== batch) return;
        if (res.attachment_id) uploaded.push(res);
      }
      if (uploaded.length > 0) setStagedAtts((prev) => [...prev, ...uploaded]);
    } catch (e) {
      if (uploadRef.current === batch) setErr(errorLine(e, hostLabel));
    } finally {
      if (uploadRef.current === batch) {
        uploadRef.current = null;
        setUploading(false);
        if (fileInputRef.current) fileInputRef.current.value = "";
      }
    }
  };

  // Dragging files anywhere over the room shows the same "Drop to attach" overlay as a 1:1 chat; dropping stages
  // them through the same upload path as the + button.
  const dropOverlay = useDropZone(
    mainRef,
    !!hostName && !!selectedId && !showCreate && !uploading,
    (files) => void onFilesPicked(files),
  );

  const downloadAttachment = useCallback(async (eventId: string, att: RoomAttachment) => {
    if (!hostName || !selectedId || !eventId) return;
    try {
      const res = await getStore().actions.roomsAttachDownload(hostName, selectedId, eventId, att.attachment_id);
      if (res.data_base64) triggerBase64Download(res.name || att.name, res.mime || att.mime, res.data_base64);
    } catch (e) {
      setErr(errorLine(e, hostLabel));
    }
  }, [hostName, selectedId, hostLabel]);

  const startReplyTo = useCallback((ev: RoomEvent) => {
    const user = isUserEvent(ev);
    const handle = !user ? memberHandleMap.get(ev.profile || "") || memberHandleMap.get(ev.member_id || "") : undefined;
    const threadId = ev.thread_id && ev.thread_id !== "main" ? ev.thread_id : `t-${ev.seq}`;
    setReplyTarget({ seq: ev.seq, sender: ev.sender, handle, threadId });
    // A reply without a mention also supersedes a pending send's draft.
    setMsgDraft((prev) => handle && !prev.trim().startsWith(`@${handle}`) ? `@${handle} ${prev}` : prev);
    composerRef.current?.focus();
  }, [memberHandleMap, setMsgDraft]);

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

  const copyText = useCallback((seq: number, text: string) => {
    const request = Symbol();
    copyRef.current = request;
    window.clearTimeout(copyTimerRef.current);
    setCopiedSeq(null);
    let write: Promise<void> | undefined;
    try {
      write = navigator.clipboard?.writeText(text);
    } catch {
      return;
    }
    if (!write || typeof write.then !== "function") return;
    void write.then(
      () => {
        if (copyRef.current !== request) return;
        setCopiedSeq(seq);
        copyTimerRef.current = window.setTimeout(() => setCopiedSeq(null), 1400);
      },
      () => {},
    );
  }, []);

  // The draft, live elapsed time and unrelated chat updates leave the settled transcript alone.
  // Include the UI language because row labels read the current translation when they render.
  const renderRow = useCallback((idx: number) => {
    const ev = timelineItems[idx];
    const key = ev.seq > 0 ? `seq-${ev.seq}` : `idx-${idx}`;
    if (ev.kind === "room.routed" || ev.kind === "room.assignment") {
      const names = (ev.member_ids ?? []).map((id) => memberNameMap.get(id) || id).join(", ");
      return (
        <div key={key} className="rm-sys-pill" data-reading-id={roomRowId(ev)} data-testid={`room-sys-${ev.seq}`}>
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
        <div key={key} className="rm-sys-pill muted" data-reading-id={roomRowId(ev)} data-testid={`room-sys-${ev.seq}`}>
          <span>{t("rooms.continued")}</span>
        </div>
      );
    }
    if (ev.kind === "members.updated" || ev.kind === "room.members_updated" || ev.kind === "members.changed") {
      const names = (ev.member_ids ?? []).map((id) => memberNameMap.get(id) || id).join(", ");
      return (
        <div key={key} className="rm-sys-pill muted" data-reading-id={roomRowId(ev)} data-testid={`room-sys-${ev.seq}`}>
          <span>{ev.text.trim() || (names ? t("rooms.membersUpdated", { names }) : t("rooms.membersUpdatedPlain"))}</span>
        </div>
      );
    }
    if (ev.kind === "turn.settled" && ev.passed) {
      const who = memberNameMap.get(ev.member_id || ev.profile || "") || ev.sender;
      return (
        <div key={key} className="rm-sys-pill muted" data-reading-id={roomRowId(ev)} data-testid={`room-sys-${ev.seq}`}>
          <span>{t("rooms.passed", { who })}</span>
        </div>
      );
    }
    if (ev.kind === "turn.failed" || ev.kind === "member.unavailable") {
      const who = memberNameMap.get(ev.member_id || ev.profile || "") || ev.sender;
      return (
        <div key={key} className="rm-sys-pill err" role="alert" data-reading-id={roomRowId(ev)} data-testid={`room-sys-${ev.seq}`}>
          <span>{who}: {ev.error || ev.reason || t("rooms.turnFailed")}</span>
        </div>
      );
    }
    if (ev.kind === "room.activity" && ev.status === "bounded") {
      const did = ev.discussion_event_id || "";
      const alreadyContinued = !!did && (continuedLatestSeqByDiscussion.get(did) ?? 0) > ev.seq;
      return (
        <div key={key} className="rm-sys-pill warn" data-reading-id={roomRowId(ev)} data-testid={`room-sys-${ev.seq}`}>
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
    return (
      <RoomMessage
        key={key}
        ev={ev}
        localBots={localBots}
        knownHandles={knownHandles}
        language={s.ui.lang}
        copied={copiedSeq === ev.seq}
        copyText={copyText}
        startReplyTo={startReplyTo}
        downloadAttachment={downloadAttachment}
      />
    );
  }, [timelineItems, memberNameMap, continuedLatestSeqByDiscussion, driverAlive, continuingId, continueDiscussion,
    localBots, startReplyTo, copyText, copiedSeq, knownHandles, downloadAttachment, s.ui.lang]);

  const runningActs = memberActivity.filter((a) => a.status === "running" || a.status === "stopping");
  const queuedActs = memberActivity.filter((a) => a.status === "queued");
  const atMaxMembers = pickedMembers.length >= 6;
  const headerOverflow = selectedRoom ? Math.max(0, selectedRoom.members.length - 4) : 0;

  // ---- Room Factory Workspace state: sync per-room board slug, Kanban board, member /dag runs, and sidebar summary ----
  const effectiveRoomMembers = useMemo<RoomMemberMeta[]>(() => {
    if (roomMembers.length > 0) return roomMembers;
    if (!selectedRoom) return [];
    return selectedRoom.members.map((m) => {
      const prof = resolveRoomBot(m, localBots);
      return {
        member_id: m,
        profile: prof,
        handle: m,
        display_name: localBots.find((b) => b.name === prof)?.display_name ?? m,
      };
    });
  }, [roomMembers, selectedRoom, localBots]);

  const memberProfiles = useMemo(
    () =>
      [...new Set(effectiveRoomMembers.map((m) => resolveRoomBot(m.profile || m.member_id, localBots)).filter(Boolean))],
    [effectiveRoomMembers, localBots],
  );
  const memberProfilesKey = memberProfiles.join("\0");
  const localBotNameSet = useMemo(() => new Set(localBots.map((b) => b.name.toLowerCase())), [localBots]);

  useEffect(() => {
    namedBoardSeq.current += 1;
    setLinkedBoardSlug(selectedId ? readRoomBoardSlug(selectedId) : null);
    setNamedBoardRead(null);
    setNarrowTab("chat");
  }, [selectedId]);

  const selectBoardSlug = useCallback(
    (slug: string | null) => {
      if (!selectedId) return;
      namedBoardSeq.current += 1;
      writeRoomBoardSlug(selectedId, slug);
      setLinkedBoardSlug(slug);
      if (!slug) setNamedBoardRead(null);
    },
    [selectedId],
  );

  const toggleSplit = useCallback(() => {
    setSplitOpen((prev) => {
      const next = !prev;
      writeRoomSplitPref(next);
      return next;
    });
  }, []);

  const toggleMainSidebar = useCallback(() => {
    const cur = layout.config;
    void layout.writeLayout({
      ...cur,
      sidebar: { ...cur.sidebar, hidden: !cur.sidebar.hidden },
    });
  }, [layout]);

  const startSplitResize = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      e.preventDefault();
      const startX = e.clientX;
      const startW = chatRef.current?.getBoundingClientRect().width ?? chatWidth ?? 0;
      if (startW <= 0) return;
      const clamp = (w: number) => Math.max(ROOM_CHAT_MIN_W, Math.min(ROOM_CHAT_MAX_W, Math.round(w)));
      setResizingSplit(true);
      const onMove = (ev: PointerEvent) => {
        setChatWidth(clamp(startW + (ev.clientX - startX)));
      };
      const onUp = (ev: PointerEvent) => {
        const finalW = clamp(startW + (ev.clientX - startX));
        setChatWidth(finalW);
        setResizingSplit(false);
        try {
          localStorage.setItem(ROOM_CHAT_W_KEY, String(finalW));
        } catch {
          /* ignore */
        }
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    },
    [chatWidth],
  );

  const refreshWorkspaceBoard = useCallback(() => {
    if (linkedBoardSlug) {
      const seq = ++namedBoardSeq.current;
      void readNamedBoard(linkedBoardSlug).then((res) => {
        if (seq === namedBoardSeq.current) setNamedBoardRead(res);
      });
    } else {
      void readBoard(true);
    }
    setMemRefreshToken((n) => n + 1);
  }, [linkedBoardSlug]);

  useEffect(() => {
    if (showCreate || !selectedRoom) return;
    if (linkedBoardSlug) {
      const pull = () => {
        const seq = ++namedBoardSeq.current;
        void readNamedBoard(linkedBoardSlug).then((res) => {
          if (seq === namedBoardSeq.current) setNamedBoardRead(res);
        });
      };
      pull();
      const id = window.setInterval(() => {
        if (document.visibilityState === "visible") pull();
      }, 20_000);
      return () => {
        namedBoardSeq.current += 1;
        window.clearInterval(id);
      };
    }
    void readBoard(true);
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") void readBoard();
    }, 20_000);
    return () => window.clearInterval(id);
  }, [showCreate, selectedRoom?.room_id, linkedBoardSlug]);

  useEffect(() => {
    if (showCreate || !selectedRoom || memberProfiles.length === 0) {
      setRunsByBot({});
      return;
    }
    let alive = true;
    const actions = getStore().actions;
    const roomId = selectedRoom.room_id;
    const roomName = selectedRoom.name;
    const pullRuns = async () => {
      const next: Record<string, AgentRun[]> = {};
      await Promise.all(
        memberProfiles.map(async (prof) => {
          if (!localBotNameSet.has(prof.toLowerCase())) return;
          try {
            const listed = await actions.runsList(prof);
            const dagSummaries = listed.runs
              .filter((r) => r.kind === "dag" && matchesRoomOrigin(r.origin, roomId, roomName))
              .slice(0, 3);
            if (dagSummaries.length === 0) return;
            const fullRuns = (
              await Promise.all(
                dagSummaries.map(async (sum) => {
                  try {
                    const got = await actions.runsGet(prof, sum.id);
                    return got.run;
                  } catch {
                    return null;
                  }
                }),
              )
            ).filter((r): r is AgentRun => r !== null);
            next[prof] = fullRuns;
          } catch {
            /* ignore single-bot run lookup errors */
          }
        }),
      );
      if (alive) setRunsByBot(next);
    };
    void pullRuns();
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") void pullRuns();
    }, driverAlive ? 6_000 : 15_000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showCreate, selectedRoom?.room_id, selectedRoom?.name, memberProfilesKey, driverAlive, timelineItems.length]);

  useEffect(() => {
    const rid = !showCreate && selectedRoom ? selectedRoom.room_id : null;
    const prev = prevMemRoomTimeline.current;
    prevMemRoomTimeline.current = { roomId: rid, len: timelineItems.length };
    if (rid && prev.roomId === rid && timelineItems.length > prev.len) {
      setMemRefreshToken((n) => n + 1);
    }
  }, [showCreate, selectedRoom?.room_id, timelineItems.length]);

  const activeBoardRead = linkedBoardSlug ? namedBoardRead : defaultBoardRead;
  const activeBoard = activeBoardRead?.omh === "ok" ? activeBoardRead.board : null;
  const availableBoards =
    (defaultBoardRead?.omh === "ok" ? defaultBoardRead.board?.boards : undefined) ??
    activeBoard?.boards ??
    [];

  const boardBuckets = useMemo(
    () =>
      buildRoomBoard({
        roomId: selectedId ?? undefined,
        roomName: selectedRoom?.name,
        memberProfiles,
        displayNameOf: (prof) => memberNameMap.get(prof) || localBots.find((b) => b.name.toLowerCase() === prof.toLowerCase())?.display_name || prof,
        localBots: localBotNameSet,
        linkedBoardSlug,
        kanbanBoard: activeBoard,
        pendingActions,
        runsByBot,
        poolWait: (bot) => poolWaitFor(bot),
        nowSec,
      }),
    [selectedId, selectedRoom?.name, memberProfiles, memberNameMap, localBots, localBotNameSet, linkedBoardSlug, activeBoard, pendingActions, runsByBot, nowSec],
  );

  const boardSummary = useMemo(() => summarizeRoomBoard(boardBuckets), [boardBuckets]);

  useEffect(() => {
    if (!showCreate && selectedId) {
      setRoomBoardSummary(selectedId, boardSummary);
    }
  }, [showCreate, selectedId, boardSummary]);

  const memoryBot = useMemo(() => {
    const candidate = roomContext.lead_member_id || hostName || memberProfiles[0] || "";
    const resolved = candidate ? resolveRoomBot(candidate, localBots) : "";
    return resolved && localBotNameSet.has(resolved.toLowerCase()) ? resolved : hostName;
  }, [roomContext.lead_member_id, hostName, memberProfiles, localBots, localBotNameSet]);

  const fillDagPrompt = useCallback(() => {
    if (!draftKey) return;
    const cur = getDraft(draftKey);
    if (!cur.trim().startsWith("/dag")) {
      setMsgDraft(cur.trim() ? `/dag ${cur.trim()}` : "/dag ");
    }
    setNarrowTab("chat");
    window.requestAnimationFrame(() => composerRef.current?.focus());
  }, [draftKey, setMsgDraft]);

  const openDagRun = useCallback((bot: string, runId: string) => {
    const actions = getStore().actions;
    void actions.selectBot(bot).then(() => actions.openRun(runId));
  }, []);

  const focusBotFromWorkbench = useCallback((bot: string) => {
    void getStore().actions.selectBot(bot);
  }, []);

  const refresh = () => {
    if (showCreate || !selectedRoom) {
      void refreshRooms();
    } else {
      void loadRoomDetail({ showBusy: true, full: true });
      refreshWorkspaceBoard();
    }
  };
  const openCreate = () => s.openRooms(undefined, { create: true });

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

  const roomStatus = (
    <span className={`rm-status${driverAlive ? " live" : ""}${driverStatus === "blocked" ? " blocked" : ""}`}>
      <i aria-hidden="true" />
      {driverAlive
        ? driverStatus === "blocked"
          ? t("rooms.statusBlocked")
          : t("rooms.statusWorking")
        : t("rooms.statusReady")}
    </span>
  );
  const elsewhereTag = selectedRoom?.origin === "elsewhere" && (
    <span className="rm-mode-tag" data-testid="room-elsewhere-badge">
      {t("rooms.elsewhereBadge")}
    </span>
  );
  const roomTabs = (
    <div className="rm-ws-tabs" role="tablist" aria-label={t("rmw.boardToggle")}>
      <button
        type="button"
        role="tab"
        aria-selected={narrowTab === "chat"}
        className={`rm-ws-tab${narrowTab === "chat" ? " on" : ""}`}
        onClick={() => setNarrowTab("chat")}
        data-testid="room-narrow-chat"
      >
        {t("rmw.tabChat")}
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={narrowTab === "board"}
        className={`rm-ws-tab${narrowTab === "board" ? " on" : ""}`}
        onClick={() => {
          if (!splitOpen) {
            setSplitOpen(true);
            writeRoomSplitPref(true);
          }
          setNarrowTab("board");
        }}
        data-testid="room-narrow-board"
      >
        {t("rmw.tabBoard")}
        {boardSummary.total > 0 ? ` (${boardSummary.total})` : ""}
      </button>
    </div>
  );

  return (
    <div className="pg rm-page" data-testid="rooms-page">
      <header className="rm-top">
        <div className="rm-top-who">
          <PageBack />
          {/* on a phone the menu button opens the sidebar */}
          {!showCreate && selectedRoom && !narrow && (
            <button
              type="button"
              className={`pg-btn rm-icon-btn rm-side-toggle-btn${layout.config.sidebar.hidden ? " on" : ""}`}
              aria-pressed={!layout.config.sidebar.hidden}
              aria-label={t("rmw.toggleSidebar")}
              title={t("rmw.toggleSidebar")}
              onClick={toggleMainSidebar}
              data-testid="room-sidebar-toggle"
            >
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <rect x="2" y="2.5" width="12" height="11" rx="2" />
                <path d="M6 2.5v11" />
              </svg>
            </button>
          )}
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
                  {!narrow && elsewhereTag}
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
              {!narrow && roomStatus}
              {driverAlive && (
                <button type="button" className="pg-btn danger" disabled={stopping} onClick={() => void stop()}>
                  {t("rooms.stop")}
                </button>
              )}
              {!narrow && roomTabs}
              <button
                type="button"
                className={`pg-btn rm-board-toggle-btn${splitOpen ? " on" : ""}`}
                aria-pressed={splitOpen}
                onClick={toggleSplit}
                data-testid="room-board-toggle"
              >
                <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <rect x="2" y="2.5" width="12" height="11" rx="2" />
                  <path d="M10 2.5v11" />
                </svg>
                <span>{t("rmw.boardToggle")}</span>
                {!splitOpen && boardSummary.total > 0 && (
                  <span className="rm-board-count-pill">{boardSummary.total}</span>
                )}
              </button>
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
          {narrow && !showCreate && selectedRoom ? (
            <div className="rm-more">
              <button
                ref={moreBtnRef}
                type="button"
                className={`pg-btn rm-icon-btn${moreOpen ? " on" : ""}`}
                aria-label={t("rooms.actions", { name: selectedRoom.name })}
                aria-haspopup="dialog"
                aria-expanded={moreOpen}
                onClick={() => setMoreOpen((v) => !v)}
                data-testid="room-more"
              >
                <DotsIcon />
              </button>
              <Popover open={moreOpen} onClose={closeMore} width={200} label={t("rooms.actions", { name: selectedRoom.name })} className="rm-more-pop">
                <button type="button" className="row-mi" disabled={loading} onClick={() => (setMoreOpen(false), moreBtnRef.current?.focus(), refresh())} data-testid="room-refresh">
                  {t("rooms.refresh")}
                </button>
                <button type="button" className="row-mi" onClick={() => (setMoreOpen(false), openCreate())} data-testid="room-new-toggle">
                  {t("rooms.create")}
                </button>
              </Popover>
            </div>
          ) : (
            <>
              <button type="button" className="pg-btn" disabled={loading} onClick={refresh}>
                {t("rooms.refresh")}
              </button>
              {!showCreate && (
                <button type="button" className="pg-btn" onClick={openCreate} data-testid="room-new-toggle">
                  <PlusIcon size={12} />
                  {t("rooms.create")}
                </button>
              )}
            </>
          )}
        </div>
        {narrow && !showCreate && selectedRoom && (
          <div className="rm-top-row2">
            {roomTabs}
            {roomStatus}
            {elsewhereTag}
          </div>
        )}
      </header>

      {dropOverlay}
      <section className="rm-main" ref={mainRef}>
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
          <div
            className={`rm-ws${splitOpen ? ` split narrow-${narrowTab}` : " collapsed"}${resizingSplit ? " resizing" : ""}`}
            style={chatWidth === null ? undefined : ({ "--rm-chat-w": `${chatWidth}px` } as CSSProperties)}
            data-testid="room-detail"
          >
            <div className="rm-ws-chat" ref={chatRef}>
              <RoomMemoryCard
                bot={memoryBot}
                roomNotes={roomContext.notes}
                refreshToken={memRefreshToken}
              />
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
                  timelineItems.length > 0 && <RoomHistory key={selectedId} count={timelineItems.length} renderRow={renderRow} initialRow={initialRoomRow} />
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
                              <PoseAvatar
                                bot={resolveRoomBot(act.profile || act.display_name, localBots)}
                                size={28}
                                pose={poseForTool(act.tool)}
                              />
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
                <div aria-hidden="true" />
              </div>
            </div>

            {pendingActions.length > 0 && (
              <div className="rm-pending-stack" data-testid="room-pending-actions">
                {pendingActions.map((pa, i) => {
                  const isApproval = !!pa.request_id;
                  return (
                    <div key={`${pa.task_id}-${pa.request_id || i}`} className="rm-pending-card">
                      <Avatar bot={resolveRoomBot(pa.member_id || pa.display_name, localBots)} size={22} />
                      <div className="rm-pending-copy">
                        <div className="rm-pending-who">{pa.display_name}</div>
                        <div className="rm-pending-desc">{pa.deny_only ? t("rooms.denyOnly") : pa.command || pa.description || pa.reason || t("rooms.blockedIdle")}</div>
                      </div>
                      <div className="rm-pending-acts">
                        {isApproval ? (
                          isRiskyApproval(pa) ? (
                            <>
                              <button
                                type="button"
                                className="pg-btn danger"
                                disabled={actionBusy}
                                onClick={() => void resolvePendingApproval(pa, "deny")}
                                data-testid="room-approve-deny"
                              >
                                {t("rooms.deny")}
                              </button>
                              {!pa.deny_only && (
                                <button
                                  type="button"
                                  className="pg-btn pri"
                                  disabled={actionBusy}
                                  onClick={() => void resolvePendingApproval(pa, "once")}
                                  data-testid="room-approve-once"
                                >
                                  {t("rooms.allowOnce")}
                                </button>
                              )}
                            </>
                          ) : (
                            <>
                              {!pa.deny_only && (
                                <button
                                  type="button"
                                  className="pg-btn pri"
                                  disabled={actionBusy}
                                  onClick={() => void resolvePendingApproval(pa, "once")}
                                  data-testid="room-approve-once"
                                >
                                  {t("rooms.allowOnce")}
                                </button>
                              )}
                              <button
                                type="button"
                                className="pg-btn danger"
                                disabled={actionBusy}
                                onClick={() => void resolvePendingApproval(pa, "deny")}
                                data-testid="room-approve-deny"
                              >
                                {t("rooms.deny")}
                              </button>
                            </>
                          )
                        ) : (
                          <>
                            <button
                              type="button"
                              className="pg-btn pri"
                              disabled={actionBusy}
                              onClick={() => void resolvePendingTask(pa, "retry")}
                              data-testid="room-retry-btn"
                            >
                              {t("rooms.retry")}
                            </button>
                            {!pa.task_id.startsWith("prepare-stall:") && (
                              <button
                                type="button"
                                className="pg-btn"
                                disabled={actionBusy}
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
                      onPaste={(e) => {
                        const files = filesFromTransfer(e.clipboardData);
                        if (!files.length || uploading) return;
                        e.preventDefault();
                        void onFilesPicked(files);
                      }}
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
            {splitOpen && (
              <div
                className="rm-ws-splitter"
                role="separator"
                aria-orientation="vertical"
                aria-label={t("rmw.resizeSplit")}
                onPointerDown={startSplitResize}
                onDoubleClick={() => {
                  setChatWidth(null);
                  try {
                    localStorage.removeItem(ROOM_CHAT_W_KEY);
                  } catch {
                    /* ignore */
                  }
                }}
                data-testid="room-split-resizer"
              />
            )}
            <div
              className={`rm-ws-right${splitOpen ? " open" : " closed"}`}
              data-open={splitOpen ? "true" : "false"}
              aria-hidden={!splitOpen || undefined}
              inert={!splitOpen}
              data-testid="room-workspace-right"
            >
              <RoomBoard
                key={selectedId ?? "room-board"}
                roomMembers={effectiveRoomMembers}
                localBots={localBots}
                leadMemberId={roomContext.lead_member_id}
                memberActivity={memberActivity}
                buckets={boardBuckets}
                linkedBoardSlug={linkedBoardSlug}
                availableBoards={availableBoards}
                activeBoard={activeBoard}
                actionBusy={actionBusy}
                onSelectBoardSlug={selectBoardSlug}
                onApprovePending={resolvePendingApproval}
                onResolvePendingTask={resolvePendingTask}
                onOpenDagRun={openDagRun}
                onRefreshBoard={refreshWorkspaceBoard}
                onFillDagPrompt={fillDagPrompt}
              />
              <RoomWorkbenches
                roomMembers={effectiveRoomMembers}
                localBots={localBots}
                memberActivity={memberActivity}
                buckets={boardBuckets}
                nowSec={nowSec}
                refreshToken={memRefreshToken}
                onFocusBot={focusBotFromWorkbench}
              />
            </div>
          </div>
        )}
      </section>
    </div>
  );
});
