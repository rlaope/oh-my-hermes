// Pick up where the person left off after omher restarts (an update, a quit and reopen, a crash): one snapshot
// under `omher.resume` in this computer's storage, with a version and a time. It holds the selected bot or
// session, the right panel, the Plans full view, the composers' unsent text, and the SESSIONS list (agent,
// folder, account, view, the agent's own conversation id, whether it was running, and the last messages of its
// chat, which omher draws itself). These functions are pure; resumeBoot.ts reads, writes and applies them.
import type { ChatRef, RunLink } from "../lib/runs";
import type { PanelTabId } from "../state/store";
import { draftText, isRoomDraftKey, isSwarmDraftKey, validDraft, type SavedDraft } from "./drafts";
import { continues, isAgentId, isShell, type AgentId } from "../sessions/agents";
import { isLinkId } from "../sessions/termLink";
import { cleanShellId } from "../sessions/term/settings";
import { fgHasId, isFgCli, isUuid, type FgCli } from "../sessions/fgResume";
import { isOn, isRemoteAgent, RTERM, validRemoteCwd } from "../sessions/rterm";
import { parseMoved, type MovedConv } from "../sessions/convMove";

export const RESUME_KEY = "omher.resume";
export const RESUME_VERSION = 1;

const PANEL_TABS: readonly PanelTabId[] = ["details", "terminal", "schedule", "worktrees", "diff", "pr", "files", "runs", "needs", "her"];
/** Every session is kept, however many there are: a row left out of the snapshot would lose its history and
 *  files at the next boot. Only the newest this many keep their chat's last messages, which is what takes room. */
const MAX_CHATS = 20;
const MAX_MESSAGES = 40;
const MAX_TEXT = 4_000;
const MAX_DRAFT = 20_000;
const SESSION_ID = /^s\d{1,9}$/;

export interface SavedMsg {
  id: string;
  role: "user" | "assistant";
  text: string;
  ts: number;
}

export interface SavedSession {
  id: string;
  /** Its link id (`omher://terminal/<linkId>`); a session saved before links existed has none and gets one back. */
  linkId?: string;
  agent: AgentId;
  cwd: string;
  startedAt: number;
  view: "chat" | "terminal";
  /** A TERMINALS row shown as the chat of its conversation (SessionRec `termChat`). */
  termChat?: true;
  /** Opened as `terminal` (the agent's own terminal, no chat); none = as its agent opens. */
  open?: "chat" | "terminal";
  /** Its program ran (or was starting) when omher closed. */
  running: boolean;
  /** A New session chat that never started: it comes back as a draft and is never started by the restart. */
  draft?: boolean;
  /** Ended ones: how. */
  failed?: boolean;
  /** Its CLI could not continue its conversation: it also offers a new one (SessionRec `resumeFailed`). */
  resumeFailed?: boolean;
  /** Its conversation was used (SessionRec `used`). */
  used?: boolean;
  exitCode?: number | null;
  error?: string;
  /** The agent's own conversation id (Claude Code session, Codex thread). */
  agentSession?: string;
  /** The Settings › Accounts login it ran as. */
  account?: string;
  /** oh-my-hermes: the bot it ran on. */
  bot?: string;
  model?: string;
  /** Its name: the person's (Rename), the agent's own title, a summary of the first message (SessionRec). */
  title?: string;
  agentTitle?: string;
  promptTitle?: string;
  /** The permission mode and reasoning effort the person picked: set again when it starts. */
  mode?: string;
  effort?: string;
  /** The chat's last messages, text only. */
  messages?: SavedMsg[];
  /** A Shell row's shell id (`shells_available`). */
  shell?: string;
  /** A Shell row that was running: the CLI in its foreground then (Claude Code, Codex, Antigravity or oh-my-hermes
   *  only), and for Claude Code, Codex and Antigravity that CLI's conversation id once known (a UUID). A restart types
   *  the line that puts it back (fgResume.ts). */
  fgCli?: FgCli;
  fgSession?: string;
  /** A TERMINALS row on another computer (rule 68): where it runs and that computer's name. */
  on?: string;
  onLabel?: string;
  /** Optional allow-listed agent started inside a remote terminal (rule 68). */
  remoteAgent?: AgentId;
  /** Optional validated remote working directory (rule 68). */
  remoteCwd?: string;
  /** Such a row opened for a conversation moved there (rule 70): its Claude Code id and folder (convMove.ts). */
  moved?: MovedConv;
}

