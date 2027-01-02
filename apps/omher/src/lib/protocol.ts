// UI <-> bridge protocol v1. Mirrors the protocol table in the omher briefs (01-protocol.md).
// The UI only ever talks to the bridge (real: Python, mock: e2e/mock-bridge.mjs).

import type { AgentRunSummary, CliAgent, CliAgentStatus, NodePr, RunDetail } from "./runs";
import type { KanbanBoardRead } from "./kanbanBoard";

export type BotStatus = "online" | "offline" | "starting";

export interface Bot {
  name: string;
  display_name: string;
  is_default: boolean;
  model: string;
  provider: string;
  description: string;
  status: BotStatus;
  running: boolean;
  /** Changes whenever the bot's own picture changes; null = no picture, the built-in face is used. */
  avatar_rev?: number | null;
  /** A bot on another computer, reached over SSH (its name is `<peer>:<profile>`); absent for this computer's bots. */
  host?: BotHost;
}

/** Where a bot on another computer lives: the peer omher's shell links over `ssh`. */
export interface BotHost {
  kind: "ssh";
  peer: string;
  label: string;
  host: string;
}

/** What a forwarded peer has, for the confirm card (`peers.probe`: its hello and bots.list only). */
export interface PeerProbe {
  version: string;
  hermes: { home: string; version: string };
  bots: { name: string; display_name: string; model: string; provider: string; status: BotStatus }[];
}

/** When a plugin change takes effect for the bot, from Hermes' own answer. live: its next conversation. reload: the
 *  bot's gateway did not reload; one press asks it again (`plugins.reload`). restart: only a restart of
 *  `restart_bot` (the host gateway, unless the bot runs its own) loads it. */
export interface PluginLoad {
  load?: "live" | "reload" | "restart";
  restart_bot?: string;
}

/** One live unit Hermes named when it refused: what it is, its name when Hermes gave one, how long it has run, and
 *  whose it is (a chat by its session key, a scheduled job by the bot that holds it; null when Hermes did not say). */
export type WorkUnit = { kind: "chat" | "cron" | "task" | "run" | "work"; name: string | null; secs: number | null; bot: string | null };
export type RestartResult =
  | { outcome: "ok"; bots?: string[] }
  | { outcome: "refused"; work: WorkUnit[] }
  | { outcome: "failed"; line: string };
/** The gateway process that serves a bot (named by the profile that owns it) and every bot on it, it included. */
export type RestartScope = { gateway: string; bots: { name: string; display_name: string }[] };

/** What a bot has done, for its page: sessions per place (slack, discord, cron…), skills, routines. */
export interface BotInfo {
  places: Record<string, number>;
  first_active: number | null;
  last_active: number | null;
  skills: number;
  routines: number;
  /** Its role line, `profile.yaml` `description` (an older bridge sends none). */
  description?: string;
  /** Every session in its `state.db`, local ones included (Delete bot says what goes; an older bridge sends none). */
  sessions?: number;
}

/** Delete bot (BOUNDARY rule 76): Hermes' own `hermes -p default profile delete -y <name>`; `line` is Hermes' words. */
export interface BotDelete {
  outcome: "ok" | "failed";
  bot?: string;
  reason?: "no_hermes" | "stopped" | "hermes" | "exit";
  code?: number | null;
  line?: string;
}

/** How the bridge found one file of the bot's profile for its page: read (`ok`), absent, larger than it reads
 *  (`too_big`: sized only), not a regular file or a failed read (`unreadable`), or a link (the file or a folder on
 *  its path), which it never follows wherever it leads (`link`). */
export type PageFileState = "ok" | "missing" | "too_big" | "unreadable" | "link";

/** The profile's `SOUL.md` (the bot's persona), read-only. `text` is "" unless `state` is `ok`; `lossy`: some bytes
 *  were not UTF-8 and show as U+FFFD. */
export interface BotSoul {
  file: string;
  state: PageFileState;
  size: number | null;
  text: string;
  lossy: boolean;
}

/** One of Hermes' built-in memory targets (`memories/MEMORY.md`, `memories/USER.md`), read-only: its entries split
 *  on Hermes' delimiter, the characters Hermes counts against `limit`, and whether config.yaml switches it on. */
export interface MemoryTarget {
  target: "memory" | "user";
  file: string;
  state: PageFileState;
  size: number | null;
  lossy: boolean;
  entries: string[];
  chars: number;
  limit: number;
  enabled: boolean;
}

/** `bots.page`: what the bot page shows of who the bot is. */
export interface BotPage {
  soul: BotSoul;
  memory: MemoryTarget[];
}

/** A messaging platform's state as OMH reads it from Hermes' gateway records and logs (`bots.platforms`, BOUNDARY
 *  rule 43). Only `failed`, `disconnected` and `reconnecting` say "known not to be connected now"; `unknown` is never
 *  shown as connected or as not connected. */
export type PlatformStatus =
  | "connected"
  | "degraded"
  | "connecting"
  | "disabled"
  | "failed"
  | "disconnected"
  | "reconnecting"
  | "unknown";

/** One platform of one bot. Times are UTC ISO strings ("" when not known); `reason` and `guidance` are Hermes' own
 *  words, bounded, with credentials, ids, emails, a URL's query and control characters taken out; `restart` is
 *  Hermes' `hermes -p <profile> gateway restart` for the gateway that serves the bot, to copy (omher never runs it).
 *  The fix is worded by the page from `reason_kind`. */
export interface PlatformState {
  platform: string;
  status: PlatformStatus;
  /** A person must act: Hermes will not retry it, or flags it as needing attention. */
  attention: boolean;
  since: string;
  logged: string;
  reason_kind: string;
  /** For `unknown`: earlier_run, not_served, ambiguous or unknown_state. */
  unknown_why: string;
  reason: string;
  guidance: string;
  restart: string;
  /** A privileged-intents refusal: the intents Hermes' own record says it requests ([] when it does not say). */
  intents: string[];
}

export interface BotPlatforms {
  /** The gateway logs its lines can be in (its own and the root's): an empty list is believable only when `read` or
   *  `missing`. */
  log: "read" | "missing" | "unreadable" | "unrecognized" | "unknown";
  platforms: PlatformState[];
}

/** One attached computer's bots (BOUNDARY rule 45), as its own bridge read them with its own oh-my-hermes, keyed by
 *  the bare name. `available` is false when it could not say: `offline` (the link is down) or `unread` (an error, an
 *  older bridge, no oh-my-hermes there, an answer that did not check out). */
export interface PeerPlatformsRead {
  available: boolean;
  why: "" | "offline" | "unread";
  bots: Record<string, BotPlatforms>;
}

/** `bots.platforms`: every bot on this computer, and under `peers` (by peer id) every attached computer's. `available`
 *  is false when oh-my-hermes is not here or its answer could not be read: then nothing is known, and nothing is
 *  shown as connected. */
export interface PlatformsRead {
  available: boolean;
  bots: Record<string, BotPlatforms>;
  /** Absent from a bridge older than rule 45: then a peer's bot reads as cannot tell. */
  peers?: Record<string, PeerPlatformsRead>;
}

/** One of a bot's skills (a `SKILL.md` under `<profile>/skills`), for the composer's `./` picker. */
/** `{slack: {C0000000001: "#docs-harness"}, discord: {1100…: "#cron"}}`: names for link chips. */
export interface LinkPlaces {
  slack: Record<string, string>;
  discord: Record<string, string>;
}

export interface Skill {
  name: string;
  /** One line, clipped to about 120 characters; "" when the skill has none. */
  description: string;
}

/** One slash command a bot answers, from Hermes' own registry (`commands.list`): the composer's `/` menu. */
export interface SlashCommand {
  name: string;
  description: string;
  /** The arguments it takes (`<file>`, `[on|off]`), "" for none. */
  hint?: string;
  /** "command" or "skill"; omher lists commands only, the skills come from `skills.list`. */
  kind?: string;
  /** The sigil the person types before the name. */
  prefix?: string;
}

/** Read-only completed work. No tool payloads, pending prompts or response handles. */
export interface WorkLog {
  /** Optional measured duration in milliseconds. Older histories have no timing. */
  steps: { id: string; name: string; detail: string; label?: string; command_at?: number; action?: string; ok?: boolean; ms?: number }[];
  approvals: { choice: ApprovalChoice; command: string; receipt_key?: string }[];
}

/** One row of a bot's main chat. `ts` is seconds since epoch (float). */
export const MAX_REPLY_EXCERPT = 4000;
export interface MessageReply { id: string; stamp: string; request: string; excerpt?: string }

export interface Msg {
  reply_stamp?: string;
  message_reply?: MessageReply;
  id: string;
  /** An owned user row's opaque admission match, also returned on chat.send. */
  admission_key?: string;
  role: "user" | "assistant";
  text: string;
  ts: number;
  /** user rows sent with "Reply there": the thread the person pointed the bot at. */
  reply_to?: ReplyRef | null;
  /** assistant rows: the answer to an automation's delivered result (its inbound row is not sent). */
  watch?: WatchTag;
  /** The finished work owned by this assistant answer, when Hermes has a transcript. */
  work_log?: WorkLog;
  /** user rows: steered into a running turn (Hermes' mid-turn steer), shown with its "Sent to …" line. */
  steered?: boolean;
  /** steered rows: when the turn read it (the bot's next row's time, unix s), when there is such a row. */
  steer_read?: number;
  /** steered rows: the first line the bot wrote after it in that turn (its note or its answer). */
  steer_reply?: string;
  /** user rows: still in Hermes' queue, not started and not in the transcript yet (behind a turn it lost). Its id is
   *  `q-<admission id>`; once it runs, the transcript has it under its own row id. */
  queued?: boolean;
  /** user rows: the pictures the person sent with it, as Hermes saved them (absolute paths, in order). The page reads
   *  each through `media.read`; a picture the app still has from this send shows from there instead. */
  files?: { name: string; kind: "image"; path: string }[];
  /** A row that is no message of the person's or answer of the bot (BOUNDARY rule 59): a bot's `message_agent` call
   *  (`bot_ask`), its delivery's wake (`bot_reply`), a teammate's message to this bot (`bot_in`) or another background
   *  process that finished (`process_done`). Its `text` is empty; the field of the same name holds what it shows. */
  kind?: "bot_ask" | "bot_reply" | "bot_in" | "process_done" | "split_task";
  /** `status`: Hermes' word on the call (`failed`, `ambiguous`, `partial`, `queued`…) until `final`, then the
   *  delivery's outcome ("" when it came back in a shape the bridge does not read); `reason` Hermes' short code for a
   *  refusal, or once `final` for a delivery that got no answer; `wake` false when no completion can wake the sender. */
  bot_ask?: BotAsk & { delivery_id?: string; status?: string; reason?: string; wake?: boolean; reply?: string; final?: boolean };
  bot_reply?: { delivery_id: string; status: string; target?: string; target_bot?: string };
  bot_in?: BotIncoming;
  process_done?: ProcessDone;
  /** A thread's first row when the bot opened it from its main chat (`split_task`): the task it handed over and the
   *  person's own words there (`asked`, when the bridge knew them). Never the person's message. From omher's own
   *  record of that thread: the main-chat message `asked` quotes (`asked_id`: Hermes' row id there; `asked_input`: the
   *  input id it was sent with) and the main chat's stored id (`parent`). No id known: the card links to nothing.
   *  `files`: that message's pictures, which went with the task. */
  split_task?: { task: string; asked?: string; asked_id?: string; asked_input?: string; parent?: string; files?: Msg["files"] };
}

/** A bot's `message_agent` call (rule 59): whom it is to as the bot wrote it, the bot of this computer that is when it
 *  is one (its profile name, as the bridge knows it), the message, and what reply it expects. */
export interface BotAsk {
  target: string;
  target_bot?: string;
  message: string;
  expects_reply: boolean;
  expecting?: string;
}

/** A teammate's message to this bot (rule 59): who sent it as Hermes names it, that bot's profile when it is one of
 *  this computer's, the delivery it is and the reply it asks for. */
export interface BotIncoming {
  delivery_id: string;
  from_name: string;
  from_handle: string;
  from_bot?: string;
  text: string;
  expects_reply: boolean;
  expecting?: string;
  /** Hermes' one retry of a delivery whose first turn failed (`bot:<id>:retry`). */
  retry?: boolean;
}

/** Background processes the bot ran finished (rule 59). One: how it ended ("" when that is not known), its exit code
 *  and whether a subagent started it. Several (Hermes' batch): `count` of them, `failed` how many did not succeed, and
 *  `state` "" when how some ended is not known. `id` (live) is the line's id as the chat read back has it. */
export interface ProcessDone {
  state: "ok" | "failed" | "stopped" | "lost" | "";
  /** The turn it opened answered only Hermes' silence token: nothing new, it was already reported (a chat read back). */
  quiet?: boolean;
  exit?: number;
  subagent?: boolean;
  count?: number;
  failed?: number;
}

/** A turn Hermes lost when its gateway stopped mid-turn (a crash or a kill): `id` is its admission, `text` what the
 *  person had sent. Hermes holds every later message of that chat until the person discards it (`chat.discard`). */
export interface LostTurn {
  id: string;
  text: string;
}

/** The automation whose delivered result a Bot Chat answer replies to: its name and when it came in (unix s). */
export interface WatchTag {
  name: string;
  ts: number;
}

/** A thread the bot was pointed at (`target` is Hermes' `platform:chat_id[:thread_id]`). */
export interface ReplyRef {
  target: string;
  label: string;
}

/** A session of the bot that lives somewhere else (Slack, Discord, cron…). Read-only in omher. */
export interface Away {
  id: string;
  source: string;
  label: string;
  title: string;
  started_at: number;
  last_active: number;
  message_count: number;
  running: boolean;
  /** Opens the thread in its own app (slack:// or https://discord.com/channels/…), when known. */
  url?: string | null;
  /** Short place name, e.g. "#product-web". */
  place?: string | null;
  /** The bot's last answer in that thread, as one short plain-text paragraph. */
  last_reply?: string | null;
  last_reply_at?: number | null;
  /** Hermes' send target for that thread (`slack:C…:1731…`); null when there is no thread to reply in. */
  reply_target?: string | null;
}

export interface Routine {
  id: string;
  name: string;
  schedule: string;
  next_run_at: number | string | null;
  last_run_at: number | string | null;
  last_status: string | null;
  enabled: boolean;
}

export type ApprovalChoice = "once" | "session" | "always" | "deny";
/** One job of a card that proposes several (Hermes v1.1.0). `index` is Hermes' own number for it. */
export type ApprovalJob = { index: number; name: string; summary: string };

export type WatchFamily = "channel_watch" | "pr_watch" | "api_watch" | "google_watch" | "vault_watch";

export type WatchState = "ok" | "paused" | "not_readable";

/** Watch facts attached to an `Automation` by `read_automations` (channel_watch, pr_watch, api_watch, google_watch, vault_watch). */
export interface WatchInfo {
  name: string;
  kind?: "watch" | "brief";
  family?: WatchFamily;
  source?: "monitor_script" | "script" | null;
  platform: "slack" | "discord" | null;
  channels: string[];
  what: string;
  interval: string;
  last_check: number | string | null;
  last_alert: number | null;
  state: WatchState;
  reason: { code: string; channel: string | null } | null;
}

/** One cron job of a bot for the Automations page (`automations.list`), read from its `cron/jobs.json`. */
export interface Automation extends Routine {
  bot: string;
  paused: boolean;
  /** What the job asks the bot to do (its prompt, up to 2000 characters). */
  prompt: string;
  /** A script job's file name (Hermes runs the script itself, with no prompt and no model); null otherwise. */
  script: string | null;
  /** A monitor-gated job's pre-check script file name; null otherwise. */
  monitor_script?: string | null;
  /** Hermes' deliver target: `bot-chat[:<profile>]`, `origin`, `local`, or a `platform:place` target. */
  deliver: string;
  /** Where `origin` lands, when the job was made from a messenger: the platform and place name. */
  origin: { platform: string; place: string } | null;
  created_at: number | string | null;
  last_error: string | null;
  repeat: { times: number | null; completed: number };
  /** Present when the job's `monitor_script` or `script` is one of the 5 watch families. */
  watch?: WatchInfo | null;
}

