# Design study

Challenge the weakest state and separate missing evidence from a located defect.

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

Compare a deliberately sparse empty state with the same view under load. Locate the first lost distinction. Similar styling across a product family can be a requirement.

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

Agents with OMH installed can isolate one method via
`omh design study --surface web --intent verify --can pixels`.
Select the actual surface and declare only available inspection tools.
Use `--minimal` to omit technique examples and the optional stress test.

## Web

Which real task must survive a change in screen width?


**Optional stress test** — Use the longest real content and hide decoration on a copy. For dense tools, also try a populated row with an inline failure. If the main task vanishes, change the information order. Keep an existing product's conventions for a local fix.

- **pixels** — Inspect both sides of the wrap breakpoint with fallback fonts and the longest label. Check crop, baseline and the next action. If unavailable, request a fresh render and a crop from the same revision.
- **interaction** — Complete the primary action by keyboard, induce a recoverable failure and retry. Check the resulting state and restored focus. If unavailable, request a live task trace with the action and resulting state.

## Motion

Where should attention travel, and what must time reveal?


**Optional stress test** — Try the sequence muted. Test the intended change as well as stability so a frozen shot cannot win on flicker alone. Duration alone does not choose an editing style.

- **pixels** — Compare adjacent frames at each transition, the fastest interval and the seam. Track identity, occlusion, flicker and caption survival. If unavailable, request a fresh render and a crop from the same revision.
- **playback** — Play the final encode at normal speed and target size. Check pacing, motion intent, dropped frames and the final hold. If unavailable, request a real-time playback observation with timecodes.
- **audio** — For a sound brief, listen across cuts, sync points and tails in the final mix. Record timecodes for clipping, masked speech or drift. If unavailable, request a listening check of the final audio at the relevant timecodes.

## Photo

Which subject attributes, material cues and parts of the source must remain intact?


**Optional stress test** — Account for count, attributes, occlusions and spatial relations one by one. A plausible-looking replacement can change the subject. If editing is unavailable, deliver the brief and keep the original intact.

- **pixels** — Inspect the whole image and native-resolution crops of edges, highlights and contact points. Compare protected areas against the aligned original for edits. If unavailable, request a fresh render and a crop from the same revision.
- **export** — Confirm target crop, profile and dimensions. For cutouts, inspect the exported alpha over light and dark backgrounds. If unavailable, request a reopened export and its inspected properties.

## Poster

What should someone remember at a glance, and what must they find up close?


**Optional stress test** — Hide all color and shrink to feed size. If the wrong word or decorative prop wins, change area, value or alignment. Preserve required marks and original dates. An empty field can be intentional.

- **pixels** — Name the first read at thumbnail size, then transcribe every visible string and compare it with the source at final size. Check punctuation, units and CJK glyphs. If unavailable, request a fresh render and a crop from the same revision.
- **export** — Check the requested dimensions and safe crop on the delivered file. For print, use the printer's trim, bleed and profile requirements. If unavailable, request a reopened export and its inspected properties.

## Deck

What decision does the audience make after this sequence?


**Optional stress test** — Read only titles in sequence, then remove the dominant illustration. If the argument breaks, repair the order or the evidence before restyling.

- **pixels** — Review all slides as a sequence and inspect the densest at presentation size for glyph loss, clipping and visible source labels. If unavailable, request a fresh render and a crop from the same revision.
- **export** — Reopen the final deck and exported pages. Check fonts, builds, editable charts and page count against the requested formats. If unavailable, request a reopened export and its inspected properties.

## Print

How will the reader find evidence and navigate the physical or exported page?


**Optional stress test** — Replace a short heading with a long translation and cross a page break. Keep numbers with units and table headers with data. A screen preview cannot prove print color.

- **pixels** — Inspect the rendered spread, every page edge and the smallest caption at intended reading size. If unavailable, request a fresh render and a crop from the same revision.
- **export** — Reopen the output and inspect page boxes, embedded fonts, image resolution at placed size, reading order and the requested color profile. If unavailable, request a reopened export and its inspected properties.

## Identity

What must still identify the organization when the medium, size or palette changes?


**Optional stress test** — Cover the name on a working copy. Compare what remains with a neighboring brand and a different item in the same series. Record confusion or lost distinctions.

- **pixels** — Inspect the smallest intended use on light and dark grounds. Compare counters, clear space and approved color roles with the master. If unavailable, request a fresh render and a crop from the same revision.
- **export** — Reopen the delivered variants. Check view boxes, clipping, embedded assets, curves and the specified color space. If unavailable, request a reopened export and its inspected properties.

## Sprite

Which key pose makes the action legible at game scale?


**Optional stress test** — Flip direction and switch to a contrasting ground. A centered frame rectangle can hide a drifting foot or cropped trail.

