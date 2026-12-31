# Hermes Agent Integration Runbook

This is an operator reference, not an `omh` command.

Use this runbook when you operate a Hermes-agent wrapper that receives natural
language from Discord, Slack, or another hosted chat surface and renders OMH's
local deterministic contracts as native chat UX.

The chat user should not need to know command names. The wrapper can use OMH
commands internally, but user-facing replies should talk in terms of plans,
clarifications, handoffs, status cards, blockers, and observed evidence.

## Audience

This document is for wrapper and agent operators who need to answer three
questions:

- Which local OMH contract should the Hermes-agent wrapper consume?
- Which owner is responsible for each stage?
- Which status claims are backed by observed evidence, and which are not?

For hosted channels beyond the legacy source set, also follow the
[Cross-Channel Adapter Contract](CROSS_CHANNEL_ADAPTER_CONTRACT.md) for
`source="generic"`, opaque platform identity, capability provenance, native
format labels, and the adapter-owned delivery boundary.

## Upstream Basis

OMH's model of upstream Hermes Agent (`omh hermes readiness`,
`omh hermes retained-context`) is refreshed against a manually checked basis,
not a live network probe. Current basis: Hermes Agent v0.19.0 "Quicksilver"
(released 2026-07-20), checked 2026-07-21. Upstream ships majors on roughly a
2-week cadence, so treat this basis as a snapshot and re-check
`src/workflows/hermes_readiness_catalog.py` `official_basis()` periodically.

Concrete deltas an operator or wrapper should account for at this basis:

- **Smart approvals (LLM-based command review) are now the default** in
  v0.19.0. A wrapper or operator that assumed a plain prompt-per-command
  approval flow should model LLM-reviewed command approval instead;
  `approvals.deny` globs still hard-block regardless of smart-approval state.
- **`delegate_task` background subagents and the Kanban board are
  upstream-native multi-agent primitives.** `delegate_task` calls are
  background-by-default with handles and live `tail -f` transcripts; the
  Kanban board (`kanban.db`, `kanban_*` toolset) is a durable, multi-profile
  work queue with orchestrator auto-decomposition, swarm topology,
  worktree-per-task, and per-task model overrides. OMH should prepare
  handoffs onto these surfaces rather than reimplement a competing work
  queue or subagent scheduler.
- **Desktop Projects and the Kanban board manage git worktrees natively.**
  OMH's own worktree isolation guidance (see
  [Orchestration Patterns](ORCHESTRATION_PATTERNS.md) and
  [Multi-Agent Operations](MULTI_AGENT_OPERATIONS.md)) is prepared guidance
  only; it can collide with worktrees Hermes itself is already managing for
  the same task, so treat "a worktree should exist here" as advisory, not a
  claim that OMH owns worktree lifecycle.
- **`/goal` completion contracts (evidence-based done)** are upstream's own
  analogue of OMH's verification/evidence loops. Prefer aligning OMH
  verification narration with `/goal` semantics rather than inventing a
  parallel completion vocabulary.
- **Session export formats** (Markdown, Quarto, HTML, prompt-only, and
  Hugging-Face-ready trace) are the stable transcript-extraction surface as
  of v0.19.0; prefer them over scraping `~/.hermes/sessions/` directly.

This section is executor-neutral: the same guidance applies whether the
coding executor behind a handoff is Codex, Claude Code, Hermes's own runtime,
or another selected executor.

### Profile suggestions and returning to work

A profile owner can set a single comma-separated scalar in the active
Hermes profile's `config.yaml`. The first three entries can be catalog
names or installed labels. For example, an operator who often serves local
models and manages spend can use this block under the existing plugin entry.

```yaml
plugins:
  entries:
    omh:
      settings:
        skill_suggestions: "inference-serving,spend-gate,mobile-pair"
```

OMH puts relevant preferences first among up to three search results.
A confirmed route keeps its own place ahead of them. A preference can also
admit the highest English match when three distinct catalog terms and the
high score threshold agree. A profile pin carries its reason on the line.
It requires a known installation, respects disabled capabilities and
explicit-only restrictions, and never grants authority to run a tool.
Set the scalar to `"off"` to suppress search suggestions while retaining
route decisions. Removing the setting restores normal ranking. An explicit
request to skip skills suppresses the candidate line for that turn. The
setting uses block-form YAML, with a 1 MiB file read limit.

In a fresh attended local chat, say “continue where we left off” or
“여기서 이어서”. With awareness enabled, the hook can present up to three
choices from the same Hermes profile, including an unanswered plan
acceptance, a deferred item, or a saved persistent objective. When the host
records a repository, branch and working directory, matching all three
wins, followed by repository and branch, repository alone, then other work.
The reader compares absolute paths, never a repository's display name.
Missing workspace metadata leaves recency as the tie breaker.

This is a read-only choice. Keep the original controller responsible for an
active, waiting, stopped or paused goal. Verify the selected worktree and
rerun checks against the current revision and environment before acting.
Checkpoint passes are historical declarations. No transcript, objective
body, plan text or prior notification is injected. Plans need a matching
profile stamp for live suggestions. Older unstamped plans remain available
to the local diagnostic reader. The plan window is 24 hours, the checkpoint
and goal window is 30 days, and at most 500 other eligible sessions are
considered. A delegated turn, an existing plan reminder or an active workflow
does not receive a cross-session prompt. The hook does not resume messaging
channel work or transmit an approval.

### Selected-executor loop driver (agent/operator reference)

