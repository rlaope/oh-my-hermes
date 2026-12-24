import { memo, useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";
import type { Bot, OpMap } from "../lib/protocol";
import { getStore, pickRoomHost, useStore, type Actions, type AppState } from "../state/store";
import { matchesSearch } from "../lib/textMatch";
import { isTopDialog } from "../lib/topDialog";
import { t } from "../i18n";
import { Avatar, PlusIcon } from "../ui";
import { ChevronDown, ChevronRight } from "../ui/icons";
import { quietDaysOf, quietRoomIds } from "./roomCleanup";
import { shortTime } from "../app/time";
import { useWakeAt } from "../elsewhere/useNow";
import { formatBoardMeta } from "../pages/roomWorkspace/roomBoardModel";
import { useRoomBoardSummaries } from "../pages/roomWorkspace/roomBoardStore";

type Room = OpMap["rooms.list"]["result"]["rooms"][number];

const COLLAPSED_KEY = "omher.roomsCollapsed";
const HEIGHT_KEY = "omher.side.roomsH";
const ROOMS_MIN_H = 72;
const ROOMS_MAX_H = 440;
const ROOMS_STEP = 16;

export const OPEN_ROOM_SETTINGS_EVENT = "omher:open-room-settings";
let pendingRoomSettingsId: string | null = null;

export function takePendingRoomSettings(roomId: string | null | undefined): boolean {
  if (!roomId || pendingRoomSettingsId !== roomId) return false;
  pendingRoomSettingsId = null;
  return true;
}

function readCollapsed(): boolean {
  try {
    return typeof localStorage !== "undefined" && localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

function writeCollapsed(v: boolean): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(COLLAPSED_KEY, v ? "1" : "0");
  } catch {
    // storage unavailable
  }
}

function clampRoomsH(h: number): number {
  return Math.max(ROOMS_MIN_H, Math.min(ROOMS_MAX_H, Math.round(h)));
}

function readRoomsH(): number | null {
  try {
    if (typeof localStorage === "undefined") return null;
    const raw = localStorage.getItem(HEIGHT_KEY);
    if (!raw) return null;
    const n = Number(raw);
    return Number.isFinite(n) && n >= ROOMS_MIN_H && n <= ROOMS_MAX_H ? Math.round(n) : null;
  } catch {
    return null;
  }
}

function writeRoomsH(h: number | null): void {
  try {
    if (typeof localStorage === "undefined") return;
    if (h === null) localStorage.removeItem(HEIGHT_KEY);
    else localStorage.setItem(HEIGHT_KEY, String(clampRoomsH(h)));
  } catch {
    // storage unavailable
  }
}

export function resolveRoomBot(label: string, localBots: readonly Bot[]): string {
  const exact = localBots.find((b) => b.name === label);
  if (exact) return exact.name;
  const lower = label.toLowerCase();
  const matched = localBots.find((b) => b.name.toLowerCase() === lower || b.display_name.toLowerCase() === lower);
  return matched ? matched.name : label;
}

interface RoomMenuState {
  roomId: string;
  name: string;
  x: number;
  y: number;
}

function RoomRowMenu({
  menu,
  onClose,
  onRename,
  onSettings,
  onNew,
  onSelect,
  onDelete,
}: {
  menu: RoomMenuState;
  onClose: () => void;
  onRename: () => void;
  onSettings: () => void;
  onNew: () => void;
  onSelect?: () => void;
  onDelete: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [confirmDel, setConfirmDel] = useState(false);

  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onDown = (e: globalThis.MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onScroll = () => onClose();
    document.addEventListener("mousedown", onDown);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [onClose]);

  const left = Math.min(Math.max(8, menu.x), Math.max(8, (typeof window !== "undefined" ? window.innerWidth : 1200) - 196));
  const top = Math.min(Math.max(8, menu.y), Math.max(8, (typeof window !== "undefined" ? window.innerHeight : 800) - 196));

  return createPortal(
    <div
      ref={ref}
      className="row-menu"
      style={{ left, top }}
      role="menu"
      aria-label={t("rooms.actions", { name: menu.name })}
      data-testid="room-menu"
      onContextMenu={(e) => e.preventDefault()}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onClose();
          return;
        }
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        e.preventDefault();
        const btns = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button") ?? [])];
        const i = btns.indexOf(document.activeElement as HTMLButtonElement);
        btns[(i + (e.key === "ArrowDown" ? 1 : btns.length - 1)) % btns.length]?.focus();
      }}
    >
      <button
        type="button"
        role="menuitem"
        className="row-mi"
        data-testid="room-menu-rename"
        onClick={() => {
          onClose();
          onRename();
        }}
      >
        {t("rooms.renameAction")}
      </button>
      <button
        type="button"
        role="menuitem"
        className="row-mi"
        data-testid="room-menu-settings"
        onClick={() => {
          onClose();
          onSettings();
        }}
      >
        {t("rooms.settings")}
      </button>
      <button
        type="button"
        role="menuitem"
        className="row-mi"
        data-testid="room-menu-new"
        onClick={() => {
          onClose();
          onNew();
        }}
      >
        {t("rooms.create")}
      </button>
      {onSelect && (
        <button
          type="button"
          role="menuitem"
          className="row-mi"
          data-testid="room-menu-select"
          onClick={() => {
            onClose();
            onSelect();
          }}
        >
          {t("rooms.selectRooms")}
        </button>
      )}
      <div className="row-menu-sep" role="separator" />
      <button
        type="button"
        role="menuitem"
        className="row-mi rm-danger"
        data-testid="room-menu-delete"
        onClick={() => {
          if (!confirmDel) {
            setConfirmDel(true);
            return;
          }
          onClose();
          onDelete();
        }}
      >
        {confirmDel ? t("rooms.deleteConfirm") : t("rooms.delete")}
      </button>
    </div>,
    document.body,
  );
}

