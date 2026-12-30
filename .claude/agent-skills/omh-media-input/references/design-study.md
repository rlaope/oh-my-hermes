# Design study

For design evidence, distinguish visible text and subject detail from temporal and audio observations.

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

Compare the preview with the source media at the claimed time. A selected poster frame can omit a delay or obscure a transient failure.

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

## Photo

Which subject attributes, material cues and parts of the source must remain intact?


**Optional stress test** — Account for count, attributes, occlusions and spatial relations one by one. A plausible-looking replacement can change the subject. If editing is unavailable, deliver the brief and keep the original intact.

- **pixels** — Inspect the whole image and native-resolution crops of edges, highlights and contact points. Compare protected areas against the aligned original for edits. If unavailable, request a fresh render and a crop from the same revision.
- **export** — Confirm target crop, profile and dimensions. For cutouts, inspect the exported alpha over light and dark backgrounds. If unavailable, request a reopened export and its inspected properties.

## Motion

Where should attention travel, and what must time reveal?


**Optional stress test** — Try the sequence muted. Test the intended change as well as stability so a frozen shot cannot win on flicker alone. Duration alone does not choose an editing style.

- **pixels** — Compare adjacent frames at each transition, the fastest interval and the seam. Track identity, occlusion, flicker and caption survival. If unavailable, request a fresh render and a crop from the same revision.
- **playback** — Play the final encode at normal speed and target size. Check pacing, motion intent, dropped frames and the final hold. If unavailable, request a real-time playback observation with timecodes.
- **audio** — For a sound brief, listen across cuts, sync points and tails in the final mix. Record timecodes for clipping, masked speech or drift. If unavailable, request a listening check of the final audio at the relevant timecodes.

## Feed

What can a stranger establish about the product from this placement, before opening the link?


**Optional stress test** — Preview a crop without surrounding post text, then restore the post. Ask what changed, what is proven and what happens on tap. Check an interrupted replay as well as the start.

- **pixels** — Inspect the actual placement at reading size with controls visible. Check the subject, qualification and next action against the source. Verify in-feed and expanded crops separately. If unavailable, request a fresh render and a crop from the same revision.
- **playback** — For video, watch once muted without scrubbing. Locate the action, result and any hidden wait. Check the delivery encode separately from a platform transcode. If unavailable, request a real-time playback observation with timecodes.
- **interaction** — For a destination, use an authorized preview in the target in-app browser. Check the promised state, sign-in boundary and back path without posting or completing a transaction. If unavailable, request a live task trace with the action and resulting state.
- **assistive-tech** — Where available, read the post with its media alternative in sequence. Check that the important difference survives without the image or sound. If unavailable, request observations from the relevant assistive technology in the target environment.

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
