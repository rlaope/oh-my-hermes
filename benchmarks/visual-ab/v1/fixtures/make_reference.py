#!/usr/bin/env python3
"""Draw the reference clip for the remake task: 8 s, 1280x720, 30 fps, four shots.

Everything is drawn here from rectangles and discs, and the sound is a sine tone
per hit, so no third-party media is involved. The picture and sound are the same
on every run; the encoded bytes depend on the local FFmpeg build, which the plan
records.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import wave

WIDTH, HEIGHT, FPS, SECONDS = 1280, 720, 30, 8
SHOT = 2.0
RATE = 48000
PAPER, INK, ORANGE = (244, 239, 228), (32, 34, 46), (240, 120, 32)
#: (time in seconds, tone in Hz) of every hit.
HITS = ((.70, 220), (1.30, 220), (1.70, 220), (2.20, 262), (2.50, 294), (2.80, 330), (3.10, 392), (3.40, 440), (5.40, 131), (7.20, 523))


def ease(value: float) -> float:
    value = min(1., max(0., value))
    return 1 - (1 - value) ** 3


class Frame:
    def __init__(self, colour: tuple[int, int, int]) -> None:
        self.rows = [bytearray(bytes(colour) * WIDTH) for _ in range(HEIGHT)]

    def span(self, y: int, left: float, right: float, colour: tuple[int, int, int]) -> None:
        a, b = max(0, round(left)), min(WIDTH, round(right))
        if 0 <= y < HEIGHT and b > a:
            self.rows[y][a * 3:b * 3] = bytes(colour) * (b - a)

    def box(self, x: float, y: float, w: float, h: float, colour: tuple[int, int, int]) -> None:
        for row in range(max(0, round(y)), min(HEIGHT, round(y + h))):
            self.span(row, x, x + w, colour)

    def disc(self, x: float, y: float, r: float, colour: tuple[int, int, int]) -> None:
        for row in range(math.floor(y - r), math.ceil(y + r) + 1):
            half = r * r - (row - y) ** 2
            if half > 0:
                self.span(row, x - math.sqrt(half), x + math.sqrt(half), colour)


def bounce(t: float) -> float:
    """Height above the floor, 1 at the start, 0 at 0.70, 1.30 and 1.70 s."""
    for start, end, top in ((-.70, .70, 1.), (.70, 1.30, .45), (1.30, 1.70, .16)):
        if t < end:
            half = (end - start) / 2
            return top * (1 - ((t - start - half) / half) ** 2)
    return 0.


def draw(t: float) -> Frame:
    shot, local = int(t // SHOT), t % SHOT
    if shot == 0:
        frame = Frame(PAPER)
        frame.box(0, 580, WIDTH, HEIGHT - 580, INK)
        frame.disc(640, 520 - 400 * bounce(local), 60, ORANGE)
    elif shot == 1:
        frame = Frame(INK)
        for index, height in enumerate((180, 260, 340, 420, 500)):
            grown = height * ease((local - .2 - .3 * index) / .25)
            frame.box(240 + 170 * index, 620 - grown, 120, grown, ORANGE if index == 4 else PAPER)
    elif shot == 2:
        frame = Frame(PAPER)
        size = 120 + 1400 * ease((local - .8) / .6)
        x = 160 + 480 * ease(local / .8)
        frame.box(x - size / 2, 360 - size / 2, size, size, ORANGE)
    else:
        frame = Frame(ORANGE)
        radius = 260 * (1 - ease(local / 1.2))
        for index in range(12):
            angle = math.tau * index / 12 + local * .8
            frame.disc(640 + radius * math.cos(angle), 360 + radius * math.sin(angle), 22 + 38 * ease(local / 1.2), INK)
    return frame


def sound() -> bytes:
    samples = [0.] * (RATE * SECONDS)
    for at, tone in HITS:
        first = round(at * RATE)
        for index in range(min(round(.6 * RATE), len(samples) - first)):
            time = index / RATE
            samples[first + index] += .45 * min(1., time / .004) * math.exp(-time * 9) * math.sin(math.tau * tone * time)
    return b"".join(struct.pack("<h", round(32767 * max(-1., min(1., value)))) for value in samples)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        track = Path(scratch) / "hits.wav"
        with wave.open(str(track), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(RATE)
            output.writeframes(sound())
        encoder = subprocess.Popen(
            [args.ffmpeg, "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}",
             "-r", str(FPS), "-i", "pipe:0", "-i", str(track), "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "160k", "-map_metadata", "-1", "-fflags", "+bitexact", "-movflags", "+faststart", str(args.output)],
            stdin=subprocess.PIPE,
        )
        assert encoder.stdin is not None
        for index in range(FPS * SECONDS):
            encoder.stdin.write(b"".join(draw(index / FPS).rows))
        encoder.stdin.close()
        return encoder.wait()


if __name__ == "__main__":
    raise SystemExit(main())
