# Design study

For design captures, match revision, data, viewport, fonts and motion state. Record differences that limit comparison.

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

Compare cold navigation with a warm return. Mark the first usable state and restored scroll separately. Do not infer load speed from a settled capture.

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

- **Verify** — Review the delivered revision read-only. Name the expected result before inspection. Separate a located failure from an unobserved check and a taste preference.

## Web

Which real task must survive a change in screen width?


**Optional stress test** — Use the longest real content and hide decoration on a copy. For dense tools, also try a populated row with an inline failure. If the main task vanishes, change the information order. Keep an existing product's conventions for a local fix.

- **pixels** — Inspect both sides of the wrap breakpoint with fallback fonts and the longest label. Check crop, baseline and the next action. If unavailable, request a fresh render and a crop from the same revision.
- **interaction** — Complete the primary action by keyboard, induce a recoverable failure and retry. Check the resulting state and restored focus. If unavailable, request a live task trace with the action and resulting state.

## Interaction

What should respond immediately, what stays provisional and what commits the user's intent?


**Optional stress test** — Interrupt at the least convenient moment. Reverse, cancel, then act again before completion. Compare with an immediate version that has the same final state.

- **interaction** — Trace input, initial feedback, interruption and final state on a safe fixture. Repeat by keyboard and a non-drag pointer path. Confirm focus, undo or recovery and the number of effects. If unavailable, request a live task trace with the action and resulting state.
- **pixels** — Inspect the start, handoff and resting states at delivery size. Check target alignment and visible feedback with motion reduced. Still images cannot establish latency. If unavailable, request a fresh render and a crop from the same revision.
- **assistive-tech** — Check the name, role, value, focus sequence and meaningful status changes with the target assistive technology. Watch for stale or repeated announcements. If unavailable, request observations from the relevant assistive technology in the target environment.

For interaction patterns and recovery checks, see `references/interaction-engineering.md`.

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
