import { clipTitle, pickTitle, type TitleSource } from "./titles";
import type { FgCli } from "./fgResume";
import { t } from "../i18n";
import { harness, harnessByName, phoneAgentLabel } from "../harness/registry";
import { pathKey } from "./folders";
import { needsYou, stoppedWrong, type AgentState } from "./agentState";
import { RTERM, type RemoteLink } from "./rterm";
import type { MovedConv } from "./convMove";
import { BOX_OR_RULE, filterTuiLine, isTuiNoise } from "./termLiveParse";

// The agent programs a session can run, and the pure helpers the sidebar and the session views share.
// Two kinds, both decided by the shell (it refuses anything else):
// - the built-ins, listed here and mirroring `AGENTS` in src-tauri/src/sessions.rs. The first three are the main
//   tier (`main`): Claude Code, Codex and OmO, each with its own adapter; the menu lists them first.
// - the generic Agent Client Protocol agents: rows of the shell's `ACP_LIST` (src-tauri/src/acp_agents.rs), which
//   reach the UI with the agent look-up (`AgentInfo.acp`). This file keeps no copy of them: a session of one is
//   named, marked and offered from the row the shell sent ([`registerAcp`]).
// - the person's own ACP agents (Settings › Agents, src-tauri/src/custom_agents.rs): the same row shape, marked
//   `custom`, sent with the same look-up after the shell has read and checked omher's own file.
// `mode` says how a new session opens: `chat` = the agent's structured mode shown as an omher chat,
// `hermes` = a Hermes chat in the folder (oh-my-hermes, through the bridge), `terminal` = its own TUI.

export type BuiltinId = "claude" | "codex" | "omo" | "dsh" | "omh" | "pi" | "omp" | "grok" | "opencode";

/** A built-in id, or a generic ACP agent's id from the shell's list (any other text is refused by [`isAgentId`]). */
export type AgentId = BuiltinId | (string & {});

export type AgentMode = "chat" | "hermes" | "terminal";

export interface AgentDef {
  id: AgentId;
  /** What the person types in a terminal to start it. */
  program: string;
  label: string;
  mode: AgentMode;
  /** The main tier: listed first in the + menu, before every other agent. */
  main?: boolean;
}

/** One generic Agent Client Protocol agent as the shell describes it (`AcpEntry` in src-tauri/src/acp_agents.rs).
 *  The seam a later, person-confirmed entry takes too. */
export interface AcpRow {
  id: string;
  label: string;
  program: string;
  /** Its structured-mode argument, `["acp"]` or `["--acp"]` (the shell runs it; shown only). */
  args: string[];
  /** The command a person runs in a terminal to sign it in (omher never runs it). */
  login: string;
  /** The install line the menu shows (omher never runs it). */
  install: string;
  /** Its mark: a file in src/assets/agents. */
  mark: string;
  /** Restart (and a restart of omher) continues its conversation. */
  continues: boolean;
  /** One the person added on Settings › Agents (its approvals follow the agent's own settings). */
  custom?: boolean;
}

export const AGENTS: readonly AgentDef[] = [
  { id: "claude", program: "claude", label: "Claude Code", mode: "chat", main: true },
  { id: "codex", program: "codex", label: "Codex", mode: "chat", main: true },
  { id: "omo", program: "omo", label: "OmO", mode: "chat", main: true },
  { id: "dsh", program: "dsh", label: "DSH", mode: "chat" },
  { id: "omh", program: "omh", label: "oh-my-hermes", mode: "hermes" },
  { id: "pi", program: "pi", label: "pi", mode: "chat" },
  { id: "omp", program: "omp", label: "oh-my-pi", mode: "chat" },
  { id: "grok", program: "grok", label: "Grok", mode: "terminal" },
  { id: "opencode", program: "opencode", label: "OpenCode", mode: "chat" },
];

/** The generic ACP agents the shell has described so far (its look-up, or a restored session's saved row). */
const acpRows = new Map<string, AcpRow>();

/** An ACP row as the shell sent it, or null when it is not one (anything malformed is dropped). */
export function parseAcpRow(v: unknown): AcpRow | null {
  if (!v || typeof v !== "object") return null;
  const r = v as Record<string, unknown>;
  const str = (k: string) => (typeof r[k] === "string" && (r[k] as string).length > 0 && (r[k] as string).length <= 200 ? (r[k] as string) : null);
  const id = str("id");
  const label = str("label");
  const program = str("program");
  const login = str("login");
  // a person's own agent has no mark file and may have no install line
  const custom = r.custom === true;
  const install = custom && r.install === "" ? "" : str("install");
  const mark = custom && r.mark === "" ? "" : str("mark");
  const args = Array.isArray(r.args) && r.args.every((a) => typeof a === "string") ? (r.args as string[]) : null;
  if (!id || !ID.test(id) || !label || !program || !login || install === null || mark === null || !args) return null;
  if (AGENTS.some((a) => a.id === id) || typeof r.continues !== "boolean") return null;
  return { id, label, program, args, login, install, mark, continues: r.continues, ...(custom ? { custom } : {}) };
}

/** The shape of a generic or custom agent's id (`^[a-z0-9][a-z0-9-]{0,31}$`, as the shell checks it). */
const ID = /^[a-z0-9][a-z0-9-]{0,31}$/;

/** Learn the generic ACP agents from the shell's look-up: each `acp` row is remembered by its id. A person's own
 *  agent the look-up no longer sends (removed on Settings › Agents) is forgotten. */
export function registerAcp(agents: readonly { acp?: unknown }[] | null | undefined): void {
  const rows = (agents ?? []).map((a) => parseAcpRow(a.acp)).filter((r): r is AcpRow => !!r);
  for (const [id, r] of acpRows) if (r.custom && !rows.some((x) => x.id === id)) acpRows.delete(id);
  for (const row of rows) acpRows.set(row.id, row);
}

/** Whether `id` is an agent the person added on Settings › Agents. */
export const isCustom = (id: string): boolean => !!acpRows.get(id)?.custom;

/** The generic ACP agent `id`'s row, when the shell has described it. */
export const acpRow = (id: string): AcpRow | undefined => acpRows.get(id);

/** Agents omher no longer offers, and the line a saved session of one shows when it comes back (`ss.gone`). */
export const GONE: Readonly<Record<string, string>> = { kilo: "Kilo Code" };