export type CronProofState = "ok" | "no_ledger" | "needs_hermes" | "unreadable" | "refused";
export type CronProofHealthState =
  | "healthy_quiet"
  | "retrying_transient"
  | "needs_action"
  | "paused"
  | "never_ran"
  | "unreadable";

export interface CronProofExec {
  id: string;
  status: string;
  source?: string;
  claimed_at?: string;
  started_at?: string;
  finished_at?: string;
  delivery_outcome?: string;
  scheduled_instant?: string;
  progress_at?: string;
  handoff_pending?: boolean;
  error?: string;
}

export interface CronProofIncident {
  id: string;
  state: string;
  failure_type: string;
  error_sig?: string;
  first_seen_at?: string;
  last_seen_at?: string;
  acked_at?: string;
  alerted_at?: string;
  closed_at?: string;
  error?: string;
}

export interface CronProofRetryPending {
  attempt: number;
  at: string;
  cause: string;
}

export interface CronProofMonitorSignal {
  kind: "error" | "stop_watch" | "refused" | "unreadable";
  reason: string;
  silent_green: boolean;
}

export interface CronProofJob {
  id: string;
  name: string;
  enabled: boolean;
  schedule: string;
  deliver: string;
  monitor_script: string;
  health_state: CronProofHealthState;
  execution_state: string;
  delivery_state: string;
  last_status: string;
  last_run_at: string;
  next_run_at: string;
  failure_streak: number;
  last_error: string;
  last_delivery_error: string;
  paused_at: string;
  paused_reason: string;
  retry_pending: CronProofRetryPending | null;
  monitor_signal: CronProofMonitorSignal | null;
  executions: CronProofExec[];
  incidents: CronProofIncident[];
}

export interface CronProofDeliveriesQueue {
  pending: number;
  delivering: number;
  failed: number;
  unknown: number;
}

export interface CronProofProfile {
  profile: string;
  state: CronProofState;
  error: string;
  deliveries_present: boolean;
  deliveries_queue: CronProofDeliveriesQueue;
  jobs: CronProofJob[];
}

export interface CronProofBoundary {
  read_only: boolean;
  local_ledger_only: boolean;
  missing_row_meaning: string;
  execution_separate_from_delivery: boolean;
}

export interface CronProofCounts {
  profiles: number;
  jobs: number;
  healthy_quiet: number;
  retrying_transient: number;
  needs_action: number;
  paused: number;
  never_ran: number;
  unreadable: number;
  open_incidents: number;
  pending_deliveries: number;
}

export interface CronProof {
  schema_version: "omh_cron_proof/v1";
  state: CronProofState;
  generated_at: string;
  truncated: boolean;
  proof_boundary: CronProofBoundary;
  counts: CronProofCounts;
  profiles: CronProofProfile[];
}

/** `automations.proof`: `missing` when no `omh` is on this computer, `unavailable` when it gave no proof answer. */
export type CronProofRead =
  | { omh: "ok"; proof: CronProof }
  | { omh: "missing" | "unavailable"; proof: null };

/** A curated plugin catalog entry (the bot profile's `cache/plugin-catalog.json`, read-only). */
export interface CatalogEntry {
  name: string;
  title: string;
  description: string;
  tier: string;
  category: string;
  version: string;
  repo: string;
  maintainer: string;
  platforms: string[];
  tools: string[];
  hooks: string[];
  requires_env: string[];
}

/** One installed plugin of a bot (`plugins.manage list` through the bot's gateway). */
export interface PluginRow {
  name: string;
  key: string;
  /** The catalog's display title, when the plugin came from the catalog ("" otherwise). */
  title: string;
  version: string;
  description: string;
  /** "bundled" ships with Hermes; "user" is installed in the profile. */
  source: string;
  enabled: boolean;
  tier: string;
  category: string;
  catalog_name: string | null;
  tools: number;
  hooks: number;
  /** Tools the plugin registered in the running gateway (an older bridge leaves it out). */
  live_tools?: number;
  update_available: boolean;
  /** Secret settings the plugin needs that are not set yet (env names); it stays off until they are. */
  needs_env: string[];
}

/** One login saved for a site in a bot's own Hermes vault (rule 124). Of a 2FA key only that there is one. */
export interface SavedLogin {
  id: string;
  origin: string;
  /** As the network resolves it (punycode). */
  host: string;
  /** What `host` looks like when it is not plain ASCII. */
  reads_as?: string;
  label: string;
  identifier: string;
  has_otp: boolean;
  revision: number;
}
export interface LoginManager {
  id: string;
  name: string;
  installed: boolean;
  enabled: boolean;
  unlocked: boolean;
  /** How many logins it offers; null when they were not read. */
  items: number | null;
}
export interface LoginsAnswer {
  bot: string;
  /** Reading could start Chrome, so only the managers were read: ask the person, then send `browser_ok`. */
  needs_browser: boolean;
  rows: SavedLogin[];
  /** Cards and addresses in the same vault. */
  others: number;
  managers: LoginManager[];
}

/** The last time a bot's chat history shows a login filled in on a site, or saved for one. */
export interface LoginUse {
  /** Unix seconds. */
  at: number;
  action: "fill" | "save_login";
  /** The bot's own vault, a password manager, or the person's own browser. */
  backend: "local" | "onepassword" | "bitwarden" | "browser";
  origin: string;
  host: string;
  reads_as?: string;
  /** The id of a login of the bot's own vault, also of one removed since. */
  login?: string;
}

/** A model provider whose key Hermes keeps in the bot's own files (rule 126). Never the key, nor a part of it. */
export interface KeyProvider {
  id: string;
  name: string;
  /** A key is in the bot's `.env`. It may be wrong or used up: nobody tried it here. */
  saved: boolean;
  /** A key or sign-in for it is in Hermes' own sign-in store (`hermes auth add`). */
  store: boolean;
  /** Variables of the provider's further keys, which a save leaves and Hermes may use instead of the new key. Remove
   *  clears them. */
  others: string[];
  /** The same for a variable that the bot's settings name. Remove leaves it. */
  pointed: string[];
  /** Whoever manages this computer set it, so it cannot be changed here. */
  locked: boolean;
  /** Other providers that use the same key. */
  shared: string[];
  /** Where Hermes sends the key. `default`: the provider's own address; `other`: `sites` are named in the bot's settings;
   *  `unknown`: it cannot be told, and `sites` is what is known of it. */
  address: "default" | "other" | "unknown";
  sites: { origin: string; host: string; reads_as?: string }[];
  /** Every further address a saved key can reach: other settings of the bot use the key too, or other providers do. */
  also: KeyProvider["sites"];
  /** The setting or variable that uses the key and whose address cannot be read, else "". No key is saved then. */
  unclear: string;
}

/** One app of a bot's own settings (`apps.keys`, rule 127). */
export interface AppKey {
  name: string;
  /** It has a key, or a header that stands for one. Nobody tried it here. */
  saved: boolean;
  /** Variables its header names instead of its own. A new key leaves them in the bot's `.env`. */
  old: string[];
  /** Why no key can be set here; empty when one can. `program`: it starts a program; `address`: one omher sends no key to;
   *  `oauth`: it signs in; `headers`: Hermes would drop its other headers; `taken`: another setting uses its variable. */
  why: "" | "program" | "locked" | "address" | "oauth" | "headers" | "taken";
  /** The state of its address, to send back with a key. */
  seen: string;
  /** Without its path, which can hold a key. */
  site: { origin: string; host: string; reads_as?: string } | null;
}

/** One MCP app of a bot: a catalog entry, or a server only its config has (`apps.list`, BOUNDARY rule 41). `state` comes from the bot's
 *  `mcp_servers` and whether Hermes keeps a sign-in for it; `unknown` when the bot's config could not be read. */
export type ConnectionSource = "messengers" | "apps" | "models" | "plugins" | "managers";
/** Why a source could not say: the bot is off, no answer in time, an error, a Hermes without it, no Hermes here. */
export type ConnectionWhy = "" | "offline" | "timeout" | "failed" | "unsupported" | "missing";
export interface ConnectionMessenger {
  id: string;
  status: PlatformStatus;
  /** The reason kind OMH read (`discord_token_rejected`, ...), "" when none. */
  reason: string;
}
/** One MCP server: what the bot's files say, and what its running gateway says ("" with `live_why` when it does not). */
export interface ConnectionApp {
  id: string;
  config: AppState;
  live: string;
  live_why: ConnectionWhy;
  needs_auth: boolean;
  disabled: boolean;
}
/** One provider of the bot's credential pool: how many credentials Hermes calls ok, resting, signed out, or other. */
export interface ConnectionModel {
  id: string;
  ok: number;
  exhausted: number;
  dead: number;
  unknown: number;
  /** When the first resting one is tried again (seconds). */
  resets_at: number | null;
}
/** One plugin that asks for a key: how many are set, and the names of those that are not (`optional`: it runs without). */
export interface ConnectionPlugin {
  id: string;
  enabled: boolean;
  saved: number;
  missing: string[];
  missing_n: number;
  optional: string[];
  optional_n: number;
}
export interface ConnectionManager {
  id: string;
  name: string;
  enabled: boolean;
  unlocked: boolean;
}
type ConnectionRead<S extends ConnectionSource, R> = { bot: string; source: S; why: ConnectionWhy; checked_at: number; rows: R[] };
export type ConnectionsAnswer =
  | ConnectionRead<"messengers", ConnectionMessenger>
  | ConnectionRead<"apps", ConnectionApp>
  | ConnectionRead<"models", ConnectionModel>
  | ConnectionRead<"plugins", ConnectionPlugin>
  | ConnectionRead<"managers", ConnectionManager>;

export type AppState = "available" | "installed" | "disabled" | "needs_signin" | "unknown";
export interface AppRow {
  name: string;
  description: string;
  /** The catalog's auth type: an `oauth` entry signs in through Hermes' own browser flow. */
  auth: "oauth" | "api_key" | "none";
  /** Values Hermes asks for when it installs this entry (env names); it asks in a terminal, never through omher. */
  asks: string[];
  /** One of them can only be typed in a terminal (Hermes never takes a non-secret value from `.env`, and with no stdin
   *  its prompt answers nothing): Connect from omher always fails, so the card shows the command instead. */
  terminal: boolean;
  /** The bot's own config sets this server's sign-in to a device code (`oauth.flow: device`): Hermes shows the code
   *  only in a terminal, so the page offers no Sign in and shows the command instead. */
  device: boolean;
  /** In the bot's config and in no catalog of this Hermes: signed in to and removed like the rest, never installed. */
  custom?: boolean;
  /** A `custom` server with an address and no auth or headers: Hermes' `mcp login` can set a sign-in up for it, so the
   *  page shows that command (whether the server wants one is not known). */
  login_cmd?: boolean;
  /** Read from files: `installed` says it is in the bot's config, not that it is connected (`mcp.status` tells that). */
  state: AppState;
}
/** One of Hermes' integration skills for one bot: the bot has it (installed or turned off) or Hermes ships it. */
export interface AppSkill {
  name: string;
  description: string;
  state: "installed" | "disabled" | "available";
}

/** One live MCP server runtime row returned by Hermes 1.0.0+ `mcp.servers.status` (BOUNDARY rule 90). */
export type McpRuntimeStatus = "connected" | "disabled" | "connecting" | "failed" | "lazy" | "configured";
export interface McpRuntimeServer {
  name: string;
  transport: string;
  tools: number;
  connected: boolean;
  disabled: boolean;
  needs_auth: boolean;
  status: McpRuntimeStatus | string;
  source: string;
  plugin: string | null;
  description: string;
  auth: string | null;
  oauth_tokens_present: boolean | null;
  /** Env variable names referenced by the server config (never secret values). */
  env_keys: string[];
}

export interface McpStatusResult {
  supported: boolean;
  servers: McpRuntimeServer[];
  /** A plugin's servers left out for a name omher cannot use; `apps.list` counts those in the bot's config. */
  hidden: number;
  checked_at: number | null;
}

export interface McpProbeTool {
  name: string;
  description: string;
  read_only?: boolean;
  destructive?: boolean;
  idempotent?: boolean;
  open_world?: boolean;
}

export interface McpTestResult {
  supported: boolean;
  name: string;
  ok: boolean;
  tools: McpProbeTool[];
  error?: string | null;
  prompts?: number | null;
  resources?: number | null;
  oauth_needed: boolean;
  oauth_tokens_present?: boolean | null;
}

export interface McpReloadResult {
  supported: boolean;
  status: string;
  message?: string | null;
  unavailable: string[];
  session_servers: string[];
}

/** One Hermes Cloud machine reported by the local default Hermes gateway (`/api/cloud/machines`, BOUNDARY rule 88). */
export interface CloudMachine {
  id: string;
  name: string;
  status: string;
  health: string;
  dashboard_url: string;
  gateway_state: string;
  asleep: boolean;
  missing: boolean;
  self: boolean;
  disconnected: boolean;
  connection_id: string | null;
  account_id: string;
}

export interface CloudAccount {
  id: string;
  email: string;
  name: string;
  org_id: string;
  org_name: string;
  state: string;
  error: string | null;
  error_code: string | null;
  listed_at: number | null;
  can_create: boolean;
  can_connect: boolean;
  machines: CloudMachine[];
}

/** One way an official ACP registry agent is distributed, as the bridge checked it (BOUNDARY rule 94). */
export interface AcpRegistryDistribution {
  npx?: { package: string; args: string[] };
  uvx?: { package: string; args: string[] };
  /** per platform (`darwin-aarch64`, `linux-x86_64`, `windows-x86_64`…): the program's file name, its arguments and
   *  the archive's https link ("" when it had none) */
  binary?: Record<string, { program: string; args: string[]; archive: string }>;
}

/** One agent of the official ACP registry, checked and projected to display fields by the bridge (rule 94). */
export interface AcpRegistryAgent {
  id: string;
  name: string;
  version: string;
  description: string;
  license: string;
  website: string;
  repository: string;
  distribution: AcpRegistryDistribution;
}

/** The registry as the bridge read it: from its day-old cache or the network; `stale` when the network failed and
 *  an older copy is shown (`error` names why). */
export interface AcpRegistryResult {
  agents: AcpRegistryAgent[];
  fetched_at: number;
  source: "network" | "cache";
  stale: boolean;
  error: string;
}

/** One registry agent's icon, rebuilt from an SVG allow-list; `svg` "" when there is none. `mono`: single-colour,
 *  drawn in the text colour. */
export interface AcpRegistryIcon {
  id: string;
  svg: string;
  mono: boolean;
}

export interface CloudMachinesResult {
  supported: boolean;
  line: string;
  portal_base_url: string;
  self_machine_id: string | null;
  accounts: CloudAccount[];
}

export interface CloudStartResult {
  ok: boolean;
  agent_id: string;
  status: string;
  asleep: boolean;
  message: string;
}

export interface CloudConnectResult {
  ok: boolean;
  agent_id: string;
  status: string;
  connection_id: string | null;
  dashboard_url: string;
  message: string;
}
/** What one `hermes -p <bot> mcp install|login|remove <name>` came to, read back from the bot's files; a run that did
 *  not work carries Hermes' own words (`line`). */
/** One Hermes multiplex route that sends a shared app's chats to a bot (Hermes' gateway/profile_routing.py): its place
 *  in the stored list (`index`), the platform, the profile whose app receives them (`owner`, `default` when the route
 *  names none) and the place, each id as Hermes matches it, null when the route leaves it out; `also` names the other
 *  bots the same place routes to; `owned` marks a route omher made (`omher-<bot>-<platform>-<chat>`), the only kind it
 *  offers to remove. */
export interface BotRoute {
  index: number;
  name: string;
  platform: string;
  profile: string;
  owner: string;
  guild: string | null;
  chat: string | null;
  thread: string | null;
  user: string | null;
  enabled: boolean;
  also: string[];
  owned: boolean;
}