- **pixels** — Inspect native scale on both grounds, then magnify the strip with nearest-neighbor sampling to locate edge crawl and alpha fringing. If unavailable, request a fresh render and a crop from the same revision.
- **playback** — Play at the intended cadence in the target runtime. Check contact, pivot, direction change and the loop seam. If unavailable, request a real-time playback observation with timecodes.

## Scene

What should the camera reveal, and which changes in depth or light communicate it?


**Optional stress test** — Compare the intended opening crop with an edge view and a narrow frame. Check for accidental intersections, disappearing features and a focal change caused by camera motion.

- **pixels** — Inspect silhouette, contact, occlusion and the brightest edge at the target projection and resolution. If unavailable, request a fresh render and a crop from the same revision.
- **interaction** — For a navigable scene, move to a boundary and return. Confirm camera recovery, input response and selection. If unavailable, request a live task trace with the action and resulting state.
- **playback** — For moving shots, track the focal point through the fastest move. Check clipping, texture shimmer and exposure changes in motion. If unavailable, request a real-time playback observation with timecodes.

## Type

Which words carry the hierarchy, and which scripts and sizes must the type serve?


**Optional stress test** — Substitute the intended fallback font and expand the longest label. Check that line breaks, emphasis and the association between number and unit survive.

- **pixels** — Compare glyph shapes, collisions and punctuation at final size and after wrapping. Check both the start and the end of a mixed-direction run. If unavailable, request a fresh render and a crop from the same revision.
- **export** — For exported type, reopen with the requested font resources and compare searchable text and shaping against the source. If unavailable, request a reopened export and its inspected properties.

## Terminal

Can a reader identify the active pane and next action without relying on color?


**Optional stress test** — Resize through a column boundary while an item is selected. Disable color and use mixed-width text. Check that the same item remains identifiable.

- **pixels** — Inspect actual terminal frames for wrapped prompts, clipped wide glyphs, contrast and broken rules. If unavailable, request a fresh render and a crop from the same revision.
- **interaction** — Move selection, resize, cancel and return. Confirm focus and the pending command survive. If unavailable, request a live task trace with the action and resulting state.

## Native

What must remain reachable when platform settings or available space change?


**Optional stress test** — Exercise the longest supported content size, increased contrast and a compact window. A desktop menu translated literally into a phone toolbar may hide the primary command.

- **pixels** — Inspect light and dark appearances, safe areas, large text wrapping and reduced transparency on the requested platform. If unavailable, request a fresh render and a crop from the same revision.
- **interaction** — Open detail, change layout and return. Confirm selection, keyboard focus and back navigation in the running app. If unavailable, request a live task trace with the action and resulting state.
- **assistive-tech** — Check spoken name, value, actions and reading order with the platform reader. If unavailable, request observations from the relevant assistive technology in the target environment.

## Interaction

What should respond immediately, what stays provisional and what commits the user's intent?


**Optional stress test** — Interrupt at the least convenient moment. Reverse, cancel, then act again before completion. Compare with an immediate version that has the same final state.

- **interaction** — Trace input, initial feedback, interruption and final state on a safe fixture. Repeat by keyboard and a non-drag pointer path. Confirm focus, undo or recovery and the number of effects. If unavailable, request a live task trace with the action and resulting state.
- **pixels** — Inspect the start, handoff and resting states at delivery size. Check target alignment and visible feedback with motion reduced. Still images cannot establish latency. If unavailable, request a fresh render and a crop from the same revision.
- **assistive-tech** — Check the name, role, value, focus sequence and meaningful status changes with the target assistive technology. Watch for stale or repeated announcements. If unavailable, request observations from the relevant assistive technology in the target environment.

## Feed

What can a stranger establish about the product from this placement, before opening the link?


**Optional stress test** — Preview a crop without surrounding post text, then restore the post. Ask what changed, what is proven and what happens on tap. Check an interrupted replay as well as the start.

- **pixels** — Inspect the actual placement at reading size with controls visible. Check the subject, qualification and next action against the source. Verify in-feed and expanded crops separately. If unavailable, request a fresh render and a crop from the same revision.
- **playback** — For video, watch once muted without scrubbing. Locate the action, result and any hidden wait. Check the delivery encode separately from a platform transcode. If unavailable, request a real-time playback observation with timecodes.
- **interaction** — For a destination, use an authorized preview in the target in-app browser. Check the promised state, sign-in boundary and back path without posting or completing a transaction. If unavailable, request a live task trace with the action and resulting state.
- **assistive-tech** — Where available, read the post with its media alternative in sequence. Check that the important difference survives without the image or sound. If unavailable, request observations from the relevant assistive technology in the target environment.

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
