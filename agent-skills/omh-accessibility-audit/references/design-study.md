# Design study

Test recovery and announcements independently of the visual check.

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

A persistent live counter may need quiet updates while a failed submission needs prompt feedback. Compare the announcement order during idle, burst and recovery.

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

## Access

Which user journey fails first under a different input method or reading setting?

- Trace entry, operation, status and recovery. Keep focus visible above sticky layers. Use a persistent label and attach the error and recovery step to its field.
- For web text, test increased line, paragraph, letter and word spacing together where applicable. At 320 CSS px allow local scrolling for genuinely two-dimensional content while the surrounding reading flow reflows.
- For localization, keep names, units and punctuation together where the script requires. Check real glyph coverage, bidirectional runs and the longest translation before adjusting type size.
- For a drag interaction, offer a tap or click path where dragging is incidental. Complete the task once with a single pointer without dragging and separately by keyboard.

**Optional stress test** — Turn off motion and remove color cues. Check the same task with keyboard only. Visible focus and a spoken announcement need separate observations.

- **pixels** — Inspect at reflow width and enlarged type with real localized strings. Record hidden controls and content loss. If unavailable, request a fresh render and a crop from the same revision.
- **interaction** — Traverse both directions, dismiss a dialog and recover from validation. Check focus returns to a useful target. If unavailable, request a live task trace with the action and resulting state.
- **assistive-tech** — Listen to the role, name, value, status changes and error association in the specified reader. If unavailable, request observations from the relevant assistive technology in the target environment.

## Interaction

What should respond immediately, what stays provisional and what commits the user's intent?


**Optional stress test** — Interrupt at the least convenient moment. Reverse, cancel, then act again before completion. Compare with an immediate version that has the same final state.

- **interaction** — Trace input, initial feedback, interruption and final state on a safe fixture. Repeat by keyboard and a non-drag pointer path. Confirm focus, undo or recovery and the number of effects. If unavailable, request a live task trace with the action and resulting state.
- **pixels** — Inspect the start, handoff and resting states at delivery size. Check target alignment and visible feedback with motion reduced. Still images cannot establish latency. If unavailable, request a fresh render and a crop from the same revision.
- **assistive-tech** — Check the name, role, value, focus sequence and meaningful status changes with the target assistive technology. Watch for stale or repeated announcements. If unavailable, request observations from the relevant assistive technology in the target environment.

For interaction patterns and recovery checks, see `references/interaction-engineering.md`.

## Check copy and color in place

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
