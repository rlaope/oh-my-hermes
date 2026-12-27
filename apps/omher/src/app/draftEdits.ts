import { draftText, isRoomDraftKey, validDraft, type SavedDraft } from "./drafts";
import { isBotDraftKey, peerRecoveryBot, RESUME_KEY, type ResumeSnap } from "./resume";
import { readStored, saveStored, storedKeys } from "../lib/storage";

type Drafts = ResumeSnap["drafts"];
export const DRAFT_PREFIX = RESUME_KEY + ".draft.";

// The snapshot also carries drafts for older versions. A closing tab cannot
// wait for another writer, so each edited conversation has its own final say.
// A deletion must survive a tab writing back an older snapshot.
export function readDraftEdits(drafts: Drafts): Drafts {
  const merged = new Map(Object.entries(drafts));
  for (const key of storedKeys(DRAFT_PREFIX)) {
    const raw = readStored(key);
    if (!raw) continue;
    const chat = key.slice(DRAFT_PREFIX.length);
    try {
      const value: unknown = JSON.parse(raw);
      if (value === null) merged.delete(chat);
      else if (validDraft(value)) merged.set(chat, value);
    } catch { /* use the snapshot for this chat */ }
  }
  return Object.fromEntries(merged);
}

/** Advance the tab's baseline per successful key. A failed sibling or snapshot
 *  must not cause a retry to overwrite a newer edit in another tab. */
export function saveDraftEdits(before: Drafts, local: Drafts, bots: readonly string[]): boolean {
  let ok = true;
  for (const key of new Set([...Object.keys(before), ...Object.keys(local)])) {
    // A peer can be explicitly removed even when there are no local bots.
    if (!bots.length && !peerRecoveryBot(key)) continue;
    // Agent sessions live only in the snapshot.
    if (!isBotDraftKey(key, bots) && !isRoomDraftKey(key) && (key.startsWith("agent:") || Object.hasOwn(local, key))) continue;
    const old = Object.hasOwn(before, key) ? draftText(before[key]) : "";
    const value: SavedDraft | null = Object.hasOwn(local, key) ? local[key] : null;
    if (old === (value ? draftText(value) : "")) continue;
    if (!saveStored(DRAFT_PREFIX + key, JSON.stringify(value))) {
      ok = false;
      continue;
    }
    if (value === null) delete before[key];
    else Object.defineProperty(before, key, { value, configurable: true, enumerable: true, writable: true });
  }
  return ok;
}
