# Fanout: Parallel Split, Dispatch Bridge, and Merge Contract

Audience: operators, wrappers, and coding agents. Normal users describe the
goal to Hermes in chat; these commands are the backend surface.

What a dispatched child process is allowed to inherit from the parent
environment is a separate contract with its own default of least privilege:
[Fanout child-environment policy](CHILD-ENVIRONMENT-POLICY.md).

## Lifecycle

1. **Propose** — Hermes (the LLM) proposes the unit split in chat: unit ids,
   titles, owners, file boundaries, dependencies.
2. **Freeze** — `omh coding fanout prepare --goal <words> --units units.json
   --record` validates the split deterministically (boundary overlaps without
   a `depends_on` edge are hard errors; dependency cycles are hard errors; a
   split wider than four units with no spawn plan is a hard error, see
   **Spawn plan** below) and freezes it as `fanout_contract/v2` with one
   deterministic capability snapshot per assigned owner under
   `~/.omh/coding/fanout/<id>/`. The goal is stored as a digest only.
3. **Dispatch (opt-in bridge)** — `omh coding fanout dispatch <id>
   --goal-file goal.txt` spawns each spawnable unit's local agent CLI in an
   isolated per-unit worktree, dependency-aware, with bounded concurrency.
4. **Observe** — `omh coding fanout show <id>` joins the frozen contract with
   per-unit run records; unit status is `not_observed` until real evidence
   exists. The board reads a bounded tail (last 20 events) of each unit's run
   history, so repeated checks cost the same context instead of growing with
   the run. `--limit N` changes the tail; `--full` reads everything and is
   expensive for agent context.
   For user-facing briefings, `omh coding fanout brief <id>` renders one
   line per unit in merge-plan order — unit, owner, `(model effort)` label
   (for example `(gpt-6.1-sol xhigh)`), status, elapsed seconds, token
   count, session ref, last observed summary — as plain text by default
   with `--json` for the `fanout_briefing/v1` payload. It joins the
   contract, the persisted dispatch summary, and a one-event journal tail;
   unknown fields stay the literal `unknown` rather than being inferred,
   and never-dispatched units keep `prepared_not_observed`. Without an id
   it lists known fanouts. Session refs and token counts come from the
   executor's structured output when the resolved binary negotiates one
   (Codex JSON lines, Claude Code stream JSON) and stay the literal
   `unknown` otherwise; see
   [Fanout Executor Evidence](FANOUT-EXECUTOR-EVIDENCE.md) and
   [Coding Observability](CODING-OBSERVABILITY.md).
5. **Merge (human/agent-gated)** — dispatch never merges. The summary lists
   merge-ready units in the contract's `merge_order`; merging and the final
   integration gate remain the operator's or reviewing agent's job.

## Single-run entry (`omh coding run`)

The four-step ceremony above is built for a proposed multi-unit split; one
already-chosen owner running one prepared task never needed it.
`omh coding run --owner <profile> --goal <words...>` (or `--goal-file`)
builds a one-unit `fanout_contract/v2` and calls the same `dispatch_fanout`
engine in a single call — propose/freeze/dispatch collapse into one
invocation, never a parallel spawn implementation. Everything above still
applies unchanged at unit count one: an isolated per-unit worktree
(`<repo>-fanout-<unit-id>`, branch `agent/<unit-id>`; a single run is never
defaulted to the repo's own worktree, so its claim boundary stays exactly as
narrow as a multi-unit fanout's), the executor-progress binding that drives
the `(<executor>/maestro <model>)` HUD row, model routing and the
dispatch-model-preference fallback, session/thread id capture, unit result
intake, and the run summary. The contract is written under
`~/.omh/coding/fanout/<id>/` exactly like `fanout prepare --record`, so
`omh coding fanout show/brief/reap` all work against it afterward.

`--model`/`--effort` set this one run's own model choice, unvalidated
passthrough to the spawned CLI; precedence is `--model` flag > routed
handoff model > `dispatch-models.json` preference > the executor CLI's own
default, and the value the flag resolves to is what the HUD row and the
recorded unit result both show.

Dispatch stays explicit per invocation and never merges: running this
command against an explicitly-named owner IS the opt-in — there is no
separate confirmation step to add on top of an operator (or an agent acting
on the operator's own owner-naming message) typing the command.

```sh
omh coding run --owner claude-code --goal "Research pricing approaches and write a summary." \
  [--goal-file prompt.md] [--unit-id run] [--file-scope . ] [--repo-root .] [--base-ref HEAD] \
  [--timeout 1800] [--dry-run] [--run-verification] [--verification-command <cmd> ...] \
  [--model opus] [--effort high]
```

`--verification-command` (repeatable, one command each, at most 8) is the
single run's own `verification_commands`, frozen through the same checks a
fanout unit's are, and declaring one implies `--run-verification`. Without
one, a run whose work completed ends `unverified`, never `verified`:

```sh
omh coding run --owner codex --goal "write one line to NOTES.md" --file-scope NOTES.md \
  --verification-command "test -f NOTES.md" \
  --verification-command "grep -qx 'OMH green B' NOTES.md"
```

The claude-code dispatch template's `--allowedTools "Bash(git add:*),Bash(git
commit:*)"` (see **Spawnability is data** below) is unchanged by this entry
point: it was scoped to the git verbs a coding unit's prompt asks for, so a
non-coding single run (a pure research brief, for example) may complete with
no git side effects, or may need a Bash call the template does not grant —
the host's own `--permission-mode` is what actually governs the spawned CLI,
and a tighter or looser tool policy is a separate, explicit decision on that
template, not something this entry point silently widens.

## Spawn plan

A split into more than four units has to say why. Up to four, the shape is
small enough to read at a glance; past that the contract stops recording an
obvious decomposition and starts recording a guess, and the cost of a wrong
guess is N worktrees of thin work nobody can merge.

The plan rides in the units payload's object form rather than behind its own
flag, so the justification and the split it justifies live in one file:

```json
{
  "units": [ ... ],
  "spawn_plan": {
    "why_parallel": "Five disjoint subsystems each own their own test lane.",
    "why_not_single_unit": "One executor would serialize five unrelated verification loops.",
    "independence": "No unit reads or writes another unit's file_scope.",
    "expected_evidence_shape": "Per-unit run record plus the unit's own focused test command."
  }
}
```

Rules:

- All four fields must be strings. Each is collapsed to a single line and
  bounded at 280 characters. A list, number, or boolean is refused rather
  than coerced — its Python repr would pass the blank check while being
  exactly the answer nobody wrote.
- A plan supplied at all must be complete, at any width. A half-filled plan
  reads as an answer nobody wrote, so it is refused rather than frozen —
  below the threshold the fix is to complete it or drop the key entirely.
- The gate runs **last**, after the boundary-overlap and dependency-cycle
  checks. A split that can never be frozen fails on its structure, so the
  operator is not asked to justify a decomposition they will have to rewrite.
- A key that is `spawn_plan` with different punctuation or case (`spawnPlan`,
  `spawn-plan`) is a hard error naming the intended key, not a silent drop.
- An accepted plan is frozen into the contract as an optional top-level
  `spawn_plan` key carrying the four answers, the observed `unit_count`, the
  `threshold` in force, and a claim boundary. A split that needed no plan
  gains no key, so contracts frozen before this gate existed keep their exact
  shape.
- A spawn plan is prepared operator justification. It is not evidence that
  the split is correct, that the units are independent, that the named
  evidence shape was produced, or that any unit ran.
- `omh coding fanout validate` runs the same checks in the same order and
  reports `unit_count` and `spawn_plan_required` on both its success and its
  error payload, so a wrapper can ask for a plan before `prepare` refuses the
  freeze, and can always parse the answer as JSON.

## Document ranges as units

A long document read is a fanout whose units are ranges, not files.
The document chunk planner (formerly the `omh_document_plan` plugin tool, retired in F7) writes a `document_chunk_plan/v1`
file with numbered ranges, each carrying a page or character span, an
estimated size, and the `read_file` window that reaches it. `fanout prepare`
can take that file instead of a hand-written unit list:

```sh
omh coding fanout prepare --from-document-plan ~/.omh/documents/<plan_id>/plan.json \
  [--goal <words...>] [--report-dir reports/paper] [--owner <profile>] [--record]
```

The derivation is deterministic and reads only the plan file:

- **One unit per range.** `range-1` .. `range-N` (zero-padded past nine),
  titled with the plan's own per-range brief, no `depends_on` edges (ranges
  are disjoint spans), owner from `--owner` or unassigned.
- **File scope is the range's report.** Each unit owns exactly
  `<report-dir>/<unit_id>.md` (default `reports/document-plan-<plan_id>/`),
  so boundaries never overlap and the merge order is trivial.
- **Input budget from the plan.** Each unit's `input_budget` is the plan's
  per-range character budget (raised to the range's own estimate when one
  dense range exceeds it), the matching token estimate, and one
  `source_ranges` entry naming the document, the span, the `read_file`
  `offset`/`limit`/`end_line`, the range's estimated characters, and its
  digest.
- **Spawn plan.** A plan of more than four ranges is a split wider than the
  spawn-plan threshold, so the payload carries a spawn plan derived from the
  plan's facts (its id, range count, budget, and report directory); a
  narrower plan carries none. `--goal` defaults to a sentence naming the
  document, the range count, and the plan id.
- **Refusals.** A file that is not a `document_chunk_plan/v1`, has no
  ranges, a ledger that does not cover its ranges, or a range without a read
  window is refused before anything is derived; `prepare` exits `2` and
  freezes nothing. One range redirects to `omh coding run` exactly as a
  one-unit list does.
- **Verification is the operator's.** Derived units declare no
  `verification_commands`; add them by editing the frozen units or by
  freezing from a hand-written list instead.

Dispatch is unchanged: the same opt-in `fanout dispatch`, the same worktrees,
the same journal. What changes is the prompt each unit receives.

### Per-unit input budget

Any unit, derived or hand-written, may declare an optional `input_budget`:

```json
{
  "unit_id": "range-1",
  "file_scope": ["reports/paper/range-1.md"],
  "input_budget": {
    "chars": 100000,
    "tokens": 25000,
    "source_ranges": [
      {"source": "arXiv:2401.00001", "span": "pages 1-62: Introduction",
       "offset": 1, "limit": 1240, "end_line": 1240,
       "estimated_chars": 99200, "digest": "5e5d52ce72f4"}
    ]
  }
}
```

Rules, all applied at freeze time:

- `chars` is required and is the ceiling the unit may read (at least 1, at
  most 10,000,000). `tokens` is optional and must sit inside the sanity
  window: never more tokens than characters, never fewer than one token per
  sixteen characters. A pair outside it is a typo, not a budget.
- `source_ranges` is optional, at most 64 entries, each an object with
  `source` and `span` (required, bounded) plus optional `offset`, `limit`,
  `end_line` (not before `offset`), `estimated_chars`, and a short
  alphanumeric `digest`. Unknown keys are refused. The entries' estimates may
  not add up to more than `chars`, or the budget is already broken at freeze.
- The frozen unit carries the budget as `input_budget` with
  `schema_version: fanout_unit_input_budget/v1` and a claim boundary; a unit
  that declares none carries no key and its contract and prompt stay
  byte-identical to one frozen before the field existed.
- The executor prompt states the budget and the ranges after the unit's
  boundary lines: the ceiling in characters (and tokens when declared), then
  one line per source range with its `read_file` window. An input budget is
  the prepared ceiling on what one unit may read; it is not evidence that the
  unit read the range, stayed within the budget, or covered it.

Any unit may also declare an optional `review_focus`: one string, at most 150
UTF-8 bytes after whitespace collapse (one sentence; about 50 Hangul
characters). It never pushes the unit prompt over its 8,000-byte ceiling:
when the whole focus would, it is cut at a character boundary to the bytes
left and ends in an ellipsis, or dropped when not even its label fits, and a
prompt already over the ceiling without it is sent exactly as it would be
without it. It says what the reviewer will check in
the unit's result. The executor prompt states it right after the numbered
criteria as `Review focus (what the reviewer will check): <text>`. A unit
that declares none (or an empty string) carries no key: its contract is
byte-identical and its prompt gains no focus block (every unit prompt does
carry the shared-machine line, which is separate). A review focus is prepared guidance, not evidence
of review.

## Dispatch bridge semantics

- **Concurrency is fixed by default and adaptive only when requested.** The
  dispatch pool width comes from the setup profile's `parallelism` block —
  `default_concurrency` (5) sized against a `global_concurrency` ceiling (8). A
  fresh `omh setup` writes the block into the profile so it is visible and
  editable; an explicit `--concurrency` flag still wins, clamped to the ceiling.
  Without another flag, scheduling remains fixed-width. `--adaptive-concurrency`
  makes that resolved concurrency the ceiling, starts the admission window at 2
  (capped by the ceiling), grows it by one after an observed clean completion,
  and halves it with a floor of 1 after observed provider-limit pressure.
  Pressure includes a final `limit_shaped` result or a
  `transient_provider_limit` retry decision even when the retry recovered; auth,
  timeout, missing-binary, crash, terminal test/code, and ordinary transport
  failures do not reduce the window. Ready dependency-frontier units are
  submitted only while they fit the current window; a reduction does not cancel
  units already running.

  The dispatch summary's `concurrency` block records the requested and applied
  ceiling plus its source. Adaptive mode additionally emits a bounded,
  metadata-only `adaptive_admission` (`fanout_admission/v1`) receipt with the
  initial, ceiling, final, and minimum windows and unit-id/status-class
  adjustments. It includes no raw output and is not provider quota,
  verification, review, CI, or merge evidence. A dry run reports
  `not_observed_dry_run`, zero observed completions and pressure, and no
  adjustments; planned units are not successful execution. `per_owner`
  maps an executor owner (for example `codex: 2`) to its own lane width so
  one rate-limited provider is not hammered by the whole pool; owners not
  named there are governed by the global pool alone. A gated owner's units
  hold pool slots while they wait for a lane, so many same-owner units
  queued ahead can delay another owner's ready units — size
  `per_owner` with that trade in mind. An install written before this
  block existed resolves to the same defaults without showing the block;
  re-running `omh setup` writes it out, and rewrites the whole profile
  while doing so. `lane_budget_default` is advisory context for
  Hermes-native lanes — OMH never enforces a lane count inside Hermes.
