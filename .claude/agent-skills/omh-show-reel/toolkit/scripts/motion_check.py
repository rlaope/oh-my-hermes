# MIT; Copyright (c) 2026 Minho Hwang (revfactory).
# Modified for OMH from revfactory/showreel@64521220a2f8e91cb9894400c48c15b7f45205d6
# scripts/motion_check.py: native-cadence change-area profiles and intentional holds.
# Full permission/warranty: ../LICENSE.upstream. Metrics never certify artistic or flash safety.
"""Native-cadence movement/brightness diagnostics, not an artistic quality score."""
from __future__ import annotations

import argparse
from fractions import Fraction
from functools import partial
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess

from new_project import no_links
from timeline import number, read_spec


def _uncovered(start, end, holds):
    """Subtract the union of authored holds without exempting an entire run."""
    cursor = start
    for hold in holds:
        if hold[1] <= cursor:
            continue
        if hold[0] >= end:
            break
        if hold[0] > cursor:
            yield cursor, min(end, hold[0])
        cursor = max(cursor, hold[1])
    if cursor < end:
        yield cursor, end


WINDOW_SECONDS = .25  # Slow travel is invisible between adjacent frames, plain across this gap.
SECOND_WINDOW_SECONDS = .15  # A loop that repeats every 0.25 s looks unchanged across the first gap, not this one.
SLOW_WINDOW_SECONDS = 1.  # A slow push-in changes little in 0.25 s but adds up; a freeze does not.
WINDOW_CHANGE_AREA = .0045
WINDOW_LUMA_THRESHOLD = 3  # After a light blur, which removes film grain but keeps a moving edge.


def _still_flags(areas, windows):
    """An interval is still when an unchanged window covers it; without windows, compare adjacent frames.

    A window is unchanged when its two ends match, every shorter gap inside it
    matches and no adjacent pair inside it jumps. Inside such a stretch, frames
    about 1 s apart that differ mean slow movement around their midpoint.
    """
    if windows is None:
        return [area < .015 for area in areas]
    long, short, slow = windows
    lag, inner = len(areas) + 1 - len(long), len(areas) + 1 - len(short)
    flags = [False] * len(areas)
    covered = 0
    for start, area in enumerate(long):
        if area < WINDOW_CHANGE_AREA and max(short[start:start + lag - inner + 1]) < WINDOW_CHANGE_AREA and max(areas[start:start + lag]) < .015:
            for i in range(max(start, covered), start + lag):
                flags[i] = True
            covered = start + lag
    reach = len(areas) + 1 - len(slow)
    moving = []
    for start, area in enumerate(slow):
        if area >= WINDOW_CHANGE_AREA and all(flags[start:start + reach]):
            # Half a gap at the ends of the stretch belongs to the nearest midpoint.
            first = start if start == 0 or not flags[start - 1] else start + reach // 2
            last = start + reach if start + reach == len(flags) or not flags[start + reach] else start + reach // 2 + 1
            moving.append((first, last))
    for first, last in moving:
        flags[first:last] = [False] * (last - first)
    return flags


CUT_ISOLATION = 3  # A cut stands out from the frames around it; a whip pan or a flicker does not.
CUT_REACH_SECONDS = .15


def cut_intervals(areas, deltas, fps, fine=None):
    """Indexes of the intervals across which the shot changes.

    ``areas`` counts pixels that jump by more than 24 codes; ``fine`` counts
    those over the light threshold, the only one that sees a cut between two
    dark shots. Sustained large change is fast motion, not a cut per frame.
    """
    reach = max(2, round(fps * CUT_REACH_SECONDS))
    around = lambda series, i: max([0., *series[max(0, i - reach):i], *series[i + 1:i + 1 + reach]])
    cuts = []
    for i, area in enumerate(areas):
        large = area > .45 and (abs(deltas[i]) > 18 or area > .6)
        if large:
            first, last = i, i
            while first and areas[first - 1] > .45:
                first -= 1
            while last + 1 < len(areas) and areas[last + 1] > .45:
                last += 1
            large = last - first < 5 or area > 1.5 * around(areas, i)
        if large or area > .25 and area > CUT_ISOLATION * around(areas, i) \
                or fine is not None and fine[i] > .5 and fine[i] > CUT_ISOLATION * around(fine, i):
            cuts.append(i)
    return cuts


