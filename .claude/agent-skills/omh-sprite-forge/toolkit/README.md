# Optional sprite-forge toolkit

Original OMH helpers and synthetic fixtures, MIT, copyright 2026 oh-my-hermes
contributors. No upstream sprite-forge code is copied. The implemented backend
is **direct Pillow**; numpy is neither used nor required. Loading/installing
the skill reads text only and does not install packages or execute a helper.

## Operator setup and command

Requires Python 3.11+ and optional `pillow` in a separate operator-owned
environment. Explicit setup example (not auto-run by OMH):

```sh
uv venv --python 3.12 /your/scratch/sprite-venv
uv pip install --python /your/scratch/sprite-venv/bin/python pillow
```

Run from this toolkit's directory using that interpreter and a finite host
terminal timeout:

```sh
/your/scratch/sprite-venv/bin/python scripts/forge.py process \
  --input sheet.png --rows 2 --cols 3 --output /your/scratch/new-frames \
  --key FF00FF --tolerance 30 --target-height 128
```

`--help` needs only stdlib and works without Pillow. When Pillow is missing,
`process` and `selftest` exit nonzero and create no output directory.
`examples/layout.json` is a small text example of the layout/arguments (not an
executable fixture).

## Inputs and refusals

- Input is a single PNG sheet laid out as a grid (2x2, 2x3, ...). Strip
  layouts (1 row or 1 column with more than one cell) are refused with a
  message telling the operator to regenerate as a grid. Wide effects
  (slashes, muzzle flashes) belong on a separate sheet, not an oversized cell.
- The grid does not have to divide the sheet. Image models emit fixed sizes, and
  1024x576 or 1024x1024 with 3 columns leaves a remainder. Each cell edge is then
  rounded to the nearest pixel (1024 / 3 gives edges 0, 341, 683, 1024), so cells
  differ by at most 1 px. Nothing is padded, resampled or trimmed, and a body that
  reaches an edge is still refused as bleed, so no sprite is cut. `grid_fit` in
  `qc.json` records the mode (`exact` or `rounded_edges`) and every edge; stdout
  prints the mode. A wrong `--rows`/`--cols` is therefore no longer caught by
  division: read `grid_fit` and the frames.
- Refused before any output is written (exit 2, message on stderr):
  missing Pillow; file larger than **64 MiB** (`MAX_FILE_BYTES`); a side
  larger than **8192 px** (`MAX_SIDE_PX`) — both module constants so tests
  can lower them; an existing output directory (no overwrite flag exists);
  traversal or symlink path components (only macOS's own `/etc`, `/tmp`,
  `/var` into `/private` are trusted); an empty cell; a cell whose opaque
  region touches the cell edge (bleed) — the message names the cell index.
- Background rule: if the sheet has an alpha channel with any transparency,
  that alpha is used as-is (opaque = alpha >= 128) and no key color is
  guessed. Otherwise the sheet is chroma-keyed: a pixel is background when
  each RGB channel is within `--tolerance` (default 30) of `--key`
  (default `FF00FF`).
- Per cell the largest 4-connected opaque component is kept, plus any
  component with pixel area at least 5% of that largest component
  (`SMALL_COMPONENT_FRACTION`); smaller specks are dropped. No de-fringing,
  halo removal or geometry repair is performed.
- The caps are input refusals, not a performance guarantee: connected-component
  analysis is pure Python and is intended for ordinary sprite sheets, not for
  8192x8192 stress loads. These do not replace the host execution timeout.
- No network access; nothing outside the new output directory is written.

## Outputs and exact metric definitions

- `frame_000.png`, `frame_001.png`, ...: equal-size RGBA frames, every body's
  bottom (feet) on one shared baseline row (`baseline_y`, the frame's last
  row) and every body axis (`axis_x`) on the frame's centre column (`pivot_x`). A
  one-sided prop widens every frame instead of pushing the body aside. Frames
  named in `--free-frames` keep their offset from the gated frames' pivot (median
  body axis and feet row).
