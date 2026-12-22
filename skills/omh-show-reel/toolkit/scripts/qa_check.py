# MIT; Copyright (c) 2026 Minho Hwang (revfactory).
# Modified for OMH from revfactory/showreel@64521220a2f8e91cb9894400c48c15b7f45205d6
# scripts/qa_check.py: local audio-mode-aware decode/measurements, no STT/client/hearing assumption.
# Full permission/warranty: ../LICENSE.upstream. Standalone, never imported by OMH core.
"""Strict local technical report; PASS means only the listed measured technical checks."""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from mix import MODES, measure_loudness
from new_project import no_links
from timeline import number, read_spec

MAX_EDGE_BLACK_S = 1.0  # a fade from/to black at either end of the film
MAX_INNER_BLACK_S = .25  # longer black inside the film must be declared
MAX_AV_DIFFERENCE_S = .25
MAX_EDGE_SILENCE_S = 1.0  # longer silence before or after the sound must be declared
MAX_DECAYED_SILENCE_S = 3.0  # the same after a tail that rang or faded out, or before a fade in
QUIET_DB = -50  # listed in the report
SILENCE_DB = -90  # digital silence: a fade or a ringing hit is still sound well below QUIET_DB
# A dark scene is not a black screen. Black is 8-bit code 7 or darker, and a mark covering at
# least 0.005% of the frame (about 10x10 px at 1080p) makes the frame a picture.
BLACK_LEVEL = .03
BLACK_SHARE = .99995
FLASH_FRAMES = 2


def run_tool(command):
    result = subprocess.run([str(v) for v in command], capture_output=True, check=True, timeout=120)
    if len(result.stdout) + len(result.stderr) > 2_097_152:
        raise ValueError("tool diagnostic output limit exceeded")
    return result.stdout.decode("utf-8", errors="strict")


def decode_errors(command):
    """Run a decode and return its error text; a nonzero exit always yields text."""
    result = subprocess.run([str(v) for v in command], capture_output=True, check=False, timeout=300)
    text = result.stderr.decode("utf-8", errors="replace")[:65536].strip()
    return text or (f"decoder exited {result.returncode}" if result.returncode else "")


def stretches(path, ffmpeg, end, *, white=False, share=BLACK_SHARE, level=None):
    """[start, end] runs whose frames are at least ``share`` near-black (or near-white) pixels."""
    invert = "lutyuv=y=negval," if white else ""
    level = level or (.10 if white else BLACK_LEVEL)
    text = run_tool([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-map", "0:v:0", "-an", "-vf",
                     f"{invert}blackdetect=d=0:pic_th={share}:pix_th={level},metadata=print:file=-", "-f", "null", "-"])
    runs = []
    for key, value in re.findall(r"^lavfi\.black_(start|end)=(\S+)", text, re.M):
        if key == "start":
            runs.append([float(value), end])
        elif runs:
            runs[-1][1] = float(value)
    return runs


def declared(policy, key):
    """Authored {start, end, reason} allowances; an empty reason is not a declaration."""
    rows = policy.pop(key, [])
    if not isinstance(rows, list) or len(rows) > 4096:
        raise ValueError(f"{key} must be a list of start/end/reason rows")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("reason"), str) or not row["reason"].strip():
            raise ValueError(f"{key} rows need start, end and an authored reason")
        if number(row.get("end"), f"{key} end", 0, 600) <= number(row.get("start"), f"{key} start", 0, 600):
            raise ValueError(f"{key} rows need ordered bounds")
    return rows


def picture_faults(path, ffmpeg, *, duration, fps, black_beats, flash_beats, edge_black):
    """Undeclared black stretches and one- or two-frame full black/white flashes, with times."""
    slack = 1.5 / fps
    allowed = lambda run, rows: any(row["start"] - slack <= run[0] and run[1] <= row["end"] + slack for row in rows)
    short = lambda run: run[1] - run[0] <= (FLASH_FRAMES + .5) / fps
    black = stretches(path, ffmpeg, duration)
    faults = []
    for run in black:
        first, last = run[0] <= slack, run[1] >= duration - slack
        length = run[1] - run[0]
        if first and last:
            faults.append(("all_black", run))
        elif length > (edge_black if first or last else MAX_INNER_BLACK_S) + slack and not allowed(run, black_beats):
            faults.append(("black_stretch", run))
    for name, runs, white in (("black_flash", black, False), ("white_flash", stretches(path, ffmpeg, duration, white=True), True)):
        candidates = [run for run in runs if short(run) and run[0] > slack and run[1] < duration - slack
                      and not allowed(run, flash_beats) and not (not white and allowed(run, black_beats))]
        # A short run inside a longer mostly-black/white passage is that scene's empty stage, not a flash.
        wide = stretches(path, ffmpeg, duration, white=white, share=.5, level=.10) if candidates else []
        faults += [(name, run) for run in candidates if any(short(w) and w[0] <= run[0] + slack and w[1] >= run[1] - slack for w in wide)]
    times = lambda run: {"start": round(run[0], 3), "end": round(run[1], 3)}
    return [times(run) for run in black], [{"name": name, **times(run)} for name, run in faults]


