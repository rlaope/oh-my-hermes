# MIT; Copyright (c) 2026 Minho Hwang (revfactory).
# Modified for OMH from revfactory/showreel@64521220a2f8e91cb9894400c48c15b7f45205d6
# scripts/contact_sheet.py: messages in English, optional --ffmpeg/--ffprobe, explicit --label-font
# (no font search), an FFmpeg tile path when Pillow is absent (labels then print to stdout too), and
# -fps_mode in place of -vsync, which FFmpeg 8+ removed. OMH adds the beat, cut-pair and story sheets.
# Full permission/warranty: ../LICENSE.upstream. Standalone, not an OMH import.
"""Build review contact sheets (labelled thumbnail grids). Open the PNG with a file reader and look at it.

Usage
  stills folder:  contact_sheet.py --dir qa/stills --out qa/sheet_stills.png
  video interval: contact_sheet.py --video out/video.mp4 --every 1 --out qa/sheet.png [--from 0 --to 60]
  given times:    contact_sheet.py --video out/video.mp4 --times 1.2,3.4,8 --out qa/sheet_t.png
  around cuts:    contact_sheet.py --video out/video.mp4 --around 3.0,6.1 --frames 3 --out qa/sheet_cuts.png
                  (each time's +-3 frames on one row: blank frames, ghosting, overlaps)
  one per beat:   contact_sheet.py --video out/video.mp4 --beats --timeline timeline.json --out qa/sheet_beats.png
                  (the middle of every scene, or of every stretch between authored cues)
  cut pairs:      contact_sheet.py --video out/video.mp4 --cuts --out qa/sheet_pairs.png
                  (last frame before | first frame after every measured cut; --cuts 3.0,6.1 names them instead)
  silent story:   contact_sheet.py --video out/video.mp4 --story 12 --out qa/story.png
                  (evenly spaced frames, no labels, for a reviewer who does not know the brief)
  common:         [--timeline timeline.json] adds scene ids to labels. [--cols 4] [--thumb 480] [--per 24]
                  (portrait films default to --cols 6 --thumb 270)

More than --per cells split into out_01.png, out_02.png ...
Labels are drawn with Pillow, else with FFmpeg's drawtext when it works; frames are pulled by exact frame number with
select and shown as a player shows them (sample aspect ratio and rotation applied).
"""
import argparse
from bisect import bisect_right
import contextlib
import glob
import json
import os
import re
import shutil
import subprocess

from timeline import authored_cues

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None


def font(size, path):
    if path:
        return ImageFont.truetype(path, size)
    try:
        return ImageFont.load_default(size)
    except TypeError:  # Pillow before 10.1 has one small size
        return ImageFont.load_default()


def probe(video, ffprobe):
    """The time of every frame, counted from the first, and the film's length."""
    out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "frame=best_effort_timestamp_time:stream=r_frame_rate,duration", "-of", "json", video],
                         capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    st = d["streams"][0]
    stamps = [row.get("best_effort_timestamp_time") for row in d["frames"]]
    num, den = st["r_frame_rate"].split("/")
    frame = float(den) / float(num)
    if None in stamps:  # a raw stream has no timestamps, only a rate
        stamps = [i * frame for i in range(len(stamps))]
    if not stamps:
        raise SystemExit("HOLD: the film has no readable frame")
    times = [float(stamp) - float(stamps[0]) for stamp in stamps]
    # The container's length also counts the time before a late first frame.
    return times, float(st.get("duration") or times[-1] + frame)


def frame_at(times, t):
    """The frame on screen at ``t``, or the next one when it is nearer and at most 50 ms away."""
    i = max(0, bisect_right(times, t) - 1)
    return i + 1 if i + 1 < len(times) and times[i + 1] - t <= min(.05, (times[i + 1] - times[i]) / 2) + 1e-6 else i


