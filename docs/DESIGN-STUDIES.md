# Design studies and matched review

Tell Hermes what the audience should be able to do, provide the exact content
and identify anything that must survive the change. For example, “Keep the
approved wordmark. Make the venue and date easy to find on a phone, then
check the exported poster.” A request to verify a poster leaves the artwork
alone. An open direction can compare a type-led layout with a subject-led
layout using the same copy.

## How the skills work

Each participating skill carries a local `references/design-study.md`. Read the
relevant medium only. The design owner sets the task and constraints. The
selected executor owns implementation. The host or operator supplies the
rendered evidence. The study neither invokes tools nor changes an approved
direction.

Begin with the content. Leave an effective original direction alone. A
technique is useful when it answers a question about the actual work. A
reviewer can flag a lost label or a broken task. Preferring a particular
palette, border or number of variants is a separate judgment. Preserve the
user's approved direction, required facts, accessibility and rights checks.
An explicit reference match or approved campaign can require repetition.

| Material | Try when it fits | Test the result |
| --- | --- | --- |
| Web, native and terminal UI | Keep a stable selection through a change in density | Run the action, resize, recover from failure and check focus |
| Interaction | Make a relationship tangible with direct manipulation or a linked view | Interrupt the gesture, try the simpler path and check the final value and focus |
| Poster and photo | Balance the subject against a quiet type area or use type as the image | Read at thumbnail and delivery size, compare exact copy and inspect protected edges |
| Identity and typography | Test the silhouette under a mask or compare optical sizes on the same words | Check the approved master, counters, mixed scripts and fallback wrapping |
| 3D and interactive scenes | Block the view with simple masses or trace a reflection across a bevel | Inspect the intended crop and extreme views, then test movement and recovery when applicable |
| Feed and launch media | Compare a still with a continuous proof of the same result | Inspect the actual placement, muted playback where applicable, text alternative and destination |
| Motion and sprites | Cut on an action or follow a continuous path through the beat | Check movement and identity at transitions, then play the final result |
| Slides and print | Keep the argument legible at the intended distance | Reopen the output and inspect fonts, page edges and evidence |
| Charts, maps and diagrams | Align a comparison or trace a real path | Reconcile labels, scales, units and relationships with the source |
| Accessibility and localization | Preserve the reading order as text expands | Check reflow, keyboard operation and assistive technology separately |

In image cards, source kind suggests an information order. The supplied
sections determine the copy. The chosen poster archetype determines how to
stage it. Structured text retains exact labels and qualifiers. Extractive
drafts still require review. A new prompt has its own digest. Do not reuse a
previous image receipt for it.

## Copy and color in context

For a writing task, the content and localization skills can go directly to
**Editing Korean and English in context**. Keep the facts and voice, then
write for each audience. Bring a fee or exception to the choice it affects.
Read headings and actions on their own. If an action only opens a preview,
say so before a reader expects a booking. In a size error, “5 MB 이하” and
“5 MB or less” both allow exactly 5 MB. Test that boundary. Preserve a locked
line and adapt its container if it wraps badly.

When shortening a multi-step flow, ask a reviewer to reconstruct it from
the finished words alone. Compare their account with the real sequence.
Restore a lost action, destination or timing cue where it changes the
reader's expectation. Keep simple links simple. If a comparison prompts a
change to the guidance, move those examples out of the evaluation set and
try fresh cases, including a control where extra explanation would hurt.

For a page revision, try the existing layout with just the new copy. Then
test the revised design with the same words, data and task. This separates
changes in meaning from changes in how easily a reader can find a condition.
Inspect the narrow layout, a longer translation, fallback fonts, an error
and the recovered state. Keep any untested behavior explicit.

Choose color relationships from the work, the brand and the role of each
mark. An accent may carry a selected state, a category or a focal point.
Check what readers lose without hue. Preserve useful names and symbols.
Try the same pair against adjacent colors, across themes and on the actual
export. Keep the approved artwork intact.

## Test a design assumption

A useful convention can also be a bad default. Keep a comparison table
readable across two columns when a reader needs both values together.
A long article may need a single measure instead. Inspect both with real
content at the wrap point. A stylistic preference cannot excuse losing
a value or a keyboard action.

When studying a recent release, record the source, date, supported platform,
usage limits and the behavior that solves the task. Find a case where that
behavior would hurt. An announcement, a shipped interaction and a repository
star trend answer different questions. Recheck before making a currency claim.

For a product launch on X, establish which placement is being tested.
An organic post, a paid placement and a full-screen player can differ.
Try the smallest useful proof. A still can show a result. Proving response
time requires a continuous trace of the input and result at original speed.
Check the actual crop with controls present and the promised destination
in the in-app browser when authorized. Leave reach and conversions unknown
until measured with a defined audience, denominator and time window.

### Review a repeated decision

Label one choice per sample with short opaque IDs. Group translations, crops
and variants of one brief under one family. Keep missing evidence explicit.
Run the same audit on a minimal-brief baseline before attributing a pattern
to the skill. Keep raw client material out of arguments.

