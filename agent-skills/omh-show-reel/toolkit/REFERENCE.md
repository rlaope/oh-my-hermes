# Show-reel toolkit reference

Setup, project layout, commands, footage, render flags and the first refusals are in `README.md`.

## Source and licence

The engine (`assets/engine/`) and the scripts are modified MIT derivatives of
revfactory/showreel at `64521220a2f8e91cb9894400c48c15b7f45205d6`; each file names
its changes. Copyright (c) 2026 Minho Hwang (revfactory). Full license:
`LICENSE.upstream`; per-file source hashes, classification and modification
notices: `upstream-manifest.json`. The craft references (`references/craft-*.md`)
are complete English translations of upstream's references. Font, brand,
recording and other asset rights are separate from the code license.

## Opt-in provider scripts

`eleven.py` (ElevenLabs TTS, STT, SFX, music, voice lookup) and `narrate.py`
(script.json narration lines with character alignment into `audio/vo/`) reach a
provider. They are package data like everything here: OMH core never imports or
runs them, and nothing runs them on install, update or routing. They run only
when you invoke them, with your own credentials:

- `eleven.py` and `narrate.py` read the key only from `ELEVENLABS_API_KEY` in the
  environment (no `.env`, home or config lookup) and pass it to `curl` on stdin,
  never in argv, files or logs. Without it they print why and exit 2 having sent
  nothing. Credits are spent on your account; `narrate.py --only` regenerates
  single lines.
- Voice and language come from the brief's voice_policy and content locale; the
  scripts never choose them. Without a key, use a supplied or licensed track and
  on-screen text instead of narration.

## Capture contract

`window.__seek(seconds, frameSeconds)` draws the state for that time and may return a
promise; the renderer waits for it, up to `--seek-timeout` seconds (default 30), and
names the frame when it fails. `frameSeconds` is the output frame's own time, which
differs from `seconds` only under `--sub`. `__ready` is true after setup, fonts and
images; the renderer then decodes every image and CSS background before frame 0.
`__error` fails the adapter; `__meta` binds width/height/duration/fps. The page loads
with `?render=1`, so upstream's preview player stays hidden. The host awaits
seek/font/image readiness and compositor screenshot completion. Shuffled seeks must
match decoded pixels in the pinned tool/font environment; no cross-platform MP4 byte
equality claim.

Chrome runs with `--disable-gpu-vsync --disable-frame-rate-limit
--disable-checker-imaging`, so each capture waits on the
seek and the screenshot, not on the next vsync tick. Repeated renders with the
same settings stay byte-identical; a frame where two scenes overlap can differ
by a few code values from a render made before these flags. No workers, chunking,
stale resume or exists-only caching. The default colour path applies
the BT.709 matrix and limited range and leaves the transfer alone, so the page's
`#101010` decodes as `#101010` (within 1 code on test patches, saturated colours
included). The file is tagged BT.709. A colour-managed player that applies its own
BT.709 curve, such as QuickTime, shows darks a little lighter than the page; no
single file matches both kinds of player. `--color zscale` converts the sRGB
transfer for a BT.709 grading pipeline and lifts `#101010` to about `#1c1c1c` in
browsers and most players. Full decode, frame count, dimensions and colour tags are
checked before the success receipt.

Bounds: 1/60..600 seconds; 1..60 fps; integral duration*fps <=36000; even 16..4096
dimensions; <=20 billion page pixels and <=100 billion captured pixels (scale and sub
included); <=4096 `render_files`, 32 MiB per file and 1024 MiB in total, videos excluded
(videos: 4096 MiB in total); <=20 billion extracted source pixels for footage; <=512 MiB
per encoded output or still folder; symlink-free regular JSON specs <=1 MiB; wall
timeout 1..21600 s (default 1800), seek timeout 0.1..600 s (default 30). Audio
<=5,760,000 stereo sample frames; rates 8/16/24/44.1/48kHz. These are resource policy
bounds, not film defaults. No partial file or parse failure becomes a measured
zero/success.

## Locales

Content language follows `references/brief-and-locales.md`. Use explicit
language, direction and font families per run; literal tokens (URLs, commands,
IDs) stay isolated LTR runs. Arabic stays an intact shaped run; never reverse
strings. Coverage, loaded fonts and representative renders do **not**
certify shaping, cultural copy, legibility or native-language correctness.

## Audio

Music comes from the user's own file, then a licensed library track, then a paid
music API after the spend gate; no music is better than a synthetic placeholder.
`music_tools.py analyze` reads tempo, downbeats and hits from
any chosen track (`analysis.json`); `timeline.py script.json --music-analysis`
turns them into `barN`/`music.hitN`/`music.dropN` cues and writes `timeline.json`
plus `reel/timeline.js`. `analyze FILE --bpm HINT --start SECONDS --window SECONDS`
fits a bounded passage with a tempo/phase search within ±8% of the hint, without
slow-tempo folding. Without a hint it retains existing tempo behavior and adds
`alternatives` (half/double candidates within 60–200 BPM). Inspect `grid_strength`
(0..1), any `warning: "tempo hint disagrees with the track"`, and `drops` (up to
three time-ordered `{t, rise, bar}` rows; rise compares two bars after a downbeat
to one bar before it). Timeline drop cues shift by the music start offset just
like bar cues; `--start`/`--window` limit fitting, not source trimming.

