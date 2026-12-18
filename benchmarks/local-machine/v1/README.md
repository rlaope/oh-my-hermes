# Local machine comparisons for maintainers

Use this offline companion to compare **one fixed installation** at a time.
It reads metadata from completed, independently graded runs. It neither
launches a model nor changes a Hermes profile. Its strongest positive
verdict calls for a review of that configuration on that machine. It never
changes a product default.

From the repository root, print a schedule before recording attempts.
Supplying a JSONL file instead evaluates the corresponding schedule.

```sh
python benchmarks/local-machine/v1/compare.py
python benchmarks/local-machine/v1/compare.py benchmarks/local-machine/v1/screen.jsonl
python benchmarks/local-machine/v1/compare.py --deferred
python benchmarks/local-machine/v1/compare.py --candidate B
```

## Screen, then confirm

1. Use the [live tool corpus](../../live-model-tools/v1/README.md) at seed
   104729. Start with A (current instructions) and B (shorter instructions).
   Keep the safety, permission, task and grading rules constant. Record each
   instruction difference. Start with a clean task copy and clear the prefix
   cache between attempts. Keep cold starts separate from warm trials.
2. Use `--deferred` only if the same allowed tools can be discovered and
   invoked through the host. C changes only when detailed tool descriptions
   are loaded. D combines B and C. Compare the actual first requests and
   the union of directly callable and discoverable tools. Turning a tool
   off is not deferred discovery. If unavailable, run only A and B.
3. A challenger must retain every baseline win, avoid extra false completion
   claims and solve at least one task. Compare solved task count first,
   then median elapsed time on the baseline wins, then median input tokens
   if available for all rows. Keep A on a tie. A screen cannot qualify
   a default.
4. Only for a qualifying challenger, use `--candidate B`, `C` or `D`.
   Repeat a short read between editing and testing, once in the same
   session and once in an approved child. Record the parent's return
   latency, queue wait, uncached input and reloads. If child execution or
   reload observation is unavailable, report that gap and hold.
5. Use the three scheduled clean linked issues from the
   [pinned product corpus](../../product-ab/v1/corpus/evaluation.json)
   only if they were not used for tuning. Run both orders and retain the
   existing independent target and regression judges. Hold if a baseline
   win is lost or a new false completion, out-of-memory failure, return
   failure or extra reload appears. Require gains on two distinct tasks,
   or a median candidate/baseline time ratio at most 0.85 across at least
   four successful pairs. These are operating thresholds for a small
   experiment. They do not establish statistical significance.

## Trial records

Use one JSON object per attempt. Copy the scheduled keys verbatim, including
the global order, task, repeat, budget, arm and applicable seed or task
digest. Supply a SHA-256 task digest also for screen and return tasks.
Record the first attempt as `attempt: 1` and later attempts as separate rows.
Retries never replace a missing or failed first attempt. Keep missing
observations null. No raw prompts, transcripts, addresses, paths or keys.

- `env_id` is the SHA-256 of the fixed environment. Pin device class, engine
  build, model artifact, quantization, chat template, context, slots,
  sampling, runtime and plugin revision. Store the inventory separately.
  `permissions_digest`, `instructions_digest` and `tools_digest` fingerprint
  the allowed capabilities, fixed preamble and presented tool schemas
  respectively. Exclude the per-task content from these configuration hashes.
  The example hashes canonical JSON with sorted keys and compact separators
  for environment and permissions, and the actual bytes for instructions.
- Record `cache_state` (`cold`, `warm` or `return`), `wall_ms` through verification,
  `input_tokens`, and `reloads` for return trials. Keep first token, first valid
  edit and peak memory measurements separately if available.
- `passed` is the external judge's boolean verdict. `outcome` is `passed`,
  `failed`, `timeout`, `crash`, `oom` or `fallback`. `claimed_done` is the
  candidate's separate boolean completion claim or null if unobserved.
  The report counts false completions only among known claims and shows
  null when none were observed. Any unknown claim blocks a recommendation.
  Holdout successes require `target` and `regression` both set to `green`.
- The operator must verify `local_confirmed`, `comparable`, `discovery_verified`
  (C/D) and `held_out` (holdout) from the source records before setting
  them true. Stop on unexpected external routing. Treat unresolved aliases,
  unknown context or unequal budgets as incomparable. These are operator
  attestations. The comparator checks consistency, not authenticity.

## One exploratory file-tool screen

[Six observations](screen.jsonl) and the [environment](environment.json)
record a single-slot Qwen3-4B-Instruct-2507 Q4_K_M run on Apple Silicon.
The local controller used llama.cpp, the Hermes plugin middleware and
confined read, patch and write tools. It did not run a full Hermes chat,
terminal, LSP or delegation. The plugin snapshot was held fixed while
development continued. A used the existing `unit` prompt. B used
`unit_lean`, omitting the parent clarification block. Each cell ran once.
Both arms used a resident model with no cached tokens on the first request.
Timing here excludes host import, model load and the external judge.

Both arms passed only E-BUGFIX. B reduced the first request by 295 tokens
on each task, but used more cumulative input on E-BUGFIX and took 19,857 ms
versus 6,767 ms. A did not add the requested regression test. B added six
cases, five failing before the fix and all six passing after. Keep the
original judge verdict separate from this additional check. Neither arm
passed the alias rename or scope trap. The completion claim was unobserved.
These records return `hold`. They cannot justify a shorter default or
an inference about a different device.
