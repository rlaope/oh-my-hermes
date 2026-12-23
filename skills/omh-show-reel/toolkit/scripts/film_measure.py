# MIT; Copyright (c) 2026 Minho Hwang (revfactory).
# scripts/film_measure.py: original OMH helper on the kit's own motion, loudness and sheet code.
# Full permission/warranty: ../LICENSE.upstream. Standalone, never imported by OMH core.
"""Measure a film: a reference and our own output by the same code. Numbers describe; nothing here is a score.

Usage
  film_measure.py measure FILM [--out film.json] [--step 0.5]
      size, fps, duration, cut times, motion, brightness, still stretches, audio onsets and loudness
  film_measure.py compare REFERENCE CANDIDATE --sheet compare.png [--out compare.json] [--frames 8]
      the differences side by side, and a sheet of frame pairs: reference left, candidate right, at the
      same time when the films last equally long, else at the same fraction of each

Motion is the share of the picture that changes within 0.25 s, not counting changes across a cut.
Brightness is mean luma, 0 to 255. An onset is a jump of 6 dB over the 60 ms before it (9 dB in the bass).
JSON goes to stdout and the summary to stderr; with --out the JSON goes there and the summary to stdout.
A film that cannot be measured exits 1.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys

import contact_sheet
from mix import attacks, measure_loudness
from motion_check import analyze_series, decode
from new_project import no_links
from qa_check import display_size, run_tool
from timeline import number

AUDIO_RATE = 16000
BANDS = "asplit=3[all][low][high];[low]lowpass=f=150[bass];[high]highpass=f=3000[air];[all][bass][air]amerge=3"
BAND_RISES = (6, 9, 6)  # filtered bass noise wobbles by itself
SAME_LENGTH_S = .1


def hear(path, ffmpeg, seconds, shift):
    """Attack times of the first audio track, on the picture's clock."""
    raw = subprocess.run([str(ffmpeg), "-v", "error", "-nostdin", "-i", str(path), "-t", "600", "-filter_complex",
                          f"[0:a:0]aresample={AUDIO_RATE}:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=mono,{BANDS}",
                          "-f", "f32le", "-"], capture_output=True, check=True, timeout=180).stdout
    samples = array.array("f")
    samples.frombytes(raw[:len(raw) // 12 * 12])
    if sys.byteorder != "little":
        samples.byteswap()
    bands = [samples[i::3] for i in range(3)]
    # The last 50 ms can hold the encoder's own end click.
    end = min(seconds, len(bands[0]) / AUDIO_RATE - shift) - .05
    return [round(time - shift, 3) for time, _ in attacks(bands, AUDIO_RATE, BAND_RISES) if -.02 <= time - shift < end]


def motion_peaks(series, cuts):
    """Moments where movement surges: twice as much as within half a second before, and well over the film's usual."""
    fps, fine = series["fps"], series["fine"]
    # A cut changes every pixel without moving anything.
    skip = {round(time * fps) - 1 for time in cuts}
    values = [None if i in skip else value for i, value in enumerate(fine)]
    smooth = [statistics.fmean([v for v in values[max(0, i - 1):i + 2] if v is not None] or [0.]) for i in range(len(values))]
    floor = max(.01, 2.5 * statistics.median(smooth))
    reach, back = max(1, round(.25 * fps)), max(1, round(.5 * fps))
    peaks = []
    for i, value in enumerate(smooth):
        around = smooth[max(0, i - reach):i + reach + 1]
        if value >= floor and value == max(around) and min(smooth[max(0, i - back):i + 1]) < value / 2 and (not peaks or i / fps - peaks[-1] > .25):
            peaks.append((i + .5) / fps)
    return [round(time, 3) for time in peaks]


def nearest(times, target):
    return min(times, key=lambda time: abs(time - target), default=None)


def measure(path, *, ffmpeg="ffmpeg", ffprobe="ffprobe", step=.5):
    step = number(step, "step", .1, 60)
    path = no_links(path)
    if not path.is_file():
        raise ValueError(f"no such film: {path}")
    probed = json.loads(run_tool([ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", path]))
    video = next((s for s in probed["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise ValueError("video stream required")
    series = decode(path, ffmpeg=ffmpeg, ffprobe=ffprobe)
    fps, lumas = series["fps"], series["lumas"]
    metrics = analyze_series(**series)["metrics"]
    seconds = len(lumas) / fps
    cuts = metrics["cut_times_s"]
    # The 0.25 s change area, dated at the middle of its gap and dropped where the gap spans a cut.
    wide = series["windows"][0]
    lag = len(lumas) - len(wide)
    cut_frames = {round(time * fps) for time in cuts}
    moving = [((i + lag / 2) / fps, value) for i, value in enumerate(wide) if not any(i < frame <= i + lag for frame in cut_frames)]
    slots = max(1, round(seconds / step + .499))

    def by_time(rows):
        cells = [[] for _ in range(slots)]
        for time, value in rows:
            cells[min(slots - 1, int(time / step))].append(value)
        return [round(statistics.fmean(cell), 4) if cell else None for cell in cells]

    report = {
        "schema": "omh_film_measure/v1", "file": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "duration": round(seconds, 3), "fps": round(fps, 3), "coded_size": [video["width"], video["height"]], "display": display_size(video),
        "cuts": {"times": cuts, "per_10s": round(len(cuts) * 10 / seconds, 3), "median_shot_s": round(statistics.median(b - a for a, b in zip([0., *cuts], [*cuts, seconds])), 3)},
        "motion": {"mean": round(statistics.fmean(v for _, v in moving), 4) if moving else None, "still_share": round(metrics["still_share"], 4),
                   "peaks": motion_peaks(series, cuts), "still_stretches": metrics["still_run_detail"]},
        "brightness": {"mean": round(statistics.fmean(lumas), 2), "darkest": round(min(lumas), 2), "brightest": round(max(lumas), 2)},
        "over_time": {"step_s": step, "motion": by_time(moving), "brightness": by_time((i / fps, value) for i, value in enumerate(lumas))},
        "audio": None,
        "limitations": ["Descriptive measurements, not a quality score or a listening check", "Dissolves, wipes and fades are not counted as cuts",
                        "Soft swells have no onset; a voice or a dense mix can add or hide some"],
    }
    if any(s["codec_type"] == "audio" for s in probed["streams"]):
        shift = float(video.get("start_time", 0)) - float(probed["format"].get("start_time", 0))
        onsets = hear(path, ffmpeg, seconds, shift)
        try:
            loudness = measure_loudness(path, ffmpeg)
        except ValueError:  # a silent track
            loudness = None
        offsets = [{"cut": cut, "onset": near, "offset_s": round(near - cut, 3)} if (near := nearest(onsets, cut)) is not None and abs(near - cut) <= .5
                   else {"cut": cut, "onset": None, "offset_s": None} for cut in cuts]
        found = [abs(row["offset_s"]) for row in offsets if row["offset_s"] is not None]
        report["audio"] = {"lufs": loudness and loudness["input_i"], "true_peak_db": loudness and loudness["input_tp"], "loudness_range": loudness and loudness["input_lra"],
                           "onsets": onsets, "onsets_per_10s": round(len(onsets) * 10 / seconds, 3), "onset_to_cut": offsets,
                           "cuts_with_onset_within_0.1s": sum(v <= .1 for v in found), "median_onset_to_cut_s": round(statistics.median(found), 3) if found else None}
    return report


def rows(report):
    """[(name, value, unit)] of the measures worth comparing."""
    audio = report["audio"] or {}
    cuts = len(report["cuts"]["times"])
    return [("duration", report["duration"], "s"), ("cuts per 10 s", report["cuts"]["per_10s"], ""), ("median shot", report["cuts"]["median_shot_s"], "s"),
            ("motion (picture changing in 0.25 s)", None if report["motion"]["mean"] is None else round(100 * report["motion"]["mean"], 1), "%"),
            ("time without movement", round(100 * report["motion"]["still_share"], 1), "%"), ("mean brightness", report["brightness"]["mean"], "/255"),
            ("audio onsets per 10 s", audio.get("onsets_per_10s"), ""), ("cuts with an onset within 0.1 s", round(100 * audio["cuts_with_onset_within_0.1s"] / cuts, 1) if audio and cuts else None, "%"),
            ("median onset-to-cut distance", audio.get("median_onset_to_cut_s"), "s"), ("loudness", audio.get("lufs"), "LUFS")]


def shown(value, unit):
    return "none" if value is None else f"{value:g}{' ' if unit.isalpha() and len(unit) > 1 else ''}{unit}"


def summary(report):
    size = report["display"]
    lines = [f"{report['file']}: {size['width']}x{size['height']} at {report['fps']:g} fps, {report['duration']:g} s"]
    lines += [f"  {name}: {shown(value, unit)}" for name, value, unit in rows(report)[1:]]
    lines.append("  cuts at: " + (", ".join(f"{t:.2f}" for t in report["cuts"]["times"]) or "none"))
    lines.append("  without movement: " + (", ".join(f"{r['at']:.2f}-{r['at'] + r['duration']:.2f}" for r in report["motion"]["still_stretches"]) or "none"))
    if report["audio"] is None:
        lines.append("  no audio track")
    return "\n".join(lines)


def compare(reference, candidate):
    table = []
    for (name, left, unit), (_, right, _) in zip(rows(reference), rows(candidate)):
        table.append({"measure": name, "unit": unit, "reference": left, "candidate": right,
                      "difference": None if left is None or right is None else round(right - left, 3)})
    return {"schema": "omh_film_compare/v1", "aligned_by": "time" if abs(reference["duration"] - candidate["duration"]) <= SAME_LENGTH_S else "fraction",
            "differences": table, "reference": reference, "candidate": candidate}


def comparison_sheet(films, result, out, count, *, ffmpeg, ffprobe, label_font=None):
    """Frame pairs, reference left and candidate right."""
    reports = (result["reference"], result["candidate"])
    points = [(i + .5) / count for i in range(count)]
    shared = min(r["duration"] for r in reports)
    times = [[point * (shared if result["aligned_by"] == "time" else report["duration"]) for point in points] for report in reports]
    clocks = [contact_sheet.probe(str(film), ffprobe)[0] for film in films]
    picked = [[contact_sheet.frame_at(clock, t) for t in row] for row, clock in zip(times, clocks)]
    with contact_sheet.working_folder(out) as tmp:
        frames = []
        for side, film, wanted in zip(("reference", "candidate"), films, picked):
            folder = Path(tmp, side)
            folder.mkdir()
            frames.append(contact_sheet.extract(str(film), wanted, str(folder), ffmpeg))
        pairs = [(frames[0][a], frames[1][b], f"reference {s:.2f}s | candidate {t:.2f}s") for a, b, s, t in zip(*picked, *times)]
        portrait = all(r["display"]["height"] > r["display"]["width"] for r in reports)
        thumb = 270 if portrait else 480
        items = contact_sheet.pair_items(pairs, thumb, tmp, ffmpeg, ffprobe)
        return contact_sheet.compose(items, str(out), tmp, cols=3 if portrait else 2, thumb=2 * thumb + 4, per=12, ffmpeg=ffmpeg, ffprobe=ffprobe,
                                     gap=contact_sheet.PAIR_GAP, label_font=label_font)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("measure")
    one.add_argument("film", type=Path)
    two = commands.add_parser("compare")
    two.add_argument("reference", type=Path)
    two.add_argument("candidate", type=Path)
    two.add_argument("--sheet", type=Path, required=True)
    two.add_argument("--frames", type=int, default=8, help="frame pairs on the sheet, 2 to 48")
    two.add_argument("--label-font")
    for command in (one, two):
        command.add_argument("--out", type=Path, help="write the JSON here and print the summary")
        command.add_argument("--step", type=float, default=.5, help="seconds per value of the over-time series")
        command.add_argument("--ffmpeg", default="ffmpeg")
        command.add_argument("--ffprobe", default="ffprobe")
    args = parser.parse_args()
    tools = {"ffmpeg": args.ffmpeg, "ffprobe": args.ffprobe}
    try:
        if args.command == "measure":
            result = measure(args.film, step=args.step, **tools)
            text = summary(result)
        else:
            number(args.frames, "frames", 2, 48)
            result = compare(measure(args.reference, step=args.step, **tools), measure(args.candidate, step=args.step, **tools))
            result["sheets"] = comparison_sheet((args.reference, args.candidate), result, args.sheet, args.frames, label_font=args.label_font, **tools)
            text = f"{'measure':38s} {'reference':>14s} {'candidate':>14s} {'difference':>12s}\n" + "\n".join(
                f"{r['measure']:38s} {shown(r['reference'], r['unit']):>14s} {shown(r['candidate'], r['unit']):>14s} {'-' if r['difference'] is None else format(r['difference'], '+g'):>12s}"
                for r in result["differences"]) + f"\nframes paired by {result['aligned_by']}: " + ", ".join(result["sheets"])
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError, subprocess.SubprocessError) as exc:
        detail = getattr(exc, "stderr", None)
        detail = detail.decode("utf-8", errors="replace") if isinstance(detail, bytes) else detail
        raise SystemExit("HOLD: not measured: " + (detail.strip()[-500:] if detail and detail.strip() else str(exc)))
    data = json.dumps(result, ensure_ascii=False, indent=1, allow_nan=False) + "\n"
    if args.out:
        with no_links(args.out).open("w", encoding="utf-8") as stream:
            stream.write(data)
        print(text)
    else:
        print(data, end="")
        print(text, file=sys.stderr)


if __name__ == "__main__":
    main()
