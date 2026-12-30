# Design study

Choose a cut or continuous shot by what the viewer needs to follow. Verify the final encode.

For prose alone, use **Editing Korean and English in context** and skip visual studies.
For locked wording, check fit without rewriting it.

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

Compare an uninterrupted demonstration with an edited explanation. If timing is evidence, preserve the wait and the input. If only the outcome matters, test a still before spending on motion.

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

## Motion

Where should attention travel, and what must time reveal?

- For a reveal, stage anticipation, action and a readable settle. Hold a tracking point through the cut or redirect the eye deliberately. Establish scale with relative motion between near and far objects.
- For an explanation, cut on a causal action and let the result breathe. A sound lead can announce the next scene, a sound tail can carry continuity. Keep real product sound and timing faithful.
- For a loop, match position and velocity at the seam and avoid a duplicate endpoint. For an interface, replace travel with an immediate state cue under reduced motion.
- Shape the spatial path separately from timing. Inspect displacement across the settle for an unintended stop. Keep a stepped cadence where the performance calls for it.
- When speech competes with music, lower the bed around the phrase. Tune recovery across short gaps to avoid pumping. Listen to the first consonant and the tail on the intended speaker.

**Optional stress test** — Try the sequence muted. Test the intended change as well as stability so a frozen shot cannot win on flicker alone. Duration alone does not choose an editing style.

- **pixels** — Compare adjacent frames at each transition, the fastest interval and the seam. Track identity, occlusion, flicker and caption survival. If unavailable, request a fresh render and a crop from the same revision.
- **playback** — Play the final encode at normal speed and target size. Check pacing, motion intent, dropped frames and the final hold. If unavailable, request a real-time playback observation with timecodes.
- **audio** — For a sound brief, listen across cuts, sync points and tails in the final mix. Record timecodes for clipping, masked speech or drift. If unavailable, request a listening check of the final audio at the relevant timecodes.

## Photo

Which subject attributes, material cues and parts of the source must remain intact?

- For reflective objects, shape the reflection with a large source and a dark flag. Preserve a sharp edge highlight, contact shadow and coherent horizon. For rough surfaces, rake light across the texture without crushing the shadow side.
- For portraits or documentary work, choose viewpoint for perspective first and framing second. Lock identity, gesture, light direction and context. Retain natural texture and avoid an invented setting that changes the story.
- For a local edit, scope the mask to the change plus affected shadow or reflection. Keep protected text and logos on their original layers. Match edge softness, grain and white balance at the seam.
- Align before and after layers and inspect a difference blend over protected areas. Separate exposure changes from shifted outlines, repeated texture or altered lettering. If exact pixels matter, restore them from the original.

**Optional stress test** — Account for count, attributes, occlusions and spatial relations one by one. A plausible-looking replacement can change the subject. If editing is unavailable, deliver the brief and keep the original intact.

- **pixels** — Inspect the whole image and native-resolution crops of edges, highlights and contact points. Compare protected areas against the aligned original for edits. If unavailable, request a fresh render and a crop from the same revision.
- **export** — Confirm target crop, profile and dimensions. For cutouts, inspect the exported alpha over light and dark backgrounds. If unavailable, request a reopened export and its inspected properties.

## Scene

What should the camera reveal, and which changes in depth or light communicate it?

- Block the camera with simple masses first. Separate a key silhouette from a tangent by moving the viewpoint. Compare near and far relationships before changing field of view.
- For polished material, shape a highlight with a broad source and a dark reflection. Inspect its travel across a bevel while orbiting. For flat or unlit work use value grouping or overlap instead.
- For an interactive view, preserve a landmark across camera changes and constrain near clipping around the object of interest. Test the most extreme reachable angle.
- For a physically shaded render, treat normal and displacement inputs as data. Isolate material changes with a matte and inspect moving edges for artifacts from blur or a bad color transform.

**Optional stress test** — Compare the intended opening crop with an edge view and a narrow frame. Check for accidental intersections, disappearing features and a focal change caused by camera motion.

- **pixels** — Inspect silhouette, contact, occlusion and the brightest edge at the target projection and resolution. If unavailable, request a fresh render and a crop from the same revision.
- **interaction** — For a navigable scene, move to a boundary and return. Confirm camera recovery, input response and selection. If unavailable, request a live task trace with the action and resulting state.
- **playback** — For moving shots, track the focal point through the fastest move. Check clipping, texture shimmer and exposure changes in motion. If unavailable, request a real-time playback observation with timecodes.

## Type

Which words carry the hierarchy, and which scripts and sizes must the type serve?

- For a face with an optical size axis, compare display and text settings on the same word at its real sizes. Inspect stroke weight and open counters before adjusting tracking.
- For mixed scripts, balance perceived size and baseline using a line with real names, figures, dates and paired punctuation. Isolate direction changes in dynamic text and inspect the logical copy order.
- For new lettering, try supported alternate glyphs where repeated letters set the rhythm. Keep the source string selectable in live text and protect approved lettering.

**Optional stress test** — Substitute the intended fallback font and expand the longest label. Check that line breaks, emphasis and the association between number and unit survive.

- **pixels** — Compare glyph shapes, collisions and punctuation at final size and after wrapping. Check both the start and the end of a mixed-direction run. If unavailable, request a fresh render and a crop from the same revision.
- **export** — For exported type, reopen with the requested font resources and compare searchable text and shaping against the source. If unavailable, request a reopened export and its inspected properties.

