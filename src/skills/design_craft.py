"""Focused art direction for standalone skill installs and Hermes."""

from __future__ import annotations

from ..catalogs.design_craft import CAPABILITIES, INTENTS, INTERACTION_TRIALS, STUDIES
from .design_color import COLOR_METHODS
from .design_copy import COPY_METHODS
from .design_interaction import INTERACTION_METHODS


REFERENCE = "references/design-study.md"
INTERACTION_REFERENCE = "references/interaction-engineering.md"
_INSPECTION_ONLY = {"visual-qa", "browser-operator", "ultraqa", "media-input-operator"}
_INTERACTION_CREATORS = {"frontend", "apple-design", "decision-prototype"}
_COPY = {
    "content-operator", "localization-review", "frontend", "apple-design",
    "img-summary", "show-reel", "materials-package", "report-package", "curriculum-design",
}
_COLOR = {
    "frontend", "apple-design", "img-summary", "show-reel", "sprite-forge", "terminal-theme",
    "materials-package", "report-package", "codebase-uml", "data-analysis", "geospatial-analysis",
    "decision-prototype", "curriculum-design",
}
_CHECK_COPY_COLOR = {
    "visual-qa", "accessibility-audit", "frontend-refactor",
    "ai-slop-cleaner", "localization-review", "ultraqa",
}

# Local pointers also work when a host installs just one skill. Adjacent
# workflows take this branch only when their deliverable has a visual surface.
FOCUS = {
    "terminal-theme": ("Check text, cursor and selection over the actual background at different window sizes.", ("terminal",)),
    "lifecycle-growth": ("For visible onboarding, test the promised result and an equally usable way to decline.", ("access",)),
    "frontend": ("Choose layout by task and test a real state change across the wrap breakpoint.", ("web", "terminal", "type", "scene", "chart", "interaction")),
    "frontend-refactor": ("For visible changes, preserve the task, focus and scroll through the refactor.", ("web", "interaction")),
    "apple-design": ("Test the same action through a size change and a change in accessibility settings.", ("native", "photo", "identity", "interaction")),
    "img-summary": ("Separate exact copy from art direction and protect unchanged areas in photo edits.", ("poster", "photo", "type", "identity", "feed")),
    "show-reel": ("Choose a cut or continuous shot by what the viewer needs to follow. Verify the final encode.", ("motion", "photo", "scene", "type", "feed")),
    "sprite-forge": ("Prove the key pose, contact and pivot through the loop at game scale.", ("sprite",)),
    "visual-qa": ("Challenge the weakest state and separate missing evidence from a located defect.", ("web", "motion", "photo", "poster", "deck", "print", "identity", "sprite", "scene", "type", "terminal", "native", "interaction", "feed")),
    "accessibility-audit": ("Test recovery and announcements independently of the visual check.", ("access", "interaction")),
    "materials-package": ("For visual materials, fit the hierarchy to viewing distance and reopen the final format.", ("deck", "print", "poster")),
    "report-package": ("For visual reports, preserve the comparison and its source across page breaks.", ("chart", "print")),
    "deliverable-package": ("For visual exports, check the delivered format against the approved source.", ("print", "deck", "motion")),
    "codebase-uml": ("Trace an actual dependency through the rendered graph at chat size.", ("diagram",)),
    "verification-gate": ("For visual changes, link the checked revision to a fresh render and the observed action or playback.", ()),
    "media-input-operator": ("For design evidence, distinguish visible text and subject detail from temporal and audio observations.", ("photo", "motion", "feed")),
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
    "content-operator": ("Polish Korean or English in the author's voice. Test visible copy and the next action at reading size.", ("poster", "type", "feed")),
    "source-finder": ("Visual sources", ()),
    "research": ("Visual research", ()),
    "web-research": ("Design research", ()),
    "curriculum-design": ("For visual teaching material, verify that learners can trace the example and access the same evidence without the graphic.", ("deck", "diagram")),
    "idea-to-deploy": ("For a visual handoff, carry the approved direction and check the primary task on the delivered revision.", ("web",)),
}

