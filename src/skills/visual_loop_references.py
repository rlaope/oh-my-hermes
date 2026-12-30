"""Make-look-fix reference bodies for generated images and generated film shots.

They hold what a model cannot know from its own training: what Hermes' media
tools accept and refuse, where each call spends the user's money, and which
observation settles a round. How a picture should look stays with the brief.

The argument facts come from Hermes' ``image_generate``, ``video_generate`` and
``vision_analyze`` tool schemas. Hermes rebuilds the first two per session from
the configured backend, so each body tells the reader to trust the description
in its own tool list over this text.
"""
from __future__ import annotations


def image_loop_reference() -> str:
    return """# Generate, look, fix: images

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
- Check the available `aspect_ratio` values. If the requested shape is absent,
  allow room to crop a supported shape or set the page in HTML and generate
  only the artwork.

## A product image in a feed such as X

Decide what the picture must prove before generating anything. A new invoice
layout can use the actual export with private details removed and the total,
unit and column labels still in context. Keep product evidence in a separate
unchanged layer from any illustration. Use an approved local capture at a
named revision. Never redraw the UI or send private files to a generator.
A still cannot prove interaction speed. For a static brief, show the resulting
state and narrow the claim. For a concept, label it visibly.

Inspect the intended crop and expanded view. Without the surrounding post,
can a reader identify what changed and read the decisive detail? If the unit
or qualifier disappears in the small view, reframe or reduce the claim.
Supply an accurate image description when requested. Mark an estimated crop
as such. A local preview establishes neither publication nor engagement.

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

- For a matched series, lock only the traits that must carry over. Use the
  accepted reference where supported and permitted. Otherwise repeat those
  traits in writing. For a comparison, hold scale, pose and lighting constant
  so the subject difference is visible.
- For independent concepts, start each from the shared brief. Let a product
  detail, an editorial illustration and a type study use different framing.
  Do not pass the first candidate as a style reference to its alternatives.
- Compare the set on one sheet at the intended size. Check continuity in a
  sequence and useful differences among alternatives. Keep the strongest
  valid version of each within the agreed budget.

## What you may claim

A returned file shows that a call succeeded. Say that the text is correct only
after reading it in the crop, and that the image is delivered only after the
channel accepted it.
"""


def generated_clips_reference() -> str:
    return """# Generated clips as shots

Use a generated clip for what code and capture cannot give: people, places,
weather, cloth, water, a real camera move. Draw interfaces, charts, logos, text
and numbers in the renderer. A generated look-alike of a real product screen is
never evidence of that product.

## Check first

- `video_generate` must be in your tool list, or `tool_search` must find it. Its
  description says when no backend is configured. The model is the user's setting
  and not an argument.
- Hermes builds the arguments from the configured model. Use only those your own
  tool list shows:
  - `image_url` animates a still. Some models require it, some refuse it.
  - `end_image_url` fixes the last frame. It needs `image_url`.
  - `reference_image_urls` keeps a person or object the same. It cannot be
    combined with `image_url` in one call.
  - `duration` is clamped to the range the model supports. Measure the file.
- A local image goes to the provider when the call runs. Ask before sending
  a photo of a person or an unreleased product.
- Clips cost far more than stills. Make a table of shots, takes per shot and the
  total, and take it through `omh-spend-gate` before the first call.

## Settle the stills before the motion

1. Make one reference image for each person, object and place that returns.
   Follow the image loop: open it, zoom in, fix it, get it accepted.
2. Make the first frame of every generated shot from those references. Put all
   first frames on one sheet. Fix faces, clothes, light direction and screen
   direction here, where a fix costs an image and not a clip.
3. Animate the accepted frame. In the prompt give one action, one camera move and
   how the shot ends. The image already describes the scene.

## Choose a take

- Look at a sheet of frames from the whole clip, not only the first one. Hands,
  faces, text and objects that change count usually break in the second half.
- Use the good part. Three clean seconds of a six-second clip are a shot.
- Write down for each take: file, used range, and why the others were rejected.
- After two failed takes, change the shot, not the adjectives: a shorter action,
  a closer frame, a still camera, or a cut before the part that breaks.

## Put it on the timeline

- Bring the clip in as a declared local file; any source frame rate works. Match
  its brightness and colour to the shots on both sides of it.
- Compare the last frame before each cut with the first frame after it: the same
  person, the same side of the frame, the same light.
- Mute the clip's own audio unless the brief asked for it. Sound belongs to the
  film's cue list.
- Titles, captions and numbers go on top in the renderer.

Say in the delivery note which shots were generated.
"""


