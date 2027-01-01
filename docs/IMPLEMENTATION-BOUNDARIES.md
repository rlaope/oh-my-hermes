# Implementation Boundaries

The full text of every scoped exception to OMH's core rule: no LLM, API,
Discord, Slack, GitHub, or network calls inside core `omh` features unless the
user explicitly approves a scoped integration. `AGENTS.md` (Implementation
Boundaries) keeps the rule, the Hermes-native child boundary, and one pointer
line per exception; this page holds the rest, moved there verbatim.
`tests/test_handoff_safety_contract_enforcement.py` pins every exception
(INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`, INVARIANT 2's
`NETWORK_CLIENT_BRIDGES` and `HERMES_INTERPRETER_SCRIPTS`), so a change to one
moves the code, this page and that test together.

## Scoped exceptions

- **Desktop installation** (`omh desktop install`, owner-approved 2026-12-28).
  `src/install/desktop_app.py` downloads the architecture-specific macOS archive
  and SHA256 sidecar from the fixed `rlaope/oh-my-hermes` release
  `omh-desktop-latest` only on explicit request. HTTPS redirects stay on GitHub
  release hosts, proxies are disabled, downloads have size and time limits, and
  no user data or credentials are sent. `--from` uses a local app or archive
  without network access. Checksums, bundle identity, contained paths and the
  macOS code signature are checked before replacing the one app in
  `~/Applications/Oh-My-Hermes.app`. Fixed `ps` and `codesign` commands have
  closed stdin and a timeout. Older versions are refused. A failed activation
  restores the previous bundle. If rollback fails, the transaction directory
  and previous bundle remain on disk and the error names their recovery path.
  CLI installation refuses a running app. The bundled installer also serves
  an explicit Desktop update confirmation which can replace its own running
  bundle before the person chooses to restart. It never launches an app or
  changes a profile, OMH runtime or Hermes gateway. `desktop status` reads only
  local bundle metadata. The checksum protects transfer integrity. Ad hoc
  signatures are accepted for local builds and do not imply notarization.

The Hermes-native child boundary (`omh coding hermes-child dispatch`, with its
paired-run and final-review front doors) is not repeated here: its one copy
stays in `AGENTS.md`, where `tests/test_paired_run_arm_home.py` reads it. The
one deletion it makes beyond its own dispatch's scratch home is stated there
too: old scratch homes that OMH created and marked, swept only under the
conditions the code checks (`_sweep_scratch_homes`), and nothing else. That
removal never follows a link (`_remove_marker_last`); on Windows a
check-then-use window remains under the per-user temp root.

- **Fanout dispatch bridge** (`omh coding fanout dispatch`, plus its
  `omh coding run` entry that builds and dispatches a one-unit contract
  through the same engine): an explicit operator command that spawns LOCAL
  agent CLIs (they make their own network calls; omh makes none) in per-unit
  worktrees against a frozen `fanout_contract/v2`, recording every spawn and
  exit as observed journal evidence. It never runs by default, never merges
  branches, never persists raw prompts under `.omh`, and never executes
  outside an explicit `dispatch`/`run` invocation against an explicitly named
  owner. Chat-prepared handoffs stay prompt-only for prompt-only profiles.
- **Fanout diagnostics** (`omh coding fanout dispatch --diagnostics`): only
  the closed local diagnostic command set, after producer verification GREEN.
  Binaries come from `PATH`; no shell text or user-selected executable;
  detached fixed-revision worktrees; messages and absolute paths stripped;
  child environment redacted; concurrency, time and output capped; the
  provider's whole process tree always reaped and every temporary worktree
  removed. On Windows the provider starts suspended, enters a kill-on-close
  Job Object, and resumes only after ownership succeeds; clean evidence
  requires the Job Object to report zero active processes.
- **Agent Skills repo discovery** (`omh quality-evidence agent-skills
  --probe-codex` or `--probe-opencode`) lets a maintainer request a local
  listing after a repo install matches the inventory and the host version
  is observed. opencode uses its readiness version check and `opencode debug
  skill`. Codex runs both `codex --version` and `codex app-server --listen
  stdio://` under the mandatory fence in separate temporary roots, using
  the same system executable. Only the app-server receives stdin, limited
  to `initialize`, `initialized` and `skills/list` for one disposable cwd.
  No thread, turn or model request is allowed. Only generated skill
  definitions are staged in a disposable project. The inspected checkout,
  project settings, plugins, extra skills and real home are never passed as
  inputs to that listing. The child receives a fresh HOME and XDG directories,
  no credential variables and no network. The diagnostic analyzer
  fence is mandatory. Without it, the listing is held and never runs.
  `src/quality/opencode_skill_probe.py` uses the diagnostic process owner
  and bounded stdout drainer (30 seconds, 2 MiB, stderr discarded). Only
  the counts and relative scan path reach the receipt. The process tree is
  reaped before cleanup. Any cleanup failure holds the result. No listing
  runs by default, in user scope, or when reading stored receipts.
- **Local proofreader** (scoped exception, automatic checks off by default):
  the main or clarify free-text composer checks unprotected draft text on a
  local LanguageTool server on Alt+P. The first successful Alt+P saves automatic
  checks after 600 ms quiet if the preference file is absent. A valid saved
  preference wins over the `OMH_PROOFREAD=1` fallback. Alt+P explicitly checks or
  opens only the issue at the cursor. Automatic results only underline; they never take keys or open review.
  `src/tui/proofread.py` uses stdlib `http.client` and `socket`, plain HTTP to
  loopback IP literals only (`localhost` is pinned to `127.0.0.1`), no proxies
  or redirects, a five-second elapsed deadline, a 512 KiB reply cap and a
  20,000-character draft cap. Masked fields send nothing; code, commands,
  image tokens and paste chips are excluded. No automatic server installation
  or startup, silent rewrite or submission. Replacement and local dictionary
  changes are explicit per issue; accepted edits use `Composer.replace` and its
  normal undo. Only `tui/app.py`
  may import the client, pinned by
  `NoNetworkClientInSource.test_local_proofreader_import_surface_and_owner` in
  `tests/test_handoff_safety_contract_enforcement.py`.
- **Next-prompt suggestion** (scoped exception, owner-approved 2026-12-11 as
  opt-in, off by default): with `omh theme suggest on` saved (`hermes` mode;
  `OMH_SUGGEST` changes only the OMH TUI in one terminal), the OMH plugin's
  `pre_llm_call` adds one instruction to an
  OMH TUI turn (`platform` `tui`, never a delegated child's) asking the model to
  end its reply with a fenced `omh-next` block holding one next prompt in the
  user's language, or none. Only the saved choice decides it (a terminal's
  `OMH_SUGGEST` is the TUI's alone), and Hermes' own `hermes --tui` and
  omher's chats (its bridge opens sessions with no source, which Hermes
  resolves to `tui`) get it too. omher's bridge reads the same contract: it
  hides the block while a reply streams, strips it from the final text and
  offers its text on `turn.end` by the saved mode only, and omher's composer
  only fills itself with it ([omher Boundary](OMHER-BOUNDARY.md), rule 96).
  It rides the turn Hermes
  already makes: OMH makes no model call, and a local-only setup gets no
  instruction (`state` only).
  `transform_llm_output` strips the block when it ends the reply, as the
  contract asks, before Hermes persists the reply, so the transcript, exports,
  memory and summaries read the reply without it. A block that does not end the
  reply (prose after it, or an earlier one of two) is reply text and stays, as
  does an example block in a reply that explains the contract. On a
  turn whose reply ends in a block, OMH's `transform_llm_output` returns a
  string, so it wins over any other plugin's `transform_llm_output` there
  (Hermes takes the first non-empty answer). `state`
  mode sends no instruction and builds the suggestion from OMH's own state.
  The OMH TUI and omher only fill their empty composer with it (Tab or Right);
  Esc or any other key drops it, a new turn or session makes it stale, and
  nothing ever sends it: Enter stays the person's ([OMH TUI Boundary](OMH-TUI-BOUNDARY.md),
  Next-prompt suggestion; omher's rule 96). The contract, `src/plugin_bundle/omh/next_prompt.py`,
  is stdlib-only and pure, pinned by
  `NoNetworkClientInSource.test_next_prompt_suggestion_is_stdlib_only_and_never_submits`
  in `tests/test_handoff_safety_contract_enforcement.py`.
- **`omh_jev_ask`**, a scoped network integration: the plugin tool POSTs
  typed questions to Jev with the user's own key and returns probabilities.
  It runs only when the user's own message for that turn names Jev (a
  per-turn marker `pre_llm_call` records; otherwise it returns
  `consent_not_observed` and opens no socket), and only when a route
  resolves: `TYPESAFE_API_KEY`, with TypeSafe's optional `TYPESAFE_BASE_URL`
  API root for the TypeSafe endpoint, or `OPENROUTER_API_KEY` plus
  `{"openrouter_route": true}` in `<omh_home>/jev/settings.json`, which OMH
  never writes. Stdlib only, HTTPS only, two route identities, no redirects,
  bounded bodies, no retry after a sent request times out. The one plain-HTTP
  case is the same file's `{"local_http_endpoint": true}`, which lets
  `TYPESAFE_BASE_URL` name `localhost` or a loopback, private, or link-local
  IP literal (a self-hosted Jev-compatible server); its `typesafe_model` names
  the model such a non-TypeSafe endpoint serves. It
  persists no key, `state`, question text, or reply; one metadata-only ledger
  row per ask. `src/plugin_bundle/omh/jev_ask_client.py` is one of the scoped
  in-process network clients in `src/`, and only `tools/jev_ask_tool.py` may
  import it. Third-party Jev plugins are never called, and `omh doctor` reads
  no credential value.