export interface ResumeSnap {
  v: typeof RESUME_VERSION;
  /** ms since epoch */
  at: number;
  bot: string | null;
  view: "chat" | "session";
  session: string | null;
  /** The bot's thread open in the chat (`ui.thread`); none = its main chat. */
  thread?: string | null;
  panelOpen: boolean;
  panelTab: PanelTabId;
  runsFull: boolean;
  runId: string | null;
  /** Where `runId` was asked for (`ui.runLink`); absent in a snapshot from before it. */
  runLink?: RunLink | null;
  /** Unsent composer text by chat key (a bot's name, a session chat's `agent:<id>`, or a room's `room/<id>`). */
  drafts: Record<string, SavedDraft>;
  sessions: SavedSession[];
}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const isChatRef = (v: unknown): v is ChatRef => isObj(v) && typeof v.bot === "string" && (v.thread === null || typeof v.thread === "string");
/** A saved `runLink`; one that cannot be read counts as absent. */
const parseLink = (v: unknown): RunLink | null | undefined =>
  v === null ? null : isObj(v) && isChatRef(v.from) && isChatRef(v.on) ? { from: v.from, on: v.on } : undefined;
const str = (v: unknown, max = 4096): string | undefined => (typeof v === "string" && v && v.length <= max ? v : undefined);
const cut = (s: string, max: number) => (s.length > max ? s.slice(0, max) : s);
const withoutMessages = ({ messages: _, ...s }: SavedSession): SavedSession => s;

function parseMsg(v: unknown): SavedMsg | null {
  if (!isObj(v)) return null;
  const id = str(v.id, 200);
  if (!id || (v.role !== "user" && v.role !== "assistant") || typeof v.text !== "string" || typeof v.ts !== "number") return null;
  return { id, role: v.role, text: cut(v.text, MAX_TEXT), ts: v.ts };
}

function parseSession(v: unknown): SavedSession | null {
  if (!isObj(v)) return null;
  const id = str(v.id, 12);
  const cwd = str(v.cwd);
  if (!id || !SESSION_ID.test(id) || !isAgentId(v.agent) || !cwd || typeof v.startedAt !== "number") return null;
  const out: SavedSession = {
    id,
    agent: v.agent,
    cwd,
    startedAt: v.startedAt,
    view: v.view === "terminal" ? "terminal" : "chat",
    running: v.running === true,
  };
  if (isLinkId(v.linkId)) out.linkId = v.linkId;
  if (v.open === "chat" || v.open === "terminal") out.open = v.open;
  if (v.termChat === true) out.termChat = true;
  if (v.failed === true) out.failed = true;
  if (v.resumeFailed === true && v.running !== true) out.resumeFailed = true;
  if (v.used === true) out.used = true;
  if (v.draft === true) {
    out.draft = true;
    out.running = false;
  }
  if (typeof v.exitCode === "number" || v.exitCode === null) out.exitCode = v.exitCode;
  const error = str(v.error, MAX_TEXT);
  if (error) out.error = error;
  for (const k of ["agentSession", "account", "bot", "model", "title", "agentTitle", "promptTitle", "mode", "effort"] as const) {
    const s = str(v[k], 200);
    if (s) out[k] = s;
  }
  const shell = cleanShellId(v.shell);
  if (shell) out.shell = shell;
  if (isShell(out.agent) && out.running && isFgCli(v.fgCli)) {
    out.fgCli = v.fgCli;
    if (fgHasId(v.fgCli) && isUuid(v.fgSession)) out.fgSession = v.fgSession.toLowerCase();
  }
  // a row on another computer keeps where it runs; one without a place it can run is not one
  if (out.agent === RTERM) {
    if (!isOn(v.on)) return null;
    out.on = v.on;
    const label = str(v.onLabel, 40);
    if (label) out.onLabel = label;
    if (isRemoteAgent(v.remoteAgent)) out.remoteAgent = v.remoteAgent;
    if (validRemoteCwd(v.remoteCwd)) out.remoteCwd = v.remoteCwd;
    const moved = parseMoved(v.moved);
    if (moved) out.moved = moved;
  }
  if (Array.isArray(v.messages)) {
    const msgs = v.messages.map(parseMsg).filter((m): m is SavedMsg => !!m).slice(-MAX_MESSAGES);
    if (msgs.length) out.messages = msgs;
  }
  return out;
}

