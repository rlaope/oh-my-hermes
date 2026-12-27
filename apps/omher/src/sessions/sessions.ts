// SESSIONS: the agent sessions omher started in this run of the app. Each one is an allow-listed agent
// (claude, codex, omo, dsh, omh, pi, omp, grok) in a folder the person picked. Most open as a chat: Claude Code,
// Codex, OmO, pi and oh-my-pi run in their structured mode in the desktop shell (src-tauri/src/agent_chat.rs),
// oh-my-hermes opens a Hermes chat in that folder through the bridge (`folder.open`). Their events land in
// the app store under the session's own chat key, so the bot chat's timeline, activity line, cards and
// composer draw them. DSH (DeepSeek Harness) is a chat too, one headless run per message continuing the harness's
// own session (`--session-id`); it has no terminal view. Grok has no chat mode here, so it stays a terminal (xterm on
// a pseudo-terminal). Every other chat can switch to its agent's terminal view.
//
// SESSIONS + opens a small menu of the agents; picking one opens a New session chat on it at once (a draft), its
// folder in the chip under the composer (the last folder used, else home). Nothing starts until the first message, which becomes the
// agent's first prompt (a terminal agent starts on Start and is sent nothing); then agent and folder are fixed.
// Closing a draft starts nothing.
//
// A session's program lives only while the app runs. The list itself comes back after a restart (resume.ts saves
// it): a Claude Code or Codex chat that was running continues its conversation in the same folder and account,
// the others come back paused with a Resume button, ended ones stay ended, and a draft comes back as a draft
// (never started). The last few folders (with the agent that used each) are remembered on this computer.
//
// Files the person attaches (paste, the + menu, a drop) are saved by the shell under omher's own folder, one per
// session (`~/.omher/session-files/<id>/`, removed when the session is closed). A picture goes to the agent as its
// own image input (Claude Code and OmO / pi inline, Codex by the saved path); any other file is named in the
// message by its saved copy's path. An oh-my-hermes session takes no files: the bridge attaches files to a bot's
// main chat only.
import { useSyncExternalStore } from "react";
import type { ITerminalInitOnlyOptions, ITerminalOptions, Terminal } from "@xterm/xterm";
import type { FitAddon } from "@xterm/addon-fit";
import { afterOpen, bracketedPaste, CELLS_EVENT, feed, gpuComing, isParked, live, onVisible, PARKING_EVENT, screenRevision, writeSnapshot, type Remake } from "./term/engine";
import { guardedPaste, saidInto, TERM_INPUT_EVENT } from "./term/paste-guard";
import { openFindAt, setTermAgent } from "./term/engine-input";
import { beforeDockKey } from "./term/engine-ime";
import { keyText, type KeyPress } from "./term/keys";
import { detectSecretPromptLine } from "./term/secretDetect";
import { collectSelectLines, type SelectSnapshot } from "./term/selectLines";
import { setTermPlace } from "./term/engine-file-links";
import { onCwd, onProgress, onPrompt } from "./term/engine-marks";
import { onBackdrop } from "./term/backdrop";
import { applyLook, termOptions } from "./term/look";
import { termFontsReady } from "./term/fonts";
import { onTermSettings, readTermSettings } from "./term/settings";
import { forgetHistory, pruneHistory, restoredText, trackHistory, watchHistorySetting } from "./term/history";
import { markRestored } from "./term/engine-restored";
import { savedPanelKeys } from "../terminal/state";
import { onThemeFiles } from "./term/theme-files";
import { termLook, termTheme } from "./term/themes";
import { pagePalette } from "../theme/pagePalette";
import { whenDriveBack } from "../terminal/drive";
import { getShellHost, learnThisHost } from "../terminal/host";
import { onSessionFg } from "./fg";
import { fgHasId, fgLine, isFgCli, isUuid, restoreLine } from "./fgResume";
import { GIVES_ID, TERM_CONTINUES, TERM_REOPENS, termComesBack, termStart, tracksId, type Tracked } from "./termConv";
import { flowing, flowingShown, nextBusySince, termActs, type TermAct } from "./termActivity";
import { addBeat, BEAT_GAP_MS, drawsText, printsLines } from "./workSignal";
import { isLinkId, LINK_COPIED_EVENT, newLinkId, termLinkUrl } from "./termLink";
import { acpRow, agentDef, agentLabel, continues, draftAgent, draftFolder, draftOpen, hermesOnly, idInUse, installLine, isBuiltin, isGone, isShell, isTerminalRec, LAST_LINE_MAX, refusedResume, dropRecent, SHELL, termEnd, termMarkAgent, lastPrintedLine, OPEN_KEY, setsUpScreen, UI_BYTES, opensAs, parseOpens, parseRecent, pushRecent, RECENT_KEY, registerAcp, sessionMode, termGroups, type AgentId, type AgentInfo, type OpenAs, type Unseen, type Opens, type Recent, type SessionRec } from "./agents";
import { NAME_MAX, omhTermTitle, parseTitles, promptTitle, putTitle, sameCutTitle, TITLES_KEY } from "./titles";
import { setDraft as setUnsent } from "../app/drafts";
import { getHost, type ChatEvent, type ChatInput, type ConvState, type SessionHost } from "./host";
import { localBot } from "../peers/peerKey";
import { modeKnown, remoteOnly } from "../app/remote";
import { folderKey, getStore, notifyEnabled, notifySessionEvent, notifySessionNote, onBridgeEvent, selectAsks, sendFailed, setChatRoute, setSessionKeyLookup, setTermAskOpen, type OutFile, type SentFile, type Store } from "../state/store";
import { aboutOf, ASK_AGENTS, cardAnswers, createAskDebounce, menuKeys, screenAsk, screenMenu, screenPicks, unseen, type ScreenAskKind, type ScreenMenu } from "./term/screenAsk";
import { BOX_AGENTS, boxScreen, inputBox } from "./term/inputBox";
import { cleanPrompt, createKeyHold, HOLD_MAX_MS, leavesDraft, passiveReport, type FreshFront, type KeyHold, type Look } from "./termDeliver";
import { asSecretInput, keyOrPaste, writePty, type TraceMeta, type Writer } from "./inputTrace";
import { clearTermAsk, markTermAskUnsent, notifyTermAsk, screenAskOf, setTermAsk, termAsks, type TermAskMenu } from "./termAsks";
import { agentPollRuns, agentStateOf, needsYou, reportOf, setReport, startAgentStatePoll, STATE_AGENTS, type AgentState } from "./agentState";
import { endsAtEnter, endsAtPrompt, parseProgramStatus, reportState } from "./term/programStatus";
import { noteEdits, overlapOn } from "./editOverlap";
import { blobType, bytesOf, inlinePicture, parseSentFiles, pathsTyped, putSentFiles, SENT_FILES_KEY, shellQuote, wireText, type SavedFile, type SentFilesBook } from "./attach";
import type { AccountCli, AccountGroup, ApprovalChoice, BridgeEvent, ClarifyAnswers, Msg } from "../lib/protocol";
import { continuesItself, type SavedSession } from "../app/resume";
import { sessionEnding } from "../app/sessionEnd";
import { accountGroups } from "../settings/accounts/useAccounts";
import { modesOf } from "./controls";
import { parseCommands, type AgentCommand } from "../chat/parts/commands";
import { t as tr, type Key } from "../i18n";
import { windowWatched, type SessionNote } from "../lib/notify";
import { createCloseGrace, graceMs, restoreSplitIn, type SplitWas } from "./closeGrace";
import { getSplit, groupOf, leaveIn, setSplit } from "./splitState";
import { folderGroups, getFolderPrefs, orderFolders, pathKey, ranElsewhere, revealFolder as openFolderGroup, setFolderGone } from "./folders";
import { afterRemoteExit, isOn, isRemote, isRemoteAgent, rememberRemoteFolder, RTERM, SERVER, validRemoteCwd, type RemoteLaunch, type RemoteProbe } from "./rterm";
import { getPeersHost } from "../peers/host";
import { dropKept, isKept, keepSupported, type KeepRow } from "./kept";
import { resizeHold, sizeSender, type SizeSender } from "../terminal/resizeHold";
import { asRefusal, busyState, isConvId, refusalText, type MoveChecked, type MovedConv, type MoveOutcome, type MoveSent } from "./convMove";

/** The Accounts CLI a session of `agent` signs in as (mirrors `session_cli` in src-tauri/src/accounts.rs). */
const ACCOUNT_CLI: Partial<Record<AgentId, AccountCli>> = { claude: "claude", codex: "codex", grok: "grok" };

/** The account a new session of `agent` runs as, from the Accounts list when it is loaded (none = unknown or the
 *  agent has no accounts; the shell then uses the one picked for new sessions). */
export function accountFor(groups: AccountGroup[] | null, agent: AgentId): string | undefined {
  const cli = ACCOUNT_CLI[agent];
  const g = cli ? groups?.find((x) => x.cli === cli) : undefined;
  return g ? (g.active ?? "default") : undefined;
}

export interface ModelOption {
  id: string;
  label: string;
  detail?: string;
  /** Hermes provider slug (oh-my-hermes sessions). */
  provider?: string;
}

export interface SessionsState {
  /** null until the first look-up */
  agents: AgentInfo[] | null;
  home: string | null;
  list: SessionRec[];
  recent: Recent[];
  /** How the person last opened each agent (Chat or Terminal), kept on this computer. */
  opens: Opens;
  /** models a chat session can switch to, by session id */
  models: Record<string, ModelOption[]>;
  /** last problem a chat reported that is not a turn's own error (model refused, …), by session id */
  notes: Record<string, string>;
  /** what each chat's agent reported about itself, by session id */
  live: Record<string, AgentLive>;
  /** what a session did while the person was not looking at it, by session id (gone once they open it) */
  unseen: Record<string, Unseen>;
}

/** What a chat's agent said about its controls (agent_chat.rs events). Nothing here is estimated. */
export interface AgentLive {
  /** the permission mode in force ("" = one omher does not offer, the agent's own) */
  mode?: string;
  /** what the agent itself reported it runs with: its approval policy and sandbox (Codex `never`,
   *  `dangerFullAccess`; Claude Code's permission mode), shown when it means no approvals or full disk access */
  approval?: string;
  sandbox?: string;
  /** the reasoning effort in force */
  effort?: string;
  /** the reasoning levels it takes; none = it has no effort control */
  efforts?: string[];
  /** its own commands and skills, for the `/` menu */
  commands?: AgentCommand[];
  /** context tokens in use and its window, as it counted them */
  usage?: { used: number; max: number };
  /** the git branch of its folder ("" = not a repository) */
  branch?: string;
  /** the agent can take back the person's last message (its own rewind; Claude Code and Codex) */
  rewind?: boolean;
  /** it ended because it is not signed in: the command that signs it in, run by the person in a terminal */
  signin?: string;
}

interface Term {
  /** this run is a program kept across Restart to update (rule 69): the shell holds no record of the conversation it
   *  was started with, so it cannot be moved to another computer (rule 70) until it starts again */
  adopted?: boolean;
  /** the terminal now: reading it makes a parked one again (term/park.ts) */
  readonly term: Terminal;
  /** the xterm it has, parked or not */
  raw: Terminal;
  fit: FitAddon;
  /** makes it again after it was parked */
  remake?: Remake;
  /** xterm renders into this element; it moves between session views instead of being re-created */
  el: HTMLDivElement;
  hostId: number | null;
  closed: boolean;
  /** Undoes what the engine attached after the terminal opened (its renderer, add-ons). */
  undo: () => void;
  /** The size the program was last told (when it started, then each resize sent). */
  told: { cols: number; rows: number } | null;
  /** xterm resized (and so reflowed or trimmed its screen) since the program was last told its size: set by every
   *  resize, cleared by `tellSize`. A size that came back to `told` still needs the program to redraw. */
  reflowed: boolean;
  /** Its size to its program: after a resize drag ends, or once a resize has settled (terminal/resizeHold.ts). */
  size: SizeSender;
  /** Where its program runs: the agent PTY host, or (a Shell row) the login-shell host of the bottom panel. */
  io: TermIo;
  /** Which program run in this terminal it is (a CLI row goes on as the login shell when its CLI ends): output
   *  drawn after its program was replaced is not acknowledged to the next one. */
  run: number;
  /** The person pressed a key or pasted in the current program once it ran (not the terminal's own replies to its
   *  queries): a shell that ends before that, with an error, failed at start (termEnd). */
  keyed: boolean;
  /** The current program printed something; `keyedHeard`: the person pressed a key or pasted after that. A CLI
   *  continuing its conversation that ends before such a key could not continue it (termEnd). */
  heard: boolean;
  keyedHeard: boolean;
  /** The next start continues the row's conversation without looking for its file first: Claude Code refused that
   *  id as a new conversation because it has it (once). */
  resumeOnce?: boolean;
  /** The next start gives the CLI no `--session-id`: it refused one (once). */
  noIdOnce?: boolean;
  /** Its row was closed and waits out the undo window (closeGrace.ts): its program runs on, hidden, and takes no
   *  input (keys, bot prompts, dropped files) until Undo puts the row back. */
  held?: boolean;
  /** A Shell row put back after a restart: the line its fresh shell types once ready (fgResume.ts `restoreLine`), until
   *  it is typed or dropped (`typeRestore`). */
  restore?: string;
  /** Writes to its program other than a bot prompt's delivery (the person's keys and pastes, a dropped file's path, the
   *  restore line), counted: a delivery that sees the count move between its paste and its Enter does not press Enter. */
  rev: number;
  /** The person's last key left a line unfinished (termDeliver.ts `leavesDraft`). */
  draftKey: boolean;
  /** A bot prompt's delivery is between its paste and its Enter (`typeAllowed`): the person's keys wait here, in order,
   *  and go to the program right after the Enter (or when the hold ends without one, at most HOLD_MAX_MS:
   *  termDeliver.ts `createKeyHold`). */
  keyHold?: KeyHold;
  inputTarget?: { pty: number; run: number; runKey: object; revision: number };
  receipt?: (sent: boolean) => void;
  localChannel?: number;
}

/** The PTY calls a terminal makes once its program runs. */
type TermIo = Pick<SessionHost, "write" | "ack" | "resize" | "close">;

/** How much of the end of a CLI's output is kept while it may still be refusing its conversation. */
const SAID_MAX = 2_048;

/** The row's last-output time is written at most this often (a flood would otherwise re-render the sidebar). */
const OUT_MARK_MS = 500;
/** A terminal agent's screen is read for a dialog at most this often while it prints (termAsks.ts). */
const ASK_READ_MS = 250;
/** Answering a dialog from its card: how long the arrow keys may take to show the cursor on the option clicked (looked
 *  at every ANSWER_LOOK_MS), the gap between the last arrow key and Enter (an Enter sent right after an arrow once picked
 *  the option before it), and how soon after one click another is taken. */
export const ANSWER_STEP_MS = 500;
const ANSWER_LOOK_MS = 25;
export const ANSWER_ENTER_MS = 150;
export const ANSWER_GAP_MS = 1_200;

/** A synchronous read of the current screen. Translating one row never touches the rows above it. */
function screenRows(term: Terminal) {
  const b = term.buffer.active;
  return { length: term.rows, at: (y: number) => b.getLine(b.baseY + y)?.translateToString(true) ?? "" };
}

/** Cache only this scan, by distance from the bottom. Ordinary output needs one entry, and
 *  confirming a dialog can reuse the same translated rows when filling its full context. */
function dialogRows(term: Terminal) {
  const { length, at } = screenRows(term);
  const tail: string[] = [];
  return { length, at: (y: number) => (tail[length - 1 - y] ??= at(y)) };
}

/** A dialog's menu as its card keeps it: each option with whether the card may answer it. */
const askMenu = (kind: ScreenAskKind, m: ScreenMenu): TermAskMenu => ({ key: m.key, cursor: m.cursor, esc: m.esc, options: m.options.map((o) => ({ ...o, once: cardAnswers(kind, m, o) })), partial: m.options.some((o) => unseen(kind, m, o)) });


const utf8 = new TextEncoder();

/** A random (version 4) UUID: the id omher gives a new Claude Code conversation in a terminal (`--session-id`). */
export function newConversationId(): string {
  const c = globalThis.crypto;
  if (typeof c?.randomUUID === "function") return c.randomUUID();
  const b = c.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** A CLI given a new conversation id that ends with an error this soon, before a key was pressed in it, did not take
 *  `--session-id` (an older Gemini CLI, Qwen Code, Grok, Copilot CLI or pi: "Unknown argument"). */
const NO_ID_FAILS_MS = 5_000;
/** When a TERMINALS Codex or Antigravity session first asks for its conversation id, and how often after that until it has one (a
 *  Shell row's foreground Claude Code or Codex asks the same way). */
const ID_ASK_FIRST_MS = 5_000;
const ID_ASK_EVERY_MS = 15_000;
/** A Shell row's fresh shell counts as ready once its output has stopped for this long after it began (its rc files ran
 *  and it drew its prompt): longer than two wakes of the shell's foreground watch (1 s, lib.rs `FOREGROUND_EVERY`), so a
 *  CLI the person's rc started there is seen first. */
const RESTORE_QUIET_MS = 3_000;
/** After a prompt mark (OSC 133 `A`) with nothing printed since, ready sooner: a hook the rc runs at the first prompt
 *  (OMH's own auto-resume) has started its program by then, and the fresh look before typing sees it. */
const PROMPT_SETTLE_MS = 1_000;
/** The CLI a Shell row's restore line typed has this long to come to the front; else what was kept for it goes. */
const RESTORE_REPORT_MS = 15_000;

type Xterm = [typeof import("@xterm/xterm"), typeof import("@xterm/addon-fit")];
let xtermLoad: Promise<Xterm> | null = null;
let xtermMods: Xterm | null = null;
/** xterm (about 88 kB gz) loads when the first session opens, not with the app. */
const loadXterm = () =>
  (xtermLoad ??= Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit"), import("@xterm/xterm/css/xterm.css"), termFontsReady()]).then(
    ([x, f]) => (xtermMods = [x, f]),
  ));

/** A chat's process (agent chat in the shell) or Hermes folder chat (bridge). */
interface ChatProc {
  kind: "agent" | "folder";
  /** shell chat id (agent) */
  hostId?: number;
  /** bridge folder chat id (folder) */
  fid?: string;
  bot?: string;
  /** set when omher itself stopped it (close, Terminal toggle), so its exit is not an end of the session */
  stopping?: boolean;
  /** the program never spoke its chat protocol (an old version, a hung start): the reason its turn and exit carry */
  noChat?: string;
  /** it is not signed in (an Agent Client Protocol agent's `-32000`): omher ends it with `noChat` as the reason */
  signedOut?: boolean;
}

const readRecent = () => {
  try {
    return parseRecent(typeof localStorage !== "undefined" ? localStorage.getItem(RECENT_KEY) : null);
  } catch {
    return [];
  }
};

/** The names the person gave sessions, kept on this computer by the agent's own conversation id. */
/** Files sent in session chats (saved paths), so their bubbles show them again after a restart. */
const readSentFiles = (): SentFilesBook => {
  try {
    return parseSentFiles(typeof localStorage !== "undefined" ? localStorage.getItem(SENT_FILES_KEY) : null);
  } catch {
    return {};
  }
};

const readTitles = () => {
  try {
    return parseTitles(typeof localStorage !== "undefined" ? localStorage.getItem(TITLES_KEY) : null);
  } catch {
    return {};
  }
};
const titleKey = (r: SessionRec) => (r.agentSession ? `${r.agent}:${r.agentSession}` : null);

/** Agents whose own session files carry a conversation title the bridge can read (`cli.title`). */
const TITLED: readonly AgentId[] = ["claude", "codex"];

/** The shell's own words when it will not start OpenCode (`NO_RULES` in acp_chat.rs, kept equal by a test); for Kilo
 *  Code the same sentence names Kilo Code (`no_rules`). */
export const NO_RULES = "OpenCode did not start because omher could not confirm it would keep your own OpenCode permission rules.";

/** The shell's own sentence for an Agent Client Protocol agent that is not signed in (`signed_out` in acp_chat.rs,
 *  the command between backticks; a test keeps the two equal). */
