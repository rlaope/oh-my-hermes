# Optional local show-reel toolkit

This is executable **companion data**, not an OMH renderer command. Catalog,
install, update, routing and doctor only materialize/read its declared UTF-8
bytes. They never import/run these scripts or install production tools.

Limits, capture contract, colour, policy keys, metric definitions, provider scripts,
locales, audio details and licence are in `REFERENCE.md`.

## Explicit host invocation

Resolve this directory from the loaded skill's base/returned `skill_dir`; read
this README and script help with ordinary file tools. Hermes may use
`read_file(<skill_dir>/toolkit/README.md)`; portable hosts use their own file
reader. No Hermes-only tool is needed to use the portable kit.

Prerequisites: Python >=3.11; Node, an **explicitly supplied** local `puppeteer-core`
dependency root, a Chrome or chrome-headless-shell executable, FFmpeg with libx264 and
FFprobe for capture. Optional: numpy for `music_tools.py analyze`/`gap`, Pillow for
`prep_images.py`, `swiftc` on macOS for cutouts. No
npm/pip/font setup, CDN, provider account or home font scan is performed; the only
network-reaching scripts are the opt-in provider scripts in `REFERENCE.md`, which run
only when you invoke them. `preflight.py` reports what is present. Use only explicit
licensed local TTF/OTF fonts for rendering: the cmap gate does not support
WOFF/collections. A missing font/tool/glyph is HOLD, never substitution. Only macOS
capture execution has been exercised; Linux/Windows render execution is HOLD/refused
while installing the data stays portable. Host smokes used chrome-headless-shell 145,
152 and 158 with puppeteer-core 25.15.0 and 26.3.0.

```sh
S=toolkit/scripts
python3 $S/preflight.py --browser /explicit/chrome-headless-shell --dependency-root /explicit/node_modules
python3 $S/new_project.py PROJECT --ratio 16:9 --duration 60 --font /explicit/Display.ttf --font /explicit/Mono.ttf --language en
python3 $S/new_project.py PROJECT --channel shorts --duration 30 --font "/explicit/My Display.ttf" --bg "#101418" --ink "#f2f2f2" --accent "#3a7bd5"
python3 $S/timeline.py PROJECT/script.json --music-analysis audio/music/analysis.json
node $S/render.mjs --dir PROJECT/reel --out PROJECT/qa/stills_s01 --stills 0.5,3.2,5.4 $TOOLS
node $S/render.mjs --dir PROJECT/reel --out PROJECT/qa/stills_all --every 0.5 $TOOLS
node $S/render.mjs --dir PROJECT/reel --out PROJECT/out/draft.mp4 --scale 0.5 $TOOLS
python3 $S/contact_sheet.py --video PROJECT/out/draft.mp4 --every 1 --out PROJECT/qa/sheet_draft.png
python3 $S/contact_sheet.py --video PROJECT/out/draft.mp4 --beats --timeline PROJECT/timeline.json --out PROJECT/qa/sheet_beats.png
python3 $S/contact_sheet.py --video PROJECT/out/draft.mp4 --cuts --timeline PROJECT/timeline.json --out PROJECT/qa/sheet_cuts.png
python3 $S/contact_sheet.py --video PROJECT/out/draft.mp4 --story 12 --out PROJECT/qa/story.png
python3 $S/film_measure.py measure PROJECT/research/reference.mp4 --out PROJECT/research/reference.json
python3 $S/film_measure.py compare PROJECT/research/reference.mp4 PROJECT/out/draft.mp4 --sheet PROJECT/qa/compare.png --out PROJECT/qa/compare.json
python3 $S/sound_cues.py PROJECT/timeline.json --video PROJECT/out/draft.mp4 --sounds PROJECT/sounds.json --check
node $S/render.mjs --dir PROJECT/reel --out PROJECT/out/video.mp4 --sub 4 $TOOLS
python3 $S/music_tools.py analyze PROJECT/audio/music/track.wav --bpm 174 --start 0 --window 40 --out PROJECT/audio/music/analysis.json
python3 $S/mix.py PROJECT/mix-spec.json --out PROJECT/audio/mix.wav --ffmpeg /explicit/ffmpeg
python3 $S/finish.py --video PROJECT/out/video.mp4 --audio PROJECT/audio/mix.wav --name "Title_60s" --outdir PROJECT/out/final
python3 $S/qa_check.py PROJECT/out/final/Title_60s.mp4 --audio-mode music-only --aspect 16:9 --policy PROJECT/qa-policy.json --ffmpeg /explicit/ffmpeg --ffprobe /explicit/ffprobe
python3 $S/motion_check.py PROJECT/out/draft.mp4 --ffmpeg /explicit/ffmpeg --ffprobe /explicit/ffprobe --profile general --holds PROJECT/intentional-holds.json
python3 $S/motion_check.py PROJECT/out/final/Title_60s.mp4 --ffmpeg /explicit/ffmpeg --profile kinetic --endcard 3 --reference PROJECT/research/reference.mp4
```