/** Another bot's enabled Slack or Discord route, ids only: the page names a channel's current bot before a Replace. */
export interface TakenRoute {
  index: number;
  profile: string;
  platform: string;
  owner: string;
  guild: string | null;
  chat: string | null;
  thread: string | null;
  user: string | null;
}

/** `bots.routes`: `ok`, `off` when the live host gateway runs standalone (`why`: Hermes' reason), `unreadable` when its
 *  config does not parse. `editable` is false (with `blocked` saying why) when omher will not rewrite the stored list;
 *  `base` is the digest of the list as read, which a change sends back so the bridge can refuse one made meanwhile. */
export interface BotRoutes {
  state: "ok" | "off" | "unreadable";
  why: string;
  routes: BotRoute[];
  taken: TakenRoute[];
  editable: boolean;
  blocked: "" | "unreadable" | "top_level" | "not_list" | "values";
  base: string | null;
}

/** `bots.routes_set`: Saved (read back equal; `note`: what Hermes said a running gateway did, if anything) or not, with
 *  Hermes' own words; either way the routes as read after. */
export type BotRoutesSet = BotRoutes & ({ outcome: "ok"; note: string } | { outcome: "failed"; line: string });

export interface BotRoutesSetParams {
  bot: string;
  action: "add" | "remove" | "replace";
  base: string;
  platform?: "slack" | "discord";
  owner?: string;
  guild?: string | null;
  chat?: string;
  index?: number;
}

/** One of OMH's bot templates as Add bot's gallery shows it (`bots.templates`, from `omh profile bot-templates`). */
export interface BotTemplate {
  id: string;
  title: string;
  summary: string;
  skills: string[];
  /** The jobs applying it creates, each paused: its job name and a short title. */
  schedules: { name: string; title: string }[];
  webhooks: string[];
  apps: { name: string; need: "required" | "optional" }[];
}

/** `bots.templates`: `missing` when no `omh` is on this computer, `unavailable` when it gave no catalog (one from
 *  before bot templates, an error, a timeout). */
export interface BotTemplates {
  omh: "ok" | "missing" | "unavailable";
  templates: BotTemplate[];
}

/** `bots.create`: `ok` once Hermes said it finished and the new profile folder is there; `unconfirmed` when it was
 *  stopped or left something without saying so (the line names what may exist; nothing is listed, applied or sent);
 *  otherwise Hermes' own words. */
export interface BotCreate {
  outcome: "ok" | "unconfirmed" | "failed";
  bot?: string;
  /** Logs and old callers only: the page words each outcome itself from `reason` and the parts below. */
  line?: string;
  /** `failed`: `no_hermes` (not installed), `hermes` (Hermes' own words in `line`), `exit` (stopped with `code`).
   *  `unconfirmed`: `left` (the folders in `leftovers`) or `running` (the gateway may still be making it). */
  reason?: "no_hermes" | "hermes" | "exit" | "left" | "running";
  code?: number | null;
  leftovers?: string[];
  /** `unconfirmed`: Hermes' own words, if it said any. */
  said?: string;
  /** `ok` only: Hermes' own `⚠` lines of the create, and whether one says skills, keys or model were not set up
   *  (the page then holds the template back). */
  notes?: string[];
  incomplete?: boolean;
  /** `ok` only: `omh apply` could not turn oh-my-hermes on in the new bot; the page names the command to run. */
  omh_off?: boolean;
}

export interface AppRun {
  outcome: "ok" | "failed";
  state: AppState;
  line?: string;
}

/** One of a bot's backup models (`fallback_providers` in its config.yaml, BOUNDARY rule 71): its provider and model only.
 *  `custom`: the entry holds more than that (an endpoint, a key name), which omher never sees and never rewrites. */
export interface BackupModelEntry {
  provider: string;
  model: string;
  custom?: true;
}
/** A bot's backup models in Hermes' order. `editable` false: the list was written in Hermes' config (a custom entry,
 *  the legacy `fallback_model` key), so omher shows it and changes nothing. `ids`: each provider of the list and the
 *  bot's own, as `fallback.set` compares it (Hermes' `normalize_provider`: `openai` is `openrouter`). */
export interface BackupChain {
  chain: BackupModelEntry[];
  editable: boolean;
  ids?: Record<string, string>;
}
/** `fallback.set`: `ok`, or `failed` with Hermes' own words; either way the chain as read back from the file. */
export type BackupSet = BackupChain & { outcome: "ok" | "failed"; line?: string };

/** How long a bot's question waits for an answer (`clarify.limit`, BOUNDARY rule 123): `seconds`, 0 for no limit.
 *  `old`: the older `clarify.timeout` in its config is the one that counts, so omher changes nothing. */
export interface ClarifyLimit {
  seconds: number;
  old: boolean;
}
/** `clarify.limit_set`: `ok`, or `failed` with Hermes' own words; either way the time as read back from the file. */
export type ClarifyLimitSet = ClarifyLimit & { outcome: "ok" | "failed"; line?: string };

/** One check of the computer-use driver (Hermes' `cua-driver doctor`): its label, state and Hermes' own message. */
export interface ComputerCheck {
  label: string;
  status: string;
  message: string;
}

/** "This computer" on Settings › Computer (`computer.status`, BOUNDARY rule 52): Hermes' own
 *  `computer-use permissions status --json`, kept field by field, or `read: false` with what Hermes said.
 *  `pinned`: `HERMES_TUI_TOOLSETS` names the toolsets, so the bots' switches change nothing. */
export type ComputerStatus =
  | { read: false; pinned: boolean; line: string }
  | {
      read: true;
      pinned: boolean;
      platform: string;
      platform_supported: boolean;
      installed: boolean;
      version: string | null;
      /** null: not known (no driver, or the probe failed). */
      ready: boolean | null;
      /** macOS only: Hermes can ask for Accessibility and Screen Recording. */
      can_grant: boolean;
      checks: ComputerCheck[];
      error: string | null;
      accessibility: boolean | null;
      screen_recording: boolean | null;
    };

/** A bot's `computer_use` switch read from its gateway: `unknown` when it is offline or did not say. */
export type ComputerSwitch = "on" | "off" | "unknown";

export interface ComputerToggle {
  outcome: "ok" | "failed";
  state: ComputerSwitch;
  /** The reason the readback gave with `state` (`disabled`, `unread`…), as `computer.bot` gives it. */
  why?: "" | "offline" | "unread" | "disabled";
  line?: string;
}

/** One SSH machine as Hermes 1.0.5 lists it (`hermes machines list --json`, BOUNDARY rule 105). */
export interface HermesMachine {
  id: string;
  label: string;
  /** `ssh://[user@]host[:port]` as Hermes prints it. */
  target: string;
  /** Hermes lets its agent run tools there (`device="<id>"`). */
  agent_exec: boolean;
}

/** Hermes' saved machines (rule 105). `supported` false: why `old` (Hermes before 1.0.5: `machines --help` failed),
 *  `missing` (no Hermes on this computer) or `unread` (Hermes did not answer). `why` `unread` with `supported` true:
 *  Hermes has the command but printed no list. */
export interface HermesMachines {
  supported: boolean;
  why: "" | "old" | "missing" | "unread";
  machines: HermesMachine[];
  line?: string;
}

export interface HermesMachineSet extends HermesMachines {
  outcome: "ok" | "failed";
  /** Whether Hermes' agent may run tools on the machine now, read back from Hermes' list. */
  on: boolean;
  line?: string;
}

export interface ComputerDriverRun {
  outcome: "ok" | "failed";
  line?: string;
  /** "This computer" read again after the run (null when Hermes is not on this computer). */
  status: ComputerStatus | null;
  /** Hermes' install exited 0 but omher could not read the state back: installed by Hermes' word, not confirmed. */
  unconfirmed?: boolean;
}

/** Read-only projection of a GenUI task_card record. No plugin code or actions. */
export interface GenuiTaskCard {
  rev: number;
  title: string;
  status: string;
  status_text: string;
  explanation: string;
  steps: Array<{ label: string; state: string; detail: string }>;
}

/** Where a bot's speech goes, as its `config.yaml` names it (`voice.info`, BOUNDARY rule 54). `auto`: Hermes picks its
 *  local model when installed, else a cloud provider whose key is set; `edge`: Hermes' default TTS, Microsoft's online
 *  service; `off`: STT is turned off; `other`: a name omher does not know. */
export type VoiceWhere = "local" | "online" | "auto" | "edge" | "off" | "other";

export type VoiceChatMode = "chained" | "gpt-live";

export interface VoiceInfo {
  /** This Hermes can take a voice request (ticket minting and the audio routes); `line` says why not. */
  supported: boolean;
  line: string;
  stt: { enabled: boolean; provider: string; where: VoiceWhere; streaming?: boolean };
  tts: { provider: string; where: VoiceWhere };
  /** Configured voice chat mode (`chained` or `gpt-live`). */
  mode?: VoiceChatMode;
  /** Characters of one answer that one read-aloud covers at most. */
  text_max: number;
}

/** Saved auth can be Auto or Nous; picker writes and calls require subscription or api_key (rule 135). */
export type LiveAuth = "auto" | "subscription" | "api_key" | "nous";
export interface LiveSetting {
  field: "auth" | "voice" | "model";
  value: string;
  route: LiveAuth | null;
}

/** Checked by the bridge at admission, never forwarded to the gateway. */
export interface LiveExpectation {
  auth: LiveAuth;
  route: LiveAuth | null;
  ready: LiveAuth[];
  voice: string;
  model: string;
}

export interface VoiceLiveStatus {
  picker?: {
    auth: LiveAuth;
    modes: LiveAuth[];
    ready: LiveAuth[];
    route: LiveAuth | null;
    voices: string[];
    choose_voice?: boolean;
    choose_auth?: boolean;
    models: string[];
    /** Unconfirmed labels can be reselected, but cannot confirm a save or admit a call. */
    model_unconfirmed?: boolean;
    voice_unconfirmed?: boolean;
  };
  supported: boolean;
  mode: VoiceChatMode;
  available: boolean;
  reason: string | null;
  model: string;
  voice: string;
  stt: { enabled: boolean; provider: string; where: VoiceWhere; streaming?: boolean };
  tts: { provider: string; where: VoiceWhere };
}

export interface VoiceLiveHistoryMessage {
  type: "message";
  role: "user" | "assistant" | "developer";
  content: Array<{ type: "input_text" | "output_text"; text: string }>;
}

export interface VoiceLiveSessionResult {
  protocol?: "frameless_bidi";
  session_id: string;
  sdp: string;
}

export interface VoiceSendOptions {
  voice_turn?: boolean;
  surface?: "voice-live";
  voice_context?: string;
  interrupted?: boolean;
}

/** One spoken part of an answer: its audio (absent when `empty`: Hermes found nothing to read in it), which part of
 *  how many, and whether the answer was cut at `text_max`. */
export interface VoiceSpeech {
  part: number;
  parts: number;
  cut: boolean;
  text_max: number;
  empty: boolean;
  mime?: string;
  data_base64?: string;
  provider?: string;
}

export interface CatalogResult {
  total: number;
  matched: number;
  entries: CatalogEntry[];
  categories: Record<string, number>;
  generated_at: string | null;
}

export interface InspectResult {
  entry: CatalogEntry;
  sha: string;
  agent: boolean;
  desktop: boolean;
  warnings: string[];
}

/** One question of a clarify ask. Hermes' clarify tool asks 1-5 at once ("interview"); `qid` is its id. */
export interface ClarifyQuestion {
  qid: string;
  question: string;
  choices?: string[];
  /** More than one choice may be picked; the answer is then a JSON array of labels. */
  multi_select?: boolean;
}

/** Per-question answers of an interview: the text (or JSON array for multi-select), null = skipped. */
export type ClarifyAnswers = Record<string, string | null>;

export interface ModelInfo {
  /** Release date ("YYYY-MM-DD") from Hermes' models.dev cache, when known. */
  released?: string;
  /** Display name from Hermes' models.dev cache, when known. */
  name?: string;
}

export interface ModelProvider {
  slug: string;
  name: string;
  models: string[];
  /** The provider as a bot's backup chain compares it (Hermes' `normalize_provider`, BOUNDARY rule 71). */
  id?: string;
  /** Release date and catalog name per model from Hermes' models.dev cache. */
  info?: Record<string, ModelInfo>;
}

export interface ModelCurrent {
  model: string;
  provider: string;
  reasoning: string;
  /** The level the route actually sends (Hermes' `reasoning_effort_wire`; it clamps `ultra` to `max` on most routes):
   *  the pick itself when sent verbatim, "" or absent when Hermes does not say. */
  reasoning_wire?: string;
}

/** `bots.ready`: Hermes' own readiness probe for a bot (`setup.runtime_check`). `unknown`: the gateway could not say
 *  (an older Hermes, or still checking), which the chat treats as ready. */
export interface BotReady {
  ok: boolean;
  provider: string;
  model: string;
  error: string;
  unknown?: boolean;
  limited?: boolean;
}

export interface ModelOptions {
  providers: ModelProvider[];
  current: ModelCurrent;
  /** "none" plus the levels the bot's route really sends (Hermes' `route_supported_efforts`), in Hermes' order. */
  reasoning_levels: string[];
}

// ---- requests -------------------------------------------------------------------------------

export interface ComponentUpdate {
  installed: string | null;
  available: string | null;
  source: "installer" | "npm" | "source" | "bundled" | "standalone" | "unknown";
  status: "missing" | "unsupported" | "disabled" | "failed" | "unchecked" | "current" | "available";
}

export interface HelloResult {
  bridge: "real" | "mock";
  version: string;
  hermes: { home: string; version?: string };
}

export interface ChatOpenResult {
  session_id: string;
  /** Only a local Bot Chat with an existing Persistent Mode record needs a restore read. */
  persistent?: boolean;
  /** Hint for opted-in natural commands. The bridge always checks the actual profile. */
  persistent_natural?: boolean;
  messages: Msg[];
  running: boolean;
  /** Completed work in the running turn only. A label is a hint, never a step or a verdict. */
  active_work?: WorkLog;
  active_label?: string;
  /** Running notify/watch background processes still owned by this session (BOUNDARY rule 100). */
  bg_waiting?: number;
  /** Turns of this chat Hermes lost in a restart: the chat is paused until they are discarded. */
  lost?: LostTurn[];
  model: string;
  provider: string;
  reasoning: string;
  /** As ModelCurrent's: what the route sends for `reasoning`. */
  reasoning_wire?: string;
  /** A thread's open only (`thread.open`, `thread.create`): the levels that thread's own route sends. The main
   *  chat's are `models.options`'. */
  reasoning_levels?: string[];
}

/** A Hermes chat the bridge created in a picked folder (SESSIONS > oh-my-hermes). */
export interface FolderOpenResult {
  session: string;
  /** Hermes' stored id of that session: what `folder.resume` takes after a restart (an older bridge sends none). */
  stored?: string;
  /** False when omher's folder chat record could not be written: `folder.resume` will refuse it after a restart,
   *  so the row is not attached again by itself (an older bridge sends none). */
  recorded?: boolean;
  cwd: string;
  model: string;
  provider: string;
  reasoning: string;
}

/** A folder chat `folder.open` made before a restart, attached again (`folder.resume`): its messages come back. */
export interface FolderResumeResult extends FolderOpenResult {
  stored: string;
  messages: Msg[];
  running: boolean;
  /** Turns of this folder chat Hermes lost in a restart (as `chat.open`'s). */
  lost?: LostTurn[];
}

/** oh-my-her's own separate read-only KakaoTalk companion session (`her.open`). */
export interface HerOpenResult extends ChatOpenResult {
  session: string;
}

/** Rule 121: Hermes' secure prompts, by the name of its server->client request. */
export type SecureKind = "vault.save_login" | "vault.code" | "vault.unlock_prompt" | "secret" | "sudo";

