// Remote-only mode's one outgoing filter (BOUNDARY rule 47). Every op the page sends goes through
// `BridgeClient.request`, which asks `remoteRefusal` first: while omher uses a server, an op that would carry this
// computer's folder, path or file bytes there is refused and never written to the socket. The table names every op the
// page can send (the type makes a new op fail to compile until it is placed here), and anything not in it is refused
// on a server too. In local mode nothing is refused: the page behaves as before rule 47.
import type { Key } from "../i18n";
import type { Op } from "./protocol";
import type { ThreadOps } from "../threads/types";

/** Every op name the page sends: the protocol's, the threads lane's, the node-session read's, Kanban's, and memory's. */
export type PageOp =
  | Op
  | keyof ThreadOps
  | "runs.node_session"
  | "kanban.list"
  | "kanban.show"
  | "kanban.comment"
  | "kanban.unblock"
  | "memory.summary"
  | "memory.list"
  | "memory.lineage"
  | "memory.approve"
  | "memory.reject"
  | "memory.pin"
  | "memory.reflect"
  | "memory.export_wiki"
  | "memory.export_icons"
  | "memory.sync_discord_emoji"
  | "bots.kanban_board_named";

export type OpRule =
  /** Sent on a server too: what it carries is the person's own typing, a name, or an id or path the server named. */
  | { send: "always"; why: string }
  /** Never sent on a server: it is a local-only or desktop-only operation. */
  | { send: "never"; key: Key; why: string }
  /** Refused on a server when `field` is given (it holds this computer's folder or bytes); sent without it. */
  | { send: "without"; field: string; key: Key; why: string };

const ok = (why: string): OpRule => ({ send: "always", why });
const FOLDER: Key = "remote.noFolderChat";
const FILES: Key = "remote.noFiles";
const HERE: Key = "remote.notHere";
const SCREEN: Key = "cu.offRemote";
const VOICE: Key = "voice.offRemote";
const BACKUP: Key = "backup.offRemote";
const WAIT: Key = "wait.offRemote";
const DELETE: Key = "del.offRemote";
const ROUTES: Key = "wr.offRemote";

