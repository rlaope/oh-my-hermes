import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";
import type { Bot, OpMap } from "../lib/protocol";
import { getStore, pickRoomHost, useStore } from "../state/store";
import { matchesSearch } from "../lib/textMatch";
import { t } from "../i18n";
import { Avatar, PlusIcon } from "../ui";
import { ChevronDown, ChevronRight } from "../ui/icons";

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
  onDelete,
}: {
  menu: RoomMenuState;
  onClose: () => void;
  onRename: () => void;
  onSettings: () => void;
  onNew: () => void;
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

/** Compact ROOMS section in the left sidebar (1-click access to active hosted Multi-Bot Rooms without a double sidebar).
 *  Zero height when no rooms exist yet (1-click creation lives in TasksBar & GotoPicker until the first room is created).
 *  Collapsible via the section header, resizable via its top drag handle, and supports right-click / ⋯ menu with inline
 *  rename, room settings, and delete. */
export function RoomsSection({
  needle,
  onCollapsedChange,
}: {
  needle: string;
  onCollapsedChange?: (collapsed: boolean) => void;
}) {
  const s = useStore();
  const [collapsed, setCollapsed] = useState<boolean>(readCollapsed);
  const [listH, setListH] = useState<number | null>(readRoomsH);
  const [menu, setMenu] = useState<RoomMenuState | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameVal, setRenameVal] = useState("");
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
  const [elsewhereOpen, setElsewhereOpen] = useState(false);
  const elsewhereListId = useId();
  // Search and selection (including the first room picked by rooms.loaded) reveal the matching group.
  const revealElsewhere = !!needle || elsewhere.some((r) => r.room_id === s.ui.roomId);
  const showElsewhere = elsewhereOpen || revealElsewhere;
  const shut = collapsed && !needle;

  useEffect(() => {
    onCollapsedChange?.(shut);
  }, [shut, onCollapsedChange]);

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
      if (s.ui.view === "rooms" && s.ui.roomId === roomId) {
        const rest = getStore().getState().rooms.filter((x) => x.room_id !== roomId);
        if (rest.length > 0) s.openRooms(rest[0]!.room_id, { create: false });
        else if (s.selectedBot) void s.selectBot(s.selectedBot);
      }
    } catch {
      // ignore error
    }
  };

  // Keep 0px vertical footprint until at least one room exists (or matches the active search).
  if (!canHost || rooms.length === 0) return null;

  const inRooms = s.ui.view === "rooms";
  const toggleLabel = shut ? t("rooms.expand") : t("rooms.collapse");

  const renderRow = (r: Room) => {
    const active = inRooms && !s.ui.roomsCreating && s.ui.roomId === r.room_id;
    const editing = renamingId === r.room_id;
    const avatars = (
      <span className="side-room-avatars" aria-hidden="true">
        {r.members.slice(0, 2).map((m, idx) => (
          <Avatar key={`${m}-${idx}`} bot={resolveRoomBot(m, localBots)} size={18} />
        ))}
      </span>
    );
    return (
      <div
        key={r.room_id}
        className={`side-room-wrap${active ? " on" : ""}${menu?.roomId === r.room_id ? " menu-open" : ""}`}
        onContextMenu={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setMenu({ roomId: r.room_id, name: r.name, x: e.clientX, y: e.clientY });
        }}
      >
        {editing ? (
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
              <span className="side-room-name">{r.name}</span>
              <span className="side-room-sub">{r.members.join(", ")}</span>
            </span>
          </button>
        )}
        {!editing && (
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
      {!shut && (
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
        <button
          type="button"
          className={`side-rooms-add${inRooms && s.ui.roomsCreating ? " on" : ""}`}
          onClick={() => s.openRooms(undefined, { create: true })}
          aria-label={t("rooms.create")}
          title={t("rooms.create")}
          data-testid="side-rooms-new"
        >
          <PlusIcon size={12} />
        </button>
      </div>
      {!shut && (
        <nav
          ref={listRef}
          className="side-rooms-list"
          aria-label={t("rooms.title")}
          style={listH !== null ? { height: `${listH}px`, maxHeight: `${listH}px` } : undefined}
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
      {menu && (
        <RoomRowMenu
          menu={menu}
          onClose={() => setMenu(null)}
          onRename={() => startRename(menu.roomId, menu.name)}
          onSettings={() => openRoomSettings(menu.roomId)}
          onNew={() => s.openRooms(undefined, { create: true })}
          onDelete={() => void deleteRoom(menu.roomId)}
        />
      )}
    </div>
  );
}
