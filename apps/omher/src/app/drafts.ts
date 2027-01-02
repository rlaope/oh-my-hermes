// Unsent composer text per chat (a bot's name, a SESSIONS chat's key, a Multi-Bot Room's `room/<id>`, or a terminal's
// `term::...` key). The composer reads its chat's draft when it mounts and writes every change here; the resume
// snapshot (resume.ts) saves eligible drafts, so a draft survives switching chats, a reload, a quit and an update restart.
import { maskSecrets } from "../lib/secrets";

export const MAX_LEN = 20_000;
export const MAX_HELD_ITEMS = 20;
export const MAX_RECOVERY = MAX_LEN + MAX_HELD_ITEMS * (MAX_LEN + 1);
export type SavedDraft = string | string[];

/** Swarm drafts are scoped to an assigned run and (optionally) one ticket. The new goal has no recipient yet. */
export function swarmDraftKey(run?: string, ticket?: string): string {
  return run ? "swarm/" + run + "/" + (ticket ?? "") : "swarm/";
}
export const isSwarmDraftKey = (key: string): boolean =>
  /^swarm\/(?:[a-f0-9]{32}\/(?:[A-Za-z0-9][A-Za-z0-9_-]{0,31})?)?$/.test(key);

// A computer named Room can own a bot called `room:alice`. A slash cannot occur in a peer or profile ID.
const ROOM_PREFIX = "room/";
export const roomDraftKey = (roomId: string): string => ROOM_PREFIX + roomId;
export const isRoomDraftKey = (key: string): boolean => key.startsWith(ROOM_PREFIX) && key.length > ROOM_PREFIX.length;

// Failed deliveries can outlive many turns. Keep their entire recovery, including
// the typed suffix, even if it takes more than one bounded storage value.
export function saveDraft(text: string): SavedDraft {
  if (text.length <= MAX_RECOVERY) return text;
  const parts: string[] = [];
  for (let i = 0; i < text.length; i += MAX_RECOVERY) parts.push(text.slice(i, i + MAX_RECOVERY));
  return parts;
}

export function validDraft(value: unknown): value is SavedDraft {
  const fits = (s: unknown) => typeof s === "string" && s.length > 0 && s.length <= MAX_RECOVERY;
  return Array.isArray(value)
    ? value.length > 1 && value.every((part, i) => fits(part) && (i === value.length - 1 || part.length === MAX_RECOVERY))
    : fits(value);
}

export const draftText = (draft: SavedDraft) => (typeof draft === "string" ? draft : draft.join(""));

// Keep an unchanged recovery across another restart. Editing it restores the normal limit.
const combined = new Set<string>();
const pendingRoomSends = new Map<string, symbol>();

const drafts = new Map<string, string>();
// Keep the first destination through edits. Host names are never added to saved drafts.
const draftHosts = new Map<string, string | null>();
export const checkDraftHost = (key: string, host: string) => !draftHosts.has(key) || draftHosts.get(key) === host;
const revisions = new Map<string, number>();
const proposals = new Map<string, { run: string; start: number }>();
export const draftRevision = (key: string) => revisions.get(key) ?? 0;
const fns = new Set<() => void>();
type TerminalCleanup = (released: (key: string) => boolean) => void;
const cleanups = new Set<TerminalCleanup>();

export function onTerminalDraftRelease(cleanup: TerminalCleanup): () => void {
  cleanups.add(cleanup);
  return () => cleanups.delete(cleanup);
}

// A peer and a bot can be named "term" and "s1". Neither name can contain a colon.
export function termDraftRoot(id: string, run = 1): string {
  const root = `term::${id}`;
  return run === 1 ? root : `${root}:run${run}`;
}

/** Once a replacement starts, every file in that run can still be reopened. A final close releases all runs. */
export function releaseTerminalDrafts(id: string, keepRun?: number): void {
  const root = termDraftRoot(id);
  const keep = keepRun && termDraftRoot(id, keepRun);
  const belongs = (key: string, base: string) => key === base || key.startsWith(`${base}:`);
  const released = (key: string) => belongs(key, root) && !(keep && belongs(key, keep));
  let changed = false;
  for (const entries of [drafts, draftHosts, revisions, proposals, combined]) {
    for (const key of entries.keys()) {
      if (!released(key)) continue;
      entries.delete(key);
      if (entries === drafts) changed = true;
    }
  }
  for (const cleanup of cleanups) cleanup(released);
  if (changed) for (const f of [...fns]) f();
}

export function getDraft(key: string): string {
  return drafts.get(key) ?? "";
}

export function setDraft(key: string, text: string, host?: string): void {
  pendingRoomSends.delete(key); // editing, clearing or disbanding supersedes a pending restore
  // Rooms edit this value directly. Apply the snapshot limit in buildResume, never while typing.
  const t = text.length > MAX_LEN && !isRoomDraftKey(key) && !host ? text.slice(0, MAX_LEN) : text;
  if (!t) draftHosts.delete(key);
  else if (host && !draftHosts.has(key)) draftHosts.set(key, host);
  if ((drafts.get(key) ?? "") === t) return;
  combined.delete(key);
  proposals.delete(key);
  revisions.set(key, draftRevision(key) + 1);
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

/** An insertion must fit as a whole. Only an identical final block is already in place. */
export function appendTextToDraft(key: string, snippet: string, limit = MAX_LEN): string | null {
  if (!key || !snippet.trim()) return null;
  const before = getDraft(key);
  if (before === snippet || before.endsWith("\n\n" + snippet)) return before;
  const gap = !before || before.endsWith("\n\n") ? "" : before.endsWith("\n") ? "\n" : "\n\n";
  const next = before + gap + snippet;
  if (next.length > Math.min(limit, MAX_LEN)) return null;
  setDraft(key, next);
  return getDraft(key) === next ? next : null;
}

/** Replace only the last untouched request from this plan. A user edit, even an undo, breaks that link. */
export function putPlanDraft(key: string, run: string, text: string): string | null {
  const prior = proposals.get(key);
  const current = getDraft(key);
  const prefix = prior?.run === run ? current.slice(0, prior.start) : current;
  const before = !prefix || prefix.endsWith("\n") ? prefix : prefix + "\n";
  const next = before + text;
  if (!key || !text || next.length > MAX_LEN) return null;
  setDraft(key, next);
  if (getDraft(key) !== next) return null;
  proposals.set(key, { run, start: before.length });
  return next;
}

export function allDrafts(): Record<string, string> {
  return Object.fromEntries(
    [...drafts].filter(([key, text]) => (isRoomDraftKey(key) || text.length <= MAX_LEN || combined.has(key)) && maskSecrets(text) === text),
  );
}

/** Put saved drafts back (a draft already typed in this page load wins). */
export function loadDrafts(saved: Record<string, SavedDraft>): void {
  for (const [k, value] of Object.entries(saved)) {
    if (drafts.has(k) || !validDraft(value)) continue;
    const v = draftText(value);
    if (v.length > MAX_LEN) combined.add(k);
    drafts.set(k, v);
    draftHosts.set(k, null);
  }
}

export function onDraftChange(fn: () => void): () => void {
  fns.add(fn);
  return () => fns.delete(fn);
}

/** Tests only. */
export function clearDrafts(): void {
  drafts.clear();
  combined.clear();
  draftHosts.clear();
  revisions.clear();
  proposals.clear();
  pendingRoomSends.clear();
}