def extract(video, frames, tmp, ffmpeg):
    """Pull exact frame numbers in batches; a frame that does not come out stops the run."""
    frames = sorted(set(frames))
    paths = {}
    for i in range(0, len(frames), 40):  # more than ~100 eq() terms in one select makes ffmpeg run out of memory
        part = frames[i:i + 40]
        expr = "+".join(f"eq(n\\,{f})" for f in part)
        pat = os.path.join(tmp, f"b{i:05d}_%04d.png")
        subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-y", "-i", video, "-vf", f"select='{expr}',scale='trunc(iw*sar/2+0.5)*2':ih,setsar=1", "-fps_mode", "passthrough", pat], check=True)
        got = sorted(glob.glob(os.path.join(tmp, f"b{i:05d}_*.png")))
        if len(got) != len(part):
            raise SystemExit(f"HOLD: {video}: {len(got)} of {len(part)} frames could be read: " + ", ".join(map(str, part)))
        paths.update(zip(part, got))
    return paths


def scene_at(tl, t):
    if not tl:
        return ""
    cur = ""
    for s in tl.get("scenes", []):
        if s["start"] <= t + 1e-6:
            cur = s["id"]
    return cur


GAP, PAIR_GAP = 4, 28  # pairs stand apart, so the two frames of one cut read as one cell


def page_path(out, index, pages):
    return out if pages == 1 else re.sub(r"(\.\w+)$", f"_{index + 1:02d}\\1", out)


def beats(tl, dur):
    """[(name, start, end)] from the scenes, or from one authored cue to the next."""
    rows = [(s["id"], s["start"], min(s["end"], dur)) for s in tl.get("scenes") or []]
    if not rows:
        marks = [mark for mark in authored_cues(tl) if mark[1] < dur]
        if not marks or marks[0][1] > 0:
            marks.insert(0, ("opening", 0.))
        ends = [time for _, time in marks[1:]] + [dur]
        rows = [(name, start, end) for (name, start), end in zip(marks, ends)]
    return [row for row in rows if row[2] > row[1]]


def image_size(path, ffprobe):
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", path],
                         capture_output=True, text=True, check=True).stdout
    return tuple(int(v) for v in out.split()[0].split("x")[:2])


def cell_height(sizes, width):
    """Films of one shape fill the cell; beside a different shape, a tall one is held to a square."""
    heights = [max(1, round(h * width / w)) for w, h in sizes]
    return max(heights) if max(heights) - min(heights) <= 2 else min(width, max(heights))


def join(left, right, out, width, height, ffmpeg):
    """Two pictures side by side in equal boxes, as one image."""
    fit = f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x18181a,setsar=1"
    subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-y", "-i", left, "-i", right, "-filter_complex",
                    f"[0]{fit},pad=iw+2:ih:0:0:color=0x18181a[l];[1]{fit},pad=iw+2:ih:2:0:color=0x18181a[r];[l][r]hstack", "-frames:v", "1", out], check=True)
    return out


def pair_items(pairs, width, tmp, ffmpeg, ffprobe):
    """[(left, right, label)] -> items for compose(), each pair one cell of 2 * width + 4."""
    height = cell_height([image_size(p, ffprobe) for pair in pairs for p in pair[:2]], width)
    return [(join(left, right, os.path.join(tmp, f"pair{i:04d}.png"), width, height, ffmpeg), label) for i, (left, right, label) in enumerate(pairs)]