- `sheet.png`: the frames re-composited into an aligned rows x cols grid.
- `qc.json` (`sprite_forge_qc/v1`): the numeric QC receipt. Its own hash is
  excluded; hash it separately when retaining evidence.

Exact metric definitions:

- **body height** (per frame): number of pixel rows spanned by the opaque
  bounding box of the retained components in that cell, measured on the input
  sheet before any scaling. It only sets the common scale.
- **core** (per frame): the retained body with every part thinner than
  `core_thickness` removed (a morphological opening by a square of that side).
  `core_thickness` is one third of the sheet's median thickest body part, so a
  blade, staff or outstretched arm drops out and head and torso stay.
  `core_height` runs from the top of the core to the feet row; `core_area` is its
  pixel count over the top half of that height. Legs are left out because in a walk
  they drop in and out of the core as they merge and part.
- **scale_ratio** (per frame): the change in `core_height` and the change in
  `sqrt(core_area)` against the gated medians, taking the smaller one when both
  point the same way and 1.0 when they disagree. A body drawn larger or smaller
  moves both together; a raised weapon, a cape or a crouch moves one of them more
  than the other.
- **body_scale_cv**: population standard deviation of the gated frames'
  `scale_ratio` divided by their mean. Threshold: **0.08**.
- **common scale**: a single scale factor applied to all frames so the median
  body height maps to `--target-height`; omitted `--target-height` keeps the
  median, i.e. scale = 1.0. Resizing is nearest-neighbor.
- **baseline_y**: without `--free-frames` the shared bottom row every body's
  feet sit on (the frame's last row). With it, frames use the scaled cell as
  canvas (wider when a one-sided prop needs it) and `baseline_y` is the median
  source feet row after scaling.
- **free_frames / gated_frames**: `--free-frames 2,5` (0-based) names frames that
  leave the ground on purpose. They keep their offset from the gated pivot and
  are excluded from the feet, axis and scale-drift gates, though their `scale_ratio`
  must stay within 30% of 1.0 (`free_height_ratio_dev`). At most one frame in
  three may be freed and at least two stay gated. A pass with freed frames is
  `PASS_FREE_FRAMES` (exit 0), printed with `free_frames` and `gated_frames`. Name
  the frames from the art-direction record before the run; the helper cannot see
  the order of events, so the list in the record is the control.
- **axis_x / feet_x** (per frame): `axis_x` is the median over the core's rows of
  the midpoint between its leftmost and rightmost pixel; a prop or cape moves it
  only by filling about half the rows. `feet_x` is the mean x of the opaque pixels
  in the lowest 25% of `core_height`, both legs included, so a foot lifted a little
  in a walk still counts.
- **anchor_x_max_dev**: per frame, `anchor_x_dev` is `feet_x - axis_x` minus its
  gated median, divided by the gated median `core_height`; the gate is the largest
  absolute value. It is measured on the INPUT and compares two separate parts of
  the body, so placement cannot satisfy it by construction. Threshold: **0.15**.
  REGENERATE on it means the legs do not sit under the body as in the other
  frames, or something wide pulled the axis, so the feet would slide.
  `source_x_shift` (where the body stood in its cell, as a share of the cell width)
  is reported and not gated, because placement removes it.
- **review**: frames a person must look at before accepting a pass. It never changes
  the verdict or the exit code. `scale_disagreement` lists frames whose
  `core_height_change` and `core_mass_change` (the change in `sqrt(core_area)`)
  differ by more than **0.08**, with both values. `source_x_shift` lists gated frames
  whose shift is larger than **0.15**. When `review.frames` is not empty, stdout
  carries `"summary": "PASS, review frames 2"` and the status `ok_review` instead
  of `ok` or `ok_free_frames`.
- **anchor_y_max_dev**: largest distance of a gated frame's feet row (lowest
  retained opaque row) from the median feet row, measured on the INPUT sheet and
  divided by the cell height. It is measured before alignment because alignment
  sets the output feet by construction, and as a maximum because a standard
  deviation dilutes one lifted frame among many. Threshold: **0.05**.
  REGENERATE on it means a pose stands off the baseline in the source image; the
  output frames are aligned. `anchor_y_std` (population std) is reported only.