/** Tooltip on the session header's Terminal toggle: whether the terminal view continues the same
 *  conversation or starts the agent's own terminal UI fresh. */
export function terminalNote(agent: AgentId): string {
  if (agent === "claude") return t("ss.termClaude");
  if (agent === "omh") return t("ss.termOmh");
  return t("ss.termFresh", { agent: agentDef(agent).label });
}

/** The install line for a built-in agent's CLI, shown as text in the new-session menu's "Not installed" tooltip
 *  (omher never runs it), each as that product's own docs give it: pi's npm package moved to @earendil-works (its
 *  README's npm line), oh-my-pi's npm build needs Bun so its line is the installer from its README, Grok's is the
 *  one-line installer from docs.x.ai. Codex also notes that the copy inside the ChatGPT (or Codex) desktop app on
 *  macOS is detected. The lines of the agents with an install layout are repeated in `LAYOUTS`
 *  (src-tauri/src/sessions.rs), which names them when the program found does not look like the agent; a Rust test
 *  keeps the two the same. A generic ACP agent's line is its row's ([`installLine`]). */
export const INSTALL: Record<BuiltinId, string> = {
  claude: "npm i -g @anthropic-ai/claude-code",
  codex: "npm i -g @openai/codex",
  omo: "npm i -g omo-ai",
  dsh: "npm i -g @deepseek-ai/dsh",
  omh: "curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | sh",
  pi: "npm i -g --ignore-scripts @earendil-works/pi-coding-agent",
  omp: "curl -fsSL https://omp.sh/install | sh",
  grok: "curl -fsSL https://x.ai/cli/install.sh | bash",
  opencode: "npm install -g opencode-ai",
};

/** An agent's install line: a built-in's from [`INSTALL`], a generic ACP agent's from its row ("" when unknown). */
export function installLine(agent: AgentId): string {
  return isBuiltin(agent) ? INSTALL[agent] : (acpRow(agent)?.install ?? "");
}

/** Tooltip of an agent that is not installed: what is missing, then how to install it. DSH names DeepSeek Harness
 *  (another `dsh` on PATH, such as deepseek-bot's, does not count) and its desktop app, which carries the CLI. */
export function missingNote(agent: AgentId): string {
  // a person's own agent without an install line: only what is missing
  if (!installLine(agent)) return t("ss.missingOnly", { program: agentDef(agent).program });
  const install = t("ss.installHow", { cmd: installLine(agent) }) + (agent === "codex" ? t("ss.codexBundled") : agent === "dsh" ? t("ss.dshApp") : "");
  return t("ss.missing", { program: agent === "dsh" ? "DeepSeek Harness (dsh)" : agentDef(agent).program, how: install });
}

export const isBuiltin = (v: string): v is BuiltinId => AGENTS.some((a) => a.id === v);

/** A built-in id, a generic ACP agent the shell described, or (for a saved session or a recent) the id of a generic
 *  agent or one omher no longer offers ([`GONE`]): the shape of an id, never a path or a command line. Whether it
 *  may RUN is the shell's decision alone. */
export const isAgentId = (v: unknown): v is AgentId => typeof v === "string" && (isBuiltin(v) || acpRows.has(v) || ID.test(v) || v === RTERM);

/** Built-ins whose Restart (and Resume) continues the conversation, all of them chats: Claude Code `--resume`, Codex
 *  `thread/resume`, OmO `--session`, DSH `--session-id` (DeepSeek Harness's own session), OpenCode
 *  `session/resume` (or `session/load`). pi, oh-my-pi and Grok (a terminal) start a new one. A generic ACP agent
 *  continues when its row says so ([`continues`]). */
export const CONTINUES: readonly BuiltinId[] = ["claude", "codex", "omo", "dsh", "opencode"];

/** Whether `agent`'s Restart (and a restart of omher) continues its conversation. */
export const continues = (agent: AgentId): boolean => (isBuiltin(agent) ? CONTINUES.includes(agent) : !!acpRow(agent)?.continues);

/** The TERMINALS Shell row: the person's login shell in the folder (src-tauri `shell_start`, the same argv rule as the
 *  bottom panel's). Not an allow-listed agent: the page never names a program for it. */
export const SHELL = "shell";
export const isShell = (agent: AgentId | null | undefined): boolean => agent === SHELL;

/** A built-in's definition, a generic ACP agent's from its row, else (an agent omher no longer offers, or one the
 *  shell has not described yet) its id as a name with no way to run. */
export const agentDef = (id: AgentId): AgentDef => {
  const b = AGENTS.find((a) => a.id === id);
  if (b) return b;
  if (id === SHELL) return { id, program: "shell", label: "Terminal", mode: "terminal" };
  // a TERMINALS row on another computer (rterm.ts, rule 68): the person's own `ssh`, never an agent
  if (id === RTERM) return { id, program: "ssh", label: "SSH", mode: "terminal" };
  const row = acpRow(id);
  if (row) return { id, program: row.program, label: row.label, mode: "chat" };
  return { id, program: id, label: GONE[id] ?? id, mode: "chat" };
};

/** Whether omher no longer offers `agent` (a saved session of one shows [`GONE`]'s line and no Restart). */
export const isGone = (agent: AgentId): boolean => agent in GONE && !isBuiltin(agent) && !acpRow(agent);

/** Agents whose own Stop, sent with no turn running, stops the work still running in the background: Claude Code's
 *  `interrupt` stops its background subagents and withdraws their asks, and its `stop_task` stops a background
 *  command (claude-13-late-ask-stop, claude-14-background-stop.jsonl). OmO's `abort` with no turn touches none of
 *  the background commands it counts, and Codex, ACP agents and DSH refuse a Stop with no turn and count no
 *  background work, so they get no such Stop. */
export const STOPS_BACKGROUND: readonly AgentId[] = ["claude"];

/** One allow-listed agent as found on this computer (`path: null` = not installed). */
export interface AgentInfo {
  id: AgentId;
  label: string;
  /** Missing from older shells: the UI list's mode then applies. */
  mode?: AgentMode;
  path: string | null;
  /** `hermes`: the oh-my-hermes row of a person who has Hermes but not `omh`. Its session is the same Hermes chat in
   *  the folder, `path` is where Hermes was found, and it has no terminal view (that would start `omh`). */
  via?: "hermes";
  /** A generic ACP agent: its row from the shell's list (the only copy the UI has). */
  acp?: AcpRow;
}

