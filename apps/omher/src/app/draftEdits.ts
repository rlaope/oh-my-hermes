import { draftText, validDraft, type SavedDraft } from "./drafts";
import { RESUME_KEY, type ResumeSnap } from "./resume";
import { readStored, saveStored, storedKeys } from "../lib/storage";

type Drafts = ResumeSnap["drafts"];
/** A chat's text, null once it was sent or cleared, and how often the older version had changed that chat by then. */
type Edit = { draft: SavedDraft | null; n: number };
export const DRAFT_PREFIX = RESUME_KEY + ".draft.";
const OLDER_KEY = RESUME_KEY + ".older";

const isEdit = (v: unknown): v is Edit => {
  const edit = v as Edit | null;
  return Number.isSafeInteger(edit?.n) && (edit!.draft === null || validDraft(edit!.draft));
};
const parsed = (key: string): unknown => {
  try {
    return JSON.parse(readStored(key) || "null");
  } catch {
    return null;
  }
};
/** What the older version said last, per chat; null when that is not known. */
const readOlder = () => {
  const all = parsed(OLDER_KEY);
  return all && typeof all === "object" && Object.values(all).every(isEdit) ? new Map<string, Edit>(Object.entries(all)) : null;
};

// The snapshot also carries drafts for older versions. A closing tab cannot
// wait for another writer, so each edited conversation has its own final say,
// unless the older version changed that conversation after it.
export function readDraftEdits(drafts: Drafts): Drafts {
  const merged = new Map<string, Edit["draft"]>(Object.entries(drafts));
  const older = readOlder();
  older?.forEach(({ draft }, chat) => merged.set(chat, draft));
  for (const key of storedKeys(DRAFT_PREFIX)) {
    const chat = key.slice(DRAFT_PREFIX.length);
    const edit = parsed(key);
    if (isEdit(edit) && edit.n >= (older?.get(chat)?.n ?? 0)) merged.set(chat, edit.draft);
  }
  return Object.fromEntries([...merged].filter((e): e is [string, SavedDraft] => e[1] !== null));
}

/** Advance the tab's baseline per successful key. A failed sibling or snapshot
 *  must not cause a retry to overwrite a newer edit in another tab. */
export function saveDraftEdits(before: Drafts, local: Drafts): boolean {
  const older = readOlder();
  let ok = true;
  for (const key of new Set([...Object.keys(before), ...Object.keys(local)])) {
    const old = Object.hasOwn(before, key) ? draftText(before[key]) : "";
    const value: SavedDraft | null = Object.hasOwn(local, key) ? local[key] : null;
    if (old === (value ? draftText(value) : "")) continue;
    if (!saveStored(DRAFT_PREFIX + key, JSON.stringify({ draft: value, n: older?.get(key)?.n ?? 0 }))) ok = false;
    else if (value === null) delete before[key];
    else Object.defineProperty(before, key, { value, configurable: true, enumerable: true, writable: true });
  }
  return ok;
}

/** The snapshot was last written by a tab of an older version. That tab knows no keys and writes every chat as it
 *  remembers it, so only what differs from the last such snapshot was typed, sent or cleared there. This writes no chat:
 *  two tabs that take the same snapshot at once write the same record, and neither can undo what the other saved. */
export function takeOlderEdits(drafts: Drafts): void {
  const older = readOlder();
  const next = new Map(older);
  for (const chat of new Set([...next.keys(), ...Object.keys(drafts)])) {
    const draft = Object.hasOwn(drafts, chat) ? drafts[chat] : null;
    const last = next.get(chat);
    const own = parsed(DRAFT_PREFIX + chat);
    if (!older) next.set(chat, { draft, n: isEdit(own) ? own.n : 0 });
    else if (draftText(last?.draft ?? "") !== draftText(draft ?? "")) next.set(chat, { draft, n: (last?.n ?? 0) + 1 });
  }
  saveStored(OLDER_KEY, JSON.stringify(Object.fromEntries(next)));
}