def analyze_series(areas, lumas, *, fps, profile="general", holds=(), endcard=0, windows=None, fine=None):
    """Analyze one change-area interval per frame at ``fps`` (at most 600 s).

    Equal-length lumas are the mean luma of each interval's frame; the first
    brightness delta is unknown. An extra leading luma supplies that baseline
    (as used by the decoder and raw-frame wrapper). Holds subtract from still
    runs only, never from still_share. The tail is removed before all metrics.
    ``windows`` holds three change-area series, between each frame and the ones
    about 0.25 s, 0.15 s and 1 s later; stillness is judged on them when given, cuts
    and flashes never. ``fine`` is the adjacent change area at the windows' light
    threshold, which shows cuts between dark shots.
    """
    fps = number(fps, "diagnostic fps", 1, 60)
    if profile not in ("general", "kinetic"):
        raise ValueError("profile must be general or kinetic")
    if not areas or len(areas) > 36000 or len(lumas) not in (len(areas), len(areas) + 1):
        raise ValueError("nonempty change areas and aligned lumas required, <=36000 intervals")
    duration = len(areas) / fps
    number(duration, "decoded seconds", 0, 600)
    areas = [number(a, "change area", 0, 1) for a in areas]
    lumas = [number(l, "mean luma", 0, 255) for l in lumas]
    if windows is not None:
        windows = [[number(a, "window change area", 0, 1) for a in series] for series in windows]
        if len(windows) != 3 or not 1 <= len(windows[2]) <= len(windows[0]) <= len(windows[1]) <= len(areas):
            raise ValueError("window change areas must align with the frames")
    flags = _still_flags(areas, windows)
    endcard = number(endcard, "endcard seconds", 0, duration)
    seconds = duration - endcard
    if seconds <= 0:
        raise ValueError("endcard must leave a nonempty measurement interval")
    holds = list(holds)
    if len(holds) > 4096:
        raise ValueError("at most 4096 intentional holds")
    bounds = []
    for hold in holds:
        if not isinstance(hold, dict) or not {"start", "end", "reason"} <= hold.keys():
            raise ValueError("intentional hold needs start, end and reason")
        # A hold can include the leading baseline frame of a decoded clip.
        start = number(hold["start"], "hold start", 0, duration + 1 / fps)
        end = number(hold["end"], "hold end", 0, duration + 1 / fps)
        if end <= start or not isinstance(hold["reason"], str) or not hold["reason"].strip():
            raise ValueError("intentional hold needs ordered bounds and an authored reason")
        bounds.append((start, end))
    bounds.sort()
    count = min(len(areas), math.ceil(seconds * fps - 1e-9))
    extra_luma = len(lumas) == len(areas) + 1
    deltas = [lumas[i + 1] - lumas[i] for i in range(len(areas))] if extra_luma else [0.] + [b - a for a, b in zip(lumas, lumas[1:])]
    runs = []
    run_start = None
    still_seconds = high_seconds = area_seconds = 0.
    if fine is not None:
        fine = [number(a, "fine change area", 0, 1) for a in fine]
        if len(fine) != len(areas):
            raise ValueError("fine change areas must align with the frames")
    # Interval i ends on frame i + 1 when the series starts from a baseline frame.
    cuts = [(i + extra_luma) / fps for i in cut_intervals(areas, deltas, fps, fine) if i < count]
    pairs = []
    pending = None
    for i in range(count):
        t = i / fps
        end = min((i + 1) / fps, seconds)
        weight = end - t
        area = areas[i]
        still = flags[i]
        if still:
            still_seconds += weight
            if run_start is None:
                run_start = t
        elif run_start is not None:
            runs.append((run_start, t))
            run_start = None
        area_seconds += area * weight
        if area > .12:
            high_seconds += weight
        delta = deltas[i]
        if abs(delta) > 40:
            sign = 1 if delta > 0 else -1
            if pending is not None and sign != pending[1] and t - pending[0] <= 1:
                pairs.append((pending[0], t))
                pending = None  # Do not count the return as another flash's start.
            elif pending is None or t - pending[0] > 1:
                # Same-direction steps extend one excursion; retain its onset.
                pending = (t, sign)
    if run_start is not None:
        runs.append((run_start, seconds))
    maximum = left = 0
    for right, pair in enumerate(pairs):
        while left <= right and pair[1] - pairs[left][0] > 1:
            left += 1
        maximum = max(maximum, right - left + 1)
    limit = 1.0 if profile == "general" else .6
    issues = []
    longest = 0.
    for start, end in runs:
        for a, b in _uncovered(start, end, bounds):
            longest = max(longest, b - a)
            if b - a > limit + 1e-9:
                issues.append({"kind": "unannotated_stillness", "at": round(a, 9), "duration": round(b - a, 9)})
    still_share = still_seconds / seconds
    # A frozen picture and one where only a cursor or caret moves are both still, but need different fixes.
    detail = []
    if windows is not None:
        for a, b in runs:
            if b - a >= .3 - 1e-9:
                first, last = round(a * fps), round(b * fps)
                peak = max(max(series[first:max(first + 1, last - (len(areas) + 1 - len(series)) + 1)] or [0.]) for series in windows[:2])
                detail.append({"at": round(a, 3), "duration": round(b - a, 3), "kind": "small_motion_only" if peak >= .0005 else "frozen", "max_window_area": round(peak, 6)})
    if profile == "kinetic" and still_share > .40 + 1e-9:
        issues.append({"kind": "still_share_exceeded", "actual": still_share, "maximum": .40})
    if maximum > 3:
        issues.append({"kind": "flash_review_required", "max_flashes_per_s": maximum, "at": [round(start, 3) for start, _ in pairs]})
    return {
        "verdict": "REVISE" if issues else "PASS", "profile": profile,
        "metrics": {"fps": fps, "seconds": seconds, "still_share": still_share,
                    "still_runs": [[round(a, 9), round(b - a, 9)] for a, b in runs if b - a >= .3 - 1e-9],
                    "still_run_detail": detail,
                    "longest_unannotated_still_s": round(longest, 9), "cuts_per_10s": len(cuts) * 10 / seconds,
                    "cut_times_s": [round(t, 3) for t in cuts],
                    "max_flashes_per_s": maximum, "mean_change_area": area_seconds / seconds,
                    "high_motion_share": high_seconds / seconds},
        "issues": issues,
        "policy": {"fps": fps, "size": [320, 180], "luma_change_threshold": 24,
                   "still_change_area": .015 if windows is None else WINDOW_CHANGE_AREA,
                   "still_window_s": None if windows is None else [round((len(areas) + 1 - len(series)) / fps, 6) for series in windows],
                   "still_luma_threshold": 24 if windows is None else WINDOW_LUMA_THRESHOLD, "max_unannotated_still_s": limit,
                   "max_still_share": .40 if profile == "kinetic" else None,
                   "cut_change_area": .45, "cut_luma_delta": 18, "cut_area_alone": .6, "cut_isolation": CUT_ISOLATION,
                   "flash_luma_delta": 40, "max_flashes_per_s": 3,
                   "endcard_seconds": endcard, "intentional_holds": holds},
        "artistic": "not_observed",
        "limitations": ["Heuristic diagnostic only; not a quality/safety score or certification",
                        "320x180 luma change area is not optical flow; small motion and chromatic flashes may be missed",
                        "Dissolves, wipes and fades are not cuts; a full-screen change of an interface is",
                        "Native average cadence (capped at 60 fps); variable-frame-rate timing is approximated",
                        "Opposing mean-luma pairs are a review trigger, not a photosensitive-seizure safety test"],
    }


