import { answerSoFar, terminalPreview, turnHasActivity, withSavedDuration, type ActivityItem, type ApprovalItem, type ReceiptItem, type TimelineItem, type Turn } from "../../state/store";

/** Keep live work under its progress notes. In Bot Chat and threads a finished log belongs to its
 *  exact answer, even across a steer, a command result or a resolved card. Only the view moves it:
 *  ask ownership, answer insertion and history merging still use the original chronological rows. */
export function orderTimeline(items: TimelineItem[], botChat = true): TimelineItem[] {
  // A resumed run's previous decisions are inert. Keep the live line next to its pending card.
  if (botChat && items.some((i) => i.kind === "activity" && i.turn.resumed?.receipts.length)) {
    items = items.flatMap((i) => i.kind === "activity" && i.turn.resumed?.receipts.length ? [...i.turn.resumed.receipts, i] : [i]);
  }
  let out: TimelineItem[] | undefined;
  for (let i = 0; i < items.length; i++) {
    const cur = items[i]!;
    if (cur.kind !== "activity") continue;
    const answer = botChat && cur.turn.outcome === "done" ? cur.turn.answerId : undefined;
    let target = i;
    let notes = true;
    for (let j = i + 1; j < items.length; j++) {
      const nxt = items[j]!;
      if (nxt.kind === "activity") break;
      if (nxt.kind === "assistant" && !nxt.command && nxt.id === answer) {
        target = j;
        break;
      }
      if (nxt.kind === "assistant" || nxt.kind === "user") {
        if (!answer) break;
        notes = false;
      }
      if (notes && nxt.kind === "progress" && nxt.turnId === cur.id) target = j;
    }
    if (target > i) {
      // Each affected range ends before the next activity. Shift only that range once, without
      // splicing the rest of a long history twice for every turn that has a progress note.
      out ??= items.slice();
      for (let k = i; k < target; k++) out[k] = items[k + 1];
      out[target] = cur;
      i = target;
    }
  }
  return botChat ? withSavedWork(out ?? items) : out ?? items;
}

/** Preserve the transcript's order, using each richer observed row at most once. A live-only
 *  step (e.g. an unrecorded tool) must survive even when the transcript window is shorter. */
function mergeWork<T>(saved: T[], observed: T[], key: (item: T) => string, identity: (item: T) => string | undefined,
  legacyMatch?: (saved: T, observed: T) => T, exactMatch?: (saved: T, observed: T) => T): T[] {
  if (!observed.length) return saved;
  if (!saved.length) return observed;
  const used = new Set<T>();
  const exact = new Map<T, T>();
  // Reserve exact matches before considering previews. A retry can have an identical
  // preview and an opposite result. Different known keys must never match.
  const byId = new Map(observed.map((row) => [identity(row), row]));
  for (const row of saved) {
    const id = identity(row);
    const seen = id && byId.get(id);
    if (!seen || used.has(seen)) continue;
    exact.set(row, exactMatch ? exactMatch(row, seen) : seen);
    used.add(seen);
  }
  const matches = new Map<string, T[]>();
  for (let i = observed.length - 1; i >= 0; i--) {
    if (used.has(observed[i])) continue;
    const id = key(observed[i]);
    const group = matches.get(id) ?? [];
    group.push(observed[i]);
    matches.set(id, group);
  }
  const merged = saved.map((row) => {
    if (exact.has(row)) return exact.get(row)!;
    const group = matches.get(key(row));
    if (!group?.length) return row;
    let index = group.length - 1;
    if (identity(row)) while (index >= 0 && identity(group[index])) index--;
    if (index < 0) return row;
    const [seen] = group.splice(index, 1);
    used.add(seen);
    return legacyMatch ? legacyMatch(row, seen) : seen;
  });
  for (const row of observed) if (!used.has(row)) merged.push(row);
  return merged.length === observed.length && merged.every((row, i) => row === observed[i]) ? observed : merged;
}

/** A read can overlap live events. A retained partial turn gets the missing steps and receipts
 *  of that exact reply. Historical rows never enter the live event or prompt queues. */