- **The OMH TUI's update notice**, a scoped network integration: at
  most once a day per OMH home, on a background thread that never holds the
  start or the screen, the TUI GETs `https://registry.npmjs.org/oh-my-hermes/latest`
  and keeps only its `version`, cached with the time of the ask in
  `<omh_home>/tui/update-check.json`; a newer release than the running one is
  named beside the info line's badge. Stdlib only, HTTPS only, one fixed host,
  redirects off that host refused, a 3 s socket timeout, a bounded reply, and
  nothing about the person sent; every failure is silent and keeps what the
  cache knew. Off with `OMH_TUI_UPDATE_CHECK=0`, `omh theme update-check
  off`, or `omh update-check` stored as `off` (`update_check.mode` in
  `<omh_home>/setup-profile.json`, written by `omh update-check set` or
  confirmed in `omh setup`; a home that never stored a mode keeps it on), and
  nothing is asked without an OMH home. `src/tui/update_notice.py`
  is another in-process network client in `src/`. Only `tui/app.py` and
  `commands/setup.py` may import it; the latter calls `fetch_latest` once in
  an explicit installer-managed `omh update` targeting the latest stable release
  (including a switch from main or a dry run), to pick the release wheel, and
  calls `fetch_main_release` once in an explicit installer-managed `omh update`
  targeting `main` (`preview`) to check the rolling `main-latest.json` manifest
  on GitHub Releases (HTTPS only, redirects confined to GitHub's release asset
  hosts, 64 KB cap, 3 s timeout, zero user identity sent) so an already-current
  `main` install skips staging and an older install fetches the prebuilt rolling
  wheel (falling back to the branch archive on any read error).
  It never moves on a failed stable read. `--set-channel` alone makes no request.