- **Dispatch does not nest, and one run has a total spawn budget.** Every child
  this command starts — the agent CLI and any declared verification command — is
  stamped with `OMH_FANOUT_DEPTH` and `OMH_FANOUT_LINEAGE`. A dispatch that
  starts inside such a child reads its inherited depth and refuses before any
  subprocess exists, returning a dispatch summary carrying `refused: true`,
  `refusal_reason: "fanout_depth_exceeded"`, and a `spawn_guard` block naming
  the depth, the cap, and the lineage it came down; the CLI exits 1. Separately,
  one run may only ever START `run_spawn_ceiling` agent processes (default 60);
  a unit that arrives after the budget is spent returns `spawn_ceiling_reached`
  before its worktree is created, so nothing is left behind to clean up. Both
  are `parallelism` block tunables (`max_depth`, default 1) read with the same
  validated-override-plus-disclosure shape as the widths, and both are recorded
  in the summary's `spawn_guard` block alongside how much of the budget the run
  used. Neither is verification, review, or merge evidence — a run inside its
  bounds is not thereby correct.
- **Retries are classified, and never replayed over observed work.** A failed
  unit is retried only when both answers come back yes, in this order. First,
  is the failure transient? A provider rate limit, an overload, an HTTP 5xx, a
  socket reset or hang-up is the executor's transport failing; a real non-zero
  exit from a test or verification run is the unit's own answer and is
  **terminal**, never retried. A timeout and a missing executable get their own
  terminal classes. Second, is the unit replay-safe? Only a unit that has
  produced **no observed side effect** may be re-dispatched: the recovery probe
  measures the worktree, and `recovery_available` (files written) or
  `capture_failed` (unmeasurable) both block the replay — "I could not tell"
  fails closed. A result sidecar on disk blocks it too. A transient failure
  that is not replay-safe is surfaced through the existing
  `recovery_available` path as work to **continue**, with
  `retry_blocked_by_side_effects` on the unit entry, rather than silently
  re-run from base — which would destroy exactly the work the failure left
  behind. Backoff is `min(2s * 2^(attempt-1), 30s)` scaled by 75–100% jitter,
  bounded at two retries, so a fanout of N units that all hit one rate limit
  does not retry in lockstep and re-trigger it. Every attempt spends the
  `run_spawn_ceiling` budget like any other spawn. The unit entry's `retry`
  block records the attempts and the reason trying stopped — `terminal`,
  `retries_exhausted`, `surfaced_for_continuation`, `spawn_ceiling_reached`,
  or `interrupted`; a unit that succeeded first try carries no block at all. A
  retry is another attempt, not evidence: a unit that passed on attempt three
  is no more verified than one that passed on attempt one.
- **Admission is dependency-frontier, not wave-barrier.** A unit starts the
  moment every unit it depends on has completed and a pool slot is free —
  never because a wave boundary was reached — so an unrelated slow sibling
  cannot starve ready dependents. The
  wave grouping in `merge_order` is informational; merge order itself is
  unchanged. A seeded chaos bench (`tests/test_fanout_chaos.py`, replay
  with `SEED=<n>`) drives random DAGs, outcomes, pool widths, and owner
  lanes through the real engine and holds the scheduler invariants.
