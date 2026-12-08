export interface MentionOption {
  handle: string;
  displayName: string;
  profile: string;
  isAll?: boolean;
}

export interface ActiveMention {
  start: number;
  end: number;
  query: string;
}

const HANDLE_CHAR_RE = /^[A-Za-z0-9._:-]*$/;

/** Find an active `@query` right before `caret` (must start at index 0 or after whitespace / opening punctuation). */
export function activeMentionAt(text: string, caret: number): ActiveMention | null {
  if (caret <= 0 || caret > text.length) return null;
  const before = text.slice(0, caret);
  const at = before.lastIndexOf("@");
  if (at < 0) return null;
  if (at > 0 && !/[\s([{"']/.test(before[at - 1])) return null;
  const query = before.slice(at + 1);
  if (!HANDLE_CHAR_RE.test(query)) return null;
  return { start: at, end: caret, query };
}

/** Filter room member handles (plus `@everyone`) by prefix/substring match against handle or display name. */
export function filterMentionOptions(
  members: readonly { handle: string; display_name: string; profile: string }[],
  query: string,
  allLabel: string,
): MentionOption[] {
  const q = query.trim().toLowerCase();
  const base: MentionOption[] = [
    ...members.map((m) => ({
      handle: m.handle,
      displayName: m.display_name || m.handle,
      profile: m.profile,
    })),
    { handle: "everyone", displayName: allLabel, profile: "", isAll: true },
  ];
  if (!q) return base;
  return base.filter(
    (opt) => opt.handle.toLowerCase().includes(q) || opt.displayName.toLowerCase().includes(q),
  );
}

/** Replace `[start, end)` with `@handle ` and return the new text and caret offset. */
export function applyMention(
  text: string,
  start: number,
  end: number,
  handle: string,
): { nextText: string; nextCaret: number } {
  const after = text.slice(end);
  const needsSpace = !after.startsWith(" ");
  const inserted = `@${handle}${needsSpace ? " " : ""}`;
  const nextText = text.slice(0, start) + inserted + after;
  return { nextText, nextCaret: start + inserted.length };
}

export interface MentionSegment {
  text: string;
  mention: boolean;
}

const MENTION_SCAN_RE = /@([A-Za-z0-9][A-Za-z0-9._:-]*)/g;

/** Split message text into plain runs and known `@handle` / `@everyone` / `@all` highlight runs. */
export function splitMentions(text: string, knownHandles: ReadonlySet<string>): MentionSegment[] {
  if (!text.includes("@")) return [{ text, mention: false }];
  const out: MentionSegment[] = [];
  let last = 0;
  for (const m of text.matchAll(MENTION_SCAN_RE)) {
    const idx = m.index ?? 0;
    const rawHandle = m[1].toLowerCase();
    const boundaryOk = idx === 0 || /[\s([{"']/.test(text[idx - 1]);
    const valid = boundaryOk && (rawHandle === "everyone" || rawHandle === "all" || knownHandles.has(rawHandle));
    if (!valid) continue;
    if (idx > last) out.push({ text: text.slice(last, idx), mention: false });
    out.push({ text: m[0], mention: true });
    last = idx + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), mention: false });
  return out.length > 0 ? out : [{ text, mention: false }];
}