- **`omh local-setup`'s runtime probe**. Default discovery stays on loopback.
  When the person runs `omh local-setup`, it GETs (and for
  Ollama POSTs `/api/show`) the well-known ports of Ollama, llama.cpp, LM Studio
  and vLLM/MLX on `127.0.0.1`, `localhost` or `::1`. Plain HTTP only, any other
  host or scheme refused before connecting, redirects refused, proxies off, a
  short timeout and a 256 KB reply cap; nothing leaves the machine. A failed or
  non-HTTP answer is that engine's `unreachable` row. `--dry-run` (the default)
  writes nothing. Separately, `omh local-setup --check-tailnet-option NAME`
  replaces discovery with one anonymous GET to the named model_map option's
  model list. The active profile must name a Tailscale IP or MagicDNS host
  over HTTP or HTTPS with a root or `/v1` path. No credentials, queries,
  fragments, redirects, proxy, prompt, fallback request or write. The reply
  limit is 256 KB and the socket timeout is at most two seconds. Only a match
  for the configured model is reported. No remote probe runs during delegation.
  `src/commands/local_runtime_probe.py` is another client in
  `NETWORK_CLIENT_BRIDGES`; only `src/commands/local_setup.py` may import it.
- **Show-reel provider scripts**: `src/skills/show_reel_toolkit/scripts/eleven.py`
  and `narrate.py` (ElevenLabs TTS/STT/SFX/music by spawning `curl`, key from
  `ELEVENLABS_API_KEY` only, passed on curl's stdin) ship as inert package data. Only the user
  runs them, with their own credential; without it they exit 2 and send
  nothing. OMH core, install, update, routing and doctor never import or
  execute them; `eleven.py` is in INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`, and
  the companion-nonexecution tests cover both Python scripts.
- **Channel watch collector**: `src/skills/channel_watch_toolkit/scripts/channel_watch.py`
  ships as inert package data (owner-approved scoped integration, 2026-11-15).
  OMH core, install, update, routing and doctor never import or execute it;
  nothing in `src/` imports it, and it is in INVARIANT 2's
  `NETWORK_CLIENT_BRIDGES` with no importer. The person (or their bot, on their
  request) copies it into `<profile>/scripts/channel_watch_<watch>.py`, and a
  Hermes cron job runs it on Hermes' interpreter before the judging step. It is
  stdlib only and read-only: GETs to Slack `auth.test` and
  `conversations.history`, or Discord `/users/@me` and
  `/channels/{id}/messages`, nothing posted, edited or joined. Its Slack-only
  brief mode (the omher briefing, `"mode": "brief"`) also GETs
  `users.conversations`, `conversations.members`, `conversations.replies` and
  `users.info`, and reads its own job's Hermes run records. Hermes strips bot
  tokens from a cron script's environment, so it reads exactly
  `SLACK_BOT_TOKEN` or `DISCORD_BOT_TOKEN` by key name: from the environment
  first, else that key from `$HERMES_HOME/.env`. It never prints or stores it
  (a token with a space or control character is refused without echoing it);
  without one it exits 2 and sends nothing.
  Redirects are refused, replies bounded, and `api_base` overrides are accepted
  only for loopback hosts (tests). Config, cursors, exit codes and the install
  command are in its `README.md`; `tests/test_channel_watch_toolkit.py` runs it
  against a fake API on 127.0.0.1.
- **Regression witness** (`src/skills/verification_gate_toolkit/scripts/witness.py`):
  inert package data, never imported or run by OMH. An operator explicitly runs
  it on trusted revisions. Local Git reads commits and test blobs and manages
  temporary detached worktrees. Only the operator's test command runs through
  a shell with the operator's permissions. The script writes a JSON receipt
  under the Git common directory by default. Process and Git permissions are
  pinned by `PROCESS_SPAWN_ALLOWLIST` and `GIT_ARGV_ALLOWLIST`.
- **PR watch monitor and event guard**: `src/skills/pr_watch_toolkit/scripts/pr_watch.py`
  and `pr_event_guard.py` ship as inert package data under `github-event-ops`'
  `toolkit/` (owner-approved scoped integration, 2026-11-23). OMH core,
  install, update, routing and doctor never import or execute them, and nothing
  in `src/` imports them.
  The person (or their bot, on their request) copies them into
  `<profile>/scripts/`: Hermes runs `pr_watch_<watch>.py` as a cron job's
  `--monitor-script` and `pr_event_guard_<route>.py` as a webhook route's
  `--script`, on Hermes' interpreter. `pr_watch.py` is read-only toward the
  forge: one fixed `gh pr view <pr> --repo <owner>/<name> --json ...` argv per
  tick, no shell, the repository and number validated first, stdin closed, a
  30 s timeout, output capped, the gh CLI's own sign-in and no token read; it
  writes only its PR's own state file. It is in INVARIANT 1's
  `PROCESS_SPAWN_ALLOWLIST`, and its exact argv is in INVARIANT 3's
  `GH_INVOCATION_EXCEPTIONS`. `pr_event_guard.py` opens no connection and starts
  no process: it reads the route payload on stdin as data, prints only fixed
  words and counts, and writes only its own window file. Neither mutates
  anything on the forge. Config, output and exit codes are in their
  `README.md`; `tests/test_pr_watch_toolkit.py` runs both on fixture payloads,
  hostile ones included, and the monitor against a fake `gh`.
  `verify_landed.py` ships beside them the same way and is run by hand after a
  push or PR claim: local read-only git argv (fsmonitor off, no remote named,
  pinned in INVARIANT 3's `GIT_ARGV_ALLOWLIST`) and, with `--pr`, one fixed
  `gh pr view` argv pinned in `GH_INVOCATION_EXCEPTIONS`; it is in INVARIANT 1's
  `PROCESS_SPAWN_ALLOWLIST` and writes nothing (`tests/test_verify_landed.py`).
- **Monitor-recipe scripts**: `src/skills/monitor_watch_toolkit/scripts/api_watch.py`,
  `google_watch.py` and `vault_watch.py` ship as inert package data under
  `automation-blueprint`'s `toolkit/monitors/`, the same class of scoped
  integration as the PR watch scripts (owner-approved 2026-11-23). OMH core,
  install, update, routing and doctor never import or execute them, and nothing
  in `src/` imports them. The person (or their bot, on their request) copies
  one into `<profile>/scripts/` as `<script>_<watch>.py`, and Hermes runs it as
  a cron job's `--monitor-script`, on Hermes' interpreter, created paused. All
  three are stdlib only and write nothing themselves: their only output is
  stdout and stderr, ids and platform timestamps (and note names for Obsidian),
  never a message, title or note body. The google-workspace CLI that
  `google_watch.py` runs rewrites the profile's `google_token.json` when it
  refreshes the sign-in, as it does when the agent uses it.
  `api_watch.py` (Notion, Linear, Jira, Sentry) is a read-only network client:
  `GET /v1/pages/<id>` and the database query on api.notion.com, one GraphQL
  query on api.linear.app, `GET /rest/api/3/search/jql` on
  `<site>.atlassian.net`, `GET /api/0/organizations/<org>/issues/` on sentry.io
  or de.sentry.io, each host fixed in the script. Its credential comes only
  from its environment name (`NOTION_API_KEY`, `LINEAR_API_KEY`, `JIRA_EMAIL`
  with `JIRA_API_TOKEN`, `SENTRY_AUTH_TOKEN`), goes only to that host, and is
  never printed or written; redirects are refused, a read times out after
  15 s and a whole reply after 30 s, and a reply is capped. It is in
  INVARIANT 2's `NETWORK_CLIENT_BRIDGES` with no importer. `google_watch.py` (Gmail, Calendar) opens no connection and
  holds no credential: it runs Hermes' own google-workspace skill CLI, one
  fixed read argv per tick (`google_api.py gmail search` or `calendar list`),
  no shell, stdin closed, a 90 s timeout, and that CLI uses the profile's
  Google sign-in. It is in INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`.
  `vault_watch.py` (Obsidian) lists one vault folder and reads file metadata
  only: no file opened, no connection, no process. A credential or
  configuration failure prints one fixed `error reason=` line and exits 0 (one
  agent wake); a network failure exits 1 (a failed monitor source, never a
  change). Config, output and exit codes are in their `README.md`;
  `tests/test_monitor_watch_toolkit.py` runs them against a loopback API, a
  stand-in skill CLI and a temporary vault, and
  `test_the_monitor_watch_scripts_are_stdlib_only_and_write_nothing` holds the
  import and write surface.
- **PR delivery grant** (owner-approved, 2026-11-23): a per-profile setting,
  off by default, that only the person turns on or off at their own terminal
  (`omh capability-policy pr-delivery on|off`, which refuses to run inside a
  Hermes session). With it on, that profile's bot, in a run nobody can answer,
  may push a new branch under the grant's branch prefix, open a pull request
  from that branch, and push fix commits to and comment on a pull request it
  opened; nothing else. Merging, force-pushing, pushing to the default branch,
  and anything on a pull request the bot did not open stay a person's, grant or
  no grant. `omh` itself runs no forge command and INVARIANT 3 is unchanged:
  the bot (Hermes, or the coding owner it handed to) runs `git` and `gh` with
  the person's own login. The grant is a file under the OMH home naming the
  profile's Hermes home (`src/plugin_bundle/omh/pr_delivery.py`); an
  unreadable, malformed or foreign file reads as off, a delegated child does
  not carry it, and its only writer is the CLI. OMH's `pre_tool_call` hook
  (`src/plugin_bundle/omh/pr_delivery_gate.py`) refuses a command that would
  change the grant in every session, and in a session where
  nobody can answer (a programmatic platform, a cron turn, a single-query
  process, a delegated child) refuses the never-allowed classes whatever the
  grant says, the allowed ones while it is off, a push or PR that does not
  name its destination, and a command it cannot classify. It is a guardrail
  that stops a cooperating agent's mistakes and the common spellings of a
  forbidden action, failing closed on what it cannot parse; it is not a
  sandbox against an agent that deliberately evades it from a shell (by
  unsetting `HERMES_SESSION_ID` to flip the grant, or by writing its own
  client). Hermes' approval policy and the forge's branch protection are the
  controls for that, and the operator page recommends branch protection on
  the default branch.
  "A PR this bot opened" is OMH's record of the URL a grant-allowed `gh pr
  create` printed, never the model's word. The matrix and its residuals are in
  [`docs/PR-DELIVERY-GRANT.md`](PR-DELIVERY-GRANT.md);
  `tests/test_pr_delivery_grant.py` holds it.
- **Persistent Mode**. Only a direct command can hand off work.
  Local `/ulw-loop <goal>` enters the same foreground controller and
  never authorizes a background job. Skill selection, including the
  legacy loop skill in a messenger, grants no automatic continuation.
  In a sender-isolated Discord, Slack or Telegram chat, `pre_gateway_dispatch`
  checks the raw input and issues a short-lived, single-use ticket.
  The authorized slash handler rechecks the source, profile, commands
  and permissions before calling Hermes' own Kanban functions for that
  chat's card. Slack requires an original message timestamp or slash
  trigger ID. Its workspace, user, channel, thread and command arguments
  must match the host event. The same checks cover the Agents and DAG
  shortcuts. In a thread the Slack message timestamp identifies the
  invocation and the thread root identifies the conversation. Shared
  multi-person DMs, ambiguous events and replayed inputs are excluded.
  Only native notifications to the requesting Discord or Telegram DM may
  be subscribed. Slack status stays in the requesting conversation because
  the notification subscription cannot bind a workspace. Existing tagged native goals keep their controls. The
  [terminal](OMH-TUI-BOUNDARY.md) and
  [local desktop](OMHER-BOUNDARY.md) submit through their existing
  Hermes CLI paths. No new daemon, transport, network call or timer.
  The assigned profile's `omh-persistent/` holds locked metadata-only
  checkpoints. Inside a worker, read-only board evidence ties the native
  task, claim and run to that checkpoint. Pre-turn and tool hooks account
  for budgets, pending operations, replacement sessions and live checks.
  After a settled failure, the controller may prepare at most two linked
  successor graphs within the same objective. Only Hermes dispatches
  their nodes. A new graph by itself proves no work ran. In an interactive
  local session, the foreground controller uses the same replan and
  verification logic. Optional natural requests remain foreground-only.
- **Native goal question recovery**. A local operator may explicitly enroll
  one existing native goal's local DM wake subscription with
  `omh goal question-watch enable --confirm`. The profile-local record binds
  the board, task creation and recipient metadata. The existing no-model
  goals job may then reconcile a claimed `needs_input` question once after
  its normal 30-minute grace interval, using the existing delivery ledger
  and Hermes cursor compare-and-swap. Disable removes enrollment. No new
  job, timer, subscription, task adoption, answer or mutation authority.
  Hermes retains native goal scheduling and controls. See the operator
  procedure in [the integration runbook](HERMES_AGENT_INTEGRATION_RUNBOOK.md#recover-a-question-from-one-native-goal).
- **Desktop pane run events**: after an `omh_dag` call that wrote a DAG
  run's stored record (a new define, a node handed out, a settle of any
  outcome, a woken park, a repair, an extend, the first cancel, an export),
  the tool makes one in-process call into Hermes' own plugin API,
  `hermes_cli.plugin_events.broadcast_plugin_event("omh", "dag.changed",
  payload)`. The payload is identifiers only: `session_key` (the run's
  session directory name), `run` and `session_id` as the record stores them;
  never a goal, label, prompt, path or handoff text. Hermes delivers it to the
  Desktop windows connected to the process the tool runs in. The call is
  made only where Hermes' gateway server is already loaded
  (`tui_gateway.server` in `sys.modules`: the Desktop backend and its
  turn-isolation child). Elsewhere (`hermes chat`, cron, a messaging
  gateway) Hermes' API would import that server to deliver, and the import
  redirects stdout, installs exception hooks and starts the server's own
  threads, so OMH does not call it there. OMH opens no connection, starts no
  thread or timer, and never retries or queues it. Hermes writes the frame
  to each window in turn and, off its event loop's thread, waits up to its
  own write timeout for each: with that loop stalled the tool's answer is
  late by that much, and OMH adds no thread to avoid it. A call that raises
  after its write still sends. A call that wrote nothing (`status`, a `ready`
  with nothing to hand out, a reused define, a repeated cancel, a refusal
  before any write) sends nothing. A Hermes without the module is told
  nothing, a raise inside Hermes' call or while its module loads is logged
  by class name at debug, and the tool's answer is the same bytes either
  way. Only
  `src/plugin_bundle/omh/desktop_events.py` imports the API and only
  `tools/dag_tool.py` imports it, pinned by
  `NoNetworkClientInSource.test_desktop_dag_event_import_surface_and_owner`
  in `tests/test_handoff_safety_contract_enforcement.py`;
  `tests/test_desktop_dag_events.py` holds the behaviour. A pause or resume
  from the OMH TUI (`dag_pause`) sends no event.
- **The OMH TUI** (bare `omh`) is a foreground frontend over Hermes' own
  gateway, not an execution surface: it relays only what the person types,
  answers no request on their behalf, and makes no model call; the one switch
  it makes on its own is the session's model, at a turn boundary, when Hermes'
  configured default model moved (owner, 2026-10-25). Its gateway
  child, `src/tui/attach/gateway_attach.py`, runs on Hermes' interpreter under
  INVARIANT 2's `HERMES_INTERPRETER_SCRIPTS` allow list. Inside a herdr pane
  only, gated on the same pane environment (`HERDR_ENV=1`, `HERDR_PANE_ID`)
  as herdr's own Hermes plugin, it runs the person's own `herdr` CLI (an
  absolute `HERDR_BIN_PATH` or `herdr` on PATH) to report its
  idle/working/blocked state on each change and release the pane on exit
  (`src/tui/herdr.py`, in INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`): a local
  socket, no network call. The gateway child does not get the pane's
  `HERDR_PANE_ID`; herdr's CLI and skill still work there, without a
  current-pane default. On `/gateway restart`, typed by the person or offered
  once after an update, and confirmed in the slot, it runs Hermes' own `hermes
  gateway restart --yes --detach` on Hermes' interpreter
  (`src/tui/gateway_restart.py`, in INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`)
  and reattaches to the same session; it signals no process itself. `omh
  update` asks the same on a terminal, defaulting to no, or takes
  `--restart-gateway`, and then runs the person's `hermes` with those
  arguments. When `omh update` moved the generation under a running TUI and
  the person picks Restart between turns, the TUI exits and the `omh` that
  launched it starts the installed generation's `omh --resume <id>`.
  Read [`docs/OMH-TUI-BOUNDARY.md`](OMH-TUI-BOUNDARY.md) before touching
  `src/tui/`.
