// How a TERMINALS agent's own conversation is tied to its row, so that it comes back by itself after omher restarts
// (an update, a quit and reopen) and on Restart. Each agent's way is from its own CLI's help or docs; the shell
// (src-tauri/src/sessions.rs `terminal_args`) checks every id is a UUID and refuses any other agent.
//
// - an id omher makes and gives at the start (`--session-id <uuid>`, [`GIVES_ID`]): Claude Code, Gemini CLI, Qwen Code,
//   Grok, Copilot CLI and pi. Claude Code, Gemini CLI, Qwen Code and Grok continue it with `--resume <id>`; Copilot CLI
//   and pi with the same `--session-id <id>`, which opens that conversation ([`OPENS_BY_ID`]).
// - an id learned once the CLI runs, by asking the shell about the row's own pty ([`LEARNS`]): Codex (the rollout it
//   holds open; `codex resume <id>`) and Antigravity (the conversation file it holds open; `agy --conversation`). Each
//   comes from the row's own process, so no row can learn another row's conversation, in the same folder or not.
// - none: OpenCode, Kimi Code, Cline, oh-my-pi and OmO make their ids themselves and keep them where omher cannot tell
//   one terminal's from another's, so they come back paused and Resume starts a new conversation.
import type { AgentId } from "./agents";
import { RTERM } from "./rterm";

/** TERMINALS agents omher starts under a conversation id it makes (`--session-id`, the shell's `TERM_GIVES_ID`). */
export const GIVES_ID: readonly AgentId[] = ["claude", "gemini", "qwen", "grok", "copilot", "pi"];
/** Of those, the ones whose `--session-id` opens the conversation when it is there: they continue by it. */
export const OPENS_BY_ID: readonly AgentId[] = ["copilot", "pi"];
/** Of those, the ones that write a conversation only on its first message and refuse a `--resume` of one they never
 *  wrote: one nobody used starts as a new one instead. (Claude Code has its own look first: sessions.ts `convState`.) */
export const FRESH_IF_UNUSED: readonly AgentId[] = ["gemini", "qwen", "grok"];
/** TERMINALS agents whose conversation id omher learns after they start (sessions.ts `findTermId`). */
export type Learner = "codex" | "agy";
export const LEARNS: readonly Learner[] = ["codex", "agy"];
export const learns = (a: AgentId): a is Learner => (LEARNS as readonly AgentId[]).includes(a);
/** TERMINALS agents whose live conversation id omher tracks while they run (sessions.ts `findTermId`): Claude Code
 *  starts under an id omher gave (`GIVES_ID`) and may switch it (`/resume`, `/clear`, `/new`), while Codex and
 *  Antigravity learn theirs once running (`LEARNS`) and may switch the same way. */
export type Tracked = "claude" | "codex" | "agy";
export const TRACKS_ID: readonly Tracked[] = ["claude", "codex", "agy"];
export const tracksId = (a: AgentId): a is Tracked => (TRACKS_ID as readonly AgentId[]).includes(a);
/** TERMINALS agents that continue their own conversation after omher restarts. */
export const TERM_CONTINUES: readonly AgentId[] = [...new Set<AgentId>([...GIVES_ID, ...LEARNS])];

/** What a TERMINALS row's CLI starts with: `again` it continues the row's conversation (`resume`: by the agent's resume
 *  flag; `sessionId` of an agent that opens by it), or it starts a new one (`sessionId`: an id `make` made, for an agent
 *  omher gives one; none for the rest). */
export function termStart(
  r: { agent: AgentId; agentSession?: string; used?: boolean; agentTitle?: string },
  make: () => string,
): { again: boolean; resume?: string; sessionId?: string } {
  const has = !!r.agentSession && TERM_CONTINUES.includes(r.agent);
  const unused = FRESH_IF_UNUSED.includes(r.agent) && !(r.used || r.agentTitle);
  if (has && !unused) return OPENS_BY_ID.includes(r.agent) ? { again: true, sessionId: r.agentSession } : { again: true, resume: r.agentSession };
  return GIVES_ID.includes(r.agent) ? { again: false, sessionId: make() } : { again: false };
}
/** TERMINALS agents that reopen their own dropped session after omher restarts with no id from omher: oh-my-hermes
 *  (`omh`) is told its row's link (`OMHER_TERMINAL_LINK`, rule 11) and reopens the session it dropped under that
 *  terminal by itself (OMH's auto-resume), so it needs no conversation id. */
export const TERM_REOPENS: readonly AgentId[] = ["omh"];
/** Whether a TERMINALS session that was running when omher closed starts again by itself after the restart (a row on
 *  another computer does: the same `ssh` attaches to its tmux session there, rule 68). */
export const termComesBack = (s: { agent: AgentId; agentSession?: string; on?: string }): boolean =>
  TERM_REOPENS.includes(s.agent) || (!!s.agentSession && TERM_CONTINUES.includes(s.agent)) || (s.agent === RTERM && !!s.on);