Hermes narrates cycle start, problem definition, solution approach, progress,
verification/review, and next action. The selected capable coding executor owns
its resumable goal. OMH alone evaluates checkpoint criteria and observed runtime
evidence: an executor's closed goal cannot complete a checkpoint, and an active,
missing, closed, or different-objective snapshot cannot veto a passing one.

Agents select a driver with `omh loop start --executor codex --work-kind coding
--capability-json capability.json --executor-session-ref executor_fixture_1`
(alongside the required goal summary, reframe, and criteria). Other explicitly
selected executors use the same contract; Codex is not an implicit default.
The capability file must be a validated `executor_capability_snapshot/v3` with
`resumable_goal.status=host_observed`, safe evidence reference, observed time,
and scope containing exactly `executor`, `environment`, and `session_ref`.
The executor and session must match the selection. Legacy v1/v2 capability
snapshots remain readable but project resumable goals as unknown. Prepared,
unknown, unavailable, owner/session mismatch, Hermes-owned, and non-coding
selections declare a native fallback rather than inventing goal controls.

New `loop_cycle/v2` records contain `loop_driver/v1`: driver kind, owner,
capability digest, opaque session, objective SHA-256, preparation/observation
state, timestamp, and bounded advisory snapshot. `goal-driver-handoff` emits
one external `goal_intent` with objective, continuation, and evidence references;
it emits no competing `goal_command`. The selected adapter interprets its own
goal API. Preparation launches nothing and grants no permission.

External `goal-driver-observe` input uses the separate closed
`loop_executor_goal_observation/v1` schema: `loop_id`, `driver_id`, `owner`,
`session_ref`, `objective_sha256`, positive monotonic `sequence`, opaque
`observation_id`, nonfuture `observed_at`, `status`, and 1-8 safe `evidence_refs`.
Statuses are `active`, `paused`, `budget_limited`, and `closed`; missing is an
absence, not a fabricated observation. Replay is idempotent; conflicting IDs,
old sequences/times, foreign identity, and extra fields fail without writes.
History is capped at 128 observations per binding and eight driver transfers;
reaching either bound refuses new entries rather than silently evicting evidence.
Status reports timestamp/age without inferring closure from elapsed time.

| Advisory state | Warning | Driver recovery action |
| --- | --- | --- |
| Missing | `driver_missing` | `observe_or_resume_selected_executor` |
| Active | none | `observe_progress` |
| Paused | `driver_paused` | `resume_after_confirmation` |
| Budget limited | `driver_budget_limited` | `review_budget` |
| Closed, checkpoint incomplete | `driver_closed_early` | `resume_for_missing_evidence` |
| Different objective | `driver_objective_mismatch` | `reconcile_objective` |

Objective mismatch has priority, followed by budget, pause, closed, missing,
and active. Applicable warnings are retained in that order. `status_card.driver`
is the wrapper's same projection; driver recovery is separate from checkpoint
`next_action`. Native observations never enter the external observation stream.

Existing `loop_cycle/v1` artifacts project as `legacy_native_driver`, without
on-read writes. `omh loop migrate-driver --loop ID` previews; adding `--apply`
performs an idempotent local migration preserving `driver_migration.source_revision`
and the entire native observation/phase history. `omh loop driver-bind --loop ID
--input binding.json` accepts exactly `selection` (executor, work_kind,
capability_snapshot, session_ref) and `previous_driver` (driver_id, status
`stopped|absent`, observed_at, evidence_refs). The previous identity must match
and its stop/absence must be observed before a transfer; otherwise the command
fails with `driver_transfer_requires_reconciliation`. Starting again with an
existing loop ID is refused, not an alternate transfer path. Both mutations
accept `--expected-revision`; no executor process is stopped or started by OMH.

### Persistent Mode in external Hermes clients

The former `ulw-loop` skill supplies the planning and review procedure
inside Persistent. Selecting a skill does not enroll a chat in
background execution. The `/ulw-loop <goal>` foreground shortcut belongs
to the OMH terminal and local OMHER. Hermes keeps its native `/loop`
timer. Request a background worker explicitly in Discord, Slack or Telegram.

Load the current OMH plugin both in the gateway and in the assigned
worker profile. Enable Hermes Kanban dispatch. Send the bot a direct
message such as `/persistent start Check the overnight build and report
any failures`. Include the context and any durable output destination.
Wait for confirmation that the objective is queued or running before closing the app.
`/persistent background <objective>` works the same way here.

In a Slack DM, send `/hermes persistent start Check the overnight build`
with the Hermes plugin command enabled. Use `/hermes agents review the API`
or `/hermes dag implement the export and verify it` for foreground work.
Native slash forms also work when registered and delivered by Hermes.
An original Slack message must carry its own timestamp. A native slash
payload must carry a trigger ID. The workspace, sender, channel, thread
and arguments must agree with the event Hermes received. In a Slack thread,
mention the bot followed by the command in a message. The thread root
selects the conversation. A shared group DM cannot start a worker.

The person must have access to `/persistent`, `/kanban` and `/goal`.
The chat must be isolated to that sender. A DM is the simplest option.
For groups, Hermes must have `group_sessions_per_user` enabled.
When Hermes supplies a thread ID, also enable `thread_sessions_per_user`
in groups. This includes a Slack channel message whose timestamp starts
a thread. Leave a shared thread unchanged if people rely on its shared
context and use a DM instead. Use a single line of up to
3,900 objective characters. A forwarded or edited message, a quoted reply,
an attachment, another bot or natural phrasing cannot start a worker.
Discord and Telegram require a direct message or command outside a reply.
A muted room blocks new starts and resumes while controls to pause and
stop stay available. A
busy chat or a host missing the necessary command hooks can return help
without running the command. Retry while idle after checking status.

