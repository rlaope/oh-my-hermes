---
name: "omh-heretic"
description: "[omh] Model behavior to change without training: sycophancy, slop, hedging, verbosity, tone or refusals, edited in the weights by directional or low-rank ablation found from contrast prompts, searched trial by trial, and kept only when the behavior score beats the baseline while KL and the person's own task score stay inside budget. Use when the user says: heretic, uncensor, uncensored, uncensoring, decensor, decensored, remove censorship, remove the censorship."
license: MIT
author: "oh-my-hermes maintainers"
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, planning]
    category: planning
    phase: heretic
    role: planner
    quality_tier: baseline-comparison-gated
    related_skills: [omh-model-finetuning, omh-model-compression, omh-inference-serving, omh-model-optimization]
    fallback_for_tools: [skill_view]
---

# Heretic

Required: the model: id or path, architecture, size, and its license terms for modified copies, the hardware the edit and the search run on, and the trial budget, the lane and how the behavior shows up: a style (sycophancy, slop, hedging, verbosity, humor, tone) with examples, or `refusal`, two contrast prompt sets the person supplies -- prompts that bring out the behavior and prompts that do not -- each with a held-out split, for the `refusal` lane: held-out refusal-eliciting and harmless prompt files disjoint from every Heretic scorer and modifier prompt, and the chat template and system prompt the served model will use, the person's own held-out task examples or benchmark subset (e.g. MMLU or GSM8K) and the unmodified model's score on it, the margin the behavior score must improve by and the damage budget (KL and task score loss). Output: steering_target/v1, contrast_prompt_plan/v1, steering_damage_gate/v1, steering_trial_pick/v1, steering_reproducibility_record/v1.

## Why This Exists

`heretic` exists because changing a model's style or refusals by editing its weights had no owner: `omh-model-finetuning` trains, `omh-model-compression` shrinks, and a training-free edit picked on how good a few replies looked shipped without a baseline or a damage number.

## First Steps

- Ask which behavior to change and for examples of it, or whether it is the `refusal` lane, and which model, license and hardware; check whether Heretic (`heretic-llm`, 2.x) is installed and which version.
- Ask for the held-out task examples and the unmodified model's score on them before any search, plus held-out refusal-eliciting and harmless prompt files that no Heretic scorer or modifier setting reads.
- For a real uncensoring run, load `references/uncensor-runbook.md`, build the config with `toolkit/scripts/ablation_config.py`, run Heretic on the person's hardware, export the chosen trial, and verify the saved checkpoint on held-out prompts before calling it uncensored.

Contract: `references/full-contract.md` (examples, sibling boundaries, full artifact details).

## Workflow Lane

