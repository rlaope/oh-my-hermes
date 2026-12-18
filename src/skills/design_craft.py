"""Focused art direction for standalone skill installs and Hermes."""

from __future__ import annotations

from ..catalogs.design_craft import CAPABILITIES, INTENTS, INTERACTION_TRIALS, STUDIES
from .design_color import COLOR_METHODS
from .design_copy import COPY_METHODS
from .design_interaction import INTERACTION_METHODS


REFERENCE = "references/design-study.md"
INTERACTION_REFERENCE = "references/interaction-engineering.md"
_INSPECTION_ONLY = {"visual-qa", "browser-operator", "ultraqa", "design-quality-gate", "media-input-operator"}
_INTERACTION_CREATORS = {"frontend", "apple-design", "decision-prototype", "design-orchestration"}
_COPY = {
    "content-operator", "localization-review", "frontend", "apple-design", "design-orchestration",
    "img-summary", "show-reel", "materials-package", "report-package", "curriculum-design",
}
_COLOR = {
    "design-orchestration", "frontend", "apple-design", "img-summary", "show-reel", "sprite-forge",
    "materials-package", "report-package", "codebase-uml", "data-analysis", "geospatial-analysis",
    "decision-prototype", "curriculum-design",
}
_CHECK_COPY_COLOR = {
    "design-quality-gate", "visual-qa", "accessibility-audit", "frontend-refactor",
    "ai-slop-cleaner", "localization-review", "ultraqa",
}

# Local pointers also work when a host installs just one skill. Adjacent
# workflows take this branch only when their deliverable has a visual surface.
FOCUS = {
    "design-orchestration": ("Let the brief set the direction. Keep the model free to invent a better approach within the locked constraints.", ("interaction",)),
    "design-quality-gate": ("Choose the format's proof and a counterexample before grading polish.", ("poster", "photo", "web", "motion", "deck", "print", "identity", "type", "scene", "interaction")),
    "frontend": ("Choose layout by task and test a real state change across the wrap breakpoint.", ("web", "terminal", "type", "scene", "chart", "interaction")),
    "frontend-refactor": ("For visible changes, preserve the task, focus and scroll through the refactor.", ("web", "interaction")),
    "apple-design": ("Test the same action through a size change and a change in accessibility settings.", ("native", "photo", "identity", "interaction")),
    "img-summary": ("Separate exact copy from art direction and protect unchanged areas in photo edits.", ("poster", "photo", "type", "identity")),
    "show-reel": ("Choose a cut or continuous shot by what the viewer needs to follow. Verify the final encode.", ("motion", "photo", "scene", "type")),
    "sprite-forge": ("Prove the key pose, contact and pivot through the loop at game scale.", ("sprite",)),
    "visual-qa": ("Challenge the weakest state and separate missing evidence from a located defect.", ("web", "motion", "photo", "poster", "sprite", "scene", "type", "terminal", "native", "interaction")),
    "accessibility-audit": ("Test recovery and announcements independently of the visual check.", ("access", "interaction")),
    "award-bar-score": ("For visual judging, separate disqualifying faults from preference and check for order bias.", ()),
    "materials-package": ("For visual materials, fit the hierarchy to viewing distance and reopen the final format.", ("deck", "print", "poster")),
    "report-package": ("For visual reports, preserve the comparison and its source across page breaks.", ("chart", "print")),
    "deliverable-package": ("For visual exports, check the delivered format against the approved source.", ("print", "deck", "motion")),
    "codebase-uml": ("Trace an actual dependency through the rendered graph at chat size.", ("diagram",)),
    "verification-gate": ("For visual changes, link the checked revision to a fresh render and the observed action or playback.", ()),
    "media-input-operator": ("For design evidence, distinguish visible text and subject detail from temporal and audio observations.", ("photo", "motion")),
    "data-analysis": ("For charts, test whether a reader can recover a value and its uncertainty.", ("chart",)),
    "geospatial-analysis": ("For maps, challenge the encoding, legend and spatial conclusion at different scales.", ("map",)),
    "localization-review": ("Review Korean and English in context. Check glyph fallback, reading order and reflow under expansion.", ("access", "type")),
    "decision-prototype": ("For a visual decision, vary only the mechanism under test and preserve the task.", ("interaction",)),
    "ai-slop-cleaner": ("For UI review, distinguish a harmful default from an intentional brand constraint.", ("web",)),
    "skill-eval": ("For design evaluations, isolate brief families and reverse blinded presentation order.", ()),
    "loop": ("For visual iterations, keep the strongest valid render and test a neighboring state.", ()),
    "agent-evaluation": ("For visual tasks, compare the full guidance with a minimal brief at equal cost. Calibrate preference separately from task success.", ()),
    "browser-operator": ("For design captures, match revision, data, viewport, fonts and motion state. Record differences that limit comparison.", ("web", "interaction")),
    "ultraqa": ("For visible defects, reproduce the failing state and a neighboring state. Keep visual judgment with the visual QA owner.", ("web", "access", "interaction")),
    "content-operator": ("Polish Korean or English in the author's voice. Test visible copy and the next action at reading size.", ("poster", "type")),
    "source-finder": ("Visual sources", ()),
    "research": ("Visual research", ()),
    "web-research": ("Design research", ()),
    "curriculum-design": ("For visual teaching material, verify that learners can trace the example and access the same evidence without the graphic.", ("deck", "diagram")),
    "idea-to-deploy": ("For a visual handoff, carry the approved direction and check the primary task on the delivered revision.", ("web",)),
}