def film_loop_reference() -> str:
    return """# The film loop: make it, look at it, fix it

Read this for every film. It names the few files to read before the first frame
and the checks that decide a round. Everything else under `references/` answers
one question; open it when you have that question.

Set `S=<skill_dir>/toolkit/scripts` from the loaded skill directory. `$TOOLS` is
`--browser FILE --dependency-root NODE_MODULES --ffmpeg FILE --ffprobe FILE`.

## Read before the first frame

| Film | Read, besides this page |
| --- | --- |
| An idea, with nothing of a product on screen | `references/genres.md` |
| A product, launch, brand or work film | `references/brief-and-locales.md`, `references/storyboard-and-evidence.md` |
| A remake or "like this video" | `references/cut-sheet.md` |
| Generated shots of people or places | `references/generated-clips.md` |
| Captured from a game or simulation | `references/game-capture.md` |

Open later, for one question each: a renderer flag, limit or refusal
that `toolkit/README.md` does not cover, `toolkit/REFERENCE.md`;
the scene API, `references/craft-engine.md`; Korean voice, music or loudness,
`references/craft-audio.md`; delivery checks, `references/render-qa-delivery.md`;
hype type, `references/kinetic-type.md`; a 60-120 s product launch,
`references/launch-film.md`; how to do one effect, `references/craft-techniques.md`.

## 1. Decide on one page

- One sentence that a viewer should be able to say afterwards. Every beat earns
  its place against it.
- Channel, then shape. A Reel, Short or TikTok is 9:16 unless the user said
  otherwise; `new_project.py --channel shorts` sets the canvas and `REEL.safe`.
- Beats in a table: time, what visibly changes, what carries over into the next
  beat, and the sound event or a deliberate silence. Write the scenes and their
  start times in `FILM/script.json` (below). `timeline.py` turns it into
  `timeline.json` and `reel/timeline.js`; the scenes, the sound list and the
  review sheets read those, so never edit them by hand.
- Where each shot comes from. Interfaces, type, charts and diagrams are drawn in
  code. A real product is captured from the real product. People, places and
  weather are footage or generated clips. One film can mix all three:
  `REEL.video` places a clip on the exact film time.
- Where the sound comes from. In order: the user's file, a track from a library
  whose licence you can cite, a paid music service after `omh-spend-gate`. If
  none is available, deliver without music and say so.

A film without narration needs no more than this:

```json
{"duration": 15, "lines": [], "sfx": [],
 "scenes": [{"id": "problem", "start": 0}, {"id": "turn", "start": 6.5}, {"id": "end", "start": 12}]}
```

```sh
python3 $S/timeline.py FILM/script.json
```

On a tall canvas use the height: a layout that fills only the upper half reads as
a slide on a phone.

Facts about the kit that save a round:

- The scene API is the `API summary` section of `references/craft-engine.md`; the
  rest of that page is effect code to open when you need that effect.
- Scenes in `script.json` are beats. A continuous film can use one `REEL.scene`
  and read them with `cue('scene.turn')`; the review sheets still work per beat.
- Fonts must be TTF or OTF, and the macOS Korean system font is a `.ttc`.
  `fc-list :lang=ko file family` lists what is installed.
- `REEL.safe` clears the top, bottom and side margins of a tall canvas, not the
  column of buttons at the lower right of the player.
- `--sub 4` averages four captures. A small, bright, fast object shows as four
  copies; slow it down or raise the number.

## 2. Test the story before the polish

Build every beat as plain shapes and real words, at full length, and render it cheap:

```sh
node $S/render.mjs --dir FILM/reel --out FILM/out/rough.mp4 --scale 0.5 --fps 12 $TOOLS
python3 $S/contact_sheet.py --video FILM/out/rough.mp4 --story 12 --out FILM/qa/story.png
```

Give the sheet to a reader who has not seen the brief: a delegated agent that
gets only the image and the question "What happens here, and what is it telling
you?". Compare the answer with your sentence. If it misses the point, change the
beats and not the styling. No delegation available: say that this check was not
made; your own reading does not replace it, because you know the answer.

## 3. Finish beats, worst first

```sh
python3 $S/contact_sheet.py --video FILM/out/draft.mp4 --beats --timeline FILM/timeline.json --out FILM/qa/beats.png
python3 $S/contact_sheet.py --video FILM/out/draft.mp4 --cuts --out FILM/qa/cuts.png
python3 $S/motion_check.py FILM/out/draft.mp4 --ffmpeg ffmpeg
```

1. Open the sheets, then open single frames at full size where something looks
   off. A sheet shows composition and order; it hides small type and flicker.
2. Name the weakest beat and what is wrong with it in one line. "Could be more
   dynamic" is not a finding. "The number lands before the bar it describes" is.
3. Fix that beat, render it and the cuts on both sides, and compare the same
   times before and after. If it is not better, take the old one back.
4. Keep the best version under its own name. Repeat until no finding is left
   that you would show the user, or the budget is used up.

Have the critique made by an agent that did not build the film, when delegation
is available. Give it the sheets, the sentence and the format, not your reasons.

`--cuts` measures the cuts itself. A film made as one continuous shot has none and
the command says so; give it the times of the big changes (`--cuts 3.0,6.1`) or
skip it.

On the cuts sheet check what continues: the same person and object, the side of
the frame, the direction of travel, the light.

## 4. Matching a reference

```sh
python3 $S/film_measure.py measure REFERENCE.mp4 --out FILM/qa/reference.json
python3 $S/film_measure.py compare REFERENCE.mp4 FILM/out/draft.mp4 --sheet FILM/qa/compare.png
```

Measure before you design: cut times, how much moves and when, brightness, where
the sounds hit. The comparison puts both films side by side at the same time. It
describes differences and gives no grade. Match what the user liked in the
reference; its brand, footage and music are not yours to copy.

## 5. Sound follows the picture

Skip this for a silent film.

```sh
python3 $S/sound_cues.py FILM/timeline.json --video FILM/out/draft.mp4 --sounds FILM/sounds.json --check
```

- Every event you declared (a scene start, a named cue) gets a sound or a silence
  with its reason in `sounds.json`. Points that were only measured are
  suggestions; most cuts need no sound (kinetic type is the exception).
- The hit inside the file is placed on the event, not the start of the file.
- `mix.py` reads the cue list, sets the loudness and limits the peaks.
- When a film feels busy, remove effects before changing their level.

## 6. Finish

Check the encoded file, not the project. `--audio-mode` is `muted` for a silent
film, `effects` for sound effects without music, `music-only` for music with or
without effects, `narration` when someone speaks:

```sh
python3 $S/qa_check.py FILM/out/final.mp4 --audio-mode muted --aspect 9:16
```

`finish.py` takes the poster 1.5 s before the end. Open it, and choose a settled
moment with `--poster SECONDS` when that frame is in a transition.

You can state what you measured and the frames you opened. Whether it feels right
at full speed with sound is for the person: list it as theirs to watch, with the
two or three moments worth their attention. Deliver the file with its size,
length, shape and sound level, the shots that were generated, and what is left.
"""


def image_loop_reference_templates():
    from .render import SkillReferenceTemplate

    return [SkillReferenceTemplate("img-summary", "references/image-loop.md", image_loop_reference())]
