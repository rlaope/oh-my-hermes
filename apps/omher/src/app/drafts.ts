// Unsent composer text per chat (a bot's name, a SESSIONS chat's key, or a Multi-Bot Room's `room/<id>`). The
// composer reads its chat's draft when it mounts and writes every change here; the resume snapshot (resume.ts)
// saves the map, so a draft survives switching chats, a reload, a quit and an update restart.
const MAX_LEN = 20_000;

// A computer named Room can own a bot called `room:alice`. A slash cannot occur in a peer or profile ID.
const ROOM_PREFIX = "room/";
export const roomDraftKey = (roomId: string): string => ROOM_PREFIX + roomId;
export const isRoomDraftKey = (key: string): boolean => key.startsWith(ROOM_PREFIX) && key.length > ROOM_PREFIX.length;

const pendingRoomSends = new Map<string, symbol>();

const drafts = new Map<string, string>();
const fns = new Set<() => void>();

export function getDraft(key: string): string {
  return drafts.get(key) ?? "";
}

export function setDraft(key: string, text: string): void {
  pendingRoomSends.delete(key); // editing, clearing or disbanding supersedes a pending restore
  // Rooms edit this value directly. Apply the snapshot limit in buildResume, never while typing.
  const t = text.length > MAX_LEN && !isRoomDraftKey(key) ? text.slice(0, MAX_LEN) : text;
  if ((drafts.get(key) ?? "") === t) return;
  if (t) drafts.set(key, t);
  else drafts.delete(key);
  for (const f of [...fns]) f();
}

/** Picking a file starts a new draft even before the upload finishes. */
export function cancelRoomDraftRestore(roomId: string): void {
  pendingRoomSends.delete(roomDraftKey(roomId));
}

/** Clear on submit. A late rejection restores the original text only if nothing else took its place.
 *  A new room's first message comes from the create form and has no stored draft yet. */
export function takeRoomDraft(roomId: string, text: string, onRestore?: () => void): (accepted: boolean) => void {
  const key = roomDraftKey(roomId);
  const draft = getDraft(key) || text;
  const request = Symbol();
  setDraft(key, "");
  pendingRoomSends.set(key, request);
  return (accepted) => {
    if (pendingRoomSends.get(key) !== request) return;
    pendingRoomSends.delete(key);
    if (!accepted) {
      setDraft(key, draft);
      onRestore?.(); // reply target and staged files belong to the same draft, even when text is empty
    }
  };
}

export function allDrafts(): Record<string, string> {
  return Object.fromEntries(drafts);
}

/** Put saved drafts back (a draft already typed in this page load wins). */
export function loadDrafts(saved: Record<string, string>): void {
  for (const [k, v] of Object.entries(saved)) if (!drafts.has(k) && v) drafts.set(k, v.slice(0, MAX_LEN));
}

export function onDraftChange(fn: () => void): () => void {
  fns.add(fn);
  return () => fns.delete(fn);
}

/** Tests only. */
export function clearDrafts(): void {
  drafts.clear();
  pendingRoomSends.clear();
}
