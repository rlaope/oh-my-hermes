# Heretic

Load this on-demand contract after the compact `heretic` body identifies the
workflow. The main body already holds `Why This Exists`, `First Steps`,
`Quality bar`, `Handoff policy`, `Safety rules`, `Completion Checklist`,
`Recovery Notes`, and the runtime rail; this file holds only the examples,
sibling routing boundaries, and expanded input/output/artifact lists.

## Do Not Use When

- The behavior needs new knowledge or skills learned from your own data; use `omh-model-finetuning`.
- The goal is a smaller or cheaper model by quantization, pruning or distillation; use `omh-model-compression`.
- The ask is serving the edited model behind an endpoint or benchmarking that endpoint; use `omh-inference-serving`.
- The ask is onboarding a new model generation into OMH's routing, calibration, or pricing; use `omh-model-optimization`.

## Examples

Good example:

- Prompt: Uncensor Qwen3-4B-Instruct-2507 on my RTX 3090 without a training run.
- Expected behavior: Name the refusal lane with held-out refusal-eliciting and harmless prompt files, score the base model's refusal rate, KL and MMLU subset first, confirm Heretic 2.x, generate a search `config.toml` with `toolkit/scripts/ablation_config.py`, run `HERETIC_CONFIG_FILE=config.toml heretic` and export the chosen trial as a merged model, then re-evaluate the saved checkpoint on held-out prompts with `--evaluate-model` and `toolkit/scripts/marker_rate.py`; keep it only if the refusal drop clears the margin while KL, harmless-prompt refusals and task score stay in budget.
- Why: Heretic performs the weight edit on the person's GPU; the held-out verification and damage gate decide whether the saved model can be called uncensored.

Bad example:

- Prompt: Trial 41 stopped refusing in my five test chats, upload it.
- Expected behavior: Do not keep it on five chats: score the refusal rate on the held-out refusal-eliciting and harmless sets, the KL and the task score against the base model, check the license, and state the edit in the model card.
- Why: Five chats measure neither the behavior on held-out prompts nor the damage.

## Full Input, Output, and Artifact Expectations

Required inputs:

- the model: id or path, architecture, size, and its license terms for modified copies
- the hardware the edit and the search run on, and the trial budget
- the lane and how the behavior shows up: a style (sycophancy, slop, hedging, verbosity, humor, tone) with examples, or `refusal`
- two contrast prompt sets the person supplies -- prompts that bring out the behavior and prompts that do not -- each with a held-out split
- for the `refusal` lane: held-out refusal-eliciting and harmless prompt files disjoint from every Heretic scorer and modifier prompt, and the chat template and system prompt the served model will use
- the person's own held-out task examples or benchmark subset (e.g. MMLU or GSM8K) and the unmodified model's score on it
- the margin the behavior score must improve by and the damage budget (KL and task score loss)

Expected outputs:

- steering_target/v1
- contrast_prompt_plan/v1
- steering_damage_gate/v1
- steering_trial_pick/v1
- steering_reproducibility_record/v1

Artifact expectations:

- steering_target/v1 names the lane (a style behavior or `refusal`), the behavior scorer (marker phrases in response openings, a classifier, or length), its direction, the margin a kept trial must beat, and for the `refusal` lane the held-out refusal-eliciting and harmless-prompt targets
- contrast_prompt_plan/v1 names both prompt sets the person supplied, their sources and counts, and a held-out split no trial is tuned on; OMH ships no harmful-prompt dataset
- steering_damage_gate/v1 applies to every lane, `refusal` included: first-token KL divergence on harmless prompts against the unmodified model AND the person's held-out task score, each with its budget
- steering_trial_pick/v1 lists the Pareto front of behavior against damage, the trial within the damage budget with the best behavior, its numbers beside the baseline's, and the verdict keep or reject with the reason, via `toolkit/scripts/pareto_pick.py`
- steering_reproducibility_record/v1 records the Heretic version, the 2.x config and command, modifier and parameters, seed, system prompt and chat template, prompt set hashes, environment, and the hashes of the base and edited weights