_METHOD = """## Set the boundary

Keep the owning skill's scope. For visual work, identify the
audience, first read or action, protected facts and delivery conditions.
Respect the brief, approved system, access, rights and required evidence.
Keep private inputs in the host's working context.

**Start without a recipe.** Work from the actual content first. If the
direction already works, skip the technique lists. For an unresolved problem,
read only the relevant section. Adapt, combine, replace or ignore every
example. An original approach is welcome. No points for following a recipe,
novelty alone or using more effects. Keep a working convention when it serves
the task. Follow explicit option requests and the owning workflow's contracts.

"""

_REVIEW = """## Run a bounded review

- **Calibrate to the task.** Test the hardest small sample first, such as a
  mixed-script line, a masked edge or a motion seam. Use the actual tools and
  observed failure to divide work. A model name says nothing about access.
  For limited context, keep the locked facts and one relevant check in view.
  Move drifting text, layout or timing into editable type, grids or keyframes.
  Never silently switch providers or spend extra attempts.
- **Inspect independently.** Give the reviewer the brief and fresh artifact
  without the author's pitch. Check facts, access and task success before
  taste. Report the location or time, expected result, observed difference
  and smallest repair. Name the successful detail to preserve. For conflicting
  taste preferences, show the tradeoff and retain the approved direction.
  Test destructive variants only on a copy. A text-only reviewer can prepare checks. Pixels cannot
  prove interaction, playback or sound. Leave absent evidence unobserved.
- **Stop deliberately.** Set an attempt budget. Change one cause, repeat the
  matched capture and check a neighboring state. Retain the strongest valid
  revision if the next one regresses. Stop on satisfied criteria or report
  unresolved defects when budget runs out. Follow the owning workflow's
  acceptance and approval requirements throughout.
"""

_PAIR_CHECK = """## Check copy and color in place

Compare the actual Korean or English with its source and surrounding voice.
Check amounts, units, negation, deadlines and exceptions at the decision point.
Compare the sequence implied by the words with the observed behavior.
For multi-step controls distinguish selection, action and result, including
where it appears. Try a long name and a narrow viewport. Locate any change
of meaning or clipped condition.

Check selection, focus and error together without hue. Inspect the weakest
text and control pairs in each supported theme, including overlays and
image crops. Record the state, adjacent colors and what remains ambiguous.
Report findings within the owning workflow. Preserve approved copy and
colors during behavior-locked cleanup.
"""

_CONTRAST = """With OMH installed, compare sampled sRGB pairs offline using
`omh design contrast --ink '#14325099' --against '#FAF5EB' --role text`.
Repeat `--against` for additional opaque backgrounds. A computed ratio
cannot establish how a screen renders or whether it is accessible."""

_EVALUATION = """
## Compare skill revisions

Before tuning, reserve independent brief families and negative controls such as
an exact-copy repair and a metadata-only check. Keep translations, crops and
paraphrases in one family. Retire any holdout that informed a rule. Include
different densities, scripts, brands and media. Freeze the source, model and
tools, settings, viewport, assets, budget and seeds where available. Run fresh
matched attempts and retain failures. Unknown conditions limit the claim.
Include a minimal-brief run at equal budget with the same evidence checks.
Track whether unrelated briefs converge on one appearance or a change helps
only one model. Remove advice that adds cost without fixing a recurring
failure. Recheck the comparison when the model or renderer changes.

Judge required facts and functional outcomes separately. For preference, hide
revision labels, swap order and treat disagreement as unresolved. Ask people
to calibrate taste and review conflicts. Report ties, missing pairs and
regressions alongside wins. An example pair illustrates behavior. Any lift
claim needs a separate controlled evaluation under the skill evaluation rules.
"""