def analyze_frames(frames, *, fps=8, holds=()):
    """Compatibility wrapper: raw equal-size gray frames, general profile."""
    if len(frames) < 2 or len(frames) > 36001 or not frames[0] or any(len(f) != len(frames[0]) for f in frames):
        raise ValueError("at least two equal nonempty decoded frames required, <=36001")
    areas = [sum(abs(a - b) > 24 for a, b in zip(left, right)) / len(left) for left, right in zip(frames, frames[1:])]
    lumas = [sum(frame) / len(frame) for frame in frames]
    windows = [[sum(abs(a - b) > WINDOW_LUMA_THRESHOLD for a, b in zip(left, right)) / len(left) for left, right in zip(frames, frames[lag:])]
               for lag in _lags(fps, len(areas))]
    return analyze_series(areas, lumas, fps=fps, holds=holds, windows=windows)


def _lags(fps, intervals):
    return [max(1, min(round(fps * seconds), intervals)) for seconds in (WINDOW_SECONDS, SECOND_WINDOW_SECONDS, SLOW_WINDOW_SECONDS)]


def _artifact(path):
    path = no_links(path)
    if not path.is_file() or path.stat().st_size > 536_870_912:
        raise ValueError("regular motion artifact <=512 MiB required")
    return path


def _yavg(path, ffmpeg, filters, times=None, *, filter_options=()):
    """ffmpeg does pixel arithmetic; only bounded scalar metadata enters Python. ``times`` collects frame times."""
    result = subprocess.run([ffmpeg, "-v", "error", "-xerror", "-nostdin", *filter_options, "-i", str(path),
                             "-map", "0:v:0", "-an", "-sn", "-dn", "-t", "600", "-vf",
                             filters + ",signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-",
                             "-f", "null", "-"], capture_output=True, text=True, check=True, timeout=180)
    if len(result.stdout) > 8_388_608:
        raise ValueError("oversized motion metadata")
    values = [float(line.partition("=")[2]) for line in result.stdout.splitlines() if line.startswith("lavfi.signalstats.YAVG=")]
    if not values or len(values) > 36001:
        raise ValueError("missing or oversized decoded motion series")
    if times is not None:
        times += [float(value) for value in re.findall(r"^frame:.*\bpts_time:(\S+)", result.stdout, re.M)]
    return values


