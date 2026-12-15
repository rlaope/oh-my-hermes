"""Focused art direction for standalone skill installs and Hermes."""

from __future__ import annotations

from ..catalogs.design_craft import CAPABILITIES, INTENTS, STUDIES


REFERENCE = "references/design-study.md"
_INSPECTION_ONLY = {"visual-qa", "browser-operator", "ultraqa", "design-quality-gate", "media-input-operator"}

# Local pointers also work when a host installs just one skill. Adjacent
# workflows take this branch only when their deliverable has a visual surface.
FOCUS = {
    "design-orchestration": ("Let the brief set the direction. Keep the model free to invent a better approach within the locked constraints.", ()),
    "design-quality-gate": ("Choose the format's proof and a counterexample before grading polish.", ("poster", "photo", "web", "motion", "deck", "print", "identity", "type", "scene")),
    "frontend": ("Choose layout by task and test a real state change across the wrap breakpoint.", ("web", "terminal", "type", "scene", "chart")),
    "frontend-refactor": ("For visible changes, preserve the task, focus and scroll through the refactor.", ("web",)),
    "apple-design": ("Test the same action through a size change and a change in accessibility settings.", ("native", "photo", "identity")),
    "img-summary": ("Separate exact copy from art direction and protect unchanged areas in photo edits.", ("poster", "photo", "type", "identity")),
    "show-reel": ("Choose a cut or continuous shot by what the viewer needs to follow. Verify the final encode.", ("motion", "photo", "scene", "type")),
    "sprite-forge": ("Prove the key pose, contact and pivot through the loop at game scale.", ("sprite",)),
    "visual-qa": ("Challenge the weakest state and separate missing evidence from a located defect.", ("web", "motion", "photo", "poster", "sprite", "scene", "type", "terminal", "native")),
    "accessibility-audit": ("Test recovery and announcements independently of the visual check.", ("access",)),
    "award-bar-score": ("For visual judging, separate disqualifying faults from preference and check for order bias.", ()),
    "materials-package": ("For visual materials, fit the hierarchy to viewing distance and reopen the final format.", ("deck", "print", "poster")),
    "report-package": ("For visual reports, preserve the comparison and its source across page breaks.", ("chart", "print")),
    "deliverable-package": ("For visual exports, check the delivered format against the approved source.", ("print", "deck", "motion")),
    "codebase-uml": ("Trace an actual dependency through the rendered graph at chat size.", ("diagram",)),
    "verification-gate": ("For visual changes, link the checked revision to a fresh render and the observed action or playback.", ()),
    "media-input-operator": ("For design evidence, distinguish visible text and subject detail from temporal and audio observations.", ("photo", "motion")),
    "data-analysis": ("For charts, test whether a reader can recover a value and its uncertainty.", ("chart",)),
    "geospatial-analysis": ("For maps, challenge the encoding, legend and spatial conclusion at different scales.", ("map",)),
    "localization-review": ("For rendered copy, test glyph fallback, reading order and reflow under expansion.", ("access", "type")),
    "decision-prototype": ("For a visual decision, vary only the mechanism under test and preserve the task.", ()),
    "ai-slop-cleaner": ("For UI review, distinguish a harmful default from an intentional brand constraint.", ("web",)),
    "skill-eval": ("For design evaluations, isolate brief families and reverse blinded presentation order.", ()),
    "loop": ("For visual iterations, keep the strongest valid render and test a neighboring state.", ()),
    "agent-evaluation": ("For visual tasks, compare the full guidance with a minimal brief at equal cost. Calibrate preference separately from task success.", ()),
    "browser-operator": ("For design captures, match revision, data, viewport, fonts and motion state. Record differences that limit comparison.", ("web",)),
    "ultraqa": ("For visible defects, reproduce the failing state and a neighboring state. Keep visual judgment with the visual QA owner.", ("web", "access")),
    "content-operator": ("For visual copy, test the headline, required details and next action at the actual crop and reading size.", ("poster", "type")),
    "source-finder": ("For visual references, preserve provenance and usage limits. Include a different solution to the same task.", ()),
    "research": ("For design research, seek disconfirming examples and distinguish observed behavior from stylistic inference.", ()),
    "curriculum-design": ("For visual teaching material, verify that learners can trace the example and access the same evidence without the graphic.", ("deck", "diagram")),
    "idea-to-deploy": ("For a visual handoff, carry the approved direction and check the primary task on the delivered revision.", ("web",)),
}

_METHOD = """## Set the boundary

Use this only for a visual task. Keep the owning skill's scope. Identify the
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
    return f"{lead} Use `{REFERENCE}` for relevant checks. Techniques are optional."


def design_study_reference(name: str) -> str:
    lead, surfaces = FOCUS[name]
    lines = ["# Design study", "", lead, "", _METHOD.rstrip(), ""]
    lines.extend(f"- **{mode.title()}** — {method}" for mode, method in INTENTS.items())
    if name in {"frontend", "visual-qa", "agent-evaluation", "skill-eval"}:
        lines.extend(["", "Agents with OMH installed can isolate one method via",
                      "`omh design study --surface web --intent verify --can pixels`.",
                      "Select the actual surface and declare only available inspection tools.",
                      "Use `--minimal` to omit technique examples and the optional stress test."])
    for surface in surfaces:
        study = STUDIES[surface]
        lines.extend(["", f"## {surface.title()}", "", study.question, ""])
        if name not in _INSPECTION_ONLY:
            lines.extend(f"- {technique}" for technique in study.techniques)
        lines.extend(["", f"**Optional stress test** — {study.challenge}", ""])
        for probe in study.probes:
            request = CAPABILITIES[probe.capability]
            lines.append(f"- **{probe.capability}** — {probe.check} If unavailable, {request[0].lower()}{request[1:]}")
    lines.extend(["", _REVIEW.rstrip()])
    if not surfaces or name in {"design-quality-gate", "visual-qa"}:
        lines.append(_EVALUATION.rstrip())
    return "\n".join(lines) + "\n"