function withSavedWork(items: TimelineItem[]): TimelineItem[] {
  if (!items.some((i) => i.kind === "assistant" && i.workLog)) return items;
  const turns = new Map<string, ActivityItem>();
  const decisions = new Map<string, (ApprovalItem | ReceiptItem)[]>();
  for (const i of items) {
    if (i.kind === "activity" && i.turn.answerId) turns.set(i.turn.answerId, i);
    if ((i.kind === "receipt" || i.kind === "approval" && i.resolved && !i.expired && !i.plan && !i.subagent) && i.turnId) {
      const group = decisions.get(i.turnId) ?? [];
      group.push(i);
      decisions.set(i.turnId, group);
    }
  }
  const replaced = new Set<TimelineItem>();
  const blocks = new Map<TimelineItem, TimelineItem[]>();
  for (const item of items) {
    if (item.kind !== "assistant" || !item.workLog) continue;
    const seen = turns.get(item.id);
    if (seen && seen.turn.outcome !== "done") continue;
    const log = item.workLog.find((r) => r.kind === "activity");
    const saved = item.workLog.filter((r) => r.kind === "receipt");
    const id = seen?.id ?? log?.id ?? saved[0]?.turnId;
    const observed = decisions.get(id) ?? [];
    // A caption may have become available only after the resumed command completed.
    const confirmed = new Set(saved.flatMap((r) => r.receiptKey && r.command ? [r.receiptKey] : []));
    const receipts = mergeWork<ApprovalItem | ReceiptItem>(
      saved.map((r) => r.turnId === id ? r : { ...r, turnId: id }),
      observed.filter((r) => !(r.kind === "receipt" && !r.command && r.receiptKey && confirmed.has(r.receiptKey))),
      (r) => r.resolved + ":" + terminalPreview(r.command, 160), (r) => r.receiptKey,
    );
    for (const row of observed) replaced.add(row);
    // Keep the answer and its disclosure adjacent even when a denial stays visible.
    const block: TimelineItem[] = [...receipts, item];
    if (seen) {
      replaced.add(seen);
      const steps = mergeWork(
        log?.turn.steps ?? [], seen.turn.steps,
        (s) => s.name + ":" + terminalPreview(s.detail, 160), (s) => s.workKey,
        // An older peer can lack a key. Never let an ambiguous preview erase a recorded result.
        (saved, live) => saved.ok !== undefined && saved.ok !== live.ok ? saved : live,
        withSavedDuration,
      );
      block.push(steps === seen.turn.steps ? seen : { ...seen, turn: { ...seen.turn, steps } });
    } else if (log) block.push(log);
    blocks.set(item, block);
  }
  const out: TimelineItem[] = [];
  for (const item of items) {
    const block = blocks.get(item);
    if (block) out.push(...block);
    else if (!replaced.has(item)) out.push(item);
  }
  return out;
}

/** A log still carries its start time. Use the answer's date for the pair so a long run cannot
 *  insert yesterday's divider below today's answer or repeat a quiet-gap label on the next row. */
export function isAnswerLog(items: TimelineItem[], at: number): boolean {
  const row = items[at];
  const prev = items[at - 1];
  return row?.kind === "activity" && row.turn.outcome === "done" &&
    prev?.kind === "assistant" && !prev.command && prev.id === row.turn.answerId;
}

/** Put accepted command receipts inside their own finished log. A decision
 *  still awaiting an answer, a denial or a missing answer stays in the chat.
 *  Filtering is view-only, so the store retains the original command and order. */
export function foldApprovalReceipts(items: TimelineItem[]) {
  const receipts = new Map<string, (ApprovalItem | ReceiptItem)[]>();
  if (!items.some((it) => it.kind === "receipt" || it.kind === "approval" && it.resolved && it.turnId)) return { items, receipts };
  const logs = new Set<string>();
  items.forEach((it, i) => {
    if (it.kind === "activity" && it.turn.steps.length && isAnswerLog(items, i)) logs.add(it.turn.id);
  });
  const visible = items.filter((it) => {
    if (it.kind !== "approval" && it.kind !== "receipt") return true;
    if (!it.resolved || it.resolved === "deny" || !it.turnId || !logs.has(it.turnId)) return true;
    if (it.kind === "approval" && (it.expired || it.plan || it.subagent || !it.command?.trim())) return true;
    const group = receipts.get(it.turnId) ?? [];
    group.push(it);
    receipts.set(it.turnId, group);
    return false;
  });
  return { items: receipts.size ? visible : items, receipts };
}