# Paired situations isolate a decision that should change, or stay fixed,
# when the task changes. Only the owning skill loads its comparison.
TRANSFER = {
    "frontend": "A first visit may need one explanatory example. A returning operator may need the last filter and a dense queue. Try the same data in both tasks and time the first correct action.",
    "frontend-refactor": "Compare a bookmarked deep link with a fresh visit. A cleaner shell that resets a filter or steals the caret changes the workflow.",
    "terminal-theme": "Compare a sparse prompt with a selected multiline error over the busiest crop. Inspect dim ANSI text, the caret and selection independently. Keep the requested mood where all three survive.",
    "lifecycle-growth": "Compare a new arrival with someone who already took the action elsewhere. Suppress obsolete prompts and test dismissal, consent withdrawal and return without penalty.",
    "apple-design": "Compare a frequent one-handed action with the same action in a resizable keyboard-driven window. Check reach, focus and continuity. Verify sufficient separation with transparency reduced before adding material effects.",
    "img-summary": "A reference edit may require identical framing. A sequence explaining scale may require a wider crop. State which landmarks must register and which can move before generating another image.",
    "show-reel": "Compare an uninterrupted demonstration with an edited explanation. If timing is evidence, preserve the wait and the input. If only the outcome matters, test a still before spending on motion.",
    "sprite-forge": "Compare an intentional held pose with a one-frame hitch. Step through the authored exposures and the runtime loop separately. Preserve designed holds that land on cue.",
    "visual-qa": "Compare a deliberately sparse empty state with the same view under load. Locate the first lost distinction. Similar styling across a product family can be a requirement.",
    "accessibility-audit": "A persistent live counter may need quiet updates while a failed submission needs prompt feedback. Compare the announcement order during idle, burst and recovery.",
    "materials-package": "A talk can rely on a speaker. A handout must carry the omitted premise. Check what a reader can infer with the speaker absent.",
    "report-package": "Compare an executive summary with the source table on its own page. Keep units, denominators and caveats attached when either is shared alone.",
    "deliverable-package": "Compare the editable master with the recipient's reopened copy. Check fallback fonts, hidden layers and crop changes before accepting byte delivery as visual fidelity.",
    "codebase-uml": "Follow a request path and an ownership boundary separately. An arrow that means both can reverse the reader's conclusion. Trace it to the source.",
    "verification-gate": "A screenshot can support a wrapping finding. An undo claim needs the changed and restored state on the same build. Withhold only conclusions missing their evidence.",
    "media-input-operator": "Compare the preview with the source media at the claimed time. A selected poster frame can omit a delay or obscure a transient failure.",
    "data-analysis": "Compare the largest absolute change with the largest proportional change. Label the baseline and check whether the ordering reverses for a small group.",
    "geospatial-analysis": "Compare a count with exposure-adjusted values where valid. Separate an unmeasured region from a measured zero at each zoom.",
    "localization-review": "Compare a short action with a plural, a mixed-direction account name and a negative amount. Check sign placement and spoken order after truncation.",
    "decision-prototype": "Compare a first attempt with a repeat after interruption. A helpful explanation can become friction. Hold content and task constant when testing the mechanism.",
    "ai-slop-cleaner": "Compare a repeated decoration with a repeated state indicator. Remove one on a copy. If position or severity becomes harder to infer, preserve the signal.",
    "skill-eval": "Pair a free-direction task with a locked repair. Count an unsolicited redesign as a repair failure even when the new composition wins a preference vote.",
    "loop": "Repeat the current favorite on an unseen neighboring case. If it works only on the tuned example, restore the stronger general revision and record the exception.",
    "agent-evaluation": "Contrast unseen product families with a same-brand consistency task. Score useful adaptation separately from required repetition and record unsupported visual judgments.",
    "browser-operator": "Compare cold navigation with a warm return. Mark the first usable state and restored scroll separately. Do not infer load speed from a settled capture.",
    "ultraqa": "Compare first use with a retry after an interruption. Check whether the original repair introduces a second submission or loses the result on return.",
    "content-operator": "Compare a post in the feed with its linked first screen. A launch claim should identify the same action, eligibility and result after the tap. Distinguish paid placements from organic posts.",
    "source-finder": "Trace a popular screenshot to a dated release and a live example where available. Record which revision it represents. A repost of the same asset supplies no independent corroboration.",
    "research": "Contrast a successful launch with a comparable quiet release. Check distribution, audience and exposure before attributing reach to a design choice.",
    "web-research": "Compare a current shipped interaction with the announcement. Date both observations and record device, placement, access limits and any intervening change.",
    "curriculum-design": "Contrast copying the worked example with solving a new one. Remove the cue that gives away the answer and check whether the learner can still explain the step.",
    "idea-to-deploy": "Compare an authenticated preview with the actual entry route for a new visitor. Recheck the promised task with real permissions, loading and failure states.",
}

_CADENCE = """## Check timing when it matters

Keep input, callback, presentation and encoded timestamps separate. Record
device, refresh mode, power setting, capture overhead and the active window.
Separate cold start and resume from steady motion. Compare the worst interval
with the action at that time and check a slower device or reduced motion.
At 120 Hz a fixed slot lasts about 8.33 ms. A 60 fps recording cannot show
every such presentation. A callback alone cannot prove a visible frame.

For one active trace, OMH can summarize supplied intervals offline with
`omh design cadence --source callback --fps 120 --intervals-ms 8.3 8.4 25 8.3 --json`.
Use the real source and target. For variable displays use `--variable-refresh`.
Treat a timing outlier as a lead. Confirm it in the relevant trace or playback
and preserve intentional holds.
"""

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

To flag repeated choices with OMH, use opaque IDs, one decision at a time.
`omh design repetition --axis layout --sample checkout centered --sample ops centered --locked brand centered --missing onboarding --json`
Group related samples under the same family. Count required matches separately.
Inspect each flag against the brief. Shared conventions can serve distinct tasks.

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
    lines.extend([_METHOD.rstrip(), "", "## Check the assumption", "", TRANSFER[name], ""])
    if {"motion", "interaction", "sprite"}.intersection(surfaces):
        lines.extend([_CADENCE.rstrip(), ""])
    if name in {"source-finder", "research", "web-research"}:
        lines.extend([
            "When recency matters, compare a dated primary release with the current",
            "implementation and a different solution to the same task. Record URL,",
            "revision or capture date, usage limits, what was visible and what is",
            "inferred. Recheck on a renderer, platform or release change. If access",
            "is stale or missing, label the gap. Do not call a cached example current.",
            "Compare growth over the same window and population. Separate reach,",
            "retention and completed tasks. Keep ads and organic distribution apart.",
            "Transfer one mechanism with a counterexample and a fallback. Do not",
            "import another product's assets, copy or tokens without authorization.", "",
        ])
    modes = ("verify",) if name in _INSPECTION_ONLY else INTENTS
    lines.extend(["## Choose the requested scope", ""])
    lines.extend(f"- **{mode.title()}** — {INTENTS[mode]}" for mode in modes)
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
    if not surfaces or name in {"visual-qa", "decision-prototype"}:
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
