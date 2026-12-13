import { answerSoFar, turnHasActivity, type TimelineItem, type Turn } from "../../state/store";

/** Reorders each turn's activity row directly after its own interim `progress` notes so the live
 *  "Working · elapsed · skills" line (and any active subagents card) follows underneath the latest
 *  interim progress note rather than staying pinned above them. Turns without progress notes keep
 *  their exact original order (and return the input reference unchanged). */
export function orderTimeline(items: TimelineItem[]): TimelineItem[] {
  let out: TimelineItem[] | undefined;
  for (let i = 0; i < items.length; i++) {
    const cur = items[i]!;
    if (cur.kind !== "activity") continue;
    const turnId = cur.id;
    let lastProg = -1;
    for (let j = i + 1; j < items.length; j++) {
      const nxt = items[j]!;
      if (nxt.kind === "progress" && nxt.turnId === turnId) {
        lastProg = j;
      } else if (nxt.kind === "assistant" || nxt.kind === "user" || nxt.kind === "activity") {
        break;
      }
    }
    if (lastProg > i) {
      // Each affected range ends before the next activity. Shift only that range once, without
      // splicing the rest of a long history twice for every turn that has a progress note.
      out ??= items.slice();
      for (let k = i; k < lastProg; k++) out[k] = items[k + 1];
      out[lastProg] = cur;
      i = lastProg;
    }
  }
  return out ?? items;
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
  for (let k = index + 1; k < items.length; k++) {
    const n = items[k]!;
    if (n.kind === "assistant" && !n.command) return false;
    if (n.kind === "user") break;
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