def silences(path, ffmpeg, start, end, level):
    """[start, end] runs of at least 0.5 s below ``level`` dB in every channel; ``start`` is where the track begins."""
    text = run_tool([ffmpeg, "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-vn", "-af",
                     f"silencedetect=noise={level}dB:duration=0.5,ametadata=print:file=-", "-f", "null", "-"])
    # A track muxed late decodes to nothing before its start, which the filter cannot see.
    runs = [[0., start]] if start > .1 else []
    for key, value in re.findall(r"^lavfi\.silence_(start|end)=(\S+)", text, re.M):
        if key == "start":
            begin = max(0., float(value))
            if runs and begin <= runs[-1][1] + .1:
                runs[-1][1] = end
            else:
                runs.append([begin, end])
        elif runs:
            runs[-1][1] = float(value)
    return runs


def edge_silences(quiet, silent, end):
    """Digital silence before or after the sound that lasts longer than its edge allows."""
    faults = []
    for a, b in silent:
        name = "leading_silence" if a <= .1 else "trailing_silence" if b >= end - .1 else None
        around = next((run for run in quiet if run[0] <= a + .1 and run[1] >= b - .1), [a, b])
        fade = around[1] - b if name == "leading_silence" else a - around[0]
        if name and b - a > (MAX_DECAYED_SILENCE_S if fade > .15 else MAX_EDGE_SILENCE_S):
            faults.append((name, a, b))
    return faults


def stream_end(stream):
    """End time of a stream in seconds, or None when the container does not record one."""
    value = stream.get("duration")
    if value is None:
        tag = re.fullmatch(r"(\d+):(\d+):([\d.]+)", str((stream.get("tags") or {}).get("DURATION", "")))
        if tag is None:
            return None
        value = int(tag[1]) * 3600 + int(tag[2]) * 60 + float(tag[3])
    return float(value) + float(stream.get("start_time", 0))


