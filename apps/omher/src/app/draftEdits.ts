import { draftText, validDraft, type SavedDraft } from "./drafts";
import { isBotDraftKey, peerRecoveryBot, RESUME_KEY, type ResumeSnap } from "./resume";
import { readStored, saveStored, storedKeys } from "../lib/storage";

type Drafts = ResumeSnap["drafts"];
/** Chat → held row ID → position in this exact draft, in JS string units. */
export type HeldOffsets = Map<string, Record<string, number>>;
export const DRAFT_PREFIX = RESUME_KEY + ".draft.";

// The snapshot also carries drafts for older versions. A closing tab cannot
// wait for another writer, so each edited conversation has its own final say.
// A deletion must survive a tab writing back an older snapshot.
export function readDraftEdits(drafts: Drafts, offsets?: HeldOffsets): Drafts {
  offsets?.clear();
  const merged = new Map(Object.entries(drafts));
  for (const key of storedKeys(DRAFT_PREFIX)) {
    const raw = readStored(key);
    if (!raw) continue;
    const chat = key.slice(DRAFT_PREFIX.length);
    try {
      const value: unknown = JSON.parse(raw);
      if (value === null) merged.delete(chat);
      else if (validDraft(value)) merged.set(chat, value);
      else if (value && typeof value === "object" && "draft" in value && validDraft(value.draft)) {
        merged.set(chat, value.draft);
        if (offsets && "held" in value && value.held && typeof value.held === "object") {
          const positions: Record<string, number> = {};
          for (const [id, at] of Object.entries(value.held)) {
            if (/^[a-f0-9]{32}$/.test(id) && Number.isSafeInteger(at) && at >= 0) positions[id] = at;
          }
          offsets.set(chat, positions);
        }
      }
    } catch { /* use the snapshot for this chat */ }
  }
  return Object.fromEntries(merged);
}

/** Advance the tab's baseline per successful key. A failed sibling or snapshot
 *  must not cause a retry to overwrite a newer edit in another tab. */
export function saveDraftEdits(
  before: Drafts, local: Drafts, bots: readonly string[],
  keys: Iterable<string> = new Set([...Object.keys(before), ...Object.keys(local)]),
  offsets?: { before: HeldOffsets; local: HeldOffsets },
): boolean {
  let ok = true;
  for (const key of keys) {
    // A peer can be explicitly removed even when there are no local bots.
    if (!bots.length && !peerRecoveryBot(key)) continue;
    // Agent sessions live only in the snapshot.
    if (!isBotDraftKey(key, bots) && (key.startsWith("agent:") || Object.hasOwn(local, key))) continue;
    const old = Object.hasOwn(before, key) ? draftText(before[key]) : "";
    const value: SavedDraft | null = Object.hasOwn(local, key) ? local[key] : null;
    const held = value && offsets?.local.get(key);
    // Queuing the entire composer can leave the recovery text unchanged.
    const moved = held && Object.entries(held).some(([id, at]) => offsets?.before.get(key)?.[id] !== at);
    if (old === (value ? draftText(value) : "") && !moved) continue;
    // One write binds the offsets to this revision. A sibling tab's plain edit
    // replaces them even if it happens to contain the same complete lines.
    if (!saveStored(DRAFT_PREFIX + key, JSON.stringify(held ? { draft: value, held } : value))) {
      ok = false;
      continue;
    }
    if (held) offsets?.before.set(key, held);
    else offsets?.before.delete(key);
    if (value === null) delete before[key];
    else Object.defineProperty(before, key, { value, configurable: true, enumerable: true, writable: true });
  }
  return ok;
}
