// Line comments on the Diff tab, and the one text they go out as (BOUNDARY.md rule 81). A comment keeps the file's
// path, the line's number (in the new file; in the old file for a removed line, marked `old`), the line's text and
// what the person wrote. Comments live in this page's memory only, per bot and worktree; nothing is written to disk or
// to the repository. They go when they are sent, when the person clears them, or when the worktree's diff changes
// (its scope or patch differs from the one they were written on): a line number of an older diff may point at another
// line now. The bundle is fixed English text, like the Hand to first message (handover/message.ts): every name and
// every line of the repository goes through printable(), so a control character, a line separator or a bidi control
// shows as an escape and cannot start a line of its own; the whole text stays under MESSAGE_CHARS by construction.
import { useSyncExternalStore } from "react";
import { codeSpan, MESSAGE_CHARS, NAME_CHARS, printable } from "../handover/message";

export interface DiffComment {
  id: string;
  path: string;
  side: "new" | "old";
  line: number;
  /** the line's text as the diff shows it, without its +/- sign */
  text: string;
  /** what the person wrote */
  body: string;
}

/** The most characters of a line's text quoted after `>`. */
export const LINE_TEXT_CHARS = 160;
/** The most characters of one comment's body, its indents included. */
export const COMMENT_CHARS = 1500;

// ---- the bundle --------------------------------------------------------------------------------------------------

/** One comment's body: each of its lines printable and indented two spaces, at most COMMENT_CHARS in all. */
function bodyLines(body: string): string[] {
  const out: string[] = [];
  let used = 0;
  for (const raw of body.replace(/\r\n?/g, "\n").trim().split("\n")) {
    const room = COMMENT_CHARS - used - 2;
    if (room < 2) {
      out.push("  …");
      break;
    }
    const l = `  ${printable(raw.trimEnd(), room)}`;
    out.push(l);
    used += [...l].length;
  }
  return out;
}

/** One comment as the bundle writes it: `- \`path:line\` (old) > text`, then its body indented. */
function entry(c: DiffComment, withText: boolean): string {
  const where = codeSpan(printable(`${c.path}:${c.line}`, NAME_CHARS - 2));
  const old = c.side === "old" ? " (old)" : "";
  const text = c.text.trim();
  const quote = withText && text ? ` > ${printable(text, LINE_TEXT_CHARS)}` : "";
  return [`- ${where}${old}${quote}`, ...bodyLines(c.body)].join("\n");
}

const size = (s: string) => [...s].length;

/** The text sent to a bot's composer or a terminal agent's input. `ref`: the worktree's branch, else its short sha. */
export function diffBundle(ref: string, comments: DiffComment[]): string {
  const head = `Review comments on ${printable(ref.trim() || "this worktree", 80)} (${comments.length}):`;
  const join = (es: string[]) => [head, ...es].join("\n");
  const full = join(comments.map((c) => entry(c, true)));
  if (size(full) <= MESSAGE_CHARS) return full;
  // too long: the quoted line texts go first, then the comments that do not fit are counted
  const bare = comments.map((c) => entry(c, false));
  const short = join(bare);
  if (size(short) <= MESSAGE_CHARS) return short;
  const kept: string[] = [];
  let len = size(head);
  for (let i = 0; i < bare.length; i++) {
    const more = `… and ${bare.length - i - 1} more`;
    const room = MESSAGE_CHARS - (i < bare.length - 1 ? size(more) + 1 : 0);
    if (len + 1 + size(bare[i]!) > room) break;
    kept.push(bare[i]!);
    len += 1 + size(bare[i]!);
  }
  return join([...kept, `… and ${bare.length - kept.length} more`]);
}

// ---- the page's comments -----------------------------------------------------------------------------------------

/** A short fingerprint of the diff the comments were written on (FNV-1a over scope, optional base/head commits and patch). */
export function diffStamp(d: { scope: string; patch: string; base?: string; head?: string } | null | undefined): string {
  if (!d) return "";
  const s = d.base || d.head ? `${d.scope}\n${d.base ?? ""}\n${d.head ?? ""}\n${d.patch}` : `${d.scope}\n${d.patch}`;
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return `${s.length}:${h.toString(16)}`;
}

const lists = new Map<string, { stamp: string; list: DiffComment[] }>();
const subs = new Set<() => void>();
let version = 0;
let seq = 0;
const EMPTY: DiffComment[] = [];
const emit = () => {
  version++;
  for (const f of [...subs]) f();
};

/** The key of one bot's comments on one worktree. */
export const commentsKey = (bot: string, worktree: string) => `${bot}\n${worktree}`;

/** The comments of `key`, as written on the diff `stamp`; comments written on another diff are not shown. */
export function commentsOf(key: string, stamp: string): DiffComment[] {
  const e = lists.get(key);
  return e && e.stamp === stamp ? e.list : EMPTY;
}

/** The diff of `key` now reads `stamp`: comments written on another one go. */
export function syncComments(key: string, stamp: string): void {
  const e = lists.get(key);
  if (e && e.stamp !== stamp) {
    lists.delete(key);
    emit();
  }
}

export function addComment(key: string, stamp: string, c: Omit<DiffComment, "id">): DiffComment {
  const made = { ...c, id: `dc${++seq}` };
  const e = lists.get(key);
  lists.set(key, { stamp, list: [...(e && e.stamp === stamp ? e.list : []), made] });
  emit();
  return made;
}

export function removeComment(key: string, id: string): void {
  const e = lists.get(key);
  if (!e) return;
  const list = e.list.filter((c) => c.id !== id);
  if (list.length) lists.set(key, { ...e, list });
  else lists.delete(key);
  emit();
}

export function clearComments(key: string): void {
  if (lists.delete(key)) emit();
}

/** Re-renders on every change of any worktree's comments. */
export function useCommentsVersion(): number {
  return useSyncExternalStore(
    (f) => {
      subs.add(f);
      return () => void subs.delete(f);
    },
    () => version,
    () => version,
  );
}