const BULK_PREVIEW_MAX = 6;

function RoomsDisbandDialog({
  rooms,
  busy,
  canConfirm,
  error,
  onCancel,
  onConfirm,
}: {
  rooms: readonly Room[];
  busy: boolean;
  canConfirm: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const onCancelRef = useRef(onCancel);
  onCancelRef.current = onCancel;

  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLButtonElement>("[data-default]")?.focus();
    const onKey = (e: globalThis.KeyboardEvent) => {
      const box = ref.current;
      if (!isTopDialog(box)) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (!busyRef.current) onCancelRef.current();
        return;
      }
      if (e.key !== "Tab" || !box) return;
      const btns = [...box.querySelectorAll<HTMLElement>("button:not(:disabled)")];
      if (btns.length === 0) {
        e.preventDefault();
        return;
      }
      const idx = btns.indexOf(document.activeElement as HTMLElement);
      const next = e.shiftKey
        ? btns[idx <= 0 ? btns.length - 1 : idx - 1]
        : btns[idx < 0 || idx >= btns.length - 1 ? 0 : idx + 1];
      e.preventDefault();
      next?.focus();
    };
    const onFocusIn = (e: FocusEvent) => {
      const box = ref.current;
      if (!box || !isTopDialog(box) || box.contains(e.target as Node)) return;
      box.querySelector<HTMLElement>("button:not(:disabled)")?.focus();
    };
    window.addEventListener("keydown", onKey, true);
    document.addEventListener("focusin", onFocusIn);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      document.removeEventListener("focusin", onFocusIn);
      if (back && document.contains(back)) back.focus();
    };
  }, []);

  const title = rooms.length === 1 ? t("rooms.bulkConfirmOne") : t("rooms.bulkConfirmTitle", { count: rooms.length });
  const shown = rooms.slice(0, BULK_PREVIEW_MAX);
  const rest = rooms.length - shown.length;

  return createPortal(
    <div
      className="upd-veil"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onCancel();
      }}
    >
      <div
        ref={ref}
        className="upd-dlg rm-bulk-dlg"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid="rooms-bulk-confirm"
      >
        <h2 id={titleId} className="upd-dlg-t">
          {title}
        </h2>
        <div className="upd-dlg-b">
          <p>{t("rooms.bulkConfirmBody")}</p>
          <ul className="rm-bulk-list">
            {shown.map((r) => (
              <li key={r.room_id}>{r.name}</li>
            ))}
            {rest > 0 && <li className="rm-bulk-more">{t("rooms.bulkMore", { count: rest })}</li>}
          </ul>
          {error && (
            <div className="rm-bulk-err" role="alert" data-testid="rooms-bulk-err">
              {error}
            </div>
          )}
        </div>
        <div className="upd-dlg-f">
          <button
            type="button"
            className="upd-dlg-btn"
            data-default=""
            disabled={busy}
            data-testid="rooms-bulk-confirm-cancel"
            onClick={onCancel}
          >
            {t("rooms.bulkCancel")}
          </button>
          <button
            type="button"
            className="upd-dlg-btn danger"
            disabled={busy || !canConfirm || rooms.length === 0}
            data-testid="rooms-bulk-confirm-ok"
            onClick={onConfirm}
          >
            {busy ? t("rooms.bulkDisbanding") : t("rooms.bulkConfirmGo", { count: rooms.length })}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