- **key_spill_pixels / key_spill_share**: retained opaque pixels within twice
  `--tolerance` of the key colour (magenta fringe, or a costume colour near the
  key). Reported, not gated, null on alpha input, and without a fixed threshold:
  compare with a clean sheet and look at the edge on a dark ground; a fringe
  means regenerate on another key (`--key 00FF00`) or despill outside this helper.
- **verdict**: `PASS` when `body_scale_cv <= 0.08`, `anchor_x_max_dev <= 0.15` and
  `anchor_y_max_dev <= 0.05` over the gated frames, otherwise `REGENERATE`. A REGENERATE verdict still writes all outputs but
  exits with code 3; fix the source sheet, not the produced frames.

`qc.json` also records frame_count, rows, cols, cell_size, frame_size,
baseline_y, pivot_x, grid_fit, per-frame bbox/height/core/axis values, thresholds, input sha256, output sha256s
(frames and sheet), script sha256, Pillow version and argv.

Exit codes: **0** PASS or PASS_FREE_FRAMES, with or without `review` frames; **2** refusal (no output directory or files);
**3** REGENERATE (outputs written for evidence). Read the files back and
verify actual bytes and QC values, not just the success message.

## What the measures cannot see

The thresholds were set on synthetic figures, not on a corpus of model output.

- **Walk or slide.** Legs move under the body in a walk, so a real slide below 15%
  of the core height passes. For an idle or attack with planted feet, read the
  per-frame `anchor_x_dev`; values that should be near 0 and are not are a slide.
  A lean, or a cape flaring from the shoulders, also moves the axis over planted
  feet by a few pixels (6 px on a 170 px test figure with a 100 px cape).
- **Long strides.** A run with only the trailing foot low, or a thin prop lying at
  foot level, moves `feet_x` and can come close to 0.15 or pass it.
- **Thick props.** A prop thicker than a third of the thickest body part (club,
  shield, axe head) counts as body. Raised, it moves both scale measures and can
  still give REGENERATE; keep it on its own sheet.
- **Rescale or pose.** A smaller body behind a bigger cape, a crouch, a flaring cape
  and a body stretched one way all make height and mass disagree. `scale_ratio`
  takes the smaller change, so a real rescale of this kind can pass. When the two
  differ by more than 0.08 the frame is in `review`: compare it with its neighbours
  and regenerate if the head or torso changed size. A smaller difference is not
  named: on the test figures a 25% smaller body behind a cape is failed or named at
  every cape width tried, but a 20% smaller one behind a mid-size cape passes unnamed.
- **A deep crouch** that loses both height and visible mass can still fail. Keep it on
  its own sheet when it does.
- **One frame among many.** `body_scale_cv` is a spread, so one 25% larger frame
  among twelve stays under 0.08. Read the per-frame `scale_ratio`.

## Self test

```sh
/your/scratch/sprite-venv/bin/python scripts/forge.py selftest \
  --output /your/scratch/sf-selftest-new
```

Synthesizes a 2x2 #FF00FF sheet in memory with four simple figures of slightly
varied height/offset, processes it, asserts 4 frames of equal size and a PASS
verdict; then synthesizes a 1x4 strip and asserts refusal. Prints a summary
and exits 0 only if all checks pass. Needs Pillow (it builds and processes
real images); without Pillow it exits 2.

## Provenance

The shipped `upstream-manifest.json` is a closed per-resource provenance
inventory. All shipped resources are original OMH; Pillow is not redistributed
here. See `LICENSE.upstream` for the original resource MIT license.