/** The oh-my-hermes row's name when only Hermes is there (the shell's `HERMES_LABEL`). */
export const HERMES_LABEL = "Hermes";

/** Hermes is there and `omh` is not: the + menu's oh-my-hermes row opens a Hermes chat named "Hermes", and the app
 *  offers to add oh-my-hermes. False until the look-up answers. */
export function hermesOnly(agents: readonly AgentInfo[] | null | undefined): boolean {
  return !!agents?.some((a) => a.id === "omh" && a.via === "hermes" && !!a.path);
}

/** How an agent is named on this computer: "Hermes" for the oh-my-hermes row of a person without `omh`. */
export function agentLabel(id: AgentId, agents: readonly AgentInfo[] | null | undefined, narrow = false): string {
  const plainHermes = id === "omh" && hermesOnly(agents);
  const label = plainHermes ? HERMES_LABEL : agentDef(id).label;
  return narrow && !isCustom(id) ? phoneAgentLabel(plainHermes ? "hermes" : id, label) : label;
}

/** The last folder segment of a macOS/Linux or Windows path: `/a/b/` -> `b`, `C:\\x\\y` -> `y`, `/` -> `/`. */
export function folderName(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, "");
  if (!trimmed) return path ? "/" : "";
  if (/^[A-Za-z]:$/.test(trimmed)) return `${trimmed}\\`;
  const parts = trimmed.split(/[\\/]/);
  return parts[parts.length - 1] || trimmed;
}

/** The folder that holds `path`: `~/code/x` -> `~/code`, `/x` -> `/`, `C:\\repo` -> `C:\\`. */
export function parentPath(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, "");
  if (!trimmed || /^[A-Za-z]:$/.test(trimmed)) return "";
  // UNC share root `\\server\share` has no valid parent folder
  if (/^\\\\[^\\]+\\[^\\]+$/.test(trimmed)) return "";
  const i = Math.max(trimmed.lastIndexOf("/"), trimmed.lastIndexOf("\\"));
  if (i < 0) return "";
  if (i === 0) return trimmed[0];
  const head = trimmed.slice(0, i);
  return /^[A-Za-z]:$/.test(head) ? `${head}${trimmed[i]}` : head;
}

/** `/home/k/code/x` -> `~/code/x` when it is under `home` (case- & slash-tolerant for Windows drive paths). */
export function tildePath(path: string, home: string | null): string {
  if (!home) return path;
  const h = home.replace(/[\\/]+$/, "");
  if (!h) return path;
  if (path === h || path.startsWith(`${h}/`) || path.startsWith(`${h}\\`)) return `~${path.slice(h.length)}`;
  // Windows drive-letter paths may differ in case or slash direction (e.g. `c:/Users/Alice/repo` vs `C:\Users\Alice`)
  if (/^[A-Za-z]:[\\/]/.test(h) && /^[A-Za-z]:[\\/]/.test(path)) {
    const hn = h.replace(/\\/g, "/").toLowerCase();
    const pn = path.replace(/\\/g, "/").toLowerCase();
    if (pn === hn || pn.startsWith(`${hn}/`)) return `~${path.slice(h.length)}`;
  }
  return path;
}

/** How a session opens: as omher's chat, or as the agent's own terminal. The person picks it in a New session. */
export type OpenAs = "chat" | "terminal";

/** What the person picked per agent last time (`omher.sessions.open`). */
export type Opens = Partial<Record<AgentId, OpenAs>>;

export const OPEN_KEY = "omher.sessions.open";

/** Saved picks, defensively: anything malformed is dropped. */
export function parseOpens(raw: string | null): Opens {
  try {
    const v = raw ? JSON.parse(raw) : {};
    if (!v || typeof v !== "object" || Array.isArray(v)) return {};
    const out: Opens = {};
    for (const [k, w] of Object.entries(v)) if (isAgentId(k) && (w === "chat" || w === "terminal")) out[k] = w;
    return out;
  } catch {
    return {};
  }
}

/** Which ways `agent` can open: omher's chat and/or its own terminal. oh-my-hermes has a terminal (`omh`) but, for a
 *  person who has Hermes and no `omh`, only the Hermes chat; DSH has no terminal here; Grok has no chat here. */
export function opensAs(agent: AgentId, agents?: AgentInfo[] | null): Record<OpenAs, boolean> {
  if (agent === SHELL) return { chat: false, terminal: true };
  if (agent === "dsh") return { chat: true, terminal: false };
  if (agent === "grok") return { chat: false, terminal: true };
  if (agent === "omh" && hermesOnly(agents)) return { chat: true, terminal: false };
  // an agent the person added (Settings › Agents) runs only through ACP on pipes: the shell's terminal start knows
  // the allow-list alone and answers `unknown agent`, so TERMINALS must not offer it
  if (isCustom(agent)) return { chat: true, terminal: false };
  return { chat: true, terminal: true };
}

/** The way a New session opens: the one remembered for the agent if it still has it, else Chat, else the terminal
 *  (an agent with only one way). */
export function draftOpen(agent: AgentId, agents: AgentInfo[] | null | undefined, remembered?: Opens): OpenAs {
  const has = opensAs(agent, agents);
  const w = remembered?.[agent];
  if (w && has[w]) return w;
  return has.chat ? "chat" : "terminal";
}

/** Whether a session runs as a chat, a Hermes chat or a terminal: a session opened as a terminal is one whatever
 *  its agent usually does; any other is as its agent opens (the shell's list, else this app's). */
export function sessionMode(agents: readonly AgentInfo[] | null | undefined, rec: Pick<SessionRec, "agent" | "open">): AgentMode {
  if (rec.open === "terminal") return "terminal";
  return agents?.find((a) => a.id === rec.agent)?.mode ?? agentDef(rec.agent).mode;
}

/** `draft` = a New session chat whose agent and folder can still change: nothing runs until its first message
 *  (or Start, for an agent that opens in its terminal). */
export type SessionStatus = "draft" | "starting" | "running" | "exited" | "failed";

