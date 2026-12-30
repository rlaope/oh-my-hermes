# Design study

For a visual decision, vary only the mechanism under test and preserve the task.

## Set the boundary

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

## Check the assumption

Compare a first attempt with a repeat after interruption. A helpful explanation can become friction. Hold content and task constant when testing the mechanism.

## Check timing when it matters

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

## Choose the requested scope

- **Explore** — Start from the brief, audience and protected facts. Develop your own direction before reading examples. If a choice is unresolved, explore independent alternatives before critique. Render options before presenting a choice.
- **Match** — Lock the approved reference, brand and behavior. Measure anchors, type, color and timing in matched conditions. Preserve intentional likeness and explain unavoidable differences.
- **Repair** — Reproduce one defect. Protect everything outside the requested change. Repair the smallest cause, recapture the same state and check a neighboring state for regressions.
- **Verify** — Review the delivered revision read-only. Name the expected result before inspection. Separate a located failure from an unobserved check and a taste preference.

## Interaction

What should respond immediately, what stays provisional and what commits the user's intent?

- For a precision tool, let a coarse drag cover distance and offer a fine adjustment near the target. Show the preview in place, with a clear way back.
- For an explorable diagram, link a selection to the same item across views. Leave a visible reference when zoom changes the level of detail. Offer a way to clear the selection.
- For a transition, carry a distinctive edge or shared shape between states. Retarget from the current pose on reversal. A direct state change can be better for frequent work.
- For a spatial or playful surface, make one material property respond to input such as pressure or speed. Retain the action on ordinary hardware. Drop the effect if it obscures control.

**Optional stress test** — Interrupt at the least convenient moment. Reverse, cancel, then act again before completion. Compare with an immediate version that has the same final state.

- **interaction** — Trace input, initial feedback, interruption and final state on a safe fixture. Repeat by keyboard and a non-drag pointer path. Confirm focus, undo or recovery and the number of effects. If unavailable, request a live task trace with the action and resulting state.
- **pixels** — Inspect the start, handoff and resting states at delivery size. Check target alignment and visible feedback with motion reduced. Still images cannot establish latency. If unavailable, request a fresh render and a crop from the same revision.
- **assistive-tech** — Check the name, role, value, focus sequence and meaningful status changes with the target assistive technology. Watch for stale or repeated announcements. If unavailable, request observations from the relevant assistive technology in the target environment.

For interaction patterns and recovery checks, see `references/interaction-engineering.md`.

## Color in context

Use the study that answers a live question. In review, describe the observed
conflict and a way to test the repair. Preserve locked artwork and brand values.

### Let the subject set the relationship

Look for a specific relation in the source. In a photograph of a kiln, a thin
orange seam cuts through a large field of cool clay. Try carrying that ratio of
areas into the page. Then try a tonal version in the clay family, using a sharp
light edge or a change in scale to draw the eye. Compare the first thing you
notice at delivery size with the brief. If a stock accent could move unchanged
to an unrelated project, identify what job it does here before keeping it.

Place the same swatch against both its original neighbor and the proposed
surround. A vivid surround can shift the perceived color of an unchanged mark.
If two edges merge in grayscale, separate their lightness or add space. If the
values already separate but the hues vibrate, reduce the competing area's
chroma, change its extent or insert a quiet boundary. Recompare with the
original in color. Keep deliberate tension when it serves the piece.

Monochrome can let a print's grain carry depth. A signature gradient can trace
light across a product. A festival program can use many distinct inks to help
visitors track stages across a timetable and map. Preserve the stage names and
symbols too. Choose by purpose, with no fixed palette or accent count.

### Build and challenge the actual pairs

For interfaces, map roles such as surface, ink, action, selection and warning
to the project's tokens. Try a selected row with an error and keyboard focus
at once. Can you still tell which item is selected, where focus is and what
needs repair without hue? Tune each theme against its actual layers. A dark
surface can make a large saturated fill dominate a small warning. Try a tinted
surface with a strong label, then check the same state in light mode.

For data, preserve category assignments across views. Use ordered lightness for
magnitude and diverge around a meaningful reference such as zero change. Try
reading two neighboring series at their crossing without the hue cue. Add
direct labels, line styles or patterns where the distinction disappears.

When exploring in OKLCH, vary lightness to test hierarchy and chroma to test
emphasis. For a color outside the delivery gamut, try backing off chroma while
holding hue and lightness steady. Inspect the mapped export against the source,
including any sRGB fallback. Recheck distinctions after conversion. OKLCH
lightness alone cannot establish a contrast ratio.

### Measure the delivered combination

For WCAG 2.2 AA on the web, ordinary text needs 4.5:1 and large text 3:1.
Required visual cues for active controls, states and meaningful graphics
generally need 3:1 against adjacent colors. Apply the criterion's exceptions.
Compare unrounded values. Keep information recoverable without color alone.

For normal source-over in encoded sRGB on an opaque background, mix each
channel as `alpha * foreground + (1 - alpha) * background`. Linearize the
result and background for WCAG relative luminance, then divide the lighter
luminance plus 0.05 by the darker plus 0.05. On `#FAF5EB`, ink `#143250` at
60% yields `#70808E` (3.74:1, fails ordinary text). At 80% it yields `#42596F`
(6.69:1, passes). These are calculated examples for this background only.

For texture, gradients or motion, check the weakest local background behind
the lettering across crops, states and frames. Use intended foreground colors
before glyph antialiasing. If a bright patch crosses a title, test a new crop,
a local backing or a different position. Record the failing location and
repeat there after export. Name any frames or themes left unverified.

With OMH installed, compare sampled sRGB pairs offline using
`omh design contrast --ink '#14325099' --against '#FAF5EB' --role text`.
Repeat `--against` for additional opaque backgrounds. A computed ratio
cannot establish how a screen renders or whether it is accessible.

## Run a bounded review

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