- **Antigravity agent mode** (`omh --antigravity`, or `/antigravity` in
  the OMH TUI, foreground terminal only): after the person's choice,
  `src/tui/antigravity.py` starts the installed `agy acp --process-per-session`
  over stdio. Google's agent owns the session, model, account, network and tool
  execution. This is not a Hermes provider, fallback or coding dispatch. The
  person may offer OMH's existing MCP bridge for the session. A named login
  adds a disposable storage check and a private `--gemini-dir` on Linux.
  Only a separately confirmed action asks `agy` to sign in or out. On `main`,
  `/usage quota` explicitly requests a bounded `agy usage --json` lookup.
  Switching starts no turn. A confirmed sync visit can attach changes from
  the paired chats to the next ordinary message. A staged Hermes command
  still requires submission in Hermes. See [the terminal boundary](OMH-TUI-BOUNDARY.md#antigravity-agent-mode).
- **Bounded operator watch actions** (`src/tui/watch_actions.py`, in INVARIANT 1's
  `PROCESS_SPAWN_ALLOWLIST`): invokes Hermes' native cron CLI (`hermes -p
  <profile> cron ...`) with explicit `-p <profile>` (including `default`),
  `HERMES_HOME` pinned to the inspected root, `GATEWAY_MARKERS` stripped,
  `shell=False`, `stdin=DEVNULL`, and a 30s timeout for fast verbs (`pause`,
  `resume`, `cancel`, `incidents ack`, `doctor`). Refuses all five worker/cron
  fencing markers, verifies stale preflight checkpoints via
  `cron_proof_payload()`, distinguishes exit-0 no-ops and `doctor` exit-1
  findings, and refuses synchronous `cron run` under a 30s cap or from inside
  the OMH TUI (requiring explicit CLI `foreground=True`).
- **Places Hub (Phase 1)** (`src/tui/places_hub.py`, `src/tui/places_reader.py`,
  `src/tui/places_store.py`, `src/tui/places_initiatives.py`): opens from
  `Ctrl+S` and `/places`, `/inbox`, `/signals`, `/artifacts` while Chat stays
  home and `/bots`, `/watches`, `/kanban`, and `/plan` keep their existing
  contracts. Uses optional gateway RPCs and native gateway/plugin change events
  when on a shared gateway (`places_live`), degrades honestly to bounded
  read-only local projections on standalone stdio (never falling back to local
  SQLite on `permission_denied`), adds zero new background pollers, zero OMH
  LLM calls, zero Hermes-core or lifecycle-hook edits (`kanban_lifecycle.py`,
  `hooks/ecosystem_hooks.py`), and zero new `PROCESS_SPAWN_ALLOWLIST` or
  `NETWORK_CLIENT_BRIDGES` entries. All Hub actions require explicit `y`
  confirmation (`m` live `inbox.read`, `n` new empty chat, `s` composer staging
  without sending, `p` guarded current-board triage promotion reusing
  `src/tui/kanban_actions.py`). Read
  [`docs/OMH-TUI-BOUNDARY.md`](OMH-TUI-BOUNDARY.md#places-hub) before changing
  Places Hub RPCs, projections, or actions.
- **Auto-resume shell hook** (scoped opt-in exception, one of the two places
  OMH writes outside its own and Hermes' homes; the other is `omh mobile pair`,
  under omh-mobile below): `omh auto-resume shell install
  [--shell zsh|bash|powershell]` appends one block between `# >>> omh auto-resume >>>` and `# <<< omh
  auto-resume <<<` to the end of `${ZDOTDIR:-$HOME}/.zshrc`, `~/.bashrc` or
  PowerShell's current-user profile. `src/tui/shell_hook.py` is its only
  writer, and nothing in OMH runs a shell.
  - The write goes through a temporary file and a rename and keeps the file's
    mode; a symlinked rc is written at its target only inside the home. zsh
    and bash blocks are LF even in a CRLF rc, whose own bytes are kept. `omh
    auto-resume shell remove` deletes exactly that block and restores the file
    byte for byte.
  - The block starts no process unless `<omh_home>/tui/resume-pending` exists,
    a pid listed in `<omh_home>/tui/live-pids` (`b:<boot> <pid> ...`; a line
    from an older OMH without the `b:` word holds pids only and is read as
    such) no longer runs, or, on Linux, `/proc/sys/kernel/random/boot_id`
    differs from the recorded boot. It checks these with the shell's own
    builtins (`[[ -e ]]`, `read`, `kill -0`; PowerShell `Test-Path`,
    `Get-Content`, `Get-Process`). It runs only in interactive shells without
    `OMH_AUTO_RESUME_DONE`, `HERMES_SESSION_ID`, `OMH_TUI_SESSION_FILE` or
    `CI`, and runs `omh auto-resume shell-start` once at the first prompt (zsh
    `zle-line-init`, kept out of the history by a one-shot `zshaddhistory`
    hook; bash `PROMPT_COMMAND`; PowerShell console host). `shell-start`
    reopens only a session recorded under this terminal's key.
  - No third-party terminal's files are written; their pane ids are only read.
  - Separately, a bare `omh` reopens the session its terminal (else, outside
    omher, its folder) dropped, once, at once, as `omh --resume <id>` would. It
    is on by default and off with `omh --new`, `OMH_AUTO_RESUME=0` or `omh
    auto-resume set --mode off`, and runs no extra process. It claims only from
    a Hermes home this launch opens, decided read-only before the claim, and
    opens the session in the home it was recorded in. Full statement:
    [`docs/OMH-TUI-BOUNDARY.md`](OMH-TUI-BOUNDARY.md), "Coming back after a
    closed terminal".
- **Delegated speed** (`src/plugin_bundle/omh/delegated_fast.py`, omher rule 131).
  A separate `llm_execution` registration only acts on an identified OMH
  child. Explicit route tiers remain Hermes-owned. It may remove inherited
  speed or request the host-supported option, never select a different model,
  contact a provider or invoke the downstream call twice. Only the original
  speed validation failure on the same profile and route, before any output,
  is eligible for a classification override. A zero Anthropic Fast limit uses
  Hermes recovery only for a Fast attempt without partial output. No SDK client inspection.
- **Local-LLM official plugin middleware and context engine**
  (`src/plugin_bundle/omh/local_middleware.py`,
  `src/plugin_bundle/omh/local_context_engine.py`): uses only Hermes' own
  official `register_middleware` (`llm_request`, `llm_execution`,
  `tool_request`) and `register_context_engine` (`omh_local`) plugin surfaces
  with zero Hermes core patching, zero network calls, and zero LLM calls. In
  default `auto` mode every middleware is a zero-cost no-op on cloud sessions
  and activates only for detected local runtimes/endpoints/models
  (`OMH_LOCAL_MIDDLEWARE=off` disables it); `omh_local` performs deterministic
  KV-cache-safe epoch observation masking and activates only when the operator
  selects `context.engine: omh_local` in Hermes `config.yaml`
  (`OMH_LOCAL_CONTEXT_ENGINE=off` skips registration).
- **omher** (apps/omher/, the Tauri desktop app for macOS, Windows and Linux) is not part of core omh and nothing in src/ imports it. "omher" names the app only; "OMH" and "oh-my-hermes" name the harness. It shows Hermes bots, one main chat each, and the bot's other sessions read-only; it sends only to a bot's main chat and to folder chats its bridge opened itself, reaches only the person's own loopback gateway through a local bridge, and makes no model or API call itself. Its SESSIONS start only allow-listed local agent CLIs, when the person asks. Every widening is a numbered rule in [docs/OMHER-BOUNDARY.md](OMHER-BOUNDARY.md), pinned by `tests/test_omher_boundary.py`; read it before touching the app.
- **omh-mobile** (`apps/omh-mobile/`, the Android phone app) is not part of core omh and nothing in `src/` imports it. It reaches the person's own computer over SSH with its own key and runs two commands there, described in [docs/OMH-MOBILE.md](OMH-MOBILE.md). `omh mobile status` reads local state only: the standard library, `/proc` and `/sys`, the HUD and menu bar status producers, and fixed read-only probes (`sysctl -n kern.boottime`, `sysctl -n hw.memsize`, `vm_stat`, `pmset -g batt`, `tmux list-sessions -F <format>`) with no shell, stdin closed and a two-second timeout each (`src/surfaces/mobile_status.py`, in INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`). `omh mobile session` runs one foreground `tmux new-session -A -s omh-mobile <python> -P -m omh.cli [homes] \; set-option -t omh-mobile status off` on the SSH terminal (the status line off in that session only), or without tmux (always on Windows) that same OMH TUI launch alone, the launch typing `omh` there makes (`src/commands/mobile.py`, in the same allow list). `omh mobile session --hermes` runs one foreground `tmux new-session -A -s hermes-mobile [-e HERMES_HOME=<home>] <hermes> --tui \; set-option -t hermes-mobile status off`, `<hermes>` the absolute path of `hermes` on the login PATH, or without tmux `<hermes> --tui` alone; it opens Hermes Agent's own TUI and patches nothing in Hermes. Neither makes a network call, and neither is reached from a prepared-handoff path. `omh mobile pair --allow-interactive '<public key line>'`, which only the person or the coding agent they asked runs, is the other place OMH writes outside its own and Hermes' homes: it validates one `ssh-ed25519` public key and adds one line tagged `omh-mobile` to `~/.ssh/authorized_keys` (made 0700/0600 when missing, every other line kept byte for byte, written whole to a temporary file and renamed), whose forced command `exec $SHELL -lc '<python> -P -m omh.cli [homes] mobile ssh-command'` with `restrict,pty` lets that key run only `omh mobile ssh-command`; that command runs `status` or `session` when `SSH_ORIGINAL_COMMAND` is exactly one of the app's commands and refuses everything else. This filters only the initial SSH command. The terminal can run commands as the account, so pairing requires explicit consent to interactive account access. `omh mobile unpair` removes only lines tagged `omh-mobile`. Pairing reads host facts through the same fixed read-only probes (`launchctl print-disabled system`, `systemctl is-active ssh.service sshd.service ssh.socket`, `scutil --get LocalHostName`, `ifconfig`, `ip -o -4 addr show`, and `/etc/ssh/ssh_host_*_key.pub`); it opens no connection, runs no sudo, and never edits the SSH server's configuration (`src/surfaces/mobile_pair.py`).

