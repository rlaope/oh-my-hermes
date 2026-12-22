# MIT; Copyright (c) 2026 Minho Hwang (revfactory).
# Modified for OMH from revfactory/showreel@64521220a2f8e91cb9894400c48c15b7f45205d6
# scripts/mix.py: cue placement, speech envelope and gain automation adapted to stdlib PCM; owns the
# kit's WAV reading/writing and the attack detector that places a sound by its measured onset.
# Full permission/warranty: ../LICENSE.upstream. Required tracks fail closed; no paid audio client.
"""Mix explicit local stereo PCM WAV inputs with speech-aware bed ducking and stems.

Spec keys: duration, sample_rate, mode, music, narration, sfx, cues, duck_db, and cue_list, the file
sound_cues.py writes. Its sounds are placed like sfx rows; a declared event without a sound or a
marked silence is refused, a suggested one is skipped, and a list made from another timeline.json than
the one beside it is refused. Mode "effects" is sfx or cue_list without music or narration. A sound lands with its measured onset on the event ("align": "onset", the default);
"start", "peak" and "end" place it by that point of the file instead.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
from operator import mul
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import wave

from new_project import no_links
from timeline import number, read_spec

TRUE_PEAK_DB = -1.5  # leaves room for the AAC encode in finish.py, which checks -0.9
MODES = ("muted", "effects", "music-only", "narration", "narration+bed/SFX")
ALIGNMENTS = ("onset", "start", "peak", "end")
CUE_SCHEMA = "omh_sound_cues/v1"
SAME_EFFECT_S = .1
HOP_SECONDS = .005
ATTACK_RISE_DB = 6  # over the loudest of the 60 ms before it
ATTACK_RANGE_DB = 35  # quieter than the loudest moment by more than this is not an attack
ATTACK_FLOOR_DB = -60


def audio_settings(spec):
    duration = number(spec["duration"], "duration", 1 / 60, 600)
    rate = spec.get("sample_rate", 48000)
    if rate not in (8000, 16000, 24000, 44100, 48000):
        raise ValueError("sample_rate must be 8000/16000/24000/44100/48000")
    count = round(duration * rate)
    if count > 5_760_000:
        raise ValueError("audio budget exceeds 5760000 stereo sample frames")
    return duration, rate, count


def write_wav(path, samples, rate):
    if not samples or len(samples) % 2 or any(not math.isfinite(v) for v in samples):
        raise ValueError("nonempty finite interleaved stereo PCM required")
    pcm = array.array("h", (round(max(-1, min(1, v)) * 32767) for v in samples))
    if sys.byteorder != "little":
        pcm.byteswap()
    with no_links(path).open("xb") as stream, wave.open(stream, "wb") as output:
        output.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(pcm.tobytes())


def attacks(bands, rate, rises=None):
    """[(seconds, level dB)] where a band jumps above everything in the 60 ms before it.

    ``bands`` are aligned mono sample arrays (a channel, or a filtered copy, which
    shows a tick over a loud bass); ``rises`` sets each band's jump in dB.
    Attacks within 50 ms of each other are one.
    """
    hop = max(1, round(rate * HOP_SECONDS))
    found = []
    for samples, rise in zip(bands, rises or [ATTACK_RISE_DB] * len(bands)):
        power = [sum(map(mul, block, block)) / hop for block in (samples[i:i + hop] for i in range(0, len(samples) - hop + 1, hop))]
        level = [10 * math.log10((a + b) / 2 + 1e-12) for a, b in zip(power, [*power[1:], 0.])]
        gate = max(ATTACK_FLOOR_DB, max(level, default=-120) - ATTACK_RANGE_DB)
        last = -math.inf
        for i, value in enumerate(level):
            before = max(level[max(0, i - 13):max(0, i - 1)], default=-120.)
            if value < gate or value - before < rise or i - last <= 10:
                continue
            last = i
            # The block says "within 5 ms"; the sample that passes the earlier sound says when.
            first = max(0, (i - 1) * hop)
            peak = max(map(abs, samples[first:first + 6 * hop]))
            earlier = max(map(abs, samples[max(0, first - 12 * hop):first]), default=0.)
            bar = max(.1 * peak, min(1.1 * earlier, .9 * peak))
            found.append((next(k for k in range(first, len(samples)) if abs(samples[k]) >= bar) / rate, max(level[i:i + 4])))
    merged = []
    for time, value in sorted(found):
        if merged and time - merged[-1][0] <= .05:
            merged[-1] = (merged[-1][0], max(value, merged[-1][1]))
        else:
            merged.append((time, value))
    return merged


def clip_onset(clip, rate):
    """(seconds, kind) of the moment a stereo sound file is heard to begin.

    ``attack`` is its first jump within 12 dB of the loudest one. A whoosh or a swell
    has none: ``soft`` is then the first moment within 20 dB of its peak level.
    """
    channels = [clip[0::2], clip[1::2]]
    peak = max(map(abs, clip), default=0.)
    if not peak:
        raise ValueError("silent sound file has no onset")
    hits = attacks(channels, rate)
    if hits:
        loudest = max(level for _, level in hits)
        return next(time for time, level in hits if level >= loudest - 12), "attack"
    return next(i for i, value in enumerate(clip) if abs(value) >= .1 * peak) // 2 / rate, "soft"


def anchor(clip, rate, align):
    """Sample frame of the clip that lands on the event."""
    if align not in ALIGNMENTS:
        raise ValueError("align must be " + "/".join(ALIGNMENTS))
    frames = len(clip) // 2
    if align == "onset":
        return round(clip_onset(clip, rate)[0] * rate)
    return 0 if align == "start" else frames if align == "end" else max(range(frames), key=lambda i: abs(clip[2*i]) + abs(clip[2*i+1]))


def place(buffer, clip, start, gain=1):
    """Add the clip with its first sample frame at ``start``, which may lie before the film."""
    for i in range(max(0, -start), min(len(clip) // 2, len(buffer) // 2 - start)):
        for ch in (0, 1):
            buffer[2*(start+i)+ch] += clip[2*i+ch] * gain


def cue_rows(path):
    """Sound rows of a sound_cues.py list as sfx rows; every declared event needs a sound or a marked silence."""
    listed = read_spec(path)
    if listed.get("schema") != CUE_SCHEMA or not isinstance(listed.get("cues"), list):
        raise ValueError(f"cue_list is not a {CUE_SCHEMA} file")
    if listed.get("problems"):
        raise ValueError("HOLD: cue list has problems: " + "; ".join(f"{row['event']}: {row['problem']}" for row in listed["problems"][:12]))
    name = listed.get("timeline")
    timeline = path.parent / name if isinstance(name, str) and name == Path(name).name else None
    if timeline is None or not timeline.is_file() or hashlib.sha256(timeline.read_bytes()).hexdigest() != listed.get("timeline_sha256"):
        raise ValueError(f"HOLD: cue list was not made from the current {name or 'timeline.json'}; rerun sound_cues.py")
    undecided = [f"{row.get('event')} at {row.get('time')}" for row in listed["cues"] if not row.get("file") and not row.get("silence") and row.get("status") != "suggested"]
    if undecided:
        raise ValueError("HOLD: cue list has events with neither a sound nor a marked silence: " + ", ".join(undecided[:12]))
    return [{"event": row["event"], "at": row["time"], "file": row["file"], "align": row.get("align", "onset"), "gain_db": row.get("gain_db", -9)}
            for row in listed["cues"] if row.get("file")]


def read_wav(path, rate):
    try:
        with wave.open(str(no_links(path)), "rb") as source:
            if source.getnchannels() != 2 or source.getsampwidth() != 2 or source.getframerate() != rate or source.getcomptype() != "NONE":
                raise ValueError("HOLD: supply stereo 16-bit PCM WAV at the explicit sample rate; no implicit decoder/resampler")
            if source.getnframes() > 5_760_000:
                raise ValueError("input audio exceeds sample budget")
            count = source.getnframes()
            raw = source.readframes(count)
    except wave.Error as exc:
        raise ValueError(f"invalid WAV: {path}") from exc
    if len(raw) != count * 4:
        raise ValueError("truncated PCM data")
    pcm = array.array("h")
    pcm.frombytes(raw)
    if sys.byteorder != "little":
        pcm.byteswap()
    return array.array("f", (v / 32768 for v in pcm))


def asset(root, name):
    if not isinstance(name, str) or not name or "\\" in name or any(not re.fullmatch(r"[A-Za-z0-9._-]+", p) or p in (".", "..") for p in name.split("/")):
        raise ValueError("unsafe local audio path")
    root = no_links(root).resolve()
    path = no_links(root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError("audio escapes explicit root")
    return path


def parse_loudnorm(text):
    chunks = re.findall(r"\{[^{}]+\}", text)
    for chunk in reversed(chunks):
        try:
            data = json.loads(chunk)
        except (ValueError, RecursionError):
            continue
        if all(k in data for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")):
            result = {k: float(data[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
            if not all(math.isfinite(v) for v in result.values()):
                raise ValueError("HOLD: loudnorm is nonfinite/unmeasured (including silence)")
            return result
    raise ValueError("HOLD: loudnorm measurements missing/unparseable")


def measure_loudness(path, ffmpeg, target=-14):
    result = subprocess.run([str(ffmpeg), "-nostdin", "-v", "info", "-i", str(path), "-af", f"loudnorm=I={target}:TP=-1:LRA=11:print_format=json", "-f", "null", "-"], capture_output=True, text=True, check=True, timeout=120)
    return parse_loudnorm(result.stderr)


def level_effects(source, out, ffmpeg):
    """Put the loudest true peak at the ceiling with one constant gain.

    Integrated loudness describes a continuous programme. A few short hits cannot reach a music
    target without clipping, and quiet ones would be raised by their silence.
    """
    before = measure_loudness(source, ffmpeg)
    gain = TRUE_PEAK_DB - before["input_tp"]
    subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-y", "-i", str(source), "-af", f"volume={gain:.3f}dB:precision=double",
                    "-c:a", "pcm_s16le", "-bitexact", str(out)], capture_output=True, check=True, timeout=120)
    after = measure_loudness(out, ffmpeg)
    if abs(after["input_tp"] - TRUE_PEAK_DB) > .2:
        raise ValueError(f"HOLD: effects measure {after['input_tp']} dBTP after levelling to {TRUE_PEAK_DB}")
    return after, {"levelled_by": "true_peak", "premaster_true_peak_db": before["input_tp"], "gain_db": round(gain, 3), "true_peak_ceiling_db": TRUE_PEAK_DB,
                   "stems": "written before this gain"}


def normalize(source, out, ffmpeg, target, rate):
    """Measure, apply one constant gain, then limit true peaks at 4x rate; correct the gain at most 3 times.

    A constant gain keeps the ducking and automation; loudnorm's own dynamic mode would rewrite them.
    """
    before = measure_loudness(source, ffmpeg, target)
    gain = target - before["input_i"]
    limit = 10**((TRUE_PEAK_DB - .3) / 20)
    after = before
    for attempt in range(4):
        subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-y", "-i", str(source), "-af",
                        f"volume={gain:.3f}dB:precision=double,aresample={rate*4},alimiter=limit={limit:.6f}:attack=5:release=60:level=false:latency=true,aresample={rate}",
                        "-c:a", "pcm_s16le", "-bitexact", str(out)], capture_output=True, check=True, timeout=120)
        after = measure_loudness(out, ffmpeg, target)
        error = target - after["input_i"]
        if abs(error) <= .3:
            break
        if attempt < 3:
            gain += error
    if abs(target - after["input_i"]) > 1 or after["input_tp"] > TRUE_PEAK_DB + .1:
        raise ValueError(f"HOLD: mix measures {after['input_i']} LUFS / {after['input_tp']} dBTP after normalization to {target}; rebalance the tracks")
    return after, {"target_lufs": target, "premaster_lufs": before["input_i"], "gain_db": round(gain, 3), "true_peak_ceiling_db": TRUE_PEAK_DB,
                   "stems": "written before this gain and limiter"}


def mix(spec, root):
    duration, rate, count = audio_settings(spec)
    mode = spec["mode"]
    if mode not in MODES:
        raise ValueError("explicit supported audio mode required")
    empty = lambda: array.array("f", [0.]) * (2*count)
    voice, music, sfx = empty(), empty(), empty()
    if mode == "muted":
        if any(spec.get(k) for k in ("music", "narration", "sfx", "cue_list")):
            raise ValueError("muted mode cannot silently discard requested tracks")
        return empty(), {"narration": voice, "bed": music, "sfx": sfx}, {"mode": mode, "loudness": "not_applicable_muted", "placements": [], "buried_hits": [], "uncovered_music": []}
    required = {"effects": [], "music-only": ["music"], "narration": ["narration"]}.get(mode, ["narration", "music"])
    if mode == "effects" and not (spec.get("sfx") or spec.get("cue_list")):
        raise ValueError("HOLD: effects requires sfx or cue_list")
    for key in required:
        if not isinstance(spec.get(key), dict) or not spec[key].get("file"):
            raise ValueError(f"HOLD: {mode} requires {key}")
    if mode in ("effects", "music-only") and spec.get("narration") or mode == "effects" and spec.get("music") or mode == "narration" and (spec.get("music") or spec.get("sfx") or spec.get("cue_list")):
        raise ValueError("audio mode contradicts requested tracks")
    # Load/validate every required/requested track before creating any output.
    tracks = {key: read_wav(asset(root, spec[key]["file"]), rate) for key in ("music", "narration") if spec.get(key)}
    effects = [(row, asset(root, row["file"])) for row in spec.get("sfx", [])]
    own = len(effects)
    if spec.get("cue_list"):
        listed = asset(root, spec["cue_list"])  # its sound files are relative to the list itself
        effects += [(row, asset(listed.parent, row["file"])) for row in cue_rows(listed)]
    in_list = [(path, row["at"]) for row, path in effects[own:]]
    effects = [(row, path, read_wav(path, rate)) for row, path in effects]
    for key, buffer in (("narration", voice), ("music", music)):
        if key in tracks:
            config = spec[key]
            at = number(config.get("start", 0), "track start", 0, duration)
            gain = 10**(number(config.get("gain_db", 0), "gain_db", -80, 12)/20)
            place(buffer, tracks[key], round(at * rate), gain)
    uncovered = []
    if "music" in tracks:
        # A bed shorter than the film leaves silence that the loudness gain cannot reveal.
        begin = spec["music"].get("start", 0)
        finish = min(duration, begin + len(tracks["music"]) / 2 / rate)
        uncovered = [{"start": round(a, 3), "end": round(b, 3)} for a, b in ((0, begin), (finish, duration)) if b - a > .25]
    automation = spec.get("music", {}).get("automation", [])
    points = [(number(t, "automation time", 0, duration), number(db, "automation dB", -80, 12)) for t, db in automation]
    if any(b[0] <= a[0] for a, b in zip(points, points[1:])):
        raise ValueError("automation times must strictly increase")
    def gain_at(t):
        if not points:
            return 1
        if t <= points[0][0]:
            return 10**(points[0][1]/20)
        for a, b in zip(points, points[1:]):
            if t <= b[0]:
                return 10**((a[1]+(b[1]-a[1])*(t-a[0])/(b[0]-a[0]))/20)
        return 10**(points[-1][1]/20)
    placed, placements = [], []
    for index, (event, path, clip) in enumerate(effects):
        at = event.get("at")
        if isinstance(at, str):
            if at not in spec.get("cues", {}):
                raise ValueError("unknown sound cue")
            at = spec["cues"][at]
        at, gain = number(at, "SFX at", 0, duration), 10**(number(event.get("gain_db", -9), "SFX dB", -80, 12)/20)
        # The list already carries the timeline's sfx, moved by up to a few frames onto the picture.
        if index < own and any(path == other and abs(at - time) <= SAME_EFFECT_S for other, time in in_list):
            raise ValueError(f"{event['file']} at {at} is in both sfx and cue_list; remove it from sfx")
        align = event.get("align", "onset")
        try:
            offset, heard = anchor(clip, rate, align), round(clip_onset(clip, rate)[0] * rate)
        except ValueError as exc:
            raise ValueError(f"{event['file']}: {exc}") from exc
        start = round(at * rate) - offset
        place(sfx, clip, start, gain)
        placed.append((at, event["file"], clip, gain, start, start + heard))
        placements.append({"event": event.get("event"), "at": at, "file": event["file"], "align": align, "anchor_in_file_s": round(offset / rate, 4), "file_start_s": round(start / rate, 4)})
    hop = max(1, rate // 100)
    active = [max(abs(v) for v in voice[i:i+2*hop]) > 10**(-42/20) for i in range(0, len(voice), 2*hop)]
    envelope = 0.
    bed = empty()
    active_samples = 0
    duck_db = number(spec.get("duck_db", -12), "duck_db", -40, 0)
    for frame in range(count):
        # Closed input mask with deterministic lookahead; smoothing is computed anew per whole mix, not seeking state.
        target = float(any(active[frame//hop:min(len(active), frame//hop+6)]))
        envelope += (target-envelope) * (1-math.exp(-1/(rate*(.015 if target > envelope else .08))))
        duck = 1-envelope*(1-10**(duck_db/20))
        auto = gain_at(frame/rate)
        active_samples += int(active[frame//hop])
        for ch in (0, 1):
            index = 2*frame+ch
            bed[index] = music[index]*duck*auto
    buried = []
    window = max(1, round(rate * .1))
    def rms_db(buffer, first, last):
        values = buffer[2*first:2*last]
        power = sum(v*v for v in values) / len(values) if values else 0
        return 20*math.log10(math.sqrt(power)) if power > 0 else -math.inf
    for at, name, clip, gain, start, begin in placed:
        # The window opens where the sound is heard to begin, not at silence in front of it.
        first, last = max(0, begin), min(count, start + len(clip) // 2, begin + window)
        if last <= first:
            continue
        hit = array.array("f", (v * gain for v in clip[2*(first-start):2*(last-start)]))
        sfx_db, bed_db = rms_db(hit, 0, last-first), rms_db(bed, first, last)
        if sfx_db < bed_db:
            buried.append({"at": at, "file": name, "sfx_db": round(sfx_db, 2), "bed_db": round(bed_db, 2)})
    ceiling = 10**(-1/20)
    output = array.array("f", (v+b+s for v, b, s in zip(voice, bed, sfx)))
    peak = max(abs(v) for v in output)
    if peak > ceiling:  # Lower the whole sum; clipping single samples would distort the hits.
        output = array.array("f", (v * ceiling / peak for v in output))
        peak = ceiling
    return output, {"narration": voice, "bed": bed, "sfx": sfx}, {"mode": mode, "speech_active_samples": active_samples, "sample_peak_dbfs": 20*math.log10(peak) if peak else None, "loudness": "not_measured", "listening": "not_observed", "placements": placements, "buried_hits": buried, "uncovered_music": uncovered}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="needed unless the mode is muted or --no-normalize is given")
    parser.add_argument("--no-normalize", action="store_true", help="write the unmeasured sum; finish.py will then likely fail its loudness check")
    parser.add_argument("--target-lufs", type=float, help="default -14; effects mode is levelled by true peak instead")
    args = parser.parse_args()
    spec = read_spec(args.spec)
    if spec.get("mode") == "effects" and args.target_lufs is not None:
        raise ValueError("effects mode is levelled by true peak; drop --target-lufs")
    output, stems, report = mix(spec, args.spec.parent)
    targets = [args.out, args.out.with_suffix(".receipt.json"), *(args.out.with_name(args.out.stem+"_"+key+".wav") for key in stems)]
    for path in targets:
        no_links(path)
        if path.exists():
            raise FileExistsError("existing mix/stem/receipt preserved")
    rate = spec.get("sample_rate", 48000)
    if spec["mode"] == "muted" or args.no_normalize:
        write_wav(args.out, output, rate)
    else:
        target = number(-14 if args.target_lufs is None else args.target_lufs, "target LUFS", -30, -5)
        # Measure and correct in scratch space: a refused mix leaves no output behind.
        with tempfile.TemporaryDirectory() as scratch:
            source, mastered = Path(scratch) / "sum.wav", Path(scratch) / "mastered.wav"
            write_wav(source, output, rate)
            if spec["mode"] == "effects":
                report["loudness"], report["normalization"] = level_effects(source, mastered, args.ffmpeg)
            else:
                report["loudness"], report["normalization"] = normalize(source, mastered, args.ffmpeg, target, rate)
            master = read_wav(mastered.resolve(), rate)
        # Same sample count as the timeline, whatever the resampler rounded.
        master = array.array("f", master[:len(output)]) + array.array("f", [0.]) * max(0, len(output) - len(master))
        write_wav(args.out, master, rate)
        report["sample_peak_dbfs"] = 20*math.log10(max(abs(v) for v in master))
    for key, stem in stems.items():
        write_wav(args.out.with_name(args.out.stem+"_"+key+".wav"), stem, rate)
    report.update(artifact_sha256=hashlib.sha256(args.out.read_bytes()).hexdigest(), limitations=["Loudness and true peak are FFmpeg loudnorm measurements, not a listening check", "Post-AAC must be measured separately", "No listening/artistic approval"])
    args.out.with_suffix(".receipt.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(report))
    raised = report.get("normalization", {}).get("gain_db", 0)
    if spec["mode"] == "effects" and raised > 30:
        print(f"mix.py: the effects were raised by {raised:g} dB, with any noise in them; use louder files or a higher gain_db", file=sys.stderr)
    for gap in report["uncovered_music"]:
        print(f"mix.py: the music file does not cover {gap['start']}-{gap['end']} s of the film", file=sys.stderr)


if __name__ == "__main__":
    main()