/** The saved snapshot, or null when there is none, it is malformed, or it is from another version. */
export function parseResume(raw: string | null | undefined): ResumeSnap | null {
  if (!raw) return null;
  let v: unknown;
  try {
    v = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isObj(v) || v.v !== RESUME_VERSION || typeof v.at !== "number" || !Number.isFinite(v.at)) return null;
  if (v.bot !== null && typeof v.bot !== "string") return null;
  if (!Array.isArray(v.sessions) || !isObj(v.drafts)) return null;
  const sessions: SavedSession[] = [];
  for (const s of v.sessions.map(parseSession)) if (s && !sessions.some((x) => x.id === s.id)) sessions.push(s);
  const drafts: Record<string, SavedDraft> = {};
  for (const [k, d] of Object.entries(v.drafts)) {
    if (!k) continue;
    if (typeof d === "string" && d) drafts[k] = d.length > MAX_DRAFT ? d : cut(d, MAX_DRAFT);
    else if (validDraft(d)) drafts[k] = d;
  }
  const link = parseLink(v.runLink);
  const session = typeof v.session === "string" && sessions.some((s) => s.id === v.session) ? v.session : null;
  return {
    v: RESUME_VERSION,
    at: v.at,
    bot: v.bot || null,
    view: v.view === "session" && session ? "session" : "chat",
    session,
    thread: v.view !== "session" && typeof v.thread === "string" && v.thread && v.thread.length <= 200 ? v.thread : null,
    panelOpen: v.panelOpen === true,
    panelTab: PANEL_TABS.includes(v.panelTab as PanelTabId) ? (v.panelTab as PanelTabId) : "details",
    runsFull: v.runsFull === true,
    runId: typeof v.runId === "string" && v.runId ? v.runId : null,
    ...(link === undefined ? {} : { runLink: link }),
    drafts,
    sessions: sessions.map((s, n) => (n < MAX_CHATS ? s : withoutMessages(s))),
  };
}

// SSH attaches independently of the first local roster. Recognise possible
// peer keys for retention only. Routing still requires the live bot and host.
export function peerRecoveryBot(key: string): string | undefined {
  const [peer, name, ...rest] = (key.startsWith("fold:") ? key.slice(5) : key).split(":");
  if (key.startsWith("fold:") ? !rest.join(":") : rest.length) return;
  if (peer === "agent" || peer === "fold" || !/^[a-z0-9][a-z0-9-]{0,31}$/.test(peer)) return;
  if (name && /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(name)) return `${peer}:${name}`;
}

/** True when draft key `k` belongs to one of `bots` (main chat `<bot>` or thread chat `fold:<bot>:<thread>`). */
export function isBotDraftKey(k: string, bots: readonly string[]): boolean {
  if (bots.includes(k)) return true;
  if (!k.startsWith("fold:")) return false;
  return bots.some((b) => k.startsWith(`fold:${b}:`) && k.length > b.length + 6);
}