/** What a secure card may say. The site is Hermes' own reading of the page's address; no value is ever here. */
export interface SecureAskFields {
  kind: SecureKind;
  /** The site's address and its host, in ASCII (an international name as punycode). */
  origin?: string;
  host?: string;
  /** Only for an international name: the letters it is read as. */
  reads_as?: string;
  /** Words the bot or a skill wrote. Shown as theirs. */
  words?: string;
  /** The password manager to unlock. */
  name?: string;
  /** The key a skill needs, and that skill. */
  env_var?: string;
  skill?: string;
  /** The command sudo would run. */
  command?: string;
  /** Seconds Hermes still waits; absent when this bridge does not know when the prompt was raised. */
  left_s?: number;
  /** A phone page may not answer it. */
  computer_only?: true;
}

export interface SwarmParams {
  action: "list" | "get" | "start" | "message" | "retry" | "cancel" | "resume";
  run?: string;
  ticket?: string;
  text?: string;
  bots?: string[];
  key?: string;
  assignee?: string;
}

export interface SuggestionProfileState {
  /** Registered host id, or `local` for this computer. */
  host: string;
  profile: string;
  /** null is unset, not an explicit off. */
  configured: boolean | null;
  effective: boolean;
  writable: boolean;
  revision: string;
  /** Readback is from separate config process, not the running gateway. */
  runtime_verified: false;
}

/** op name -> { params, result }. `bot` is always the profile name. `session` (optional) names a folder chat
 *  the bridge created with `folder.open`; without it an op acts on the bot's main chat. `id` is the frame's
 *  own request id, so no op takes a param named `id` (accounts use `account`). */