function activityTime({ updated_at: ts }: Room): number | null {
  return typeof ts === "number" && ts > 0 && Number.isFinite(new Date(ts * 1000).getTime()) ? ts : null;
}

/** One wake-up for the visible list, when the next "now" expires or the local day changes. */
function nextRoomTimeChange(rooms: Room[], now: number): number | null {
  let next: number | null = null;
  for (const room of rooms) {
    const ts = activityTime(room);
    if (ts === null) continue;
    next ??= new Date(now).setHours(24, 0, 0, 0);
    const expires = Math.trunc(ts * 1000) + 60_000;
    if (expires > now) next = Math.min(next, expires);
  }
  return next;
}

/** `column`: the sidebar is one scrolled column, so the list is as tall as its rows and has no height to set. */
type RoomsProps = { needle: string; column?: boolean; onCollapsedChange?: (collapsed: boolean) => void };

/** Only the list's inputs cross the memo boundary. With a fixed list each age moves in
 *  the same direction, so a sum changes whenever a quiet label changes, even on clock rollback. */
export function roomListInputs(s: AppState, now = Date.now()) {
  const { bots, rooms, conn, selectedBot } = s;
  const { view, roomsCreating, roomId, lang } = s.ui;
  const quietDays = rooms.reduce((sum, room) => sum + (quietDaysOf(room, now) ?? 0), 0);
  return { bots, rooms, conn, selectedBot, view, roomsCreating, roomId, lang, quietDays };
}

/** Compact ROOMS section in the left sidebar (1-click access to active hosted Multi-Bot Rooms without a double sidebar).
 *  Zero height when no rooms exist yet (1-click creation lives in TasksBar & GotoPicker until the first room is created).
 *  Collapsible via the section header, resizable via its top drag handle, and supports right-click / ⋯ menu with inline
 *  rename, room settings, and delete. */
export function RoomsSection(props: RoomsProps) {
  const s = useStore();
  return <RoomList {...props} {...roomListInputs(s)} openRooms={s.openRooms} selectBot={s.selectBot} />;
}

type ListProps = RoomsProps & ReturnType<typeof roomListInputs> & Pick<Actions, "openRooms" | "selectBot">;

