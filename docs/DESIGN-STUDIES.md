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
rendered evidence. The study neither invokes tools nor changes the existing
[direction and revision contract](DESIGN-DIRECTION-ITERATIONS.md).

| Material | Try when it fits | Test the result |
| --- | --- | --- |
| Web, native and terminal UI | Keep a stable selection through a change in density | Run the action, resize, recover from failure and check focus |
| Poster and photo | Balance the subject against a quiet type area or use type as the image | Read at thumbnail and delivery size, compare exact copy and inspect protected edges |
| Motion and sprites | Cut on an action or follow a continuous path through the beat | Check movement and identity at transitions, then play the final result |
| Slides and print | Keep the argument legible at the intended distance | Reopen the output and inspect fonts, page edges and evidence |
| Charts, maps and diagrams | Align a comparison or trace a real path | Reconcile labels, scales, units and relationships with the source |
| Accessibility and localization | Preserve the reading order as text expands | Check reflow, keyboard operation and assistive technology separately |

In image cards, source kind suggests an information order. The supplied
sections determine the copy. The chosen poster archetype determines how to
stage it. Structured text retains exact labels and qualifiers. Extractive
drafts still require review. A new prompt has its own digest. Do not reuse a
previous image receipt for it.

## Agent and operator reference

The offline query accepts a surface, an intent and repeatable inspection
capabilities. Without a capability declaration it prepares requests for
evidence. The same methods ship with portable skills even without the CLI.

```sh
omh design study --surface web --intent explore --can pixels --can interaction
omh design study --surface photo --intent repair --can pixels --json
omh design study --surface motion --intent verify --can playback --json
```

Choose `explore` for open composition. Use `match` to preserve an approved
reference, `repair` for an isolated change and `verify` for read-only review.
Only exploration proposes new styles. The `design_study/v1` result stays
`prepared_not_observed` even if every tool is available. For example,
a host with playback alone still needs separate listening and frame checks
for a sound film. Skip inapplicable checks with the reason documented.
Use the real host's evidence for the resulting verdict.

## Maintainer comparison

Freeze a case list before changing guidance. Keep translations, crops and
paraphrases in one family. Reserve unseen families and include controls where
the desired outcome is restraint. Keep all attempts, including failed ones.
Have a reviewer compare anonymized artifacts in both orders. Check the core
task independently from visual preference.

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
