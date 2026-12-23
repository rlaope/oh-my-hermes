# Generate, look, fix: images

Use this when an image tool is present and the user wants the image, not only a
prompt. A prepared prompt card is where the loop starts, not the result.

## Before the first call

- Agree on the number of generations. If the user gave none, plan for at most
  four per image and say so. When each call bills the user's own credits, get
  `omh-spend-gate`'s approval for the whole budget once.
- Write the exact visible strings as a list. This list is what you check later.
- Read the `image_generate` description in your own tool list. Hermes builds it
  from the configured model, so it states what this session can do:
  - No `image_url` argument: the model cannot edit. Every fix is a new image.
  - `image_url` described as a style reference: its look is copied and the
    picture itself is not edited.
  - `image_url` described as an edit: pass the best version so far and name only
    the change.
  - `reference_image_urls` has a stated maximum. Some models count `image_url`
    toward it.
- `aspect_ratio` accepts only landscape (16:9), portrait (9:16) and square. For
  4:5 or a long page, generate the nearest shape with room to crop, or set the
  page in HTML and generate only the artwork.

## Each round

1. Open the whole image with `vision_analyze`. Judge it at the size people will
   see: a thumbnail in a feed, a slide on a wall.
2. Zoom into every string with `region`, given as `[x1, y1, x2, y2]` in pixels of
   the original file. The crop keeps full resolution; the full view does not.
   Read each string letter by letter against your list, digits and Hangul first.
3. Name the one worst problem and where it is.
4. Fix that. With an editing model, start from the best version so far and state
   what must not change. Then check the fixed place again, and check that the
   rest did not move.
5. Keep the best version by name. A later version is not better because it is
   later, and a round that made it worse is discarded.

Stop when every string matches and no named problem is left, or when the budget
is used up. Hand over the best version and say which problems remain.

Leave `upscale` off for a picture with lettering or faces: that pass redraws fine
detail.

## Lettering that will not come out right

If a string is wrong twice, stop asking the model to write it. Generate the
artwork without any text, with calm space where the text goes, and set the copy
over it in HTML or SVG with a real font. Capture that page as the final image.
Go straight to this for more than about three lines of text, small type, tables,
and copy the user may edit later.

## A set of images

- Finish one image first and get it accepted. It is the reference for the rest.
- Pass it as a reference in every later call and change only the subject. Without
  reference support, repeat the same written description of palette, line,
  lighting and framing, and expect more drift.
- Judge the set on one sheet, side by side. The image that does not belong is
  visible there and not when opened alone. Redo that one.

## What you may claim

A returned file shows that a call succeeded. Say that the text is correct only
after reading it in the crop, and that the image is delivered only after the
channel accepted it.