const SIGNED_OUT = /^(.+) is not signed in\. Run `([^`]+)` in a terminal and sign in\.$/;

/** `text` as a person reads it: the shell's not-signed-in sentence is said in their language with the command as
 *  plain words (no backticks); anything else is returned as it is. */
export const signedOutSaid = (text: string): string => {
  const m = SIGNED_OUT.exec(text.trim());
  return m ? tr("ss.signedOut", { agent: m[1], cmd: m[2] }) : text;
};

const errText = (e: unknown) =>
  signedOutSaid(
    typeof e === "string"
      ? e
      : e instanceof Error
        ? e.message
        : typeof e === "object" && e && "message" in e
          ? String((e as { message: unknown }).message)
          : String(e),
  );

const readOpens = () => {
  try {
    return parseOpens(typeof localStorage !== "undefined" ? localStorage.getItem(OPEN_KEY) : null);
  } catch {
    return {};
  }
};

export function createSessions(host: SessionHost, store: () => Store = getStore, accounts: () => AccountGroup[] | null = () => null) {
  let state: SessionsState = { agents: null, home: null, list: [], recent: readRecent(), opens: readOpens(), models: {}, notes: {}, live: {}, unseen: {} };
  const listeners = new Set<() => void>();
  const terms = new Map<string, Term>();
  const procs = new Map<string, ChatProc>();
  /** app-store chat key per session id */
  const keys = new Map<string, string>();
  let seq = 0;
  let localSeq = 0;
  let resetDone: Promise<void> | null = null;
  let restored = false;
  /** A conversation is being moved to another computer (rule 70): one at a time; `movingId` is its row. */
  let moving = false;
  let movingId: string | null = null;
  /** Saved TERMINALS rows the restore question holds back (app/restoreAsk.ts) until its answer puts them back
   *  (`restoreHeld`) or lets them go (`dropHeld`): their ids are kept from new rows, and their splits, files, history
   *  and Program Resume records are kept meanwhile. Value: the row's link id, when it had one. */
  let heldIds = new Map<string, string | undefined>();
  /** The account a session starts with and its conversation is looked for in: the one it was made with or ran with
   *  (none = unknown: the shell uses the one picked for new sessions), so switching the account for new sessions
   *  does not start a kept conversation id in another account's home. */
  const accountOf = (r: SessionRec) => r.account;
  /** TERMINALS sessions put back after a restart whose agent continues its own conversation: their next start (once)
   *  continues it (`--resume`, `codex resume`) instead of starting a new one. */
  const termAgain = new Set<string>();
  /** TERMINALS Shell rows put back after a restart with Claude Code, Codex or oh-my-hermes in front: the line their
   *  next start types once its shell is ready (once; fgResume.ts `restoreLine`). */
  const fgBack = new Map<string, string>();
  /** Paused Shell rows whose program asked to be started again (Program Resume): their next start (Resume) asks the
   *  shell to bring that program back, once. Keeps the program name so an unmounted drive can restore the notice. */
  const progBack = new Map<string, string>();
  /** TERMINALS sessions put back after a restart whose kept history goes into their terminal before their program's
   *  first output (once). */
  const histBack = new Set<string>();
  /** Rows resumed just now because their drive came back (resumeWithDrive), not by the person. */
  const byDrive = new Set<string>();
  /** TERMINALS rows whose program kept running across Restart to update (rule 69, kept.ts): their next start attaches
   *  that program instead of starting one (once). */
  const keptBack = new Set<string>();
  /** ...and what their restore would have been without the keeper, for an attach the shell refuses (a reload of the
   *  page after the attach, the shell's 60 s limit): started again by the normal plan (with the line a Shell row types,
   *  if any), or paused. */
  const keptFallback = new Map<string, { start: boolean; line: string | null }>();
  /** Rows on another computer (rule 68): how many starts in a row failed, and the timer of the next try while one
   *  waits (rterm.ts `afterRemoteExit`). */
  const remoteTries = new Map<string, number>();
  const remoteTimer = new Map<string, ReturnType<typeof setTimeout>>();
  /** Rows whose End session is under way: no try and no start for them until it answers (an `-A` start after the kill
   *  would make the session again). */
  const remoteEnding = new Set<string>();
  /** Each TERMINALS session's history keeping (term/history.ts). */
  const histOf = new Map<string, { touch: () => void; stop: () => void; flush: () => void }>();
  watchHistorySetting(host);
  /** drafts whose agent / folder the person picked: a late agent or home look-up no longer moves them */
  const picked = new Map<string, { agent?: boolean; cwd?: boolean }>();
  let notify: ((ev: BridgeEvent) => void) | null = null;
  let notifyState: ((id: string, n: SessionNote) => void) | null = null;

  const set = (patch: Partial<SessionsState>) => {
    state = { ...state, ...patch };
    for (const l of [...listeners]) l();
  };
  const rec = (id: string) => state.list.find((s) => s.id === id);
  /** A link id no session in the list holds (termLink.ts). */
  const freshLinkId = (taken: ReadonlySet<string> = new Set(state.list.map((r) => r.linkId).filter((x): x is string => !!x))): string => {
    for (;;) {
      const id = newLinkId();
      if (!taken.has(id)) return id;
    }
  };

  // ---- what a session did while the person looked elsewhere --------------------------------

  /** The person sees session `id` right now: the window has focus and shows it. */
  const watching = (id: string) => {
    const ui = store().getState().ui;
    return windowWatched() && ui.view === "session" && ui.session === id;
  };
  /** `web-app · Claude Code`, as its notifications and its Needs-you row name it. */
  const nameOf = (r: SessionRec) => `${r.cwd.split(/[\\/]/).filter(Boolean).pop() ?? r.cwd} · ${agentLabel(r.agent, state.agents)}`;
  /** Row `id`'s program reported its own state (OSC 7501, rule 79; null: idle, clear, or a report that ended). A row
   *  with Claude Code or Codex in front keeps it for the poll, which lets it fill in only while the CLI's own sources
   *  are silent (agentState.ts) and puts its wait in Needs you itself. Any other row shows it now, and a wait joins
   *  Needs you as a terminal ask with no options (omher cannot know the choices; its card opens the row), the
   *  report's line as its text, under Settings › Terminal "Agent asks in Needs you". Nothing goes to the program. */
  const applyReport = (id: string, st: AgentState | null) => {
    const r = rec(id);
    if (!r) return;
    const agent = termMarkAgent(r);
    // the poll looks only at rows on this computer (watchAgentStates): a row on another one shows its report itself
    const deferred = !!agent && STATE_AGENTS.includes(agent) && !isRemote(r) && agentPollRuns();
    setReport(id, st, deferred);
    // the poll puts its wait in Needs you itself (as one of the CLI's waits); one this row's report put there before
    // the CLI came to its front leaves
    if (deferred) return clearTermAsk(id, "report");
    if (!needsYou(st)) return clearTermAsk(id, "report");
    const who = agent ?? r.agent;
    const kind = st!.wait === "permission" ? "approve" : "question";
    const name = `${r.cwd.split(/[\\/]/).filter(Boolean).pop() ?? r.cwd} · ${agentLabel(who, state.agents)}`;
    if (setTermAsk(id, { from: "report", agent: who, kind, title: st!.reason ?? tr(kind === "approve" ? "astate.askApprove" : "astate.askQuestion"), options: [], name })) {
      const a = termAsks().find((x) => x.session === id);
      if (a) notifyTermAsk(a);
    }
  };
  /** A report that `ends` says ends here (the person's Enter, a new prompt, the program in front gone) leaves. */
  const endReport = (id: string, ends: (s: AgentState) => boolean) => {
    const st = reportOf(id);
    if (st && ends(st)) applyReport(id, null);
  };
  /** Session `id` did something the person did not see: its row carries it until they open the session. True when
   *  this is news (they are not watching, and the row does not say it already). */
  const flag = (id: string, what: Unseen): boolean => {
    if (!rec(id) || watching(id) || state.unseen[id] === what) return false;
    set({ unseen: { ...state.unseen, [id]: what } });
    return true;
  };
  /** The person opened session `id`: what its row carried for them is seen. */
  const seen = (id: string) => {
    if (!(id in state.unseen)) return;
    const unseen = { ...state.unseen };
    delete unseen[id];
    set({ unseen });
  };
  /** Session `id`'s program ended or could not start while the person was elsewhere: its row says so and a
   *  notification goes out. */
  const tellEnd = (id: string, kind: "ended" | "failed", detail: { code?: number | null; error?: string }, told = false) => {
    const r = rec(id);
    if (!r || watching(id)) return;
    flag(id, "end");
    // `told`: the turn that failed with it said the same reason (a notification only with "Also notify on errors");
    // `ms`: a program that ends within its first seconds did not really run
    notifyState?.(id, { kind, name: nameOf(r), ...detail, ms: Date.now() - r.startedAt, told });
  };
  const patchRec = (id: string, p: Partial<SessionRec>) => set({ list: state.list.map((s) => (s.id === id ? { ...s, ...p } : s)) });
  let titles = readTitles();
  const saveTitles = (next: Record<string, string>) => {
    titles = next;
    try {
      localStorage.setItem(TITLES_KEY, JSON.stringify(next));
    } catch {
      /* no storage */
    }
  };
  /** The agent's conversation id is known now: a name given before it was keeps under it, a saved one comes back. */
  const onAgentSession = (id: string) => {
    const r = rec(id);
    const k = r && titleKey(r);
    if (!r || !k) return;
    if (r.title && titles[k] !== r.title) saveTitles(putTitle(titles, k, r.title));
    else if (!r.title && titles[k]) patchRec(id, { title: titles[k] });
  };
  /** The title the agent wrote for this conversation in its own session files (Claude Code's title, a Codex thread
   *  name), read by the bridge. Quietly nothing when the bridge is older or the file is not there. */
  const readAgentTitle = async (id: string) => {
    const r = rec(id);
    if (!r?.agentSession || !TITLED.includes(r.agent)) return;
    try {
      const res = await store().actions.cliTitle(r.agent as "claude" | "codex", r.agentSession, r.cwd);
      const t = typeof res?.title === "string" ? res.title.trim() : "";
      if (t && rec(id) && rec(id)!.agentTitle !== t) patchRec(id, { agentTitle: t });
    } catch {
      /* an older bridge, or no file yet */
    }
  };
  const patchLive = (id: string, p: Partial<AgentLive>) => set({ live: { ...state.live, [id]: { ...state.live[id], ...p } } });
  /** The folder's branch, read again when a turn ends (the agent may have switched it). */
  const readBranch = async (id: string) => {
    const r = rec(id);
    if (!r?.cwd) return;
    try {
      const b = await host.branch(r.cwd);
      if (rec(id) && state.live[id]?.branch !== b) patchLive(id, { branch: b });
    } catch {
      /* an older shell */
    }
  };
  const note = (id: string, text: string | null) => {
    const notes = { ...state.notes };
    if (text) notes[id] = text;
    else delete notes[id];
    set({ notes });
  };

  const ready = () => (resetDone ??= host.reset().catch(() => undefined));

  const loadAgents = async () => {
    try {
      const [agents, home] = await Promise.all([host.agents(), state.home ? Promise.resolve(state.home) : host.home()]);
      // the generic ACP agents are rows the shell sends with the look-up: learn them before anything names one
      registerAcp(agents);
      set({ agents, home });
      refreshDrafts();
    } catch {
      set({ agents: state.agents ?? [] });
    }
  };

  /** Drafts the person has not set yet follow what is now known: the installed agents, the home folder. */
  const refreshDrafts = () => {
    for (const r of state.list) {
      if (r.status !== "draft") continue;
      const p = picked.get(r.id) ?? {};
      const patch: Partial<SessionRec> = {};
      if (!p.agent) {
        const agent = draftAgent(state.recent, state.agents);
        if (agent !== r.agent) patch.agent = agent;
      }
      if (!p.cwd && !r.cwd) {
        const cwd = draftFolder(state.recent, state.home);
        if (cwd) patch.cwd = cwd;
      }
      if (Object.keys(patch).length) patchRec(r.id, patch);
    }
  };

  // ---- chat plumbing ------------------------------------------------------------------------

  /** Apply one event from a session's chat to the app store, under the session's chat key. */
  const dispatchChat = (id: string, ev: ChatEvent) => {
    const key = keys.get(id);
    if (!key) return;
    const full = { ...ev, bot: key } as unknown as BridgeEvent;
    store().dispatch({ type: "event", ev: full, now: Date.now() });
    notify?.(full);
  };

  /** The chat's program is gone (it exited, or omher stopped it): a turn the chat still shows ends with it. The
   *  shell sends the turn's end before the exit when its adapter knew of the turn; this covers the rest (omher
   *  stopped it, so its last events are dropped). */
  const endLiveTurn = (id: string, outcome: "interrupted" | "ended") => {
    const key = keys.get(id);
    if (!key) return;
    if (store().getState().chats[key]?.turn) store().dispatch({ type: "event", ev: { event: "turn.end", bot: key, outcome } as BridgeEvent, now: Date.now() });
    // nobody is left to take an answer: an ask still open (a background subagent's, which outlives its turn) reads
    // "Not answered"
    for (const a of selectAsks(store().getState()).filter((x) => x.bot === key))
      store().dispatch({ type: "event", ev: { event: "prompt.expired", bot: key, request_id: a.item.request_id, reason: "cancelled" } as BridgeEvent, now: Date.now() });
  };

  /** An agent that is not signed in: omher stops it and the session ends with that one line (`proc.noChat`), said once
   *  beside Restart; the turn it failed keeps no second copy. */
  const endSignedOut = (id: string, proc: ChatProc) => {
    if (procs.get(id) !== proc) return;
    const error = proc.noChat ?? "";
    proc.stopping = true;
    procs.delete(id);
    endLiveTurn(id, "ended");
    if (proc.hostId !== undefined) void host.chatClose(proc.hostId).catch(() => undefined);
    patchRec(id, { status: "exited", exitCode: null, error });
    const key = keys.get(id);
    if (key) store().dispatch({ type: "turn.reasonMoved", bot: key, error });
    tellEnd(id, "ended", { code: null, error });
  };

  const onAgentEvent = (id: string, proc: ChatProc) => (ev: ChatEvent) => {
    if (procs.get(id) !== proc && ev.event !== "exit") return; // an old process of this session (Terminal toggle)
    switch (ev.event) {
      case "session.info": {
        const p: Partial<SessionRec> = {};
        const fresh = typeof ev.agent_session === "string" && !!ev.agent_session && ev.agent_session !== rec(id)?.agentSession;
        if (typeof ev.agent_session === "string" && ev.agent_session) p.agentSession = ev.agent_session;
        if (typeof ev.model === "string" && ev.model) p.model = ev.model;
        // a model picked mid-turn waits for the next turn ("" = it has taken effect, or was taken back)
        if (typeof ev.model_next === "string") p.modelNext = ev.model_next || undefined;
        // the agent named the conversation (Claude Code's session title, a Codex thread name)
        if (typeof ev.title === "string" && ev.title.trim()) p.agentTitle = ev.title.trim();
        if (typeof ev.background === "number") p.background = ev.background;
        patchRec(id, p);
        const l: Partial<AgentLive> = {};
        if (typeof ev.rewind === "boolean") l.rewind = ev.rewind;
        if (typeof ev.mode === "string") l.mode = ev.mode;
        if (typeof ev.approval === "string") l.approval = ev.approval;
        if (typeof ev.sandbox === "string") l.sandbox = ev.sandbox;
        if (typeof ev.effort === "string" && ev.effort) l.effort = ev.effort;
        if (Object.keys(l).length) patchLive(id, l);
        if (fresh) {
          onAgentSession(id);
          void readAgentTitle(id);
        }
        return;
      }
      case "session.models":
        set({ models: { ...state.models, [id]: Array.isArray(ev.options) ? (ev.options as ModelOption[]) : [] } });
        return;
      case "session.efforts":
        patchLive(id, { efforts: Array.isArray(ev.levels) ? ev.levels.filter((x): x is string => typeof x === "string" && !!x) : [] });
        return;
      case "session.commands": {
        // an agent may send its list in parts (Codex: skills after start-up): keep each entry once
        const next = parseCommands(ev.commands);
        const had = state.live[id]?.commands ?? [];
        const key = (c: AgentCommand) => c.prefix + c.name;
        const seen = new Set(next.map(key));
        patchLive(id, { commands: [...had.filter((c) => !seen.has(key(c))), ...next] });
        return;
      }
      case "session.usage":
        if (typeof ev.used === "number" && typeof ev.max === "number" && ev.max > 0) patchLive(id, { usage: { used: ev.used, max: ev.max } });
        return;
      case "session.error":
        if (ev.kind === "signed_out") {
          // not signed in: one line in the person's words with the agent's own sign-in command (its row in
          // acp_chat.rs), then the session ends; a turn already started fails with it first
          const agent = rec(id)?.agent ?? "claude";
          const login = typeof ev.login === "string" ? ev.login : "";
          proc.noChat = tr("ss.signedOut", { agent: agentDef(agent).label, cmd: login });
          proc.signedOut = true;
          patchLive(id, { signin: login });
          const key = keys.get(id);
          if (!key || !store().getState().chats[key]?.turn) endSignedOut(id, proc);
          return;
        }
        if (ev.kind === "no_chat_mode") {
          // the shell ends this session: say why in the person's words, with the line that updates the agent
          const agent = rec(id)?.agent ?? "claude";
          proc.noChat = tr("ss.noChatMode", { agent: agentDef(agent).label, install: installLine(agent) });
          return;
        }
        note(id, signedOutSaid(String(ev.message ?? "")));
        return;
      case "session.note":
        // something the agent's side did on its own that the person should know (Codex: a new conversation in place
        // of one that is gone)
        if (ev.kind === "new_conversation") {
          const key = keys.get(id);
          if (key) store().dispatch({ type: "system.note", bot: key, text: tr("ss.newConversation"), now: Date.now() });
        }
        return;
      case "exit": {
        if (procs.get(id) === proc) procs.delete(id);
        if (proc.stopping) return;
        endLiveTurn(id, "ended");
        const code = typeof ev.code === "number" ? ev.code : null;
        // code 0 is an orderly close: whatever the program printed (a start-up warning) is not why it ended
        const error = proc.noChat ?? (code !== 0 && typeof ev.error === "string" ? signedOutSaid(ev.error.trim()) : "");
        patchRec(id, { status: "exited", exitCode: code, ...(error ? { error } : {}) });
        // the turn the exit failed says "Failed after 0s"; its reason is the Ended line's, said once beside Restart
        const key = keys.get(id);
        if (key && error) store().dispatch({ type: "turn.reasonMoved", bot: key, error });
        const last = key ? store().getState().chats[key]?.lastTurn : null;
        tellEnd(id, "ended", { code, error }, !!last && last.outcome === "error" && Date.now() - (last.endedAt ?? 0) < 3000);
        return;
      }
      case "rewound": {
        // the agent took the person's last message back: the chat drops it and what came after, and the box offers
        // its text again (the text the person typed; the agent's own copy when omher has none)
        const key = keys.get(id);
        const items = key ? (store().getState().chats[key]?.items ?? []) : [];
        const last = [...items].reverse().find((i) => i.kind === "user");
        const text = last && last.kind === "user" ? last.text : typeof ev.text === "string" ? ev.text : "";
        dispatchChat(id, ev);
        if (key && text) store().dispatch({ type: "ui.draft", bot: key, text });
        return;
      }
      default:
        // a turn that failed because the agent is not signed in (a model that needs its account): the shell's
        // sentence, said in the person's language
        if (ev.event === "turn.end" && typeof ev.error === "string") ev = { ...ev, error: signedOutSaid(ev.error) };
        if (ev.event === "turn.end" && proc.noChat && ev.outcome === "error") ev = { ...ev, error: proc.noChat };
        dispatchChat(id, ev);
        if (ev.event === "turn.end") afterTurn(id, ev.outcome === "interrupted");
        if (ev.event === "turn.end" && proc.signedOut) {
          endSignedOut(id, proc);
          return;
        }
        // the agent may have titled the conversation during the turn
        // a new turn: the finished one its row still showed is behind it
        if (ev.event === "turn.start" && state.unseen[id] === "end") seen(id);
        if (ev.event === "turn.end") {
          // an answer the person did not watch arrive: the row says it finished until they open it
          if (ev.outcome === "done") flag(id, "end");
          void readAgentTitle(id);
          void readBranch(id);
        }
    }
  };

  /** Mark the session's chat loaded in the store (empty, or with the messages saved before a restart), so the
   *  timeline says hi instead of loading. */
  const openChat = (id: string, model = "", messages: Msg[] = []) => {
    const key = keys.get(id)!;
    if (store().getState().chats[key]?.loaded) return;
    store().dispatch({
      type: "chat.opened",
      bot: key,
      res: { session_id: key, messages, running: false, model, provider: "", reasoning: "" },
      now: Date.now(),
    });
  };

  const startAgentChat = async (id: string, resume?: string) => {
    const r = rec(id)!;
    const proc: ChatProc = { kind: "agent" };
    procs.set(id, proc);
    // a new process can take back only what it was sent itself (its own rewind)
    if (state.live[id]?.rewind) patchLive(id, { rewind: false });
    try {
      proc.hostId = await host.chatStart(r.agent, r.cwd, onAgentEvent(id, proc), resume, accountOf(r), id);
      // it said it is not signed in before omher knew its id: it is ended already, so only the process goes
      if (proc.signedOut) {
        void host.chatClose(proc.hostId).catch(() => undefined);
        return;
      }
      if (procs.get(id) !== proc) {
        // closed while starting
        void host.chatClose(proc.hostId).catch(() => undefined);
        return;
      }
      patchRec(id, { status: "running" });
      // the mode and effort the person picked before (a restart, a Restart) are set again
      const again = rec(id);
      if (again?.mode && modesOf(again.agent).includes(again.mode)) await host.chatInput(proc.hostId, { kind: "mode", mode: again.mode }).catch(() => undefined);
      if (again?.effort) await host.chatInput(proc.hostId, { kind: "effort", effort: again.effort }).catch(() => undefined);
      void readBranch(id);
    } catch (e) {
      if (procs.get(id) === proc) procs.delete(id);
      // the shell's refusal to start an agent whose ask rules it could not prove (acp_chat.rs NO_RULES), translated
      const why = errText(e);
      const label = agentDef(r.agent).label;
      const error = why === NO_RULES ? tr("ss.noRules") : why === NO_RULES.replaceAll("OpenCode", label) ? tr("ss.noRulesAgent", { agent: label }) : why;
      patchRec(id, { status: "failed", error });
      tellEnd(id, "failed", { error });
    }
  };

  const loadHermesModels = async (id: string, bot: string) => {
    const st = store();
    if (!st.getState().models[bot]) await st.actions.loadModels(bot);
    const opts = st.getState().models[bot];
    if (!opts) return;
    const list: ModelOption[] = opts.providers.flatMap((p) => p.models.map((m) => ({ id: m, label: m, detail: p.name, provider: p.slug })));
    set({ models: { ...state.models, [id]: list } });
  };

  const startFolderChat = async (id: string) => {
    const r = rec(id)!;
    const bot = r.bot;
    const proc: ChatProc = { kind: "folder", bot };
    procs.set(id, proc);
    try {
      if (!bot) throw new Error(tr("ss.noBot"));
      // a folder of this computer is not one a bot on the server can work in (rule 47)
      if (remoteOnly()) throw new Error(tr("remote.noFolderChat"));
      const res = await store().actions.folderOpen(bot, r.cwd);
      proc.fid = res.session;
      if (procs.get(id) !== proc) {
        void store().actions.folderClose(bot, res.session).catch(() => undefined);
        return;
      }
      keys.set(id, folderKey(bot, res.session));
      registerRoute(id);
      openChat(id, res.model);
      // the row keeps Hermes' stored id (what `folder.resume` takes after a restart); the live bridge id is the proc's.
      // A chat the bridge could not record (`recorded: false`) would be refused after a restart: the row keeps no id,
      // so it comes back paused and Resume opens a new folder chat
      patchRec(id, { status: "running", model: res.model, agentSession: (res.recorded !== false && res.stored) || undefined });
      void loadHermesModels(id, bot);
    } catch (e) {
      if (procs.get(id) === proc) procs.delete(id);
      const error = errText(e);
      patchRec(id, { status: "failed", error });
      tellEnd(id, "failed", { error });
    }
  };

  /**
   * Attach again the Hermes folder chat session `id` held before omher restarted (`folder.resume` with the stored id
   * its row kept): the same conversation, its messages read back from Hermes, its waiting asks sent again. The bridge
   * takes only a folder chat it made for this folder (rule 3). Null when it is attached, else why not.
   */
  const reattachFolder = async (id: string): Promise<string | null> => {
    const r = rec(id);
    const bot = r?.bot;
    const stored = r?.agentSession;
    if (!r || !bot || !stored) return tr("ss.noBot");
    // on a server the row stays as it was saved (paused, its stored id kept) for when this computer is used again
    if (remoteOnly()) return tr("remote.noFolderChat");
    const proc: ChatProc = { kind: "folder", bot };
    procs.set(id, proc);
    try {
      const res = await store().actions.folderResume(bot, r.cwd, stored);
      proc.fid = res.session;
      if (procs.get(id) !== proc) {
        void store().actions.folderClose(bot, res.session).catch(() => undefined);
        return null;
      }
      // the chat restored from the snapshot gives way to the one Hermes holds (no await before this: the asks the
      // bridge sends after its reply find the chat open)
      const old = keys.get(id);
      const key = folderKey(bot, res.session);
      if (old && old !== key) {
        setChatRoute(old, null);
        store().dispatch({ type: "chat.forget", bot: old });
      }
      keys.set(id, key);
      registerRoute(id);
      store().dispatch({
        type: "chat.opened",
        bot: key,
        res: { session_id: key, messages: res.messages ?? [], running: !!res.running, lost: res.lost ?? [], model: res.model, provider: res.provider, reasoning: res.reasoning },
        now: Date.now(),
      });
      patchRec(id, { status: "running", model: res.model, agentSession: res.stored || stored, paused: undefined, error: undefined, exitCode: null });
      void loadHermesModels(id, bot);
      return null;
    } catch (e) {
      if (procs.get(id) === proc) procs.delete(id);
      return errText(e);
    }
  };

  const input = async (id: string, i: ChatInput) => {
    const proc = procs.get(id);
    const r = rec(id);
    if (!proc || !r) throw new Error(tr("ss.agentNotRunning", { agent: r ? agentDef(r.agent).label : tr("ss.theAgent") }));
    if (proc.kind === "agent") {
      if (proc.hostId === undefined) throw new Error(tr("ss.stillStarting"));
      await host.chatInput(proc.hostId, i);
      return;
    }
    const a = store().actions;
    const bot = proc.bot!;
    const fid = proc.fid;
    if (!fid) throw new Error(tr("ss.stillStarting"));
    if (i.kind === "send") {
      // behind a turn Hermes lost: it waits in Hermes' queue, not read (the chat's note says why)
      const r = await a.folderSend(bot, fid, i.text);
      const key = keys.get(id);
      if (r?.paused && key && i.id) store().dispatch({ type: "send.ok", bot: key, id: i.id, now: Date.now(), paused: true });
    }
    else if (i.kind === "interrupt") await a.folderInterrupt(bot, fid);
    else if (i.kind === "approve") await a.folderApprove(bot, fid, i.request_id, i.choice, i.include);
    else if (i.kind === "clarify") await a.folderClarify(bot, fid, i.request_id, i.answer);
  };

  // ---- steer queue sessions ------------------------------------------------------------------
  //
  // A message sent while an agent chat's turn runs stays in omher (a held row, "Waiting") instead of going to the
  // agent's own queue. When the turn ends the head goes out, one per turn, in order. The rows reuse the bot chat's steer queue (held rows, `queue.take`); the store's own flush, which sends through the Hermes bridge, is kept off agent
  // chats by a standing `steering` mark (HOLD_MARK), so only this code sends them, to the agent.

  /** What each held row sends, by its bubble id. */
  const heldInputs = new Map<string, { id: string; input: Extract<ChatInput, { kind: "send" }>; sent?: () => void }>();
  const HOLD_MARK = "agent-hold";
  const chatOf = (key: string) => store().getState().chats[key];
  /** Held for agent chats only (a Hermes folder chat goes through the bridge as before). */
  const mustHoldHere = (id: string, key: string) => procs.get(id)?.kind === "agent" && (!!chatOf(key)?.turn || !!chatOf(key)?.queue?.length);
  const hold = (id: string, key: string, lid: string, i: Extract<ChatInput, { kind: "send" }>, show: () => void, sent?: () => void) => {
    const st = store();
    if (chatOf(key)?.steering !== HOLD_MARK) st.dispatch({ type: "queue.steering", bot: key, id: HOLD_MARK });
    heldInputs.set(lid, { id, input: i, sent });
    show();
    // the row reads "Waiting", as a message the agent queued does
    dispatchChat(id, { event: "message.queued", id: lid });
  };
  /** The head held message goes out now: the row leaves the queue (moved to the end) before the request, once. */
  const sendHead = async (id: string) => {
    const key = keys.get(id);
    const head = key ? chatOf(key)?.queue?.[0] : undefined;
    if (!key || !head || chatOf(key)?.turn) return;
    const h = heldInputs.get(head);
    heldInputs.delete(head);
    store().dispatch({ type: "queue.take", bot: key, id: head, now: Date.now() });
    dispatchChat(id, { event: "message.taken", id: head });
    // no text kept for it, or the send fails: no turn starts, so no turn.end would ever send the next one
    if (!h) return void setTimeout(() => void sendHead(id), 0);
    h.sent?.();
    try {
      await input(id, h.input);
    } catch (e) {
      store().dispatch({ type: "send.failed", bot: key, id: head, error: errText(e) });
      setTimeout(() => void sendHead(id), 0);
    }
  };
  /** A turn ended. Stop throws away what waited, as the agents themselves do; otherwise the head goes. */
  const afterTurn = (id: string, stopped: boolean) => {
    const key = keys.get(id);
    if (!key || !chatOf(key)?.queue?.length) return;
    if (stopped) {
      for (const lid of [...(chatOf(key)?.queue ?? [])]) {
        heldInputs.delete(lid);
        store().dispatch({ type: "queue.take", bot: key, id: lid, now: Date.now() });
        dispatchChat(id, { event: "message.dropped", id: lid });
      }
      return;
    }
    setTimeout(() => void sendHead(id), 0);
  };
  /** Send chat text: the bubble shows at once; a refusal marks it "Not sent". */
  const send = async (id: string, text: string) => {
    const t = text.trim();
    const key = keys.get(id);
    if (!t || !key) return;
    const st = store();
    const lid = `local-s${++localSeq}`;
    if (mustHoldHere(id, key)) {
      hold(id, key, lid, { kind: "send", text: t, id: lid }, () => st.dispatch({ type: "local.user", bot: key, id: lid, text: t, now: Date.now(), held: true }));
      return;
    }
    st.dispatch({ type: "local.user", bot: key, id: lid, text: t, now: Date.now() });
    // the first message that says something names the session until the agent or the person does
    const r = rec(id);
    if (r && !r.promptTitle) {
      const pt = promptTitle(t);
      if (pt) patchRec(id, { promptTitle: pt });
    }
    try {
      await input(id, { kind: "send", text: t, id: lid });
    } catch (e) {
      st.dispatch(sendFailed(key, lid, e));
    }
  };

  // ---- files --------------------------------------------------------------------------------

  let sentFiles = readSentFiles();
  const saveSentFiles = (next: SentFilesBook) => {
    sentFiles = next;
    try {
      localStorage.setItem(SENT_FILES_KEY, JSON.stringify(next));
    } catch {
      /* no storage */
    }
  };
  const forgetSentFiles = (id: string) => {
    if (!sentFiles[id]) return;
    const next = { ...sentFiles };
    delete next[id];
    saveSentFiles(next);
  };

  /** The bubble's own preview of a file (the composer lets go of its chips' copies when it goes). */
  const preview = (name: string, kind: SentFile["kind"], bytes: Uint8Array) =>
    kind === "file" ? null : URL.createObjectURL(new Blob([bytes as BlobPart], { type: blobType(name) }));

  /** A message with files, ready for the agent: each file saved under the session's own folder (pictures the agent
   *  reads itself listed apart), the text naming the others. Throws on the first file that cannot be saved; then
   *  nothing is sent. */
  const prepare = async (id: string, text: string, files: OutFile[]) => {
    const images: string[] = [];
    const named: string[] = [];
    const saved: SavedFile[] = [];
    const shown: SentFile[] = [];
    for (const f of files) {
      let path: string;
      let bytes: Uint8Array;
      try {
        bytes = bytesOf(await f.read());
        path = await host.saveFile(id, f.name, bytes);
      } catch (e) {
        throw new Error(tr("att.failed", { name: f.name, error: errText(e) }));
      }
      (inlinePicture(f.name, f.size) ? images : named).push(path);
      saved.push({ name: f.name, size: f.size, kind: f.kind, path });
      shown.push({ name: f.name, size: f.size, kind: f.kind, url: preview(f.name, f.kind, bytes) });
    }
    return { input: { kind: "send" as const, text: wireText(text, named), ...(images.length ? { images } : {}) }, saved, shown };
  };

  /** The bubble for a message with files, kept on this computer so it shows them again after a restart. */
  const showWithFiles = (id: string, key: string, text: string, p: Awaited<ReturnType<typeof prepare>>) => {
    const t = text.trim();
    const now = Date.now();
    const lid = `local-s${++localSeq}`;
    store().dispatch({ type: "local.user", bot: key, id: lid, text: t, now, files: p.shown });
    saveSentFiles(putSentFiles(sentFiles, id, String(now), { ts: now / 1000, text: t, files: p.saved }));
    const r = rec(id);
    const pt = t ? promptTitle(t) : "";
    if (r && !r.promptTitle && pt) patchRec(id, { promptTitle: pt });
    return lid;
  };

  /**
   * Send a message with files from a running chat. The files are saved first; if one cannot be, nothing is sent
   * and the error goes back to the composer (its chips stay).
   */
  const sendFiles = async (id: string, text: string, files: OutFile[]) => {
    if (!files.length) return send(id, text);
    const key = keys.get(id);
    if (!key) return;
    if (procs.get(id)?.kind !== "agent") throw new Error(tr("ss.agentNotRunning", { agent: agentDef(rec(id)?.agent ?? "claude").label }));
    const p = await prepare(id, text, files);
    if (mustHoldHere(id, key)) {
      // held with its saved files: they go with it when it goes out
      const lid = `local-s${++localSeq}`;
      hold(
        id,
        key,
        lid,
        { ...p.input, id: lid },
        () => store().dispatch({ type: "local.user", bot: key, id: lid, text: text.trim(), now: Date.now(), files: p.shown, held: true }),
        // kept for a restart only once it went out (as showWithFiles does for a message sent at once)
        () => {
          const now = Date.now();
          saveSentFiles(putSentFiles(sentFiles, id, String(now), { ts: now / 1000, text: text.trim(), files: p.saved }));
        },
      );
      return;
    }
    const lid = showWithFiles(id, key, text, p);
    try {
      await input(id, { ...p.input, id: lid });
    } catch (e) {
      store().dispatch({ type: "send.failed", bot: key, id: lid, error: errText(e) });
    }
  };

  /** Open a restored chat with its sent files back in their bubbles: each sent message's bubble is put down first
   *  with the files (read back from the saved copies), and the restored message with the same text and time takes
   *  them over; one sent with files and no text stays as it is. */
  const openWithFiles = async (id: string, model: string, msgs: Msg[]) => {
    const key = keys.get(id)!;
    const entries = Object.entries(sentFiles[id] ?? {});
    const oldest = msgs.length ? msgs[0].ts : -Infinity;
    for (const [mid, e] of entries) {
      if (e.ts < oldest - 1) continue; // older than what the chat kept
      const shown: SentFile[] = await Promise.all(
        e.files.map(async (f) => {
          if (f.kind === "file") return { name: f.name, size: f.size, kind: f.kind, url: null };
          try {
            return { name: f.name, size: f.size, kind: f.kind, url: preview(f.name, f.kind, await host.readFile(f.path)) };
          } catch {
            return { name: f.name, size: f.size, kind: "file" as const, url: null };
          }
        }),
      );
      if (store().getState().chats[key]?.loaded) return;
      store().dispatch({ type: "local.user", bot: key, id: `local-f${mid}`, text: e.text, now: e.ts * 1000, files: shown });
    }
    openChat(id, model, msgs);
  };

  const registerRoute = (id: string) => {
    const key = keys.get(id)!;
    const r = rec(id);
    setChatRoute(key, {
      // folder first: it tells sessions apart, and a narrow Needs-you row keeps it when the name is cut
      label: r ? `${r.cwd.split(/[\\/]/).filter(Boolean).pop() ?? r.cwd} · ${agentLabel(r.agent, state.agents)}` : tr("ss.session"),
      open: () => store().actions.openSession(id),
      send: (text) => send(id, text),
      interrupt: () => input(id, { kind: "interrupt" }),
      approve: (request_id: string, choice: ApprovalChoice, include?: number[]) => input(id, { kind: "approve", request_id, choice, ...(include ? { include } : {}) }),
      clarify: (request_id: string, answer: string | ClarifyAnswers) => input(id, { kind: "clarify", request_id, answer }),
    });
  };

  // Hermes titles a folder chat on its own (instant title, then its titler): the session takes that name.
  onBridgeEvent((ev) => {
    if (ev.event !== "session.title" || !ev.session || !ev.title.trim()) return;
    for (const [id, p] of procs) if (p.kind === "folder" && p.bot === ev.bot && p.fid === ev.session) patchRec(id, { agentTitle: ev.title.trim() });
  });

  // A Hermes folder chat ends when the bridge says so (its gateway went away).
  onBridgeEvent((ev) => {
    if (ev.event !== "folder.closed" || !ev.session) return;
    for (const [id, p] of procs) {
      if (p.kind === "folder" && p.bot === ev.bot && p.fid === ev.session) {
        procs.delete(id);
        const error = ev.reason || tr("ss.hermesClosed");
        patchRec(id, { status: "exited", exitCode: null, error });
        tellEnd(id, "ended", { code: null, error });
      }
    }
  });

  // A Hermes folder chat re-reads its transcript after the bridge recovers from a replay gap.
  const folderResyncing = new Set<string>();
  const folderResyncAgain = new Set<string>();
  const resyncFolder = async (id: string, proc: ChatProc) => {
    if (folderResyncing.has(id)) {
      folderResyncAgain.add(id);
      return;
    }
    const r = rec(id);
    if (!r || !proc.bot || !r.agentSession || proc.stopping || remoteOnly()) return;
    folderResyncing.add(id);
    const since = Date.now();
    try {
      const res = await store().actions.folderResume(proc.bot, r.cwd, r.agentSession);
      if (procs.get(id) !== proc || proc.stopping) return;
      proc.fid = res.session;
      const old = keys.get(id);
      const key = folderKey(proc.bot, res.session);
      if (old && old !== key) {
        setChatRoute(old, null);
        store().dispatch({ type: "chat.forget", bot: old });
      }
      keys.set(id, key);
      registerRoute(id);
      store().dispatch({
        type: "chat.opened",
        bot: key,
        res: { session_id: key, messages: res.messages ?? [], running: !!res.running, lost: res.lost ?? [], model: res.model, provider: res.provider, reasoning: res.reasoning },
        now: Date.now(),
        since,
      });
    } catch {
      /* the bridge already ended the turn and expired asks if reattach failed */
    } finally {
      folderResyncing.delete(id);
      if (folderResyncAgain.delete(id) && procs.get(id) === proc && !proc.stopping) {
        void resyncFolder(id, proc);
      }
    }
  };
  onBridgeEvent((ev) => {
    if (ev.event !== "chat.resync" || !ev.session) return;
    for (const [id, p] of procs) {
      if (p.kind === "folder" && p.bot === ev.bot && p.fid === ev.session) void resyncFolder(id, p);
    }
  });

  // A Hermes folder chat's turns come over the bridge: an answer the person did not watch arrive marks its row, and
  // the next turn puts it behind.
  onBridgeEvent((ev) => {
    if (!ev.session || (ev.event !== "turn.start" && !(ev.event === "turn.end" && ev.outcome === "done"))) return;
    for (const [id, p] of procs) {
      if (p.kind !== "folder" || p.bot !== ev.bot || p.fid !== ev.session) continue;
      if (ev.event === "turn.end") flag(id, "end");
      else if (state.unseen[id] === "end") seen(id);
    }
  });

  // ---- sessions -----------------------------------------------------------------------------

  /**
   * Open a New session chat: a draft on `agent` (the one picked in the SESSIONS + menu; none = the last agent
   * used, else the first installed) in the last folder used (else home). An open draft is reused rather than
   * stacking a second one, and takes the agent picked. Nothing starts here.
   */
  const draft = (agent?: AgentId): string => {
    const open = state.list.find((r) => r.status === "draft");
    if (open) {
      if (agent) setDraft(open.id, { agent });
      store().actions.openSession(open.id);
      return open.id;
    }
    const id = `s${++seq}`;
    if (agent) picked.set(id, { agent: true });
    const r: SessionRec = {
      id,
      linkId: freshLinkId(),
      agent: agent ?? draftAgent(state.recent, state.agents),
      cwd: draftFolder(state.recent, state.home),
      startedAt: Date.now(),
      status: "draft",
      view: "chat",
    };
    set({ list: [r, ...state.list] });
    store().actions.openSession(id);
    if (state.agents === null || state.home === null) void loadAgents();
    return id;
  };

  /** New session here: a draft with session `id`'s agent and folder (an open draft takes them instead). */
  const draftHere = (id: string): string | null => {
    const r = rec(id);
    if (!r) return null;
    // an agent omher no longer offers: a New session on the usual agent, in the same folder
    if (isGone(r.agent)) {
      const d = draft();
      if (r.cwd) setDraft(d, { cwd: r.cwd });
      return d;
    }
    const d = draft(r.agent);
    if (r.cwd) setDraft(d, { agent: r.agent, cwd: r.cwd });
    return d;
  };

  /**
   * TERMINALS +: start `agent` (or the Shell, `SHELL`) in a terminal in `cwd` (none: the last folder used, else home)
   * at once, and open it. Never a chat: an agent that usually opens as omher's chat is opened as its own terminal.
   * A Shell runs `shell` (an id from the shell's list; none: Settings › Terminal › Default shell, else the login shell).
   */
  const startTerminal = (agent: AgentId, cwd?: string, shell?: string): string | null => {
    const at = cwd || draftFolder(state.recent, state.home);
    if (!at) return null;
    const id = `s${++seq}`;
    const startedAt = Date.now();
    const asTerminal = !isShell(agent) && sessionMode(state.agents, { agent }) !== "terminal";
    const account = isShell(agent) ? undefined : accountFor(accounts(), agent);
    const shellId = isShell(agent) ? shell || readTermSettings().defaultShell || undefined : undefined;
    const r: SessionRec = {
      id,
      linkId: freshLinkId(),
      agent,
      cwd: at,
      startedAt,
      status: "starting",
      view: "terminal",
      ...(asTerminal ? { open: "terminal" as const } : {}),
      ...(account ? { account } : {}),
      ...(shellId ? { shell: shellId } : {}),
      fgAgent: null,
    };
    const recent = pushRecent(state.recent, { agent, cwd: at, at: startedAt });
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
    } catch {
      /* no storage */
    }
    set({ list: [r, ...state.list], recent });
    store().actions.openSession(id);
    return id;
  };

  /**
   * TERMINALS + › On <computer>: a terminal on another computer (rule 68), `on` a Remote machines id or `server`, named
   * `label`. It is listed under the home folder's group; the view mounts it and starts the person's own `ssh` there.
   * Nothing while Settings › Terminal › Remote terminals is off.
   */
  const startRemote = (on: string, label: string, moved?: MovedConv, title?: string, launch?: RemoteLaunch): string | null => {
    const home = state.home;
    if (!isOn(on) || !home || !readTermSettings().remoteTerms) return null;
    const remoteAgent = launch?.agent && isRemoteAgent(launch.agent) ? launch.agent : undefined;
    const rawCwd = launch?.cwd?.trim();
    const remoteCwd = rawCwd && rawCwd !== "~" && validRemoteCwd(rawCwd) ? rawCwd : undefined;
    if (remoteCwd) rememberRemoteFolder(on, remoteCwd);
    const id = `s${++seq}`;
    const r: SessionRec = {
      id,
      linkId: freshLinkId(),
      agent: RTERM,
      open: "terminal",
      cwd: home,
      startedAt: Date.now(),
      status: "starting",
      view: "terminal",
      on,
      onLabel: label.slice(0, 40),
      remote: { state: "connecting" },
      fgAgent: null,
      ...(remoteAgent ? { remoteAgent } : {}),
      ...(remoteCwd ? { remoteCwd } : {}),
      ...(moved ? { moved } : {}),
      ...(title ? { title } : {}),
    };
    set({ list: [r, ...state.list] });
    store().actions.openSession(id);
    return id;
  };

  const PROBE_TTL_MS = 60_000;
  const probeCache = new Map<string, { at: number; data: RemoteProbe }>();
  const probeInflight = new Map<string, Promise<RemoteProbe | null>>();
  /** Non-blocking read-only probe of a remote computer (`on`), cached for 60s. */
  const probeRemote = (on: string, force = false): Promise<RemoteProbe | null> => {
    if (!isOn(on) || !host.rtermProbe || !readTermSettings().remoteTerms) return Promise.resolve(null);
    const cached = !force ? probeCache.get(on) : undefined;
    if (cached && Date.now() - cached.at < PROBE_TTL_MS) return Promise.resolve(cached.data);
    const existing = probeInflight.get(on);
    if (existing) return existing;
    const p = host
      .rtermProbe(on)
      .then((data) => {
        probeCache.set(on, { at: Date.now(), data });
        return data;
      })
      .catch(() => null)
      .finally(() => {
        probeInflight.delete(on);
      });
    probeInflight.set(on, p);
    return p;
  };

  /** A row on another computer's `ssh` ended with `code` after running `ranMs` (rterm.ts `afterRemoteExit`): it is
   *  started again after a wait that grows (no try once the row closed, waits to be undone, was replaced, or the
   *  computer's session ends), or it ends, saying why. */
  const remoteEnded = (id: string, t: Term, code: number | null, ranMs: number, kept = false) => {
    const r = rec(id);
    if (!r) return;
    const computer = r.onLabel || r.on || "";
    // its End session is under way: whatever ended the ssh, it is not started again; nor is an `ssh` kept running across
    // Restart to update (rule 69), whose exit code cannot be known: a dropped connection and a tmux session the person
    // ended look the same, and a try would make a new session in place of an ended one, so the row ends and Restart
    // takes it up again
    const next = remoteEnding.has(id) || (kept && code === null) ? ({ kind: "ended" } as const) : afterRemoteExit(code, ranMs, remoteTries.get(id) ?? 0);
    if (next.kind === "retry") {
      remoteTries.set(id, next.attempt);
      const secs = Math.round(next.waitMs / 1000);
      feed(t.term, `\r\n\x1b[2m[${tr("rterm.dropped", { computer, n: secs })}]\x1b[0m\r\n`);
      patchRec(id, { status: "starting", exitCode: null, error: undefined, remote: { state: "waiting", attempt: next.attempt, retryAt: Date.now() + next.waitMs } });
      const run = t.run;
      clearTimeout(remoteTimer.get(id));
      remoteTimer.set(
        id,
        setTimeout(() => {
          remoteTimer.delete(id);
          if (terms.get(id) !== t || t.run !== run || t.held || remoteEnding.has(id) || !rec(id)) return;
          // the computer's session ends: no try, and the row ends where Restart can take it up again
          if (sessionEnding()) return patchRec(id, { status: "exited", exitCode: null, remote: { state: "stopped" } });
          patchRec(id, { remote: { state: "connecting", attempt: next.attempt } });
          void startTerm(id, t);
        }, next.waitMs),
      );
      return;
    }
    remoteTries.delete(id);
    if (next.kind === "ended") {
      feed(t.term, `\r\n\x1b[2m[${tr(kept && code === null ? "rterm.keptEnded" : "rterm.ended", { computer })}]\x1b[0m\r\n`);
      patchRec(id, { status: "exited", exitCode: code, remote: { state: "ended" } });
      tellEnd(id, "ended", { code });
      return;
    }
    const error = next.kind === "notmux" ? tr("rterm.noTmux", { computer }) : tr("rterm.stopped", { computer });
    feed(t.term, `\r\n\x1b[33m${error}\x1b[0m\r\n`);
    patchRec(id, { status: "failed", exitCode: code, error, remote: { state: next.kind } });
    tellEnd(id, "failed", { error });
  };

  /** End session on <computer> (rule 68), after the person confirmed: the shell ends row `id`'s tmux session there
   *  with one fixed `ssh`, then the row closes. `none`: there was no such session there, so nothing was ended (the row
   *  closes all the same); `why`: it could not, and the row stays. */
  const endRemote = async (id: string): Promise<{ ok: true; none: boolean } | { ok: false; why: string }> => {
    const r = rec(id);
    if (!r || !isRemote(r) || !isLinkId(r.linkId) || !host.rtermEnd) return { ok: false, why: tr("rterm.endNot") };
    // no try waits and none starts while it runs (a start after the kill would make the session again)
    remoteEnding.add(id);
    clearTimeout(remoteTimer.get(id));
    remoteTimer.delete(id);
    let ended: boolean;
    try {
      ended = await host.rtermEnd(r.on!, r.linkId);
    } catch (e) {
      remoteEnding.delete(id);
      // a row that was waiting to reconnect tries again now
      const t = terms.get(id);
      if (t && t.closed && !t.held && rec(id)?.remote?.state === "waiting") void startTerm(id, t);
      return { ok: false, why: errText(e) };
    }
    close(id);
    remoteEnding.delete(id);
    return { ok: true, none: !ended };
  };

  /** The terminal id of row `id` while its program runs, for the shell to tie a move to (rule 70); else null. */
  const runningPty = (id: string): number | null => {
    const t = terms.get(id);
    return t && !t.closed && !t.held && t.hostId !== null && rec(id)?.status === "running" ? t.hostId : null;
  };

  /** Continue on <computer>'s check (rule 70), from the dialog: the shell ties the row's running terminal to its
   *  conversation, reads the conversation's file here and checks computer `on`, read-only. */
  const moveCheck = async (id: string, on: string): Promise<MoveChecked> => {
    const r = rec(id);
    if (!r || !host.moveCheck || !isConvId(r.agentSession)) throw new Error(tr("cmove.not"));
    const pty = runningPty(id);
    if (pty === null) throw new Error(tr("cmove.notRunning"));
    if (terms.get(id)?.adopted) throw new Error(tr("cmove.kept"));
    return host.moveCheck(on, r.agentSession, pty);
  };

  /** Move (rule 70), on the dialog's own button. Refused, with nothing changed, while the row's Claude Code works or
   *  waits for an answer, while another move runs, while omher quits, or for a row not running or kept across an
   *  update. Otherwise the row is moving (`moving`: its line says so, and Restart, Resume and a new conversation are
   *  refused) while the shell ties the move to the row, stops its terminal as Close stops it, waits for the program to
   *  end, and copies the file. Done: the row there opens (or, when it cannot, the row here stays with why) and the row
   *  here closes. A refusal from the shell before it stopped the terminal leaves the row running, nothing changed; one
   *  after leaves it ended with why (and, when the copy may have landed, says to look there before Restart here). Null
   *  when done, else what came of it. */
  const moveTo = async (id: string, on: string, label: string): Promise<MoveOutcome | null> => {
    const early = (key: Key): MoveOutcome => ({ why: tr(key), stopped: false, maybeThere: false });
    const r = rec(id);
    if (!r || !host.moveSend || !isConvId(r.agentSession) || !isOn(on)) return early("cmove.not");
    if (!readTermSettings().moveConv || !readTermSettings().remoteTerms) return early("cmove.off");
    const busy = busyState(agentStateOf(id));
    if (busy) return early(busy === "working" ? "cmove.working" : "cmove.waiting");
    if (moving) return early("cmove.oneAtATime");
    // omher is quitting or restarting to update (rule 36, rule 69): no move starts then; one already copying either
    // finishes there or is cut short, and a copy cut short is removed there (conv_move.rs `copy_script`)
    if (sessionEnding()) return early("cmove.ending");
    const pty = runningPty(id);
    if (pty === null) return early("cmove.notRunning");
    if (terms.get(id)?.adopted) return early("cmove.kept");
    moving = true;
    movingId = id;
    // its program's end while it moves says nothing of its own (startTerm's exit): this decides how the row ends
    patchRec(id, { moving: label });
    try {
      const title = r.title || r.agentTitle || r.promptTitle;
      let sent: MoveSent;
      try {
        sent = await host.moveSend(on, r.agentSession, pty);
      } catch (e) {
        const no = asRefusal(e);
        const why = refusalText(no);
        if (!rec(id)) return { why, stopped: no.stopped, maybeThere: no.maybeThere };
        if (!no.stopped) {
          // refused before the shell stopped it: the row still runs, nothing changed; unless its program ended by
          // itself meanwhile (its end said nothing while it moved): then it is ended, with its Restart
          const ended = !!terms.get(id)?.closed;
          patchRec(id, { moving: undefined, ...(ended ? { status: "exited" as const, exitCode: null } : {}) });
          return { why, stopped: false, maybeThere: false };
        }
        disposeTerm(id);
        patchRec(id, { moving: undefined, status: "exited", exitCode: null, error: tr(no.maybeThere ? "cmove.maybeThereHere" : "cmove.failedHere", { computer: label, why }) });
        tellEnd(id, "ended", { code: null });
        return { why, stopped: true, maybeThere: no.maybeThere };
      }
      // the row there first: when it cannot be made, the row here stays, saying the copy is there
      const there = startRemote(on, label, { conv: r.agentSession, cwd: sent.cwd }, title);
      if (!there) {
        const why = tr("cmove.r.no_row");
        disposeTerm(id);
        if (rec(id)) patchRec(id, { moving: undefined, status: "exited", exitCode: null, error: tr("cmove.maybeThereHere", { computer: label, why }) });
        return { why, stopped: true, maybeThere: true };
      }
      disposeTerm(id);
      close(id);
      return null;
    } finally {
      moving = false;
      movingId = null;
    }
  };

  /** A move runs now (rule 70): one at a time, and its dialog alone is shown. */
  const isMoving = () => moving;

  /** Folder `cwd` was found gone: it leaves the recent folders (the + menu's list and the folder a new terminal
   *  starts in by default), in whatever spelling it was kept. */
  const forgetFolder = (cwd: string) => {
    const recent = dropRecent(state.recent, cwd);
    if (recent.length === state.recent.length) return;
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
    } catch {
      /* no storage */
    }
    set({ recent });
  };

  /** The CLI running in the foreground of session `id`'s terminal (the shell's foreground-process event), or null. */
  const setSessionFg = (id: string, agent: string | null) => {
    const r = rec(id);
    if (!r || (r.fgAgent ?? null) === agent) return;
    // a CLI that left a Shell row's foreground takes its conversation id with it: a restart then gives a plain shell. The
    // CLI a restart's line put back starts with the conversation it was put back with (asked again from now on), only
    // once that line was typed (not a CLI the rc started first); any CLI in front ends what was kept for that line
    const back = r.fgBack?.typed && agent === r.fgBack.cli ? r.fgBack.session : undefined;
    patchRec(id, { fgAgent: agent, fgSession: back, ...(agent && r.fgBack ? { fgBack: undefined } : {}) });
    // another program in front: the work or wait the one before reported went with it (rule 79; a finish or a
    // failure stays)
    endReport(id, endsAtPrompt);
    // the agent that asked left the foreground: its dialog went with it
    if (!agent || !ASK_AGENTS.includes(agent)) clearTermAsk(id);
    clearTimeout(fgIdTimer.get(id));
    fgIdTimer.delete(id);
    const t = terms.get(id);
    if (isShell(r.agent) && isFgCli(agent) && fgHasId(agent) && t && t.hostId !== null && !t.closed) findFgId(id, t, t.run, t.hostId, agent, ID_ASK_FIRST_MS);
  };

  /** Show session `id`'s folder in the file manager; a failure is said under its chat. */
  const revealFolder = async (id: string) => {
    const r = rec(id);
    if (!r?.cwd) return;
    try {
      await host.reveal(r.cwd);
    } catch (e) {
      note(id, errText(e));
    }
  };

  /** Open the person's own system terminal in session `id`'s folder; a failure is said under its chat. */
  const openTerminal = async (id: string) => {
    const r = rec(id);
    if (!r?.cwd) return;
    try {
      await host.openTerminal(r.cwd);
    } catch (e) {
      note(id, errText(e));
    }
  };

  /** Change a draft's agent or folder (refused once it has started). */
  const setDraft = (id: string, p: { agent?: AgentId; cwd?: string }) => {
    const r = rec(id);
    if (!r || r.status !== "draft") return;
    const patch: Partial<SessionRec> = {};
    if (p.agent) patch.agent = p.agent;
    if (p.cwd) patch.cwd = p.cwd;
    picked.set(id, { ...picked.get(id), ...(p.agent ? { agent: true } : {}), ...(p.cwd ? { cwd: true } : {}) });
    patchRec(id, patch);
  };

  /** The native folder dialog for a draft, opening at its folder; cancelling it changes nothing. */
  const chooseFolder = async (id: string): Promise<string | null> => {
    const r = rec(id);
    if (!r || r.status !== "draft") return null;
    const folder = await host.pickFolder(r.cwd || state.home || "");
    if (folder) setDraft(id, { cwd: folder });
    return folder;
  };

  /** Pick how a draft opens, Chat or Terminal (one the agent has; remembered for the agent on this computer). */
  const setOpen = (id: string, way: OpenAs) => {
    const r = rec(id);
    if (!r || r.status !== "draft" || !opensAs(r.agent, state.agents)[way]) return;
    const opens = { ...state.opens, [r.agent]: way };
    try {
      localStorage.setItem(OPEN_KEY, JSON.stringify(opens));
    } catch {
      /* no storage */
    }
    set({ opens });
  };

  /**
   * Start a draft: its agent in its folder, `first` as the agent's first prompt (a chat agent; the bubble shows at
   * once). A draft opened as a terminal (the agent's own, or the person's pick) starts the program in the folder and
   * is sent nothing. From here the agent, folder and way of opening are fixed.
   */
  const start = async (id: string, first?: string, startedAs?: string, files: OutFile[] = []): Promise<boolean> => {
    const r0 = rec(id);
    if (!r0 || r0.status !== "draft" || !r0.cwd) return false;
    await ready();
    const r = rec(id);
    if (!r || r.status !== "draft") return false; // closed or started meanwhile
    const open = draftOpen(r.agent, state.agents, state.opens);
    const mode = sessionMode(state.agents, { agent: r.agent, open });
    const text = first?.trim() ?? "";
    // the first message's files are saved before anything starts: one that cannot be leaves the draft as it was
    // (its chips stay)
    let withFiles: Awaited<ReturnType<typeof prepare>> | null = null;
    if (files.length && mode === "chat") {
      try {
        withFiles = await prepare(id, text, files);
      } catch (e) {
        void host.removeFiles(id).catch(() => undefined);
        throw e;
      }
      if (rec(id)?.status !== "draft") return false; // closed meanwhile
    }
    picked.delete(id);
    const app = store().getState();
    const startedAt = Date.now();
    // the account it runs as is the one picked for new sessions now (recorded so a restart continues as it)
    const account = accountFor(accounts(), r.agent);
    const recent = pushRecent(state.recent, { agent: r.agent, cwd: r.cwd, at: startedAt });
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
    } catch {
      /* no storage */
    }
    set({ recent });
    patchRec(id, {
      startedAt,
      status: "starting",
      view: mode === "terminal" ? "terminal" : "chat",
      // only a way the agent does not open by itself is kept on the session
      ...(open === "terminal" && sessionMode(state.agents, { agent: r.agent }) !== "terminal" ? { open } : {}),
      ...(account ? { account } : {}),
      ...(startedAs ? { startedAs } : {}),
      // oh-my-hermes runs on the bot you were looking at (else the first bot)
      // a folder chat runs on this computer: a bot on another one (`<peer>:<name>`) is never its engine
      ...(mode === "hermes" ? { bot: localBot(app.selectedBot, app.bots) } : {}),
    });
    // the message is sent: the draft view goes before its composer clears its own unsent text, so clear it here
    // (a terminal starts without the text and files the draft held)
    if (text || files.length || mode === "terminal") setUnsent(`agent:${id}`, "");
    // the first message names the session (as a later one would in send) until the agent or the person does
    const pt = text ? promptTitle(text) : "";
    if (pt) patchRec(id, { promptTitle: pt });
    if (mode === "chat") {
      keys.set(id, `agent:${id}`);
      registerRoute(id);
      openChat(id);
      if (!text && !withFiles) {
        await startAgentChat(id);
        return true;
      }
      // the first prompt shows at once (with its files) and goes to the agent as soon as it runs
      const st = store();
      const key = keys.get(id)!;
      const lid = withFiles ? showWithFiles(id, key, text, withFiles) : `local-s${++localSeq}`;
      if (!withFiles) st.dispatch({ type: "local.user", bot: key, id: lid, text, now: Date.now() });
      await startAgentChat(id);
      try {
        await input(id, withFiles ? { ...withFiles.input, id: lid } : { kind: "send", text, id: lid });
      } catch (e) {
        st.dispatch({ type: "send.failed", bot: key, id: lid, error: errText(e) });
      }
    } else if (mode === "hermes") {
      await startFolderChat(id);
      if (text && rec(id)?.status === "running") await send(id, text);
    }
    return true;
  };

  /** The app theme in force, as the terminal views last reported it. */
  let look: "dark" | "light" = "dark";

  /** How many times session `id`'s terminal was started again (Restart): the view keys its terminal on it. */
  const termRuns = new Map<string, number>();
  /** What stops following each session's foreground CLI (its pty's `session-fg` events). */
  const fgOff = new Map<string, () => void>();

  /** TERMINALS Claude Code, Codex and Antigravity sessions: the next ask for the live conversation id. A running
   *  Claude Code writes its own running-session record, Codex holds its own rollout open once its first prompt is
   *  answered, and Antigravity holds its presence lock (or conversation file) open, so while the row's CLI runs the
   *  shell is asked which conversation the CLI in that terminal's foreground holds (rule 11, rule 50: only the pty id
   *  goes out, only a UUID comes back), 5 s after it started and every 15 s after for as long as it runs. The latest
   *  UUID is kept as the row's `agentSession` so a restart continues it (`claude --resume <id>`, `codex resume <id>`,
   *  `agy --conversation <id>`) even after `/resume`, `/clear`, or `/new`, while a `null` answer never clears an id
   *  already kept. A row only ever hears of its own process, so another row's conversation can never come to it, even
   *  in the same folder. A CLI that ends stops the asking and hands its id to no row (its row goes on as its shell and
   *  is not resumed); one that never learned an id comes back paused. */
  const termIdTimer = new Map<string, ReturnType<typeof setTimeout>>();
  /** Agents whose CLI here refused the `--session-id` omher gave it (startTerm): their new terminals get none. */
  const noIdAgents = new Set<AgentId>();
  const askOf = (agent: Tracked) => (agent === "claude" ? host.claudeConversation : agent === "codex" ? host.codexConversation : host.agyConversation);
  const findTermId = (id: string, t: Term, run: number, pty: number, wait: number) => {
    const agent = rec(id)?.agent;
    if (!agent || !tracksId(agent) || !askOf(agent)) return;
    clearTimeout(termIdTimer.get(id));
    termIdTimer.set(
      id,
      setTimeout(async () => {
        termIdTimer.delete(id);
        const live = () => terms.get(id) === t && t.run === run && !t.closed && t.hostId === pty && rec(id)?.agent === agent;
        if (!live()) return;
        const got = await askOf(agent)!.call(host, pty).catch(() => null);
        if (!live() || termIdTimer.has(id)) return;
        if (isUuid(got)) {
          const next = got.toLowerCase();
          const prev = rec(id)?.agentSession;
          if (next !== prev) {
            if (prev) {
              patchRec(id, { agentSession: next, title: undefined, agentTitle: undefined, promptTitle: undefined, used: undefined });
            } else {
              patchRec(id, { agentSession: next });
            }
            onAgentSession(id);
          }
        }
        findTermId(id, t, run, pty, ID_ASK_EVERY_MS);
      }, wait),
    );
  };

  /** TERMINALS Shell rows with Claude Code, Codex or Antigravity in front: the next ask. As for a dedicated row
   *  (findTermId), the shell is asked 5 s after that CLI came to the front and every 15 s after, for as long as it
   *  stays there, which conversation it runs (rule 11, rule 50: only the pty id goes out, only a UUID comes back):
   *  Claude Code's from its own record of its running process (`claudeConversation`), Codex's from the rollout it holds
   *  open (`codexConversation`), Antigravity's from the presence lock or conversation file it holds open
   *  (`agyConversation`). The latest answer is kept as the row's `fgSession`, so a restart types the line that
   *  continues it (fgResume.ts); the asking goes on after the first answer because a CLI can change its conversation
   *  without leaving the front (`/resume`, `/clear`, `/new`). A CLI that leaves the front stops it and takes the id with
   *  it. */
  const fgIdTimer = new Map<string, ReturnType<typeof setTimeout>>();
  const findFgId = (id: string, t: Term, run: number, pty: number, cli: Tracked, wait: number) => {
    if (!askOf(cli)) return;
    clearTimeout(fgIdTimer.get(id));
    fgIdTimer.set(
      id,
      setTimeout(async () => {
        fgIdTimer.delete(id);
        const live = () => {
          const r = rec(id);
          return terms.get(id) === t && t.run === run && !t.closed && t.hostId === pty && !!r && isShell(r.agent) && r.fgAgent === cli;
        };
        if (!live()) return;
        const got = await askOf(cli)!.call(host, pty).catch(() => null);
        // gone, or another CLI came to the front meanwhile (its own ask runs)
        if (!live() || fgIdTimer.has(id)) return;
        if (isUuid(got) && got.toLowerCase() !== rec(id)?.fgSession) patchRec(id, { fgSession: got.toLowerCase() });
        findFgId(id, t, run, pty, cli, ID_ASK_EVERY_MS);
      }, wait),
    );
  };

  /** Whether the file of TERMINALS session `r`'s own conversation is where its CLI looks for it (rule 30, names
   *  only, in the home of the account it runs with); `unknown` when that could not be told. */
  const convState = async (r: SessionRec): Promise<ConvState> => {
    const agent = r.agent === "claude" || r.agent === "codex" ? r.agent : null;
    if (!host.conversationState || !r.agentSession || !agent) return "unknown";
    return host.conversationState(agent as "claude" | "codex", r.agentSession, accountOf(r)).catch(() => "unknown" as const);
  };

  /**
   * Start session `id`'s program in its terminal `t`. A Shell row runs the person's login shell; a CLI row runs its
   * CLI and, when that ends, goes on as the login shell in the same terminal (same scrollback, size and folder), so
   * the next CLI the person starts there is followed like any other (`session-fg`). When the shell of a TERMINALS row
   * ends the row closes, as its x does; a shell that ends with an error before the person typed anything (it could
   * not start properly) stays, with what it printed.
   */
  const startTerm = async (id: string, t: Term) => {
    const r = rec(id);
    if (!r || terms.get(id) !== t) return; // the reset may have finished after close or restart
    const run = ++t.run;
    const shell = isShell(r.agent);
    // a row on another computer (rule 68): the person's own `ssh` there, through the agent pty host
    const remote = isRemote(r);
    // the terminal view of a chat session does not decide the session's status; the chat does
    const ofChat = sessionMode(state.agents, r) !== "terminal";
    // its program kept running across Restart to update (rule 69): attached through the agent pty host, nothing started,
    // continued or typed for it
    const kept = !ofChat && keptBack.delete(id) && isKept(r.linkId) && !!host.keptAttach;
    const io: TermIo = shell && !kept ? getShellHost() : host;
    t.io = io;
    t.adopted = kept;
    t.hostId = null;
    t.inputTarget = undefined;
    t.closed = false;
    t.keyed = false;
    t.heard = false;
    t.keyedHeard = false;
    t.told = null;
    // oh-my-hermes on a server (rule 47): this computer's `omh` (a Hermes Python launcher) is not started, not after a
    // restart and not on sight; the row stays paused with why, as a folder chat does (the shell refuses it too)
    if (!shell && !ofChat && !kept && r.agent === "omh") {
      await modeKnown();
      if (t.run !== run) return;
      if (remoteOnly()) {
        termAgain.delete(id);
        t.closed = true;
        patchRec(id, { status: "exited", exitCode: null, paused: true, error: tr("remote.noLocalHermes") });
        return;
      }
    }
    // a row on another computer is not started, and stays paused saying why, with Settings › Terminal's switch off, for
    // a mode it does not run in, or for a computer gone from Remote machines; nor while its End session runs
    // (a row whose `ssh` kept running across an update, rule 69, is attached below, not started)
    if (remote && !kept) {
      const pause = (error: string) => {
        termAgain.delete(id);
        t.closed = true;
        patchRec(id, { status: "exited", exitCode: null, paused: true, error, remote: { state: "refused" } });
      };
      if (remoteEnding.has(id)) {
        t.closed = true;
        return;
      }
      if (!readTermSettings().remoteTerms) return pause(tr("rterm.off"));
      await modeKnown();
      if (t.run !== run) return;
      const server = r.on === SERVER;
      if (server !== remoteOnly()) return pause(tr(server ? "rterm.notServer" : "rterm.onServer"));
      if (!server) {
        const peers = await getPeersHost()
          .list()
          .catch(() => null);
        if (t.run !== run) return;
        if (peers && !peers.some((p) => p.id === r.on)) return pause(tr("rterm.gone", { computer: r.onLabel || r.on || "" }));
      }
    }
    // a TERMINALS Claude Code or Codex session that has its own conversation continues it: put back after a restart
    // (by itself, once) and on Restart; Claude Code's terminal view of a chat continues the chat's conversation
    if (!ofChat) termAgain.delete(id);
    // its own conversation continues (an id omher gave it or learned), or a new one starts, under an id omher makes for
    // the agents it gives one (termConv.ts)
    const plan = ofChat || kept ? { again: false } : termStart(r, newConversationId);
    const again = plan.again;
    // a TERMINALS oh-my-hermes terminal is told its row's link (OMHER_TERMINAL_LINK): `omh` reopens by itself the
    // session it dropped in this terminal (after omher restarted, or on Restart); a Shell row's shell is told it too, so
    // an `omh` the person types there does the same, and no other program is told it
    const link = !ofChat && (r.agent === "omh" || shell) && isLinkId(r.linkId) ? r.linkId : undefined;
    // (Claude Code's terminal view of a chat continues the chat's conversation); a new id is kept once its CLI started
    let resume = ofChat ? (r.agentSession && r.agent === "claude" ? r.agentSession : undefined) : plan.resume;
    let sessionId = plan.sessionId;
    // a CLI that refused `--session-id` (a version from before it) starts without one, and keeps no id
    if (!again && sessionId && r.agent !== "claude" && (t.noIdOnce || noIdAgents.has(r.agent))) sessionId = undefined;
    t.noIdOnce = false;
    // a new conversation under an id omher made for a CLI other than Claude Code: one that ends at once with an error,
    // before a key, did not take the flag (termEnd would hand the row to the shell and the CLI would never run here)
    const newId = !again && !!sessionId && r.agent !== "claude";
    // its conversation's file is looked for first (not after Claude Code refused that id as a new one). Absent: a
    // Claude Code conversation nobody used (no key pressed in it, no title of its own) was never written (Claude Code
    // writes it on the first message), so it starts again under the same id; a used one was deleted, and Codex has
    // nothing to continue: neither is started to refuse it
    const forced = !!t.resumeOnce;
    t.resumeOnce = false;
    let gone = false;
    if (again && !forced && (await convState(r)) === "absent") {
      if (t.run !== run) return;
      const used = !!(rec(id)?.used || rec(id)?.agentTitle);
      if (r.agent === "claude" && !used) {
        resume = undefined;
        sessionId = r.agentSession;
      } else gone = true;
    }
    if (t.run !== run) return;
    // what this terminal showed before omher restarted comes first, dimmed, under a divider (once)
    const hadHist = !ofChat && histBack.delete(id);
    if (hadHist) {
      const back = await restoredText(host, id);
      if (t.run !== run) return;
      // it stays selectable with a plain drag, whatever the new program does with the mouse (engine-restored.ts)
      if (back) feed(t.term, back, () => markRestored(t.term));
    }
    if (!ofChat && !histOf.has(id)) {
      const h = trackHistory(host, id, () => (terms.get(id) === t && !isParked(t.raw) ? t.term : null));
      const flush = () => h.flush();
      t.el.addEventListener(PARKING_EVENT, flush);
      histOf.set(id, { ...h, stop: () => (t.el.removeEventListener(PARKING_EVENT, flush), h.stop()) });
    }
    if (gone) {
      // ended as a CLI that could not continue it ends (termEnd), keeping its conversation for Restart
      t.closed = true;
      feed(t.term, `\x1b[2m[${tr("ss.convGone", { agent: agentDef(r.agent).label })}]\x1b[0m\r\n`);
      patchRec(id, { status: "exited", exitCode: null, resumeFailed: true });
      tellEnd(id, "ended", { code: null });
      return;
    }
    // put back after a restart with Claude Code, Codex or oh-my-hermes in front: the fresh shell types the line that
    // brings it back (typeRestore) once it is ready: its output stopped for RESTORE_QUIET_MS after it began, or for
    // PROMPT_SETTLE_MS after a prompt mark (OSC 133 `A`) with nothing printed since
    t.restore = shell && !kept ? fgBack.get(id) : undefined;
    if (!shell || kept) fgBack.delete(id);
    if (!kept) keptFallback.delete(id);
    let quiet: ReturnType<typeof setTimeout> | null = null;
    // once typeRestore runs, no later output or prompt mark starts the wait again (its await can see more output)
    let typing = false;
    const readyIn = (ms: number) => {
      if (typing) return;
      if (quiet !== null) clearTimeout(quiet);
      quiet = setTimeout(whenReady, ms);
    };
    const whenReady = () => {
      quiet = null;
      // its pty id comes with the start's answer, which can follow its first output
      if (t.restore && t.run === run && t.hostId === null && !t.closed) return readyIn(RESTORE_QUIET_MS);
      stopPrompt?.();
      typing = true;
      void typeRestore(id, t, run);
    };
    let stopPrompt = t.restore ? onPrompt(t.el, () => readyIn(PROMPT_SETTLE_MS)) : null;
    const { cols, rows } = t.term;
    let marked = 0;
    let beat = 0;
    // this program's pty id once known, and what was drawn of its output before that
    let pty: number | null = null;
    let owed = 0;
    // the TERMINALS card's second line: the last line on its screen with text, read a moment after output stops
    // flowing in (once per OUT_MARK_MS at most), from the terminal itself
    let lineTimer: ReturnType<typeof setTimeout> | null = null;
    const readLine = () => {
      lineTimer = null;
      if (t.run !== run) return;
      // Read from the bottom only as far as the card needs, including on hidden, streaming terminals.
      const line = lastPrintedLine(screenRows(t.term)) || undefined;
      // its own small store: a line change re-renders that one row, never the sessions list
      if (rec(id)) termActs.patch(id, { lastLine: line });
    };
    // parked before that read came (only an e2e's short thresholds allow it: a real park waits for a minute of
    // quiet): the line is read now, from the xterm being parked, so the read does not make it again
    const lineBeforePark = () => {
      if (t.run !== run) return t.el.removeEventListener(PARKING_EVENT, lineBeforePark);
      if (lineTimer === null) return;
      clearTimeout(lineTimer);
      readLine();
    };
    t.el.addEventListener(PARKING_EVENT, lineBeforePark);
    // a Claude Code or Codex in front stopped on its permission dialog or a choice menu: read off the screen after
    // output (at most once per ASK_READ_MS), and once more ASK_CONFIRM_MS later while a dialog waits to be confirmed;
    // nothing runs while the row is quiet
    const askSeen = createAskDebounce();
    let askTimer: ReturnType<typeof setTimeout> | null = null;
    const readAsk = () => {
      askTimer = null;
      if (terms.get(id) !== t || t.run !== run || t.closed) return;
      const r = rec(id);
      const agent = r ? termMarkAgent(r) : null;
      const rows = agent && ASK_AGENTS.includes(agent) ? dialogRows(t.term) : null;
      const seen = askSeen.read(rows && screenAsk(rows, agent), Date.now());
      if (seen.confirmIn !== undefined) askTimer = setTimeout(readAsk, seen.confirmIn);
      // only the screen's own ask leaves here: one the CLI's words told of (agentState.ts) leaves with them
      if (!seen.live || !r || !rows) return clearTermAsk(id, "screen");
      // Only a confirmed dialog needs its full context and the cursor for the answer card.
      const lines = Array.from({ length: rows.length }, (_, y) => rows.at(y));
      const name = `${r.cwd.split(/[\\/]/).filter(Boolean).pop() ?? r.cwd} · ${agentLabel(agent!, state.agents)}`;
      const m = screenMenu(lines, agent);
      if (setTermAsk(id, { agent: agent!, kind: seen.live.kind, title: seen.live.title, options: seen.live.options, name, context: m ? aboutOf(seen.live.kind, m, agent) : undefined, menu: m && askMenu(seen.live.kind, m) })) {
        const a = termAsks().find((x) => x.session === id);
        if (a) notifyTermAsk(a);
      }
    };
    const askOnOutput = () => {
      if (askTimer === null) askTimer = setTimeout(readAsk, ASK_READ_MS);
    };
    // parked before that read came: read it now, from the xterm being parked
    const askBeforePark = () => {
      if (t.run !== run) return t.el.removeEventListener(PARKING_EVENT, askBeforePark);
      if (askTimer === null) return;
      clearTimeout(askTimer);
      readAsk();
    };
    t.el.addEventListener(PARKING_EVENT, askBeforePark);
    // a CLI started with the row's conversation id: whether it set up its screen before the person pressed a key in
    // it, and the last of what it printed (a refusal), read when it ends (termEnd)
    let drew = false;
    let drawn = 0;
    let said = "";
    const sayText = new TextDecoder();
    const onData = (d: Uint8Array | string) => {
      if (t.run !== run) return;
      // every message is acknowledged once the terminal has taken it, in order: the shell reads the program
      // no further ahead of the page than its credit allows (to this program only: a replaced one is gone)
      const bytes = typeof d === "string" ? utf8.encode(d).length : d.byteLength;
      t.heard = true;
      // a row on another computer: its `ssh` printed, so it is through (a refusal prints and ends within moments)
      if (remote && rec(id)?.remote?.state !== "connected") patchRec(id, { remote: { state: "connected" } });
      if (t.restore && t.run === run) readyIn(RESTORE_QUIET_MS);
      if (again) {
        // only the end of a large message can be the end of the output
        const text = typeof d === "string" ? d.slice(-SAID_MAX) : sayText.decode(d.byteLength > SAID_MAX ? d.subarray(d.byteLength - SAID_MAX) : d, { stream: true });
        if (!drew && !t.keyedHeard) {
          drawn += bytes;
          drew = drawn > UI_BYTES || setsUpScreen(said.slice(-16) + text); // a sequence split between two messages
        }
        said = (said + text).slice(-SAID_MAX);
      }
      feed(t.term, d, () => {
        if (t.run !== run) return;
        if (pty === null) owed += bytes;
        else io.ack(pty, bytes);
      });
      histOf.get(id)?.touch();
      // the TERMINALS row's age: when output last flowed (throttled); and whether it works (the row's spinner, keep
      // awake): a beat when this output draws something (workSignal.ts), looked at once per BEAT_GAP_MS at most, with
      // the busy streak's start (the split card's elapsed time) kept while it works. One patch for both, and a beat
      // that leaves it working (or not) as it was wakes no reader: they look again by their own clock (useTermFace),
      // and a row would otherwise render per beat.
      const now = Date.now();
      if (!ofChat && (now - marked >= OUT_MARK_MS || now - beat >= BEAT_GAP_MS)) {
        const prev = termActs.get(id);
        const p: TermAct = {};
        if (now - marked >= OUT_MARK_MS) {
          marked = now;
          p.lastOut = now;
        }
        const bytes = now - beat >= BEAT_GAP_MS ? (typeof d === "string" ? utf8.encode(d) : d) : null;
        let same = true;
        if (bytes && drawsText(bytes)) {
          beat = now;
          p.beats = addBeat(prev.beats, now, printsLines(bytes));
          const next = { ...prev, beats: p.beats };
          const works = flowingShown(next, now);
          if (works) p.busySince = nextBusySince(prev, now);
          same = works === flowingShown(prev, now) && flowing(next, now) === flowing(prev, now);
        }
        if (p.lastOut !== undefined || p.beats) termActs.patch(id, p, p.lastOut === undefined && same);
      }
      if (!ofChat && lineTimer === null) lineTimer = setTimeout(readLine, OUT_MARK_MS);
      if (!ofChat) askOnOutput();
    };
    // when this program was asked for: a CLI continuing its conversation that ends soon after could not continue it
    const began = Date.now();
    termActs.patch(id, { runAt: began }, true);
    let progName: string | undefined;
    try {
      const onExit = (code: number | null) => {
        // a program omher stopped (the row closed, Restart) or one already replaced says nothing more
        if (terms.get(id) !== t || t.run !== run || t.closed) return;
        t.closed = true;
        // The shell exited on its own. Release its host entry too, even if the row is
        // waiting for Undo. Exits before start resolves are handled by the late-start guard.
        if (shell && pty !== null) void io.close(pty).catch(() => undefined);
        if (quiet !== null) clearTimeout(quiet);
        stopPrompt?.();
        t.restore = undefined;
        termActs.patch(id, { progress: undefined, busySince: undefined, fgOther: undefined, fgUnsure: undefined });
        // its program's own report goes with it (rule 79): the ended row shows its exit
        setReport(id, null, false);
        if (lineTimer !== null) clearTimeout(lineTimer);
        lineTimer = null;
        if (askTimer !== null) clearTimeout(askTimer);
        askTimer = null;
        clearTermAsk(id);
        clearTimeout(termIdTimer.get(id));
        termIdTimer.delete(id);
        clearTimeout(fgIdTimer.get(id));
        fgIdTimer.delete(id);
        fgOff.get(id)?.();
        fgOff.delete(id);
        if (rec(id)?.fgAgent) setSessionFg(id, null);
        // the shell stopped it to move its conversation (rule 70): moveTo says how the row ends
        if (rec(id)?.moving) return;
        // its row was closed and waits to be undone: with the program gone there is nothing to undo
        if (t.held) {
          grace.finish(id);
          return;
        }
        // a row on another computer: tried again with a growing wait, or ended with why (rule 68)
        if (remote) return remoteEnded(id, t, code, Date.now() - began, kept);
        const label = agentDef(r.agent).label;
        // the look missed a conversation Claude Code has (it refused the id as a new one): continue it, once
        if (again && sessionId && !t.keyedHeard && idInUse(said, sessionId)) {
          t.resumeOnce = true;
          patchRec(id, { status: "starting", exitCode: null });
          void startTerm(id, t);
          return;
        }
        // a CLI that refused the `--session-id` omher gave it: started once more without one, as before omher gave ids;
        // its row then keeps no id, so it comes back paused after a restart, and the next ones of that agent get none
        if (newId && code !== 0 && !t.keyedHeard && Date.now() - began < NO_ID_FAILS_MS && !noIdAgents.has(r.agent)) {
          noIdAgents.add(r.agent);
          t.noIdOnce = true;
          feed(t.term, `\r\n\x1b[2m[${tr("ss.noSessionId", { agent: label })}]\x1b[0m\r\n`);
          patchRec(id, { agentSession: undefined, status: "starting", exitCode: null });
          void startTerm(id, t);
          return;
        }
        // a CLI that could not continue its conversation keeps it, ended, for Restart (termEnd)
        const end = termEnd({ ofChat, shell, keyed: shell ? t.keyed : t.keyedHeard, code, resumed: again, drew, refused: again && !!r.agentSession && refusedResume(said, r.agentSession), ms: Date.now() - began });
        if (end === "shell") {
          // the CLI ended: the same terminal goes on as the person's login shell in that folder
          feed(t.term, `\r\n\x1b[2m${code ? tr("ss.backToShellExit", { agent: label, code }) : tr("ss.backToShell", { agent: label })}\x1b[0m\r\n`);
          patchRec(id, { agent: SHELL, open: undefined, account: undefined, agentSession: undefined, agentTitle: undefined, used: undefined, startedAs: undefined, fgAgent: null, status: "starting", exitCode: null, error: undefined });
          void startTerm(id, t);
          return;
        }
        if (end === "close") {
          // exit, Ctrl+D: the row goes, as closing it with its x does (nothing runs, so no undo window)
          close(id);
          return;
        }
        if (!ofChat) {
          patchRec(id, { status: "exited", exitCode: code, ...(again ? { resumeFailed: true } : {}) });
          tellEnd(id, "ended", { code });
        }
        feed(t.term, `\r\n\x1b[2m[${code ? tr("ss.termEndedExit", { agent: label, code }) : tr("ss.termEnded", { agent: label })}]\x1b[0m\r\n`);
      };
      // a Shell row is the person's login shell (the bottom panel's `shell_start`: only a folder and a size go out)
      // this computer's name first, so the program's first OSC 7 already counts as local
      await learnThisHost();
      if (t.run !== run) return;
      let hostId: number;
      // the size a kept program's terminal had: told again below, so it redraws in this one
      let keptSize: { cols: number; rows: number } | null = null;
      if (kept) {
        dropKept(r.linkId);
        const fallback = keptFallback.get(id);
        keptFallback.delete(id);
        let got: Awaited<ReturnType<NonNullable<SessionHost["keptAttach"]>>>;
        try {
          got = await host.keptAttach!(r.linkId!, remote, onData, onExit);
        } catch {
          // the shell holds no program for it any more (this page was reloaded after the attach, its 60 s passed):
          // the row comes back as it would have without the keeper, never as failed
          if (t.run !== run) return;
          if (fallback?.start) {
            if (fallback.line && shell) fgBack.set(id, fallback.line);
            void startTerm(id, t);
          } else {
            t.closed = true;
            patchRec(id, { status: "exited", exitCode: null, paused: true });
          }
          return;
        }
        hostId = got.id;
        keptSize = { cols: got.cols, rows: got.rows };
        // this run is the kept program's, begun before the restart: a Claude Code hook record counts from its start
        // (rule 66), so one of an earlier run of the row is still not believed; unknown, it counts from now
        if (typeof got.started === "number" && got.started > 0 && got.started <= Date.now() && t.run === run) termActs.patch(id, { runAt: got.started }, true);
      } else if (shell) {
        // Program Resume (Settings › Terminal, on by default): a Shell row's shell may let its program ask to be started
        // again; a paused row whose program asked brings it back on Resume, once (the shell takes the record out first)
        progName = progBack.get(id);
        progBack.delete(id);
        const prog = link && readTermSettings().programResume ? progName !== undefined : undefined;
        const got = await getShellHost().start(r.cwd || null, cols, rows, onData, onExit, rec(id)?.shell, link, prog);
        fgBack.delete(id);
        hostId = got.id;
        // the folder it was asked to start in is gone (the host starts it in home, `shell_cwd`): never type a restore
        // line into a shell that is not in the row's folder; list the row under the folder it runs in and say so
        const at = ranElsewhere(r.cwd, got.cwd);
        if (at && t.run === run) {
          if (quiet !== null) {
            clearTimeout(quiet);
            quiet = null;
          }
          stopPrompt?.();
          stopPrompt = null;
          if (t.restore !== undefined) dropRestore(id, t);
        }
        // the line the shell made (omher's own program and a one-use file: never the command) is typed once the shell
        // is at its first prompt, as a CLI put back after a restart is (typeRestore)
        if (!at && got.resumeLine && t.run === run && !t.restore) {
          t.restore = got.resumeLine;
          stopPrompt = onPrompt(t.el, () => readyIn(PROMPT_SETTLE_MS));
          readyIn(RESTORE_QUIET_MS);
        }
        if (got.missing && t.run === run) {
          // the shell it was made with is gone from this computer: the default one runs, and the row says so once
          feed(t.term, `\x1b[33m${tr("term.shellMissing", { shell: got.missing })}\x1b[0m\r\n`);
          patchRec(id, { shell: undefined });
        }
        if (t.run === run && rec(id)) {
          if (at) {
            feed(t.term, `\x1b[33m${tr("term.folderGoneRan", { folder: r.cwd, at })}\x1b[0m\r\n`);
            patchRec(id, { cwd: at });
          }
          if (r.cwd) setFolderGone(r.cwd, !!at);
          if (at) forgetFolder(r.cwd);
          // a collapsed group would hide its notice
          if (at) openFolderGroup(r.cwd);
        }
      } else if (remote) {
        // only where it runs, its link id, optional allow-listed agent/folder and a size go to the shell (rule 68)
        if (!host.rtermStart || !isLinkId(r.linkId)) throw new Error(tr("rterm.endNot"));
        const launch = r.remoteAgent || r.remoteCwd ? { ...(r.remoteAgent ? { agent: r.remoteAgent } : {}), ...(r.remoteCwd ? { cwd: r.remoteCwd } : {}) } : undefined;
        hostId = await host.rtermStart(r.on!, r.linkId, cols, rows, onData, onExit, r.moved, launch);
      } else hostId = await host.start(r.agent, r.cwd, cols, rows, onData, onExit, resume, accountOf(r), sessionId, link, r.agent === "claude" && readTermSettings().claudeHooks);
      if (t.run !== run) {
        // replaced while starting
        void io.close(hostId).catch(() => undefined);
        return;
      }
      t.hostId = hostId;
      t.inputTarget = { pty: hostId, run, runKey: {}, revision: 0 };
      pty = hostId;
      // the TERMINALS row's mark follows the CLI the shell sees in the foreground (`session-fg`); the shell watches no
      // foreground of a row on another computer
      fgOff.get(id)?.();
      if (!remote)
        fgOff.set(id, onSessionFg(hostId, (agent, other, unsure) => {
          setSessionFg(id, agent);
          // a command its shell runs (the update prompt names it); only that one is, not what it is; and whether the
          // shell could not tell (a bot's prompt waits then, termDeliver.ts)
          if (rec(id)) termActs.patch(id, { fgOther: other || undefined, fgUnsure: (other && unsure) || undefined });
        }));
      if (t.closed) {
        // closed while starting
        void io.close(hostId);
        return;
      }
      if (sessionId) patchRec(id, { agentSession: sessionId });
      if (owed) io.ack(hostId, owed);
      owed = 0;
      // the program started at this size; one that changed while it started is sent now
      t.told = keptSize ?? { cols, rows };
      // nothing was drawn by the program yet: no screen of its to redraw; a kept one's screen was drawn in the terminal
      // omher had before, so it is told its size again (one off and back when it is the same) and redraws here
      t.reflowed = !!keptSize;
      // at once, a size waiting to settle included (a fit while the start was on its way): a program that draws its
      // first screen quickly draws it at the right size; only a resize drag still in progress holds it to its end
      if (!(t.size.pending() && resizeHold.held())) {
        t.size.cancel();
        tellSize(t);
      }
      if (!ofChat) patchRec(id, { status: "running", ...(remote && rec(id)?.remote?.state !== "connected" ? { remote: { state: "connecting" as const } } : {}) });
      if (!ofChat && tracksId(r.agent)) findTermId(id, t, run, hostId, ID_ASK_FIRST_MS);
    } catch (e) {
      if (t.run !== run) return;
      if (quiet !== null) {
        clearTimeout(quiet);
        quiet = null;
      }
      stopPrompt?.();
      stopPrompt = null;
      t.restore = undefined;
      // The folder lives on an external/network drive that is not mounted yet: pause the row while keeping its
      // original folder, foreground CLI restore state (`fgBack`), conversation id, history, and Program Resume notice
      // intact so quitting saves the original folder and pressing Resume after the drive mounts continues there.
      if (!ofChat && /^drive not mounted: /.test(errText(e))) {
        if (hadHist) histBack.add(id);
        disposeTerm(id);
        termRuns.set(id, (termRuns.get(id) ?? 0) + 1);
        patchRec(id, {
          status: "exited",
          exitCode: null,
          paused: true,
          error: tr("term.driveNotMounted", { folder: r.cwd }),
          ...(progName ? { resumeProgram: progName } : {}),
        });
        resumeWithDrive(id, r.cwd);
        return;
      }
      fgBack.delete(id);
      t.closed = true;
      // the shell starts nothing in a folder that is gone (`not a folder`): the row and its folder's header say so in
      // the person's words (a conversation continued from the + menu names the folder it ran in, which may be gone)
      const gone = !ofChat && !shell && /^not a folder: /.test(errText(e));
      if (gone) {
        setFolderGone(r.cwd, true);
        // the start pushed it to the recent folders: a gone one is taken out, so the next + does not start there
        forgetFolder(r.cwd);
      }
      const error = gone ? tr("term.folderGoneNothing", { folder: r.cwd }) : errText(e);
      if (!ofChat) {
        // a row on another computer whose start the shell refused shows why on the row (its `ssh -G` look, a gone
        // computer, no ssh); "Stopped trying" is only for the tenth failed try
        patchRec(id, { status: "failed", error, ...(remote ? { remote: { state: "refused" as const } } : {}) });
        tellEnd(id, "failed", { error });
      }
      if (remote) remoteTries.delete(id);
      feed(t.term, `\x1b[31m${error}\x1b[0m\r\n`);
    }
  };

  /** The person pressed a key or pasted in session `id`'s running program `t`. Once that is after its first output, a
   *  continuing row's current conversation counts as used (kept with the row). */
  const pressed = (id: string, t: Term) => {
    t.keyed = true;
    // the person typed first: the restore line is not typed over them (typeRestore)
    if (t.restore !== undefined) dropRestore(id, t);
    if (!t.heard) return;
    t.keyedHeard = true;
    const r = rec(id);
    if (r && !r.used && TERM_CONTINUES.includes(r.agent)) patchRec(id, { used: true });
  };

  /** Tell the program its terminal's size, if it is not the one it was last told. */
  const tellSize = (t: Term) => {
    if (t.hostId === null || t.closed) return;
    const { cols, rows } = t.term;
    const same = t.told?.cols === cols && t.told.rows === rows;
    const reflowed = t.reflowed;
    t.reflowed = false;
    if (same && !reflowed) return;
    t.told = { cols, rows };
    const hostId = t.hostId;
    // Back at the size the program knows after xterm changed it and back (a show re-fits in the DOM renderer's cells,
    // then in the GPU's): xterm reflowed and trimmed its screen, the program saw no change and would never redraw it,
    // and a pty resize to the size it has sends no SIGWINCH. One size off and then the real one does, in that order.
    if (same) {
      void t.io
        .resize(hostId, cols + 1, rows)
        .catch(() => undefined)
        .then(() => t.io.resize(hostId, cols, rows))
        .catch(() => undefined);
      return;
    }
    void t.io.resize(hostId, cols, rows).catch(() => undefined);
  };

  const disposeTerm = (id: string) => {
    const t = terms.get(id);
    if (!t) return;
    // Invalidate pending starts and late PTY output before close can call back into this terminal.
    t.run++;
    // its history keeping follows the next terminal of the session (Restart), or ends with it
    histOf.get(id)?.stop();
    histOf.delete(id);
    clearTimeout(termIdTimer.get(id));
    termIdTimer.delete(id);
    clearTimeout(fgIdTimer.get(id));
    fgIdTimer.delete(id);
    clearTimeout(remoteTimer.get(id));
    remoteTimer.delete(id);
    remoteTries.delete(id);
    fgOff.get(id)?.();
    fgOff.delete(id);
    clearTermAsk(id);
    setReport(id, null, false);
    if (t.hostId !== null && !t.closed) void t.io.close(t.hostId).catch(() => undefined);
    t.closed = true;
    t.size.cancel();
    const wasParked = isParked(t.raw);
    t.undo();
    if (!wasParked) t.raw.dispose(); // a parked one was disposed when it was parked
    t.el.remove();
    terms.delete(id);
  };

  /** Mount session `id`'s terminal into `container` (creating and starting it the first time). */
  const attach = (id: string, container: HTMLElement, mode: "dark" | "light"): (() => void) => {
    look = mode;
    if (xtermMods) return mount(xtermMods, id, container);
    let detach: (() => void) | null = null;
    let gone = false;
    void loadXterm().then((m) => {
      if (!gone) detach = mount(m, id, container);
    });
    return () => {
      gone = true;
      detach?.();
    };
  };

  const mount = ([{ Terminal }, { FitAddon }]: Xterm, id: string, container: HTMLElement, quiet = false): (() => void) => {
    const settings = termLook(look, readTermSettings());
    const theme = termTheme(look, settings);
    let t = terms.get(id);
    const fresh = !t;
    if (!t) {
      const el = document.createElement("div");
      el.className = "term-host";
      const make = (opts: ITerminalOptions & ITerminalInitOnlyOptions) => {
        const term = new Terminal(opts);
        const fit = new FitAddon();
        term.loadAddon(fit);
        return { term, fit };
      };
      const first = make(termOptions(theme, settings));
      t = {
        get term() {
          return live(this.raw);
        },
        raw: first.term,
        fit: first.fit,
        el,
        hostId: null,
        closed: false,
        undo: () => undefined,
        told: null,
        reflowed: false,
        // made just below, once there is a terminal for it to tell
        size: null as unknown as SizeSender,
        io: isShell(rec(id)?.agent) ? getShellHost() : host,
        run: 0,
        keyed: false,
        heard: false,
        keyedHeard: false,
        rev: 0,
        draftKey: false,
      };
      terms.set(id, t);
      const tt = t;
      tt.size = sizeSender(() => tellSize(tt));
      // Shift+Enter makes a new line in the agent in front: the row's own CLI, or the one its shell runs
      // (engine-input.ts shiftEnterBytes)
      setTermAgent(el, () => {
        const r = rec(id);
        return r && !tt.closed ? termMarkAgent(r) : null;
      });
      // file paths in its output (rule 60): its pty, and the folder its shell last reported, else the one it started in
      setTermPlace(el, () => {
        const r = rec(id);
        // a row on another computer prints that computer's paths: none is a link here (rule 68)
        return r && !isRemote(r) && !tt.closed && !tt.held && tt.hostId !== null ? { pty: tt.hostId, cwd: termActs.get(id).cwd || r.cwd || null } : null;
      });
      // the person's own keys or paste reached the program (engine-input.ts, paste-guard.ts); the terminal's replies to
      // a program's queries also go out through onData and are not input
      // (keys while nothing runs there, or while its row waits to be undone, reach no program and do not count)
      el.addEventListener(TERM_INPUT_EVENT, () => {
        if (tt.hostId === null || tt.closed || tt.held) return;
        pressed(id, tt);
        // what the program draws next is the echo of this key, not work (workSignal.ts); focus reports never come here
        termActs.patch(id, { keyAt: Date.now() });
      });
      // a parked terminal made again: the same options and handlers, at the size it had, where it was
      tt.remake = ({ cols, rows }) => {
        const s = termLook(look, readTermSettings());
        const th = termTheme(look, s);
        const next = make({ ...termOptions(th, s), cols, rows });
        tt.raw = next.term;
        tt.fit = next.fit;
        wire(next.term);
        next.term.open(tt.el);
        tt.undo = afterOpen(next.term, tt.el, s, tt.remake);
        applyLook(next.term, th, s);
        notifyRaw(id, next.term);
        return next.term;
      };
      const wire = (term: Terminal) => {
        term.onData((d) => {
          if (tt.hostId === null || tt.closed || tt.held) return;
          // the terminal's own reports go at once; the person's input waits while a bot prompt's delivery holds it
          // (from its paste to its Enter: typeAllowed), and is otherwise counted for the delivery's checks
          if (!passiveReport(d)) {
            if (tt.keyHold?.take(d)) return;
            tt.rev++;
            tt.draftKey = leavesDraft(d);
          }
          const receipt = tt.receipt;
          tt.receipt = undefined;
          void writePty(tt.io, tt.hostId, d, traceOf(id, () => (passiveReport(d) ? "report" : keyOrPaste()))).then(
            () => receipt?.(true),
            () => receipt?.(false),
          );
          // Enter: the turn counts as open for a moment before the CLI says so (agentState.ts ENTER_OPEN_MS)
          if (d === "\r") {
            termActs.patch(id, { enterAt: Date.now() }, true);
            // and a wait, finish or failure its program reported is behind the person (rule 79): never over the turn
            // this Enter starts
            endReport(id, endsAtEnter);
          }
        });
        // the title the program sets (OSC 0/2): the TERMINALS card's second line until it prints a line
        term.onTitleChange((title) => {
          const v = title.replace(/\s+/g, " ").trim().slice(0, LAST_LINE_MAX) || undefined;
          const r = rec(id);
          if (!r) return;
          termActs.patch(id, { oscTitle: v });
          // oh-my-hermes writes Hermes' own session title into it (`<title> · <state>`): the row's name follows the
          // conversation as a chat's does, the person's own name still first (titles.ts pickTitle)
          if (r.agent === "omh") {
            const named = omhTermTitle(title);
            if (named && named !== r.agentTitle && !sameCutTitle(r.agentTitle, named)) patchRec(id, { agentTitle: named });
          }
        });
        term.onResize(() => {
          tt.reflowed = true;
          // the size it ends on is sent, once: when a resize drag ends, or once a resize has held still
          tt.size.changed();
        });
        // The program rang the terminal's bell, as agents do when they wait for the person. Apart from the row card's
        // last line and, for a Claude Code or Codex row, its permission or choice dialog on screen (screenAsk.ts), omher
        // reads nothing the program prints: the bell is what a terminal tells it. The row says so and a notification goes
        // out, once, until the person comes back to the session.
        const ring = () => {
          const r = rec(id);
          if (r && !tt.closed && flag(id, "bell")) notifyState?.(id, { kind: "bell", name: nameOf(r), agent: termMarkAgent(r) !== null });
        };
        term.onBell(ring);
        // The notification escapes agents send instead of a bell count as a ring too: OSC 9 with a message (not a
        // `9;<number>` report such as the 9;4 progress bar) and OSC 777 `notify`. Their text is never shown or kept.
        term.parser.registerOscHandler(9, (d) => {
          if (!/^\d+(;|$)/.test(d)) ring();
          return false; // not consumed: another handler may want the escape
        });
        term.parser.registerOscHandler(777, (d) => {
          if (d.startsWith("notify;")) ring();
          return false;
        });
        // The program's own status report (OSC 7501, term/programStatus.ts, rule 79): working, waiting for the person,
        // done or failed, read from the output omher draws anyway. Kept in memory as the row's state only; never
        // answered (not even its `?` query) and nothing is written back.
        term.parser.registerOscHandler(7501, (d) => {
          const p = parseProgramStatus(d);
          if (p && rec(id) && !terms.get(id)?.closed) applyReport(id, "clear" in p ? null : reportState(p));
          return true;
        });
      };
      wire(first.term);
      // the folder its shell reports (OSC 7): the row's folder line. Progress (OSC 9;4): working while reported; done
      // after working, unseen, marks the row as news (`quiet`: no notification, a report is not a ring, and a bell
      // after it still notifies), and working again clears that. Both come
      // on the element, which a parked terminal made again keeps, and go with it.
      onCwd(el, (path) => {
        // a folder the other computer reports names nothing here (rule 68): a row there keeps none
        const r = rec(id);
        if (r && !isRemote(r)) termActs.patch(id, { cwd: path });
      });
      // a new prompt (OSC 133 `A`) ends a reported work or wait (rule 79); a finish or a failure stays
      onPrompt(el, () => endReport(id, endsAtPrompt));
      onProgress(el, (st) => {
        if (!rec(id) || tt.closed) return;
        if (st === "busy") {
          // working again: the done it reported before is behind it (a bell the person has not seen stays)
          if (state.unseen[id] === "quiet") seen(id);
          return termActs.patch(id, { progress: true, busySince: nextBusySince(termActs.get(id), Date.now()) });
        }
        if (!termActs.get(id).progress) return;
        termActs.patch(id, { progress: undefined });
        // news on the row, no notification; never over a bell nobody has seen, which must keep notifying once
        if (state.unseen[id] !== "bell") flag(id, "quiet");
      });
    }
    const tt = t;
    container.appendChild(tt.el);
    if (fresh) {
      tt.raw.open(tt.el);
      tt.undo = afterOpen(tt.raw, tt.el, settings, tt.remake);
    }
    applyLook(tt.term, theme, settings);
    const refit = () => {
      if (!tt.el.isConnected || tt.el.clientWidth === 0) return;
      // shown again with the GPU renderer on its way: fitted in the standard renderer's cells now, it is fitted again
      // in the GPU's, and the screen is reflowed twice. The engine's CELLS_EVENT fits it once, when they are known.
      if (!fresh && gpuComing(tt.raw)) return;
      try {
        tt.fit.fit();
      } catch {
        /* not measurable yet */
      }
    };
    // shown first: the engine then knows a GPU renderer is coming (`gpuComing`) when the first fit is made, and the
    // terminal is fitted again when its cells change size (CELLS_EVENT: the GPU renderer arrived, or went)
    tt.el.addEventListener(CELLS_EVENT, refit);
    onVisible(tt.term, true);
    refit();
    if (fresh) void ready().then(() => startTerm(id, tt));
    const ro = new ResizeObserver(refit);
    ro.observe(container);
    // one that started by itself (resumeWithDrive) leaves the keyboard where the person types
    const typingElsewhere = byDrive.has(id) && !!document.activeElement && document.activeElement !== document.body;
    if (!quiet && !typingElsewhere) tt.term.focus();
    return () => {
      ro.disconnect();
      tt.el.removeEventListener(CELLS_EVENT, refit);
      onVisible(tt.raw, false);
      if (tt.el.parentElement === container) container.removeChild(tt.el);
      // taken off the page mid-drag (its split ended, another session opened): its program hears its size now
      tt.size.flush();
    };
  };

  /** A paused TERMINALS session's kept history (dimmed, under its divider), shown read-only in `container` until the
   *  person presses Resume: a terminal of its own that starts nothing, takes no keys and is not the session's
   *  terminal (Resume makes that one, which writes the same history back first). `shown` hears whether there was any. */
  const previewHistory = (id: string, container: HTMLElement, mode: "dark" | "light", shown: (has: boolean) => void): (() => void) => {
    let gone = false;
    let term: Terminal | null = null;
    let ro: ResizeObserver | null = null;
    if (!histBack.has(id)) {
      shown(false);
      return () => undefined;
    }
    void Promise.all([loadXterm(), restoredText(host, id)]).then(([[{ Terminal: Term }, { FitAddon }], text]) => {
      if (gone) return;
      if (!text) return shown(false);
      const s = termLook(mode, readTermSettings());
      const theme = termTheme(mode, s);
      const t = (term = new Term({ ...termOptions(theme, s), disableStdin: true, cursorBlink: false }));
      const fit = new FitAddon();
      t.loadAddon(fit);
      t.open(container);
      applyLook(t, theme, s);
      const refit = () => {
        if (!container.isConnected || container.clientWidth === 0) return;
        try {
          fit.fit();
        } catch {
          /* not measurable yet */
        }
      };
      refit();
      ro = new ResizeObserver(refit);
      ro.observe(container);
      // the kept text, and no cursor: nothing runs here
      writeSnapshot(t, `${text}\x1b[?25l`);
      shown(true);
    });
    return () => {
      gone = true;
      ro?.disconnect();
      term?.dispose();
    };
  };

  /** The input trace's facts about session `id`'s terminal (inputTrace.ts): its row's kind, its program's name and who
   *  wrote, as a function `writePty` calls only while the trace is on (off, a key costs a flag check). */
  const traceOf = (id: string, by: Writer | (() => Writer)) => (): TraceMeta => {
    const r = rec(id);
    return { row: r && isShell(r.agent) ? "shell" : "agent", program: r && isRemote(r) ? "ssh" : ((r && termMarkAgent(r)) ?? "shell"), by: typeof by === "function" ? by() : by };
  };

  /** The one way omher itself types into a TERMINALS row's program: a dropped file's path, a bot's prompt the person
   *  allowed and the keys held around it, a dialog's answer, a restore line. A row on another computer takes none of
   *  it (rule 68): this refuses before anything is written. Only the person's own keys and pastes (`mount`'s
   *  `term.onData`) reach `writePty` past it; rterm.test.ts checks there is no third. */
  const omherTypes = (id: string, io: TermIo, pty: number, data: string, by: Writer): Promise<void> => {
    if (isRemote(rec(id))) return Promise.reject(new Error("a terminal on another computer takes nothing omher types"));
    return writePty(io, pty, data, traceOf(id, by));
  };

  /** Type text at session `id`'s terminal prompt, as if the person had (a dropped file's path). */
  const typeAt = async (id: string, text: string) => {
    const t = terms.get(id);
    // a row on another computer: a path of this computer names nothing there (rule 68)
    if (!t || t.hostId === null || t.closed || t.held || isRemote(rec(id))) return;
    pressed(id, t);
    // while a bot prompt's delivery holds the person's keys, the path is held with them (typeAllowed)
    if (t.keyHold?.take(text)) return t.term.focus();
    t.rev++;
    t.draftKey = true;
    await omherTypes(id, t.io, t.hostId, text, "drop");
    t.term.focus();
  };

  /** Type a bot's prompt the person allowed (termShare.ts: the card's Allow, each request its own) into session `id`'s
   *  terminal, in the steps termDeliver.ts takes it through. `paste`: the prompt alone, as one bracketed paste when the
   *  program turned that on (a parked terminal keeps the mode it had: term/engine.ts `bracketedPaste`), else as typed
   *  and only when it is one line; from then on the person's keys (and a dropped file's path) in this terminal are held
   *  (`keyHold`); `rev` is the terminal's input count from before the write (termDeliver.ts compares it). `enter`:
   *  Enter as its own write, then, once it resolved, the held keys. `text`: the held keys' safe part only, no Enter
   *  (the echo never showed; termDeliver.ts `safeText`). `drop`: none of them (a dialog came up, the program changed,
   *  the terminal stopped). A terminal that no longer takes input (closed, in its undo window) gets nothing at all,
   *  whatever the part. `dropped`: keys of the person's were not sent. Control characters and invisible format
   *  characters never reach the program (the prompt is cleaned before and here). Nothing else calls this. */
  const typeAllowed = async (id: string, part: "paste" | "enter" | "text" | "drop", prompt = ""): Promise<{ rev: number | null; dropped: boolean }> => {
    const none = { rev: null, dropped: false };
    const t = terms.get(id);
    if (!t) return none;
    const live = () => t.hostId !== null && !t.closed && !t.held;
    if (part !== "paste") {
      const hold = t.keyHold;
      if (!hold) return none;
      // keys keep going to the hold until it has written what it sends, so none overtakes them
      const how = live() ? part : "drop";
      const r = await hold.end(how);
      if (t.keyHold === hold) t.keyHold = undefined;
      return { rev: how === "enter" && r.ok ? t.rev : null, dropped: r.dropped };
    }
    // a row on another computer takes no bot prompt: `ssh` is in front, and what runs behind it cannot be seen (rule 68)
    if (!live() || t.keyHold?.holding() || isRemote(rec(id))) return none;
    const text = cleanPrompt(prompt);
    if (!text.trim()) return none;
    const bracketed = bracketedPaste(t.raw);
    if (!bracketed && text.includes("\n")) return none;
    // a prompt typed first: the restore line is not typed after it (typeRestore)
    if (t.restore !== undefined) dropRestore(id, t);
    const pty = t.hostId!;
    // the hold writes only while this terminal may still be typed into: not once it closed into its undo window, its
    // program was replaced or the computer's session started ending
    const open = () => terms.get(id) === t && t.hostId === pty && !t.closed && !t.held && !sessionEnding();
    t.keyHold = createKeyHold((d, part) => omherTypes(id, t.io, pty, d, part === "enter" ? "prompt" : "held"), (fn, ms) => setTimeout(fn, ms), (h) => clearTimeout(h as ReturnType<typeof setTimeout>), HOLD_MAX_MS, open);
    const rev = t.rev;
    return omherTypes(id, t.io, pty, bracketed ? `\x1b[200~${text}\x1b[201~` : text, "prompt").then(() => ({ rev, dropped: false }), () => none);
  };

  /** A fresh look at the program in front of session `id`'s terminal, right before a bot's prompt is pasted or
   *  submitted there (termDeliver.ts `FreshFront`): for the shell, whether it is itself in front now
   *  (`session_shell_in_front`, as typeRestore asks: only the pty id goes out, only that answer comes back); for Claude
   *  Code, Codex or Antigravity, the conversation it holds now, asked as findFgId asks (only the pty id goes out, only
   *  a UUID comes back). Any other program: nothing to ask. Null when the terminal takes no input. Reads only. */
  const deliverFront = async (id: string, allowLaunchId = false): Promise<FreshFront | null> => {
    const r = rec(id);
    const t = terms.get(id);
    if (!r || !t || t.hostId === null || t.closed || t.held) return null;
    const pty = t.hostId;
    // a row on another computer is `ssh`, never the shell (rterm.ts RTERM): the delivery refuses it
    const agent = isRemote(r) ? RTERM : (termMarkAgent(r) ?? SHELL);
    if (agent === SHELL) {
      const alone = await getShellHost().shellInFront(pty).then(
        (v) => v,
        () => null,
      );
      return alone === null ? {} : { other: !alone };
    }
    if (allowLaunchId && !r.fgAgent && agent === r.agent && GIVES_ID.includes(r.agent) && !tracksId(agent) && r.agentSession) {
      return { conv: r.agentSession };
    }
    const ask = tracksId(agent) ? askOf(agent) : undefined;
    if (!ask) return (r.fgAgent ? r.fgSession : r.agentSession) ? { conv: null } : {};
    const got = await ask.call(host, pty).catch(() => null);
    return { conv: isUuid(got) ? got.toLowerCase() : null };
  };

  /** When each row's dialog was last answered from its card (ANSWER_GAP_MS). */
  const answeredAt = new Map<string, number>();

  /** Answer the dialog of session `id`'s Claude Code or Codex from its Needs-you card, on the person's click: `pick`
   *  is the option clicked (0-based) or "dismiss" (Esc). It reads the screen again first and acts only when the menu
   *  there is the one the card showed, cursor and all (`menuKey`); otherwise it sends nothing and the card is read
   *  again. Only a once-only option is answered (term/screenAsk.ts `cardAnswers`), and a click within ANSWER_GAP_MS of
   *  the last one is ignored. It sends the arrow keys from the cursor's row to the option in one write, waits for the
   *  screen to show the cursor on that option (within ANSWER_STEP_MS), then, ANSWER_ENTER_MS later and only if that
   *  menu is still there in the same program with its cursor on the option clicked, Enter; for Dismiss, Esc. Nothing
   *  else, never a digit. The menu is compared by what it is about too (its context: the command or file), not only
   *  its question and options. A key dropped or merged, or any key of the person's in the terminal meanwhile, stops
   *  it before Enter: the card reads the menu again and says the answer was not sent.
   *  True: Enter (or Esc) was sent. Nothing else calls this. */
  const answerTermAsk = async (id: string, menuKey: string, pick: number | "dismiss"): Promise<boolean> => {
    const t = terms.get(id);
    const r = rec(id);
    if (!t || !r || t.hostId === null || t.closed || t.held || t.keyHold?.holding() || isRemote(r)) return false;
    const agent = termMarkAgent(r);
    const look = () => {
      const term = t.term;
      const b = term.buffer.active;
      const lines: string[] = [];
      for (let y = 0; y < term.rows; y++) lines.push(b.getLine(b.baseY + y)?.translateToString(true) ?? "");
      const ask = screenAsk(lines, agent);
      return { ask, menu: ask ? screenMenu(lines, agent) : null };
    };
    const ask = termAsks().find((a) => a.session === id);
    /** The card shows what is there now (`unsent`: and that its answer was not sent). */
    const reread = (unsent: boolean) => {
      const now = look();
      if (!now.ask) clearTermAsk(id, "screen");
      else if (ask?.from === "screen") setTermAsk(id, { agent: ask.agent, name: ask.name, kind: now.ask.kind, title: now.ask.title, options: now.ask.options, context: now.menu ? aboutOf(now.ask.kind, now.menu, agent) : undefined, menu: now.menu && askMenu(now.ask.kind, now.menu) });
      if (unsent && now.ask) markTermAskUnsent(id, true);
      return false;
    };
    const now = look();
    // not the menu the card showed
    if (!now.ask || !now.menu || now.menu.key !== menuKey) return reread(false);
    const at = Date.now();
    if (at - (answeredAt.get(id) ?? -Infinity) < ANSWER_GAP_MS) return false;
    const m = now.menu;
    if (pick === "dismiss" ? !m.esc : !m.options[pick] || !cardAnswers(now.ask.kind, m, m.options[pick]!)) return false;
    answeredAt.set(id, at);
    markTermAskUnsent(id, false);
    // the card's keys reach the program as the person's own would: a hook's wait is met (agentState.ts, rule 66), and
    // what the program draws next is their echo (workSignal.ts)
    termActs.patch(id, { keyAt: at });
    const pty = t.hostId;
    const run = t.run;
    const send = (d: string) => {
      t.rev++;
      return omherTypes(id, t.io, pty, d, "answer");
    };
    // still this terminal, the same program, taking input, and no bot prompt's keys held
    const same = () => terms.get(id) === t && t.run === run && !t.closed && !t.held && t.hostId === pty && !t.keyHold?.holding();
    const wait = (ms: number) => new Promise((res) => setTimeout(res, ms));
    /** The same menu shows its cursor on option `n` within ANSWER_STEP_MS. */
    const cursorOn = async (n: number) => {
      const end = Date.now() + ANSWER_STEP_MS;
      for (;;) {
        await wait(ANSWER_LOOK_MS);
        if (!same()) return false;
        const again = look().menu;
        if (again && again.shape !== m.shape) return false;
        if (again?.cursor === n) return true;
        if (Date.now() >= end) return false;
      }
    };
    try {
      if (pick === "dismiss") {
        await send("\x1b");
        return true;
      }
      const app = !!t.raw.modes.applicationCursorKeysMode;
      // the terminal's input count after omher's own keys: a key of the person's in it meanwhile (an Enter on the
      // dialog the card showed, and another of the same shape in its place) stops it before Enter
      let typed = t.rev;
      if (pick !== m.cursor) {
        // the arrow keys in one write, then the screen must show the cursor on the pick (a key dropped or merged, or
        // the person's own arrow meanwhile, leaves it elsewhere)
        // the count right after omher's own keys and before their write resolves: a key of the person's that lands
        // while that write is in flight counts too
        const arrows = send(menuKeys(m.cursor, pick, app));
        typed = t.rev;
        await arrows;
        if (!(await cursorOn(pick))) return same() ? reread(true) : false;
        await wait(ANSWER_ENTER_MS);
      }
      // still the same menu in the same program, its cursor on the option clicked, and no key of the person's since
      const again = look().menu;
      if (!same() || t.rev !== typed || !again || again.shape !== m.shape || again.cursor !== pick) return same() ? reread(true) : false;
      await send("\r");
      return true;
    } catch {
      return false;
    }
  };

  /** One look at session `id`'s terminal for a bot prompt's delivery (termDeliver.ts `Look`): whether it takes input,
   *  the program in front (its kind, the conversation omher knows it holds, which run), bracketed paste, an open IME
   *  composition, the working signal, the person's last key, and, read from omher's own buffer only when asked, whether a
   *  dialog or menu is on screen and what the input box holds. Reads only; null when the session is gone. */
  const deliverLook = (id: string): Look | null => {
    const r = rec(id);
    if (!r) return null;
    const t = terms.get(id);
    const runs = !!t && t.hostId !== null && !t.closed;
    // a row on another computer is `ssh`, never the shell (rterm.ts RTERM): the delivery refuses it
    const agent = isRemote(r) ? RTERM : (termMarkAgent(r) ?? SHELL);
    const act = termActs.get(id);
    return {
      running: runs && !t!.held,
      // a Shell row: whether the foreground watcher last saw a program other than the shell in front (termDeliver.ts)
      front: { agent, conv: (r.fgAgent ? r.fgSession : r.agentSession) || undefined, run: runs ? t!.run : -1, ...(agent === SHELL && act.fgOther ? { other: true, ...(act.fgUnsure ? { unsure: true } : {}) } : {}) },
      bracketed: !!t && bracketedPaste(t.raw),
      composing: !!t?.el.querySelector(".composition-view.active"),
      working: flowing(act, Date.now()),
      agent: agentStateOf(id) ?? null,
      keyAt: act.keyAt ?? 0,
      draftKey: !!t?.draftKey,
      rev: t?.rev ?? 0,
      holding: !!t?.keyHold?.holding(),
      screen: () => {
        const term = t!.term;
        const b = term.buffer.active;
        const lines: string[] = [];
        for (let y = 0; y < term.rows; y++) lines.push(b.getLine(b.baseY + y)?.translateToString(true) ?? "");
        const box = BOX_AGENTS.includes(agent) ? inputBox(boxScreen(term), agent) : null;
        // Claude Code and Codex: only their input box shows the paste (not found: not seen yet); any other program:
        // the lines at the cursor
        const shown = box ? (box.found ? box.text : null) : lines.slice(Math.max(0, b.cursorY - 5), b.cursorY + 1).join("\n");
        return { dialog: screenPicks(lines, agent), box, shown };
      },
    };
  };

  /** Session `id`'s restore line will not be typed: it and what its row kept for it go. */
  const dropRestore = (id: string, t: Term) => {
    t.restore = undefined;
    if (rec(id)?.fgBack) patchRec(id, { fgBack: undefined });
  };

  /** After omher restarted, a Shell row that had Claude Code, Codex, Antigravity or oh-my-hermes in front types the one line that
   *  puts it back and Enter, once, when its fresh shell is ready (startTerm): `claude --resume <id>`, `codex resume
   *  <id>`, `agy --conversation <id>` or `omh`, built only from a fixed program name and a checked UUID (fgResume.ts `restoreLine`). Right before
   *  typing, the shell takes a fresh look at that terminal's foreground (`shellInFront`, not the last `session-fg`), so
   *  a CLI the person's rc started there (OMH's own auto-resume at the first prompt) never gets the line. It is dropped,
   *  never typed late, when the person typed, pasted or dropped a file first (`pressed`), a bot's prompt was typed
   *  first, anything but the shell is in front, or its program ended or was replaced. Nothing else calls this. */
  const typeRestore = async (id: string, t: Term, run: number) => {
    // a program that was replaced leaves the next one's line alone
    if (terms.get(id) !== t || t.run !== run) return;
    const line = t.restore;
    // no line (typed already, or dropped): nothing to do, and what the row keeps for a typed line stays
    if (!line) return;
    const pty = t.hostId;
    const still = () => terms.get(id) === t && t.run === run && t.restore === line && !t.closed && !t.held && t.hostId === pty && !rec(id)?.fgAgent;
    // a restore line is a Shell row's; a row on another computer never gets one (rule 68)
    if (pty === null || !still() || isRemote(rec(id))) return dropRestore(id, t);
    // on a server (rule 47) the `omh` line is never typed: it would start this computer's oh-my-hermes
    if (line === fgLine("omh")) {
      await modeKnown();
      if (remoteOnly()) return dropRestore(id, t);
      if (!still()) return dropRestore(id, t);
    }
    const front = await getShellHost().shellInFront(pty).catch(() => false);
    if (terms.get(id) !== t || t.run !== run) return;
    if (!front || !still()) return dropRestore(id, t);
    t.restore = undefined;
    t.rev++;
    void omherTypes(id, t.io, pty, `${line}\r`, "restore").catch(() => undefined);
    const kept = rec(id)?.fgBack;
    if (kept) patchRec(id, { fgBack: { ...kept, typed: true } });
    // the CLI it typed reports in (setSessionFg ends what was kept for the line), or what was kept goes
    setTimeout(() => {
      const r = rec(id);
      if (r?.fgBack && r.fgAgent !== r.fgBack.cli) patchRec(id, { fgBack: undefined });
    }, RESTORE_REPORT_MS);
  };

  const observers = new Map<string, Set<(raw: Terminal | null) => void>>();
  const notifyRaw = (id: string, raw: Terminal | null) => {
    for (const bind of observers.get(id) ?? []) bind(raw);
  };
  const watchRaw = (id: string, bind: (raw: Terminal | null) => (() => void) | void) => {
    const listeners = observers.get(id) ?? new Set<(raw: Terminal | null) => void>();
    observers.set(id, listeners);
    let release: (() => void) | void;
    const update = (raw: Terminal | null) => {
      release?.();
      release = bind(raw);
    };
    listeners.add(update);
    const t = terms.get(id);
    update(t && !t.closed && !isParked(t.raw) ? t.raw : null);
    return () => {
      release?.();
      listeners.delete(update);
      if (!listeners.size) observers.delete(id);
    };
  };

  /** Saves attachments for a terminal or TermChat message via `session_file_save` and returns saved paths. */
  const saveFilesForTerminal = async (id: string, files: { name: string; read: () => Promise<Uint8Array> }[]): Promise<string[]> => {
    const t = terms.get(id);
    if (t?.held) throw new Error(tr("ss.hasEnded", { agent: id }));
    const paths: string[] = [];
    for (const f of files) paths.push(await host.saveFile(id, f.name, await f.read()));
    return paths;
  };

  /** Files dropped or pasted on session `id`'s terminal: each saved under the session's own folder (the page
   *  never sees a dropped file's own path), then the saved paths typed at the prompt, shell-quoted (a paste when the
   *  program turned bracketed paste on: attach.ts `pathsTyped`). */
  const dropOnTerminal = async (
    id: string,
    files: { name: string; read: () => Promise<Uint8Array> }[],
    windows: boolean,
    notice: "terminal" | "toolbar" = "terminal",
  ): Promise<boolean | null> => {
    const t = terms.get(id);
    if (t?.held) return false; // closed, waiting to be undone: nothing is saved or typed
    // a row on another computer: nothing is saved here and no path of this computer is typed there (rule 68)
    if (isRemote(rec(id))) {
      if (t && notice === "terminal") feed(t.term, `\r\n\x1b[2m[${tr("rterm.noFiles")}]\x1b[0m\r\n`);
      return false;
    }
    const paths: string[] = [];
    for (const f of files) {
      try {
        paths.push(shellQuote(await host.saveFile(id, f.name, await f.read()), windows));
      } catch (e) {
        if (t && notice === "terminal") feed(t.term, `\r\n\x1b[31m${tr("att.failed", { name: f.name, error: errText(e) })}\x1b[0m\r\n`);
        return false;
      }
    }
    const now = terms.get(id);
    if (paths.length && now) {
      await typeAt(id, pathsTyped(paths, bracketedPaste(now.raw)));
      return true;
    }
    return false;
  };

  const stopChat = async (id: string) => {
    const p = procs.get(id);
    if (!p) return;
    p.stopping = true;
    procs.delete(id);
    endLiveTurn(id, "interrupted");
    if (p.kind === "agent" && p.hostId !== undefined) await host.chatClose(p.hostId).catch(() => undefined);
    if (p.kind === "folder" && p.bot && p.fid) await store().actions.folderClose(p.bot, p.fid).catch(() => undefined);
  };

  /**
   * Switch a chat session between its chat and its agent's terminal. Claude Code's terminal continues the
   * same conversation (`--resume`), and coming back continues it in the chat; every other agent's terminal
   * starts its TUI fresh while its chat stays as it was.
   */
  const setView = async (id: string, view: "chat" | "terminal") => {
    const r = rec(id);
    if (!r || r.view === view || sessionMode(state.agents, r) === "terminal") return;
    // a Hermes chat without oh-my-hermes has no terminal view: that view would start `omh`
    if (view === "terminal" && r.agent === "omh" && hermesOnly(state.agents)) return;
    if (r.agent === "claude" && r.agentSession) {
      if (view === "terminal") {
        await stopChat(id);
        disposeTerm(id); // a fresh terminal each time, resuming the conversation as it is now
        patchRec(id, { view });
      } else {
        disposeTerm(id);
        patchRec(id, { view, status: "starting" });
        await startAgentChat(id, r.agentSession);
        // Claude Code's own terminal titles the conversation; the chat continues it under that title
        void readAgentTitle(id);
      }
      return;
    }
    patchRec(id, { view });
  };

  /** A session opened as a terminal whose agent has no terminal on this computer any more (oh-my-hermes was removed
   *  and only Hermes is left) goes on as its agent opens by itself, instead of starting a program that is not there. */
  const lostTerminal = (id: string) => {
    const r = rec(id);
    if (!r || r.open !== "terminal" || state.agents === null || opensAs(r.agent, state.agents).terminal) return;
    const t = terms.get(id);
    if (t && !t.closed) return; // its program still runs: leave it be
    disposeTerm(id);
    // a Hermes chat runs on a bot: the one in view (else the first), as a New session picks it
    const app = store().getState();
    const bot = agentDef(r.agent).mode === "hermes" && !r.bot ? localBot(app.selectedBot, app.bots) : undefined;
    patchRec(id, { open: undefined, view: "chat", ...(bot ? { bot } : {}) });
  };

  /**
   * Start an ended session's agent again: a chat agent in the same chat, a terminal agent in a fresh terminal, in
   * the same folder and account. Agents in `CONTINUES` continue their conversation (Claude Code `--resume`, Codex
   * `thread/resume`, OmO `--session`, DSH `--session-id`); the others (pi, oh-my-pi, Grok's terminal) start a new one.
   */
  const restart = async (id: string) => {
    // its conversation is moving to another computer (rule 70): nothing starts here until the move has ended
    if (rec(id)?.moving) return;
    lostTerminal(id);
    const r = rec(id);
    if (!r || (r.status !== "exited" && r.status !== "failed") || isGone(r.agent)) return;
    // a row on another computer: Reconnect starts the count of failed tries over; not with the switch off (rule 68)
    if (isRemote(r)) {
      if (!readTermSettings().remoteTerms) return patchRec(id, { error: tr("rterm.off") });
      remoteTries.delete(id);
      patchRec(id, { remote: { state: "connecting" } });
    }
    if (sessionMode(state.agents, r) === "terminal") {
      // a fresh terminal: the view mounts it and starts the program (continuing the conversation, as startTerm says)
      const t = terms.get(id);
      if (t && !t.closed) return;
      disposeTerm(id);
      termRuns.set(id, (termRuns.get(id) ?? 0) + 1);
      patchRec(id, { status: "starting", error: undefined, exitCode: null, view: "terminal", paused: undefined, resumeFailed: undefined });
      return;
    }
    if (procs.has(id) || sessionMode(state.agents, r) !== "chat") return;
    const resume = continues(r.agent) && r.agentSession ? r.agentSession : undefined;
    patchRec(id, { status: "starting", error: undefined, exitCode: null, view: "chat", paused: undefined });
    patchLive(id, { signin: undefined });
    note(id, null);
    await startAgentChat(id, resume);
  };

  /** Start an ended TERMINALS session whose CLI could not continue its conversation (the conversation or its account
   *  folder is gone) as a new conversation, in the same folder and account: the old id and the agent's title for it
   *  go first. */
  const startFresh = async (id: string) => {
    if (!rec(id)?.resumeFailed || rec(id)?.moving) return;
    patchRec(id, { agentSession: undefined, agentTitle: undefined, resumeFailed: undefined, used: undefined });
    await restart(id);
  };

  /**
   * Start a session that was running when omher closed and did not continue by itself (pi, oh-my-pi, Grok,
   * oh-my-hermes, a chat whose conversation id was never reported), in the same folder and account. Once only.
   */
  const resume = async (id: string) => {
    if (rec(id)?.moving) return; // a move runs (rule 70)
    lostTerminal(id);
    const r = rec(id);
    if (!r?.paused || procs.has(id) || terms.has(id)) return;
    const mode = sessionMode(state.agents, r);
    if (mode === "chat") return restart(id);
    if (mode === "terminal") {
      // oh-my-hermes on a server: this computer's `omh` is not started (rule 47); the row stays paused with why
      if (r.agent === "omh" && remoteOnly()) {
        patchRec(id, { error: tr("remote.noLocalHermes") });
        return;
      }
      // a row on another computer stays paused while Settings › Terminal's switch is off (rule 68)
      if (isRemote(r) && !readTermSettings().remoteTerms) {
        patchRec(id, { error: tr("rterm.off") });
        return;
      }
      // a Shell row whose program asked to be started again: this start brings it back (once)
      if (r.resumeProgram) progBack.set(id, r.resumeProgram);
      // the terminal view starts the program when it mounts
      patchRec(id, { paused: undefined, status: "starting", error: undefined, exitCode: null, resumeProgram: undefined });
      return;
    }
    // oh-my-hermes on a server: nothing of this folder is sent; the row stays paused with why (rule 47)
    if (remoteOnly()) {
      patchRec(id, { error: tr("remote.noFolderChat") });
      return;
    }
    patchRec(id, { paused: undefined, status: "starting", error: undefined, exitCode: null });
    // oh-my-hermes: the same Hermes chat when the bridge still has it (`folder.resume`, by the stored id the row kept)
    if (r.agentSession && r.bot && !(await reattachFolder(id))) return;
    // else a new Hermes chat in the folder; the saved one was only a picture of the old chat
    const old = keys.get(id);
    if (old) {
      keys.delete(id);
      setChatRoute(old, null);
      store().dispatch({ type: "chat.forget", bot: old });
    }
    await startFolderChat(id);
  };

  /**
   * Put back the sessions saved before omher restarted (once per page load; a second call does nothing, so no
   * program starts twice). Each keeps its id, folder, account and chat. A chat that was running and continues a
   * conversation (Claude Code, Codex, OmO) continues it; a TERMINALS Claude Code or Codex terminal continues its
   * conversation and an oh-my-hermes terminal starts again (`omh` reopens the session it dropped there); an
   * oh-my-hermes folder chat is attached again (`folder.resume`), paused with the reason when the bridge refuses; any
   * other running one comes back paused; ended ones stay ended (with Restart).
   */
  const restore = (saved: SavedSession[]) => {
    if (restored || state.list.length > 0) return;
    restored = true;
    putBack(saved);
  };

  /** The restore question's answer (app/restoreAsk.ts): put back the held rows `saved` names, each as `restore` puts a
   *  row back, pruning nothing that is listed or still held. */
  const restoreHeld = (saved: SavedSession[]) => {
    const take = saved.filter((s) => heldIds.has(s.id));
    for (const s of take) heldIds.delete(s.id);
    if (take.length) putBack(take);
  };

  /** The held rows `ids` go as a closed row goes: their kept history, saved files and Program Resume record. */
  const dropHeld = (ids: string[]) => {
    const gone = ids.filter((id) => heldIds.has(id));
    if (!gone.length) return;
    const links = gone.map((id) => heldIds.get(id)).filter((x): x is string => !!x);
    for (const id of gone) {
      heldIds.delete(id);
      forgetHistory(host, id);
      void host.removeFiles(id).catch(() => undefined);
      forgetSentFiles(id);
    }
    if (links.length && readTermSettings().programResume) {
      const keep = [...state.list, ...heldRecs.values()].filter((r) => isShell(r.agent) && r.linkId).map((r) => r.linkId!);
      const held = [...heldIds.values()].filter((x): x is string => !!x);
      void getShellHost().resumeRecords([...keep, ...held, ...savedPanelKeys()]).catch(() => undefined);
    }
    // a new list, so the splits that held them let go (SplitView's prune)
    set({ list: [...state.list] });
  };

  /** `restore`'s work, for the list at boot and for the rows the restore question puts back later. */
  const putBack = (saved: SavedSession[]) => {
    // rows listed already, closed into their undo window, or still held by the restore question (none at a plain
    // start) keep their files, history and records
    const others = [...state.list.map((r) => r.id), ...heldRecs.keys(), ...heldIds.keys()];
    const otherLinks = [...[...state.list, ...heldRecs.values()].filter((r) => isShell(r.agent) && r.linkId).map((r) => r.linkId!), ...[...heldIds.values()].filter((x): x is string => !!x)];
    if (!saved.length) {
      void ready().then(() => host.pruneFiles(others).catch(() => undefined));
      void ready().then(() => pruneHistory(host, [...others, ...savedPanelKeys()]));
      // Program Resume: only the panel panes put back keep their records
      if (readTermSettings().programResume) void getShellHost().resumeRecords([...otherLinks, ...savedPanelKeys()]).catch(() => undefined);
      saveSentFiles(Object.fromEntries(Object.entries(sentFiles).filter(([sid]) => others.includes(sid))));
      return;
    }
    const list: SessionRec[] = [];
    const again: { id: string; resume: string }[] = [];
    // generic ACP agents the shell has not described yet (it answers after this): whether they continue by themselves
    // is known once it has
    const later: string[] = [];
    // oh-my-hermes terminals: started once the agents are known (an `omh` gone from this computer comes back paused)
    const omhLater: string[] = [];
    // oh-my-hermes folder chats to attach again once the bridge is up, each saved chat (bot and stored id) once: a
    // second row holding the same one comes back paused, so one Hermes session is never attached for two rows
    const folderAgain: string[] = [];
    const folderTaken = new Set<string>();
    for (const s of saved) {
      if (isGone(s.agent) && s.draft) {
        // a New session never started on an agent omher no longer offers: a draft again, on the usual agent
        list.push({ id: s.id, agent: draftAgent(state.recent, state.agents), cwd: s.cwd, startedAt: s.startedAt, view: "chat", status: "draft" });
        picked.set(s.id, { cwd: true });
        seq = Math.max(seq, Number(s.id.slice(1)) || 0);
        continue;
      }
      if (isGone(s.agent)) {
        // an agent omher no longer offers (Kilo Code): ended, with its chat as it was, one plain line and no Restart
        // (SessionView's Ended); nothing is started, now or on Resume
        list.push({ id: s.id, agent: s.agent, cwd: s.cwd, startedAt: s.startedAt, view: "chat", status: "exited", exitCode: null, ...(s.title ? { title: s.title } : {}), ...(s.agentTitle ? { agentTitle: s.agentTitle } : {}), ...(s.promptTitle ? { promptTitle: s.promptTitle } : {}) });
        seq = Math.max(seq, Number(s.id.slice(1)) || 0);
        keys.set(s.id, `agent:${s.id}`);
        openChat(s.id, s.model ?? "", (s.messages ?? []).map((m) => ({ id: `r-${m.id}`, role: m.role, text: m.text, ts: m.ts })));
        continue;
      }
      if (s.draft) {
        // a New session chat that never started: a draft again, with its agent and folder fixed by the person
        list.push({ id: s.id, agent: s.agent, cwd: s.cwd, startedAt: s.startedAt, view: "chat", status: "draft" });
        picked.set(s.id, { agent: true, cwd: true });
        seq = Math.max(seq, Number(s.id.slice(1)) || 0);
        continue;
      }
      const mode = sessionMode(state.agents, s);
      if (s.agent === "dsh" && s.view === "terminal") {
        // omher 0.2.4's DSH ran deepseek-bot's terminal (its id is a deepseek-bot conversation): it comes back ended
        // with a plain line and never starts deepseek-bot; Restart starts DeepSeek Harness in the folder
        list.push({ id: s.id, agent: s.agent, cwd: s.cwd, startedAt: s.startedAt, view: "chat", status: "exited", exitCode: null, error: tr("ss.dshOld"), ...(s.title ? { title: s.title } : {}) });
        seq = Math.max(seq, Number(s.id.slice(1)) || 0);
        keys.set(s.id, `agent:${s.id}`);
        openChat(s.id);
        continue;
      }
      // TERMINALS lists terminal sessions only: a saved chat-mode session is kept as it was (its files and messages
      // stay) but is not listed and never starts again
      const terminalOnly = !isTerminalRec(state.agents, { agent: s.agent, open: s.open, status: "exited" });
      const auto = !terminalOnly && s.running && mode === "chat" && continuesItself(s);
      // a TERMINALS Claude Code or Codex session that was running continues its own conversation in a fresh terminal;
      // an oh-my-hermes one starts again, and `omh` reopens what it dropped there
      // a Shell row that had Claude Code or Codex (each with its conversation id) or oh-my-hermes in front starts a fresh
      // shell by itself, which types the line that puts that CLI back once it is ready (typeRestore); without the id,
      // and as a plain shell, it comes back paused as before
      // its program kept running across Restart to update (rule 69): attached as it is, never started, continued, asked
      // about or given a restore line
      const keptRow = !terminalOnly && s.running && mode === "terminal" && isKept(s.linkId);
      const anyLine = !terminalOnly && mode === "terminal" ? restoreLine(s) : null;
      const line = keptRow ? null : anyLine;
      if (keptRow) keptFallback.set(s.id, { start: termComesBack(s) || anyLine !== null, line: anyLine });
      const termAuto = !terminalOnly && s.running && mode === "terminal" && (keptRow || termComesBack(s) || line !== null);
      // an oh-my-hermes folder chat that was running is attached again (rule 3: only one the bridge made)
      const folderAuto = s.running && mode === "hermes" && !!s.agentSession && !!s.bot && !folderTaken.has(`${s.bot}\0${s.agentSession}`);
      if (folderAuto) folderTaken.add(`${s.bot}\0${s.agentSession}`);
      const r: SessionRec = {
        id: s.id,
        agent: s.agent,
        cwd: s.cwd,
        startedAt: s.startedAt,
        // a chat agent comes back as its chat (its terminal view would start the program on sight)
        view: mode === "terminal" ? "terminal" : "chat",
        ...(s.open === "terminal" ? { open: s.open } : {}),
        status: auto || termAuto || folderAuto ? "starting" : s.failed ? "failed" : "exited",
        exitCode: s.running ? null : (s.exitCode ?? null),
        ...(s.error && !s.running ? { error: s.error } : {}),
        ...(s.agentSession ? { agentSession: s.agentSession } : {}),
        ...(s.resumeFailed && s.agentSession && !s.running ? { resumeFailed: true } : {}),
        ...(s.used && s.agentSession ? { used: true } : {}),
        ...(s.account ? { account: s.account } : {}),
        ...(s.bot ? { bot: s.bot } : {}),
        ...(s.model ? { model: s.model } : {}),
        // its name comes back with it
        ...(s.title ? { title: s.title } : {}),
        ...(s.agentTitle ? { agentTitle: s.agentTitle } : {}),
        ...(s.promptTitle ? { promptTitle: s.promptTitle } : {}),
        ...(s.mode ? { mode: s.mode } : {}),
        ...(s.effort ? { effort: s.effort } : {}),
        ...(s.shell && isShell(s.agent) ? { shell: s.shell } : {}),
        // a row on another computer keeps where it runs, optional harness and remote folder (rule 68)
        ...(s.on && s.agent === RTERM
          ? {
              on: s.on,
              ...(s.onLabel ? { onLabel: s.onLabel } : {}),
              ...(s.remoteAgent && isRemoteAgent(s.remoteAgent) ? { remoteAgent: s.remoteAgent } : {}),
              ...(s.remoteCwd && validRemoteCwd(s.remoteCwd) ? { remoteCwd: s.remoteCwd } : {}),
              ...(s.moved ? { moved: s.moved } : {}),
              ...(termAuto ? { remote: { state: "connecting" as const } } : {}),
            }
          : {}),
        // what its restore line puts back is kept (and saved) until that CLI is in front or the line is dropped
        ...(termAuto && line && isFgCli(s.fgCli) ? { fgBack: { cli: s.fgCli, ...(s.fgSession ? { session: s.fgSession } : {}) } } : {}),
        ...(s.running && !auto && !termAuto && !folderAuto ? { paused: true } : {}),
      };
      list.push(r);
      seq = Math.max(seq, Number(s.id.slice(1)) || 0);
      if (mode !== "terminal") {
        keys.set(s.id, `agent:${s.id}`);
        // fresh ids: the agent's own message ids start over in its new process
        const msgs: Msg[] = (s.messages ?? []).map((m) => ({ id: `r-${m.id}`, role: m.role, text: m.text, ts: m.ts }));
        if (sentFiles[s.id]) void openWithFiles(s.id, s.model ?? "", msgs);
        else openChat(s.id, s.model ?? "", msgs);
      }
      if (auto) again.push({ id: s.id, resume: s.agentSession! });
      if (termAuto) termAgain.add(s.id);
      if (termAuto && line) fgBack.set(s.id, line);
      if (keptRow) keptBack.add(s.id);
      else if (termAuto && TERM_REOPENS.includes(s.agent)) omhLater.push(s.id);
      if (folderAuto) folderAgain.push(s.id);
      if (!terminalOnly && mode === "terminal") histBack.add(s.id);
      else if (s.running && s.agentSession && !isBuiltin(s.agent) && !acpRow(s.agent) && !terminalOnly) later.push(s.id);
    }
    // each keeps its link (a session saved before links existed, or a clash, gets a fresh one)
    const taken = new Set(state.list.map((r) => r.linkId).filter((x): x is string => !!x));
    for (const [i, r] of list.entries()) {
      const was = saved.find((x) => x.id === r.id)?.linkId;
      const linkId = was && !taken.has(was) ? was : freshLinkId(taken);
      taken.add(linkId);
      list[i] = { ...r, linkId };
    }
    set({ list: [...list, ...state.list] });
    for (const r of list) if (keys.has(r.id)) registerRoute(r.id);
    // Program Resume: a paused Shell row keeps the record its program left (shown on the row; Resume runs it once), a
    // bottom-panel pane put back keeps its own (its shell brings it back as it starts); every other record goes, a row
    // that comes back by its own CLI's conversation id included. Off: none is read.
    if (readTermSettings().programResume) {
      const paused = list.filter((r) => r.paused && isShell(r.agent) && r.linkId);
      // a kept Shell row's program still runs: its record stays (rule 69)
      const keptShells = list.filter((r) => keptBack.has(r.id) && isShell(r.agent) && r.linkId);
      void getShellHost()
        .resumeRecords([...paused.map((r) => r.linkId!), ...keptShells.map((r) => r.linkId!), ...otherLinks, ...savedPanelKeys()])
        .then((kept) => {
          for (const [link, program] of kept) {
            const r = state.list.find((x) => x.linkId === link);
            if (r?.paused && isShell(r.agent)) patchRec(r.id, { resumeProgram: program });
          }
        })
        .catch(() => undefined);
    }
    // the saved copies of sessions that are gone go; the ones kept show again in their bubbles
    const ids = [...list.map((r) => r.id), ...others];
    void ready().then(() => host.pruneFiles(ids).catch(() => undefined));
    // the kept history of terminals that are gone goes (the bottom panel's tabs keep theirs)
    void ready().then(() => pruneHistory(host, [...ids, ...savedPanelKeys()]));
    saveSentFiles(Object.fromEntries(Object.entries(sentFiles).filter(([sid]) => ids.includes(sid))));

    // the home folder (for `~/…` paths) and each agent's mode, as a first launch would read them; then the generic ACP
    // agents' chats whose row says they continue go on by themselves, as the others did
    void loadAgents().then(() => {
      for (const id of later) {
        const r = rec(id);
        if (r?.paused && continues(r.agent) && sessionMode(state.agents, r) === "chat") void resume(id);
      }
      // an oh-my-hermes terminal whose `omh` is no longer here (only Hermes is) comes back paused, as it did before
      const gone = omhLater.filter((id) => {
        const r = rec(id);
        return !!r && r.status === "starting" && !terms.has(id) && !opensAs(r.agent, state.agents).terminal;
      });
      for (const id of gone) {
        termAgain.delete(id);
        patchRec(id, { status: "exited", exitCode: null, paused: true });
      }
      const go = omhLater.filter((id) => termAgain.has(id));
      if (go.length && typeof document !== "undefined") void loadXterm().then((m) => go.forEach((id) => startOffPage(m, id)));
    });
    if (again.length) void ready().then(() => Promise.all(again.map(({ id, resume: rid }) => (procs.has(id) ? undefined : startAgentChat(id, rid)))));
    // their terminals are made and started now, off the page (a view that opens one later takes it as it is)
    const now = [...termAgain].filter((id) => !omhLater.includes(id));
    if (now.length && typeof document !== "undefined") void loadXterm().then((m) => now.forEach((id) => startOffPage(m, id)));
    // the folder chats once the bridge has put back the bots and the mode is known (on a server none is sent):
    // refused or failed, a row is paused with the reason
    if (folderAgain.length)
      void Promise.all([store().resumed, modeKnown()]).then(() =>
        Promise.all(
          folderAgain.map(async (id) => {
            if (procs.has(id) || rec(id)?.status !== "starting") return;
            const why = await reattachFolder(id);
            if (why !== null && rec(id)?.status === "starting" && !procs.has(id)) patchRec(id, { status: "exited", exitCode: null, paused: true, error: why });
          }),
        ),
      );
  };

  /** Session `id` was paused because the drive of `folder` is not mounted: one that comes a moment later (at login,
   *  after omher) resumes it, as the person's Resume does, on the page or off it. Not once the person resumed it, or it
   *  was paused again since (`termRuns`). */
  const resumeWithDrive = (id: string, folder: string) => {
    const turn = termRuns.get(id);
    void whenDriveBack(getShellHost(), folder, () => !!rec(id)?.paused && termRuns.get(id) === turn, () => {
      byDrive.add(id);
      setTimeout(() => byDrive.delete(id), 1_000);
      void resume(id);
      // its own view, when it is open, makes the terminal first
      setTimeout(() => {
        if (rec(id)?.status === "starting") void loadXterm().then((m) => startOffPage(m, id));
      });
    });
  };

  /** Make session `id`'s terminal and start its program without showing it: measured in a box off the page, then
   *  taken off it, as a terminal whose view the person left. Nothing happens when its view already made it. */
  const startOffPage = (m: Xterm, id: string) => {
    if (terms.has(id) || !rec(id)) return;
    const box = document.createElement("div");
    box.style.cssText = "position:fixed;left:-10000px;top:0;width:960px;height:600px;visibility:hidden";
    document.body.appendChild(box);
    try {
      mount(m, id, box, true)();
    } finally {
      box.remove();
    }
  };

  /** The rows Restart to update keeps (rule 69): none off macOS or with the switch off. */
  const keepable = (): { id: string; pty: number; link: string }[] => {
    if (!readTermSettings().keepOnUpdate || !keepSupported()) return [];
    const rows: { id: string; pty: number; link: string }[] = [];
    for (const r of state.list) {
      const t = terms.get(r.id);
      // a row whose conversation moves to another computer (rule 70) is not kept: the move stops its program
      if (!t || t.hostId === null || t.closed || t.held || r.status !== "running" || r.moving || !isLinkId(r.linkId)) continue;
      if (sessionMode(state.agents, r) !== "terminal") continue;
      rows.push({ id: r.id, pty: t.hostId, link: r.linkId });
    }
    return rows.slice(0, 64);
  };

  /** What a closed row needs to come back: itself, where it stood in the list, and the split it was in. */
  type Held = { rec: SessionRec; index: number; split: SplitWas | null };
  /** Closed TERMINALS rows whose program still runs for the undo window; at its end the old close runs, once. */
  const grace = createCloseGrace<Held>({ expire: (g) => close(g.id) });
  /** The rows of closes waiting out their window (no longer listed): what `close` reads when the window ends. */
  const heldRecs = new Map<string, SessionRec>();
  if (typeof document !== "undefined") {
    // a hidden window may hold timers back: whatever passed its deadline closes when the window shows again
    document.addEventListener("visibilitychange", () => grace.sweep());
    window.addEventListener("focus", () => grace.sweep());
  }
  /** The undo window now, in ms (0: Off). The mock host takes `window.__omherCloseGraceMs` for a window that is on;
   *  a browser driven by a test (`navigator.webdriver`) that set none closes at once, as specs written before the
   *  undo window expect (term-close-undo.spec.ts sets it). */
  const graceNow = () => {
    let w: unknown;
    if (typeof window !== "undefined" && !("__TAURI_INTERNALS__" in window)) {
      w = (window as unknown as { __omherCloseGraceMs?: unknown }).__omherCloseGraceMs;
      if (w === undefined && typeof navigator !== "undefined" && navigator.webdriver) w = 0;
    }
    return graceMs(readTermSettings().undoClose, w);
  };

  /** Close TERMINALS row `id` so it can be undone: it leaves the list (and its split) now, its terminal takes no
   *  input, its program runs on hidden. False when it closes as before: the setting is Off, it is not a TERMINALS row,
   *  or its program is not running (ended, or still starting with nothing yet). */
  const holdable = (id: string): boolean => {
    const r = rec(id);
    const t = terms.get(id);
    return !!r && !!t && !t.closed && !t.held && t.hostId !== null && isTerminalRec(state.agents, r) && graceNow() > 0;
  };
  /** What opens when `id`, the session in view, goes away (its program ended, or it was closed): the pane of its
   *  split that takes its place; else the row below it in the sidebar (the folder groups as shown, as ⌘⇧] steps),
   *  or the nearest above when it was the last. `was` still holds `id`, `list` no longer does. */
  const successor = (id: string, was: SessionRec[], list: SessionRec[]): string | null => {
    const left = new Set(list.map((s) => s.id));
    const heir = leaveIn(getSplit().groups, id).heir;
    if (heir && left.has(heir)) return heir;
    const order = orderFolders(folderGroups(was.filter((r) => isTerminalRec(state.agents, r))), getFolderPrefs().order).flatMap((g) => g.rows.map((r) => r.id));
    const at = order.indexOf(id);
    const near = at < 0 ? undefined : [...order.slice(at + 1), ...order.slice(0, at).reverse()].find((x) => left.has(x));
    if (near) return near;
    const index = was.findIndex((s) => s.id === id);
    return list[Math.min(index, list.length - 1)]?.id ?? null;
  };

  const holdClosed = (id: string): boolean => {
    const r = rec(id);
    const t = terms.get(id);
    if (!r || !t || !holdable(id)) return false;
    const ms = graceNow();
    const g = groupOf(getSplit().groups, id);
    const index = state.list.findIndex((s) => s.id === id);
    const split: SplitWas | null = g ? { layout: g.layout, ...(g.zoom ? { zoom: true as const } : {}), ...(g.mapH === undefined ? {} : { mapH: g.mapH }) } : null;
    if (!grace.begin(id, r.title || nameOf(r), ms, { rec: r, index, split })) return false;
    heldRecs.set(id, r);
    t.held = true;
    const was = state.list;
    const list = was.filter((s) => s.id !== id);
    set({ list });
    const ui = store().getState().ui;
    if (ui.view === "session" && ui.session === id) store().actions.openSession(successor(id, was, list));
    return true;
  };

  /** Undo the close of row `id` (the newest when none is named): the same row, terminal and program back where it
   *  was, in its split when that is still there. False when there is nothing to undo. */
  const undoClose = (id?: string): boolean => {
    const which = id ?? grace.list()[0]?.id;
    const g = which ? grace.undo(which) : null;
    if (!g) return false;
    heldRecs.delete(g.id);
    const t = terms.get(g.id);
    if (t) t.held = false;
    const list = [...state.list];
    // a row closed while its conversation was being moved (rule 70), whose move has ended since, is not moving any more
    const back = g.data.rec.moving && movingId !== g.id ? { ...g.data.rec, moving: undefined } : g.data.rec;
    list.splice(Math.max(0, Math.min(g.data.index, list.length)), 0, back);
    set({ list });
    // An ask that came due while the row was hidden stopped its loop. Keep any
    // outstanding timer, otherwise ask again for the same live program.
    if (t && !t.closed && t.hostId !== null) {
      if (tracksId(back.agent) && !termIdTimer.has(g.id)) findTermId(g.id, t, t.run, t.hostId, ID_ASK_FIRST_MS);
      if (isShell(back.agent) && isFgCli(back.fgAgent) && fgHasId(back.fgAgent) && !fgIdTimer.has(g.id))
        findFgId(g.id, t, t.run, t.hostId, back.fgAgent, ID_ASK_FIRST_MS);
    }
    if (g.data.split) {
      const groups = restoreSplitIn(getSplit().groups, g.id, g.data.split, new Set(list.map((r) => r.id)));
      if (groups !== getSplit().groups) setSplit({ groups });
    }
    store().actions.openSession(g.id);
    return true;
  };

  /** The person closes session `id` (row x, its menu, ⌘W): a running TERMINALS row waits out the undo window first
   *  (Settings › Terminal), anything else closes at once. A shell that ended by itself closes through `close`. */
  const closeRow = (id: string) => {
    if (holdClosed(id)) return;
    if (grace.finish(id)) return;
    close(id);
  };

  /** Stop the program(s) and remove the session. A row that waited out its undo window is no longer listed: its
   *  kept row says what it was. */
  const close = (id: string) => {
    const r = rec(id) ?? heldRecs.get(id);
    heldRecs.delete(id);
    picked.delete(id);
    histOf.get(id)?.stop();
    histOf.delete(id);
    histBack.delete(id);
    termAgain.delete(id);
    fgBack.delete(id);
    progBack.delete(id);
    // a paused row whose program asked to be started again: closing it removes that record (the rest stay, those of
    // the rows the restore question still holds and of the bottom-panel panes put back included)
    if (r?.resumeProgram) {
      const keep = state.list.filter((x) => x.id !== id && x.resumeProgram && x.linkId).map((x) => x.linkId!);
      const held = [...heldIds.values()].filter((x): x is string => !!x);
      void getShellHost().resumeRecords([...keep, ...held, ...savedPanelKeys()]).catch(() => undefined);
    }
    if (r && isTerminalRec(state.agents, { ...r, status: "exited" })) forgetHistory(host, id);
    disposeTerm(id);
    // The row is permanently gone. Restart and Undo keep this activity with the same session.
    termActs.forget(id);
    termRuns.delete(id);
    answeredAt.delete(id);
    keptBack.delete(id);
    keptFallback.delete(id);
    void stopChat(id).then(() => host.removeFiles(id).catch(() => undefined));
    forgetSentFiles(id);
    const key = keys.get(id);
    if (key) {
      setChatRoute(key, null);
      store().dispatch({ type: "chat.forget", bot: key }); // its asks leave the Needs-you strip with it
    }
    keys.delete(id);
    const was = state.list;
    const list = was.filter((s) => s.id !== id);
    const models = { ...state.models };
    delete models[id];
    const notes = { ...state.notes };
    delete notes[id];
    const live = { ...state.live };
    delete live[id];
    const unseen = { ...state.unseen };
    delete unseen[id];
    set({ list, models, notes, live, unseen });
    const ui = store().getState().ui;
    if (ui.view === "session" && ui.session === id) store().actions.openSession(successor(id, was, list));
  };

  /** A person's own agent was removed on Settings › Agents: each open session of it ends cleanly (its program is
   *  stopped, its chat stays as it was, it says it ended), its drafts move to the usual agent, and the + menu forgets it. */
  const endAgent = async (agent: AgentId) => {
    for (const r of state.list.filter((x) => x.agent === agent)) {
      if (r.status === "draft") {
        picked.delete(r.id);
        patchRec(r.id, { agent: draftAgent(state.recent, (state.agents ?? []).filter((a) => a.id !== agent)) });
        continue;
      }
      disposeTerm(r.id);
      if (procs.has(r.id)) await stopChat(r.id);
      if (r.status === "running" || r.status === "starting" || r.paused) patchRec(r.id, { status: "exited", exitCode: null, paused: undefined });
    }
    const recent = state.recent.filter((x) => x.agent !== agent);
    set({ recent });
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
    } catch {
      // storage refused: the recents are only this page's until it loads again
    }
    await loadAgents();
  };

  /** Name a session (Rename). Empty or null = back to the automatic name. Kept on this computer under the agent's
   *  own conversation id, so the name follows the conversation when it is resumed. */
  /** Row `id` dragged in TERMINALS to just before (or after) row `to` of the same folder: the list keeps that order,
   *  and so does the saved list (`omher.resume`). Rows of another folder, or the same place, change nothing. */
  const moveRow = (id: string, to: string, after: boolean) => {
    if (id === to) return;
    const r = rec(id);
    const at = rec(to);
    if (!r || !at || pathKey(r.cwd) !== pathKey(at.cwd)) return;
    const rest = state.list.filter((x) => x.id !== id);
    const i = rest.findIndex((x) => x.id === to);
    const list = [...rest.slice(0, after ? i + 1 : i), r, ...rest.slice(after ? i + 1 : i)];
    if (list.every((x, k) => x === state.list[k])) return;
    set({ list });
  };

  const rename = (id: string, title: string | null) => {
    const r = rec(id);
    if (!r || r.status === "draft") return; // a draft is named once it starts
    const t = (title ?? "").replace(/\s+/g, " ").trim().slice(0, NAME_MAX);
    patchRec(id, { title: t || undefined });
    const k = titleKey(r);
    if (k) saveTitles(putTitle(titles, k, t || null));
  };

  /** Change a chat session's model (Claude Code `set_model`, Codex per turn, pi `set_model`, Hermes). */
  const setModel = async (id: string, option: ModelOption) => {
    const p = procs.get(id);
    if (!rec(id) || !p) return;
    note(id, null);
    try {
      if (p.kind === "folder") {
        const cur = await store().actions.folderSetModel(p.bot!, p.fid!, { model: option.id, ...(option.provider ? { provider: option.provider } : {}) });
        patchRec(id, { model: cur.model || option.label });
      } else {
        await input(id, { kind: "model", model: option.id });
      }
    } catch (e) {
      note(id, tr("ss.modelNotChanged", { error: errText(e) }));
    }
  };

  /** Change a chat session's permission mode (Claude Code's own switch; Codex from its next turn). Kept with the
   *  session, so a restart sets it again. Only the modes controls.ts offers for the agent. */
  const setMode = async (id: string, mode: string) => {
    const r = rec(id);
    if (!r || !modesOf(r.agent).includes(mode)) return;
    note(id, null);
    try {
      await input(id, { kind: "mode", mode });
      patchRec(id, { mode });
    } catch (e) {
      note(id, tr("ss.modelNotChanged", { error: errText(e) }));
    }
  };

  /** Change a chat session's reasoning effort, one of the levels its agent reported. */
  const setEffort = async (id: string, effort: string) => {
    const r = rec(id);
    if (!r || !(state.live[id]?.efforts ?? []).includes(effort)) return;
    note(id, null);
    try {
      await input(id, { kind: "effort", effort });
      patchRec(id, { effort });
    } catch (e) {
      note(id, tr("ss.modelNotChanged", { error: errText(e) }));
    }
  };

  /** Every open terminal takes the look again: the app theme changed, or a terminal setting did. */
  const relook = () => {
    const settings = termLook(look, readTermSettings());
    const theme = termTheme(look, settings);
    for (const t of terms.values()) {
      if (isParked(t.raw)) continue; // takes the look when it is made again
      applyLook(t.term, theme, settings);
      // a changed font or line height changes how many cells fit
      if (t.el.isConnected && t.el.clientWidth > 0) {
        try {
          t.fit.fit();
        } catch {
          /* not measurable yet */
        }
      }
    }
  };
  // Every session view calls this when it mounts and when the app theme or the colour set changes: only a look the
  // terminals have not been given yet relooks them all (each mount used to re-apply the look and refit every open
  // terminal). The colour set is part of it: omher's own terminal theme follows the set (themes.ts termThemeAsDrawn).
  let looked: string | null = null;
  const setLook = (mode: "dark" | "light", narrow = false) => {
    look = mode;
    const key = `${mode}:${pagePalette()}:${narrow ? 1 : 0}`;
    if (key === looked) return;
    looked = key;
    relook();
  };
  onTermSettings(relook);
  onThemeFiles(relook); // the picked theme's file changed
  onBackdrop(relook); // its picture came

  return {
    getState: () => state,
    subscribe(fn: () => void) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    /** Stop whatever an earlier load of this page left running (called once at startup). */
    reset: ready,
    loadAgents,
    endAgent,
    draft,
    draftHere,
    startTerminal,
    startRemote,
    endRemote,
    probeRemote,
    moveCheck,
    moveTo,
    isMoving,
    setSessionFg,
    /** The pty id session `id`'s terminal runs on (the `session-fg` event's id), null before it started. */
    ptyOf: (id: string): number | null => terms.get(id)?.hostId ?? null,
    /** Restart to update with Settings › Terminal "Keep running on update" on (rule 69): the TERMINALS
     *  rows whose programs run now in this computer's terminals, each its pty id and link id. A chat's terminal view, a
     *  row closed into its undo window and a bottom-panel shell are not among them; with the switch off, none is. */
    keepRows(): KeepRow[] {
      return keepable().map((k) => [k.pty, k.link] as KeepRow);
    },
    /** The session ids of those rows: what Restart to update's prompt does not name as interrupted (restartRisk.ts). */
    keepIds(): string[] {
      return keepable().map((k) => k.id);
    },
    /** The model TERMINALS session `id`'s own conversation names (agentState.ts): kept with the row, so the account
     *  switch's model-scoped limits count it (settings/accounts/rules.ts `modelsInUse`). */
    noteModel(id: string, model: string) {
      const r = rec(id);
      if (r && r.model !== model && isTerminalRec(state.agents, r)) patchRec(id, { model });
    },
    /** Read again the title TERMINALS session `id`'s Claude Code or Codex wrote in its own files (its turn settled:
     *  agentState.ts), so a row used only as a terminal is named by its conversation as a chat row is. */
    noteSettled(id: string) {
      const r = rec(id);
      if (r && isTerminalRec(state.agents, r)) void readAgentTitle(id);
    },
    /** Put the keyboard in session `id`'s terminal once its view has drawn (a terminal ask was picked). */
    focusTerm(id: string) {
      const go = () => {
        const t = terms.get(id);
        if (t && !t.closed && t.el.isConnected) t.term.focus();
      };
      requestAnimationFrame(() => requestAnimationFrame(go));
    },
    /** The native folder dialog (TERMINALS + menu's "Choose folder…"); null when cancelled. */
    pickFolder: (at: string) => host.pickFolder(at),
    revealFolder,
    openTerminal,
    setDraft,
    setOpen,
    chooseFolder,
    start,
    attach,
    close: closeRow,
    /** Closing row `id` now could be undone (its row then closes without asking: the toast's Undo is the way back). */
    closeUndoable: holdable,
    undoClose,
    /** Closed rows waiting out their undo window, newest first (the toasts). */
    closing: grace.list,
    onClosing: grace.subscribe,
    setLook,
    setView,
    setModel,
    setMode,
    setEffort,
    rename,
    moveRow,
    restart,
    startFresh,
    resume,
    restore,
    /** The restore question holds the TERMINALS rows `saved` back (app/restoreAsk.ts), before `restore` puts back the
     *  rest: new rows take ids after theirs, and their files are kept, until `restoreHeld` or `dropHeld` takes them.
     *  Nothing happens once the list was restored. */
    hold: (saved: SavedSession[]) => {
      if (restored) return;
      heldIds = new Map(saved.map((s) => [s.id, s.linkId]));
      for (const s of saved) seq = Math.max(seq, Number(s.id.slice(1)) || 0);
    },
    /** The ids of the rows the restore question holds back, until its answer. */
    held: (): ReadonlySet<string> => new Set(heldIds.keys()),
    restoreHeld,
    dropHeld,
    send,
    sendFiles,
    dropOnTerminal,
    saveFilesForTerminal,
    typeAllowed,
    deliverLook,
    deliverFront,
    answerTermAsk,
    /** Session `id`'s terminal program runs and takes input now (what `typeAllowed` needs). */
    canType: (id: string): boolean => {
      const t = terms.get(id);
      return !!t && t.hostId !== null && !t.closed && !t.held;
    },
    sessionForChannel: (pty: number, channel: number): string | undefined => {
      for (const [sid, t] of terms) {
        if (t.hostId === pty && t.localChannel === channel) return sid;
      }
      return undefined;
    },
    inputTarget: (id: string) => {
      const t = terms.get(id);
      return t && !t.closed && !t.held ? t.inputTarget : undefined;
    },
    secretTarget: (id: string) => {
      const t = terms.get(id);
      if (!t?.inputTarget || t.closed || t.held || t.keyHold?.holding() || !t.el.isConnected) return null;
      const output = screenRevision(t.raw);
      if (output === null) return null;
      const b = t.raw.buffer.active;
      const line = b.getLine(b.baseY + b.cursorY);
      const text = line?.translateToString(true) ?? "";
      const prompt = line?.translateToString(true, 0, b.cursorX) === text ? detectSecretPromptLine(text)?.prompt : undefined;
      return { target: t.inputTarget, output, input: t.rev, prompt };
    },
    /** A key of the phone's key row (TermKeys.tsx) typed at session `id`'s terminal as xterm types a key. */
    pressKey: (id: string, press: KeyPress, delivery?: { shield?: boolean; multiline?: boolean; receipt: (sent: boolean) => void }): boolean => {
      const t = terms.get(id);
      if (!t || t.hostId === null || t.closed || t.held || (delivery && t.keyHold?.holding())) return false;
      const term = t.term;
      if (!beforeDockKey(term)) return false;
      saidInto(t.el);
      if (press.kind === "paste") guardedPaste(term, press.text);
      else {
        const payload =
          delivery?.multiline && press.kind === "text" && bracketedPaste(term)
            ? `\x1b[200~${press.text.replace(/\r$/, "").replace(/\r/g, "\n")}\x1b[201~\r`
            : keyText(press, term.modes.applicationCursorKeysMode);
        const send = () => term.input(payload, true);
        t.receipt = delivery?.receipt;
        try {
          if (delivery?.shield) asSecretInput(send);
          else send();
          return !t.receipt;
        } finally {
          t.receipt = undefined;
        }
      }
      return true;
    },
    /** Scrolls session `id`'s terminal viewport to the bottom. */
    scrollToBottom: (id: string): void => {
      const t = terms.get(id);
      if (!t || t.closed) return;
      t.term.scrollToBottom();
    },
    /** Plain-text snapshot of the currently visible terminal buffer rows. */
    visibleLines: (id: string): string[] => {
      const t = terms.get(id);
      if (!t || t.closed) return [];
      const b = t.term.buffer.active;
      const start = Math.max(0, b.viewportY);
      const out: string[] = [];
      for (let y = 0; y < t.term.rows; y++) {
        out.push(b.getLine(start + y)?.translateToString(true) ?? "");
      }
      return out;
    },
    /** Logical-line snapshot (unwrapped across narrow columns) with optional scrollback context above viewport. */
    selectLines: (id: string, extraAbove = 0): SelectSnapshot => {
      const t = terms.get(id);
      if (!t || t.closed) return { lines: [], moreAbove: 0 };
      return collectSelectLines(t.term.buffer.active, t.term.rows, extraAbove);
    },
    /** Subscribes to throttled terminal buffer writes for session `id` (used for mobile secret prompt detection). */
    watchScreen: (id: string, onUpdate: (lines: string[]) => void) =>
      watchRaw(id, (raw) => {
        if (!raw) {
          onUpdate([]);
          return;
        }
        let timer: ReturnType<typeof setTimeout> | null = null;
        const emit = () => {
          timer = null;
          const b = raw.buffer.active;
          const lines: string[] = [];
          for (let y = 0; y < raw.rows; y++) lines.push(b.getLine(b.baseY + y)?.translateToString(true) ?? "");
          onUpdate(lines);
        };
        const d = raw.onWriteParsed(() => {
          if (timer === null) timer = setTimeout(emit, 180);
        });
        emit();
        return () => {
          if (timer !== null) clearTimeout(timer);
          d.dispose();
        };
      }),
    /** Subscribes to whether session `id`'s terminal viewport is scrolled up away from the bottom. */
    watchScrollUp: (id: string, onChange: (up: boolean) => void) =>
      watchRaw(id, (raw) => {
        if (!raw) {
          onChange(false);
          return;
        }
        let lastUp: boolean | null = null;
        const read = () => {
          const buf = raw.buffer.active;
          const up = buf.type === "normal" && buf.baseY - buf.viewportY > 2;
          if (up === lastUp) return;
          lastUp = up;
          onChange(up);
        };
        read();
        const d1 = raw.onScroll(read);
        const d2 = raw.onWriteParsed(read);
        const d3 = raw.buffer.onBufferChange(read);
        return () => {
          d1.dispose();
          d2.dispose();
          d3.dispose();
        };
      }),
    /** Opens the in-terminal FindBar for session `id`. */
    openFind: (id: string): boolean => {
      const t = terms.get(id);
      if (!t || t.closed) return false;
      return openFindAt(t.el);
    },
    /** Toggle the conversational chat view (TermChat) on a TERMINALS row. */
    setTermChat: (id: string, on: boolean) => {
      const r = rec(id);
      if (r && isTerminalRec(state.agents, r) && !!r.termChat !== on) patchRec(id, { termChat: on ? true : undefined });
    },
    /** Esc / Stop: the agent's own interrupt. */
    interrupt: (id: string) => input(id, { kind: "interrupt" }).catch(() => undefined),
    /** Edit and resend: the agent takes back the last message (its own rewind), then the box holds its text. */
    rewind: async (id: string) => {
      try {
        await input(id, { kind: "rewind" });
      } catch (e) {
        note(id, errText(e));
      }
    },
    /** The session whose link id is `linkId`, if it is in the list. */
    byLink: (linkId: string): SessionRec | null => state.list.find((r) => r.linkId === linkId) ?? null,
    /** Session `id`'s link (`omher://terminal/<id>`), null when it has none. */
    linkOf: (id: string): string | null => {
      const l = rec(id)?.linkId;
      return l ? termLinkUrl(l) : null;
    },
    /** Copy session `id`'s link to the clipboard; false when it has none or the clipboard refused. */
    copyLink: async (id: string): Promise<boolean> => {
      const l = rec(id)?.linkId;
      if (!l) return false;
      try {
        await navigator.clipboard.writeText(termLinkUrl(l));
        window.dispatchEvent(new CustomEvent<string>(LINK_COPIED_EVENT, { detail: id }));
        return true;
      } catch {
        return false;
      }
    },
    /** Session `id` has a terminal in this page load (an ended one keeps its output until it is closed). */
    hasTerm: (id: string) => terms.has(id),
    previewHistory,
    /** Changes each time Restart starts session `id`'s terminal program again. */
    termRun: (id: string) => termRuns.get(id) ?? 0,
    /** The session whose chat has app-store key `key`. */
    byKey: (key: string) => {
      for (const [id, k] of keys) if (k === key) return rec(id) ?? null;
      return null;
    },
    /** The app-store chat key of session `id`'s chat, if it has one. */
    chatKey: (id: string | null) => (id ? (keys.get(id) ?? null) : null),
    /** Hook for system notifications of session chats (the app sets it). */
    setNotify(fn: ((ev: BridgeEvent) => void) | null) {
      notify = fn;
    },
    /** The person opened session `id`: what its row carried for them is seen. */
    seen,
    /** Hook for system notifications of what a session did outside its chat (the app sets it). */
    setNotifyState(fn: ((id: string, n: SessionNote) => void) | null) {
      notifyState = fn;
    },
  };
}

export type SessionsStore = ReturnType<typeof createSessions>;

let singleton: SessionsStore | null = null;
export function getSessions(): SessionsStore {
  if (!singleton) {
    const s = createSessions(getHost(), getStore, accountGroups);
    singleton = s;
    // e2e (mock host only): drive a terminal's foreground CLI the way the shell's event will
    if (typeof window !== "undefined" && !("__TAURI_INTERNALS__" in window)) (window as unknown as { __omherSessions?: SessionsStore }).__omherSessions = s;
    setSessionKeyLookup((id) => s.chatKey(id));
    setTermAskOpen((id) => {
      if (!s.getState().list.some((r) => r.id === id)) return;
      getStore().actions.openSession(id);
      s.focusTerm(id);
    });
    s.setNotify((ev) => notifySessionEvent(ev, getStore().getState()));
    s.setNotifyState((id, n) => notifySessionNote(id, n, getStore().getState()));
    watchAgentStates(s);
  }
  return singleton;
}

export function useSessions(): SessionsState {
  const s = getSessions();
  return useSyncExternalStore(s.subscribe, s.getState, s.getState);
}

/** Follow what each TERMINALS Claude Code or Codex is doing (agentState.ts, rule 58): every running row with one of
 *  them in front (its own CLI, or the one its shell runs), with the conversation it holds. A wait for an approval or
 *  an answer that only the CLI's words tell of (no dialog omher can read on the screen) joins Needs you as a
 *  terminal ask and notifies as one, once, under the same quiet rules (termAsks.ts `notifyTermAsk`); an error, a
 *  limit, a retry and a finished turn notify nothing. Claude Code's list is asked only while omher is in view or may
 *  notify. */
function watchAgentStates(s: SessionsStore): void {
  const host = getHost();
  if (!host.agentState || typeof window === "undefined") return;
  startAgentStatePoll({
    rows: () =>
      s.getState().list.flatMap((r) => {
        if (isRemote(r)) return [];
        const agent = termMarkAgent(r);
        const pty = s.ptyOf(r.id);
        if (r.status !== "running" || pty === null || !agent || !STATE_AGENTS.includes(agent) || !isTerminalRec(s.getState().agents, r)) return [];
        const conversation = isShell(r.agent) ? r.fgSession : r.agent === agent ? r.agentSession : undefined;
        // only a Claude Code omher started itself carries omher's hooks (rule 66); one typed into a Shell row does not
        return [{ id: r.id, pty, agent, ...(conversation ? { conversation } : {}), ...(r.agent === "claude" && agent === "claude" ? { hooks: true, since: termActs.get(r.id).runAt ?? r.startedAt } : {}) }];
      }),
    ask: (asks) => host.agentState!(asks),
    listOk: () => !document.hidden || notifyEnabled(),
    local: (id, now) => {
      const a = termActs.get(id);
      return { screen: screenAskOf(id), working: flowing(a, now), ...(a.beats ? { beats: a.beats } : {}), ...(a.enterAt !== undefined ? { enterAt: a.enterAt } : {}), ...(a.keyAt !== undefined ? { keyAt: a.keyAt } : {}), background: s.getState().list.find((r) => r.id === id)?.background ?? 0 };
    },
    // its last output or key: Claude Code's list is asked less often while there is none (agentState.ts LIST_MAX_MS)
    activity: (id) => {
      const a = termActs.get(id);
      return Math.max(a.lastOut ?? 0, a.keyAt ?? 0, a.enterAt ?? 0);
    },
    changed: (id, st) => {
      // a turn that stopped working (done, waiting, idle): the CLI may have titled the conversation meanwhile
      if (st && st.state !== "working") s.noteSettled(id);
      if (!needsYou(st)) return clearTermAsk(id, "state");
      if (st!.by === "screen") return;
      const r = s.getState().list.find((x) => x.id === id);
      const agent = r ? termMarkAgent(r) : null;
      if (!r || !agent) return;
      const name = `${r.cwd.split(/[\\/]/).filter(Boolean).pop() ?? r.cwd} · ${agentLabel(agent, s.getState().agents)}`;
      const kind = st!.wait === "permission" ? "approve" : "question";
      // a wait its program reported itself (rule 79) says it in the report's own line, when it gave one
      const title = (st!.by === "report" && st!.reason) || tr(kind === "approve" ? "astate.askApprove" : "astate.askQuestion");
      if (setTermAsk(id, { from: "state", agent, kind, title, options: [], name })) {
        const a = termAsks().find((x) => x.session === id);
        if (a) notifyTermAsk(a);
      }
    },
    model: (id, model) => s.noteModel(id, model),
    // the files each CLI edited, for the same-file warning (editOverlap.ts, rule 64): a relative path is taken from the
    // folder its shell last reported, else the one it started in
    editsOk: overlapOn,
    // the hook records of Claude Code rows omher started with its hooks (Settings › Terminal, rule 66)
    hooksOk: () => readTermSettings().claudeHooks,
    edits: (seen, now) =>
      noteEdits(
        seen.map(({ row, edits }) => ({ id: row.id, agent: row.agent, cwd: termActs.get(row.id).cwd ?? s.getState().list.find((r) => r.id === row.id)?.cwd ?? "", edits })),
        now,
      ),
  });
}
