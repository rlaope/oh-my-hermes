# Award Judging Model

The instrument behind "make it award-winning". The rules are CSS Design Awards'
published ones; the score and stack tables are measured from public entry pages
and live sites, sampled 2026-09-03. Re-read both before quoting them, and name
the body and the read date in the artifact. Other award bodies score different
axes on different scales, so never carry these numbers to a different jury.

## The published model

CSSDA scores an entry on three axes:

| Axis | Reported weight | What it measures |
| --- | --- | --- |
| UI | 40% | Interface design: aesthetics, craft, and effects |
| UX | 30% | Experience and functionality |
| Innovation | 30% | New development and design ideas |

A jury panel scores each entry, and an entry page exposes the per-judge scores
alongside the public per-axis vote averages. Award tiers
(cssdesignawards.com/about, read 2026-11-07): Website of the Day needs a judge
average **above 8.00**, a figure CSSDA says varies with the quality of the
entries submitted; Special Kudos needs an average **above 6**; the public
awards need **more than 20 votes** and a judge average above 6. The 40/30/30
split is reported rather than stated in the jury rules, so when the artifact
depends on the ratio, mark it reported and score the axes separately too.

## Separate the published threshold from the sample

Report the distance to the applicable threshold. A selected sample cannot
estimate the chance of an award or what a different jury will reward.

## Check the contribution of each axis

Nine sampled entries, per-axis public scores:

| Entry | UI | UX | INN | Final | Axis spread |
| --- | --- | --- | --- | --- | --- |
| Why Zero | 8.87 | 8.90 | 8.93 | 8.90 | 0.06 |
| Son Daven | 8.46 | 8.51 | 8.53 | 8.50 | 0.07 |
| MECHA | 8.13 | 8.25 | 7.75 | 8.05 | 0.50 |
| monolayer | 7.77 | 7.63 | 7.73 | 7.71 | 0.14 |
| METRIC. | 7.60 | 7.69 | 7.63 | 7.64 | 0.09 |
| Jeffrey's LAB | 7.56 | 7.60 | 7.66 | 7.60 | 0.10 |
| Inngest | 7.60 | 7.18 | 7.62 | 7.47 | 0.44 |
| Thinkz | 7.16 | 7.39 | 7.31 | 7.28 | 0.23 |
| Royal Green | 6.97 | 6.97 | 6.93 | 6.96 | 0.04 |

The spread between a site's own three axes has a median of 0.10 and a maximum
of 0.50. Those observations describe this sample only. Recheck an unusual
split against the actual page. A compelling visual idea can coexist with a
broken interaction at any total.

For each plausible repair, multiply its estimated axis change by the stated
weight. Show the assumption and compare it to the gap. Report ties and
uncertainty if the evidence cannot distinguish the contributions. Never
discount a task failure because fixing it would move the total very little.

## What winners actually ship

The same nine sites, measured from their live HTML, CSS, and first-party
bundles:

| Capability | Sites | Read |
| --- | --- | --- |
| `clamp()` fluid type | 8/9 | Observed approach to responsive type |
| Self-hosted or variable font | 8/9 | Observed font delivery |
| `mix-blend-mode` | 6/9 | Common craft signal |
| Lenis or GSAP motion | 6/9 | Common, not required |
| `prefers-reduced-motion` | 6/9 | See below |
| Three.js or WebGL | 3/9 | **Not required** |

The nine sites cannot establish that a tool caused a score. Compare the
same content at narrow and wide sizes and with fallback fonts. Check the
intended experience with reduced motion. A legible system face or static
composition can serve the work. No library or font technology earns points.

## What the innovation axis costs

Three of the six sites using motion libraries included
`prefers-reduced-motion` and three did not. Inspect actual behaviour before
judging accessibility. A media query alone cannot prove the result.

The budgets stay authoritative. When an innovation move breaks one:

- Record it in `tradeoff_ledger/v1`: the move, the axis point it buys, the
  budget or success criterion it costs, and the mitigation if one exists.
- Let the user choose. Chasing a score past a WCAG criterion or a Core Web
  Vitals budget is a decision the brief records, never a default this skill
  takes.
- Prefer the move that buys the axis point without the cost: motion behind
  `prefers-reduced-motion`, a native control styled rather than rebuilt, a
  scene that degrades to a static poster. `omh-accessibility-audit` and
  `omh-frontend/references/web-vitals-budgets.md` own those budgets.

## Awwwards

Awwwards publishes four criteria instead (awwwards.com/about-evaluation, read
2026-11-07): Design 40%, Usability 30%, Creativity 20%, Content 10%, with
honorable mentions at 6.5 or more from the jury. Site of the Day has no published number (the page says only that the highest-scoring sites win it), so report the distance from 6.5 and make no Site of the Day claim. Score those four axes against
rendered evidence the same way, and never mix them with the CSSDA axes or
thresholds above. For any other body, ask for its published rules URL and score
only the axes it publishes.

## Boundary

Scoring a surface against a published rubric is a self-assessment. A jury
scores submissions; OMH does not, and no score prepared here predicts a
placement, a selection, or an award. Axis scores require rendered evidence —
the visual-QA owner produces it, and an unrendered page keeps every axis
`not_observed`. The stack table is a nine-site sample read on one date, not a
survey; treat a single row as an example and never as a rule.

## Attribution

The judging axes, weights, tiers, and thresholds are factual reporting of CSS
Design Awards' and Awwwards' published rules, read 2026-11-07 (the sampled scores and stack rows date from 2026-09-03). Per-axis scores are public
figures from entry pages; stack rows are measured from publicly served assets
on the same date. No page text, markup, or asset is reproduced here. OMH is
not affiliated with, endorsed by, or sponsored by CSS Design Awards, any award
body, or any site named above.
