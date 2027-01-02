# omher bridge API (local, same user, preview)

omher's window never talks to Hermes directly. It talks to one process, the **bridge**
(`apps/omher/bridge/omher_bridge.py`), over a single WebSocket, and the bridge talks to each Hermes profile's own
gateway. This page documents that WebSocket protocol so a second client (an editor panel, a script, a test harness)
can be written against it.

**Status: preview.** The protocol is versioned and its surface is locked by a test (see
[Versioning](#versioning)), but there is no supported way yet for a program other than omher to obtain the
connection token. Treat it as a local, same-user interface that may still change in how you connect.

## Connecting

- The bridge listens on `127.0.0.1` only, on a port it picks at start (`--port 0`). It prints one line,
  `OMHER_BRIDGE_READY {"port": N}`, on stdout when it is listening.
- Every connection must carry the token in the query string: `ws://127.0.0.1:<port>/?token=<token>`. A missing or
  different token is refused with HTTP 403 before the WebSocket opens (compared in constant time).
- **Where the token comes from.** The desktop shell (`apps/omher/src-tauri/src/bridge.rs`) makes a new random
  32-hex-character token on every launch, starts the bridge with `--app --token-stdin` and writes the
  token as the first line on its stdin (never on the command line or in the environment), and hands the window the `ws://` URL. The token is not written
  to any file. A restarted bridge gets a new port and a new token.
- **What that means for a third-party client.** There is no documented endpoint, file or command that gives the
  running app's token to another program, and it is not on the bridge's command line or in its
  environment. That is hardening, not a boundary against other programs of the same user. Do not build on reading
  omher's process state. For development you can start your own bridge with a token you choose:

  ```sh
  OMHER_BRIDGE_TOKEN="$(openssl rand -hex 16)" python apps/omher/bridge/omher_bridge.py --port 0 \
    --hermes-home /path/to/scratch-hermes
  ```

  It needs Hermes' Python (the one that can import Hermes). Pointed at the person's own Hermes home (the default
  when `--hermes-home` is not given), a bridge started this way serves reads only and answers every other op with
  `real_home_guarded` (BOUNDARY rule 97); use a scratch home, or `--allow-real-home` for a run the person chose.
  Such a bridge also attaches only to a gateway that already runs: a read for a stopped bot answers `bot_offline`
  instead of starting it, and `--eager` is ignored.
  Running it beside an open omher app has not been tested; both bridges would act on the same bots.

## Frames

All frames are JSON text messages.

**Request** (client to bridge): a string `id` the client picks, a string `op`, and the op's params beside them:

```json
{"id": "r1", "op": "chat.send", "bot": "default", "text": "hello"}
```

No op takes a param named `id`; it is always the request id.

**Reply** (bridge to client), one per request, with the same `id`:

```json
{"id": "r1", "ok": true, "result": {"input_id": "..."}}
{"id": "r1", "ok": false, "error": {"code": "bad_request", "message": "..."}}
```

Replies can arrive out of order: the bridge runs requests concurrently.

**Event** (bridge to every connected client, unrequested): `event` names it, `bot` says which bot, and `session` is
set for a folder chat (absent for the bot's main chat):

```json
{"event": "delta", "bot": "default", "text": "Hel"}
```

## Errors

`error.code` is a short snake_case word; `error.message` is for people and may change. Codes a client should expect:

| code | meaning |
|---|---|
| `bad_request` | the frame is not JSON, lacks a string `id`/`op`, or a param is missing or malformed |
| `unknown_op` | the bridge has no such op (an older bridge, or a typo) |
| `unknown_bot` | no Hermes profile by that name |
| `not_found` | the session, job, file or other thing named does not exist (or is not one this op may touch) |
| `bot_offline` | the bot's gateway (or a linked computer) is not reachable |
| `timeout` | the gateway did not answer in time |
| `busy` | the bot or the resource is in use (a turn runs, another install runs) |
| `changed` | the thing changed since the client read it (compare-before-write ops) |
| `internal` | an unexpected failure inside the bridge; the message names it |
| `real_home_guarded` | this bridge was not started by the omher app and points at the person's own Hermes home, so it serves reads only (BOUNDARY rule 97); start it on a scratch `--hermes-home` |

Other op-specific codes exist (for example `remote_bot`, `no_hermes`, `confirmation_required`, `voice_too_large`).
A code the gateway itself returns is passed through when it is already snake_case; otherwise it reads
`gateway_error`. Unknown codes should be shown with their message, not treated as a crash.

## Boundary

The bridge is where omher's rules are enforced, not the window. Which sessions it may attach to, which commands it
may run, which files it reads and what it masks are all fixed in the bridge and listed in
[`docs/OMHER-BOUNDARY.md`](../OMHER-BOUNDARY.md). A client of this API gets exactly the app's power and no more: the
same ops, the same refusals.

For GPT-Live (rules 99 and 135), only the desktop can send `voice.set_mode` with `mode: "gpt-live"` and
`setting` (`field`, `value`, `route`). This saves one catalog choice without switching call mode. When
`voice.live_status` returns a picker, `voice.live_session` requires `expected`: the picker's `auth`, `route`
and `ready` plus the status's `voice` and `model`. The bridge checks them against fresh status before opening
and does not forward `expected` to the gateway.

The picker has two optional boolean flags for values reported by Core:

- `model_unconfirmed` is true if the model is missing, null, not a string, or empty after trimming.
- `voice_unconfirmed` is true for an explicit null or other non-string voice. An omitted voice keeps the service default.

The corresponding flag is also true if sanitizing or shortening the trimmed value changes it. A flagged
label is for display only: it cannot confirm a save, and either flag blocks starting a call. The user can
select the same catalog entry again even when its label matches the displayed value.

## Versioning

- The protocol version is the `v<N>` in the header of `apps/omher/src/lib/protocol.ts`, which is the source of
  truth. `apps/omher/api/protocol.json` and the tables below are generated from it with `pnpm protocol:schema`.
- **Ops only grow.** `apps/omher/api/released.json` holds the released surface: op names, each param required or
  optional, event names. A test (`apps/omher/src/lib/protocol.contract.test.ts`) fails when an op or event is
  removed, a param is removed, an optional param becomes required, or a required param is added to an existing op.
  Adding ops, events and optional params passes.
- An intended break needs `pnpm protocol:bless` (rewrites `released.json`), a note in the PR, and a CHANGELOG line.
- A bridge test (`apps/omher/bridge/tests/test_protocol_contract.py`) checks that the bridge serves every op listed
  here. The bridge also serves ops the window types outside `protocol.ts` (`thread.*` in `src/threads/types.ts`,
  `kanban.*` in `src/items/`, `runs.node_session` in `src/harness/`). They are not in this surface yet and the
  versioning rule does not cover them: do not rely on them.

## Ops and events

<!-- ops:start -->
<!-- Generated by `pnpm protocol:schema`; edit protocol.ts, not this block. -->

Protocol version 1: 206 ops, 66 events. `?` marks an optional param. Types are TypeScript from `apps/omher/src/lib/protocol.ts`; full shapes are in `apps/omher/api/protocol.json`.

### Ops

| op | params | result |
|---|---|---|
| `accounts.add` | `cli`, `label` | `{ id: string; dir: string }` |
| `accounts.discard` | `cli`, `account` | `Record<string, never>` |
| `accounts.label` | `cli`, `account`, `label` | `Record<string, never>` |
| `accounts.list` | none | `{ groups: AccountGroup[] }` |
| `accounts.pool` | `bot` | `import("../settings/accounts/pool").PoolRead` |
| `accounts.remove` | `cli`, `account` | `Record<string, never>` |
| `accounts.set_active` | `cli`, `account`, `auto?` | `Record<string, never>` |
| `acp.icon` | `agent` | `AcpRegistryIcon` |
| `acp.registry` | `refresh?` | `AcpRegistryResult` |
| `agents.catalog` | `refresh?` | `AgentsCatalogResult` |
| `approval.respond` | `bot`, `request_id`, `choice`, `session?`, `include?` | `Record<string, never>` |
| `apps.add` | `bot`, `name`, `address`, `key?` | `Record<string, never>` |
| `apps.install` | `bot`, `name` | `AppRun` |
| `apps.key_set` | `bot`, `name`, `key`, `seen` | `Record<string, never>` |
| `apps.keys` | `bot` | `{ bot: string; rows: AppKey[] }` |
| `apps.list` | `bot` | `{ catalog: boolean; read: boolean; hidden: number; apps: AppRow[]; skills: AppSkill[] }` |
| `apps.login` | `bot`, `name` | `AppRun` |
| `apps.remove` | `bot`, `name` | `AppRun` |
| `automations.add` | `bot`, `name`, `schedule`, `prompt`, `deliver?` | `{ job: string; name: string }` |
| `automations.list` | none | `{ automations: Automation[] }` |
| `automations.pause` | `bot`, `job` | `{ job: string }` |
| `automations.proof` | none | `CronProofRead` |
| `automations.remove` | `bot`, `job` | `{ job: string }` |
| `automations.resume` | `bot`, `job` | `{ job: string }` |
| `bots.avatar` | `bot` | `{ rev: number \| null; data: string \| null }` |
| `bots.create` | `name`, `description?`, `isolated_auth?` | `BotCreate` |
| `bots.delete` | `bot`, `confirm` | `BotDelete` |
| `bots.info` | `bot` | `BotInfo` |
| `bots.kanban_board` | none | `KanbanBoardRead` |
| `bots.list` | none | `{ bots: Bot[] }` |
| `bots.page` | `bot` | `BotPage` |
| `bots.platforms` | `fresh?` | `PlatformsRead` |
| `bots.ready` | `bot`, `provider?` | `BotReady` |
| `bots.rename` | `bot`, `name` | `{ display_name: string }` |
| `bots.restart` | `bot`, `interrupt?` | `RestartResult` |
| `bots.restart_scope` | `bot` | `RestartScope` |
| `bots.routes` | `bot` | `BotRoutes` |
| `bots.routes_set` | `bot`, `action`, `base`, `platform?`, `owner?`, `guild?`, `chat?`, `index?` | `BotRoutesSet` |
| `bots.set_avatar` | `bot`, `data?`, `clear?` | `{ avatar_rev: number \| null }` |
| `bots.templates` | none | `BotTemplates` |
| `chat.approval_mode` | `bot`, `session`, `thread?`, `yolo?`, `conversation?` | `{ yolo: boolean; profile: "manual" \| "smart" \| "off"; conversation: string }` |
| `chat.attach` | `bot`, `kind`, `name`, `data_base64` | `AttachResult` |
| `chat.branch` | `bot`, `title?`, `name?`, `through_message_id?`, `session?` | `{ session_id: string; stored_session_id: string; title: string; message_count: number }` |
| `chat.btw` | `bot`, `text`, `session?` | `{ task_id: string }` |
| `chat.command` | `bot`, `text`, `session?` | `Record<string, never>` |
| `chat.compress` | `bot`, `session?` | `{ output: string }` |
| `chat.discard` | `bot`, `session?` | `{ discarded: number }` |
| `chat.interrupt` | `bot`, `session?` | `Record<string, never>` |
| `chat.open` | `bot`, `existing_only?` | `ChatOpenResult` |
| `chat.persistent` | `bot`, `session`, `action`, `text?`, `ticket?`, `busy?` | `{ handled: boolean; state?: "idle" \| "armed" \| "active" \| "waiting" \| "paused" \| "stopped" \| "done" \| "unavailable"; line?: string; ticket?: string; input_id?: string; admission_key?: string }` |
| `chat.reset` | `bot`, `session?` | `{ session_id: string; target_session_id: string; previous_target_session_id: string }` |
| `chat.send` | `bot`, `text`, `session?`, `reply_to?`, `message_reply?`, `queued?`, `attachment_ids?`, `voice_turn?`, `surface?`, `voice_context?`, `interrupted?`, `auto_thread?` | `{ input_id: string; admission_key?: string; paused?: boolean; reset?: boolean; rewound?: boolean; session_id?: string; target_session_id?: string }` |
| `chat.set_model` | `bot`, `restore_default?`, `model?`, `provider?`, `reasoning?`, `session?` | `ModelCurrent & { reasoning_levels?: string[]; restore?: "inherited" \| "busy" \| "pending" \| "partial" \| "refused" \| "unconfirmed" } & ({ status?: never } \| { status: "deferred"; request_id: string; target_model: string; target_provider: string })` |
| `chat.speed` | `bot`, `session?`, `expected`, `model`, `provider`, `ticket?`, `value?` | `{ value: string; options: string[]; ticket: string }` |
| `chat.steer` | `bot`, `text`, `session?`, `auto_thread?` | `{ status: "queued" \| "rejected" \| "uncertain" }` |
| `clarify.limit` | `bot` | `ClarifyLimit` |
| `clarify.limit_set` | `bot`, `seconds` | `ClarifyLimitSet` |
| `clarify.respond` | `bot`, `request_id`, `answer?`, `answers?`, `session?` | `Record<string, never>` |
| `clarify.save` | `bot`, `request_id`, `question_id`, `answer`, `rev`, `session?` | `{ saved: boolean; rev: number; answer?: string \| null }` |
| `cli.title` | `agent`, `session`, `cwd?` | `{ title: string; model?: string; started?: number }` |
| `cloud.connect` | `agent_id`, `account_id?` | `CloudConnectResult` |
| `cloud.machines` | none | `CloudMachinesResult` |
| `cloud.refresh` | `account_id?` | `CloudMachinesResult` |
| `cloud.start` | `agent_id`, `account_id?` | `CloudStartResult` |
| `commands.list` | `bot` | `{ commands: SlashCommand[] }` |
| `computer.bot` | `bot` | `{ state: ComputerSwitch; why: "" \| "offline" \| "unread" \| "disabled"; code_focus: boolean }` |
| `computer.grant` | none | `ComputerDriverRun` |
| `computer.install` | none | `ComputerDriverRun` |
| `computer.status` | none | `ComputerStatus` |
| `computer.toggle` | `bot`, `on` | `ComputerToggle` |
| `connections.status` | `bot`, `source`, `fresh?` | `ConnectionsAnswer` |
| `delegation.pause` | `bot`, `paused` | `{ supported: boolean; paused: boolean }` |
| `delegation.status` | `bot` | `{ supported: boolean; paused: boolean; max_spawn_depth: number; max_concurrent_children: number; active: { subagent_id: string; parent_id: string \| null; depth: number; goal: string; delegation_id: string \| null; model: string; status: string; tool_count: number; started_at: number \| null }[] }` |
| `device.declare` | `bot?`, `device` | `DeviceDeclareResult` |
| `device.respond` | `bot`, `request_id`, `result?`, `error?` | `DeviceRespondResult` |
| `display.status` | `bot` | `{ supported: boolean; installed: boolean; running: boolean; geometry: string; display: string; blocker: string }` |
| `display.thumbnail` | `bot` | `{ data_url: string; suppressed: boolean }` |
| `elsewhere.list` | `bot`, `snapshot?` | `{ sessions: Away[] }` |
| `fallback.get` | `bot` | `BackupChain` |
| `fallback.set` | `bot`, `chain`, `base` | `BackupSet` |
| `files.codegraph` | `bot?`, `cwd?`, `max_nodes?`, `include_cochange?`, `force?` | `CodeGraphResult` |
| `files.read` | `bot?`, `cwd?`, `path`, `offset?`, `length?` | `FilesReadResult` |
| `files.search` | `bot?`, `cwd?`, `query`, `limit?` | `FilesSearchResult` |
| `files.tree` | `bot?`, `cwd?`, `path?`, `include_hidden?` | `FilesTreeResult` |
| `folder.close` | `bot`, `session` | `Record<string, never>` |
| `folder.open` | `bot`, `cwd` | `FolderOpenResult` |
| `folder.resume` | `bot`, `cwd`, `stored` | `FolderResumeResult` |
| `genui.component` | `bot`, `key` | `{ card: GenuiTaskCard \| null }` |
| `hello` | none | `HelloResult` |
| `her.open` | `bot` | `HerOpenResult` |
| `inbox.list` | `bot`, `limit?` | `{ items: { session_id: string; job_id: string; job_name: string; delivered_at: number; preview: string; unread: boolean; running: boolean }[]; unread_count: number }` |
| `inbox.read` | `bot`, `session_id`, `read?` | `{ ok: boolean }` |
| `keys.model_remove` | `bot`, `provider` | `Record<string, never>` |
| `keys.model_set` | `bot`, `provider`, `key`, `seen` | `Record<string, never>` |
| `keys.models` | `bot` | `{ bot: string; rows: KeyProvider[] }` |
| `links.places` | `bot` | `{ places: LinkPlaces }` |
| `logins.add` | `bot`, `address`, `identifier`, `password`, `otp?`, `label?` | `Record<string, never>` |
| `logins.list` | `bot`, `browser_ok?` | `LoginsAnswer` |
| `logins.remove` | `bot`, `login` | `{ removed: boolean }` |
| `logins.update` | `bot`, `login`, `revision`, `site`, `address?`, `identifier?`, `password?`, `otp?`, `label?` | `Record<string, never>` |
| `logins.used` | `bot` | `{ rows: LoginUse[] }` |
| `machines.list` | none | `HermesMachines` |
| `machines.set` | `label`, `host`, `port?`, `key?`, `on` | `HermesMachineSet` |
| `managers.lock` | `bot`, `name` | `Record<string, never>` |
| `managers.set` | `bot`, `name`, `enabled` | `Record<string, never>` |
| `managers.unlock` | `bot`, `name`, `password` | `Record<string, never>` |
| `mcp.reload` | `bot`, `confirm?` | `McpReloadResult` |
| `mcp.status` | `bot` | `McpStatusResult` |
| `mcp.test` | `bot`, `name`, `refresh?` | `McpTestResult` |
| `media.read` | `bot`, `path`, `info?` | `MediaFile` |
| `models.options` | `bot` | `ModelOptions` |
| `omh.delegated_fast` | `scope`, `bot?`, `session?`, `expected?`, `choice?` | `{ choice: "inherit" \| "on" \| "off"; enabled: boolean; source: "global" \| "bot" \| "session" \| "default" }` |
| `panel.commit` | `bot`, `path`, `message`, `files?` | `ShipCommit` |
| `panel.diff` | `bot`, `path`, `scope?` | `WorktreeDiff` |
| `panel.diff_ext` | `bot`, `path?`, `mode?`, `sha?`, `base?`, `context?` | `ExtendedDiffResult` |
| `panel.git_log` | `bot`, `path?`, `limit?` | `GitLogResult` |
| `panel.open_pr` | `bot`, `path`, `title`, `body?` | `ShipPr` |
| `panel.pr_check_log` | `bot?`, `cwd?`, `path?`, `repo`, `run_id` | `PrCheckLogResult` |
| `panel.pr_threads` | `bot?`, `cwd?`, `path?` | `PrThreadsResult` |
| `panel.pr_view` | `bot?`, `cwd?`, `path?` | `PrViewResult` |
| `panel.push` | `bot`, `path` | `ShipPush` |
| `panel.session_diff` | `cwd`, `path` | `WorktreeDiff` |
| `panel.session_diff_ext` | `cwd`, `path?`, `mode?`, `sha?`, `base?`, `context?` | `ExtendedDiffResult` |
| `panel.session_git_log` | `cwd`, `path?`, `limit?` | `GitLogResult` |
| `panel.session_terminal` | `link?`, `bot?`, `session?` | `{ runs: TerminalRun[] }` |
| `panel.session_worktrees` | `cwd` | `{ worktrees: Worktree[] }` |
| `panel.ship_state` | `bot`, `path` | `ShipState` |
| `panel.terminal` | `bot` | `{ runs: TerminalRun[] }` |
| `panel.worktrees` | `bot` | `{ worktrees: Worktree[] }` |
| `peers.attach` | `peer`, `label`, `host`, `url` | `{ peer: string; bots: Bot[] }` |
| `peers.detach` | `peer` | `Record<string, never>` |
| `peers.probe` | `url`, `label?` | `PeerProbe` |
| `plugins.audit` | `bot`, `name` | `{ name: string; risk_categories: string[]; hook_count: number; isolation: string }` |
| `plugins.catalog` | `bot`, `query?`, `category?`, `limit?` | `CatalogResult` |
| `plugins.inspect` | `bot`, `catalog_name` | `InspectResult` |
| `plugins.install` | `bot`, `catalog_name`, `inspected_sha` | `{ name: string; enabled: boolean; restart_required: boolean; warnings: string[]; missing_env: string[] } & PluginLoad` |
| `plugins.list` | `bot` | `{ plugins: PluginRow[] }` |
| `plugins.reload` | `bot`, `name?` | `{ load: "live" \| "restart" \| "failed"; line?: string; missing?: string[]; restart_bot?: string }` |
| `plugins.remove` | `bot`, `name` | `{ name: string }` |
| `plugins.toggle` | `bot`, `key`, `enable` | `{ name: string; restart_required: boolean } & PluginLoad` |
| `plugins.update` | `bot`, `name` | `{ name: string; unchanged: boolean; restart_required: boolean } & PluginLoad` |
| `rollback.diff` | `bot`, `hash`, `session?` | `{ stat: string; diff: string }` |
| `rollback.list` | `bot`, `session?` | `{ enabled: boolean; checkpoints: { hash: string; label: string; ts: number \| string \| null }[]; undo_hint: string }` |
| `rollback.restore` | `bot`, `hash`, `file_path?`, `all?`, `session?` | `{ success: boolean; restored_to: string; reason: string; restored_files: string[]; history_removed: number; error: string }` |
| `rooms.approve` | `bot`, `room_id`, `member_id`, `task_id`, `execution_generation`, `choice`, `request_id` | `{ approved: boolean }` |
| `rooms.attachDownload` | `bot`, `room_id`, `event_id`, `attachment_id` | `{ attachment_id: string; name: string; mime: string; data_base64: string }` |
| `rooms.attachUpload` | `bot`, `room_id`, `name`, `mime`, `kind?`, `data_base64` | `{ attachment_id: string; name: string; mime: string; kind: string; size_bytes: number }` |
| `rooms.context` | `bot`, `room_id`, `purpose?`, `notes?`, `routing?`, `lead_member_id?` | `{ purpose: string; notes: string; routing: string; lead_member_id: string }` |
| `rooms.continue` | `bot`, `room_id`, `discussion_event_id` | `{ continued: boolean }` |
| `rooms.create` | `bot`, `name`, `members` | `{ room_id: string; name: string; members: string[] }` |
| `rooms.disband` | `bot`, `room_id` | `{ disbanded: boolean }` |
| `rooms.discard` | `bot`, `room_id`, `task_id`, `member_id?`, `execution_generation?` | `{ discarded: boolean }` |
| `rooms.list` | `bot` | `{ rooms: { room_id: string; name: string; members: string[]; disbanded: boolean; revision?: number; updated_at?: number; origin?: "omher" \| "elsewhere" }[]; seatable?: string[]; can_edit_members?: boolean }` |
| `rooms.log` | `bot`, `room_id`, `since_seq?`, `limit?` | `{ events: { seq: number; event_id?: string; thread_id?: string; discussion_event_id?: string; sender: string; profile?: string; actor_kind?: string; actor_id?: string; created_at?: number; kind: string; text: string; member_ids?: string[]; member_id?: string; error?: string; reason?: string; status?: string; passed?: boolean; round_index?: number; attachments?: { attachment_id: string; name: string; mime: string; kind: string; size_bytes: number }[] }[]; cursor?: number; latest_seq: number; has_more: boolean }` |
| `rooms.rename` | `bot`, `room_id`, `name` | `{ room_id: string; name: string }` |
| `rooms.retry` | `bot`, `room_id`, `task_id`, `member_id?`, `execution_generation?` | `{ retried: boolean }` |
| `rooms.send` | `bot`, `room_id`, `text`, `thread_id?`, `attachments?` | `{ accepted: boolean; driver_started: boolean }` |
| `rooms.state` | `bot`, `room_id` | `{ room_id: string; name: string; revision?: number \| null; members: string[]; room_members?: { member_id: string; profile: string; handle: string; display_name: string }[]; context?: { purpose: string; notes: string; routing: string; lead_member_id: string }; routing_modes?: string[]; driver_status: string; member_activity?: { member_id: string; profile: string; display_name: string; status: string; round_index?: number; started_at?: number; progress_at?: number; tool?: string }[]; max_rounds?: number \| null; max_continues?: number \| null; last_error?: string \| null; pending_actions_count?: number; pending_actions?: { kind: string; member_id: string; display_name: string; task_id: string; execution_generation: number; request_id?: string; command?: string; description?: string; reason?: string; deny_only?: boolean }[]; change_events?: boolean }` |
| `rooms.stop` | `bot`, `room_id` | `{ cancelled: boolean }` |
| `rooms.update_members` | `bot`, `room_id`, `expected_revision`, `members` | `{ room_id: string; name: string; revision: number; members: string[]; room_members: { member_id: string; profile: string; handle: string; display_name: string }[] }` |
| `routines.list` | `bot` | `{ routines: Routine[] }` |
| `runs.cli` | `agent?`, `cwd?`, `since?` | `{ runs: AgentRunSummary[]; agents: Record<CliAgent, CliAgentStatus> }` |
| `runs.get` | `bot`, `run` | `RunDetail` |
| `runs.list` | `bot` | `{ runs: AgentRunSummary[] }` |
| `runs.node_session_sub` | `sub_id`, `action?`, `bot?`, `ref?`, `run?`, `node?`, `goal?`, `since?`, `include_thinking?`, `poll_s?` | `{ subscribed: boolean; sub_id: string; session?: Record<string, unknown> \| null; why?: string; executor?: string }` |
| `runs.prs` | `bot`, `run` | `{ prs: Record<string, NodePr> }` |
| `runs.session_get` | `link?`, `bot?`, `session?`, `run` | `RunDetail` |
| `runs.session_list` | `link?`, `bot?`, `session?` | `{ runs: AgentRunSummary[] }` |
| `secure.hold` | `bot`, `request_id`, `kind`, `session?`, `accepted` | `{ held: boolean }` |
| `secure.ready` | none | `Record<string, never>` |
| `secure.respond` | `bot`, `request_id`, `kind`, `session?`, `decline?`, `value?`, `identifier?`, `password?` | `{ status: "taken" \| "declined" \| "unconfirmed" }` |
| `session.context` | `bot`, `session?` | `{ model: string; context_used: number; context_max: number; context_percent: number; estimated_total: number; categories: { name: string; tokens: number; percent: number }[]; prompt_cache: { tier: string; confidence: string; warming_off: boolean; ttl_seconds: number \| null; reason: string } \| null }` |
| `skills.detail` | `bot` | `{ skills: { name: string; description: string; est_tokens: number; locked: boolean; source: string }[] }` |
| `skills.list` | `bot` | `{ skills: Skill[] }` |
| `subagents.interrupt` | `bot`, `subagent_id`, `session?` | `{ found: boolean; subagent_id: string }` |
| `subagents.list` | `bot`, `session?` | `{ subagents: { subagent_id: string; goal: string; status: string; model: string; last_tool: string; tool_count: number; accepting_steer: boolean }[] }` |
| `subagents.roster` | `bot` | `{ supported: boolean; sessions: { session_id: string; active_children: number; active_processes: number }[] }` |
| `subagents.steer` | `bot`, `subagent_id`, `text`, `session?` | `{ status: string; subagent_id: string }` |
| `subagents.tail` | `bot`, `subagent_id`, `session?` | `{ subagent_id: string; available: boolean; text: string; truncated: boolean }` |
| `suggestion.profile.get` | `bot` | `SuggestionProfileState` |
| `suggestion.profile.set` | `bot`, `enabled`, `expected`, `confirmed` | `SuggestionProfileState` |
| `swarm.control` | `action`, `run?`, `ticket?`, `text?`, `bots?`, `key?`, `assignee?` | `{ runs?: import("../swarm/types").SwarmSummary[]; run?: import("../swarm/types").SwarmRun }` |
| `system.telemetry` | `peer?` | `SystemTelemetry` |
| `tasks.linear` | `bot` | `{ configured: boolean; server: string }` |
| `term.git_stamps` | `folders` | `{ stamps: Record<string, string \| null> }` |
| `term.git_status` | `folder` | `{ state: FolderGitState \| null; later?: boolean }` |
| `term_queue.add` | `session_id`, `text`, `scheduled_at?` | `{ item: TermQueueItem; items: TermQueueItem[] }` |
| `term_queue.cancel` | `item_id` | `{ removed: boolean; items: TermQueueItem[] }` |
| `term_queue.list` | `session_id?` | `{ items: TermQueueItem[] }` |
| `updates.component` | `component`, `mode` | `ComponentUpdate` |
| `usage.read` | `sources?` | `UsageResult` |
| `voice.info` | `bot?` | `VoiceInfo` |
| `voice.lease` | `bot`, `kind`, `lease`, `active` | `{ supported: boolean; active: boolean; warning?: "failed" \| "missing_msvcp" }` |
| `voice.live_session` | `bot`, `sdp`, `history?`, `expected?` | `VoiceLiveSessionResult` |
| `voice.live_status` | `bot` | `VoiceLiveStatus` |
| `voice.set_mode` | `bot`, `mode`, `setting?` | `VoiceLiveStatus` |
| `voice.speak` | `bot?`, `text`, `part` | `VoiceSpeech` |
| `voice.stt.cancel` | `bot`, `stream_id` | `Record<string, never>` |
| `voice.stt.chunk` | `bot`, `stream_id`, `data_base64` | `Record<string, never>` |
| `voice.stt.start` | `bot`, `sample_rate` | `{ stream_id: string }` |
| `voice.stt.stop` | `bot`, `stream_id` | `Record<string, never>` |
| `voice.transcribe` | `bot?`, `data_base64`, `mime`, `prompt_hint?`, `tidy?` | `{ transcript: string; provider: string; tidied?: boolean }` |
| `voice.tts.feed` | `bot`, `stream_id`, `text` | `{ cut?: boolean }` |
| `voice.tts.finish` | `bot`, `stream_id` | `Record<string, never>` |
| `voice.tts.start` | `bot` | `{ stream_id: string }` |
| `voice.tts.stop` | `bot`, `stream_id` | `Record<string, never>` |

### Events

Every event also carries `bot` and, for a folder chat, `session`.

| event | fields |
|---|---|
| `accounts.update` | `peer_host?`, `auto?` |
| `approval.request` | `peer_host?`, `request_id`, `receipt_key?`, `title`, `command`, `choices`, `jobs?`, `deny_only?`, `subagent?`, `cwd?`, `timeout_s?`, `plan?` |
| `bot.incoming` | `peer_host?`, `delivery_id`, `from_name`, `from_handle`, `from_bot?`, `text`, `expects_reply`, `expecting?`, `retry?` |
| `bot.reply` | `peer_host?`, `delivery_id`, `status`, `reply?`, `reason?` |
| `bot.restarted` | `peer_host?`, `ok` |
| `bot.sent` | `peer_host?`, `tool_id`, `id?`, `status`, `reason?`, `wake?` |
| `bot.status` | `peer_host?`, `status`, `running` |
| `bots.update` | `peer_host?`, `removed?` |
| `brief.ready` | `peer_host?`, `owner_name` |
| `btw.answer` | `peer_host?`, `task_id`, `question`, `text`, `error` |
| `chat.bg` | `peer_host?`, `bg_waiting` |
| `chat.lost` | `peer_host?`, `lost` |
| `chat.reset` | `peer_host?`, `session_id?`, `target_session_id?`, `previous_target_session_id?` |
| `chat.resync` | `peer_host?` |
| `clarify.request` | `peer_host?`, `request_id`, `question`, `subagent?`, `choices?`, `multi_select?`, `questions?`, `qid?`, `timeout_s?`, `left_s?`, `saves?`, `revs?`, `answers?` |
| `clarify.saved` | `peer_host?`, `request_id`, `question_id`, `answer`, `rev` |
| `command.output` | `peer_host?`, `id`, `text`, `command?` |
| `delta` | `peer_host?`, `text`, `segment_id?` |
| `device.authorize` | `peer_host?`, `request_id`, `device_id`, `session_key?`, `tool`, `summary`, `detail?`, `tool_call_id?` |
| `device.cancel` | `peer_host?`, `request_id`, `device_id`, `exec_id` |
| `device.exec` | `peer_host?`, `request_id`, `device_id`, `session_key?`, `exec_id`, `grant`, `command`, `login`, `timeout_s`, `stdin?`, `cwd?` |
| `device.expired` | `peer_host?`, `request_id`, `reason` |
| `device.release` | `peer_host?`, `request_id`, `device_id`, `grant` |
| `elsewhere.update` | `peer_host?`, `snapshot?` |
| `folder.closed` | `peer_host?`, `reason?` |
| `message` | `peer_host?`, `reply_stamp?`, `id`, `text`, `watch?`, `settles_progress?` |
| `message.dropped` | `peer_host?`, `id` |
| `message.queued` | `peer_host?`, `id` |
| `message.taken` | `peer_host?`, `id` |
| `model.outcome` | `peer_host?`, `request_id`, `status`, `target_model`, `target_provider`, `model`, `provider`, `reasoning?`, `reasoning_wire?`, `reasoning_levels`, `message?` |
| `plan` | `peer_host?`, `items` |
| `platforms.update` | `peer_host?` |
| `plugin.added` | `peer_host?`, `name`, `title`, `tools`, `hooks`, `ts` |
| `plugins.update` | `peer_host?` |
| `process.done` | `peer_host?`, `id?`, `state`, `quiet?`, `exit?`, `subagent?`, `count?`, `failed?` |
| `progress` | `peer_host?`, `id`, `text`, `already_streamed` |
| `prompt.expired` | `peer_host?`, `request_id`, `reason`, `answers?`, `got?` |
| `prompt.suggestion` | `peer_host?`, `text`, `turn_id`, `admission_key` |
| `rewound` | `peer_host?`, `text?`, `turns?` |
| `rooms.changed` | `peer_host?`, `room_ids`, `broadcast_id?` |
| `routine.added` | `peer_host?`, `routine_id`, `name`, `schedule`, `next_run_at`, `deliver`, `origin`, `ts` |
| `routine.ran` | `peer_host?`, `routine_id`, `name`, `status`, `ts`, `delivered?` |
| `routines.update` | `peer_host?` |
| `runs.conversation_delta` | `peer_host?`, `sub_id`, `ref`, `seq`, `ops`, `state?`, `model?` |
| `secure.request` | `peer_host?`, `kind`, `origin?`, `host?`, `reads_as?`, `words?`, `name?`, `env_var?`, `skill?`, `command?`, `left_s?`, `computer_only?`, `request_id` |
| `secure.waiting` | `peer_host?`, `request_id`, `kind`, `left_s?` |
| `session.title` | `peer_host?`, `title` |
| `skill` | `peer_host?`, `name` |
| `status` | `peer_host?`, `text`, `retry?`, `fallback?` |
| `steer.leftover` | `peer_host?`, `text?`, `unknown?` |
| `subagent` | `peer_host?`, `id`, `agent?`, `name?`, `delegation?`, `index`, `count`, `goal`, `dag?`, `model?`, `state`, `tool?`, `step?`, `diff?`, `summary?`, `seconds?` |
| `suggestion.profile.changed` | `peer_host?`, `pending` |
| `thinking` | `peer_host?`, `text?` |
| `tool.diff` | `peer_host?`, `tool_id`, `files` |
| `tool.end` | `peer_host?`, `tool_id`, `name`, `ok`, `ms`, `error?`, `error_cut?` |
| `tool.shot` | `peer_host?`, `tool_id`, `mime`, `data_base64` |
| `tool.start` | `peer_host?`, `tool_id`, `work_key?`, `command_at?`, `name`, `detail`, `dag?`, `action?`, `label?`, `bot_ask?` |
| `turn.end` | `peer_host?`, `outcome`, `answer_id?`, `error?`, `quiet?`, `suggestion?`, `bg_waiting?` |
| `turn.start` | `peer_host?`, `admission_key?`, `goal_pending?` |
| `voice.stt.error` | `peer_host?`, `stream_id`, `message` |
| `voice.stt.final` | `peer_host?`, `stream_id`, `transcript`, `provider` |
| `voice.stt.partial` | `peer_host?`, `stream_id`, `text` |
| `voice.tts.chunk` | `peer_host?`, `stream_id`, `data_base64` |
| `voice.tts.end` | `peer_host?`, `stream_id` |
| `voice.tts.fallback` | `peer_host?`, `stream_id` |
| `voice.tts.start` | `peer_host?`, `stream_id`, `sample_rate`, `channels` |
<!-- ops:end -->
