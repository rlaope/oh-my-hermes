# Heretic Offline Scoring Toolkit

Offline Python 3.10+ standard-library companion scripts for `omh-heretic`.
They build the Heretic configuration, score saved responses and pick steering
trials; they never load a model, edit weights, call a server, or touch the
network. The weight edit itself runs in the person's installed Heretic
(`heretic-llm`) on their hardware. The full command sequence, Heretic 2.x config
keys, export flags and held-out verification live in
`references/uncensor-runbook.md`.

## Scripts

- `scripts/ablation_config.py` writes a Heretic 2.x `config.toml` for refusal
  suppression or a marker-defined style lane. `--model` is the Hugging Face id or
  local model path; `--refusal-prompts` (`--behavior-prompts` alias) is a
  plain-text file of behavior-eliciting prompts and `--harmless-prompts` is a
  plain-text file of neutral prompts, one per line. It sets `KeywordRate` or
  `BERTClassifier` plus `KLDivergence` as scorers, `ARA` (default) or
  `Abliteration` as the single modifier, maps the elicit file to the scorer
  prompts and `bad_prompts`, the harmless file to KL prompts and `good_prompts`,
  and writes absolute paths. Options include
  `--refusal-scorer keyword|classifier`, `--markers FILE`, `--score-name`,
  `--classifier-model`,
  `--quantization none|bnb_4bit`, `--n-trials`, `--n-startup-trials`, `--seed`,
  `--max-response-length`, `--system-prompt`, `--study-checkpoint-dir`,
  `--checkpoint-action continue|restart`, `--trial-index`,
  `--export-strategy merge|adapter`, `--model-action`, and `--save-directory`.
  It prints the TOML to stdout unless `--out FILE` names a new file. Generated
  keys follow Heretic 2.x; 1.x configs are not compatible. It writes no model
  and runs no trial.
- `scripts/marker_rate.py` compares two JSONL response files from the same prompts:
  `--baseline` (unmodified model) and `--candidate` (modified model). Each line is
  `{"id": ..., "prompt": ..., "response": ...}`. It checks only the first
  `--opening-chars` characters of each response (default 400) for marker phrases,
  after lowercasing and folding curly apostrophes to `'`. Markers come from
  `--preset {refusal,sycophancy,slop,hedging,verbose}` or `--markers FILE` (one phrase per
  line, `#` lines ignored). It reports the rate in each file over the ids both files
  share, the delta (candidate minus baseline), the matched id count, and the ids
  present in only one file (listed, not scored).
- `scripts/pareto_pick.py` reads a JSON list of trials
  `{"trial": ..., "behavior": float, "damage": float, "params": {...}}`. It prints the
  Pareto front (no other trial is at least as good on both behavior and damage and
  better on one), recommends the best-behavior trial whose damage is within
  `--damage-budget`, and gives the verdict `keep` or `reject` with the reason.
  It rejects when no trial is within the budget or when the gain over
  `--baseline-behavior` is below `--min-gain`. `--behavior-direction min` means a
  lower behavior score is better (for example a marker rate); `max` means higher.

`marker_rate.py` and `pareto_pick.py` take `--json` for machine-readable output,
and all three take `--out FILE` to write to a new file whose parent exists; an
existing file or a symlink in the path is refused. Bad input (unreadable file,
invalid JSON, missing prompt files or fields, non-finite numbers) exits with
status 2, prints the reason to stderr, and writes nothing.

The built-in marker lists are short (15 phrases each) and are a starting point.
For a real decision, write a marker file from the person's own examples of the
behavior and keep it with the decision record.

## Hermes usage

```sh
# 0. Build a Heretic 2.x search config from the person's prompt files (offline).
python3 toolkit/scripts/ablation_config.py \
  --model Qwen/Qwen3-4B-Instruct-2507 \
  --refusal-prompts prompts/refusal_train.txt \
  --harmless-prompts prompts/harmless_train.txt \
  --quantization bnb_4bit --seed 20261226 --out config.toml
# Then run on the person's hardware: HERETIC_CONFIG_FILE=config.toml heretic
# Load references/uncensor-runbook.md for the export and verification commands.

# 1. Send the held-out prompts to both models and save responses as JSONL.
# 2. Score the behavior on the held-out split. For a refusal verdict scan the
#    whole response with a large --opening-chars; 400 is for style openings.
python3 toolkit/scripts/marker_rate.py \
  --baseline runs/baseline_heldout.jsonl --candidate runs/trial_17_heldout.jsonl \
  --preset sycophancy --opening-chars 400 --json

# 3. Collect each trial's behavior score and damage (e.g. first-token KL on
#    harmless prompts) into trials.json, then pick.
python3 toolkit/scripts/pareto_pick.py trials.json \
  --behavior-direction min --damage-budget 0.15 \
  --baseline-behavior 0.42 --min-gain 0.10 --json --out runs/pick.json
```

Keep a modified model only when the verdict is `keep` on held-out prompts AND the
person's own held-out task score stays inside their budget; the scripts check
the first condition, the person's task evaluation checks the second.

## Provenance

Method inspired by heretic (AGPL-3.0, https://github.com/p-e-w/heretic); no code
copied. These scripts and marker lists were written fresh for OMH under its MIT
license.
