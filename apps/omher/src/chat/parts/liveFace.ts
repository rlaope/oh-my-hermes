import { answerSoFar, turnHasActivity, type TimelineItem, type Turn } from "../../state/store";

/** Which row of a running turn carries the bot's ringed face: the typing bubble until the live activity line has
 *  something to say, then that line (a status, a tool step, "Waiting for approval" beside an ask card), which takes
 *  the dots' place and height, then the answer being written (once a whole line of it shows). One face in the live
 *  run at every moment, in the same column and at the same height, so the face never blinks out or moves when the
 *  first status ("OMH — recalled 2 memories") arrives. A bot bubble that landed after the line (an answer mid-turn,
 *  an away session) carries its own face, so the line then has none. */
export function liveFaceRow(items: TimelineItem[], turn: Turn | null | undefined, typing: boolean): "typing" | "activity" | "streaming" | null {
  if (!turn) return null;
  if (answerSoFar(turn)) return "streaming";
  if (typing) return "typing";
  if (!turnHasActivity(turn)) return null;
  const at = items.findIndex((i) => i.kind === "activity" && i.id === turn.id);
  if (at < 0) return null;
  for (let k = at + 1; k < items.length; k++) if (items[k].kind === "assistant") return null;
  return "activity";
}