export interface OpMap {
  "swarm.control": {
    params: SwarmParams;
    result: { runs?: import("../swarm/types").SwarmSummary[]; run?: import("../swarm/types").SwarmRun };
  };
  hello: { params: Record<string, never>; result: HelloResult };
  "updates.component": { params: { component: "omh" | "hermes"; mode: "inspect" | "manual" | "background" }; result: ComponentUpdate };
  "bots.list": { params: Record<string, never>; result: { bots: Bot[] } };
  "suggestion.profile.get": { params: { bot: string }; result: SuggestionProfileState };
  "suggestion.profile.set": {
    params: { bot: string; enabled: boolean; expected: string; confirmed: true };
    result: SuggestionProfileState;
  };
  "chat.open": { params: { bot: string; existing_only?: boolean }; result: ChatOpenResult };
  /** `reply_to` = an elsewhere session id: the bridge adds that thread as context for the bot.
   *  omher posts nothing. */
  /** `queued`: a held message (steer queue); a still-busy Hermes runs it after its current work, never steers it. */
  /** `paused`: Hermes keeps the message in its queue behind a turn it lost, and runs it once that turn is discarded. */
  "chat.send": {
    params: {
      bot: string;
      text: string;
      session?: string;
      reply_to?: string;
      message_reply?: MessageReply;
      queued?: boolean;
      attachment_ids?: string[];
      voice_turn?: boolean;
      surface?: "voice-live";
      voice_context?: string;
      interrupted?: boolean;
      /** False disables automatic `omher-thread` / `omher-thread-route` splitting for this main-chat send (default true). */
      auto_thread?: boolean;
    };
    result: { input_id: string; admission_key?: string; paused?: boolean; reset?: boolean; rewound?: boolean; session_id?: string; target_session_id?: string };
  };
  /** Local Bot Chat or thread (rule 134). Only writes include yolo and the opaque conversation from the read. */
  "chat.approval_mode": {
    params: { bot: string; session: string; thread?: true; yolo?: boolean; conversation?: string };
    result: { yolo: boolean; profile: "manual" | "smart" | "off"; conversation: string };
  };
  /** Only the local, visible Bot Chat composer drives persistent work (rule 108). */
  "chat.persistent": {
    params: {
      bot: string;
      session: string;
      action: "input" | "status" | "tick" | "pause" | "resume" | "stop" | "leave";
      text?: string;
      ticket?: string;
      busy?: boolean;
    };
    result: {
      handled: boolean;
      state?: "idle" | "armed" | "active" | "waiting" | "paused" | "stopped" | "done" | "unavailable";
      line?: string;
      ticket?: string;
      input_id?: string;
      admission_key?: string;
    };
  };
  "chat.interrupt": { params: { bot: string; session?: string }; result: Record<string, never> };
  /** Acknowledge the chat's lost turns (Hermes' `prompt.resolve_unknown`): never re-run, and what waits behind runs. */
  "chat.discard": { params: { bot: string; session?: string }; result: { discarded: number } };
  /** Steer the main chat's running turn (Hermes' `session.steer`): `queued` = taken, `rejected` = not (no turn runs,
   *  or Hermes refused). The bridge never sends a refused steer another way. */
  /** queued = taken; rejected = no agent saw it (safe to send normally); uncertain = may already be with the agent */
  "chat.steer": { params: { bot: string; text: string; session?: string; auto_thread?: boolean }; result: { status: "queued" | "rejected" | "uncertain" } };
  /** `/usage` or `/status` typed while the chat's turn runs: Hermes' `slash.exec` runs it at once, beside the turn; its
   *  answer comes as `command.output` (rule 48). */
  "chat.command": { params: { bot: string; text: string; session?: string }; result: Record<string, never> };
  /** Non-blocking `/btw` side-question via Hermes `prompt.btw` (rule 86). */
  "chat.btw": { params: { bot: string; text: string; session?: string }; result: { task_id: string } };
  /** Fork a bridge-owned chat via canonical Hermes `session.mutate` (`operation: "branch"`, rule 86). */
  "chat.branch": {
    params: { bot: string; title?: string; name?: string; through_message_id?: number; session?: string };
    result: { session_id: string; stored_session_id: string; title: string; message_count: number };
  };
  /** Compact a bridge-owned chat via canonical Hermes `session.mutate` (`operation: "compress"`, rule 86). */
  "chat.compress": { params: { bot: string; session?: string }; result: { output: string } };
  /** Reset a bridge-owned chat to a fresh conversation via canonical Hermes `session.mutate` (`operation: "reset"`, rule 86). */
  "chat.reset": {
    params: { bot: string; session?: string };
    result: { session_id: string; target_session_id: string; previous_target_session_id: string };
  };
  /** Live context & prompt-cache breakdown via Hermes `session.context_breakdown` (rule 86). */
  "session.context": {
    params: { bot: string; session?: string };
    result: {
      model: string;
      context_used: number;
      context_max: number;
      context_percent: number;
      estimated_total: number;
      categories: { name: string; tokens: number; percent: number }[];
      prompt_cache: {
        tier: string;
        confidence: string;
        warming_off: boolean;
        ttl_seconds: number | null;
        reason: string;
      } | null;
    };
  };
  /** Shadow-git rollback checkpoints, diff & confirm-gated restore (rule 86). */
  "rollback.list": {
    params: { bot: string; session?: string };
    result: {
      enabled: boolean;
      checkpoints: { hash: string; label: string; ts: number | string | null }[];
      undo_hint: string;
    };
  };
  "rollback.diff": {
    params: { bot: string; hash: string; session?: string };
    result: { stat: string; diff: string };
  };
  "rollback.restore": {
    params: { bot: string; hash: string; file_path?: string; all?: boolean; session?: string };
    result: {
      success: boolean;
      restored_to: string;
      reason: string;
      restored_files: string[];
      history_removed: number;
      error: string;
    };
  };
  /** Live subagent inspector: list, bounded tail, steer & interrupt (rule 86). */
  "subagents.list": {
    params: { bot: string; session?: string };
    result: {
      subagents: {
        subagent_id: string;
        goal: string;
        status: string;
        model: string;
        last_tool: string;
        tool_count: number;
        accepting_steer: boolean;
      }[];
    };
  };
  "subagents.tail": {
    params: { bot: string; subagent_id: string; session?: string };
    result: { subagent_id: string; available: boolean; text: string; truncated: boolean };
  };
  "subagents.steer": {
    params: { bot: string; subagent_id: string; text: string; session?: string };
    result: { status: string; subagent_id: string };
  };
  "subagents.interrupt": {
    params: { bot: string; subagent_id: string; session?: string };
    result: { found: boolean; subagent_id: string };
  };
  /** Profile-wide live subagent/process roster via Hermes `subagent.roster` (rule 91). */
  "subagents.roster": {
    params: { bot: string };
    result: {
      supported: boolean;
      sessions: { session_id: string; active_children: number; active_processes: number }[];
    };
  };
  /** Profile-wide delegation tree, spawn limits, and pause switch via Hermes `delegation.*` (rule 91). */
  "delegation.status": {
    params: { bot: string };
    result: {
      supported: boolean;
      paused: boolean;
      max_spawn_depth: number;
      max_concurrent_children: number;
      active: {
        subagent_id: string;
        parent_id: string | null;
        depth: number;
        goal: string;
        delegation_id: string | null;
        model: string;
        status: string;
        tool_count: number;
        started_at: number | null;
      }[];
    };
  };
  "omh.delegated_fast": {
    params: { scope: "global" | "bot" | "session"; bot?: string; session?: string; expected?: string; choice?: "inherit" | "on" | "off" };
    result: { choice: "inherit" | "on" | "off"; enabled: boolean; source: "global" | "bot" | "session" | "default" };
  };
  "delegation.pause": {
    params: { bot: string; paused: boolean };
    result: { supported: boolean; paused: boolean };
  };
  "approval.respond": {
    /** `include`: the `index` of each job to keep, on an allow of a card that lists `jobs`; refused on any other. */
    params: { bot: string; request_id: string; choice: ApprovalChoice; session?: string; include?: number[] };
    result: Record<string, never>;
  };
  /** One answer (`answer`) for a single question, or every answer of an interview at once (`answers`). */
  "clarify.respond": {
    params: { bot: string; request_id: string; answer?: string; answers?: ClarifyAnswers; session?: string };
    result: Record<string, never>;
  };
  /** Rule 124: the logins and password managers of a running bot. It never starts the bot, and no answer holds a secret. */
  "logins.list": { params: { bot: string; browser_ok?: boolean }; result: LoginsAnswer };
  "logins.add": { params: { bot: string; address: string; identifier: string; password: string; otp?: string; label?: string }; result: Record<string, never> };
  /** Only what changes. A changed address or username needs `password` too and drops the 2FA key; `otp: ""` removes it. */
  "logins.update": {
    params: { bot: string; login: string; revision: number; site: string; address?: string; identifier?: string; password?: string; otp?: string; label?: string };
    result: Record<string, never>;
  };
  "logins.remove": { params: { bot: string; login: string }; result: { removed: boolean } };
  /** Read from the bot's own chat history, also while it is off. It is history, not proof. */
  "logins.used": { params: { bot: string }; result: { rows: LoginUse[] } };
  "managers.set": { params: { bot: string; name: string; enabled: boolean }; result: Record<string, never> };
  "managers.unlock": { params: { bot: string; name: string; password: string }; result: Record<string, never> };
  "managers.lock": { params: { bot: string; name: string }; result: Record<string, never> };
  /** Rule 126: the model providers that take a key. It needs no running bot; the two changes do. */
  "keys.models": { params: { bot: string }; result: { bot: string; rows: KeyProvider[] } };
  /** `seen`: the row's `address` and the origins of its `sites`, as the page showed them. Hermes writes the key and then
   *  asks the provider for its models with it; omher does not learn what the provider said. */
  "keys.model_set": { params: { bot: string; provider: string; key: string; seen: string[] }; result: Record<string, never> };
  /** Every key of the provider and its account sign-in. */
  "keys.model_remove": { params: { bot: string; provider: string }; result: Record<string, never> };
  /** Rule 127: the apps in a bot's settings and whether each has a key. It needs no running bot; the two changes do. */
  "apps.keys": { params: { bot: string }; result: { bot: string; rows: AppKey[] } };
  /** Hermes connects to the app by itself soon after, with the key when there is one. */
  "apps.add": { params: { bot: string; name: string; address: string; key?: string }; result: Record<string, never> };
  "apps.key_set": { params: { bot: string; name: string; key: string; seen: string }; result: Record<string, never> };
  /** Keep one picked answer of an open ask before Submit (null: taken back). It never submits the ask. `rev` is the
   *  revision of the pick the page has; not `saved`: another page changed it since, and `answer` is that newer pick. */
  "clarify.save": {
    params: { bot: string; request_id: string; question_id: string; answer: string | null; rev: number; session?: string };
    result: { saved: boolean; rev: number; answer?: string | null };
  };
  /** Rule 92: declare (or withdraw with mode "off" / null) this computer on Hermes v1.0.0 gateways. */
  "device.declare": {
    params: { bot?: string; device: DeviceDeclaration | null };
    result: DeviceDeclareResult;
  };
  /** Rule 121: this page is a secure context and draws the secure cards. Sent on every new socket, before a chat is opened. */
  "secure.ready": { params: Record<string, never>; result: Record<string, never> };
  /** Rule 121: only the web server's own push watcher may send it, never a page: whether a push service took the notice of
   *  one login or code prompt, so that the prompt waits for the phone (`accepted`), or is declined when no page is open. */
  "secure.hold": {
    params: { bot: string; request_id: string; kind: SecureKind; session?: string; accepted: boolean };
    result: { held: boolean };
  };
  /** Rule 121: the one op that carries a login (`identifier` and `password`), or a code, key or password (`value`). It
   *  goes into Hermes' response and nowhere else, and it is never sent again. `decline` alone answers "no". */
  "secure.respond": {
    params: {
      bot: string;
      request_id: string;
      kind: SecureKind;
      session?: string;
      decline?: true;
      value?: string;
      identifier?: string;
      password?: string;
    };
    /** `unconfirmed`: written to Hermes, which did not say it took it (the link dropped). */
    result: { status: "taken" | "declined" | "unconfirmed" };
  };
  /** Rule 92: answer one pending server->client `device.*` ask from the local Rust authority / user. */
  "device.respond": {
    params: {
      bot: string;
      request_id: string;
      result?: Record<string, unknown>;
      error?: DeviceRpcError;
    };
    result: DeviceRespondResult;
  };
  "folder.open": { params: { bot: string; cwd: string }; result: FolderOpenResult };
  "folder.close": { params: { bot: string; session: string }; result: Record<string, never> };
  /** Only a session the bridge made for that folder (its saved title `omher · <folder name>`); any other: not_found. */
  "folder.resume": { params: { bot: string; cwd: string; stored: string }; result: FolderResumeResult };
  /** oh-my-her's dedicated read-only KakaoTalk chat session, separate from the bot's main chat and threads. */
  "her.open": { params: { bot: string }; result: HerOpenResult };
  "elsewhere.list": { params: { bot: string; snapshot?: string }; result: { sessions: Away[] } };
  "routines.list": { params: { bot: string }; result: { routines: Routine[] } };
  /** Tasks › Linear: whether the bot's config has a Linear MCP server (read from its config.yaml; rule 33). */
  "tasks.linear": { params: { bot: string }; result: { configured: boolean; server: string } };
  /** Every bot's cron jobs, each tagged with its bot (read from files; no gateway). */
  "automations.list": { params: Record<string, never>; result: { automations: Automation[] } };
  /** Read-only multi-profile Hermes cron proof: OMH's `omh hermes cron-proof` through rule 43's runner (BOUNDARY
   *  rule 95). Takes nothing from the page. */
  "automations.proof": { params: Record<string, never>; result: CronProofRead };
  /** These four go through the bot's own `cron.manage` (add, pause, resume, remove) and nothing else. `deliver` is
   *  the bot's own chat (`bot-chat:<bot>`) or left out (where the job was made). */
  "automations.add": {
    params: { bot: string; name: string; schedule: string; prompt: string; deliver?: string };
    result: { job: string; name: string };
  };
  "automations.pause": { params: { bot: string; job: string }; result: { job: string } };
  "automations.resume": { params: { bot: string; job: string }; result: { job: string } };
  "automations.remove": { params: { bot: string; job: string }; result: { job: string } };
  /** Cron Inbox list and read-state toggle via Hermes `inbox.list` / `inbox.read` (rule 87). */
  "inbox.list": {
    params: { bot: string; limit?: number };
    result: {
      items: {
        session_id: string;
        job_id: string;
        job_name: string;
        delivered_at: number;
        preview: string;
        unread: boolean;
        running: boolean;
      }[];
      unread_count: number;
    };
  };
  "inbox.read": { params: { bot: string; session_id: string; read?: boolean }; result: { ok: boolean } };
  /** Hosted multi-bot rooms via Hermes `groups.*` (rule 87, rule 89). */
  "rooms.list": {
    params: { bot: string };
    result: {
      /** origin (BOUNDARY rule 98): "omher" for a room omher made, "elsewhere" for one Hermes made after omher's record
       *  began that the record does not hold; absent (unknown: shown as always) when omher has no readable record, or
       *  for a room made before the record began or with no creation time. */
      rooms: { room_id: string; name: string; members: string[]; disbanded: boolean; revision?: number; updated_at?: number; origin?: "omher" | "elsewhere" }[];
      seatable?: string[];
      can_edit_members?: boolean;
    };
  };
  "rooms.create": {
    params: { bot: string; name: string; members: string[] };
    result: { room_id: string; name: string; members: string[] };
  };
  "rooms.state": {
    params: { bot: string; room_id: string };
    result: {
      room_id: string;
      name: string;
      revision?: number | null;
      members: string[];
      room_members?: { member_id: string; profile: string; handle: string; display_name: string }[];
      context?: { purpose: string; notes: string; routing: string; lead_member_id: string };
      routing_modes?: string[];
      driver_status: string;
      member_activity?: {
        member_id: string;
        profile: string;
        display_name: string;
        status: string;
        round_index?: number;
        started_at?: number;
        progress_at?: number;
        tool?: string;
      }[];
      max_rounds?: number | null;
      max_continues?: number | null;
      last_error?: string | null;
      pending_actions_count?: number;
      pending_actions?: {
        kind: string;
        member_id: string;
        display_name: string;
        task_id: string;
        execution_generation: number;
        request_id?: string;
        /** An approval's own words, never cut (`reason` is Hermes' `why`). A retry row has none of them. */
        command?: string;
        description?: string;
        reason?: string;
        /** It lists several scheduled jobs, which Hermes takes no allow for from a room, or has neither command nor description. */
        deny_only?: boolean;
      }[];
      change_events?: boolean;
    };
  };
  "rooms.log": {
    params: { bot: string; room_id: string; since_seq?: number; limit?: number };
    result: {
      events: {
        seq: number;
        event_id?: string;
        thread_id?: string;
        discussion_event_id?: string;
        sender: string;
        profile?: string;
        actor_kind?: string;
        actor_id?: string;
        created_at?: number;
        kind: string;
        text: string;
        member_ids?: string[];
        member_id?: string;
        error?: string;
        reason?: string;
        status?: string;
        passed?: boolean;
        round_index?: number;
        attachments?: {
          attachment_id: string;
          name: string;
          mime: string;
          kind: string;
          size_bytes: number;
        }[];
      }[];
      cursor?: number;
      latest_seq: number;
      has_more: boolean;
    };
  };
  "rooms.send": {
    params: {
      bot: string;
      room_id: string;
      text: string;
      thread_id?: string;
      attachments?: {
        attachment_id: string;
        name: string;
        mime: string;
        kind: string;
        size_bytes: number;
      }[];
    };
    result: { accepted: boolean; driver_started: boolean };
  };
  "rooms.stop": { params: { bot: string; room_id: string }; result: { cancelled: boolean } };
  "rooms.rename": { params: { bot: string; room_id: string; name: string }; result: { room_id: string; name: string } };
  "rooms.disband": { params: { bot: string; room_id: string }; result: { disbanded: boolean } };
  "rooms.context": {
    params: {
      bot: string;
      room_id: string;
      purpose?: string;
      notes?: string;
      routing?: "everyone" | "auto" | "lead";
      lead_member_id?: string;
    };
    result: { purpose: string; notes: string; routing: string; lead_member_id: string };
  };
  "rooms.continue": {
    params: { bot: string; room_id: string; discussion_event_id: string };
    result: { continued: boolean };
  };
  /** Atomically edit an idle hosted room's members without losing history via `groups.members.update` (rule 89). */
  "rooms.update_members": {
    params: { bot: string; room_id: string; expected_revision: number; members: string[] };
    result: {
      room_id: string;
      name: string;
      revision: number;
      members: string[];
      room_members: { member_id: string; profile: string; handle: string; display_name: string }[];
    };
  };
  "rooms.approve": {
    params: {
      bot: string;
      room_id: string;
      member_id: string;
      task_id: string;
      execution_generation: number;
      choice: "once" | "deny";
      request_id: string;
    };
    result: { approved: boolean };
  };
  "rooms.retry": {
    params: { bot: string; room_id: string; task_id: string; member_id?: string; execution_generation?: number };
    result: { retried: boolean };
  };
  "rooms.discard": {
    params: { bot: string; room_id: string; task_id: string; member_id?: string; execution_generation?: number };
    result: { discarded: boolean };
  };
  "rooms.attachUpload": {
    params: { bot: string; room_id: string; name: string; mime: string; kind?: string; data_base64: string };
    result: { attachment_id: string; name: string; mime: string; kind: string; size_bytes: number };
  };
  "rooms.attachDownload": {
    params: { bot: string; room_id: string; event_id: string; attachment_id: string };
    result: { attachment_id: string; name: string; mime: string; data_base64: string };
  };
  /** Bot Desktop virtual display status and preview thumbnail via Hermes `display.*` (rule 87). */
  "display.status": {
    params: { bot: string };
    result: { supported: boolean; installed: boolean; running: boolean; geometry: string; display: string; blocker: string };
  };
  "display.thumbnail": { params: { bot: string }; result: { data_url: string; suppressed: boolean } };
  /** Read-only OMH static risk audit for an installed plugin folder (rule 87). */
  "plugins.audit": {
    params: { bot: string; name: string };
    result: { name: string; risk_categories: string[]; hook_count: number; isolation: string };
  };
  /** Read-only per-bot skill inventory with estimated token weight and lock state (rule 87). */
  "skills.detail": {
    params: { bot: string };
    result: { skills: { name: string; description: string; est_tokens: number; locked: boolean; source: string }[] };
  };
  /** The bot's installed plugins, through its own `plugins.manage list`. */
  "plugins.list": { params: { bot: string }; result: { plugins: PluginRow[] } };
  /** The curated catalog from the profile's cache file (read-only), official tier first. */
  "plugins.catalog": {
    params: { bot: string; query?: string; category?: string; limit?: number };
    result: CatalogResult;
  };
  /** Hermes reads the catalog entry at its pin (installs nothing); `sha` goes back with `plugins.install`. Only a
   *  name the catalog cache lists is accepted: no Git URL, no `owner/repo`. */
  "plugins.inspect": { params: { bot: string; catalog_name: string }; result: InspectResult };
  "plugins.install": {
    params: { bot: string; catalog_name: string; inspected_sha: string };
    result: { name: string; enabled: boolean; restart_required: boolean; warnings: string[]; missing_env: string[] } & PluginLoad;
  };
  "plugins.toggle": { params: { bot: string; key: string; enable: boolean }; result: { name: string; restart_required: boolean } & PluginLoad };
  "plugins.update": {
    params: { bot: string; name: string };
    result: { name: string; unchanged: boolean; restart_required: boolean } & PluginLoad;
  };
  /** Hermes' own `reload-plugins` on the bot's gateway: restarts nothing, interrupts nothing. */
  "plugins.reload": { params: { bot: string; name?: string }; result: { load: "live" | "restart" | "failed"; line?: string; missing?: string[]; restart_bot?: string } };
  /** Hermes' own `hermes -p <gateway> gateway restart` of the process that serves `bot` (`--yes` only with
   *  `interrupt`, right after a refusal); ok names every bot that went down with it. */
  "bots.restart": { params: { bot: string; interrupt?: boolean }; result: RestartResult };
  /** Which gateway process serves `bot` and every bot that restarts with it. */
  "bots.restart_scope": { params: { bot: string }; result: RestartScope };
  /** A forwarded peer's hello and bots.list, for the confirm card; attaches nothing. */
  "peers.probe": { params: { url: string; label?: string }; result: PeerProbe };
  /** The shell's link to a peer is up: its bots join bots.list as `<peer>:<name>`. */
  "peers.attach": { params: { peer: string; label: string; host: string; url: string }; result: { peer: string; bots: Bot[] } };
  "peers.detach": { params: { peer: string }; result: Record<string, never> };
  "plugins.remove": { params: { bot: string; name: string }; result: { name: string } };
  /** Hermes' MCP catalog with each entry's state for `bot`, and its integration skills (files only). */
  "apps.list": { params: { bot: string }; result: { catalog: boolean; read: boolean; hidden: number; apps: AppRow[]; skills: AppSkill[] } };
  /** `hermes -p <bot> mcp install <name>`, `mcp login <name>` (Hermes' own browser sign-in) and `mcp remove <name>`:
   *  a name from the catalog (install) or the bot's config (login, remove) just read, one run at a time per bot. */
  "apps.install": { params: { bot: string; name: string }; result: AppRun };
  "apps.login": { params: { bot: string; name: string }; result: AppRun };
  "apps.remove": { params: { bot: string; name: string }; result: AppRun };
  /** What one source says about one bot's services (Settings › Connections, rule 122). Facts only: the page decides the
   *  state. `fresh` reads again. Refused to a phone. */
  "connections.status": { params: { bot: string; source: ConnectionSource; fresh?: boolean }; result: ConnectionsAnswer };
  /** Live MCP server runtime status, tool probe, and gateway reload via Hermes 1.0.0+ RPCs (rule 90). */
  "mcp.status": { params: { bot: string }; result: McpStatusResult };
  "mcp.test": { params: { bot: string; name: string; refresh?: boolean }; result: McpTestResult };
  "mcp.reload": { params: { bot: string; confirm?: boolean }; result: McpReloadResult };
  /** Computer use (BOUNDARY rule 52): the driver and OS permissions, read through Hermes' own
   *  `hermes -p default computer-use permissions status --json`. */
  "computer.status": { params: Record<string, never>; result: ComputerStatus };
  /** A bot's `computer_use` switch as a new session gets it: its gateway's `profiles.describe` (a gateway omher is
   *  attached to only), off with why `disabled` when the profile's `agent.disabled_toolsets` names it. */
  "computer.bot": {
    params: { bot: string };
    /** `code_focus`: the profile's `agent.coding_context` is `focus`, so its chats in a code folder use Hermes'
     *  coding tool set, which leaves computer use out. */
    result: { state: ComputerSwitch; why: "" | "offline" | "unread" | "disabled"; code_focus: boolean };
  };
  /** `hermes -p <bot> tools enable|disable computer_use`, then the switch read back. Only the bot and on/off go out. */
  "computer.toggle": { params: { bot: string; on: boolean }; result: ComputerToggle };
  /** `hermes -p default computer-use install`, then "This computer" read again. */
  "computer.install": { params: Record<string, never>; result: ComputerDriverRun };
  /** macOS: `hermes -p default computer-use permissions grant` (macOS' own dialog), then "This computer" read again. */
  "computer.grant": { params: Record<string, never>; result: ComputerDriverRun };
  /** Hermes' saved machines (BOUNDARY rule 105): `hermes -p default machines list --json`, after one
   *  `machines --help` that says this Hermes has the command (1.0.5+). */
  "machines.list": { params: Record<string, never>; result: HermesMachines };
  /** Let Hermes' agent run tools on one SSH machine, or stop it: `machines add <label> <host[:port]> [--key] --no-test`
   *  when Hermes does not have it yet, then `machines allow <label>`; or `machines deny <label>`. Read back after. */
  "machines.set": {
    params: { label: string; host: string; port?: number; key?: string; on: boolean };
    result: HermesMachineSet;
  };
  /** Voice (BOUNDARY rule 54): whether this Hermes takes voice, and what the bot's `config.yaml` names for speech. */
  "voice.info": { params: { bot?: string }; result: VoiceInfo };
  "genui.component": { params: { bot: string; key: string }; result: { card: GenuiTaskCard | null } };
  /** A recording to the bot's own Hermes (`POST /api/audio/transcribe` on its gateway's loopback listener). Only the
   *  bot (or default local bot), the bytes, their type, and optional prompt_hint / tidy go out; the bridge picks the
   *  address, the path and the ticket. */
  "voice.transcribe": {
    params: { bot?: string; data_base64: string; mime: string; prompt_hint?: string; tidy?: boolean };
    result: { transcript: string; provider: string; tidied?: boolean };
  };
  /** Part `part` of an answer's text, read by the bot's own Hermes (`POST /api/audio/speak`); the bridge splits the
   *  text, so the page sends the same text with each part number. */
  "voice.speak": { params: { bot?: string; text: string; part: number }; result: VoiceSpeech };
  /** Realtime voice (BOUNDARY rule 99): mode & GPT-Live readiness (`GET /api/audio/voice-live/status`). */
  "voice.live_status": { params: { bot: string }; result: VoiceLiveStatus };
  /** Exchange WebRTC SDP offer for a GPT-Live SDP answer (`POST /api/audio/voice-live/session`); OpenAI key stays on Hermes. */
  "voice.live_session": {
    params: { bot: string; sdp: string; history?: VoiceLiveHistoryMessage[]; expected?: LiveExpectation };
    result: VoiceLiveSessionResult;
  };
  /** Warm up or release Hermes' local STT/TTS engine (`POST /api/audio/{stt,tts}-lease`). */
  "voice.lease": {
    params: { bot: string; kind: "stt" | "tts"; lease: string; active: boolean };
    result: { supported: boolean; active: boolean; warning?: "failed" | "missing_msvcp" };
  };
  /** Persist `voice.voice_chat_mode`, or, with `setting`, only the chosen GPT-Live preference. */
  "voice.set_mode": { params: { bot: string; mode: VoiceChatMode; setting?: LiveSetting }; result: VoiceLiveStatus };
  /** Live STT loopback WebSocket relay (`/api/audio/transcribe-stream`). */
  "voice.stt.start": { params: { bot: string; sample_rate: number }; result: { stream_id: string } };
  "voice.stt.chunk": { params: { bot: string; stream_id: string; data_base64: string }; result: Record<string, never> };
  "voice.stt.stop": { params: { bot: string; stream_id: string }; result: Record<string, never> };
  "voice.stt.cancel": { params: { bot: string; stream_id: string }; result: Record<string, never> };
  /** Live TTS loopback WebSocket relay (`/api/audio/speak-stream`). */
  "voice.tts.start": { params: { bot: string }; result: { stream_id: string } };
  "voice.tts.feed": { params: { bot: string; stream_id: string; text: string }; result: { cut?: boolean } };
  "voice.tts.finish": { params: { bot: string; stream_id: string }; result: Record<string, never> };
  "voice.tts.stop": { params: { bot: string; stream_id: string }; result: Record<string, never> };
  /** Hermes Cloud machines via the local default Hermes gateway loopback API (BOUNDARY rule 88). */
  "cloud.machines": { params: Record<string, never>; result: CloudMachinesResult };
  "cloud.refresh": { params: { account_id?: string }; result: CloudMachinesResult };
  "cloud.start": { params: { agent_id: string; account_id?: string }; result: CloudStartResult };
  "cloud.connect": { params: { agent_id: string; account_id?: string }; result: CloudConnectResult };
  /** The official ACP registry (BOUNDARY rule 94): one pinned HTTPS read, cached a day, served offline. Nothing in it
   *  is ever run. */
  "acp.registry": { params: { refresh?: boolean }; result: AcpRegistryResult };
  /** One registry agent's icon from the same pinned host, sanitized and cached. */
  "acp.icon": { params: { agent: string }; result: AcpRegistryIcon };
  /** A bot's backup models (BOUNDARY rule 71), read from its config.yaml: provider and model of each, nothing else. */
  "fallback.get": { params: { bot: string }; result: BackupChain };
  /** `hermes -p <bot> config set fallback_providers <list>` with the whole new list (empty clears it), then read back.
   *  `base`: the list the page read and built `chain` from; when the bot's config holds another one now (changed
   *  elsewhere) the bridge refuses with `changed` and runs nothing. */
  "fallback.set": { params: { bot: string; chain: { provider: string; model: string }[]; base: { provider: string; model: string }[] }; result: BackupSet };
  /** How long a bot's question waits for an answer (BOUNDARY rule 123), read from its config.yaml. */
  "clarify.limit": { params: { bot: string }; result: ClarifyLimit };
  /** `hermes -p <bot> config set agent.clarify_timeout <seconds>`, then read back. 0: no limit. Refused (`older_key`)
   *  while the older `clarify.timeout` counts. */
  "clarify.limit_set": { params: { bot: string; seconds: 90 | 300 | 900 | 0 }; result: ClarifyLimitSet };
  "chat.speed": {
    params: { bot: string; session?: string; expected: string; model: string; provider: string; ticket?: string; value?: string };
    result: { value: string; options: string[]; ticket: string };
  };
  "models.options": { params: { bot: string }; result: ModelOptions };
  /** Can the bot answer (read-only)? With `provider` (openai-codex, anthropic or nous) the strict check for it. */
  "bots.ready": { params: { bot: string; provider?: string }; result: BotReady };
  "chat.set_model": {
    params: { bot: string; restore_default?: boolean; model?: string; provider?: string; reasoning?: string; session?: string };
    /** `reasoning_levels`: the levels the route the chat now runs on sends (absent from an older bridge). */
    result: ModelCurrent & { reasoning_levels?: string[]; restore?: "inherited" | "busy" | "pending" | "partial" | "refused" | "unconfirmed" } & (
      | { status?: never }
      | { status: "deferred"; request_id: string; target_model: string; target_provider: string }
    );
  };
  /** Display name only; "" goes back to the profile's own name. The profile id never changes. */
  "bots.rename": { params: { bot: string; name: string }; result: { display_name: string } };
  "bots.avatar": { params: { bot: string }; result: { rev: number | null; data: string | null } };
  "bots.set_avatar": {
    params: { bot: string; data?: string; clear?: boolean };
    result: { avatar_rev: number | null };
  };
  "bots.info": { params: { bot: string }; result: BotInfo };
  /** The bot page's persona and memory files, read-only (BOUNDARY rule 42); a bot on another computer is read there. */
  "bots.page": { params: { bot: string }; result: BotPage };
  /** Every local bot's messaging platforms through OMH's read-only `omh hermes platforms` (BOUNDARY rule 43), and each
   *  attached computer's as its own bridge read them (rule 45); `fresh` asks this computer again unless the last
   *  answer is under two seconds old, and never reaches a peer. */
  "bots.platforms": { params: { fresh?: boolean }; result: PlatformsRead };
  /** OMH's bot templates for Add bot's gallery: rule 43's `omh` runner, its `bot_templates` read (BOUNDARY rule 44). */
  "bots.templates": { params: Record<string, never>; result: BotTemplates };
  /** Add bot › Create: Hermes' own `hermes -p default profile create <name> --no-alias [--isolated-auth]
   *  [--description <role>]` on this computer (BOUNDARY rule 44). */
  "bots.create": { params: { name: string; description?: string; isolated_auth?: boolean }; result: BotCreate };
  /** Delete bot: Hermes' own `hermes -p default profile delete -y <name>` on this computer, only with `confirm` the
   *  name the person typed (BOUNDARY rule 76). */
  "bots.delete": { params: { bot: string; confirm: string }; result: BotDelete };
  /** The Hermes Kanban board, every task: OMH's read-only `omh hermes kanban` through rule 43's runner (BOUNDARY
   *  rule 77). Takes nothing from the page. */
  "bots.kanban_board": { params: Record<string, never>; result: KanbanBoardRead };
  /** Where to reply: the host gateway's Slack and Discord routes (`gateway.profile_routes`) that send to this bot,
   *  read-only (BOUNDARY rule 75). */
  "bots.routes": { params: { bot: string }; result: BotRoutes };
  /** Where to reply › Assign, Remove, Replace one route (rule 78): compare before write through Hermes' `config get`,
   *  one entry changed, `config set`, read back. */
  "bots.routes_set": { params: BotRoutesSetParams; result: BotRoutesSet };
  /** The bot's skills from its profile folder (read-only), sorted by name. */
  "skills.list": { params: { bot: string }; result: { skills: Skill[] } };
  /** The slash commands Hermes answers for this bot, from Hermes' own registry (read-only). */
  "commands.list": { params: { bot: string }; result: { commands: SlashCommand[] } };
  /** Channel names the bot already knows from its own Slack / Discord sessions, by channel id (read-only). */
  "links.places": { params: { bot: string }; result: { places: LinkPlaces } };
  /** Side panel, all read-only: the bot's latest terminal runs, the git worktrees it worked in, one diff. */
  "panel.terminal": { params: { bot: string }; result: { runs: TerminalRun[] } };
  "panel.worktrees": { params: { bot: string }; result: { worktrees: Worktree[] } };
  "panel.diff": { params: { bot: string; path: string; scope?: "uncommitted" | "branch" }; result: WorktreeDiff };
  /** The Diff tab's ship row (BOUNDARY rule 93), each write on its own press: where the worktree stands (no write),
   *  `git add` + `git commit -F -` (message on stdin), `git push -u <remote> <branch>` (never main, master, the
   *  remote's default branch or a detached HEAD, never forced), and a pull request through `gh pr create` or the
   *  github.com compare page. `path` is one of the bot's own worktrees; `files` are names the diff listed. */
  "panel.ship_state": { params: { bot: string; path: string }; result: ShipState };
  "panel.commit": { params: { bot: string; path: string; message: string; files?: string[] }; result: ShipCommit };
  "panel.push": { params: { bot: string; path: string }; result: ShipPush };
  "panel.open_pr": { params: { bot: string; path: string; title: string; body?: string }; result: ShipPr };
  /** TERMINALS folder headers' git state (BOUNDARY rule 62), on this computer only: a stamp of what git last wrote in
   *  each folder's repository (null outside one), and one read-only `git status` of a folder (null: nothing to show;
   *  `later`: the bridge's own floor or pool held it back). */
  "term.git_stamps": { params: { folders: string[] }; result: { stamps: Record<string, string | null> } };
  "term.git_status": { params: { folder: string }; result: { state: FolderGitState | null; later?: boolean } };
  /** A file the bot named in a `MEDIA:` line of its own answers (read-only). `info` skips the bytes. */
  "media.read": { params: { bot: string; path: string; info?: boolean }; result: MediaFile };
  /** Stage one file the person picked for the next `chat.send`, in the bot's main chat only. */
  "chat.attach": { params: { bot: string; kind: AttachKind; name: string; data_base64: string }; result: AttachResult };
  /** Runs tab, read-only: the bot's agent runs (OMH dag runs today) and one run with its handoffs. */
  "runs.list": { params: { bot: string }; result: { runs: AgentRunSummary[] } };
  "runs.get": { params: { bot: string; run: string }; result: RunDetail };
  /** The GitHub state of each PR the run's nodes name, by node id; asked apart from `runs.get` (it waits on `gh`). */
  "runs.prs": { params: { bot: string; run: string }; result: { prs: Record<string, NodePr> } };
  /** CLI agent sessions with sub-runs on this machine (Claude Code subagents, Codex sub-agents), read-only. A run's
   *  detail comes from `runs.get` with its id. `since` is epoch seconds (the last week when absent). */
  "runs.cli": {
    params: { agent?: CliAgent; cwd?: string; since?: number };
    result: { runs: AgentRunSummary[]; agents: Record<CliAgent, CliAgentStatus> };
  };
  /** Read-only session panel ops for terminal sessions. */
  "panel.session_terminal": { params: { link?: string; bot?: string; session?: string }; result: { runs: TerminalRun[] } };
  "panel.session_worktrees": { params: { cwd: string }; result: { worktrees: Worktree[] } };
  "panel.session_diff": { params: { cwd: string; path: string }; result: WorktreeDiff };
  /** Read-only extended git diff, commit log, and PR inspection ops. */
  "panel.diff_ext": {
    params: { bot: string; path?: string; mode?: DiffExtMode; sha?: string; base?: string; context?: number };
    result: ExtendedDiffResult;
  };
  "panel.git_log": { params: { bot: string; path?: string; limit?: number }; result: GitLogResult };
  "panel.session_diff_ext": {
    params: { cwd: string; path?: string; mode?: DiffExtMode; sha?: string; base?: string; context?: number };
    result: ExtendedDiffResult;
  };
  "panel.session_git_log": { params: { cwd: string; path?: string; limit?: number }; result: GitLogResult };
  "panel.pr_view": { params: { bot?: string; cwd?: string; path?: string }; result: PrViewResult };
  "panel.pr_check_log": { params: { bot?: string; cwd?: string; path?: string; repo: string; run_id: number }; result: PrCheckLogResult };
  "panel.pr_threads": { params: { bot?: string; cwd?: string; path?: string }; result: PrThreadsResult };
  /** Read-only workspace file browser, fuzzy search, and bounded file viewer ops. */
  "files.tree": {
    params: { bot?: string; cwd?: string; path?: string; include_hidden?: boolean };
    result: FilesTreeResult;
  };
  "files.search": {
    params: { bot?: string; cwd?: string; query: string; limit?: number };
    result: FilesSearchResult;
  };
  "files.read": {
    params: { bot?: string; cwd?: string; path: string; offset?: number; length?: number };
    result: FilesReadResult;
  };
  "files.codegraph": {
    params: { bot?: string; cwd?: string; max_nodes?: number; include_cochange?: boolean; force?: boolean };
    result: CodeGraphResult;
  };
  /** Read-only session DAG runs. */
  "runs.session_list": { params: { link?: string; bot?: string; session?: string }; result: { runs: AgentRunSummary[] } };
  "runs.session_get": { params: { link?: string; bot?: string; session?: string; run: string }; result: RunDetail };
  /** Subscribe/unsubscribe to live incremental `runs.conversation_delta` events for a NodeSession. */
  "runs.node_session_sub": {
    params: {
      sub_id: string;
      action?: "subscribe" | "unsubscribe";
      bot?: string;
      ref?: string;
      run?: string;
      node?: string;
      goal?: string;
      since?: number;
      include_thinking?: boolean;
      poll_s?: number;
    };
    result: { subscribed: boolean; sub_id: string; session?: Record<string, unknown> | null; why?: string; executor?: string };
  };
  /** Read-only vendor-verified coding agent catalog & PATH/version health check. */
  "agents.catalog": {
    params: { refresh?: boolean };
    result: AgentsCatalogResult;
  };
  /** Pending terminal prompt queue stored locally under `~/.omher/term-queue.json`. */
  "term_queue.list": { params: { session_id?: string }; result: { items: TermQueueItem[] } };
  "term_queue.add": {
    params: { session_id: string; text: string; scheduled_at?: number | null };
    result: { item: TermQueueItem; items: TermQueueItem[] };
  };
  "term_queue.cancel": { params: { item_id: string }; result: { removed: boolean; items: TermQueueItem[] } };
  /** Read-only pure-stdlib host telemetry, optionally forwarded to a connected peer. */
  "system.telemetry": { params: { peer?: string }; result: SystemTelemetry };
  /** The title a Claude Code or Codex conversation has in the agent's own session files (`""` when none yet). */
  "cli.title": { params: { agent: "claude" | "codex"; session: string; cwd?: string }; result: { title: string; model?: string; started?: number } };
  /** Subscription usage of the CLIs on this machine (from their own session files, ocx pool, or agy usage) and local API-key usage (read-only). */
  "usage.read": { params: { sources?: Record<string, string> }; result: UsageResult };
  /** The coding CLIs on this computer with their logins: the CLI's own home first, then omher's added ones. */
  "accounts.list": { params: Record<string, never>; result: { groups: AccountGroup[] } };
  /** A bot's Hermes credential pool (`hermes -p <bot> auth list`, BOUNDARY rule 73): rows only, nothing token-shaped. */
  "accounts.pool": { params: { bot: string }; result: import("../settings/accounts/pool").PoolRead };
  /** A new empty folder ~/.omher/accounts/<cli>/<id>/; the app then runs the CLI's own sign-in with it. */
  "accounts.add": { params: { cli: AccountCli; label: string }; result: { id: string; dir: string } };
  /** The account new sessions of the CLI start with (running sessions are untouched). */
  "accounts.set_active": { params: { cli: AccountCli; account: string; auto?: boolean }; result: Record<string, never> };
  /** Deletes ~/.omher/accounts/<cli>/<id>/ and nothing else. */
  "accounts.remove": { params: { cli: AccountCli; account: string }; result: Record<string, never> };
  /** The person's own name for a row ("" clears it); `default` = the CLI's own login. */
  "accounts.label": { params: { cli: AccountCli; account: string; label: string }; result: Record<string, never> };
  /** A cancelled sign-in: removes the new folder; refused when the CLI did sign in there. */
  "accounts.discard": { params: { cli: AccountCli; account: string }; result: Record<string, never> };
}

