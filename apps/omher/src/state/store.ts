import type { LeadConfig } from "../layout/layoutConfig";
import { shouldNotify } from "../lead/model";
import { enabledUnlessOff, readPreference, saveIfAvailable, saveSwitch } from "../lib/localPrefs";
import type { ChatPreview } from "../preview/chatPreview";
import type { GenuiTaskCard, CodeGraphResult } from "../lib/protocol";
import { MAX_REPLY_EXCERPT } from "../lib/protocol";
// The whole app view model: one reducer, one store, one React hook. UI nodes only read this and call
// its actions; they never edit this file.
import { SESSIONS_ENTRY } from "../sessions/entry";
import { useSyncExternalStore } from "react";
import { BridgeClient, replyUnconfirmed, type BridgeStatus, type OwnerScopeAttestation } from "../lib/bridge";
import { createNoteGate, jobNames, noteFor, sessionNote, sessionRings, showNote, watchMissedNote, windowWatched, type SessionNote } from "../lib/notify";
import { appSounds, soundFor, type SoundBoard } from "../lib/sounds";
import { stripAnsi } from "../lib/ansi";
import { readStored, saveStored } from "../lib/storage";
import { maskSecrets } from "../lib/secrets";
import { chatScrollKey, forgetScroll, loadScroll, roomScrollKey } from "../chat/parts/scrollMemory";
import { attachKind, promptText } from "../chat/parts/attachFiles";
import { COMPUTER_TOOL, computerLine } from "../chat/activity/computerSteps";
import { browserLine, isBrowserSentence } from "../chat/activity/browserSteps";
import { liveVerb } from "../chat/activity/verbs";
import { headline, liveStepLabel } from "../chat/activity/groups";
import { findTokens, toWire } from "../chat/parts/skillTokens";
import { isRemote } from "../peers/peerKey";
import { forBots, parseResume, RESUME_KEY, type ResumeSnap } from "../app/resume";
import { getDraft, roomDraftKey, setDraft, takeRoomDraft } from "../app/drafts";
import { answerOf, pickOf } from "../chat/cards/answers";
import { asksSecret } from "../chat/cards/asksSecret";
import { plainChoice } from "../chat/cards/choices";
import { modeIsKnown, modeKnown, phonePage, remoteOnly, serverMode } from "../app/remote";
import { openModelPicker } from "../lib/modelPickerEvent";
import { heldBack } from "./leave";
import { moveInSidebar } from "./order";
import { createViewUpdates } from "./viewUpdates";
import { setPagePalette } from "../theme/pagePalette";
import { lang, LANG_KEY, readLang, setLang, t as tr, type Key, type Lang } from "../i18n";
import type {
  BridgeError,
  SuggestionProfileState,
  Op,
  OpParams,
  OpResult,
  PlatformsRead,
  Away,
  LinkPlaces,
  ApprovalChoice,
  ApprovalJob,
  Bot,
  BotReady,
  BridgeEvent,
  EventOf,
  ChatOpenResult,
  ClarifyAnswers,
  ClarifyQuestion,
  CronProofRead,
  HelloResult,
  FolderOpenResult,
  FolderResumeResult,
  FolderGitState,
  ModelCurrent,
  ModelOptions,
  ReplyRef,
  Routine,
  BotInfo,
  BotPage,
  TerminalRun,
  Worktree,
  UsageProvider,
  UsageResult,
  WorktreeDiff,
  ShipCommit,
  ShipPr,
  ShipPush,
  ShipState,
  MediaFile,
  SubagentState,
  AskSubagent,
  AttachKind,
  AttachResult,
  AccountCli,
  AccountGroup,
  Skill,
  SlashCommand,
  Automation,
  CatalogResult,
  CloudMachinesResult,
  DeviceDeclaration,
  DeviceRpcError,
  InspectResult,
  OpMap,
  PluginRow,
  AppRun,
  ComputerDriverRun,
  ComputerStatus,
  ComputerToggle,
  BackupChain,
  BackupSet,
  ClarifyLimit,
  ClarifyLimitSet,
  VoiceChatMode,
  VoiceInfo,
  VoiceLiveHistoryMessage,
  VoiceLiveSessionResult,
  LiveSetting,
  LiveExpectation,
  VoiceLiveStatus,
  VoiceSendOptions,
  VoiceSpeech,
  DiffFile,
  PlanItem,
  Msg,
  MessageReply,
  WorkLog,
  LostTurn,
  BotIncoming,
  ProcessDone,
  ExtendedDiffResult,
  FilesReadResult,
  FilesSearchResult,
  FilesTreeResult,
  GitLogResult,
  PrCheckLogResult,
  PrThreadsResult,
  PrViewResult,
  SecureAskFields,
  SecureKind,
  SystemTelemetry,
  TermQueueItem,
} from "../lib/protocol";
import type { AgentRunSummary, CliAgent, NodePr, RunDetail, RunLink, ChatRef } from "../lib/runs";
import type { KanbanBoardRead } from "../lib/kanbanBoard";
import { firstWords, hideSplitBlocks, threadEvent, threadKey, type BotProjectsState, type ThreadOps, type ThreadRow } from "../threads/types";
import { fromCache, localThreadCache, type ThreadCache } from "../threads/listCache";
import { routedMessage, type RouteEvent } from "../threads/route";
import { doneOf, lastHeard, openAskKind, sleptFor, STALL_MS, type LastDone } from "./workStatus";
import { clearPendingDeviceAuthorizesForBot, handleDeviceBridgeEvent, syncUserDeviceDeclaration } from "../lib/userDevice";

export const botHostKey = (bot: Bot) => (bot.host ? JSON.stringify([bot.host.peer, bot.host.host]) : "local");

export type PanelTabId = "details" | "terminal" | "schedule" | "worktrees" | "diff" | "pr" | "files" | "codegraph" | "runs" | "needs" | "her";
export type SessionPanelTabId = "details" | "terminal" | "worktrees" | "diff" | "pr" | "files" | "codegraph" | "runs";
const SESSION_PANEL_TABS: readonly SessionPanelTabId[] = ["details", "terminal", "worktrees", "diff", "pr", "files", "codegraph", "runs"];
export function normalizeSessionTab(tab: PanelTabId): SessionPanelTabId {
  return (SESSION_PANEL_TABS as readonly string[]).includes(tab) ? (tab as SessionPanelTabId) : "runs";
}

// ---- view model types -----------------------------------------------------------------------

export interface Step {
  id: string;
  /** Opaque identity shared by the live call and its saved result. */
  workKey?: string;
  name: string;
  detail: string;
  startedAt: number; // ms
  endedAt?: number; // ms
  ok?: boolean;
  /** Still running when the person pressed Stop (`ok` false, `endedAt` the Stop). */
  stopped?: boolean;
  /** A stopped step the agent later said it finished (Codex runs a command on after Stop): how it ended and when. */
  late?: { ok: boolean; endedAt: number; ms: number };
  /** delegate_task: the dag parts this call handed out (one plain line each in the activity details). */
  dag?: { run: string; node: string }[];
  /** computer_use: Hermes' action (click, capture, type…); `detail` is then the app (rule 52). */
  action?: string;
  /** terminal: the `# comment` its command starts with, as the bridge read it (masked, one line): the step's title. */
  label?: string;
  /** Code point offset of the command after its verified first-line comment. */
  commandAt?: number;
  /** A file edit's change, per file (SESSIONS agents), for the step's diff view. */
  diff?: DiffFile[];
  /** History timestamps are anchors only. Do not infer elapsed time, error output or live screenshots from them. */
  untimed?: boolean;
  /** Measured by Hermes, independent of when the app received the events or opened history. */
  durationMs?: number;
  /** A failed step's reason (rule 57): the end of its result, masked and clipped by the bridge; in memory only.
   *  `errorCut`: earlier text was left out. */
  error?: string;
  errorCut?: boolean;
  /** The step's `error` was dropped: only the newest ERRORS_KEPT failed steps of a chat keep theirs. */
  errorDropped?: boolean;
}

export interface Turn {
  /** Opaque send receipt when Hermes identifies this turn. A goal notice is not its work. */
  admissionKey?: string;
  goalPending?: boolean;
  id: string;
  startedAt: number; // ms
  endedAt?: number; // ms
  outcome?: "done" | "interrupted" | "ended" | "error";
  error?: string;
  /** Latest tool text ("Reading gateway.log") or status text. */
  status: string;
  /** The status came from a tool. Its text can outlive that step or a change of language. */
  toolStatus?: boolean;
  /** Only a prompt-owned status may be cleared when the person answers it. */
  waitingFor?: AskKind;
  steps: Step[];
  skills: string[];
  /** Answer text streamed so far (cleared when the final `message` lands). */
  streaming: string;
  /** Where the current answer segment starts in `streaming`, after sealed progress or the latest tool call. */
  cut?: number;
  /** Last progress note since the latest tool started (may be a clarify preface or a previewed final). */
  lastProgress?: string;
  /** The answer this turn delivered. Command output and clarify prefaces are separate assistant rows. */
  answerId?: string;
  /** Attached to a running bot conversation after the start. Its previous decisions have no response handles. */
  resumed?: { receipts: ReceiptItem[]; label?: string };
  /** The first message the person sent while this turn's answer was already showing: the answer stays above it
   *  (it was read under the answer being written, and is answered next). A message sent before any of the answer
   *  showed is folded into this turn by Hermes (steer), so the answer lands after it as usual. */
  before?: string;
  /** The fan-outs (delegate_task children) this turn started, as Hermes' subagent events tell them. */
  fanouts?: Fanout[];
  /** The agent's own todo list as it last stood in this turn (SESSIONS agents). */
  plan?: PlanItem[];
  /** What the agent thought, when it sends the text (SESSIONS agents); at most THINKING_MAX characters. */
  thinking?: string;
  /** The words written between the last tool call and a `clarify` ask: the question's context, which the cut below
   *  would otherwise drop. Held until the ask arrives, then kept as its own row above the card. */
  askNote?: string;
  /** Ended here because the bridge went away, not by Hermes: the chat's next read says how it really ended. */
  connLost?: boolean;
}

/** One subagent of a fan-out, as its latest event left it. */
export interface SubagentRow {
  id: string;
  index: number;
  goal: string;
  /** Which agent reported it (a session's CLI) and its name or type, when the agent gives them. */
  agent?: string;
  name?: string;
  /** Its recent steps, oldest first (at most SUB_STEPS): what the row shows when opened. A file edit carries its
   *  change per file. */
  steps?: { tool?: string; text: string; diff?: DiffFile[] }[];
  model?: string;
  dag?: { run: string; node: string };
  state: SubagentState;
  tool?: string;
  step?: string;
  summary?: string;
  /** Its own run time when it ended (Hermes'), else counted from `startedAt`. */
  seconds?: number;
  startedAt: number; // ms
  endedAt?: number; // ms
  /** When its last event came (ms): a row still out that nothing moved for a while reads as quiet. */
  lastAt?: number;
}

/** One fan-out of a turn: the children of one delegate_task call. */
export interface Fanout {
  /** The delegation id once Hermes names it; until then a local key. */
  key: string;
  delegation?: string;
  count: number;
  startedAt: number; // ms
  /** When its last event came (ms): a fan-out no event moved for a while is not shown as running. */
  updatedAt: number;
  subs: SubagentRow[];
}

/** Timeline items. `ts` is seconds since epoch so chat rows and away lines sort together. */
export type MessageItem = {
  replyStamp?: string;
  target?: MessageReply;
  filesLost?: boolean;
  kind: "user" | "assistant";
  id: string;
  ts: number;
  text: string;
  /** Saved history belongs to this reply only. Its rows enter the view, never the live event or prompt queues. */
  workLog?: (ActivityItem | ReceiptItem)[];
  /** assistant rows only: the answer to an automation's delivered result, drawn under a "Watch · <name>" line. */
  watch?: { name: string; ts: number };
  /** Finalized with only interim text; keep the note's passive rendering. */
  previewOnly?: boolean;
  /** assistant rows only: the answer to a `/usage` or `/status` the person ran while a turn ran (`chat.command`),
   *  drawn under that command's line. It is no answer of the turn: the typing bubble, the reply quote and the face of
   *  the answer still being written look past it. */
  command?: string;
  /** user rows only: the send failed (text of the bridge error). */
  error?: string;
  /** user rows only, with `error`: the request went out and its answer never came (the link dropped, a timeout), so
   *  Hermes may have the message. A read of the chat that finds it settles the row. */
  unsure?: boolean;
  /** user rows only: sent while a turn ran, and the agent has not taken it yet (`queued`), or Stop threw it away
   *  before the agent read it (`dropped`). */
  wait?: "queued" | "dropped";
  /** user rows only (a bot's main chat or thread): Hermes has it in its own queue and has not started it, because a
   *  turn before it was lost when Hermes stopped mid-turn (`Chat.lost`). It runs once that turn is discarded; until
   *  then it reads "Waiting", never "Read". */
  waiting?: boolean;
  /** user rows only (a bot's main chat): typed while a turn ran, so omher holds it and sends it when the turn ends
   *  (steer queue). Not sent to Hermes yet. */
  held?: boolean;
  /** user rows only, with `held`: typed while a turn runs and being steered into it (messenger style: the bot keeps
   *  working and takes it in). It reads as a plain sent message; a refused or unanswered steer drops this and the
   *  row waits, sent after the turn. */
  autoSteer?: boolean;
  /** user rows only: steered into the running turn (Hermes' `session.steer`) instead of sent as a new turn. */
  steered?: boolean;
  /** Queued is only buffered, not proof of consumption: keep it recoverable until the CLI receipt settles. */
  steerPending?: boolean;
  /** A receipt returned this row unread; a late queued reply must not undo its held fallback. */
  steerLeftover?: boolean;
  /** user rows only: the input id `chat.send` answered for it (a split task card names its message by this id). */
  inputId?: string;
  /** A slash.exec notice is not the goal's first task. Older bridges do not label the notice. */
  goalWait?: "sent" | "notice";
  /** Same opaque admission on the send acknowledgment, queue and saved user row. */
  admissionKey?: string;
  /** user rows only: the bot has it (chat.send went through, its turn started, or Hermes queued the steer), at this
   *  time (ms); 0 when the time is not known. Messenger-style "Read" under the person's last message. A send that
   *  failed, a refused or uncertain steer, or one the turn dropped unread never carries it. */
  readAt?: number;
  /** user rows only, with `steered`: the first line the bot wrote after reading it (the note before its next tool
   *  call, or the answer), so the person sees how it took the steer. */
  steerReply?: string;
  /** user rows only (held): a steer whose answer never came back (the bridge dropped, the bot went offline, a
   *  timeout). Hermes may have taken it, so it is never sent again on its own. */
  steerUnknown?: boolean;
  /** user rows only, with `steerUnknown`: steered in, then Stop ended the turn before it read the text
   *  (Hermes drops an unread steer then): not used, and never sent again on its own. */
  steerUnused?: boolean;
  /** user rows only: sent with "Reply there" (where the person pointed the bot). */
  reply?: { source: string; label: string };
  /** user rows only: files sent with it, shown from the local copies (never read back). */
  files?: SentFile[];
  /** user rows only: the prompt text actually sent when it differs from `text` (files add `@file:` refs). */
  sent?: string;
  /** user rows only: the skills its `$name` tokens called, drawn as pills in the bubble. */
  skills?: string[];
};

/** A file the person sent, as their own bubble shows it. `url` is a blob URL for pictures and video. */
export interface SentFile {
  name: string;
  size: number;
  kind: "image" | "video" | "file";
  url: string | null;
  /** A picture Hermes saved with the row (a chat read back): no bytes here, they come through `media.read`. */
  path?: string;
}

/** The pictures Hermes saved with a row, as its bubble or card shows them. */
const savedFiles = (files: NonNullable<Msg["files"]>): SentFile[] => files.map((f) => ({ name: f.name, size: 0, kind: f.kind, url: null, path: f.path }));

/** One file to send: the Hermes attach call it takes, its bytes, and how the bubble shows it. */
export interface OutFile extends SentFile {
  attach: AttachKind;
  read: () => Promise<string>;
}
export type ActivityItem = { kind: "activity"; id: string; ts: number; turn: Turn };
/** Why an ask stopped waiting without an answer from omher: the gateway timed it out, withdrew it, or it was
 *  answered somewhere else (another Hermes window, Slack). */
export type AskExpiry = "timeout" | "cancelled" | "resolved";
export type ApprovalItem = {
  kind: "approval";
  receiptKey?: string;
  /** The turn that asked, if observed. Never infer ownership from row adjacency. */
  turnId?: string;
  id: string;
  ts: number;
  request_id: string;
  title: string;
  command: string;
  choices: ApprovalChoice[];
  /** Several scheduled jobs on one card: an allow keeps the ones still ticked. */
  jobs?: ApprovalJob[];
  /** The jobs (`index`) the person unticked. Here, not in the card, so a card drawn again never ticks them back. */
  off?: number[];
  /** Its jobs could not be read: only Deny works. */
  denyOnly?: boolean;
  /** The folder the command runs in, when the agent says. */
  cwd?: string;
  /** The plan the agent asks to start on (plan mode), as markdown. */
  plan?: string;
  /** Asked inside a subagent: which one. */
  subagent?: AskSubagent;
  /** Asked while no turn ran in a coding-agent session (a background subagent after the turn's end): no turn's end
   *  closes it. */
  outside?: boolean;
  resolved?: ApprovalChoice;
  expired?: AskExpiry;
};
export type ClarifyItem = {
  kind: "clarify";
  id: string;
  ts: number;
  request_id: string;
  question: string;
  choices?: string[];
  /** Several picks allowed (single question). */
  multi?: boolean;
  /** An interview: every question of the ask (2-5), answered in one card. */
  questions?: ClarifyQuestion[];
  subagent?: AskSubagent;
  outside?: boolean;
  answer?: string;
  /** Interview answers per question id (null = skipped). */
  answers?: ClarifyAnswers;
  expired?: AskExpiry;
  /** An answer is on its way to the bridge, from the chat card or the Needs-you panel: both show it busy. */
  sending?: boolean;
  /** An interview's answers so far, the same in the chat card and the Needs-you panel: each question's pick, and the
   *  questions the panel's steps closed (folded to "question → answer"). */
  draft?: ClarifyDraft;
  /** The one question's id, when the bridge keeps its answer. */
  qid?: string;
  /** The bridge keeps the picks (`clarify.save`): the bot also gets them when time runs out, or only on Submit. */
  saves?: "timeout" | "submit";
  /** When Hermes stops waiting (ms since epoch); absent when the bridge does not know, or there is no limit. */
  until?: number;
  /** Per question (draft key): the pick the bridge has, and its revision. The bridge's is the one that counts. */
  kept?: Record<string, { answer: string | null; rev: number }>;
  /** Per question with a change made here that is still to be saved: the revision the person saw when they began it. A
   *  newer answer of another page then always wins. */
  from?: Record<string, number>;
  /** Questions whose pick on this page did not reach the bridge. It is not sent again by itself. */
  unsaved?: string[];
  /** Time ran out: the picks the bot got, by question id. Absent when that is not known. */
  got?: Record<string, string>;
  /** Time had run out, and the person sent their answers as a message. */
  late?: boolean;
};
/** Rule 121: Hermes asks for a login, a code, a key or a password. What the person types is never here: it goes from
 *  the card's input to the bridge (`respondSecure`). */
export type SecureItem = {
  kind: "secure";
  id: string;
  ts: number;
  request_id: string;
  ask: SecureAskFields;
  /** When Hermes stops waiting (ms since epoch); absent when the bridge does not know. */
  until?: number;
  /** Only a phone hears of it this way: that a bot waits and for which kind. It is answered on the computer. */
  waiting?: true;
  sending?: boolean;
  outcome?: "taken" | "declined" | "unconfirmed";
  expired?: AskExpiry;
};
export type SecureWay = "cloudflare" | "unknown" | "insecure";
export type VaultOp = Extract<Op, `logins.${string}` | `managers.${string}` | `keys.${string}` | "apps.keys" | "apps.add" | "apps.key_set">;
/** Longer than the slowest answer the bridge waits for, so its own word for a failure is the one shown. */
const VAULT_WAIT_MS = 180_000;
/** Why a vault call failed: a code, and never the words of the error. */
export class VaultFail extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}
export type AskKind = "approval" | "clarify" | "secure";
/** One question's pick: chosen labels plus an optional typed "Other" (chat/cards/answers.ts reads it back). */
export interface ClarifyPick {
  chosen: string[];
  other: string;
}
export interface ClarifyDraft {
  picks: Record<string, ClarifyPick>;
  done: string[];
  /** The question whose text field the person is in: what stands there is not an answer yet, and is not saved. */
  typing?: string;
  /** On a phone: the question on the screen, by its place; past the last one, the answers. Never leaves this page. */
  at?: number;
}
export type RoutineItem = {
  kind: "routine";
  id: string;
  ts: number;
  routine_id: string;
  name: string;
  status: string;
  /** Failed runs of this routine folded into this one line, back to back with nothing between them (1 = this run). */
  count?: number;
  /** The first of those runs (`ts` is the latest). */
  since?: number;
};
/** A card for an automation the bot made from this chat (`routine.added`): what, when, where it delivers. */
export type RoutineAddedItem = {
  kind: "routineAdded";
  id: string;
  ts: number;
  routine_id: string;
  name: string;
  schedule: string;
  next_run_at: number | string | null;
  deliver: string;
  origin: { platform: string; place: string } | null;
};
/** A card for a plugin the bot installed from this chat (`plugin.added`). */
export type PluginAddedItem = { kind: "pluginAdded"; id: string; ts: number; name: string; title: string; tools: number; hooks: number };
/** omher set up its Slack briefing for this bot: one gray line, once per bot, with Turn off (the job's pause). */
export type BriefNoticeItem = { kind: "briefNotice"; id: string; ts: number; bot: string };
/** One quiet line from omher itself (e.g. "Switched to Claude #2 (limit on #1)"); never sent to the bot. `detail`: a
 *  second line under it; `notice: "fallback"`: Hermes switched the turn to a backup model (rule 71), kept in the page
 *  only, gone after a reload; `text` is then Hermes' own line, and the title is omher's, translated when shown. */
export type SystemItem = { kind: "system"; id: string; ts: number; text: string; detail?: string; notice?: "fallback" };
/** Hermes' public mid-turn commentary, not part of the answer or the saved message history. */
type ProgressItem = { kind: "progress"; id: string; ts: number; text: string; turnId: string; clarifyContext?: boolean };
/** "→ thread: <title>" under a main-chat answer: the bot opened `thread` (or the person sent a message there). */
export type ThreadLinkItem = { kind: "threadLink"; id: string; ts: number; bot: string; thread: string; title: string };
/** Result of loading a thread without opening it in the main column; `error` is the open failure. */
export type ThreadPeekResult = { ok: true } | { ok: false; error: string };
/** What `threadSend` observed: a confirmed send, a held queue row, an immediate command, or the failure. */
export type ThreadSendResult =
  | { status: "sent" }
  | { status: "queued" }
  | { status: "ran" }
  | { status: "open-failed"; error: string }
  | { status: "failed"; error: string };
/** "Send this to <title>?" under a main-chat answer whose bot thought the person's message belongs in `thread`.
 *  `text` and `files` are that message; nothing is sent until Send there. `done`: what the person chose. `error`: a
 *  file could not go or the send was refused, so nothing was sent; `openError`: the thread could not be opened first, so nothing was sent (Send there tries again). */
export type ThreadRouteItem = {
  kind: "threadRoute";
  id: string;
  ts: number;
  bot: string;
  thread: string;
  title: string;
  text: string;
  files?: SentFile[];
  turnId?: string;
  done?: "sent" | "kept";
  error?: string;
  openError?: string;
};
/** A bot's message to a teammate (`message_agent`, BOUNDARY rule 59), as a card under its step: whom to (`target` as
 *  the bot wrote it, `targetBot` the profile when it is one of this computer's bots), what it says and what it expects
 *  back. `ack` is Hermes' status when the call returned (`queued`; `failed` when nothing was sent, with Hermes' short
 *  `reason`; `ambiguous` when it may not have been delivered), `noWake` an ack after which no completion can wake the
 *  sender, `failed` a step that ended in error, `result` the delivery's outcome once its wake came (or the history said
 *  it; status "" when it came back in a shape the bridge does not read). */
export type BotAskItem = {
  kind: "botAsk";
  id: string;
  ts: number;
  target: string;
  targetBot?: string;
  message: string;
  expectsReply: boolean;
  expecting?: string;
  delivery?: string;
  ack?: string;
  reason?: string;
  noWake?: boolean;
  failed?: boolean;
  result?: { status: string; reply?: string; reason?: string };
};
/** Where the wake of a bot's delivery came in (rule 59): one quiet line ("<Target> answered") before the bot's
 *  follow-up answer, never the notification's text. */
export type BotReplyItem = { kind: "botReply"; id: string; ts: number; delivery: string; status: string; target?: string; targetBot?: string };
/** A teammate's message to this bot (rule 59): drawn as a message from that bot, never as the person's. */
export type BotInItem = {
  kind: "botIn";
  id: string;
  ts: number;
  delivery: string;
  fromName: string;
  fromHandle: string;
  fromBot?: string;
  text: string;
  expectsReply: boolean;
  expecting?: string;
};
/** Background processes of the bot finished (rule 59): one quiet line, never a command or an output. `quiet`: the
 *  turn it opened said nothing new (already reported); `times`: that many such lines in a row, folded into this one. */
export type ProcessDoneItem = { kind: "processDone"; id: string; ts: number; times?: number } & ProcessDone;
/** A thread's first row when the bot opened it from its main chat: the task it handed over (the bot's, drawn as its
 *  card on the left, never the person's bubble) and the person's own words there (`asked`). */
/** `askedId` / `askedInput`: the main-chat message `asked` quotes (Hermes' row id, the input id it was sent with);
 *  `parent`: the main chat's stored id. Only from omher's record (bridge `split_task`), never guessed from words.
 *  `files`: the pictures of that message, which went with the task. */
export type SplitTaskItem = { kind: "splitTask"; id: string; ts: number; task: string; asked?: string; askedId?: string; askedInput?: string; parent?: string; files?: SentFile[] };
const TEAMMATE_KINDS: ReadonlySet<ChatItem["kind"]> = new Set(["botAsk", "botReply", "botIn", "processDone", "splitTask"]);

export type ChatItem =
  | MessageItem
  | ActivityItem
  | ApprovalItem
  | ClarifyItem
  | SecureItem
  | RoutineItem
  | RoutineAddedItem
  | PluginAddedItem
  | SystemItem
  | ProgressItem
  | BriefNoticeItem
  | ThreadLinkItem
  | ThreadRouteItem
  | BotAskItem
  | BotReplyItem
  | BotInItem
  | ProcessDoneItem
  | SplitTaskItem;
/** A historical decision has neither a request ID nor any choices to send back. */
export type ReceiptItem = { kind: "receipt"; id: string; turnId: string; ts: number; command: string; resolved: ApprovalChoice; receiptKey?: string };
export type TimelineItem = ChatItem | ReceiptItem;

/** The chat key of the bot a teammate message names (`ref`, a profile as the bridge that read it knows it), when that
 *  bot is in the sidebar's list of bots: a bot on another computer names its own computer's profiles, so they are
 *  read under the same `<peer>:` as the chat (rule 31). null for a bot omher does not have. */
export function teammateKey(bots: Bot[], chatBot: string, ref?: string): string | null {
  if (!ref) return null;
  const peer = bots.find((b) => b.name === chatBot)?.host?.peer;
  const key = peer ? `${peer}:${ref}` : ref;
  return bots.some((b) => b.name === key) ? key : null;
}

/** `uncertain`: it may not have been delivered; `partial`: some of the bots it was to did not get it; `noWake`: sent,
 *  and no reply will come back to wake the sender; `back`: the wake came in a shape the bridge does not read (the bot's
 *  own answer after it says how it went). */
export type BotAskState = "sent" | "working" | "answered" | "failed" | "expired" | "uncertain" | "partial" | "noWake" | "back";
/** Hermes' delivery statuses that mean the teammate had not answered when the wait ended (tools/bot_mode_dm_outcome.py). */
const DELIVERY_NOT_YET = new Set(["queued", "claimed", "pending"]);
/** How near the teammate's turn starts to the moment its chat took the message, for that turn to be the one answering it. */
const ASK_TURN_SLACK_MS = 5_000;

/** How a bot's message to a teammate stands: by its delivery's outcome once that came; failed when nothing was sent
 *  or the call itself failed; uncertain when Hermes cannot say it was delivered; noWake when no reply can come back;
 *  working while the teammate's own main chat (`target`, when omher has that bot) runs the turn that began when this
 *  delivery reached it (never a later turn, such as one the person started there); sent until then. */
export function botAskState(it: BotAskItem, target?: Chat): BotAskState {
  if (it.result) {
    const s = it.result.status;
    return s === "settled" ? "answered" : s === "" ? "back" : s === "ambiguous" ? "uncertain" : DELIVERY_NOT_YET.has(s) ? "expired" : "failed";
  }
  // Hermes' word on the send first: a result that may have been delivered is also a failed step (it holds an `error`)
  if (it.ack === "failed") return "failed";
  if (it.ack === "ambiguous") return "uncertain";
  if (it.ack === "partial") return "partial";
  if (it.failed) return "failed";
  if (it.noWake) return "noWake";
  const reached = it.delivery ? target?.items.find((i): i is BotInItem => i.kind === "botIn" && i.delivery === it.delivery) : undefined;
  if (reached && target?.turn && Math.abs(target.turn.startedAt - reached.ts * 1000) <= ASK_TURN_SLACK_MS) return "working";
  return "sent";
}

/** A history row that is no message (rule 59) as its timeline item, or null when the bridge's row is not one. */
function teammateItem(m: Msg): ChatItem | null {
  if (m.kind === "bot_ask" && m.bot_ask) {
    const a = m.bot_ask;
    return {
      kind: "botAsk",
      id: m.id,
      ts: m.ts,
      target: a.target,
      ...(a.target_bot ? { targetBot: a.target_bot } : {}),
      message: a.message,
      expectsReply: a.expects_reply !== false,
      ...(a.expecting ? { expecting: a.expecting } : {}),
      ...(a.delivery_id ? { delivery: a.delivery_id } : {}),
      ...(a.status && !a.final ? { ack: a.status } : {}),
      ...(a.reason && !a.final ? { reason: a.reason } : {}),
      ...(a.wake === false ? { noWake: true } : {}),
      ...(a.final ? { result: { status: a.status ?? "", ...(a.reply ? { reply: a.reply } : {}), ...(a.reason ? { reason: a.reason } : {}) } } : {}),
    };
  }
  if (m.kind === "bot_reply" && m.bot_reply) {
    const r = m.bot_reply;
    return {
      kind: "botReply",
      id: m.id,
      ts: m.ts,
      delivery: r.delivery_id,
      status: r.status,
      ...(r.target ? { target: r.target } : {}),
      ...(r.target_bot ? { targetBot: r.target_bot } : {}),
    };
  }
  if (m.kind === "bot_in" && m.bot_in) return botInItem(m.id, m.ts, m.bot_in);
  if (m.kind === "process_done" && m.process_done) return processDoneItem(m.id, m.ts, m.process_done);
  if (m.kind === "split_task" && m.split_task?.task) {
    const t = m.split_task;
    return {
      kind: "splitTask",
      id: m.id,
      ts: m.ts,
      task: t.task,
      ...(t.asked ? { asked: t.asked } : {}),
      ...(t.asked_id ? { askedId: t.asked_id } : {}),
      ...(t.asked_input ? { askedInput: t.asked_input } : {}),
      ...(t.parent ? { parent: t.parent } : {}),
      ...(t.files?.length ? { files: savedFiles(t.files) } : {}),
    };
  }
  return null;
}

function processDoneItem(id: string, ts: number, d: ProcessDone): ProcessDoneItem {
  return {
    kind: "processDone",
    id,
    ts,
    state: d.state,
    ...(typeof d.exit === "number" ? { exit: d.exit } : {}),
    ...(d.subagent ? { subagent: true } : {}),
    ...(typeof d.count === "number" && d.count > 1 ? { count: d.count, failed: typeof d.failed === "number" ? d.failed : 0 } : {}),
    ...(d.quiet ? { quiet: true } : {}),
  };
}

/** Runs of background completions whose turns said nothing new, folded: each run is its first line, `times` long, with
 *  the newest end state. Anything between two of them (a message, a turn that worked) ends the run. */
export function foldQuietWakes(items: ChatItem[]): ChatItem[] {
  let out: ChatItem[] | null = null;
  for (let k = 0; k < items.length; k++) {
    const it = items[k];
    const prev = out ? out[out.length - 1] : items[k - 1];
    if (it.kind === "processDone" && it.quiet && prev?.kind === "processDone" && prev.quiet) {
      // Copy the prefix just once, and only when two lines actually fold.
      const acc: ChatItem[] = out ?? items.slice(0, k);
      const { id: _i, ts: _t, times: _n, ...latest } = it;
      acc[acc.length - 1] = { ...prev, ...latest, id: prev.id, ts: prev.ts, times: (prev.times ?? 1) + (it.times ?? 1) };
      out = acc;
    } else if (out) out.push(it);
  }
  return out ?? items;
}

/** A turn a background completion opened ended saying nothing new (`turn.end` quiet): its line reads already
 *  reported, the turn's activity row goes when it did no work, and a run of such lines folds into one. */
function quietWake(c: Chat, turnId: string, worked: boolean): Chat {
  const at = c.items.findIndex((i) => i.kind === "activity" && i.id === turnId);
  if (at < 0) return c;
  let line = -1;
  for (let k = at - 1; k >= 0; k--) {
    const i = c.items[k];
    if (i.kind === "processDone") {
      line = k;
      break;
    }
    if (i.kind !== "botReply") break;
  }
  if (line < 0) return c;
  const items = c.items
    .map((i, k) => (k === line && i.kind === "processDone" ? { ...i, quiet: true } : i))
    .filter((_, k) => worked || k !== at);
  return withItems(c, foldQuietWakes(items));
}

function botInItem(id: string, ts: number, b: BotIncoming): BotInItem {
  return {
    kind: "botIn",
    id,
    ts,
    delivery: b.delivery_id,
    fromName: b.from_name,
    fromHandle: b.from_handle,
    ...(b.from_bot ? { fromBot: b.from_bot } : {}),
    text: b.text,
    expectsReply: b.expects_reply !== false,
    ...(b.expecting ? { expecting: b.expecting } : {}),
  };
}

/** `item` at the running answer's place (answerSlot), unless the chat already has an item of that id. */
function withItemAtSlot(c: Chat, item: ChatItem): Chat {
  if (c.items.some((i) => i.id === item.id)) return c;
  const slot = answerSlot(c);
  return withItems(c, [...c.items.slice(0, slot), item, ...c.items.slice(slot)]);
}

interface UnobservedEnd {
  at: number;
  answerId?: string;
}

type ModelDecision = {
  status: "deferred" | "refused" | "confirmation_required";
  request_id: string;
  target_model: string;
  target_provider: string;
  message?: string;
};

export type ModelChange = Pick<OpMap["chat.set_model"]["params"], "model" | "provider" | "reasoning" | "restore_default">;
type ModelRestore = OpMap["chat.set_model"]["result"]["restore"];
type ModelRoute = ModelCurrent & { restore?: ModelRestore; reasoning_levels?: string[]; decision?: ModelDecision; decidedAt?: number };

export interface Chat {
  target?: MessageReply;
  /** user / assistant / activity / approval / clarify / routine rows in arrival order. */
  items: ChatItem[];
  /** The user/assistant subset of `items`, as plain messages. */
  messages: { id: string; role: "user" | "assistant"; text: string; ts: number }[];
  turn: Turn | null;
  lastTurn: Turn | null;
  /** A final event can beat the first open reply, before there is a local turn to finish. */
  unobservedEnd?: UnobservedEnd;
  /** Live tools can arrive between a cold snapshot and its reply. Never start a turn from these alone. */
  earlySteps?: Step[];
  model: string;
  provider: string;
  reasoning: string;
  /** What the route sends for `reasoning` when Hermes says so (`reasoning_wire`); "" when it does not. */
  reasoningWire: string;
  /** A queued choice or a decision needing attention, scoped to the picker that requested it. */
  modelDecision?: ModelDecision;
  modelRestore?: ModelRestore;
  modelDecidedAt?: number;
  /** A thread's chat only: the levels its own route sends (`thread.open`, a `chat.set_model` on it). A thread can
   *  run another model than the bot's main chat, whose levels are `models[bot].reasoning_levels`. */
  reasoningLevels?: string[];
  loaded: boolean;
  sessionId: string | null;
  /** Both the bot name and thread id can contain colons. Keep the owner that actually opened the thread. */
  threadOwner?: string;
  /** A retry clears openError before the reply. Only a successful open restores session controls. */
  openedOn?: number;
  /** A gateway restart or replay gap can replace the conversation on the same socket and runtime id. */
  approvalSeq?: number;
  persistent?: boolean;
  persistentNatural?: boolean;
  /** Foreground submits without an optimistic row. Never use this to drive or resume the controller. */
  persistentStarts?: { id: number; key?: string }[];
  turnSeq: number;
  /** Set when chat.open failed (bot offline, gateway refused); the timeline shows it instead of loading forever. */
  openError?: string | null;
  /** A status that came while no turn ran (Hermes says "Resuming interrupted turn…" just before the turn starts):
   *  never shown on its own; a turn that starts within EARLY_STATUS_MS opens with it. */
  early?: { text: string; at: number } | null;
  /** How many messages the person sent or retried here. The timeline goes to its end when it grows: a held message
   *  that goes out later, a steer Hermes takes or a row read back from Hermes is no new press and never counts. */
  sends?: number;
  /** Steer queue (a bot's main chat): the held user rows' ids in the order they go out (head first). */
  queue?: string[];
  /** The id of a held message just sent whose turn has not started yet: nothing else goes out until it does. */
  pendingTurn?: string | null;
  /** The bridge dropped: the chat is re-read (chat.open) before anything held goes out. */
  stale?: boolean;
  /** A restored checkpoint took messages out of the history: when (ms), and the ids of the rows shown then that may
   *  go with them (`ofTurns`). Until a read that started after it said which. */
  restored?: { at: number; shown: Set<string> };
  /** The held row being steered right now: nothing goes out until Hermes answers. */
  steering?: string | null;
  /** Rows steered into the running turn that it has not read yet (no tool step ended and no message came since):
   *  a Stop before then makes Hermes drop them, so they are marked not used. */
  steeredUnread?: string[];
  /** The last steered row the turn consumed, waiting for the bot's first words after it: they start at `from` in the
   *  turn's `streaming` and end at its next tool call (or are the answer). */
  steerAck?: { id: string; from: number } | null;
  /** Turns Hermes lost when it stopped mid-turn (a crash or a kill): the chat is paused, and nothing sent to it runs,
   *  until the person discards them (LostTurnBlock). */
  lost?: LostTurn[];
  /** The screenshots of this chat's browser and computer steps (BOUNDARY rule 53) by step id, oldest first, `n` their
   *  arrival order across all chats: at most SHOTS_KEPT here and SHOTS_TOTAL in all, in memory only, so a reopened
   *  chat's steps have none. */
  shots?: { id: string; url: string; n: number }[];
  /** Latest non-blocking `/btw` side-question answer received for this chat (`btw.answer`, rule 86). */
  btw?: { taskId: string; question: string; text: string; error: string; ts: number };
  /** Monotonic counter bumped on each `chat.reset` so session controls refresh context breakdown. */
  resetSeq?: number;
  /** How the last turn ended, for the done mark (workStatus.ts): unset for a quick reply with no steps. */
  lastDone?: LastDone;
  /** When the running turn last heard any bridge event (ms), for stall detection (workStatus.ts `isStalled`). */
  lastEventAt?: number;
  /** An official candidate for this window's last completed turn, never persisted. */
  suggestion?: string;
  suggestionTurn?: { admission: string; complete: boolean };
  /** The running turn was found on a read (a reconnect), so which step runs is not known: not quiet until its first
   *  event. */
  stepsUnknown?: boolean;
  /** Running notify/watch background processes still waiting to wake this chat (BOUNDARY rule 100). */
  bgWaiting?: number;
  /** Wall-clock ms when `bgWaiting` was last updated from a live event, so stale open snapshots never overwrite it. */
  bgAt?: number;
}

/** The composer's "Reply there" chip: a thread elsewhere the next message points the bot at. */
export interface ReplyChip {
  session_id: string;
  source: string;
  /** "#og-dev" (or the source name when the place is unknown). */
  place: string;
  kind: "thread" | "channel";
}

export type Theme = "system" | "dark" | "light";
/** Colour set for bubbles, links, the brand mark and the accent points (send, badges, live dots).
 *  "hermes" and "amethyst" also redefine surfaces, text and dividers (theme/tokens.css). */
export type Palette = "omh" | "graphite" | "ocean" | "forest" | "sunset" | "rose" | "hermes" | "amethyst";
/** soft = both sides in tinted bubbles (default); solid = your bubble in the accent colour; open = the bot
 *  writes on the page and only your messages are bubbles. */
export type BubbleStyle = "soft" | "solid" | "open";
export const BUBBLE_STYLES: BubbleStyle[] = ["soft", "solid", "open"];
export type TextSize = "small" | "medium" | "large";
export interface Look {
  palette: Palette;
  bubbles: BubbleStyle;
  text: TextSize;
  /** The Plans panel's blobs in the empty room under a short plan (runs/PanelBlobs.tsx). On unless turned off. */
  blobs: boolean;
  /** Ambient snow/stardust aura around the composer when focused, typing, or running (chat/parts/ComposerAura.tsx). */
  aura: boolean;
}
export const PALETTES: Palette[] = ["omh", "graphite", "ocean", "forest", "sunset", "rose", "hermes", "amethyst"];

export interface Ui {
  /** An explicit click only. Never persisted or restored. */
  chatPreview?: ChatPreview;
  panelOpen: boolean;
  panelTab: PanelTabId;
  sessionPanelTab: SessionPanelTabId;
  /** The run the Runs tab shows (a full id, or a dag run name from a chat line); null = the first in its list. */
  runId: string | null;
  /** Where `runId` was asked for; null in a TERMINALS session, whose runs are no bot chat's selection. */
  runLink?: RunLink | null;
  /** The side panel is maximised in place: it takes every pixel right of the sidebar and the chat column folds to 0
   *  (still mounted). Closing the panel restores it. */
  panelMax: boolean;
  /** Text put into a bot's composer for the person to edit and send (never sent by omher). */
  draft: { bot: string; text: string; files?: OutFile[]; n: number } | null;
  theme: Theme;
  look: Look;
  /** "home" = mobile summary overview; "session" = a terminal session (SESSIONS in the sidebar) fills the main column; `session` names it.
   *  "automations", "plugins" and "apps" are the pages of the sidebar's foot. */
  swarmTarget?: import("../swarm/types").SwarmTarget;
  view: "home" | "chat" | "settings" | "session" | "automations" | "plugins" | "apps" | "tasks" | "swarm" | "threads" | "space" | "rooms";
  /** Space selected when `view` is "space" (project id, folder key, or `__no_project__`). */
  spaceId: string | null;
  /** Where a page's back arrow (and Settings' ×) returns: the chat, home, or session the page was opened from. */
  back: "home" | "chat" | "session";
  /** Automations: the job the detail panel shows (`<bot>:<id>`); Plugins: the bot whose plugins the page shows. */
  automation: string | null;
  /** Automations: the bot the list is filtered to when the page opens (a bot page's "Open in Automations"). */
  automationsBot: string | null;
  /** Automations: whether the Activity & proof drawer was requested open (e.g. from Inspect run / Inspect watch). */
  automationsProofOpen: boolean;
  /** Automations: whether the proof link is an approximate timestamp match (from WatchLine) vs exact job_id. */
  automationsProofApprox: boolean;
  /** Automations: approximate watch run unix timestamp (seconds) when opened from WatchLine. */
  automationsProofTs: number | null;
  pluginsBot: string | null;
  /** Apps: the bot whose apps the page shows. */
  appsBot: string | null;
  /** The UI language (Settings › General › Language), saved as `omher.lang`. */
  lang: Lang;
  settingsPage: string;
  /** Sidebar: bots pinned to the top (in pin order). Saved on this computer. */
  pinned: string[];
  /** Bots whose automatic Thread mode is turned off (`omher.threadModeOff`). Absent = ON (default). */
  threadModeOff: string[];
  /** The roster: the bots the sidebar lists, in the order they joined (`omher.roster`). null until the first run of
   *  this build has chosen it (seedRoster). Other profiles on this computer join from the sidebar `+`. */
  roster: string[] | null;
  /** The ask card to scroll to and focus (set by the Needs-you strip and ⌘J); `seq` re-triggers the same one. */
  focusAsk: FocusAsk | null;
  session: string | null;
  /** The thread under `selectedBot` the main column shows (`view` "chat"); null = the bot's main chat. */
  thread: string | null;
  /** In the Kanban layout the board can cover the selected chat until an explicit open. */
  kanbanBoard: boolean;
  /** Hosted Multi-Bot Room selected when `view` is "rooms". */
  roomId: string | null;
  /** Only the current room opened directly from a board card gets a Kanban return bar. */
  roomFromKanban: boolean;
  /** Whether the Create Room card is open inside `view` "rooms". */
  roomsCreating: boolean;
}

export interface FocusAsk {
  bot: string;
  id: string;
  seq: number;
}

export interface AppState {
  conn: BridgeStatus;
  connectionId: number;
  /** One-time upgrade-attested local phone owner scope for the current open socket only. */
  ownerScope: string | null;
  /** True once the current open socket's one-time owner-scope check has settled (or is not opted-in). */
  ownerScopeSettled: boolean;
  hello: HelloResult | null;
  lastError: string | null;
  bots: Bot[];
  /** The bot list has come back from the bridge at least once (`bots.list`); until then an empty `bots` says nothing. */
  botsRead: boolean;
  /** Why this phone page may send no login or code (rule 121), in the bridge's words; null when it may, or when that is not known (an older bridge, a lost link). */
  secureWay: SecureWay | null;
  selectedBot: string | null;
  /** The removed computer whose bot's chat was open: Home (a phone's list) says why it closed. null = none. */
  computerGone: string | null;
  /** The open chat came up without the person asking for it, maybe while they typed in another: its box takes no focus. */
  uninvited: boolean;
  chats: Record<string, Chat>;
  suggestionPending: Record<string, boolean>;
  suggestionProfiles: Record<string, SuggestionProfileRead>;
  unread: Record<string, number>;
  elsewhere: Record<string, Away[]>;
  routines: Record<string, Routine[]>;
  /** Every bot's automations (`automations.list`, read from each profile's cron/jobs.json); null until read. */
  automations: Automation[] | null;
  /** Read-only cron execution/delivery/incident proof (`automations.proof`, rule 95); null until requested. */
  automationsProof: CronProofRead | null;
  /** Hosted Multi-Bot Rooms from Hermes `groups.list` (non-disbanded). */
  rooms: OpMap["rooms.list"]["result"]["rooms"];
  /** Served sibling profiles the gateway can seat in a Multi-Bot Room (`groups.capabilities`). */
  roomsSeatable: string[] | null;
  /** Whether the host gateway advertises `groups.members.update` (Hermes 1.0.0+, rule 89). */
  roomsCanEditMembers: boolean;
  roomsLoaded: boolean;
  /** Hermes Cloud accounts and machines from the local default gateway (`cloud.machines`, rule 88); null until read. */
  cloud: CloudMachinesResult | null;
  cloudLoading: boolean;
  /** Every local bot's messaging platforms (`bots.platforms`, OMH's read-only reader); null until read. */
  platforms: PlatformsRead | null;
  models: Record<string, ModelOptions>;
  /** Per bot: the composer's "Reply there" chip, if any. */
  replyTo: Record<string, ReplyChip | null>;
  /** Per bot: its threads (bridge `thread.list`), newest first; absent until read. At boot the rows saved from the last
   *  listing (threads/listCache.ts) stand in until the bridge answers. */
  threads: Record<string, ThreadRow[]>;
  /** Bots whose `thread.list` failed again after its retries: one quiet line with Retry under the bot row. */
  threadsFailed: Record<string, true>;
  /** Per bot: Hermes projects assigned to that profile (`projects.list` <- `projects.tree`). */
  projects: Record<string, BotProjectsState>;
  /** Per bot: oh-my-her's dedicated separate KakaoTalk companion session id (`her.open`), absent until opened. */
  herSession: Record<string, string>;
  ui: Ui;
}

// ---- activity text --------------------------------------------------------------------------


/** "<Verb> <detail>" for a tool call, the verb in the current language (verbs.ts, the step list's own table); an
 *  unknown tool reads as its name with underscores spaced. A
 *  computer_use call reads as its action in the app (`action`, rule 52): "Clicking in Safari"; a browser call as its
 *  label or action (rule 53). */
export function activityText(name: string, detail: string, action?: string): string {
  if (name === COMPUTER_TOOL) return computerLine(action, detail, true);
  if (isBrowserSentence(name)) return browserLine(name, action, detail, true);
  const verb = liveVerb(name);
  const d = (detail ?? "").trim();
  return d ? `${verb} ${d}` : verb;
}

/** The running line for a turn whose latest step is the last of `steps`: its human label (a `# comment` label, or
 *  the run it belongs to, groups.ts) or "<verb> <detail>". */
function stepStatus(steps: Step[]): string {
  const last = steps[steps.length - 1];
  return liveStepLabel(steps) ?? activityText(last.name, last.detail, last.action);
}

/** The status of a turn found running on open, before any event: shown as "Working…" in the current language. */
export const WORKING = "Working…";
/** The status a turn gets from `thinking`, before any tool or status text. */
export const THINKING = "Thinking…";
/** A held message sent whose turn has not started after this long (a command Hermes answered with no turn) no
 *  longer holds the steer queue. */
export const PENDING_TURN_MS = 15_000;
/** `pendingTurn` of a thread the bot just opened (`split:<thread>`): its task's turn is on its way. */
const SPLIT_WAIT = "split:";
/** Steer errors that are a clear refusal (the gateway answered no): the row is sent normally after the turn. Any
 *  other error (disconnected, bot_offline, timeout, internal) leaves it unknown: Hermes may have taken it. */
const STEER_REFUSED = new Set(["gateway_error", "bad_request"]);
/** A chat.steer with no reply after this long: unknown (Hermes may have taken it), the person decides. */
export const STEER_REPLY_MS = 8_000;
/** A message held behind a turn that has said nothing for this long: the chat is read again (its turn.end may have
 *  been lost); when Hermes runs nothing there, the turn ends here and the message goes out. Only while one is held;
 *  each read that finds the turn still running doubles the wait (a long quiet tool call), up to TURN_QUIET_MAX_MS. */
export const TURN_QUIET_MS = 3_000;
export const TURN_QUIET_MAX_MS = 60_000;
/** Far-out dead-link safety net for a chat or thread read (`chat.open` / `thread.open`). The bridge owns read
 *  lifetime (#3281): it coalesces overlapping opens per chat and answers every read with a result or a definite
 *  `timeout` / `lost` / `bot_offline` within its phase budget (gateway attach up to 60 s + serial 30 s RPCs, or
 *  peer forward up to 240 s). The store trusts that answer and only falls back to this safety net if the link
 *  goes completely silent without closing; a late reply after expiry is still dropped. */
export const CHAT_READ_MS = 300_000;
/** The line a chat that was never read shows when its read is given up (click it again to retry). */
const READ_LOST = "no answer from Hermes";
/** How much of a turn's thinking text is kept (the start; the rest is dropped, never shown cut mid-word). */
export const THINKING_MAX = 20_000;

/** A plan as the agent sent it: rows with text, an unknown status read as pending. */
export function parsePlan(items: unknown): PlanItem[] {
  if (!Array.isArray(items)) return [];
  return items.flatMap((x) => {
    if (!x || typeof x !== "object") return [];
    const { text, status } = x as { text?: unknown; status?: unknown };
    if (typeof text !== "string" || !text.trim()) return [];
    const st = status === "in_progress" || status === "completed" ? status : "pending";
    return [{ text, status: st }];
  });
}

/** Match the bridge limits for terminal previews, including older peers.
 *  Mask the whole line first. Count Unicode code points as the bridge does. */
export function terminalPreview(value: string, limit: number): string {
  const line = maskSecrets(stripAnsi(value).replace(/\s+/gu, " ").replace(/[\p{Cc}\p{Cf}]/gu, "").trim());
  const chars = Array.from(line);
  return chars.length <= limit ? line : chars.slice(0, limit - 1).join("").trimEnd() + "…";
}

/** When a step ended: its start plus Hermes' duration when the end carries one (never after `now`), else `now`. */
export const stepEnd = (s: Step, ms: unknown, now: number) =>
  typeof ms === "number" && Number.isFinite(ms) && ms > 0 ? Math.min(now, s.startedAt + ms) : now;

/** The bridge reserves zero for an unavailable duration. Reject invalid measurements from old or remote peers. */
function measuredDuration(ms: unknown) {
  return typeof ms === "number" && Number.isInteger(ms) && ms > 0 && ms <= 2_147_483_647 ? { durationMs: ms } : {};
}

function finishedStep(s: Step, ev: EventOf<"tool.end">, now: number): Step {
  // A pair of events can arrive together. Keep the clock bounded but display the full measured interval.
  return { ...s, endedAt: stepEnd(s, ev.ms, now), ok: ev.ok, ...(s.workKey ? measuredDuration(ev.ms) : {}) };
}

/** A subsequent read can supply timing for an exact match whose completion the app missed. */
export function withSavedDuration(saved: Step, observed: Step): Step {
  return observed.durationMs === undefined && saved.durationMs !== undefined &&
    saved.workKey && saved.workKey === observed.workKey && saved.name === observed.name
    ? { ...observed, durationMs: saved.durationMs } : observed;
}

/** The live text split for display: when it is the latest tool's text, `code` holds its command or path; a step's
 *  human label (stepStatus) stays whole. */
export function liveLabel(t: Turn): { verb: string; code?: string } {
  const status = t.status || WORKING;
  const last = t.steps[t.steps.length - 1];
  if (last && last.detail && last.name !== COMPUTER_TOOL && !isBrowserSentence(last.name) && status === activityText(last.name, last.detail)) {
    return { verb: activityText(last.name, ""), code: last.detail };
  }
  return { verb: status };
}

/** How many step screenshots (rule 53) one chat keeps, and how many all chats and threads keep together, the newest
 *  each time. Each is at most 5 MB (the bridge's SHOT_MAX, about 6.7 MB as base64 text), so however long the sessions
 *  run the page holds at most 16 × 5 MB = 80 MB of screenshot bytes (about 107 MB of base64 text), 40 MB of it in
 *  one chat. */
export const SHOTS_KEPT = 8;
export const SHOTS_TOTAL = 16;
/** The image types the bridge sends a step screenshot as. */
const SHOT_MIMES = new Set(["image/png", "image/jpeg", "image/gif", "image/webp"]);

/** A chat's screenshots with one more for step `id` (replacing one it had), numbered `n` in arrival order, the
 *  oldest dropped past SHOTS_KEPT. */
export function keptShots(shots: Chat["shots"], id: string, url: string, n = 0): NonNullable<Chat["shots"]> {
  return [...(shots ?? []).filter((s) => s.id !== id), { id, url, n }].slice(-SHOTS_KEPT);
}

/** Every chat with one more screenshot for step `id` in chat `key`, then the oldest across all chats dropped until
 *  SHOTS_TOTAL remain. */
export function withShot(chats: Record<string, Chat>, key: string, id: string, url: string): Record<string, Chat> {
  const all = Object.values(chats).flatMap((c) => c.shots ?? []);
  const n = all.reduce((m, s) => Math.max(m, s.n), 0) + 1;
  const next = { ...chats, [key]: { ...chats[key], shots: keptShots(chats[key].shots, id, url, n) } };
  const kept = Object.values(next).flatMap((c) => c.shots ?? []);
  if (kept.length <= SHOTS_TOTAL) return next;
  const cut = kept.map((s) => s.n).sort((a, b) => a - b)[kept.length - SHOTS_TOTAL];
  for (const [k, c] of Object.entries(next)) if (c.shots?.some((s) => s.n < cut)) next[k] = { ...c, shots: c.shots.filter((s) => s.n >= cut) };
  return next;
}

// The unfinished line starts at nextLine. An open fence hides everything from its opening line.
// Only an append can reuse these offsets. Tool calls, sealed progress, edits and replacement turns
// get fresh objects with no inherited cursor. The cache holds no link to any earlier turn.
type AnswerPreview = { nextLine: number; open: number; shown: string };
const previews = new WeakMap<Turn, AnswerPreview>();

// A delta only replaces the activity item. Its immutable output array therefore still has
// no progress seal for this segment. A seal, a history replacement or any other change to
// the rows gets a new array and must check the history again.
const unsealed = new WeakMap<ChatItem[], string>();

function streamDelta(chat: Chat, text: string, segment?: string): Chat {
  if (!chat.turn) return chat;
  if (segment && unsealed.get(chat.items) !== segment &&
      chat.items.some((item) => item.kind === "progress" && item.id === segment)) return chat;
  const next = patchTurn(chat, (turn) => appendDelta(turn, text));
  if (segment) unsealed.set(next.items, segment);
  return next;
}

function thinking(chat: Chat, text = ""): Chat {
  if (!chat.turn) return chat;
  const had = chat.turn.thinking ?? "";
  const kept = typeof text === "string" && text && had.length < THINKING_MAX ? (had + text).slice(0, THINKING_MAX) : had;
  if (chat.turn.status && kept === had) return chat;
  return patchTurn(chat, (t) => ({ ...t, ...(t.status ? {} : { status: THINKING }), ...(kept ? { thinking: kept } : {}) }));
}

function appendDelta(turn: Turn, text: string): Turn {
  const next = { ...turn, streaming: turn.streaming + text };
  const preview = previews.get(turn);
  if (preview) previews.set(next, preview);
  return next;
}

function wholeLines(text: string, cut: number, previous?: AnswerPreview): AnswerPreview {
  let nextLine = previous?.nextLine ?? cut;
  let open = previous?.open ?? -1;
  for (let end = text.indexOf("\n", nextLine); end >= 0; end = text.indexOf("\n", nextLine)) {
    if (/^\s*(```|~~~)/.test(text.slice(nextLine, end))) open = open < 0 ? nextLine : -1;
    nextLine = end + 1;
  }
  if (previous && nextLine === previous.nextLine) return previous;
  return { nextLine, open, shown: text.slice(cut, open < 0 ? nextLine : open).trim() };
}

/** The whole lines after the last tool call or progress seal, excluding an unfinished code block. */
export function answerSoFar(t: Turn): string {
  const previous = previews.get(t);
  const cut = t.cut ?? 0;
  // A thread marker can straddle chunks. Check from the beginning of the unfinished line.
  // Once one occurs, the split parser needs the entire segment (including any enclosing fence).
  if (t.streaming.includes("omher-thread", previous?.nextLine ?? cut)) {
    return wholeLines(hideSplitBlocks(t.streaming.slice(cut).trimStart()), 0).shown;
  }
  const preview = wholeLines(t.streaming, cut, previous);
  previews.set(t, preview);
  return preview.shown;
}

/** Whether a running turn has something for its activity line to say: a tool or skill ran, or the bot sent a
 *  status of its own. Before that (only thinking) the chat shows the typing bubble instead of the line. */
export function turnHasActivity(t: Turn): boolean {
  return t.steps.length > 0 || t.skills.length > 0 || !!(t.status && t.status !== THINKING && t.status !== WORKING) || !!t.plan?.length || !!t.thinking;
}

// ---- state helpers --------------------------------------------------------------------------

const emptyChat = (): Chat => ({
  items: [],
  messages: [],
  turn: null,
  lastTurn: null,
  model: "",
  provider: "",
  reasoning: "",
  reasoningWire: "",
  loaded: false,
  sessionId: null,
  turnSeq: 0,
});

const DEFAULT_LOOK: Look = { palette: "omh", bubbles: "soft", text: "small", blobs: true, aura: true };

/** The stored look; the colour set it names is in force from here on (a terminal's theme reads it). */
function readLook(): Look {
  const look = storedLook();
  setPagePalette(look.palette);
  return look;
}

function storedLook(): Look {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem("omher.look") : null;
    const v = raw ? (JSON.parse(raw) as Partial<Look>) : {};
    return {
      palette: PALETTES.includes(v.palette as Palette) ? (v.palette as Palette) : DEFAULT_LOOK.palette,
      bubbles: BUBBLE_STYLES.includes(v.bubbles as BubbleStyle) ? (v.bubbles as BubbleStyle) : DEFAULT_LOOK.bubbles,
      text: v.text === "medium" || v.text === "large" ? v.text : "small",
      blobs: v.blobs !== false,
      aura: v.aura !== false,
    };
  } catch {
    return { ...DEFAULT_LOOK };
  }
}

function readList(key: string): string[] {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(key) : null;
    const v: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

/** The saved roster, or null when this computer has none yet (a fresh install, or omher before the roster). */
function readRoster(): string[] | null {
  try {
    if (typeof localStorage === "undefined" || localStorage.getItem(ROSTER_KEY) === null) return null;
  } catch {
    return null;
  }
  return readList(ROSTER_KEY);
}

export const ROSTER_KEY = "omher.roster";

/** The waits before thread.list is asked again after a failure (two retries, then the failed line). */
export const THREAD_RETRY_MS = [800, 2_000] as const;

/** The first roster (no `omher.roster` yet): the bot saved for resume, then the pinned bots that still exist; with
 *  neither, the default profile (else the first bot). Bots the person hid from the old sidebar never enter it. */
export function seedRoster(bots: readonly Bot[], resumeBot: string | null, pinned: readonly string[], hidden: readonly string[]): string[] {
  const ok = (n: string | null): n is string => !!n && !hidden.includes(n) && bots.some((b) => b.name === n);
  const out: string[] = [];
  for (const n of [resumeBot, ...pinned]) if (ok(n) && !out.includes(n)) out.push(n);
  if (out.length) return out;
  const shown = bots.filter((b) => !hidden.includes(b.name));
  const first = shown.find((b) => b.is_default) ?? shown.find((b) => b.name === "default") ?? shown[0] ?? bots[0];
  return first ? [first.name] : [];
}

function saveList(key: string, v: string[]): void {
  saveIfAvailable(key, () => JSON.stringify(v));
}

export function readTheme(): Theme {
  try {
    const v = typeof localStorage !== "undefined" ? localStorage.getItem("omher.theme") : null;
    if (v === "dark" || v === "light" || v === "system") return v;
  } catch {
    /* no storage */
  }
  return "system";
}

export function initialState(): AppState {
  return {
    conn: "closed",
    connectionId: 0,
    ownerScope: null,
    ownerScopeSettled: false,
    hello: null,
    lastError: null,
    bots: [],
    botsRead: false,
    secureWay: null,
    selectedBot: null,
    computerGone: null,
    uninvited: false,
    chats: {},
    suggestionPending: {},
    suggestionProfiles: {},
    unread: {},
    elsewhere: {},
    routines: {},
    automations: null,
    automationsProof: null,
    rooms: [],
    roomsSeatable: null,
    roomsCanEditMembers: false,
    roomsLoaded: false,
    cloud: null,
    cloudLoading: false,
    platforms: null,
    models: {},
    replyTo: {},
    threads: {},
    threadsFailed: {},
    projects: {},
    herSession: {},
    ui: {
      panelOpen: false,
      panelTab: "details",
      sessionPanelTab: "runs",
      runId: null,
      panelMax: false,
      draft: null,
      theme: readTheme(),
      look: readLook(),
      view: "chat",
      spaceId: null,
      back: "chat",
      settingsPage: "general",
      pinned: readList("omher.pinned"),
      threadModeOff: readList("omher.threadModeOff"),
      roster: readRoster(),
      focusAsk: null,
      session: null,
      thread: null,
      roomId: null,
      roomFromKanban: false,
      kanbanBoard: false,
      roomsCreating: false,
      automation: null,
      automationsBot: null,
      automationsProofOpen: false,
      automationsProofApprox: false,
      automationsProofTs: null,
      pluginsBot: null,
      appsBot: null,
      lang: readLang(),
    },
  };
}

function withItems(chat: Chat, items: ChatItem[]): Chat {
  const messages = items
    .filter((i): i is MessageItem => i.kind === "user" || i.kind === "assistant")
    .map((i) => ({ id: i.id, role: i.kind, text: i.text, ts: i.ts }));
  return { ...chat, items, messages };
}

/** Hermes' own switch sentence without its leading warning sign and "Model fallback:" or "Provider fallback:" label
 *  (the same status kind); nothing else is cut. */
export const fallbackDetail = (text: string): string =>
  text.trim().replace(/^⚠️?\s*/u, "").replace(/^(Model|Provider) fallback:\s*/i, "");

/** A row a chat keeps where Hermes switched its turn to a backup model (rule 71), one per switch: Hermes' line and
 *  sentence; the title is translated when the row is shown, so a language change reaches it. */
export const fallbackNotice = (text: string, now: number, n: number): SystemItem => ({
  kind: "system",
  id: `fallback-${now}-${n}`,
  ts: now / 1000,
  text: text.trim(),
  detail: fallbackDetail(text),
  notice: "fallback",
});

export const WAIT_LABEL: Record<AskKind, Key> = { approval: "live.waitApproval", clarify: "live.waitAnswer", secure: "live.waitSecure" };

function waitingStatus(waitingFor: AskKind, language = lang()) {
  return { waitingFor, status: tr(WAIT_LABEL[waitingFor], undefined, language), toolStatus: false };
}

/** The person answered a card: the running turn's "Waiting for approval / your answer" goes back to what the turn
 *  was doing (its latest step), or to the plain working line, unless another card still waits. */
function doneWaiting(c: Chat): Chat {
  const t = c.turn;
  if (!t?.waitingFor) return c;
  const remaining = openAskKind(c);
  if (remaining) return patchTurn(c, (x) => ({ ...x, ...waitingStatus(remaining) }));
  const last = t.steps[t.steps.length - 1];
  const toolStatus = !!last && last.endedAt === undefined;
  return patchTurn(c, (x) => ({ ...x, waitingFor: undefined, status: toolStatus ? stepStatus(t.steps) : t.resumed ? tr("live.continuing") : "", toolStatus }));
}

/** The agent took back the person's last message: it and everything after it leave the chat. */
function rewind(c: Chat, persistedOnly = false): Chat {
  let at = -1;
  for (let i = c.items.length - 1; i >= 0; i--) {
    const it = c.items[i];
    if (it.kind === "user" && (!persistedOnly || (!it.held && !it.error))) {
      at = i;
      break;
    }
  }
  if (at < 0) return c;
  return { ...withItems(c, c.items.slice(0, at)), lastTurn: c.turn ? c.lastTurn : null };
}

/** How long a status that came before its turn still opens that turn (Hermes sends it right before). */
const EARLY_STATUS_MS = 5_000;

function newTurn(chat: Chat, bot: string, now: number, status = "", owner?: Pick<Turn, "admissionKey" | "goalPending">): [Chat, Turn] {
  const seq = chat.turnSeq + 1;
  const turn: Turn = { id: `${bot}-t${seq}`, startedAt: now, status, steps: [], skills: [], streaming: "", ...owner };
  const item: ActivityItem = { kind: "activity", id: turn.id, ts: now / 1000, turn };
  return [{ ...chat, items: [...chat.items, item], turn, turnSeq: seq }, turn];
}

// Activity rows never contribute to chat.messages. Keep that projection (and its objects) intact on every
// streamed chunk. The live row is usually last, but a queued message or an ask can follow it.
function patchTurn(chat: Chat, fn: (t: Turn) => Turn): Chat {
  if (!chat.turn) return chat;
  const turn = fn(chat.turn);
  for (let index = chat.items.length - 1; index >= 0; index--) {
    const row = chat.items[index];
    if (row.kind !== "activity" || row.id !== turn.id) continue;
    const items = chat.items.slice();
    items[index] = { ...row, turn };
    return { ...chat, items, turn };
  }
  return { ...chat, turn };
}

/** Applies `fn` to the turn of activity item `id`, wherever it is (the running turn, the last one, or older). */
function patchTurnById(chat: Chat, id: string, fn: (t: Turn) => Turn): Chat {
  let next: Turn | null = null;
  const items = chat.items.map((i) => (i.kind === "activity" && i.id === id ? { ...i, turn: (next = fn(i.turn)) } : i));
  if (!next) return chat;
  return {
    ...chat,
    items,
    turn: chat.turn?.id === id ? next : chat.turn,
    lastTurn: chat.lastTurn?.id === id ? next : chat.lastTurn,
  };
}

const SUB_DONE: SubagentState[] = ["done", "failed", "cancelled"];
/** How many of a subagent's own steps its row keeps. */
export const SUB_STEPS = 8;
export const subagentEnded = (s: Pick<SubagentRow, "state">) => SUB_DONE.includes(s.state);

/** A subagent's steps with the step `ev` names: a new one is added (the oldest dropped past SUB_STEPS); the same
 *  step said again (an edit that has run) takes its final change. */
function withStep(steps: NonNullable<SubagentRow["steps"]>, ev: EventOf<"subagent">): NonNullable<SubagentRow["steps"]> {
  const diff = Array.isArray(ev.diff) ? ev.diff.filter((f) => f && typeof f.path === "string" && Array.isArray(f.lines)) : [];
  const last = steps.at(-1);
  if (last && last.text === ev.step) return diff.length ? [...steps.slice(0, -1), { ...last, diff }] : steps;
  return [...steps, { tool: ev.tool, text: ev.step ?? "", ...(diff.length ? { diff } : {}) }].slice(-SUB_STEPS);
}

/** A subagent event into its fan-out. A fan-out is named by its delegation id once Hermes gives one; the turn that
 *  already shows that delegation takes the event. Otherwise the running turn takes it, and with none running, the
 *  latest turn whose fan-out holds that subagent still out, else the latest turn that ran a delegate_task (a
 *  background fan-out outlives its turn). An event no turn can take (the chat opened afterwards) is left to Plans. */
function withSubagent(chat: Chat, ev: EventOf<"subagent">, now: number): Chat {
  const acts = [...chat.items.filter((i): i is ActivityItem => i.kind === "activity")].reverse();
  const byDeleg = (t: Turn) => !!ev.delegation && !!t.fanouts?.some((f) => f.delegation === ev.delegation);
  const outHere = (t: Turn) => !!t.fanouts?.some((f) => f.subs.some((s) => s.id === ev.id && !subagentEnded(s)));
  const target =
    acts.find((i) => byDeleg(i.turn))?.id ??
    chat.turn?.id ??
    acts.find((i) => outHere(i.turn))?.id ??
    acts.find((i) => i.turn.steps.some((s) => s.name === "delegate_task"))?.id;
  if (!target) return chat;
  return patchTurnById(chat, target, (t) => {
    const fanouts = [...(t.fanouts ?? [])];
    // its fan-out by delegation id; a subagent id is matched only inside a fan-out with no other delegation id
    let fi = fanouts.findIndex(
      (f) => (!!ev.delegation && f.delegation === ev.delegation) || (f.subs.some((s) => s.id === ev.id) && (!f.delegation || !ev.delegation)),
    );
    // a first event names no delegation yet: it joins the newest fan-out still filling with that many children
    if (fi < 0) fi = fanouts.findIndex((f) => !f.delegation && f.count === ev.count && f.subs.length < f.count && !f.subs.some((s) => s.index === ev.index));
    if (fi < 0) {
      fanouts.push({ key: ev.delegation ?? `${t.id}-f${fanouts.length}`, count: ev.count, startedAt: now, updatedAt: now, subs: [] });
      fi = fanouts.length - 1;
    }
    const f = fanouts[fi];
    const old = f.subs.find((s) => s.id === ev.id);
    const ended = SUB_DONE.includes(ev.state);
    const row: SubagentRow = {
      ...(old ?? { id: ev.id, startedAt: now }),
      lastAt: now,
      index: ev.index,
      goal: ev.goal || old?.goal || "",
      state: old && subagentEnded(old) && !ended ? old.state : ev.state,
      ...(ev.model ? { model: ev.model } : {}),
      ...(ev.agent ? { agent: ev.agent } : {}),
      ...(ev.name ? { name: ev.name } : {}),
      ...(ev.step ? { steps: withStep(old?.steps ?? [], ev) } : {}),
      ...(ev.dag ? { dag: ev.dag } : {}),
      // the step line is the current tool's; it goes when the child ends (its result line takes its place)
      ...(ev.step !== undefined ? { step: ev.step, tool: ev.tool } : {}),
      ...(ended ? { endedAt: old?.endedAt ?? now, summary: ev.summary, seconds: ev.seconds, step: undefined, tool: undefined } : {}),
    } as SubagentRow;
    const subs = old ? f.subs.map((s) => (s.id === ev.id ? row : s)) : [...f.subs, row].sort((a, b) => a.index - b.index);
    fanouts[fi] = { ...f, subs, updatedAt: now, count: Math.max(f.count, ev.count), ...(ev.delegation ? { delegation: ev.delegation } : {}) };
    return { ...t, fanouts };
  });
}

/** Closes the running turn (if any) and moves it to lastTurn. A step still open when the person stopped the turn
 *  reads as stopped, not as finished. */
function endTurn(chat: Chat, now: number, outcome: NonNullable<Turn["outcome"]>, error?: string, mark = true): Chat {
  if (!chat.turn) return chat;
  // the done mark (workStatus.ts): a quick reply with no steps leaves none, and clears an older one; a turn this app
  // stopped seeing (the bridge dropped) leaves the old mark as it was
  const lastDone = mark ? doneOf(chat.turn, now, outcome) : chat.lastDone;
  const stop = outcome === "interrupted";
  const patched = patchTurn(chat, (t) => ({
    ...t,
    endedAt: now,
    outcome,
    ...(error ? { error } : {}),
    steps: t.steps.map((s) => (s.endedAt ? s : { ...s, endedAt: now, ...(stop ? { ok: false, stopped: true } : {}) })),
  }));
  return { ...patched, lastTurn: patched.turn, turn: null, lastDone, lastEventAt: undefined, stepsUnknown: undefined };
}

/** The end of a step the person stopped, reported after its turn was over (Codex's command ran on): the stopped
 *  step, in whichever turn holds it, says it kept running and how it ended. Any other step end outside its turn
 *  is dropped. */
function lateStepEnd(chat: Chat, ev: EventOf<"tool.end">, now: number): Chat {
  const held = [...chat.items]
    .reverse()
    .find((i): i is ActivityItem => i.kind === "activity" && i.turn.steps.some((s) => s.id === ev.tool_id && s.stopped && !s.late));
  if (!held) return chat;
  return patchTurnById(chat, held.id, (t) => ({
    ...t,
    steps: t.steps.map((s) => (s.id === ev.tool_id ? { ...s, late: { ok: ev.ok, endedAt: now, ms: ev.ms > 0 ? ev.ms : now - s.startedAt } } : s)),
  }));
}

/** How many failed steps of one chat keep their error text (rule 57), the newest each time. Each is at most 16 KB
 *  (the bridge's STEP_ERROR_BYTES), so one chat holds at most 20 × 16 KB = 320 KB of it however long it runs: enough
 *  for the last few turns that went wrong (a turn that fails rarely fails more than a handful of steps), while an
 *  older step says its text is no longer kept. */
export const ERRORS_KEPT = 20;

/** The chat with `error` dropped from every failed step but the newest ERRORS_KEPT (in item order, then step order);
 *  a step that lost it is marked `errorDropped`. */
export function keptErrors(chat: Chat): Chat {
  const failed: [string, string][] = [];
  for (const i of chat.items) if (i.kind === "activity") for (const s of i.turn.steps) if (s.error !== undefined) failed.push([i.id, s.id]);
  if (failed.length <= ERRORS_KEPT) return chat;
  const drop = new Map<string, Set<string>>();
  for (const [turn, step] of failed.slice(0, failed.length - ERRORS_KEPT)) drop.set(turn, (drop.get(turn) ?? new Set()).add(step));
  let next = chat;
  for (const [turn, ids] of drop)
    next = patchTurnById(next, turn, (t) => ({
      ...t,
      steps: t.steps.map((s) => (ids.has(s.id) ? (({ error: _e, errorCut: _c, ...rest }) => ({ ...rest, errorDropped: true }))(s) : s)),
    }));
  return next;
}

/** A failed step's reason as its end gave it (rule 57): text only, on a failed step only. */
const stepError = (ev: EventOf<"tool.end">): Pick<Step, "error" | "errorCut"> =>
  !ev.ok && typeof ev.error === "string" && ev.error.trim() ? { error: ev.error, ...(ev.error_cut === true ? { errorCut: true } : {}) } : {};

function touchChat(state: AppState, bot: string, fn: (c: Chat) => Chat): AppState {
  const chat = state.chats[bot] ?? emptyChat();
  return { ...state, chats: { ...state.chats, [bot]: fn(chat) } };
}

/** The selected bot's chat the person has open on screen: its open thread's (`fold:<bot>:<thread>`), else its main chat;
 *  null when another view (Home, Rooms, Settings, Tasks, Sessions, etc.) or the Kanban board covers it. */
function openChatKey(state: AppState): string | null {
  if (state.ui.view !== "chat" || state.ui.kanbanBoard) return null;
  const bot = state.selectedBot;
  return bot && state.ui.thread ? threadKey(bot, state.ui.thread) : bot;
}

/** The SESSIONS chat on screen (a folder chat's `fold:<bot>:<session>`, an agent's `agent:<id>`), or null. */
const sessionChatShown = (state: AppState) => (state.ui.view === "session" ? (sessionKeyOf?.(state.ui.session) ?? null) : null);

function bumpUnread(state: AppState, bot: string): AppState {
  // the chat on screen counts nothing: with a thread open that is the thread, so its bot's main chat counts again
  if (bot === openChatKey(state) || bot === sessionChatShown(state)) return state;
  return { ...state, unread: { ...state.unread, [bot]: (state.unread[bot] ?? 0) + 1 } };
}

/** The selected bot's chat is on the screen again as it was left: what came meanwhile is read. */
function backInChat(state: AppState): AppState {
  const key = state.ui.view === "chat" ? openChatKey(state) : null;
  return key && state.unread[key] ? { ...state, unread: { ...state.unread, [key]: 0 } } : state;
}

/** Where the running turn's answer goes: right before the message the person sent while that answer was already
 *  showing (`Turn.before`: it reads under the answer, as in a messenger, and is answered next), else at the end. */
export function answerSlot(chat: Chat): number {
  const id = chat.turn?.before;
  const at = id ? chat.items.findIndex((i) => i.kind === "user" && i.id === id) : -1;
  return at < 0 ? chat.items.length : at;
}

/** Insert `extra` rows into `base` by ts, after the last row whose ts is <= theirs. */
function mergeByTs(base: ChatItem[], extra: ChatItem[]): ChatItem[] {
  if (!extra.length) return base;
  // Ordinary reopens interleave a sorted history with sorted retained events. Take server rows
  // first on ties. Reordered rows (e.g. a steer) still need the original last-match rule below.
  const ordered = (rows: ChatItem[]) => rows.every((r, i) => i === 0 || rows[i - 1].ts <= r.ts);
  if (ordered(base) && ordered(extra)) {
    const merged: ChatItem[] = [];
    let index = 0;
    for (const r of extra) {
      while (index < base.length && base[index].ts <= r.ts) merged.push(base[index++]);
      merged.push(r);
    }
    while (index < base.length) merged.push(base[index++]);
    return merged;
  }
  const out = [...base];
  for (const r of extra) {
    let idx = out.length;
    while (idx > 0 && out[idx - 1].ts > r.ts) idx -= 1;
    out.splice(idx, 0, r);
  }
  return out;
}

/** "slack:C1:1794.5" + "#og-dev" -> { source: "slack", label: "#og-dev" }. */
export function replyOf(ref: ReplyRef): { source: string; label: string } {
  return { source: ref.target.split(":")[0] || "elsewhere", label: ref.label };
}

/** The chip for an away session, or null when it has no thread to reply in. */
export function replyChipFor(a: Away): ReplyChip | null {
  if (!a.reply_target) return null;
  const parts = a.reply_target.split(":");
  const source = parts[0] || a.source;
  const name = SOURCE_NAMES[source] ?? source;
  return { session_id: a.id, source, place: a.place?.trim() || name, kind: parts.length >= 3 ? "thread" : "channel" };
}
const SOURCE_NAMES: Record<string, string> = { slack: "Slack", discord: "Discord", telegram: "Telegram" };

/** `since`: when the chat.open request went out. A turn that started or ended after that is newer than the reply's
 *  `running`, which then changes nothing: the live events are the truth for it. */
/** A thread chat's route levels after an answer about its model (`thread.open`, a `chat.set_model` on it): the
 *  answer's own; from a bridge that sends none, the ones the chat had while it stays on the same model and provider,
 *  else none (another route's levels would offer what this one does not send; the picker then falls back). */
function routeLevels(chat: Chat, said: { model: string; provider: string; reasoning_levels?: string[] }): string[] | undefined {
  if (said.reasoning_levels?.length) return said.reasoning_levels;
  return chat.model === said.model && chat.provider === said.provider ? chat.reasoningLevels : undefined;
}

/** What a send with files reads as in the history: the typed words, without the attach calls' stand-in lines. */
const typedOf = (sent: string) =>
  sent.split("\n").filter((l) => !/^\[User attached image: [^\n\]]*\]$/.test(l.trim())).join("\n").trim();

const STEER_CLOCKS_S = 5;

/** Resolve each saved row at most once. Reserve stable identities before matching older bridges' text,
 *  or a new send with the same caption can take an older row's picture and read receipt. */
function matchSends(items: ChatItem[], server: MessageItem[], byId: Map<string, MessageItem>): Map<MessageItem, MessageItem> {
  const matched = new Map<MessageItem, MessageItem>();
  const sent = items.filter((i): i is MessageItem => i.kind === "user" && !i.held);
  const lost = items.filter((i): i is MessageItem => i.kind === "user" && !!i.held && !!i.steerUnknown);
  if (!sent.length && !lost.length) return matched;
  const available = new Set(server.filter((s) => s.kind === "user"));
  const admissions = new Map<string, MessageItem>();
  for (const row of available) if (row.admissionKey) admissions.set(row.admissionKey, row);
  const claim = (i: MessageItem, s: MessageItem | undefined) => {
    if (!s || i.target?.request !== s.target?.request || (i.admissionKey && s.admissionKey && i.admissionKey !== s.admissionKey)) return;
    if (available.delete(s)) matched.set(i, s);
  };
  for (const i of sent) claim(i, i.target ? server.find(m => m.target?.request === i.target?.request) : byId.get(i.id));
  for (const i of sent) {
    if (matched.has(i)) continue;
    if (i.admissionKey) claim(i, admissions.get(i.admissionKey));
    if (!matched.has(i) && i.id.startsWith("q-")) claim(i, byId.get("s-" + i.id.slice(2)));
  }
  for (const i of sent) {
    if (matched.has(i) || (i.error && !i.unsure) || !(i.id.startsWith("local-") || i.waiting || i.id.startsWith("q-") || i.id.startsWith("s-"))) continue;
    const wire = i.sent ?? i.text;
    const typed = i.files?.length ? typedOf(wire) : undefined;
    let closest: MessageItem | undefined;
    for (const row of available) {
      if (row.target || i.target) continue;
      if ((i.admissionKey && row.admissionKey) || row.ts < i.ts - 120) continue;
      if (row.text !== wire && !(row.files?.length && row.text === typed)) continue;
      if (!closest || Math.abs(row.ts - i.ts) < Math.abs(closest.ts - i.ts)) closest = row;
    }
    claim(i, closest);
  }
  // A steer whose answer was lost: Hermes may have saved it, as a steer or (unread at the turn's end) as the next prompt,
  // and several waiting ones as one row joined by line breaks. Only a saved row that no other row here accounts for counts,
  // and none saved before the steer was typed (but for the clocks of a phone and a computer): somebody else's same words
  // must not make an undelivered message read as sent. Where that is in doubt it stays unknown, with its draft.
  for (const row of lost.length ? available : []) {
    const text = row.text.trim();
    const wire = (i: MessageItem) => (i.sent ?? i.text).trim();
    for (let a = 0; a < lost.length; a++) {
      let b = a;
      let joined = wire(lost[a]);
      while (joined !== text && text.startsWith(`${joined}\n`) && b + 1 < lost.length) joined += `\n${wire(lost[++b])}`;
      if (joined !== text || lost.slice(a, b + 1).some((i) => row.ts < i.ts - STEER_CLOCKS_S)) continue;
      for (const i of lost.splice(a, b - a + 1)) matched.set(i, row);
      break;
    }
  }
  return matched;
}

/** History carries only confirmed completions. The anchor is not a measured start or duration. */
function savedSteps(log: WorkLog, at: number): Step[] {
  return log.steps.map((s) => ({
    id: s.id, workKey: s.id, name: s.name, detail: s.name === "terminal" ? terminalPreview(s.detail, 160) : s.detail,
    ...(s.command_at && s.command_at > 0 ? { commandAt: s.command_at } : {}),
    startedAt: at, endedAt: at, untimed: true, ...measuredDuration(s.ms),
    ...(s.label ? { label: terminalPreview(s.label, 60) } : {}),
    ...(s.action ? { action: s.action } : {}),
    ...(typeof s.ok === "boolean" ? { ok: s.ok } : {}),
  }));
}

function savedReceipts(log: WorkLog, turnId: string, anchor: string, ts: number): ReceiptItem[] {
  return log.approvals.map(({ choice, command, receipt_key }, index) => ({
    kind: "receipt", id: `receipt-${anchor}-${index}`, turnId, ts, resolved: choice, command,
    ...(receipt_key ? { receiptKey: receipt_key } : {}),
  }));
}

function savedWork(m: Msg): (ActivityItem | ReceiptItem)[] | undefined {
  const log = m.work_log;
  if (!log || m.role !== "assistant") return;
  const id = `history-${m.id}`;
  const at = m.ts * 1000;
  const rows: (ActivityItem | ReceiptItem)[] = [];
  if (log.steps.length) {
    const steps = savedSteps(log, at);
    rows.push({ kind: "activity", id, ts: m.ts, turn: {
      id, answerId: m.id, startedAt: at, endedAt: at, outcome: "done", status: "", skills: [], streaming: "", steps,
    } });
  }
  rows.push(...savedReceipts(log, id, m.id, m.ts));
  return rows.length ? rows : undefined;
}

/** Older bridges gave streamed replies only a local id. Match each new saved row at most once, in
 *  order, excluding previously known rows even when the bot repeated the same words. */
function streamedAnswers(items: ChatItem[], server: Pick<MessageItem, "kind" | "id" | "text">[]): Map<string, string> {
  const pairs = new Map<string, string>();
  const streamed = items.filter((i): i is MessageItem => i.kind === "assistant" && /-t\d+-a$/.test(i.id));
  if (!streamed.length) return pairs;
  const known = new Set(items.filter((i) => i.kind === "assistant").map((i) => i.id));
  const fresh = new Map<string, string[]>();
  for (let k = server.length - 1; k >= 0; k--) {
    const m = server[k];
    if (m.kind !== "assistant" || known.has(m.id)) continue;
    const text = m.text.trim();
    const ids = fresh.get(text) ?? [];
    ids.push(m.id);
    fresh.set(text, ids);
  }
  for (const i of streamed) {
    const id = fresh.get(i.text.trim())?.pop();
    if (id) pairs.set(i.id, id);
  }
  return pairs;
}

/** Only update the reply to this resumed turn. A normal reopen could also replace a newer
 *  prompt, mark a new turn finished, or change what the user has typed since the read began. */
function resumedAnswer(chat: Chat, turn: Turn | UnobservedEnd, messages: Msg[]): Chat {
  if (!turn.answerId) return chat;
  const crossed = "at" in turn;
  const at = crossed ? -1 : chat.items.findIndex((i) => i.kind === "activity" && i.turn === turn);
  if (crossed ? chat.unobservedEnd !== turn || chat.stale : at < 0) return chat;
  const replies = messages.filter((m) => m.role === "assistant" && !m.kind);
  let id = turn.answerId;
  if (!crossed && id === `${turn.id}-a`) {
    const ids = streamedAnswers(chat.items, replies.map((m) => ({ kind: m.role, id: m.id, text: m.text })));
    id = ids.get(id) ?? id;
  }
  const msg = replies.find((m) => m.id === id);
  if (!msg) return chat;
  const reply: MessageItem = {
    kind: "assistant", id, text: msg.text, ts: msg.ts,
    ...(msg.watch ? { watch: msg.watch } : {}),
    ...(msg.work_log ? { workLog: savedWork(msg) } : {}),
  };
  const items = chat.items.slice();
  const prior = items.findIndex((i) => i.kind === "assistant" && i.id === turn.answerId);
  if (prior >= 0) items[prior] = reply;
  else if (crossed) return withItems(chat, mergeByTs(items, [reply]));
  else {
    // The final text was delivered while the app was closed. Keep later turns and held rows below it.
    const next = items.findIndex((i, k) => k > at && (i.kind === "activity" || (i.kind === "user" && !i.steered && !i.autoSteer)));
    items.splice(next < 0 ? items.length : next, 0, reply);
  }
  const updated = withItems(chat, items);
  return crossed || id === turn.answerId ? updated : patchTurnById(updated, turn.id, (t) => ({ ...t, answerId: id }));
}

/** The ids of the rows that are part of some turn. Not a message that is held, was refused or waits in Hermes' queue,
 *  not an ask still open, and not what omher or a routine said beside the turns. */
const ofTurns = (items: ChatItem[]) => items.flatMap((i) =>
  (i.kind === "user" && (i.held || i.error || i.waiting)) || i.kind === "routine" || i.kind === "briefNotice" ||
  (i.kind === "system" && !i.notice) || ((i.kind === "approval" || i.kind === "clarify" || i.kind === "secure") && askOpen(items, i))
    ? [] : [i.id]);

function applyOpened(chat: Chat, opened: ChatOpenResult, now: number, bot: string, since = Infinity, botChat = true): Chat {
  // rows that are no message (rule 59: a teammate card, its reply line, a teammate's message, a finished process)
  // take their place among the messages and nothing else below reads them
  const res = opened.messages.some((m) => m.kind) ? { ...opened, messages: opened.messages.filter((m) => !m.kind) } : opened;
  const server: MessageItem[] = res.messages.map((m) => ({
    kind: m.role,
    id: m.id,
    ts: m.ts,
    text: m.text,
    ...(m.work_log ? { workLog: savedWork(m) } : {}),
    ...(m.reply_stamp ? { replyStamp: m.reply_stamp } : {}),
    ...(m.message_reply ? { target: m.message_reply } : {}),
    ...(m.reply_to ? { reply: replyOf(m.reply_to) } : {}),
    ...(m.watch ? { watch: m.watch } : {}),
    ...(m.steered && m.role === "user" ? { steered: true, ...(m.steer_reply ? { steerReply: m.steer_reply } : {}) } : {}),
    ...(m.queued && m.role === "user" ? { waiting: true } : {}),
    ...(m.admission_key && m.role === "user" ? { admissionKey: m.admission_key } : {}),
    ...(m.files?.length && m.role === "user" ? { files: savedFiles(m.files) } : {}),
  }));
  // a reopened chat: a row of the person's with any bot row after it reached the bot (read at that row's time; a
  // steer at the time of the bot's first words after it); in a turn still running, its last row did too
  // Walk back once for the next answer. Indexing in reverse keeps the first match on duplicate ids.
  const byId = new Map<string, MessageItem>();
  let nextAnswer: MessageItem | undefined;
  let lastUser: MessageItem | undefined;
  for (let k = server.length - 1; k >= 0; k--) {
    const m = server[k];
    if (chat.items.length) byId.set(m.id, m);
    if (m.kind === "assistant") nextAnswer = m;
    else if (!m.waiting) {
      lastUser ??= m;
      const steerAt = res.messages[k]?.steer_read;
      if (nextAnswer || steerAt) m.readAt = (steerAt ?? nextAnswer?.ts ?? 0) * 1000;
    }
  }
  if (res.running && lastUser && lastUser.readAt === undefined) lastUser.readAt = 0;
  const teammates = new Map<string, ChatItem>();
  for (const m of opened.messages) {
    const it = m.kind ? teammateItem(m) : null;
    if (it) teammates.set(m.id, it);
  }
  let k = 0;
  const serverAll: ChatItem[] = opened.messages.flatMap((m): ChatItem[] => {
    if (!m.kind) return [server[k++]];
    const it = teammates.get(m.id);
    return it ? [it] : [];
  });
  // the transcript's last row: a row still in Hermes' queue (`waiting`) is not part of it and says nothing about
  // which local rows the transcript already holds
  const transcript = server.filter((m) => !(m.kind === "user" && m.waiting));
  const lastServerTs = transcript.length ? transcript[transcript.length - 1].ts : 0;
  const streamed = streamedAnswers(chat.items, server);
  const sends = matchSends(chat.items, server, byId);
  // A reply already confirmed by a snapshot fell outside the window or was rolled back. Drop
  // its retained display rows too. This says nothing about live turns or still-pending requests.
  const removed = new Set(chat.items.flatMap((i) => i.kind === "assistant" && i.workLog && !byId.has(i.id) ? [i.id] : []));
  const removedTurns = new Set(removed.size ? chat.items.flatMap((i) =>
    i.kind === "activity" && i.turn.outcome === "done" && i.turn.answerId && removed.has(i.turn.answerId) ? [i.id] : []) : []);
  // the first read after a restored checkpoint: of the rows noted at the restore, a message of the person below the
  // history's last row (or the task a thread began with) was taken out, with all after it. What stands before that
  // message (a card under the answer that stays) stays. By row, not time: the clocks may differ.
  const takenOut = new Set<string>();
  const counts = !!chat.restored && since >= chat.restored.at;
  if (counts) {
    const after: string[] = [];
    for (let at = chat.items.length - 1; at >= 0; at--) {
      const i = chat.items[at];
      if (!chat.restored?.shown.has(i.id)) continue;
      if ((i.kind === "user" ? sends.get(i) : byId.get(i.id) ?? teammates.get(i.id)) || streamed.has(i.id)) break;
      after.push(i.id);
      if (i.kind === "user" || i.kind === "splitTask") for (const id of after.splice(0)) takenOut.add(id);
    }
    // a question saved with a later time than its turn's start stands below that turn's steps
    for (const i of chat.items) if (i.kind === "activity" && i.turn.answerId && takenOut.has(i.turn.answerId)) takenOut.add(i.id);
  }
  const keep = chat.items.filter((i) => {
    if (takenOut.has(i.id)) return false;
    if (i.kind === "activity" && removedTurns.has(i.id)) return false;
    if (i.kind === "approval" && i.turnId && i.resolved && removedTurns.has(i.turnId)) return false;
    // what the live events drew of a teammate message (rule 59): the history's copy replaces it, and what it covers
    // a thread's task card from Hermes' queue, before its row was saved (`s-<admission>`): this read says it again
    // while still unsaved, else the saved row's card replaced it; kept, it was a second card for the same task
    if (i.kind === "splitTask" && i.id.startsWith("s-")) return false;
    if (TEAMMATE_KINDS.has(i.kind)) return !teammates.has(i.id) && i.ts >= lastServerTs;
    if (i.kind === "progress" && i.clarifyContext) {
      // A clarify preface is the one progress row that the bridge also projects into history.
      const started = chat.items.find((row) => row.id === i.turnId)?.ts ?? i.ts;
      return !server.some((s) => s.kind === "assistant" && s.ts >= started && sameProgressText(s.text, i.text));
    }
    if (i.kind !== "user" && i.kind !== "assistant") return true;
    const twin = i.kind === "user" ? sends.get(i) : byId.get(i.id);
    if (i.kind === "user" && i.held && !twin) return true; // not sent, or a steer nobody knows about: the person decides
    if (twin) {
      if (i.kind === "user" && i.readAt !== undefined && twin.readAt === undefined && !twin.waiting) twin.readAt = i.readAt;
      // a row the last read already matched to the person's send keeps what only this app has: its pictures, and the
      // text as typed with its skill tokens. History carries neither, so every later read used to drop them and the
      // picture the person sent vanished from the chat on the next re-read (a background notice, a reconnect)
      if (i.kind === "user" && i.steerPending) twin.steerPending = true;
      if (i.kind === "user" && i.inputId) twin.inputId = i.inputId;
      if (i.kind === "user" && i.admissionKey) twin.admissionKey = i.admissionKey;
      // one of several steers saved as one row does not stand for the whole row
      if (i.kind === "user" && (i.files || i.sent || i.skills) && (!i.held || (i.sent ?? i.text).trim() === twin.text.trim()))
        Object.assign(twin, { text: i.text, ...(i.sent ? { sent: i.sent } : {}), ...(i.files ? { files: i.files } : {}), ...(i.skills ? { skills: i.skills } : {}) });
      return false;
    }
    // the words before a question, kept live above its card: the history now carries that row too (bridge
    // `_turn_answers`), so the local copy goes once the server has it
    if (i.kind === "assistant" && i.id.startsWith("clarify-note-")) {
      const said = i.text.trim();
      return !server.some((s) => s.kind === "assistant" && s.text.trim() === said);
    }
    // a streamed turn's answer the app kept at turn.end (`<turn>-a`, Hermes sent no final message): once the history
    // has the saved row with the same words, that row is the answer and the local copy goes (it was drawn twice)
    if (i.kind === "assistant" && (i.workLog || streamed.has(i.id))) return false;
    if (i.id.startsWith("local-") || (i.kind === "user" && i.error)) return true;
    // A pending admission not listed by this read has left the queue. Its saved row, when present,
    // already took the local picture and input id through matchSends.
    if (i.kind === "user" && (i.waiting || i.id.startsWith("q-") || i.id.startsWith("s-"))) return false;
    return i.ts >= lastServerTs;
  });
  // A read started before the picker heard a decision may still report the previous route.
  const sameSession = !chat.sessionId || chat.sessionId === res.session_id;
  const staleRoute = sameSession && (chat.modelDecidedAt ?? -Infinity) >= since;
  let next: Chat = {
    ...withItems(chat, foldQuietWakes(mergeByTs(serverAll, keep))),
    target: sameSession ? chat.target : undefined,
    unobservedEnd: chat.unobservedEnd && chat.unobservedEnd.at >= since ? chat.unobservedEnd : undefined,
    // a read that was out at the restore may give the rows shown then their saved ids
    restored: counts || !chat.restored ? undefined : { ...chat.restored, shown: new Set([...chat.restored.shown, ...ofTurns(serverAll)]) },
    ...(chat.lastTurn && (removedTurns.has(chat.lastTurn.id) || takenOut.has(chat.lastTurn.id)) ? { lastTurn: null, lastDone: undefined } : {}),
    modelRestore: sameSession && (staleRoute || chat.modelDecision?.status === "deferred") ? chat.modelRestore : undefined,
    modelDecision: sameSession ? chat.modelDecision : undefined,
    model: staleRoute ? chat.model : res.model,
    provider: staleRoute ? chat.provider : res.provider,
    reasoning: staleRoute ? chat.reasoning : res.reasoning,
    reasoningWire: staleRoute ? chat.reasoningWire : res.reasoning_wire ?? "",
    reasoningLevels: staleRoute ? chat.reasoningLevels : routeLevels(chat, res),
    loaded: true,
    earlySteps: undefined,
    sessionId: res.session_id,
    persistent: res.persistent,
    persistentStarts: sameSession ? chat.persistentStarts : undefined,
    persistentNatural: res.persistent_natural,
    stale: false,
    lost: res.lost ?? [],
  };
  if (streamed.size) {
    for (const i of keep) {
      if (i.kind !== "activity" || !i.turn.answerId) continue;
      const answerId = streamed.get(i.turn.answerId);
      if (answerId) next = patchTurnById(next, i.id, (t) => ({ ...t, answerId }));
    }
  }
  // A cold read and this chat's first live events can cross. Never attach the snapshot to
  // a different run or replace a turn that was already being observed when we asked.
  const sameTurn = Math.max(next.lastTurn?.endedAt ?? -Infinity, next.unobservedEnd?.at ?? -Infinity) < since;
  const overlap = !chat.loaded && next.turn && (since === Infinity || next.turn.startedAt >= since);
  if (res.running && sameTurn && (!next.turn || (botChat && overlap))) {
    // a turn found running on a read (a reconnect, a reopen). Only when the turn the outage cut off had a tool step
    // still running (stopped by the drop) may that tool still run: then it is not quiet until its first event. A silent
    // model turn keeps its quiet clock, from the reopen, so a stuck model still reads as quiet.
    const toolCut = !!next.lastTurn?.connLost && next.lastTurn.steps.some((st) => st.stopped && !st.late);
    // An approval may arrive live before the reply that establishes its running turn.
    // Only bind unowned bot prompts from this first read, never older or independent asks.
    const earlyAsks = botChat && !chat.loaded && !next.turn && since !== Infinity
      ? next.items.filter((i): i is ApprovalItem => i.kind === "approval" && !i.turnId && !i.outside && !i.subagent &&
        !i.plan && !i.expired && i.ts >= since / 1000 && i.ts <= now / 1000)
      : [];
    if (!next.turn) {
      const start = earlyAsks.length ? earlyAsks[0].ts * 1000 : now;
      next = { ...newTurn(next, bot, start, WORKING)[0], ...(toolCut ? { stepsUnknown: true } : {}) };
      if (earlyAsks.length) {
        const turnId = next.turn!.id;
        const items = next.items.filter((i) => i.kind !== "approval" || !earlyAsks.includes(i));
        next = withItems(next, [...items, ...earlyAsks.map((i) => ({ ...i, turnId }))]);
      }
    }
    if (botChat) {
      const work = res.active_work;
      const early = chat.earlySteps?.filter((s) => since === Infinity || s.startedAt >= since) ?? [];
      const waiting = openAskKind(next);
      next = patchTurn(next, (t) => {
        const live = [...early, ...t.steps];
        const status = overlap ? t.status
          : chat.early && chat.early.at >= Math.max(since, early.at(-1)?.startedAt ?? 0) ? chat.early.text : "";
        const label = !waiting && !live.length && !status && res.active_label ? headline(terminalPreview(res.active_label, 60)) : undefined;
        const prior = work ? savedSteps(work, now) : [];
        const observed = new Map(live.map((step) => [step.workKey ?? step.id, step]));
        const steps = prior.map((s) => {
          const match = observed.get(s.id);
          if (!match) return s;
          observed.delete(s.id);
          // A completed snapshot can cross a late live start. Never make a confirmed result run again.
          return match.endedAt !== undefined ? withSavedDuration(s, match) : { ...s, id: match.id };
        });
        return {
          ...t,
          status: status || (live.length ? stepStatus(live) : label || tr("live.continuing")),
          toolStatus: status ? t.toolStatus : !!live.length,
          ...(waiting ? waitingStatus(waiting) : {}),
          steps: [...steps, ...observed.values()],
          resumed: { label, receipts: work ? savedReceipts(work, t.id, t.id, now / 1000) : [] },
        };
      });
    }
  } else if (!res.running && next.turn && next.turn.startedAt < since) {
    next = endTurn(next, now, "done");
  }
  // the running turn's live line sits under the last message steered into it (owner rule: a steered row moves the live
  // block under it). mergeByTs put it back at the turn's start time, above those messages, so every re-read mid-turn
  // (a background notice, a reconnect) made the dots and the activity line jump up and then down again
  if (next.turn) {
    const live = next.items.findIndex((i) => i.kind === "activity" && i.id === next.turn!.id);
    let steer: string | undefined;
    for (let k = live + 1; live >= 0 && k < next.items.length; k++) {
      const i = next.items[k];
      if (i.kind === "user" && (i.steered || i.autoSteer)) steer = i.id;
    }
    if (steer) next = liveBeside(next, steer, 1);
  }
  // the turn the bridge's outage cut off here finished meanwhile: Hermes runs nothing, lost no turn, and the last row
  // is the bot's answer to THIS turn (written after it started, or right after the person's row that started it; an
  // older answer is the previous turn's, when Hermes has not saved this turn's message). It ended as done, not as
  // "Connection to Hermes lost"; the steps it cut off returned, they were not stopped
  const cut = next.lastTurn;
  const said = res.messages.filter((m) => !m.queued);
  const answer = said.at(-1);
  const asked = said.slice(0, -1).reverse().find((m) => m.role === "user");
  const at = cut ? chat.items.findIndex((i) => i.kind === "activity" && i.id === cut.id) : -1;
  const prompt = [...chat.items.slice(0, Math.max(at, 0))].reverse().find((i): i is MessageItem => i.kind === "user");
  const ours =
    !!cut &&
    !!answer &&
    (answer.ts * 1000 >= cut.startedAt || (!!asked && !!prompt && (asked.id === prompt.id || asked.text === (prompt.sent ?? prompt.text))));
  if (!res.running && !res.lost?.length && !next.turn && cut?.connLost && answer?.role === "assistant" && ours) {
    next = patchTurnById(next, cut.id, (x) => ({
      ...x,
      answerId: answer.id,
      outcome: "done",
      error: undefined,
      connLost: undefined,
      steps: x.steps.map((s) => (s.stopped && s.endedAt === x.endedAt ? { ...s, ok: undefined, stopped: undefined } : s)),
    }));
    // its done mark, as a normal end leaves it: ended when the answer was written (else when the outage cut it)
    const end = answer.ts * 1000 >= cut.startedAt ? answer.ts * 1000 : (cut.endedAt ?? now);
    next = { ...next, lastDone: doneOf(cut, end, "done") };
  }
  // Do not let a stale chat.open / thread.open snapshot overwrite a live turn or bg event received after `since`.
  if (!next.turn && (chat.bgAt ?? 0) < since) {
    const bgWaiting = opened.running ? 0 : Math.max(0, opened.bg_waiting ?? 0);
    if (bgWaiting > 0) next = { ...next, bgWaiting, lastDone: undefined };
    else if (next.bgWaiting) next = { ...next, bgWaiting: 0 };
  }
  return next;
}

// ---- reducer --------------------------------------------------------------------------------

export type Action =
  | { type: "conn"; status: BridgeStatus; now?: number; ownerScope?: string | null; ownerScopeSettled?: boolean }
  | { type: "owner.scope"; scope: string | null; settled: boolean }
  /** The machine woke from sleep: each running turn's quiet clock starts at `now` (silence while asleep is not news). */
  | { type: "woke"; now: number }
  | { type: "chat.failed"; bot: string; message: string }
  | { type: "chat.retried"; bot: string }
  | { type: "hello"; hello: HelloResult }
  | { type: "error"; message: string | null }
  | { type: "bots"; bots: Bot[] }
  | { type: "secure.way"; way: SecureWay | null }
  | { type: "select"; bot: string; keepView?: boolean; restoring?: boolean }
  | { type: "ui.kanbanBoard"; show: boolean }
  | { type: "chat.restored"; bot: string; now: number; before: ChatItem[] }
  | { type: "chat.opened"; bot: string; res: ChatOpenResult; now: number; since?: number; thread?: boolean; threadOwner?: string; approvalSeq?: number; previewOnly?: boolean }
  | { type: "chat.persistent"; bot: string; session: string; present: boolean }
  | { type: "persistent.submit"; bot: string; session: string; id: number; phase: "begin" | "settle"; key?: string }
  | { type: "chat.resumedAnswer"; bot: string; turn: Turn | UnobservedEnd; messages: Msg[] }
  /** Automation answers that came in while omher was closed (or not attached): `count` more unread. */
  | { type: "watch.missed"; bot: string; count: number }
  | {
      type: "local.user";
      bot: string;
      id: string;
      text: string;
      now: number;
      target?: MessageReply;
      filesLost?: boolean;
      reply?: { source: string; label: string };
      files?: SentFile[];
      sent?: string;
      skills?: string[];
      /** Typed while a turn ran: held in the steer queue, not sent yet. */
      held?: boolean;
      /** Held, and steered into the running turn at once: it joins that turn, so the answer is not kept above it. */
      steer?: boolean;
      /** Restored from sessionStorage after reload: no send of the person's (no chime, no jump to the end). */
      silent?: boolean;
      /** Sent into Hermes' queue behind the running turn: that turn's answer stays above it, as for a held one. */
      queued?: boolean;
    }
  | { type: "target.set"; bot: string; target?: MessageReply }
  | { type: "reply.set"; bot: string; chip: ReplyChip | null }
  | { type: "suggestion.drop"; bot: string }
  | { type: "suggestion.profile.state"; bot: string; entry: SuggestionProfileRead; invalidate?: boolean }
  | QueueAction
  | { type: "send.failed"; bot: string; id: string; error: string; unsure?: boolean }
  | { type: "send.retry"; bot: string; id: string }
  /** chat.send went through: the bot has the message (its "Read" mark). */
  | { type: "send.ok"; bot: string; id: string; now: number; paused?: boolean; inputId?: string; admissionKey?: string }
  /** A chat's lost turns are now these (a folder chat after its Discard, which is not read again). */
  | { type: "chat.lost"; bot: string; lost: LostTurn[] }
  | { type: "event"; ev: BridgeEvent; now: number }
  | { type: "approval.invalidate"; bot: string; previousSeq?: number }
  | { type: "approval.resolved"; bot: string; request_id: string; choice: ApprovalChoice; include?: number[] }
  | { type: "approval.job"; bot: string; request_id: string; index: number; on: boolean }
  | { type: "secure.sending"; bot: string; request_id: string; on: boolean }
  | { type: "secure.settled"; bot: string; request_id: string; outcome: NonNullable<SecureItem["outcome"]> }
  | { type: "clarify.resolved"; bot: string; request_id: string; answer: string; answers?: ClarifyAnswers }
  | { type: "clarify.late"; bot: string; request_id: string }
  | { type: "clarify.kept"; bot: string; request_id: string; key: string; answer: string | null; rev: number; mine?: { sent: string | null; saved: boolean } }
  | { type: "clarify.unsaved"; bot: string; request_id: string; key: string }
  | { type: "clarify.sending"; bot: string; request_id: string; on: boolean }
  | { type: "clarify.draft"; bot: string; request_id: string; draft: ClarifyDraft }
  | { type: "elsewhere"; bot: string; sessions: Away[] }
  | { type: "routines"; bot: string; routines: Routine[] }
  | { type: "automations"; automations: Automation[] }
  | { type: "automations.proof"; proof: CronProofRead }
  | { type: "rooms.loaded"; rooms: OpMap["rooms.list"]["result"]["rooms"]; seatable?: string[]; canEditMembers?: boolean }
  | { type: "cloud.loading"; loading: boolean }
  | { type: "cloud.loaded"; cloud: CloudMachinesResult }
  | { type: "platforms"; platforms: PlatformsRead }
  | {
      type: "ui.automations";
      job?: string | null;
      bot?: string | null;
      openProof?: boolean;
      proofApprox?: boolean;
      approxTs?: number | null;
    }
  | { type: "ui.plugins"; bot?: string | null }
  | { type: "ui.apps"; bot?: string | null }
  | { type: "ui.tasks" }
  | { type: "ui.swarm"; run?: string; ticket?: string }
  | { type: "ui.threads" }
  | { type: "ui.space"; id: string }
  | { type: "ui.home"; computerGone?: string }
  | { type: "ui.workspace" }
  | { type: "ui.rooms"; roomId?: string | null; create?: boolean; fromKanban?: boolean }
  | { type: "ui.lang"; lang: Lang }
  | { type: "models"; bot: string; options: ModelOptions }
  | { type: "model.set"; bot: string; current: ModelRoute }
  /** A thread's own model changed (`chat.set_model` with its `session`): that thread's chat only. */
  | { type: "thread.model"; bot: string; thread: string; current: ModelRoute }
  | { type: "ui.panel"; open?: boolean }
  | { type: "ui.chatPreview"; target: ChatPreview }
  | { type: "ui.panelTab"; tab: PanelTabId }
  | { type: "ui.run"; run: string | null; from?: ChatRef }
  | { type: "ui.panelMax"; open: boolean; tab?: PanelTabId }
  | { type: "ui.draft"; bot: string; text: string; files?: OutFile[] }
  | { type: "ui.theme"; theme: Theme }
  | { type: "ui.look"; look: Partial<Look> }
  | { type: "ui.settings"; page?: string }
  | { type: "ui.closeSettings" }
  /** `unread`: the row gets a mark, unless that chat is on screen. */
  | { type: "system.note"; bot: string; text: string; now: number; unread?: boolean }
  | { type: "ui.pin"; bot: string; on: boolean }
  | { type: "ui.threadMode"; bot: string; on: boolean }
  | { type: "ui.roster"; roster: string[] }
  /** A sidebar row moved (drag or ⌥↑/⌥↓): the pin list and roster in their new order. */
  | { type: "ui.order"; pinned: string[]; roster: string[] }
  | { type: "ui.focusAsk"; bot: string; id: string }
  | { type: "ui.session"; id: string | null }
  /** After a restart: the panel, Plans view and open session as they were (resume.ts). */
  | { type: "ui.restore"; ui: Pick<Ui, "panelOpen" | "panelTab" | "runId" | "runLink"> & { runsFull: boolean; session: string | null } }
  /** Drop a chat that is gone for good (a closed SESSIONS chat): its open asks go with it. */
  | { type: "chat.forget"; bot: string }
  /** A SESSIONS chat ended with `error`: its last turn, failed with that same reason, no longer repeats it (the
   *  Ended line above the composer says it once, beside Restart). */
  | { type: "turn.reasonMoved"; bot: string; error: string }
  /** A bot's threads as `thread.list` read them (rows the app already holds keep their live title and time). */
  | { type: "threads"; bot: string; threads: ThreadRow[] }
  /** The rows saved from the last listing, for the bots not read yet in this run (boot, before any thread.list). */
  | { type: "threads.cached"; threads: Record<string, ThreadRow[]> }
  /** A bot's thread.list failed after its retries (true), or was read again (false). */
  | { type: "threads.failed"; bot: string; failed: boolean }
  /** Per-bot Hermes project list read from `projects.list` (`projects.tree`). */
  | { type: "projects"; bot: string; data: BotProjectsState }
  /** One thread joined (made here, or the bot opened one) or changed (named, active). */
  | { type: "thread.upsert"; bot: string; row: ThreadRow }
  | { type: "thread.swap"; bot: string; from: string; row: ThreadRow }
  /** A thread was archived: its row, its chat and the asks in it go. */
  | { type: "thread.gone"; bot: string; thread: string }
  /** Show a thread of `bot` in the main column (null: the bot's main chat). */
  | { type: "ui.thread"; bot: string; thread: string | null; uninvited?: boolean }
  /** A link line or a route card under the main-chat answer `message` of `bot` (once per id). */
  | { type: "thread.note"; bot: string; message: string; item: ThreadLinkItem | ThreadRouteItem }
  /** A thread the bot opened: its task's turn is on its way (`pendingTurn` = `id`), so a message typed there waits. */
  | { type: "thread.splitWait"; bot: string; id: string }
  /** The person answered a route card. */
  | { type: "thread.routed"; bot: string; id: string; done?: "sent" | "kept"; error?: string; openError?: string }
  | { type: "her.session"; bot: string; session: string };

// ---- chats that are not a bot's main chat ------------------------------------------------------
//
// SESSIONS chats reuse this reducer and the bot chat's timeline, cards and composer under their own key:
// `fold:<bot>:<id>` for a Hermes chat in a folder (bridge `folder.open`, events tagged `session`) and
// `agent:<id>` for a Claude Code / Codex / pi chat run by the desktop shell. A route says where the
// person's answers go.

export interface ChatRoute {
  send(text: string): Promise<void>;
  interrupt(): Promise<void>;
  /** `include`: the jobs kept, on an allow of a card that lists jobs. */
  approve(requestId: string, choice: ApprovalChoice, include?: number[]): Promise<void>;
  /** A text answer, or (Hermes folder chats) an interview's answers per question id. */
  clarify(requestId: string, answer: string | ClarifyAnswers): Promise<void>;
  /** Name for notifications. */
  label: string;
  /** Show this chat (a notification was clicked). */
  open(): void;
}

const chatRoutes = new Map<string, ChatRoute>();
/** Register (or with null, remove) where chat `key`'s answers go. */
export function setChatRoute(key: string, route: ChatRoute | null): void {
  if (route) chatRoutes.set(key, route);
  else chatRoutes.delete(key);
}
export const chatRoute = (key: string): ChatRoute | undefined => chatRoutes.get(key);
/** The key prefix of a terminal agent's ask (sessions/termAsks.ts): `term:<session id>`. */
export const TERM_ASK = "term:";
let termAskOpen: ((session: string) => void) | null = null;
/** Set by SESSIONS: open a TERMINALS row with the keyboard in its terminal (a terminal ask was picked). */
export function setTermAskOpen(fn: ((session: string) => void) | null): void {
  termAskOpen = fn;
}
/** The key prefix of a blocked Kanban task's entry in Needs you (items/blocked.ts): `kanban:<bot>`, the task id as the
 *  ask's id. */
export const KANBAN_ASK = "kanban:";
let kanbanAskOpen: ((bot: string, task: string) => void) | null = null;
/** Set by Tasks › Items: open the bot's item page for a blocked task (Needs you or ⌘J picked it). */
export function setKanbanAskOpen(fn: ((bot: string, task: string) => void) | null): void {
  kanbanAskOpen = fn;
}
/** Key of a folder chat's events. */
export const folderKey = (bot: string, session: string) => `fold:${bot}:${session}`;
/** True for a SESSIONS chat key (not a bot's main chat). */
export const isSessionChat = (key: string) => key.startsWith("fold:") || key.startsWith("agent:");
/** Where a Hermes chat's words go on the bridge: a bot's main chat (`<bot>`) or its folder chat / thread
 *  (`fold:<bot>:<session>`, the bridge's `session=`). The steer queue sends, steers and stops through this.
 *  An SSH bot's name holds a colon (`<peer>:<name>`, bridge `_peer_bots`) and a session id may hold any, so the
 *  bot is the longest of the `known` bot names the key starts with; with none, a local profile name (no colon). */
export function chatTarget(key: string, known: Iterable<string> = []): { bot: string; session?: string } {
  if (!key.startsWith("fold:")) return { bot: key };
  const rest = key.slice(5);
  let bot = rest.slice(0, rest.indexOf(":"));
  for (const n of known) if (n.length > bot.length && rest.startsWith(`${n}:`)) bot = n;
  return { bot, session: rest.slice(bot.length + 1) };
}
/** The bot names a chat key can start with: the listed bots and the bots whose threads are listed. */
export const botNames = (s: AppState): string[] => [...s.bots.map((b) => b.name), ...Object.keys(s.threads)];
const chatOwner = (key: string, chat: Chat, known: string[]) => chat.threadOwner ?? chatTarget(key, known).bot;
/** The name a person knows the bot of a chat by. A thread's or a folder chat's key is never shown. */
export function botShown(s: AppState, key: string): string {
  const { bot } = chatTarget(key, botNames(s));
  return s.bots.find((b) => b.name === bot)?.display_name ?? bot;
}

/** The bots whose "will brief you here" line was already shown (`localStorage["omher.briefNoticed"]`). */
export function briefNoticed(): string[] {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem("omher.briefNoticed") : null;
    const v = raw ? JSON.parse(raw) : [];
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}
function saveBriefNoticed(bots: string[]): void {
  /* storage is best effort */
  saveIfAvailable("omher.briefNoticed", () => JSON.stringify([...new Set(bots)]));
}

/** An ask Hermes sends again (chat.open replays the ones still waiting) while it runs the chat's turn, whose card here
 *  reads unanswered only because the turn it was asked in ended here when the bridge went away (`connLost`): that card
 *  (and a question's context row) goes, and the ask is added again in the running turn, answerable. An open, answered
 *  or expired card, or one whose turn Hermes itself ended, stays as it is. */
function reasked(c: Chat, kind: "approval" | "clarify", requestId: string): Chat {
  const old = c.items.find((i): i is ApprovalItem | ClarifyItem => i.kind === kind && i.request_id === requestId);
  if (!old || !c.turn || old.expired || (old.kind === "approval" ? !!old.resolved : old.answer !== undefined) || askOpen(c.items, old)) return c;
  let owner: Turn | undefined;
  for (const i of c.items) if (i.kind === "activity" && i.turn.startedAt <= old.ts * 1000 + 1) owner = i.turn;
  if (!owner?.connLost) return c;
  const note = `clarify-note-${requestId}`;
  return withItems(c, c.items.filter((i) => i !== old && !(kind === "clarify" && i.kind === "assistant" && i.id === note)));
}

/** Every question of an ask with the key its pick has in the draft ("q" for a single one) and its id at the bridge. */
const askQuestions = (it: Pick<ClarifyItem, "question" | "choices" | "multi" | "questions" | "qid">) =>
  (it.questions ?? [{ qid: "q", question: it.question, choices: it.choices, multi_select: it.multi }]).map((q) => {
    const choices = q.choices?.filter((c) => c.trim()) ?? [];
    return { key: q.qid, id: it.questions ? q.qid : it.qid, question: q.question, choices, multi: !!q.multi_select && choices.length > 0 };
  });

type AskQ = ReturnType<typeof askQuestions>[number];
const answerIn = (d: ClarifyDraft | undefined, q: AskQ) => answerOf(d?.picks[q.key] ?? { chosen: [], other: "" }, q.multi);

/** What was typed stays in its field when another page's answer counts; a pick gives way to it. */
const typedIn = (d: ClarifyDraft | undefined, key: string) => (d?.picks[key]?.other ?? "") !== "";

/** The bridge's picks (an ask shown again) laid over this page's. The bridge's count, also one taken back. This page's
 *  stays only where the person changed it here, it has not reached the bridge, and nobody changed it elsewhere since. */
function keptPicks(ev: Extract<BridgeEvent, { event: "clarify.request" }>, was: ClarifyItem | undefined): Pick<ClarifyItem, "draft" | "kept" | "unsaved" | "from"> {
  const qs = (ev.questions?.length ?? 0) > 1 ? ev.questions : undefined;
  const mine = was?.draft;
  const picks = { ...mine?.picks };
  const kept: NonNullable<ClarifyItem["kept"]> = {};
  const unsaved: string[] = [];
  const from: NonNullable<ClarifyItem["from"]> = {};
  for (const q of askQuestions({ question: ev.question, choices: ev.choices, multi: ev.multi_select, questions: qs, qid: ev.qid })) {
    if (q.id === undefined) continue;
    const answer = ev.answers?.[q.id] ?? null;
    const before = was?.kept?.[q.key]?.answer ?? null;
    kept[q.key] = { answer, rev: ev.revs?.[q.id] ?? 0 };
    const here = answerIn(mine, q);
    if (asksSecret(q.question) || (here === answer && mine?.typing !== q.key)) continue;
    // a lower count: the bridge started again or forgot its picks, and nobody took this one back
    const known = was?.kept?.[q.key]?.rev ?? 0;
    const same = kept[q.key].rev === known && answer === before;
    const began = was?.from?.[q.key];
    // counts start again with the bridge, so an older one could match by chance: -1 never does
    if (began !== undefined && (same || mine?.typing === q.key)) from[q.key] = same ? began : -1;
    else if (here !== null && kept[q.key].rev < known) unsaved.push(q.key);
    else if (here !== before && (answer === before || typedIn(mine, q.key))) unsaved.push(q.key);
    else picks[q.key] = pickOf(answer, q.choices, q.multi);
  }
  const draft = Object.keys(picks).length ? { ...mine, picks, done: mine?.done ?? Object.keys(picks) } : mine;
  return { ...(draft ? { draft } : {}), kept, unsaved, from };
}

/** Hermes compares delivered interim text without regard to whitespace. */
const sameProgressText = (a: string, b: string) => a.trim().replace(/\s+/g, " ") === b.trim().replace(/\s+/g, " ");

function invalidateApproval(chat: Chat, previousSeq = chat.approvalSeq ?? 0): Chat {
  return { ...chat, openedOn: undefined, approvalSeq: previousSeq + 1 };
}

const canResync = (chat: Chat | undefined, bot: string) =>
  chat?.loaded && (chat.threadOwner === undefined || chat.threadOwner === bot);

function clearSuggestion(state: AppState, key: string): AppState {
  const chat = state.chats[key];
  return chat?.suggestion || chat?.suggestionTurn
    ? touchChat(state, key, (c) => ({ ...c, suggestion: undefined, suggestionTurn: undefined })) : state;
}

function invalidateSuggestionProfile(state: AppState, bot: string): AppState {
  const known = [...botNames(state), bot];
  for (const key of Object.keys(state.chats)) {
    if (chatTarget(key, known).bot === bot) state = clearSuggestion(state, key);
  }
  return state;
}

export interface SuggestionProfileRead {
  value?: SuggestionProfileState;
  busy?: "reading" | "saving";
  readError?: string;
  notice?: string;
}

function profileSettingsBot(state: AppState): string | undefined {
  if (state.ui.view !== "settings" || !state.ui.settingsPage.startsWith("bot:")) return;
  const bot = state.ui.settingsPage.slice(4);
  return state.bots.some((b) => b.name === bot) ? bot : undefined;
}

function validSuggestionProfile(value: SuggestionProfileState, bot: string): boolean {
  const sep = bot.indexOf(":");
  const host = sep < 0 ? "local" : bot.slice(0, sep);
  return !!value && value.host === host && value.profile === bot.slice(sep + 1) &&
    (value.configured === null || typeof value.configured === "boolean") && typeof value.effective === "boolean" &&
    typeof value.writable === "boolean" && typeof value.revision === "string" && !!value.revision && value.runtime_verified === false;
}

function withSuggestionEvent(before: AppState, next: AppState, ev: BridgeEvent): AppState {
  const key = ev.session ? folderKey(ev.bot, ev.session) : ev.bot;
  if (ev.event === "suggestion.profile.changed" && !ev.session) {
    const busy = next.suggestionProfiles[ev.bot]?.busy === "saving" ? "saving" : undefined;
    return { ...invalidateSuggestionProfile(next, ev.bot),
      suggestionPending: { ...next.suggestionPending, [ev.bot]: ev.pending },
      suggestionProfiles: { ...next.suggestionProfiles, [ev.bot]: { busy } },
    };
  }
  if (ev.event === "bot.restarted" || (ev.event === "bot.status" && ev.status === "offline")) {
    return invalidateSuggestionProfile(next, ev.bot);
  }
  if (ev.event === "chat.resync" || ev.event === "rewound" || ev.event === "chat.reset" ||
      (ev.event === "chat.lost" && ev.lost)) return clearSuggestion(next, key);
  const showing = before.conn === "open" && openChatKey(before) === key && !before.suggestionPending[ev.bot];
  const chat = before.chats[key];
  switch (ev.event) {
    case "turn.start": {
      const admission = ev.admission_key;
      return showing && admission
        ? touchChat(next, key, (c) => ({ ...c, suggestion: undefined, suggestionTurn: { admission, complete: false } }))
        : clearSuggestion(next, key);
    }
    case "turn.end": {
      const eligible = chat?.suggestionTurn;
      return showing && eligible && !eligible.complete && eligible.admission === chat?.turn?.admissionKey && ev.outcome === "done" && !ev.quiet
        ? touchChat(next, key, (c) => ({ ...c, suggestionTurn: { ...eligible, complete: true } }))
        : clearSuggestion(next, key);
    }
    case "prompt.suggestion":
      // Turn.id in the UI is not the wire turn_id. The bridge binds that ID and proves ownership;
      // the client matches its admission key to the visible start and normal end, once.
      return showing && !chat?.turn && chat?.suggestionTurn?.complete && chat.suggestionTurn.admission === ev.admission_key &&
        typeof ev.turn_id === "string" && !!ev.turn_id && typeof ev.text === "string" && !!ev.text.trim()
        ? touchChat(next, key, (c) => ({ ...c, suggestion: ev.text, suggestionTurn: undefined })) : next;
    default:
      return next;
  }
}

function reduceEvent(state: AppState, ev: BridgeEvent, now: number): AppState {
  if (ev.event === "chat.resync") {
    const key = ev.session ? folderKey(ev.bot, ev.session) : ev.bot;
    return canResync(state.chats[key], ev.bot) ? touchChat(state, key, invalidateApproval) : state;
  }
  if (ev.event === "model.outcome") {
    const chat = state.chats[ev.session ? threadKey(ev.bot, ev.session) : ev.bot];
    const pick = chat?.modelDecision;
    if (!chat || pick?.status !== "deferred" || !ev.request_id || pick.request_id !== ev.request_id ||
        pick.target_model !== ev.target_model || pick.target_provider !== ev.target_provider) return state;
    const model = ev.model || chat.model;
    const provider = ev.provider || chat.provider;
    const sameRoute = model === chat.model && provider === chat.provider;
    const previousLevels = ev.session ? chat.reasoningLevels : state.models[ev.bot]?.reasoning_levels;
    const current: ModelRoute = {
      model,
      provider,
      reasoning: ev.reasoning ?? chat.reasoning,
      reasoning_wire: ev.reasoning_wire ?? (sameRoute ? chat.reasoningWire : ""),
      // A refusal can omit committed fields. Its fallback levels cannot describe the last readback.
      reasoning_levels: ev.model && ev.provider ? ev.reasoning_levels : previousLevels,
      decision: ev.status === "applied" ? undefined : { ...pick, status: ev.status, message: ev.message },
      decidedAt: now,
    };
    return reduceAction(state, ev.session
      ? { type: "thread.model", bot: ev.bot, thread: ev.session, current }
      : { type: "model.set", bot: ev.bot, current });
  }
  if (ev.session && ev.event !== "folder.closed") {
    if (ev.event === "bot.status") return state; // a folder chat's turn never moves the bot's own status
    return reduceEvent(state, { ...ev, bot: folderKey(ev.bot, ev.session), session: undefined }, now);
  }
  const bot = ev.bot;
  if (ev.event === "bot.restarted" || (ev.event === "bot.status" && ev.status === "offline")) {
    // Going online alone does not confirm the old conversation. Wait for each chat's own successful open.
    const known = botNames(state);
    let chats = state.chats;
    for (const [key, chat] of Object.entries(state.chats)) {
      if (chat.openedOn === undefined || chatOwner(key, chat, known) !== bot) continue;
      if (chats === state.chats) chats = { ...chats };
      chats[key] = invalidateApproval(chat);
    }
    if (chats !== state.chats) state = { ...state, chats };
  }
  switch (ev.event) {
    // A turn starts only on turn.start (or a chat found running on open). Every other live event belongs to the
    // running turn and is dropped without one: an agent's own status after its turn ended (OmO's setStatus after
    // agent_end) must not start a turn that nothing ends.
    case "chat.lost":
      return state.chats[bot] ? touchChat(state, bot, (c) => ({ ...c, lost: ev.lost })) : state;
    case "steer.leftover":
      return touchChat(state, bot, (c) => settleSteers(c, ev));
    case "turn.start":
      return touchChat(state, bot, (c) => {
        const early = c.early && now - c.early.at <= EARLY_STATUS_MS ? c.early.text : "";
        // its turn started: the bot has the person's last sent message, or the oldest one Hermes kept waiting
        const got = startWaiting(c, now, ev.admission_key, ev.goal_pending) ?? markRead(c, lastSent(c)?.id, now);
        const owner = { admissionKey: ev.admission_key, goalPending: ev.goal_pending };
        // a suggestion is for the turn it came from, never one running (rule 96)
        return {
          ...newTurn(endTurn(got, now, "done"), bot, now, early, owner)[0],
          persistentStarts: ev.admission_key ? c.persistentStarts?.filter(p => p.key !== ev.admission_key) : c.persistentStarts,
          bgWaiting: 0,
          bgAt: now,
          early: null,
          pendingTurn: null,
          steeredUnread: undefined,
          steerAck: null,
          suggestion: undefined,
        };
      });
    case "status": {
      // the agent's own retry of this turn: the line says which try, in the person's language
      const text = ev.retry ? tr("live.retrying", { n: ev.retry.attempt, max: ev.retry.max }) : ev.text;
      return touchChat(state, bot, (c) => {
        const shown = c.turn ? patchTurn(c, (t) => ({ ...t, status: text, waitingFor: undefined, toolStatus: false })) : { ...c, early: { text, at: now } };
        // Hermes switched to a backup model: a lasting row where it happened (each switch down the chain adds its
        // own), besides the passing status line
        return ev.fallback ? withItems(shown, [...shown.items, fallbackNotice(ev.text, now, shown.items.length)]) : shown;
      });
    }
    case "tool.diff": {
      const files = Array.isArray(ev.files) ? ev.files.filter((f) => f && typeof f.path === "string" && Array.isArray(f.lines)) : [];
      if (!files.length) return state;
      // the step's line says the same counts as its change (`calc.py +4`, `a.ts +3 -1, b.ts +1`)
      const detail = files.map((f) => `${f.path}${f.added ? ` +${f.added}` : ""}${f.removed ? ` -${f.removed}` : ""}`).join(", ");
      return touchChat(state, bot, (c) =>
        patchTurn(c, (t) => ({ ...t, steps: t.steps.map((s) => (s.id === ev.tool_id ? { ...s, diff: files, detail } : s)) })),
      );
    }
    case "plan":
      return touchChat(state, bot, (c) => patchTurn(c, (t) => ({ ...t, plan: parsePlan(ev.items) })));
    case "rewound":
      return touchChat(state, bot, (chat) => {
        const c = { ...chat, unobservedEnd: undefined };
        if (typeof ev.turns === "number" && ev.turns > 0) {
          const heldItems = c.items.filter((i) => i.kind === "user" && i.held);
          let baseItems = c.items.filter((i) => !(i.kind === "user" && i.held));
          let undoId: string | null = null;
          for (let i = baseItems.length - 1; i >= 0; i--) {
            const it = baseItems[i];
            if (it.kind === "user" && !it.error && /^\/undo(?:\s|$)/i.test(it.text.trim())) {
              undoId = it.id;
              baseItems = [...baseItems.slice(0, i), ...baseItems.slice(i + 1)];
              break;
            }
          }
          let next: Chat = {
            ...withItems(c, baseItems),
            ...(undoId && c.pendingTurn === undoId ? { pendingTurn: null } : {}),
          };
          for (let n = 0; n < ev.turns; n++) next = rewind(next, true);
          const trailing: ChatItem[] = [];
          if (ev.text?.trim()) {
            trailing.push({ kind: "system", id: `rewound-${now}-${next.items.length}`, ts: now / 1000, text: ev.text.trim() });
          }
          if (heldItems.length) trailing.push(...heldItems);
          return trailing.length ? withItems(next, [...next.items, ...trailing]) : next;
        }
        return rewind(c);
      });
    case "tool.start":
      return touchChat(state, bot, (c0) => {
        // the note written before this call is the bot's first word on a steer it read
        const c = c0.steerAck && c0.turn ? ackSteer(c0, c0.turn.streaming.slice(Math.max(c0.steerAck.from, c0.turn.cut ?? 0))) : c0;
        // Older bridges can send unmasked command previews. Mask before the label reaches the live status.
        const terminal = ev.name === "terminal";
        const label = typeof ev.label === "string" ? ev.label.trim() : "";
        const step: Step = {
          id: ev.tool_id,
          ...(ev.work_key ? { workKey: ev.work_key } : {}),
          ...(ev.command_at && ev.command_at > 0 ? { commandAt: ev.command_at } : {}),
          name: ev.name,
          detail: terminal ? terminalPreview(typeof ev.detail === "string" ? ev.detail : "", 160) : ev.detail,
          startedAt: now,
          ...(ev.dag?.length ? { dag: ev.dag } : {}),
          ...(ev.action ? { action: ev.action } : {}),
          ...(label ? { label: terminal ? terminalPreview(label, 60) : label } : {}),
        };
        if (!c.turn && !c.loaded && !bot.startsWith("agent:")) return { ...c, earlySteps: [...(c.earlySteps ?? []), step].slice(-500) };
        // an ask is a tool call too, and the words just before it are what the person has to read to answer:
        // keep them before the cut takes them (they show right above the card, see clarify.request)
        const ask = ev.name === "clarify";
        // a message to a teammate (rule 59): its card goes under the step, where the turn's answer will land
        const a = ev.bot_ask;
        const card: BotAskItem | null =
          a && typeof a.target === "string" && typeof a.message === "string"
            ? {
                kind: "botAsk",
                id: `botask-${ev.tool_id}`,
                ts: now / 1000,
                target: a.target,
                ...(a.target_bot ? { targetBot: a.target_bot } : {}),
                message: a.message,
                expectsReply: a.expects_reply !== false,
                ...(a.expecting ? { expecting: a.expecting } : {}),
              }
            : null;
        const preface = c.turn && ask && hideSplitBlocks(c.turn.streaming.slice(c.turn.cut ?? 0)).trim();
        const context = ask && !preface && c.turn?.lastProgress;
        const base = context ? withItems(c, c.items.map((i) => i.kind === "progress" && i.id === context ? { ...i, clarifyContext: true } : i)) : c;
        const stepped = patchTurn(base, (t) => {
          const steps = [...t.steps, step];
          return {
            ...t,
            status: stepStatus(steps),
            waitingFor: undefined,
            toolStatus: true,
            ...(ask ? { askNote: preface || undefined } : {}),
            lastProgress: undefined,
            // what was written before this call was commentary on it, not the answer
            cut: t.streaming.length,
            steps,
          };
        });
        return card && stepped.turn ? withItemAtSlot(stepped, card) : stepped;
      });
    case "tool.end":
      // a tool step ended: Hermes hands what was steered in to the model with its result
      return touchChat(state, bot, (c0) => {
        const c = c0.steeredUnread ? consumeSteers({ ...c0, steeredUnread: undefined }, c0.steeredUnread) : c0;
        if (!c.turn && c.earlySteps?.some((s) => s.id === ev.tool_id)) {
          return { ...c, earlySteps: c.earlySteps.map((s) => s.id === ev.tool_id ? finishedStep(s, ev, now) : s) };
        }
        // a teammate card's call that ended in error (rule 59)
        const id = `botask-${ev.tool_id}`;
        const marked = (x: Chat) =>
          ev.ok || !x.items.some((i) => i.id === id) ? x : withItems(x, x.items.map((i) => (i.kind === "botAsk" && i.id === id ? { ...i, failed: true } : i)));
        if (!c.turn?.steps.some((s) => s.id === ev.tool_id)) {
          // A step already in flight at attach time has no live start here. Do not invent a step or its timing.
          const next = c.turn?.resumed?.label && c.turn.status === c.turn.resumed.label
            ? patchTurn(c, (t) => ({ ...t, status: tr("live.continuing") })) : c;
          return marked(lateStepEnd(next, ev, now));
        }
        const err = stepError(ev);
        const next = marked(
          patchTurn(c, (t) => ({
            ...t,
            steps: t.steps.map((s) => (s.id === ev.tool_id ? { ...finishedStep(s, ev, now), ...err } : s)),
          })),
        );
        return err.error ? keptErrors(next) : next;
      });
    case "bot.sent":
      // a teammate card's call returned (rule 59): its delivery's id and Hermes' word on it
      return touchChat(state, bot, (c) => {
        const id = `botask-${ev.tool_id}`;
        if (!c.items.some((i) => i.id === id)) return c;
        return withItems(
          c,
          c.items.map((i) =>
            i.kind === "botAsk" && i.id === id
              ? { ...i, ...(ev.id ? { delivery: ev.id } : {}), ...(ev.status ? { ack: ev.status } : {}), ...(ev.reason ? { reason: ev.reason } : {}), ...(ev.wake === false ? { noWake: true } : {}) }
              : i,
          ),
        );
      });
    case "bot.reply":
      // a bot's message to a teammate came back (rule 59): its card takes the outcome, and where the wake came in a
      // quiet line says so; the turn it wakes starts right after
      return touchChat(state, bot, (c) => {
        const result = { status: ev.status, ...(ev.reply ? { reply: ev.reply } : {}), ...(ev.reason ? { reason: ev.reason } : {}) };
        const card = c.items.find((i): i is BotAskItem => i.kind === "botAsk" && i.delivery === ev.delivery_id);
        // the first word on a delivery stands (the bridge sends one; a replayed frame changes nothing)
        const answered = card && !card.result ? withItems(c, c.items.map((i) => (i === card ? { ...card, result } : i))) : c;
        const line: BotReplyItem = {
          kind: "botReply",
          id: `botreply-${ev.delivery_id}`,
          ts: now / 1000,
          delivery: ev.delivery_id,
          status: ev.status,
          ...(card ? { target: card.target, ...(card.targetBot ? { targetBot: card.targetBot } : {}) } : {}),
        };
        return withItemAtSlot(answered, line);
      });
    case "bot.incoming":
      // a teammate's message reached this bot (rule 59): a message from that bot, before the turn that answers it; sent
      // again with `from_bot` once the sending bot's own ack proves it, which only names the bot on the one drawn
      return touchChat(state, bot, (c) => {
        if (typeof ev.delivery_id !== "string" || typeof ev.text !== "string") return c;
        const id = `botin-${ev.delivery_id}${ev.retry ? "-retry" : ""}`;
        const drawn = c.items.find((i): i is BotInItem => i.kind === "botIn" && i.id === id);
        if (!drawn) return withItemAtSlot(c, botInItem(id, now / 1000, ev));
        return ev.from_bot && !drawn.fromBot ? withItems(c, c.items.map((i) => (i === drawn ? { ...drawn, fromBot: ev.from_bot } : i))) : c;
      });
    case "process.done":
      // another background process of the bot finished (rule 59): one quiet line before the turn it wakes
      return touchChat(state, bot, (c) =>
        withItemAtSlot(c, processDoneItem(typeof ev.id === "string" && ev.id ? ev.id : `procdone-${now}-${c.items.length}`, now / 1000, ev)),
      );
    case "tool.shot": {
      // only a step of the turn running in this chat; the bytes stay in memory (rule 53)
      const c = state.chats[bot];
      if (!c?.turn?.steps.some((s) => s.id === ev.tool_id) || !SHOT_MIMES.has(ev.mime) || typeof ev.data_base64 !== "string" || !ev.data_base64)
        return state;
      return { ...state, chats: withShot(state.chats, bot, ev.tool_id, `data:${ev.mime};base64,${ev.data_base64}`) };
    }
    case "subagent": {
      const c = state.chats[bot];
      const event = ev.tool === "terminal" && typeof ev.step === "string" ? { ...ev, step: terminalPreview(ev.step, 120) } : ev;
      const next = c && withSubagent(c, event, now);
      return next && next !== c ? { ...state, chats: { ...state.chats, [bot]: next } } : state;
    }
    case "skill":
      return touchChat(state, bot, (c) =>
        patchTurn(c, (t) => (t.skills.includes(ev.name) ? t : { ...t, skills: [...t.skills, ev.name] })),
      );
    case "thinking":
    case "delta": {
      // Record the heartbeat in the same snapshot as the chunk. An ignored replay stays quiet.
      const next = touchChat(state, bot, (c) => {
        if (!c.turn) return c;
        const streamed = ev.event === "delta" ? streamDelta(c, ev.text, ev.segment_id) : thinking(c, ev.text);
        if (ev.event === "delta" && streamed === c) return c;
        const updated = { ...streamed, lastEventAt: now, stepsUnknown: undefined };
        // An unchanged thinking label is just a clock tick. A new label or thinking text is visible.
        if (ev.event === "delta" || streamed === c) {
          const revision = timelineRevisions.get(c);
          if (revision) timelineRevisions.set(updated, revision);
        }
        // Neither stream changes an ask, its owning turn's lifetime or its subagents.
        const waiting = asksByItems.get(c.items);
        if (waiting && updated.items !== c.items) asksByItems.set(updated.items, waiting);
        return updated;
      });
      const asks = asksByChats.get(state.chats);
      if (asks) asksByChats.set(next.chats, asks);
      return next;
    }
    case "progress":
      return touchChat(state, bot, (c) => {
        const t = c.turn;
        if (!t || !ev.text.trim() || c.items.some((i) => i.id === ev.id)) return c;
        const cut = t.cut ?? 0;
        const streamed = t.streaming.slice(cut);
        // Replace the live bubble, not append another copy. Use the public seal text if the viewer missed
        // any deltas, or the buffer doesn't match (e.g. Hermes filtered the public text).
        const text = ev.already_streamed && sameProgressText(streamed, ev.text) ? streamed : ev.text;
        const shown = hideSplitBlocks(text).trim();
        // Keep the first words a steer received before moving the stream cursor past them.
        const acked = c.steerAck && (c.steerAck.from <= cut || c.steerAck.from < t.streaming.length) ? ackSteer(c, shown) : c;
        const next = patchTurn(acked, (turn) => ({ ...turn, cut: turn.streaming.length, lastProgress: shown ? ev.id : undefined }));
        return shown ? withItemAtSlot(next, { kind: "progress", id: ev.id, ts: now / 1000, text: shown, turnId: t.id }) : next;
      });
    case "command.output":
      // a /usage or /status the person ran mid-turn (`chat.command`): Hermes' answer as the bot's message, placed
      // above the running answer (which goes on below it); the turn and what it streams are untouched
      return touchChat(state, bot, (c) => {
        const id = `command-${ev.id}`;
        if (c.items.some((i) => i.kind === "assistant" && i.id === id)) return c;
        const msg: MessageItem = { kind: "assistant", id, ts: now / 1000, text: ev.text, command: ev.command || "/" };
        const slot = answerSlot(c);
        return withItems(c, [...c.items.slice(0, slot), msg, ...c.items.slice(slot)]);
      });
    case "btw.answer":
      return touchChat(state, bot, (c) => ({
        ...c,
        btw: { taskId: ev.task_id, question: ev.question, text: ev.text, error: ev.error, ts: now },
      }));
    case "chat.reset": {
      const cleared = touchChat(state, bot, (c) => {
        const remainingQueue = (c.queue ?? []).filter((qid) =>
          c.items.some((i) => i.kind === "user" && i.id === qid && i.held),
        );
        const keptHeld = c.items.filter((i) => i.kind === "user" && i.held && remainingQueue.includes(i.id));
        return {
          ...withItems(c, [
            { kind: "system", id: `reset-${ev.target_session_id || now}`, ts: now / 1000, text: tr("ctx.resetDone") },
            ...keptHeld,
          ]),
          turn: null,
          lastTurn: null,
          target: undefined,
          unobservedEnd: undefined,
          early: null,
          pendingTurn: null,
          lost: [],
          queue: remainingQueue,
          persistent: undefined,
          persistentStarts: undefined,
          persistentNatural: undefined,
          steering: null,
          steeredUnread: undefined,
          steerAck: null,
          suggestion: undefined,
          btw: undefined,
          modelDecision: undefined,
          modelRestore: undefined,
          lastDone: undefined,
          resetSeq: (c.resetSeq ?? 0) + 1,
        };
      });
      if (!cleared.unread[bot]) return cleared;
      return { ...cleared, unread: { ...cleared.unread, [bot]: 0 } };
    }
    case "message": {
      let added = false;
      const next = touchChat(state, bot, (c) => {
        const t = c.turn;
        const hasFinal = !!ev.text.trim();
        const preview = ev.settles_progress && t ? c.items.filter((i): i is ProgressItem =>
          i.kind === "progress" && i.turnId === t.id && (hasFinal ? sameProgressText(i.text, ev.text) :
            i.id === t.lastProgress && !t.streaming.slice(t.cut ?? 0).trim())).at(-1) : undefined;
        const text = hasFinal ? ev.text : preview?.text;
        if (!text) return c;
        // the answer came: a steer Hermes took by now runs in this turn or right after it (never dropped by a Stop)
        const read = c.steeredUnread ? consumeSteers(c, c.steeredUnread) : c;
        // a steer read before this answer, with no note since: the answer is the bot's first word on it
        const acked = read.steerAck ? ackSteer(read, text) : read;
        const withoutPreview = preview ? withItems(acked, acked.items.filter((i) => i !== preview)) : acked;
        const cleared = patchTurn({ ...withoutPreview, steeredUnread: undefined, steerAck: null }, (t) => ({
          ...t, streaming: "", cut: undefined, lastProgress: undefined, answerId: ev.id,
        }));
        const msg: MessageItem = { kind: "assistant", id: ev.id, ts: now / 1000, text, ...(ev.reply_stamp ? { replyStamp: ev.reply_stamp } : {}), ...(!hasFinal ? { previewOnly: true } : {}), ...(ev.watch ? { watch: ev.watch } : {}) };
        const exists = cleared.items.some((i) => i.kind === "assistant" && i.id === ev.id);
        added = !exists;
        const slot = answerSlot(cleared);
        const items = exists
          ? cleared.items.map((i) => (i.kind === "assistant" && i.id === ev.id ? { ...i, text, previewOnly: msg.previewOnly } : i))
          : [...cleared.items.slice(0, slot), msg, ...cleared.items.slice(slot)];
        return withItems(cleared, items);
      });
      return added ? bumpUnread(next, bot) : next;
    }
    case "approval.request":
      return touchChat(state, bot, (c0) => {
        const same = (i: ChatItem): i is ApprovalItem => i.kind === "approval" && i.request_id === ev.request_id;
        const before = c0.items.find(same);
        const sameJobs = JSON.stringify(before?.jobs ?? []) === JSON.stringify(ev.jobs ?? []);
        let c = reasked(c0, "approval", ev.request_id);
        const shown = c.items.find(same);
        // chat.open replays asks that are still waiting; the card is already there. An open one that lists other jobs
        // now is replaced: its numbers would name jobs the person never read.
        if (shown && (sameJobs || !askOpen(c.items, shown))) return c;
        if (shown) c = withItems(c, c.items.filter((i) => i !== shown));
        const base = patchTurn(c, (t) => ({ ...t, ...waitingStatus("approval") }));
        // asked again after an outage (its old card went): what the person unticked stays unticked
        const item: ApprovalItem = {
          kind: "approval",
          ...(ev.receipt_key ? { receiptKey: ev.receipt_key } : {}),
          ...(c.turn ? { turnId: c.turn.id } : {}),
          id: `approval-${ev.request_id}`,
          ts: now / 1000,
          request_id: ev.request_id,
          title: ev.title,
          command: ev.command,
          choices: ev.choices,
          ...(ev.jobs?.length ? { jobs: ev.jobs, ...(before?.off && sameJobs ? { off: before.off } : {}) } : {}),
          ...(ev.deny_only ? { denyOnly: true } : {}),
          ...(typeof ev.cwd === "string" && ev.cwd.trim() ? { cwd: maskSecrets(ev.cwd) } : {}),
          ...(typeof ev.plan === "string" && ev.plan.trim() ? { plan: ev.plan } : {}),
          ...(ev.subagent?.id ? { subagent: ev.subagent } : {}),
          ...(c.turn || !bot.startsWith("agent:") ? {} : { outside: true }),
        };
        return withItems(base, [...base.items, item]);
      });
    case "clarify.request":
      return touchChat(state, bot, (c0) => {
        const c = reasked(c0, "clarify", ev.request_id);
        const kept = c0.items.find((i): i is ClarifyItem => i.kind === "clarify" && i.request_id === ev.request_id);
        const saves = { ...(ev.qid ? { qid: ev.qid } : {}), ...(ev.saves ? { saves: ev.saves, ...keptPicks(ev, kept) } : kept?.draft ? { draft: kept.draft } : {}),
          ...(ev.left_s === undefined ? {} : { until: now + ev.left_s * 1000 }) };
        if (c.items.some((i) => i.kind === "clarify" && i.request_id === ev.request_id))
          return kept && ev.saves && kept.answer === undefined ? withItems(c, c.items.map((i) => (i === kept ? { ...i, ...saves } : i))) : c;
        // The words written right before the question are its context. Hermes asks through a tool call, and the
        // commentary beside a tool call is dropped (`cut`, see tool.start), so the card used to arrive alone with
        // the explanation the person was supposed to read gone. Keep that commentary as a row above the card.
        // A question asked again after an outage keeps the context it had (its old row went with its old card).
        const before = c === c0 ? undefined : c0.items.find((i) => i.kind === "assistant" && i.id === `clarify-note-${ev.request_id}`);
        const note = c.turn?.askNote || (before?.kind === "assistant" ? before.text : "");
        const asked = patchTurn(c, (t) => ({ ...t, ...waitingStatus("clarify") }));
        const qs = (ev.questions ?? []).filter((q) => q && typeof q.question === "string" && q.question.trim());
        const item: ClarifyItem = {
          kind: "clarify",
          id: `clarify-${ev.request_id}`,
          ts: now / 1000,
          request_id: ev.request_id,
          question: ev.question || qs[0]?.question || "",
          choices: ev.choices,
          ...(ev.multi_select ? { multi: true } : {}),
          ...(qs.length > 1 ? { questions: qs } : {}),
          ...(ev.subagent?.id ? { subagent: ev.subagent } : {}),
          ...(c.turn || !bot.startsWith("agent:") ? {} : { outside: true }),
          ...saves,
        };
        const noted: MessageItem = { kind: "assistant", id: `clarify-note-${ev.request_id}`, ts: now / 1000, text: note };
        const withNote = note ? withItems(asked, [...asked.items, noted]) : asked;
        const base = withItems(withNote, [...withNote.items, item]);
        // the note now lives in its own row: it is not the answer still being written
        return c.turn?.askNote ? patchTurn(base, (t) => ({ ...t, streaming: "", cut: undefined, askNote: undefined })) : base;
      });
    case "secure.waiting":
    case "secure.request": {
      const { event, bot: _b, session: _s, request_id, left_s, ...ask } = ev;
      return touchChat(state, bot, (c) => {
        const old = c.items.find((i): i is SecureItem => i.kind === "secure" && i.request_id === request_id);
        const item: SecureItem = {
          kind: "secure", id: `secure-${request_id}`, ts: old?.ts ?? now / 1000, request_id, ask,
          ...(left_s === undefined ? {} : { until: now + left_s * 1000 }),
          ...(event === "secure.waiting" ? { waiting: true as const } : {}),
        };
        // the bridge raises it again only while Hermes still waits (a reload, a reconnect): a closed card reopens
        const items = old ? c.items.map((i) => (i === old ? item : i)) : [...c.items, item];
        return withItems(patchTurn(c, (t) => ({ ...t, ...waitingStatus("secure") })), items);
      });
    }
    case "clarify.saved": {
      const it = state.chats[bot]?.items.find((i): i is ClarifyItem => i.kind === "clarify" && i.request_id === ev.request_id);
      const q = it && askQuestions(it).find((x) => x.id === ev.question_id);
      return q ? reduce(state, { type: "clarify.kept", bot, request_id: ev.request_id, key: q.key, answer: ev.answer, rev: ev.rev }) : state;
    }
    case "prompt.expired":
      if (ev.answers) {
        const went = Object.values(ev.answers);
        const answer = went.length > 1 ? givenOfTotal(ev.answers) : (went[0] ?? "");
        return reduce(state, { type: "clarify.resolved", bot, request_id: ev.request_id, answer, ...(went.length > 1 ? { answers: ev.answers } : {}) });
      }
      return touchChat(state, bot, (c) =>
        doneWaiting(withItems(
          c,
          c.items.map((i) => {
            if (i.kind === "approval" && i.request_id === ev.request_id && !i.resolved) return { ...i, expired: ev.reason };
            if (i.kind === "clarify" && i.request_id === ev.request_id && i.answer === undefined)
              return { ...i, expired: ev.reason, ...(ev.got ? { got: ev.got } : {}) };
            if (i.kind === "secure" && i.request_id === ev.request_id && !i.outcome) return { ...i, expired: ev.reason };
            return i;
          }),
        )),
      );
    case "turn.end":
      return touchChat(state, bot, (c) => {
        let base = c.turn ? c : { ...c, unobservedEnd: {
          at: now, answerId: ev.outcome === "done" && !ev.quiet ? ev.answer_id : undefined,
        }, earlySteps: undefined };
        const bgWaiting = Math.max(0, ev.bg_waiting ?? 0);
        // rule 59: a turn a background completion opened ended on Hermes' silence token (`quiet`): what it streamed was
        // that token, so nothing is kept, and its line says already reported
        if (ev.quiet && ev.outcome === "done" && c.turn) {
          const turn = c.turn;
          const worked = turnHasActivity(turn) || c.items.some((i) => i.kind === "assistant" && i.ts * 1000 >= turn.startedAt);
          const hushed = quietWake(patchTurn(c, (t) => ({ ...t, streaming: "", cut: undefined })), turn.id, worked);
          const ended = endTurn(hushed, now, "done", undefined, bgWaiting === 0);
          return {
            ...ended,
            ...(bgWaiting > 0 ? { lastDone: undefined } : {}),
            bgWaiting,
            bgAt: now,
            lastTurn: worked ? hushed.turn : c.lastTurn,
            early: null,
            pendingTurn: null,
            steeredUnread: undefined,
            steerAck: null,
          };
        }
        // A done turn that streamed text but never sent the final message: keep what was said.
        // Only what came after the latest tool call: the text before it was commentary on that call, not the answer.
        const said = c.turn ? hideSplitBlocks(c.turn.streaming.slice(c.turn.cut ?? 0).trim()) : "";
        if (ev.outcome === "done" && c.turn && said) {
          const id = ev.answer_id || `${c.turn.id}-a`;
          const slot = answerSlot(c);
          if (!c.items.some((i) => i.kind === "assistant" && i.id === id))
            base = withItems(c, [...c.items.slice(0, slot), { kind: "assistant", id, ts: now / 1000, text: said }, ...c.items.slice(slot)]);
          base = patchTurn(base, (t) => ({ ...t, streaming: "", cut: undefined, answerId: id }));
        } else if (ev.outcome === "done" && ev.answer_id && c.turn && !c.turn.answerId) {
          // The gateway may have delivered all of the answer while the window was closed.
          base = patchTurn(base, (t) => ({ ...t, answerId: ev.answer_id }));
        }
        // a steer read with no note before the end: what the turn said last is the bot's word on it
        if (ev.outcome === "done" && c.turn && c.steerAck) base = ackSteer(base, c.turn.streaming.slice(Math.max(c.steerAck.from, c.turn.cut ?? 0)));
        // An outage or failed turn has no receipt proving what the agent consumed. Keep an explicit retry.
        if (ev.outcome === "error") base = settleSteers(base, { unknown: true });
        // stopped before the turn read what was steered in: Hermes dropped it, so it says so and is never sent again on its own
        if (ev.outcome === "interrupted" && c.steeredUnread?.length) base = unsteer(base, c.steeredUnread);
        // the turn ended with a steer still unanswered: there is no answer left for it to join, so it reads as held
        // until the reply, or the steer's deadline, says what became of it
        if (c.steering) base = withItems(base, base.items.map((i) => (i.kind === "user" && i.id === c.steering && i.autoSteer ? (({ autoSteer: _a, ...m }) => m)(i) : i)));
        const ended = endTurn(base, now, ev.outcome, ev.error, bgWaiting === 0);
        return {
          ...ended,
          ...(bgWaiting > 0 ? { lastDone: undefined } : {}),
          bgWaiting,
          bgAt: now,
          early: null,
          pendingTurn: null,
          steeredUnread: undefined,
          steerAck: null,
          suggestion: undefined,
        };
      });
    case "chat.bg":
      return touchChat(state, bot, (c) => {
        const bgWaiting = Math.max(0, ev.bg_waiting ?? 0);
        return { ...c, bgWaiting, bgAt: now, ...(bgWaiting > 0 ? { lastDone: undefined } : {}) };
      });
    case "bot.status": {
      const bots = state.bots.map((b) => (b.name === bot ? { ...b, status: ev.status, running: ev.running } : b));
      if (ev.status !== "offline") return { ...state, bots };
      let chats = state.chats;
      const known = botNames(state);
      for (const [k, c] of Object.entries(state.chats)) {
        if ((c.bgWaiting ?? 0) > 0 && chatOwner(k, c, known) === bot) {
          if (chats === state.chats) chats = { ...state.chats };
          chats[k] = { ...c, bgWaiting: 0, bgAt: now };
        }
      }
      const rows = state.threads[bot];
      const nextThreads =
        rows?.some((r) => (r.bg_waiting ?? 0) > 0)
          ? { ...state.threads, [bot]: rows.map((r) => ((r.bg_waiting ?? 0) > 0 ? { ...r, bg_waiting: 0 } : r)) }
          : state.threads;
      return { ...state, bots, chats, threads: nextThreads };
    }
    case "bot.restarted": {
      if (!ev.ok) return state;
      const { [bot]: _drop, ...models } = state.models;
      let next = bot in state.models ? { ...state, models } : state;
      const known = botNames(state);
      for (const [key, chat] of Object.entries(state.chats)) {
        if (chat.modelDecision && chatOwner(key, chat, known) === bot)
          next = touchChat(next, key, (c) => ({ ...c, modelDecision: undefined }));
      }
      return next;
    }
    case "elsewhere.update":
    case "bots.update":
    case "accounts.update":
      return state; // the store refetches; nothing to change here
    case "routine.added": {
      const id = `routine-added-${ev.routine_id}`;
      if (state.chats[bot]?.items.some((i) => i.id === id)) return state;
      const item: RoutineAddedItem = {
        kind: "routineAdded",
        id,
        ts: ev.ts || now / 1000,
        routine_id: ev.routine_id,
        name: ev.name,
        schedule: ev.schedule,
        next_run_at: ev.next_run_at,
        deliver: ev.deliver,
        origin: ev.origin,
      };
      return bumpUnread(touchChat(state, bot, (c) => withItems(c, [...c.items, item])), bot);
    }
    case "brief.ready": {
      // once per bot on this computer: the line never comes back after it was shown
      if (briefNoticed().includes(bot) || state.chats[bot]?.items.some((i) => i.kind === "briefNotice")) return state;
      saveBriefNoticed([...briefNoticed(), bot]);
      const item: BriefNoticeItem = { kind: "briefNotice", id: `brief-notice-${bot}`, ts: now / 1000, bot };
      return touchChat(state, bot, (c) => withItems(c, [...c.items, item]));
    }
    case "rooms.changed":
      // The room page consumes each push through onBridgeEvent. A broad change reloads the list below.
      return state;
    case "plugin.added": {
      const id = `plugin-added-${ev.name}-${ev.ts}`;
      if (state.chats[bot]?.items.some((i) => i.id === id)) return state;
      const item: PluginAddedItem = { kind: "pluginAdded", id, ts: ev.ts || now / 1000, name: ev.name, title: ev.title, tools: ev.tools, hooks: ev.hooks };
      return bumpUnread(touchChat(state, bot, (c) => withItems(c, [...c.items, item])), bot);
    }
    case "routine.ran": {
      // a delivered bot-chat run: its answer comes as that chat's message, which is the line and the unread
      if (ev.delivered) return state;
      // a run that went fine says nothing in the chat (a 30-minute job would fill it); Automations shows its last run.
      // Only a failed run draws a line and an unread.
      if (!FAILED_ROUTINE.has(String(ev.status ?? "").trim().toLowerCase())) return state;
      // the same routine failing again with nothing between: one line counts the runs (×12 · 03:56–09:37), no new
      // unread; the first failure drew the unread already
      const tail = state.chats[bot]?.items.at(-1);
      if (tail?.kind === "routine" && tail.routine_id === ev.routine_id) {
        if (ev.ts <= tail.ts) return state;
        return touchChat(state, bot, (c) =>
          withItems(c, [
            ...c.items.slice(0, -1),
            { ...tail, ts: ev.ts, status: ev.status, count: (tail.count ?? 1) + 1, since: tail.since ?? tail.ts },
          ]),
        );
      }
      const next = touchChat(state, bot, (c) =>
        withItems(c, [
          ...c.items,
          {
            kind: "routine",
            id: `routine-${ev.routine_id}-${ev.ts}`,
            ts: ev.ts,
            routine_id: ev.routine_id,
            name: ev.name,
            status: ev.status,
          },
        ]),
      );
      return bumpUnread(next, bot);
    }
    // a message sent while a turn ran (a SESSIONS chat): waiting until the agent takes it, or thrown away by Stop
    case "message.queued":
    case "message.taken":
    case "message.dropped": {
      const id = (ev as { id?: unknown }).id;
      if (typeof id !== "string" || !state.chats[bot]?.items.some((i) => i.kind === "user" && i.id === id)) return state;
      const wait = ev.event === "message.queued" ? ("queued" as const) : ev.event === "message.dropped" ? ("dropped" as const) : undefined;
      return touchChat(state, bot, (c) =>
        withItems(
          c,
          c.items.map((i) => {
            if (i.kind !== "user" || i.id !== id) return i;
            const { wait: _old, ...rest } = i;
            return wait ? { ...rest, wait } : rest;
          }),
        ),
      );
    }
    default:
      return state;
  }
}

/** Bridge events that reset the stall clock here. Text and thinking chunks do it in their own update. */
const LIVE_EVENTS = new Set<string>([
  "turn.start", "status", "tool.start", "tool.end", "tool.diff", "tool.shot", "subagent", "skill",
  "progress", "message", "approval.request", "clarify.request", "clarify.saved", "secure.request", "secure.waiting", "prompt.expired", "plan", "command.output", "steer.leftover",
]);

/** The chat on screen has seen its last end and unread count: no done mark or unread badge on its row. */
function seeOpen(state: AppState): AppState {
  const key = openChatKey(state) ?? sessionChatShown(state);
  if (!key) return state;
  const c = state.chats[key];
  const clearDone = !!(c?.lastDone && !c.lastDone.seen);
  const clearUnread = !!state.unread[key];
  if (!clearDone && !clearUnread) return state;
  return {
    ...state,
    ...(clearDone && c ? { chats: { ...state.chats, [key]: { ...c, lastDone: { ...c.lastDone!, seen: true } } } } : {}),
    ...(clearUnread ? { unread: { ...state.unread, [key]: 0 } } : {}),
  };
}

export function reduce(state: AppState, a: Action): AppState {
  let next = reduceAction(state, a);
  if (next === state) return state;
  // Switching bots leaves the old composer unless it stays open as the pinned Lead chat.
  // Same-bot thread navigation keeps the target in Bot Chat, separate from the thread composer.
  const leaving = state.selectedBot;
  if (leaving && leaving !== next.selectedBot && leaving !== leadFocus?.name && next.chats[leaving]?.target) {
    next = touchChat(next, leaving, c => ({ ...c, target: undefined }));
  }
  // Only the unsent quote belongs to the thread view. Draft text and queued/sent references stay in that chat.
  if (state.selectedBot && state.ui.thread && (next.selectedBot !== state.selectedBot ||
      next.ui.thread !== state.ui.thread || next.ui.view !== state.ui.view)) {
    const leaving = threadKey(state.selectedBot, state.ui.thread);
    if (next.chats[leaving]?.target) next = touchChat(next, leaving, c => ({ ...c, target: undefined }));
  }

  const wasChat = openChatKey(state);
  if (wasChat && wasChat !== openChatKey(next)) next = clearSuggestion(next, wasChat);
  if (state.ui.chatPreview && a.type !== "ui.chatPreview") {
    const left = next.selectedBot !== state.selectedBot || next.ui.thread !== state.ui.thread || next.ui.view !== "chat";
    if (left || !next.ui.panelOpen || a.type === "ui.panelTab" || a.type === "ui.run" || a.type === "ui.restore" || (a.type === "ui.panelMax" && a.tab)) {
      next = { ...next, ui: { ...next.ui, chatPreview: undefined, ...(left ? { panelOpen: false, panelMax: false } : {}) } };
    }
  }
  // a running turn heard from (or the person answered its ask, so it waited on them until now): its quiet clock
  // starts again
  let key: string | null = null;
  let at = 0;
  if (a.type === "event" && LIVE_EVENTS.has(a.ev.event)) {
    const k = a.ev.session ? folderKey(a.ev.bot, a.ev.session) : a.ev.bot;
    // An event the chat ignored says nothing new.
    if (next.chats[k] !== state.chats[k]) [key, at] = [k, a.now];
  } else if (a.type === "approval.resolved" || a.type === "clarify.resolved") [key, at] = [a.bot, Date.now()];
  const c = key ? next.chats[key] : undefined;
  const heard = key && c?.turn ? { ...next, chats: { ...next.chats, [key]: { ...c, lastEventAt: at, stepsUnknown: undefined } } } : next;
  return seeOpen(heard);
}

/** A thread row as this app keeps it. A bot on another computer runs its threads in folders over there (BOUNDARY rule
 *  31): the bridge sends none, and one that comes anyway is not kept, since a row's `cwd` is read as a folder here. */
const hereRow = (state: AppState, bot: string, row: ThreadRow): ThreadRow =>
  row.cwd && (isRemote(bot) || state.bots.some((b) => b.name === bot && b.host)) ? { ...row, cwd: "" } : row;

function reduceAction(state: AppState, a: Action): AppState {
  switch (a.type) {
    case "woke": {
      let chats: AppState["chats"] | null = null;
      for (const [k, c] of Object.entries(state.chats)) if (c.turn && (c.lastEventAt ?? 0) < a.now) (chats ??= { ...state.chats })[k] = { ...c, lastEventAt: a.now };
      return chats ? { ...state, chats } : state;
    }
    case "conn": {
      if (a.status === state.conn) return state;
      if (a.status === "open") {
        return {
          ...state,
          conn: a.status,
          connectionId: state.connectionId + 1,
          ownerScope: a.ownerScope ?? null,
          ownerScopeSettled: a.ownerScopeSettled ?? true,
        };
      }
      // The bridge went away: whatever was running is no longer observed. End live turns as interrupted
      // now, so the activity line and Stop do not stay up for the whole outage (a later chat.open with
      // running:false must not turn them into "done").
      const t = a.now ?? Date.now();
      const chats: AppState["chats"] = {};
      // agent:<id> chats run in the desktop shell, not through Hermes: a bridge outage does not touch them
      for (const [b, c] of Object.entries(state.chats)) {
        const steered = b.startsWith("agent:") ? c : settleSteers(c.modelDecision ? { ...c, modelDecision: undefined } : c, { unknown: true });
        // rule 121: a secure card is answerable only over the socket it came on; the bridge raises it again if it still waits
        const observed = steered.items.some((i) => i.kind === "secure" && askOpen(steered.items, i))
          ? withItems(steered, steered.items.map((i) => (i.kind === "secure" && askOpen(steered.items, i) ? { ...i, expired: "cancelled" as const } : i)))
          : steered;
        const ended =
          observed.turn && !b.startsWith("agent:") ? endTurn(patchTurn(observed, (x) => ({ ...x, connLost: true })), t, "interrupted", tr("live.lost"), false) : observed;
        // what Hermes runs is not known until the chat is read again: the steer queue waits for that. A bot's thread
        // is read again too (rereadThreads), after thread.list: what it holds waits for that read like the main chat
        const { bot: owner, session } = chatTarget(b, botNames(state));
        const thread = !!session && !!state.threads[owner]?.some((r) => r.thread === session);
        const her = !!session && state.herSession[owner] === session;
        const cleaned = { ...ended, suggestion: undefined, suggestionTurn: undefined, bgWaiting: 0 };
        chats[b] = isSessionChat(b) && !thread && !her ? cleaned : { ...cleaned, stale: true, persistentStarts: undefined, pendingTurn: null, steeredUnread: undefined, steerAck: null };
      }
      return { ...state, conn: a.status, chats, suggestionPending: {}, suggestionProfiles: {}, ownerScope: null, ownerScopeSettled: false };
    }
    case "owner.scope":
      if (state.conn !== "open") return state;
      if (state.ownerScope === a.scope && state.ownerScopeSettled === a.settled) return state;
      return { ...state, ownerScope: a.scope, ownerScopeSettled: a.settled };
    case "chat.failed":
      // read again (or tried): the steer queue no longer waits on a re-read that is not coming
      return touchChat(state, a.bot, (c) => ({ ...c, loaded: true, openError: a.message, openedOn: undefined, stale: false }));
    case "chat.retried":
      // read again after a failure: the old reason is not true any more; a chat never read says "Loading…" again
      return touchChat(state, a.bot, (c) => ({ ...c, loaded: !!c.sessionId, openError: null }));
    case "hello":
      return { ...state, hello: a.hello };
    case "error":
      return { ...state, lastError: a.message };
    case "secure.way":
      return state.secureWay === a.way ? state : { ...state, secureWay: a.way };
    case "bots":
      return { ...state, bots: a.bots, botsRead: true };
    case "ui.kanbanBoard":
      return state.ui.kanbanBoard === a.show ? state : { ...state, ui: { ...state.ui, kanbanBoard: a.show } };
    case "select": {
      const kanbanBoard = state.ui.kanbanBoard && !!(a.keepView || a.restoring);
      const view = a.keepView ? state.ui.view : "chat";
      const shown = view === "chat" && !kanbanBoard;
      return {
        ...state,
        selectedBot: a.bot,
        computerGone: a.keepView ? state.computerGone : null,
        uninvited: false,
        unread: shown ? { ...state.unread, [a.bot]: 0 } : state.unread,
        // a view kept for the same bot keeps the thread open in it (one opened while the app was still starting)
        ui: { ...state.ui, view, thread: a.keepView && a.bot === state.selectedBot ? state.ui.thread : null, kanbanBoard },
      };
    }
    case "her.session":
      return state.herSession[a.bot] === a.session ? state : { ...state, herSession: { ...state.herSession, [a.bot]: a.session } };
    case "ui.thread": {
      const kanbanBoard = !!a.uninvited && state.ui.kanbanBoard; // a board the person has open stays over it
      const view = a.uninvited ? state.ui.view : "chat"; // and so does Settings or any other page
      return {
        ...state,
        selectedBot: a.bot,
        uninvited: !!a.uninvited && view === "chat",
        // the chat opened is read: the thread's own key (`fold:<bot>:<thread>`, in the Dock count), or the main chat
        unread: kanbanBoard || view !== "chat" ? state.unread : { ...state.unread, [a.thread ? threadKey(a.bot, a.thread) : a.bot]: 0 },
        ui: { ...state.ui, view, thread: a.thread, kanbanBoard },
      };
    }
    case "threads": {
      const had = new Map((state.threads[a.bot] ?? []).map((r) => [r.thread, r]));
      let chats = state.chats;
      const rows = a.threads.map((r) => {
        const old = had.get(r.thread);
        const key = threadKey(a.bot, r.thread);
        const c = chats[key];
        if (c && !c.turn) {
          const nextBg = Math.max(0, r.bg_waiting ?? 0);
          if ((c.bgWaiting ?? 0) !== nextBg) {
            if (chats === state.chats) chats = { ...state.chats };
            chats[key] = { ...c, bgWaiting: nextBg, ...(nextBg > 0 ? { lastDone: undefined } : {}) };
          }
        }
        // a re-list keeps what the app already learned: the name, the last activity, and the folder thread.open gave
        return hereRow(state, a.bot, old
          ? { ...r, title: r.title || old.title, cwd: r.cwd || old.cwd, last: Math.max(old.last ?? 0, r.last ?? 0) || undefined, split: r.split || old.split }
          : r);
      });
      // a row still being created is not in the bridge's list yet: it stays on top until its reply swaps it
      const pending = (state.threads[a.bot] ?? []).filter((r) => r.pending);
      return { ...state, chats, threads: { ...state.threads, [a.bot]: [...pending, ...rows] } };
    }
    case "threads.cached": {
      const add = Object.entries(a.threads).filter(([b]) => !state.threads[b]);
      return add.length ? { ...state, threads: { ...state.threads, ...Object.fromEntries(add) } } : state;
    }
    case "threads.failed": {
      if (!!state.threadsFailed[a.bot] === a.failed) return state;
      const { [a.bot]: _was, ...rest } = state.threadsFailed;
      return { ...state, threadsFailed: a.failed ? { ...rest, [a.bot]: true } : rest };
    }
    case "projects":
      return { ...state, projects: { ...state.projects, [a.bot]: a.data } };
    case "thread.upsert": {
      const list = state.threads[a.bot] ?? [];
      const i = list.findIndex((r) => r.thread === a.row.thread);
      const row = hereRow(state, a.bot, a.row);
      const rows = i < 0 ? [row, ...list] : list.map((r, j) => (j === i ? { ...r, ...row, title: row.title || r.title } : r));
      return { ...state, threads: { ...state.threads, [a.bot]: rows } };
    }
    case "thread.swap": {
      // the real row takes the pending row's place; the person still on the pending chat moves with it
      const list = (state.threads[a.bot] ?? []).filter((r) => r.thread !== a.row.thread);
      const i = list.findIndex((r) => r.thread === a.from);
      const row = hereRow(state, a.bot, a.row);
      const rows = i < 0 ? [row, ...list] : list.map((r, j) => (j === i ? row : r));
      const { [threadKey(a.bot, a.from)]: _pending, ...chats } = state.chats;
      const on = state.selectedBot === a.bot && state.ui.thread === a.from;
      const real = (c: ChatRef) => (c.bot === a.bot && c.thread === a.from ? { ...c, thread: a.row.thread } : c);
      const link = state.ui.runLink;
      const ui = link ? { ...state.ui, runLink: { from: real(link.from), on: real(link.on) } } : state.ui;
      return { ...state, chats, threads: { ...state.threads, [a.bot]: rows }, ui: on ? { ...ui, thread: a.row.thread } : ui };
    }
    case "thread.splitWait":
      return touchChat(state, a.bot, (c) => (c.turn || c.pendingTurn ? c : { ...c, pendingTurn: a.id }));
    case "thread.note":
      return touchChat(state, a.bot, (c) => {
        if (c.items.some((i) => i.id === a.item.id)) return c;
        // right under the answer and the lines already under it; at the end when that answer is not here
        let at = c.items.findIndex((i) => i.id === a.message);
        if (at < 0) at = c.items.length;
        else {
          at += 1;
          while (at < c.items.length && (c.items[at].kind === "threadLink" || c.items[at].kind === "threadRoute")) at += 1;
        }
        return withItems(c, [...c.items.slice(0, at), a.item, ...c.items.slice(at)]);
      });
    case "thread.routed":
      return touchChat(state, a.bot, (c) =>
        withItems(
          c,
          c.items.map((i) => (i.kind === "threadRoute" && i.id === a.id ? { ...i, done: a.done, error: a.error, openError: a.openError } : i)),
        ),
      );
    case "thread.gone": {
      const list = state.threads[a.bot];
      const key = threadKey(a.bot, a.thread);
      if (!list?.some((r) => r.thread === a.thread) && !state.chats[key] && state.ui.thread !== a.thread) return state;
      const chats = { ...state.chats };
      delete chats[key];
      const { [key]: _gone, ...unread } = state.unread;
      const open = state.selectedBot === a.bot && state.ui.thread === a.thread;
      return {
        ...state,
        chats,
        unread,
        threads: { ...state.threads, [a.bot]: (list ?? []).filter((r) => r.thread !== a.thread) },
        ui: open ? { ...state.ui, thread: null } : state.ui,
      };
    }
    case "watch.missed":
      return a.count > 0 && a.bot !== openChatKey(state)
        ? { ...state, unread: { ...state.unread, [a.bot]: (state.unread[a.bot] ?? 0) + a.count } }
        : state;
    case "chat.restored":
      return touchChat(state, a.bot, (c) => {
        // what the person sent (or sent again) while the restore ran came after it, with all below that was not there
        const had = new Set(ofTurns(a.before));
        const ids = ofTurns(c.items);
        const sent = ids.findIndex((id) => id.startsWith("local-") && !had.has(id));
        return { ...c, restored: { at: a.now, shown: new Set(ids.filter((id, at) => sent < 0 || at < sent || had.has(id))) } };
      });
    case "approval.invalidate":
      return touchChat(state, a.bot, c => invalidateApproval(c, a.previousSeq));
    case "chat.opened":
      return touchChat(state, a.bot, (c) => {
        const next = applyOpened(c, a.res, a.now, a.bot, a.since, !!a.thread || !isSessionChat(a.bot));
        const changed = !!c.sessionId && next.sessionId !== c.sessionId;
        return {
          ...next,
          ...(changed ? { suggestion: undefined, suggestionTurn: undefined } : {}),
          threadOwner: a.threadOwner ?? c.threadOwner,
          openError: null,
          // A read already in flight at the gap can update history, but only the follow-up confirms approval.
          openedOn: a.previewOnly ? undefined :
            a.approvalSeq === undefined || a.approvalSeq === (c.approvalSeq ?? 0) ? state.connectionId : c.openedOn,
        };
      });
    case "persistent.submit":
      if (state.chats[a.bot]?.sessionId !== a.session) return state;
      return touchChat(state, a.bot, c => {
        const pending = c.persistentStarts ?? [];
        if (a.phase === "begin") return { ...c, persistentStarts: [...pending, { id: a.id }] };
        const started = a.key && c.items.some(i => i.kind === "activity" && i.turn.admissionKey === a.key);
        const persistentStarts = pending.filter(p => p.id !== a.id);
        if (a.key && !started && persistentStarts.length < pending.length) {
          persistentStarts.push({ id: a.id, key: a.key });
        }
        return { ...c, persistentStarts };
      });
    case "chat.persistent":
      return state.chats[a.bot]?.sessionId === a.session && !!state.chats[a.bot].persistent !== a.present
        ? touchChat(state, a.bot, (c) => ({ ...c, persistent: a.present }))
        : state;
    case "chat.resumedAnswer":
      return state.chats[a.bot] ? touchChat(state, a.bot, (c) => resumedAnswer(c, a.turn, a.messages)) : state;
    case "local.user":
      return touchChat(state, a.bot, (c0) => {
        // the running turn's answer stays above this message (answerSlot) when it is held (it goes out after the
        // turn, so the answer never covers it) or typed once the answer already shows; one steered in joins the
        // turn, so the answer and the live dots come under it, as in a messenger
        const c = c0.turn && !c0.turn.before && !a.steer && (a.held || a.queued || answerSoFar(c0.turn)) ? patchTurn(c0, (t) => ({ ...t, before: a.id })) : c0;
        const next = withItems(a.silent ? c : { ...c, sends: (c.sends ?? 0) + 1 }, [
          ...c.items,
          {
            kind: "user",
            id: a.id,
            ts: a.now / 1000,
            text: a.text,
            ...(a.target ? { target: a.target } : {}),
            ...(a.filesLost ? { filesLost: true } : {}),
            ...(a.reply ? { reply: a.reply } : {}),
            ...(a.files?.length ? { files: a.files } : {}),
            ...(a.sent !== undefined && a.sent !== a.text ? { sent: a.sent } : {}),
            ...(a.skills?.length ? { skills: a.skills } : {}),
            ...(a.held ? { held: true } : {}),
            // A file queued directly in Hermes can start before chat.send returns.
            ...(a.queued ? { waiting: true } : {}),
            ...(/^\s*\/goal(?:\s|$)/i.test(a.text) ? { goalWait: "sent" as const } : {}),
            ...(a.held && a.steer ? { autoSteer: true } : {}),
          },
        ]);
        const queued = a.held ? { ...next, queue: [...(c.queue ?? []), a.id] } : next;
        return a.held && a.steer ? liveBeside(queued, a.id, 1) : queued;
      });
    case "target.set":
      return touchChat({ ...state, replyTo: { ...state.replyTo, [a.bot]: null } }, a.bot, c => ({ ...c, target: a.target }));
    case "reply.set":
      if (a.chip) state = touchChat(state, a.bot, c => ({ ...c, target: undefined }));
      return { ...state, replyTo: { ...state.replyTo, [a.bot]: a.chip } };
    case "suggestion.drop":
      return state.chats[a.bot]?.suggestion === undefined ? state : touchChat(state, a.bot, (c) => ({ ...c, suggestion: undefined }));
    case "suggestion.profile.state":
      return { ...(a.invalidate ? invalidateSuggestionProfile(state, a.bot) : state), suggestionProfiles: { ...state.suggestionProfiles, [a.bot]: a.entry } };
    case "chat.lost":
      return state.chats[a.bot] ? touchChat(state, a.bot, (c) => ({ ...c, lost: a.lost })) : state;
    case "send.ok": {
      if (!state.chats[a.bot]) return state;
      return touchChat(state, a.bot, c => {
        const started = a.admissionKey && c.items.some(i => i.kind === "activity" && i.turn.admissionKey === a.admissionKey);
        const items = c.items.map(i => {
          if (i.kind !== "user" || i.id !== a.id) return i;
          const row = { ...i };
          if (a.inputId) row.inputId = a.inputId;
          if (a.admissionKey) row.admissionKey = a.admissionKey;
          // A late acknowledgement cannot put a consumed file back in the queue.
          if (started) {
            delete row.waiting;
            delete row.goalWait;
          } else if (a.paused && row.readAt === undefined) row.waiting = true;
          if (!row.waiting && !row.error && !row.held) row.readAt ??= a.now;
          return row;
        });
        return { ...c, items };
      });
    }
    case "send.retry":
      return touchChat(state, a.bot, (c) => ({
        ...withItems(c, c.items.map((i) => i.kind === "user" && i.id === a.id ?
          (({ error: _e, unsure: _n, steerUnknown: _u, steerUnused: _s, steerPending: _p, readAt: _r, ...m }) => ({ ...m, held: true }))(i) : i)),
        queue: [...(c.queue ?? []).filter((id) => id !== a.id), a.id],
        sends: (c.sends ?? 0) + 1,
      }));
    case "send.failed":
      return touchChat(state, a.bot, (c) => ({
        ...withItems(
          c,
          c.items.map((i) => (i.kind === "user" && i.id === a.id ? (({ readAt: _r, waiting: _w, ...m }) => ({ ...m, error: a.error, ...(a.unsure ? { unsure: true } : {}) }))(i) : i)),
        ),
        ...(c.pendingTurn === a.id ? { pendingTurn: null } : {}),
      }));
    case "queue.take":
    case "queue.front":
    case "queue.steering":
    case "queue.steered":
    case "queue.drop":
    case "queue.idle":
      return state.chats[a.bot] ? touchChat(state, a.bot, (c) => reduceQueue(c, a)) : state;
    case "event":
      return withSuggestionEvent(state, reduceEvent(state, a.ev, a.now), a.ev);
    case "approval.resolved":
      return touchChat(state, a.bot, (c) =>
        doneWaiting(
          withItems(
            c,
            c.items.map((i) =>
              i.kind === "approval" && i.request_id === a.request_id
                ? { ...i, resolved: a.choice, ...(a.include && i.jobs ? { off: i.jobs.map((j) => j.index).filter((n) => !a.include!.includes(n)) } : {}) }
                : i,
            ),
          ),
        ),
      );
    case "approval.job":
      if (!state.chats[a.bot]) return state;
      return touchChat(state, a.bot, (c) =>
        withItems(
          c,
          c.items.map((i) =>
            i.kind === "approval" && i.request_id === a.request_id && !i.resolved
              ? { ...i, off: [...(i.off ?? []).filter((n) => n !== a.index), ...(a.on ? [] : [a.index])] }
              : i,
          ),
        ),
      );
    case "secure.sending":
    case "secure.settled":
      return touchChat(state, a.bot, (c) =>
        doneWaiting(withItems(c, c.items.map((i) => {
          if (i.kind !== "secure" || i.request_id !== a.request_id) return i;
          if (a.type === "secure.sending") return { ...i, sending: a.on || undefined };
          return { ...i, sending: undefined, expired: undefined, outcome: a.outcome };
        }))),
      );
    case "clarify.resolved":
      return touchChat(state, a.bot, (c) =>
        doneWaiting(
          withItems(
            c,
            c.items.map((i) =>
              i.kind === "clarify" && i.request_id === a.request_id
                ? { ...i, answer: a.answer, ...(a.answers ? { answers: a.answers } : {}) }
                : i,
            ),
          ),
        ),
      );
    case "clarify.draft":
      if (!state.chats[a.bot]) return state;
      return touchChat(state, a.bot, (c) =>
        withItems(
          c,
          c.items.map((i) => {
            if (i.kind !== "clarify" || i.request_id !== a.request_id || i.answer !== undefined) return i;
            const from = { ...i.from };
            for (const { key, ...q } of askQuestions(i)) {
              const began = answerIn(a.draft, { key, ...q }) !== answerIn(i.draft, { key, ...q }) || (a.draft.typing === key && i.draft?.typing !== key);
              if (began) from[key] ??= i.kept?.[key]?.rev ?? 0;
            }
            return { ...i, draft: a.draft, from };
          }),
        ),
      );
    case "clarify.kept":
      return touchChat(state, a.bot, (c) => withItems(c, c.items.map((i) => {
        if (i.kind !== "clarify" || i.request_id !== a.request_id) return i;
        const q = askQuestions(i).find((x) => x.key === a.key);
        const was = i.kept?.[a.key];
        if (!q || (!a.mine && a.rev < (was?.rev ?? 0))) return i;
        const now = was && a.rev < was.rev ? was : { answer: a.answer, rev: a.rev }; // another page was faster than this reply
        const here = answerIn(i.draft, q);
        const typing = i.draft?.typing === a.key;
        const { [a.key]: began, ...from } = i.from ?? {};
        // still to be saved: a change made here that this news is not about
        const waits = a.mine ? typing || here !== a.mine.sent : began !== undefined;
        const lost = !waits && here !== now.answer && typedIn(i.draft, a.key) && (a.mine ? !a.mine.saved : !!i.unsaved?.includes(a.key));
        const others = i.unsaved?.filter((k) => k !== a.key) ?? [];
        return {
          ...i,
          kept: { ...i.kept, [a.key]: now },
          from: waits ? { ...from, [a.key]: a.mine?.saved ? a.rev : (began ?? now.rev) } : from,
          unsaved: lost ? [...others, a.key] : others,
          ...(waits || lost || here === now.answer ? {} : { draft: { ...i.draft, done: i.draft?.done ?? [], picks: { ...i.draft?.picks, [a.key]: pickOf(now.answer, q.choices, q.multi) } } }),
        };
      })));
    case "clarify.unsaved":
      return touchChat(state, a.bot, (c) => withItems(c, c.items.map((i) => {
        if (i.kind !== "clarify" || i.request_id !== a.request_id || i.answer !== undefined) return i;
        const { [a.key]: _, ...from } = i.from ?? {};
        return {
          ...i,
          from,
          draft: i.draft && { ...i.draft, typing: i.draft.typing === a.key ? undefined : i.draft.typing },
          unsaved: i.unsaved?.includes(a.key) ? i.unsaved : [...(i.unsaved ?? []), a.key],
        };
      })));
    case "clarify.late":
      return touchChat(state, a.bot, (c) =>
        withItems(c, c.items.map((i) => (i.kind === "clarify" && i.request_id === a.request_id ? { ...i, late: true } : i))));
    case "clarify.sending":
      if (!state.chats[a.bot]) return state;
      return touchChat(state, a.bot, (c) =>
        withItems(
          c,
          c.items.map((i) => {
            if (i.kind !== "clarify" || i.request_id !== a.request_id) return i;
            const { sending: _was, ...rest } = i;
            return a.on ? { ...rest, sending: true } : rest;
          }),
        ),
      );
    case "elsewhere":
      return {
        ...state,
        elsewhere: { ...state.elsewhere, [a.bot]: [...a.sessions].sort((x, y) => y.last_active - x.last_active) },
      };
    case "routines":
      return { ...state, routines: { ...state.routines, [a.bot]: a.routines } };
    case "automations":
      return { ...state, automations: a.automations };
    case "automations.proof":
      return { ...state, automationsProof: a.proof };
    case "rooms.loaded": {
      const active = a.rooms.filter((r) => !r.disbanded);
      const keepRoom =
        state.ui.roomId && active.some((r) => r.room_id === state.ui.roomId)
          ? state.ui.roomId
          : active[0]?.room_id ?? null;
      return {
        ...state,
        rooms: active,
        roomsSeatable: Array.isArray(a.seatable) ? a.seatable : state.roomsSeatable,
        roomsCanEditMembers: typeof a.canEditMembers === "boolean" ? a.canEditMembers : state.roomsCanEditMembers,
        roomsLoaded: true,
        ui: {
          ...state.ui,
          roomId: keepRoom,
          roomFromKanban: state.ui.roomFromKanban && keepRoom === state.ui.roomId,
          roomsCreating: active.length === 0 && state.ui.view === "rooms" ? true : state.ui.roomsCreating,
        },
      };
    }
    case "cloud.loading":
      return { ...state, cloudLoading: a.loading };
    case "cloud.loaded":
      return { ...state, cloud: a.cloud, cloudLoading: false };
    case "platforms":
      return { ...state, platforms: a.platforms };
    case "ui.automations":
      return {
        ...state,
        ui: {
          ...state.ui,
          view: "automations",
          back: backOf(state.ui),
          automationsBot: a.bot ?? null,
          automationsProofOpen: a.openProof ?? false,
          automationsProofApprox: a.proofApprox ?? false,
          automationsProofTs: a.approxTs ?? null,
          ...(a.job !== undefined ? { automation: a.job } : {}),
        },
      };
    case "ui.plugins":
      return { ...state, ui: { ...state.ui, view: "plugins", back: backOf(state.ui), ...(a.bot ? { pluginsBot: a.bot } : {}) } };
    case "ui.apps":
      return { ...state, ui: { ...state.ui, view: "apps", back: backOf(state.ui), ...(a.bot ? { appsBot: a.bot } : {}) } };
    case "ui.swarm":
      return { ...state, ui: { ...state.ui, view: "swarm", back: backOf(state.ui),
        swarmTarget: a.run ? { run: a.run, ticket: a.ticket, nonce: (state.ui.swarmTarget?.nonce ?? 0) + 1 } : undefined } };
    case "ui.tasks":
      return { ...state, ui: { ...state.ui, view: "tasks", back: backOf(state.ui) } };
    case "ui.threads":
      return { ...state, ui: { ...state.ui, view: "threads", back: backOf(state.ui) } };
    case "ui.space":
      return { ...state, ui: { ...state.ui, view: "space", spaceId: a.id, back: backOf(state.ui) } };
    case "ui.rooms": {
      const nextRoom =
        a.roomId !== undefined
          ? a.roomId
          : state.ui.roomId && state.rooms.some((r) => r.room_id === state.ui.roomId)
            ? state.ui.roomId
            : state.rooms[0]?.room_id ?? null;
      const creating = a.create !== undefined ? a.create : state.roomsLoaded ? !nextRoom : false;
      return {
        ...state,
        ui: {
          ...state.ui,
          view: "rooms",
          back: backOf(state.ui),
          roomId: nextRoom,
          roomFromKanban: !!a.fromKanban && !!nextRoom && !creating,
          roomsCreating: creating,
        },
      };
    }
    case "ui.lang": {
      const chats = { ...state.chats };
      for (const [key, chat] of Object.entries(chats)) {
        const waiting = chat.turn?.waitingFor;
        if (waiting) chats[key] = patchTurn(chat, (t) => ({ ...t, ...waitingStatus(waiting, a.lang) }));
      }
      return { ...state, chats, ui: { ...state.ui, lang: a.lang } };
    }
    case "models":
      if (state.models[a.bot] && JSON.stringify(state.models[a.bot]) === JSON.stringify(a.options)) return state;
      return { ...state, models: { ...state.models, [a.bot]: a.options } };
    case "model.set": {
      const next = touchChat(state, a.bot, (c) => ({
        ...c,
        model: a.current.model,
        provider: a.current.provider,
        reasoning: a.current.reasoning,
        reasoningWire: a.current.reasoning_wire ?? "",
        modelRestore: a.current.restore,
        modelDecision: a.current.decision,
        modelDecidedAt: a.current.decidedAt,
      }));
      return {
        ...next,
        bots: next.bots.map((b) =>
          b.name === a.bot ? { ...b, model: a.current.model, provider: a.current.provider } : b,
        ),
        // the current pick, and the levels of the route it now runs on when the bridge says (a model switch)
        models: next.models[a.bot]
          ? {
              ...next.models,
              [a.bot]: {
                ...next.models[a.bot],
                current: { model: a.current.model, provider: a.current.provider, reasoning: a.current.reasoning, reasoning_wire: a.current.reasoning_wire },
                ...(a.current.reasoning_levels?.length ? { reasoning_levels: a.current.reasoning_levels } : {}),
              },
            }
          : next.models,
      };
    }
    case "thread.model":
      // the thread's chat alone: the bot's row, its main chat and `models[bot].current` keep the main chat's model
      return touchChat(state, threadKey(a.bot, a.thread), (c) => ({
        ...c,
        model: a.current.model,
        provider: a.current.provider,
        reasoning: a.current.reasoning,
        reasoningWire: a.current.reasoning_wire ?? "",
        reasoningLevels: routeLevels(c, a.current),
        modelRestore: a.current.restore,
        modelDecision: a.current.decision,
        modelDecidedAt: a.current.decidedAt,
      }));
    case "ui.panel": {
      const open = a.open ?? !state.ui.panelOpen;
      // closing the panel also restores it: it opens again at its own width
      return { ...state, ui: { ...state.ui, panelOpen: open, ...(open ? {} : { panelMax: false }) } };
    }
    case "ui.chatPreview":
      return { ...state, ui: { ...state.ui, panelOpen: true, chatPreview: a.target } };
    case "ui.panelTab":
      return {
        ...state,
        ui: {
          ...state.ui,
          panelOpen: true,
          panelTab: a.tab,
          ...(state.ui.view === "session" ? { sessionPanelTab: normalizeSessionTab(a.tab) } : {}),
        },
      };
    case "ui.run": {
      const { selectedBot: bot, ui } = state;
      const on = bot && ui.view !== "session" ? { bot, thread: ui.thread } : null;
      const runLink = on && { from: a.from ?? on, on };
      return { ...state, ui: { ...ui, panelOpen: true, panelTab: "runs", sessionPanelTab: "runs", runId: a.run, runLink } };
    }
    case "ui.panelMax":
      return {
        ...state,
        ui: {
          ...state.ui,
          panelMax: a.open,
          ...(a.open
            ? {
                panelOpen: true,
                ...(a.tab
                  ? {
                      panelTab: a.tab,
                      ...(state.ui.view === "session" ? { sessionPanelTab: normalizeSessionTab(a.tab) } : {}),
                    }
                  : {}),
              }
            : {}),
        },
      };
    case "ui.draft":
      return { ...state, ui: { ...state.ui, draft: { bot: a.bot, text: a.text, ...(a.files?.length ? { files: a.files } : {}), n: (state.ui.draft?.n ?? 0) + 1 } } };
    case "ui.theme":
      return { ...state, ui: { ...state.ui, theme: a.theme } };
    case "ui.look":
      return { ...state, ui: { ...state.ui, look: { ...state.ui.look, ...a.look } } };
    case "ui.workspace":
      return backInChat({ ...state, ui: { ...state.ui, view: "chat" } });
    case "ui.home":
      return { ...state, computerGone: a.computerGone ?? null, ui: { ...state.ui, view: "home", panelOpen: false, panelMax: false } };
    case "ui.settings":
      return { ...state, ui: { ...state.ui, view: "settings", back: backOf(state.ui), settingsPage: a.page ?? state.ui.settingsPage } };
    case "ui.closeSettings":
      // back to the session or home the page was opened from; otherwise the chat
      return backInChat({
        ...state,
        ui: {
          ...state.ui,
          view: state.ui.back === "session" && state.ui.session ? "session" : state.ui.back === "home" ? "home" : "chat",
          back: "chat",
        },
      });
    case "system.note": {
      const next = touchChat(state, a.bot, (c) =>
        withItems(c, [...c.items, { kind: "system", id: `system-${a.now}-${c.items.length}`, ts: a.now / 1000, text: a.text }]),
      );
      return a.unread ? bumpUnread(next, a.bot) : next;
    }
    case "ui.restore": {
      const { session, runsFull, ...rest } = a.ui;
      // the snapshot's `runsFull` carries the maximised panel
      const max = runsFull && rest.panelOpen;
      return { ...state, ui: { ...state.ui, ...rest, panelMax: max, ...(session ? { view: "session" as const, session } : {}) } };
    }
    case "ui.session": {
      // a folder chat opened is read (its `fold:` key counts in the Dock until then)
      const key = a.id ? sessionKeyOf?.(a.id) : null;
      const unread = key && state.unread[key] ? { ...state.unread, [key]: 0 } : state.unread;
      return a.id
        ? { ...state, unread, ui: { ...state.ui, view: "session", session: a.id } }
        : { ...state, ui: { ...state.ui, view: state.ui.view === "session" ? "chat" : state.ui.view, session: null } };
    }
    case "ui.pin": {
      const rest = state.ui.pinned.filter((b) => b !== a.bot);
      return { ...state, ui: { ...state.ui, pinned: a.on ? [...rest, a.bot] : rest } };
    }
    case "ui.threadMode": {
      const rest = state.ui.threadModeOff.filter((b) => b !== a.bot);
      return { ...state, ui: { ...state.ui, threadModeOff: a.on ? rest : [...rest, a.bot] } };
    }
    case "ui.roster":
      return { ...state, ui: { ...state.ui, roster: a.roster } };
    case "ui.order":
      return { ...state, ui: { ...state.ui, pinned: a.pinned, roster: a.roster } };
    case "ui.focusAsk":
      return { ...state, ui: { ...state.ui, focusAsk: { bot: a.bot, id: a.id, seq: (state.ui.focusAsk?.seq ?? 0) + 1 } } };
    case "turn.reasonMoved": {
      const c = state.chats[a.bot];
      const last = c?.lastTurn;
      if (!c || !last || last.outcome !== "error" || last.error?.trim() !== a.error.trim()) return state;
      return { ...state, chats: { ...state.chats, [a.bot]: patchTurnById(c, last.id, ({ error: _, ...t }) => t) } };
    }
    case "chat.forget": {
      if (!state.chats[a.bot]) return state;
      const chats = { ...state.chats };
      delete chats[a.bot];
      // a removed thread's or replaced folder chat's unread goes with it (the Dock count sums every key)
      const { [a.bot]: _gone, ...unread } = state.unread;
      return { ...state, chats, unread };
    }
    default:
      return state;
  }
}

// ---- steer queue ------------------------------------------------------------------------------
//
// A message typed in a bot's main chat while a turn runs stays in omher (a held, waiting row) instead of going
// to Hermes at once: Hermes keeps no way to take a message back out of its own queue. When
// the turn ends the head goes out with chat.send, one at a time, each after the previous one's turn started.

export type QueueAction =
  /** The head goes out now: no longer held, moved to the end of the timeline, its turn awaited. */
  | { type: "queue.take"; bot: string; id: string; now: number }
  /** A refused steer: this one goes out next. */
  | { type: "queue.front"; bot: string; id: string }
  | { type: "queue.steering"; bot: string; id: string | null }
  /** Hermes' answer to a steer: taken (`ok`), the row joins the running turn; refused, it goes out next instead;
   *  no answer (`unknown`: Hermes may have taken it), it leaves the queue and is never sent again on its own. */
  | { type: "queue.steered"; bot: string; id: string; ok: boolean; now: number; unknown?: boolean }
  /** Drop a message waiting in omher's local queue before it goes out. */
  | { type: "queue.drop"; bot: string; id: string }
  /** A send whose turn never started (Hermes ran no turn for it): stop waiting on it. */
  | { type: "queue.idle"; bot: string; id: string };

const toEnd = (c: Chat, id: string, patch: (m: MessageItem) => MessageItem): Chat => {
  const row = c.items.find((i): i is MessageItem => i.kind === "user" && i.id === id);
  return row ? withItems(c, [...c.items.filter((i) => i !== row), patch(row)]) : c;
};

/** The running turn's live line (its activity row, where the typing dots and the answer being written sit) moved
 *  right before (`side` 0) or right after (`side` 1) user row `id`: a message steered in reads above the work it
 *  joined, a message left waiting reads under it. */
function liveBeside(c: Chat, id: string, side: 0 | 1): Chat {
  if (!c.turn) return c;
  const live = c.items.find((i) => i.kind === "activity" && i.id === c.turn!.id);
  if (!live) return c;
  const items = c.items.filter((i) => i !== live);
  const at = items.findIndex((i) => i.kind === "user" && i.id === id);
  if (at < 0) return c;
  items.splice(at + side, 0, live);
  return withItems(c, items);
}

/** Rows steered in that the stopped turn never read: no longer Steered, marked not used. Never sent
 *  again on their own: after a Stop the person decides. */
function unsteer(c: Chat, ids: string[]): Chat {
  if (!c.items.some((i) => i.kind === "user" && ids.includes(i.id) && i.steered)) return c;
  return withItems(
    c,
    c.items.map((i) => (i.kind === "user" && ids.includes(i.id) && i.steered ? { ...withoutSteered(i), steerUnknown: true, steerUnused: true } : i)),
  );
}
const withoutSteered = ({ steered: _s, readAt: _r, ...m }: MessageItem): MessageItem => m;

/** Rows steered in that the turn just consumed: the last one waits for the bot's first words after it (several
 *  consumed together get one reply, on the last, the one the bot answers last). */
function settleSteers(c: Chat, ev: { text?: string; unknown?: boolean }): Chat {
  const pending = c.items.filter((i): i is MessageItem => i.kind === "user" && (!!i.steerPending || (!!i.autoSteer && i.id === c.steering)));
  if (!pending.length) return c; // replay, or a steer from another viewer: never invent a second send
  const text = ev.text?.trim() ?? "";
  const start = text ? pending.findIndex((_, n) => pending.slice(n).map((i) => (i.sent ?? i.text).trim()).join("\n") === text) : pending.length;
  const unknown = ev.unknown || start < 0;
  const left = unknown ? pending : pending.slice(start);
  const ids = new Set(left.map((i) => i.id));
  const all = new Set(pending.map((i) => i.id));
  const items = c.items.map((i) => {
    if (i.kind !== "user" || !all.has(i.id)) return i;
    const { steerPending: _p, ...settled } = i;
    if (!ids.has(i.id)) return settled;
    const { steered: _s, autoSteer: _a, readAt: _r, steerReply: _reply, ...row } = settled;
    return { ...row, held: true, ...(unknown ? { steerUnknown: true } : { steerLeftover: true }) };
  });
  const rest = (c.queue ?? []).filter((id) => !ids.has(id));
  const next = { ...withItems(c, items), queue: unknown ? rest : [...ids, ...rest], steerAck: null,
    steeredUnread: c.steeredUnread?.filter((id) => !ids.has(id)), steering: c.steering && ids.has(c.steering) ? null : c.steering };
  return !unknown && left.length ? patchTurn(next, (t) => ({ ...t, before: left[0].id })) : next;
}

function consumeSteers(c: Chat, ids: string[]): Chat {
  const read = c.items.filter((i): i is MessageItem => i.kind === "user" && ids.includes(i.id) && !!i.steered);
  if (!read.length) return c;
  return { ...c, steerAck: { id: read[read.length - 1].id, from: c.turn?.streaming.length ?? 0 } };
}

/** The person's last row that went out (not held, not failed, not a steer whose answer never came). */
function lastSent(c: Chat): MessageItem | undefined {
  for (let k = c.items.length - 1; k >= 0; k--) {
    const i = c.items[k];
    if (i.kind === "user" && !i.held && !i.error && !i.steerUnknown) return i;
  }
  return undefined;
}

// Older peers do not distinguish goal notices from work. Only known non-starting
// controls can finish on that first notice. In particular, `/goal -- status` starts work.
function legacyGoalControl(text: string): boolean {
  const args = text.trim().replace(/^\/goal\s*/i, "");
  return /^(?:clear|stop|done)?$/i.test(args) || /^(?:status|show|pause|unwait|subgoals|wait|gate|add|remove)(?:\s|$)/i.test(args);
}

/** A keyed turn can beat its receipt: wait for send.ok rather than consuming someone else's row.
 * Unkeyed bridges consume queued inputs in FIFO order. */
function startWaiting(c: Chat, now: number, key?: string, notice?: boolean): Chat | undefined {
  const waiting = c.items.filter((i): i is MessageItem => i.kind === "user" && !i.held && !i.error && !i.steered &&
    !!(i.waiting || i.goalWait));
  if (!waiting.length) return notice !== undefined ? c : undefined;
  const first = notice !== undefined ? waiting.find(i => i.goalWait === "sent") : key
    ? waiting.find(i => i.admissionKey === key) ?? waiting.find(i => i.inputId && !i.admissionKey)
    : waiting[0];
  if (!first) return c;
  const items = c.items.map(i => {
    if (i !== first || i.kind !== "user") return i;
    const legacy = notice === undefined && !key && i.goalWait === "sent" && !i.inputId && !i.admissionKey;
    if (notice || (legacy && !legacyGoalControl(i.text))) return { ...i, goalWait: "notice" as const };
    const { waiting: _w, goalWait: _g, ...row } = i;
    return { ...row, readAt: now };
  });
  return { ...c, items };
}

/** Row `id` reached the bot at `now`: it reads "Read" (an earlier mark keeps its time). */
function markRead(c: Chat, id: string | undefined, now: number): Chat {
  if (!id || !c.items.some((i) => i.kind === "user" && i.id === id && i.readAt === undefined && !i.held && !i.error)) return c;
  return { ...c, items: c.items.map((i) => (i.kind === "user" && i.id === id ? { ...i, readAt: now } : i)) };
}

/** How long a steer's reply line may be: one glance under the bubble. */
const STEER_REPLY_MAX = 140;

/** The bot's first words after it read a steer: their first line goes under that message. No words yet (a tool call
 *  with nothing written before it), it keeps waiting for the next ones. The rest stays hidden as commentary. */
function ackSteer(c: Chat, said: string): Chat {
  const id = c.steerAck?.id;
  const line = hideSplitBlocks(said).split("\n").map((l) => l.trim()).find(Boolean);
  if (!id || !line) return c;
  const reply = line.length <= STEER_REPLY_MAX ? line : `${line.slice(0, STEER_REPLY_MAX - 1).trimEnd()}…`;
  const items = c.items.map((i) => (i.kind === "user" && i.id === id ? { ...i, steerReply: reply } : i));
  return { ...withItems(c, items), steerAck: null };
}

export function reduceQueue(c: Chat, a: QueueAction): Chat {
  const queue = c.queue ?? [];
  const without = queue.filter((x) => x !== a.id);
  switch (a.type) {
    case "queue.take": {
      if (!queue.includes(a.id)) return c;
      const moved = toEnd(c, a.id, ({ held: _h, autoSteer: _a, steerLeftover: _l, ...m }) => ({ ...m, ts: a.now / 1000 }));
      return { ...moved, queue: without, pendingTurn: a.id };
    }
    case "queue.front":
      return queue.includes(a.id) ? { ...c, queue: [a.id, ...without] } : c;
    case "queue.steering":
      return { ...c, steering: a.id };
    case "queue.steered": {
      if (!queue.includes(a.id)) return { ...c, steering: null };
      const row = c.items.find((i) => i.id === a.id && i.kind === "user");
      // A receipt already returned this row unread: its held fallback stands, whatever the late reply says.
      const leftover = row?.kind === "user" && !!row.steerLeftover;
      if (!a.ok || leftover) {
        // refused or unanswered: this row and every one behind it stop steering on their own and wait, so
        // none goes ahead of it; the running answer stays above them, as for any held message
        const waiting = withItems(c, c.items.map((i) => (i.kind === "user" && queue.includes(i.id) && i.autoSteer ? (({ autoSteer: _a, ...m }) => m)(i) : i)));
        if (a.unknown && !leftover) {
          const marked = withItems(waiting, waiting.items.map((i) => (i.kind === "user" && i.id === a.id ? { ...i, steerUnknown: true } : i)));
          return { ...marked, queue: without, steering: null };
        }
        const kept = waiting.turn && !waiting.turn.before ? patchTurn(liveBeside(waiting, a.id, 0), (t) => ({ ...t, before: a.id })) : waiting;
        return { ...kept, queue: [a.id, ...without], steering: null };
      }
      // Hermes queued it: the bot has it
      const moved = toEnd(c, a.id, ({ held: _h, autoSteer: _a, ...m }) => ({ ...m, steered: true, steerPending: true, ts: a.now / 1000, readAt: a.now }));
      // it joined the running turn: it sits before the messages still waiting (they go out after this turn), and
      // the turn's answer lands after it, still above those waiting ones
      const items = [...moved.items];
      const next = without.length ? items.findIndex((i) => i.kind === "user" && i.id === without[0]) : -1;
      if (next >= 0) items.splice(next, 0, items.pop()!);
      // the running turn's live line (dots, activity) stays under the message it now works on, as in a messenger
      const placed = liveBeside(withItems(moved, items), a.id, 1);
      const joined = placed.turn?.before === a.id ? patchTurn(placed, (t) => ({ ...t, before: without[0] })) : placed;
      return { ...joined, queue: without, steering: null, steeredUnread: [...(c.steeredUnread ?? []), a.id] };
    }
    case "queue.drop": {
      if (!queue.includes(a.id) && !c.items.some(i => i.id === a.id && i.kind === "user" && i.error && i.target && !i.unsure)) return c;
      const base = withItems(c, c.items.filter((i) => i.id !== a.id));
      const patched = c.turn?.before === a.id ? patchTurn(base, (t) => ({ ...t, before: without[0] })) : base;
      return { ...patched, queue: without, ...(c.steering === a.id ? { steering: null } : {}) };
    }
    case "queue.idle":
      return c.pendingTurn === a.id ? { ...c, pendingTurn: null } : c;
  }
}

/** The held row that goes out now, or null: the bridge is up, the chat was read, no turn runs, no send is waiting
 *  for its turn to start, and no steer is waiting for Hermes' answer. */
export function queueReady(state: AppState, bot: string): string | null {
  const c = state.chats[bot];
  if (!c?.queue?.length || state.conn !== "open" || !c.loaded || c.turn || c.pendingTurn || c.stale || c.steering) return null;
  return c.queue[0];
}

/** The drafts to save before a reload or quit, with every chat's held messages (and unknown steers) put back in
 *  its box in queue order, above what was typed there: nothing typed is lost (files are not kept, only the text). */
export function heldDrafts(
  state: AppState,
  drafts: Record<string, string>,
  pending: Record<string, readonly SavedHeldItem[]> = {},
): Record<string, string> {
  const out = { ...drafts };
  const keys = new Set([...Object.keys(pending), ...Object.keys(state.chats)]);
  for (const key of keys) {
    // Non-file items still waiting in pendingRestoredQueues were stripped from drafts at boot
    // by stripSavedHeldFromDrafts and have not yet moved into state.chats[key].queue.
    // File-bearing items stay in drafts directly and must not be prepended again.
    const pendingTexts = (pending[key] ?? [])
      .filter((item) => !item.target && !item.files?.length)
      .map((item) => item.text.trim())
      .filter(Boolean);
    const c = state.chats[key];
    const liveTexts = c
      ? (() => {
          const byId = new Map(c.items.flatMap((i) => (i.kind === "user" ? [[i.id, i] as const] : [])));
          const waiting = [
            ...new Set([
              ...(c.queue ?? []),
              ...c.items.filter((i) => i.kind === "user" && (i.steerUnknown || i.steerPending || i.error)).map((i) => i.id),
            ]),
          ];
          return waiting.filter(id => !byId.get(id)?.target).map((id) => byId.get(id)?.text?.trim() ?? "").filter(Boolean);
        })()
      : [];
    const texts = [...pendingTexts, ...liveTexts];
    if (!texts.length) continue;
    const typed = out[key]?.trim();
    out[key] = [...texts, ...(typed ? [typed] : [])].join("\n");
  }
  return out;
}

/** The jobs unticked on open schedule cards, by request id, so a reload does not tick them again. Numbers only: no job
 *  text is stored. An entry goes when its card is answered, withdrawn or replaced. */
const JOBS_OFF_KEY = "omher.jobsOff";
const JOBS_OFF_MAX = 20;
function readJobsOff(): Record<string, number[]> {
  try {
    const all: unknown = JSON.parse(readStored(JOBS_OFF_KEY, "sessionStorage") || "{}");
    if (!all || typeof all !== "object") return {};
    return Object.fromEntries(Object.entries(all).filter(([, v]) => Array.isArray(v) && v.every(Number.isInteger)));
  } catch {
    return {};
  }
}
function saveJobsOff(requestId: string, off: number[] = []): void {
  const { [requestId]: had, ...rest } = readJobsOff();
  if (!had && !off.length) return;
  const all = [...Object.entries(rest), ...(off.length ? [[requestId, off] as const] : [])].slice(-JOBS_OFF_MAX);
  saveStored(JOBS_OFF_KEY, all.length ? JSON.stringify(Object.fromEntries(all)) : null, "sessionStorage");
}

/** Same-window reload survival for text-only held queue items (survives Ctrl+R / F5, clears on full app close). */
// Older unscoped queues have no provable destination. Their text remains in the resume draft.
export const HELD_QUEUE_KEY = "omher.heldQueue.local";
function heldQueueKey(): string | null {
  if (!modeIsKnown()) return null;
  const { mode, host, port } = serverMode();
  if (mode === "local") return HELD_QUEUE_KEY;
  return host ? `omher.heldQueue.remote:${host}:${port ?? ""}` : null;
}
const HELD_QUEUE_MAX_CHATS = 40;
const HELD_QUEUE_MAX_ITEMS = 20;
const HELD_QUEUE_MAX_TEXT = 20_000;

export interface SavedHeldItem {
  text: string;
  wire: string;
  tsMs: number;
  afterId?: string;
  target?: MessageReply;
  reply_to?: string;
  reply?: { source: string; label: string };
  skills?: string[];
  /** The files it was held with: their names only (the bytes cannot cross a reload), so the restored bubble says
   *  they were not kept instead of the row vanishing. */
  files?: { name: string; size: number; kind: SentFile["kind"] }[];
}

const SAVED_FILE_KINDS = new Set<string>(["image", "video", "file"]);

export function readSavedHeldQueues(): Record<string, SavedHeldItem[]> {
  if (typeof sessionStorage === "undefined") return {};
  try {
    const storageKey = heldQueueKey();
    if (!storageKey) return {};
    const raw = sessionStorage.getItem(storageKey);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const out: Record<string, SavedHeldItem[]> = {};
    let chatCount = 0;
    for (const [key, val] of Object.entries(parsed as Record<string, unknown>)) {
      if (chatCount >= HELD_QUEUE_MAX_CHATS) break;
      if (!key || key.length > 256 || !Array.isArray(val)) continue;
      const items: SavedHeldItem[] = [];
      for (const entry of val) {
        if (items.length >= HELD_QUEUE_MAX_ITEMS) break;
        if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
        const e = entry as Record<string, unknown>;
        if (typeof e.text !== "string" || typeof e.wire !== "string" || typeof e.tsMs !== "number" || !Number.isFinite(e.tsMs)) continue;
        const text = e.text.slice(0, HELD_QUEUE_MAX_TEXT);
        const wire = e.wire.slice(0, HELD_QUEUE_MAX_TEXT);
        const files = Array.isArray(e.files)
          ? e.files
              .filter(
                (f): f is { name: string; size: number; kind: SentFile["kind"] } =>
                  !!f && typeof f === "object" && typeof f.name === "string" && f.name.length <= 256 &&
                  typeof f.size === "number" && Number.isFinite(f.size) && SAVED_FILE_KINDS.has(f.kind),
              )
              .slice(0, 20)
              .map(({ name, size, kind }) => ({ name, size, kind }))
          : [];
        // a picture sent on its own has no text: its file names are what it holds
        if (!files.length && (!text.trim() || !wire.trim())) continue;
        const item: SavedHeldItem = { text, wire, tsMs: e.tsMs, ...(files.length ? { files } : {}) };
        if ("target" in e) {
          const ref = e.target as MessageReply;
          if (
            !ref || typeof ref !== "object" || Array.isArray(ref) || e.reply_to
            || typeof ref.id !== "string" || !ref.id || ref.id.length > 32
            || typeof ref.stamp !== "string" || ref.stamp.length !== 64
            || typeof ref.request !== "string" || !ref.request || ref.request.length > 64
            || ("excerpt" in ref && (typeof ref.excerpt !== "string" || !ref.excerpt.trim() || ref.excerpt.length > MAX_REPLY_EXCERPT))
          ) continue;
          item.target = { id: ref.id, stamp: ref.stamp, request: ref.request, ...(ref.excerpt ? { excerpt: ref.excerpt } : {}) };
        }
        if (typeof e.afterId === "string" && e.afterId && e.afterId.length <= 256) item.afterId = e.afterId;
        if (typeof e.reply_to === "string" && e.reply_to && e.reply_to.length <= 256) item.reply_to = e.reply_to;
        if (e.reply && typeof e.reply === "object" && !Array.isArray(e.reply)) {
          const r = e.reply as Record<string, unknown>;
          if (typeof r.source === "string" && typeof r.label === "string" && r.source.length <= 256 && r.label.length <= 256) {
            item.reply = { source: r.source, label: r.label };
          }
        }
        if (Array.isArray(e.skills)) {
          const skills = e.skills.filter((s): s is string => typeof s === "string" && s.length > 0 && s.length <= 128).slice(0, 20);
          if (skills.length) item.skills = skills;
        }
        items.push(item);
      }
      if (items.length) {
        out[key] = items;
        chatCount += 1;
      }
    }
    return out;
  } catch {
    return {};
  }
}

export function saveHeldQueues(next: Record<string, SavedHeldItem[]>): void {
  if (typeof sessionStorage === "undefined") return;
  try {
    const storageKey = heldQueueKey();
    if (!storageKey) return;
    if (Object.keys(next).length) sessionStorage.setItem(storageKey, JSON.stringify(next));
    else sessionStorage.removeItem(storageKey);
  } catch {
    /* storage full or unavailable */
  }
}

export const sessionHeldQueueStorage = {
  read: readSavedHeldQueues,
  save: saveHeldQueues,
};

/** Remove saved held-queue texts from resume drafts when sessionStorage is restoring those items to the timeline
 *  queue (handles mixed queues where a file/autoSteer item precedes text-only items, and prevents duplicate display). */
export function stripSavedHeldFromDrafts(
  drafts: Record<string, string>,
  saved: Record<string, SavedHeldItem[]>,
): Record<string, string> {
  const out = { ...drafts };
  for (const [key, items] of Object.entries(saved)) {
    let cur = out[key];
    if (!cur || !items.length) continue;
    let cursor = 0;
    for (const item of items) {
      // one held with files comes back as a row that was not sent (its files cannot cross a reload): its words stay
      // in the box, to go again with the files attached once more
      if (item.target || item.files?.length) continue;
      const needle = item.text.trim();
      if (!needle) continue;
      let idx = cur.indexOf(needle, cursor);
      while (idx !== -1) {
        const leftOk = idx === 0 || cur[idx - 1] === "\n";
        const end = idx + needle.length;
        const rightOk = end === cur.length || cur[end] === "\n";
        if (leftOk && rightOk) {
          const before = idx > 0 ? cur.slice(0, idx - 1) : "";
          const after = end < cur.length ? cur.slice(end + 1) : "";
          cur = before && after ? `${before}\n${after}` : before || after;
          cursor = before ? before.length + 1 : 0;
          break;
        }
        idx = cur.indexOf(needle, idx + 1);
      }
    }
    if (cur) out[key] = cur;
    else delete out[key];
  }
  return out;
}

/** Whether a message typed now in `bot`'s main chat is held instead of sent: a turn runs, others wait before it,
 *  a send's turn has not started, or the chat is being read again after the bridge came back. */
/** The view a page returns to: the one it was opened from, or (page to page) where the first page returns. */
function backOf(ui: Ui): Ui["back"] {
  return ui.view === "chat" || ui.view === "session" || ui.view === "home" ? ui.view : ui.back;
}

/** Hermes' run states that mean a routine failed (the bridge's FAILED_RUN). */
const FAILED_ROUTINE = new Set(["error", "failed", "failure", "delivery_failed", "blocked_config"]);

/** Files sent in `bot`'s chat go to Hermes' own queue at once (`chat.send` with `queued`) instead of the app's: a turn
 *  runs there, the bridge is up, the chat was read since it came back, and nothing the app holds waits ahead of them
 *  (a row being steered into the turn does not wait: the files run after that turn either way). */
export function toHermesQueue(state: AppState, bot: string): boolean {
  const c = state.chats[bot];
  if (!c?.turn || state.conn !== "open" || !c.loaded || c.stale || c.pendingTurn) return false;
  return (c.queue ?? []).every((q) => c.items.some((i) => i.kind === "user" && i.id === q && i.autoSteer));
}

export function mustHold(state: AppState, bot: string): boolean {
  const c = state.chats[bot];
  return !!c && (!!c.turn || !!c.queue?.length || !!c.pendingTurn || !!c.stale || !!c.steering);
}

// ---- selectors ------------------------------------------------------------------------------

/** A reset can replace the conversation without changing its runtime id or running state. */
export function approvalModeKey(state: AppState, key: string): string | null {
  const chat = state.chats[key];
  if (state.conn !== "open" || !chat?.loaded || !chat.sessionId || chat.stale || chat.openError ||
      chat.openedOn !== state.connectionId) return null;
  return JSON.stringify([state.connectionId, key, chat.sessionId, chat.approvalSeq ?? 0, chat.resetSeq ?? 0]);
}

/**
 * The bot's timeline: its chat rows in order. The bot's sessions elsewhere (Slack, Discord, cron) are not placed in
 * it: the header's "N other places" and the side panel show them (answers from other channels in this chat,
 * with nothing saying where they came from, made the chat hard to follow).
 */
export function selectTimeline(state: AppState, bot: string): TimelineItem[] {
  return state.chats[bot]?.items ?? EMPTY_ITEMS;
}
const EMPTY_ITEMS: ChatItem[] = [];

// Only the mounted timeline asks for a revision. Inherit the token across text appends
// and clock-only heartbeats, never the old chat, row array or stream.
const timelineRevisions = new WeakMap<Chat, symbol>();

/** Pair with the visible answer text. Not a revision for raw readers or the stall clock. */
export function timelineRevision(chat: Chat | undefined) {
  if (!chat) return;
  let revision = timelineRevisions.get(chat);
  if (!revision) timelineRevisions.set(chat, revision = Symbol());
  return revision;
}

/** One approval or question still waiting on the person, in any bot's chat. */
export interface Ask {
  bot: string;
  item: ApprovalItem | ClarifyItem | SecureItem;
  /** seconds since epoch */
  ts: number;
}

/** False once the ask is answered, expired, or what raised it is gone: the turn it was asked in is over (it went
 *  unanswered), or the subagent that asked has ended. An ask of a subagent follows that subagent, not the turn: a
 *  background one runs on after the turn and still waits for the answer (Claude Code asks after its `result`, and
 *  keeps waiting on an ask its turn left open). An ask raised while no turn ran stays open until answered, expired
 *  (the agent withdrew it, or its session ended) or its subagent ends. */
export function askOpen(items: ChatItem[], it: ApprovalItem | ClarifyItem | SecureItem): boolean {
  if (it.expired) return false;
  if (it.kind === "secure") return !it.outcome; // the bridge closes it itself (rule 121)
  if (it.kind === "approval" ? !!it.resolved : it.answer !== undefined) return false;
  let sub: SubagentRow | undefined;
  let owner: number | undefined;
  for (const i of items) {
    if (i.kind !== "activity") continue;
    if (i.turn.startedAt <= it.ts * 1000 + 1) owner = i.turn.endedAt ?? -1;
    if (it.subagent?.id) for (const f of i.turn.fanouts ?? []) sub = f.subs.find((s) => s.id === it.subagent!.id) ?? sub;
  }
  if (sub) return !subagentEnded(sub);
  return !!it.outside || owner === undefined || owner === -1;
}

const asksByChats = new WeakMap<AppState["chats"], Ask[]>();

// A delta in one chat replaces state.chats. Only that chat's rows can change its waiting cards: askOpen reads
// the same immutable array, including the owning turn and its subagents. Let old snapshots be collected.
const asksByItems = new WeakMap<ChatItem[], Ask["item"][]>();

/** Every open ask across bots, oldest first. Memoised on `state.chats`, so safe to call from render. */
export function selectAsks(state: AppState): Ask[] {
  const cached = asksByChats.get(state.chats);
  if (cached) return cached;
  const out: Ask[] = [];
  for (const [bot, chat] of Object.entries(state.chats)) {
    let waiting = asksByItems.get(chat.items);
    if (!waiting) {
      waiting = [];
      for (const it of chat.items) {
        if ((it.kind === "approval" || it.kind === "clarify" || it.kind === "secure") && askOpen(chat.items, it)) waiting.push(it);
      }
      asksByItems.set(chat.items, waiting);
    }
    for (const item of waiting) out.push({ bot, item, ts: item.ts });
  }
  out.sort((a, b) => a.ts - b.ts);
  asksByChats.set(state.chats, out);
  return out;
}

/** What the message box of a chat says while an ask is open: "kept" is a question the bridge keeps the picks of. Hermes
 *  reads a message typed meanwhile only after such a question, never as its answer. */
export function askingIn(state: AppState, key: string): boolean | "secure" | "kept" {
  const open = selectAsks(state).filter((a) => a.bot === key).map((a) => a.item);
  if (open.some((i) => i.kind === "secure")) return "secure";
  return open.some((i) => i.kind === "clarify" && i.saves) ? "kept" : open.length > 0;
}

const givenOfTotal = (answers: ClarifyAnswers) => {
  const all = Object.values(answers);
  return tr("card.givenOfTotal", { given: String(all.filter((v) => v !== null).length), n: String(all.length) });
};

/** Whether the time of an ask ran out: Hermes said so, or its end passed while the link was down. */
export const ranOut = (it: ClarifyItem, open: boolean, nowMs: number) =>
  it.expired ? it.expired === "timeout" : !open && it.answer === undefined && it.until !== undefined && nowMs >= it.until;

/** The message a late answer goes as: each question that has one the bot did not get, with the answer. "" when there is
 *  none. What was typed for a question that seems to ask for a secret never goes into a message. */
export function lateMessage(it: ClarifyItem): string {
  const rows = askQuestions(it).flatMap((q) => {
    const p = it.draft?.picks[q.key];
    if (q.id !== undefined && it.got && answerIn(it.draft, q) === (it.got[q.id] ?? null)) return [];
    const all = asksSecret(q.question) || !p ? [] : [...p.chosen.map(plainChoice), ...(p.other.trim() ? [p.other.trim()] : [])];
    return all.length ? [`- ${q.question.trim()}\n  → ${all.join(", ")}`] : [];
  });
  return rows.length ? `${tr("card.lateHead")}\n${rows.join("\n")}` : "";
}

/** Who an ask comes from, as the Needs-you list names it: the bot's name, or for a SESSIONS chat its route's
 *  label (the session's folder and agent, "web-app · Claude Code"). */
export function askFrom(state: AppState, key: string): string {
  return chatRoute(key)?.label ?? botShown(state, key);
}

/** An approval's title in the person's language. Hermes words it in English (its pattern's description, or the
 *  bridge's "Allow this command?"): a title it is known to send reads in the UI's language, and any other stays as
 *  Hermes wrote it in English and reads "Approval needed" in the others (its words stay in the card's tooltip). */
export function approvalTitle(title: string | undefined): string {
  const known: Record<string, Key> = { "Allow this command?": "ask.allowThis" };
  if (!title) return tr("card.approvalNeeded");
  if (known[title]) return tr(known[title]);
  return lang() === "en" ? title : tr("card.approvalNeeded");
}

/** Hermes uses this exact display target for a plugin's tool gate. Keep every other command verbatim. */
export function approvalTool(it: Pick<ApprovalItem, "command" | "plan">): string | undefined {
  return it.plan ? undefined : /^<([A-Za-z_][A-Za-z0-9_-]{0,63})> \(plugin approval rule\)$/.exec(it.command)?.[1];
}

/** The jobs of a card an allow would keep, in the card's order. */
export const keptJobs = (it: ApprovalItem): ApprovalJob[] => (it.jobs ?? []).filter((j) => !it.off?.includes(j.index));

/** What a secure card asks for, in omher's own words. */
const ANY_TITLE: Record<Exclude<SecureKind, "sudo">, Key> = {
  "vault.save_login": "secure.loginAny", "vault.code": "secure.codeAny", "vault.unlock_prompt": "secure.unlockAny", secret: "secure.secretAny",
};
/** `waiting`: only the kind is known, so the title names no site, manager or key. */
export function secureTitle(a: SecureAskFields, waiting?: boolean): string {
  if (waiting && a.kind !== "sudo") return tr(ANY_TITLE[a.kind]);
  switch (a.kind) {
    case "vault.save_login": return tr("secure.login", { site: a.host ?? "" });
    case "vault.code": return tr("secure.code", { site: a.host ?? "" });
    case "vault.unlock_prompt": return tr("secure.unlock", { name: a.name ?? "" });
    case "secret": return tr("secure.secret", { name: a.env_var ?? "" });
    case "sudo": return tr("secure.sudo");
  }
}

/** One plain line for an ask: the requested tool, command or first question. */
export function askText(it: Ask["item"]): string {
  if (it.kind === "secure") return secureTitle(it.ask, it.waiting);
  if (it.kind === "approval") {
    if (it.jobs) return tr("ask.scheduleJobs", { n: it.jobs.length, names: jobNames(it.jobs) });
    const tool = approvalTool(it);
    if (tool) return tr("card.allowTool", { tool });
    return it.command ? tr("ask.allowCmd", { cmd: `\`${it.command}\`` }) : it.title ? approvalTitle(it.title) : tr("ask.allowThis");
  }
  const n = it.questions?.length ?? 0;
  return n > 1 ? tr("ask.questions", { n, first: it.questions![0].question }) : it.question;
}

let sideCache: { bots: Bot[]; pinned: string[]; roster: string[] | null; out: Bot[] } | null = null;

/** Canonical local host bot for hosted Multi-Bot Rooms so Sidebar, RoomsPage, and store never split across profiles. */
export function pickRoomHost(bots: readonly Bot[]): Bot | null {
  const locals = bots.filter((b) => !b.host);
  return (
    locals.find((b) => b.name === "default" && b.status === "online") ??
    locals.find((b) => b.status === "online") ??
    locals.find((b) => b.name === "default") ??
    locals[0] ??
    null
  );
}

/** The sidebar's bots: the roster's bots that Hermes still lists, pinned ones first (in pin order), then the rest
 *  in the order they joined. ⌘1…⌘9 follow this order too. Memoised. */
export function selectSidebarBots(state: AppState): Bot[] {
  const { bots } = state;
  const { pinned, roster } = state.ui;
  if (sideCache && sideCache.bots === bots && sideCache.pinned === pinned && sideCache.roster === roster) return sideCache.out;
  const listed = (roster ?? []).map((n) => bots.find((b) => b.name === n)).filter((b): b is Bot => !!b);
  // a phone has no "Add bot", so its list is every bot the computer has, those joined over SSH too
  if (phonePage()) listed.push(...bots.filter((b) => !listed.includes(b)));
  const pins = pinned.map((n) => listed.find((b) => b.name === n)).filter((b): b is Bot => !!b);
  const out = [...pins, ...listed.filter((b) => !pinned.includes(b.name))];
  sideCache = { bots, pinned, roster, out };
  return out;
}

/** Profiles on this computer that are not in the roster: what the sidebar `+` offers, as Hermes lists them. */
export function selectUnlisted(state: AppState): Bot[] {
  const roster = state.ui.roster ?? [];
  return state.bots.filter((b) => !roster.includes(b.name));
}

export function selectUnreadTotal(state: AppState): number {
  return Object.values(state.unread).reduce((a, b) => a + b, 0);
}

/** The commands a bot chat runs at once while its turn runs (`runNow`), as Claude Code runs them mid-turn: name, then
 *  what follows it. Measured on Claude Code 2.1.332: `/cost`, `/status` and `/model` act at once; `/context`, `/help`,
 *  `/compact`, `/export` and a skill wait for the turn. */
const RUN_NOW = /^\/(usage|status|model)(?=\s|$)(.*)$/is;

// ---- store ----------------------------------------------------------------------------------

export interface Actions {
  init(): Promise<void>;
  selectBot(bot: string): Promise<void>;
  setKanbanBoard(show: boolean): void;
  /** Sends to the main chat; a "Reply there" chip goes along as `reply_to` and is then cleared. Skill tokens
   *  (`$name`) go out hoisted to the front as `/name`; the bubble keeps the text as typed. */
  send(text: string, opts?: VoiceSendOptions & { queue?: boolean }, targetBot?: string): Promise<void>;
  approvalMode(params: OpMap["chat.approval_mode"]["params"], scope: string): Promise<OpMap["chat.approval_mode"]["result"]>;
  persistent(params: OpMap["chat.persistent"]["params"]): Promise<OpMap["chat.persistent"]["result"]>;
  /** Explicit retry of a failed/uncertain plain-text message, in that same chat only. */
  retryMessage(key: string, id: string): Promise<void>;
  /** Put (or clear, with null) the composer's "Reply there" chip for a bot. Sends nothing. */
  targetReply(bot: string, target?: MessageReply): void;
  sendReply(bot: string, target: MessageReply, text: string, files: OutFile[]): void;
  setReplyTo(chip: ReplyChip | null, bot?: string): void;
  /** Drop a chat's next-prompt suggestion (rule 96): Esc, typing, a fill, or the composer leaving the chat. */
  dropSuggestion(key: string): void;
  takeSuggestion(key: string, expected: string): boolean;
  refreshSuggestionProfile(bot: string): Promise<void>;
  saveSuggestionProfile(bot: string, enabled: boolean, expected: string): Promise<void>;
  /** Attach each file in order (`chat.attach`), then send. Rejects, sending nothing, if any attach fails. */
  sendWithFiles(text: string, files: OutFile[], targetBot?: string): Promise<void>;
  interrupt(targetBot?: string): Promise<void>;
  /** Discard the turns Hermes lost in a restart in `bot`'s main chat, or with `session` in its thread or folder chat
   *  (`chat.discard`): Hermes never runs them again and the messages waiting behind them run. The main chat or thread
   *  is read again after it; a folder chat drops its note (its turn's events follow). Rejects with Hermes' refusal,
   *  leaving the chat paused. */
  discardLost(bot: string, session?: string | null): Promise<void>;
  /** Steer queue, on a held row of `bot`'s main chat (the selected bot's by default): steer it into the running turn (`chat.steer`); when Hermes refuses or no turn runs, it goes out next instead. */
  queueSteer(id: string, bot?: string): Promise<void>;
  /** Drop a held message from omher's local queue before it goes out. */
  queueDrop(id: string, bot?: string): void;
  /** Pull a held message out of omher's local queue and back into its composer draft. */
  queueEdit(id: string, bot?: string): void;
  /** On a card that lists jobs, an allow sends the ones ticked when it is called. */
  respondApproval(requestId: string, choice: ApprovalChoice, bot?: string): Promise<void>;
  /** Tick or untick one job of an approval card. */
  tickJob(requestId: string, index: number, on: boolean, bot: string): void;
  /** A text answer for one question, or every answer of an interview at once (one `clarify.respond`). */
  respondClarify(requestId: string, answer: string | ClarifyAnswers, bot?: string): Promise<void>;
  /** Rule 121: hands what the person typed to the bridge once. It resolves to null when Hermes has it (or the card is
   *  closed), else to why the person has to type it again. Never in the store, an action, an error or a queue. */
  respondSecure(requestId: string, answer: SecureAnswer, bot?: string): Promise<SecureFail | null>;
  /** One read or change of a bot's saved logins (rule 124), sent at most once and kept nowhere here. Throws a `VaultFail`. */
  vault<K extends VaultOp>(op: K, params: OpParams<K>): Promise<OpResult<K>>;
  /** An interview's picks so far (shared by the chat card and the Needs-you panel). */
  draftClarify(requestId: string, draft: ClarifyDraft, bot: string): void;
  /** The person left the text field of question `key`: what stands there now counts as an answer. */
  leaveClarify(requestId: string, key: string, bot: string): void;
  /** The text field of question `key` went away (`true`) or was drawn (`false`). Drawn again at once, or gone with the
   *  card (the link is down, the chat is read again): the person did not leave it, and its text is not sent. */
  clarifyFieldGone(requestId: string, key: string, bot: string, gone: boolean): void;
  /** Sends the picks of a question whose time ran out as an ordinary message of its chat, once, on the person's press. */
  answerLate(requestId: string, bot: string): Promise<void>;
  loadElsewhere(bot?: string): Promise<void>;
  loadRoutines(bot?: string): Promise<void>;
  /** Re-read every bot's automations (files only; no gateway). */
  loadAutomations(): Promise<void>;
  /** Read-only cron execution/delivery/incident proof (`automations.proof`, rule 95). Fail-open (`unavailable`) when the read fails; in remote-only mode the server's bridge answers. */
  loadAutomationsProof(): Promise<CronProofRead | null>;
  /** Re-read every bot's messaging platforms (OMH's read-only reader; `fresh`: the bot page's Read again). */
  loadPlatforms(fresh?: boolean): Promise<void>;
  /** Open the Automations page, on one job (`<bot>:<id>`) when given, its list filtered to `bot` when given. */
  openAutomations(
    job?: string | null,
    bot?: string | null,
    opts?: { openProof?: boolean; proofApprox?: boolean; approxTs?: number | null },
  ): void;
  /** Open the Plugins page, scoped to `bot` when given (else the last one, else the selected bot). */
  openPlugins(bot?: string | null): void;
  /** Open the Apps page, scoped to `bot` when given (else the last one, else the selected bot). */
  openApps(bot?: string | null): void;
  /** Open the Tasks page (src/tasks: issues and pull requests, read-only). */
  openTasks(): void;
  openSwarm(run?: string, ticket?: string): void;
  swarm(params: OpMap["swarm.control"]["params"]): Promise<OpMap["swarm.control"]["result"]>;
  /** Open the at-a-glance overview of all bots' threads (read-only over store state). */
  openThreads(): void;
  /** Open one Space's detail page (a filtered view over existing store state). */
  openSpace(spaceId: string): void;
  /** Open Multi-Bot Rooms on `roomId` (or open the create card when `opts.create` is true). */
  openRooms(roomId?: string | null, opts?: { create?: boolean; fromKanban?: boolean }): void;
  /** Refresh hosted Multi-Bot Rooms into the shared store (used by Sidebar and RoomsPage). */
  loadRooms(bot?: string, opts?: { quiet?: boolean }): Promise<void>;
  /** Tasks › Linear: whether `bot`'s config names a Linear MCP server (bridge `tasks.linear`, config only). */
  tasksLinear(bot: string): Promise<{ configured: boolean; server: string }>;
  /** Tasks › Start in thread: a new thread under `bot` titled `title`, opened, whose first message is `text`. */
  startTaskThread(bot: string, title: string, text: string): Promise<string | null>;
  /** Open `bot`'s main chat and send `text` there (the pages' "say it in words" box, Run now). */
  sendTo(bot: string, text: string): Promise<void>;
  /** The bot's own `cron.manage` through the bridge: pause, resume or remove one job, or add one. Rejects with
   *  the bridge's error (Hermes' own text when it refused). */
  automationDo(bot: string, job: string, action: "pause" | "resume" | "remove"): Promise<void>;
  addAutomation(p: OpMap["automations.add"]["params"]): Promise<{ job: string; name: string }>;
  /** Plugins: reads and the bot's own `plugins.manage` (the page keeps its own copy). */
  pluginsList(bot: string): Promise<PluginRow[]>;
  pluginsCatalog(bot: string, query?: string, category?: string): Promise<CatalogResult>;
  pluginsInspect(bot: string, catalogName: string): Promise<InspectResult>;
  pluginsInstall(bot: string, catalogName: string, sha: string): Promise<OpMap["plugins.install"]["result"]>;
  pluginsToggle(bot: string, key: string, enable: boolean): Promise<OpMap["plugins.toggle"]["result"]>;
  pluginsUpdate(bot: string, name: string): Promise<OpMap["plugins.update"]["result"]>;
  pluginsRemove(bot: string, name: string): Promise<void>;
  /** Apps (BOUNDARY rule 41): Hermes' MCP catalog and the bot's integration skills, read from files; a press runs one
   *  of `hermes -p <bot> mcp install|login|remove <name>`. */
  appsList(bot: string): Promise<OpMap["apps.list"]["result"]>;
  appsRun(verb: "install" | "login" | "remove", bot: string, name: string): Promise<AppRun>;
  /** Live MCP runtime status, tool probe, and gateway reload (Hermes 1.0.0+, rule 90). */
  mcpStatus(bot: string): Promise<OpMap["mcp.status"]["result"]>;
  mcpTest(bot: string, name: string, refresh?: boolean): Promise<OpMap["mcp.test"]["result"]>;
  mcpReload(bot: string, confirm?: boolean): Promise<OpMap["mcp.reload"]["result"]>;
  /** Hermes Cloud machines via the local default Hermes gateway (Hermes 1.0.0+, rule 88). */
  loadCloud(opts?: { refresh?: boolean; accountId?: string; quiet?: boolean }): Promise<CloudMachinesResult | null>;
  componentUpdate(params: OpMap["updates.component"]["params"]): Promise<OpMap["updates.component"]["result"]>;
  cloudStart(agentId: string, accountId?: string): Promise<OpMap["cloud.start"]["result"]>;
  cloudConnect(agentId: string, accountId?: string): Promise<OpMap["cloud.connect"]["result"]>;
  /** The official ACP registry (BOUNDARY rule 94), read by this computer's bridge: its day-old cache or one pinned
   *  HTTPS read. Refused in remote-only mode. */
  acpRegistry(refresh?: boolean): Promise<OpMap["acp.registry"]["result"]>;
  /** One registry agent's sanitized icon (rule 94); `svg` "" when there is none. */
  acpIcon(id: string): Promise<OpMap["acp.icon"]["result"]>;
  /** Computer use (BOUNDARY rule 52): "This computer" through Hermes' own read-only status command, and each bot's
   *  switch from its gateway; a press runs one of Hermes' fixed computer-use commands. Only a bot name and on/off go out. */
  computerStatus(): Promise<ComputerStatus>;
  computerBot(bot: string): Promise<OpMap["computer.bot"]["result"]>;
  computerToggle(bot: string, on: boolean): Promise<ComputerToggle>;
  computerDriver(verb: "install" | "grant"): Promise<ComputerDriverRun>;
  /** Hermes named machines (BOUNDARY rule 105): Hermes' own list, and one SSH machine's bot switch. */
  machinesList(): Promise<OpMap["machines.list"]["result"]>;
  machinesSet(params: OpMap["machines.set"]["params"]): Promise<OpMap["machines.set"]["result"]>;
  /** Voice (BOUNDARY rule 54 & rule 99): speech config, batch/streaming STT & TTS, leases, mode, and GPT-Live WebRTC. */
  voiceInfo(bot: string): Promise<VoiceInfo>;
  voiceTranscribe(bot: string, data_base64: string, mime: string, opts?: { prompt_hint?: string; tidy?: boolean }): Promise<{ transcript: string; provider: string; tidied?: boolean }>;
  voiceSpeak(bot: string, text: string, part: number): Promise<VoiceSpeech>;
  voiceLiveStatus(bot: string): Promise<VoiceLiveStatus>;
  voiceLiveSession(bot: string, sdp: string, history?: VoiceLiveHistoryMessage[], expected?: LiveExpectation): Promise<VoiceLiveSessionResult>;
  voiceLease(bot: string, kind: "stt" | "tts", lease: string, active: boolean): Promise<{ supported: boolean; active: boolean; warning?: "failed" | "missing_msvcp" }>;
  voiceSetMode(bot: string, mode: VoiceChatMode, setting?: LiveSetting): Promise<VoiceLiveStatus>;
  voiceSttStart(bot: string, sample_rate: number): Promise<{ stream_id: string }>;
  voiceSttChunk(bot: string, stream_id: string, data_base64: string): Promise<Record<string, never>>;
  voiceSttStop(bot: string, stream_id: string): Promise<Record<string, never>>;
  voiceSttCancel(bot: string, stream_id: string): Promise<Record<string, never>>;
  voiceTtsStart(bot: string): Promise<{ stream_id: string }>;
  voiceTtsFeed(bot: string, stream_id: string, text: string): Promise<{ cut?: boolean }>;
  voiceTtsFinish(bot: string, stream_id: string): Promise<Record<string, never>>;
  voiceTtsStop(bot: string, stream_id: string): Promise<Record<string, never>>;
  /** A bot's backup models (BOUNDARY rule 71): read from its config, set through Hermes' own `config set` with the
   *  whole new list. Only the bot and provider/model pairs go out. */
  fallbackGet(bot: string): Promise<BackupChain>;
  /** `base`: the list read before (the bridge refuses with `changed` when the config now holds another one). */
  fallbackSet(bot: string, chain: { provider: string; model: string }[], base: { provider: string; model: string }[]): Promise<BackupSet>;
  /** How long a bot's question waits for an answer (BOUNDARY rule 123): read from its config, set by Hermes. */
  clarifyLimit(bot: string): Promise<ClarifyLimit>;
  clarifyLimitSet(bot: string, seconds: 90 | 300 | 900 | 0): Promise<ClarifyLimitSet>;
  /** Settings › General › Language: saved on this computer, applied at once (no restart). */
  setLanguage(lang: Lang): void;
  loadModels(bot?: string, opts?: { maxAgeMs?: number }): Promise<void>;
  speed(params: OpMap["chat.speed"]["params"]): Promise<OpMap["chat.speed"]["result"]>;
  /** Change the main chat's model (the selected bot's, or `bot`'s). */
  setModel(change: ModelChange, bot?: string): Promise<void>;
  /** Change the model or reasoning level of one thread of `bot` (`chat.set_model` with its `session`): that thread
   *  only. The bot's main chat, its other threads and the model a new thread starts on stay as they were. A refusal
   *  is reported through `lastError`, as `setModel`'s. */
  threadSetModel(bot: string, thread: string, change: ModelChange): Promise<void>;
  /** Hermes' own readiness probe for a bot (`bots.ready`); never cached in the store (chat/connect/ready.ts keeps it). */
  botReady(bot: string, provider?: string): Promise<BotReady>;
  togglePanel(open?: boolean): void;
  /** Open the side panel on one tab (Details, Terminal, Schedule, Worktrees, Diff). */
  setPanelTab(tab: PanelTabId): void;
  /** Open the Runs tab on one run (null: the first in the list). `from`: the chat the link was in; absent, the bot's
   *  chat on screen. */
  openRun(run: string | null, from?: ChatRef): void;
  /** Maximise the side panel in place (every pixel right of the sidebar) or restore it to its own width; `tab`
   *  also picks the tab it opens on. */
  setPanelMax(open: boolean, tab?: PanelTabId): void;
  /** Put text in the selected bot's composer and focus it. Never sends. */
  prefill(text: string): void;
  /** Open `bot`'s main chat (not a thread) with `text` in its composer after what the person already typed there,
   *  for them to finish and send. Never sends (the bot page's Edit). */
  draftTo(bot: string, text: string): Promise<void>;
  setTheme(theme: Theme): void;
  setLook(look: Partial<Look>): void;
  openSettings(page?: string): void;
  closeSettings(): void;
  /** Open the Home summary screen (mobile drawer brand tap). */
  showHome(): void;
  /** Open the workspace without selecting another bot or marking a chat read. */
  showWorkspace(): void;
  /** Sidebar row menu: pin to top (saved on this computer). */
  pinBot(bot: string, on: boolean): void;
  /** Toggle automatic Thread mode (`omher-thread` splitting) for `bot` (default ON; saved on this computer). */
  setThreadMode(bot: string, on: boolean): void;
  /** Put a bot in the roster (the sidebar list) or take it out ("Remove from list"; the profile stays). The last
   *  listed bot is never taken out; taking out the open bot opens the first one left. Saved on this computer. */
  listBot(bot: string, on: boolean): void;
  /** Move a sidebar row to index `to` (held and dragged, or ⌥↑/⌥↓), inside its own group: pinned bots among the
   *  pinned, the rest below them. Saved on this computer; ⌘1…⌘9 follow the new order. */
  moveBot(bot: string, to: number): void;
  /** Open the bot's chat and scroll to / focus one of its ask cards. */
  jumpToAsk(bot: string, id: string): Promise<void>;
  /** Show terminal session `id` in the main column; null goes back to the selected bot's chat. */
  openSession(id: string | null): void;
  /** A new Hermes chat for `bot` in folder `cwd` (SESSIONS > oh-my-hermes). */
  folderOpen(bot: string, cwd: string): Promise<FolderOpenResult>;
  /** Attach again folder chat `stored` (Hermes' stored id `folderOpen` returned) after a restart. */
  folderResume(bot: string, cwd: string, stored: string): Promise<FolderResumeResult>;
  folderClose(bot: string, session: string): Promise<void>;
  /** Change the model of folder chat `session`. */
  folderSetModel(bot: string, session: string, change: { model: string; provider?: string }): Promise<ModelCurrent>;
  /** `paused`: Hermes keeps it in its queue behind a turn it lost (see `chat.send`). */
  folderSend(bot: string, session: string, text: string): Promise<{ paused?: boolean }>;
  folderInterrupt(bot: string, session: string): Promise<void>;
  folderApprove(bot: string, session: string, requestId: string, choice: ApprovalChoice, include?: number[]): Promise<void>;
  folderClarify(bot: string, session: string, requestId: string, answer: string | ClarifyAnswers): Promise<void>;
  /** Re-read bots.list (names, status, picture revisions). */
  /** Reads the bot list again. `removed`: a computer that was taken out of omher (its peer id). */
  reloadBots(removed?: string): Promise<void>;
  renameBot(bot: string, name: string): Promise<void>;
  setAvatar(bot: string, data: string | null): Promise<void>;
  botInfo(bot: string): Promise<BotInfo>;
  /** The bot page's persona and memory (bridge `bots.page`, read-only files; never kept in the store). */
  botPage(bot: string): Promise<BotPage>;
  /** The bot's skills for the composer's `$` picker, read once per bot (`fresh`: read again, e.g. right after an
   *  install); [] when the bridge cannot list them. */
  skills(bot: string, fresh?: boolean): Promise<Skill[]>;
  /** The slash commands Hermes answers for this bot (its own registry), for the composer's `/` menu; read once
   *  per bot, [] when the bridge cannot list them. */
  slashCommands(bot: string, fresh?: boolean): Promise<SlashCommand[]>;
  /** Channel names for Slack / Discord link chips, read once per bot; empty when the bridge cannot say. */
  linkPlaces(bot: string): Promise<LinkPlaces>;
  avatarOf(bot: string): Promise<{ rev: number | null; data: string | null }>;
  /** Side panel reads (never cached in the store; the panel keeps its own copy). */
  panelTerminal(bot: string): Promise<{ runs: TerminalRun[] }>;
  panelWorktrees(bot: string): Promise<{ worktrees: Worktree[] }>;
  panelDiff(bot: string, path: string, scope?: "uncommitted" | "branch"): Promise<WorktreeDiff>;
  panelDiffExt(params: OpMap["panel.diff_ext"]["params"]): Promise<ExtendedDiffResult>;
  panelGitLog(params: OpMap["panel.git_log"]["params"]): Promise<GitLogResult>;
  panelSessionTerminal(params: OpMap["panel.session_terminal"]["params"]): Promise<{ runs: TerminalRun[] }>;
  panelSessionWorktrees(cwd: string): Promise<{ worktrees: Worktree[] }>;
  panelSessionDiff(cwd: string, path?: string): Promise<WorktreeDiff>;
  panelSessionDiffExt(params: OpMap["panel.session_diff_ext"]["params"]): Promise<ExtendedDiffResult>;
  panelSessionGitLog(params: OpMap["panel.session_git_log"]["params"]): Promise<GitLogResult>;
  panelPrView(params: OpMap["panel.pr_view"]["params"]): Promise<PrViewResult>;
  panelPrCheckLog(params: OpMap["panel.pr_check_log"]["params"]): Promise<PrCheckLogResult>;
  panelPrThreads(params: OpMap["panel.pr_threads"]["params"]): Promise<PrThreadsResult>;
  filesTree(params: OpMap["files.tree"]["params"]): Promise<FilesTreeResult>;
  filesSearch(params: OpMap["files.search"]["params"]): Promise<FilesSearchResult>;
  filesRead(params: OpMap["files.read"]["params"]): Promise<FilesReadResult>;
  filesCodegraph(params: OpMap["files.codegraph"]["params"]): Promise<CodeGraphResult>;
  /** The Diff tab's ship row (rule 93): each write runs on its own press, in one of the bot's own worktrees. */
  shipState(bot: string, path: string): Promise<ShipState>;
  shipCommit(bot: string, path: string, message: string, files?: string[]): Promise<ShipCommit>;
  shipPush(bot: string, path: string): Promise<ShipPush>;
  shipPr(bot: string, path: string, title: string, body?: string): Promise<ShipPr>;
  /** A file the bot sent (`MEDIA:` line); never cached in the store. */
  readMedia(bot: string, path: string, info?: boolean): Promise<MediaFile>;
  /** Runs tab reads (read-only: nothing here retries or cancels a run). */
  runsList(bot: string): Promise<{ runs: AgentRunSummary[] }>;
  genuiComponent(bot: string, key: string): Promise<{ card: GenuiTaskCard | null }>;
  runsGet(bot: string, run: string): Promise<RunDetail>;
  runsSessionList(link: string): Promise<{ runs: AgentRunSummary[] }>;
  runsSessionGet(link: string, run: string): Promise<RunDetail>;
  /** Terminal pending-message queue persisted on the host (`term_queue.*`). */
  termQueueList(sessionId?: string): Promise<{ items: TermQueueItem[] }>;
  termQueueAdd(sessionId: string, text: string, scheduledAt?: number | null): Promise<{ item: TermQueueItem; items: TermQueueItem[] }>;
  termQueueCancel(id: string): Promise<{ removed: boolean; items: TermQueueItem[] }>;
  /** Pure-stdlib host telemetry snapshot (`system.telemetry`). */
  systemTelemetry(peer?: string): Promise<SystemTelemetry>;
  /** The whole Kanban board through OMH's read-only reader (rule 77), over this client's own connection (never a
   *  socket of its own); items/board.ts shares and keeps the answer. */
  kanbanBoard(): Promise<KanbanBoardRead>;
  /** The GitHub state of the PRs a run's nodes name (the bridge asks `gh`, apart from `runsGet`). */
  runsPrs(bot: string, run: string): Promise<{ prs: Record<string, NodePr> }>;
  /** The PRs a thread's bot named and GitHub's state and checks for each (the bridge's `thread.prs`, rule 40). */
  threadPrs(bot: string, thread: string, fresh: boolean): Promise<ThreadOps["thread.prs"]["result"]>;
  runsCli(params?: { agent?: CliAgent; cwd?: string; since?: number }): Promise<{ runs: AgentRunSummary[] }>;
  /** A SESSIONS chat's title from the agent's own session files (`cli.title`). */
  cliTitle(agent: "claude" | "codex", session: string, cwd?: string): Promise<{ title: string; model?: string; started?: number }>;
  /** Subscription and local API-key usage meters (sidebar); the meter keeps its own copy. */
  usage(sources?: Record<string, string>, refresh?: boolean): Promise<UsageResult>;
  /** TERMINALS folder headers' git state (rule 62, folderGit.ts): the stamps of `folders`, then one folder's read. */
  gitStamps(folders: string[]): Promise<{ stamps: Record<string, string | null> }>;
  gitStatus(folder: string): Promise<{ state: FolderGitState | null; later?: boolean }>;
  /** Settings › Accounts (the page keeps its own copy). */
  accounts(): Promise<{ groups: AccountGroup[] }>;
  addAccount(cli: AccountCli, label: string): Promise<{ id: string; dir: string }>;
  /** `auto`: the auto-switch asks, not the person. */
  setActiveAccount(cli: AccountCli, id: string, auto?: boolean): Promise<void>;
  removeAccount(cli: AccountCli, id: string): Promise<void>;
  labelAccount(cli: AccountCli, id: string, label: string): Promise<void>;
  /** A cancelled sign-in: the new, still empty folder goes. */
  discardAccount(cli: AccountCli, id: string): Promise<void>;
  /** A quiet omher line in a bot's main chat (the selected bot when none is given). */
  systemNote(text: string, bot?: string): void;
  /** Every bridge event, for views that keep their own copy (Accounts listens for `accounts.update`). */
  onBridgeEvent(fn: (ev: BridgeEvent) => void): () => void;
  /** Hermes' own restart of the gateway that serves `bot`, only on the person's press (`interrupt` only for "Restart anyway"). */
  restartBot(bot: string, interrupt?: boolean): Promise<OpMap["bots.restart"]["result"]>;
  /** The gateway that serves `bot` and every bot that goes down with its restart. */
  restartScope(bot: string): Promise<OpMap["bots.restart_scope"]["result"]>;
  /** Hermes' own `reload-plugins` on the bot's gateway (restarts nothing). */
  reloadPlugins(bot: string, name?: string): Promise<OpMap["plugins.reload"]["result"]>;
  /** Re-read a bot's threads (`thread.list`). */
  loadThreads(bot: string): Promise<void>;
  /** Re-read a bot's Hermes projects (`projects.list`, degrades cleanly when unsupported). */
  loadProjects(bot: string): Promise<void>;
  /** The failed-list line's Retry: read the bot's threads again, with its short retries. */
  retryThreads(bot: string): Promise<void>;
  /** A new, empty thread under `bot`, opened in the main column (the composer takes focus). Optional `cwd` starts
   *  the thread in that Space's folder. */
  newThread(bot: string, opts?: { cwd?: string; title?: string; projectId?: string }): Promise<string | null>;
  /** Re-home an existing recorded thread to `cwd` through Hermes' own `session.mutate` (`workspace`). */
  threadHandover(params: ThreadOps["thread.handover"]["params"]): Promise<ThreadOps["thread.handover"]["result"]>;
  moveThread(bot: string, thread: string, cwd: string): Promise<void>;
  /** `./thread <text>`: a new thread under `bot`, opened, with `first` sent as its first message (it names the
   *  thread); an empty `first` is the same as newThread. Nothing goes to the bot's main chat. */
  newThreadWith(bot: string, first: string): Promise<string | null>;
  /** Show thread `thread` of `bot` (reads its messages the first time); null = the bot's main chat. */
  openThread(bot: string, thread: string | null): Promise<void>;
  /** Load `thread`'s messages into the store without switching away from the main chat (inline preview and link reply). */
  peekThread(bot: string, thread: string): Promise<ThreadPeekResult>;
  /** Send in a thread; the first message names it. Returns the observed outcome instead of resolving silently on error. */
  threadSend(bot: string, thread: string, text: string, opts?: VoiceSendOptions & { queue?: boolean }): Promise<ThreadSendResult>;
  /** Open or resume `bot`'s dedicated separate oh-my-her KakaoTalk companion chat. */
  openHer(bot: string): Promise<string | null>;
  /** Send a message in oh-my-her's separate KakaoTalk chat (never touches the bot's main chat). Returns false if open failed. */
  sendHer(bot: string, text: string): Promise<boolean>;
  /** Send in a thread with files (paste, +, drop): each is attached in that thread (`chat.attach` with its session),
   *  then sent; rejects, sending nothing, if any attach fails. */
  threadSendWithFiles(bot: string, thread: string, text: string, files: OutFile[]): Promise<void>;
  threadInterrupt(bot: string, thread: string): Promise<void>;
  /** Stop the thread when it runs, then archive it in Hermes (hidden, kept, restorable). Rejects on refusal. */
  removeThread(bot: string, thread: string): Promise<void>;
  /** A route card's answer: `send` sends the person's message to the card's thread (and adds a link line); `keep`
   *  only closes the card. */
  answerRoute(bot: string, id: string, choice: "send" | "keep"): Promise<void>;
  /** Track C: Hermes v0.23.6 session controls, shadow-git rollback, and live subagent inspector (rule 86). */
  chatBtw(bot: string, text: string, session?: string): Promise<OpMap["chat.btw"]["result"]>;
  chatBranch(bot: string, opts?: { title?: string; name?: string; through_message_id?: number; session?: string }): Promise<OpMap["chat.branch"]["result"]>;
  chatCompress(bot: string, session?: string): Promise<OpMap["chat.compress"]["result"]>;
  chatReset(bot: string, session?: string): Promise<OpMap["chat.reset"]["result"]>;
  sessionContext(bot: string, session?: string): Promise<OpMap["session.context"]["result"]>;
  rollbackList(bot: string, session?: string): Promise<OpMap["rollback.list"]["result"]>;
  rollbackDiff(bot: string, hash: string, session?: string): Promise<OpMap["rollback.diff"]["result"]>;
  rollbackRestore(bot: string, hash: string, opts?: { file_path?: string; all?: boolean; session?: string }): Promise<OpMap["rollback.restore"]["result"]>;
  subagentsList(bot: string, session?: string): Promise<OpMap["subagents.list"]["result"]>;
  subagentsTail(bot: string, subagentId: string, session?: string): Promise<OpMap["subagents.tail"]["result"]>;
  subagentsSteer(bot: string, subagentId: string, text: string, session?: string): Promise<OpMap["subagents.steer"]["result"]>;
  subagentsInterrupt(bot: string, subagentId: string, session?: string): Promise<OpMap["subagents.interrupt"]["result"]>;
  subagentsRoster(bot: string): Promise<OpMap["subagents.roster"]["result"]>;
  delegatedFast(params: OpMap["omh.delegated_fast"]["params"]): Promise<OpMap["omh.delegated_fast"]["result"]>;
  delegationStatus(bot: string): Promise<OpMap["delegation.status"]["result"]>;
  delegationPause(bot: string, paused: boolean): Promise<OpMap["delegation.pause"]["result"]>;
  /** Rule 92: declare or withdraw this computer on Hermes v1.0.0 gateways. */
  declareDevice(device: DeviceDeclaration | null, bot?: string): Promise<OpMap["device.declare"]["result"]>;
  /** Rule 92: answer one pending server->client `device.*` ask. */
  respondDevice(params: {
    bot: string;
    request_id: string;
    result?: Record<string, unknown>;
    error?: DeviceRpcError;
  }): Promise<OpMap["device.respond"]["result"]>;
  /** Track D: Hosted rooms, cron inbox, plugin audit, skills detail & bot desktop (rule 87). */
  inboxList(bot: string, limit?: number): Promise<OpMap["inbox.list"]["result"]>;
  inboxRead(bot: string, sessionId: string, read?: boolean): Promise<OpMap["inbox.read"]["result"]>;
  roomsList(bot: string): Promise<OpMap["rooms.list"]["result"]>;
  roomsCreate(bot: string, name: string, members: string[]): Promise<OpMap["rooms.create"]["result"]>;
  roomsState(bot: string, roomId: string): Promise<OpMap["rooms.state"]["result"]>;
  roomsLog(bot: string, roomId: string, sinceSeq?: number, limit?: number): Promise<OpMap["rooms.log"]["result"]>;
  roomsSend(
    bot: string,
    roomId: string,
    text: string,
    opts?: { threadId?: string; attachments?: OpMap["rooms.send"]["params"]["attachments"]; onRestore?: () => void },
  ): Promise<OpMap["rooms.send"]["result"]>;
  roomsStop(bot: string, roomId: string): Promise<OpMap["rooms.stop"]["result"]>;
  roomsRename(bot: string, roomId: string, name: string): Promise<OpMap["rooms.rename"]["result"]>;
  roomsDisband(bot: string, roomId: string): Promise<OpMap["rooms.disband"]["result"]>;
  roomsContext(
    bot: string,
    roomId: string,
    patch: Omit<OpMap["rooms.context"]["params"], "bot" | "room_id">,
  ): Promise<OpMap["rooms.context"]["result"]>;
  roomsContinue(bot: string, roomId: string, discussionEventId: string): Promise<OpMap["rooms.continue"]["result"]>;
  roomsUpdateMembers(
    bot: string,
    roomId: string,
    expectedRevision: number,
    members: string[],
  ): Promise<OpMap["rooms.update_members"]["result"]>;
  roomsApprove(
    bot: string,
    roomId: string,
    p: Omit<OpMap["rooms.approve"]["params"], "bot" | "room_id">,
  ): Promise<OpMap["rooms.approve"]["result"]>;
  roomsRetry(
    bot: string,
    roomId: string,
    p: Omit<OpMap["rooms.retry"]["params"], "bot" | "room_id">,
  ): Promise<OpMap["rooms.retry"]["result"]>;
  roomsDiscard(
    bot: string,
    roomId: string,
    p: Omit<OpMap["rooms.discard"]["params"], "bot" | "room_id">,
  ): Promise<OpMap["rooms.discard"]["result"]>;
  roomsAttachUpload(
    bot: string,
    roomId: string,
    p: Omit<OpMap["rooms.attachUpload"]["params"], "bot" | "room_id">,
  ): Promise<OpMap["rooms.attachUpload"]["result"]>;
  roomsAttachDownload(
    bot: string,
    roomId: string,
    eventId: string,
    attachmentId: string,
  ): Promise<OpMap["rooms.attachDownload"]["result"]>;
  displayStatus(bot: string): Promise<OpMap["display.status"]["result"]>;
  displayThumbnail(bot: string): Promise<OpMap["display.thumbnail"]["result"]>;
  pluginsAudit(bot: string, name: string): Promise<OpMap["plugins.audit"]["result"]>;
  skillsDetail(bot: string): Promise<OpMap["skills.detail"]["result"]>;
}

export type SecureAnswer = { decline: true } | { value: string } | { identifier: string; password: string };
export type SecureFail = "notSent" | "refused" | "late" | "lost";

export type BridgeLike = Pick<BridgeClient, "connect" | "request" | "onAny" | "onStatus"> & {
  ownerScope?: () => OwnerScopeAttestation;
  onOwnerScope?: (handler: (a: OwnerScopeAttestation) => void) => () => void;
};

export interface Store {
  /** Settles once init has put back what was saved before a restart (or found nothing to put back). */
  resumed: Promise<void>;
  /** Saved held-queue items still waiting for their chat/thread to open after a reload. */
  pendingHeld(): Record<string, readonly SavedHeldItem[]>;
  /** Saved open thread for the initially selected bot while its uncached thread.list is still pending. */
  pendingThread(): string | null;
  getState(): AppState;
  /** State plus actions, one stable object per state version (for useSyncExternalStore). */
  getSnapshot(): AppState & Actions;
  /** Synchronous side effects observe every change. UI updates may share a frame during text bursts. */
  subscribe(fn: () => void): () => void;
  subscribeView(fn: () => void): () => void;
  /** Per-message avatar readers need only the bot list. */
  subscribeBots(fn: () => void): () => void;
  dispatch(a: Action): void;
  actions: Actions;
  /** Stops the store's timers and pending view updates when the store is dropped. */
  dispose(): void;
}

function lastUserReplied(state: AppState, bot: string): boolean {
  const items = state.chats[bot]?.items ?? [];
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const it = items[i];
    if (it.kind === "user") return !!it.reply;
  }
  return false;
}

const errText = (e: unknown) =>
  typeof e === "object" && e && "message" in e ? String((e as { message: unknown }).message) : String(e);

/** The row of a message whose send ended in `e`; `unsure` when `sendChat` marked it so. */
export const sendFailed = (bot: string, id: string, e: unknown): Extract<Action, { type: "send.failed" }> => ({
  type: "send.failed", bot, id, error: errText(e), ...((e as { unsure?: boolean } | null)?.unsure ? { unsure: true } : {}),
});

export interface StoreOptions {
  now?: () => number;
  startAtHome?: boolean;
  /** Called for every bridge event after it is applied; the app uses it for system notifications. */
  onEvent?: (ev: BridgeEvent, state: AppState) => void;
  /** Called for every action after it is applied, and once the first state (or a reconnect's re-read) has
   *  loaded; the app uses them for sounds. */
  onAction?: (a: Action, state: AppState) => void;
  onSettled?: () => void;
  /** The snapshot saved before omher last closed (resume.ts), read once the bot list is known. */
  resume?: () => ResumeSnap | null;
  /** Starts alongside the connection. Read before selecting the initial chat. */
  readingReady?: Promise<void>;
  /** Bots hidden from the sidebar before the roster (`omher.hidden`): read once, when the first roster is chosen. */
  hiddenBots?: () => string[];
  /** When the person last saw each bot's automation answers (unix s; null: never recorded). Default: localStorage. */
  watchSeen?: { get(bot: string): number | null; set(bot: string, ts: number): void };
  /** Automation answers found on (re)opening a chat that the person has not seen: the app shows one note per bot. */
  onWatchMissed?: (bot: string, rows: Msg[], state: AppState) => void;
  /** Each bot's last listed threads, drawn at boot until `thread.list` answers (`getStore()` wires localStorage). */
  threadCache?: ThreadCache;
  /** Same-window reload persistence for text-only held queue items (`getStore()` wires `sessionHeldQueueStorage`). */
  heldQueue?: {
    read(): Record<string, SavedHeldItem[]>;
    save(next: Record<string, SavedHeldItem[]>): void;
  };
}

/** The automation answers in `msgs` the person has not seen: newer than `seen` and not already in `chat`. A bot with
 *  no record yet (`seen` null) has none, so a first start never floods with old answers. */
export function newWatchRows(chat: Chat | undefined, msgs: readonly Msg[], seen: number | null): Msg[] {
  if (seen === null) return [];
  const have = new Set((chat?.items ?? []).map((i) => i.id));
  return msgs.filter((m) => m.role === "assistant" && m.watch && m.ts > seen && !have.has(m.id));
}

const WATCH_SEEN_KEY = "omher.watchSeen";
const localWatchSeen = {
  get(bot: string): number | null {
    try {
      const v = (JSON.parse((typeof localStorage !== "undefined" && localStorage.getItem(WATCH_SEEN_KEY)) || "{}") as Record<string, unknown>)[bot];
      return typeof v === "number" ? v : null;
    } catch {
      return null;
    }
  },
  set(bot: string, ts: number): void {
    try {
      if (typeof localStorage === "undefined") return;
      const all = JSON.parse(localStorage.getItem(WATCH_SEEN_KEY) || "{}") as Record<string, number>;
      localStorage.setItem(WATCH_SEEN_KEY, JSON.stringify({ ...all, [bot]: ts }));
    } catch {
      /* no storage */
    }
  },
};

/** Every bridge event, after the store applied it (SESSIONS listens for `folder.closed`). */
const bridgeListeners = new Set<(ev: BridgeEvent) => void>();
export function onBridgeEvent(fn: (ev: BridgeEvent) => void): () => void {
  bridgeListeners.add(fn);
  return () => bridgeListeners.delete(fn);
}

const SAVE_PICK_MS = 300;

export function createStore(bridge: BridgeLike, opts: StoreOptions = {}): Store {
  const now = opts.now ?? Date.now;
  let state = initialState();
  if (opts.startAtHome) state = reduce(state, { type: "ui.home" });
  let roomsSeq = 0;
  let cloudSeq = 0;
  const listeners = new Set<() => void>();
  const views = createViewUpdates();
  const botListeners = new Set<() => void>();
  let localSeq = 0;
  let persistentSeq = 0;
  let snapshot: (AppState & Actions) | null = null;
  let started = false;
  let wakeTimer: ReturnType<typeof setInterval> | null = null;
  let markResumed: () => void = () => {};
  const resumed = new Promise<void>((r) => (markResumed = r));
  const eventFns = new Set<(ev: BridgeEvent) => void>();
  const suggestionWrites = new Set<string>();
  // skills.list per bot: the promise (asked once) and the names, for hoisting tokens when a message is sent
  const skillLists = new Map<string, Promise<Skill[]>>();
  const skillNames = new Map<string, string[]>();
  // commands.list per bot: the composer's `/` menu, asked once (empty rows mean: keep the hint, no menu)
  const slashLists = new Map<string, Promise<SlashCommand[]>>();
  const tokenNames = (text: string, bot: string) => [...new Set(findTokens(text, skillNames.get(bot) ?? []).map((k) => k.name))];

  // Steer queue: what each held row sends (the wire text, a Reply there target, its files), kept out of the state
  const held = new Map<string, { bot: string; text: string; wire: string; target?: MessageReply; reply_to?: string; files?: OutFile[] }>();
  const flushing = new Set<string>();
  // A sent row's file -> its bytes, for as long as the row is here: "Send there" attaches it again in the thread
  const sentBytes = new WeakMap<SentFile, OutFile>();
  const shownFiles = (files: OutFile[]): SentFile[] =>
    files.map((f) => {
      const shown: SentFile = { name: f.name, size: f.size, kind: f.kind, url: f.url };
      sentBytes.set(shown, f);
      return shown;
    });
  /** A file of a sent message, to send again: the copy picked here, or the picture Hermes saved (`media.read`). */
  const sentAgain = async (bot: string, f: SentFile): Promise<{ attach: OutFile["attach"]; data: string }> => {
    const own = sentBytes.get(f);
    if (own) return { attach: own.attach, data: await own.read() };
    const saved = f.path ? await bridge.request("media.read", { bot, path: f.path }) : null;
    if (!saved?.data_base64) throw new Error(tr("md.failed"));
    return { attach: attachKind(f.name, saved.mime), data: saved.data_base64 };
  };
  const heldQueueStore = opts.heldQueue;
  // bootResume constructs the store before BridgeGate learns the endpoint. Bind once, when init runs.
  let queueEndpoint: string | null = null;
  const pendingRestoredQueues = new Map<string, SavedHeldItem[]>();
  let lastSavedHeldJson = "";
  let restoringQueue = false;
  const threadCache = opts.threadCache;
  // Creating a thread requests navigation now, before the bridge answers. Explicit
  // selections (even a click back into the same chat) and later creates supersede it.
  let navigation = 0;
  let pendingThreadRestore: { bot: string; thread: string; nav: number } | null = null;
  const approvalOf = (chat: string, requestId: string) =>
    state.chats[chat]?.items.find((i): i is ApprovalItem => i.kind === "approval" && i.request_id === requestId);

  /** Route cards that wait for a send to come back with its name, per bot; asked again as each send settles. */
  const routesLater = new Map<string, RouteEvent[]>();
  /** The bot thinks the message it answered belongs in an open thread: ask about that message, move nothing. */
  const askRoute = (ev: RouteEvent) => {
    const chat = state.chats[ev.bot];
    if (!chat || !(state.threads[ev.bot] ?? []).some((r) => r.thread === ev.thread)) return;
    const said = routedMessage(chat, ev);
    if (said === "later") routesLater.set(ev.bot, [...(routesLater.get(ev.bot) ?? []), ev]);
    else if (said)
      dispatch({ type: "thread.note", bot: ev.bot, message: ev.message, item: { kind: "threadRoute", id: `route-${ev.message}`, ts: now() / 1000, bot: ev.bot, thread: ev.thread, title: ev.title, text: said.text, ...(said.files?.length ? { files: said.files } : {}), ...(said.turnId ? { turnId: said.turnId } : {}) } });
  };
  // A first open has no loaded chat to resync. Remember the gap on that job only:
  // the bridge normally repairs it itself. A lost reply or an archive crossing
  // that same read can require one guarded replacement.
  const firstGaps = new WeakSet<Promise<void>>();
  // Only a matching list started after the omission (or the bridge's observation
  // in another window) can confirm a restore. A cached row is not evidence.
  type ArchiveEvidence = { thread: string; afterList: number; restored?: boolean };
  const recoverFirstGap = (error: unknown, bot: string, thread?: string) => {
    const key = thread ? threadKey(bot, thread) : bot;
    const open = thread ? threadOpens.get(key) : reading.get(key);
    if (!open || resetReads.has(key) || state.chats[key]?.loaded || goneThreads.has(key)) return false;
    const { code, thread_archived } = (error ?? {}) as { code?: unknown; thread_archived?: unknown };
    const gap = firstGaps.has(open.job);
    if (thread && (code === "not_found" || thread_archived === true)) {
      // The refusal can precede either signal. Keep the original owner even
      // when chat.failed marks a never-opened conversation as loaded.
      const archive = threadOpens.get(key)?.archive ?? (thread_archived === true ? { thread, afterList: listSeq } : undefined);
      const restore = code === "not_found" ? { archive, gap } : "manual";
      resetReads.set(key, { bot, thread, connection: state.connectionId, restore });
      return restore !== "manual" && !!archive?.restored && gap;
    }
    if (code !== "lost" || !gap) return false;
    resetReads.set(key, { bot, thread, connection: state.connectionId });
    return true;
  };
  // A reset or replay may need a replacement read. Keep its owner even for a first
  // open (no threadOwner yet), across further resets while hidden.
  const resetReads = new Map<string, { bot: string; thread?: string; connection: number; restore?: { archive?: ArchiveEvidence; gap: boolean } | "manual" }>();
  // A missing row is not a deletion. Remember it until the next open so a replay
  // just after the row returns obeys the same visibility checks as one just before.
  const unlistedThreads = new Set<string>();
  type OpenIntent = "automatic" | "select" | "preview";
  const canResumeReset = (key: string, bot: string, intent: OpenIntent = "automatic") => {
    const pending = resetReads.get(key);
    if (!pending) return true;
    // ThreadNotes can deliberately read from the main chat without selecting
    // the thread. Unlike a selection, a preview still needs a listed row.
    if (pending.bot !== bot || state.conn !== "open" || pending.connection !== state.connectionId ||
        !state.bots.some(b => b.name === bot && b.status === "online")) return false;
    if (pending.thread && intent !== "select" && !state.threads[bot]?.some(row => row.thread === pending.thread)) return false;
    const { restore } = pending;
    if (restore && intent !== "select") {
      if (intent === "preview" && openChatKey(state) === bot)
        return restore === "manual" || !restore.archive || !!restore.archive.restored;
      if (restore === "manual" || !restore.archive?.restored || !restore.gap) return false;
    }
    return (state.selectedBot === bot && openChatKey(state) === key) || (!pending.thread && leadFocus?.name === bot);
  };
  const dispatch = (a: Action) => { tryDispatch(a); };
  const tryDispatch = (a: Action, resume?: () => void): boolean => {
    if (a.type === "local.user" && !a.silent) forgetScroll(chatScrollKey(a.bot));
    if (a.type === "thread.gone" || a.type === "chat.forget") {
      const key = a.type === "thread.gone" ? threadKey(a.bot, a.thread) : a.bot;
      modelWrites.delete(key);
      resetReads.delete(key);
      unlistedThreads.delete(key);
      forgetScroll(chatScrollKey(key));
    }
    if (a.type === "chat.opened" && a.threadOwner) unlistedThreads.delete(a.bot);
    if (a.type === "approval.invalidate") resetReads.delete(a.bot);
    const next = reduce(state, a);
    if (next === state) return false;
    const was = state;
    // A form with typed text asks first. Resume the whole selection when it has work beyond dispatch.
    if (was.ui.view === "settings" && (next.ui.view !== "settings" || next.ui.settingsPage !== was.ui.settingsPage) &&
        heldBack(resume ?? (() => dispatch(a)))) return false;
    if (a.type === "select" || a.type === "ui.thread" || a.type === "ui.session" || a.type === "ui.rooms" || was.ui.view !== next.ui.view) navigation++;
    state = next;
    // the rows a reload draws first: each bot's list saved when it changes (the store batches the write)
    if (threadCache && was.threads !== next.threads && a.type !== "threads.cached")
      for (const [b, rows] of Object.entries(next.threads)) if (was.threads[b] !== rows) threadCache.save(b, rows.filter((r) => !r.pending));
    snapshot = null;
    for (const l of [...listeners]) l();
    if (was.bots !== next.bots) for (const l of [...botListeners]) l();
    if (a.type === "event" && (a.ev.event === "delta" || (a.ev.event === "thinking" && !a.ev.text))) {
      const key = a.ev.session ? folderKey(a.ev.bot, a.ev.session) : a.ev.bot;
      const chat = was.chats[key];
      // A bare thinking heartbeat can also change the status or clear a stall. Show those edges immediately.
      const continuing = chat?.turn && !chat.stepsUnknown && a.now - lastHeard(chat) < STALL_MS &&
        (a.ev.event === "delta" ? chat.turn.streaming.length > (chat.turn.cut ?? 0) : chat.turn === next.chats[key]?.turn);
      views.notify(continuing ? "append" : "first");
    } else views.notify("now");
    opts.onAction?.(a, state);
    // A view change bypasses selectBot/openThread. On a new bridge, wait for
    // discovery again: only thread.list makes a thread id known to that bridge.
    if (resetReads.size && state.conn === "open" && (openChatKey(was) !== openChatKey(state) ||
        a.type === "bots" || a.type === "threads" || (a.type === "event" &&
          (a.ev.event === "chat.reset" || (a.ev.event === "bot.status" && a.ev.status === "online"))))) {
      for (const [key, pending] of resetReads) {
        const { bot, thread } = pending;
        if (thread && a.type === "threads" && a.bot === bot) {
          if (a.threads.some(row => row.thread === thread)) pending.connection = state.connectionId;
          // Absence suspends automatic recovery, not the question or a deliberate open.
          else if (!threadOpens.get(key)?.explicit) retireThreadOpen(key);
        }
        if (!thread && a.type === "bots" && a.bots.some(b => b.name === bot)) pending.connection = state.connectionId;
        if (!canResumeReset(key, bot)) continue;
        if (!thread) void readChat(bot).catch(() => {});
        else if (!cachedThread(bot, thread)) void openOnce(bot, thread);
      }
    }
    if (a.type === "chat.opened") chatReads.set(a.bot, (chatReads.get(a.bot) ?? 0) + 1);
    // no answer, but the link is up: the chat says whether Hermes took it
    if (a.type === "send.failed" && a.unsure) reread(a.bot);
    if (a.type === "send.ok" || a.type === "send.failed") {
      const asks = routesLater.get(a.bot) ?? [];
      routesLater.delete(a.bot);
      asks.forEach(askRoute);
    }
    // Text and thinking chunks cannot release a queue or alter its persisted rows.
    // The bridge still resets this chat's quiet timer on every event.
    const suggestionOnly = a.type === "suggestion.drop" || a.type === "suggestion.profile.state" ||
      (a.type === "event" && (a.ev.event === "prompt.suggestion" || a.ev.event === "suggestion.profile.changed"));
    if (!restoringQueue && !suggestionOnly && !(a.type === "event" && (a.ev.event === "delta" || a.ev.event === "thinking"))) flushQueues();
    const bot = profileSettingsBot(state);
    if (bot && (bot !== profileSettingsBot(was) || was.connectionId !== state.connectionId ||
      (a.type === "event" && a.ev.event === "suggestion.profile.changed" && !a.ev.session && a.ev.bot === bot && !a.ev.pending))) {
      void refreshSuggestionProfile(bot);
    }
    return true;
  };
  const canReadSuggestionProfile = (bot: string) => state.conn === "open" && !phonePage() && serverMode().mode === "local" &&
    profileSettingsBot(state) === bot && !state.suggestionPending[bot] && !suggestionWrites.has(bot);
  const profileError = (error: unknown, fallback: string): string => {
    const code = (error as { code?: unknown } | null)?.code;
    return typeof code === "string" ? code : fallback;
  };
  async function refreshSuggestionProfile(bot: string, notice?: string, savedEnabled?: boolean) {
    if (!canReadSuggestionProfile(bot) || state.suggestionProfiles[bot]?.busy === "reading") return;
    const reading: SuggestionProfileRead = { busy: "reading", notice };
    dispatch({ type: "suggestion.profile.state", bot, entry: reading });
    let entry: SuggestionProfileRead;
    try {
      const value = await bridge.request("suggestion.profile.get", { bot });
      if (!validSuggestionProfile(value, bot)) throw { code: "suggestion_unknown" };
      entry = { value, notice: notice === "saved" && (value.configured !== savedEnabled || value.effective !== savedEnabled)
        ? "suggestion_conflict" : notice };
    } catch (error) {
      entry = { readError: profileError(error, "suggestion_unknown"), notice: notice === "saved" ? "suggestion_unverified" : notice };
    }
    if (state.suggestionProfiles[bot] === reading) dispatch({ type: "suggestion.profile.state", bot, entry });
  }
  async function saveSuggestionProfile(bot: string, enabled: boolean, expected: string) {
    const value = state.suggestionProfiles[bot]?.value;
    if (!canReadSuggestionProfile(bot) || !value?.writable || expected !== value.revision || value.configured === enabled) return;
    const connection = state.connectionId;
    suggestionWrites.add(bot);
    dispatch({ type: "suggestion.profile.state", bot, entry: { busy: "saving" }, invalidate: true });
    let notice = "saved";
    try {
      const result = await bridge.request("suggestion.profile.set", { bot, enabled, expected, confirmed: true });
      if (!validSuggestionProfile(result, bot) || result.configured !== enabled || result.effective !== enabled) notice = "suggestion_unverified";
    } catch (error) {
      notice = profileError(error, "suggestion_unverified");
    } finally {
      suggestionWrites.delete(bot);
    }
    // A missing or stale response never issues another write. Only a fresh read can reconcile it.
    await refreshSuggestionProfile(bot, state.connectionId === connection ? notice : "suggestion_unverified", enabled);
  }
  // Thread chats (`fold:<bot>:<thread>` keys threadRoute made) and the ones removed here: a removed thread's held
  // rows never go out, not even when the archive itself ends its turn
  const threadKeys = new Set<string>();
  const goneThreads = new Set<string>();
  const archiving = new Set<string>();
  // Only a list started after an archive can attest to a restore in Hermes.
  const archiveRevision = new Map<string, number>();
  const noteArchive = (bot: string) => archiveRevision.set(bot, (archiveRevision.get(bot) ?? 0) + 1);
  /** A thread chat whose thread is removed, archived or no longer listed: nothing of it is sent. */
  const threadGone = (key: string) => {
    if (goneThreads.has(key)) return true;
    if (!threadKeys.has(key)) return false;
    const { bot, session } = chatTarget(key, botNames(state));
    return !(state.threads[bot] ?? []).some((r) => r.thread === session);
  };
  /** Synchronously mirror confirmed waiting queue items into sessionStorage so a page reload (Ctrl+R / F5) keeps them
   *  queued in the timeline instead of dropping them. In-flight autoSteer items are left out (they may already be in
   *  Hermes). A file-bearing item keeps only its files' names: their bytes cannot cross a reload, so it comes back as
   *  a row that says so (its words go back to the box through heldDrafts), never silently without its files. */
  const persistHeldQueues = () => {
    if (!heldQueueStore || !queueEndpoint || queueEndpoint !== heldQueueKey()) return;
    const out: Record<string, SavedHeldItem[]> = {};
    for (const [key, items] of pendingRestoredQueues) {
      if (items.length && !threadGone(key)) out[key] = items;
    }
    for (const [key, c] of Object.entries(state.chats)) {
      if (!c.queue?.length || threadGone(key)) continue;
      const rows: SavedHeldItem[] = [];
      for (const id of c.queue) {
        const p = held.get(id);
        if (!p) continue;
        const rowIdx = c.items.findIndex((i) => i.kind === "user" && i.id === id);
        const row = rowIdx >= 0 ? (c.items[rowIdx] as MessageItem) : undefined;
        if (!row || !row.held || c.steering === id || row.autoSteer || row.steerUnknown || row.steerPending) continue;
        let afterId: string | undefined;
        for (let j = rowIdx - 1; j >= 0; j -= 1) {
          const prev = c.items[j];
          if ((prev.kind === "user" || prev.kind === "assistant") && !prev.held && !prev.waiting && !prev.id.startsWith("local-")) {
            afterId = prev.id;
            break;
          }
        }
        rows.push({
          text: p.text,
          wire: p.wire,
          tsMs: Math.round(row.ts * 1000),
          ...(afterId ? { afterId } : {}),
          ...(p.target ? { target: p.target } : {}),
          ...(p.reply_to ? { reply_to: p.reply_to } : {}),
          ...(row.reply ? { reply: row.reply } : {}),
          ...(row.skills?.length ? { skills: row.skills } : {}),
          ...(p.files?.length ? { files: p.files.map(({ name, size, kind }) => ({ name, size, kind })) } : {}),
        });
      }
      if (rows.length) out[key] = out[key] ? [...out[key], ...rows] : rows;
    }
    const nextJson = Object.keys(out).length ? JSON.stringify(out) : "";
    if (nextJson === lastSavedHeldJson) return;
    lastSavedHeldJson = nextJson;
    heldQueueStore.save(out);
  };
  /** Re-enqueue saved held items for `key` right after its first `chat.opened` completes. */
  const restoreHeldQueue = (key: string) => {
    const saved = pendingRestoredQueues.get(key);
    if (!saved?.length) return;
    pendingRestoredQueues.delete(key);
    if (threadGone(key)) {
      persistHeldQueues();
      return;
    }
    // Capture server rows before dispatching so two identical queued items do not dedupe each other,
    // and suppress flushQueues/persistHeldQueues mid-batch so multi-item queues are restored atomically.
    const existing = state.chats[key]?.items ?? [];
    restoringQueue = true;
    try {
      for (const item of saved) {
        const anchor = item.afterId ? existing.findIndex((i) => i.id === item.afterId) : -1;
        const scope = anchor >= 0 ? existing.slice(anchor + 1) : existing;
        const dup = item.target ? existing.some(i => i.kind === "user" && i.target?.request === item.target?.request) : !!item.text.trim() && scope.some(
          (i) =>
            i.kind === "user" &&
            !i.held &&
            i.ts * 1000 >= item.tsMs - 1_000 &&
            (i.text === item.text || i.text === item.wire || i.sent === item.wire),
        );
        if (dup) continue;
        const id = `local-${++localSeq}`;
        if (item.files?.length) {
          // its files did not survive the reload: it is not sent without them (the bot would get the words about a
          // picture it never sees). The row shows the files it had and says they were not kept; its words are back
          // in the box (heldDrafts), to send again with the files attached once more
          dispatch({
            type: "local.user",
            bot: key,
            id,
            text: item.text.trim(),
            now: Math.max(item.tsMs, now()),
            files: item.files.map((f) => ({ ...f, url: null })),
            filesLost: true,
            target: item.target,
            ...(item.reply ? { reply: item.reply } : {}),
            silent: true,
          });
          if (item.target) held.set(id, { bot: key, text: item.text, wire: item.wire, target: item.target });
          dispatch({ type: "send.failed", bot: key, id, error: tr("sq.filesLost") });
          continue;
        }
        held.set(id, { bot: key, text: item.text, wire: item.wire, target: item.target, ...(item.reply_to ? { reply_to: item.reply_to } : {}) });
        dispatch({
          type: "local.user",
          bot: key,
          id,
          text: item.text,
          now: Math.max(item.tsMs, now()),
          sent: item.wire,
          target: item.target,
          ...(item.reply ? { reply: item.reply } : {}),
          ...(item.skills?.length ? { skills: item.skills } : {}),
          held: true,
          silent: true,
        });
      }
    } finally {
      restoringQueue = false;
    }
    flushQueues();
  };
  /** Every chat whose held head can go out now sends it (exactly once: it leaves the queue before the request). */
  const flushQueues = () => {
    if (heldQueueStore && queueEndpoint !== heldQueueKey()) return;
    for (const bot of Object.keys(state.chats)) {
      if (!state.chats[bot].queue?.length || threadGone(bot)) continue;
      const id = queueReady(state, bot);
      if (id && !flushing.has(bot)) void sendHeld(bot, id);
      // a message now held behind a turn (any path: typed, files, put back by a refused steer)
      if (waitsOnRead(state.chats[bot]) && !quietFor.has(bot)) watchTurn(bot);
    }
    persistHeldQueues();
  };
  // The bridge handles frames concurrently. Keep writes ordered within one chat so an older mutation
  // cannot land last. Paint each pick immediately, but only a confirmed reply becomes the rollback point.
  type ModelPick = OpMap["chat.set_model"]["result"];
  type ModelWrites = {
    bot: string;
    confirmed: ModelRoute;
    tail?: Promise<void>;
    early?: Map<string, EventOf<"model.outcome">>;
  };
  const modelWrites = new Map<string, ModelWrites>();
  const writeModel = async (
    key: string,
    bot: string,
    initial: ModelRoute,
    change: ModelChange,
    request: () => Promise<ModelPick>,
    apply: (current: ModelRoute) => void,
  ) => {
    const writes: ModelWrites = modelWrites.get(key) ?? { bot, confirmed: { ...initial, decision: state.chats[key]?.modelDecision } };
    modelWrites.set(key, writes);
    const origin = state.chats[key];
    const changed = () => change.restore_default && (origin?.sessionId !== state.chats[key]?.sessionId ||
      origin?.resetSeq !== state.chats[key]?.resetSeq);
    const prior = writes.tail;
    const send = async () => {
      if (prior) await prior.catch(() => {}); // an earlier refusal does not cancel the next explicit pick
      if (modelWrites.get(key) !== writes) throw new Error(tr("ask.offline", { bot }));
      if (changed()) return;
      const confirmed = await request();
      if (modelWrites.get(key) !== writes) throw new Error(tr("ask.offline", { bot }));
      // A deferred reply still describes the committed route. A reasoning edit does not supersede the pick.
      const decision = confirmed.status === "deferred"
        ? { status: confirmed.status, request_id: confirmed.request_id, target_model: confirmed.target_model, target_provider: confirmed.target_provider }
        : change.model || change.restore_default ? undefined : writes.confirmed.decision;
      writes.confirmed = change.restore_default
        ? { ...confirmed, restore: confirmed.restore ?? "unconfirmed", decidedAt: now(),
            decision: confirmed.restore === "busy" ? writes.confirmed.decision : decision }
        : { ...confirmed, decision };
    };
    const pending = (writes.tail = send());
    if (!change.restore_default) apply({
      ...initial,
      model: change.model ?? initial.model,
      provider: change.provider ?? initial.provider,
      reasoning: change.reasoning ?? initial.reasoning,
      reasoning_wire: change.reasoning ?? initial.reasoning_wire,
    });
    const latest = () => modelWrites.get(key) === writes && writes.tail === pending;
    try {
      await pending;
    } catch (e) {
      if (change.restore_default) writes.confirmed = { ...writes.confirmed, restore: "unconfirmed" };
      else if (latest()) fail(e);
    }
    if (latest()) {
      modelWrites.delete(key);
      if (changed()) return;
      apply(writes.confirmed);
      const pick = writes.confirmed.decision;
      const early = pick && writes.early?.get(pick.request_id);
      if (early) dispatch({ type: "event", ev: early, now: now() });
    }
  };
  const sendHeld = async (bot: string, id: string) => {
    const p = held.get(id);
    flushing.add(bot);
    try {
      dispatch({ type: "queue.take", bot, id, now: now() });
      if (!p) return;
      const to = chatTarget(bot, botNames(state));
      try {
        if (p.target && !state.chats[bot]?.items.some(i => i.kind === "assistant" && i.id === p.target?.id && i.replyStamp === p.target.stamp)) {
          throw new Error(tr("mr.invalid"));
        }
        let wire = p.wire;
        let attachment_ids: string[] = [];
        if (p.files?.length) {
          if (remoteOnly()) throw new Error(tr("remote.noFiles"));
          const beforeAttach = modelWrites.get(bot)?.tail;
          if (beforeAttach) await beforeAttach;
          const results: AttachResult[] = [];
          for (const f of p.files) results.push(await bridge.request("chat.attach", { ...to, kind: f.attach, name: f.name, data_base64: await f.read() }));
          attachment_ids = results.map((r) => r.attachment_id).filter((aid): aid is string => !!aid);
          wire = promptText(p.text, results); // as typed: Hermes takes no files with a slash command, so no `$skill` hoist
        }
        // queued: when Hermes is still busy (its own next turn: a steer it took during the final answer, or one held
        // through a compression), this waits behind it in Hermes' FIFO instead of steering or interrupting it
        const pick = modelWrites.get(bot)?.tail;
        if (pick) await pick;
        const r = await sendChat({
          ...to,
          text: wire,
          ...(p.target ? { message_reply: p.target } : {}),
          ...(p.reply_to ? { reply_to: p.reply_to } : {}),
          ...(attachment_ids.length ? { attachment_ids } : {}),
          ...(!to.session && state.ui.threadModeOff.includes(to.bot) ? { auto_thread: false } : {}),
          queued: true,
        });
        dispatch({ type: "send.ok", bot, id, now: now(), paused: r?.paused, inputId: r?.input_id, admissionKey: r?.admission_key });
        if (r?.reset || r?.rewound) held.delete(id);
        else idleLater(bot, id);
      } catch (e) {
        const failure = sendFailed(bot, id, e);
        const hint = tr("mr.invalid");
        if (
          p.target && !failure.unsure
          && !failure.error.includes(hint)
          && !failure.error.includes("Select the original answer again or remove the reply.")
        ) {
          failure.error += ` ${hint}`;
        }
        dispatch(failure);
      }
    } finally {
      flushing.delete(bot);
      flushQueues();
    }
  };
  /** Per chat: how many reads of it landed (`chat.opened`). */
  const chatReads = new Map<string, number>();
  /** `chat.send`. A failure after the request went out does not say whether Hermes took the message: `unsure`. */
  const sendChat = (params: OpParams<"chat.send">) =>
    bridge.request("chat.send", params).catch((e: unknown) =>
      Promise.reject(replyUnconfirmed(e) ? { ...(e as BridgeError), unsure: true } : e));
  /** Files and text to one chat: `key` is the chat on the page (its rows, steer queue and Reply there chip), `to`
   *  where the bridge sends it (the main chat, or a thread's session). Each file is attached in that same chat
   *  (`chat.attach`), then the text goes; if any attach fails, nothing is sent. */
  const sendFiles = async (key: string, to: { bot: string; session?: string }, text: string, files: OutFile[]) => {
    // a file of this computer never goes to a bot on the server (rule 47); the composer offers none there either
    if (remoteOnly()) throw new Error(tr("remote.noFiles"));
    // no `$skill` hoist with files: Hermes takes no files with a slash command (the composer stops it first; a skill
    // list refreshed under an open box can still slip past it), so the text goes as typed and no skill is recorded
    const chip = state.replyTo[key] ?? null;
    const reply = chip ? { source: chip.source, label: chip.place } : undefined;
    // a turn runs and nothing the app holds waits ahead: Hermes takes the files now and runs them after that turn in
    // its own FIFO (`queued`), so the picture never waits on this app seeing the turn end
    const queueNow = toHermesQueue(state, key);
    if (!queueNow && mustHold(state, key)) {
      // held with its files: they are attached when it goes out (an attach stages for the very next send)
      const id = `local-${++localSeq}`;
      const t = text.trim();
      const wire = t;
      const shown = shownFiles(files);
      holdIfBusy(
        key,
        id,
        { text, wire, files, ...(chip ? { reply_to: chip.session_id } : {}) },
        { type: "local.user", bot: key, id, text: t, now: now(), reply, files: shown, sent: wire },
      );
      if (chip) dispatch({ type: "reply.set", bot: key, chip: null });
      return;
    }
    // A refused pick must not stage files for a different model. Check again after the upload at send time.
    const beforeAttach = modelWrites.get(key)?.tail;
    if (beforeAttach) await beforeAttach;
    const results: AttachResult[] = [];
    for (const f of files) {
      try {
        results.push(await bridge.request("chat.attach", { ...to, kind: f.attach, name: f.name, data_base64: await f.read() }));
      } catch (e) {
        throw new Error(tr("att.failed", { name: f.name, error: errText(e) }));
      }
    }
    const attachment_ids = results.map((r) => r.attachment_id).filter((aid): aid is string => !!aid);
    const sent = promptText(text, results);
    const id = `local-${++localSeq}`;
    const shown = shownFiles(files);
    dispatch({ type: "local.user", bot: key, id, text: text.trim(), now: now(), reply, files: shown, sent, ...(queueNow ? { queued: true } : {}) });
    if (chip) dispatch({ type: "reply.set", bot: key, chip: null });
    try {
      const pick = modelWrites.get(key)?.tail;
      if (pick) await pick;
      const r = await sendChat({
        ...to,
        text: sent,
        ...(chip ? { reply_to: chip.session_id } : {}),
        ...(attachment_ids.length ? { attachment_ids } : {}),
        ...(!to.session && state.ui.threadModeOff.includes(to.bot) ? { auto_thread: false } : {}),
        ...(queueNow ? { queued: true } : {}),
      });
      // queued behind the running turn: it waits in Hermes' queue (not read yet) until its own turn starts
      dispatch({ type: "send.ok", bot: key, id, now: now(), paused: r?.paused || queueNow, inputId: r?.input_id, admissionKey: r?.admission_key });
    } catch (e) {
      dispatch(sendFailed(key, id, e));
    }
  };
  /** A send Hermes ran no turn for (a command it answered at once) must not hold the queue forever. */
  const idleLater = (bot: string, id: string) => {
    setTimeout(() => dispatch({ type: "queue.idle", bot, id }), PENDING_TURN_MS);
  };
  /** A held row of `bot`: the text it carries, or null when it is not waiting. */
  const heldRow = (bot: string, id: string) =>
    state.chats[bot]?.queue?.includes(id) ? (held.get(id) ?? null) : null;
  /** After a turn: drop the texts kept for rows that can no longer go out (steered in and read, or gone). */
  const pruneHeld = (bot: string) => {
    const c = state.chats[bot];
    for (const [id, p] of held) {
      if (p.bot !== bot) continue;
      const row = c?.items.find((i) => i.kind === "user" && i.id === id);
      if (p.target && row?.kind === "user" && !row.readAt) continue;
      if (!row || (row.kind === "user" && !row.held && !row.steerUnknown && !row.steerPending && !row.error)) held.delete(id);
    }
  };
  /** Typed in chat `key` (a bot's main chat or a thread) while its turn runs: steered into that turn at once
   *  (messenger style: the bot keeps working and takes it in, no interrupt). Where it cannot be steered (files, a
   *  Reply there target, a `/` command Hermes runs itself, no turn yet, the bridge coming back, a refused steer ahead
   *  of it) it is held (steer queue) and sent when the turn ends. False when nothing runs there:
   *  send it now. */
  /** A slash command typed while `key`'s turn runs, done at once as Claude Code does it mid-turn: `/usage` and
   *  `/status` run beside the turn (`chat.command`, their answer shows above the running one) and `/model` opens the
   *  header's picker of that chat, a thread's own in a thread (a pick then applies from the next turn). True when it was one of those; every other command
   *  and any message wait in the queue as before. `/model` with an argument waits too: it is Hermes' own form. */
  const runNow = (key: string, bot: string, text: string, session?: string): boolean => {
    const c = state.chats[key];
    if (!c?.turn) return false;
    const m = RUN_NOW.exec(text.trim());
    if (!m) return false;
    const name = m[1].toLowerCase();
    if (name === "model") {
      if (m[2].trim()) return false;
      // a thread whose model is not known yet (not read, or its first read failed) has no picker to open: the
      // command waits, as any other does
      if (session && (!c.loaded || (c.openError && !c.model))) return false;
      // a thread's own picker (its header's), which changes that thread only
      openModelPicker(session ? key : bot);
      return true;
    }
    void bridge.request("chat.command", session ? { bot, session, text: text.trim() } : { bot, text: text.trim() }).catch(fail);
    return true;
  };
  const holdIfBusy = (key: string, id: string, p: { text: string; wire: string; target?: MessageReply; reply_to?: string; files?: OutFile[] }, row: Extract<Action, { type: "local.user" }>, forceQueue = false) => {
    if (!mustHold(state, key)) return false;
    held.set(id, { bot: key, ...p });
    const c = state.chats[key];
    // only behind rows that are themselves being steered in: never ahead of one that waits
    const ahead = (c?.queue ?? []).every((q) => c?.items.some((i) => i.kind === "user" && i.id === q && i.autoSteer));
    // a thread the bot just opened: its task's turn is on its way (SPLIT_WAIT), so this is steered into that turn too
    const steer = !forceQueue && !!(c?.turn || c?.pendingTurn?.startsWith(SPLIT_WAIT)) && !c?.stale && !p.files?.length && !p.reply_to && !p.wire.trimStart().startsWith("/") && ahead;
    dispatch({ ...row, held: true, ...(steer ? { steer } : {}) });
    steerNext(key);
    rereadStale(key);
    return true;
  };
  /** Per chat: the re-read in flight (one at a time; a second ask joins it) and the number of the newest one started. */
  const reading = new Map<string, { job: Promise<void>; n: number; retire: () => void }>();
  const newestRead = new Map<string, number>();
  const rereadPending = new Set<string>();
  const chatEpochs = new Map<string, symbol>();
  const peeking = new Map<string, symbol>();
  const retireThreadOpen = (key: string) => {
    const open = threadOpens.get(key);
    threadResyncPending.delete(key);
    threadOpenGen.delete(key);
    threadOpens.delete(key);
    open?.retire();
  };
  const retireMainOpen = (bot: string) => {
    newestRead.delete(bot);
    rereadPending.delete(bot);
    const pending = reading.get(bot);
    reading.delete(bot);
    pending?.retire();
    return !!pending;
  };
  const invalidateChat = (bot: string, offline: boolean) => {
    chatEpochs.set(bot, Symbol());
    peeking.delete(bot);
    herResyncPending.delete(bot);
    // A new gateway must not join (or accept the answer of) the previous gateway's thread.open.
    for (const [key, open] of threadOpens) {
      if (open.bot !== bot) continue;
      retireThreadOpen(key);
      // A first open also needs to join rereadThreads after reattachment, not stay on Loading.
      if (!state.chats[key]?.loaded && !goneThreads.has(key) && !resetReads.has(key)) dispatch({ type: "chat.failed", bot: key, message: READ_LOST });
    }
    if (!retireMainOpen(bot)) return false;
    if (offline && !state.chats[bot]?.loaded && !resetReads.has(bot)) dispatch({ type: "chat.failed", bot, message: READ_LOST });
    return true;
  };
  let reads = 0;
  /** Reads chat `key` again (chat.open, or the thread reads for a thread): the quiet watch, a held message on a stale
   *  chat, a reconnect and a restart all come here, so one read per chat is in flight and a second ask joins it. A
   *  read with no reply after CHAT_READ_MS is given up (rejects `timeout`) and frees the chat for the next read; its
   *  late reply is dropped when a newer read of the chat has started. */
  const readChat = (key: string): Promise<void> => {
    const existingOnly = resetReads.has(key);
    if (existingOnly && !canResumeReset(key, key)) return Promise.resolve();
    const on = reading.get(key);
    if (on) return on.job;
    const n = ++reads;
    newestRead.set(key, n);
    const target = key.startsWith("fold:") ? chatTarget(key, botNames(state)) : null;
    const isHer = !!target?.session && state.herSession[target.bot] === target.session;
    const failed = !!state.chats[key]?.openError; // loadChat clears it as this read starts
    // A gap during reset recovery supersedes this reply, including a failure. Keep the
    // guard until the last read settles: a queued read may have to wait for the view.
    const superseded = () => existingOnly && rereadPending.has(key);
    const work = target
      ? isHer
        ? actions.openHer(target.bot).then(() => {})
        : rereadThreads(target.bot)
      : loadChat(key, () => newestRead.get(key) === n && !superseded(), existingOnly);
    let timer: ReturnType<typeof setTimeout> | undefined;
    let retire!: () => void;
    const job = new Promise<void>((resolve, reject) => {
      retire = resolve;
      timer = setTimeout(() => {
        // given up: its late reply (or error) must not land in the chat any more, even before the next read starts
        if (newestRead.get(key) === n) {
          newestRead.delete(key);
          // a chat never read would say "Loading…" for good, and one whose error went as this read started would look
          // read: it says why, and a click reads it again
          if (!superseded() && !key.startsWith("fold:") && (failed || !state.chats[key]?.loaded)) dispatch({ type: "chat.failed", bot: key, message: READ_LOST });
        }
        reject({ code: "timeout", message: READ_LOST });
      }, CHAT_READ_MS);
      work.then(resolve, reject);
    }).finally(() => {
      clearTimeout(timer);
      if (reading.get(key)?.n === n) {
        reading.delete(key);
        if ((rereadPending.delete(key) && state.chats[key]?.loaded) || (!existingOnly && resetReads.has(key))) {
          void readChat(key).catch(() => {});
        } else if (existingOnly) resetReads.delete(key);
      }
    });
    reading.set(key, { job, n, retire });
    return job;
  };
  /** readChat for a loaded chat while the bridge is up, then `then`. False when no read started (not loaded, the
   *  bridge is down, or one is already in flight). */
  const reread = (key: string, then?: () => void): boolean => {
    if (!state.chats[key]?.loaded || state.conn !== "open" || reading.has(key)) return false;
    void readChat(key)
      .catch(() => {})
      .finally(() => then?.());
    return true;
  };
  /** A chat still unread since the bridge came back (`stale`) holds every message on that read. The reconnect's own
   *  re-read can be lost (its bots.list fails when the link flaps again on wake) and nothing else asks: a message
   *  typed there would wait for good. So the message reads the chat again itself; once read, it goes out. */
  const rereadStale = (key: string) => {
    if (state.chats[key]?.stale) reread(key);
  };
  /** A chat holding a message that only a read can release: behind a turn, or on a chat unread since a reconnect. */
  const waitsOnRead = (c: Chat | undefined) => !!c?.queue?.length && (!!c.turn || !!c.stale);
  /** Per chat: the timer of a turn that holds a message and has gone quiet, and how long it waits. */
  const quiet = new Map<string, ReturnType<typeof setTimeout>>();
  const quietFor = new Map<string, number>();
  /** A message held behind a turn waits for that turn's end, and one held on a stale chat for its re-read. When the
   *  end is lost (the socket stayed up, the event did not come) or the reconnect's re-read is lost, nothing else would
   *  ever send it: after TURN_QUIET_MS with no event for the chat it is read again, and Hermes' `running` decides
   *  (idle: the turn ends here and the queue flushes; running: wait again). Armed only while something is held there;
   *  every event of that chat starts the wait over at its shortest. */
  const watchTurn = (key: string, wait = TURN_QUIET_MS) => {
    clearTimeout(quiet.get(key));
    quiet.delete(key);
    quietFor.delete(key);
    const c = state.chats[key];
    if (!waitsOnRead(c)) return;
    quietFor.set(key, wait);
    quiet.set(
      key,
      setTimeout(() => {
        quiet.delete(key);
        const c = state.chats[key];
        const next = Math.min(wait * 2, TURN_QUIET_MAX_MS);
        // no read now (the bridge is down, or one is running): wait again; the reconnect's own re-read may settle it
        if (waitsOnRead(c)) {
          if (!reread(key, () => watchTurn(key, next))) watchTurn(key, next);
        } else quietFor.delete(key);
      }, wait),
    );
  };
  /** The queue head of `key`, when it is a message being steered in and nothing is steering: steer it now. */
  const steerNext = (key: string) => {
    const c = state.chats[key];
    const head = c?.queue?.[0];
    if (!head || !c.turn || c.steering) return;
    if (c.items.some((i) => i.kind === "user" && i.id === head && i.autoSteer)) void actions.queueSteer(head, key);
  };
  const fail = (e: unknown) => dispatch({ type: "error", message: errText(e) });
  const botArg = (bot?: string) => bot ?? state.selectedBot;

  /** The bridge (or the session's route) call behind respondClarify; the store marks the ask answered once it is taken. */
  const clarifyOut = new Map<string, Promise<void>>();
  const sendClarify = async (b: string, requestId: string, answer: string | ClarifyAnswers): Promise<void> => {
    try {
      const route = chatRoute(b);
      const say = (x: string | ClarifyAnswers) =>
        route
          ? route.clarify(requestId, x)
          : isSessionChat(b)
            ? Promise.reject(new Error(tr("ask.sessionEnded")))
            : bridge.request("clarify.respond", typeof x === "string" ? { bot: b, request_id: requestId, answer: x } : { bot: b, request_id: requestId, answers: x });
      await say(answer);
      if (typeof answer === "string") {
        dispatch({ type: "clarify.resolved", bot: b, request_id: requestId, answer });
        return;
      }
      dispatch({ type: "clarify.resolved", bot: b, request_id: requestId, answer: givenOfTotal(answer), answers: answer });
    } catch (e) {
      // Hermes had stopped waiting (the bridge closes the card): said in the person's language
      if ((e as { code?: unknown } | null)?.code === "already_resolved") dispatch({ type: "error", message: tr("ask.noLongerOpen") });
      else fail(e);
    }
  };

  /** Hands a changed pick to the bridge a moment later, so it outlives a reload. Never one for a question that seems to
   *  ask for a secret. A save that fails is not said: the pick is still here, and the bridge raises the ask again when
   *  the link is back. */
  const saveTimers = new Map<string, ReturnType<typeof setTimeout>>();
  const openAsk = (b: string, requestId: string) =>
    state.chats[b]?.items.find((i): i is ClarifyItem => i.kind === "clarify" && i.request_id === requestId);
  const saveOut = new Set<string>();
  const goneTimers = new Map<string, ReturnType<typeof setTimeout>>();
  /** Hands one pick to the bridge with the revision this page knows. Another page's newer one comes back instead. */
  const putPick = async (b: string, requestId: string, id: string) => {
    const key = `${b}\u0000${requestId}\u0000${id}`;
    if (saveOut.has(key)) return; // the one on its way looks again when it is back
    saveOut.add(key);
    let at: AskQ | undefined;
    try {
      for (;;) {
        const it = openAsk(b, requestId);
        at = it && askQuestions(it).find((q) => q.id === id);
        const rev = at && it?.from?.[at.key];
        if (!it || !at || rev === undefined || it.sending || it.answer !== undefined || it.expired || it.draft?.typing === at.key) return;
        const answer = answerIn(it.draft, at);
        const known = it.kept?.[at.key];
        const told = { type: "clarify.kept", bot: b, request_id: requestId, key: at.key } as const;
        if (answer === (known?.answer ?? null)) return void dispatch({ ...told, answer, rev: known?.rev ?? 0, mine: { sent: answer, saved: true } });
        const r = await bridge.request("clarify.save", { ...chatTarget(b, botNames(state)), request_id: requestId, question_id: id, answer, rev },
          { immediate: true, timeoutMs: 15_000 });
        dispatch({ ...told, answer: r.saved ? answer : r.answer ?? null, rev: r.rev, mine: { sent: answer, saved: r.saved } });
        if (!r.saved) return;
      }
    } catch {
      if (at) dispatch({ type: "clarify.unsaved", bot: b, request_id: requestId, key: at.key });
    } finally {
      saveOut.delete(key);
    }
  };
  /** Only what the person just changed here: a page never sends its picks by itself. */
  const savePicks = (b: string, requestId: string, before: ClarifyDraft | undefined) => {
    const it = openAsk(b, requestId);
    if (!it?.saves || it.answer !== undefined) return;
    for (const q of askQuestions(it)) {
      const { id } = q;
      if (id === undefined || asksSecret(q.question) || it.draft?.typing === q.key) continue;
      if (answerIn(it.draft, q) === answerIn(before, q) && before?.typing !== q.key) continue;
      const key = `${b}\u0000${requestId}\u0000${id}`;
      clearTimeout(saveTimers.get(key));
      saveTimers.set(key, setTimeout(() => {
        saveTimers.delete(key);
        void putPick(b, requestId, id);
      }, SAVE_PICK_MS));
    }
  };

  const watchSeen = opts.watchSeen ?? localWatchSeen;
  /** The person saw `bot`'s automation answers up to now. */
  const markWatchSeen = (bot: string) => watchSeen.set(bot, now() / 1000);
  /** Answers in a (re)opened chat the person has not seen: unread, and one note for the bot. */
  const counted = new Map<string, number>(); // per bot: the newest missed answer already counted (a re-peek adds none)
  const catchUpWatch = (bot: string, msgs: readonly Msg[]) => {
    const seen = watchSeen.get(bot);
    if (seen === null || bot === state.selectedBot) return markWatchSeen(bot);
    const rows = newWatchRows(state.chats[bot], msgs, Math.max(seen, counted.get(bot) ?? -Infinity));
    if (!rows.length) return;
    counted.set(bot, Math.max(...rows.map((m) => m.ts)));
    dispatch({ type: "watch.missed", bot, count: rows.length });
    opts.onWatchMissed?.(bot, rows, state);
  };
  /** `current`: false once a newer read of the chat has started (readChat), and then this read's answer is dropped. */
  const loadChat = async (bot: string, current: () => boolean, existingOnly: boolean) => {
    let res: ChatOpenResult;
    const since = now();
    if (state.chats[bot]?.openError) dispatch({ type: "chat.retried", bot });
    const previous = state.chats[bot];
    try {
      res = await bridge.request("chat.open", existingOnly ? { bot, existing_only: true } : { bot });
    } catch (e) {
      // Without this the chat stays unloaded and the timeline shows "Loading…" forever (bot offline).
      if (!current() || recoverFirstGap(e, bot)) return;
      dispatch({ type: "chat.failed", bot, message: errText(e) });
      throw e;
    }
    if (!current()) return;
    catchUpWatch(bot, res.messages);
    dispatch({ type: "chat.opened", bot, res, now: now(), since, approvalSeq: previous?.approvalSeq ?? 0 });
    reconcileCrossedEnd(bot, undefined, previous, res);
    restoreHeldQueue(bot);
  };
  /** A bot outside the sidebar list: ask its existing Bot Chat for the prompts waiting on the person. The bridge
   *  replays them as approval/clarify events, which reach Needs you; the chat itself is not kept, the bot is not
   *  listed, and a bot with no Bot Chat yet gets none (`existing_only`; it answers not_found, which is fine).
   *  One peek per bot at a time. */
  const peekAsks = async (bot: string) => {
    if (peeking.has(bot)) return;
    const token = Symbol();
    peeking.set(bot, token);
    try {
      const res = await bridge.request("chat.open", { bot, existing_only: true });
      if (peeking.get(bot) === token) catchUpWatch(bot, res.messages ?? []);
    } catch {
      /* no Bot Chat, or it cannot start: nothing can be waiting in it */
    } finally {
      if (peeking.get(bot) === token) peeking.delete(bot);
    }
  };
  /** Every bot outside the list whose chat is not loaded: asked at start, after a reconnect (events were missed),
   *  and when the bot list changes (a new profile). bots.list reads offline for any profile not attached yet, so
   *  this does not filter by status. */
  const peekUnlisted = () => selectUnlisted(state).filter((b) => !state.chats[b.name]?.loaded).map((b) => peekAsks(b.name));
  const elsewhereReads = new Map<string, { snapshot?: string; read: Promise<void> }>();
  const loadElsewhere = async (bot?: string, snapshot?: string, changed = false) => {
    const b = botArg(bot);
    if (!b) return;
    const pending = elsewhereReads.get(b);
    if (pending && (snapshot ? snapshot === pending.snapshot : !changed && !pending.snapshot)) return pending.read;
    const read = bridge.request("elsewhere.list", snapshot ? { bot: b, snapshot } : { bot: b })
      .then((r) => {
        if (elsewhereReads.get(b)?.read === read) dispatch({ type: "elsewhere", bot: b, sessions: r.sessions });
      }).catch((e) => {
        if (elsewhereReads.get(b)?.read === read && e?.code !== "superseded") fail(e);
      }).finally(() => {
        if (elsewhereReads.get(b)?.read === read) elsewhereReads.delete(b);
      });
    elsewhereReads.set(b, { snapshot, read });
    return read;
  };
  const loadRoutines = async (bot?: string) => {
    const b = botArg(bot);
    if (!b) return;
    try {
      const r = await bridge.request("routines.list", { bot: b });
      dispatch({ type: "routines", bot: b, routines: r.routines });
    } catch (e) {
      fail(e);
    }
  };
  const loadPlatforms = async (fresh?: boolean) => {
    try {
      const platforms = await bridge.request("bots.platforms", fresh ? { fresh: true } : {});
      // the minute's poll and each page open usually read the same answer: no re-render of the app for it
      if (JSON.stringify(platforms) !== JSON.stringify(state.platforms)) dispatch({ type: "platforms", platforms });
    } catch {
      /* an older bridge without the op, or a failed ask: what was last read stays */
    }
  };
  const loadAutomations = async () => {
    try {
      dispatch({ type: "automations", automations: (await bridge.request("automations.list", {})).automations });
    } catch {
      /* an older bridge without the op, or a failed read: the page shows what it last had */
    }
  };
  // In remote-only mode this goes to the server's bridge like `automations.list` (rule 95, REMOTE_OPS "no fields"):
  // the listed bots are the server's, and so is the ledger that proves them.
  const loadAutomationsProof = async (): Promise<CronProofRead | null> => {
    try {
      const res = await bridge.request("automations.proof", {});
      dispatch({ type: "automations.proof", proof: res });
      return res;
    } catch {
      const res: CronProofRead = { omh: "unavailable", proof: null };
      dispatch({ type: "automations.proof", proof: res });
      return res;
    }
  };
  const modelsSeq: Record<string, number> = {};
  const modelsLoadedAt: Record<string, number> = {};
  const modelsInFlight: Record<string, Promise<void> | undefined> = {};
  const loadModels = async (bot?: string, loadOpts?: { maxAgeMs?: number }) => {
    const b = botArg(bot);
    if (!b) return;
    if (loadOpts?.maxAgeMs !== undefined) {
      const loadedAt = modelsLoadedAt[b];
      if (state.models[b] && loadedAt !== undefined && now() - loadedAt < loadOpts.maxAgeMs) return;
      const pending = modelsInFlight[b];
      if (pending !== undefined) return pending;
    }
    const seq = (modelsSeq[b] = (modelsSeq[b] ?? 0) + 1);
    const routeAtStart = state.models[b]?.current;
    let run!: Promise<void>;
    run = (async () => {
      try {
        const options = await bridge.request("models.options", { bot: b });
        if (modelsSeq[b] === seq) {
          modelsLoadedAt[b] = now();
          // A main-chat pick or decision can overtake this read. Its route and levels are newer,
          // but the catalog's provider list is still useful.
          const latest = state.models[b];
          const refreshed = latest && latest.current !== routeAtStart
            ? { ...options, current: latest.current, reasoning_levels: latest.reasoning_levels }
            : options;
          dispatch({ type: "models", bot: b, options: refreshed });
        }
      } catch (e) {
        if (modelsSeq[b] === seq) fail(e);
      } finally {
        if (modelsInFlight[b] === run) delete modelsInFlight[b];
      }
    })();
    modelsInFlight[b] = run;
    return run;
  };

  const online = (b: Bot) => b.status !== "offline";

  const setRoster = (roster: string[]) => {
    dispatch({ type: "ui.roster", roster });
    saveList(ROSTER_KEY, roster);
  };
  const listBot = (bot: string, on: boolean) => {
    const roster = state.ui.roster ?? [];
    if (on) {
      if (!roster.includes(bot)) setRoster([...roster, bot]);
      return;
    }
    const shown = selectSidebarBots(state).map((b) => b.name);
    if (!shown.includes(bot) || shown.length <= 1) return;
    setRoster(roster.filter((b) => b !== bot));
    if (state.ui.pinned.includes(bot)) {
      dispatch({ type: "ui.pin", bot, on: false });
      saveList("omher.pinned", state.ui.pinned);
    }
    if (state.selectedBot === bot) {
      // Settings / Automations stay open: selectBot would switch the view to the chat
      void selectBot(selectSidebarBots(state)[0].name, state.ui.view !== "chat");
    }
  };

  /** The roster is chosen once, on the first run of this build that sees a bot (seedRoster); when none of its
   *  bots is on this computer any more, it gets one again the same way. */
  const ensureRoster = (resumeBot: string | null = null) => {
    const { bots } = state;
    const { roster } = state.ui;
    if (!bots.length || (roster !== null && selectSidebarBots(state).length > 0)) return;
    const seed = seedRoster(bots, resumeBot, state.ui.pinned, roster === null ? (opts.hiddenBots?.() ?? []) : []);
    setRoster([...(roster ?? []), ...seed.filter((n) => !roster?.includes(n))]);
  };

  const selectBot = async (bot: string, keepView = false, restoring = false, threadJob?: Promise<void>) => {
    // the open chat always has its row: a bot opened from Needs you, an @mention or Settings joins the list
    if (state.ui.roster && state.bots.some((b) => b.name === bot)) listBot(bot, true);
    dispatch({ type: "select", bot, keepView, restoring });
    if (!keepView) markWatchSeen(bot); // behind another page nobody has seen it: its unread stays
    const jobs: Promise<unknown>[] = [loadElsewhere(bot), loadRoutines(bot), loadModels(bot)];
    if (threadJob) jobs.push(threadJob);
    else if (!threadsListed.has(bot) && !threadsInFlight.has(bot)) jobs.push(loadThreads(bot));
    const chat = state.chats[bot];
    if (!chat?.loaded || chat.openError || resetReads.has(bot)) jobs.push(readChat(bot).catch(fail));
    await Promise.all(jobs);
  };

  /** `bots` and the open bot when it lives on a computer the bridge does not know yet (it restarted, omher attaches the
   *  computer again): offline, as with a dropped link, so its chat and the words being typed stay where they are. With
   *  another bot of that computer in the list it is known, and the open one was deleted. */
  const withOpen = (bots: Bot[], removed?: string): Bot[] => {
    const open = state.bots.find((b) => b.name === state.selectedBot);
    return open?.host && open.host.peer !== removed && !bots.some((b) => b.host?.peer === open.host!.peer)
      ? [...bots, { ...open, status: "offline", running: false }] : bots;
  };

  const reloadBots = async (removed?: string) => {
    try {
      const before = new Set(state.bots.map((b) => b.name));
      const was = new Map(state.bots.map((b) => [b.name, b.status]));
      const r = await bridge.request("bots.list", {});
      const from = state.bots.find((b) => b.name === state.selectedBot)?.host;
      const firstBots = !state.botsRead;
      dispatch({ type: "bots", bots: withOpen(r.bots, removed) });
      const saved = firstBots && !opts.startAtHome ? opts.resume?.() : null;
      const back = saved ? forBots(saved, r.bots.map((b) => b.name)) : null;
      ensureRoster(back?.bot ?? null);
      const picked = selectMissingBot(firstBots, back?.bot ?? null, from && from.peer === removed ? from.label : undefined);
      // a reconnect whose bots.list failed left chats unread (stale): read them now, so their held rows go out
      const names = new Set(r.bots.map((b) => b.name));
      // a computer attached since, or whose link just went down (rule 45): its bots' platforms now, not at the next
      // minute's poll
      if (state.bots.some((b) => b.host && (!before.has(b.name) || (b.status === "offline" && was.get(b.name) !== "offline"))))
        if (!phonePage()) void loadPlatforms();
      const stale = Object.entries(state.chats).filter(([n, c]) => c.stale && c.loaded && names.has(n)).map(([n]) => n);
      // and the bots whose threads or oh-my-her chat it left unread (stale)
      const staleThreads = new Set<string>();
      const staleHer = new Set<string>();
      for (const [n, c] of Object.entries(state.chats)) {
        if (!c.stale || !c.loaded || !n.startsWith("fold:")) continue;
        const t = chatTarget(n, names);
        if (!names.has(t.bot)) continue;
        if (t.session && state.herSession[t.bot] === t.session) staleHer.add(t.bot);
        else staleThreads.add(t.bot);
      }
      const missingThreads = selectSidebarBots(state)
        .filter((b) => online(b) && !threadsListed.has(b.name) && !staleThreads.has(b.name) && !threadsInFlight.has(b.name) && b.name !== picked?.bot)
        .map((b) => b.name);
      await Promise.allSettled([
        ...(picked ? [picked.job] : []),
        ...stale.map(readChat),
        ...[...staleThreads].map(rereadThreads),
        ...missingThreads.map(loadThreads),
        ...[...staleHer].map((b) => actions.openHer(b)),
      ]);
      // a profile that appeared since: ask it too (only new names, so a bots.update storm asks nobody twice)
      await Promise.allSettled(
        selectUnlisted(state).filter((b) => !before.has(b.name) && !state.chats[b.name]?.loaded).map((b) => peekAsks(b.name)),
      );
    } catch (e) {
      fail(e);
    }
  };

  /** The bot `selectMissingBot` picked last, and `navigation` right after: while both hold, nobody picked one since.
   *  `home`: it also closed such a pick's chat to Home, so the person did not open that Home either. */
  let autoPick: { bot: string; nav: number; home: boolean } | null = null;

  /** No bot is selected yet (the first bots.list failed or was empty), or the open one is gone: the first listed bot takes
   *  its place. An open chat of a gone bot closes to Home, never to that bot's chat, which would take the words being
   *  typed; any other view, and an open board, stays. `removed` is the computer it was on, when that was removed. */
  function selectMissingBot(firstBots: boolean, resumeBot: string | null = null, removed?: string): { bot: string; job: Promise<void> } | null {
    const cur = state.selectedBot;
    if (cur && state.bots.some((b) => b.name === cur)) return null;
    if (!cur && opts.startAtHome) return null;
    const listed = selectSidebarBots(state).map((b) => b.name);
    const next =
      (resumeBot && listed.includes(resumeBot) ? resumeBot : undefined) ??
      listed[0] ??
      state.bots.find((b) => b.is_default)?.name ??
      state.bots[0]?.name;
    if (!next) return null; // an empty list is a read that failed for a moment, not a bot that is gone
    const own = !!cur && autoPick?.bot === cur && autoPick.nav === navigation;
    const close = !!cur && state.ui.view === "chat" && !state.ui.kanbanBoard;
    if (close) dispatch({ type: "ui.home", computerGone: removed });
    if (cur && phonePage()) return null; // a phone's list has no bot selected behind it
    const job = selectBot(next, state.ui.view !== "chat" || state.ui.kanbanBoard, firstBots || state.ui.kanbanBoard);
    // after the select, which counts as a navigation itself
    autoPick = { bot: next, nav: navigation, home: own && (close || !!autoPick?.home) };
    return { bot: next, job };
  }

  /** After a reconnect: events were missed, so re-read the lists and every loaded chat, and ask the bots outside
   *  the list again for the prompts that may have arrived meanwhile. */
  const resync = async () => {
    for (const k of Object.keys(modelsLoadedAt)) delete modelsLoadedAt[k];
    const helloJob = !state.hello
      ? bridge.request("hello", {}).then((hello) => dispatch({ type: "hello", hello }), () => {})
      : null;
    let firstBots = false;
    let back: ReturnType<typeof forBots> | null = null;
    let names: Set<string>; // not a bot kept by `withOpen`: the bridge cannot read its chat yet
    try {
      const r = await bridge.request("bots.list", {});
      firstBots = !state.botsRead;
      names = new Set(r.bots.map((b) => b.name));
      dispatch({ type: "bots", bots: withOpen(r.bots) });
      const saved = firstBots && !opts.startAtHome ? opts.resume?.() : null;
      back = saved ? forBots(saved, r.bots.map((b) => b.name)) : null;
      ensureRoster(back?.bot ?? null);
    } catch (e) {
      return fail(e);
    }
    const picked = selectMissingBot(firstBots, back?.bot ?? null);
    const loaded = Object.entries(state.chats).filter(([n, c]) => c.loaded && names.has(n)).map(([n]) => n);
    const firstSidebarOpens = firstBots
      ? selectSidebarBots(state)
          .filter((b) => b.name !== picked?.bot && online(b) && !state.chats[b.name]?.loaded)
          .map((b) => b.name)
      : [];
    const threaded = new Set(Object.keys(state.threads).filter((n) => names.has(n)));
    for (const b of selectSidebarBots(state)) {
      if (online(b)) threaded.add(b.name);
    }
    if (state.selectedBot && names.has(state.selectedBot)) threaded.add(state.selectedBot);
    if (picked && threadsInFlight.has(picked.bot) && !loadedThreads(picked.bot).length) threaded.delete(picked.bot);
    const herBots = Object.entries(state.herSession)
      .filter(([b, sid]) => names.has(b) && state.chats[folderKey(b, sid)]?.loaded)
      .map(([b]) => b);
    await Promise.allSettled([
      ...(helloJob ? [helloJob] : []),
      ...(picked ? [picked.job] : []),
      // through readChat: a chat the quiet watch is already reading is not read twice
      ...loaded.map(readChat),
      ...firstSidebarOpens.map(readChat),
      ...[...threaded].map(rereadThreads),
      ...herBots.map((b) => actions.openHer(b)),
      ...peekUnlisted(),
      ...(picked ? [] : [loadElsewhere(), loadRoutines()]),
      loadAutomations(),
      loadPlatforms(),
    ]);
  };
  /** `bot`'s threads whose chat was read (opened in this run). */
  const loadedThreads = (bot: string) => (state.threads[bot] ?? []).map((r) => r.thread).filter((t) => state.chats[threadKey(bot, t)]?.loaded);
  /** List `bot`'s threads again, then read again the ones that were open. In that order: a bridge that was started
   *  again knows no thread until `thread.list` has listed it, and refuses `thread.open` of one before then. */
  const rereadThreads = async (bot: string) => {
    await loadThreads(bot);
    await Promise.allSettled(loadedThreads(bot).map((t) => openOnce(bot, t)));
  };

  /** Per bot: an in-flight `her.open` request so concurrent callers share one open instead of racing. */
  const herOpens = new Map<string, Promise<string | null>>();
  const herResyncPending = new Set<string>();
  const herRoute = (bot: string, session: string) => {
    const key = folderKey(bot, session);
    setChatRoute(key, {
      label: `${tr("her.name")} · ${state.bots.find((b) => b.name === bot)?.display_name ?? bot}`,
      open: () => {
        void actions.selectBot(bot);
        actions.togglePanel(true);
        actions.setPanelTab("her");
      },
      send: (text) => actions.sendHer(bot, text).then(() => {}),
      interrupt: async () => {
        await bridge.request("chat.interrupt", { bot, session });
      },
      approve: async (request_id, choice, include) => {
        await bridge.request("approval.respond", { bot, session, request_id, choice, ...(include ? { include } : {}) });
      },
      clarify: async (request_id, answer) => {
        await bridge.request(
          "clarify.respond",
          typeof answer === "string" ? { bot, session, request_id, answer } : { bot, session, request_id, answers: answer },
        );
      },
    });
    return key;
  };

  // ---- threads under a bot (bridge `thread.*`) ----
  const threadReq = <K extends keyof ThreadOps>(op: K, params: ThreadOps[K]["params"]): Promise<ThreadOps[K]["result"]> =>
    (bridge.request as unknown as (op: string, p: unknown) => Promise<ThreadOps[K]["result"]>)(op, params);
  /** A tool that started while the app was away has no local start. Read its completed record once,
   *  without relisting the bot, opening other threads or turning an optional read failure into a chat error. */
  const refreshResumed = async (bot: string, thread: string | undefined, turn: Turn | UnobservedEnd) => {
    const key = thread ? threadKey(bot, thread) : bot;
    const session = state.chats[key]?.sessionId;
    const epoch = chatEpochs.get(bot);
    try {
      const res = thread
        ? await threadReq("thread.open", { bot, thread })
        : await bridge.request("chat.open", { bot, existing_only: true });
      if (chatEpochs.get(bot) !== epoch || state.chats[key]?.sessionId !== session || (!thread && session && res.session_id !== session)) return;
      dispatch({ type: "chat.resumedAnswer", bot: key, turn, messages: res.messages });
    } catch {
      // The live reply and any already confirmed work stay visible. A normal reopen can still fill the gap.
    }
  };
  // The gateway can finish writing an answer while its earlier running snapshot is still in flight.
  // Wait for the read to land before asking again, so the bridge cannot coalesce the two requests.
  const reconcileCrossedEnd = (bot: string, thread: string | undefined, previous: Chat | undefined, res: Pick<ChatOpenResult, "running" | "messages">) => {
    const chat = state.chats[thread ? threadKey(bot, thread) : bot];
    if (!res.running || !chat) return;
    // A live start might also have crossed the first read. In that case the local turn
    // already exists, but it was still missing its resumed flag at the time of completion.
    const ended = chat.lastTurn;
    const end = chat.unobservedEnd !== previous?.unobservedEnd ? chat.unobservedEnd :
      !previous?.loaded && ended !== previous?.lastTurn && ended?.outcome === "done" && !ended.resumed ? ended : null;
    if (!end?.answerId) return;
    if (res.messages.some((m) => m.role === "assistant" && m.id === end.answerId && m.work_log)) return;
    void refreshResumed(bot, thread, end);
  };
  const threadRoute = (bot: string, thread: string) => {
    const key = threadKey(bot, thread);
    threadKeys.add(key);
    setChatRoute(key, {
      label: `${(state.threads[bot] ?? []).find((r) => r.thread === thread)?.title || tr("thread.untitled")} · ${
        state.bots.find((b) => b.name === bot)?.display_name ?? bot
      }`,
      open: () => void actions.openThread(bot, thread),
      send: async (text) => { await actions.threadSend(bot, thread, text); },
      interrupt: () => actions.threadInterrupt(bot, thread),
      approve: async (request_id, choice, include) => {
        await bridge.request("approval.respond", { bot, session: thread, request_id, choice, ...(include ? { include } : {}) });
      },
      clarify: async (request_id, answer) => {
        await bridge.request(
          "clarify.respond",
          typeof answer === "string" ? { bot, session: thread, request_id, answer } : { bot, session: thread, request_id, answers: answer },
        );
      },
    });
    return key;
  };
  /** A thread's open (thread.open) in flight, per chat key: a click while the automatic open runs waits for it,
   *  never a second open (two session.resume of one thread at once). */
  const threadOpens = new Map<string, { bot: string; explicit: boolean; archive?: ArchiveEvidence; job: Promise<void>; retire: () => void }>();
  const threadResyncPending = new Set<string>();
  /** Per thread chat: the number of the open whose answer still counts (a given-up open's late answer is dropped). */
  const threadOpenGen = new Map<string, number>();
  let threadOpenSeq = 0;
  const openOnce = (bot: string, thread: string, intent: OpenIntent = "automatic"): Promise<void> => {
    const key = threadKey(bot, thread);
    // A resync during archive must not register a job that the reopen on refusal would join.
    if (goneThreads.has(key) || !canResumeReset(key, bot, intent)) return Promise.resolve();
    const explicit = intent === "select";
    const opening = threadOpens.get(key);
    if (opening && opening.bot !== bot) return Promise.resolve();
    // Selecting the row can itself start recovery in dispatch. The click owns that
    // same read, but not a subsequent automatic replay.
    if (opening && explicit) opening.explicit = true;
    let run = opening?.job;
    if (!run) {
      // an open with no answer after CHAT_READ_MS is given up like a chat read: it frees the thread for the next
      // open (the quiet watch, a reconnect or a click ask again) and its late answer is dropped
      const n = ++threadOpenSeq;
      threadOpenGen.set(key, n);
      const recovering = resetReads.get(key);
      // Spend the one archive retry at dispatch: going offline or disappearing
      // from a later list can retire this job before its finally runs.
      if (recovering?.restore) recovering.restore = "manual";
      const current = () => threadOpenGen.get(key) === n && !(recovering && threadResyncPending.has(key));
      let timer: ReturnType<typeof setTimeout> | undefined;
      let retire!: () => void;
      const job: Promise<void> = new Promise<void>((resolve) => {
        retire = resolve;
        timer = setTimeout(() => {
          if (threadOpenGen.get(key) === n) {
            const report = current() && !state.chats[key]?.loaded;
            threadOpenGen.delete(key);
            // a thread never read would say "Loading…" for good: it says why, and a click opens it again
            if (report) dispatch({ type: "chat.failed", bot: key, message: READ_LOST });
          }
          resolve();
        }, CHAT_READ_MS);
        loadThread(bot, thread, current).then(resolve, resolve);
      }).finally(() => {
        clearTimeout(timer);
        if (threadOpens.get(key)?.job === job) {
          threadOpens.delete(key);
          if ((threadResyncPending.delete(key) && state.chats[key]?.loaded) || (!recovering && resetReads.has(key))) {
            void openOnce(bot, thread).catch(() => {});
          } else if (recovering && (!recovering.restore || state.chats[key]?.openedOn !== undefined)) {
            // A refusal or history-only preview still needs an explicit selection for approval.
            resetReads.delete(key);
          }
        }
      });
      run = job;
      threadOpens.set(key, { bot, explicit, job, retire });
    }
    return run;
  };
  /** At most this many automatic thread opens at once per listing (thread.list can list hundreds). */
  const PEEK_THREADS = 3;
  /** Per bot: count of `thread.list` requests currently in flight (guards opportunistic retries on bot.status). */
  const threadsInFlight = new Map<string, number>();
  /** Bots whose `thread.list` answered in this run (rows saved from the last run do not count). */
  const threadsListed = new Set<string>();
  /** One thread.list, asked again after each of THREAD_RETRY_MS when it fails; then it gives up (no endless loop): the
   *  rows held (saved or read before) stay, and a bot that is up gets the quiet failed line with Retry. */
  const listThreads = async (bot: string) => {
    for (let i = 0; ; i++) {
      try {
        // A phone notification can ask before the socket opens. Only the attempt
        // that actually returns a list owns the response, not an earlier failed send.
        const connection = state.connectionId;
        return { connection, result: await threadReq("thread.list", { bot }) };
      } catch (e) {
        if (i >= THREAD_RETRY_MS.length) throw e;
        await new Promise((r) => setTimeout(r, THREAD_RETRY_MS[i]));
      }
    }
  };
  // A cached row can be selected before a fresh bridge knows its id. The startup read and
  // clicks during discovery share the same list, including its retries.
  const cachedThread = (bot: string, thread: string) =>
    !threadsListed.has(bot) && !threadKeys.has(threadKey(bot, thread)) && state.threads[bot]?.some((r) => r.thread === thread);
  const firstLists = new Map<string, Promise<void>>();
  const loadThreads = (bot: string): Promise<void> => {
    if (threadsListed.has(bot)) return readThreads(bot);
    const pending = firstLists.get(bot);
    if (pending) return pending;
    const first = readThreads(bot).finally(() => firstLists.delete(bot));
    firstLists.set(bot, first);
    return first;
  };
  const loadProjects = async (bot: string): Promise<void> => {
    try {
      const data = await threadReq("projects.list", { bot });
      dispatch({ type: "projects", bot, data });
    } catch {
      // Older bridges / gateways without `projects.*` degrade quietly to folder grouping.
      if (!state.projects[bot]) {
        dispatch({ type: "projects", bot, data: { supported: false, projects: [], session_projects: {} } });
      }
    }
  };
  // An older list arriving late cannot reinstate a missing row or hide a restored one.
  const acceptedList = new Map<string, number>();
  let listSeq = 0;
  const readThreads = async (bot: string) => {
    const seq = ++listSeq;
    threadsInFlight.set(bot, (threadsInFlight.get(bot) ?? 0) + 1);
    void loadProjects(bot);
    try {
      const revision = archiveRevision.get(bot);
      let reply: Awaited<ReturnType<typeof listThreads>>;
      try {
        reply = await listThreads(bot);
      } catch (e) {
        // an offline bot stays quiet: it is read again when it comes online (bot.status)
        if (state.bots.find((b) => b.name === bot)?.status !== "offline") dispatch({ type: "threads.failed", bot, failed: true });
        throw e;
      }
      const { connection, result: r } = reply;
      if (connection !== state.connectionId || revision !== archiveRevision.get(bot) || seq < (acceptedList.get(bot) ?? 0)) return;
      acceptedList.set(bot, seq);
      const liveThreads = new Set(r.threads.map((row) => threadKey(bot, row.thread)));
      for (const { thread } of state.threads[bot] ?? []) {
        const key = threadKey(bot, thread);
        const chat = state.chats[key];
        if (liveThreads.has(key) || goneThreads.has(key)) continue;
        const open = threadOpens.get(key);
        const pending = resetReads.get(key);
        if (pending?.bot === bot && pending.restore && pending.restore !== "manual") pending.restore.archive = { thread, afterList: listSeq };
        if (!chat?.loaded) {
          // The omission can precede both the gap and the refusal.
          if (open?.bot === bot && !pending) open.archive = { thread, afterList: listSeq };
          continue;
        }
        if (chat.threadOwner !== bot) continue;
        unlistedThreads.add(key);
        // The omission may also cross an automatic resync already reading history.
        // Let the list dispatch retire it, just like a second omission during recovery.
        if (open?.bot === bot && !open.explicit && chat.openedOn === undefined && !resetReads.has(key))
          resetReads.set(key, { bot, thread, connection });
      }
      for (const row of r.threads) {
        const key = threadKey(bot, row.thread);
        const restore = resetReads.get(key)?.restore;
        const archive = restore && restore !== "manual" ? restore.archive : threadOpens.get(key)?.archive;
        if (archive?.thread === row.thread && seq > archive.afterList) archive.restored = true;
        if (!archiving.has(key)) goneThreads.delete(key);
      }
      const selected = state.selectedBot === bot && state.ui.view === "chat" && state.ui.thread && cachedThread(bot, state.ui.thread)
        ? state.ui.thread : null;
      threadsListed.add(bot);
      dispatch({ type: "threads.failed", bot, failed: false });
      dispatch({ type: "threads", bot, threads: r.threads });
      for (const row of r.threads) threadRoute(bot, row.thread);
      // Drop any saved held-queue entries for threads of this bot that were archived/deleted during reload.
      const known = botNames(state);
      let prunedThreads = false;
      for (const key of [...pendingRestoredQueues.keys()]) {
        if (!key.startsWith("fold:")) continue;
        const target = chatTarget(key, known);
        if (target.bot === bot && target.session && !liveThreads.has(key)) {
          pendingRestoredQueues.delete(key);
          prunedThreads = true;
        }
      }
      if (prunedThreads) persistHeldQueues();
      // a thread Hermes is running or that waits on the person, not read in this run (omher started again while
      // Hermes ran on): read it now, as peekAsks asks a bot outside the list, so its row runs and its asks reach
      // Needs you without a click. One open per thread at a time, PEEK_THREADS at once; the ones already read are
      // re-read elsewhere.
      const busy = r.threads.filter(
        (row) =>
          (row.running || row.needs || (row.bg_waiting ?? 0) > 0 || pendingRestoredQueues.has(threadKey(bot, row.thread))) &&
          !state.chats[threadKey(bot, row.thread)]?.loaded,
      );
      let next = 0;
      const peek = async () => {
        while (next < busy.length) {
          const row = busy[next++];
          if (!state.chats[threadKey(bot, row.thread)]?.loaded) await openOnce(bot, row.thread);
        }
      };
      void Promise.all(Array.from({ length: Math.min(PEEK_THREADS, busy.length) }, peek));
      // A cached selection may have changed while the list was pending. Open only the one
      // still on screen. A busy thread shares the open above; a removed one returns to main.
      if (selected && !state.chats[threadKey(bot, selected)]?.loaded) {
        if (liveThreads.has(threadKey(bot, selected))) await openOnce(bot, selected);
        else openThreadLost(bot, selected);
      }
    } catch {
      /* an offline bot, or a bridge without threads: the rows held stay (none when there were none) */
    } finally {
      const left = (threadsInFlight.get(bot) ?? 1) - 1;
      if (left <= 0) threadsInFlight.delete(bot);
      else threadsInFlight.set(bot, left);
    }
  };
  /** Drop answers after openOnce gave up or the gateway changed, including reads after discard. */
  const loadThread = async (bot: string, thread: string, active: () => boolean = () => true) => {
    const key = threadRoute(bot, thread);
    if (goneThreads.has(key)) return;
    const epoch = chatEpochs.get(bot);
    const since = now();
    const previous = state.chats[key];
    const current = () => active() && chatEpochs.get(bot) === epoch && !goneThreads.has(key) &&
      state.chats[key]?.resetSeq === previous?.resetSeq;
    try {
      const res = await threadReq("thread.open", { bot, thread });
      if (!current()) return;
      // Settings and Kanban can cover a selected thread while its retry completes.
      // Preserve that read for the return; approvalMode still requires a visible composer.
      const previewOnly = !!resetReads.get(key)?.restore && (state.selectedBot !== bot || state.ui.thread !== thread);
      dispatch({ type: "chat.opened", bot: key, res: { ...res, session_id: res.thread }, now: now(), since,
        thread: true, threadOwner: bot, approvalSeq: previous?.approvalSeq ?? 0, previewOnly });
      reconcileCrossedEnd(bot, thread, previous, res);
      if (!previewOnly) restoreHeldQueue(key);
      // the folder the open thread runs in (a restored row may have listed none): the terminal's next tab starts there
      const row = (state.threads[bot] ?? []).find((r) => r.thread === thread);
      if (row && res.cwd && res.cwd !== row.cwd) dispatch({ type: "thread.upsert", bot, row: { ...row, cwd: res.cwd } });
    } catch (e) {
      if (current() && previous?.approvalSeq === state.chats[key]?.approvalSeq && !recoverFirstGap(e, bot, thread))
        dispatch({ type: "chat.failed", bot: key, message: errText(e) });
    }
  };
  /** The thread a `session`-tagged event belongs to, when it is one of the bot's threads. */
  const threadOf = (ev: BridgeEvent) => (ev.session ? (state.threads[ev.bot] ?? []).find((r) => r.thread === ev.session) : undefined);
  let threadSeq = 0;
  // One thread.create, its row and chat opened; null (and a line where the person acted) when it is refused. A
  // `title` (a task's) names the thread until Hermes gives it one.
  // `pending`: the row and its chat show at the press, marked starting (send held), while thread.create is out (a bot
  // whose gateway is not running yet takes ~10 s to answer); the reply swaps the real row into its place.
  const createThread = async (bot: string, title?: string, pending = false, cwd?: string, projectId?: string): Promise<string | null> => {
    const intent = ++navigation;
    const key = `t${Date.now().toString(36)}${(threadSeq += 1)}`;
    const temp = `pending-${key}`;
    const from = { bot: state.selectedBot, view: state.ui.view, thread: state.ui.thread };
    // what the person typed on the pending chat goes on in `to`, after anything already typed there
    const moveTyped = (to: string) => {
      const typed = getDraft(threadKey(bot, temp));
      if (!typed) return;
      setDraft(to, [getDraft(to), typed].filter(Boolean).join("\n"));
      setDraft(threadKey(bot, temp), "");
    };
    if (pending) {
      const at = now() / 1000;
      const row: ThreadRow = { thread: temp, title: title ?? "", cwd: cwd ?? "", started_at: at, running: false, needs: false, message_count: 0, pending: true, last: at };
      dispatch({ type: "thread.upsert", bot, row });
      dispatch({ type: "chat.opened", bot: threadRoute(bot, temp), threadOwner: bot, res: { session_id: temp, messages: [], running: false, model: "", provider: "", reasoning: "" }, now: now() });
      dispatch({ type: "ui.thread", bot, thread: temp });
    }
    try {
      const reqParams = {
        bot,
        key,
        ...(title === undefined ? {} : { title }),
        ...(cwd ? { cwd } : {}),
      };
      const r = projectId === undefined
        ? await threadReq("thread.create", reqParams)
        : await threadReq("thread.project", { bot, key, project_id: projectId, ...(title === undefined ? {} : { title }) });
      const { model, provider, reasoning, reasoning_wire, reasoning_levels, ...row } = r;
      const real = { ...row, cwd: row.cwd || cwd || "", ...(title === undefined ? {} : { title: row.title || title }), last: now() / 1000 };
      if (pending) {
        moveTyped(threadKey(bot, row.thread)); // before the swap: the chat's box starts with its draft
        dispatch({ type: "thread.swap", bot, from: temp, row: real });
      } else dispatch({ type: "thread.upsert", bot, row: real });
      if (cwd || projectId !== undefined) void loadProjects(bot);
      const ck = threadRoute(bot, row.thread);
      dispatch({ type: "chat.opened", bot: ck, threadOwner: bot, res: { session_id: row.thread, messages: [], running: false, model, provider, reasoning, reasoning_wire, reasoning_levels }, now: now() });
      if (intent === navigation) dispatch({ type: "ui.thread", bot, thread: row.thread });
      return row.thread;
    } catch (e) {
      fail(e);
      // where the press came from: the main chat, or a thread that is still there. Not one that is itself still
      // starting: its chat goes when the real row takes its place, and the line would go with it
      const was = from.bot === bot && from.view === "chat" ? from.thread : null;
      const wasRow = (state.threads[bot] ?? []).find((r) => r.thread === was);
      const back = was && !wasRow?.pending && (wasRow || state.chats[threadKey(bot, was)]) ? was : null;
      const lands = back ? threadKey(bot, back) : bot;
      if (pending) {
        // back there, under whatever page is open by now, with what was typed; then the pending row goes
        moveTyped(lands);
        if (state.selectedBot === bot && state.ui.thread === temp) dispatch({ type: "ui.thread", bot, thread: back, uninvited: true });
        dispatch({ type: "thread.gone", bot, thread: temp });
      }
      threadNote(bot, tr("thread.newFailed", { error: errText(e) }), intent === navigation, lands);
      return null;
    }
  };
  // a route card's Send there in flight, per card (`<bot>:<card id>`): a second press while it opens or sends does nothing
  const routing = new Set<string>();
  // a thread create out per bot (see newThread)
  const newThreads = new Map<string, Promise<string | null>>();
  // A thread action that failed says so where the person acted: the open chat of that bot (its main chat or the open
  // thread); from anywhere else the bot's chat opens with the line, since the sidebar + gives no room for one.
  /** The open thread is gone and the person did not do it: the main chat takes its place without the focus, says why, and
   *  has what they typed. */
  const openThreadLost = (bot: string, thread: string) => {
    const typed = getDraft(threadKey(bot, thread));
    if (typed) setDraft(bot, [getDraft(bot), typed].filter(Boolean).join("\n"));
    dispatch({ type: "ui.thread", bot, thread: null, uninvited: true });
    threadNote(bot, tr("thread.goneElsewhere"));
  };

  // `mayNavigate` is false once the person went elsewhere: the line then waits in the chat `lands`, which is
  // marked unread unless it is on screen.
  const threadNote = (bot: string, text: string, mayNavigate = true, lands = bot) => {
    const here = state.selectedBot === bot && state.ui.view === "chat";
    const key = !mayNavigate ? lands : here && state.ui.thread ? threadKey(bot, state.ui.thread) : bot;
    const note = () => dispatch({ type: "system.note", bot: key, text, now: now(), unread: !mayNavigate });
    if (here || !mayNavigate) note();
    else void selectBot(bot).then(note, note); // the chat's own read must not wipe the line
  };

  // Capture the intended bot before any asynchronous work. Only a composer send consumes its reply chip.
  const sendMain = async (bot: string | null, text: string, opts?: Parameters<Actions["send"]>[1], fromComposer = false) => {
    const t = text.trim();
    if (!bot || !t) return;
    const { queue: forceQueue, ...voiceFields } = opts ?? {};
    const voice = Object.keys(voiceFields).length ? (voiceFields as VoiceSendOptions) : undefined;
    const id = `local-${++localSeq}`;
    const chip = fromComposer ? state.replyTo[bot] : null;
    const reply = chip ? { source: chip.source, label: chip.place } : undefined;
    const wire = toWire(t, skillNames.get(bot) ?? []);
    // /usage, /status and /model during a turn: at once, nothing queued (runNow) unless explicitly queued
    if (!forceQueue && !chip && !voice && runNow(bot, bot, t)) return;
    // a turn runs: omher holds it (steer queue) and sends it when the turn ends
    if (!voice && holdIfBusy(bot, id, { text: t, wire, ...(chip ? { reply_to: chip.session_id } : {}) }, { type: "local.user", bot, id, text: t, now: now(), reply, sent: wire, skills: tokenNames(t, bot) }, !!forceQueue)) {
      if (chip) dispatch({ type: "reply.set", bot, chip: null });
      return;
    }
    held.set(id, { bot, text: t, wire, ...(chip ? { reply_to: chip.session_id } : {}) });
    dispatch({ type: "local.user", bot, id, text: t, now: now(), reply, sent: wire, skills: tokenNames(t, bot) });
    if (chip) dispatch({ type: "reply.set", bot, chip: null });
    try {
      const pick = modelWrites.get(bot)?.tail;
      if (pick) await pick;
      const r = await sendChat({
        bot,
        text: wire,
        ...(chip ? { reply_to: chip.session_id } : {}),
        ...(state.ui.threadModeOff.includes(bot) ? { auto_thread: false } : {}),
        ...(voice ?? {}),
      });
      dispatch({ type: "send.ok", bot, id, now: now(), paused: r?.paused, inputId: r?.input_id, admissionKey: r?.admission_key });
      if (r?.reset || r?.rewound) held.delete(id);
    } catch (e) {
      dispatch(sendFailed(bot, id, e));
    }
  };

  const actions: Actions = {
    async init() {
      if (started) return;
      started = true;
      if (heldQueueStore) {
        if (!modeIsKnown()) await modeKnown();
        queueEndpoint = heldQueueKey();
        const saved = queueEndpoint ? heldQueueStore.read() : {};
        for (const [key, items] of Object.entries(saved)) pendingRestoredQueues.set(key, items);
        if (pendingRestoredQueues.size) lastSavedHeldJson = JSON.stringify(saved);
      }
      let opened = false;
      // a sleep of the machine: the wall clock jumped ahead of the monotonic one between two checks
      if (typeof performance !== "undefined") {
        let wall = Date.now();
        let mono = performance.now();
        wakeTimer = setInterval(() => {
          const [w, m] = [Date.now(), performance.now()];
          if (sleptFor(w - wall, m - mono)) dispatch({ type: "woke", now: now() });
          [wall, mono] = [w, m];
        }, 15_000);
      }
      bridge.onOwnerScope?.((attestation) => {
        dispatch({ type: "owner.scope", scope: attestation.scope, settled: attestation.settled });
      });
      bridge.onStatus((status) => {
        if (status !== "open") {
          modelWrites.clear();
          elsewhereReads.clear();
          rereadPending.clear();
          threadResyncPending.clear();
          herResyncPending.clear();
          // A disconnect can beat the archive refusal. Leave a manual retry,
          // not an automatic re-read of that id on the replacement bridge.
          for (const [key, open] of threadOpens) {
            if (open.archive) resetReads.set(key, { bot: open.bot, thread: open.archive.thread, connection: state.connectionId, restore: "manual" });
          }
          for (const [key, pending] of resetReads) {
            if (!pending.restore) continue;
            pending.restore = "manual";
            if (!state.chats[key]?.loaded) dispatch({ type: "chat.failed", bot: key, message: READ_LOST });
          }
          // A first thread.open need not have a main chat or even a thread chat in state yet.
          const openingBots = [...threadOpens.values()].map(open => open.bot);
          for (const bot of new Set([...reading.keys(), ...peeking.keys(), ...Object.keys(state.chats), ...openingBots])) {
            if (!bot.startsWith("fold:")) invalidateChat(bot, true);
          }
        }
        const att = status === "open" ? bridge.ownerScope?.() : undefined;
        dispatch({
          type: "conn",
          status,
          now: now(),
          ...(att ? { ownerScope: att.scope, ownerScopeSettled: att.settled } : {}),
        });
        if (status === "open") {
          // rule 121: before any chat is opened, so a prompt Hermes still waits on finds a page that can take it. A
          // bridge that does not know it goes on declining those prompts. A phone's may refuse: the way it came in can
          // be read by others.
          if (globalThis.isSecureContext)
            void bridge.request("secure.ready", {}).then(
              () => dispatch({ type: "secure.way", way: null }),
              (e: { code?: unknown } | null) =>
                dispatch({ type: "secure.way", way: e?.code === "way_cloudflare" ? "cloudflare" : e?.code === "way_unknown" ? "unknown" : null }),
            );
          else dispatch({ type: "secure.way", way: "insecure" });
          if (opened) void resync().then(() => opts.onSettled?.());
          opened = true;
        }
      });
      bridge.onAny((ev) => {
        let interrupted = false;
        if (!ev.session && (ev.event === "bot.restarted" || (ev.event === "bot.status" && ev.status === "offline"))) {
          elsewhereReads.delete(ev.bot);
          interrupted = invalidateChat(ev.bot, ev.event !== "bot.restarted" || !ev.ok);
        }
        const askedIn = ev.session ? folderKey(ev.bot, ev.session) : ev.bot;
        if (ev.event === "chat.resync" && ev.session) {
          const pending = resetReads.get(askedIn);
          // A failed first read has no confirmed scope to invalidate. Coalesce
          // repeated gaps into the same guarded read, even while it is in flight.
          if (pending?.restore) {
            if (pending.bot === ev.bot && pending.thread === ev.session && pending.restore !== "manual") {
              pending.restore.gap = true;
              void openOnce(ev.bot, ev.session);
            }
            return;
          }
        }
        if (ev.event === "chat.reset") {
          let resetRead = false;
          // Like the bridge, retire only this conversation, including any queued replay-gap read.
          // A sibling thread (or the pinned main chat) may still have a valid open in flight.
          if (ev.session) {
            const owner = state.chats[askedIn]?.threadOwner ?? threadOpens.get(askedIn)?.bot ?? resetReads.get(askedIn)?.bot;
            if (owner !== undefined && owner !== ev.bot) return;
            resetRead = threadOpens.get(askedIn)?.bot === ev.bot;
            if (resetRead) retireThreadOpen(askedIn);
          } else resetRead = retireMainOpen(ev.bot);
          if (resetRead && state.chats[askedIn]?.openedOn !== state.connectionId && !goneThreads.has(askedIn))
            resetReads.set(askedIn, { bot: ev.bot, thread: ev.session, connection: state.connectionId });
          modelWrites.delete(askedIn);
          forgetScroll(chatScrollKey(askedIn));
        }
        if (ev.event === "model.outcome") {
          // The gateway stream can beat the request's readback. Keep early decisions only for the
          // duration of this chat's writes, then match against the bridge-issued request id.
          const writes = modelWrites.get(ev.session ? threadKey(ev.bot, ev.session) : ev.bot);
          if (writes) (writes.early ??= new Map()).set(ev.request_id, ev);
        }
        const ending = ev.event === "turn.end" && ev.outcome === "done" && !ev.quiet
          ? state.chats[ev.session ? threadKey(ev.bot, ev.session) : ev.bot]?.turn : null;
        const carded = ev.event === "approval.request" && !!approvalOf(askedIn, ev.request_id);
        dispatch({ type: "event", ev, now: now() });
        // Invalidate the old approval scope before starting the read that can confirm the new one.
        if (ev.event === "chat.resync" && !state.chats[askedIn]?.loaded) {
          const open = ev.session ? threadOpens.get(askedIn) : reading.get(ev.bot);
          if (open && (!ev.session || threadOpens.get(askedIn)?.bot === ev.bot)) firstGaps.add(open.job);
        } else if (ev.event === "chat.resync" && canResync(state.chats[askedIn], ev.bot)) {
          if (!ev.session) {
            if (reading.has(ev.bot)) rereadPending.add(ev.bot);
            else void readChat(ev.bot).catch(() => {});
          } else if (state.herSession[ev.bot] === ev.session) {
            if (herOpens.has(ev.bot)) herResyncPending.add(ev.bot);
            else void actions.openHer(ev.bot).catch(() => {});
          } else if (!goneThreads.has(askedIn)) {
            const listed = state.threads[ev.bot]?.some((r) => r.thread === ev.session);
            if ((!listed || unlistedThreads.has(askedIn)) && state.chats[askedIn]?.threadOwner === ev.bot && !resetReads.has(askedIn))
              resetReads.set(askedIn, { bot: ev.bot, thread: ev.session, connection: state.connectionId });
            if (listed) {
              if (threadOpens.has(askedIn)) threadResyncPending.add(askedIn);
              else void openOnce(ev.bot, ev.session).catch(() => {});
            }
          }
        }
        if (ev.event === "prompt.expired") saveJobsOff(ev.request_id);
        if (ev.event === "approval.request") {
          const card = approvalOf(askedIn, ev.request_id);
          if (carded) saveJobsOff(ev.request_id, card?.resolved ? [] : card?.off);
          else for (const index of readJobsOff()[ev.request_id] ?? [])
            if (card?.jobs?.some((j) => j.index === index)) dispatch({ type: "approval.job", bot: askedIn, request_id: ev.request_id, index, on: false });
        }
        if (ending?.resumed) {
          const ended = state.chats[ev.session ? threadKey(ev.bot, ev.session) : ev.bot]?.lastTurn;
          if (ended?.id === ending.id) void refreshResumed(ev.bot, ev.session, ended);
        }
        if (ev.event === "steer.leftover") {
          const key = ev.session ? folderKey(ev.bot, ev.session) : ev.bot;
          let recovered = false;
          for (const row of state.chats[key]?.items ?? []) {
            if (row.kind === "user" && row.held && row.steerLeftover && !held.has(row.id)) {
              held.set(row.id, { bot: key, text: row.text, target: row.target, wire: row.sent ?? row.text });
              recovered = true;
            }
          }
          // This entry was recovered after dispatch. Save it without waiting for another event.
          if (recovered) persistHeldQueues();
        }
        // a thread's turn started: a message held for it while it was on its way (a split thread) is steered in now
        if (ev.event === "turn.start" && ev.session) steerNext(folderKey(ev.bot, ev.session));
        // a removed thread's late events (its turn's end) leave no blank chat behind
        if (ev.session && goneThreads.has(askedIn) && !archiving.has(askedIn)) dispatch({ type: "chat.forget", bot: askedIn });
        for (const l of [...bridgeListeners]) l(ev);
        opts.onEvent?.(ev.session ? { ...ev, bot: folderKey(ev.bot, ev.session) } : ev, state);
        for (const fn of [...eventFns]) fn(ev);
        if (ev.event === "elsewhere.update") void loadElsewhere(ev.bot, ev.bot.includes(":") ? undefined : ev.snapshot, true);
        if (ev.event === "turn.end" || ev.event === "chat.reset" || ev.event === "rewound")
          pruneHeld(ev.session ? folderKey(ev.bot, ev.session) : ev.bot);
        if (ev.event === "chat.reset" && ev.session) void loadThreads(ev.bot);
        // the chat's turn spoke: a message held behind it waits the full quiet time again
        if (quietFor.has(ev.session ? folderKey(ev.bot, ev.session) : ev.bot)) watchTurn(ev.session ? folderKey(ev.bot, ev.session) : ev.bot);
        // After a turn the person pointed at a thread, re-read the places so the bot's new reply shows there.
        if (ev.event === "turn.end" && lastUserReplied(state, ev.bot)) void loadElsewhere(ev.bot, undefined, true);
        if (ev.event === "routine.ran") void loadRoutines(ev.bot);
        if (ev.event === "message" && ev.watch && !ev.session && ev.bot === state.selectedBot) markWatchSeen(ev.bot);
        if (ev.event === "routine.ran" || ev.event === "routines.update" || ev.event === "routine.added" || ev.event === "brief.ready")
          void loadAutomations();
        if (ev.event === "bots.update") void reloadBots(ev.removed);
        if (ev.event === "platforms.update" && !phonePage()) void loadPlatforms();
        if (ev.event === "rooms.changed" && (!ev.room_ids || ev.room_ids.length === 0)) void actions.loadRooms(ev.bot, { quiet: true });
        const tev = threadEvent(ev);
        if (tev) {
          if (tev.event === "thread.removed") {
            // removed elsewhere (another window, the bot): its held rows go with it, as for the x here
            const key = threadKey(tev.bot, tev.thread);
            const open = state.ui.view === "chat" && state.selectedBot === tev.bot && state.ui.thread === tev.thread;
            if (open && !goneThreads.has(key)) openThreadLost(tev.bot, tev.thread); // not this window's own x
            noteArchive(tev.bot);
            goneThreads.add(key);
            if (threadOpens.get(key)?.bot === tev.bot) retireThreadOpen(key);
            for (const [id, p] of held) if (p.bot === key) held.delete(id);
            dispatch({ type: "thread.gone", bot: tev.bot, thread: tev.thread });
          } else if (tev.event === "thread.moved") {
            const known = (state.threads[tev.bot] ?? []).find((r) => r.thread === tev.thread);
            if (known) {
              dispatch({ type: "thread.upsert", bot: tev.bot, row: { ...known, cwd: tev.cwd ?? "" } });
            }
            void loadProjects(tev.bot);
          } else if (tev.event === "thread.split") {
            // the bot opened a thread from its answer: the row at once (the list re-read confirms it), a link line
            const known = (state.threads[tev.bot] ?? []).find((r) => r.thread === tev.thread);
            const row: ThreadRow = known
              ? { ...known, title: known.title || tev.title, cwd: tev.cwd || known.cwd, last: now() / 1000, split: true }
              : { thread: tev.thread, title: tev.title, cwd: tev.cwd ?? "", started_at: now() / 1000, running: false, needs: false, message_count: 0, last: now() / 1000, split: true };
            dispatch({ type: "thread.upsert", bot: tev.bot, row });
            // a bot on another computer sends no folder: only its own list says which project the thread went to
            if (tev.cwd || isRemote(tev.bot)) void loadProjects(tev.bot);
            const key = threadRoute(tev.bot, tev.thread);
            // its task already went to Hermes (the bridge says so only after that send): until that turn starts here,
            // what the person types in the thread is held and then steered into it, never sent ahead of the task
            const c = state.chats[key];
            if (!c?.turn && !c?.lastTurn && !c?.pendingTurn) {
              dispatch({ type: "thread.splitWait", bot: key, id: `${SPLIT_WAIT}${tev.thread}` });
              idleLater(key, `${SPLIT_WAIT}${tev.thread}`);
            }
            dispatch({ type: "thread.note", bot: tev.bot, message: tev.message, item: { kind: "threadLink", id: `split-${tev.thread}`, ts: now() / 1000, bot: tev.bot, thread: tev.thread, title: tev.title } });
          } else if (tev.event === "thread.split_failed") {
            // a block the bot wrote opened no thread (or its task never reached it): the main chat says so
            // past the turn's three threads (`limit`), or in a turn the person did not start (`unasked`): the block
            // opened nothing, and the line names it
            const key = tev.stage === "send" ? "thread.splitSendFailed" : tev.stage === "limit" ? "thread.splitLimit"
              : tev.stage === "unasked" ? "thread.splitUnasked" : "thread.splitFailed";
            dispatch({ type: "system.note", bot: tev.bot, text: tr(key, { title: tev.title, error: tev.error }), now: now() });
          } else if (tev.event === "thread.route") {
            askRoute(tev);
          }
          // a thread the bot opened itself (or another window made): the list re-reads
          else if (!(state.threads[tev.bot] ?? []).some((r) => r.thread === tev.thread)) void loadThreads(tev.bot);
        } else if (ev.event === "turn.start" || ev.event === "turn.end" || ev.event === "chat.bg" || ev.event === "message" || ev.event === "session.title") {
          const row = threadOf(ev);
          if (row) {
            const title = ev.event === "session.title" ? ev.title.trim() : row.title;
            const bg_waiting =
              ev.event === "turn.end" || ev.event === "chat.bg"
                ? Math.max(0, ev.bg_waiting ?? 0)
                : ev.event === "turn.start"
                  ? 0
                  : row.bg_waiting;
            dispatch({
              type: "thread.upsert",
              bot: ev.bot,
              row: {
                ...row,
                title,
                last: ev.event === "chat.bg" ? row.last : now() / 1000,
                running: ev.event === "turn.start" || (ev.event !== "turn.end" && row.running),
                bg_waiting,
              },
            });
          }
        }
        if (
          ev.event === "device.authorize" ||
          ev.event === "device.exec" ||
          ev.event === "device.cancel" ||
          ev.event === "device.release" ||
          ev.event === "device.expired"
        ) {
          void handleDeviceBridgeEvent(ev, (params) => bridge.request("device.respond", params));
          return;
        }
        // a bot that came online after cold boot / offline failure whose threads were never loaded yet: list them now
        if (ev.event === "bot.status" && !ev.session) {
          if (ev.status === "online") {
            void syncUserDeviceDeclaration((device, b) => bridge.request("device.declare", b ? { bot: b, device } : { device }), ev.bot);
          } else if (ev.status === "offline") {
            clearPendingDeviceAuthorizesForBot(ev.bot);
          }
        }
        if (
          ev.event === "bot.status" &&
          !ev.session &&
          ev.status === "online" &&
          !threadsListed.has(ev.bot) &&
          !threadsInFlight.has(ev.bot) &&
          (ev.bot === state.selectedBot || selectSidebarBots(state).some((b) => b.name === ev.bot))
        ) {
          void loadThreads(ev.bot);
        }
        // a restarted bot is attached again: its chat re-reads itself, as after a reconnect; a bot outside the list
        // is asked again, because the restart dropped the bridge's link to its Bot Chat
        if (ev.event === "bot.restarted" && ev.ok) {
          for (const [key, writes] of modelWrites) if (writes.bot === ev.bot) modelWrites.delete(key);
          modelsSeq[ev.bot] = (modelsSeq[ev.bot] ?? 0) + 1;
          delete modelsLoadedAt[ev.bot];
          // the first read of a Hermes that has just started can time out while it warms up: read once more
          if (interrupted || state.chats[ev.bot]?.loaded)
            void readChat(ev.bot)
              .catch((e) => (e?.code === "timeout" ? readChat(ev.bot) : undefined))
              .catch(() => {});
          else if (selectUnlisted(state).some((b) => b.name === ev.bot)) void peekAsks(ev.bot);
          if (state.selectedBot === ev.bot) void loadModels(ev.bot);
          // its threads that were read — or any listed/selected bot whose initial thread.list failed while offline —
          // are read again too (a turn lost in the restart shows there as well)
          if (
            state.threads[ev.bot] ||
            (!threadsInFlight.has(ev.bot) && (ev.bot === state.selectedBot || selectSidebarBots(state).some((b) => b.name === ev.bot)))
          )
            void rereadThreads(ev.bot);
          if (state.herSession[ev.bot] && state.chats[folderKey(ev.bot, state.herSession[ev.bot])]?.loaded) void actions.openHer(ev.bot);
        }
      });
      await bridge.connect();
      try {
        dispatch({ type: "hello", hello: await bridge.request("hello", {}) });
        const { bots } = await bridge.request("bots.list", {});
        if (opts.readingReady) await opts.readingReady;
        dispatch({ type: "bots", bots });
        // each bot's rows from the last listing, drawn now; its thread.list answer replaces them
        const cached = threadCache?.read(bots.map((b) => b.name)) ?? {};
        dispatch({ type: "threads.cached", threads: Object.fromEntries(Object.entries(cached).map(([b, rows]) => [b, rows.map(fromCache)])) });
        void syncUserDeviceDeclaration((device, b) => bridge.request("device.declare", b ? { bot: b, device } : { device }));
        // Drop any saved held-queue entries belonging to bots that no longer exist.
        const knownBots = bots.map((b) => b.name);
        let prunedQueues = false;
        for (const key of [...pendingRestoredQueues.keys()]) {
          const owner = key.startsWith("fold:") ? chatTarget(key, knownBots).bot : key;
          if (!knownBots.includes(owner)) {
            pendingRestoredQueues.delete(key);
            prunedQueues = true;
          }
        }
        if (prunedQueues) persistHeldQueues();
        // pick up where the person left off: the bot, panel and Plans view saved before a restart (a bot that
        // is gone takes them with it)
        const saved = opts.resume?.();
        const back = saved ? forBots(saved, bots.map((b) => b.name)) : null;
        ensureRoster(back?.bot ?? null);
        const listed = selectSidebarBots(state).map((b) => b.name);
        const first =
          state.selectedBot && bots.some((b) => b.name === state.selectedBot)
            ? state.selectedBot
            : opts.startAtHome
            ? undefined // a list is on the screen: no chat is open, so none is read
            : back?.bot && listed.includes(back.bot)
              ? back.bot
              : listed[0];
        void loadAutomations();
        // a phone's page (src/phone) shows neither, and its bridge socket may not ask for them
        if (!phonePage()) {
          void loadPlatforms();
          void actions.loadCloud({ quiet: true });
        }
        // the panel and view come back as the bot is selected, before its chat and lists load: put back only once
        // those reads ended, a click on the panel in the meantime (the places chip, ⌘.) was undone by it
        const threadJob = first && !threadsListed.has(first) && !threadsInFlight.has(first) ? loadThreads(first) : undefined;
        // the person already went somewhere while the bots were not known (Settings, a page, a bot, a session link):
        // the last bot and its panel come back behind that view, which stays. A bot the store picked by itself (a
        // bots.update or a reconnect answered before this) is not the person's choice.
        const own = !!first && autoPick?.bot === first && autoPick.nav === navigation;
        const picked = !!first && first === state.selectedBot && !own;
        // Home that closed over such a pick gives way to the last bot or session, not to the chat of another bot
        const closed = own && !!autoPick?.home && (back?.bot === first || !!back?.session);
        const moved = (state.ui.view !== (opts.startAtHome ? "home" : "chat") && !closed) || picked;
        const loading = first ? selectBot(first, moved, true, threadJob) : Promise.resolve();
        // Restore a cached selection now. Its first listing opens it if it is still selected.
        const thread = !moved && !state.ui.kanbanBoard && back?.bot && back.bot === first && back.view === "chat" ? back.thread : null;
        const has = () => !!thread && !!first && (state.threads[first] ?? []).some((r) => r.thread === thread);
        const cachedSelection = has();
        if (thread && first && cachedSelection) dispatch({ type: "ui.thread", bot: first, thread });
        if (back?.bot && back.bot === first) {
          const { panelOpen, panelTab, runsFull, runId } = back;
          // a snapshot from before `runLink`: the run was asked for in the conversation that comes back
          const on = { bot: first, thread: back.thread ?? null };
          const runLink = back.runLink !== undefined ? back.runLink : back.view === "session" ? null : { from: on, on };
          // a TERMINALS session comes back open (sessions/entry.ts)
          const session = SESSIONS_ENTRY && !moved ? back.session : null;
          dispatch({ type: "ui.restore", ui: { panelOpen, panelTab, runsFull, runId, runLink, session } });
        } else if (back?.session && SESSIONS_ENTRY && !moved) dispatch({ type: "ui.session", id: back.session });
        if (!cachedSelection && thread && first) pendingThreadRestore = { bot: first, thread, nav: navigation };
        // Saved store state (bots, roster, selected bot, cached threads, panel, session, pending held queues,
        // and any pending uncached thread) is back now: let resume saving and startup consumers proceed without
        // waiting on every bot's first gateway read.
        markResumed();
        const firstDone = Promise.allSettled([
          loading,
          (threadJob ?? Promise.resolve()).then(async () => {
            const want = pendingThreadRestore;
            if (!want) return;
            if (navigation !== want.nav) {
              pendingThreadRestore = null;
              return;
            }
            if (threadsListed.has(want.bot)) {
              if (has() && state.selectedBot === want.bot && state.ui.view === "chat" && !state.ui.thread)
                await actions.openThread(want.bot, want.thread);
              pendingThreadRestore = null;
            }
          }),
        ]);
        // Load the other listed chats too, so the sidebar can show previews and unread counts. A profile outside
        // the list is not opened as a chat (that would make its Bot Chat, and list it): it is only asked for the
        // prompts its existing Bot Chat holds, so an approval or question it is waiting on still reaches Needs you.
        const toOpen = new Set<string>(
          selectSidebarBots(state)
            .filter((b) => b.name !== first && online(b))
            .map((b) => b.name),
        );
        for (const b of state.bots) {
          if (b.name !== first && pendingRestoredQueues.has(b.name)) toOpen.add(b.name);
        }
        await Promise.allSettled([
          firstDone,
          ...[...toOpen].map(readChat),
          // every listed sidebar bot, not only `online` ones: at cold boot (bridge without --eager) bots.list
          // reports offline until attached on demand; thread.list attaches and loads threads, and if a bot is
          // genuinely offline it is caught silently and retried when the bot comes online
          ...selectSidebarBots(state).filter((b) => b.name !== first).map((b) => loadThreads(b.name)),
          // every bot outside the list, not only `online` ones: bots.list reads offline for any profile the bridge
          // has not attached yet, which is every one of these at start; chat.open attaches on demand, and one that
          // cannot start just fails and is skipped
          ...selectUnlisted(state).map((b) => peekAsks(b.name)),
        ]);
      } catch (e) {
        pendingThreadRestore = null;
        fail(e);
      }
      markResumed();
      opts.onSettled?.();
    },
    selectBot,
    setKanbanBoard: (show) => dispatch({ type: "ui.kanbanBoard", show }),
    async approvalMode(params, scope) {
      const { bot, session, thread, yolo, conversation } = params;
      const key = thread ? threadKey(bot, session) : bot;
      if (yolo === undefined ? conversation !== undefined :
          typeof yolo !== "boolean" || typeof conversation !== "string" || !conversation.trim()) {
        throw new Error(tr("chat.connecting"));
      }
      // The conversation can change inside confirmation, before React unmounts the old button.
      // Lead keeps its main composer mounted while selection follows the adjacent pane.
      const pinnedMain = !thread && leadFocus?.name === bot;
      const selected = state.selectedBot === bot && openChatKey(state) === key;
      if (!scope || approvalModeKey(state, key) !== scope || (!pinnedMain && !selected) || state.chats[key]?.sessionId !== session) {
        throw new Error(tr("chat.connecting"));
      }
      // Reads may wait for a wake probe. Never queue a confirmed write for later dispatch.
      return bridge.request("chat.approval_mode", params, params.yolo === undefined ? undefined : { immediate: true, timeoutMs: CHAT_READ_MS });
    },
    async persistent(params) {
      const { bot, session, action, text } = params;
      const chat = state.chats[bot];
      if (action !== "leave" && (chat?.sessionId !== session ||
          ((state.selectedBot !== bot || state.ui.thread) && !(action === "input" && leadFocus?.name === bot)))) {
        throw new Error(tr("chat.connecting"));
      }
      const track = action === "input" || action === "tick" || action === "resume";
      const request = { type: "persistent.submit", bot, session, id: ++persistentSeq } as const;
      if (track) dispatch({ ...request, phase: "begin" });
      let result;
      try {
        result = await bridge.request("chat.persistent", params);
      } finally {
        if (track) dispatch({ ...request, phase: "settle", key: result?.admission_key });
      }
      if (result?.handled && result.state) {
        dispatch({ type: "chat.persistent", bot, session, present: ["armed", "active", "waiting", "paused"].includes(result.state) });
      }
      if (action === "input" && text && result?.input_id && state.chats[bot]?.sessionId === session) {
        const id = `local-${++localSeq}`;
        dispatch({ type: "local.user", bot, id, text, now: now() });
        dispatch({ type: "send.ok", bot, id, now: now(), inputId: result.input_id, admissionKey: result.admission_key });
      }
      return result;
    },
    targetReply(bot, target) {
      dispatch({ type: "target.set", bot, target });
    },
    sendReply(bot, target, text, files) {
      const activeThread = state.selectedBot && state.ui.thread ? threadKey(state.selectedBot, state.ui.thread) : null;
      const active = state.selectedBot === bot || leadFocus?.name === bot || (activeThread === bot && threadKeys.has(bot));
      if (!active || state.chats[bot]?.target !== target || state.replyTo[bot]) throw new Error(tr("mr.invalid"));
      const id = `local-${++localSeq}`;
      held.set(id, { bot, text, wire: text, target, files });
      dispatch({ type: "local.user", bot, id, text, target, files: shownFiles(files), now: now(), held: true });
      if (state.chats[bot]?.target === target) dispatch({ type: "target.set", bot });
      flushQueues();
    },
    send: (text, opts, targetBot) => sendMain(botArg(targetBot), text, opts, true),
    setReplyTo(chip, bot) {
      const b = botArg(bot);
      if (b) dispatch({ type: "reply.set", bot: b, chip });
    },
    dropSuggestion(key) {
      dispatch({ type: "suggestion.drop", bot: key });
    },
    takeSuggestion(key, expected) {
      if (!expected || openChatKey(state) !== key || state.chats[key]?.suggestion !== expected) return false;
      dispatch({ type: "suggestion.drop", bot: key });
      return true;
    },
    refreshSuggestionProfile: (bot) => refreshSuggestionProfile(bot),
    saveSuggestionProfile,
    async sendWithFiles(text, files, targetBot) {
      const bot = botArg(targetBot);
      if (!bot) return;
      if (!files.length) return actions.send(text, undefined, bot);
      return sendFiles(bot, { bot }, text, files);
    },
    async threadSendWithFiles(bot, thread, text, files) {
      if (!files.length) {
        await actions.threadSend(bot, thread, text);
        return;
      }
      const key = threadRoute(bot, thread);
      const row = (state.threads[bot] ?? []).find((r) => r.thread === thread);
      // the row reads the first words at once, as a typed first message does; Hermes' own title replaces them
      if (row && !row.title && text.trim()) dispatch({ type: "thread.upsert", bot, row: { ...row, title: firstWords(text), last: now() / 1000 } });
      return sendFiles(key, { bot, session: thread }, text, files);
    },
    async queueSteer(id, which) {
      const bot = botArg(which);
      const p = bot ? heldRow(bot, id) : null;
      if (!bot || !p || state.chats[bot]?.steering) return;
      // no turn to steer (it ended), or a message Hermes cannot take as a steer (slash command, files, a Reply there
      // target): it goes out next as a normal message
      if (!state.chats[bot]?.turn || p.target || p.files?.length || p.reply_to || p.wire.trimStart().startsWith("/")) {
        dispatch({ type: "queue.front", bot, id });
        return;
      }
      dispatch({ type: "queue.steering", bot, id });
      let ok = false;
      let unknown = false;
      // a reply that never comes (lost on a socket that stayed up) must not keep it steering for good: past the
      // deadline it is unknown, as a timeout is (the person decides); a reply after that changes nothing
      let late = false;
      const deadline = setTimeout(() => {
        late = true;
        dispatch({ type: "queue.steered", bot, id, ok: false, now: now(), unknown: true });
      }, STEER_REPLY_MS);
      try {
        const target = chatTarget(bot, botNames(state));
        const status = (
          await bridge.request("chat.steer", {
            ...target,
            text: p.wire,
            ...(!target.session && state.ui.threadModeOff.includes(target.bot) ? { auto_thread: false } : {}),
          })
        ).status;
        ok = status === "queued";
        // Hermes could not say whether the agent saw it: the same as no answer, the person decides
        unknown = status === "uncertain";
        // Completion can beat this reply. Without an attached receipt proving consumption, queued is not Read.
        if (ok && !state.chats[bot]?.turn) { ok = false; unknown = true; }
      } catch (e) {
        // a clear refusal is sent normally after the turn; no answer at all (the bridge dropped, the bot went
        // offline, a timeout) may mean Hermes took it: never sent again on its own, the person decides
        unknown = !STEER_REFUSED.has((e as { code?: string } | null)?.code ?? "");
      }
      clearTimeout(deadline);
      if (late) return;
      dispatch({ type: "queue.steered", bot, id, ok, now: now(), ...(unknown ? { unknown } : {}) });
      // a message typed while this one was steering: steered next, in order
      if (ok) steerNext(bot);
    },
    queueDrop(id, which) {
      const bot = botArg(which);
      if (!bot || state.chats[bot]?.steering === id || !heldRow(bot, id)) return;
      held.delete(id);
      dispatch({ type: "queue.drop", bot, id });
      persistHeldQueues();
    },
    queueEdit(id, which) {
      const bot = botArg(which);
      const p = held.get(id);
      if (!bot || !p || p.bot !== bot || p.reply_to || (!p.target && p.files?.length) || state.chats[bot]?.steering === id) return;
      const failed = p.target && state.chats[bot]?.items.some(i => i.id === id && i.kind === "user" && i.error && !i.unsure);
      if (!heldRow(bot, id) && !failed) return;
      const typed = getDraft(bot);
      if (p.target && (state.chats[bot]?.target || state.replyTo[bot] || typed)) return;
      if (p.target) dispatch({ type: "target.set", bot, target: { ...p.target, request: crypto.randomUUID() } });
      held.delete(id);
      dispatch({ type: "queue.drop", bot, id });
      dispatch({ type: "ui.draft", bot, files: p.files, text: typed ? `${p.text}\n${typed}` : p.text });
      persistHeldQueues();
    },
    async interrupt(targetBot) {
      const bot = botArg(targetBot);
      if (!bot) return;
      try {
        await bridge.request("chat.interrupt", { bot });
      } catch (e) {
        fail(e);
        dispatch({ type: "system.note", bot, text: tr("chat.stopFailed", { error: errText(e) }), now: now() });
      }
    },
    async respondApproval(requestId, choice, bot) {
      const b = botArg(bot);
      if (!b) return;
      try {
        const it = approvalOf(b, requestId);
        const include = it?.jobs && choice !== "deny" ? keptJobs(it).map((j) => j.index) : undefined;
        if (include && !include.length) throw new Error(tr("card.jobsNone"));
        const route = chatRoute(b);
        if (route) await route.approve(requestId, choice, include);
        else if (isSessionChat(b)) throw new Error(tr("ask.sessionEnded"));
        else await bridge.request("approval.respond", { bot: b, request_id: requestId, choice, ...(include ? { include } : {}) });
        dispatch({ type: "approval.resolved", bot: b, request_id: requestId, choice, ...(include ? { include } : {}) });
        saveJobsOff(requestId);
      } catch (e) {
        fail(e);
      }
    },
    tickJob: (requestId, index, on, bot) => {
      dispatch({ type: "approval.job", bot, request_id: requestId, index, on });
      const card = approvalOf(bot, requestId);
      if (card && !card.resolved) saveJobsOff(requestId, card.off);
    },
    async respondClarify(requestId, answer, bot) {
      const b = botArg(bot);
      if (!b) return;
      // One send per ask, whichever place answers (the chat card or the Needs-you panel) and however often: a call
      // while one is out waits for that one. An ask that is no longer open (answered, withdrawn, its turn over)
      // sends nothing.
      const key = `${b}\u0000${requestId}`;
      const out = clarifyOut.get(key);
      if (out) return out;
      const items = state.chats[b]?.items ?? [];
      const it = items.find((i): i is ClarifyItem => i.kind === "clarify" && i.request_id === requestId);
      if (it?.answer !== undefined) return; // already answered (a click that landed after the answer went)
      if (!it || !askOpen(items, it)) {
        dispatch({ type: "error", message: tr("ask.noLongerOpen") });
        return;
      }
      const sent = sendClarify(b, requestId, answer).finally(() => {
        clarifyOut.delete(key);
        dispatch({ type: "clarify.sending", bot: b, request_id: requestId, on: false });
      });
      clarifyOut.set(key, sent);
      dispatch({ type: "clarify.sending", bot: b, request_id: requestId, on: true });
      return sent;
    },
    async respondSecure(requestId, answer, bot) {
      const b = botArg(bot);
      const it = b ? state.chats[b]?.items.find((i): i is SecureItem => i.kind === "secure" && i.request_id === requestId) : undefined;
      if (!b || !it || it.sending || it.waiting || !askOpen([], it)) return null;
      dispatch({ type: "secure.sending", bot: b, request_id: requestId, on: true });
      try {
        // immediate: a socket that is down refuses now instead of keeping the value until it is back
        const { status } = await bridge.request("secure.respond",
          { ...chatTarget(b, botNames(state)), request_id: requestId, kind: it.ask.kind, ...answer }, { immediate: true, timeoutMs: 15_000 });
        dispatch({ type: "secure.settled", bot: b, request_id: requestId, outcome: status });
        return null;
      } catch (e) {
        // only the code is read: whatever the error says is not shown
        const { code, sent } = (e ?? {}) as { code?: unknown; sent?: unknown };
        // the link dropped after it was written: it may have arrived, so the card says that is not known, never "not answered"
        if (code === "disconnected" && sent !== false) dispatch({ type: "secure.settled", bot: b, request_id: requestId, outcome: "unconfirmed" });
        else dispatch({ type: "secure.sending", bot: b, request_id: requestId, on: false });
        if (code === "not_sent" || sent === false) return "notSent";
        if (code === "bad_value" || code === "forbidden") return "refused";
        return code === "not_open" || code === "expired" ? "late" : "lost";
      }
    },
    async vault(op, params) {
      try {
        return await bridge.request(op, params, { immediate: true, timeoutMs: VAULT_WAIT_MS });
      } catch (e) {
        const { code, sent } = (e ?? {}) as { code?: unknown; sent?: unknown };
        // written, then no answer: it may have been done
        throw new VaultFail(sent === false ? "not_sent" : code === "disconnected" ? "unknown" : typeof code === "string" ? code : "unknown");
      }
    },
    async answerLate(requestId, bot) {
      const it = openAsk(bot, requestId);
      const text = it && ranOut(it, askOpen(state.chats[bot]?.items ?? [], it), now()) && !it.late && !bot.startsWith("agent:") ? lateMessage(it) : "";
      if (!text) return;
      dispatch({ type: "clarify.late", bot, request_id: requestId }); // before the send: a second press sends nothing
      const route = chatRoute(bot);
      await (route ? route.send(text) : sendMain(bot, text));
    },
    draftClarify(requestId, draft, bot) {
      const before = openAsk(bot, requestId)?.draft;
      dispatch({ type: "clarify.draft", bot, request_id: requestId, draft });
      savePicks(bot, requestId, before);
    },
    leaveClarify(requestId, key, bot) {
      const it = state.chats[bot]?.items.find((i): i is ClarifyItem => i.kind === "clarify" && i.request_id === requestId);
      if (it?.draft?.typing !== key) return;
      dispatch({ type: "clarify.draft", bot, request_id: requestId, draft: { ...it.draft, typing: undefined } });
      savePicks(bot, requestId, it.draft);
    },
    clarifyFieldGone(requestId, key, bot, gone) {
      const id = `${bot}\u0000${requestId}\u0000${key}`;
      const it = openAsk(bot, requestId);
      const again = goneTimers.has(id);
      clearTimeout(goneTimers.get(id));
      goneTimers.delete(id);
      if (it?.draft?.typing !== key) return;
      const isOpen = () => {
        const now = openAsk(bot, requestId);
        return !!now && state.conn === "open" && askOpen(state.chats[bot]?.items ?? [], now);
      };
      if (gone && isOpen())
        goneTimers.set(id, setTimeout(() => {
          goneTimers.delete(id);
          if (isOpen()) actions.leaveClarify(requestId, key, bot);
          else dispatch({ type: "clarify.unsaved", bot, request_id: requestId, key });
        }, SAVE_PICK_MS / 2));
      else if (gone || again) dispatch({ type: "clarify.unsaved", bot, request_id: requestId, key });
    },
    loadElsewhere,    loadRoutines,
    loadAutomations,
    loadAutomationsProof,
    loadPlatforms,
    loadModels,
    openAutomations: (job, bot, opts) => {
      dispatch({
        type: "ui.automations",
        job,
        bot,
        openProof: opts?.openProof,
        proofApprox: opts?.proofApprox,
        approxTs: opts?.approxTs,
      });
      void loadAutomations();
    },
    showHome: () => dispatch({ type: "ui.home" }),
    showWorkspace: () => dispatch({ type: "ui.workspace" }),
    openTasks: () => dispatch({ type: "ui.tasks" }),
    openSwarm: (run, ticket) => dispatch({ type: "ui.swarm", run, ticket }),
    swarm: (params) => params.action === "list" || params.action === "get"
      ? bridge.request("swarm.control", params)
      : bridge.request("swarm.control", params, { immediate: true, timeoutMs: 30_000 }),
    openThreads: () => dispatch({ type: "ui.threads" }),
    openSpace: (id) => dispatch({ type: "ui.space", id }),
    openRooms: (roomId, opts) => {
      dispatch({ type: "ui.rooms", roomId, create: opts?.create, fromKanban: opts?.fromKanban });
    },
    async loadRooms(bot, opts) {
      const locals = state.bots.filter((b) => !b.host);
      const host = (bot && locals.find((b) => b.name === bot)) || pickRoomHost(state.bots);
      if (!host) return;
      const seq = ++roomsSeq;
      try {
        const res = await bridge.request("rooms.list", { bot: host.name });
        if (seq !== roomsSeq) return;
        dispatch({
          type: "rooms.loaded",
          rooms: res.rooms,
          seatable: res.seatable,
          canEditMembers: res.can_edit_members,
        });
      } catch (e) {
        if (!opts?.quiet) throw e;
      }
    },
    tasksLinear: (bot) => bridge.request("tasks.linear", { bot }),
    async startTaskThread(bot, title, text) {
      const thread = await createThread(bot, title);
      if (thread) await actions.threadSend(bot, thread, text);
      return thread;
    },
    openPlugins: (bot) => dispatch({ type: "ui.plugins", bot: bot ?? state.ui.pluginsBot ?? state.selectedBot ?? state.bots[0]?.name ?? null }),
    openApps: (bot) => dispatch({ type: "ui.apps", bot: bot ?? state.ui.appsBot ?? state.selectedBot ?? state.bots[0]?.name ?? null }),
    async retryMessage(key, id) {
      const find = () => state.chats[key]?.items.find((i): i is MessageItem => i.kind === "user" && i.id === id);
      if (find()?.unsure) {
        // Hermes may have it: the chat is read first, and only a read that landed without it sends it again
        if (state.conn !== "open") return;
        const reads = chatReads.get(key);
        await readChat(key).catch(() => {});
        if (chatReads.get(key) === reads) return;
      }
      const row = find();
      if (!row || (!row.error && !row.steerUnknown) || (row.files?.length && !held.get(id)?.files?.length)) return;
      const p = held.get(id) ?? { bot: key, text: row.text, target: row.target, wire: row.sent ?? row.text };
      held.set(id, p);
      dispatch({ type: "send.retry", bot: key, id });
    },
    async sendTo(bot, text) {
      if (!text.trim()) return;
      if (state.selectedBot !== bot || state.ui.view !== "chat") await selectBot(bot);
      await sendMain(bot, text);
    },
    async automationDo(bot, job, action) {
      await bridge.request(`automations.${action}` as "automations.pause", { bot, job });
      await loadAutomations();
    },
    async addAutomation(p) {
      const r = await bridge.request("automations.add", p);
      await loadAutomations();
      return r;
    },
    pluginsList: async (bot) => (await bridge.request("plugins.list", { bot })).plugins,
    pluginsCatalog: (bot, query, category) =>
      bridge.request("plugins.catalog", { bot, ...(query ? { query } : {}), ...(category ? { category } : {}) }),
    pluginsInspect: (bot, catalogName) => bridge.request("plugins.inspect", { bot, catalog_name: catalogName }),
    pluginsInstall: (bot, catalogName, sha) => bridge.request("plugins.install", { bot, catalog_name: catalogName, inspected_sha: sha }),
    pluginsToggle: (bot, key, enable) => bridge.request("plugins.toggle", { bot, key, enable }),
    pluginsUpdate: (bot, name) => bridge.request("plugins.update", { bot, name }),
    async pluginsRemove(bot, name) {
      await bridge.request("plugins.remove", { bot, name });
    },
    appsList: (bot) => bridge.request("apps.list", { bot }),
    appsRun: (verb, bot, name) =>
      verb === "install"
        ? bridge.request("apps.install", { bot, name })
        : verb === "login"
          ? bridge.request("apps.login", { bot, name })
          : bridge.request("apps.remove", { bot, name }),
    mcpStatus: (bot) => bridge.request("mcp.status", { bot }),
    mcpTest: (bot, name, refresh) => bridge.request("mcp.test", { bot, name, ...(refresh !== undefined ? { refresh } : {}) }),
    mcpReload: (bot, confirm) => bridge.request("mcp.reload", { bot, ...(confirm !== undefined ? { confirm } : {}) }),
    async loadCloud(opts) {
      if (remoteOnly()) return null;
      const seq = ++cloudSeq;
      dispatch({ type: "cloud.loading", loading: true });
      try {
        const res = opts?.refresh
          ? await bridge.request("cloud.refresh", opts.accountId ? { account_id: opts.accountId } : {})
          : await bridge.request("cloud.machines", {});
        if (seq !== cloudSeq) return null;
        dispatch({ type: "cloud.loaded", cloud: res });
        return res;
      } catch (e) {
        if (seq === cloudSeq) dispatch({ type: "cloud.loading", loading: false });
        if (!opts?.quiet) throw e;
        return null;
      }
    },
    componentUpdate: (params) => bridge.request("updates.component", params),
    cloudStart: (agentId, accountId) =>
      bridge.request("cloud.start", accountId ? { agent_id: agentId, account_id: accountId } : { agent_id: agentId }),
    cloudConnect: (agentId, accountId) =>
      bridge.request("cloud.connect", accountId ? { agent_id: agentId, account_id: accountId } : { agent_id: agentId }),
    acpRegistry: (refresh) => bridge.request("acp.registry", refresh ? { refresh: true } : {}),
    acpIcon: (id) => bridge.request("acp.icon", { agent: id }),
    computerStatus: () => bridge.request("computer.status", {}),
    computerBot: (bot) => bridge.request("computer.bot", { bot }),
    computerToggle: (bot, on) => bridge.request("computer.toggle", { bot, on }),
    computerDriver: (verb) => (verb === "install" ? bridge.request("computer.install", {}) : bridge.request("computer.grant", {})),
    machinesList: () => bridge.request("machines.list", {}),
    machinesSet: (params) => bridge.request("machines.set", params),
    voiceInfo: (bot) => bridge.request("voice.info", { bot }),
    voiceTranscribe: (bot, data_base64, mime, opts) =>
      bridge.request("voice.transcribe", {
        bot,
        data_base64,
        mime,
        ...(opts?.prompt_hint ? { prompt_hint: opts.prompt_hint } : {}),
        ...(opts?.tidy ? { tidy: true } : {}),
      }),
    voiceSpeak: (bot, text, part) => bridge.request("voice.speak", { bot, text, part }),
    voiceLiveStatus: (bot) => bridge.request("voice.live_status", { bot }),
    voiceLiveSession: (bot, sdp, history, expected) =>
      bridge.request("voice.live_session", { bot, sdp, ...(history?.length ? { history } : {}), ...(expected && { expected }) }),
    voiceLease: (bot, kind, lease, active) => bridge.request("voice.lease", { bot, kind, lease, active }),
    voiceSetMode: (bot, mode, setting) => bridge.request("voice.set_mode", { bot, mode, setting }),
    voiceSttStart: (bot, sample_rate) => bridge.request("voice.stt.start", { bot, sample_rate }),
    voiceSttChunk: (bot, stream_id, data_base64) => bridge.request("voice.stt.chunk", { bot, stream_id, data_base64 }),
    voiceSttStop: (bot, stream_id) => bridge.request("voice.stt.stop", { bot, stream_id }),
    voiceSttCancel: (bot, stream_id) => bridge.request("voice.stt.cancel", { bot, stream_id }),
    voiceTtsStart: (bot) => bridge.request("voice.tts.start", { bot }),
    voiceTtsFeed: (bot, stream_id, text) => bridge.request("voice.tts.feed", { bot, stream_id, text }),
    voiceTtsFinish: (bot, stream_id) => bridge.request("voice.tts.finish", { bot, stream_id }),
    voiceTtsStop: (bot, stream_id) => bridge.request("voice.tts.stop", { bot, stream_id }),
    fallbackGet: (bot) => bridge.request("fallback.get", { bot }),
    fallbackSet: (bot, chain, base) => bridge.request("fallback.set", { bot, chain, base }),
    clarifyLimit: (bot) => bridge.request("clarify.limit", { bot }),
    clarifyLimitSet: (bot, seconds) => bridge.request("clarify.limit_set", { bot, seconds }),
    setLanguage(lang) {
      saveIfAvailable(LANG_KEY, () => lang);
      setLang(lang);
      dispatch({ type: "ui.lang", lang });
    },
    speed: (params) => bridge.request("chat.speed", params),
    async setModel(change, which) {
      const bot = which ?? state.selectedBot;
      if (!bot) return;
      const prevChat = state.chats[bot];
      const prevBot = state.bots.find((b) => b.name === bot);
      const prevOpts = state.models[bot];
      const current = {
        model: prevChat?.model || prevOpts?.current.model || prevBot?.model || "",
        provider: prevChat?.provider || prevOpts?.current.provider || prevBot?.provider || "",
        reasoning: prevChat?.reasoning || prevOpts?.current.reasoning || "",
        reasoning_wire: prevChat?.reasoning ? prevChat.reasoningWire : (prevOpts?.current.reasoning_wire ?? ""),
        reasoning_levels: prevOpts?.reasoning_levels,
      };
      return writeModel(
        bot, bot, current, change,
        () => bridge.request("chat.set_model", { bot, ...change }),
        (current) => dispatch({ type: "model.set", bot, current }),
      );
    },
    async threadSetModel(bot, thread, change) {
      const key = threadKey(bot, thread);
      const prevChat = state.chats[key];
      const current = {
        model: prevChat?.model || "",
        provider: prevChat?.provider || "",
        reasoning: prevChat?.reasoning || "",
        reasoning_wire: prevChat?.reasoningWire ?? "",
        reasoning_levels: prevChat?.reasoningLevels,
      };
      return writeModel(
        key, bot, current, change,
        () => bridge.request("chat.set_model", { bot, session: thread, ...change }),
        (current) => dispatch({ type: "thread.model", bot, thread, current }),
      );
    },
    botReady: (bot, provider) => bridge.request("bots.ready", provider ? { bot, provider } : { bot }),
    togglePanel: (open) => dispatch({ type: "ui.panel", open }),
    setPanelTab: (tab) => dispatch({ type: "ui.panelTab", tab }),
    openRun: (run, from) => dispatch({ type: "ui.run", run, from }),
    setPanelMax: (open, tab) => dispatch({ type: "ui.panelMax", open, tab }),
    async draftTo(bot, text) {
      // selectBot switches to the main chat synchronously. Fill it before waiting for its history.
      const opening = state.selectedBot !== bot || state.ui.view !== "chat" || state.ui.thread || state.ui.kanbanBoard ? selectBot(bot) : undefined;
      const raw = getDraft(bot);
      const typed = raw.trim();
      const next = !typed ? text : typed.includes(text.trim()) ? raw : `${typed}\n${text}`;
      dispatch({ type: "ui.draft", bot, text: next });
      await opening;
    },
    prefill(text) {
      if (state.selectedBot) void actions.draftTo(state.selectedBot, text);
    },
    setTheme(theme) {
      saveIfAvailable("omher.theme", () => theme);
      dispatch({ type: "ui.theme", theme });
    },
    setLook(look) {
      // before the listeners hear of it: one that draws a terminal in the same tick reads the new set
      if (look.palette) setPagePalette(look.palette);
      dispatch({ type: "ui.look", look });
      saveIfAvailable("omher.look", () => JSON.stringify(state.ui.look));
    },
    openSettings: (page) => dispatch({ type: "ui.settings", page }),
    closeSettings: () => dispatch({ type: "ui.closeSettings" }),
    pinBot(bot, on) {
      dispatch({ type: "ui.pin", bot, on });
      saveList("omher.pinned", state.ui.pinned);
    },
    setThreadMode(bot, on) {
      dispatch({ type: "ui.threadMode", bot, on });
      saveList("omher.threadModeOff", state.ui.threadModeOff);
    },
    listBot,
    moveBot(bot, to) {
      const order = selectSidebarBots(state).map((b) => b.name);
      const next = moveInSidebar(order, state.ui.pinned, state.ui.roster ?? [], bot, to);
      if (!next) return;
      dispatch({ type: "ui.order", ...next });
      saveList("omher.pinned", next.pinned);
      saveList(ROSTER_KEY, next.roster);
    },
    async jumpToAsk(bot, id) {
      dispatch({ type: "ui.focusAsk", bot, id });
      // a terminal agent's ask opens its TERMINALS row, the keyboard in its terminal (1/2/3/Enter answer it there)
      if (bot.startsWith(TERM_ASK)) return termAskOpen?.(bot.slice(TERM_ASK.length));
      // a blocked Kanban task opens its item page in Tasks › Items, where Unblock and the comment box are
      if (bot.startsWith(KANBAN_ASK)) return kanbanAskOpen?.(bot.slice(KANBAN_ASK.length), id);
      // a SESSIONS chat's ask opens that session; a bot's opens the bot's chat
      const route = isSessionChat(bot) ? chatRoute(bot) : undefined;
      if (route) route.open();
      else if (state.selectedBot !== bot || state.ui.view !== "chat" || state.ui.thread || state.ui.kanbanBoard) await selectBot(bot);
    },
    openSession: (id) => dispatch({ type: "ui.session", id }),
    // a folder of this computer is never sent to a bot on the server (rule 47), however the chat was asked for
    folderOpen: async (bot, cwd) => {
      if (remoteOnly()) throw new Error(tr("remote.noFolderChat"));
      return bridge.request("folder.open", { bot, cwd });
    },
    folderResume: async (bot, cwd, stored) => {
      if (remoteOnly()) throw new Error(tr("remote.noFolderChat"));
      return bridge.request("folder.resume", { bot, cwd, stored });
    },
    async folderClose(bot, session) {
      await bridge.request("folder.close", { bot, session });
    },
    folderSetModel: (bot, session, change) => bridge.request("chat.set_model", { bot, session, ...change }),
    async folderSend(bot, session, text) {
      const r = await sendChat({ bot, session, text });
      return { ...(r?.paused ? { paused: true } : {}) };
    },
    async folderInterrupt(bot, session) {
      await bridge.request("chat.interrupt", { bot, session });
    },
    async folderApprove(bot, session, requestId, choice, include) {
      await bridge.request("approval.respond", { bot, session, request_id: requestId, choice, ...(include ? { include } : {}) });
    },
    async folderClarify(bot, session, requestId, answer) {
      await bridge.request(
        "clarify.respond",
        typeof answer === "string" ? { bot, session, request_id: requestId, answer } : { bot, session, request_id: requestId, answers: answer },
      );
    },
    reloadBots,
    async renameBot(bot, name) {
      const r = await bridge.request("bots.rename", { bot, name });
      dispatch({ type: "bots", bots: state.bots.map((b) => (b.name === bot ? { ...b, display_name: r.display_name } : b)) });
      // the routes' labels carry the bot name (Needs you, notifications): rebuild them with the new one
      for (const row of state.threads[bot] ?? []) threadRoute(bot, row.thread);
    },
    async setAvatar(bot, data) {
      const r = await bridge.request("bots.set_avatar", data === null ? { bot, clear: true } : { bot, data });
      dispatch({ type: "bots", bots: state.bots.map((b) => (b.name === bot ? { ...b, avatar_rev: r.avatar_rev } : b)) });
    },
    botInfo: (bot) => bridge.request("bots.info", { bot }),
    botPage: (bot) => bridge.request("bots.page", { bot }),
    skills(bot, fresh) {
      if (fresh) skillLists.delete(bot);
      let list = skillLists.get(bot);
      if (!list) {
        list = bridge
          .request("skills.list", { bot })
          .then((r) => {
            skillNames.set(bot, r.skills.map((x) => x.name));
            return r.skills;
          })
          .catch(() => {
            skillLists.delete(bot); // an older bridge without the op, or a failed read: no picker, no toast
            return [];
          });
        skillLists.set(bot, list);
      }
      return list;
    },
    slashCommands(bot, fresh) {
      if (fresh) slashLists.delete(bot);
      let list = slashLists.get(bot);
      if (!list) {
        list = bridge
          .request("commands.list", { bot })
          .then((r) => r.commands)
          .catch(() => {
            slashLists.delete(bot); // an older bridge without the op, or a failed read: no menu, no toast
            return [];
          });
        slashLists.set(bot, list);
      }
      return list;
    },
    linkPlaces: (bot) =>
      bridge
        .request("links.places", { bot })
        .then((r) => r.places)
        .catch(() => ({ slack: {}, discord: {} })), // an older bridge without the op: chips keep their fallback
    avatarOf: (bot) => bridge.request("bots.avatar", { bot }),
    panelTerminal: (bot) => bridge.request("panel.terminal", { bot }),
    panelWorktrees: (bot) => bridge.request("panel.worktrees", { bot }),
    async panelDiff(bot, path, scope) {
      const diff = await bridge.request("panel.diff", scope ? { bot, path, scope } : { bot, path });
      // Older bridges ignore scope. Never bind Branch comments or ship controls to their default diff.
      if (scope === "branch" && diff.scope !== "branch") throw new Error(tr("pn.branchUnsupported"));
      return diff;
    },
    panelDiffExt: (params) => bridge.request("panel.diff_ext", params),
    panelGitLog: (params) => bridge.request("panel.git_log", params),
    panelSessionTerminal: (params) => bridge.request("panel.session_terminal", params),
    panelSessionWorktrees: (cwd) => bridge.request("panel.session_worktrees", { cwd }),
    panelSessionDiff: (cwd, path) => bridge.request("panel.session_diff", { cwd, path: path ?? cwd }),
    panelSessionDiffExt: (params) => bridge.request("panel.session_diff_ext", params),
    panelSessionGitLog: (params) => bridge.request("panel.session_git_log", params),
    panelPrView: (params) => bridge.request("panel.pr_view", params, { immediate: true, timeoutMs: 25_000 }),
    panelPrCheckLog: (params) => bridge.request("panel.pr_check_log", params, { immediate: true, timeoutMs: 40_000 }),
    panelPrThreads: (params) => bridge.request("panel.pr_threads", params, { immediate: true, timeoutMs: 40_000 }),
    filesTree: (params) => bridge.request("files.tree", params),
    filesSearch: (params) => bridge.request("files.search", params),
    filesRead: (params) => bridge.request("files.read", params),
    filesCodegraph: (params) => bridge.request("files.codegraph", params, { immediate: true, timeoutMs: 30_000 }),
    shipState: (bot, path) => bridge.request("panel.ship_state", { bot, path }),
    shipCommit: (bot, path, message, files) => bridge.request("panel.commit", files ? { bot, path, message, files } : { bot, path, message }),
    shipPush: (bot, path) => bridge.request("panel.push", { bot, path }),
    shipPr: (bot, path, title, body) => bridge.request("panel.open_pr", { bot, path, title, body: body ?? "" }),
    // a thread's bubbles name their chat key (`fold:<bot>:<thread>`): the file is the bot's, asked as the bot
    readMedia: (key, path, info) => {
      const bot = chatTarget(key, botNames(state)).bot;
      return bridge.request("media.read", info ? { bot, path, info } : { bot, path });
    },
    runsList: (bot) => bridge.request("runs.list", { bot }),
    genuiComponent: (bot, key) => bridge.request("genui.component", { bot, key }),
    kanbanBoard: () => bridge.request("bots.kanban_board", {}),
    runsGet: (bot, run) => bridge.request("runs.get", { bot, run }),
    runsSessionList: (link) => bridge.request("runs.session_list", { link }),
    runsSessionGet: (link, run) => bridge.request("runs.session_get", { link, run }),
    termQueueList: (sessionId) => bridge.request("term_queue.list", sessionId ? { session_id: sessionId } : {}, { immediate: true, timeoutMs: CHAT_READ_MS }),
    termQueueAdd: (sessionId, text, scheduledAt) => bridge.request(
      "term_queue.add",
      scheduledAt == null ? { session_id: sessionId, text } : { session_id: sessionId, text, scheduled_at: scheduledAt },
      { immediate: true, timeoutMs: CHAT_READ_MS },
    ),
    termQueueCancel: (id) => bridge.request("term_queue.cancel", { item_id: id }, { immediate: true, timeoutMs: CHAT_READ_MS }),
    systemTelemetry: (peer) => bridge.request("system.telemetry", peer ? { peer } : {}, { immediate: true, timeoutMs: 15_000 }),
    runsPrs: (bot, run) => bridge.request("runs.prs", { bot, run }),
    threadPrs: (bot, thread, fresh) => threadReq("thread.prs", { bot, thread, ...(fresh ? { fresh } : {}) }),
    runsCli: (params = {}) => bridge.request("runs.cli", params),
    cliTitle: (agent, session, cwd) => bridge.request("cli.title", { agent, session, ...(cwd ? { cwd } : {}) }),
    usage: (sources, _refresh) => bridge.request("usage.read", sources && Object.keys(sources).length > 0 ? { sources } : {}),
    gitStamps: (folders) => bridge.request("term.git_stamps", { folders }),
    gitStatus: (folder) => bridge.request("term.git_status", { folder }),
    accounts: () => bridge.request("accounts.list", {}),
    addAccount: (cli, label) => bridge.request("accounts.add", { cli, label }),
    async setActiveAccount(cli, id, auto) {
      await bridge.request("accounts.set_active", { cli, account: id, ...(auto ? { auto: true } : {}) });
    },
    async removeAccount(cli, id) {
      await bridge.request("accounts.remove", { cli, account: id });
    },
    async labelAccount(cli, id, label) {
      await bridge.request("accounts.label", { cli, account: id, label });
    },
    async discardAccount(cli, id) {
      await bridge.request("accounts.discard", { cli, account: id });
    },
    systemNote(text, bot) {
      const b = bot ?? state.selectedBot ?? state.bots[0]?.name;
      if (b) dispatch({ type: "system.note", bot: b, text, now: now() });
    },
    onBridgeEvent(fn) {
      eventFns.add(fn);
      return () => eventFns.delete(fn);
    },
    restartBot: (bot, interrupt) => bridge.request("bots.restart", interrupt ? { bot, interrupt: true } : { bot }),
    restartScope: (bot) => bridge.request("bots.restart_scope", { bot }),
    reloadPlugins: (bot, name) => bridge.request("plugins.reload", name ? { bot, name } : { bot }),
    loadThreads,
    loadProjects,
    async retryThreads(bot) {
      dispatch({ type: "threads.failed", bot, failed: false });
      await loadThreads(bot);
    },
    newThread(bot, opts) {
      // one press = one thread: a second press while the create is out reuses it (a fresh key would make a second thread)
      const dedupeKey = JSON.stringify([bot, opts?.cwd, opts?.projectId]);
      const out = newThreads.get(dedupeKey);
      if (out) return out;
      const made = createThread(bot, opts?.title, true, opts?.cwd, opts?.projectId).finally(() => newThreads.delete(dedupeKey));
      newThreads.set(dedupeKey, made);
      return made;
    },
    threadHandover: (params) => threadReq("thread.handover", params),
    async moveThread(bot, thread, cwd) {
      const res = await threadReq("thread.move", { bot, thread, cwd });
      const known = (state.threads[bot] ?? []).find((r) => r.thread === thread);
      if (known) {
        dispatch({ type: "thread.upsert", bot, row: { ...known, cwd: res.cwd } });
      }
      void loadProjects(bot);
    },
    async newThreadWith(bot, first) {
      const thread = await createThread(bot); // not the guarded + press: each submission carries its own first message
      if (thread && first.trim()) await actions.threadSend(bot, thread, first);
      return thread;
    },
    async openThread(bot, thread) {
      if (!thread) return selectBot(bot);
      const nav = navigation, connection = state.connectionId, page = state.ui.settingsPage;
      if (!tryDispatch({ type: "ui.thread", bot, thread }, () => {
        // A late yes must not reopen a removed thread or replace a newer selection.
        if (nav !== navigation || page !== state.ui.settingsPage || connection !== state.connectionId ||
            goneThreads.has(threadKey(bot, thread))) return;
        void actions.openThread(bot, thread);
      })) return;
      if (state.ui.roster && state.bots.some((b) => b.name === bot)) listBot(bot, true);
      if (cachedThread(bot, thread)) return loadThreads(bot);
      // A refused archive can leave a loaded question in a background thread without a confirmed conversation.
      const c = state.chats[threadKey(bot, thread)];
      if (!c?.loaded || c.openError || c.openedOn === undefined) await openOnce(bot, thread, "select");
    },
    async peekThread(bot, thread) {
      const key = threadKey(bot, thread);
      const done = (): ThreadPeekResult => {
        const c = state.chats[key];
        return c?.loaded && !c.openError ? { ok: true } : { ok: false, error: c?.openError || READ_LOST };
      };
      if (cachedThread(bot, thread)) {
        await loadThreads(bot);
        // Selection or the busy-thread pass may already have opened this preview.
        if (!threadKeys.has(key) || state.chats[key]?.loaded) return done();
      }
      const c = state.chats[key];
      if (!c?.loaded || c.openError) await openOnce(bot, thread, "preview");
      return done();
    },
    async threadSend(bot, thread, text, opts) {
      const key = threadRoute(bot, thread);
      const id = `local-${++localSeq}`;
      const t = text.trim();
      const { queue: forceQueue, ...voiceFields } = opts ?? {};
      const voice = Object.keys(voiceFields).length ? (voiceFields as VoiceSendOptions) : undefined;
      // a `$skill` token goes out as `/skill`, as in the main chat; the bubble keeps the text as typed
      const wire = toWire(t, skillNames.get(bot) ?? []);
      const skills = tokenNames(t, bot);
      // /usage and /status during the thread's turn: at once, nothing queued (runNow) unless explicitly queued
      if (!forceQueue && !voice && runNow(key, bot, t, thread)) return { status: "ran" };
      // typed while the thread's turn runs: the same steer queue as the main chat (held, sent in order)
      if (!voice && holdIfBusy(key, id, { text: t, wire }, { type: "local.user", bot: key, id, text: t, now: now(), sent: wire, skills }, !!forceQueue)) return { status: "queued" };
      dispatch({ type: "local.user", bot: key, id, text: t, now: now(), sent: wire, skills });
      const row = (state.threads[bot] ?? []).find((r) => r.thread === thread);
      // the row reads the first words at once; Hermes' own title replaces them when it lands (never for /new or /undo)
      if (row && !row.title && !/^\/(?:new|reset|clear|undo)(?:\s|$)/i.test(t))
        dispatch({ type: "thread.upsert", bot, row: { ...row, title: firstWords(text), last: now() / 1000 } });
      try {
        const pick = modelWrites.get(key)?.tail;
        if (pick) await pick;
        const r = await sendChat({ bot, session: thread, text: wire, ...(voice ?? {}) });
        dispatch({ type: "send.ok", bot: key, id, now: now(), paused: r?.paused, inputId: r?.input_id, admissionKey: r?.admission_key });
        return { status: "sent" };
      } catch (e) {
        const error = errText(e);
        dispatch(sendFailed(key, id, e));
        return { status: "failed", error };
      }
    },
    async openHer(bot) {
      const inflight = herOpens.get(bot);
      if (inflight) return inflight;
      const since = now();
      const job = (async (): Promise<string | null> => {
        try {
          const res = await bridge.request("her.open", { bot });
          const prev = state.herSession[bot];
          if (prev && prev !== res.session) setChatRoute(folderKey(bot, prev), null);
          const key = herRoute(bot, res.session);
          dispatch({ type: "her.session", bot, session: res.session });
          dispatch({ type: "chat.opened", bot: key, res: { ...res, session_id: res.session_id ?? res.session }, now: now(), since });
          return res.session;
        } catch (e) {
          const msg = errText(e);
          const prev = state.herSession[bot];
          if (prev) dispatch({ type: "chat.failed", bot: folderKey(bot, prev), message: msg });
          console.warn("oh-my-her: openHer failed:", e);
          return null;
        }
      })().finally(() => {
        if (herOpens.get(bot) === job) {
          herOpens.delete(bot);
          if (herResyncPending.delete(bot)) {
            const ses = state.herSession[bot];
            if (ses && state.chats[folderKey(bot, ses)]?.loaded) void actions.openHer(bot).catch(() => {});
          }
        }
      });
      herOpens.set(bot, job);
      return job;
    },
    async sendHer(bot, text) {
      const t = text.trim();
      if (!t) return false;
      const existing = state.herSession[bot];
      const existingChat = existing ? state.chats[folderKey(bot, existing)] : undefined;
      let session = existing && !existingChat?.stale && !existingChat?.openError ? existing : await actions.openHer(bot);
      if (!session) return false;
      let key = herRoute(bot, session);
      const id = `local-${++localSeq}`;
      if (holdIfBusy(key, id, { text: t, wire: t }, { type: "local.user", bot: key, id, text: t, now: now(), sent: t })) return true;
      dispatch({ type: "local.user", bot: key, id, text: t, now: now(), sent: t });
      try {
        const r = await sendChat({ bot, session, text: t });
        dispatch({ type: "send.ok", bot: key, id, now: now(), paused: r?.paused, inputId: r?.input_id, admissionKey: r?.admission_key });
        return true;
      } catch (e) {
        if ((e as { code?: string })?.code === "not_found") {
          const fresh = await actions.openHer(bot);
          if (fresh) {
            try {
              if (fresh !== session) {
                key = herRoute(bot, fresh);
                dispatch({ type: "local.user", bot: key, id, text: t, now: now(), sent: t });
              }
              const r = await sendChat({ bot, session: fresh, text: t });
              dispatch({ type: "send.ok", bot: key, id, now: now(), paused: r?.paused, inputId: r?.input_id, admissionKey: r?.admission_key });
              return true;
            } catch (retryErr) {
              dispatch(sendFailed(key, id, retryErr));
              return true;
            }
          }
        }
        dispatch(sendFailed(key, id, e));
        return true;
      }
    },
    async discardLost(bot, session) {
      await bridge.request("chat.discard", session ? { bot, session } : { bot });
      if (!session) await readChat(bot).catch(() => {});
      else if ((state.threads[bot] ?? []).some((r) => r.thread === session)) await loadThread(bot, session);
      else if (state.herSession[bot] === session) await actions.openHer(bot);
      else dispatch({ type: "chat.lost", bot: folderKey(bot, session), lost: [] });
    },
    async threadInterrupt(bot, thread) {
      const at = navigation;
      try {
        await bridge.request("chat.interrupt", { bot, session: thread });
      } catch (e) {
        fail(e);
        threadNote(bot, tr("thread.stopFailed", { error: errText(e) }), at === navigation, threadKey(bot, thread));
      }
    },
    async removeThread(bot, thread) {
      const key = threadKey(bot, thread);
      // The same row can be confirmed from the Space and the sidebar.
      if (goneThreads.has(key)) return;
      archiving.add(key);
      // An archive can end a turn. Drop held rows before that event can drain them, but keep live
      // questions until prompt.expired or thread.gone: a busy refusal does not answer them.
      goneThreads.add(key);
      retireThreadOpen(key);
      const chat = state.chats[key];
      const queue = chat?.queue ?? [];
      const texts = queue.map((id) => held.get(id)?.text).filter((t): t is string => !!t);
      for (const [id, p] of held) if (p.bot === key) held.delete(id);
      const keep = askingIn(state, key);
      if (keep) {
        // The bridge retires the approval conversation before it attempts the interrupt.
        dispatch({ type: "approval.invalidate", bot: key });
        for (const id of queue) dispatch({ type: "queue.drop", bot: key, id });
      } else dispatch({ type: "chat.forget", bot: key });
      try {
        const result = await threadReq("thread.remove", { bot, thread });
        if (result.thread !== thread || result.archived !== true) throw new Error(tr("thread.archiveUnconfirmed"));
      } catch (e) {
        // not removed: the thread reads again, and what it held is back in its box, unsent
        goneThreads.delete(key);
        // Even if the chat was forgotten, reopening the same id must not reuse its old key.
        if (!keep && chat) dispatch({ type: "approval.invalidate", bot: key, previousSeq: chat.approvalSeq });
        const typed = getDraft(key).trim();
        if (texts.length) dispatch({ type: "ui.draft", bot: key, text: [...texts, ...(typed ? [typed] : [])].join("\n") });
        if (state.selectedBot === bot && state.ui.thread === thread) void openOnce(bot, thread);
        throw e;
      } finally {
        archiving.delete(key);
      }
      noteArchive(bot);
      setChatRoute(key, null);
      dispatch({ type: "thread.gone", bot, thread });
    },
    async answerRoute(bot, id, choice) {
      const card = state.chats[bot]?.items.find((i): i is ThreadRouteItem => i.kind === "threadRoute" && i.id === id);
      if (!card || card.done) return;
      if (choice === "keep") return dispatch({ type: "thread.routed", bot, id, done: "kept" });
      const once = `${bot}:${id}`;
      if (routing.has(once)) return;
      routing.add(once);
      try {
        const key = threadRoute(bot, card.thread);
        // the bridge sends only to a thread connected in this run: one only listed in the sidebar (never opened since
        // omher started) is opened first, as a click on its row opens it (#3280). No open, no send.
        let c = state.chats[key];
        if (!c?.loaded || c.openError) {
          await openOnce(bot, card.thread);
          c = state.chats[key];
          if (!c?.loaded || c.openError) return dispatch({ type: "thread.routed", bot, id, openError: c?.openError || READ_LOST });
        }
        const local = `local-${++localSeq}`;
        const to = { bot, session: card.thread };
        const files = card.files ?? [];
        try {
          if (!files.length) {
            await bridge.request("chat.send", { ...to, text: card.text });
            dispatch({ type: "local.user", bot: key, id: local, text: card.text, now: now() });
          } else {
            // the message's files go with its words, attached again in that thread (a staged file is good for one chat
            // only); one that cannot go stops the send, so the thread never gets words about a picture it lacks
            if (remoteOnly()) throw new Error(tr("remote.noFiles"));
            const results: AttachResult[] = [];
            for (const f of files) {
              try {
                const { attach, data } = await sentAgain(bot, f);
                results.push(await bridge.request("chat.attach", { ...to, kind: attach, name: f.name, data_base64: data }));
              } catch (e) {
                throw new Error(tr("att.failed", { name: f.name, error: errText(e) }));
              }
            }
            const attachment_ids = results.map((r) => r.attachment_id).filter((aid): aid is string => !!aid);
            const sent = promptText(card.text, results);
            const busy = !!state.chats[key]?.turn;
            // queued: Hermes takes files behind a running turn, never as a steer
            const r = await bridge.request("chat.send", { ...to, text: sent, ...(attachment_ids.length ? { attachment_ids } : {}), queued: true });
            dispatch({ type: "local.user", bot: key, id: local, text: card.text, now: now(), files, sent, ...(busy ? { queued: true } : {}) });
            dispatch({ type: "send.ok", bot: key, id: local, now: now(), paused: r?.paused || busy, inputId: r?.input_id, admissionKey: r?.admission_key });
          }
        } catch (e) {
          return dispatch({ type: "thread.routed", bot, id, error: errText(e) });
        }
        dispatch({ type: "thread.routed", bot, id, done: "sent" });
        dispatch({ type: "thread.note", bot, message: id, item: { kind: "threadLink", id: `${id}-link`, ts: now() / 1000, bot, thread: card.thread, title: card.title } });
      } finally {
        routing.delete(once);
      }
    },
    chatBtw: (bot, text, session) => bridge.request("chat.btw", session ? { bot, text, session } : { bot, text }),
    chatBranch: (bot, opts) => bridge.request("chat.branch", { bot, ...(opts ?? {}) }),
    chatCompress: (bot, session) => bridge.request("chat.compress", session ? { bot, session } : { bot }),
    chatReset: (bot, session) => bridge.request("chat.reset", session ? { bot, session } : { bot }),
    sessionContext: (bot, session) => bridge.request("session.context", session ? { bot, session } : { bot }),
    rollbackList: (bot, session) => bridge.request("rollback.list", session ? { bot, session } : { bot }),
    rollbackDiff: (bot, hash, session) => bridge.request("rollback.diff", session ? { bot, hash, session } : { bot, hash }),
    rollbackRestore: async (bot, hash, opts) => {
      const thread = opts?.session;
      const key = thread ? threadKey(bot, thread) : bot;
      const before = state.chats[key]?.items ?? [];
      const res = await bridge.request("rollback.restore", { bot, hash, ...(opts ?? {}) });
      // read it again behind whatever is on screen by now; a read already out may still bring the old history
      if (res.success && res.history_removed > 0 && state.chats[key]?.loaded) {
        dispatch({ type: "chat.restored", bot: key, now: now(), before });
        if (thread) {
          if (threadOpens.has(key)) threadResyncPending.add(key);
          else void openOnce(bot, thread);
        } else if (reading.has(key)) rereadPending.add(key);
        else void readChat(key).catch(() => {});
      }
      return res;
    },
    subagentsList: (bot, session) => bridge.request("subagents.list", session ? { bot, session } : { bot }),
    subagentsTail: (bot, subagentId, session) =>
      bridge.request("subagents.tail", session ? { bot, subagent_id: subagentId, session } : { bot, subagent_id: subagentId }),
    subagentsSteer: (bot, subagentId, text, session) =>
      bridge.request("subagents.steer", session ? { bot, subagent_id: subagentId, text, session } : { bot, subagent_id: subagentId, text }),
    subagentsInterrupt: (bot, subagentId, session) =>
      bridge.request("subagents.interrupt", session ? { bot, subagent_id: subagentId, session } : { bot, subagent_id: subagentId }),
    subagentsRoster: (bot) => bridge.request("subagents.roster", { bot }),
    delegatedFast: (params) => bridge.request("omh.delegated_fast", params),
    delegationStatus: (bot) => bridge.request("delegation.status", { bot }),
    delegationPause: (bot, paused) => bridge.request("delegation.pause", { bot, paused }),
    declareDevice: (device, bot) => bridge.request("device.declare", bot ? { bot, device } : { device }),
    respondDevice: (params) => bridge.request("device.respond", params),
    inboxList: (bot, limit) => bridge.request("inbox.list", limit !== undefined ? { bot, limit } : { bot }),
    inboxRead: (bot, sessionId, read) => bridge.request("inbox.read", read !== undefined ? { bot, session_id: sessionId, read } : { bot, session_id: sessionId }),
    roomsList: (bot) => bridge.request("rooms.list", { bot }),
    roomsCreate: (bot, name, members) => bridge.request("rooms.create", { bot, name, members }),
    roomsState: (bot, roomId) => bridge.request("rooms.state", { bot, room_id: roomId }),
    roomsLog: (bot, roomId, sinceSeq, limit) =>
      bridge.request("rooms.log", {
        bot,
        room_id: roomId,
        ...(sinceSeq !== undefined ? { since_seq: sinceSeq } : {}),
        ...(limit !== undefined ? { limit } : {}),
      }),
    roomsSend: async (bot, roomId, text, opts) => {
      const settle = takeRoomDraft(roomId, text, opts?.onRestore);
      let accepted = false;
      try {
        const result = await bridge.request("rooms.send", {
          bot,
          room_id: roomId,
          text,
          ...(opts?.threadId ? { thread_id: opts.threadId } : {}),
          ...(opts?.attachments && opts.attachments.length > 0 ? { attachments: opts.attachments } : {}),
        });
        accepted = result.accepted;
        return result;
      } finally {
        settle(accepted);
      }
    },
    roomsStop: (bot, roomId) => bridge.request("rooms.stop", { bot, room_id: roomId }),
    roomsRename: (bot, roomId, name) => bridge.request("rooms.rename", { bot, room_id: roomId, name }),
    roomsDisband: async (bot, roomId) => {
      const result = await bridge.request("rooms.disband", { bot, room_id: roomId });
      if (result.disbanded) {
        forgetScroll(roomScrollKey(bot, roomId));
        setDraft(roomDraftKey(roomId), "");
      }
      return result;
    },
    roomsContext: (bot, roomId, patch) => bridge.request("rooms.context", { bot, room_id: roomId, ...patch }),
    roomsContinue: (bot, roomId, discussionEventId) =>
      bridge.request("rooms.continue", { bot, room_id: roomId, discussion_event_id: discussionEventId }),
    roomsUpdateMembers: (bot, roomId, expectedRevision, members) =>
      bridge.request("rooms.update_members", {
        bot,
        room_id: roomId,
        expected_revision: expectedRevision,
        members,
      }),
    roomsApprove: (bot, roomId, p) => bridge.request("rooms.approve", { bot, room_id: roomId, ...p }),
    roomsRetry: (bot, roomId, p) => bridge.request("rooms.retry", { bot, room_id: roomId, ...p }),
    roomsDiscard: (bot, roomId, p) => bridge.request("rooms.discard", { bot, room_id: roomId, ...p }),
    roomsAttachUpload: (bot, roomId, p) => bridge.request("rooms.attachUpload", { bot, room_id: roomId, ...p }),
    roomsAttachDownload: (bot, roomId, eventId, attachmentId) =>
      bridge.request("rooms.attachDownload", { bot, room_id: roomId, event_id: eventId, attachment_id: attachmentId }),
    displayStatus: (bot) => bridge.request("display.status", { bot }),
    displayThumbnail: (bot) => bridge.request("display.thumbnail", { bot }),
    pluginsAudit: (bot, name) => bridge.request("plugins.audit", { bot, name }),
    skillsDetail: (bot) => bridge.request("skills.detail", { bot }),
  };

  return {
    resumed,
    pendingHeld() {
      const out: Record<string, readonly SavedHeldItem[]> = {};
      for (const [key, items] of pendingRestoredQueues) {
        if (items.length && !threadGone(key)) out[key] = items;
      }
      return out;
    },
    pendingThread: () =>
      pendingThreadRestore &&
      navigation === pendingThreadRestore.nav &&
      state.selectedBot === pendingThreadRestore.bot &&
      state.ui.view === "chat" &&
      !state.ui.thread
        ? pendingThreadRestore.thread
        : null,
    getState: () => state,
    getSnapshot: () => (snapshot ??= { ...state, ...actions }),
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    subscribeView: views.subscribe,
    subscribeBots(fn) {
      botListeners.add(fn);
      return () => botListeners.delete(fn);
    },
    dispatch,
    actions,
    dispose() {
      views.dispose();
      botListeners.clear();
      if (wakeTimer !== null) clearInterval(wakeTimer);
      wakeTimer = null;
    },
  };
}

// ---- app singleton + hook -------------------------------------------------------------------

/** "Notify me" (Settings > General). On unless turned off; saved on this computer. */
export function notifyEnabled(): boolean {
  return enabledUnlessOff("omher.notify");
}

export function setNotifyEnabled(on: boolean): void {
  saveSwitch("omher.notify", on);
}

/** "Also notify on errors" (Settings > General): a turn that ends with an error raises a notification too. Off unless
 *  turned on: an error only marks its chat. */
export function notifyErrorsEnabled(): boolean {
  return readPreference("omher.notifyErrors", (raw) => raw === "on", () => false);
}

export function setNotifyErrorsEnabled(on: boolean): void {
  saveSwitch("omher.notifyErrors", on);
}

let singleton: Store | null = null;
export function getStore(): Store {
  return (singleton ??= createStore(new BridgeClient(), {
    readingReady: loadScroll(),
    onEvent(ev, state) {
      notifySessionEvent(ev, state);
    },
    onWatchMissed: notifyWatchMissed,
    onAction: (a, state) => soundOf(a, state, appSounds()),
    onSettled: () => appSounds().settle(),
    resume: () => {
      return readPreference(RESUME_KEY, parseResume, () => null);
    },
    hiddenBots: () => readList("omher.hidden"),
    threadCache: typeof localStorage !== "undefined" ? localThreadCache() : undefined,
    heldQueue: sessionHeldQueueStorage,
    startAtHome: phonePage(),
  }));
}

/** True while the person sees chat `key`: the window has focus and shows that session, or that bot's chat (with a
 *  thread open: that thread's, not the bot's main chat). */
function watchingChat(state: AppState, key: string): boolean {
  if (!windowWatched()) return false;
  if (state.ui.panelOpen && state.ui.panelTab === "her" && state.selectedBot) {
    const sid = state.herSession[state.selectedBot];
    if (sid && folderKey(state.selectedBot, sid) === key) return true;
  }
  if (state.ui.view === "session") return sessionChatShown(state) === key;
  return openChatKey(state) === key;
}

/** Sounds: your own send (any chat), and a bot's or SESSIONS chat's events. A chat's (re)load and a dropped
 *  connection tell the board which asks are replays. */
export function soundOf(a: Action, state: AppState, board: SoundBoard): void {
  if (a.type === "local.user" && !a.silent) board.offer("send");
  else if (a.type === "chat.opened") board.opened(a.bot);
  else if (a.type === "conn" && a.status !== "open") board.unsettle();
  else if (a.type === "event") {
    const ev = a.ev.session ? { ...a.ev, bot: folderKey(a.ev.bot, a.ev.session) } : a.ev;
    const s = soundFor(ev, {
      watching: (key) => watchingChat(state, key),
      open: (key, id) => selectAsks(state).some((x) => x.bot === key && x.item.request_id === id),
    });
    if (s?.sound === "pop" && quietLeadUpdate(state, ev.bot, false)) return;
    if (s) board.offer(s.sound, s.ask ? { chat: ev.bot, id: s.ask } : undefined);
  }
}

/** Rings with no words wait for the question that says what they want (notify.ts `createNoteGate`). */
const noteGate = createNoteGate();

// The mounted Space projection also covers folder-only threads without storing their paths.
// Supplied by the mounted desktop shell only: never pull layout or IPC into the phone bundle.
let leadFocus: { name: string; prefs: LeadConfig; muted: ReadonlySet<string> } | null = null;
export function setLeadFocus(focus: typeof leadFocus) { leadFocus = focus; }

function quietLeadUpdate(state: AppState, key: string, background: boolean): boolean {
  if (!leadFocus) return false;
  const { bot, session } = chatTarget(key, botNames(state));
  const { name, prefs, muted } = leadFocus;
  return muted.has(key) || !shouldNotify(prefs, name, bot, !!session || background, false);
}

/** A system notification for a chat event, unless the person is looking at that chat. SESSIONS chats
 *  (`fold:` / `agent:` keys) name themselves through their route and open their own view. A question with no text
 *  waits for a texted one (8 s); an error notifies only with "Also notify on errors". */
export function notifySessionEvent(ev: BridgeEvent, state: AppState): void {
  if (!notifyEnabled()) return;
  const watching = (bot: string) => watchingChat(state, bot);
  const note = noteFor(ev, { name: (key) => askFrom(state, key), watching, errors: notifyErrorsEnabled() });
  if (!note) return;
  if (ev.event === "message" && quietLeadUpdate(state, note.bot, !!ev.watch)) return;
  const asks = ev.event === "approval.request" || ev.event === "clarify.request" || ev.event === "secure.request";
  const empty = ev.event === "clarify.request" && !ev.question.trim();
  noteGate.offer(note.bot, empty ? "empty" : asks ? "ask" : "plain", () =>
    void showNote(note, () => {
      const route = chatRoute(note.bot);
      if (route) route.open();
      else void singleton?.actions.selectBot(note.bot);
    }, ev.event === "message" && !!ev.watch),
  );
}

/** One note for the automation answers `bot` got while omher was closed ("<bot>: N watch alerts"). */
export function notifyWatchMissed(bot: string, rows: Msg[], state: AppState): void {
  if (!notifyEnabled() || watchingChat(state, bot) || quietLeadUpdate(state, bot, true)) return;
  const who = state.bots.find((b) => b.name === bot)?.display_name ?? bot;
  const note = watchMissedNote(who, bot, rows);
  if (note) void showNote(note, () => void singleton?.actions.selectBot(bot), true);
}

/** A system notification for what session `id` did outside its chat (its program ended badly, it could not start, its
 *  terminal rang), unless the person is looking at that session. A clean exit only marks the row. A click opens the
 *  session. */
export function notifySessionNote(id: string, n: SessionNote, state: AppState): void {
  if (!notifyEnabled() || !sessionRings(n)) return;
  if (n.told && notifyErrorsEnabled()) return; // the failed turn's own notification said it
  if (windowWatched() && state.ui.view === "session" && state.ui.session === id) return;
  const fire = () => void showNote(sessionNote(id, n), () => singleton?.actions.openSession(id));
  // a session with a chat can follow its ring with the question itself; a bare terminal never says more than the ring
  const key = n.kind === "bell" ? (sessionKeyOf?.(id) ?? null) : null;
  if (key) noteGate.offer(key, "empty", fire);
  else fire();
}

/** Set by SESSIONS: the chat key shown for a session id (so its own notifications stay quiet). */
let sessionKeyOf: ((id: string | null) => string | null) | null = null;
export function setSessionKeyLookup(fn: (id: string | null) => string | null): void {
  sessionKeyOf = fn;
}

/** The whole view model plus actions, sharing a frame for rapid text appends. */
export function useStore(): AppState & Actions {
  const s = getStore();
  return useSyncExternalStore(s.subscribeView, s.getSnapshot, s.getSnapshot);
}

/** A close and reopen in the same render batch still invalidates readings from the old socket. */
export function useBridgeConnection(): number | null {
  const s = getStore();
  const current = () => {
    const state = s.getState();
    return state.conn === "open" ? state.connectionId : null;
  };
  return useSyncExternalStore(s.subscribe, current, current);
}

export interface BridgeAttestation {
  connection: number | null;
  ready: boolean;
  ownerScope: string | null;
}

const attestationCache = new WeakMap<AppState, BridgeAttestation>();

/** Current primary bridge socket's one-time upgrade owner-scope attestation. Never opens a
 *  second socket and never carries a previous connection's scope across a replacement socket. */
export function useBridgeAttestation(): BridgeAttestation {
  const s = getStore();
  const current = (): BridgeAttestation => {
    const state = s.getState();
    const hit = attestationCache.get(state);
    if (hit) return hit;
    const connection = state.conn === "open" ? state.connectionId : null;
    const ready = connection !== null && state.ownerScopeSettled;
    const ownerScope = ready ? state.ownerScope : null;
    const next: BridgeAttestation = { connection, ready, ownerScope };
    attestationCache.set(state, next);
    return next;
  };
  return useSyncExternalStore(s.subscribe, current, current);
}

/** Whether the bridge's socket is open (re-renders only when that changes). A view that reads from the bridge reads
 *  when this turns true: a phone's socket drops whenever its screen goes off, and comes back by itself. */
export function useBridgeOpen(): boolean {
  const s = getStore();
  const open = () => s.getSnapshot().conn === "open";
  return useSyncExternalStore(s.subscribe, open, open);
}

/** A request lost with the bridge's socket, or refused while it was down: no answer and no error to show, since the
 *  socket's next open reads again. */
export const lostWithSocket = (e: unknown): boolean => (e as { code?: string } | null)?.code === "disconnected";