- Current lane: **Research and company ops** - research, signals, ops, and briefings.
- If intent belongs to another lane, hand back to `omh-routing` or name the adjacent workflow.
- Shared product, routing, compatibility, and evidence rules: `skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.

## When to Use

Use when an open-weight model's style or refusal behavior must change without a training run: contrast prompts define a direction, the person's installed Heretic (`heretic-llm`) edits the weights per trial, and a trial is kept only when the behavior score beats the unmodified baseline on held-out prompts and the damage gate holds; OMH edits no weights and runs no model itself.

    Strong routing signals: `heretic`, `uncensor`, `uncensored`, `uncensoring`, `decensor`, `decensored`, `remove censorship`, `remove the censorship`, `remove refusals`, `reduce refusals`, `fewer refusals`, `steering vector`, `steering vectors`, `activation steering`, `reduce sycophancy`, `less sycophantic`, `abliteration`, `abliterate`, `directional ablation`, `refusal suppression`, `refusal direction`, `training-free steering`, `model steering`, `모델 검열 제거`, `모델 거절 줄이기`, `모델 말투 바꾸기`, `학습 없이 모델 동작 수정`

## Catalog Metadata

Category: `planning`
Phase: `heretic`
Hermes role: `planner`
Quality tier: `baseline-comparison-gated`
Reasoning demand: `standard`

Quality bar:

- Start from the behavior: name the lane, the scorer and the margin before any trial runs.
- Lanes: a style lane scores a marker rate, a classifier or response length on prompts that bring the behavior out; the `refusal` lane scores the refusal rate on refusal-eliciting prompts and checks the same rate on harmless prompts. Both lanes pass the same damage gate.
- The method: the mean residual-stream difference between the two prompt sets gives a direction; a modifier (directional ablation with a per-layer weight kernel, or low-rank ablation over a layer range) removes it from the weights; a multi-objective search proposes modifier parameters per trial and scores behavior and damage for each.
- Score saved responses with `toolkit/scripts/marker_rate.py` (presets sycophancy, slop, hedging, verbose, refusal, or the person's own marker file) and pick with `toolkit/scripts/pareto_pick.py` (usage in `toolkit/README.md`: `skill_view(name='omh-heretic', file_path='toolkit/README.md')`) instead of counting by hand.
- To actually uncensor, run Heretic 2.x (`heretic-llm`) in the person's terminal: its default refusal configuration scores `KeywordRate` refusal markers against `KLDivergence` on harmless prompts, modifies the weights with `ARA` (or `Abliteration` for classic directional ablation), and searches `n_trials = 100` with `n_startup_trials = 30`; record the version, config and seed.
- Build the Heretic search config with `toolkit/scripts/ablation_config.py`: it maps refusal-eliciting prompts to the refusal scorer and `bad_prompts`, harmless prompts to KL and `good_prompts`, and supports `--modifier abliteration`, `--refusal-scorer classifier`, `--markers`, `--quantization bnb_4bit` and unattended export flags instead of hand-edited TOML.
- Load `references/uncensor-runbook.md` for the install, config keys, `heretic` run and export commands, held-out `--evaluate-model` verification, reproduction and publishing steps; Heretic 1.x configs are incompatible with 2.x.
- Keep prepared, edited, scored, and kept as separate states for every trial.

Handoff policy:

Keep the target behavior, the prompt sets, the damage gate and the keep or reject decision in Hermes. The weight edit runs in the person's installed Heretic (`heretic-llm`, 2.x) on their hardware; Hermes prepares the prompt files and the Heretic config with `toolkit/scripts/ablation_config.py`, runs or hands off `HERETIC_CONFIG_FILE=config.toml heretic`, sends prompts to the baseline and candidate models the person serves, saves the responses as JSONL, and scores them with the bundled offline scripts. Load `references/uncensor-runbook.md` for the install, config, export and verification commands. Every score is recorded from observed output.

Safety rules:

- Score the unmodified model on the held-out prompts and the held-out task before any trial; every trial score is read beside that baseline.
- Keep an edited model only when the behavior score improves by the stated margin on held-out prompts AND both the KL divergence and the task score stay inside budget; otherwise keep the base model.
- Never tune on the held-out prompts or the task examples; a trial picked on its test set proves nothing.
- The `refusal` lane is for open-weight models the person runs on their own hardware: check that the base model's license allows modified copies before publishing, and an uploaded model card states that refusals were suppressed and how refusal rate and damage were scored.
- For an actual uncensoring run use the person's installed Heretic (`pip install -U heretic-llm`, Python 3.10+, PyTorch 2.6+) with a 2.x config built by `toolkit/scripts/ablation_config.py`; call a saved model uncensored only after held-out refusal, harmless-control, KL and task numbers are observed.
- Heretic's in-run trial scores are computed on its configured prompts: re-evaluate the saved checkpoint on held-out files with `--evaluate-model` and score served responses with `toolkit/scripts/marker_rate.py` before keeping or publishing it.
- OMH edits no weights, runs no model, installs no tool and ships no prompt dataset; every rate, KL value and task score comes from observed output or is marked unverified.

## Completion Checklist

- The target names the lane, the scorer, its direction and the margin.
- Both prompt sets came from the person, with a held-out split no trial saw.
- The kept trial beats the baseline by the margin, and its KL and task score are inside budget.
- For an uncensoring request, the edited checkpoint exists at the recorded save directory (or the run is explicitly marked not_observed) with the Heretic version, 2.x config, seed and weight hashes recorded.
- Held-out verification shows the refusal-rate drop on refusal-eliciting prompts, no out-of-budget rise on harmless prompts, and task score within budget; the model card states what was suppressed and to what measured degree.
- A published refusal-lane model has a license that allows it and a model card that says what was done.
- OMH ran nothing, and every number cites observed output or is marked unverified.

## Recovery Notes

- If no held-out task score exists, measuring the base model on one is the first step; say so before any trial.
- If Heretic is not installed or the GPU cannot hold the model, report that and give the exact install/run command or `quantization = "bnb_4bit"` option instead of calling the base model uncensored.
- If every trial within budget misses the margin, keep the base model, or widen the search before loosening the budget.
- If held-out refusal drops less than the in-run score promised, suspect prompt overlap, a chat-template or thinking-block mismatch, or marker gaps; keep the base model or rerun with independent prompts or the classifier.

## Runtime Evidence

Preferred harness for this skill: `research`.

```sh
omh runtime record --skill heretic --harness research --status started
```

Record observed delegation results; otherwise return `not_available` or `not_observed`.
Prepared OMH routing is not execution, review, CI, merge-readiness, or merge evidence.
- Treat wrapper memory/context summaries as advisory local context, not proof of opaque Hermes memory reads or changes.
Preserve workflow intent and stop conditions; verify before claiming completion.
Reply in the user's or channel's language across replies and progress updates (English tools never switch it; SOUL.md is fallback only); its SOUL.md persona owns tone, speech level, and sentence endings, and OMH shapes structure and content only. When the requested output is delivered, put any open points inside the result and end with no question or offer; only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it, not a list, a generic offer, or a footer; the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule.

Use Hermes-native subagent/delegation features when available: native subagents -> Hermes delegation when available, otherwise sequential lanes.