/** What a file is: a picture goes through Hermes' `image.attach_bytes`, a PDF or any other file through `file.attach`. */
export type AttachKind = "image" | "pdf" | "file";

export interface AttachResult {
  kind: AttachKind;
  name: string;
  /** Hermes' own line for it, e.g. `[User attached image: upload_1.png]`. */
  text: string;
  /** `@file:…` for a staged file; the prompt must carry it. Empty for images and PDFs. */
  ref_text: string;
  /** Opaque id for a staged canonical-gateway image, passed back on the next `chat.send`. */
  attachment_id?: string;
}

export interface MediaFile {
  /** The real file (symlinks resolved). */
  path: string;
  name: string;
  mime: string;
  size: number;
  /** The bytes; absent when `info` was asked or the file is over 25 MB (`too_big`). */
  data_base64?: string;
  too_big?: boolean;
  /** The file is on another computer (a bot over SSH): its bytes came over the link, and its path is not opened here. */
  remote?: boolean;
}

export type AccountCli = "claude" | "codex" | "pi" | "omp" | "grok" | "gemini";
/** login = nobody is signed in there (yet). */
export type AccountState = "active" | "ready" | "limited" | "login";

export interface Account {
  /** "default" = the CLI's own home on this computer; otherwise the omher folder name. Never a token. */
  id: string;
  label: string;
  /** Claude Code's signed-in email (from its own `.claude.json`), else "". */
  email: string;
  state: AccountState;
  /** Limited accounts: when the limit resets (seconds). */
  resets_at?: number | null;
  /** omher accounts: the folder new sessions use. */
  dir?: string | null;
  /** The usage record found in that account's own folder. */
  usage?: UsageProvider | null;
  /** "cpa": a login a local CLIProxyAPI holds, listed from its auth file name only (id `cpa:<n>`). Read-only:
   *  no folder, never used for a session, no usage record on this computer. */
  source?: "cpa";
  /** This login (Claude Code's own or an omher one) is also one of CLIProxyAPI's. */
  in_cpa?: boolean;
}

export interface AccountGroup {
  cli: AccountCli;
  /** On the bridge's PATH (the desktop app re-checks the install folders). */
  installed: boolean;
  /** The account new sessions start with. */
  active: string | null;
  accounts: Account[];
  /** Another tool on this computer that holds logins for this CLI (only counted, managed there). */
  also?: { name: string; accounts: number };
}

export type UsageState = "ok" | "near" | "limited" | "stale" | "connected";

export interface UsageWindow {
  id?: string;
  /** "5 hours", "Weekly", "2d"… */
  label: string;
  /** Only when the source gave one (Codex's session files, omher's own record of what Claude Code reported). */
  used_percent?: number;
  /** Seconds since epoch. */
  resets_at?: number;
  /** The reset time has passed since the source was written: no number is shown. */
  stale?: boolean;
  /** Claude only: this window holds for one model ("opus", "sonnet"), not the whole account. It never sets the
   *  provider's `state`; it counts for an account only while a running session of it uses that model. */
  model?: string;
  /** A model's window that refused a request (no % known). */
  limited?: boolean;
}