/** What the store restores once the bot list is known: a bot that is gone takes its panel, Plans view and
 *  draft with it (the app then opens the first bot as on a fresh start). */
export function forBots(snap: ResumeSnap, bots: readonly string[]): ResumeSnap {
  const known = !!snap.bot && bots.includes(snap.bot);
  const sessionKeys = new Set(snap.sessions.map((s) => `agent:${s.id}`));
  const drafts = Object.fromEntries(Object.entries(snap.drafts).filter(([k]) => isBotDraftKey(k, bots) || sessionKeys.has(k) || isRoomDraftKey(k) || isSwarmDraftKey(k)));
  return known
    ? { ...snap, drafts }
    : { ...snap, bot: null, thread: null, panelOpen: false, runsFull: false, runId: null, drafts };
}

/** What the snapshot is built from (resumeBoot.ts reads the app store, SESSIONS and the drafts). */
export interface ResumeInput {
  bot: string | null;
  bots: readonly string[];
  view: "home" | "chat" | "settings" | "session" | "automations" | "plugins" | "apps" | "tasks" | "swarm" | "threads" | "rooms" | "space";
  session: string | null;
  /** The thread open in the bot's chat (`ui.thread`). */
  thread?: string | null;
  panelOpen: boolean;
  panelTab: PanelTabId;
  runsFull: boolean;
  runId: string | null;
  runLink?: RunLink | null;
  drafts: Record<string, SavedDraft>;
  sessions: Omit<SavedSession, "messages">[];
  /** A session chat's messages by session id. */
  messages: (id: string) => SavedMsg[] | undefined;
}

export function buildResume(i: ResumeInput, now: number): ResumeSnap {
  const sessions: SavedSession[] = i.sessions.map((s, n) => {
    if (n >= MAX_CHATS) return { ...s };
    const msgs = i
      .messages(s.id)
      ?.filter((m) => m.text)
      .slice(-MAX_MESSAGES)
      .map((m) => ({ id: m.id, role: m.role, text: cut(m.text, MAX_TEXT), ts: m.ts }));
    return msgs?.length ? { ...s, messages: msgs } : { ...s };
  });
  const ids = new Set(sessions.map((s) => s.id));
  const session = i.view === "session" && i.session && ids.has(i.session) ? i.session : null;
  const keep = (k: string) => isBotDraftKey(k, i.bots) || isRoomDraftKey(k) || isSwarmDraftKey(k) || (k.startsWith("agent:") && ids.has(k.slice(6)));
  return {
    v: RESUME_VERSION,
    at: now,
    bot: i.bot,
    // Settings is a place you pass through: a restart opens the chat (or session) behind it
    view: session ? "session" : "chat",
    session,
    // only the bot's chat view reopens a thread: Settings and the other pages come back as the bot's chat
    thread: !session && i.view === "chat" && i.bot ? (i.thread ?? null) : null,
    panelOpen: i.panelOpen,
    panelTab: i.panelTab,
    runsFull: i.runsFull,
    runId: i.runId,
    ...(i.runLink === undefined ? {} : { runLink: i.runLink }),
    drafts: Object.fromEntries(
      Object.entries(i.drafts)
        .filter(([k, d]) => d && keep(k))
        .map(([k, d]) => [k, typeof d === "string" ? cut(d, MAX_DRAFT) : draftText(d).length <= MAX_DRAFT ? cut(draftText(d), MAX_DRAFT) : d]),
    ),
    sessions,
  };
}

/** Chats whose agent continues a conversation (Claude Code, Codex, OmO: `CONTINUES`; a generic ACP agent whose row
 *  says so) continue it by themselves after a restart; anything else waits for Resume. The caller checks the agent
 *  runs as a chat on this machine. */
export const continuesItself = (s: Pick<SavedSession, "agent" | "view" | "agentSession">): boolean =>
  continues(s.agent) && !!s.agentSession;