def build(items, out, cols, thumb, height, per, gap, text, label_font=None):
    """items: [(image_path, label or None)]; a sheet without any label has no label strips."""
    outs = []
    pages = [items[i:i + per] for i in range(0, len(items), per)] or [[]]
    f = font(text, label_font)
    lab = text + 10 if any(label for _, label in items) else 0
    for pi, page in enumerate(pages):
        if not page:
            continue
        rows = (len(page) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * (thumb + gap) + gap, rows * (height + lab + gap) + gap), (24, 24, 26))
        d = ImageDraw.Draw(sheet)
        for i, (p, label) in enumerate(page):
            img = Image.open(p).convert("RGB")
            scale = min(thumb / img.width, height / img.height)
            img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.LANCZOS)
            x = gap + (i % cols) * (thumb + gap)
            y = gap + (i // cols) * (height + lab + gap)
            sheet.paste(img, (x + (thumb - img.width) // 2, y + lab + (height - img.height) // 2))
            if label:
                d.text((x + 4, y + 2), label, fill=(255, 214, 90), font=f)
        path = page_path(out, pi, len(pages))
        sheet.save(path)
        outs.append(path)
    return outs


def build_ffmpeg(items, out, cols, thumb, height, per, gap, text, ffmpeg, tmp, label_font=None):
    """The same grid without Pillow. Labels are also printed in reading order, the only copy when drawtext fails."""
    outs = []
    pages = [items[i:i + per] for i in range(0, len(items), per)]
    lab = text + 10 if any(label for _, label in items) else 0
    drawn = bool(lab)
    quoted = lambda path: "'" + str(path).replace("\\", "/").replace(":", "\\:") + "'"
    for pi, page in enumerate(pages):
        seq = os.path.join(tmp, f"page{pi:03d}")
        os.makedirs(seq)
        for i, (p, label) in enumerate(page):
            fit = (f"scale={thumb}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1,"
                   f"pad={thumb}:{height + lab}:(ow-iw)/2:{lab}+({height}-ih)/2:color=0x18181a")
            draw = ""
            if drawn and label:
                note = os.path.join(seq, "label.txt")
                with open(note, "w", encoding="utf-8") as stream:
                    stream.write(label)
                face = f"fontfile={quoted(os.path.abspath(label_font))}:" if label_font else ""
                draw = f",drawtext={face}textfile={quoted(note)}:expansion=none:x=4:y=4:fontsize={text}:fontcolor=0xffd65a"
            cell = [ffmpeg, "-v", "error", "-nostdin", "-y", "-i", p, "-frames:v", "1", "-vf"]
            target = os.path.join(seq, f"{i:06d}.png")
            if draw and subprocess.run([*cell, fit + draw, target], capture_output=True).returncode:
                drawn, draw = False, ""
            if not draw:
                subprocess.run([*cell, fit, target], check=True)
        rows = (len(page) + cols - 1) // cols
        path = page_path(out, pi, len(pages))
        subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-y", "-i", os.path.join(seq, "%06d.png"), "-vf",
                        f"tile={cols}x{rows}:padding={gap}:margin={gap}:color=0x18181a", "-frames:v", "1", path], check=True)
        if lab:
            print(f"{path} cells{'' if drawn else ' (labels not drawn)'}: " + " / ".join(label or "-" for _, label in page))
        outs.append(path)
    return outs


def compose(items, out, tmp, *, cols, thumb, per, ffmpeg, ffprobe, gap=GAP, label_font=None):
    if not items:
        raise SystemExit("no frames to put on a sheet")
    height = cell_height([image_size(p, ffprobe) for p, _ in items], thumb)
    text = 18 if thumb >= 400 else 13
    if Image is None:
        return build_ffmpeg(items, out, cols, thumb, height, per, gap, text, ffmpeg, tmp, label_font)
    return build(items, out, cols, thumb, height, per, gap, text, label_font)


@contextlib.contextmanager
def working_folder(out):
    # Working files stay in the project (beside the sheet) and are removed afterwards; no system temp folder.
    folder = os.path.dirname(os.path.abspath(out))
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, f".frames_{os.getpid()}")   # parallel sheets never mix
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def measured_cuts(video, ffmpeg, ffprobe):
    from motion_check import analyze_series, decode
    return analyze_series(**decode(video, ffmpeg=ffmpeg, ffprobe=ffprobe))["metrics"]["cut_times_s"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir")
    ap.add_argument("--video")
    ap.add_argument("--out", required=True)
    ap.add_argument("--every", type=float)
    ap.add_argument("--times")
    ap.add_argument("--around")
    ap.add_argument("--frames", type=int, default=3)
    ap.add_argument("--from", dest="start", type=float, default=0.0)
    ap.add_argument("--to", dest="end", type=float, default=0.0)
    ap.add_argument("--beats", action="store_true", help="one still per scene or authored cue of --timeline")
    ap.add_argument("--cuts", nargs="?", const="measured", help="before | after pairs at every measured cut, or at the given times")
    ap.add_argument("--story", type=int, nargs="?", const=12, help="this many evenly spaced frames, without any label (default 12)")
    ap.add_argument("--timeline")
    ap.add_argument("--cols", type=int)
    ap.add_argument("--thumb", type=int)
    ap.add_argument("--per", type=int)
    ap.add_argument("--label-font", help="explicit TTF/OTF for labels (default: the built-in font of Pillow or drawtext)")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--ffprobe", default="ffprobe")
    a = ap.parse_args()
    if not a.dir and not a.video:
        ap.error("give --dir or --video")
    if sum(bool(v) for v in (a.every, a.times, a.around, a.beats, a.cuts, a.story is not None)) > 1:
        ap.error("choose one of --every, --times, --around, --beats, --cuts and --story")
    if a.beats and not a.timeline:
        ap.error("--beats reads the beats from --timeline")
    if a.story is not None and not 2 <= a.story <= 60:
        ap.error("--story takes 2 to 60 frames")
    tl = json.load(open(a.timeline, encoding="utf-8")) if a.timeline and (a.beats or os.path.exists(a.timeline)) else None
    with working_folder(a.out) as tmp:
        pairs = None
        if a.dir:
            files = sorted(glob.glob(os.path.join(a.dir, "*.png")) + glob.glob(os.path.join(a.dir, "*.jpg")))
            items = []
            for p in files:
                m = re.search(r"t(\d+\.\d+)", os.path.basename(p))
                if m:
                    t = float(m.group(1))
                    items.append((p, f"{t:.2f}s {scene_at(tl, t)}".strip()))
                else:
                    items.append((p, os.path.basename(p)))
        else:
            clock, dur = probe(a.video, a.ffprobe)
            end = a.end or dur
            last = len(clock) - 1
            at = lambda t: frame_at(clock, t)
            if a.around:
                a.cols = a.cols or 2 * a.frames + 1
                a.per = a.per or a.cols * 6
                items_spec = []
                for t in [float(x) for x in a.around.split(",")]:
                    c = at(t)
                    for k in range(-a.frames, a.frames + 1):
                        items_spec.append((min(max(0, c + k), last), f"{t:.2f}s {'+' if k >= 0 else ''}{k}f"))
            elif a.cuts:
                cuts = measured_cuts(a.video, a.ffmpeg, a.ffprobe) if a.cuts == "measured" else [float(x) for x in a.cuts.split(",")]
                if not cuts:
                    raise SystemExit("no cut measured in this film; name the times with --cuts 3.0,6.1")
                pairs = []
                for t in cuts:
                    after = max(1, at(t))
                    scenes = " > ".join(dict.fromkeys(s for s in (scene_at(tl, clock[after - 1]), scene_at(tl, clock[after])) if s))
                    pairs.append((after - 1, after, f"cut {clock[after]:.2f}s  f{after - 1} | f{after}  {scenes}".strip()))
                items_spec = [(f, None) for pair in pairs for f in pair[:2]]
            elif a.beats:
                items_spec = [(at((start + stop) / 2), f"{name}  {start:.2f}-{stop:.2f}s") for name, start, stop in beats(tl, dur)]
            elif a.story is not None:
                items_spec = [(at((i + .5) * dur / a.story), None) for i in range(a.story)]
            else:
                if a.times:
                    ts = [float(x) for x in a.times.split(",")]
                else:
                    step = a.every or 1.0
                    ts, x = [], a.start
                    while x < end - .002:  # containers round frame times to a millisecond
                        ts.append(x)
                        x += step
                items_spec = [(f, f"{clock[f]:.2f}s f{f} {scene_at(tl, clock[f])}".strip()) for f in map(at, ts)]
            paths = extract(a.video, [f for f, _ in items_spec], tmp, a.ffmpeg)
            items = [(paths[f], lab) for f, lab in items_spec]
        if not items:
            raise SystemExit("no frames to put on a sheet")
        width, height = image_size(items[0][0], a.ffprobe)
        portrait = height > width
        thumb = a.thumb or (270 if portrait else 480)
        cols, per = a.cols or (6 if portrait else 4), a.per or 24
        gap = GAP
        if pairs:
            items = pair_items([(paths[b], paths[f], label) for b, f, label in pairs], thumb, tmp, a.ffmpeg, a.ffprobe)
            thumb, cols, per, gap = 2 * thumb + 4, a.cols or (3 if portrait else 2), a.per or 12, PAIR_GAP
        outs = compose(items, a.out, tmp, cols=cols, thumb=thumb, per=per, ffmpeg=a.ffmpeg, ffprobe=a.ffprobe, gap=gap, label_font=a.label_font)
    for o in outs:
        print(o)


if __name__ == "__main__":
    main()
