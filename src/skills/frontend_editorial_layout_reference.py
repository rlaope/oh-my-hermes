"""Reference body for editorial page layout: the axes, not the answers."""

from __future__ import annotations


def editorial_layout_reference() -> str:
    return """# Editorial Layout

Layout is the part of a page that is decided before colour and type: the
skeleton, the whitespace, the order of attention, where one section ends, and
where images sit. This reference covers those choices only. Palette and type
stay with `references/design-system-contract.md`; the direction itself is named
in `references/taste-foundations.md`.

## Hierarchy before boxes

Build the order of attention from whitespace and type-size contrast first.
Where the chosen direction does not make the box its own language, group
related items with space and thin rules, and keep a filled or bordered box for
an item the reader acts on as a separate object: a page where every group sits
in a box has no group that leads, because the boxes carry the same weight. In
a direction that boxes everything on purpose (`references/taste-foundations.md`
names such directions), hierarchy comes from size, weight and position, because
the boxes carry equal weight.

## The seven axes

For a choice that affects the layout, give one line of reason from the subject.
Consider the images, their ratios and the actual length of the copy. The
examples are a starting vocabulary, not a closed list.

1. **Skeleton / grid** - single column, two-column split, left margin with a
   pinned label, asymmetric twelve-column, stacked full-bleed bands, offset
   columns.
2. **First screen** - oversized type alone, type beside one large image,
   full-bleed image with a text panel, a product capture under one line, an
   index of what the page contains.
3. **Section boundary** - thin rule, a change of ground, empty space only, a
   label in the margin, a full-width image, a hard edge between bands.
4. **Image placement** - full-bleed, inset with a caption, split against the
   text, overlapping a type block, a strip of small frames, one image per
   section pinned while text moves.
5. **Signature moment** - one oversized figure, a pull quote, a single
   product capture at true size, a timeline, a before and after pair, a large
   closing line.
6. **Density** - sparse with one idea per screen, a steady reading column,
   mixed with one dense block per section, dense and tabular throughout.
7. **Screen corners and navigation** - what sits at the edges of the screen:
   one top bar, an identity label in one corner with the main action in the
   opposite one, a floating bar, a side rail, a text-only index, navigation
   folded into the first screen. Corner radius is not this axis; it belongs
   to the contract's Shapes section.

## Test alternatives when the direction is open

Sketch from the actual material first. If the first arrangement hides the
subject, try a different path through the same content before borrowing a
style. Compare which details survive at the smallest target width. Keep a
familiar structure when it best supports the task.

If the user asks for continuity, use the approved work as the reference.
For an isolated repair, leave the frame intact. No cross-project history or
variation quota is needed.

## One frame, varied interiors

Within a product, pages share the frame when it helps navigation. Repeat a
layout for items people compare. Change the composition when the reading
task changes, such as moving from a timeline to a featured artifact. Use a
change of ground or color mode to signal a meaningful transition and check
contrast through it.

## Static and moving layouts

For a reading page, test the still layout before adding movement. For an
experience built around time, prototype the critical transition early.
Check the start, handoff and settled frames and the reduced-motion path.

## Images

1. Use what exists first: images already in the project and real captures of
   the product. Generate an image only when nothing exists for the slot.
2. Lay text over the image in HTML. Never bake text into the image file: baked
   text cannot be translated, corrected, or read by a screen reader.
3. Compose the image with the text area left empty, so the overlay does not
   fight the subject.
4. Generate at the aspect ratio of the slot. Cropping a generated image to fit
   moves the subject out of the composition that was approved.
5. Make the dark variant an edit of the approved light image, changing lighting
   and background only, not a new generation. The composition then stays put
   when the theme flips.
6. Open each image and look at it before placing it. A file that exists is not
   evidence that it shows the right thing.

## Phone width

Multi-column, margin, and split skeletons fold to one column. A label pinned in
a margin returns to the flow, above the content it names. After the fold, run
the mobile density gate in `references/mobile-density-gate.md`; the fold alone
does not show the page holds at phone width.

## Record the choice

Document consequential layout choices in the project's existing design
record. Keep the reason and the breakpoint or task that would invalidate it.

## Boundary

This reference shapes the prepared layout and the plan for it. It does not
substitute for observed rendered evidence: the visual-QA owner judges what
shipped, at each width, from a capture.
"""