def _constant_rate(times, fps):
    """None when frames sit on a constant clock, else the rate to lay a variable-rate file out at."""
    if all(abs(t - times[0] - i / fps) <= 1.5 / fps for i, t in enumerate(times)):
        return None
    gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
    return min(60., 1 / gaps[len(gaps) // 10])


def decode(path, *, ffmpeg, ffprobe="ffprobe"):
    """The picture as the keyword arguments of analyze_series: fps, areas, lumas, windows and fine."""
    path = _artifact(path)
    probe = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height,avg_frame_rate,r_frame_rate,duration:format=duration", "-of", "json", str(path)],
                           capture_output=True, text=True, check=True, timeout=30)
    data = json.loads(probe.stdout)
    streams = data.get("streams", [])
    if not streams:
        raise ValueError("video stream required")
    stream = streams[0]
    rate = stream.get("avg_frame_rate", "0/0")
    if rate in ("0/0", "0"):
        rate = stream.get("r_frame_rate", "0/0")
    native_fps = float(Fraction(rate))
    number(native_fps, "native fps", 1, 1000)
    number(float(stream.get("duration", data.get("format", {}).get("duration", "nan"))), "artifact seconds", 0, 600)
    fps = min(native_fps, 60.)
    # Small inputs spend more time coordinating filter workers than processing the 320x180 diagnostics.
    # Keep FFmpeg's default parallelism for larger scales and leave decoder threads alone.
    width, height = stream.get("width"), stream.get("height")
    small = isinstance(width, int) and isinstance(height, int) and width * height <= 1280 * 720
    read = partial(_yavg, path, ffmpeg, filter_options=("-filter_threads", "1") if small else ())
    # Preserve each native frame below the cap, including NTSC fractional rates.
    gray = "scale=320:180:flags=area,format=gray"
    filters = ("fps=60," if native_fps > 60 else "") + gray
    times = []
    lumas = read(filters, times)
    if len(lumas) < 2:
        raise ValueError("at least two decoded frames are needed to measure motion")
    rate = _constant_rate(times, fps)
    if rate is not None:  # Containers may hide a variable rate, and frame counts would then misplace every time.
        fps = number(rate, "diagnostic fps", 1, 60)
        filters = f"fps={fps:.6f},{gray}"
        lumas = read(filters)
    areas = [value / 255 for value in read(filters + ",tblend=all_mode=difference,lut=y='if(gt(val,24),255,0)'")]
    if len(lumas) != len(areas) + 1:
        raise ValueError("truncated or misaligned motion decode")
    # Scaling averages fewer grain pixels when the source is smaller, so blur those more.
    blur = 2 if stream["width"] * stream["height"] >= 1_500_000 else 3
    windows = []
    for lag in [1, *_lags(fps, len(areas))]:
        # Pair by frame index (setpts=N): container timestamps are rounded and need not match across the gap.
        series = [value / 255 for value in read(filters + f",avgblur={blur},split[base][next];[next]trim=start_frame={lag},setpts=N[later];"
                                                f"[base]setpts=N[now];[now][later]blend=all_mode=difference:shortest=1,lut=y='if(gt(val,{WINDOW_LUMA_THRESHOLD}),255,0)'")]
        # shortest=1 may repeat the last pair at the end of the stream.
        series = series[:len(lumas) - lag]
        if len(series) != len(lumas) - lag:
            raise ValueError("truncated or misaligned motion window decode")
        windows.append(series)
    return {"areas": areas, "lumas": lumas, "fps": fps, "fine": windows[0], "windows": windows[1:]}


def inspect(path, *, ffmpeg, ffprobe="ffprobe", profile="general", holds=(), endcard=0):
    series = decode(path, ffmpeg=ffmpeg, ffprobe=ffprobe)
    report = analyze_series(**series, profile=profile, holds=holds, endcard=endcard)
    report["artifact_sha256"] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--ffprobe")
    parser.add_argument("--profile", choices=("general", "kinetic"), default="general")
    parser.add_argument("--holds", type=Path)
    parser.add_argument("--endcard", type=float, default=0)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    sibling_probe = Path(args.ffmpeg).with_name("ffprobe" + (".exe" if Path(args.ffmpeg).suffix == ".exe" else ""))
    ffprobe = args.ffprobe or (str(sibling_probe) if sibling_probe.is_file() else shutil.which("ffprobe") or "ffprobe")
    try:
        holds = read_spec(args.holds, list) if args.holds else []
        report = inspect(args.artifact, ffmpeg=args.ffmpeg, ffprobe=ffprobe, profile=args.profile, holds=holds, endcard=args.endcard)
        if args.reference:
            # Compare like-for-like profile/tail policy, but never inherit target holds.
            reference = inspect(args.reference, ffmpeg=args.ffmpeg, ffprobe=ffprobe, profile=args.profile, endcard=args.endcard)
            report["reference"] = {"path": str(args.reference), "artifact_sha256": reference["artifact_sha256"], "metrics": reference["metrics"]}
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError, subprocess.SubprocessError) as exc:
        detail = getattr(exc, "stderr", None)
        report = {"verdict": "HOLD", "profile": args.profile, "metrics": None, "artistic": "not_observed",
                  "issues": [{"kind": "motion_not_measured", "reason": (detail.strip()[-500:] if isinstance(detail, str) and detail.strip() else str(exc))}]}
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(0 if report["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()
