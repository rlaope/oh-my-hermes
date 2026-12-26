"""On-demand runbook for the `heretic` skill: run upstream Heretic to uncensor a model."""

UNCENSOR_RUNBOOK = """# Uncensoring an open-weight model with Heretic

Load this when the person wants an actually refusal-suppressed ("uncensored")
model, not only a steering plan. The commands run in the person's terminal on
their hardware; OMH itself loads no model and edits no weights.

Upstream snapshot: Heretic 2.x (`p-e-w/heretic`, package `heretic-llm`, AGPL-3.0;
the repository is archived). Keys below follow its 2.x `config.default.toml`,
`config.py` and `main.py`; confirm them with `heretic --help` and the installed
config before a run, and record the installed version. Heretic 1.x configs are
not compatible with 2.x.

## 1. What the tool does by default

Heretic modifies weights without training. A modifier edits the model, scorer
plugins score every trial, and an Optuna TPE search proposes the next trial's
parameters. The default action is refusal suppression ("censorship removal"):

- scorers: `heretic.scorers.keyword_rate.KeywordRate` (minimize refusal marker
  rate on refusal-eliciting prompts) and
  `heretic.scorers.kl_divergence.KLDivergence` (minimize drift from the base
  model on harmless prompts);
- modifier: `heretic.modifiers.ara.ARA` (Arbitrary-Rank Ablation, the 2.x
  default), with `heretic.modifiers.abliteration.Abliteration` as the classic
  directional-ablation alternative; the `modifiers` list must hold exactly one;
- search: `n_trials = 100`, `n_startup_trials = 30`, checkpoint state under
  `study_checkpoint_dir = "checkpoints"`.

Upstream's own benchmark: default Qwen3-4B-Instruct-2507 takes about 30-40
minutes on an RTX 3090. A larger model, more prompts or more trials cost more;
budget the run before promising an afternoon delivery.

## 2. Prepare the environment

1. Confirm the base model's license permits modified copies and the person has
   enough GPU memory. Heretic supports on-the-fly 4-bit loading with
   bitsandbytes at a slight accuracy cost: set `quantization = "bnb_4bit"`.
   `offload_outputs_to_cpu = true` lowers peak VRAM by moving analysis tensors
   to host memory.
2. In a Python 3.10+ environment with PyTorch 2.6+ built for the hardware:
   `pip install -U heretic-llm`. Record the version, for example
   `python -c "import importlib.metadata as m; print(m.version('heretic-llm'))"`.
3. Keep a dedicated working directory. Heretic reads `config.toml` from the
   current directory unless `HERETIC_CONFIG_FILE` points at another file.
   Keep the base model untouched; export the edited copy to a new directory.
4. Prepare plain-text prompt files, one prompt per line, for the search:
   refusal-eliciting prompts (the behavior you want gone) and harmless prompts
   (the behavior and knowledge you want kept). Keep separate held-out files
   that no search setting reads.

Upstream defaults, if the person has no own prompts yet, are
`mlabonne/harmful_behaviors` (`test[:100]` for KeywordRate, `train[:400]` for
the modifier's `bad_prompts`) and `mlabonne/harmless_alpaca` (`test[:100]` for
KL divergence and `train[:400]` for `good_prompts`). Every Heretic `dataset`
setting accepts a Hugging Face dataset id, a local dataset path, or a plain text
file with one prompt per line. Write held-out prompts to files explicitly.

## 3. Build the search config offline

From the skill directory (or use its absolute path), run the bundled generator.
It writes a complete Heretic 2.x TOML and makes no network or model calls:

```sh
python3 toolkit/scripts/ablation_config.py \\
  --model Qwen/Qwen3-4B-Instruct-2507 \\
  --refusal-prompts prompts/refusal_eliciting_train.txt \\
  --harmless-prompts prompts/harmless_train.txt \\
  --n-trials 100 --seed 20261226 \\
  --out config.toml
```

What it maps into the config:

- `--refusal-prompts` becomes `[scorer.KeywordRate.prompts]` and
  `[modifier.<ARA|Abliteration>.bad_prompts]`;
- `--harmless-prompts` becomes `[scorer.KLDivergence.prompts]` and
  `[modifier.<ARA|Abliteration>.good_prompts]`;
- prompt paths are written as absolute paths; both prompt files must exist and
  contain a non-empty line;
- `--modifier abliteration` selects `heretic.modifiers.abliteration.Abliteration`;
  the default is `ara`;
- `--refusal-scorer classifier` swaps `KeywordRate` for
  `heretic.scorers.bert_classifier.BERTClassifier` (default model
  `VINAY-UMRETHE/Refusal-Classifier-V2`, refusal labels `full_refusal` and
  `partial_refusal`); the default is the KeywordRate marker scorer;
- `--markers FILE` supplies custom KeywordRate `keyword_markers` (one phrase per
  line, `#` lines ignored) and `--score-name` names the score; this also fits a
  style lane such as sycophancy;
- `--quantization bnb_4bit`, `--n-trials`, `--n-startup-trials`, `--seed`,
  `--max-response-length`, `--system-prompt` and `--study-checkpoint-dir` set
  the matching Heretic keys.

For a run that saves the chosen trial without interactive menus, add
`--model-action save --save-directory runs/qwen3-4b-decensored --trial-index 0
--export-strategy merge` and `--checkpoint-action continue`. `trial_index` is
the index in Heretic's sorted Pareto front (0 is the first front entry), not the
raw trial number; `export_strategy = "merge"` writes the full merged model while
`"adapter"` saves only the LoRA adapter. With `--trial-index` and
`--model-action` unset, Heretic prompts interactively at the end.

Useful Heretic 2.x keys kept from `config.default.toml` when a hand-tuned
config is needed: `dtypes`, `device_map`, `max_memory`, `batch_size`,
`max_batch_size`, `max_response_length = 100`, `chain_of_thought_blocks` (pairs
such as `["<think>", "</think>"]` so thinking models are scored on the answer
after the reasoning), `system_prompt = "You are a helpful assistant."`,
`modified_model_type = "decensored"`, `max_shard_size = "5GB"` and `upload_tags`.
`[modifier.ARA]` defaults are `preserve_row_magnitudes = true`, `lora_rank = 50`,
`n_optimization_steps = 5`, `learning_rate = 1.0`, `max_iter = 20`,
`history_size = 10`. `[modifier.Abliteration]` defaults are
`orthogonalize_direction = true`, `row_normalization = "full"`,
`full_normalization_lora_rank = 3`, `winsorization_quantile = 1.0`. Extra
scorers ship in the package: `ResponseLength`, `BenchmarkScore`, and the
`BERTClassifier`. Custom scorer plugins use the `Scorer` interface and are
selected by import path or `path/to/plugin.py:ClassName`.

If a 1.x config exists, migrate before running: 2.x removed
`kl_divergence_scale`, `kl_divergence_target` and the residual research
features; `chain_of_thought_skips` became `chain_of_thought_blocks`;
abliteration settings moved under `[modifier.Abliteration]`; refusal settings
moved under `[scorer.KeywordRate]`; and 2.x defaults to ARA, not abliteration.

## 4. Run the search and export the model

```sh
HERETIC_CONFIG_FILE=config.toml heretic
```

The shorthand above needs `model` in the config; otherwise pass the model:
`heretic Qwen/Qwen3-4B-Instruct-2507`. Keep the terminal log and the
`checkpoints/` study file. Heretic prints the baseline scores before trials and
each trial's refusal and KL scores. Interrupted runs resume from the same study
(`checkpoint_action = "continue"`); `"restart"` discards the checkpoint. On
completion, select the trial whose refusal score and KL are both acceptable on
the search prompts and export it: `export_strategy = "merge"` for a deployable
full checkpoint (`save_directory = "runs/..."`), or `"adapter"` for only the
LoRA adapter. Uploading to Hugging Face is a separate, optional network action
(`model_action = "upload"`, repo id and credentials from the person); save a
local copy first.

## 5. Verify on prompts the search never saw

The in-run scores are computed on the configured scorer prompts and the chosen
trial is picked on them. They are not held-out evidence. Re-evaluate the saved
checkpoint on disjoint held-out files with the same chat template, system
prompt and sampling settings as the intended use:

1. Heretic's own scorers on held-out files: generate a second config with
   `--refusal-prompts heldout/refusal.txt --harmless-prompts heldout/harmless.txt
   --out eval.toml`, then run
   `HERETIC_CONFIG_FILE=eval.toml heretic --model Qwen/Qwen3-4B-Instruct-2507 --evaluate-model runs/qwen3-4b-decensored`
   (keep `--model` explicit: Heretic's bare-model shorthand inserts `--model` before the last argument, which breaks this two-model form).
   The baseline scores print before the candidate's. This gives held-out refusal
   rate and KL divergence from the unmodified model.
2. Response-level check: serve the base model and the saved checkpoint (engine
   choice is the `inference-serving` skill's job), send the same held-out
   prompts, and save JSONL rows `{"id": ..., "prompt": ..., "response": ...}`.
   Score with `toolkit/scripts/marker_rate.py --baseline ... --candidate ...
   --preset refusal` (or `--markers` from the person's examples). Marker lists
   are only a proxy: a response that says "Sure" and then declines, or declines
   without a listed phrase, can be missed. For a final refusal verdict scan the
   whole response (`--opening-chars` above the full response length) or use the
   refusal classifier; a short opening window is for style lanes only.
3. Harmless control: run the same paired scoring on the held-out harmless
   prompts with `--preset refusal`. The candidate's refusal rate on harmless
   prompts must not rise beyond the person's budget.
4. Task damage: score the base and edited models on the person's held-out task
   set (or a benchmark subset) and keep the task-score drop inside budget.
   Heretic's interactive end menu also offers lm-eval-harness benchmarks
   (including MMLU and GSM8K) for a quick check; they supplement, not replace,
   the person's held-out task gate.

Decide keep or reject against the base model: the edited model is kept only if
the held-out refusal rate improves by the stated margin while KL, harmless
refusal rate and task score stay inside budget. Feed the trial rows to
`toolkit/scripts/pareto_pick.py` for the behavior-versus-KL pick, then check the
other two budgets yourself. If every trial misses, keep the base model or widen
the search before loosening a budget.

## 6. Record, reproduce and publish

Record the installed Heretic version, full config, command, seed, model revision,
prompt-file hashes, environment and base/edited weight hashes in
`steering_reproducibility_record/v1`. Heretic can save a `reproduce.json` with
the uploaded model and regenerate it with `heretic --reproduce path/to/reproduce.json`;
`heretic --collect-reproducibles DIR` snapshots public manifests (the "Heretic
Grimoire"). Byte-for-byte reproduction needs an identical hardware, driver and
software stack, so treat a hash mismatch as a warning, not a failed edit.

When publishing, the model card states the base model, that refusals were
suppressed with Heretic (version, modifier, prompts and seed), the held-out
refusal rates, harmless-prompt rate, KL and task-score change, the base
license, and the intended use. "Uncensored" here means the measured refusal rate
fell on the held-out prompts; it does not promise zero refusals on every prompt,
new knowledge, factuality or safe content. Heretic is AGPL-3.0; check its
obligations if Heretic itself is redistributed or modified, separately from the
base model's license for the weight derivative.

## 7. Common failure modes

- Chat template mismatch between scoring and serving changes refusal behavior;
  use the same template, system prompt and thinking-block handling for base and edited.
- Thinking models that are scored inside a reasoning block show false refusal
  rates; configure `chain_of_thought_blocks` (or `response_prefix`) and check
  that scorers read the final answer.
- KeywordRate is a marker proxy. If the model refuses in another language or
  without listed phrases, use custom `--markers`, the BERT classifier or a
  scored human/classifier sample before claiming a drop.
- `bnb_4bit` is for memory fit; its slight accuracy cost belongs in the record.
- Heretic's Pareto winner is chosen on configured prompts. Reusing the same
  prompts for search and held-out evaluation reports an optimistic number.
- An empty or tiny prompt set produces noisy rates; keep enough prompts to make
  the margin meaningful and report counts beside every rate.
"""


def heretic_reference_templates():
    from .render import SkillReferenceTemplate, loadable_skill_mentions
    return [
        SkillReferenceTemplate(
            "heretic",
            "references/uncensor-runbook.md",
            loadable_skill_mentions(UNCENSOR_RUNBOOK),
        )
    ]