```sh
omh design repetition --axis layout --sample checkout centered --sample ops centered --locked brand centered --missing onboarding --json
```

Here the two independent free choices warrant a closer look. The mandated
brand match supplies no evidence of unwanted repetition. The unseen family
supplies no observation. Check the artifacts for a shared user need before
changing the advice. A varied set of labels alone cannot prove good design.

### Measure pacing

```sh
omh design cadence --source callback --fps 120 --intervals-ms 8.3 8.4 25 8.3 --json
omh design cadence --source presentation --fps 120 --variable-refresh --intervals-ms 8.3 16.7 8.3 --json
omh design cadence --source encoded --fps 60000/1001 --intervals-ms 16.68 16.69 16.68 --json
```

These are illustrative samples. Supply consecutive positive intervals in
milliseconds from one clock. Keep startup, active input and background
periods separate. Inspect the longest gap as well as p95. In the first
example one 25 ms gap spans about three fixed slots, starting at 16.7 ms.
The estimate counts two possible missed opportunities. It cannot establish
which images reached the display. Variable refresh suppresses that estimate.
Inspect intentional holds in the authored timeline and compare the final
encode with real playback. Keep an instant or reduced-motion path for
interactive effects where needed.

## Agent and operator reference

The offline query accepts a surface, an intent and repeatable inspection
capabilities. Without a capability declaration it prepares requests for
evidence. The same methods ship with portable skills even without the CLI.

```sh
omh design study --surface feed --intent verify --can pixels --json
omh design study --surface web --intent explore --can pixels --can interaction
omh design study --surface photo --intent repair --can pixels --json
omh design study --surface motion --intent verify --can playback --json
omh design study --surface type --intent explore --minimal --json
omh design study --surface interaction --intent verify --pattern scrub --can interaction --json
omh design contrast --ink '#143250CC' --against '#FAF5EB' --against '#96A5B4' --role text --json
omh visual prompt-card --kind meeting --headline "Library hours" --section "decision:Hours:Open until 21:00" --minimal --json
```

The contrast query accepts an sRGB ink (`#RRGGBB` or `#RRGGBBAA`) and one
or more opaque backgrounds (`#RRGGBB`). It uses normal source-over in encoded
sRGB before calculating relative luminance. The example above gives about
6.69:1 on the first background and 3.70:1 on the second. Only the first
meets the 4.5:1 threshold for ordinary text. The `large-text` and `non-text`
roles compare against 3:1 when the criterion applies. Check eligibility
and exceptions separately. A successful query returns all samples and the
lowest ratio even if some fail. Read `worst.meets_threshold` in
`design_contrast/v1` for the unrounded comparison. Sample gradients, images
and moving content at their weakest points. The query cannot inspect a
render, certify conformance or judge whether a palette fits a brief.

Use `--minimal` for an independent attempt without a catalog example. On a
study, it removes suggested techniques and the optional stress test. The
task, evidence requests and capability gaps stay visible. On a prompt card
it leaves the format guidance out of the generation prompt. OMH infers no
look on either path: an unrequested theme or archetype field reads
`not_specified`. Send
only the generation and negative prompts to the chosen renderer. An
explicit `--poster-archetype` still names the required direction. Both
paths preserve the supplied copy, format and review obligations. A brand
mark appears only with `--brand-mark`.

Skills that collect captures or prepare a handoff stay within their own
roles. A browser trace can record fonts, state and viewport. A judge
checks the actual outcome. The same evidence may inform an accessibility
review, which still needs its own interaction and assistive technology checks.
Browser operation and agent evaluation retain their Hermes-only status.

Choose `explore` for open composition. Use `match` to preserve an approved
reference, `repair` for an isolated change and `verify` for read-only review.
Only exploration proposes new styles. The `design_study/v1` result stays
`prepared_not_observed` even if every tool is available. For example,
a host with playback alone still needs separate listening and frame checks
for a sound film. Skip inapplicable checks with the reason documented.
Use the real host's evidence for the resulting verdict.

## Interaction engineering

Ask Hermes for the behavior you want to feel and what must remain true.
For example, “Let me scrub the diagram, catch it while it settles and
return to my previous choice. Keep it usable with motion reduced.”
Participating skills carry a separate `references/interaction-engineering.md`.
The design and implementation roles can explore direct manipulation, linked
views, retargeting and spatial continuity. Reviewers can check behavior
without receiving a recipe for how it should look.

Agents can add one `--pattern` to an interaction study. It adds a targeted
exercise, interruption and expected outcome to the live interaction check.
The requested check survives `--minimal`. Without a pattern, the same surface
supports an original behavior. A pattern on another surface is an input
error. These are prepared checks. Use safe fixtures to perform them.

| Pattern | Check |
| --- | --- |
| `drag` | Cross the hit area, cancel and reach the same result with a non-drag alternative |
| `scrub` | Catch a moving value and compare preview, label and final value |
| `transition` | Reverse while opening detail, then return to the original item |
| `hover` | Move diagonally onto the content and dismiss it without a pointer chase |
| `scroll` | Cross nested scroll boundaries, jump to an anchor and retain visible focus |
| `async` | Invert response order, fail and retry without losing a later edit |
| `command` | Compose text with an input method and navigate without executing prematurely |
| `zoom` | Keep a landmark traceable through scale changes and reach it without a gesture |

