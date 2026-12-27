import { draftText, validDraft, type SavedDraft } from "./drafts";
import { RESUME_KEY, type ResumeSnap } from "./resume";
import { readStored, saveStored, storedKeys } from "../lib/storage";

type Drafts = ResumeSnap["drafts"];
export const DRAFT_PREFIX = RESUME_KEY + ".draft.";
const OLDER_KEY = RESUME_KEY + ".older";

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
export function saveDraftEdits(before: Drafts, local: Drafts): boolean {
  let ok = true;
  for (const key of new Set([...Object.keys(before), ...Object.keys(local)])) {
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

/** The snapshot was last written by a tab of an older version. That tab knows no keys and writes every chat as it
 *  remembers it, so only what differs from the last such snapshot was typed, sent or cleared there. */
export function takeOlderEdits(drafts: Drafts): void {
  const before: Drafts = JSON.parse(readStored(OLDER_KEY) || "{}");
  saveDraftEdits(before, drafts);
  saveStored(OLDER_KEY, JSON.stringify(before));
}
