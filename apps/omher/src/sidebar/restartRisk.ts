// What a restart for an update would break, as the update prompt names it (UpdateConfirm.tsx). Every TERMINALS
// program and every chat agent the desktop shell runs ends when omher restarts; most pick up again after it
// (app/resume.ts), but work under way is lost. So the prompt names only what is mid-work, not every session that is
// open (ideas from 2rami/kasaterm's update notice, code written fresh):
//
// - an agent that works: its terminal's output means work or it reports progress (termActivity.ts `flowing`), its
//   Claude Code or Codex says it works (agentState.ts), or its chat runs a turn;
// - an agent waiting on the person: its chat holds an open approval or question, a bot asks to type into its
//   terminal (termShare.ts), or its terminal's Claude Code or Codex waits on a permission dialog or a question (on its
//   screen or in its own words: termAsks.ts). A terminal waiting on a dialog is named as waiting even while its
//   screen redraws;
// - a session reporting background work (Claude Code's own count: subagents and commands it runs in the background);
// - a Shell row that runs a command: a program other than the shell is in its foreground (fg.ts `other`) and it is no
//   agent CLI (an agent CLI stays in front even while idle, so it counts only by the cases above), or it prints as
//   work does. This is how a `cargo build` in a plain shell is named.
//
// Bot chats are not named: their turns run in the bot's own Hermes, which an omher restart does not stop. Nor, as at
// risk, are the TERMINALS rows Restart to update keeps running (rule 69: Settings › Terminal "Keep running across
// updates", macOS): the prompt names them apart, as going on through the restart (`keepLine`), so what it warns about
// is only what the restart will interrupt. A conversation being moved to another computer (rule 70) is named on a line
// of its own (`moveLine`): the restart cuts the move short, and its row is not counted among the sessions at risk.
import { t, type Key } from "../i18n";
import { folderName, isShell, termCli, type AgentMode, type SessionRec } from "../sessions/agents";
import { flowing, type TermAct } from "../sessions/termActivity";
import { continuesItself } from "../app/resume";
import { isFgCli, restoreLine } from "../sessions/fgResume";
import { termComesBack } from "../sessions/termConv";

/** Why a session is named: it works, it runs a command (a Shell row), it waits on the person, it works in the
 *  background. The prompt names them in this order. */
export type RiskWhy = "working" | "command" | "waiting" | "background";
const ORDER: RiskWhy[] = ["working", "command", "waiting", "background"];

export interface Risk {
  rec: SessionRec;
  why: RiskWhy;
  /** its program keeps running across the restart (rule 69): named apart, never as at risk */
  kept?: true;
}

export interface RiskInput {
  list: readonly SessionRec[];
  modeOf: (r: SessionRec) => AgentMode;
  /** a session's terminal activity */
  act: (id: string) => TermAct;
  /** its chat (`agent:<id>`) runs a turn */
  chatTurn: (id: string) => boolean;
  /** sessions that wait on the person: an open approval or question in its chat, a bot's request to type, a terminal
   *  agent's dialog or question */
  waiting: ReadonlySet<string>;
  /** a terminal's Claude Code or Codex says it works (agentState.ts), output or not */
  agentWorking?: (id: string) => boolean;
  /** the rows whose programs the restart keeps running (sessions.ts `keepIds`, rule 69) */
  kept?: ReadonlySet<string>;
  now: number;
}

/** What a restart now would break, in the prompt's order (working first), each session once. Pure. */
export function restartRisks(i: RiskInput): Risk[] {
  const out: Risk[] = [];
  for (const rec of i.list) {
    if (rec.status !== "running" && rec.status !== "starting") continue;
    if (rec.moving) continue; // named by `moveLine`
    const mode = i.modeOf(rec);
    if (mode !== "terminal" && mode !== "chat") continue;
    const a = i.act(rec.id);
    let why: RiskWhy | null = null;
    if (mode === "terminal" && isShell(rec.agent) && !rec.fgAgent) {
      if (a.fgOther || flowing(a, i.now)) why = "command";
    } else if (mode === "terminal" && i.waiting.has(rec.id)) why = "waiting";
    else if (mode === "terminal" ? flowing(a, i.now) || !!i.agentWorking?.(rec.id) : i.chatTurn(rec.id)) why = "working";
    if (!why && i.waiting.has(rec.id)) why = "waiting";
    if (!why && (rec.background ?? 0) > 0) why = "background";
    if (why) out.push(i.kept?.has(rec.id) ? { rec, why, kept: true } : { rec, why });
  }
  return out.sort((x, y) => ORDER.indexOf(x.why) - ORDER.indexOf(y.why));
}

/** One named session: "claude in api/", "a command in web-app/". */
export function riskName(r: Risk): string {
  const what = r.why === "command" ? t("update.riskCommand") : termCli(r.rec);
  return t("update.riskIn", { what, folder: folderName(r.rec.cwd) });
}

/** The prompt's line for what goes on through the restart (rows rule 69 keeps): "" when none. */
export function keepLine(kept: readonly Risk[]): string {
  if (!kept.length) return "";
  const what = riskName(kept[0]!);
  return kept.length === 1 ? t("update.keeps", { what }) : t("update.keepsN", { what, n: kept.length - 1 });
}

/** The prompt's line for a conversation being moved to another computer (rule 70: one at a time): the restart cuts it
 *  short. "" when none moves. */
export function moveLine(list: readonly SessionRec[]): string {
  const m = list.find((r) => r.moving);
  return m ? t("update.moving", { computer: m.moving! }) : "";
}

/** The line's start for one named session, and for one and more. */
const HEAD: Record<RiskWhy, [Key, Key]> = {
  working: ["update.risk.working", "update.risk.workingN"],
  command: ["update.risk.working", "update.risk.workingN"],
  waiting: ["update.risk.waiting", "update.risk.waitingN"],
  background: ["update.risk.background", "update.risk.backgroundN"],
};

/** Whether a running Shell row comes back automatically after a restart (fgResume.ts `restoreLine`). */
const shellComesBack = (r: SessionRec): boolean => {
  if (!isShell(r.agent)) return false;
  if (isFgCli(r.fgAgent)) return restoreLine({ agent: r.agent, running: true, fgCli: r.fgAgent, fgSession: r.fgSession }) !== null;
  if (r.fgBack) return restoreLine({ agent: r.agent, running: true, fgCli: r.fgBack.cli, fgSession: r.fgBack.session }) !== null;
  return false;
};

/** The prompt's one line: what the first named session does and who it is, how many more, and how they come back
 *  after the restart. "" when nothing is named. */
export function riskLine(risks: readonly Risk[], modeOf: (r: SessionRec) => AgentMode): string {
  if (!risks.length) return "";
  const first = risks[0]!;
  const name = riskName(first);
  const head = risks.length === 1 ? t(HEAD[first.why][0], { what: name }) : t(HEAD[first.why][1], { what: name, n: risks.length - 1 });
  // a chat that continues its conversation, or a terminal / Shell row that does (termConv.ts, fgResume.ts), comes back by itself
  const auto = risks.filter(
    ({ rec: r }) => (modeOf(r) === "chat" && continuesItself(r)) || (modeOf(r) === "terminal" && (termComesBack(r) || shellComesBack(r))),
  ).length;
  const one = risks.length === 1;
  const then =
    auto === risks.length
      ? t(one ? "update.thenAuto1" : "update.thenAuto")
      : auto === 0
        ? t(one ? "update.thenManual1" : "update.thenManual")
        : t("update.thenMixed");
  return `${head} ${then}`;
}