## Short form

The one-line form of the same exceptions, formerly under What This Repo Is in
`CLAUDE.md`:

- `omh coding fanout dispatch` (and its `omh coding run` entry): explicit
  opt-in; spawns local agent CLIs, which make their own network calls. Nothing
  runs without that command.
- `omh_jev_ask`: POSTs typed questions to Jev with the user's own key, only
  when the user named Jev in that turn and a key resolves (TypeSafe, at the
  HTTPS `TYPESAFE_BASE_URL` API root when set, or OpenRouter only
  with the operator setting in `<omh_home>/jev/settings.json`).
  Stdlib, HTTPS only, redirects refused; the same file's
  `local_http_endpoint` opt-in alone allows plain HTTP, and only to a
  loopback, private, or link-local `TYPESAFE_BASE_URL`.
  `src/plugin_bundle/omh/jev_ask_client.py` is an in-process
  network client in `src/`, pinned by INVARIANT 2's
  `NETWORK_CLIENT_BRIDGES`. Third-party Jev plugins are never called.
- The OMH TUI's update notice: GETs npm's latest `oh-my-hermes` version, at
  most once a day per OMH home, on a background thread, and names a newer one
  on the info line. Stdlib, HTTPS only, one fixed host (`registry.npmjs.org`),
  redirects off it refused, only the version string kept, nothing about the
  person sent. Off with `OMH_TUI_UPDATE_CHECK=0`, `omh theme update-check
  off`, or an explicit `omh update-check` `off` (a stored mode, not the
  default). `src/tui/update_notice.py` is another client in
  `NETWORK_CLIENT_BRIDGES`. Only `src/tui/app.py` and `src/commands/setup.py`
  may import it; the latter reads `latest` once in an explicit installer-managed
  `omh update` targeting the latest stable release, or reads the rolling
  `main-latest.json` manifest on GitHub Releases once when targeting `main`
  (`preview`), never to save the preference.
