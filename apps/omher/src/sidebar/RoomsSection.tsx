import { useEffect, useId, useMemo, useState } from "react";
import type { Bot, OpMap } from "../lib/protocol";
import { getStore, pickRoomHost, useStore } from "../state/store";
import { matchesSearch } from "../lib/textMatch";
import { t } from "../i18n";
import { Avatar, ChevronDown, ChevronRight, PlusIcon } from "../ui";

type Room = OpMap["rooms.list"]["result"]["rooms"][number];

export function resolveRoomBot(label: string, localBots: readonly Bot[]): string {
  const exact = localBots.find((b) => b.name === label);
  if (exact) return exact.name;
  const lower = label.toLowerCase();
  const matched = localBots.find((b) => b.name.toLowerCase() === lower || b.display_name.toLowerCase() === lower);
  return matched ? matched.name : label;
}

/** Compact ROOMS section in the left sidebar (1-click access to active hosted Multi-Bot Rooms without a double sidebar).
 *  Zero height when no rooms exist yet (1-click creation lives in TasksBar & GotoPicker until the first room is created). */
export function RoomsSection({ needle }: { needle: string }) {
  const s = useStore();
  const localBots = useMemo(() => s.bots.filter((b) => !b.host), [s.bots]);
  const canonicalHost = useMemo(() => pickRoomHost(s.bots), [s.bots]);
  const hostName = canonicalHost && canonicalHost.status === "online" ? canonicalHost.name : null;
  const canHost = localBots.length >= 2;

  useEffect(() => {
    if (s.conn !== "open" || !hostName || !canHost) return;
    void getStore().actions.loadRooms(hostName, { quiet: true });
  }, [s.conn, hostName, canHost]);

  const rooms = useMemo(
    () => (needle ? s.rooms.filter((r) => matchesSearch(needle, r.name, ...r.members)) : s.rooms),
    [s.rooms, needle],
  );
  // BOUNDARY rule 98: rooms omher made, or of unknown origin, list as always; rooms made elsewhere (a script,
  // another client) sit under one collapsed row
  const own = useMemo(() => rooms.filter((r) => r.origin !== "elsewhere"), [rooms]);
  const elsewhere = useMemo(() => rooms.filter((r) => r.origin === "elsewhere"), [rooms]);
  const [elsewhereOpen, setElsewhereOpen] = useState(false);
  const elsewhereListId = useId();

  // Keep 0px vertical footprint until at least one room exists (or matches the active search).
  if (!canHost || rooms.length === 0) return null;

  const inRooms = s.ui.view === "rooms";
  // the group stands open while it holds the selected room (rooms.loaded may pick one made elsewhere) or a search
  // is on, so neither hides behind a collapsed count
  const open = elsewhereOpen || !!needle || elsewhere.some((r) => r.room_id === s.ui.roomId);
  const row = (r: Room) => {
    const active = inRooms && !s.ui.roomsCreating && s.ui.roomId === r.room_id;
    return (
      <button
        key={r.room_id}
        type="button"
        className={`side-room-row${active ? " on" : ""}`}
        aria-current={active ? "page" : undefined}
        onClick={() => s.openRooms(r.room_id, { create: false })}
        data-testid={`side-room-${r.room_id}`}
      >
        <span className="side-room-avatars" aria-hidden="true">
          {r.members.slice(0, 2).map((m, idx) => (
            <Avatar key={`${m}-${idx}`} bot={resolveRoomBot(m, localBots)} size={18} />
          ))}
        </span>
        <span className="side-room-meta">
          <span className="side-room-name">{r.name}</span>
          <span className="side-room-sub">{r.members.join(", ")}</span>
        </span>
      </button>
    );
  };

  return (
    <div className="side-rooms" data-testid="side-rooms">
      <div className="side-sh side-rooms-sh">
        <button
          type="button"
          className="side-rooms-title"
          onClick={() => s.openRooms(s.ui.roomId ?? rooms[0]!.room_id, { create: false })}
          title={t("rooms.title")}
        >
          {t("nav.rooms")}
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
      <nav className="side-rooms-list" aria-label={t("rooms.title")}>
        {own.map(row)}
        {elsewhere.length > 0 && (
          <>
            <button
              type="button"
              className="side-rooms-elsewhere"
              aria-expanded={open}
              aria-controls={elsewhereListId}
              onClick={() => setElsewhereOpen(!open)}
              data-testid="side-rooms-elsewhere"
            >
              <span className="side-rooms-chevron" aria-hidden="true">
                {open ? <ChevronDown size={9} /> : <ChevronRight size={9} />}
              </span>
              <span>{t("rooms.madeElsewhere", { count: elsewhere.length })}</span>
            </button>
            <div id={elsewhereListId} className="side-rooms-elsewhere-list" hidden={!open}>
              {open && elsewhere.map(row)}
            </div>
          </>
        )}
      </nav>
    </div>
  );
}
