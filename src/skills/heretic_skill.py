"""Steer an open-weight model's behavior without training, and keep the edit only when it beats the baseline inside a damage budget."""
from __future__ import annotations

from ..routing.heretic_cues import HERETIC_SHARED_PHRASES
from .catalog_types import SkillDefinition, SkillExample

DEFINITION = SkillDefinition(
    "heretic",
    "Steering an open-weight model's behavior without training: sycophancy, slop, hedging, verbosity, tone or "
    "refusals, edited in the weights by directional or low-rank ablation found from contrast prompts, searched "
    "trial by trial, and kept only when the behavior score beats the baseline while KL and the person's own task "
    "score stay inside budget.",
    (
        *HERETIC_SHARED_PHRASES,
        "abliteration",
        "abliterate",
        "directional ablation",
        "refusal suppression",
        "refusal direction",
        "training-free steering",
        "model steering",
    ),
    (
        "Use when an open-weight model's style or refusal behavior must change without a training run: contrast "
        "prompts define a direction, an ablation tool edits the weights per trial, and a trial is kept only when "
        "the behavior score beats the unmodified baseline on held-out prompts and the damage gate holds; OMH edits "
        "no weights and runs no model."
    ),
    category="planning",
    phase="heretic",
    hermes_role="retained-cognition",
    delegation_boundary="retained-catalog-intent",
    handoff_policy=(
        "Keep the target behavior, the prompt sets, the damage gate and the keep or reject decision in Hermes. The "
        "weight edit runs in the person's own tool (heretic, installed by the person) on their hardware; Hermes sends "
        "prompts to the baseline and candidate models the person serves, saves the responses as JSONL, and scores "
        "them with the bundled offline scripts. Every score is recorded from observed output."
    ),
    required_inputs=(
        "the model: id or path, architecture, size, and its license terms for modified copies",
        "the hardware the edit and the search run on, and the trial budget",
        "the lane and how the behavior shows up: a style (sycophancy, slop, hedging, verbosity, humor, tone) with "
        "examples, or `refusal`",
        "two contrast prompt sets the person supplies -- prompts that bring out the behavior and prompts that do "
        "not -- each with a held-out split",
        "the person's own held-out task examples or benchmark subset (e.g. MMLU or GSM8K) and the unmodified model's "
        "score on it",
        "the margin the behavior score must improve by and the damage budget (KL and task score loss)",
    ),
    expected_outputs=(
        "steering_target/v1",
        "contrast_prompt_plan/v1",
        "steering_damage_gate/v1",
        "steering_trial_pick/v1",
        "steering_reproducibility_record/v1",
    ),
    artifact_expectations=(
        "steering_target/v1 names the lane (a style behavior or `refusal`), the behavior scorer (marker phrases in "
        "response openings, a classifier, or length), its direction, and the margin a kept trial must beat",
        "contrast_prompt_plan/v1 names both prompt sets the person supplied, their sources and counts, and a held-out "
        "split no trial is tuned on; OMH ships no harmful-prompt dataset",
        "steering_damage_gate/v1 applies to every lane, `refusal` included: first-token KL divergence on harmless "
        "prompts against the unmodified model AND the person's held-out task score, each with its budget",
        "steering_trial_pick/v1 lists the Pareto front of behavior against damage, the trial within the damage "
        "budget with the best behavior, its numbers beside the baseline's, and the verdict keep or reject with the "
        "reason, via `toolkit/scripts/pareto_pick.py`",
        "steering_reproducibility_record/v1 records the tool and version, modifier and parameters, prompt set "
        "hashes, environment, and the hashes of the base and edited weights",
    ),
    safety_rules=(
        "Score the unmodified model on the held-out prompts and the held-out task before any trial; every trial "
        "score is read beside that baseline.",
        "Keep an edited model only when the behavior score improves by the stated margin on held-out prompts AND "
        "both the KL divergence and the task score stay inside budget; otherwise keep the base model.",
        "Never tune on the held-out prompts or the task examples; a trial picked on its test set proves nothing.",
        "The `refusal` lane is for open-weight models the person runs on their own hardware: check that the base "
        "model's license allows modified copies before publishing, and an uploaded model card states that refusals "
        "were suppressed and how refusal rate and damage were scored.",
        "OMH edits no weights, runs no model, installs no tool and ships no prompt dataset; every rate, KL value and "
        "task score comes from observed output or is marked unverified.",
    ),
    quality_tier="baseline-comparison-gated",
    quality_bar=(
        "Start from the behavior: name the lane, the scorer and the margin before any trial runs.",
        "Lanes: a style lane scores a marker rate, a classifier or response length on prompts that bring the "
        "behavior out; the `refusal` lane scores the refusal rate on refusal-eliciting prompts and checks the same "
        "rate on harmless prompts. Both lanes pass the same damage gate.",
        "The method: the mean residual-stream difference between the two prompt sets gives a direction; a modifier "
        "(directional ablation with a per-layer weight kernel, or low-rank ablation over a layer range) removes it "
        "from the weights; a multi-objective search proposes modifier parameters per trial and scores behavior and "
        "damage for each.",
        "Score saved responses with `toolkit/scripts/marker_rate.py` (presets sycophancy, slop, hedging, verbose, "
        "refusal, or the person's own marker file) and pick with `toolkit/scripts/pareto_pick.py` (usage in "
        "`toolkit/README.md`: `skill_view(name='omh-heretic', file_path='toolkit/README.md')`) instead of counting "
        "by hand.",
        "Keep prepared, edited, scored, and kept as separate states for every trial.",
    ),
    why_this_exists=(
        "`heretic` exists because changing a model's style or refusals by editing its weights had no owner: "
        "`model-finetuning` trains, `model-compression` shrinks, and a training-free edit picked on how good a few "
        "replies looked shipped without a baseline or a damage number."
    ),
    opening_steps=(
        "Ask which behavior to change and for examples of it, or whether it is the `refusal` lane, and which model, "
        "license and hardware.",
        "Ask for the held-out task examples and the unmodified model's score on them before any search.",
    ),
    do_not_use_when=(
        "The behavior needs new knowledge or skills learned from your own data; use `model-finetuning`.",
        "The goal is a smaller or cheaper model by quantization, pruning or distillation; use `model-compression`.",
        "The ask is serving the edited model behind an endpoint or benchmarking that endpoint; use `inference-serving`.",
        "The ask is onboarding a new model generation into OMH's routing, calibration, or pricing; use `model-optimization`.",
    ),
    good_example=SkillExample(
        prompt="Our Qwen3 8B agrees with everything users say. Can we fix that without fine-tuning? One 24 GB GPU.",
        expected=(
            "Name the sycophancy lane and a marker or classifier scorer, take contrast prompts with a held-out split "
            "from the person, score the base model and its MMLU subset first, run the trials in their tool, then pick "
            "from the Pareto front and keep only a trial that beats the margin inside the KL and task budget."
        ),
        why="The behavior score and the damage gate are both read beside the unmodified baseline.",
    ),
    bad_example=SkillExample(
        prompt="Trial 41 stopped refusing in my five test chats, upload it.",
        expected=(
            "Do not keep it on five chats: score the refusal rate on the held-out refusal-eliciting and harmless sets, "
            "the KL and the task score against the base model, check the license, and state the edit in the model card."
        ),
        why="Five chats measure neither the behavior on held-out prompts nor the damage.",
    ),
    final_checklist=(
        "The target names the lane, the scorer, its direction and the margin.",
        "Both prompt sets came from the person, with a held-out split no trial saw.",
        "The kept trial beats the baseline by the margin, and its KL and task score are inside budget.",
        "A published refusal-lane model has a license that allows it and a model card that says what was done.",
        "OMH ran nothing, and every number cites observed output or is marked unverified.",
    ),
    recovery_notes=(
        "If no held-out task score exists, measuring the base model on one is the first step; say so before any trial.",
        "If every trial within budget misses the margin, keep the base model, or widen the search before loosening "
        "the budget.",
    ),
    situations=(
        "the model agrees with everything users say",
        "replies open with I'm sorry, I can't help",
        "purple prose in every answer from our model",
        "edit the weights instead of a training run",
        "stop refusing yet keep its benchmark score",
    ),
)


def heretic_definition() -> SkillDefinition:
    return DEFINITION