export interface SessionRec {
  id: string;
  /** The session's link id (`omher://terminal/<linkId>`, termLink.ts): drawn when it is made, kept across restarts. */
  linkId?: string;
  agent: AgentId;
  cwd: string;
  /** ms since epoch */
  startedAt: number;
  status: SessionStatus;
  /** exit code when exited; null after a signal (closed, killed) */
  exitCode?: number | null;
  error?: string;
  /** A phone must check the server's live rows again before starting another copy. */
  startUnconfirmed?: true;
  /** What the main column shows: the chat or the terminal. */
  view: "chat" | "terminal";
  /** A TERMINALS row shown as the chat of its conversation (TermChat). */
  termChat?: true;
  /** In-memory only. The first file of this process owns the draft started before it had a name. */
  termDraft?: { run: number; files: readonly string[]; slot: number };
  /** `terminal` = the person opened it as the agent's own terminal (it has no chat, whatever the agent usually
   *  does). None = as the agent opens. */
  open?: OpenAs;
  /** The chat's own session id (Claude Code session, Codex thread, pi session), when the agent said. */
  agentSession?: string;
  /** The chat's model, when known. */
  model?: string;
  /** A model picked while a turn ran: the agent takes it from the next turn on (Claude Code), shown until then. */
  modelNext?: string;
  /** Hermes profile a folder chat (oh-my-hermes) runs on. */
  bot?: string;
  /** The Settings › Accounts login it started with (claude, codex, grok); none = the CLI's own. */
  account?: string;
  /** Its CLI could not continue its conversation (termEnd): its ended view also offers a new conversation. */
  resumeFailed?: boolean;
  /** The person pressed a key in its CLI while it held this conversation: the conversation was used, so a file of it
   *  that is gone was deleted, not never written. */
  used?: boolean;
  /** omher restarted while it ran and it does not continue by itself: it starts again on Resume. */
  paused?: boolean;
  /** The name the person gave it (Rename); none = the automatic one. */
  title?: string;
  /** The title the agent gave its conversation (Claude Code's own title, a Codex thread name). */
  agentTitle?: string;
  /** Work the agent says still runs in the background after its turn (commands; subagents have their own rows). */
  background?: number;
  /** A short summary of the person's first real message, made here (no model is asked). */
  promptTitle?: string;
  /** How the account it started with reads (`as work@…`), when Settings › Accounts picked one other than This
   *  computer: shown under its composer. Display only; `account` is what the shell gets. */
  startedAs?: string;
  /** The permission mode the person picked (controls.ts MODES); set again when the agent starts after a restart.
   *  None = the agent's own. */
  mode?: string;
  /** The reasoning effort the person picked, likewise. */
  effort?: string;
  /** The CLI running in the foreground of this terminal (a harness id or program name, e.g. `claude` started from a
   *  Shell), as the shell reports it; null = none known (the session's own agent, or the shell itself). */
  fgAgent?: string | null;
  /** A Shell row: the conversation id of the Claude Code or Codex in its foreground (`fgAgent`), once the shell named
   *  it; gone when that CLI leaves the foreground. Kept with the row so a restart continues it (fgResume.ts). */
  fgSession?: string;
  /** A Shell row put back after a restart: the CLI (and its conversation id) its fresh shell types the line for, kept
   *  (and saved) until that CLI comes to the front or the line is dropped, so a second restart soon after keeps it;
   *  `typed` once the line went, so only the CLI it typed is handed that conversation. */
  fgBack?: { cli: FgCli; session?: string; typed?: true };
  /** A paused Shell row whose program asked to be started again (Program Resume, OSC 7577): that program's name, as the
   *  shell escaped it. Resume runs it again in its folder, once. Not saved: the shell keeps the record. */
  resumeProgram?: string;
  /** The exact remote record displayed alongside the program name. */
  resumeRevision?: string;
  /** ms since epoch of the terminal's last output (throttled), for the row's spinner and age. */
  lastOut?: number;
  /** The last line the terminal shows with text on it (read from its own screen, throttled): the card's second line. */
  lastLine?: string;
  /** The window title the program set (OSC 0/2), when it set one: the second line while nothing is printed yet. */
  oscTitle?: string;
  /** A Shell row: the shell it runs, an id from the shell's `shells_available` list (none: the login shell). Kept
   *  across restarts, so it comes back as the same shell. */
  shell?: string;
  /** A TERMINALS row on another computer (agent RTERM, rule 68): where it runs, a Remote machines id or `server`
   *  (rterm.ts `isOn`), and that computer's name as it was when the row was made. Kept across restarts. */
  on?: string;
  onLabel?: string;
  /** Optional allow-listed agent started inside a remote terminal (rule 68). Kept across restarts. */
  remoteAgent?: AgentId;
  /** Optional validated remote working folder for a remote terminal (rule 68). Kept across restarts. */
  remoteCwd?: string;
  /** Such a row opened for a conversation moved from this computer (rule 70): its Claude Code id and the folder it
   *  continues in there; its tmux runs `claude --resume` with them. Kept across restarts. */
  moved?: MovedConv;
  /** A conversation of this row moves to another computer now (rule 70): that computer's name. Its line says so, and
   *  Restart, Resume and a new conversation wait for the move to end. Not saved. */
  moving?: string;
  /** Such a row's connection as it shows it (rterm.ts); not saved. */
  remote?: RemoteLink;
}

/** How long a TERMINALS card's second line may be (the card truncates it further with an ellipsis). */
export const LAST_LINE_MAX = 160;

/** A shell's own prompt at the start of a line, whatever its theme: `you@host dir %`, `user@host:~/dir$`,
 *  `[user@host dir]#`, `host:dir user$`, `~/dir ❯`, `PS C:\dir>`; group 1 is what was typed after it. */
