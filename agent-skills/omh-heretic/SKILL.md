---
name: "omh-heretic"
description: "[omh] Model behavior to change without training: sycophancy, slop…"
license: MIT
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, planning]
    category: planning
    phase: heretic
    role: planner
    quality_tier: baseline-comparison-gated
---

# Heretic

This is an OMH `heretic` workflow skill, projected for Agent Skills hosts (Claude Code, Codex, Cursor, opencode, OpenClaw, pi).

## Why This Exists

`heretic` exists because changing a model's style or refusals by editing its weights had no owner: `omh-model-finetuning` trains, `omh-model-compression` shrinks, and a training-free edit picked on how good a few replies looked shipped without a baseline or a damage number.

## First Steps

- Ask which behavior to change and for examples of it, or whether it is the `refusal` lane, and which model, license and hardware.
- Ask for the held-out task examples and the unmodified model's score on them before any search.

## Do Not Use When

- The behavior needs new knowledge or skills learned from your own data; use `omh-model-finetuning`.
- The goal is a smaller or cheaper model by quantization, pruning or distillation; use `omh-model-compression`.
- The ask is serving the edited model behind an endpoint or benchmarking that endpoint; use `omh-inference-serving`.
- The ask is onboarding a new model generation into OMH's routing, calibration, or pricing.

## Examples

Good example:

- Prompt: Our Qwen3 8B agrees with everything users say. Can we fix that without fine-tuning? One 24 GB GPU.
- Expected behavior: Name the sycophancy lane and a marker or classifier scorer, take contrast prompts with a held-out split from the person, score the base model and its MMLU subset first, run the trials in their tool, then pick from the Pareto front and keep only a trial that beats the margin inside the KL and task budget.
- Why: The behavior score and the damage gate are both read beside the unmodified baseline.

Bad example:

- Prompt: Trial 41 stopped refusing in my five test chats, upload it.
- Expected behavior: Do not keep it on five chats: score the refusal rate on the held-out refusal-eliciting and harmless sets, the KL and the task score against the base model, check the license, and state the edit in the model card.
- Why: Five chats measure neither the behavior on held-out prompts nor the damage.

## Completion Checklist

- The target names the lane, the scorer, its direction and the margin.
- Both prompt sets came from the person, with a held-out split no trial saw.
- The kept trial beats the baseline by the margin, and its KL and task score are inside budget.
- A published refusal-lane model has a license that allows it and a model card that says what was done.
- OMH ran nothing, and every number cites observed output or is marked unverified.

## Recovery Notes

- If no held-out task score exists, measuring the base model on one is the first step; say so before any trial.
- If every trial within budget misses the margin, keep the base model, or widen the search before loosening the budget.



## When to Use

Use when an open-weight model's style or refusal behavior must change without a training run: contrast prompts define a direction, an ablation tool edits the weights per trial, and a trial is kept only when the behavior score beats the unmodified baseline on held-out prompts and the damage gate holds; OMH edits no weights and runs no model.

    Strong routing signals: `heretic`, `uncensor`, `uncensored`, `uncensoring`, `decensor`, `decensored`, `remove censorship`, `remove the censorship`, `remove refusals`, `reduce refusals`, `fewer refusals`, `steering vector`, `steering vectors`, `activation steering`, `reduce sycophancy`, `less sycophantic`, `abliteration`, `abliterate`, `directional ablation`, `refusal suppression`, `refusal direction`, `training-free steering`, `model steering`, `모델 검열 제거`, `모델 거절 줄이기`, `모델 말투 바꾸기`, `학습 없이 모델 동작 수정`

## Catalog Metadata

Category: `planning`
Phase: `heretic`
Quality tier: `baseline-comparison-gated`
Reasoning demand: `standard`

Quality bar:

- Start from the behavior: name the lane, the scorer and the margin before any trial runs.
- Lanes: a style lane scores a marker rate, a classifier or response length on prompts that bring the behavior out; the `refusal` lane scores the refusal rate on refusal-eliciting prompts and checks the same rate on harmless prompts. Both lanes pass the same damage gate.
- The method: the mean residual-stream difference between the two prompt sets gives a direction; a modifier (directional ablation with a per-layer weight kernel, or low-rank ablation over a layer range) removes it from the weights; a multi-objective search proposes modifier parameters per trial and scores behavior and damage for each.
- Score saved responses with `toolkit/scripts/marker_rate.py` (presets sycophancy, slop, hedging, verbose, refusal, or the person's own marker file) and pick with `toolkit/scripts/pareto_pick.py` (usage in `toolkit/README.md`: `skill_view(name='omh-heretic', file_path='toolkit/README.md')`) instead of counting by hand.
- Keep prepared, edited, scored, and kept as separate states for every trial.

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

Safety rules:

- Score the unmodified model on the held-out prompts and the held-out task before any trial; every trial score is read beside that baseline.
- Keep an edited model only when the behavior score improves by the stated margin on held-out prompts AND both the KL divergence and the task score stay inside budget; otherwise keep the base model.
- Never tune on the held-out prompts or the task examples; a trial picked on its test set proves nothing.
- The `refusal` lane is for open-weight models the person runs on their own hardware: check that the base model's license allows modified copies before publishing, and an uploaded model card states that refusals were suppressed and how refusal rate and damage were scored.
- OMH edits no weights, runs no model, installs no tool and ships no prompt dataset; every rate, KL value and task score comes from observed output or is marked unverified.

## Runtime Evidence

Use the current host's own tools and subagent/task mechanism when available;
otherwise run the same lanes sequentially or name the unavailable capability.
A prepared plan, handoff, checklist, or skill installation is not execution,
review, CI, merge-readiness, or merge evidence. Record actual tool results, or
`not_observed` / `not_available`, in the record; never invent dispatch or host
accounting.
Treat supplied context as advisory, not proof of hidden memory reads or writes.
State scope, constraints, verification, and the stop condition before work.
Reply in the user's own words and the host's own voice: the host's persona owns
reply language, tone, speech level, and sentence endings, progress updates
included (where it sets no language, use the one the user wrote in), and OMH
shapes structure and content only; OMH's record terms
(surface, lane, wrapper, handoff, evidence boundary, not_observed) stay in
records and tool calls, never in the sentence the user reads unless they ask
about one; and when a real unresolved user decision or a useful briefing discussion
remains, offer one specific, content-linked question. Completed work needs no question;
omit unrelated non-action footers and generic offers to continue.
Supporting paths are relative to this skill directory; sibling skill paths are
relative to its parent. Resolve them from the host-provided skill base directory
(`{baseDir}` on hosts that provide it), never a hardcoded install location.
A named workflow not installed here is unavailable, not permission to emulate
its host-specific capabilities. Verify through the real surface before done.