Use the same chat to control the task. In Slack DMs use `/hermes persistent` with the same arguments.

| Command | Effect |
| --- | --- |
| `/persistent status` | Show the objective state, confirmed plan progress, changed strategy and available actions. |
| `/persistent pause` | Hold the objective and block the native card. An already running operation can still finish. |
| `/persistent resume` | Recheck consent, remaining budget and pending work before releasing the card. |
| `/persistent stop` | Close the objective and archive its card. A stopped task cannot be resumed. |

An identical start in that chat reuses the original task. A different
objective must wait until the current one finishes or is stopped.

**A number to reach or to keep** has its place in the main chat, not here: see
[A main chat that stays free](INSTALLATION.md#a-main-chat-that-stays-free).
`/persistent outcome` and its `approve`, `reject` and `unwatch` existed only in
7.0.0 and are gone. A schedule they left in a home ends itself: its next run
archives an attempt that is still open and tells its chat once that the number is no
longer watched, and the run after that removes the schedule. One that had ended before
goes without a message.
With `main_session: free` that message waits for its turn like other news. The
records in the profile's `runtime/persistent/outcomes` stay and do nothing.

Hermes can deliver native notifications to Discord or Telegram DMs when
automatic subscriptions are enabled. Check status directly in groups
and Slack. The notification record lacks a Slack workspace binding. A notification
does not start another model turn.

**Earlier versions.** An existing tagged `[OMH Persistent]` Hermes goal
retains its native controls in that conversation. If the chat is busy,
check `/goal status` before using `/goal pause` or `/goal clear`. Use
`/stop` to interrupt the current turn. Ordinary goals remain separate.

**Recovery.** The background worker and the
[local background command](CODING-OBSERVABILITY.md#persistent-mode-for-a-long-task)
share one checkpoint format and safety policy. Hermes owns the claim,
the dispatcher and the retry. The plugin validates the task and claim
before allowing work and checks the recorded DAGs before completion.
Restarting the gateway does not reset the turn budget. If the worker
cannot establish whether an earlier write arrived, inspect the card
and workspace before deciding what to do. To prevent new work, set
`plugins.entries.omh.settings.persistent_mode` to `off`.

### Recover a question from one native goal

An operator can enroll one existing local native goal subscription for
question recovery in a Hermes profile. Set `main_session: free` in
`plugins.entries.omh.settings`. To create the no-model goals job on a fresh
profile, also set `open_goals_cron: on` there. Open a personal chat and
check that the local `omh-goals` schedule is active. Resume a paused job
before enrollment. A leftover script alone cannot recover questions.
Use Hermes to create the native goal and its local wake subscription.
Read the task and chat IDs from that subscription. Then run locally

```sh
omh --hermes-home ~/.hermes goal question-watch enable --board default --task TASK_ID --chat CHAT_ID --confirm
omh --hermes-home ~/.hermes goal question-watch status --json
omh --hermes-home ~/.hermes goal question-watch disable
```

For a named profile, select its directory with `--hermes-home` and supply its
name with `--profile NAME` after `question-watch enable`. Include `--thread`
when the existing subscription has one. Enrollment requires exactly one
local DM wake subscription and binds its recipient, delivery settings,
profile, board path and task creation time. Disable before changing the
watched task or subscription. The metadata file lives under that profile's
`runtime/native_question_watch.json` and contains no prompt or task body.

On a normal goals-job tick, a claimed `needs_input` question first starts
a grace period. After 30 minutes it can be queued once more if the local
chat has neither received nor answered it. In-flight, muted, replaced,
already delivered and answered events are left alone. Disable prevents
later retries and preserves the original subscription. Re-enabling does
not renew a spent retry for the same event. Each new question has its own
retry allowance. A paused or removed Hermes job remains paused or removed.

Hermes keeps the native task, scheduling, worker authority and acceptance
controls. The watch does not adopt the task into OMH, restart it, decide an
answer or perform technical remediation. This command is an operator
control and grants only notification reconciliation on the existing job.
An event watermark prevents a lost delivery ledger from rearming an observed
question. After deleting both records, verify the chat's receipt before reenrolling.

### Native `/goal` fallback (goal driver handoff)

Audience: agents, wrappers, and operators — not chat users. This subsection
discharges the directive above: instead of inventing a parallel completion
vocabulary, `omh loop goal-driver-handoff --loop <id>` prepares a
`loop_goal_driver_handoff/v1` artifact whose `goal_command` is an upstream
`/goal` line with an inline contract (`verify:` / `constraints:` /
`boundaries:` / `stop when:`) built from the loop cycle and its linked goal
ledger. OMH prepares the text; a human or wrapper pastes it into an
interactive Hermes surface. OMH never sets the goal, never registers a gate,
and never reads the judge's verdict. Observed on Hermes Agent v0.20.4
(build 2026.8.18); not re-checked since.

After the host or wrapper observes Hermes accepting that exact prepared
command and ending at least two contiguous turns in the same session, it may
submit metadata-only references with
`omh loop goal-driver-observe --loop <id> --observation-json <path|->`.
The `goal_command_sha256` must match the current handoff, every turn must name
the legal phase gate it satisfied, and activation, turn-end, and gate evidence
references must be non-empty. OMH stores a
`loop_goal_driver_observation/v1` receipt and one
`loop_phase_transition/v1` record per accepted turn in the existing guarded
`loop_cycle/v2` (or an unmigrated legacy v1); it does not store prompts, transcripts, reasoning, or log
bodies. The first receipt starts at turn 1 and must carry at least two turns;
later receipts may carry one or more turns but must start at the next index for
the same original session and command digest. JSON input is capped at 65,536
bytes; file input must be one stable regular file rather than a symlink or
special file. A prepared handoff, an isolated first turn, a skipped or repeated
index, or a mismatched session remains non-observed and cannot advance the loop
phase. Prepared queue items are also bound to the phase occurrence and
permission envelope that created them, so old work is marked `superseded`
rather than becoming current when a phase name repeats. The linked goal ledger
still owns completion.

Gate commands are operator-supplied inputs, never synthesized: pass each one
via `--gate-command`, and the artifact echoes it as a `/goal gate add` line
labelled `inner`. The single-line rule is a safety constraint, not
formatting: upstream `add_gate` validates only non-emptiness and `run_gate`
executes the stored string with `shell=True`, so a newline inside a gate
command is a shell command separator — one "gate" becomes several commands
with only the last exit code observed. OMH therefore refuses newline-bearing,
blank, over-240-character, or more-than-8 gate commands, and never prints a
multi-line gate block. When no commands are supplied the artifact names a
`gate_gap` listing the five uncovered inner-tier check categories instead of
guessing commands.

Caveats the artifact carries (the first two are the ones operators are most
often bitten by):

- **Gates are discarded on every `/goal` set.** Setting a new `/goal`
  replaces the goal state with a fresh one whose gate list is empty — re-run
  every `gate_commands[*].command_line` after each `/goal` set, or the judge
  becomes the only check left.
- **Every registered gate runs at every turn boundary.** There is no
  cadence, tier, or sampling knob upstream, so register cheap inner-tier
  checks only.
- The `/goal` loop runs on interactive surfaces only; a headless one-shot
  CLI turn does not loop.
- A new `/goal` sent mid-run is rejected by the upstream busy dispatch
  policy; set the goal between runs.
- A judge error fails open and the loop continues; a missing verdict is not
  a gate.
- `/goal draft <text>` is the operator alternative when a human wants the
  auxiliary model to draft the contract instead.

Wait-state split: blocked-phase, permission-gated, and context/budget
exhausted cycles refuse to render — no number of `/goal` turns can clear
them. An external-observation wait renders with a `wait_state` caveat,
because a standing goal with a `stop when:` clause is exactly what keeps
that wait from being narrated as progress. Completion authority never moves:
a judge `done` verdict, a turn-ceiling pause, or a gate-retry pause is
narration; completion still requires the linked OMH goal ledger completion
gate with observed evidence. Gate defaults registered from chat are fixed
upstream at 3 retries and a 300-second timeout.

## Product Boundary

| Owner | Owns | Does not own |
| --- | --- | --- |
| Hermes Agent | Chat continuity, clarification, research, planning, status narration, and user-visible actions. | Hidden coding execution, or CI/merge proof. |
| OMH | Deterministic local routing, playbook, planning, handoff, session, status, and fixture contracts. | Hermes core patches, hidden LLM calls, or executor launch. |
| Selected coding executor | Main implementation work, verification output, review fixes, and execution evidence after dispatch or prompt handoff. | Chat UX or OMH contract generation. |
| Runtime artifacts | Metadata-only observed evidence for dispatch, result, verification, review, CI, merge readiness, and merge. | Raw chat secrets or unobserved assumptions. |

## Contract Surfaces

The wrapper normally starts with `chat_interaction/v1` from `omh chat interact`.

```sh
omh chat interact --source discord --event-json event.json
```

The returned envelope is safe for a wrapper to render without parsing prose:

- `thread_key`: stable wrapper thread identity.
- `mode`: `clarify`, `plan`, `delegate`, `route`, or `status`.
- `next_action`: the next operator or wrapper action.
- `chat_response`: renderable response text, action ids, state, and claim
  boundary.
- `overclaim_guard`: invariant status rules the wrapper should preserve.
- `target_notice`: optional concise notice when the observed Hermes target
  topology changed from one target to many or many to one.
- `target_topology`: optional `omh_target_topology/v1` summary with
  `active_agent_count`, `current_target_id`, and `requires_skill_scope_awareness`.
- `memory_consolidation_notice`: optional `omh_memory_consolidation_notice/v1`
  carried while a memory-consolidation brief is pending, with `reasons`,
  `trigger`, `raised_at`, and `next_action: ask_hermes_to_consolidate_memory`.
  The matching localized sentence is already appended to `chat_response.body`;
  the notice is prepared context, never consolidation evidence, and it retires
  once the underlying conditions clear.
- `plan`, `delegation`, or `status`: optional machine-readable payload for the
  selected mode.

Use `chat_response/v1` for the visible reply. Use `status_card/v1` when a linked
runtime run exists and the wrapper needs a compact progress card.

## Operator Flow

1. Receive the platform event and store only the metadata needed by the wrapper.
2. Ask OMH for a platform-neutral interaction envelope.
3. Render `chat_response.headline`, `chat_response.body`,
   `chat_response.actions`, and `chat_response.claim_boundary` on rich or web
   surfaces that can handle the original Markdown body. The headline already
   includes the visible OMH usage marker, such as `[omh] research`; use
   `chat_response.plain_headline` only when a compact surface needs the
   unprefixed text.
4. Apply `chat_response.messenger_rendering` according to the target surface's
   `render_profile`. Discord, Slack, and Telegram default to
   `limited_markdown`; Hermes TUI, web, and generic rich Markdown surfaces
   default to `rich_markdown`. Render
   `chat_response.messenger_rendering.body_text` for the selected profile;
   when `chunked_body_texts` carries more than one element, post those chunks
   in order as separate messages instead of splitting `body_text` yourself —
   each chunk already fits the resolved platform's
   `chunking.max_recommended_chars` and no chunk carries an unbalanced code
   fence. `chunked_body_texts` exists on chat and session renderings only;
   the route-hint rendering (`messenger_route_hint_rendering/v1`)
   deliberately omits it because hint bodies are single-screen. On
   `limited_markdown` surfaces `body_text` already has fence
   language tags stripped, a resolved `slack` source arrives converted to
   mrkdwn outside fences, and the `telegram` platform hint says to post plain
   text without `parse_mode`. The dialect lands in the text fields only:
   `body_blocks` stay canonical, dialect-neutral Markdown, and
   `transforms_applied` describes `body_text`/`chunked_body_texts`, not the
   blocks — an adapter that renders from `body_blocks` applies its own
   dialect. Use
   `fallback_body_text` when relaying a rich response into a narrower chat
   surface, or pass `--render-profile limited_markdown` when calling
  `omh chat interact`. Render the prefix once per response, not on every
   paragraph; repeat it only when the adapter posts a long response as separate
   message chunks.
5. After every body chunk, post each element of
   `chat_response.messenger_rendering.follow_up_texts` in order, as its own
   message. These are not more of the body: `chunked_body_texts` is one body
   cut to fit, while a follow-up is a separate thing to say, already sized for
   one message on the resolved platform. The list is empty on every response
   that has nothing to add, so an adapter can post it unconditionally. Today
   the only producer is the message gate's `HERMES PROMPTING` block — the
   composed order behind a coding handoff, head-bounded and fenced — and an
   adapter that ignores this key silently drops it.
6. When `chat_response.message_gate` is present, its provenance header is
   already rendered into `body_text` for the resolved profile, so an adapter
   posting `body_text` needs no extra work. Read the payload directly only to
   build a richer surface: `fields` carries the disclosed skill, model,
   evidence status, and prompt or objective reference; `field_order` is the
   order to print them; `warnings` names any disclosure the gate could not
   make (`message_gate_missing_model_label`,
   `message_gate_unresolved_model_route`, `message_gate_missing_status`,
   `message_gate_missing_prompt_reference`). A warning is advisory: OMH
   renders the response either way, and the code exists so a degraded
   disclosure is visible rather than silent.
7. If `target_notice.action` is `ask_to_apply_target_change`, render a short
   setup-change comment and an apply action. Until accepted or auto-applied,
   keep the workflow scoped to the current thread target. The
   `apply_target_change` action payload carries
   `target_observation.source_metadata`; pass that sanitized metadata back to
   the wrapper backend with target-change apply enabled to persist the same
   target update.
8. If the response is a plan, wait for the user to accept or revise the plan
   before preparing a handoff.
9. If a coding handoff is prepared, check `executor_readiness/v1` before every
   dispatch for the selected profile by running
   `omh coding executor-readiness --executor <profile>`. The probe reuses the
   stored observation while it is still fresh and still bound to the same
   profile, tool, permission profile, and workspace; that recheck is cheap and
   local, so a wrapper does not need a cache of its own. If readiness is
   `missing` or `blocked`, ask the user to choose another coding agent,
   configure PATH, continue in Hermes, or keep a prompt/runtime handoff. If
   readiness is `stale`, the payload carries `pre_handoff_readiness/v1` naming
   the gap and `pre_handoff_repair_card/v1` with the commands that close it;
   render the card and do not dispatch. Rerunning with `--force` is the only
   thing that replaces a stale observation, and the card never claims a repair
   ran.
10. If the selected profile is Hermes, render `hermes_coding_harness/v1` from
   the prepared runtime handoff or wrapper-session status. It is a read-only
   projection, so answer status questions with the current stage, lane owner,
   next action, and missing evidence. Do not say Hermes created a PR, passed
   review, passed CI, or reached merge readiness unless the matching
   `runtime_observation/v1` event exists.
11. Dispatch the `coding_executor_handoff/v1`
   payload to the external executor outside OMH. For Codex targets, use
   `codex_skill` and `codex_invocation.dispatch_text_template`; this is the
   `$skill {message}` surface Codex actually receives.
12. Record only evidence the wrapper actually observed: dispatch, executor
   result, verification, review, CI, merge readiness, and merge.
13. Re-render status from OMH after each observed transition.

## State Transition Reference

| Scenario | From | To | Wrapper action | Evidence boundary |
| --- | --- | --- | --- | --- |
| Clarification needed | `message_received` | `clarifying` | Ask one blocking question. | No plan or execution is approved. |
| Plan presented | `message_received` | `planning` | Show accept/revise actions. | A draft plan is not execution evidence. |
| Target topology changed | `single_agent_target` or `multi_agent_targets` | pending target update | Show `apply_target_change` or auto-apply only when the wrapper is configured to do so. | Setup topology is not proof another Hermes agent observed the workflow. |
| Handoff prepared | `plan_accepted` | `handoff_prepared` | Show send-to-executor action. | Prepared handoff is not execution evidence. |
| Hermes harness prepared | `runtime_handoff_prepared` | `hermes_coding_harness/v1` | Show current stage, lane owner, next action, and missing evidence. | Harness projection is not worker start, verification, review, CI, PR, or merge evidence. |
| Dispatched, waiting | `handoff_prepared` | `dispatched` | Wait for executor evidence. | Dispatch is not completion evidence. |
| Review pending | `executor_completed` | `awaiting_review` | Show review-pending status. | Execution is observed; review is not. |
| CI pending | `review_passed` | `awaiting_ci` | Show CI-pending status. | Review is not CI evidence. |
| CI failed | `ci_started` | `blocked` | Surface the failing checks. | Failed CI is not merge-ready. |
| Merge ready | `ci_passed` | `merge_ready` | Show merge-ready status. | Ready to merge is not the same as merged. |
| Merged | `merge_ready` | `merged` | Show merged status. | Merged requires observed merge evidence. |

The golden fixture at `examples/wrapper-golden/hermes-agent-integration.json`
maps these transitions back to the status ladder scenarios in
`examples/wrapper-golden/status-ladder.json`.

## Evidence Rules

- A route decision is not execution evidence.
- A draft plan is not execution evidence.
- A prepared handoff is not executor/runtime dispatch, worker start, or worktree creation.
- Executor dispatch is not executor completion.
- Executor completion is not review evidence.
- Review evidence is not CI evidence.
- CI passing is not merge evidence.
- Merge readiness is not merge evidence.
- Missing or contradictory evidence should produce a blocker/status update, not
  a completion claim.

## Recovery And Troubleshooting

Use wrapper sessions when the platform process can restart between user actions:

```sh
omh chat session start --source discord --source-event-id "$MESSAGE_ID" --channel-ref "$CHANNEL_ID" "risky refactor"
omh chat session accept-plan "$SESSION_ID"
omh chat session prepare-handoff "$SESSION_ID" "risky refactor"
omh chat session status "$SESSION_ID"
```

Before a handoff is prepared, the status card should explain the plan or
executor-choice state without showing executor start/result buttons. After a
handoff is prepared, render the returned `chat_response.actions` as
Hermes-native actions. A normal user should see actions such as Start Codex
session, Start Claude Code session, Attach coding session, Refresh status,
Record completed, Record blocked, or Ask Hermes to verify. The wrapper process
maps those actions back to backend calls; the user does not need to know the
command names.

Start-session buttons include `executor_launch/v1` under
`executor_actions[].payload.launch`. The payload names the configured executor
profile so Hermes can start the right path: Codex if setup/session selected
Codex, Claude Code if it selected Claude Code, Hermes/runtime paths when those
profiles are selected. For compatibility, `executor_launch/v1` keeps
`ui_only`, `not_backend_execution`, and `execution_policy` conservative; wrappers
should read `terminal_launch_available` and `session_start_capability` before
showing a terminal start command. Codex command templates use `codex` and
optional `codex --cd`; Claude Code command templates use `claude` and optional
`claude --add-dir`. Prompt placeholders use `{executor_prompt_shell_quoted}`,
and workspace command templates use `{workspace_path_shell_quoted}` for
shell-safe paths. OMH itself still does not execute the coding agent; Hermes or
the wrapper starts or attaches the terminal/app session, then calls
`open-executor --observed` only after that coding session exists.

For a Hermes-owned coding handoff, the wrapper does not need to invent a custom
status model. Read `hermes_coding_harness/v1` and render the prepared graph:

- current workflow stage: intake, scope, plan, workspace, build, verify,
  review, docs sync, PR preparation, or handover
- lane state: builder, verifier, reviewer, docs, and PR
- nested `verification_matrix`, `docs_sync`, and `pr_preparation` sections
- missing `runtime_observation/v1` events before any stronger claim is allowed

This lets Hermes answer “what are you doing now?” with a concrete stage report,
while preserving the rule that prepared PR packages are not GitHub PR creation.

For a Codex handoff, the wrapper can record an observed open and later result:

```sh
omh chat codex-progress --jsonl "$CODEX_JSONL" --evidence-ref codex-jsonl
omh chat session open-executor "$SESSION_ID" --observed \
  --external-session-ref "$CODEX_THREAD" \
  --codex-session-ref "$CODEX_SESSION" \
  --codex-thread-ref "$CODEX_THREAD" \
  --codex-log-jsonl "$CODEX_JSONL" \
  --codex-log-ref codex-jsonl
omh chat session record-executor "$SESSION_ID" --result completed \
  --evidence-ref codex-summary \
  --codex-log-jsonl "$CODEX_JSONL" \
  --codex-log-ref codex-final-jsonl
omh chat session request-verification "$SESSION_ID"
omh chat session status "$SESSION_ID"
```

For live Codex progress while the process is still running, bind the runtime run
or wrapper session once, then call the stateful observer every time the wrapper
has a new JSONL/process-output snapshot:

```sh
omh runtime progress bind --run "$RUN_ID" \
  --executor-profile codex \
  --process-session-id "$CODEX_PROCESS_SESSION" \
  --codex-session-ref "$CODEX_SESSION" \
  --evidence-ref codex-jsonl

omh runtime progress observe --run "$RUN_ID" \
  --codex-log-jsonl "$CODEX_JSONL" \
  --process-status running \
  --evidence-ref codex-jsonl

omh runtime progress status
```

`runtime progress observe` returns `reported=true`, `reporting_action=send_report`,
and `chat_report` only when a meaningful transition is observed, such as
`executor_dispatched`, `repo_exploration`, `diff_started`, `tests_started`,
`tests_failed`, `tests_passed`, `executor_completed`, `executor_failed`, or
`executor_blocked`. Repeating the same snapshot returns `reported=false`,
`reporting_action=suppress`, and a `suppressed_reason` such as
`duplicate_transition` or `repeat_interval`; wrappers should not send a chat
message for those no-op results. The persisted binding stores compact state,
safe counters, and artifact hashes so repeated observe calls do not spam the
thread. It does not store raw logs or hidden reasoning. The older
`runtime progress-bind`, `runtime progress-observe`, and `runtime progress-status`
forms remain compatibility aliases.

`omh chat codex-progress` is an adapter helper for the raw-output gap: hosted
wrappers can pipe Codex JSONL or process output into it and render the compact
`chat_summary` instead of dumping event streams into chat. The output is an
observable event summary, not think-log access; it must not expose hidden
reasoning, raw JSON events, or unobserved review/CI/merge claims. If an
explicit JSONL path cannot be read, the adapter must surface that as missing
evidence instead of treating it as an empty observed log.

Large output belongs in the wrapper or operator artifact store, not in Hermes
chat context. `codex_progress_summary/v1` includes
`raw_output_artifact` (`omh_context_artifact_ref/v1`), `context_budget`, capped
evidence refs, and a bounded human-readable summary so wrappers can reference
the raw log without copying it into the prompt. The artifact reference is
prepared context only; it is not execution, review, CI, merge-readiness, or
merge evidence.

Long executor, goal, research, and workflow runs should report meaningful
events instead of relying on 3-5 minute polling. Use `omh_progress_event/v1` for
state changes such as failure discovered, root cause identified, fix strategy
selected, files or area chosen, targeted tests pass/fail, full tests
start/pass/fail, commit created, PR created/updated, or blocker encountered.
Each event should be one or two human-readable sentences with optional file
refs, compact artifact refs, severity/status, and the standard claim boundary.
Raw logs, JSONL, command output, and transcripts stay in artifacts referenced by
the event; the event itself is progress context, not execution/review/CI/merge
evidence.

### Binding A Wait To A Completion Signal

Reporting events instead of polling only works if the wait itself is bound to
something. `omh_execution_wait_strategy/v1` is that binding, chosen before the
work starts and recorded as metadata: the observed handle, the condition, the
selected mechanism, the hard deadline, the cancellation path, and the fallback.
`coding_progress_reporting_policy/v1` carries the same selection in its
`wait_strategy` block, and its `enforcement.wait_binding` block states the
dispatch precondition, so a wrapper reads the contract rather than restating it.

Pick the row that matches the work, then the leftmost mechanism the host
actually exposes. Mechanism names are capability-shaped on purpose: no row names
a tool, because a tool named here would be unfollowable on a harness that lacks
it.

| Work | Preferred mechanism | If that capability is absent | Last resort |
| --- | --- | --- | --- |
| Command expected to finish inside one tool call | `foreground_bounded_call`, timeout sized to the expected duration | `background_completion_notification` | `bounded_background_watcher`, then `adaptive_backoff_fallback` |
| Longer terminal command | `background_completion_notification`, no process-status polling | `bounded_background_watcher` with a hard deadline | `adaptive_backoff_fallback` outside model turns |
| Hermes-native delegated lane | `delegated_result_delivery`; the parent continues independent work or ends the turn | `background_completion_notification` | `bounded_background_watcher`, then `adaptive_backoff_fallback` |
| CI, PR, deploy, file, port, log line, external executor session | `host_monitor_subscription` | one `bounded_background_watcher` with a hard deadline | `adaptive_backoff_fallback` outside model turns |

Each mechanism fixes the `observation_mode` recorded into executor-progress
metadata: `single_foreground_return`, `event_triggered_completion`,
`delivered_result`, `subscribed_condition`, `bounded_watcher`, and
`adaptive_backoff` respectively. Degrading down a row is allowed and is
recorded: the payload names the missing capability in
`selection.missing_capabilities` rather than presenting the fallback as the
choice that was wanted.

Every armed wait ends in exactly one terminal state — `completed`, `failed`,
`cancelled`, `timed_out`, or `lost_handle` — each carrying a bounded summary,
capped evidence refs, and a recovery action. The completion is consumed once; a
duplicate notification is recorded as ignored instead of reopening a closed
wait. A lost notification therefore times out rather than waiting forever, and
`lost_handle` stays separate from `failed` because its recovery is to re-observe
the handle, not to re-run the work.

Diagnosis is still allowed and is not the wait mechanism. One decision-changing
midpoint peek is permitted per wait, and a user-requested "check status now" is
always available and never charged against that budget. A second
agent-initiated status read before the completion event is
`polling_loop_detected` — the defect this contract exists to prevent, not a
style note.

Selecting or arming a wait strategy is preparation. It is not dispatch,
execution, verification, review, CI, merge-readiness, or merge evidence.

That guidance now has a mechanical backstop, so a supervising session cannot
grow its context without bound even if it ignores the advice:

- `omh runtime show <run>` and `omh coding fanout show <id>` emit a bounded tail
  (last 20 entries) of `events`, `runtime_observations`, and `journal_events`.
  A `history` block reports `total`, `shown`, `omitted`, and the on-disk paths
  holding the full record. Lifecycle projection still reads the full history, so
  bounding output never changes an observed-evidence conclusion.
- `--limit N` changes the tail; `--full` emits the whole history and is an
  explicit, expensive operator opt-out.
- Each run has a cumulative observe-context budget
  (`omh_run_context_budget/v1`, 200 KB of emitted JSON). Past the budget,
  `omh runtime show` degrades to a summary-only payload
  (`omh_run_show_summary_only/v1`) with the lifecycle projection, history
  counts, the latest journal event, and a pointer to the artifacts. Repeated
  polling therefore stops paying off instead of merely being discouraged.
- `coding_progress_reporting_policy/v1` carries the same numbers in its
  `enforcement` block (`declarative_only: false`), so wrappers can read the
  enforced limits rather than restating them.
- JSON stdout is compact by default for every `omh` command. Pass `--pretty` or
  set `OMH_JSON_PRETTY=1` when a human is reading the output.
- `omh coding delegate --include-message` emits bounded previews plus
  `omh_context_artifact_ref/v1` refs (sha256, byte count) instead of the fully
  expanded prompt. Wrappers that dispatch the expanded prompt verbatim use
  `--include-message-full`.
- A file attached to the message (`attachments` on Discord, `files` on Slack,
  `message.document` on Telegram) is read for its name and media type only
  and declared on the handoff as `raw_media:<modality>`; a PDF or office file
  is `document`. The handoff's `executor_modality_decision` then requires
  fresh route-scoped `input_modality_<modality>` evidence and otherwise fails
  closed with the alternative representations named. Wrappers that hold the
  file outside an event declare it with
  `omh coding delegate --input-representation raw_media:document`.

When Codex performs a review, wrappers can expose a human-readable review
context summary without raw logs:

```sh
omh chat codex-review \
  --codex-session-ref "$CODEX_SESSION" \
  --codex-thread-ref "$CODEX_THREAD" \
  --codex-log-jsonl "$CODEX_JSONL" \
  --codex-log-ref codex-jsonl \
  --evidence-ref codex-review-summary \
  --codex-review-status changes_requested \
  --codex-review-summary "$HUMAN_READABLE_CODEX_REVIEW_SUMMARY" \
  --codex-review-finding-count 2
```

`codex_review_summary/v1` is review-context metadata for Hermes narration. It
separates the observed Codex-reviewed result from Hermes' own summary text,
does not expose raw JSONL or hidden reasoning, and does not claim CI,
merge-readiness, merge, or review-fix evidence. If the review requests fixes
and an explicit `codex_session_ref` was observed, the handback contract includes
a copyable `codex exec resume <session_id>` template for the wrapper/operator.
OMH core still does not launch Codex or claim that fixes were applied.

When a follow-up prompt arrives while Codex is still active, wrappers can combine
the latest observed progress with a safe handling recommendation:

```sh
omh chat codex-followup "$FOLLOW_UP" \
  --session-id "$SESSION_ID" \
  --codex-log-jsonl "$CODEX_JSONL" \
  --codex-log-ref codex-jsonl \
  --codex-review-status changes_requested \
  --codex-review-summary "$HUMAN_READABLE_CODEX_REVIEW_SUMMARY"
```

The follow-up contract returns a prompt hash/length, the latest observable Codex
activity summary, and a recommendation to append to the observed Codex session
only when a same-goal wrapper session or explicit same-goal assertion is present.
Otherwise it recommends clarifying or routing a new task. It does not append the
prompt, launch Codex, expose raw logs, or claim review/CI/merge evidence. When a
review summary is provided, it is carried as compact review context for the
resumed Codex session; it is not a hidden think log and not proof that review
fixes have already happened.

When `codex_session_ref` is observed, status includes a resume-capable launch
contract such as `codex exec resume <session_id>`. A generic
`external_session_ref` or thread reference is shown as observed context only; it
does not produce a resume command by itself. Resume remains a wrapper or
operator action. OMH records the reference and summary metadata only; it does
not launch Codex, and it does not claim resumed work until the wrapper records
observed session/result evidence.

The resulting display status lines are intended for normal chat surfaces:

```text
Coding agent is running in Codex.
Executor session is attached.
Handoff is ready.
Dispatch/open has been observed.
Executor result has not been observed yet.
Hermes verification has not been requested yet.
Observed Codex metadata: session codex-session-1, thread codex-thread-1; event summaries=4.
Codex observable activity summary: Codex is inspecting files/tests. Codex changed files. Status: activity_observed.
```

When the user asks “what is happening with that coding task?”, prefer the
`coding_briefing/v1` object from `omh chat session status`. Render
`coding_briefing.user_facing_lines[]` for a readable answer, and use
`coding_briefing.progress[]`, `pending_gaps[]`, and `evidence_summary` for
expanded status. Read `blockers[]` before `pending_gaps[]`: a gap is a step
nothing has reached yet, while a blocker is a step the runtime failed, blocked,
or cancelled, and only the second one needs the user. Each entry carries `id`,
`kind` (`failed`, `blocked`, or `cancelled`), and the `event` behind it.
`progress[].state` cannot substitute — it spells an unmet prerequisite and a
runtime failure with the same word. Keep `status_card/v1` compact; do not treat the briefing as
proof of execution, verification, review, CI, or merge unless the matching
observed evidence appears in the briefing.

For prompt-only Claude Code or generic agents, the same wrapper session action
records attached/result metadata without creating a Codex lifecycle run. For
Hermes, OMX, pi-family runtime, and OMC runtime handoffs, an observed open
also records the `runtime_start` ladder step; worktree, worker, review, CI, and
merge still require separate evidence.

If a wrapper cannot prove a transition, keep the status at `not_observed` and
show the next required evidence instead of inferring progress.

## Release Check

Before depending on the wrapper contract in a release candidate, run:

```sh
PYTHONPATH=tests uv run python -m unittest tests/test_wrapper_contract.py -v
PYTHONPATH=tests uv run python -m unittest tests/test_wrapper_golden_examples.py -v
uv run python -m omh.cli harness validate
git diff --check
```