export interface UsageActivityBucket {
  tokens: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  calls: number;
}

export interface UsageActivity {
  day: UsageActivityBucket;
  week: UsageActivityBucket;
  model?: string | null;
  /** True when legacy unmarked Anthropic rows were routed via the signed-in Claude OAuth heuristic. */
  inferred?: boolean;
}

export interface ApiUsageWindow {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  /** 0 is a recorded zero; null means no cost was recorded. */
  cost_usd: number | null;
  /** An estimate is part of `cost_usd` (absent: every recorded amount is final). */
  cost_estimated?: boolean;
}

export interface ApiUsageProvider {
  provider: string;
  day: ApiUsageWindow;
  month: ApiUsageWindow;
  models: string[];
}

export interface UsageResult {
  providers: UsageProvider[];
  api_providers?: ApiUsageProvider[];
}

export interface UsageProvider {
  id: "codex" | "claude" | "grok" | "gemini" | "agy" | "other";
  plan?: string;
  windows: UsageWindow[];
  state: UsageState;
  /** mtime of the file the numbers came from; null when only the CLI was found on PATH. */
  source_mtime: number | null;
  /** Timestamp when usage was checked (seconds since epoch). */
  checked_at?: number | null;
  /** Optional problem code from a usage read. */
  problem?: string;
  /** Account label when a usage row belongs to a specific account. */
  account?: string;
  /** Where this provider's quota came from when multiple sources exist ("local" | "ocx" | "cli"). */
  source?: "local" | "ocx" | "cli";
  /** Quota sources available on this machine for this provider (e.g. ["local", "ocx"]). */
  available_sources?: string[];
  /** Multi-account rows (Claude logins on this computer, or OpenCodex pool accounts for Codex/Claude). */
  accounts?: UsageAccount[];
  /** Local token and turn totals from Antigravity transcripts (shown alongside quota windows when available). */
  activity?: UsageActivity;
}

export interface UsageAccount {
  email: string;
  label: string;
  /** cli = Claude Code's own login, omher = added in omher, cpa = a local CLIProxyAPI's, ocx = OpenCodex pool. */
  source: "cli" | "omher" | "cpa" | "ocx";
  in_cpa: boolean;
  /** "no_record": nothing on this computer says how much of this login is used. */
  state: UsageState | "no_record" | "paused" | "reauth";
  /** Limited: when the limit lifts. Otherwise the reset of the fullest window, beside its `used_percent`. */
  resets_at?: number;
  /** The fullest live window's %, only when this login's own record gave one. */
  used_percent?: number;
  active?: boolean;
  paused?: boolean;
  needs_reauth?: boolean;
}

export interface TerminalRun {
  id: string;
  command: string;
  output: string;
  exit_code: number | null;
  cwd: string;
  /** Where the run happened: "tui" (omher / desktop), "slack", "discord", "cron", … */
  source: string;
  session_id: string;
  ts: number;
}

/** Where a TERMINALS folder's repository stands (`term.git_status`, rule 62): no file names, only these. */
export interface FolderGitState {
  /** The checked-out branch; null when detached. */
  branch: string | null;
  /** The first 7 characters of the commit; null before the first commit. */
  commit: string | null;
  /** The upstream's name (`origin/main`); null when the branch has none. */
  upstream: string | null;
  /** Commits ahead of and behind the upstream as of the last fetch; null without an upstream (or one that is gone). */
  ahead: number | null;
  behind: number | null;
  /** Changed entries: modified, staged, renamed, unmerged and untracked (an untracked folder once). */
  changed: number;
  /** The output was cut at its cap: `changed` is a lower bound. */
  more: boolean;
}

export interface Worktree {
  path: string;
  branch: string;
  head: string;
  repo: string;
  /** Changed files, or null when git could not tell. */
  dirty: number | null;
  /** Newest terminal run of the bot in this worktree (seconds). */
  last: number;
  /** The folder the shell's worktree remove takes as this tree's repository: the main worktree (for a submodule its git
   *  folder), or for a bare repository another of its worktrees. Not what a new worktree branches from: that is a tree's
   *  own `path`. Absent when there is neither, for a bot on another computer, and from an older bridge. */
  repoRoot?: string;
}

/** How a Branch diff's comparison ref was resolved: `refs/remotes/<remote>/HEAD` or a `main`/`master` fallback. */
export type DiffBaseSource = "remote_head" | "fallback";

/** Why a Branch diff could not be produced for this worktree. */
export type DiffBranchUnavailable = "detached" | "on_base" | "no_ref" | "no_merge_base";

export interface WorktreeDiff {
  path: string;
  branch: string;
  repo: string;
  /** "uncommitted" (vs HEAD), "last commit" when clean, or "branch" (merge-base to HEAD). */
  scope: string;
  /** Changed files; `untracked` ones are new files git does not track yet (listed without content). */
  files: { path: string; add: number; del: number; untracked?: boolean }[];
  patch: string;
  truncated: boolean;
  /** Full merge-base commit ID when `scope === "branch"` and available. */
  base?: string;
  /** Full HEAD commit ID when `scope === "branch"` and available. */
  head?: string;
  /** Local comparison ref (e.g. `origin/main`) when `scope === "branch"` and available. */
  baseRef?: string;
  /** How `baseRef` was resolved: `"remote_head"` (as of last fetch) or `"fallback"` (`main`/`master`). */
  baseSource?: DiffBaseSource;
  /** Count of uncommitted files in the worktree not included in `"branch"` view. */
  uncommittedCount?: number;
  /** Why `"branch"` diff is unavailable (detached HEAD, on comparison branch, no ref, or no merge base). */
  unavailable?: DiffBranchUnavailable;
}

/** Why a push is refused: a detached HEAD, main or master, the remote's default branch, no such remote, a bad name. */
export type ShipBlock = "detached" | "protected" | "default" | "no_remote" | "branch";

/** `panel.ship_state`: one worktree's branch and where a push would go. */
export interface ShipState {
  /** null when HEAD is detached. */
  branch: string | null;
  commit: string | null;
  upstream: string | null;
  /** Against the upstream as of the last fetch; null with no upstream. */
  ahead: number | null;
  behind: number | null;
  changed: number;
  /** The remote a push goes to (the upstream's, else origin); null when it does not exist. */
  remote: string | null;
  /** The remote's default branch as git knows it; null when unknown. */
  default: string | null;
  /** `owner/repo` when the remote is on github.com, else null (no pull request button). */
  github: string | null;
  block: ShipBlock | null;
}

export interface ShipCommit {
  sha: string;
  subject: string;
  /** git's own output, cut. */
  output: string;
}

export interface ShipPush {
  branch: string;
  remote: string;
  output: string;
}

export interface ShipPr {
  url: string;
  /** "gh": created by `gh pr create`; "browser": the compare page to open. */
  via: "gh" | "browser";
}

export type Op = keyof OpMap;
export type OpParams<K extends Op> = OpMap[K]["params"];
export type OpResult<K extends Op> = OpMap[K]["result"];

export interface RequestFrame {
  id: string;
  op: string;
  [param: string]: unknown;
}

export interface BridgeError {
  code: string;
  message: string;
  /** false: the client refused the request before writing it to the socket, so the bridge never saw it. */
  sent?: false;
}

export type ReplyFrame =
  | { id: string; ok: true; result: unknown }
  | { id: string; ok: false; error: BridgeError };

// ---- events ---------------------------------------------------------------------------------

interface EventBase {
  bot: string;
  /** A forwarded event's host at the time its source link accepted it. */
  peer_host?: string;
  /** Set on events of a folder chat (`folder.open`); absent for the bot's main chat. */
  session?: string;
}

export type SubagentState = "queued" | "running" | "thinking" | "done" | "failed" | "cancelled";
/** The subagent an approval or question came from. */
export type AskSubagent = { id: string; name: string };

export type BridgeEvent =
  | (EventBase & {
      event: "runs.conversation_delta";
      sub_id: string;
      ref: string;
      seq: number;
      ops: ConversationDeltaOp[];
      state?: string | null;
      model?: string | null;
    })
  | (EventBase & { event: "turn.start"; admission_key?: string; goal_pending?: boolean })
  /** What Hermes now says of the chat's lost turns (`session.info`'s `pending`): one discarded elsewhere, or a new one. */
  | (EventBase & { event: "chat.lost"; lost: LostTurn[] })
  /** `retry`: the agent tries the turn again by itself (OmO's `auto_retry_start`); the line says which try.
   *  `fallback`: Hermes switched the turn to the bot's backup model (its own `fallback` status kind, rule 71). */
  | (EventBase & { event: "status"; text: string; retry?: { attempt: number; max: number }; fallback?: boolean })
  /** The agent is thinking; `text` is what it thought, when the agent sends it (SESSIONS agents). */
  | (EventBase & { event: "thinking"; text?: string })
  | (EventBase & {
      event: "tool.start";
      tool_id: string;
      /** Stable within this turn, also used as the stored work step's id. */
      work_key?: string;
      /** Code point offset of the body following an actual leading comment, in the masked detail. */
      command_at?: number;
      name: string;
      detail: string;
      /** delegate_task only: the `[dag:<run>/<node>]` parts it hands out. */
      dag?: { run: string; node: string }[];
      /** computer_use only: Hermes' action (click, capture, type…); `detail` is then the app, never what is typed. */
      action?: string;
      /** terminal only: the `# comment` the command starts with (masked, one line, at most 60 characters). */
      label?: string;
      /** message_agent only (rule 59): whom the bot messages and what it says. */
      bot_ask?: BotAsk;
    })
  /** `error`: a failed step's reason, the end of its result as Hermes gave it, masked and clipped by the bridge to its
   *  last 400 lines and 16 KB (BOUNDARY rule 57; `error_cut` when earlier text was left out). Never on a step that
   *  succeeded, nor on a browser or computer step. */
  | (EventBase & { event: "tool.end"; tool_id: string; name: string; ok: boolean; ms: number; error?: string; error_cut?: boolean })
  /** A message_agent step's delivery, right after its end (rule 59): its id and Hermes' status (`failed` for a send
   *  that sent nothing, with no id and Hermes' short `reason`; `ambiguous` when it may not have been delivered;
   *  `partial` for a message to several bots that some of them did not get), and
   *  `wake` false when no completion can wake the sender (notify only, its waiter did not start, or the bot is to
   *  poll). */
  | (EventBase & { event: "bot.sent"; tool_id: string; id?: string; status: string; reason?: string; wake?: boolean })
  /** A bot's message to a teammate came back (rule 59: the wake of the process its ack named): Hermes' status ("" when
   *  it came back in a shape the bridge does not read, `failed` when its process did not end well), the reply, and
   *  Hermes' short reason code when there is no answer. */
  | (EventBase & { event: "bot.reply"; delivery_id: string; status: string; reply?: string; reason?: string })
  /** A teammate's message reached this bot (rule 59); the turn that answers it starts right after. Sent again for the
   *  same delivery with `from_bot` once the sending bot's own ack proves who sent it. */
  | (EventBase & { event: "bot.incoming" } & BotIncoming)
  /** Another background process of the bot finished (rule 59); the turn it wakes starts right after. */
  | (EventBase & { event: "process.done"; id?: string } & ProcessDone)
  /** The screenshot a browser_exec or computer_use step captured (BOUNDARY rule 53): read by the bridge from the file
   *  Hermes named, when the step ended. `mime` is what its first bytes say. Kept in memory only (SHOTS_KEPT a chat). */
  | (EventBase & { event: "tool.shot"; tool_id: string; mime: string; data_base64: string })
  /** A subagent's latest state, in ONE agent-neutral shape: Hermes' `subagent.*` events of a bot's turn (clipped by the
   *  bridge), and every SESSIONS agent's subagents (Claude Code Agent/Task, Codex sub-agent threads, OmO `task`; any
   *  later agent emits the same). The same `id` updates the same row; `delegation` groups one fan-out. */
  | (EventBase & {
      event: "subagent";
      id: string;
      /** Which agent reported it (a session's CLI: "claude", "codex", "omo", …); absent for a bot's own. */
      agent?: string;
      /** Its name or type ("general-purpose", "first-line"), when the agent gives one apart from its task. */
      name?: string;
      /** The fan-out it belongs to (absent on the first, queued event). */
      delegation?: string;
      index: number;
      count: number;
      goal: string;
      dag?: { run: string; node: string };
      model?: string;
      state: SubagentState;
      /** The tool it is running and that tool's line, or its batched progress. */
      tool?: string;
      step?: string;
      /** A file edit step's change per file (as `tool.diff` gives it for the session's own edits). */
      diff?: DiffFile[];
      /** Its result line (done) or error (failed). */
      summary?: string;
      seconds?: number;
    })
  | (EventBase & { event: "skill"; name: string })
  | (EventBase & { event: "delta"; text: string; segment_id?: string })
  /** Public Hermes commentary; seals the live segment without ending the turn. */
  | (EventBase & { event: "progress"; id: string; text: string; already_streamed: boolean })
  | (EventBase & { event: "message"; reply_stamp?: string; id: string; text: string; watch?: WatchTag; settles_progress?: boolean })
  /** A command's answer that came while a turn runs (`chat.command`): a note in the chat, not the turn's answer. */
  | (EventBase & { event: "command.output"; id: string; text: string; /** the command as typed, e.g. `/usage` */ command?: string })
  /** Answer to a non-blocking `/btw` side-question (`chat.btw` -> Hermes `btw.complete`, rule 86). */
  | (EventBase & { event: "btw.answer"; task_id: string; question: string; text: string; error: string })
  /** The chat was reset to a fresh conversation (`chat.reset`, `/new`, `/reset`, `/clear`, or Hermes `session.updated`, rule 86). */
  | (EventBase & { event: "chat.reset"; session_id?: string; target_session_id?: string; previous_target_session_id?: string })
  /** Terminal decision for one deferred chat.set_model. The route fields describe the committed choice. */
  | (EventBase & {
      event: "model.outcome";
      request_id: string;
      status: "applied" | "refused" | "confirmation_required";
      target_model: string;
      target_provider: string;
      model: string;
      provider: string;
      reasoning?: string;
      reasoning_wire?: string;
      reasoning_levels: string[];
      message?: string;
    })
  /** A folder chat's name from Hermes (its titler or /title); `session` names the folder chat. */
  | (EventBase & { event: "session.title"; title: string })
  | (EventBase & {
      event: "approval.request";
      request_id: string;
      /** Non-actionable digest for matching this prompt's eventual historical decision. */
      receipt_key?: string;
      title: string;
      command: string;
      choices: ApprovalChoice[];
      /** Several scheduled jobs on one card: an allow names the ones to keep (`include`). */
      jobs?: ApprovalJob[];
      /** The card lists jobs this bridge cannot read, so it can only be denied here. */
      deny_only?: boolean;
      /** Asked inside a subagent: which one (its id and name or task). */
      subagent?: AskSubagent;
      /** The folder the command runs in (agent sessions say it). */
      cwd?: string;
      /** Seconds the gateway waits before giving up on it, when it says. */
      timeout_s?: number;
      /** The plan the agent asks to start on (Claude Code's plan mode), as the markdown it wrote. */
      plan?: string;
    })
  | (EventBase & {
      event: "clarify.request";
      request_id: string;
      question: string;
      subagent?: AskSubagent;
      choices?: string[];
      multi_select?: boolean;
      /** Set when the bot asks several questions at once (an interview); `question` is then the first. */
      questions?: ClarifyQuestion[];
      /** The id of the one question, for `clarify.save`; an interview's are in `questions`. */
      qid?: string;
      timeout_s?: number;
      /** Seconds until Hermes stops waiting; absent when that is not known or there is no limit. */
      left_s?: number;
      /** `clarify.save` keeps picks of this ask. "timeout": the bot also gets them when time runs out; "submit": only on Submit. */
      saves?: "timeout" | "submit";
      /** How often each question's pick changed, by question id; one that never did is left out. */
      revs?: Record<string, number>;
      /** Picks saved so far, when a chat is opened again. */
      answers?: ClarifyAnswers;
    })
  /** Rule 121: Hermes asks the person for a login, a code, a manager's password, a skill's key or the sudo password. */
  | (EventBase & SecureAskFields & { event: "secure.request"; request_id: string })
  /** Rules 113 and 121: all a phone hears of a secure prompt it cannot answer, and all the push watcher hears of any. */
  | (EventBase & { event: "secure.waiting"; request_id: string; kind: SecureKind; left_s?: number })
  /** An approval or question is no longer waiting (timed out, withdrawn, or answered somewhere else). `answers`: the
   *  bridge handed over the kept picks and Hermes took them as the answer; null for a question left out. */
  | (EventBase & { event: "prompt.expired"; request_id: string; reason: "timeout" | "cancelled" | "resolved"; answers?: ClarifyAnswers;
      /** With `timeout`: the picks the bot got, by question id. Absent when the bridge does not know. */
      got?: Record<string, string> })
  /** A pick on an open question card was kept (null: taken back), here or on another page. `rev` counts its changes. */
  | (EventBase & { event: "clarify.saved"; request_id: string; question_id: string; answer: string | null; rev: number })
  /** `ended`: a SESSIONS agent exited cleanly (code 0) in the middle of a turn. */
  | (EventBase & { event: "steer.leftover"; text?: string; unknown?: boolean })
  | (EventBase & {
      event: "turn.end";
      outcome: "done" | "interrupted" | "ended" | "error";
      /** The persisted final assistant row even when the gateway delivered the answer entirely by streaming. */
      answer_id?: string;
      error?: string;
      /** A turn a background completion opened ended on Hermes' silence token: it said nothing new. */
      quiet?: boolean;
      /** @deprecated Legacy client decode shape only. The bridge never supplies this; use `prompt.suggestion`. */
      suggestion?: { text: string; source: "hermes" | "state" };
      /** Running notify/watch background processes still waiting to wake this session (BOUNDARY rule 100). */
      bg_waiting?: number;
    })
  /** Running notify/watch background process count changed while the session is between turns (BOUNDARY rule 100). */
  | (EventBase & { event: "chat.bg"; bg_waiting: number })
  | (EventBase & { event: "bot.status"; status: BotStatus; running: boolean })
  /** Official Hermes candidate, delivered once and only to the socket that submitted its completed turn. */
  | (EventBase & { event: "prompt.suggestion"; text: string; turn_id: string; admission_key: string })
  /** Invalidate prior candidates immediately; refresh configuration when pending is false. */
  | (EventBase & { event: "suggestion.profile.changed"; pending: boolean })
  | (EventBase & { event: "elsewhere.update"; snapshot?: string })
  /** `removed`: the computer the person took out of omher; its bots do not come back. */
  | (EventBase & { event: "bots.update"; removed?: string })
  /** A peer's platforms (rule 45) landed after `bots.platforms` stopped waiting for them: read them again. */
  | (EventBase & { event: "platforms.update" })
  /** After `bots.restart` said ok: the bot is attached again (`ok`), or did not come back in time. Also `ok` when a
   *  bot whose gateway went away without omher restarting it (an update, a relaunch) is attached again. */
  | (EventBase & { event: "bot.restarted"; ok: boolean })
  /** omher accounts changed (added, removed, made active); the Accounts views re-read accounts.list. `auto`: a page's
   *  auto-switch did it, so no page switches again because of it. */
  | (EventBase & { event: "accounts.update"; auto?: boolean })
  | (EventBase & { event: "folder.closed"; reason?: string })
  /** The bridge re-attached after a Hermes event replay gap; reload the chat for missed state. */
  | (EventBase & { event: "chat.resync" })
  | (EventBase & {
      event: "routine.ran";
      routine_id: string;
      name: string;
      status: string;
      ts: number;
      /** A bot-chat automation's run that handed its result to this Bot Chat: the answer arrives as a `message`
       *  with `watch`, so the run itself draws no line. A silent run sends no `routine.ran` at all. */
      delivered?: string;
    })
  /** A bot's jobs.json changed (a run, a pause, an edit): the Automations page re-reads. */
  | (EventBase & { event: "routines.update" })
  /** A job id the bot made itself (from chat) appeared: its chat shows a card. */
  | (EventBase & {
      event: "routine.added";
      routine_id: string;
      name: string;
      schedule: string;
      next_run_at: number | string | null;
      deliver: string;
      origin: { platform: string; place: string } | null;
      ts: number;
    })
  /** A plugin folder appeared in the bot's profile (the bot installed it from chat). */
  | (EventBase & { event: "plugin.added"; name: string; title: string; tools: number; hooks: number; ts: number })
  | (EventBase & { event: "plugins.update" })
  /** omher set up its Slack briefing for this bot (the `omher-brief` automation); `owner_name`: whom it briefs. */
  | (EventBase & { event: "brief.ready"; owner_name: string | null })
  // a SESSIONS chat: a message sent while a turn ran waits until the agent takes it (or Stop drops it)
  | (EventBase & { event: "message.queued" | "message.taken" | "message.dropped"; id: string })
  /** A SESSIONS file edit's change, per file (replaces what an earlier `tool.diff` of the same step said). */
  | (EventBase & { event: "tool.diff"; tool_id: string; files: DiffFile[] })
  /** A SESSIONS agent's own todo list or plan as it stands now (the whole list each time). */
  | (EventBase & { event: "plan"; items: PlanItem[] })
  /** A SESSIONS agent or Hermes `/undo` took back the last turn(s); `text` is a summary or the removed prompt. */
  | (EventBase & { event: "rewound"; text?: string; turns?: number })
  /** Hosted multi-bot room moved (forwarded from Hermes `groups.changed` watcher). */
  | (EventBase & { event: "rooms.changed"; room_ids: string[]; broadcast_id?: string })
  /** Rule 92: Hermes v1.0.0 reverse `user_device` server->client asks and expiry. */
  | (EventBase & {
      event: "device.authorize";
      request_id: string;
      device_id: string;
      session_key?: string;
      tool: string;
      summary: string;
      detail?: string;
      tool_call_id?: string;
    })
  | (EventBase & {
      event: "device.exec";
      request_id: string;
      device_id: string;
      session_key?: string;
      exec_id: string;
      grant: string;
      command: string;
      login: boolean;
      timeout_s: number;
      stdin?: string;
      cwd?: string;
    })
  | (EventBase & {
      event: "device.cancel";
      request_id: string;
      device_id: string;
      exec_id: string;
    })
  | (EventBase & {
      event: "device.release";
      request_id: string;
      device_id: string;
      grant: string;
    })
  | (EventBase & {
      event: "device.expired";
      request_id: string;
      reason: string;
    })
  | (EventBase & {
      event: "voice.stt.partial";
      stream_id: string;
      text: string;
    })
  | (EventBase & {
      event: "voice.stt.final";
      stream_id: string;
      transcript: string;
      provider: string;
    })
  | (EventBase & {
      event: "voice.stt.error";
      stream_id: string;
      message: string;
    })
  | (EventBase & {
      event: "voice.tts.start";
      stream_id: string;
      sample_rate: number;
      channels: number;
    })
  | (EventBase & {
      event: "voice.tts.chunk";
      stream_id: string;
      data_base64: string;
    })
  | (EventBase & {
      event: "voice.tts.end";
      stream_id: string;
    })
  | (EventBase & {
      event: "voice.tts.fallback";
      stream_id: string;
    });