const SHELL_PROMPT = /^(?:PS [^>]*>|\[[^\]]*\][$#%>]|\S*@\S+(?: \S+)? ?[$#%>❯]|\S+:\S* \S+[$#]|[~/]\S* ?[$#%>❯›])(?: (.*))?$/;
/** A line that ends on a prompt mark after a space (`web-app on main ❯`, `api-server %`): a themed prompt waiting. */
const PROMPT_END = /\s[$#%>❯›➜λ]$/;

/** The last line of `lines` (a terminal's screen, top to bottom) that says something: trimmed, runs of spaces made
 *  one, a leading prompt mark dropped, a shell's own prompt dropped (it only repeats the folder its header shows; what
 *  was typed after it stays), and a line of only box-drawing, block or rule characters (a frame's edge, a prompt bar)
 *  skipped. "" = none. */
export function lastPrintedLine(lines: Pick<readonly string[], "length" | "at">): string {
  for (let i = lines.length - 1; i >= 0; i--) {
    // an input prompt's mark before the text (Codex's › and •, Claude's ❯, ⏺ and its ✻ spinner, a quote bar, a tool
    // result's ⎿ or └ tree mark) is not part of what it says
    let l = lines.at(i)!.replace(/\s+/g, " ").trim().replace(/^[›❯▌>•⏺✻✶✳✢✽·*⎿└]+ /, "");
    const prompt = SHELL_PROMPT.exec(l);
    if (prompt) l = (prompt[1] ?? "").trim();
    else if (PROMPT_END.test(l)) continue;
    if (!l || BOX_OR_RULE.test(l) || isTuiNoise(l)) continue;
    return l.length > LAST_LINE_MAX ? `${l.slice(0, LAST_LINE_MAX - 1)}…` : l;
  }
  return "";
}

/** A TERMINALS card's second line: the CLI, then what it last printed (else the title it set), when it said anything. */
export function termActivity(rec: Pick<SessionRec, "agent" | "fgAgent" | "lastLine" | "oscTitle">): { cli: string; line: string } {
  const last = rec.lastLine ? filterTuiLine(rec.lastLine) : "";
  const title = rec.oscTitle ? filterTuiLine(rec.oscTitle) : "";
  return { cli: termCli(rec), line: last || title };
}

/** TERMINALS: whether a session is listed there. Only terminal sessions are (the Shell, or an agent opened in its
 *  own terminal); a saved chat-mode session is not listed and opens nowhere (its records stay untouched). */
export function isTerminalRec(agents: readonly AgentInfo[] | null | undefined, rec: Pick<SessionRec, "agent" | "open" | "status">): boolean {
  if (rec.status === "draft") return false;
  return isShell(rec.agent) || sessionMode(agents, rec) === "terminal";
}

/** The agents the TERMINALS + menu offers: every one that has a terminal view (no DSH, no Hermes-only chat row). */
export function terminalAgents(agents: AgentInfo[], list: Recent[]): { shown: AgentInfo[]; more: AgentInfo[] } {
  const { shown, more } = menuParts(agents.filter((a) => opensAs(a.id, agents).terminal), list);
  return { shown, more };
}

/** TERMINALS groups: sessions by folder, in the order each folder first appears in `list` (newest first). */
export function termGroups<T extends Pick<SessionRec, "cwd">>(list: readonly T[]): { cwd: string; rows: T[] }[] {
  const out: { cwd: string; rows: T[] }[] = [];
  for (const r of list) {
    const g = out.find((x) => x.cwd === r.cwd);
    if (g) g.rows.push(r);
    else out.push({ cwd: r.cwd, rows: [r] });
  }
  return out;
}

/** What a TERMINALS row's status glyph shows: `busy` (its program works: `busy`, from termActivity.ts `flowing`, or its
 *  Claude Code or Codex says it works), `news` (it rang while unseen: a bell, an OSC 9 message or a progress done, and
 *  its CLI's own words, when it has them, say nothing more), `bell` (a wait omher knows: a bot's open request to type
 *  into it, which the row passes in itself, or its Claude Code or Codex waiting for an approval or an answer), `ok`
 *  (exited 0, or its CLI finished its turn: done), `err` (exited non-zero, failed to start, or its CLI stopped on a
 *  limit, a lost login or an error), or nothing (idle at a prompt, or stopped). `agent`: the resolved state of the
 *  CLI in front (agentState.ts), for a running row that has one. */
export type TermStatus = "busy" | "news" | "bell" | "ok" | "err" | null;
export function termStatus(rec: Pick<SessionRec, "status" | "exitCode"> & { busy?: boolean }, unseen: Unseen | undefined, agent?: AgentState | null): TermStatus {
  if (rec.status === "failed") return "err";
  if (rec.status === "exited") return rec.exitCode === 0 ? "ok" : typeof rec.exitCode === "number" ? "err" : null;
  const alive = rec.status === "running" || rec.status === "starting";
  if (alive && needsYou(agent)) return "bell";
  if (alive && stoppedWrong(agent)) return "err";
  if (isNews(unseen)) return "news";
  if (alive && (rec.busy || agent?.state === "working")) return "busy";
  if (alive && agent?.state === "done") return "ok";
  return null;
}

/** A CLI started to continue its conversation that ends this soon after it was started could not continue it, even
 *  when it set up its screen first and printed no refusal omher knows: a fallback, as Codex sets up its screen
 *  before it looks for the conversation (about 1 s warm) and says so in words termEnd reads first (`refused`). */
export const RESUME_FAILS_MS = 1_800;
/** Output past this many bytes is a program's screen: a CLI that cannot continue its conversation prints one line
 *  (Claude Code's "No conversation found", about 360 bytes with its terminal resets). */
export const UI_BYTES = 2_048;
const UI_MODES = ["47", "1047", "1049", "2004", "1004"];

/** Whether a program's output sets up its screen: the alternate screen, bracketed paste or focus reports turned on
 *  (`CSI ? n h`), or Kitty keyboard flags pushed or set (`CSI > n u`, `CSI = n ; m u`). Turning them off is not. */
export function setsUpScreen(out: string): boolean {
  // eslint-disable-next-line no-control-regex
  for (const m of out.matchAll(/\x1b\[\?([\d;]+)h/g)) if (m[1].split(";").some((p) => UI_MODES.includes(p))) return true;
  // eslint-disable-next-line no-control-regex
  return /\x1b\[[>=]\d+(?:;\d+)?u/.test(out);
}

/** Whether output `out` holds a CLI's refusal of conversation `id`: Claude Code's `--resume` of one it cannot find
 *  and its `--session-id` of one it already has, and Codex's `resume` of one it cannot find. Only with that id, so a
 *  transcript that says "is already in use" of something else is not one. */
export const refusedResume = (out: string, id: string): boolean =>
  [`No conversation found with session ID: ${id}`, idInUseText(id), `No saved session found with ID ${id}`].some((r) => out.includes(r));
const idInUseText = (id: string) => `Session ID ${id} is already in use`;
/** Claude Code refused `--session-id <id>` because it already has that conversation. */
export const idInUse = (out: string, id: string): boolean => out.includes(idInUseText(id));

/** What a terminal does when its program ends. A TERMINALS row: its CLI ended, so it goes on as the login `shell` in
 *  the same terminal; its shell ended (exit, Ctrl+D, any code once the person pressed a key or pasted), so the row
 *  `close`s as its x does; a shell that ended with an error before that (it could not start properly) stays `ended`,
 *  showing why. A CLI started with a conversation id the row kept (`resumed`: `--resume <id>`, `codex resume <id>`,
 *  or `--session-id <id>` again) could not continue it (the conversation, its account folder or its login is gone)
 *  when it ended with an error after printing the CLI's refusal of that id (`refused`), ended with an error before
 *  the person pressed a key in its output (`keyed`), or ended cleanly before such a key and either never set up its
 *  screen (`drew`: setsUpScreen, or more than UI_BYTES of output) or ended within RESUME_FAILS_MS (`ms` after it was
 *  started, a fallback for a refusal not known): it stays `ended` too, keeping its agent and conversation for
 *  Restart. The terminal view of a chat session only says it `ended`
 *  (the chat decides the session). */
export function termEnd(o: {
  ofChat: boolean;
  shell: boolean;
  keyed: boolean;
  code: number | null;
  resumed?: boolean;
  drew?: boolean;
  refused?: boolean;
  ms?: number;
}): "shell" | "close" | "ended" {
  if (o.ofChat) return "ended";
  if (!o.shell) {
    if (!o.resumed) return "shell";
    if (o.refused && o.code !== 0) return "ended";
    if (o.keyed) return "shell";
    if (o.code !== 0) return "ended";
    return !o.drew || (o.ms ?? Infinity) < RESUME_FAILS_MS ? "ended" : "shell";
  }
  return o.keyed || o.code === 0 ? "close" : "ended";
}

/** The mark a TERMINALS row shows: the foreground CLI when one is known, else the session's own agent (or its
 *  requested remote agent for a remote row), else null (the shell icon). */
export const termMarkAgent = (rec: Pick<SessionRec, "agent" | "fgAgent" | "remoteAgent">): string | null =>
  rec.fgAgent ?? (rec.agent === RTERM ? (rec.remoteAgent ?? null) : isShell(rec.agent) ? null : rec.agent);

/** A terminal's name when nothing named it (the person, the agent's own title): the foreground CLI's label (a Shell
 *  running grok reads "Grok"), else its agent's, else "Terminal" (`term.shell`). */
export function termFallbackName(
  rec: Pick<SessionRec, "agent" | "fgAgent"> & Partial<Pick<SessionRec, "on" | "onLabel" | "remoteAgent" | "remoteCwd">>,
  agents: readonly AgentInfo[] | null | undefined,
  narrow = false,
): string {
  // a row on another computer: show its requested harness (or remote folder name) when launched with one, else "On <computer>"
  if (rec.agent === RTERM && rec.on) {
    if (rec.remoteAgent) return agentLabel(rec.remoteAgent, agents, narrow);
    return t("rterm.name", { computer: rec.onLabel || rec.on });
  }
  if (rec.fgAgent) {
    const h = harness(harnessByName(rec.fgAgent));
    if (h.id === "generic") return rec.fgAgent;
    return narrow ? phoneAgentLabel(h.id, h.label) : h.label;
  }
  return isShell(rec.agent) ? t("term.shell") : agentLabel(rec.agent, agents, narrow);
}

/** Generic shell / raw path OSC titles that say nothing more useful than "Terminal". */
const GENERIC_OSC_RE =
  /^(?:-?(?:zsh|bash|fish|sh|dash|ksh|tcsh|csh|pwsh(?:\.exe)?|powershell(?:\.exe)?|cmd(?:\.exe)?|login|terminal)|(?:administrator:\s*)?(?:windows\s+powershell|powershell(?:\s+\d[\d.]*)?|command\s+prompt)|(?:mingw\d*|msys|ucrt\d*|clang\d*):.*|[~./\\].*|[a-z]:[\\/].*|[\w.-]+@[\w.-]+:.*)$/i;

/** Extract a concise, meaningful command/window label from a shell's OSC 0/2 title, or "" when generic or a raw path. */
export function termOscTitleLabel(oscTitle: string | undefined, cwd?: string): string {
  const raw = (oscTitle ?? "").replace(/\s+/g, " ").trim();
  if (!raw || GENERIC_OSC_RE.test(raw)) return "";
  if (cwd && (raw === cwd || pathKey(raw) === pathKey(cwd) || raw === folderName(cwd))) return "";
  return clipTitle(raw, 32);
}

/** Mobile 1-line sidebar label: the active agent CLI's official name (e.g. Claude Code, OmO), or null for plain shells/remote rows so they keep their session title. */
export function termOfficialName(
  rec: Pick<SessionRec, "agent" | "fgAgent" | "on" | "onLabel" | "remoteAgent">,
  agents: readonly AgentInfo[] | null | undefined,
): string | null {
  const mark = termMarkAgent(rec);
  if (!mark) return null;
  if (rec.fgAgent && !isCustom(mark)) {
    const h = harness(harnessByName(mark));
    return h.id === "generic" ? mark : phoneAgentLabel(h.id, h.label);
  }
  return agentLabel(mark, rec.agent === RTERM && rec.on ? null : agents, true);
}

/** Display title for a terminal row or split cell: preserves user/agent/prompt names, and for unnamed bare shells
 *  promotes a meaningful live OSC command title (e.g. `git log`, `vitest`) so splits don't repeat "Terminal". */
export function termDisplayTitle(
  rec: Pick<SessionRec, "agent" | "fgAgent" | "cwd" | "title" | "agentTitle" | "promptTitle"> & Partial<Pick<SessionRec, "on" | "onLabel" | "remoteAgent" | "remoteCwd">>,
  agents: readonly AgentInfo[] | null | undefined,
  oscTitle?: string,
  narrow = false,
): { title: string; source: TitleSource; fromOsc: boolean } {
  const base = pickTitle(rec, termFallbackName(rec, agents, narrow));
  if (base.source === "folder" && isShell(rec.agent) && !rec.fgAgent) {
    const label = termOscTitleLabel(oscTitle, rec.cwd);
    if (label) return { title: label, source: "folder", fromOsc: true };
  }
  return { ...base, fromOsc: false };
}

/** A pane's name in the split's small drawings (Plans minimap, the row glyph's label): its title, but its folder's name
 *  when nothing named it, so three bare shells read `web-app`, `api-server`, `docs` and not "Terminal" three times (the
 *  row already sits under its folder group). */
export function splitPaneName(rec: Pick<SessionRec, "agent" | "fgAgent" | "cwd" | "title" | "agentTitle" | "promptTitle">, agents: AgentInfo[] | null | undefined): string {
  const got = pickTitle(rec, termFallbackName(rec, agents));
  return got.source === "folder" ? folderName(rec.cwd) || got.title : got.title;
}

/** The row's grey mono meta: the CLI's program name (`claude`, `codex`, `shell`). */
export const termCli = (rec: Pick<SessionRec, "agent" | "fgAgent">): string => rec.fgAgent ?? agentDef(rec.agent).program;

/** Live state of a session's chat that the row needs (from the store). */
export interface ChatLive {
  /** a turn is running */
  turn: boolean;
  /** an approval or question waits for the person */
  needsYou: boolean;
  /** its last turn stopped on an error and no turn has run since */
  failed?: boolean;
}

/** What a session did while the person was not looking at it, kept on its row until they open it: its terminal rang
 *  its bell (`bell`, which notifies), its program reported its work done (`quiet`, OSC 9;4 done: news on the row but no
 *  notification, and gone when the program reports working again), or it finished (a turn, or the program itself). A
 *  bell after a quiet done is a new ring: it notifies. */
export type Unseen = "bell" | "quiet" | "end";

/** An unseen ring or quiet done: the row, the card and the chip show it as news. */
export const isNews = (u: Unseen | undefined): boolean => u === "bell" || u === "quiet";

/** The state a row shows in the time's place, as a sign and a word: it waits for the person (a wait omher knows: an
 *  approval or question, a bot's request to type), it stopped on an error, it rang unseen (news: finished or waiting,
 *  not known which), or it finished something the person has not seen. */
export type RowMark = "needs" | "error" | "news" | "done";

/** The other rows a row is told apart from: every session's folder, and the home folder for `~`. */
export interface RowContext {
  cwds: string[];
  home: string | null;
  /** The agents found on this computer (names the oh-my-hermes row "Hermes" without `omh`). */
  agents?: AgentInfo[] | null;
}

/** What one sidebar row shows. Line 1 is the session's name ([pickTitle]: the person's, the agent's, a summary of
 *  the first message, else the folder); line 2 is the folder, the agent and its state (`web-app · Claude Code`).
 *  `where` is the parent folder (`~/work`), set only when another session's folder has the same name in a
 *  different place: it follows the folder on line 2 (`web-app · ~/work · Claude Code`), or the name on line 1
 *  while the name still is the folder. */
export function rowModel(
  s: SessionRec,
  chat?: ChatLive,
  ctx?: RowContext,
  unseen?: Unseen,
  /** a bot's open request to type into it (usePendingRequests) */
  asked?: boolean,
): {
  title: string;
  titleSource: TitleSource;
  folder: string;
  where?: string;
  sub: string;
  live: boolean;
  needsYou: boolean;
  /** the state the row shows, if any */
  mark: RowMark | null;
  /** nothing runs in it (ended, could not start, or waiting for Resume): the row steps back */
  over: boolean;
  ts: number;
} {
  const label = agentLabel(s.agent, ctx?.agents);
  // a draft: "New session" over the folder it will start in; it has no name yet and nothing runs, so nothing is live
  if (s.status === "draft")
    return {
      title: t("ss.newTitle"),
      titleSource: "folder",
      folder: folderName(s.cwd),
      sub: s.cwd ? tildePath(s.cwd, ctx?.home ?? null) : label,
      live: false,
      needsYou: false,
      mark: null,
      over: false,
      ts: s.startedAt / 1000,
    };
  const alive = s.status === "running" || s.status === "starting";
  const needsYou = alive && !!chat?.needsYou;
  // an error: it could not start, its program ended with an error or a non-zero exit, or its last turn failed
  const failedTurn = s.status === "running" && !!chat?.failed;
  const broke =
    s.status === "failed" || failedTurn || (s.status === "exited" && !s.paused && (!!s.error || (typeof s.exitCode === "number" && s.exitCode !== 0)));
  // only a wait omher knows is "needs"; a ring is news, since it may as well mean the program finished
  const mark: RowMark | null = needsYou || (alive && asked) ? "needs" : broke ? "error" : alive && isNews(unseen) ? "news" : unseen === "end" ? "done" : null;
  // While running the ring (chat) or the live dot (terminal) says it, and while it waits on the person "waiting" and
  // the amber dot say it, so the line is just the agent.
  // The state's sign and word (waiting, error, done) stand in the time's place on line 1, so line 2 is as before.
  const state = needsYou
    ? ""
    : s.status === "running"
      ? ""
      : s.paused
        ? t("ss.paused")
        : s.status === "starting"
          ? t("ss.starting")
          : s.status === "failed"
            ? t("ss.couldNotStart")
            : s.exitCode === 0 || s.exitCode === null || s.exitCode === undefined
              ? t("ss.ended")
              : t("ss.endedExit", { code: s.exitCode });
  // A chat is live while a turn runs; a terminal while its program runs.
  const live = s.view === "chat" && chat ? alive && chat.turn : alive;
  const folder = folderName(s.cwd);
  const clash = !!ctx?.cwds.some((c) => pathKey(c) !== pathKey(s.cwd) && folderName(c) === folder);
  const where = clash ? parentPath(tildePath(s.cwd, ctx!.home)) : undefined;
  const { title, source } = pickTitle(s, folder);
  const agent = state ? `${label} · ${state}` : label;
  const place = source === "folder" ? "" : `${folder}${where ? ` · ${where}` : ""} · `;
  return {
    title,
    titleSource: source,
    folder,
    ...(where && source === "folder" ? { where } : {}),
    sub: `${place}${agent}`,
    live,
    needsYou,
    mark,
    over: !alive,
    ts: s.startedAt / 1000,
  };
}

// ---- recent launches (this computer only) ---------------------------------------------------

export interface Recent {
  agent: AgentId;
  cwd: string;
  /** ms since epoch */
  at: number;
}

export const RECENT_KEY = "omher.sessions.recent";
export const RECENT_MAX = 5;

/** Saved recents, defensively: anything malformed is dropped. */
export function parseRecent(raw: string | null): Recent[] {
  try {
    const v = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(v)) return [];
    return v
      .filter((r) => r && isAgentId(r.agent) && !isGone(r.agent) && typeof r.cwd === "string" && r.cwd && typeof r.at === "number")
      .slice(0, RECENT_MAX)
      .map((r) => ({ agent: r.agent, cwd: r.cwd, at: r.at }));
  } catch {
    return [];
  }
}

/** `next` first, each folder only once (whichever agent used it last), at most RECENT_MAX. One folder is one
 *  `pathKey` (the NFD and NFC spellings of a Korean name are one folder); the spelling kept is the newest one. */
export function pushRecent(list: Recent[], next: Recent): Recent[] {
  const key = pathKey(next.cwd);
  return [next, ...list.filter((r) => pathKey(r.cwd) !== key)].slice(0, RECENT_MAX);
}

/** `list` without folder `cwd` (found gone: it is no longer offered, nor the folder a new terminal starts in). */
export function dropRecent(list: Recent[], cwd: string): Recent[] {
  const key = pathKey(cwd);
  return list.filter((r) => pathKey(r.cwd) !== key);
}

/** The folders the new-session menu offers, for any agent: distinct by `pathKey`, newest first, at most RECENT_MAX,
 *  each as spelled when it was used last. */
export function recentFolders(list: Recent[]): string[] {
  const out: string[] = [];
  const keys = new Set<string>();
  for (const r of [...list].sort((a, b) => b.at - a.at)) {
    const key = pathKey(r.cwd);
    if (keys.has(key)) continue;
    keys.add(key);
    out.push(r.cwd);
  }
  return out.slice(0, RECENT_MAX);
}

// ---- a New session chat (draft) ---------------------------------------------------------------

/** The agent a person used last (newest recent), if any. */
export function lastAgent(list: Recent[]): AgentId | null {
  let best: Recent | null = null;
  for (const r of list) if (!best || r.at > best.at) best = r;
  return best ? best.agent : null;
}

/** Where an agent stands in the menu's tiers: the main tier (`main`), then the other built-ins, then the generic ACP
 *  agents, then the person's own (Settings › Agents), each in the shell's order. */
function tierAt(a: AgentInfo, agents: AgentInfo[]): number {
  const i = AGENTS.findIndex((d) => d.id === a.id);
  if (i >= 0) return (AGENTS[i].main ? 0 : 1000) + i;
  return (parseAcpRow(a.acp)?.custom ? 3000 : 2000) + agents.findIndex((x) => x.id === a.id);
}

/** The SESSIONS + menu's order: the installed agents first, then the ones that are not installed. Within each, the
 *  tiers always hold: Claude Code, Codex and OmO, then the other built-ins, then the generic ACP agents, then the
 *  person's own. The last one used goes to the top of its OWN tier only (it never jumps the main tier) and takes the
 *  menu's first focus ([menuFocus]). Only agents the shell offers are listed. */
export function menuOrder(agents: AgentInfo[], list: Recent[]): AgentInfo[] {
  const last = lastAgent(list);
  const installed = (a: AgentInfo) => (a.path ? 0 : 1);
  const group = (a: AgentInfo) => Math.floor(tierAt(a, agents) / 1000);
  const recent = (a: AgentInfo) => (a.path && a.id === last ? 0 : 1);
  const offered = agents.filter((a) => isBuiltin(a.id) || !!parseAcpRow(a.acp));
  return offered.sort(
    (a, b) => installed(a) - installed(b) || group(a) - group(b) || recent(a) - recent(b) || tierAt(a, agents) - tierAt(b, agents),
  );
}

/** The row the + menu focuses first, so Enter picks it: the last one used when it is installed, else the first row. */
export function menuFocus(shown: AgentInfo[], list: Recent[]): AgentId | null {
  const last = lastAgent(list);
  return shown.find((a) => a.id === last && !!a.path)?.id ?? shown[0]?.id ?? null;
}

/** The + menu in two parts: the rows it always shows (the installed agents, in [menuOrder]), and the agents that are
 *  not installed, folded behind one "More agents" row that opens them with their install lines. With nothing
 *  installed yet every agent shows, so the menu is never just that one row. */
export function menuParts(agents: AgentInfo[], list: Recent[]): { shown: AgentInfo[]; more: AgentInfo[] } {
  const all = menuOrder(agents, list);
  const shown = all.filter((a) => !!a.path);
  return shown.length ? { shown, more: all.filter((a) => !a.path) } : { shown: all, more: [] };
}

/** The agent a New session chat starts on: the last one used if it is installed, else the first installed (menu
 *  order), else the last one used or Claude Code. Before the look-up (`agents` null) the last one used stands. */
export function draftAgent(list: Recent[], agents: AgentInfo[] | null): AgentId {
  const last = lastAgent(list);
  if (!agents) return last ?? AGENTS[0].id;
  const installed = (id: AgentId) => agents.some((a) => a.id === id && !!a.path);
  if (last && installed(last)) return last;
  const first = menuOrder(agents, []).find((a) => !!a.path);
  return first ? first.id : (last ?? AGENTS[0].id);
}

/** The folder a New session chat starts in: the last folder used, else the home folder ("" until it is known). */
export function draftFolder(list: Recent[], home: string | null): string {
  return recentFolders(list)[0] ?? home ?? "";
}

/** The folder chip's menu: the recent folders (newest first), then the home folder unless it is one of them. */
export function folderChoices(list: Recent[], home: string | null): { recent: string[]; home: string | null } {
  const recent = recentFolders(list);
  return { recent, home: home && !recent.some((c) => pathKey(c) === pathKey(home)) ? home : null };
}