/** The audit: each op, the field that could carry this computer, and whether it goes to a server. */
export const REMOTE_OPS: Record<PageOp, OpRule> = {
  hello: ok("no fields"),
  "updates.component": { send: "never", key: HERE, why: "the installation on this computer only" },
  "bots.list": ok("no fields"),
  "suggestion.profile.get": { send: "never", key: HERE, why: "profile suggestion settings require the local desktop bridge" },
  "suggestion.profile.set": { send: "never", key: HERE, why: "profile suggestion changes require the local desktop bridge" },
  "chat.open": ok("bot name only"),
  "chat.send": ok("text the person typed; reply_to is a session id the server listed"),
  "chat.approval_mode": { send: "never", key: HERE, why: "local desktop session only" },
  "chat.persistent": { send: "never", key: HERE, why: "the local Bot Chat composer only" },
  "chat.interrupt": ok("bot and session ids"),
  "chat.discard": ok("bot and session ids"),
  "chat.steer": ok("text the person typed"),
  "chat.command": ok("a /usage or /status the person typed"),
  "chat.btw": ok("side-question text the person typed"),
  "chat.branch": ok("bot, session id and optional branch title"),
  "chat.compress": ok("bot and session ids"),
  "chat.reset": ok("bot and session ids"),
  "session.context": ok("bot and session ids"),
  "rollback.list": ok("bot and session ids"),
  "rollback.diff": ok("bot, session id and checkpoint hash the server listed"),
  "rollback.restore": ok("bot, session id and checkpoint hash the server listed"),
  "subagents.list": ok("bot and session ids"),
  "subagents.tail": ok("bot, session id and subagent id the server listed"),
  "subagents.steer": ok("bot, session id, subagent id and steer text the person typed"),
  "subagents.interrupt": ok("bot, session id and subagent id the server listed"),
  "subagents.roster": ok("bot name only"),
  "delegation.status": ok("bot name only"),
  "swarm.control": { send: "never", key: HERE, why: "Local desktop coordinates selected bots only" },
  "omh.delegated_fast": { send: "never", key: BACKUP, why: "desktop-only delegated speed preference" },
  "delegation.pause": ok("bot name and boolean pause flag"),
  "approval.respond": ok("a card's request id and the person's choice"),
  "clarify.respond": ok("the person's answers"),
  "clarify.save": ok("the person's answers"),
  "secure.ready": ok("no fields"),
  "secure.respond": ok("what the person typed into a secure card of that server's bot (rule 121)"),
  "secure.hold": { send: "never", key: "remote.notHere", why: "the web server's push watcher sends it, no page does (rule 121)" },
  "logins.list": ok("bot name and the person's yes to a browser read (rule 124)"),
  "logins.add": ok("the login the person typed for that server's bot (rule 124)"),
  "logins.update": ok("what the person typed over a login that server listed (rule 124)"),
  "logins.remove": ok("id the server listed"),
  "logins.used": ok("bot name"),
  "keys.models": ok("bot name (rule 126)"),
  "keys.model_set": ok("the key the person typed for that server's bot, and the address the page showed (rule 126)"),
  "keys.model_remove": ok("provider id the server listed"),
  "apps.keys": ok("bot name (rule 127)"),
  "apps.add": ok("the name, address and key the person typed for an app of that server's bot (rule 127)"),
  "apps.key_set": ok("the key the person typed for an app of that server's bot, and the state the page showed (rule 127)"),
  "managers.set": ok("a password manager's name and on or off"),
  "managers.unlock": ok("the master password the person typed for that server's manager (rule 124)"),
  "managers.lock": ok("a password manager's name"),
  "device.declare": ok("declares or withdraws this computer via local Tauri authority (rule 92, default off)"),
  "device.respond": ok("answers a pending device.* ask from the remote backend via local Tauri authority (rule 92)"),
  "folder.open": { send: "never", key: FOLDER, why: "cwd is a folder of this computer" },
  "folder.close": { send: "never", key: FOLDER, why: "closes a folder chat, which only a folder.open from here makes" },
  "folder.resume": { send: "never", key: FOLDER, why: "cwd is a folder of this computer, stored a session made for it" },
  "her.open": ok("bot name only"),
  "elsewhere.list": ok("bot name only"),
  "routines.list": ok("bot name only"),
  "tasks.linear": ok("bot name only"),
  "automations.list": ok("no fields"),
  "automations.proof": ok("no fields"),
  "automations.add": ok("a name, schedule and prompt the person typed"),
  "automations.pause": ok("a job id the server listed"),
  "automations.resume": ok("a job id the server listed"),
  "automations.remove": ok("a job id the server listed"),
  "inbox.list": ok("bot name and integer limit"),
  "inbox.read": ok("bot name and session id the server listed"),
  "rooms.list": ok("bot name only"),
  "rooms.create": ok("room name and bot member names"),
  "rooms.state": ok("bot name and room id the server listed"),
  "rooms.log": ok("bot name and room id the server listed"),
  "rooms.send": ok("room id and text the person typed"),
  "rooms.stop": ok("bot name and room id the server listed"),
  "rooms.rename": ok("room id and new name the person typed"),
  "rooms.disband": ok("bot name and room id the server listed"),
  "rooms.context": ok("room id, routing mode, and text notes the person typed"),
  "rooms.continue": ok("room id and discussion event id the server listed"),
  "rooms.update_members": ok("room id, revision, and bot member names"),
  "rooms.approve": ok("room id, task id, and approval choice"),
  "rooms.retry": ok("room id and task id the server listed"),
  "rooms.discard": ok("room id and task id the server listed"),
  "rooms.attachUpload": { send: "never", key: FILES, why: "data_base64 is a file of this computer" },
  "rooms.attachDownload": ok("room id, event id, and attachment id the server listed"),
  "display.status": ok("bot name only"),
  "display.thumbnail": ok("bot name only"),
  "plugins.audit": ok("bot name and installed plugin name"),
  "skills.detail": ok("bot name only"),
  "plugins.list": ok("bot name only"),
  "plugins.catalog": ok("a search the person typed"),
  "plugins.inspect": ok("a catalog name the server listed"),
  "plugins.install": ok("a catalog name and the sha the server returned"),
  "plugins.toggle": ok("a plugin key the server listed"),
  "plugins.update": ok("a plugin name the server listed"),
  "plugins.reload": ok("a plugin name the server listed"),
  "plugins.remove": ok("a plugin name the server listed"),
  "bots.restart": ok("bot name only"),
  "bots.restart_scope": ok("bot name only"),
  "peers.probe": { send: "never", key: HERE, why: "url is a loopback port and token of this computer; no peer links on a server" },
  "peers.attach": { send: "never", key: HERE, why: "host and url name a link this computer made; no peer links on a server" },
  "peers.detach": { send: "never", key: HERE, why: "no peer links on a server" },
  "apps.list": ok("bot name only"),
  "apps.install": ok("a catalog name the server listed"),
  "apps.login": ok("a catalog name the server listed"),
  "apps.remove": ok("a catalog name the server listed"),
  // rule 90: live MCP runtime status, tool probe, and gateway reload (never accepts or writes secrets)
  "connections.status": ok("bot and source names only (rule 122)"),
  "mcp.status": ok("bot name only"),
  "mcp.test": ok("bot name and MCP server name the server listed"),
  "mcp.reload": ok("bot name only"),
  // rule 52: computer use acts on the screen of the computer Hermes runs on, the server's, so none of it is set up from here
  "computer.status": { send: "never", key: SCREEN, why: "reads the server's screen driver and permissions" },
  "computer.bot": { send: "never", key: SCREEN, why: "a bot's computer use would act on the server's screen" },
  "computer.toggle": { send: "never", key: SCREEN, why: "turns on computer use on the server's screen" },
  "computer.install": { send: "never", key: SCREEN, why: "installs a screen driver on the server" },
  "computer.grant": { send: "never", key: SCREEN, why: "asks the server's macOS for screen permissions" },
  "machines.list": { send: "never", key: HERE, why: "the Hermes machines list of this computer" },
  "machines.set": { send: "never", key: HERE, why: "registers an SSH machine of this computer with its Hermes" },
  "genui.component": { send: "never", key: HERE, why: "GenUI task cards are read from a bot on this computer only" },
  // rule 54 & rule 99: voice is built for a bot's Hermes on this computer only; a recording here would go to the server
  "voice.info": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.transcribe": { send: "never", key: VOICE, why: "data_base64 is a recording made on this computer" },
  "voice.speak": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.live_status": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.live_session": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.lease": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.set_mode": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.stt.start": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.stt.chunk": { send: "never", key: VOICE, why: "data_base64 is audio recorded on this computer" },
  "voice.stt.stop": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.stt.cancel": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.tts.start": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.tts.feed": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.tts.finish": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  "voice.tts.stop": { send: "never", key: VOICE, why: "voice is for a Hermes on this computer only" },
  // rule 88: Hermes Cloud machines come from this computer's local default Hermes gateway over loopback
  "cloud.machines": { send: "never", key: HERE, why: "reads this computer's local Hermes Cloud login via loopback gateway" },
  "cloud.refresh": { send: "never", key: HERE, why: "refreshes this computer's local Hermes Cloud listing via loopback gateway" },
  "cloud.start": { send: "never", key: HERE, why: "wakes a Cloud machine through this computer's local Hermes gateway" },
  "cloud.connect": { send: "never", key: HERE, why: "connects a Cloud machine through this computer's local Hermes gateway" },
  // rule 94: the ACP registry is read by this computer's bridge and offered for this computer's agents
  "acp.registry": { send: "never", key: HERE, why: "the agents it lists are added on this computer" },
  "acp.icon": { send: "never", key: HERE, why: "an icon for this computer's registry browser" },
  // rule 71: a bot's backup model is in its own config, set on the computer it runs on
  "fallback.get": { send: "never", key: BACKUP, why: "a bot's backup model is set on the computer it runs on" },
  "fallback.set": { send: "never", key: BACKUP, why: "runs `hermes config set` on the computer the bot runs on" },
  // rule 123: how long a bot's question waits is in its own config too
  "clarify.limit": { send: "never", key: WAIT, why: "a bot's waiting time is set on the computer it runs on" },
  "clarify.limit_set": { send: "never", key: WAIT, why: "runs `hermes config set` on the computer the bot runs on" },
  "chat.speed": ok("server-issued chat, route and offer; one listed speed"),
  "models.options": ok("bot name only"),
  "bots.ready": ok("bot and provider ids"),
  "chat.set_model": ok("model, provider and level ids the server listed"),
  "bots.rename": ok("a name the person typed"),
  "bots.avatar": ok("bot name only (a read)"),
  "bots.set_avatar": { send: "without", field: "data", key: FILES, why: "data is a picture file of this computer; clear sends none" },
  "bots.info": ok("bot name only"),
  "bots.page": ok("bot name only"),
  "bots.platforms": ok("no path; fresh flag only"),
  "bots.templates": ok("no fields"),
  "bots.create": ok("a name the person typed"),
  "bots.delete": { send: "never", key: DELETE, why: "a bot is deleted on the computer it runs on (rule 76)" },
  "bots.kanban_board": ok("no fields"),
  "bots.kanban_board_named": ok("validated Hermes board slug only"),
  "bots.routes": ok("bot name only; a read"),
  // rule 78: a route is written into the config of the computer whose gateway serves the bot, never from here
  "bots.routes_set": { send: "never", key: ROUTES, why: "runs `hermes config set gateway.profile_routes` on the computer the bot runs on" },
  "skills.list": ok("bot name only"),
  "commands.list": ok("bot name only"),
  "links.places": ok("bot name only"),
  "panel.terminal": ok("bot name only"),
  "panel.worktrees": ok("bot name only"),
  "panel.diff": ok("path is a worktree the server listed in panel.worktrees"),
  "panel.session_terminal": { send: "never", key: HERE, why: "reads a local terminal session's runs on this computer" },
  "panel.session_worktrees": { send: "never", key: HERE, why: "cwd is a SESSIONS folder of this computer" },
  "panel.session_diff": { send: "never", key: HERE, why: "cwd and path are a SESSIONS folder and worktree of this computer" },
  "panel.diff_ext": ok("bot name and worktree path the server listed"),
  "panel.git_log": ok("bot name and worktree path the server listed"),
  "panel.session_diff_ext": { send: "never", key: HERE, why: "cwd and path are a SESSIONS folder and worktree of this computer" },
  "panel.session_git_log": { send: "never", key: HERE, why: "cwd is a SESSIONS folder of this computer" },
  "panel.pr_view": { send: "never", key: HERE, why: "PR panel uses local signed-in gh CLI in a workspace folder on this computer" },
  "panel.pr_check_log": { send: "never", key: HERE, why: "PR check log uses local signed-in gh CLI in a workspace folder on this computer" },
  "panel.pr_threads": { send: "never", key: HERE, why: "PR threads use local signed-in gh CLI in a workspace folder on this computer" },
  "files.tree": { send: "never", key: HERE, why: "workspace files are scoped to local roots on this computer" },
  "files.search": { send: "never", key: HERE, why: "workspace file search is scoped to local roots on this computer" },
  "files.read": { send: "never", key: HERE, why: "workspace file read is scoped to local roots on this computer" },
  "files.codegraph": { send: "never", key: HERE, why: "workspace code graph is scoped to local roots on this computer" },
  // rule 93: the ship row writes in a worktree of the computer the bot runs on (the server's, there), like panel.diff
  // reads it; the message, title and body are the person's typing
  "panel.ship_state": ok("path is a worktree the server listed in panel.worktrees"),
  "panel.commit": ok("path is a worktree the server listed; the message is the person's typing"),
  "panel.push": ok("path is a worktree the server listed in panel.worktrees"),
  "panel.open_pr": ok("path is a worktree the server listed; title and body are the person's typing"),
  "media.read": ok("path is a file the bot named in its own answer, on the server"),
  "chat.attach": { send: "never", key: FILES, why: "data_base64 is a file of this computer" },
  "runs.list": ok("bot name only"),
  "runs.get": ok("a run id the server listed"),
  "runs.session_list": { send: "never", key: HERE, why: "reads a local terminal session's runs on this computer" },
  "runs.session_get": { send: "never", key: HERE, why: "reads a local terminal session's run on this computer" },
  "runs.prs": ok("a run id the server listed"),
  "runs.cli": { send: "without", field: "cwd", key: HERE, why: "cwd is a SESSIONS folder of this computer; without it the server reads its own" },
  "runs.node_session_sub": ok("live subscription to server-named run, node or ref ids"),
  "agents.catalog": ok("read-only vendor-verified agent catalog & version health check on the server"),
  "term_queue.list": ok("server-persisted TermChat pending queue metadata read"),
  "term_queue.add": ok("server-persisted TermChat pending queue metadata enqueue"),
  "term_queue.cancel": ok("server-persisted TermChat pending queue cancel"),
  "system.telemetry": ok("read-only host telemetry with optional connected peer forwarding"),
  "cli.title": { send: "never", key: HERE, why: "session and cwd are a CLI conversation and folder of this computer" },
  "usage.read": ok("no fields"),
  "term.git_stamps": { send: "never", key: HERE, why: "folders are TERMINALS folders of this computer (rule 62)" },
  "term.git_status": { send: "never", key: HERE, why: "folder is a TERMINALS folder of this computer (rule 62)" },
  "accounts.list": ok("no fields"),
  "accounts.pool": ok("bot name only; the server's Hermes lists its own pool (rule 73)"),
  "accounts.add": ok("a CLI id and a label the person typed"),
  "accounts.set_active": ok("ids the server listed"),
  "accounts.remove": ok("ids the server listed"),
  "accounts.label": ok("a label the person typed"),
  "accounts.discard": ok("ids the server listed"),
  "thread.create": { send: "without", field: "cwd", key: FOLDER, why: "cwd would be a folder of this computer; a plain thread sends none" },
  "thread.project": { send: "without", field: "cwd", key: FOLDER, why: "only the server resolves the project id" },
  "thread.list": ok("bot name only"),
  "thread.open": ok("a thread id the server listed"),
  "thread.handover": { send: "never", key: HERE, why: "local desktop thread composer only" },
  "thread.move": { send: "never", key: FOLDER, why: "cwd is a folder path; moving a thread's workspace stays on the computer hosting the bot" },
  "projects.list": ok("bot name only"),
  "thread.remove": ok("a thread id the server listed"),
  "thread.prs": ok("a thread id the server listed"),
  "runs.node_session": ok("run, node or ref ids the server's own reads named"),
  // rule 74: a bot's Kanban items, read and commented on by the Hermes the bridge runs with (the server's, there)
  "kanban.list": ok("bot name only"),
  "kanban.show": ok("a task id the server listed"),
  "kanban.comment": ok("a task id the server listed and the text the person typed"),
  "kanban.unblock": ok("a task id the server listed"),
  // OMH memory settings: summary/reflect/discord sync take a bot name only; exports write to a folder picked on this computer
  "memory.summary": ok("bot name only"),
  "memory.list": ok("bot name and query only"),
  "memory.lineage": ok("bot name and record id only"),
  "memory.approve": ok("bot name and candidate id only"),
  "memory.reject": ok("bot name, candidate id and short reason only"),
  "memory.pin": ok("bot name, record id and boolean only"),
  "memory.reflect": ok("bot name only"),
  "memory.export_wiki": { send: "never", key: HERE, why: "output_dir is a folder of this computer" },
  "memory.export_icons": { send: "never", key: HERE, why: "output_dir is a folder of this computer" },
  "memory.sync_discord_emoji": ok("bot name only"),
};