- `omh local-setup` discovers on 127.0.0.1, localhost or ::1 only.
  The explicit `--check-tailnet-option NAME` mode instead reads one
  profile-declared Tailscale model list over HTTP(S). Both refuse redirects
  and proxies and cap replies at 256 KB. `src/commands/local_runtime_probe.py`
  is a client in `NETWORK_CLIENT_BRIDGES`, imported only by
  `src/commands/local_setup.py`.
- Local proofreader (scoped exception, automatic checks opt-in): inline marks in
  main/clarify free-text fields on Alt+P. The first successful Alt+P enables
  checks after 600 ms quiet when it creates the preference in the OMH home.
  The TUI reads and saves the preference in the background and announces the save once.
  A refused or failed Alt+P does not write the config or enable automatic checks. A valid saved preference
  wins over the `OMH_PROOFREAD=1` fallback, with explicit
  Alt+P correction only at the cursor, to a loopback-only local LanguageTool
  server using stdlib `http.client` and `socket`. No proxies or redirects;
  five-second elapsed deadline, 512 KiB reply cap, 20,000-character draft cap.
  Masked fields send nothing; code, commands, image tokens and paste chips are
  excluded. No automatic server installation/startup or silent rewrite/submit.
  Accept/skip is explicit per issue; accepted edits use `Composer.replace`
  with normal undo. Only `tui/app.py` may import `tui/proofread.py`, pinned by
  `NoNetworkClientInSource.test_local_proofreader_import_surface_and_owner`.
