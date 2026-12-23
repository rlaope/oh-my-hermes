# The film loop: make it, look at it, fix it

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
