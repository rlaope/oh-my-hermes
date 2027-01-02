import type { ReactNode } from "react";
import type { Chat } from "../../state/store";
import { answerSoFar, askOpen, turnHasActivity } from "../../state/store";
import { AV, Avatar, LiveRing, TypingDots } from "../../ui";
import { t } from "../../i18n";

/** True while the typing dots show: a turn is running, nothing of its answer shows yet, no answer of this turn
 *  landed, the bot is not waiting on the person (an open card says that instead), and the live activity line has
 *  nothing to say yet. Once that line shows (a status, a tool step) it is the live sign: the dots go, the line takes
 *  their place and the ringed face (liveFaceRow), so the two never say the same thing at once. */
export function awaitingFirstToken(chat: Chat | undefined, writing = chat?.turn ? answerSoFar(chat.turn) : ""): boolean {
  const t = chat?.turn;
  // text being written ends the typing bubble only once a whole line of it can show (answerSoFar)
  if (!t || writing) return false;
  if (turnHasActivity(t) && chat.items.some((i) => i.kind === "activity" && i.id === t.id)) return false;
  const since = t.startedAt / 1000;
  for (const i of chat.items) {
    if (i.kind === "assistant" && !i.command && i.ts >= since) return false; // a mid-turn command's answer is none
    if ((i.kind === "approval" || i.kind === "clarify" || i.kind === "secure") && askOpen(chat.items, i)) return false;
  }
  return true;
}

/** The bot's 28px face in the live ring (`face`: a SESSIONS chat's agent mark instead of the picture). One of
 *  these sits in the live run while the bot works: beside the typing bubble, then the activity line, then the
 *  streaming answer (liveFaceRow). `on` false while the turn waits on the person: the face stays, the ring stops
 *  (as the bot's sidebar row does). */
export function LiveFace({ bot, face, testId = "face-ring", on = true }: { bot: string; face?: ReactNode; testId?: string; on?: boolean }) {
  return (
    <LiveRing on={on} size={AV.md} gap={3} testId={testId} seed={bot}>
      {face ?? <Avatar bot={bot} size={AV.md} className="msg-face" />}
    </LiveRing>
  );
}

/** The bot's face with the live ring and a typing bubble beside it, until the live activity line or the answer
 *  starts. Face 28px + 10px gap: the same column as the face beside bot bubbles. */
export function TypingRow({ bot, name, face }: { bot: string; name: string; face?: ReactNode }) {
  return (
    <div className="msg a typing" data-testid="typing" role="status" aria-label={t("ty.writing", { name })}>
      <LiveFace bot={bot} face={face} testId="typing-ring" />
      <div className="b" data-testid="typing-bubble">
        <TypingDots size={6} />
      </div>
    </div>
  );
}
