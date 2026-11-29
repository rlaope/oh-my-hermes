// The + menu's "Continue a conversation" list marks a conversation that is open right now (BOUNDARY rule 30): in a
// TERMINALS row of this omher (the row continuePast focuses instead of starting a second CLI on the same id), or, for
// Claude Code, in another terminal on this computer, as Claude Code's own list of its running sessions said at the
// shell's last read of it (rule 58's answer, `running` on the conversation; nothing is run for the mark, and with no
// answer at hand nothing is said). These are pure; SessionsSection.tsx draws the mark and sessions.ts `continuePast`
// uses the same two matches.
import { isShell, isTerminalRec, termFallbackName, type AgentInfo, type SessionRec } from "./agents";
import type { PastChat } from "./host";
import { pickTitle } from "./titles";

type Chat = Pick<PastChat, "agent" | "id">;

/** Row `r` is that agent's own TERMINALS row holding the conversation (started on it, or continuing it). */
export const ownsPast = (r: SessionRec, chat: Chat, agents: AgentInfo[] | null | undefined): boolean =>
  r.agent === chat.agent && r.agentSession === chat.id && isTerminalRec(agents, r);

/** Row `r` is a Shell row with that CLI in front on the conversation. */
export const shellOnPast = (r: SessionRec, chat: Chat): boolean => isShell(r.agent) && r.fgAgent === chat.agent && r.fgSession === chat.id;

/** Where conversation `chat` runs now: a TERMINALS row of omher (its id and name), elsewhere on this computer, or
 *  nowhere that omher can tell (null). An omher row counts while its program runs or starts. */
export type PastRun = { where: "here"; id: string; name: string } | { where: "elsewhere" } | null;

export function pastRunning(chat: Chat & Pick<PastChat, "running">, list: readonly SessionRec[], agents: AgentInfo[] | null | undefined): PastRun {
  const live = (r: SessionRec) => r.status === "running" || r.status === "starting";
  const here = list.find((r) => live(r) && (ownsPast(r, chat, agents) || shellOnPast(r, chat)));
  if (here) return { where: "here", id: here.id, name: pickTitle(here, termFallbackName(here, agents)).title };
  return chat.agent === "claude" && chat.running === true ? { where: "elsewhere" } : null;
}