## Feed

What can a stranger establish about the product from this placement, before opening the link?

- For a visible outcome, compare a legible still with a short demonstration using the same claim and source. Prefer the still if movement contributes nothing.
- For a change over time, keep the triggering action and its consequence in the same recognizable view. Disclose sped-up waits. Preserve real time when speed is the claim.
- For a sequence, let the first item stand alone. Use later items for the edge case, source or next action. Give each a meaningful text equivalent where supported.

**Optional stress test** — Preview a crop without surrounding post text, then restore the post. Ask what changed, what is proven and what happens on tap. Check an interrupted replay as well as the start.

- **pixels** — Inspect the actual placement at reading size with controls visible. Check the subject, qualification and next action against the source. Verify in-feed and expanded crops separately. If unavailable, request a fresh render and a crop from the same revision.
- **playback** — For video, watch once muted without scrubbing. Locate the action, result and any hidden wait. Check the delivery encode separately from a platform transcode. If unavailable, request a real-time playback observation with timecodes.
- **interaction** — For a destination, use an authorized preview in the target in-app browser. Check the promised state, sign-in boundary and back path without posting or completing a transaction. If unavailable, request a live task trace with the action and resulting state.
- **assistive-tech** — Where available, read the post with its media alternative in sequence. Check that the important difference survives without the image or sound. If unavailable, request observations from the relevant assistive technology in the target environment.

## Editing Korean and English in context

Use this when words carry part of the design. Work in the requested language.
For review, flag the exact passage and its consequence. Change copy only
within the brief. Preserve approved wording, quotes, names and the author's
voice. If a locked line breaks the layout, adapt the layout or offer a draft
separately. Keep missing facts as questions for the owner, off the live page.

### Start with the reader's decision

Trace what the reader knows on arrival and what they need before acting.
Check each promise against the source, including who qualifies, negation,
deadlines, units, currency, inclusive limits and uncertainty. Recheck those
facts after each translation. Keep fees, renewal and exceptions visible by
the relevant choice. Make refusal intelligible and reachable. Inventing
urgency, testimonials or a success state can change the decision.

Read the headings and controls alone in order. If a rival could paste the
whole page unchanged, try a detail from the actual work, a real use case
or a demonstration. Where headline, card and caption repeat the pitch,
give the next line a job or remove it. Keep repetition that builds a voice,
helps scanning or carries a refrain. A story can take its time.

### Edit by ear

- **한국어 윤문** — Set the relationship and level of formality from the
  surrounding copy. Try unpacking noun chains into a verb with the right
  particles. Check subject and predicate, spacing, honorifics and endings.
  Omit obvious subjects when natural. Read dynamic names aloud with their
  particles, including names ending in a vowel, consonant or Latin letter.
  If pronunciation is unknown, try a separate label and value.
- **English** — Draft from the same facts in idiomatic English. Check the
  actor, verb, articles, count and tense. Replace an abstract benefit with
  the observable outcome when useful. Read neighboring lines aloud for
  repeated openings, awkward stress and identical rhythms. Keep distinctive
  phrasing and adapt the tone to the stakes.

### Try the words in the interface

For a multi-step control, trace the source flow before cutting copy. What
changes on selection alone? What needs a separate action? Where and when
does the result appear, and what is still pending? Read the edited panel
without the brief and reconstruct those steps in each language. If two
different flows still fit the words, restore the missing distinction near
the action. Preserve an explicit transition when rewriting. A clear link
with an obvious destination can stand on its own.

These fictional pairs assume verified terms and working controls. Brackets
mark buttons. Choose wording for the actual state and the next event.

- **Landing** — “배송의 새 기준” → “3만 원 이상 주문하면 국내 배송비가 무료예요.
  제주 지역은 제외돼요.” / “Shipping, reimagined” → “Orders of ₩30,000 or more
  ship free within South Korea, except to Jeju.”
- **Error** — “업로드 오류” → “파일이 너무 커요. 5 MB 이하인 파일을 선택해 주세요.”
  / “Upload failed” → “This file is too large. Choose a file of 5 MB or less.”
  Use this only for a verified size error. Retain valid entries and associate
  the message with the field. Give a service failure its own recovery path.
- **Empty** — “데이터 없음” → “이 기간에 받은 주문이 없어요. [기간 변경]”
  / “No data” → “No orders in this date range. [Change dates]”
  Distinguish a first visit, a filtered result, loading and denied access.
- **Form and action** — “이메일 [확인]” → “영수증을 받을 이메일 주소 [영수증 보내기]”
  / “Email [OK]” → “Email address for the receipt [Send receipt]”
  Keep a visible, associated label after typing. If this opens a preview,
  label that action instead. Announce completion only after confirmation.

### Test the reading path

Use live text and meaningful heading order. Mark language changes for
pronunciation. Try Korean word or character wrapping by block. Inspect
particles, punctuation, number–unit pairs, long English words and mixed
scripts. Let narrow controls grow or stack. Check real and fallback fonts,
zoom and reflow at 320 CSS pixels for vertically scrolling web copy. Look
for clipped conditions, broken links and errors that rely on color alone.
Check labels against actual destinations without triggering live side effects.
If only a draft was available, report which render or behavior is unverified.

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
