# Agent board and native Kanban coordination

Normal users ask Hermes in chat to coordinate durable work across profiles or
agents; the `agent-board` workflow skill routes that request. This page is the
agent/operator reference for what OMH does underneath (issue #1417). Nothing
here runs on its own, and nothing here grants a native permission.

## Two coordination routes

OMH decides between two Hermes-native surfaces from the request itself:

| Coordination | Route | Native surface | When |
| --- | --- | --- | --- |
| `durable` | `kanban` | `kanban_*` tools on a named board | Work must survive a restart, cross profiles, or be picked up by another worker. |
| `bounded_research` | `delegation` | `delegate_task` with a finite task list | A parent needs a bounded child research result and nothing durable. |

The choice is deterministic. Neither route substitutes for the other when its
surface is missing: an unavailable board is reported as unavailable, not
downgraded to delegation, and a delegated child summary is never projected as
a Kanban fact.

## The `omh_agent_board` plugin tool

The installed OMH plugin registers one tool, `omh_agent_board`, with two closed
actions.

- `prepare` validates a closed JSON request (`request_id`, `coordination`,
  `operation`, `board`, `profile`, `arguments`, optional `task_id` and
  `expected_observation_ref`) and returns an `agent_board_request/v1` record.
  When the host exposes the needed capability the record carries one
  `native_action`: the exact `kanban_<operation>` or `delegate_task` tool name
  and its arguments. Hermes invokes that action through its normal tool loop.
  OMH never calls a native tool from the handler.
- `status` returns the bounded projection for one `request_id`, including any
  observed receipt. It carries no action text, body, summary, or native output.

The tool's schema states both shapes: a top-level `oneOf` requires
`coordination`, `operation`, `board`, `profile` (the host profile being
coordinated) and `arguments` for `prepare`, and allows nothing beyond
`action` and `request_id` for `status`. Hermes removes a top-level combinator
from every tool schema before any provider sees it
(`tools/schema_sanitizer.py`), so the tool description states the same fields,
and that sentence is what the model reads.

### Refusals before an engine record

Some calls are refused before the engine builds an `agent_board_request/v1`
record. These come back as an `agent_board_tool_result/v1` payload with
`state: unavailable`, `native_action: null` and a `reason`. They never echo an
argument value, an exception string, or a path.

| `reason` | When | Extra key |
| --- | --- | --- |
| `omh_agent_board_core_unavailable` | The bridge or the board engine cannot be imported on this host. A `prepare` that names its `board` gets this before its other fields are checked, because no field would make the call succeed. | `detail`: `board_bridge_unimportable:<module>`, `board_bridge_incomplete`, or `board_engine_unimportable:<module>` |
| `invalid_status_input` | A `status` call that is not exactly `action` plus a string `request_id`. | none |
| `board_required` | A call that is not `status` and carries no string `board`. | none |
| `invalid_prepare_input` | A call that is not `status`, carries a string `board`, and omits a required field. | `fields`: the missing names, from the closed list `action`, `request_id`, `coordination`, `operation`, `profile`, `arguments` (never `board`, which reports `board_required`) |
| `invalid_request_or_board_store` | The engine refused the request (for example an unknown key, a foreign board, closed per-operation arguments, or a `status` for a `request_id` it never prepared), or the board store could not be read. | none |

Every other `unavailable` answer is an engine record: its
`missing_capabilities` names the gap, or its reason is `request_capacity` (see
[Request states](#request-states)).

Supported durable operations are `create`, `link`, `comment`, `heartbeat`,
`request_review`, `request_changes`, `block`, `unblock`, `complete`, `show`,
`list`, and `attachments`. Arguments are closed per operation: unknown keys,
a foreign `board`, a `task_id` that differs from the request, a self-link, a
completion without summary or result, an unknown block kind, and an
`idempotency_key` that differs from the `request_id` are all rejected as
invalid input. `create` always freezes `idempotency_key` to the `request_id`;
its admitted lane fields and their bounds are listed under
[Lane fields on create](#lane-fields-on-create).

## Operator preconditions

Nothing on this page works until the host is set up for it, and OMH checks
none of these itself: it reports the capability gap it can see (`unavailable`
with the missing tool or schema) and otherwise prepares the action as asked.

- The `kanban` toolset must be enabled for the platform the session runs on
  (`platform_toolsets.<platform>` or a profile-level `toolsets: [kanban]`),
  and a fresh chat started afterwards; a session opened before the change
  keeps its old tool list, so `kanban_create` stays `unavailable` there.
- The board database must exist: `hermes kanban init` creates
  `~/.hermes/kanban.db` (or the named board under `kanban/boards/<slug>/`).
- A gateway must be running with `kanban.dispatch_in_gateway` enabled; that
  dispatcher is the only thing that turns a `ready` row into a worker.
- `assignee` must name an existing Hermes profile, because the dispatcher
  spawns that profile as the worker.
- Every name in `skills` must be installed in the assignee's profile; the
  host resolves them at dispatch, not at create.

The board engine itself -- admission, receipts and board references -- lives in
the `omh` package, not in the plugin bundle, so the feature needs that package
to be importable by the interpreter running Hermes. The documented installs
put it in OMH's own environment, so on many hosts it is not. Such a host has
no board feature and says so: `omh_agent_board` answers `unavailable` with
reason `omh_agent_board_core_unavailable`, and the `pre_tool_call` /
`post_tool_call` correlation stands down rather than refusing native `kanban_*`
calls it has no prepared request for. What it must never do is fail: until
#1623 the bundle module holding that bridge could not be imported at all
without the package, and Hermes' memory-provider loader caches a module that
raised, which turned an absent feature into a hook warning on every tool call.

That expectation, what each affected feature does without the package, and
when `omh` can be made importable from Hermes' own environment are written up
once in
[What the Hermes interpreter must be able to import](INSTALLATION.md#what-the-hermes-interpreter-must-be-able-to-import).
`omh doctor` reads the installed bundle for the unguarded shape and reports it
as `plugin_bundle_standalone_imports` (#1670).

## Request states

Every request is exactly one of these states. They never collapse into each
other, and a later state never rewrites an earlier receipt.

| State | Meaning |
| --- | --- |
| `prepared` | Closed input validated and a native action returned; not invoked. |
| `unavailable` | A required capability is missing, or the board's bounded request store is full (`request_capacity`). `missing_capabilities` names the gap: the tool itself, `schema:<tool>`, `pre_tool_call`, `post_tool_call`, `host_identity`, `board_binding`, `native_compare_and_swap`, or `operation:<name>`. Zero native calls happen. |
| `denied` | `request_digest_changed`, `foreign_host_scope`, `stale_observation`, or `reconciliation_required`. Nothing is invoked. |
| `observed` | The paired post callback returned a well-formed, correctly bound native result; the receipt records only the landed facts. |
| `failed` | The paired callback returned an error, a malformed result, a foreign task or edge, changed arguments, or a changed board binding. `requires_reconciliation` is set; a later observed `show` on the same task reconciles it. |

A prepared or unavailable record is a card, not a task. A failed record is not
a landed task either, even though the native call may have had effects.

## Correlation in the normal Hermes loop

OMH observes native calls only through the plugin's `pre_tool_call` and
`post_tool_call` hooks, keyed by the host's own session, task, and tool-call
identity.

1. The `pre_tool_call` for `omh_agent_board` arms the handler with the host
   identity and an argument digest; the handler consumes it exactly once. IDs
   supplied inside the JSON are never trusted as identity.
2. When Hermes later invokes a `kanban_*` tool whose board and frozen argument
   digest match a prepared request from the same host scope, the pre hook
   reserves that single request. If the schema, hooks, or board binding changed
   in between, the hook returns a block directive and nothing is reserved.
3. The matching `post_tool_call` observes the result. Required success keys,
   `ok`, board and task binding, edge identity, list counts, landed status,
   run IDs, and attachment metadata are checked; raw result bodies, comments,
   events, worker context, and attachment names or URLs are not retained.

Unrelated native Kanban use by the user or by Hermes is left alone: the hook
only acts on calls that match a prepared OMH request.

## Idempotent creation and restart

Repeating a `create` with the same `request_id` returns the same request. A
completed create is deduplicated by readback: a second caller in a new profile
or after a restart receives the exact native task ID that was observed, not a
second task. A changed request body under the same `request_id` is denied with
`request_digest_changed`.

OMH-origin processes sharing the same OMH home and effective board identity
serialize creates through a short OS file lock around load, check, reserve, and
save. The lock never spans a native call. An in-flight marker persists before
native admission, so a process that dies mid-call leaves an ambiguous request
that is never retried automatically; an observed `show` reconciles it.

Board state lives under `<omh-home>/runtime/agent-board/<board-ref>.json` as a
bounded `agent_board_state/v1` snapshot: request metadata, digests, receipts,
and task references only. The store refuses symlinks, hard links, oversized
files, and a native database override (`HERMES_KANBAN_DB`), because the board
binding is derived from the host's path identity and must stay attributable.

## Lane fields on create

A durable `create` carries the per-task overlay that shapes the worker the
dispatcher will spawn. The prepared action admits only these optional fields,
each bounded in `src/workflows/agent_board.py` before any schema check:

| Field | Type | Bound | Refusal |
| --- | --- | --- | --- |
| `body` | string | non-blank, at most 16,000 characters | `invalid_text`, `body_limit_exceeded` |
| `parents` | array of task ids | at most 200 reference-shaped ids | `too_many_task_ids`, `invalid_reference` |
| `skills` | array of skill names | at most 8 reference-shaped names | `too_many_skills`, `invalid_reference` |
| `workspace_kind` | string | one of `scratch`, `dir`, `worktree` | `invalid_workspace_kind` |
| `workspace_path` | string | only with `workspace_kind` `dir` or `worktree` | `workspace_path_requires_kind` |
| `priority` | integer | 0 to 100 | `invalid_integer` |
| `max_runtime_seconds` | integer | 60 to 86,400 | `invalid_integer` |
| `goal_mode` | boolean | `true` or `false` | `invalid_boolean` |
| `goal_max_turns` | integer | 1 to 100 | `invalid_integer` |
| `initial_status`, `model`, `provider`, `completion_contract` | string | as before | `invalid_initial_status`, `invalid_text` |

OMH's `initial_status` bound admits `todo`, `running`, `blocked`, and `triage`,
but the native `kanban_create` enum is `running` or `blocked` only, so a
`todo` or `triage` value is refused by the host schema gate as `unavailable`
with `schema:kanban_create`, not by `invalid_initial_status`. Prefer omitting
the field; the host then starts the task `ready`, or `todo` while a parent is
unfinished.

`parents` on create is how a dependency edge is declared: the new task stays
`todo` until every parent is `done` or `archived`, then the host promotes it
to `ready`. A later `link` is repair for an edge that was missed at create,
not the normal way to build a graph.

### The role is a contract

A create may instead state one `lane_role`, and OMH fills the lane fields that
role implies before anything else is validated:

| `lane_role` | fills `skills` | fills `workspace_kind` | checks |
| --- | --- | --- | --- |
| `builder` | `ulw-work` | `worktree` | — |
| `verifier` | `omh-verification-gate` | `worktree` | non-empty `parents` |
| `reviewer` | `omh-code-review` | nothing (read-only lane) | non-empty `parents` |
| `docs` | `omh-docs` | `worktree` | — |
| `qa` | `ulw-qa` | `worktree` | — |

An explicit `skills` or `workspace_kind` from the caller wins, except that a
`skills` list must contain the role's own skill; extra skills ride along under
the same ceiling of eight. The refusals are `invalid_lane_role` for a role
outside the table, `lane_role_skills_mismatch` for a `skills` list without the
role's own skill, and `verifier_requires_parents` or
`reviewer_requires_parents` for a fan-in lane that declares no inputs.

`lane_role` is an OMH-side argument only. Native `kanban_create` has no such
property, so the prepared action never carries it: OMH records the role on the
request and on the receipt, then strips it before the native action is built.
A leaked role would fail the host schema gate and degrade the request to
`unavailable` with `schema:kanban_create`. On any other operation, `lane_role`
is simply an unknown argument (`unsupported_argument`). Requests stored before
this field existed reload with an empty role.

A board `done` is the worker's own completion claim. It is never
verification, CI, review, or merge evidence; those stay `not_observed` until
their own surface reports them.

The host's exposed schema is still the gate: an older host whose
`kanban_create` lacks one of these properties degrades the request to
`unavailable` with `schema:kanban_create` in `missing_capabilities`, and a
create that does not name the absent field is still prepared.

ultrawork prepares its durable lanes through this board; see
`skills/ulw-work/references/kanban-lane.md`.

## Profiles are permission envelopes

A Hermes profile is a full home: its own config, auth, toolsets, model
default, and per-profile cap. The dispatcher spawns a profile, not a role, so
`assignee` is the envelope the worker runs inside. A role is the per-task
overlay the create already carries: the `skills` pin, the node prompt in
`body`, and the `model` / `provider` pin. Team packs under `<home>/agents/*.md`
are not read by the Hermes roster and do not create assignees.

A second profile is justified only when a lane needs different authority,
for example a reviewer envelope with no source writes. The operator recipe is
`hermes profile create <name> --clone` (which copies `config.yaml`, `.env`,
`SOUL.md`, and installed skills into the new home) followed by
`HERMES_HOME=<profile> omh setup`; both steps are `prepared_not_observed` from
OMH's side, and OMH never writes a `profile.yaml`.

## Separate lifecycle evidence

Each observed operation records only its own fact: `create`, `link`,
`comment`, `heartbeat`, `block`, `unblock`, `review_requested`,
`changes_requested`, `complete`, `show`, `list`, and `attachments`. A
`running` status seen on readback means the host reports a claimed run; it is
not dispatch proof. `complete` proves the completion call landed; it implies
no review approval, CI result, or merge.

### Hold a card to its own contract

Off by default. Set `plugins.entries.omh.settings.card_contract: on` in the
`config.yaml` of the profile that works the cards.
[`main_session: free`](INSTALLATION.md#a-main-chat-that-stays-free) turns it on
as well. A card's body then names five things:

```text
Goal: the greeting uses the person's name
Constraints: standard library only
Done when: hello("Kim") returns "Hello, Kim". `python3 -m unittest test_hello`
Evidence: the test run
Known facts: hello.py holds the function
```

A card stays on the board without starting if a field is missing or "done when"
lacks a command in code marks that OMH can run. The board shows what is missing.
A Git workspace needs a passing `omh coding verify-task` on the current commit.
For a `workspace_kind: dir` card outside any repository, OMH checks the folder
as it is and checks it again at close. A timeout keeps the plain folder card open.
Read-only goal checks retain their existing timeout rules.
OMH refuses `kanban_complete` until verification passes. Hermes offers no veto
for a close from a terminal, so OMH immediately moves an unverified card back
to blocked with the reason. Persistent goals and Outcomes keep their own rules.

A process keeps the plugin it loaded, so a worker started before an update may
refuse a close that the installed plugin accepts, and leave the card blocked.
With `main_session: free`, the goal loop checks the latest `transient` or
`capability` block for an explicit `kanban_complete` refusal. It requires the
blocked worker's passing receipt, the current completion gate and the original
dispatch's DAG verification. A review request, an exhausted retry budget, a
`Stays open:` line or a changed hold leaves the card open. Hermes records the
close in its own audit run. Child cards still verify the original worker's
commit against the receipt.

The chat that files cards can be a plain Hermes without OMH. Set OMH up in the
worker's profile alone, here one named `builder`; later runs of `omh update`
leave the main chat plain. Hermes gives a chat its board tools only when you
turn them on, so the last command names the place you chat in:

```bash
hermes profile create builder
omh --hermes-home ~/.hermes/profiles/builder setup
hermes -p builder config set plugins.entries.omh.settings.card_contract on
hermes tools enable kanban --platform discord
```

That chat may write in any language: only the five labels are English, and the
refusal on the card names them. A close from a profile without OMH stays, since
OMH does not run there. What tells the two apart is a comment from `omh`,
"✓ OMH checked the close of 2026-12-27 05:18:22: ... passed on commit ...". It
belongs to that close alone, the "completed" time of the card: a card that was
reopened and closed again needs a new line. An Outcome has OMH's own report
("◎ OMH: ...") instead.

A goal, which is a card a person's chat filed with a line `Stays open:`, may wait
for something from outside, which no commit holds. When its checks only look at
files, such as `test -s data/june.csv`, OMH runs them again at every close (a
check that needs more than 20 seconds rests on the worker's `verify-task`), and a
file that is untracked or outside the repository counts as it is, without a
commit. A changed file that git tracks still has to be committed.

#### Hand over a plan from a Space thread

In the local desktop app, type `/handover` at the start of a new thread message,
then your instruction. For example: `/handover Use the agreed save behavior and add a reload test. Leave the layout alone.`
The command menu can fill the name. Send plain text directly, not a restored
draft, quote or attachment. No need to leave the thread or rewrite the plan.

The same bot’s Bot Chat needs Handover enabled, an available worker and a
registered project. The local receipt needs private file locks and no-follow
directory access. A busy Bot Chat queues the request separately. Keep chatting:
later messages cannot change the submitted snapshot. The new instruction wins;
earlier excerpts are references, not approvals. A request to verify only must
not become an implementation task. If the thread is too long or a decision
is missing, supply the missing scope in a new command. No new right to publish,
merge or deploy comes with the command.

**Check receipt** looks up the same request, including after reconnect. If the
result is uncertain, check Kanban before sending again: deliberately sending
the same words creates a new request. Select the confirmed task to open it.
A queued request is not a card, a ready card is not a running worker, and only
`done` reports completion. Manage the task in Bot Chat or Kanban.

#### Where to work on a Handover card

Name a Hermes Project by ID or slug to work from outside its folders, even
from another project. The chat sees the registered Git roots of one candidate,
not the project list. OMH looks for literal IDs and slugs in the current
profile. Multiple matches or an archived match stop the handover. Without
a match, Hermes looks up the chat directory, not the last active project.
For a direct thread handover only, the revalidated source Space replaces
Bot Chat’s directory. A conflicting project or changed registration stops it.
Ordinary single-folder chats keep their existing handover.

Hermes decides what the person wants changed. A fix and its regression
test can be one job. A comparison, quote, exclusion or technology name
is not permission to change a repository. Inspect the candidates read-only;
for example, only one may contain the invoice calculation. If the intended
project is missing, the evidence is unclear or more than one repository
needs changes, ask what would narrow the work. Do not file a partial job.

For `kanban_create`, confirm the offered project with `project` (ID or
slug). After `Reply:` give two lines:

- `Scope:` a JSON array with `"one"`, a short exact phrase identifying the
  change and a role for every root in display order. Use `target` for an
  explicit edit (cite the change with its name, not just the name), `context` for every other
  mention including exclusions, `owner` for an unmentioned repository found
  by inspection and `unused` for the remaining roots. OMH removes this line
  before the board write.
- `Repository: named` for the single `target`, or `Repository:` and a unique
  tracked relative file for the single `owner`. Explain the connection in
  `Known facts:`. For example, `Scope: ["one", "invoice rounding", "unused", "owner"]`
  with `Repository: billing/rounding.py` selects the second root.

Before a baseline or acceptance check OMH rechecks registration, board,
root order, literal mentions, citation and evidence. It supplies the project,
board and absolute root. Linked checkouts, symlink aliases and subdirectories
are not anchors. Neither a file nor a workspace argument can override the
declared roles. These checks cannot prove the model understood intent,
classified a prohibition correctly or picked a relevant file. They do not
sandbox a worker.

For isolated Git changes, create the card with `workspace_kind: worktree`
and the absolute repository root as `workspace_path`. Hermes assigns a linked
checkout at dispatch. Use `workspace_kind: dir` when the work belongs in the
named directory itself. In either case, work and commit in
`HERMES_KANBAN_WORKSPACE`, then run `omh coding verify-task --board <board>
--task-id <id>` without `--workdir`.

For a card’s own checks, `--workdir` may name the same directory (including
an alias), not another checkout even at the same commit. On `workspace_mismatch`,
return to the assigned directory and verify the intended changes there. On
`workspace_unavailable`, ask the operator to restore the assignment before
retrying. If HEAD changed (`stale_receipt_commit`), verify the new clean commit
before requesting review or completion. Registered DAG checks keep their own
workdir rules, including the workspace restriction for deliverables.

#### What a check may run

A check runs what the project holds. OMH's own run of it fetches, installs and
publishes nothing. When a dependency is missing the check fails, and the worker
installs it in the workspace first.

| Project | Write |
| --- | --- |
| npm | `npm test`, with options `npm test -- --run` |
| pnpm or yarn | `pnpm test`, `yarn test` |
| uv | `uv run pytest` |
| Python | `pytest`, taken from `.venv` first, or `python3 -m unittest` |
| Another test tool | `npx jest`, `cargo test`, `go test ./...`, `make test` |
| Anything else | a committed script: `./check.sh` |

A card may name the usual test tools and linters, reading commands that answer
with their exit code such as `git diff --exit-code` and `grep -q`, or a file in
the commit. A command that only prints, such as `git diff --stat`, is no check. Code on the command line,
shells, installs and paths outside the project are refused, and the refusal
gives the text to write instead.

On Windows a `.sh` file does not start, so `./check.sh` never passes there; name
a Python file (`python check.py`) instead. `npm test` and the like have not been
tried on Windows.

Two limits. What `make test`, `./check.sh` or a package's test script does is
the project's own business: it may still install or fetch, and OMH does not stop
it. And OMH does not judge whether a check is a good one.

It does tell you when a check already passed before the work began. The card then
gets the comment `This card's check already passed before the work began`. That is
normal for a refactor; for anything else the check does not show that the work
was done. For this, OMH runs the check once in the card's workspace before the
worker's first turn, and the worker waits for it, 10 seconds at most. There is no
comment when the check fails, cannot run yet or takes longer, and none when files
were uncommitted or an earlier run of the card may have worked already. If the
check changes files that git does not ignore, OMH says nothing and leaves them, as
when the worker runs the check itself. After 10 seconds OMH ends the check
and the processes it started. Only a program that detached itself, such as a
server a script leaves in the background, can go on.

Contracts registered with `register_task_contract` or `compile-dag --register`
follow the same rule but may name any other program. They now also accept
`npm test`, `pnpm test`, `yarn test` and `uv run <command>`. They no longer
accept `npx` for a tool outside the usual test tools (write
`node_modules/.bin/<tool>`), `cargo` and `go` commands that install or publish,
`cargo --config`, `script`, `watch`, `caffeinate`, or any spelling of inline
code for Python, Node, Ruby and Perl. `cargo test` and `go test` run offline,
and `pytest`, `jest` and the other test tools come from the project's `.venv`
or `node_modules` first.

### Identify a verified deliverable

An operator can declare one file on a node's `verify_commands` entry when
registering a DAG with `omh coding compile-dag --register`. The same field
works in a direct `register_task_contract` call. For example, this integration
check requires the worker to commit `dist/result.bin` before verification.

```json
{
  "check_id": "result",
  "tier": "integration",
  "argv": ["git", "ls-files", "--error-unmatch", "dist/result.bin"],
  "deliverable": "dist/result.bin"
}
```

Run `omh coding verify-task --board <board> --task-id <id> --json` in the
normal task lifecycle. On success, the check's `artifact_refs` contains one
object with the workspace-relative `path`, `size_bytes` and lowercase hex
`sha256` of the file. A check without a declaration keeps its empty list.
The path is part of the checks digest and stays out of native create
arguments. The receipt also identifies the task, run and `commit_sha`.
After workspace cleanup, a parent with access to the commit can read the
blob at that path and compare its byte count and SHA-256. OMH stores no
copy, uploads nothing and adds no file contents to prompts.

Use a literal slash-separated path within the task workspace. Verification
requires a singly linked regular file with exactly the committed bytes.
Missing files, links, traversal, ignored untracked files, checkout filters
that change the bytes and replacements during checks fail verification.
The host must support descriptor-relative opens without following links.
Completion and review recheck the output against the recorded reference.
A new claim requires fresh verification.

### Require a worker's DAG verification before completion

To opt in, set `OMH_KANBAN_DAG_GUARD=on` in the worker environment before
the worker defines a run. Keep it set through completion. The default is off.
At `omh_dag` definition, OMH saves a digest of the dispatcher-owned task,
native run ID, board and pinned database with the DAG. The guard requires a
Hermes host that exposes `agent.delegation_context.owned_kanban_task` and
those dispatcher pins. It never infers a link from a title or workspace.

When the worker calls `kanban_complete` or `kanban_request_review`, the
plugin checks matching DAGs in that conversation. Each active `verify`
node needs an accepted attempt.
If a verifier is held, inspect `omh_dag action=status` for the named run.
A node with `local=true` needs eligible local inference even when the tests
run in the workspace. Parent test results alone cannot settle a held node.
Use `kanban_block` to report a hold you cannot resolve.

This check skips cancelled, unreadable and unbound runs, including DAGs
defined before opt-in. It leaves other dispatches and manual board edits
alone. Existing task receipt and lineage checks still apply independently.

### Back a criterion with an observed check

An `omh_dag` goal criterion is `{id, text}` with an optional `check`:

```json
{"id": "tests", "text": "The parser tests pass.", "check": "python3 -m unittest tests.test_parser"}
```

`check` is one plain line of at most 240 characters, without shell
metacharacters (`; & | $ < > ( ) { }`, backticks or line breaks).
`control` pairs a defect check with an adjacent example. An unchecked
criterion may give a reason in `waived`. Unknown keys are refused with
`invalid_criteria`. `omh_gather_evidence` compares
parsed arguments, preserving spaces inside quoted values. Kanban receipt
reuse compares SHA-256 digests of the command strings after trimming leading
and trailing whitespace.

On every local run, a verify handoff still needs a marked line with evidence
for each criterion. A criterion with a `check` also needs a passing receipt
before the verifier can settle as `accepted`. The Kanban completion guard
continues to require that evidence on bound runs.

- An `omh_gather_evidence` command with the same parsed arguments as the
  `check` (including spaces inside quoted arguments), run while
  that verify attempt is open and without the tree changing during the run.
  The parent (including a fast run) or the ledger-bound verifier calls the
  tool explicitly at the workspace root. Declaring a check never runs it.
  The receipt is bound to the durable session or Kanban dispatch, run, criterion, check, verify node,
  current attempt, and a digest of the workspace tree including staged,
  unstaged and untracked changes; all of them must still match. The command
  must pass that tool's allowlist (by default prefixes such as
  `python3 -m unittest`, `python3 -m compileall`, `git diff --check` and
  some `omh` commands), so a `check` outside it never gets a receipt.
- On Kanban-bound runs without a paired control for this criterion, an existing `kanban_verification_receipt/v1` that `omh coding verify-task`
  wrote with `ok: true` and `dirty: false`. Every check in it passed, and the `command_digest` of one
  of them is the digest of this `check`. The task's registered contract must still exist and carry
  the receipt's `checks_digest`: if it is missing, unreadable or its checks change, run `verify-task` again.
  The run must have been defined under the current Kanban dispatch (board, task and native run), and
  the receipt must name that task and run. Its checks must have run in the DAG's own workspace folder
  (`workdir_ref`, a digest that does not reveal the path; another `--workdir` does not count), and that
  worktree must still be clean at the receipt's `commit_sha`.

Receipts are kept under `<omh-home>/runtime/kanban_dag_evidence/`, where
the model's `write_file` and `patch` are blocked; shell writes are not.
A missing, stale, failed or skipped receipt is refused with
`criteria_evidence_missing`, `criteria_evidence_stale`,
`criteria_evidence_failed` or `criteria_evidence_skipped`. Exit code 5, or a
zero exit that reports no passed tests, counts as skipped. A unittest run
that skips every test counts as skipped. A partial skip can still pass.

The runner hashes untracked files in full. It reads up to 4,000 files and
64 MiB total per snapshot of untracked files or a non-Git directory.
Exceeding either limit leaves the check unobserved.

`define` and `extend` name checks the configured runner cannot observe.
Docker and SSH checks stay `unobserved` because a host probe cannot attest
the remote tree. Runs with checks distinguish observed passes from reported
prose in status. These labels describe the accepted attempt at settle time.
Prose-only runs keep the handoff contract and their existing display.

### Verify a defect against a nearby example

In chat or a local DAG, put the reported symptom and a passing example in
two named unittest methods of the same class. Each method must contain one direct assertion
on the same function with distinct positional literal inputs and distinct expected results, such as
`self.assertTrue(matches("CI", "ci"))` and
`self.assertFalse(matches("CI", "CD"))`. Before editing the implementation,
call `omh_gather_evidence` with these arguments.

```json
{
  "commands": [
    "python3 -m unittest -v test_search.Search.test_find",
    "python3 -m unittest -v test_search.Search.test_exclude"
  ],
  "behavior": {"phase": "before", "ids": ["case-search"]}
}
```

The first method must fail an assertion in the method itself. A load error,
skipped test, empty control or unrelated command cannot establish the pair.
After editing, repeat the call with `phase` set to `after`. For a DAG, declare
the two commands as `check` and `control` on the criterion with the same
`id`. Make the after call during the open verify attempt in the workspace
root. Each command still passes the existing allowlist. No declaration
launches a probe.

Supply two commands per id in list order, up to four pairs. Repeat a pair
and its id for intermittent failures. Before and after trial counts must
match, at least one symptom must fail before the change, all controls must
pass and every after trial must pass. The tool shows open requirements
first and keeps individual command outcomes separate from its combined
`all_pass` verdict. Keep the same test files, interpreter and probe
environment. After reopening, use the same call with `phase` set to
`status` to check the current tree without rerunning tests. Even an
unrelated workspace edit can make the receipt stale.

The profile-local comparison ledger stores fingerprints and outcome labels
under `runtime/kanban_dag_evidence/behavior/`, scoped by project directory
and conversation. The ordinary DAG receipt still records the declared
commands. Inspect the selected tests for relevance. The pairing check
compares syntax and observed unittest outcomes, so it cannot establish
semantic coverage or defend against dishonest test code.

## Native boundaries (observed on the reviewed host)

These are host facts recorded as data, not OMH failures.

- There is no native `kanban_dispatch` tool. Dispatch is `unavailable`; an
  operator claim is the observed path to a running task.
- Dispatch is asynchronous and gateway-owned. `dispatcher_presence:
  not_observed` in the HUD means only that no worker or claim was observed
  on any selected row while a `ready` row waited past the dispatch window;
  a running dispatcher that skips the row (missing assignee profile,
  per-assignee concurrency cap, tenant mismatch) has the same shape. Check
  the operator preconditions above before concluding the dispatcher is
  down. It is distinct from a failure.
- The board records no usage of its own. The model, turns, tool calls, tokens
  and cost on a HUD lane row come from the worker's own Hermes session in the
  assignee profile's `state.db`, linked by the `worker_session_id` the worker
  stamps on its run the first time it calls `kanban_complete` or
  `kanban_request_review`; before that, by the session whose title Hermes
  derived from the dispatcher's opening prompt, `work kanban task <id>`,
  inside that run's dispatch window (what tells two workers one tick spawned
  apart); and failing both, by the single kanban-source session opened
  inside the window. A lane no rule links — and a window two untitled
  sessions answer — shows no model and no tokens rather than a borrowed
  figure.
- Native tools expose no compare-and-swap. A request that supplies
  `expected_revision` or `expected_run_id` is `unavailable` with
  `native_compare_and_swap`. Use `expected_observation_ref` to bind a request
  to OMH's last local observation instead.
- A positive `request_changes` needs a review-claimed run from the host's own
  review dispatcher. A headless host with review dispatch disabled exercises
  only the denial path; that is recorded as a native boundary.
- Worker-owned mutations run under the host's worker environment scope. The
  hook never widens that scope.

Fixture hosts used in tests supply schemas and results explicitly and are
labeled as fixtures. They prove correlation, refusal, and persistence
behavior; they are not native execution evidence.

## Native, fixture, and unsupported boundaries

| Surface | Provenance | What it proves | What it does not prove |
| --- | --- | --- | --- |
| Real Hermes host, normal tool loop | native | The prepared `kanban_*` action was invoked by Hermes, the paired hooks correlated it, and the receipt records the landed identities read back from the host. | Review approval, CI, merge, or that a `running` task was dispatched by anything other than an operator claim. |
| Fixture host in tests (`tests/five_issue_cases/kanban.py`) | fixture | Correlation, digest freezing, refusal, persistence, restart, and idempotency behavior of the bridge and board, with zero native calls. | Native Hermes execution or authorization. Results are labeled `fixture` and never counted as native success. |
| `kanban_dispatch`, native compare-and-swap, positive `request_changes` on a headless host | unsupported or native boundary | The request is reported `unavailable` with the named capability, or the boundary is recorded as data in the surface record. | Nothing; OMH never substitutes another route or invents the missing verdict. |

## Wrapper surface

Chat wrappers reach the board through three deterministic projections in
`omh.wrapper.contract`. None of them invokes a native tool, and native action
arguments never enter wrapper metadata.

- The routed `agent-board` chat card (`build_chat_interaction_payload`, or
  `omh chat interact` for operators) carries three actions:
  `prepare_agent_board_card` binds `omh_agent_board` with `action: prepare`,
  the six required request inputs, the two coordination options, and
  `execution_policy: prepare_only`; `refresh_status` binds `action: status`
  with `request_id` as its required input and `execution_policy: read_only`;
  `show_status` points at the read-only fanout status reader described in
  [`docs/FANOUT-EXECUTOR-EVIDENCE.md`](FANOUT-EXECUTOR-EVIDENCE.md).
- `build_agent_board_status_interaction(request, source=...)` renders one
  validated `agent_board_request/v1` prepare or status record as a status
  card. The projection blanks `native_action`, lists `missing_capabilities`
  and each observed receipt's operation, state, and task, and keeps
  `execution_observed: false` with review, CI, and merge `not_observed`. Its
  only action is `refresh_status`.
- `build_fanout_status_interaction(paths, fanout_id=..., unit_id=None)` is
  the reader behind `show_status`; it adds a copy-only resume action only for
  an explicitly selected unit.

[`examples/agent-board/native-actions.json`](../examples/agent-board/native-actions.json)
is the committed projection of those APIs on fixed inputs: the chat card for
one durable request, the prepared `kanban_create` action with its frozen
`idempotency_key`, and the status interaction for that same record. The
example is fixture-attributed (`provenance.kind: fixture`, zero native calls)
and is regenerated, never hand-edited.

## Generated projections

The `agent-board` skill body is generated from
`src/skills/catalog_feature_surfaces.py`, and the wrapper card `agent_board/v1`
stays metadata-only. `tests/test_agent_board_kanban.py` compares the shipped
skill, reference, workflow, and capability-family projections byte for byte
against their renderers, and compares the native-actions example by parsed
equality against the public APIs plus one real `omh chat interact` run.
No separate `references/native-kanban.md` ships under the skill: the
integrated boundaries live in the skill body's checklist and recovery notes,
and this page is the operator reference.