def design_study_pointer(name: str) -> str:
    if name not in FOCUS:
        return ""
    lead, _ = FOCUS[name]
    # Keep the primary retrieval method in the first read on narrow hosts.
    if name in {"source-finder", "research", "web-research"}:
        return f"{lead} → `{REFERENCE}`"
    if "interaction" in FOCUS[name][1]:
        return f"{lead} Optional studies: `{REFERENCE}`. For interaction checks use `{INTERACTION_REFERENCE}`."
    return f"{lead} Use `{REFERENCE}` for relevant checks. Techniques are optional."


def design_study_reference(name: str) -> str:
    lead, surfaces = FOCUS[name]
    lines = ["# Design study", "", lead, ""]
    if name in _COPY:
        lines.extend(["For prose alone, use **Editing Korean and English in context** and skip visual studies.",
                      "For locked wording, check fit without rewriting it.", ""])
    lines.extend([_METHOD.rstrip(), ""])
    if name in {"source-finder", "research", "web-research"}:
        lines.extend(["", "For each reference, record its source, usage limits, observed behavior",
                      "and the inference it supports. Include a different solution to the same",
                      "task and an example that challenges the emerging direction."])
    lines.extend(f"- **{mode.title()}** — {method}" for mode, method in INTENTS.items())
    if name in {"frontend", "visual-qa", "agent-evaluation", "skill-eval"}:
        lines.extend(["", "Agents with OMH installed can isolate one method via",
                      "`omh design study --surface web --intent verify --can pixels`.",
                      "Select the actual surface and declare only available inspection tools.",
                      "Use `--minimal` to omit technique examples and the optional stress test."])
    for surface in surfaces:
        study = STUDIES[surface]
        lines.extend(["", f"## {surface.title()}", "", study.question, ""])
        if name not in _INSPECTION_ONLY and (surface != "interaction" or name in _INTERACTION_CREATORS):
            lines.extend(f"- {technique}" for technique in study.techniques)
        lines.extend(["", f"**Optional stress test** — {study.challenge}", ""])
        for probe in study.probes:
            request = CAPABILITIES[probe.capability]
            lines.append(f"- **{probe.capability}** — {probe.check} If unavailable, {request[0].lower()}{request[1:]}")
    if "interaction" in surfaces:
        lines.extend(["", f"For interaction patterns and recovery checks, see `{INTERACTION_REFERENCE}`."])
    if name in _COPY:
        lines.extend(["", COPY_METHODS.rstrip()])
    if name in _COLOR:
        lines.extend(["", COLOR_METHODS.rstrip()])
    if name in _CHECK_COPY_COLOR:
        lines.extend(["", _PAIR_CHECK.rstrip()])
    if name in _COLOR or name in _CHECK_COPY_COLOR:
        lines.extend(["", _CONTRAST])
    lines.extend(["", _REVIEW.rstrip()])
    if not surfaces or name in {"design-quality-gate", "visual-qa", "design-orchestration", "decision-prototype"}:
        lines.append(_EVALUATION.rstrip())
    return "\n".join(lines) + "\n"


def interaction_reference(name: str) -> str:
    """Let an isolated host load only the relevant motion and behavior checks."""
    lines = ["# Interaction studies", ""]
    if name in _INTERACTION_CREATORS:
        lines.extend([INTERACTION_METHODS.rstrip(), ""])
    lines.extend([
        "## Interaction checks", "",
        "Use a matching case only for interactive work. For other patterns, specify",
        "the initial state, input, interruption and expected outcome in the same way.",
        "Keep live effects out of the test. Use a reversible fixture. Record the",
        "actual device, input path, observed outcome and gaps in the host's evidence.",
        "With OMH installed, agents can isolate a check via",
        "`omh design study --surface interaction --intent verify --pattern drag`.", "",
    ])
    for pattern, trial in INTERACTION_TRIALS.items():
        lines.extend([f"### {pattern.title()}", "", trial.exercise, trial.interrupt,
                      f"**Expected** — {trial.expected}", ""])
    return "\n".join(lines)
