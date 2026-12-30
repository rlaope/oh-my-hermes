# Design study

Prove the key pose, contact and pivot through the loop at game scale.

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

Compare an intentional held pose with a one-frame hitch. Step through the authored exposures and the runtime loop separately. Preserve designed holds that land on cue.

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

## Sprite

Which key pose makes the action legible at game scale?

- Block silhouette, contact, passing pose and recovery before adding clusters of light. Keep the ground contact and pivot consistent with intended root travel.
- Hold the anticipation and compress the breakdown for a sharp action. For a loop, distribute travel across the wrap and keep the last frame distinct from the first.
- If odd and even frame sizes alternate, test half-pixel pivots with the camera moving at 1x. For pixel art, snap the rendered edge while preserving simulation position. Smooth painted motion may need subpixel travel.

**Optional stress test** — Flip direction and switch to a contrasting ground. A centered frame rectangle can hide a drifting foot or cropped trail.

- **pixels** — Inspect native scale on both grounds, then magnify the strip with nearest-neighbor sampling to locate edge crawl and alpha fringing. If unavailable, request a fresh render and a crop from the same revision.
- **playback** — Play at the intended cadence in the target runtime. Check contact, pivot, direction change and the loop seam. If unavailable, request a real-time playback observation with timecodes.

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