Narration lines in `script.json` need per-line clips and
character alignment in `audio/vo/` first; without them timeline.py reports the
missing lines and exits 1. The opt-in `narrate.py` produces them with your own
key. An approved local recording can be supplied by hand in the same shapes:

- `audio/vo/<id>.mp3`: the line's clip (timeline.py decodes it with FFmpeg for
  the loudness envelope; mix it from a WAV conversion of the same clip).
- `audio/vo/<id>.align.json`: `{"characters": [...], "character_start_times_seconds": [...],
  "character_end_times_seconds": [...]}`, one entry per character of the line's
  `tts` text (spaces included), times in seconds from the clip start. Word timing
  and narration cues come from these arrays.
- `audio/vo/report.json`: `{"<id>": {"speech_start": 0.12, "speech_end": 2.84}, ...}`,
  the first and last spoken instants inside each clip.

Without character alignment, place lines and cues with a cue list you write
yourself, such as `examples/timing.json` (explicit seconds/frames), which needs no
narration files. The scaffold's own file is `script.json`.

Mix modes are `muted`, `effects`, `music-only`, `narration`, `narration+bed/SFX`;
`qa_check.py --audio-mode` takes the same names. `effects` is `sfx` or `cue_list`
without music or narration; `music-only` needs `music` and may add effects. Required tracks
never disappear silently. Music gain automation is `[[seconds,dB],...]`; events use `at`
numeric or exact cue ID and `align:onset|start|peak|end`. `onset`, the default, puts the
measured beginning of the sound on the event, not the silence in front of it in the
file. `cue_list` names the `sound_cues.json` that `sound_cues.py` writes; its sounds are
placed the same way, and the mix is refused while an event declared in `timeline.json`
has neither a sound nor a marked silence. The list records the sha256 of the
`timeline.json` it was made from. After that file changes, the mix is refused until you
rerun `sound_cues.py`. The list already carries the timeline's placed sfx, so the same
file within 0.1 s in both `sfx` and `cue_list` is refused. `placements` in the report gives each sound's
event, onset in its file and start in the film. Speech energy ducks the bed and restores
it outside speech; stems survive, written before the master gain. The sum is then
measured, moved to `--target-lufs` (default -14) with one constant gain and limited to
-1.5 dBTP; a mix that still misses refuses and writes nothing. `effects` mode instead
puts the true peak at -1.5 dBTP with one constant gain and refuses `--target-lufs`.
`finish.py` learns this from the `mix.py` receipt beside `--audio`, when its sha256
matches that file: it then checks the peak only, and lowers a master that AAC pushed over the limit (`delivery` in that receipt records the gain). Without the receipt it expects -14 LUFS.
Levelling needs `--ffmpeg`
(default from PATH); `--no-normalize` writes the unmeasured sum. `sound_cues.py
timeline.json --video DRAFT` lists the declared events (scene starts, named cues, placed
sfx) with the sound or marked silence that answers each. A cut measured within two
frames of a declared event moves it to the real cut. Other measured cuts and surges of
movement are listed as `suggested` and need no answer. Answers live in `sounds.json`:
`{"scene.proof": {"file": "audio/sfx/hit.wav"}, "scene.close": {"silence": "the voice
carries this cut"}}`. Names that share a moment need one answer. If two of them are
answered, or a scene is answered where the script placed an sfx, both sounds are listed.
Answer the placed one by its own name (`sfx.hit`) to replace it. A stated silence that
shares its moment with a sound is a `PROBLEM` naming that sound, and the mix is refused:
answer the sound with a silence too, or drop the silence.

Measure the **final AAC** with QA and the chosen `--policy` JSON (`lufs`, `true_peak`,
`duration`, `fps`, `frames`, `max_bytes`, `width`, `height`, `aspect`). QA also reports
black stretches, one- or two-frame full black/white flashes, sound that ends more than
0.25 s from the picture, and in modes with music, over 1 s of digital silence at either
end (3 s when the sound fades), each with times; `measurements.silences` lists every
quiet stretch in every mode. The `narration` and `effects` modes skip the check at the ends. Black means code 7 or darker with no mark over 0.005% of the frame (10x10
px at 1080p); dark scenes pass. A second pass on smoothed frames also finds a black hole
under film grain and a fill up to code 9 (`#090909`); grain at FFmpeg `noise` strength
45 still hides one. `--aspect W:H` or a channel name (the names `new_project.py
--channel` takes) returns REVISE when the shape a player shows, after sample aspect
ratio and rotation, is off by more than 1%. The policy declares intended ones:
`black_beats`, `flash_beats` and `silent_beats` take
`[{"start":3,"end":3.7,"reason":"breath before the drop"}]`, and `max_edge_black_s`
(default 1) and `max_av_difference_s` (default 0.25) set the fade and length allowances.
A wholly black film never passes. A parse or decode failure is HOLD/nonzero.