/** Whether an interim `progress` note renders the bot's avatar: never while the turn has a live
 *  face (`typing`, `activity`, `streaming`) or a final assistant reply in the same turn, so there
 *  is strictly one avatar per turn. Only the first progress note of a progress-only ended turn
 *  (e.g. interrupted before a final reply) carries the one avatar. */
export function progressShowsFace(
  items: TimelineItem[],
  index: number,
  liveTurnId: string | undefined,
  faceRow: ReturnType<typeof liveFaceRow>,
): boolean {
  const it = items[index];
  if (!it || it.kind !== "progress") return false;
  if (liveTurnId === it.turnId && faceRow !== null) return false;
  for (let k = index - 1; k >= 0; k--) {
    const p = items[k]!;
    if (p.kind === "progress" && p.turnId === it.turnId) return false;
    if (p.kind === "user") break;
  }
  let crossedUser = false;
  for (let k = index + 1; k < items.length; k++) {
    const n = items[k]!;
    if (n.kind === "user") crossedUser = true;
    if (n.kind === "assistant" && !n.command && !crossedUser) return false;
    if (n.kind === "activity") {
      if (n.id !== it.turnId) break;
      // Across a steer, only this turn's own answer can suppress the progress note's face.
      if (isAnswerLog(items, k)) return false;
    }
  }
  return true;
}

/** Which row of a running turn carries the bot's ringed face: the typing bubble until the live activity line has
 *  something to say, then that line (a status, a tool step, "Waiting for approval" beside an ask card), which takes
 *  the dots' place and height, then the answer being written (once a whole line of it shows). One face in the live
 *  run at every moment, in the same column and at the same height, so the face never blinks out or moves when the
 *  first status ("OMH — recalled 2 memories") arrives. A bot bubble that landed after the line (an answer mid-turn,
 *  an away session) carries its own face, so the line then has none. */
export function liveFaceRow(items: TimelineItem[], turn: Turn | null | undefined, typing: boolean, writing = turn ? answerSoFar(turn) : ""): "typing" | "activity" | "streaming" | null {
  if (!turn) return null;
  if (writing) return "streaming";
  if (typing) return "typing";
  if (!turnHasActivity(turn)) return null;
  const at = items.findIndex((i) => i.kind === "activity" && i.id === turn.id);
  if (at < 0) return null;
  for (let k = at + 1; k < items.length; k++) if (items[k].kind === "assistant") return null;
  return "activity";
}

// the same rule the transcript draws faces by (Timeline's botSpoke): a bot bubble after another bot bubble hides its
// face, a command answer always draws its own
const spoke = (it?: TimelineItem) => it?.kind === "assistant" && !it.command;

/** The bot bubble that carries the live face once an answer landed mid-turn and the bot works on (no live row holds
 *  the face then): the bubble that draws the face of the last run of bot answers after the live line (or after the
 *  person's last message when the turn has no line yet). A watch or command bubble draws its own face, so a run stops
 *  there and those never carry the live one. Without it the chat showed no live face for the rest of the turn while
 *  the sidebar kept acting the work out. None when neither the line nor the person's message is in the window: an
 *  older turn's bubble must not come alive. */
export function midTurnFace(items: TimelineItem[], turn: Turn | null | undefined, faceRow: ReturnType<typeof liveFaceRow>): string | undefined {
  if (!turn || turn.endedAt != null || faceRow !== null) return undefined;
  let base = items.findIndex((i) => i.kind === "activity" && i.id === turn.id);
  if (base < 0) for (let k = items.length - 1; k >= 0; k--) if (items[k].kind === "user") { base = k; break; }
  if (base < 0) return undefined;
  for (let k = items.length - 1; k > base; k--) {
    const it = items[k];
    if (it.kind !== "assistant" || it.command || it.watch || it.previewOnly) continue;
    let first = k;
    while (first - 1 > base && spoke(items[first - 1])) first--;
    // the run's head draws the face; a watch answer heading it keeps its own still face, and the first plain answer
    // after it is the one that comes alive (Timeline draws the face there)
    while (first < k) {
      const head = items[first];
      if (head.kind === "assistant" && !head.watch && !head.previewOnly) break;
      first++;
    }
    return items[first].id;
  }
  return undefined;
}