const RoomList = memo(function RoomList(s: ListProps) {
  const { needle, column, onCollapsedChange } = s;
  const boardSummaries = useRoomBoardSummaries();
  const [collapsed, setCollapsed] = useState<boolean>(readCollapsed);
  const [listH, setListH] = useState<number | null>(readRoomsH);
  const [menu, setMenu] = useState<RoomMenuState | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameVal, setRenameVal] = useState("");
  const [selecting, setSelecting] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkError, setBulkError] = useState<string | null>(null);
  const listRef = useRef<HTMLElement>(null);
  const renameInRef = useRef<HTMLInputElement>(null);
  const stopDrag = useRef<(() => void) | null>(null);

  const localBots = useMemo(() => s.bots.filter((b) => !b.host), [s.bots]);
  const canonicalHost = useMemo(() => pickRoomHost(s.bots), [s.bots]);
  const hostName = canonicalHost && canonicalHost.status === "online" ? canonicalHost.name : null;
  const canHost = localBots.length >= 2;

  useEffect(() => () => stopDrag.current?.(), []);

  useEffect(() => {
    if (s.conn !== "open" || !hostName || !canHost) return;
    void getStore().actions.loadRooms(hostName, { quiet: true });
  }, [s.conn, hostName, canHost]);

  useEffect(() => {
    if (!renamingId) return;
    const el = renameInRef.current;
    if (el) {
      el.focus();
      el.select();
    }
  }, [renamingId]);

  const rooms = useMemo(
    () => (needle ? s.rooms.filter((r) => matchesSearch(needle, r.name, ...r.members)) : s.rooms),
    [s.rooms, needle],
  );

  // BOUNDARY rule 98: keep omher and unknown-origin rooms in the main list, in their existing order.
  const own = useMemo(() => rooms.filter((r) => r.origin !== "elsewhere"), [rooms]);
  const elsewhere = useMemo(() => rooms.filter((r) => r.origin === "elsewhere"), [rooms]);
  const now = Date.now();
  const quietIds = quietRoomIds(rooms, now);
  // Only currently visible (filtered) rooms can be bulk-disbanded, so a hidden room outside a search never gets ended.
  const selectedRooms = useMemo(() => rooms.filter((r) => selectedIds.has(r.room_id)), [rooms, selectedIds]);
  const canSelect = rooms.length >= 2 || quietIds.length > 0;
  const [elsewhereOpen, setElsewhereOpen] = useState(false);
  const elsewhereListId = useId();
  // Search and selection (including the first room picked by rooms.loaded) reveal the matching group.
  const revealElsewhere =
    !!needle ||
    elsewhere.some((r) => r.room_id === s.roomId) ||
    (selecting && elsewhere.some((r) => selectedIds.has(r.room_id)));
  const showElsewhere = elsewhereOpen || revealElsewhere;
  const shut = collapsed && !needle && !selecting;
  useWakeAt(shut || !canHost ? null : nextRoomTimeChange(showElsewhere ? rooms : own, now));

  useEffect(() => {
    onCollapsedChange?.(shut);
  }, [shut, onCollapsedChange]);

  // Clear selection/confirm state if the room list empties out or selected rooms vanish while not busy.
  useEffect(() => {
    if (bulkBusy) return;
    if (rooms.length === 0 && (selecting || confirmOpen || selectedIds.size > 0)) {
      setSelecting(false);
      setConfirmOpen(false);
      setSelectedIds(new Set());
      setBulkError(null);
      return;
    }
    if (confirmOpen && selectedRooms.length === 0) {
      setConfirmOpen(false);
      setBulkError(null);
    }
  }, [rooms.length, selecting, confirmOpen, selectedIds.size, selectedRooms.length, bulkBusy]);

  useEffect(() => {
    if (!selecting || confirmOpen || rooms.length === 0) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || e.isComposing || bulkBusy) return;
      const active = (e.target instanceof Element ? e.target : document.activeElement) as Element | null;
      if (active?.closest("input, textarea, [contenteditable=''], [contenteditable='true'], .xterm")) return;
      if (document.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"], [data-testid="goto-picker"]')) {
        return;
      }
      e.preventDefault();
      e.stopImmediatePropagation();
      setSelecting(false);
      setSelectedIds(new Set());
      setBulkError(null);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [selecting, confirmOpen, bulkBusy, rooms.length]);

  const toggle = () => {
    setCollapsed((prev) => {
      const next = !prev;
      writeCollapsed(next);
      return next;
    });
  };

  const onResizeDrag = useCallback((e: ReactPointerEvent<HTMLElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    stopDrag.current?.();
    const target = e.currentTarget;
    const pid = e.pointerId;
    try {
      target.setPointerCapture?.(pid);
    } catch {
      /* synthetic pointer */
    }
    const h0 = listRef.current?.getBoundingClientRect().height ?? listH ?? 160;
    const y0 = e.clientY;
    let last: number | null = null;
    const finish = (commit: boolean) => {
      removeEventListener("pointermove", move);
      removeEventListener("pointerup", onUp);
      removeEventListener("pointercancel", onCancel);
      removeEventListener("blur", onBlur);
      target.removeEventListener("lostpointercapture", onLost);
      try {
        if (target.hasPointerCapture?.(pid)) target.releasePointerCapture(pid);
      } catch {
        /* already released */
      }
      document.body.classList.remove("side-resizing");
      stopDrag.current = null;
      if (commit && last !== null) writeRoomsH(last);
    };
    const move = (ev: globalThis.PointerEvent) => {
      if (ev.pointerId !== pid) return;
      if (ev.pointerType === "mouse" && (ev.buttons & 1) === 0) {
        finish(true);
        return;
      }
      // Top handle: dragging upward expands Rooms, downward shrinks Rooms
      last = clampRoomsH(h0 - (ev.clientY - y0));
      setListH(last);
    };
    const onUp = (ev: globalThis.PointerEvent) => {
      if (ev.pointerId === pid) finish(true);
    };
    const onCancel = (ev: globalThis.PointerEvent) => {
      if (ev.pointerId === pid) finish(false);
    };
    const onBlur = () => finish(true);
    const onLost = (ev: globalThis.PointerEvent) => {
      if (ev.pointerId === pid) finish(true);
    };
    stopDrag.current = () => finish(false);
    document.body.classList.add("side-resizing");
    addEventListener("pointermove", move);
    addEventListener("pointerup", onUp);
    addEventListener("pointercancel", onCancel);
    addEventListener("blur", onBlur);
    target.addEventListener("lostpointercapture", onLost);
  }, [listH]);

  const onResizeReset = useCallback(() => {
    writeRoomsH(null);
    setListH(null);
  }, []);

  const onResizeKey = useCallback((e: ReactKeyboardEvent<HTMLElement>) => {
    const d = e.key === "ArrowUp" ? ROOMS_STEP : e.key === "ArrowDown" ? -ROOMS_STEP : 0;
    if (!d) return;
    e.preventDefault();
    const cur = listRef.current?.getBoundingClientRect().height ?? listH ?? 160;
    const next = clampRoomsH(cur + d);
    writeRoomsH(next);
    setListH(next);
  }, [listH]);

  const startRename = (roomId: string, currentName: string) => {
    setRenamingId(roomId);
    setRenameVal(currentName);
  };

  const commitRename = async (roomId: string, prevName: string) => {
    const next = renameVal.trim();
    setRenamingId(null);
    if (!next || next === prevName || !hostName) return;
    try {
      await getStore().actions.roomsRename(hostName, roomId, next);
      await getStore().actions.loadRooms(hostName, { quiet: true });
    } catch {
      // keep existing list if rename fails
    }
  };

  const openRoomSettings = (roomId: string) => {
    pendingRoomSettingsId = roomId;
    s.openRooms(roomId, { create: false });
    window.dispatchEvent(new CustomEvent<string>(OPEN_ROOM_SETTINGS_EVENT, { detail: roomId }));
  };

  const deleteRoom = async (roomId: string) => {
    if (!hostName) return;
    try {
      await getStore().actions.roomsDisband(hostName, roomId);
      await getStore().actions.loadRooms(hostName, { quiet: true });
      if (s.view === "rooms" && s.roomId === roomId) {
        const rest = getStore().getState().rooms.filter((x) => x.room_id !== roomId);
        if (rest.length > 0) s.openRooms(rest[0]!.room_id, { create: false });
        else if (s.selectedBot) void s.selectBot(s.selectedBot);
      }
    } catch {
      // ignore error
    }
  };

  const enterSelecting = (initialId?: string) => {
    setMenu(null);
    setRenamingId(null);
    setBulkError(null);
    setConfirmOpen(false);
    setSelecting(true);
    setSelectedIds(initialId ? new Set([initialId]) : new Set());
  };

  const exitSelecting = useCallback(() => {
    if (bulkBusy) return;
    setSelecting(false);
    setConfirmOpen(false);
    setSelectedIds(new Set());
    setBulkError(null);
  }, [bulkBusy]);

  const toggleSelect = (roomId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(roomId)) next.delete(roomId);
      else next.add(roomId);
      return next;
    });
  };

  const selectQuiet = () => {
    if (quietIds.length === 0) return;
    const quietSet = new Set(quietIds);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const id of quietSet) next.add(id);
      return next;
    });
    if (elsewhere.some((r) => quietSet.has(r.room_id))) setElsewhereOpen(true);
  };

  const runBulkDisband = async () => {
    if (!hostName || selectedRooms.length === 0 || bulkBusy) return;
    setBulkBusy(true);
    setBulkError(null);
    // Capture the open room id before loadRooms dispatches rooms.loaded (which clears ui.roomId when 0 rooms remain).
    const prevUi = getStore().getState().ui;
    const prevRoomId = prevUi.view === "rooms" ? prevUi.roomId : null;
    const targets = selectedRooms.map((r) => ({ id: r.room_id, name: r.name }));
    const disbanded = new Set<string>();
    const failed: { id: string; name: string; msg: string }[] = [];
    for (const item of targets) {
      try {
        await getStore().actions.roomsDisband(hostName, item.id);
        disbanded.add(item.id);
      } catch (e) {
        failed.push({ id: item.id, name: item.name, msg: e instanceof Error ? e.message : String(e) });
      }
    }
    try {
      await getStore().actions.loadRooms(hostName, { quiet: true });
    } catch {
      // keep latest store state if reload fails
    }
    const st = getStore().getState();
    if (st.ui.view === "rooms" && prevRoomId && disbanded.has(prevRoomId)) {
      const rest = st.rooms.filter((x) => !disbanded.has(x.room_id));
      if (rest.length > 0) s.openRooms(rest[0]!.room_id, { create: false });
      else if (st.selectedBot) void s.selectBot(st.selectedBot);
    }
    setBulkBusy(false);
    if (failed.length === 0) {
      setConfirmOpen(false);
      setSelecting(false);
      setSelectedIds(new Set());
      return;
    }
    setSelectedIds(new Set(failed.map((f) => f.id)));
    setBulkError(
      t("rooms.bulkPartialErr", {
        failed: failed.length,
        total: targets.length,
        detail: failed.map((f) => `${f.name} (${f.msg})`).join(", "),
      }),
    );
  };

  // Keep 0px vertical footprint until at least one room exists (or matches the active search).
  if (!canHost || rooms.length === 0) return null;

  const inRooms = s.view === "rooms";
  const toggleLabel = shut ? t("rooms.expand") : t("rooms.collapse");

  const renderRow = (r: Room) => {
    const active = inRooms && !s.roomsCreating && s.roomId === r.room_id;
    const editing = !selecting && renamingId === r.room_id;
    const checked = selecting && selectedIds.has(r.room_id);
    const quietDays = quietDaysOf(r, now);
    const lastTime = activityTime(r);
    const summary = boardSummaries.get(r.room_id);
    const boardMeta = summary ? formatBoardMeta(summary) : "";
    const nameLine = (
      <span className="side-room-head">
        <span className="side-room-name">{r.name}</span>
        {lastTime !== null && (
          <span className="side-room-time" data-testid={`side-room-time-${r.room_id}`}>
            {shortTime(lastTime, now)}
          </span>
        )}
      </span>
    );
    const avatars = (
      <span className="side-room-avatars" aria-hidden="true">
        {r.members.slice(0, 2).map((m, idx) => (
          <Avatar key={`${m}-${idx}`} bot={resolveRoomBot(m, localBots)} size={18} />
        ))}
      </span>
    );
    const subId = `side-room-sub-${r.room_id}`;
    const subLine = (
      <span id={subId} className="side-room-sub">
        <span data-testid={`side-room-sub-${r.room_id}`}>
          {boardMeta ? t("rmw.sidebarBoard", { text: boardMeta }) : r.members.join(", ")}
        </span>
        {quietDays !== null && (
          <span className="side-room-quiet" data-testid={`side-room-quiet-${r.room_id}`}>
            {` · ${t("rooms.quietDays", { days: quietDays })}`}
          </span>
        )}
      </span>
    );
    return (
      <div
        key={r.room_id}
        className={`side-room-wrap${active && !selecting ? " on" : ""}${checked ? " checked" : ""}${menu?.roomId === r.room_id ? " menu-open" : ""}`}
        onContextMenu={(e) => {
          if (selecting) return;
          e.preventDefault();
          e.stopPropagation();
          setMenu({ roomId: r.room_id, name: r.name, x: e.clientX, y: e.clientY });
        }}
      >
        {selecting ? (
          <button
            type="button"
            role="checkbox"
            aria-checked={checked}
            aria-label={t("rooms.bulkSelectRow", { name: r.name })}
            aria-describedby={subId}
            disabled={bulkBusy}
            className={`side-room-row selecting${checked ? " checked" : ""}`}
            onClick={() => toggleSelect(r.room_id)}
            data-testid={`side-room-pick-${r.room_id}`}
          >
            <span className={`side-room-check${checked ? " on" : ""}`} aria-hidden="true">
              {checked && (
                <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                  <path d="M2.5 6.2 5 8.7 9.5 3.6" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              )}
            </span>
            {avatars}
            <span className="side-room-meta">
              {nameLine}
              {subLine}
            </span>
          </button>
        ) : editing ? (
          <div className="side-room-row side-room-editing" data-testid={`side-room-${r.room_id}`}>
            {avatars}
            <input
              ref={renameInRef}
              type="text"
              className="side-room-rename-in"
              value={renameVal}
              aria-label={t("rooms.rename")}
              data-testid="side-room-rename-input"
              onChange={(e) => setRenameVal(e.target.value)}
              onBlur={() => void commitRename(r.room_id, r.name)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void commitRename(r.room_id, r.name);
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  setRenamingId(null);
                }
              }}
            />
          </div>
        ) : (
          <button
            type="button"
            className={`side-room-row${active ? " on" : ""}`}
            aria-current={active ? "page" : undefined}
            onClick={() => s.openRooms(r.room_id, { create: false })}
            onDoubleClick={(e) => {
              e.preventDefault();
              startRename(r.room_id, r.name);
            }}
            data-testid={`side-room-${r.room_id}`}
          >
            {avatars}
            <span className="side-room-meta">
              {nameLine}
              {subLine}
            </span>
          </button>
        )}
        {!selecting && !editing && (
          <button
            type="button"
            className="side-room-more"
            aria-label={t("rooms.actions", { name: r.name })}
            title={t("rooms.actions", { name: r.name })}
            data-testid={`side-room-more-${r.room_id}`}
            onClick={(e) => {
              e.stopPropagation();
              const rect = e.currentTarget.getBoundingClientRect();
              setMenu({ roomId: r.room_id, name: r.name, x: rect.right - 160, y: rect.bottom + 4 });
            }}
          >
            <svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
              <circle cx="3" cy="8" r="1.25" />
              <circle cx="8" cy="8" r="1.25" />
              <circle cx="13" cy="8" r="1.25" />
            </svg>
          </button>
        )}
      </div>
    );
  };

  return (
    <div
      className={`side-rooms${shut ? " collapsed" : ""}`}
      data-testid="side-rooms"
      data-collapsed={shut ? "true" : undefined}
      onContextMenu={(e) => e.preventDefault()}
    >
      {!shut && column && <div className="side-rooms-line" aria-hidden="true" />}
      {!shut && !column && (
        <div
          className="side-split side-rooms-resize"
          role="separator"
          aria-orientation="horizontal"
          aria-label={t("rooms.resize")}
          aria-valuenow={listH ?? undefined}
          aria-valuemin={ROOMS_MIN_H}
          aria-valuemax={ROOMS_MAX_H}
          title={t("rooms.resizeTip")}
          tabIndex={0}
          data-testid="side-rooms-resize"
          data-mode={listH === null ? "auto" : "set"}
          onPointerDown={onResizeDrag}
          onDoubleClick={onResizeReset}
          onKeyDown={onResizeKey}
        />
      )}
      <div className="side-sh side-rooms-sh">
        <button
          type="button"
          className="side-rooms-title"
          onClick={toggle}
          aria-expanded={!shut}
          aria-label={toggleLabel}
          title={toggleLabel}
          data-testid="side-rooms-toggle"
        >
          <span className="side-rooms-chev" aria-hidden="true">
            {shut ? <ChevronRight size={9} /> : <ChevronDown size={9} />}
          </span>
          <span>{t("nav.rooms")}</span>
          {shut && <span className="side-rooms-count">{rooms.length}</span>}
        </button>
        <div className="side-rooms-actions">
          {(canSelect || selecting) && (
            <button
              type="button"
              className={`side-rooms-select${selecting ? " on" : ""}`}
              aria-pressed={selecting}
              aria-label={t("rooms.selectRooms")}
              title={t("rooms.selectRooms")}
              data-testid="side-rooms-select"
              onClick={() => (selecting ? exitSelecting() : enterSelecting())}
            >
              <svg width="12" height="12" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <rect x="2" y="2.5" width="5" height="5" rx="1.2" stroke="currentColor" strokeWidth="1.4" />
                <path d="M3.4 5 4.4 6 5.9 4.1" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                <path d="M9.5 5h4.5M9.5 11h4.5M2 11h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              </svg>
            </button>
          )}
          <button
            type="button"
            className={`side-rooms-add${inRooms && s.roomsCreating ? " on" : ""}`}
            onClick={() => s.openRooms(undefined, { create: true })}
            aria-label={t("rooms.create")}
            title={t("rooms.create")}
            data-testid="side-rooms-new"
          >
            <PlusIcon size={12} />
          </button>
        </div>
      </div>
      {!shut && selecting && (
        <div className="side-rooms-bulk" data-testid="side-rooms-bulk">
          {quietIds.length > 0 && (
            <button
              type="button"
              className="side-rooms-bulk-btn"
              disabled={bulkBusy}
              data-testid="side-rooms-pick-quiet"
              onClick={selectQuiet}
            >
              {t("rooms.pickQuiet", { count: quietIds.length })}
            </button>
          )}
          <div className="side-rooms-bulk-end">
            <button
              type="button"
              className="side-rooms-bulk-btn danger"
              disabled={selectedRooms.length === 0 || bulkBusy || !hostName}
              data-testid="side-rooms-bulk-disband"
              onClick={() => {
                setBulkError(null);
                setConfirmOpen(true);
              }}
            >
              {t("rooms.bulkDisband", { count: selectedRooms.length })}
            </button>
            <button
              type="button"
              className="side-rooms-bulk-btn"
              disabled={bulkBusy}
              data-testid="side-rooms-bulk-cancel"
              onClick={exitSelecting}
            >
              {t("rooms.bulkCancel")}
            </button>
          </div>
        </div>
      )}
      {!shut && (
        <nav
          ref={listRef}
          className="side-rooms-list"
          aria-label={t("rooms.title")}
          style={listH !== null && !column ? { height: `${listH}px`, maxHeight: `${listH}px` } : undefined}
        >
          {own.map(renderRow)}
          {elsewhere.length > 0 && (
            <>
              <button
                type="button"
                className="side-rooms-elsewhere"
                aria-expanded={showElsewhere}
                aria-controls={elsewhereListId}
                aria-disabled={revealElsewhere || undefined}
                onClick={() => {
                  if (!revealElsewhere) setElsewhereOpen((open) => !open);
                }}
                data-testid="side-rooms-elsewhere"
              >
                <span className="side-rooms-chevron" aria-hidden="true">
                  {showElsewhere ? <ChevronDown size={9} /> : <ChevronRight size={9} />}
                </span>
                <span>{t("rooms.madeElsewhere", { count: elsewhere.length })}</span>
              </button>
              <div id={elsewhereListId} className="side-rooms-elsewhere-list" hidden={!showElsewhere}>
                {showElsewhere && elsewhere.map(renderRow)}
              </div>
            </>
          )}
        </nav>
      )}
      {menu && !selecting && (
        <RoomRowMenu
          menu={menu}
          onClose={() => setMenu(null)}
          onRename={() => startRename(menu.roomId, menu.name)}
          onSettings={() => openRoomSettings(menu.roomId)}
          onNew={() => s.openRooms(undefined, { create: true })}
          onSelect={canSelect ? () => enterSelecting(menu.roomId) : undefined}
          onDelete={() => void deleteRoom(menu.roomId)}
        />
      )}
      {confirmOpen && (
        <RoomsDisbandDialog
          rooms={selectedRooms}
          busy={bulkBusy}
          canConfirm={!!hostName}
          error={bulkError}
          onCancel={() => {
            if (!bulkBusy) {
              setConfirmOpen(false);
              setBulkError(null);
            }
          }}
          onConfirm={() => void runBulkDisband()}
        />
      )}
    </div>
  );
});
