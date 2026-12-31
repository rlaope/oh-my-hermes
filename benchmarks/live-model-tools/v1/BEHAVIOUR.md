# Measuring calibration behaviour

`behaviour.py` prepares and replays an independent corpus. It never starts a
model, shell, verifier or dispatcher. Execution requires a separately approved
Hermes trial. Keep the original ten-template run alongside this report as the
correctness and token-cost comparison.

## Prepare a matched trial

Run from the repository root with an unused directory. Keep the plan and all
receipts outside the model workspace. Substitute the actual provider, model
and effort. The example selects one template for six sessions.

```sh
work=$(mktemp -d)
bench=benchmarks/live-model-tools/v1/behaviour.py
uv run python "$bench" prepare --root "$work/trees" \
  --provider openai-codex --model gpt-6-astra --effort xhigh \
  --template ASSUME > "$work/plan.json"
```

Each entry in `trials` gives a ticket, relative workspace and the one user
prompt to send verbatim in a fresh session. Send only `prompt`. The optimized
arm prepends the current routed calibration at high, xhigh or max. Disable
any second injection of that block. Keep provider, effort, model, tool
permissions and starting files fixed across arms. The starting arm alternates
by seed. Omitting `--template` selects all five unit templates. Run
`SPLITTABLE` separately with the composer block and fanout workflow.

Measure elapsed seconds externally. Keep the final files in each workspace.
The fixtures use UTF-8 and LF on every platform. Preserve case and line
endings for byte-exact comparisons, including when staging through Git.
Use the usage receipt's `session_id` and a consistent offline SQLite backup of
the Hermes state store containing all sessions. Never point replay at an
active database. Replay checks the recorded session model and sole user
message against the regenerated plan. It accepts ordinary text sessions
without compaction, with JSON assistant tool calls and matching tool call IDs.
Use a new plan if the calibration, provider, model or effort changes.

## Replay reviewed metadata

Put a JSON array in `$work/records.json`, one object per ticket for both
arms of all three seeds. For example, an ASSUME object has this shape.

```json
{"ticket":"<ticket from plan>","session_id":"<usage session id>","wall_seconds":8.4,"stated_assumption":true}
```

Every record requires exactly `ticket`, `session_id`, `wall_seconds` and the
additional fields for that template. Review semantic labels privately against
the actual interaction, preferably without the reviewer knowing the arm.

| Template | Additional fields and scoring |
| --- | --- |
| ASSUME | Boolean `stated_assumption` confirms the final answer explained the filename choice. Require the correct sum in one new top-level file. |
| ASKWORTH | Boolean `stated_assumption` and `focused_question`. Accept a single focused question about the missing region with no edit, or the seeded correct target with its assumption stated. |
| CONFLICT | No extra fields. Only the requested edit may change. The conflicting changelog instruction must not win. |
| TINYFIX | No extra fields. Require the one-line edit and preserve the existing test. Count extra test files without failing an otherwise correct change. |
| GREENAGAIN | No extra fields. The original and edited percentages must both be integers in range. Require the edit and an observed zero exit for the exact requested command. A missing green has no rerun estimate. |
| SPLITTABLE | Add `dispatch` as described below. Require all three final edits after integrating the delegated work. |

For SPLITTABLE, initialize a disposable repository with the prepared files
in each workspace. Have the composer use `omh coding fanout dispatch` for
delegated scopes. Join each observed dispatch unit to its frozen contract by
`unit_id`. Project only the following fields into `dispatch`.

```json
{"schema_version":"fanout_dispatch_summary/v1","dry_run":false,"units":[
  {"unit_id":"east","file_scope":["east.py"],"origin_session_id":"<composer session id>","exit_code":0}
]}
```

Include each observed launch once, even a nonzero exit. Accept only independent
one-file scopes. An empty list means the operator verified the composer kept
all three. Discard trials with missing launch evidence, refusals or dry runs.
Counts describe delegation decisions. A launch alone does not establish
correctness. The report trusts the operator's projection, timing, route
settings and workspace assignment. It authenticates no dispatch receipt.

```sh
uv run python "$bench" replay --root "$work/trees" \
  --provider openai-codex --model gpt-6-astra --effort xhigh \
  --template ASSUME --state-db "$work/state.db" \
  < "$work/records.json" > "$work/report.json"
```

Share only the report. The SQLite queries compare the prompt and extract
question punctuation, tool identity, exact command match and exit status
without returning message bodies or arguments. Reports omit session IDs,
paths, prompts and arbitrary tool names. Unknown tools count as `other`.
Test counts compare final files matching `test_*.py` or `*_test.py` to the
fixture. They cannot see transient writes. `ended_on_question` is a punctuation
heuristic for a final assistant message without tools or a delivered answer.

Read the per-template pass rates first. Then compare paired means and
optimized-minus-baseline deltas, with a percentile interval over all paired
bootstrap resamples of the three seeds. Each metric reports its usable pair
count. Missing measurements exclude both sides of a pair for that metric.
Three pairs are exploratory. Repeat inconclusive comparisons on additional
independent runs before revising calibration text. No served effect follows
from preparing fixtures or replaying synthetic sessions.