## Independent acceptance

Use `references/kinetic-type.md` only when the selected concept is kinetic
typography for a hype launch or teaser, never for an explainer or evidence film.
For reference-led work, measure the approved reference first with the same motion
method, keep its hash and active range, then pass `--reference REF.mp4` when
checking the candidate. Reference metrics never alter the candidate verdict.

`motion_check.py VIDEO --ffmpeg PATH [--ffprobe PATH] --profile general|kinetic`
measures native fps (capped at 60), area-scaled 320x180 gray frames. `change_area` is
the fraction of pixels whose luma moved >24 since the prior frame. A still stretch is
judged on blurred frames 0.25 s and 0.15 s apart: under 0.45% of pixels moved >3; slow
movement that shows over 1 s is not still (a 700 px panel at 4 px/s in 1080p; 2 px/s
reads as frozen). Each run is labelled `frozen` or `small_motion_only` (a cursor). A cut
is an area above 0.45 with an absolute mean-luma jump >18, or above 0.6, unless it is
one of six or more such frames in a row (a whip pan); or an area above 0.25 that is over
three times its neighbours within 0.15 s; or the same stand-out above 0.5 at the light
3-code threshold, which shows cuts between dark shots. `cut_times_s` lists them.
Dissolves, wipes and fades are not cuts. Receipts include still share/runs, longest
unannotated still, cuts per 10 s, mean change area, high-motion share (area >0.12), and
flash-pair count. These heuristics are not optical flow or a median-flow gate.

- `--profile general` (default): REVISE for an unannotated still run >1.0 s.
- `--profile kinetic`: REVISE for `still_share > 0.40` or an unannotated still
  run >0.6 s. Do not use it as a universal explainer pacing rule.
- `--endcard SECONDS` excludes the final seconds from **every** metric; the
  example `--endcard 3` is not a required end-card length.
- `--holds FILE` accepts authored intervals such as
  `[{"start":0,"end":1,"reason":"reading hold reviewed in storyboard"}]`.
  A nonempty reason is required. Only the covered part of a still run is exempt;
  holds do not exempt aggregate still share or flash review.
- Flashes are opposing mean-luma jumps >40 counted as pairs (up/down or down/up),
  not individual changes. `max_flashes_per_s` is the largest pair count in a
  one-second window. A ground flip without a return is not a flash. Both profiles
  REVISE with `flash_review_required`, with the start times in `at`, when that count is >3. Brightness heuristics
  never certify photosensitivity or accessibility safety.

Motion JSON binds `artifact_sha256` to `profile`, `metrics`, `policy`, `issues`,
`limitations` and `artistic: "not_observed"`. `--reference` adds a reference path,
hash and metrics. A freeze needs review, not a post-hoc intentional-hold label.
Strict issues exit nonzero.

Technical QA binds SHA256 and full decode to measured checks. Put delivery
constraints in the JSON passed to `qa_check.py --policy`, including
`max_h264_level` and `hardware_decode` when required; these are policy keys, not
standalone CLI flags. For example:

```json
{"max_h264_level": 42, "hardware_decode": true}
```

`max_h264_level` checks ffprobe stream `level` (42 for Level 4.2, 52 for Level
5.2; choose for the intended 1080p/4K delivery). A non-H.264 stream fails this
policy; measurements add `h264_level`. With `hardware_decode: true`, macOS fully
decodes using FFmpeg `-hwaccel videotoolbox` and any error line is REVISE. On
other OS the check is HOLD, "not observable on this host", so overall cannot be
PASS. Software decode and level compliance alone do not certify target playback.

The mix report adds `buried_hits: [{"at": 1, "file": "hit.wav", "sfx_db": -18,
"bed_db": -12}]` when a placed SFX's first 100 ms RMS is below the music bed in
the same interval, after bed automation and ducking. No SFX or muted mode yields
`[]`. This is a diagnostic, never automatic gain adjustment: review cue and level
choices, edit the authored mix, and remeasure final AAC. It is not listening.

A technical PASS never fills artistic, STT or native-language approval, and is not
full-speed watching or hearing: those are pending owner-watch items that do not
block PASS. Open every contact sheet you make and look at it.
Critique every segment (keep/fix/rebuild), rebuild the weakest with before/after
evidence and both cut boundaries, and review the final encoded result. Reject
repeated headline/card/rail grammar even when all technical checks pass. Delivery,
receipt and public publication remain separate observations.