export type DeviceMode = "off" | "ask" | "always";
export type DeviceGrantScope = "once" | "session";

export interface DeviceRpcError {
  code: number;
  message: string;
}

export interface DeviceOffDescriptor {
  device_id: string;
  mode: "off";
}

export interface DeviceActiveDescriptor {
  device_id: string;
  mode: "ask" | "always";
  os: "macos" | "linux" | "windows";
  os_version: string;
  arch: string;
  hostname: string;
  username: string;
  home: string;
  shell: string;
  shell_available: boolean;
  cwd: string;
  temp_dir: string;
  computer_use: boolean;
  app_version: string;
}

export type DeviceDeclaration = DeviceOffDescriptor | DeviceActiveDescriptor;

export interface DeviceDeclareResult {
  ok: boolean;
  declared: string[];
  unsupported: string[];
}

export interface DeviceRespondResult {
  ok: boolean;
  stale?: boolean;
}

export type WorkspaceGitStatus = "M" | "A" | "D" | "U" | "R" | "?";

export interface WorkspaceFileEntry {
  name: string;
  path: string;
  kind: "file" | "dir" | "symlink";
  size: number;
  mtime_ns: number;
  git_status?: WorkspaceGitStatus;
}

export interface FilesTreeResult {
  root: string;
  path: string;
  entries: WorkspaceFileEntry[];
  truncated: boolean;
  quick_edit_enabled: boolean;
}

export interface FilesSearchResult {
  root: string;
  entries: WorkspaceFileEntry[];
  truncated: boolean;
}

export interface CodeGraphGroup {
  name: string;
  shown: number;
  total: number;
}

export interface CodeGraphAffectedTest {
  path: string;
  distance: number;
}

export interface CodeGraphCochange {
  path: string;
  count: number;
  ratio: number;
  changed: boolean;
}

export interface CodeGraphNode {
  path: string;
  name: string;
  group: string;
  kind: "python" | "typescript" | string;
  lines: number;
  imports_count: number;
  imported_by_count: number;
  symbol_count: number;
  symbols: string[];
  entrypoint_tags: string[];
  is_test: boolean;
  changed: boolean;
  rank: number;
  imports: string[];
  imported_by: string[];
  affected_tests: CodeGraphAffectedTest[];
  cochange: CodeGraphCochange[];
}

export interface CodeGraphEdge {
  source: string;
  target: string;
}

export interface CodeGraphStats {
  total_files: number;
  shown_files: number;
  python_files: number;
  typescript_files: number;
  symbol_count: number;
  total_edges: number;
  shown_edges: number;
  changed_count: number;
  group_count: number;
}

export interface CodeGraphResult {
  schema_version: string;
  truth_level: string;
  repo_root: string;
  generated_at: string;
  stats: CodeGraphStats;
  groups: CodeGraphGroup[];
  nodes: CodeGraphNode[];
  edges: CodeGraphEdge[];
  changed_files: string[];
  warnings: string[];
  claim_boundary: string;
}

export type FilesReadResult =
  | {
      kind: "text";
      path: string;
      text: string;
      sha256: string;
      mtime_ns: number;
      mtime_ns_exact?: string;
      version?: string;
      size: number;
      mime: string;
      truncated: boolean;
      quick_edit_enabled: boolean;
    }
  | {
      kind: "binary";
      path: string;
      base64: string;
      offset: number;
      length: number;
      size: number;
      eof: boolean;
      mime: string;
      sha256?: string;
      version?: string;
    };

export type DiffExtMode = "working" | "staged" | "commit" | "branch";

export interface ExtendedDiffFile {
  path: string;
  status: string;
  adds: number;
  dels: number;
  binary: boolean;
  is_untracked: boolean;
  patch: string;
  content_digest: string;
}

export interface ExtendedDiffResult {
  path: string;
  branch: string;
  repo: string;
  mode: DiffExtMode;
  scope: string;
  base: string;
  sha: string;
  context: number;
  files: ExtendedDiffFile[];
  total_adds: number;
  total_dels: number;
  patch: string;
  truncated: boolean;
}

export interface GitLogCommit {
  sha: string;
  short_sha: string;
  subject: string;
  author: string;
  date: string;
  files_changed: number;
  adds: number;
  dels: number;
}

export interface GitLogResult {
  path: string;
  branch: string;
  repo: string;
  commits: GitLogCommit[];
}

export interface PrCheckItem {
  name: string;
  status: string;
  conclusion: string;
  bucket: "pass" | "fail" | "pending";
  details_url: string;
  run_id: number | null;
}

export interface PrReviewItem {
  id: string;
  author: string;
  state: string;
  body: string;
  submitted_at: string;
}

export interface PrTarget {
  repo: string;
  number: number;
  head_sha: string;
  base_ref: string;
  base_sha: string;
}

export interface PrDetail {
  repo: string;
  number: number;
  title: string;
  body: string;
  state: string;
  url: string;
  headRefName: string;
  baseRefName: string;
  baseRefOid: string;
  headRefOid: string;
  mergeable: string;
  reviewDecision: string;
  isDraft: boolean;
  reviews: PrReviewItem[];
  statusCheckRollup: PrCheckItem[];
}

export interface PrViewResult {
  status: "ok" | "no_gh" | "unauthenticated" | "none" | "error";
  error: string;
  pr: PrDetail | null;
}

export interface PrCheckLogResult {
  run_id: number;
  log: string;
  truncated: boolean;
}

export interface PrThreadItem {
  id: string;
  kind: "comment" | "review" | "inline";
  author: string;
  body: string;
  path: string;
  line: number | null;
  created_at: string;
  resolved: boolean;
}

export interface PrThreadsResult {
  status: "ok" | "no_gh" | "unauthenticated" | "none" | "error";
  error: string;
  target?: PrTarget;
  threads: PrThreadItem[];
}

export interface TermQueueItem {
  id: string;
  session_id: string;
  text: string;
  created_at: number;
  scheduled_at: number | null;
}

export interface SystemTelemetry {
  host: string;
  peer?: string;
  label?: string;
  cpu_percent: number | null;
  mem_used_bytes: number;
  mem_total_bytes: number;
  mem_percent: number | null;
  load_1m: number | null;
  load_5m: number | null;
  load_15m: number | null;
  uptime_s: number | null;
  disk_used_bytes: number;
  disk_total_bytes: number;
  disk_free_bytes: number;
  disk_percent: number | null;
  ts: number;
}

export interface AgentCatalogCapabilities {
  transcript: boolean;
  streaming: boolean;
  approvals: boolean;
  model_effort: boolean;
}

export interface AgentCatalogModelOption {
  id: string;
  label: string;
  detail?: string;
}

export interface AgentCatalogEntry {
  id: string;
  label: string;
  program: string;
  tier: "main" | "builtin" | "acp";
  status: "installed" | "missing" | "error";
  version: string;
  path: string;
  error: string;
  capabilities: AgentCatalogCapabilities;
  install: string;
  docs_url: string;
  current_model?: string;
  current_effort?: string;
  models?: AgentCatalogModelOption[];
  efforts?: string[];
  model_source?: string;
}

export interface AgentsCatalogResult {
  agents: AgentCatalogEntry[];
  checked_at: number;
  cached: boolean;
}

export type ConversationDeltaOp =
  | { op: "append_text"; index: number; chunk: string; ts?: number | null }
  | { op: "update_step"; index: number; result: string; ok: boolean }
  | { op: "update_child"; index: number; item: Record<string, unknown> }
  | { op: "append_item"; index: number; item: Record<string, unknown> }
  | { op: "replace"; items: Record<string, unknown>[] };

/** One file's change in the diff view. `lines` start with `+`, `-`, ` ` or `@@`; `more` lines were not sent. */
export interface DiffFile {
  path: string;
  kind: "add" | "delete" | "update";
  lines: string[];
  added: number;
  removed: number;
  more?: number;
}

/** One row of an agent's todo list. */
export interface PlanItem {
  text: string;
  status: "pending" | "in_progress" | "completed";
}

export type EventName = BridgeEvent["event"];
export type EventOf<K extends EventName> = Extract<BridgeEvent, { event: K }>;

/** Platforms that are NOT "elsewhere": the bot's own front-ends. */
export const LOCAL_SOURCES = ["tui", "cli", "local", "desktop", "acp", "api_server", "omher"] as const;

export function isBridgeError(x: unknown): x is BridgeError {
  return typeof x === "object" && x !== null && typeof (x as BridgeError).code === "string";
}