Compare with an immediate version on the same task. For discrete actions,
trace the delay before handling, work in the handler and delay until paint.
For continuous gestures, measure the frame sequence and gap between input
and visible movement. Keep lab diagnostics separate from field metrics.
Do not infer smoothness from a still or infer assistive technology behavior
from keyboard operation.

## Maintainer comparison

Freeze a case list before changing guidance. Keep translations, crops and
paraphrases in one family. Reserve unseen families and include controls where
the desired outcome is restraint. Keep all attempts, including failed ones.
Have a reviewer compare anonymized artifacts in both orders. Check the core
task independently from visual preference.

Include a minimal attempt at the same budget. Compare first valid output,
the best retained revision and the final revision. Track loss of variety
across unrelated families separately from quality within a family. If extra
guidance produces similar designs or adds cost without fixing a real
problem, drop the intervention and repeat on fresh material. Repeat the
comparison when changing model or renderer. A minimal run is optional in
ordinary production and never implies permission to spend another attempt.

The following command exercises the parser with **synthetic** metadata.

```sh
uv run python tools/check_design_pairs.py tests/fixtures/design_pairs.json
```

Copy the [example shape](../tests/fixtures/design_pairs.json) to a local
evaluation file. Each case declares its family, split, input digest, number of
attempts and required checks. The digest covers the brief and source assets.
Each attempt records the two artifact digests, model, toolset, budget,
target environment and dimensions, seed and per-check observations. Use
opaque IDs and null for missing evidence. In `ab` the earlier version is
first. In `ba` it is second. Choices are `first`, `second`, `tie` or null.

An exit of 1 identifies gaps, mismatches, leakage or regressions. An exit of
2 indicates malformed input. A clean audit only means no such findings in
the supplied metadata. Inspect each arm's failures even on an exit of 0.
The tool cannot authenticate a run, determine aesthetic quality or establish
a model advantage. Use the [skill evaluation method](SKILL-EVAL.md) for
claims about a skill's effect.

## Research behind the method

- [Pointer events](https://www.w3.org/TR/pointerevents3/),
  [dragging alternatives](https://www.w3.org/WAI/WCAG22/Understanding/dragging-movements.html),
  [hover and focus](https://www.w3.org/WAI/WCAG22/Understanding/content-on-hover-or-focus.html)
  and [combobox interaction](https://www.w3.org/WAI/ARIA/apg/patterns/combobox/)
  inform the alternative paths and cancellation checks.
- [Spring motion](https://developer.apple.com/videos/play/wwdc2023/10158/),
  [Event Timing](https://www.w3.org/TR/event-timing/) and
  [interaction latency](https://web.dev/articles/optimize-inp) inform
  interruption, release and response measurement.
- [Korean layout requirements](https://www.w3.org/TR/klreq/),
  [Microsoft writing style](https://learn.microsoft.com/en-us/style-guide/top-10-tips-style-voice)
  and [GOV.UK field errors](https://design-system.service.gov.uk/components/error-message/)
  inform the language, wrapping and recovery examples.
- [Source-over compositing](https://www.w3.org/TR/compositing-1/#porterduffcompositingoperators_srcover),
  [relative luminance](https://www.w3.org/TR/WCAG22/#dfn-relative-luminance),
  [text contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)
  and [non-text contrast](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html)
  define the numeric checks and their limits.
- [Design fixation study](https://arxiv.org/abs/2403.11164) and
  [Anthropic's frontend experiments](https://www.anthropic.com/research/harness-design-long-running-apps)
  motivate an independent sketch and keeping an earlier valid revision.
- [Design2Code](https://aclanthology.org/2025.naacl-long.199/) and
  [WebGen-Bench](https://arxiv.org/abs/2505.03733) test complementary aspects
  of page fidelity and interaction.
- [PosterIQ](https://arxiv.org/abs/2603.24078) separates composition and
  typographic hierarchy from accurate lettering. [VBench](https://arxiv.org/abs/2311.17982)
  separates subject consistency, flicker and actual movement.
- [GenEval 2](https://arxiv.org/abs/2512.16853) documents judge drift. Use
  human calibration and fresh tasks before generalizing from a comparison.
- [Parallel prototyping](https://hci.stanford.edu/publications/2010/parallel-prototyping/ParallelPrototyping2010-final.pdf)
  motivates independent alternatives for open briefs. [UICrit](https://people.eecs.berkeley.edu/~bjoern/papers/duan-uicrit-uist2024.pdf)
  motivates locating feedback in the rendered work.
- [Unicode segmentation](https://www.unicode.org/reports/tr29/),
  [bidirectional text](https://www.w3.org/International/articles/inline-bidi-markup/),
  [dragging alternatives](https://www.w3.org/WAI/WCAG22/Understanding/dragging-movements.html)
  and [rank constraints](https://graphviz.org/docs/attrs/constraint/) inform
  the corresponding technical checks.