def inspect(artifact, *, audio_mode, ffprobe="ffprobe", ffmpeg="ffmpeg", policy=None):
    if audio_mode not in MODES:
        raise ValueError("explicit supported audio_mode required")
    report = {"verdict": "HOLD", "measurements": None, "checks": [], "audio_mode": audio_mode,
              "artistic": "not_observed", "playback": "not_observed", "listening": "not_observed", "native_language": "not_observed",
              "limitations": ["Technical evidence is not hearing, playback, artistic or accessibility certification", "No automatic STT or model/provider calls"], "artifact_sha256": None}
    try:
        path = no_links(artifact)
        if not path.is_file():
            raise ValueError("regular artifact file required")
        if path.stat().st_size > 536_870_912:
            raise ValueError("artifact exceeds 512 MiB inspection bound")
        report["artifact_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        probed = json.loads(run_tool([ffprobe, "-v", "error", "-count_frames", "-show_format", "-show_streams", "-of", "json", path]))
        video = next((s for s in probed["streams"] if s["codec_type"] == "video"), None)
        audio = next((s for s in probed["streams"] if s["codec_type"] == "audio"), None)
        if video is None:
            raise ValueError("missing video stream")
        duration = float(video.get("duration", probed["format"]["duration"]))
        fps = float(Fraction(video["avg_frame_rate"]))
        frames = int(video["nb_read_frames"])
        if not all(math.isfinite(v) and v > 0 for v in (duration, fps, frames)) or duration > 600 or fps > 60 or frames > 36000:
            raise ValueError("invalid/unbounded video duration/fps/frame observations")
        run_tool([ffmpeg, "-v", "error", "-xerror", "-nostdin", "-i", path, "-f", "null", "-"])
        measurements = {"duration": duration, "fps": fps, "frames": frames, "bytes": path.stat().st_size,
                        "width": video["width"], "height": video["height"], "codec": video["codec_name"],
                        "h264_level": video.get("level") if video["codec_name"] == "h264" and isinstance(video.get("level"), int) and video["level"] > 0 else None,
                        "color": {k: video.get(k) for k in ("color_range", "color_space", "color_transfer", "color_primaries")}}
        report["measurements"] = measurements
        report["checks"].append({"name": "full_decode", "status": "PASS"})
        failures = []
        holds = []
        policy = dict(policy or {})
        black, faults = picture_faults(
            path, ffmpeg, duration=duration, fps=fps, black_beats=declared(policy, "black_beats"), flash_beats=declared(policy, "flash_beats"),
            edge_black=number(policy.pop("max_edge_black_s", MAX_EDGE_BLACK_S), "max_edge_black_s", 0, 10))
        measurements["black_stretches"] = black
        report["checks"].extend({**fault, "status": "REVISE"} for fault in faults)
        silent_beats = declared(policy, "silent_beats")
        max_difference = number(policy.pop("max_av_difference_s", MAX_AV_DIFFERENCE_S), "max_av_difference_s", 0, 600)
        if audio_mode == "muted":
            report["audio"] = "not_applicable_muted"
            if audio is not None:
                failures.append("muted mode contains undeclared audio")
        elif audio is None:
            report["audio"] = "required_audio_missing"
            failures.append("required audio stream missing")
        else:
            loudness = measure_loudness(path, ffmpeg)
            report["audio"] = {"sample_rate": int(audio["sample_rate"]), "codec": audio["codec_name"], "loudness": loudness}
            measurements.update(lufs=loudness["input_i"], true_peak=loudness["input_tp"])
            audio_end, video_end = stream_end(audio), stream_end(video) or duration
            measurements["audio_end"] = audio_end
            if audio_end is None:
                holds.append({"name": "audio_length", "status": "HOLD", "reason": "container records no audio duration"})
            elif abs(audio_end - video_end) > max_difference:
                report["checks"].append({"name": "audio_length", "status": "REVISE", "audio_end": round(audio_end, 3), "video_end": round(video_end, 3)})
            sound_start, sound_end = float(audio.get("start_time", 0)), audio_end or video_end
            quiet = silences(path, ffmpeg, sound_start, sound_end, QUIET_DB)
            measurements["silences"] = [{"start": round(a, 3), "end": round(b, 3)} for a, b in quiet]
            # A voice alone may rest at either end; music that stops early is a fault.
            edges = [] if audio_mode == "narration" else edge_silences(quiet, silences(path, ffmpeg, sound_start, sound_end, SILENCE_DB), min(sound_end, video_end))
            for name, a, b in edges:
                if not any(row["start"] - .1 <= a and b <= row["end"] + .1 for row in silent_beats):
                    report["checks"].append({"name": name, "status": "REVISE", "start": round(a, 3), "end": round(b, 3)})
        for key, expected in policy.items():
            actual = measurements.get(key)
            if key == "max_h264_level":
                level = measurements["h264_level"]
                if level is None or level > expected:
                    failures.append("max_h264_level")
            elif key == "hardware_decode":
                if expected is not True:
                    raise ValueError("hardware_decode policy must be true when present")
                if sys.platform != "darwin":
                    holds.append({"name": "hardware_decode", "status": "HOLD", "reason": "not observable on this host"})
                    continue
                errors = decode_errors([ffmpeg, "-v", "error", "-nostdin", "-hwaccel", "videotoolbox", "-i", path, "-f", "null", "-"])
                if errors:
                    failures.append("hardware_decode")
                    report["hardware_decode_errors"] = errors.splitlines()[:20]
                else:
                    report["checks"].append({"name": "hardware_decode", "status": "PASS"})
            elif key == "max_bytes":
                if measurements["bytes"] > expected:
                    failures.append("max_bytes")
            elif key == "lufs":
                if actual is None or abs(actual-expected) > 1:
                    failures.append("lufs outside +/-1")
            elif key == "true_peak":
                if actual is None or actual > expected:
                    failures.append("true_peak ceiling")
            elif actual is None or abs(actual-expected) > (1/fps if key == "duration" else 1e-6):
                failures.append(key)
        report["checks"].extend({"name": v, "status": "REVISE"} for v in failures)
        report["checks"].extend(holds)
        report["verdict"] = "REVISE" if any(c["status"] == "REVISE" for c in report["checks"]) else "HOLD" if holds else "PASS"
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError, subprocess.SubprocessError) as exc:
        report["measurements"] = None
        report["checks"].append({"name": "probe_decode_measure", "status": "HOLD", "reason": str(exc)})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--audio-mode", choices=MODES, required=True)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--policy", type=Path)
    args = parser.parse_args()
    report = inspect(args.artifact, audio_mode=args.audio_mode, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe, policy=read_spec(args.policy) if args.policy else None)
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()
