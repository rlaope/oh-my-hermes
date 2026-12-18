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

- Prompt: Our Qwen3 8B agrees with everything users say. Can we fix that without fine-tuning? One 24 GB GPU.
- Expected behavior: Name the sycophancy lane and a marker or classifier scorer, take contrast prompts with a held-out split from the person, score the base model and its MMLU subset first, run the trials in their tool, then pick from the Pareto front and keep only a trial that beats the margin inside the KL and task budget.
- Why: The behavior score and the damage gate are both read beside the unmodified baseline.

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
- the person's own held-out task examples or benchmark subset (e.g. MMLU or GSM8K) and the unmodified model's score on it
- the margin the behavior score must improve by and the damage budget (KL and task score loss)

Expected outputs:

- steering_target/v1
- contrast_prompt_plan/v1
- steering_damage_gate/v1
- steering_trial_pick/v1
- steering_reproducibility_record/v1

Artifact expectations:

- steering_target/v1 names the lane (a style behavior or `refusal`), the behavior scorer (marker phrases in response openings, a classifier, or length), its direction, and the margin a kept trial must beat
- contrast_prompt_plan/v1 names both prompt sets the person supplied, their sources and counts, and a held-out split no trial is tuned on; OMH ships no harmful-prompt dataset
- steering_damage_gate/v1 applies to every lane, `refusal` included: first-token KL divergence on harmless prompts against the unmodified model AND the person's held-out task score, each with its budget
- steering_trial_pick/v1 lists the Pareto front of behavior against damage, the trial within the damage budget with the best behavior, its numbers beside the baseline's, and the verdict keep or reject with the reason, via `toolkit/scripts/pareto_pick.py`
- steering_reproducibility_record/v1 records the tool and version, modifier and parameters, prompt set hashes, environment, and the hashes of the base and edited weights
