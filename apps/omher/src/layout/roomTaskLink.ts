// Rule 106. A local bookmark to an explicit Hermes task. Never derive a task from room notes or approvals.
export interface RoomTaskLink {
  board: string;
  bot: string;
  task: string;
}

const slug = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export function validLink(value: unknown): value is RoomTaskLink {
  if (!value || typeof value !== "object") return false;
  const { board, bot, task } = value as Partial<RoomTaskLink>;
  return typeof board === "string" && slug.test(board) && typeof bot === "string" && slug.test(bot)
    && typeof task === "string" && /^t_[0-9a-f]{8}$/.test(task);
}

/** Namespace by local installation and room, without storing home paths, room names or notes. */
export async function roomTaskKey(bridge: string, home: string, room: string): Promise<string> {
  const data = new TextEncoder().encode(JSON.stringify([bridge, home, room]));
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  return "omher.room-task.v1." + Array.from(bytes, (n) => n.toString(16).padStart(2, "0")).join("");
}

export function readLink(key: string): RoomTaskLink | null {
  try {
    const raw = localStorage.getItem(key);
    if (!raw || raw.length > 512) return null;
    const value: unknown = JSON.parse(raw);
    return validLink(value) ? { board: value.board, task: value.task, bot: value.bot } : null;
  } catch {
    return null;
  }
}

export function saveLink(key: string, link: RoomTaskLink | null): boolean {
  try {
    if (link === null) localStorage.removeItem(key);
    else if (validLink(link)) localStorage.setItem(key, JSON.stringify({ board: link.board, bot: link.bot, task: link.task }));
    else return false;
    return true;
  } catch {
    return false;
  }
}
