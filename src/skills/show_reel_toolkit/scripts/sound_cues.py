# MIT; Copyright (c) 2026 Minho Hwang (revfactory).
# scripts/sound_cues.py: original OMH helper that turns timeline and picture events into mix.py's cue list.
# Full permission/warranty: ../LICENSE.upstream. Standalone, never imported by OMH core.
"""List the events you declared with what answers each, a sound file or a silence you marked, and suggest others.

Usage
  sound_cues.py timeline.json [--video out/draft.mp4] [--sounds sounds.json] [--check]

Declared events come from timeline.json: scene starts, cues you named, placed sfx. Each needs an answer.
With --video, measured cuts and surges of movement within two frames of a declared event join it, and a
cut moves it to the frame where the cut really is. The other measured points are listed as "suggested":
they never need an answer, and most films are better with few of them scored. sounds.json answers events
by name, and naming a suggested one adopts it:

  {"scene.proof": {"file": "audio/sfx/hit.wav", "gain_db": -6}, "scene.close": {"silence": "the voice carries this cut"}}

"file" may add "align": onset (default), start, peak or end. Names that share a moment need one answer;
answer two of them, or a scene where the script placed an sfx, and both sounds are listed. Answer the
placed one by its own name, "sfx.hit", to replace it. A silence does not remove a sound that shares its
moment: that is a problem until the sound is answered with a silence too. The list is written to sound_cues.json beside
timeline.json (rewritten on every run: change sounds.json, not the list) and mix.py reads it through its
"cue_list" key, which refuses a list made before timeline.json last changed. Each file's onset is measured, and that moment lands on the event. --check exits 1 while a
declared event has neither a sound nor a marked silence, a silence shares its moment with a sound, a file is missing or unusable, or an answer matches
no event.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from film_measure import measure
from mix import ALIGNMENTS, CUE_SCHEMA, asset, clip_onset, read_wav
from timeline import authored_cues, generated, number, read_spec

MEASURED = ("cut", "motion")


def timeline_events(timeline, fps):
    """Scene starts and named cues; names that share a frame are one event."""
    rows = [(f"scene.{scene['id']}", scene["start"], "scene") for scene in timeline.get("scenes") or []]
    rows += [(name, time, "cue") for name, time in authored_cues(timeline)]
    events = []
    for name, time, kind in sorted(rows, key=lambda row: row[1]):
        if events and time - events[-1]["time"] < .5 / fps:
            events[-1]["also"].append(name)
        else:
            events.append({"time": time, "event": name, "kind": kind, "also": []})
    return events


def join_measured(events, times, kind, reach):
    """Move the planned event a measured time belongs to, or add the time as its own event."""
    for time in times:
        name = f"{kind}@{time:.2f}"
        near = min((e for e in events if abs(e["time"] - time) <= reach), key=lambda e: abs(e["time"] - time), default=None)
        if near is None:
            events.append({"time": time, "event": name, "kind": kind, "also": []})
            continue
        near["also"].append(name)
        if kind == "cut" and near["kind"] != "cut" and near["time"] != time:
            near.update(planned=near["time"], time=time)


def join_sfx(events, rows, reach):
    """A placed sfx answers the event it sits on; elsewhere, or on an answered event, it is its own."""
    names = {}
    for row in rows:
        names[row["name"]] = count = names.get(row["name"], 0) + 1
        name = f"sfx.{row['name']}" + (f"#{count}" if count > 1 else "")
        near = min((e for e in events if "file" not in e and abs(e["time"] - row["t"]) <= reach), key=lambda e: abs(e["time"] - row["t"]), default=None)
        if near is None:
            near = {"time": row["t"], "event": name, "kind": "sfx", "also": []}
            events.append(near)
        else:
            near["also"].append(name)
        near.update(by=name, file=row["file"], gain_db=row.get("gain_db", -9), align=row.get("align", "onset"))


def own_row(events, row, name):
    """Give one of the names a moment carries its own row, so a second answer does not replace the first."""
    kept, new = row["by"], {**{key: row[key] for key in ("time", "planned", "kind") if key in row}, "event": name, "also": []}
    row["also"] = [n for n in (row["event"], *row["also"]) if n not in (kept, name)]
    row["event"] = kept
    if kept.startswith("sfx."):
        row["kind"] = "sfx"
    events.append(new)
    return new


def answer(events, sounds):
    """Apply sounds.json; returns the names that match no event."""
    unused = []
    for name, choice in sounds.items():
        if not isinstance(choice, dict) or ("file" in choice) == ("silence" in choice) or set(choice) - {"file", "silence", "align", "gain_db"}:
            raise ValueError(f"sounds: {name} needs either file (with align, gain_db) or silence")
        found = next((e for e in events if name == e["event"] or name in e["also"]), None)
        kind, _, time = name.partition("@")
        if found is None and kind in MEASURED and time.replace(".", "", 1).isdigit():
            # A new render can move a measured time by a frame or two.
            rows = [(abs(float(n.partition("@")[2]) - float(time)), i, n, e) for i, e in enumerate(events) for n in (e["event"], *e["also"]) if n.startswith(kind + "@")]
            distance, _, near, row = min(rows, default=(1., 0, None, None))
            if distance <= .1:
                name, found = near, row
        if found is None:
            unused.append(name)
            continue
        if found.get("by", name) != name:
            found = own_row(events, found, name)
        for key in ("file", "gain_db", "align"):
            found.pop(key, None)
        found["by"] = name
        if "silence" in choice:
            if not isinstance(choice["silence"], str) or not choice["silence"].strip():
                raise ValueError(f"sounds: {name} needs a reason for its silence")
            found["silence"] = choice["silence"]
        else:
            found.update(file=choice["file"], gain_db=number(choice.get("gain_db", -9), f"{name} gain_db", -80, 12), align=choice.get("align", "onset"))
            if found["align"] not in ALIGNMENTS:
                raise ValueError(f"sounds: {name} align must be " + "/".join(ALIGNMENTS))
    return unused


def listen(project, row, rate, ffmpeg):
    """Measure the file's onset; returns what stops mix.py from using it, if anything."""
    path = asset(project, row["file"])
    if not path.is_file():
        return "missing file"
    raw = subprocess.run([str(ffmpeg), "-v", "error", "-nostdin", "-i", str(path), "-t", "120", "-map", "0:a:0", "-ac", "2", "-ar", str(rate), "-f", "f32le", "-"],
                         capture_output=True, timeout=120)
    if raw.returncode:
        return "not readable as audio"
    clip = array.array("f")
    clip.frombytes(raw.stdout[:len(raw.stdout) // 8 * 8])
    if sys.byteorder != "little":
        clip.byteswap()
    try:
        onset, kind = clip_onset(clip, rate)
    except ValueError as exc:
        return str(exc)
    row.update(onset_in_file_s=round(onset, 4), onset_kind=kind)
    try:
        read_wav(path, rate)
    except (ValueError, EOFError):
        return f"not the WAV mix.py reads; convert it: ffmpeg -i {row['file']} -ac 2 -ar {rate} -c:a pcm_s16le {Path(row['file']).with_suffix('')}_mix.wav"
    return None


def build(timeline_path, *, video=None, sounds=None, rate=48000, ffmpeg="ffmpeg", ffprobe="ffprobe"):
    timeline = read_spec(timeline_path)
    timeline_path = Path(timeline_path).absolute()
    project = timeline_path.parent
    fps, duration = number(timeline["fps"], "fps", 1, 60), number(timeline["duration"], "duration", 1 / 60, 600)
    events = timeline_events(timeline, fps)
    # Two frames, and never less than the 70 ms within which a sound and a picture read as one.
    reach = max(2 / fps, .07)
    if video:
        film = measure(video, ffmpeg=ffmpeg, ffprobe=ffprobe)
        if abs(film["duration"] - duration) > .25:
            raise ValueError(f"the film lasts {film['duration']:g} s and the timeline {duration:g} s; render this timeline first")
        join_measured(events, film["cuts"]["times"], "cut", reach)
        join_measured(events, film["motion"]["peaks"], "motion", reach)
    join_sfx(events, timeline.get("sfx") or [], reach)
    unused = answer(events, sounds or {})
    problems = []
    # Muting one placed sfx says nothing about the others; a silence on the moment itself does.
    silent = [row for row in events if row.get("silence") and not row["by"].startswith("sfx.")]
    for row in events:
        row.pop("by", None)
        row["time"] = round(number(row["time"], f"{row['event']} time", 0, duration), 4)
        if not row["also"]:
            del row["also"]
        if row.get("file"):
            problem = listen(project, row, rate, ffmpeg)
            if problem:
                problems.append({"event": row["event"], "file": row["file"], "problem": problem})
            beside = next((e for e in silent if abs(e["time"] - row["time"]) < .5 / fps or row["kind"] == "sfx" and abs(e["time"] - row["time"]) <= reach), None)
            if beside:
                problems.append({"event": row["event"], "file": row["file"], "problem": f"{beside['event']} is marked silent at this moment; answer {row['event']} with a silence too, or drop the one on {beside['event']}"})
        row["status"] = "sound" if row.get("file") else "silence" if row.get("silence") else "suggested" if row["kind"] in MEASURED else "unresolved"
    return {"schema": CUE_SCHEMA, "timeline": timeline_path.name, "timeline_sha256": hashlib.sha256(timeline_path.read_bytes()).hexdigest(), "duration": duration, "sample_rate": rate, "picture_measured": bool(video),
            "cues": sorted(events, key=lambda row: (row["time"], row["event"])), "unresolved": sum(row["status"] == "unresolved" for row in events),
            "problems": problems, "unused_answers": unused}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("timeline", type=Path)
    parser.add_argument("--video", type=Path, help="rendered draft or final; adds measured cuts and movement")
    parser.add_argument("--sounds", type=Path, help="answers by event name")
    parser.add_argument("--sample-rate", type=int, default=48000, help="the mix's sample rate")
    parser.add_argument("--check", action="store_true", help="exit 1 unless every declared event is answered by a usable file or a marked silence")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    args = parser.parse_args()
    out = generated(args.timeline.absolute().parent / "sound_cues.json")
    try:
        result = build(args.timeline, video=args.video, sounds=read_spec(args.sounds) if args.sounds else None, rate=args.sample_rate, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"HOLD: no cue list: {exc}")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for row in result["cues"]:
        moved = f" (planned {row['planned']:.3f})" if "planned" in row else ""
        said = f"{row['file']} onset {row.get('onset_in_file_s', '?')}s {row.get('onset_kind', '')}" if row["status"] == "sound" else f"silence: {row['silence']}" if row["status"] == "silence" else "suggested" if row["status"] == "suggested" else "UNRESOLVED"
        print(f"{row['time']:8.3f}  {row['kind']:6s} {row['event']:24s} {said}{moved}")
    for problem in result["problems"]:
        print(f"PROBLEM {problem['event']}: {problem['file']}: {problem['problem']}")
    for name in result["unused_answers"]:
        print(f"PROBLEM {name}: no such event")
    suggested = sum(row["status"] == "suggested" for row in result["cues"])
    print(f"{len(result['cues']) - suggested} events, {result['unresolved']} unresolved, {suggested} suggested{'' if args.video else ' (picture not measured: no --video)'} -> {out}")
    if args.check and (result["unresolved"] or result["problems"] or result["unused_answers"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