- Next-prompt suggestion (scoped exception, owner-approved 2026-12-11, opt-in,
  off by default): saved with `omh theme suggest` (`OMH_SUGGEST` changes the
  OMH TUI in one terminal only). `hermes` mode adds one
  `pre_llm_call` instruction on OMH TUI turns for a fenced `omh-next` block,
  stripped by `transform_llm_output` before the reply is persisted; `state`
  mode spends no token and reads OMH's own state. The TUI and omher (its bridge
  reads the same contract, BOUNDARY rule 96) only fill their empty composer
  (Tab or Right); nothing sends it.
- The `show-reel` toolkit scripts `toolkit/scripts/eleven.py` and `narrate.py`
  (ElevenLabs, by spawning `curl` with the key on stdin): package data the user
  runs with their own `ELEVENLABS_API_KEY`. OMH never imports or runs
  them; without the credential they exit 2. `eleven.py` is in INVARIANT 1's
  `PROCESS_SPAWN_ALLOWLIST`.
- The `github-event-ops` toolkit scripts `toolkit/scripts/pr_watch.py` (a
  Hermes cron monitor script: one read-only `gh pr view` per tick) and
  `pr_event_guard.py` (a Hermes webhook filter: payload on stdin, no network or
  process), plus `verify_landed.py` (a landed-claim read-back the person runs by
  hand: local read-only git and one optional `gh pr view`): package data the
  person's Hermes runs. OMH never imports or runs them. `pr_watch.py` and
  `verify_landed.py` are in INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST` and their
  `gh` argv in INVARIANT 3's `GH_INVOCATION_EXCEPTIONS`.
- The `automation-blueprint` toolkit scripts `toolkit/monitors/scripts/api_watch.py`
  (Notion, Linear, Jira and Sentry reads to each platform's fixed host, the
  credential from one environment name), `google_watch.py` (Hermes'
  google-workspace skill CLI, one read argv per tick) and `vault_watch.py` (an
  Obsidian folder's file metadata): Hermes cron monitor scripts the person's
  Hermes runs, writing nothing themselves (the google-workspace CLI refreshes its
  own `google_token.json`). OMH never imports or runs them. `api_watch.py`
  is in INVARIANT 2's `NETWORK_CLIENT_BRIDGES` and `google_watch.py` in
  INVARIANT 1's `PROCESS_SPAWN_ALLOWLIST`.
- Desktop pane run events: after an `omh_dag` call that wrote a run's record,
  one in-process `broadcast_plugin_event("omh", "dag.changed", ...)` into
  Hermes' own plugin API, identifiers only (`session_key`, `run`,
  `session_id`). Hermes delivers it to its attached Desktop windows; the call
  is made only where Hermes' gateway server is already loaded, and OMH
  opens no connection, and no thread, timer, retry or queue. A Hermes
  without the API is told nothing; the answer is the same bytes either way.
- The OMH TUI's gateway child, `src/tui/attach/gateway_attach.py`: not core.
  It runs only on Hermes' interpreter, spawned by path, imported by nothing in
  `src/`, and reaches the person's own gateway over loopback as Hermes' Ink TUI
  does. INVARIANT 2's `HERMES_INTERPRETER_SCRIPTS` holds it to a closed allow
  list of imports, names and name flows measured from the script. It is not a
  sandbox: an allowed Hermes function called with other arguments, and where
  the grant's url points, are beyond it.
- The auto-resume shell hook: opt-in only (`omh auto-resume shell install` or a
  Yes in `omh setup`, default No). One marked block at the end of the zsh, bash
  or PowerShell rc, written only by `src/tui/shell_hook.py` and removed byte
  for byte by `omh auto-resume shell remove`. It starts no process unless a
  dropped OMH session waits, then runs `omh auto-resume shell-start` once at the
  first prompt. A bare `omh` reopening a dropped session needs no hook.
- omher, the desktop app under `apps/omher/`: not core. ("omher" is the app;
  "OMH"/"oh-my-hermes" is the harness.) Its Python bridge reaches only the
  person's own gateway over loopback, sends only to a bot's main chat and the
  folder chats it opened, and makes no model or API call; nothing in `src/`
  imports it. `docs/OMHER-BOUNDARY.md` states it and
  `tests/test_omher_boundary.py` pins it.
- omh-mobile, the phone app under `apps/omh-mobile/`: not core. Over the
  person's own SSH it runs `omh mobile status` (local reads and fixed
  read-only host probes) and `omh mobile session` (one foreground tmux
  session running the OMH TUI, or with `--hermes` the Hermes Agent TUI);
  `docs/OMH-MOBILE.md` states both.
  `omh mobile pair --allow-interactive` adds the app's key to `~/.ssh/authorized_keys` as one
  tagged line. The initial command filter still allows interactive account
  access through the terminal. `omh mobile unpair` takes
  only tagged lines back out, then reads the process list once (`ps`) and ends
  (`SIGTERM`) only this account's sshd connection processes that run the
  forced command; it names every other SSH connection it leaves open.

## Maintenance procedure files

- `REVIEW.md` defines a blocking finding in this repository. Nothing loads it
  automatically; a reviewer reads it.
- `.github/labels.yml` is the label manifest and the path globs that map a
  changed file to an `area/` label. It is the entire allowlist; never apply or
  create a label outside it.
- `.claude/skills/triage-sweep/`, `.claude/skills/review-sweep/` and
  `.claude/skills/model-onboarding/` only make these reachable as Claude Code
  slash commands. They defer to the files above, which stay the single source
  of truth.