const given = (v: unknown) => v !== undefined && v !== null && v !== "";

/** The rule for `op` (an op not in the table has none, and is refused on a server). */
export const ruleOf = (op: string): OpRule | undefined => (Object.prototype.hasOwnProperty.call(REMOTE_OPS, op) ? REMOTE_OPS[op as PageOp] : undefined);

/** Whether `op` could be refused on a server: the client waits for the mode before sending such an op. */
export const mayRefuse = (op: string): boolean => ruleOf(op)?.send !== "always";

/** On a server: the reason `op` with `params` is not sent, or null when it goes. Local mode never asks. */
export function remoteRefusal(op: string, params: Record<string, unknown> | undefined): Key | null {
  const r = ruleOf(op);
  if (!r) return HERE;
  if (r.send === "always") return null;
  if (r.send === "never") return r.key;
  return given(params?.[r.field]) ? r.key : null;
}

const WIN_PATH_RE = /^(?:[A-Za-z]:[\\/]|\\\\)/;
const WSL_PATH_FIELDS = ["cwd", "path", "output_dir", "folder"] as const;

/** True when `v` looks like a Windows drive (`C:\...`) or UNC (`\\wsl$\...`) host path. */
export function isWindowsHostPath(v: unknown): boolean {
  return typeof v === "string" && WIN_PATH_RE.test(v.trim());
}

/** In WSL2 backend mode (rule 136), workspace ops (`files.codegraph`, `files.tree`, `folder.open`, `panel.diff`, ...)
 *  run natively against WSL2's POSIX filesystem, but raw Windows drive/UNC paths are refused before the socket so
 *  Windows host folders never leak into WSL2 state files. */
export function wslRefusal(_op: string, params: Record<string, unknown> | undefined): Key | null {
  if (!params) return null;
  for (const field of WSL_PATH_FIELDS) {
    if (isWindowsHostPath(params[field])) return "wsl.noWinPath";
  }
  const folders = params.folders;
  if (Array.isArray(folders) && folders.some(isWindowsHostPath)) return "wsl.noWinPath";
  return null;
}
