"""Phone-screen density gate: the body of `references/mobile-density-gate.md`."""

from __future__ import annotations


def mobile_density_gate_reference() -> str:
    return """# Mobile Density Gate

Test whether the person can see and act on what they came for. This gate
adds to `screenshot-loop.md` and keeps its 375 capture.

## Two axes, judged separately

- **Hygiene** covers clipping, unintended page overflow, obscured focus,
  mistaps and unwanted zoom.
- **Density** asks what the first screen lets a person read or do and
  how much work it takes to reach the next step.

Passing hygiene alone is not a pass. Record both findings separately.

## Measure the actual task

1. Name the phone viewport, default 390x844 CSS px, and the task.
2. For a queue, measure where the first data row starts in CSS px from the
   viewport top. Use the first action control for a task such as starting
   a search. Check the rendered box and what is visible inside it.
3. For those quick-access tasks, 300 px is an agreed default a project may
   change. If y exceeds it, report what takes up the space. A row hidden
   by a sticky notice fails even inside the limit.
4. For a photo essay, measure how much of the opening image and its caption
   can be read together. Exclude the queue threshold. For consent, keep
   the consequences before the action even when that requires scrolling.

## Lay controls flat before hiding them

- Re-flow stacked filters, selects and labels into rows first; two or three
  short controls often fit on one line at phone width.
- Collapse behind a button last. A control used on every visit then costs
  two taps (open, then act). Keep safeguards for destructive actions.
- To save a row, shorten the label or set it beside its control instead of
  above it. Every control keeps its visible label
  (`references/forms-and-input.md`), and a placeholder is never the label: it
  disappears on the first keystroke.

## Extend the rule the project already has

Find the project's existing responsive rule (a breakpoint, a container
query, a shared layout class) and extend it before writing a second one: a
parallel rule drifts from the first at the next redesign. A screen that has
to differ from its siblings says why in a comment beside the rule, so the
next editor can tell a decision from an accident.

## A bar that hides on scroll

Move it with `transform` (a translate in, a translate out). Switching its
`display` or `position` takes it out of flow or puts it back, the content
under it changes height, and the line being read jumps. Give the movement a
`prefers-reduced-motion` branch that shows or hides the bar without the
slide. Reveal it on keyboard focus so offscreen controls stay reachable.

## Horizontal scroll is a failure when the whole reading page drifts

Fix unintended page overflow at the source. Avoid shrinking text or
clipping the body to hide it.

- For single-record lookup, try stacked rows with label and value pairs.
- For a board used one queue at a time, try tabs. If people move items
  between queues, retain a destination picker accessible from each item.

When cross-column comparison needs the table, keep its headers and
contain scrolling within a named region. Check keyboard access and exit,
cell text reflow and the last column at 320 CSS px for vertical pages.
Keep surrounding paragraphs in the page flow.

## How to look

- Set touch and a mobile user agent where supported. Verify
  `(hover: none)` and `(pointer: coarse)` separately. A width-only capture
  leaves device behavior unobserved.
- Capture the first viewport, not the full page, for fixed elements.
  Capture after scrolling past each trigger. Open the software keyboard
  and check that the active field, error and recovery action stay reachable.
- An executor can measure with `toolkit/scripts/phone_check.py`. Read
  `toolkit/README.md` first. The default row guess can select a navigation
  item. Inspect the match and scope it, e.g. `--data 'main tbody tr'`.
  Wait for a real result and exclude loading skeletons. If there are
  no results, test the empty state's next action separately. Record missing
  measurements as `not_observed`.

## Hygiene list

- Touch target size — `design-system-contract.md`, the accessibility
  section; `omh-accessibility-audit` for the audit.
- Check inputs below 16 px for focus zoom on iOS Safari. Keep user zoom
  available and verify the actual device behavior.
- Dynamic viewport units (`dvh`, `svh`) for full-height sections, so the
  browser's collapsing toolbar does not cut the bottom.
- Safe-area insets (`env(safe-area-inset-*)`) on fixed bars at the screen
  edge, so a notch or home indicator does not cover them.
- Clipped labels that carry meaning.

If space permits, extend a small target's hit area, not its visible size.
Tap both edges and the neighboring control. If the hit areas overlap,
increase spacing or reflow the group.

## Report shape

Three parts, in this order:

1. **Changed** — pair before and after at the same viewport. For example,
   `first row y: 514 -> 311px` still exceeds the default queue limit.
2. **Concerns** — judgement calls and what each rests on: a control left
   collapsed because it is rare, a screen that differs from its siblings,
   a threshold the project moved.
3. **Not checked** — viewports, states, devices and pages that were not
   captured, each named.

For a measured change such as `3 rows -> 1 row`, keep both captures.
An item without a number is counted as not done for a numeric target.
For focus recovery, record the key sequence and the resulting focus.

## Open limits

- The 300 px default is a convention the team agreed to, not something
  measured about people; a project with other content may set another.
- Emulation approximates a phone. Nothing in this gate replaces watching a
  person use the surface on a real device.

## Boundary

OMH itself never launches a browser or measures a page; the toolkit script
runs only when the executor runs it. The viewport, the touch
emulation setting and every pixel value here are executor-observed
evidence; a density claim without a capture and a measured number at a
named viewport is a prepared claim, not an observed one. PASS, REVISE or
BLOCK stays with `visual-qa`.
"""