- **Units are process groups; interrupts are honest.** The default runner
  spawns each unit as its own session/process group and records the leader
  pid in the unit's inflight marker. A unit's stdin is the null device, never
  the dispatcher's: `codex exec` reads a piped stdin to EOF even with the
  prompt in argv, so a unit started from an agent shell that holds an open
  pipe would otherwise wait out its deadline (#2402). A timeout kills the
  whole group (no surviving grandchildren against the worktree). Ctrl-C stops
  admitting work, terminates every live group, marks never-started units
  `interrupted`, prints the summary with `"interrupted": true`, and exits
  130. SIGTERM writes the same summary FILE but prints nothing: the
  original termination is re-raised after the write so a supervisor
  observes the death it asked for, and the process exits 143. If the
  dispatcher dies without cleanup, `omh coding fanout reap` terminates the
  marker-named groups — liveness is judged at the GROUP level (a dead
  leader with live grandchildren stays reapable), a live pid no longer
  leading its own group is refused as recycled, and a pid the markers do
  not name is refused whatever its process name. The reaper does not check
  that the dispatcher is dead — verify that first; a live dispatcher's
  running units are equally marker-named.
- **Each spawned unit opens an executor-progress row.** Before the spawn,
  dispatch opens an `omh_executor_progress_binding/v1` on the unit's run
  (`target_type: run, target_id: <run_ref>`) tagged `delivery.source:
  fanout_dispatch`, reports an `executor_dispatched` event carrying the
  unit's title and its routed (or preference-filled) model, and updates the
  binding's pid once the real spawn hands one back — the same seam the
  inflight marker above uses. On exit it reports `executor_completed` or
  `executor_failed`, carrying whatever tokens/cost the spawned CLI's own
  stdout reported (`unit_telemetry`, never estimated) and closing the
  binding, which is what stops the row — a closed binding drops out of the
  HUD's active-executor projection on the next read. The HUD reader labels
  these rows `(<executor>/maestro <model>)`, alongside Hermes-native
  delegate_task rows, because a fanout unit IS the Maestro lane spawning an
  external CLI directly, and derives the row's `elapsed_seconds` from the
  binding's own opened timestamp against wall-clock now so a live row shows
  real running time instead of the renderers' snapshot-age fallback. Cost is
  NOT a live figure for this lane: the spawned CLI reports it only in its
  terminal result object, so `cost_usd` never has a value until the unit's
  binding closes on exit, and a closed binding drops out of the active-row
  projection before the next read — a finished unit's cost still surfaces
  wherever closed rows are reported (the dispatch summary, `omh coding
  fanout brief`), just never on a still-running row. Every write here is
  best-effort: an `ExecutorProgressError` or `OSError` never blocks or fails
  the dispatch, the same rule the inflight marker already holds; the binding
  now opens and closes inside the same `try`/`finally` so a Ctrl-C or other
  interruption during the spawn cannot orphan a live row with no closer.
- **Spawnability is data.** `DISPATCH_COMMAND_TEMPLATES` in
  `src/coding/fanout_dispatch.py` maps profiles with a local headless CLI to
  fixed argv templates — currently codex (`codex exec`), claude-code
  (`claude -p`), and `pi-family-runtime`. The pi-family runtime's host CLI is
  DETECTED at dispatch/readiness time in the fixed host-candidate order declared
  in `src/coding/fanout_dispatch.py` — first on PATH wins, no personal stack is
  hardcoded, and the selected host is visible in the planned argv and the probed
  command. The pi fork host comes after pi and its distribution host and
  before opencode; its argv has no permission preset (that host has none, and
  its default approval mode applies) and puts the prompt after `--`. The
  pi-family surface was validated in a live bridge dispatch; the
  opencode template is prepared from its verified flags and validates on first
  live dispatch (claude-template precedent). Beyond that table, spawnability
  is also operator data: an executor declared in
  `<omh_home>/routing/executors.toml`, or one of the ten presets opted in with
  `omh coding executors add`, is spawned from its declared argv with the same
  lane guarantees (see **Your own harness**). The presets are marked
  unvalidated until a live dispatch. Built-in profiles without a template
  (hermes, omx/omc runtimes, generic, unassigned) and any owner with no
  declared executor are reported `unsupported_for_local_dispatch` with the unit
  handoff as a prepared-prompt fallback — no profile is privileged.
- **Bridge dispatch is a separate axis from chat prompt-handoff.** Chat
  surfaces keep their prompt-only semantics for prompt-only profiles (a
  `coding_prompt_handoff/v1` record stays `dispatchable: false` no matter
  what the bridge can do); the bridge — `omh coding fanout dispatch` for a
  multi-unit split, `omh coding run` for one unit — is an operator-invoked
  command on a different surface, and it is what actually spawns
  claude-code, not the chat-prepared record.
- **Goal integrity.** `--goal-file` must hash to the digest frozen in the
  contract; a diverged goal is refused.
- **Safety-profile integrity.** The contract also freezes the
  `safety_profile_revision` it was prepared under. Dispatch re-checks it beside
  the goal digest, before discovery, readiness probing, any spawn, and any
  write; a drifted or unprovable profile is refused and the contract must be
  re-prepared. Legacy v1 migration preserves an absent revision as "not gated"
  in the resulting v2 contract; v1 itself never dispatches.
- **Owner-readiness integrity.** Each unit's owner is rechecked immediately
  before its handoff. A stored readiness observation counts only while it is
  still fresh and still bound to the same profile, tool, permission profile,
  and workspace; a decision that no longer describes this machine reads
  `stale`, never `ready`. The unit then comes back `executor_not_ready`
  carrying `pre_handoff_repair_card/v1`, which names the prerequisite that
  moved and the commands that confirm it. Dispatch never re-probes on its own:
  `omh coding executor-readiness --executor <profile> --force` is the only
  thing that replaces a stale observation.
- **Worktrees.** One per unit at `<repo>-fanout-<unit>` on branch
  `agent/<unit>`, all branched from one SHA resolved at dispatch start
  (`--base-ref`, default HEAD). Pre-existing paths or branches are errors,
  never silently reused. Worktrees are never auto-deleted; reconcile with
  `git worktree list`.
- **Evidence.** Each dispatched unit gets a run named by its `run_ref`;
  spawn and exit are recorded as journal observations
  (`worker_dispatch`/`worker_result`, canonicalized to
  `executor_dispatch_observed`/`executor_result_observed`).
- **Executable verification (opt-in).** A unit may declare
  `verification_commands: [...]` beside its prose `integration_checks`. The
  field is optional and additive — a unit that declares none carries no key and
  its contract stays byte-identical to one frozen before the field existed. At
  freeze time each command is bounded (at most 8 per unit, 240 UTF-8 bytes each), may
  not be blank, and is split with `shlex` so a command no dispatcher could run
  is refused while the operator is still holding it. Leading `NAME=VALUE`
  tokens become environment overrides (this repo's own gate is spelled
  `PYTHONPATH=tests uv run ...`); everything after them is an argv run with
  `shell=False`. An unquoted shell operator (`&&`, `||`, `|`, `;`, `&`, `>`,
  `<`, `$(`, a backtick) would therefore reach the program as a literal
  argument and the check could never pass, so freeze (and `fanout validate`)
  refuses it and names both fixes: declare each step as its own command, or
  wrap the line in a shell explicitly (`sh -c "test -f X && grep -q Y X"`).
  Operator characters inside quotes (`grep -E 'a|b'`) are ordinary text. The
  same refusal covers `reproduction_command` and `task_linked_test_runner`,
  and a contract frozen before it existed has such a check refused unrun, as
  `invalid verification command`, rather than run and misreported.
  `omh coding fanout dispatch --run-verification` — explicit, never on by
  default — runs those commands with `cwd` set to the unit's own worktree,
  after that unit's process exited 0 *and* its sidecar validated, with a
  10-minute ceiling per command. Each command becomes a check row omh both
  reported and observed (`reported_by`/`observed_by: dispatcher`,
  `observation_source: dispatch_verification`), validated through the same
  `fanout_unit_result/v1` gate every executor-written row goes through. Only
  when every command passes does dispatch append the unit's
  `unit_verification_observed` journal event, which is what flips that rung of
  the ladder — the semantics are unchanged, the observation is simply one omh
  made itself instead of one a human recorded with `omh runtime observe`. Any
  failure appends nothing, leaves the unit short of `integration_ready`, and is
  reported in `verification_failures` with the exit code and a bounded output
  tail. A command that cannot start is a failed check, never a failed dispatch.
  A unit that ends with `unit_state_reason: verification_failed` makes the
  batch exit 1, the same code as a failed unit, even though its process exited
  0 and it carries no `failure_kind`. A unit whose process exited 0 with a
  validated result but whose verification was never observed (none declared,
  or `--run-verification` not given) ends `unit_state: unverified` with
  `unit_state_reason: verification_not_observed`: nothing ran and failed, so
  it is not `failed`, and nothing was verified, so it is not `verified` either.
  A stored pass counts while the contract is the same and the commit to
  dispatch on descends from the one the pass was made for, so merging a unit
  keeps its pass. After another check, on a base that does not descend, or when
  git gives no answer, the next dispatch stores the unit as `unverified` with
  `unit_state_reason: verified_for_another_contract_or_base`, and it is no
  longer ready. `omh coding fanout status` reads the same stored rows.
  Under `--dry-run` the flag only names the commands in
  `planned_verification_commands`. This runs inside the same sanctioned
  dispatch bridge as the unit spawns themselves: still operator-invoked, still
  local, still no merge and no network from omh.
- **Task-linked postconditions (opt-in).** Declared commands say what the
  operator chose to check, and nothing ties them to the task: a compile pass
  and a few same-package modules pass whether or not the change is right. A
  unit may also declare `task_linked_test_runner`, a command prefix such as
  `PYTHONPATH=tests python -m unittest` (at most 200 UTF-8 bytes, parsed at freeze
  like any verification command). The frozen unit carries it, and its prose
  "unit tests covering the unit's file_scope pass" check becomes a criterion
  naming the runner and the rule. Under `--run-verification`, after the
  producer HEAD is observed clean, dispatch reads the committed diff between
  the base and that HEAD itself (never the executor's own `changed_paths`),
  builds the local codegraph over the unit worktree, and selects every test
  module that **directly** imports a changed file, plus any changed test
  module (`omh codegraph tests --changed` entries at distance 0 or 1 — the
  whole reverse closure of a core module reaches most of a suite). The runner
  plus those paths joins the unit's checks as one more dispatcher-observed
  command, so its exit status moves the same ladder: a failure appends no
  `unit_verification_observed` event, and the unit records `unit_state:
  failed` with `unit_state_reason: verification_failed` (a check that ran and
  failed, as opposed to `verification_not_observed`). The resolved selection
  rides the unit record as `task_linked_postcondition`
  (`task_linked_postcondition/v1`, with `status` `tests_selected`,
  `no_reachable_tests`, or `not_resolved`). A change no test imports adds no
  command and leaves the declared checks to decide; a diff or codegraph the
  dispatcher cannot read fails closed with nothing run. A failed
  postcondition is reported; whether the dispatcher itself makes the next
  attempt is the unit's declared repair budget (below).
- **Reproduction hold (opt-in by declaration).** A split is debugging-shaped
  when, and only when, it declares a unit with `kind: "reproduction"`; the
  request text is never read to decide it. That unit also declares
  `reproduction_command` (bounded and parsed at freeze like a verification
  command), and its frozen first check becomes "`<command>` exits nonzero: it
  reproduces the reported failure before any fix". Every other unit in the
  split must reach a reproduction unit through `depends_on`, directly or
  through another unit, or the freeze is refused — so no edit unit can be
  admitted unheld. Under `--run-verification`, after the reproduction unit
  exited 0 with a validated sidecar, the dispatcher runs the command itself in
  that unit's worktree (`shell=False`, same environment policy and ceiling) and
  records a `reproduction` receipt (`fanout_reproduction/v1`) on the unit:
  `failure_reproduced` for an observed nonzero exit, `not_reproduced` for an
  observed exit 0, or `not_observed` with a reason (`dry_run`,
  `verification_not_requested`, `unit_not_completed`, or `command_<reason>` for
  a command that could not start or timed out — a hang is not a
  reproduction). Only `failure_reproduced` with `observed_by: dispatcher`
  releases the hold; every other receipt blocks the dependents as
  `blocked_by_dependency` with `blocked_reasons: {<unit>:
  "reproduction_not_observed"}`, and a dry run shows them held the same way.
  An observed exit 0 means the failure did not reproduce, so a fix would be
  verified against nothing: dispatch holds the edit units, names the receipt,
  and leaves the next step — a corrected reproduction or a revised split — to
  the operator. The reproduced failure is the unit's success, so it never
  rides the check rows whose failure moves the ladder. Both observed outcomes
  are journaled as `reproduction_failure_observed` (`observed` or
  `not_observed`), and a later dispatch that skips the already-completed
  reproduction unit reads the latest one instead of re-running it. A split
  with no reproduction unit carries none of these keys and admits exactly as
  before.
- **Repair loop (opt-in per unit).** A unit may declare
  `max_repair_attempts` (an integer from 0 to 3; 0 or absent means off, and
  the frozen unit then carries no key, so the contract is byte-identical to one
  frozen before the field existed). A budget above 0 needs a check the
  dispatcher can run — `verification_commands`, `verification_checks`, or
  `task_linked_test_runner` — or the freeze is refused. Under
  `--run-verification`, when the dispatcher itself ran the unit's checks and
  saw one exit nonzero (a declared command or the task-linked postcondition),
  it re-dispatches the same executor in the **same worktree and branch** —
  no reset, prior commits kept — with the unchanged unit prompt plus a
  bounded `[Repair attempt]` section: the attempt number, the budget, and each
  failing check's command, exit code, and failure kind. No output text rides
  it; the executor re-runs the commands itself. The loop stops on exactly two
  criteria read from record fields: every check observed passing (the unit
  reaches `verified` and the ordinary ladder decides `integration_ready`), or
  the budget spent, which records the unit `blocked` with `blocked_reason:
  repair_budget_exhausted` and the last failing check as `{command,
  exit_code, observed_at}`; `unit_state` stays `failed` with `unit_state_reason:
  repair_budget_exhausted`, and the batch exits 1. A repair whose worktree
  has vanished stops the same way with `repair_worktree_missing` (nothing is
  rebuilt from base, nothing spawns). Anything else is not a trigger and stops
  the loop as `not_repairable`, leaving the unit's existing state to speak: a
  check that timed out or could not start, an unresolved task-linked
  postcondition, a process failure, an invalid result, an executor's own claim
  that its checks passed (only `observed_by: dispatcher` rows count), and a
  reproduction unit's expected nonzero exit (it rides its receipt, never a
  check row). Plan rows recorded `skipped` — blocked behind a failed
  dependency or deferred behind the fan-in — never ran and neither trigger nor
  block a repair. Failing checks pair to their captured exits on the full
  command; only the journal and brief copies are cut to 512 chars, so a long
  task-linked command still triggers. Each repair spawn journals
  `repair_attempt_started` before it starts and each observed verdict
  `repair_attempt_observed` (`observed` passed, `failed` still failing,
  `blocked` stopped, with `repair_stop_reason`), both carrying
  `repair_attempt` and the failing checks. A refusal before the spawn and a
  spawn the dispatcher's interrupt killed record no verdict, so the attempt
  that started stays counted and the loop stays pending. The count is read
  back from the journal, so a later dispatch continues it and never resets it:
  a unit an earlier dispatch left pending (checks failing, budget left — for
  example an interrupted batch) is dispatched again as its next repair rather
  than skipped as `already_completed`, and one already blocked spawns nothing
  and still reports `blocked`. Every dispatch of a unit, with or
  without a repair budget, runs under an OS lock on that unit, taken without
  waiting, so a second concurrent dispatch skips it as `repair_in_flight` instead of numbering the same attempt or
  running a second executor in the worktree; a dispatcher that dies releases
  the lock. A dispatch that skipped a unit this way spawned nothing for it and
  exits 75 (`EX_TEMPFAIL`, retry later), even when its other units completed;
  any failed or blocked unit outranks it and the batch exits 1, and an
  interrupt still exits 130. The exit code reflects only the units this dispatch selected: a
  selected unit that ends blocked (including one skipped because an earlier
  dispatch blocked it) exits 1, while an unselected unit's blocked history is
  still carried on its record for `show` and `brief` and does not set the
  code. The unit record carries `repair`
  (`fanout_unit_repair/v1`: `attempts_used`, `max_repair_attempts`,
  `attempts` as `{attempt, started_at, check}`, `status`, `stop_reason`);
  `omh coding fanout show` projects the same block from the journal and
  `omh coding fanout brief` renders `repair <used>/<max> <status>
  (<stop_reason>)`. Dispatch never merges, and a repaired unit is no more
  verified than one that passed first time.
- **Verification plans, tiers, and receipts (opt-in).** Beside bare
  `verification_commands`, a unit may declare `verification_checks` — the
  additive, structured sibling (declare one or the other, never both; the
  command list is then derived from the checks). Each check names its
  `command` plus optional `id`, `tier` (`unit` default, or `integration`),
  `safety` (`stateful` default, or `read_only`), `resource_class`
  (a validated lowercase resource name such as `local_cpu`, `shared_repo`, or
  `postgres-acceptance`; equal stateful names serialize),
  `claim_scope` (closed and tier-bound: `unit_verification` or
  `integrated_verification`), `depends_on` (sibling check ids; unknown, self,
  or cyclic references are refused at freeze), and `timeout` (an integer that
  may only narrow the 600s ceiling). Declared
  checks compile to a `verification_plan/v1`: typed nodes with stable ids,
  executor-neutral, identical in every lane. At dispatch, read-only
  unit-tier checks run as a bounded parallel wave whose width is the same
  policy-resolved concurrency the unit pool runs with — never a new
  unbounded pool. One dispatch-scoped execution gate is shared by every unit
  plan and the post-integration wave, so concurrent units cannot multiply that
  width; `stateful` checks serialize on their resource class even across plans,
  and a check starts only after every check it depends on has passed. A failed
  check blocks its dependents (recorded `skipped`, never run) while unrelated
  checks finish. Integration-tier checks hold until every selected and actually
  produced lane has passed unit-tier verification (or intentionally declared
  none) **and** the caller supplies one clean, exact integrated checkout with
  `--integration-worktree <path> --integration-revision <HEAD^{tree}>`.
  After each executor exits, dispatch itself proves the producer worktree is
  clean, resolves canonical `git rev-parse HEAD`, and requires exact full-SHA
  equality with the sidecar before recording producer evidence. It ancestry
  checks that dispatcher-observed SHA against the integrated checkout; a
  forged base sidecar, a dirty producer, or a clean base that omits a producer
  commit stays HOLD. Unselected lanes never participate in partial-dispatch
  fan-in. Fan-in alone never claims integration. The full gate then runs once
  against that supplied tree, never a producer worktree. This is an explicit
  two-stage flow: producer checks first in their own worktrees, then one broad
  gate in the caller-supplied integrated checkout. Every executed check files an immutable
  `verification_receipt/v1` under `~/.omh/coding/verification-receipts/`,
  keyed by repository/worktree identity + exact revision (the worktree's
  tree hash) + normalized argv + toolchain/config digest (executable bytes,
  the exact structured-check execution environment, and relevant lock/config
  files) + claim scope. Structured checks inherit only a closed non-secret
  runtime/platform/temp/CI/fanout-lineage environment; any additional value
  must be declared explicitly. A secret-shaped declared override
  (`*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `*_KEY`, `*_PIN`, credential, or auth
  name) still reaches that check but disables receipt reuse entirely: the
  check runs fresh and files no receipt, so no persisted key supports offline
  value guessing. Metadata-free legacy commands keep their historical full
  environment. Non-secret environment values remain exact invalidators. Receipt filenames accept only
  64 lowercase hexadecimal characters and every load, store, and lock proves
  the non-symlink destination remains beneath the receipt directory. Dirty or
  untracked worktrees produce no reusable revision evidence. Any key
  component changing — a new revision, one argv token, an env override, a
  lockfile, claim scope, tier, dependency edge, safety, resource class, or
  timeout — is a different receipt, never a mutation:
  cached evidence cannot cross revisions and cannot be silently upgraded to
  a broader claim. Two consumers resolving the same key share one process
  and one receipt; the second consumer's row carries `reused: true` and a
  `verification_receipt:<key>` ref. Receipts retain metadata only (key,
  check id, timestamps, duration, status, revision, dependency ids, claim
  scope) — never command text, env values, or command output; failure detail
  stays behind the bounded-tail-plus-spill path. A missing, stale, or
  scope-insufficient receipt is treated as missing evidence: the aggregate
  appends `unit_verification_observed` only when every check holds fresh or
  reused in-scope passing evidence, exactly the HOLD semantics a failure has
  always had. **Migration:** contracts without `verification_checks` are
  untouched — they freeze byte-identically, run the legacy serial loop in
  declared order, and produce the same rows and journal event as before.
- **Dependency bar.** A satisfied dependency means only that the owner agent
  process exited 0. It is not verified, reviewed, or correct work. Failed
  units block their dependents, never their independents.
- **Frozen capability evidence.** Newly prepared assigned-owner handoffs carry
  `fanout_contract/v2` plus
  `executor_capability_snapshot_policy: frozen_required`. Dispatch validates
  `unit.owner`, `handoff.executor_target`, and the snapshot executor before
  readiness or spawn. Missing, malformed, or mismatched evidence returns
  `capability_snapshot_invalid`; that status blocks dependent units and is
  projected as blocked work on the coordination board. Legacy contracts
  under `fanout_contract/v1` must first be upgraded with the operator command
  `omh coding fanout migrate-legacy <fanout-id>`. Migration resolves and
  freezes one capability snapshot per assigned owner, writes v2 plus closed
  provenance, and only then permits dispatch; v1 never dispatches directly.
  If the pre-upgrade artifact has no provenance sidecar, the first migration
  call is a dry preview that prints its exact SHA-256 and a confirmation
  command. Existing sidecars are validated before migration, so a drifted
  legacy payload is never silently re-blessed.
- **Media and document inputs.** A unit that hands the owner more than text
  declares it: `input_representation` is one value or a list drawn from
  `raw_media:<modality>` and `local_file_reference:<modality>` (modalities
  `image`, `audio`, `video`, `document` — a PDF, DOCX, PPTX, or other office
  file is `document`), or the text forms `extracted_text`, `ocr_output`,
  `transcript`, and `normalized_other`. A fanout unit carries exactly what
  its contract declares: the operator writes `input_representation` on the
  unit, and no fanout path derives it from a message (the chat surfaces
  derive their own declaration from attachment names and media types; see
  `docs/DELEGATION_FIRST_COMPLETENESS.md`). It is never inferred from task
  prose, and omh never reads the file. Each
  media modality maps to one capability row (`input_modality_document` for a
  document) that the frozen snapshot must carry as `host_observed`, fresh,
  and scoped to the unit's exact provider, wire model, and endpoint mode.
  Prepare freezes an `executor_modality_decision/v1` on the handoff, and
  dispatch rebuilds it before readiness or spawn: a unit with no resolved
  provider and wire model returns `route_unresolved` (evidence is scoped to
  an exact route, so with none there is nothing a snapshot could match); a
  missing, stale, or differently-routed row returns `modality_unknown`; a
  fresh `unavailable` row returns `modality_unsupported`; and `ocr_output` or
  `transcript` without an observed transformation returns
  `modality_transformation_unobserved`. Every refusal carries a
  `remaining_user_action` and an `alternative_representations` list naming
  what unblocks it without changing owner — for a document, `extracted_text`
  (text Hermes already read out of the file, for example with its `read_file`
  tool) or `ocr_output` with an observed OCR transformation; for an image,
  `ocr_output`; for audio or video, `transcript`. Image evidence never stands
  in for document evidence, and the same sentence holds for every executor.
  A unit any of these gates refuses is a failed unit: its row carries
  `failure_kind: capability_gate` beside the status and reason (the same way
  a workspace-blocked spawn carries `workspace_blocked`), so a batch the gate
  refused entirely exits non-zero instead of reporting success, and the
  cause-specific recovery table below offers
  `record_capability_evidence_then_redispatch` for it.
- **Local trust boundary.** Contract provenance detects accidental or partial
  local drift. It is not authentication against a process or operator that can
  rewrite both the contract and its provenance under OMH home; such a writer
  already controls this local execution surface. No OMH claim relies on the
  digest as a secret, signature, or remote attestation.
- **Blocked-by-design cascades.** An `unsupported_for_local_dispatch`,
  `executor_not_ready`, `capability_snapshot_invalid`, or
  `model_choice_required` dependency (a frozen
  route that reserves the model choice is never dispatched on the silent
  executor default — re-prepare the unit with a declared model or a
  resolvable role) also blocks its dependents — dependents must
  never build on an unstarted base. Recovery: complete that unit manually (or
  via its owner's own tooling), record its observed result on the unit's
  `run_ref` run, then re-run `dispatch --unit <dependent>`; completed units
  satisfy dependencies even when not re-selected. Blocked entries carry a
  `blocked_on` list naming the offending units.
- **First-use validation note.** `codex exec` has in-repo precedent. The
  claude template was validated in a live dispatch (2026-07): `acceptEdits`
  alone let the agent create files but blocked the requested `git commit`,
  so the template additionally grants `--allowedTools
  "Bash(git add:*),Bash(git commit:*)"` — exactly those two git verbs,
  nothing broader. The pi-family template was validated in a live bridge
  dispatch (2026-07): a routed unit spawned non-interactively via
  `--print --no-session`, the `workspace` permission preset allowed file
  creation plus the exact `git add`/`git commit` the unit prompt asks for
  (the unit completed with a real commit inside its isolated worktree, no
  interactive prompt), and a missing provider key and an inactive plan each
  surfaced as a clean exit-1 failure with bounded output (feeding the usual
  limit-signal path). Template drift
  in any CLI surfaces as a clean readiness or exit-code failure recorded as
  observed evidence, and the fix is a one-line data edit in
  `DISPATCH_COMMAND_TEMPLATES`.
- **Model routing.** A unit may declare `model`, `reasoning_effort`, and/or
  `role` (brain, implementation, design_visual, review, docs, research —
  research is the read-only investigation lane). Research units may also
  declare `depth` (shallow | standard | deep) — an explicit dial, never
  inferred from text, matching the surveyed autorouting consensus:
  standard is the default chain, shallow swaps in the declared fast-tier
  sweep, deep swaps in the declared frontier-tier chain (locally-derived
  catalogs source these from the user's own quick and deep/ultrabrain
  categories), and the swap (or the reason none happened) is recorded in
  `attempted[]`. Requested model/effort still always win. Prepare embeds
  the resolved `coding_model_route/v2` in the unit handoff, and dispatch
  turns it into argv fragments (`codex --model … --config
  model_reasoning_effort=…`; `claude --model … --effort …`). Resolution is a
  four-stage pure pipeline — requested model > role chain head > chain gap
  (explicit choice) > executor default — and every route records its
  `provenance` plus a per-stage `attempted[]` trail. Roles resolve against
  ordered per-profile chains (`ROLE_MODEL_CHAINS`); entries after the
  selected head are prepared next-candidate advice — omh never retries or
  switches models itself. A requested reasoning effort that a catalog-known
  model does not support steps down an ordered effort ladder with a typed
  `effort_change` record; for models the catalog has not met the request
  passes through untouched (the catalog is a default candidate list, not an
  allowlist, and it never adjudicates a model it does not know). No route
  means the argv stays byte-identical to the base template *unless* the
  operator's dispatch-model preference fills the gap (below); with neither, the
  executor CLI default model applies. Model availability and entitlement are
  provider truth; a routed model that the CLI rejects surfaces as a normal
  observed exit failure. `omh coding model-route` previews a single route;
  `omh coding model-route --explain` renders the full profile × role
  resolution matrix with chains and provenance. Contracts frozen before the
  v2 bump may embed `coding_model_route/v1` routes — they are read verbatim
  (the brief annotates them `[schema v1]`), never rewritten.
- **Dispatch-model preference (fallback only).** `<omh_home>/routing/dispatch-models.json`
  (`omh_dispatch_model_preferences/v1`, `{"schema_version": ..., "profiles": {"codex": "...", "claude-code": "..."}}`)
  names a per-owner `--model` value dispatch uses only when a unit's prepared
  handoff routed no model at all — it never overrides a resolved
  `coding_model_route/v2`/`v1`, and a frozen `choice_required` route still
  fails closed before this is ever read. Full precedence for `omh coding
  run`: its own `--model` flag > a routed handoff model > this preference
  file > the executor CLI's own default. Editing the JSON file directly is
  the supported surface; there is no dedicated CLI editor. No profile ships a
  default: a model an account is not entitled to is an observed exit failure
  with no fallback walk, so an unset entry — meaning the spawned CLI's own
  default — is the out-of-the-box behavior for every profile, including
  `claude-code`. **Recommended**, not shipped: an operator who wants the
  strongest claude-code tier and knows their account carries it can set
  `"claude-code": "opus"` themselves (this codebase's own model-family alias
  set, `_CLAUDE_TIER_ALIASES` in `src/coding/model_routing.py`, recognizes
  `opus` as a claude-family model id). The alias tracks the provider's
  recommended Opus. Use [Claude Code v2.1.354 or later](https://code.claude.com/docs/en/model-config)
  for Opus 5.6 and Sonnet 5.6. Pin `claude-opus-5-6` to request that exact
  generation. `omh model-chains provider subscription claude-code` writes the
  first model in the Maestro Claude chain, only when no preference exists. Since 2026-12-22 the chain is
  `claude-opus-5-6`, then `claude-fable-5-2`, then `opus`. The
  Fable entry needs Claude Code v2.1.290 or later, observed 2026-11-10). The
  preference has no fallback walk, so an account that does not serve the
  pinned id changes the entry to `opus`. `codex` has no
  recommended value either (no local `codex` CLI in this repo to confirm its
  `--model` value space against). An operator profile entry, including an
  explicit empty string, always overrides an unset default.
- **Category-maestro (operator category chains).** The Hermes-native
  delegation lane routes per work category through an editable mixture
  (`omh model-chains`); `<omh_home>/routing/category-maestro.json`
  (`omh_category_maestro/v1`) is the same dial for the Maestro lane. It
  overrides individual categories of the built-in category → model table for
  the dispatchable profiles (`codex`, `claude-code`); unmentioned categories
  keep the built-in chain, and the merged table feeds every path that
  consults categories — a unit's explicit `category` (ulw-\* aliases
  accepted), role chains, the research `depth` dial, and the task `scale`
  dial. A route resolved against the merged table records
  `catalog_kind: "operator_category_config"` plus the config's fingerprint,
  so a frozen contract names the exact basis it was resolved from; the
  file's presence is the opt-in, and codex/claude-only contracts stay
  byte-identical across machines that have not created it. The built-in
  `codex` table names `gpt-6.2-sol` in every category GPT-6.3 Astra does not
  head (`gpt-6.3-astra` replaced `gpt-6.2-astra` on 2026-12-12; OpenAI
  announced a staged Codex rollout for 6.3 Astra without a separate Codex
  ladder or minimum client version, while Codex CLI 0.169.0's served model
  catalog lists `gpt-6.2-sol` with no minimum version, read 2026-11-18), so
  run a Codex CLI whose catalog lists them, or override
  those rows. Edit it with
  `omh coding category-maestro set <profile> <category> <model[:effort]>...`
  (the tail after the last colon is the effort only when it is a known level
  — off/minimal/low/medium/high/xhigh/max/auto — so colon-tagged model ids
  like `qwen2.5-coder:7b` stay intact) or walk it guided with
  `omh coding category-maestro interview` (non-terminal callers get the scriptable path
  named instead of a hanging prompt), inspect the effective table with
  `omh coding category-maestro show` (operator overrides are marked, invalid
  config pieces are named, a broken file reads as absent and never blocks a
  dispatch), and restore a built-in chain with
  `omh coding category-maestro clear <profile> <category>`. `omh coding run
  --category <category>` routes one run through the same table; an explicit
  `--model` still wins (requested > chain head). A DAG export passes the
  node's category via `--category` for a single node or the `category` field
  in the units file for a larger batch. Catalogless profiles are
  deliberately not configurable here — the local-inventory catalog remains
  their single override source, so "which basis resolved this route" always
  has one answer.
- **Identity profiles (explicit prompt + chain).** A unit's optional
  `identity` field (token `[a-z0-9_-]{1,64}`; `omh coding run --identity`,
  `model-route --identity`, `delegate --identity` for one run) names an entry
  of `<omh_home>/routing/identities.json` (`omh_identity_profiles/v1`; schema,
  marker, and precedence in `docs/INSTALLATION.md`). The identity chain sits
  below an explicit `--model`/unit `model` and above category, role, depth and
  scale. The frozen `handoff.model_route` carries `identity_id`,
  `identity_fingerprint`, `catalog_kind: "user_identity_config"` and
  `provenance: "identity_chain_head"`, never the prompt, and a spawned agent
  CLI does not receive the identity prompt. A malformed `identity` name fails
  at freeze; an unknown one resolves `unknown` in `attempted[]` with no
  silent switch to another identity. Editing `identities.json` after prepare
  surfaces as a `config_fingerprint` note with `match: false` at dispatch.
- **Request complexity (advisory).** `omh coding complexity "<request>"`
  scores a request deterministically — no model, no network — and returns a
  tier (`light` / `standard` / `deep`) with every contributing signal named,
  weighted, and carrying its own evidence. The score is exactly the sum of the
  listed signals, so a tier is always explainable from the payload alone.
  Signals: `architecture_keywords` (+3), `impact_system_wide` (+3),
  `subtasks_many` (+4), `exhaustive_search` (+4: "find every reference / all
  usages / every occurrence" reaches `standard` on its own, because recall is
  the whole task and the 2026-09-05 `live-model-tools` run showed the `quick`
  head tying the flagship on every class except that one), `risk_keywords`
  (+2), `debugging_keywords` (+2), `fanout_intent` (+2), `cross_file` (+2),
  `message_length` (+1/+2), `routed_skill_class` (+1/+2), and
  `simple_request` (−2, the only signal that subtracts). The tier names a model *class* — a `MODEL_CATEGORIES` member —
  which resolves through the user's own
  `<omh-home>/routing/model-chains.json` chains, so no model id is ever
  hardcoded; a class the user's chains do not cover is named as
  `class_not_in_chains` rather than substituted. `--model` / `--effort` record
  an explicit choice, which supersedes the recommendation (still printed, so
  what was set aside stays visible). The same two blocks
  (`request_complexity/v1` and `complexity_model_recommendation/v1`) ride every
  prepared handoff from `omh coding delegate`. This is a recommendation, never
  a route: the declared `role` / `depth` / `category` / `scale` dials that
  `resolve_model_route` reads stay declared by the caller, never inferred from
  phrasing.
- **Model inventory (reporting-only).** `omh coding model-inventory` reports
  which coding models the user has locally activated before any split or
  delegation is proposed: agent CLIs on PATH (codex, claude, opencode, gemini,
  grok, qwen), models named by the pi-family runtime's agent config (its path
  is declared in `src/coding/model_inventory.py`; model/variant/fallback ids
  only), opencode provider-config and auth provider key NAMES (presence-only,
  values never read), and the existing executor login markers. Every identifier
  passes the opaque-metadata shape gate; rejects are counted, never echoed, and
  unreadable sources report a status without a path. The payload aggregates
  models with their `model_family()` and ships static domain-affinity notes (for
  example X-platform data work favors the grok family) under their own claim
  boundary: editorial defaults, not observed capability, no routing effect. The
  inventory never enters a model route, a frozen contract, or persisted state —
  it is read-time advisory context for the operator or wrapper proposing a
  split. A compact hint (families present, model count, the full-report command)
  rides the choose-executor context automatically, so Hermes proposes owners
  from what the user actually has instead of asking blind.
- **Inventory-derived routing (fingerprint-recorded).** For profiles without a
  built-in model catalog, the command layer derives a `local_model_catalog/v1`
  from the observed inventory — today that means the pi-family runtime, whose
  role chains come from the user's own category config for that runtime (ordered
  category→role sources declared as data). Built-in catalogs always win; the
  derived catalog applies only to the profile it names; and it never gains
  effort authority (observed config variants are evidence of use, not of a
  model's effort vocabulary, so requested ladder efforts pass through
  untouched). A route resolved this way records
  `catalog_kind: "local_inventory"` plus a `catalog_fingerprint` (model-set
  digest, per-source statuses, observation time) so the frozen contract names
  the exact basis it was resolved from. At dispatch, units carrying a
  fingerprint gain an advisory `inventory_fingerprint` note comparing the frozen
  digest against the current one — a mismatch never blocks (the frozen contract
  stays the instruction; provider truth adjudicates), it only makes
  prepare-vs-dispatch skew visible. `omh coding model-route --from-inventory`
  previews these routes; fanout prepare consults the derived catalog
  automatically. A unit may additionally declare an explicit work `domain`
  (closed vocabulary riding the catalog payload — for example `x_platform_data`,
  whose affine family is grok): affine-family entries are stably moved to the
  front of the locally-derived chain, the reorder (or the reason none happened)
  is recorded in the route's `attempted[]` trail, and the declared domain rides
  the frozen route. Never a veto: every entry stays in the chain, built-in
  chains are never reordered (a domain there is recorded and explicitly
  skipped), a requested model still wins, and no text matching ever infers a
  domain.
- **Composer calibration.** The MAIN agent composing the split runs on
  whatever model the user configured (a claude-family fable/opus, a
  gpt-family sol/terra, a gemini, a kimi, ...), and each family fails
  composition differently. `omh coding composition-guide --model <id>`
  returns the discipline that agent applies to ITSELF while writing the
  split, the unit prompts, and the briefings — same family key set as the
  subagent calibrations (parity-gated), generic fallback for unmet
  families, selected by the composer's own model id (provider prefixes
  welcome).
- **Unit prompt protocol.** Every dispatched unit prompt carries a fixed
  verification discipline (`src/coding/unit_prompt_protocol.py`): the
  subagent first echoes the goal, its deliverable, and the numbered
  completion criteria back before any tool use (the brief outranks the
  repository's workflow rules, and only a brief that contradicts itself is
  stopped on and reported); "done" is pre-declared as numbered
  criteria derived from the frozen contract (boundary confinement, the
  unit's integration checks, committed work); and verification is
  mandatory-but-bounded — exactly one full pass is the floor, a finding
  blocks only when it violates a stated criterion, passing criteria are
  never re-verified, and a still-failing criterion is reported after two
  fix-and-verify cycles instead of looping. Review-role units add
  criterion-bound review with a two-round re-review cap. High-effort
  routes (high/xhigh/max) append a per-family calibration block countering
  over-verification inertia; unknown families get the generic block so no
  vendor carries richer guidance than another. One function,
  `assemble_unit_prompt` (`src/coding/unit_prompt_assembly.py`), builds the
  prompt as named blocks for every path: live dispatch (a repair brief, a
  parent decision, or a retry's fresh sidecar path is an argument, never an
  edit of the text), Hermes recovery (no sidecar contract, and edit-only:
  `EDIT_ONLY_OMITTED_BLOCKS` drops the verification pass, both commit
  instructions, and the request for a `fanout_unit_result/v1` record, because
  that child has file tools and nothing else), and the
  benchmark lanes. Prompts are subprocess argv, so the worst case is
  policy-gated in tests rather than trimmed at runtime:
  `UNIT_PROMPT_MAX_BYTES` for the dispatch prompt and
  `UNIT_PROMPT_APPEND_MAX_BYTES` for each redispatch section. That second
  ceiling is derived from the repair and clarification caps and covers a
  repair brief of up to about 10 KB for characters JSON doubles (`"`, `\`).
  Non-ASCII command text is covered too: the brief is written as UTF-8, not
  `\uXXXX` escapes, and each command copy is cut to 512 UTF-8 bytes at a
  character boundary, so no character set can exceed the `"` case. Each unit row
  records `unit_prompt`: the block names, byte size, and sha256 of the
  prompt the last attempt sent, never the text.
- **Telemetry.** Each dispatched unit records `started_at`, `finished_at`,
  and `duration_seconds`, and the full dispatch summary persists to
  `~/.omh/coding/fanout/<id>/dispatch_summary.json` (latest wins,
  metadata only, skipped on `--dry-run`).
- **Run journal and resume.** Alongside the summary, every non-dry-run
  dispatch writes `~/.omh/coding/fanout/<id>/run_journal.json`
  (`fanout_run_journal/v1`): one row per unit holding the terminal state it
  reached (`succeeded`, `failed`, `skipped_by_dependency`, `not_attempted`),
  the failure class read off the retry decision, the replay-safety verdict,
  and what it was blocked on. The write is temp-then-rename, so a dispatch
  interrupted mid-write leaves the previous journal intact rather than a
  truncated document. Passing it back as `omh coding fanout dispatch
  <id> --resume-journal <path>` re-dispatches only what is eligible: a unit
  that already succeeded is never re-run and still clears its dependents; a
  failure with no observed side effect is re-run; a failure that left changes
  in its worktree, wrote a result artifact, or could not be measured is
  **held**, with the reason named, and continued through the recovery record
  instead; and a dependent skipped behind a blocker is un-skipped exactly when
  that blocker is being attempted again. The plan is reported under the
  summary's `resume` key and per unit under `resume`, and a journal that
  cannot be read as this schema is refused with a `reason_code`
  (`journal_corrupt`, `journal_schema_unsupported`, `journal_fanout_mismatch`)
  rather than treated as an empty prior run. The resume decides eligibility
  only — it does not remove anything, so a unit whose earlier attempt left its
  worktree in place still meets the existing `worktree_path_already_exists`
  refusal until that worktree and branch are cleared by hand.
- **Failed-unit recovery.** A unit that exits non-zero — including a
  timeout — still owns its worktree, and whatever it wrote is the only
  thing between the operator and redoing the work. Before the summary
  reports the failure, dispatch measures that worktree against the
  dispatch base and attaches a `recovery` record to the unit result:
  `outcome` (`recovery_available`, `no_changes`, or `capture_failed`),
  the changed path count and names (capped, with `paths_truncated`),
  `lines_changed`, `diff_bytes`, `diff_sha256`, `recovery_ref`, and a
  `recover_with` command. Units whose outcome is `recovery_available` are
  rolled up in the summary's `recovery_available_units`, the counterpart
  to `integration_ready_units`, and `omh coding fanout brief` carries a compact
  `recovery` line per unit so the signal survives after the dispatch JSON
  scrolls past. The record also persists to
  `~/.omh/coding/fanout/<id>/recovery/<unit>.json`, byte-for-byte the same
  keys as the summary's copy.
  The probe runs `git add -N` in that unit's worktree first so files the
  unit *created* are measured too, and so the printed `recover_with`
  command produces a complete patch; it stages no content and makes no
  commit, and a `rev-parse --show-toplevel` check first proves the probe
  is standing in the unit's own worktree. If `add -N` fails, the outcome
  is `capture_failed` with `tracked_paths_seen` — never
  `recovery_available`, because a patch missing the created files is not
  the complete one the record advertises. Paths and the patch are both
  read as raw bytes, so a non-ASCII filename is recorded as written
  rather than mangled through the host locale. The record is metadata
  only — the diff is hashed for size and digest, then dropped, and never
  leaves the worktree.
  Lifecycle: any stored record is cleared before a unit re-runs, so one
  cannot outlive the worktree it points at; a unit that re-runs and
  succeeds ends with no record and drops out of the rollup; and a unit
  that could not re-run at all (`worktree_failed`) keeps the earlier
  record, because failing to start says nothing about what the last
  attempt left behind. Successful units are never probed: their work is
  reached by merging their branch, not by salvage. A failed probe
  degrades to `capture_failed` and never changes the unit's own result.
- **Limit signals.** A failed spawn whose bounded output matches a fixed,
  context-anchored limit-shape pattern (rate limit, usage limit, quota
  exceeded, HTTP 429, credits) is flagged `limit_shaped` with a pattern
  label; the last such failure per executor persists to
  `~/.omh/runtime/executor-limit-signals.json` (plus its transient `.lock`
  sibling) and surfaces as an advisory — with read-time `age_seconds` and
  a 6-hour `stale` marker — in `omh coding executor-readiness` and the
  choose-executor context, where candidates rank logged-in/no-fresh-limit
  first without ever removing an option. A later successful dispatch to
  the same executor clears its signal. Only the boolean and label persist
  — never the matched text, and stderr is matched in memory only.
- **Data boundary.** The #801 limits split three ways and this lane sits on
  the honest side of the split. `workspace_root_claim`,
  `prohibited_data_class`, and `declared_destination` are
  `refused_before_handoff`: omh declines to prepare the artifact at all, so
  they hold identically on every host and a dispatched unit can never be handed
  a target, a data class, or a destination that was refused upstream.
  `runtime_filesystem_confinement` and `runtime_network_confinement` are
  `host_confinement`. Dispatch runs the owner CLI and its verification
  commands under an OS write fence (`sandbox-exec` on macOS, a trusted `bwrap`
  on Linux) and reports it only when that run's own probe wrote inside the
  unit worktree and the owner's state and was refused outside them. A host
  with no backend, or whose probe fails, has no fence to offer, and the unit
  is refused before it spawns: `worktree_failed` with `reason_code:
  filesystem_confinement_unavailable`, `failure_kind: workspace_blocked`, the
  receipt's own `reason_code` in the reason, and a non-zero exit (#1982). A
  declared check, a reproduction command and an integration check on such a
  host are failed checks that did not run. `--allow-unconfined` on `omh coding
  fanout dispatch` or `omh coding run` is the operator's explicit consent to
  run them anyway with the operator's full write access; the receipt then
  carries `unconfined_opt_in: true` and the summary lists the unit under
  `unconfined_units`. Reads and network stay open, so the network row keeps
  naming its blocker. On Linux the fence is the host tree mounted read-only with the
  worktree and owner state bound writable, toolchain `TMPDIR` redirected into
  the worktree's ignored `.omh/confinement-tmp`, and the per-user runtime
  directory (`/run/user/<uid>`, which holds the session bus) replaced by an
  empty read-only mount **when that directory exists** — bwrap cannot create a
  mount point on the read-only root, so a host without it is fenced without
  that cover, and the run's own `probe.command` in the receipt is what says
  which it got. The mount exists because a socket on a read-only mount still
  lets a confined process ask a host service, such as `systemd-run --user`, to
  write for it.

  A unit in a linked worktree also gets the git paths a commit on its own
  branch writes: its per-worktree gitdir, `objects`, the `agent` namespace
  under `refs/heads` and `logs/refs/heads`, and `lfs`, which the git-lfs
  clean filter stages through on `git add`. They are added only
  when HEAD is the unit's own `agent/<unit>` branch and the worktree is a
  linked worktree of the dispatching repository reached without a symlink;
  otherwise none is added, the unit stays fenced and cannot commit, and the
  receipt's `git_roots_skip` names why. `hooks/`, `config`, `packed-refs` and
  every ref outside that namespace are not granted. What a unit can still do
  inside the granted roots is move a sibling `agent/*` ref and delete or
  replace objects, stored LFS objects included.

  A grant names a path, so the fence also has to survive the unit changing
  what that path is. Two rules cover one run. Every write root and exact-file
  literal is resolved once, when the fence is prepared, and each command of
  the run reuses those paths: a symlink the unit plants later, at a literal's
  name or at a root the host has since removed, is not resolved into a grant
  on its target. On macOS each write root's own directory entry is also
  pinned (`deny file-write-unlink`), so the unit cannot move a root aside and
  leave a symlink for a later preparation to resolve. What stays open is that
  later preparation: a redispatch resolves again, so a literal replaced by a
  symlink, or a root that no longer exists recreated as one, is granted as
  its target on the next run. The Linux form of the swap is unmeasured: CI
  runners carry no bwrap.

  Git reads its configuration from the worktree it runs in, and a unit owns
  its worktree. So from the moment a unit's fence is prepared, the git calls
  the dispatcher itself makes in that worktree run inside the fence: the
  clean-HEAD observation, the changed-path listing for task-linked checks,
  the recovery capture, and the session workspace probes, the capacity
  lineage's included. Whatever such a call starts can write only where the
  unit already could. A call that cannot be placed in the fence is not run,
  and is reported as a failed read. The same holds for a check resolved after
  the fence was prepared, a reproduction or task-linked command: it is fenced
  by its own PATH, or reported as a failed check without running. When the
  fence carries no git paths, the recovery capture's `git add -N` is refused:
  an untouched worktree is still read as unchanged, from a status that writes
  nothing, and any other worktree is recorded as unmeasured, with a count of
  the tracked paths seen in place of the path list.

  A unit can point that configuration at programs of its own: its gitdir's
  `commondir` file names where git reads `config`, so a `core.fsmonitor`, a
  `core.hooksPath` or a filter driver the unit planted runs in any later git
  call there. Git that runs in such a worktree before or outside the unit's
  fence therefore runs inside a fence of its own, whose one write root is the
  worktree (#1999). That covers the claim and capacity-reuse probes of a
  reused worktree, `fanout status`'s workspace probe, and `--diagnostics`,
  which now materializes a revision with a fenced `git archive` extracted by
  the dispatcher rather than a `git worktree add` that ran the unit's
  post-checkout hook and smudge filters on the host. A reused worktree's
  workspace preflight waits for the unit's own fence, so a unit that
  redirected its git directory, and so lost its git paths, is blocked there
  with `git_index_write`. Where no fence can be proven these calls do not run
  without `--allow-unconfined`: dispatch refuses the reused worktree's unit
  as above, diagnostics are recorded as crashed, and `fanout status` reports
  the resume as `workspace_unfenced` (`fanout status --allow-unconfined`
  observes it anyway; wrapper status surfaces take no opt-in). The git-path
  decision itself still runs on the host, before any fence can exist; its
  `symbolic-ref` and `rev-parse` reads load no index and run no hook or
  filter, and `tests/test_fanout_host_git_outside_fence.py` pins that with
  the same plant. The Hermes recovery dispatch's commits (`symbolic-ref`,
  `status`, `add -A`, `commit`) and its checks run inside a fence prepared for
  the unit's worktree and branch the same way, and the lane refuses before the
  child starts when none can be proven; the Hermes child itself is not run
  inside it. Every one of these fenced dispatcher git calls, and the
  dispatcher's own git inside the unit's fence, runs with the network denied
  (Seatbelt, or bwrap `--unshare-net`) and only `PATH`, `HOME`,
  `XDG_CONFIG_HOME`, the locale, the fence's own `TMPDIR` and git's
  no-prompt, no-optional-lock and no-lazy-fetch switches in its environment,
  so a planted program reads no credential and reaches no host (#2035). An
  unfenced run under `--allow-unconfined` gets the same environment, with the
  operator's temporary directory and, on Windows, the system and profile
  variables git needs; it keeps the network, having no fence to deny it.
  Checks the dispatcher runs for the unit keep the unit's network and
  environment.

  That cover is one socket, not the class. A read-only mount stops writes, not
  `connect()`, so any socket still reachable by a well-known path remains a way
  to ask another process to write outside the fence. A dispatching user in the
  `docker` group can reach `/run/docker.sock` and
  `docker run --rm -v /:/host … touch /host/…` writes anywhere as root, which
  is a wider hole than the `systemd-run` one this fence closes. The system bus
  at `/run/dbus/system_bus_socket` is bounded only by the host's polkit rules,
  and a broad-read fence also exposes `~/.Xauthority`, so an X11 socket is
  reachable with the cookie. Abstract-namespace unix sockets are scoped to the
  network namespace rather than the filesystem, so **no mount can hide them**
  and only `--unshare-net` would, which dispatch does not use because fanout
  needs the network. What does cut the environment-addressed half of this is
  `resolve_child_environment`, an allowlist that does not pass `DOCKER_HOST`,
  `DBUS_SESSION_BUS_ADDRESS`, `SSH_AUTH_SOCK`, `DISPLAY` or `XDG_RUNTIME_DIR`
  to the child. Treat the fence as confining the child's own writes, not as
  containing a child that is actively trying to escape on a host where those
  sockets are reachable.

  **Windows has no backend, and that is a measured answer** (#1357). The two
  native mechanisms that could draw "writes outside the unit root fail, reads
  are unrestricted" without a dependency were both built with `ctypes` and run
  on the GitHub-hosted Windows runner (elevated, 2026-10-01). Each fails the
  contract, on a different side:

  - A **write-restricted token** (`CreateRestrictedToken` with
    `WRITE_RESTRICTED`, each write root granted to its own SID) draws the file
    boundary exactly. `python`, `git` and `node` start under it only when
    Everyone and RESTRICTED are in the restricting set as well; without them
    each exits `0xC0000142` during DLL initialization. With them, writes into
    the granted root succeeded and all fifteen other locations tried were
    refused: the profile, `AppData\Local`, `AppData\Roaming`,
    `AppData\LocalLow`, `%TEMP%` and a directory under it, `C:\Users\Public`,
    `ProgramData`, `C:\`, `D:\`, `C:\Windows\Temp`, `C:\Windows\Tasks`,
    `C:\Windows\tracing`, `System32\Tasks` and `spool\drivers\color`. What it
    breaks is the child's own pipes. A named pipe created with default security
    gets a fixed DACL that ignores the token's default DACL; on the runner it
    read `O:BAD:(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;BA)(A;;FR;;;WD)(A;;FR;;;AN)`
    whether or not a default DACL was set. Write access to it therefore needs
    SYSTEM, Administrators or the pipe's owner in the restricting set, and the
    creator could not open its own pipe for writing (error 5, read-only opens
    succeeded). Node's `child_process` with piped stdio failed with `EPERM`,
    while `ignore` and `inherit` stdio worked. A coding owner CLI runs its tools
    as piped children, so this fence would fail dispatch the way #1358 failed
    it on macOS. Putting the owner or Administrators in the restricting set to
    fix that readmits nearly every path the user can write.
  - **Low integrity** (a Low-IL token, write roots labelled Low) keeps pipes
    working: a piped `node` child, `git --version` and a write into the
    labelled root all succeeded, and the root's parent, `%TEMP%` and the profile
    were refused. Low, however, is one level shared by the whole host. A second
    unit's labelled worktree and `AppData\LocalLow` were both writable from the
    first unit's child. The owner CLI's state would also have to be labelled
    Low to stay writable, which is a durable change: any Low process on the
    host, including every other confined unit of any owner, could then write
    `~/.claude` or `~/.codex`.

  AppContainer was not built. It confines reads too, so a CLI could not read
  its own install, the repository or `~/.gitconfig` unless the package SID were
  granted read across the user's tree, which is the opposite of the read
  boundary the receipt attests. Not measured: a non-elevated host, and an owner
  CLI other than `node` under either token. A Windows host therefore has no
  fence and records `no_os_confinement_backend_on_this_platform`; like any
  host without one, it dispatches only with `--allow-unconfined`. Shipping
  the Low-integrity variant would mean deciding to accept a write domain shared
  across the host and a persistent label on owner state.

  `executor_honours_declared_targets` is advisory everywhere: a unit's
  file boundary is frozen in the contract and checked for overlaps at prepare
  time, but nothing constrains the spawned CLI to it at runtime.
  `quality/safety_preflight.py::data_boundary_enforcement_facts` reports which
  of these the current host *could* enforce, and the six rows ride on
  `handoff_safety_contract/v1` as `data_*` boundaries so the answer is a fact
  about this machine rather than a promise.
- **Resume.** Re-running dispatch skips units whose runs already carry an
  observed successful result. `--unit <id>` selects subsets.
- **Never**: auto-merge, default-on execution, network calls by omh itself,
  raw-prompt persistence under `.omh`, Hermes-inline coding (coding-shaped
  work that cannot resolve an executor becomes an explicit user choice, not
  retained Hermes implementation).

## Your own harness

OMH spawns codex, claude-code and the pi family from fixed argv templates. Any
other headless coding CLI can own fanout lanes too, once you declare it. A
declared executor gets the same lane the built-ins get: a worktree per unit,
the unit commits, `fanout_unit_result/v1`, postconditions judged from git, the
confinement fence, and a HUD executor-progress row. Declaring one is opt-in;
with no file, nothing changes. The external executor lane is supported only on
macOS and Linux; Windows refuses it with
`user_executor_platform_unsupported`.

### Where the file lives

`<omh_home>/routing/executors.toml`, next to `dispatch-models.json` (the
default home is `~/.omh`; the top-level `--omh-home` flag moves it). Without
`--omh-home`, an explicit top-level `--hermes-home <dir>` selects the OMH store
that profile's own `config.yaml` names, and `omh coding executors list`,
`executor-readiness` and dispatch all read that same store, under `--scope user`
and `--scope project` alike. `--scope project` moves artifacts into the checkout,
not this file. OMH reads this one path and nothing else: never the repository,
its parents or the working directory, so a checked-in file cannot become an
executor, and a `.hermes` directory implied by the checkout is not adopted as the
Hermes home. The file may
not be a symlink or resolve outside the home, must be UTF-8, and is read only up
to 256 KiB.

```toml
schema_version = 1

[executors.my-agent]
label = "My Agent"
argv = ["my-agent", "run", "--", "{prompt}"]
model = ["--model", "{model}"]          # optional; spliced in only when a model is routed
effort = ["--effort", "{effort}"]       # optional
insert = 2                              # optional; where model/effort/session tokens go in argv
version = ["my-agent", "--version"]     # optional; defaults to [argv[0], "--version"]

[executors.my-agent.session]            # optional
export = ["--export", "{session_file}"] # required when a session table exists
resume = ["--resume", "{session_id}"]   # optional

[executors.devin]
preset = "devin"                        # opts in to a shipped preset
```

A preset entry holds only `preset` (and `remote_pr`, below) and its table name
must equal the preset id. A custom entry needs `argv`; every other key is
optional. Unknown keys are refused.

### Adding a preset

```sh
omh coding executors list [--json]       # built-ins, enabled entries, available presets, rejected entries
omh coding executors add <preset> [--force]
omh coding executors remove <id>
omh coding executors check [<id>]        # version probe of one or all enabled entries
```

`add` writes `[executors.<preset>] preset = "<preset>"` and nothing else. It
installs no software, runs no probe, sends no prompt and starts no dispatch.
`add` on an id that already exists is refused with `already_exists`; `--force`
re-writes an existing reference to the same preset and cannot overwrite a custom
entry. `add` and `remove` write one atomic mode-0600 replacement under a lock and
may reformat the TOML and drop its comments. They refuse a file that does not load
in full (`invalid_file`) rather than rewrite it lossily, so fix or delete a
rejected entry by hand first. `list` never probes. `check` runs only the declared
version argv, exits nonzero when any checked entry is not ready, and a check with
no id also exits nonzero while the file has rejected entries.

A configured id is then accepted wherever a built-in owner is: `--owner <id>` on
`omh coding run` and `omh coding fanout prepare`, the `owner` field of a unit in
the `--units` JSON (checked by `fanout prepare` and `fanout validate`),
`--on-failure=retarget:<id>`, and `omh coding executor-readiness --executor <id>`.
A DAG node's `owner` may name a configured id too, but only when the request
names that executor as the one to do the work; an executor's presence in the file
is not consent, and the ids a run was defined with are frozen with it.

### Presets

All ten are opt-in and **not validated**. Each row is the vendor's documented
headless invocation, and a test with a fake process proves the argv shape and
nothing else: no account, no permission policy, no real committed run. A
preset's first live dispatch is its validation, the same precedent as the
opencode template. `omh coding executors list` prints every preset as
unvalidated. If an installed CLI refuses to write or commit by its own policy,
the unit fails and says so; OMH does not retry in a looser permission mode.

| id | CLI | argv (prompt is one element) | `--model` fragment | validated |
| --- | --- | --- | --- | --- |
| `devin` | `devin` | `devin -p --permission-mode accept-edits --respect-workspace-trust false -- {prompt}` | `--model {model}` | no |
| `gemini` | `gemini` | `gemini -p {prompt} --approval-mode auto_edit` | `-m {model}` | no |
| `agy` | `agy` | `agy -p {prompt}` | `--model {model}` | no |
| `qwen` | `qwen` | `qwen -p {prompt} --approval-mode auto-edit` | `-m {model}` | no |
| `kimi` | `kimi` | `kimi --print -c {prompt}` | `--model {model}` | no |
| `cursor-agent` | `cursor-agent` | `cursor-agent -p --force {prompt}` | `--model {model}` | no |
| `amp` | `amp` | `amp -x {prompt}` | `--model {model}` | no |
| `droid` | `droid` | `droid exec --auto low {prompt}` | `--model {model}` | no |
| `aider` | `aider` | `aider --yes-always --message {prompt}` | `--model {model}` | no |
| `goose` | `goose` | `goose run -t {prompt}` | `--model {model}` | no |

- **Inside an enforced fence** (`bwrap` / `sandbox-exec`) the `devin` row runs `--permission-mode dangerous`
  instead of `accept-edits`: `accept-edits` rejects every shell call headlessly, so a unit could edit files but
  never `git commit`. The fence is the write boundary, as for Codex. Its state directory
  (`~/.local/share/devin`) is writable with the installed program (`cli/_versions`) mounted read-only. With
  `--allow-unconfined` or on a backend without a fence the row runs exactly as written above.
- Devin runs the Devin CLI **locally** (`devin -p ...`). The preset never emits
  `--cloud`.
- Devin alone declares a session export (`--export {session_file}`) and resume
  (`-r {session_id}`); see **Sessions and resume** below.
- For [Antigravity CLI](https://antigravity.google/docs/cli/headless/) (`agy`),
  OMH inserts `--model {model}` and `--effort {effort}` before `-p` so the
  prompt stays the value of `-p`. The vendor documents effort values `low`,
  `medium`, `high`, `xhigh` and `max`, depending on the model. OMH's ladder
  also includes `off` and `minimal`, which `agy` does not document.
- `agy` uses the mode from your settings. If `agentMode` is unset, `agy` 1.5.7
  and later runs `-p` in auto mode where available. In headless mode it
  soft-denies an action it cannot get approval for, prints a notice to stderr
  and still exits 0. Without a clean descendant commit the unit fails. Review
  your own scoped `permissions.allow` rules rather than switching to a looser mode.
- On macOS, a fenced `agy` unit (`sandbox-exec`) cannot run shell commands or
  commit today: `agy` allocates a PTY (`/dev/ptmx` and a runtime-assigned
  `/dev/ttys*` slave device) for every shell command, and the fence denies PTY
  allocation rather than allowing `/dev/ttys*` across the operator's other
  terminal sessions (upstream:
  [google-antigravity/antigravity-cli#2679](https://github.com/google-antigravity/antigravity-cli/issues/2679)).
  The macOS fence also excludes `/dev/ttys*` from broad file reads.
  On macOS, pick another executor for fenced writing units until `agy` can run
  commands without a PTY.
- `agy` is a reserved id. Rename any custom `[executors.agy]` table to an unused
  id such as `[executors.my-agy]` and update its owner references. The program
  in `argv` can stay `agy`. Even `add agy --force` cannot overwrite the table.
- `cursor-agent --force` broadens the CLI's tool approvals. The preset requires
  the `cursor-agent` name on PATH and never substitutes an unrelated `agent`.
- `droid --auto low` is the edit level; `medium` also grants git and remote
  operations, so it is not used to obtain a commit.
- Each row's vendor page is its `source_url` in
  `src/coding/executor_presets.py`. Flags were read on 2026-12-18 for `agy`
  and on 2026-11-22 for the other rows.

### Validation rules

Each entry is checked when the file loads. A bad entry is left out with a closed
reason and the valid entries beside it still load; a bad file gives an empty
registry plus a reason. Nothing crashes dispatch, and `omh coding executors list`
shows what was rejected.

- **argv is data, not a shell.** `argv` is a list of 1 to 64 non-empty strings,
  each at most 4096 UTF-8 bytes with no control characters. A string command is
  refused. There is no `sh -c` anywhere.
- **Exactly one prompt placeholder.** `argv` holds exactly one whole element that
  is `{prompt}` or `{prompt_file}`, and no other braces. `{prompt}` is replaced by
  the prompt as a single argv element, whatever it contains. `{prompt_file}` is
  replaced by the path of a private file the dispatcher writes for that attempt.
  `model`, `effort`, `session.export` and `session.resume` each hold exactly one
  matching whole-element placeholder (`{model}`, `{effort}`, `{session_file}`,
  `{session_id}`).
- **The program is a bare PATH name.** Not a path, not a shell, interpreter or
  launcher (`sh`, `bash`, `env`, `python`, `node`, `sudo`, `xargs`, `busybox`, and
  similar), and not a script or batch file (`.sh`, `.py`, `.bat`, `.cmd`, `.ps1`,
  and similar). This checks the declaration's shape. OMH cannot sandbox what a
  binary you installed does once it runs.
- **`version` is a version query.** It starts with the same program as `argv`
  and ends in `--version`, `-V` or `version`, with no placeholders.
- **`insert`** is an integer from 1 to the length of `argv` (default 1). Model,
  effort, export and resume tokens are spliced in at that index in that order.
- **Ids** match `[a-z][a-z0-9-]{1,31}` exactly, with no case folding or aliases. An
  id may not shadow a built-in owner (`codex`, `claude-code`, `hermes`, ...), a
  preset name, `choose`, `unassigned`, `maestro`, `omo-runtime`, `senpi` or `omp`.
- **No cloud argv.** `--cloud`, `--cloud=...` or `cloud` as the first argument
  after the program is refused under any id, in `argv` and in every other
  fragment: `model`, `effort`, `session.export`, `session.resume` and `version`.
  The entry is left out of the registry with `cloud_refused`, and a `version`
  vector that declares cloud is never probed. The argv rendered for the worker is
  checked the same way and refused as `remote_pr_not_available` before any child
  starts.
- **A model or effort the entry cannot carry is refused**, never dropped, so a
  run is never reported as using a model that nothing passed to the CLI.

### How a lane runs

The lane is the built-in lane with a different argv. The contract freezes the
owner's id and a digest of its definition; if the entry changes or disappears
before dispatch, the unit comes back `user_executor_binding_refused` before any
probe or child, and the contracts must be re-frozen. The CLI runs inside the
unit's worktree, fenced, by the name you declared. The unit is complete only when
the CLI exits 0 **and** left a clean commit descending from the base; prose on
stdout, a claimed commit or exit 0 with no commit does not count, and a nonzero
exit fails the unit. Readiness is the declared version probe, which proves the
binary runs, not that you are logged in or allowed to use a provider
(`omh coding executors check` says the same in its `claim_boundary`). Neither the
config nor the probe is dispatch evidence.

### Sessions and resume

An entry that declares `session.export` gets a session receipt per attempt. The
dispatcher passes the CLI a fresh export path inside that attempt's private
scratch directory, hashes the file afterwards, and records a bounded
`fanout_executor_session/v2` receipt. The receipt is journaled before the
post-run Git gates, so a unit those gates then refuse
(`executor_history_unverified`, `executor_scratch_committed`) still carries
`executor_session` and `executor_session_status`; the refusal is not hidden by
the receipt, and the receipt does not make the unit succeed. Those gates require
that `HEAD` descends from the frozen base (`git merge-base --is-ancestor`) and
that no commit between the base and `HEAD` touches a scratch path, even if a
later commit removes it. A branch that forked before the base can still merge
cleanly when it changes only ordinary files. The record format and what it never
holds are in [`FANOUT-EXECUTOR-EVIDENCE.md`](FANOUT-EXECUTOR-EVIDENCE.md#executor-sessions-for-user-executors).

An entry that also declares `session.resume` can continue one session on a
budgeted repair. The repair re-enters the same session with the declared tokens
only when the previous attempt's receipt carried a session id, still describes the
same unit, owner, contract, base, worktree and head, the same CLI binary, and no
other unit claims that id. Otherwise the repair starts fresh and its receipt says
which check it failed. Resume is never automatic outside the repair budget, and
`fanout status` never launches a resume.

### Remote PR lane: not available yet

A cloud lane, where a harness such as Devin Cloud returns a pull request instead
of a local commit, **has not shipped**. It is refused as a closed
`remote_pr_not_available` while a policy decision is pending on whether the
dispatcher may run a network `git fetch` to import a PR head. It has two opt-ins,
and both are refused today:

- `remote_pr = true` on the executor entry. It loads only on a preset that names a
  cloud adapter (`devin`), never on a custom entry. `fanout dispatch` then refuses
  the whole batch with `remote_pr_not_available` before any probe, worktree or
  child.
- `--allow-remote-pr` on `omh coding run` or `omh coding fanout dispatch`
  (default off). The command exits with `remote_pr lane not available`. At the
  dispatcher the flag alone is refused the same way.

Neither opt-in falls back to a local run. When refused, nothing is launched,
nothing is fetched, no session or PR is created, no commit is imported, and no
socket is opened. OMH opens no network connection of its own; any network use
would stay inside a CLI you installed. Do not read the config key or the flag as
a working cloud lane.

## Workspace preflight

`git worktree add` creating the isolation, and an executor readiness probe
saying the binary runs, together answer neither of the questions that matter
next: can a file be written in that worktree, and does it hold the objects the
work names? On 2026-09-11 both said yes and the unit spent 36 minutes unable to
write a git index, against a `blob:none` partial clone with fetching forbidden
and case-only filename collisions on a case-insensitive filesystem.

So immediately after the worktree exists and before any process is spawned,
dispatch runs `coding/workspace_preflight.py::probe_workspace` **in that
worktree**, with a bounded timeout on every command and no network call. Four
checks, in this order:

| Check | What it observes |
| --- | --- |
| `file_write` | A scratch file is created, read back and removed in the worktree. |
| `git_index_write` | A scratch blob is written to the object store and an index entry through a **temporary** `GIT_INDEX_FILE`, so the unit's real index is never touched. |
| `objects_present` | `HEAD` and the base ref are commits that exist here, a merge base exists when both sides are named, and — when the clone is partial — no object the work needs is absent. A partial clone is reported, not failed; only an actually missing object blocks. |
| `case_collision` | Whether the filesystem is case-insensitive is *observed*, not inferred from the platform; if it is, no two tracked paths in `HEAD` may differ only in case. |

A failing check stops the unit **before the spawn**. It reports
`status: worktree_failed` with `reason_code: workspace_preflight_blocked`,
`failure_kind: workspace_blocked`, the `unit_state` the first blocking check
implies (`permission_blocked` for a write refusal or a case collision,
`data_missing` for absent objects), and the full `workspace_preflight/v1`
payload naming every check and its detail. None of the four is cleared by
running the unit again under the same conditions, which is why this is a
refusal rather than a retry: the repair belongs at the preparation step, on the
worktree that is left exactly as it is.

Everything the probe writes it removes again — scratch paths only, inside the
worktree or the git directory, never a tracked file and never the real index.

## Failure recovery

A spawned agent CLI that dies because the provider quota is spent or the stored
credential is rejected is recoverable, and the two are not recoverable the same
way. This section is what dispatch does about that. It applies identically to
`omh coding fanout dispatch` and to the `omh coding run` single-run entry, which
funnel into the same engine.

- **`failure_kind` is a closed enum on every failed unit envelope**:
  `auth_shaped`, `limit_shaped`, `timeout`, `binary_missing`,
  `workspace_blocked`, `capability_gate`, `credential_hidden`, or `crash` as
  the fallback. Precedence is fixed and
  deterministic. `workspace_blocked` outranks everything because it is decided
  before the spawn (see **Workspace preflight** above): there is no process, no
  exit code and no output to classify, and it is never offered a recovery
  retry because retrying is what cannot clear it. Among the rest, the
  dispatcher's own
  synthetic exit codes classify first — 127 is `binary_missing`, 124 is
  `timeout` — because they are observations of the process rather than text the
  provider wrote. Text then classifies as `auth_shaped` **before**
  `limit_shaped`: the two pattern sets overlap in practice (a 401 body routinely
  also mentions a rate limit for unauthenticated callers), and an invalid
  credential must be repaired before any attempt can succeed while a limit
  clears on its own — filing an overlapping failure into the wait-it-out lane
  would put it where waiting can never clear it. The auth patterns are
  multi-word and anchored to credential context for the same reason the limit
  patterns are: a bare `401`, `token`, or `auth` matches ordinary CLI narration.
  Only the boolean and the matched label are ever persisted, never the matched
  text. The existing `limit_shaped` / `limit_pattern` fields are unchanged.
- **`credential_hidden` is a login the fence hid, not one the provider
  rejected** (#3253). A CLI that keeps its Linux login in the Secret Service
  keyring (today `agy`, Antigravity) reads it over the user D-Bus session, and
  the bwrap fence mounts an empty read-only tmpfs over `/run/user/<uid>`, which
  removes the bus. Such a CLI, refused inside an enforced bwrap fence (an auth
  shape, or its own `authentication required`), classifies as
  `credential_hidden` instead of `auth_shaped`: no auth-failure signal or spawn
  cooldown is recorded, and the repair card says not to re-authenticate. It
  names a credential the fence can read instead, granted by name through the
  child environment policy (`--owner-env agy:<NAME>`, for agy `AGY_ADC_AUTH`
  with Google Cloud ADC or an API key), or another owner. The bus stays hidden:
  exposing it would hand the worker the whole keyring. macOS (sandbox-exec)
  keeps the keychain reachable and is unaffected.
- **Auth-failure signals persist per owner**, in
  `~/.omh/runtime/executor-auth-failure-signals.json`
  (`executor_auth_failure_signals/v1`), a sibling of the limit signals rather
  than another key inside them — the limit record's own field is
  `last_limit_shaped_at`, and writing a credential rejection under that name
  would make every reader report a quota problem that never happened. Records
  gain read-time `age_seconds` and a `stale` marker, and the owner's next exit-0
  clears them, exactly like limit signals. These are **not** the presence
  markers in `executor_auth_signals`: a marker is absent for every legitimate
  API-key install and never vetoes anything.
- **Repair cards** ride every `auth_shaped`, `limit_shaped` and `credential_hidden` unit entry
  (`dispatch_failure_repair_card/v1`). An auth card names re-authentication then
  re-dispatch, with the owner's own login command where this repo has verified
  one and a neutral "re-authenticate the `<owner>` CLI" instruction where it has
  not — no CLI is the implied default. A limit card names the wait and the
  remaining cooldown window.
- **A fresh observed signal is a spawn cooldown.** At spawn time, an owner
  carrying a non-stale auth or limit signal does not spawn: the unit finishes as
  `executor_auth_invalid` or `executor_limit_cooldown`, before the readiness
  probe and before its worktree exists, so nothing is left behind. This is the
  one place an observed signal becomes a veto rather than a ranking hint, and it
  does not contradict the advisory-marker principle: the input is a runtime
  failure omh observed from a real spawn of that owner, not the absence of a
  local login file. A record whose observation time cannot be read never vetoes
  — it cannot be *shown* to be inside the window. `--ignore-limit-signal`
  overrides both and re-observes the provider's answer directly. A vetoed unit
  blocks its dependents and journals as `not_attempted`, so a later resume
  re-attempts it.
- **The recovery interview offers three actions, and never picks one.** After
  the run, each unit that failed as `auth_shaped`, `limit_shaped` or
  `credential_hidden` gets a
  numbered choice: **[1] retarget** to another coding owner, ranked from
  `executor_choice_context` with the failed owner excluded; **[2] Hermes
  subagent**, re-running the unit through the `omh coding hermes-child dispatch`
  boundary, which carries separate auth and a separate quota; **[3] wait**,
  marking the unit for retry later. An option this environment cannot carry out
  is still listed, with `available: false` and the reason. Every decision —
  including "none" — is recorded in the summary's `failure_recovery` block
  (`fanout_failure_recovery/v1`). **No coding owner is ever switched without an
  explicit choice recorded there.**
  - **Retarget** re-dispatches under a derived unit id
    (`<unit-id>-retarget-<owner>`), which gives it its own worktree and branch.
    The failed unit's worktree is neither reused nor deleted — this engine
    refuses a pre-existing worktree path and never removes an operator's
    directory. The frozen model route is dropped rather than carried across: a
    model id belongs to the CLI it was resolved for. Retargeting to the owner
    that just failed is refused.
  - **Hermes** runs the unit in its OWN worktree or not at all; pointing the
    child at the dispatch repo root would let a recovery attempt edit the main
    checkout. Selecting it is the explicit dispatch consent the Hermes child
    boundary requires — equivalent to `--confirm-dispatch` — and it is recorded
    as such. The lane is offered only when `--hermes-model`,
    `--hermes-provider`, and `--hermes-reasoning` are supplied. The child has
    file tools only, so it is told to edit and nothing else. Before it starts,
    whatever the failed attempt left in the worktree is committed on its own
    (`pre_existing_commit`). When the child completes, the dispatcher commits
    what it wrote (`recovery_commit`) and then, under `--run-verification`,
    runs the unit's declared checks on that commit through the same
    verification a dispatched unit gets, journaled on the recovery's own run
    (`<run-ref>-hermes-recovery`).
    - **What gets committed.** Every change to a tracked file, and a new file
      only inside the unit's `file_scope`. A new file outside it -- untracked
      and not ignored, or in the index but never committed, the
      intent-to-add entries the failed-unit probe writes and a tracked file
      `git mv`'d to a new path included (rename and copy detection are off,
      whatever `diff.renames` says) -- is never committed, because it may be
      a secret or a build artifact. Each commit record lists its `paths` and
      its `left_uncommitted` files, by name only; a name that is not UTF-8 is
      committed or left out by its exact bytes and shown with U+FFFD.
      Such a file left by the failed attempt makes the lane refuse before the
      child (`untracked_leftovers`), changing nothing; one the child wrote
      stays out of the recovery commit and the attempt is not verified
      (`out_of_scope_files`), because the checks would run on a worktree that
      still holds it.
    - **Branch and identity.** Both commits are made only while the unit's own
      branch is checked out; another branch makes the lane refuse before the
      child starts. They carry the git identity the operator's configuration
      gives that worktree and no `Signed-off-by`, and the repository's hooks
      run (no `--no-verify`, since a hook may be a secret scanner). A failed
      commit records its `step` (`branch`, `status`, `add`, `commit`, or
      `head`) and git's `exit_code`, never git's output, so a refusing hook
      reads `commit` with its code.
    - **State.** The attempt's `unit_state` is `verified` only when the child
      changed something, all of it was committed, and those checks ran on it
      and passed. A committed attempt whose checks were not run is
      `unverified` with `unit_state_reason` `verification_not_observed`;
      otherwise it is `failed` with `unit_state_reason`
      `process_not_completed`, `no_changes`, `untracked_leftovers`,
      `out_of_scope_files`, `commit_failed`, or `verification_failed`.
  - **Wait** marks the unit `awaiting_retry` in the run journal with its
    failure kind. The next `--resume-journal` run re-dispatches exactly those
    units under the `rerun_awaiting_retry` action; units whose success was
    observed stay skipped, and a deferred unit that is replay-unsafe is still
    held with its side effect named — deferring is a reason to re-attempt, never
    a licence to rebuild a worktree over work a failure left behind.
- **`--on-failure=report|retarget:<owner>|hermes|wait`** is the non-interactive
  degradation. `report` is the default and today's behavior: the notice, the
  repair card, and the options are printed to stderr and nothing changes. The
  interview runs only when the mode is `report`, `--no-interactive` was not
  passed, and stdin is a real terminal — a named mode is the operator answering
  on the command line, and a pipe or a CI job never blocks on a prompt nobody
  can see. The prompt-reading seam is injected, so the interview is exercised
  without a terminal anywhere in the test suite.
- **Not evidence.** A recovery decision records what was chosen and what the
  attempt observed. Choosing an action is not a claim it succeeded, and a
  retargeted or Hermes-lane unit that exits 0 is no more verified than any other
  unit that exits 0. The failed unit's own row keeps its failure, so the batch
  still exits 1 whatever the recovery attempt reports.

## Cause-specific recovery

The three actions above answer *where else could this run*. They do not answer
*may it run again at all, and what has to be true first* — and those are
different questions. Re-running a unit under the permissions that denied it, or
inside the quota window that refused it, is not a recovery; it is the same
attempt again. `src/coding/cause_recovery.py` is the table that answers the
second question, one row per cause, attached to every candidate as its `plan`
(`unit_recovery_plan/v1`).

A plan carries `cause`, `action`, `allowed_rerun`, `requires`, `unmet`,
`reason`, and `resume_unit_id`. A reader branches on `cause` and `action`, never
on the prose.

| Cause | Action | Rerun allowed only when |
| --- | --- | --- |
| any cause, while a marker for this scope is present | `wait_for_live_worker` | never — the marker is cleared first |
| `permission_blocked`, `workspace_blocked` on a file or the index | `repair_permissions_then_reprobe` | `workspace_preflight_ok` |
| `account_limit` / `limit_shaped` | `check_account_then_switch_if_allowed` | `account_changed_or_reset_elapsed` |
| `data_missing`, `workspace_blocked` on objects | `supplement_objects_then_resume_unit` | `objects_present` |
| `progress_stalled` | `rerun_with_changed_conditions_or_checkpoint` | `conditions_changed` |
| `awaiting_input` | `answer_or_cancel` | never — a rerun only asks again |
| `auth_shaped` | `reauthenticate_then_redispatch` | `credential_repaired` |
| `binary_missing` | `install_binary_then_redispatch` | `binary_present` |
| `capability_gate` | `record_capability_evidence_then_redispatch` | `capability_evidence_recorded` |
| `credential_hidden` | `pass_fence_readable_credential_then_redispatch` | `credential_reachable` |
| `timeout`, `crash` | `report_or_choose_recovery` | always (existing behaviour, unchanged) |
| nothing recorded | `report_only` | always — no cause-specific repair is claimed |

- **The live-worker row wins over every other row**, and is checked before the
  cause is even resolved. Scope is the unit id **or** the worktree path: two
  dispatchers racing one unit and two units pointed at one directory are the
  same hazard. Marker presence is still not liveness, so the plan names the
  marker and asks for it to be confirmed gone and cleared — it never claims the
  process exists. This is the "never add a second worker to a scope whose worker
  is still alive" rule, and it is the reason it cannot be talked past.
- **A cause a new worker would inherit closes the two spawning lanes.** For
  `live_worker_present`, `permission_blocked`, `data_missing`, and
  `awaiting_input`, retarget and the Hermes lane are listed `available: false`
  with the requirement named, because a fresh worker meets the same denied
  permission, the same absent objects, or the same unanswered question. A quota
  and a stall are **not** inherited — another owner has its own account, and
  another owner is itself a changed condition — so both lanes stay open for
  them. Waiting is always offered: it spawns nothing.
- **`conditions_fingerprint` is what makes "identical conditions" false-able.**
  It folds owner, model, `prompt_sha256`, worktree, and permissions into one
  digest. A proposed attempt whose fingerprint equals the last attempt's is the
  attempt that already stalled, and is refused. When no proposal is stated the
  proposal is taken to BE the last attempt, because that is what re-running the
  same command does — a stall with no stated change is refused rather than
  waved through. A fingerprint over a mapping that names none of the five is
  empty and never compares equal to anything, so "the conditions are identical"
  cannot be claimed by accident.
- **`data_missing` names one unit.** The plan's `resume_unit_id` is the single
  unit to resume once the objects are supplemented and verified. Rebuilding the
  fanout would destroy the work the failure left behind.
- **`workspace_blocked` is two causes wearing one name**, and the preflight's own
  verdict decides which. A blocked unit carries that verdict as `unit_state` and
  the plan reads it first. Only a record that lost its state falls through to
  deriving it from the `workspace_preflight/v1` report, and it derives it the way
  the preflight itself does: the FIRST name in `blocking` is the repair, because
  the checks run in dependency order — a worktree that refuses a file write also
  fails the index write and the object reads, and that repair belongs at the
  filesystem, not at the objects. That rule is not restated here: the plan calls
  `workspace_preflight_unit_state`, the same function that stamped the state, so
  the routing and the stamp cannot drift into two answers. An absent or
  unreadable report is read as the permission row, the more conservative of the
  two — it blocks a new worker where the objects row would have let one start. A
  passing preflight is `ok: true` and nothing else; an `ok` arriving as `1` or
  `"true"` came from something that is not the preflight and is not a pass.
  `workspace_blocked` is deliberately **not** in `RECOVERABLE_FAILURE_KINDS` —
  no other owner and no later attempt answers a denied write or an absent object
  — so a blocked unit reaches the interview through its `unit_state` instead,
  where every spawning option is closed and the requirement is named.
- **The account a limit was hit under is recorded.** At spawn time the dispatch
  reads the owner's own CLI config — `~/.claude.json` `oauthAccount`, falling
  back to the single `claudeAiOauth` slot in `~/.claude/.credentials.json`; or
  `~/.codex/auth.json` `tokens.account_id`, falling back to whether an API key
  is configured — and records a redacted tag (`claude:de...@example.org`,
  `codex:<8 hex>`) on the unit envelope and in the limit signal, where the
  readiness advisory already surfaces every stored key. **No token, key, or
  secret value is read**: the only inputs are an email address, an account
  uuid, and an account id. An unreadable or absent file is an empty tag, and an
  empty tag means "nothing readable named an account" — never "nobody is logged
  in", and never a tag that compares equal to another unknown, which is why an
  account change it cannot show keeps the operator waiting for the reset.
- **`reset_text` is a literal, not a time.** The phrase the provider wrote
  (`6:10pm (Asia/Seoul)`) is taken as-is into the limit signal for display.
  Nothing converts it to an instant; a timezone-aware reset computed from a
  provider's prose would be a fabricated observation. The elapsed answer comes
  from the cooldown window going stale, which omh does measure.
- **The table is gated, not frozen.** `tests/test_cause_recovery.py` re-derives
  every `FAILURE_KIND_*` constant from the classifier's source and every member
  of `UNIT_STUCK_STATES`, and fails naming the member that has no row. Adding a
  failure kind or a stuck state stays a one-line change plus its row; nothing
  here forbids adding one.
- **A stuck unit reaches the interview.** `recovery_candidates` admits a unit
  whose `unit_state` is in `UNIT_STUCK_STATES` as well as one whose
  `failure_kind` is recoverable. That is what carries a workspace-blocked unit
  in, and what will carry a stalled or input-waiting one in as soon as a
  producer stamps those states.
- **Not evidence.** A plan states which repair the observed cause requires. It
  is not a claim the repair will succeed, and `allowed_rerun: false` is a
  refusal to re-run under conditions that already failed — never a verdict
  about the work.

## Installed-skill discovery

Before building unit prompts, dispatch probes fixed executor-specific
locations once per distinct spawnable owner and embeds the declared skills in
the prompt. Probing is read-only observation of what is installed, never proof
that a skill resolves at run time — the executor stays the authority. Each
probed source reports a status: `present`, `absent`, `unreadable`, or
`unsupported`.

- **claude-code** probes three sources: personal skills at `~/.claude/skills`
  (invoked `/<name>`), plugin skills under `~/.claude/plugins` (invoked
  `/<plugin>:<name>`), and — because dispatch passes the target repo as
  `project_root` — repo-local `.claude/skills` in the dispatch target. Plugin
  probing prefers the installed-cache layout
  (`cache/<marketplace>/<plugin>/<version>/skills/`) and falls back to
  marketplace clones (`marketplaces/<dir>/plugins/<plugin>/skills/`, plus the
  legacy `marketplaces/<dir>/.claude/skills` shape). The namespace prefix is
  the plugin's own manifest `name` (`.claude-plugin/plugin.json` or
  `plugin.json`, first parseable wins) when readable, with the directory name
  only as a fallback: a cache directory `ui-ux-pro-max-skill` holding a
  plugin named `ui-ux-pro-max` emits `/ui-ux-pro-max:design`, not a prefix no
  registry knows.
- **codex** probes custom prompts at `~/.codex/prompts` (addressed by file
  stem, invoked `/<name>`) and OMX-style skill directories at
  `~/.codex/skills` (invoked `$<name>`).
- **`pi-family-runtime`** reports one explicit `unsupported` source with a reason
  instead of silence: its host CLIs declare no skill
  layout this repo can verify, so nothing is scanned — a dry run then shows
  WHY no skills are sequenced rather than an empty payload with no trace.
- **Dry-run surface.** Each planned unit carries `skill_sequence_source`:
  `declared` / `declared_none` when the unit already answered,
  `auto_recommended` plus a `skill_selection` question card when the
  environment offers a genuine arrangement choice, `auto` plus the concrete
  `skill_sequence` invocations that will ride the prompt, or `none`. Live
  dispatch never blocks on the card — unanswered means option 1.

## Command reference

`omh coding fanout dispatch --help` is the authoritative flag list. The safety
flags described in prose on this page are `--allow-unconfined`,
`--ignore-limit-signal`, and `--on-failure`.

```sh
# units.json is either a JSON list of units, or an object:
#   {"units": [...], "spawn_plan": {...}}   <- spawn_plan required above 4 units
omh coding fanout prepare --goal <words...> --units units.json [--record] [--source discord]
omh coding fanout prepare --from-document-plan plan.json [--goal <words...>] \
  [--report-dir <dir>] [--owner <profile-or-configured-id>] [--record]   # one unit per document range
omh coding fanout validate --units units.json   # also reports spawn_plan_required
omh coding fanout show <fanout-id> [--limit 20] [--full]
omh coding fanout brief [<fanout-id>] [--json]
omh coding fanout status --fanout-id <fanout-id> [--json]
omh coding fanout status --fanout-id <fanout-id> --wait [--timeout 600] [--interval 30] [--json]
  # one bounded watcher: exits 3 on stuck_units, 0 when every unit verified,
  # 1 when all are terminal and one is not, 65 when all verified but journal
  # lines were unreadable, 124 when the timeout passes first, 70 on a crash
omh coding fanout migrate-legacy <fanout-id> \
  [--confirm-contract-sha256 <digest>]  # operator/maintenance only
omh coding fanout dispatch <fanout-id> --goal-file goal.txt \
  [--repo-root .] [--base-ref HEAD] [--concurrency N] [--timeout 1800] \
  [--unit <id> ...] [--dry-run] [--run-verification] \
  [--resume-journal ~/.omh/coding/fanout/<fanout-id>/run_journal.json]
omh coding run --owner <profile> (--goal <words...> | --goal-file goal.txt) \
  [--unit-id run] [--file-scope <path> ...] [--repo-root .] [--base-ref HEAD] \
  [--timeout 1800] [--dry-run] [--run-verification] [--verification-command <cmd> ...] \
  [--source discord] [--model <id>] [--effort <level>] [--category <category>]
  # single-invocation: builds and dispatches a one-unit fanout_contract/v2 through
  # the same engine as `fanout dispatch`; see "Single-run entry" above
omh coding executors list [--json]            # see "Your own harness"
omh coding executors add <preset> [--force]
omh coding executors remove <id>
omh coding executors check [<id>]
omh coding executor-readiness --executor <profile-or-configured-id> [--force] [--dry-run]
omh coding fanout reap <fanout-id> [--pid N ...]  # terminate marker-named
  # unit process groups (verify the dispatcher is dead first); refuses any
  # pid the inflight markers do not name — never kills by process name
omh coding model-route [--executor <profile>] [--role <role>] [--model <id>] [--effort <level>] [--domain <name>] [--explain] [--from-inventory] [--json]
omh coding category-maestro show [--json]      # effective category table, operator overrides marked
omh coding category-maestro set <profile> <category> <model[:effort]>...
omh coding category-maestro clear <profile> <category>
omh coding category-maestro interview          # guided per-profile walk (terminal only)
omh coding model-inventory [--json]
omh coding complexity <request> [--skill <workflow>] [--model <id>] [--effort <level>] [--json]
omh coding composition-guide [--model <id>] [--executor <profile>] [--json]
omh coding model-contract --model <id> [--executor <profile>] [--json]
```

`--units` and `--goal-file` accept `-` for stdin. `--dry-run` resolves
readiness, planned argv, and worktree paths without spawning anything or
creating any runs. `--run-verification` is off unless typed; it runs only the
`verification_commands` a unit's own contract declares.