`$TOOLS` stands for `--browser /explicit/chrome-headless-shell --dependency-root
/explicit/node_modules --ffmpeg /explicit/ffmpeg --ffprobe /explicit/ffprobe`;
the default colour path needs no zscale. Render outputs (videos,
still folders) and receipts must be new paths; initialization refuses an existing
project. A symlink as the file, its folder or that folder's parent is refused; the
only links accepted are macOS's own `/etc`, `/tmp` and `/var` into `/private`.
Never use secrets or unreviewed scripts.

## Project layout (upstream's)

`new_project.py` creates `research/`, `assets/{img,photos,gen,cutout,logo}/`,
`audio/{vo,music,sfx}/`, `qa/`, `out/` and `reel/` with `engine.js`, `fx.js`,
`index.html`, `scenes.js`, a stub `timeline.js` and `fonts/fonts.css`. `scenes.js`
holds `REEL.config` and one scene marked PLACEHOLDER; delete that scene before
writing the film. `script.json` starts with that one scene and no lines or sounds;
put the film's scenes there and run `timeline.py` on it. `--ratio` or `--channel` sets the canvas (youtube and web 16:9;
shorts, reels and tiktok 9:16; feed 4:5; square 1:1), or give `--width` and
`--height`. `--bg`, `--ink` and `--accent` fill the colour tokens in `index.html`;
without them they are grey. `fonts.css` declares only the `--font` files, with the
family and weight range read from each font. A font whose file name is not plain
ASCII, or has spaces, is copied under a safe name; `project.json` keeps the original
as `source_name`.

The renderer serves the project folder (the reel's parent), so scenes reach
`../assets/...` as upstream does, but only the files listed in `project.json`
`render_files` (an explicit POSIX allowlist, not a recursive serve root). When
you add an image, a split scene file or a library under `reel/lib/`, add its
project-relative path to `render_files` (and to `input_sha256` when you want the
digest pinned). `project.json` width, height, duration and fps must equal
`REEL.config`; the renderer compares them.

ES modules, import maps, wasm, GLB/GLTF with external textures, HDR and KTX2 load
from local files. Every file reached must be in `render_files`, including the ones a
library imports itself. An import map goes inline in `index.html`; any other inline
script is refused. Names may contain spaces, Hangul and `. _ - @ + , ( ) [ ]`.

`project.json` can also declare `cuts`, at most 4096 strictly increasing numeric
seconds inside `(0, duration)`. Keep hard-cut scene boundaries at exactly these
times. The cut-aware `--sub`/`--shutter` sampler slides the shutter window inside
the shot of each output time (and shrinks it for a shorter shot), so samples
cannot blend across declared cuts. An output exactly at a cut belongs to the new
shot. With no cuts, centered shutter sampling is unchanged; success receipts
record the `cuts` count. No half-frame cut shifts are needed.

## Footage

List a local `.mp4`, `.mov`, `.m4v`, `.webm` or `.mkv` in `render_files` and draw it
with `REEL.video` in a scene's `setup`. FFmpeg extracts only the source frames the
render needs, and each output frame shows one of them, picked by source timestamp,
at any source frame rate. `--sub` blurs the page around the footage but does not
blend its frames. A `<video>` element is refused in a render, and an HDR (PQ or HLG)
source needs an SDR conversion first. The receipt's `videos` entry gives the first,
last and distinct source frames used. The browser preview seeks the same file, so it
is close but not the reference.

## Render flags

Serial capture only, piped to FFmpeg. `--sub N --shutter 0.5` averages N sub-frame
captures per output frame (upstream's 180-degree shutter); `--scale s` sets
deviceScaleFactor (s<1 draft at reduced size, s>1 supersampled back to the page size);
`--crf` defaults to 16, `--preset` to medium. `--fps N` renders at a lower rate for a
draft; it cannot exceed the project's fps. Measure motion, cuts and sound cues on a file
at the full rate.

## Refusals

Running CSS/Web Animations are refused. Existing output/receipt refuses; a failure
writes `.failure.json` and keeps the partial folder. The loopback static server serves
only realpath-contained, symlink-free allowlisted files; sibling-prefix, traversal, URL,
undeclared path, external request and range access refuse. Page/font/image errors fail
before final success; cancellation/timeout reaps local children/browser and server.

`project.json` `texts` optionally lists runs to glyph-check before
capture; every captured frame's visible text is checked against the declared
fonts' cmaps.

Mix accepts explicit stereo 16-bit PCM WAV at one declared sample rate; missing,
corrupt or mismatched audio refuses (convert explicitly first).
