"""Film measurement, comparison, sound cues, review sheets and picture shape on clips with known answers."""
from __future__ import annotations

import array
import json
import math
import os
import random
import subprocess
import sys
import unittest

from test_show_reel_toolkit_defects import FFMPEG, FFPROBE, KIT, ToolCase, ffmpeg, load

SCRIPTS = KIT / "scripts"
X264 = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p")


def run(script, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True, timeout=180)


def stereo(values):
    return array.array("f", (v for value in values for v in (value, value)))


def decay(seconds, rate, start=0., pitch=180., gain=.8):
    return [gain * math.exp(-9 * (i / rate - start)) * math.sin(math.tau * pitch * (i / rate - start)) if i / rate >= start else 0. for i in range(round(seconds * rate))]


class FilmCase(ToolCase):
    # Three shots at 30 fps: cuts on frames 60 and 121. In the second a panel moves, fastest at 3.0 s.
    CUTS = (2.0, 121 / 30)

    def film(self, name="film.mp4", audio=None, extra=()):
        path = self.root / name
        shots = ("[0]setsar=1[a];[1][2]overlay=x='40+400/(1+exp(-14*(t-1)))':y=100:eval=frame,setsar=1[b];"
                 "[3]drawbox=x=100:y=100:w=200:h=80:c=0x303030:t=fill,setsar=1[c];[a][b][c]concat=n=3:v=1[v]")
        sound = ["-f", "lavfi", "-i", f"aevalsrc='{audio}':d=6:s=48000"] if audio else []
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2", "-f", "lavfi", "-i", "color=c=0x202428:s=640x360:r=30:d=2.0333333",
               "-f", "lavfi", "-i", "color=c=0xd0d0d8:s=160x120:r=30:d=2.0333333", "-f", "lavfi", "-i", "color=c=0xe8e0d0:s=640x360:r=30:d=2",
               *sound, "-filter_complex", shots, "-map", "[v]", *(["-map", "4:a", "-c:a", "aac"] if audio else []), *extra, *X264, path)
        return path

    def solid(self, name, colours, seconds=1, size="320x180"):
        """One flat colour after another."""
        path = self.root / name
        inputs = [v for c in colours for v in ("-f", "lavfi", "-i", f"color=c={c}:s={size}:r=30:d={seconds}")]
        ffmpeg(*inputs, "-filter_complex", "".join(f"[{i}]" for i in range(len(colours))) + f"concat=n={len(colours)}:v=1", *X264, path)
        return path

    def uneven(self, steady):
        """The same picture at a variable rate: most of its frames are gone between 0.2 and 1.9 s."""
        path = self.root / "uneven.mp4"
        ffmpeg("-i", steady, "-vf", "select='not(between(t,0.2,1.9)*mod(n,5))'", "-fps_mode", "vfr", *X264, path)
        return path

    def late(self, film):
        """The same frames in a Matroska file whose clock starts at 5 s."""
        path = self.root / "late.mkv"
        ffmpeg("-i", film, "-c", "copy", "-output_ts_offset", 5, path)
        return path

    def pixels(self, image):
        """(width, height, colour_at) of an image."""
        width, height = map(int, subprocess.run([str(FFPROBE), "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", str(image)],
                                                capture_output=True, text=True, check=True).stdout.strip().split("x"))
        raw = ffmpeg("-i", image, "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
        return width, height, lambda x, y: tuple(raw[3 * (y * width + x):3 * (y * width + x) + 3])

    def assertColour(self, actual, name):
        wanted = {"red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255), "white": (255, 255, 255)}[name]
        self.assertTrue(all(abs(a - b) < 30 for a, b in zip(actual, wanted)), (actual, name))


class CutTests(unittest.TestCase):
    def cuts(self, areas, lumas=None, fine=None, fps=30):
        return load("motion_check.py")["analyze_series"](areas, lumas or [100.] * (len(areas) + 1), fps=fps, fine=fine)["metrics"]["cut_times_s"]

    def test_an_isolated_change_is_a_cut_and_steady_motion_is_not(self):
        quiet = [.01] * 30
        self.assertEqual(self.cuts([*quiet, .5, *quiet]), [round(31 / 30, 3)])
        self.assertEqual(self.cuts([.3] * 60), [])
        self.assertEqual(self.cuts([*quiet, *[.8] * 12, *quiet]), [], "a whip pan is not twelve cuts")
        self.assertEqual(self.cuts([*[.2] * 30, .55, *[.2] * 30]), [], "a surge within fast motion does not stand out")

    def test_a_cut_between_dark_shots_shows_only_at_the_light_threshold(self):
        areas, fine = [0.] * 60, [.02] * 60
        fine[29] = .8
        self.assertEqual(self.cuts(areas, fine=fine), [1.])
        self.assertEqual(self.cuts(areas), [])
        fine[29] = .4
        self.assertEqual(self.cuts(areas, fine=fine), [])


class MeasureTests(FilmCase):
    # A pad all through, a hit on each cut, one late hit and a quiet tick.
    SOUND = ("0.05*sin(2*PI*220*t)+if(gte(t,2),0.5*exp(-9*(t-2))*sin(2*PI*90*(t-2)),0)+if(gte(t,4.0333),0.5*exp(-9*(t-4.0333))*sin(2*PI*90*(t-4.0333)),0)"
             "+if(gte(t,5),0.05*exp(-200*(t-5))*sin(2*PI*5000*(t-5)),0)")

    def measure(self, path):
        return load("film_measure.py")["measure"](path, ffmpeg=FFMPEG, ffprobe=FFPROBE)

    def test_known_cuts_motion_onsets_and_offsets(self):
        report = self.measure(self.film(audio=self.SOUND))
        self.assertEqual(report["cuts"]["times"], [round(t, 3) for t in self.CUTS])
        self.assertEqual([round(t, 1) for t in report["motion"]["peaks"]], [3.0])
        self.assertAlmostEqual(report["duration"], 181 / 30, places=2)
        onsets = report["audio"]["onsets"]
        self.assertEqual(len(onsets), 4, onsets)
        for heard, true in zip(onsets, (0, 2, 4.0333, 5)):
            self.assertAlmostEqual(heard, true, delta=.01)
        self.assertEqual(report["audio"]["cuts_with_onset_within_0.1s"], 2)
        self.assertLess(report["audio"]["median_onset_to_cut_s"], .01)
        # Movement stops well before the second cut and the last shot is a still.
        self.assertGreater(report["motion"]["still_stretches"][-1]["duration"], 1.8)
        series = report["over_time"]
        self.assertGreater(series["motion"][5], series["motion"][11])
        self.assertGreater(series["brightness"][10], 200)

    def test_a_late_track_is_heard_on_the_pictures_clock(self):
        path = self.root / "late.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4", "-itsoffset", "1.5", "-f", "lavfi", "-i", "sine=f=440:d=2:r=48000", *X264, "-c:a", "aac", path)
        self.assertAlmostEqual(self.measure(path)["audio"]["onsets"][0], 1.5, delta=.03)

    def test_noise_and_a_held_chord_do_not_make_onsets(self):
        for name, sound in (("pink", "anoisesrc=d=6:c=pink:a=0.5:seed=3:r=48000"), ("chord", "aevalsrc='0.15*(sin(2*PI*131*t)+sin(2*PI*196*t)+sin(2*PI*262*t)+sin(2*PI*263*t))':d=6:s=48000")):
            with self.subTest(name=name):
                path = self.root / f"{name}.mp4"
                ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=6", "-f", "lavfi", "-i", sound, *X264, "-c:a", "aac", path)
                self.assertLessEqual(len(self.measure(path)["audio"]["onsets"]), 1)

    def test_missing_and_silent_sound_are_reported_as_such(self):
        self.assertIsNone(self.measure(self.film())["audio"])
        silent = self.measure(self.film("silent.mp4", audio="0"))["audio"]
        self.assertIsNone(silent["lufs"])
        self.assertEqual(silent["onsets"], [])

    def test_dark_film_has_cuts_and_motion(self):
        path = self.root / "dark.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=0x0b0b0f:s=640x360:r=30:d=2", "-f", "lavfi", "-i", "color=c=0x18181c:s=300x200:r=30:d=2", "-f", "lavfi", "-i", "color=c=0x1c140e:s=640x360:r=30:d=1",
               "-filter_complex", "[0][1]overlay=x='20+120*t':y=60:eval=frame,setsar=1[a];[2]setsar=1[b];[a][b]concat=n=2:v=1", *X264, path)
        report = self.measure(path)
        self.assertEqual(report["cuts"]["times"], [2.0])
        self.assertGreater(report["motion"]["mean"], .01)
        self.assertLess(report["brightness"]["mean"], 30)

    def test_cli_writes_json_and_summary_and_refuses_a_non_film(self):
        done = run("film_measure.py", "measure", self.film(), "--out", self.root / "m.json", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("cuts at: 2.00, 4.03", done.stdout)
        self.assertEqual(json.loads((self.root / "m.json").read_text(encoding="utf-8"))["schema"], "omh_film_measure/v1")
        (self.root / "junk.mp4").write_bytes(b"not a video")
        refused = run("film_measure.py", "measure", self.root / "junk.mp4", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("HOLD", refused.stderr)


class CompareTests(FilmCase):
    def compare(self, left, right, frames=2):
        sheet = self.root / "sheet.png"
        sheet.unlink(missing_ok=True)
        done = run("film_measure.py", "compare", left, right, "--sheet", sheet, "--frames", frames, "--out", self.root / "c.json", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads((self.root / "c.json").read_text(encoding="utf-8")), sheet, done.stdout

    def test_differences_are_described_without_a_score(self):
        fast = self.solid("fast.mp4", ["red", "blue", "white", "green"], .5)
        slow = self.solid("slow.mp4", ["red", "blue"], 1)
        result, _, text = self.compare(slow, fast)
        rows = {row["measure"]: row for row in result["differences"]}
        self.assertEqual((rows["cuts per 10 s"]["reference"], rows["cuts per 10 s"]["candidate"], rows["cuts per 10 s"]["difference"]), (5, 15, 10))
        self.assertGreater(rows["mean brightness"]["difference"], 0)
        self.assertIsNone(rows["loudness"]["difference"])
        self.assertEqual(result["aligned_by"], "time")
        for word in ("score", "verdict", "PASS", "better", "worse"):
            self.assertNotIn(word, text)
            self.assertNotIn(f'"{word}"', json.dumps(result))

    def test_frames_pair_by_time_or_by_fraction(self):
        two = self.solid("two.mp4", ["red", "blue"], 1)
        long = self.solid("long.mp4", ["white", "green"], 3)
        result, sheet, _ = self.compare(two, long)
        self.assertEqual(result["aligned_by"], "fraction")
        width, height, at = self.pixels(sheet)
        # Two pair cells: reference left, candidate right; 0.5 s beside 1.5 s, then 1.5 s beside 4.5 s.
        for x, name in ((250, "red"), (750, "white"), (1250, "blue"), (1750, "green")):
            self.assertColour(at(x, height // 2 + 10), name)

    def test_a_variable_rate_film_pairs_the_frames_on_screen_at_each_time(self):
        steady = self.solid("steady.mp4", ["red", "blue", "white", "green"], 1)
        _, sheet, _ = self.compare(steady, self.uneven(steady), frames=4)
        _, height, at = self.pixels(sheet)
        # 2x2 pair cells at 0.5, 1.5, 2.5 and 3.5 s: both sides show the same colour.
        for cell, name in enumerate(("red", "blue", "white", "green")):
            x, y = 1000 * (cell % 2), height * (1 + 2 * (cell // 2)) // 4 + 10
            self.assertColour(at(x + 250, y), name)
            self.assertColour(at(x + 750, y), name)

    def test_each_frame_is_the_one_on_screen_at_its_sample_time(self):
        """The film is blue only within 0.1 s of each sample time, so a pair taken earlier or later is red."""
        def marked(name, length, times):
            path = self.root / name
            shown = "+".join(f"between(t,{t - .1},{t + .1})" for t in times)
            ffmpeg("-f", "lavfi", "-i", f"color=c=red:s=320x180:r=30:d={length}", "-vf", f"drawbox=c=blue:t=fill:enable='{shown}'", *X264, path)
            return path
        short = marked("short.mp4", 4, (1, 3))
        for other, aligned in ((marked("same.mp4", 4, (1, 3)), "time"), (marked("long.mp4", 8, (2, 6)), "fraction")):
            result, sheet, _ = self.compare(short, other)
            self.assertEqual(result["aligned_by"], aligned)
            _, height, at = self.pixels(sheet)
            for x in (250, 750, 1250, 1750):
                self.assertColour(at(x, height // 2 + 10), "blue")

    def test_a_late_start_does_not_move_the_pairs(self):
        steady = self.solid("steady.mp4", ["red", "blue", "white", "green"], 1)
        result, sheet, _ = self.compare(steady, self.late(steady), frames=4)
        self.assertEqual(result["aligned_by"], "time")
        _, height, at = self.pixels(sheet)
        for cell, name in enumerate(("red", "blue", "white", "green")):
            self.assertColour(at(1000 * (cell % 2) + 750, height * (1 + 2 * (cell // 2)) // 4 + 10), name)

    def test_films_of_different_shape_keep_their_proportions(self):
        wide, tall = self.solid("wide.mp4", ["red"], 1), self.solid("tall.mp4", ["blue"], 1, "180x320")
        _, sheet, _ = self.compare(wide, tall)
        _, height, at = self.pixels(sheet)
        middle = height // 2 + 10
        self.assertColour(at(250, middle), "red")
        self.assertColour(at(750, middle), "blue")
        self.assertLess(max(at(540, middle)), 40, "the tall film must be pillarboxed, not stretched")


class SheetTests(FilmCase):
    def sheet(self, *args):
        out = self.root / "sheet.png"
        out.unlink(missing_ok=True)
        done = run("contact_sheet.py", "--out", out, "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE, *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(list(self.root.glob(".frames_*")), [])
        return (*self.pixels(out), done.stdout)

    def test_one_still_per_beat(self):
        film = self.solid("f.mp4", ["red", "blue", "white"])
        for timeline in ({"scenes": [{"id": "a", "start": 0, "end": 1}, {"id": "b", "start": 1, "end": 2}, {"id": "c", "start": 2, "end": 3}], "cues": {"scene.a": 0}},
                         {"cues": {"a": 0, "b": 1, "c": 2, "bar1": .5, "music.hit1": 1.5}}):
            (self.root / "t.json").write_text(json.dumps(timeline), encoding="utf-8")
            width, height, at, _ = self.sheet("--video", film, "--beats", "--timeline", self.root / "t.json")
            for i, name in enumerate(("red", "blue", "white")):
                self.assertColour(at(244 + 484 * i, height // 2 + 10), name)
            self.assertLess(max(at(244 + 484 * 3, height // 2 + 10)), 40, "three beats, three stills")

    def test_cut_pairs_are_the_last_frame_before_and_the_first_after(self):
        film = self.solid("f.mp4", ["red", "blue", "white"])
        for cuts in (["--cuts"], ["--cuts", "1.0,2.0"]):
            _, height, at, text = self.sheet("--video", film, *cuts)
            for x, name in ((250, "red"), (750, "blue"), (1250, "blue"), (1750, "white")):
                self.assertColour(at(x, height // 2 + 10), name)
            self.assertLess(max(at(1010, height // 2)), 40, "pairs stand apart")

    def test_a_variable_rate_film_shows_the_frames_on_screen_at_each_time(self):
        film = self.uneven(self.solid("f.mp4", ["red", "blue", "white", "green"]))
        for cuts in (["--cuts"], ["--cuts", "1.0,2.0,3.0"]):
            _, height, at, _ = self.sheet("--video", film, *cuts, "--cols", 3)
            for i, (before, after) in enumerate((("red", "blue"), ("blue", "white"), ("white", "green"))):
                self.assertColour(at(1000 * i + 250, height // 2 + 10), before)
                self.assertColour(at(1000 * i + 750, height // 2 + 10), after)
        _, height, at, _ = self.sheet("--video", film, "--times", "0.5,1.5,2.5,3.5")
        for i, name in enumerate(("red", "blue", "white", "green")):
            self.assertColour(at(244 + 484 * i, height // 2 + 10), name)

    def test_a_film_that_starts_late_is_sampled_over_its_own_length(self):
        film = self.late(self.solid("f.mp4", ["red", "blue", "white", "green"]))
        (self.root / "t.json").write_text(json.dumps({"cues": {"a": 0, "b": 1, "c": 2, "d": 3}}), encoding="utf-8")
        for args in (["--story", 4], ["--beats", "--timeline", self.root / "t.json"], ["--every", 1]):
            width, height, at, _ = self.sheet("--video", film, *args)
            self.assertLess(height, 400, "four frames, one row")
            for i, name in enumerate(("red", "blue", "white", "green")):
                self.assertColour(at(244 + 484 * i, height // 2 + 10), name)

    def test_a_sparse_film_holds_its_frame_until_the_next_one(self):
        path = self.root / "sparse.mp4"
        ffmpeg("-i", self.solid("f.mp4", ["red", "blue"], 2), "-vf", "select='eq(n,0)+gte(n,60)'", "-fps_mode", "vfr", *X264, path)
        _, _, at, _ = self.sheet("--video", path, "--times", "1.8,2.0")
        self.assertColour(at(244, 150), "red")
        self.assertColour(at(728, 150), "blue")

    def test_a_frame_that_cannot_be_read_stops_the_sheet(self):
        film = self.solid("f.mp4", ["red"])
        with self.assertRaisesRegex(SystemExit, "999"):
            load("contact_sheet.py")["extract"](str(film), [3, 999], str(self.root), FFMPEG)

    def test_story_sheet_is_even_and_carries_no_words(self):
        film = self.solid("f.mp4", ["red", "blue", "white", "green"])
        width, height, at, text = self.sheet("--video", film, "--story", 4)
        self.assertEqual((width, height), (4 * 484 + 4, 270 + 8), "no label strip")
        for i, name in enumerate(("red", "blue", "white", "green")):
            self.assertColour(at(244 + 484 * i, 100), name)
        self.assertEqual(text.strip(), str(self.root / "sheet.png"))

    def test_frames_are_shown_as_a_player_shows_them(self):
        path = self.root / "wide.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=red:s=144x180:r=30:d=1", "-vf", "setsar=2", *X264, path)
        width, height, _, _ = self.sheet("--video", path, "--story", 2, "--cols", 2)
        self.assertEqual((width, height), (2 * 484 + 4, 300 + 8))

    def test_beats_without_a_timeline_and_two_modes_are_refused(self):
        film = self.solid("f.mp4", ["red"])
        for args in (["--beats"], ["--cuts", "--story"], ["--story", "1"]):
            self.assertEqual(run("contact_sheet.py", "--video", film, "--out", self.root / "x.png", *args).returncode, 2)


class OnsetTests(unittest.TestCase):
    RATE = 48000

    def test_onset_skips_the_silence_and_noise_before_the_sound(self):
        api = load("mix.py")
        for start in (0, .12, .5):
            with self.subTest(start=start):
                time, kind = api["clip_onset"](stereo(decay(1, self.RATE, start)), self.RATE)
                self.assertEqual(kind, "attack")
                self.assertAlmostEqual(time, start, delta=.002)
        riser = [.2 * (i / self.RATE) ** 2 * math.sin(i * i * .01) + d for i, d in enumerate(decay(1.5, self.RATE, 1, gain=.9))]
        self.assertAlmostEqual(api["clip_onset"](stereo(riser), self.RATE)[0], 1, delta=.01)

    def test_a_swell_has_a_soft_onset_and_silence_has_none(self):
        api = load("mix.py")
        swell = [.5 * math.sin(math.pi * i / self.RATE) ** 2 * math.sin(i * .3) for i in range(self.RATE)]
        self.assertEqual(api["clip_onset"](stereo(swell), self.RATE)[1], "soft")
        with self.assertRaises(ValueError):
            api["clip_onset"](stereo([0.] * 4800), self.RATE)


class CueTests(FilmCase):
    TIMELINE = {"duration": 6, "fps": 30, "scenes": [{"id": "a", "start": 0, "end": 2}, {"id": "b", "start": 2, "end": 4}, {"id": "c", "start": 4, "end": 6}],
                "cues": {"scene.a": 0, "panel": 3.0, "bar1": 0, "line.x": 1.0}, "sfx": [{"name": "hit", "file": "sfx/hit.wav", "t": 2.0, "gain_db": -3, "align": "onset"}]}
    ANSWERS = {"scene.a": {"silence": "cold open"}, "scene.c": {"file": "sfx/hit.wav", "gain_db": 0}, "panel": {"file": "sfx/tick.wav", "gain_db": 0}}

    def setUp(self):
        super().setUp()
        api = load("mix.py")
        (self.root / "sfx").mkdir()
        api["write_wav"](self.root / "sfx/hit.wav", stereo(decay(1, 48000, .12)), 48000)
        api["write_wav"](self.root / "sfx/tick.wav", stereo(decay(.2, 48000, .03, 2600)), 48000)
        api["write_wav"](self.root / "bed.wav", stereo([.05 * math.sin(i * .02) for i in range(6 * 48000)]), 48000)
        self.write("timeline.json", self.TIMELINE)

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value), encoding="utf-8")

    def cues(self, answers=None, *args):
        if answers is not None:
            self.write("sounds.json", answers)
            args = ("--sounds", self.root / "sounds.json", *args)
        done = run("sound_cues.py", self.root / "timeline.json", "--check", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE, *args)
        listed = self.root / "sound_cues.json"
        return done, json.loads(listed.read_text(encoding="utf-8")) if listed.is_file() else None

    def test_unanswered_events_fail_the_check_and_the_mix(self):
        done, listed = self.cues()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual([(r["event"], r["status"]) for r in listed["cues"]], [("scene.a", "unresolved"), ("scene.b", "sound"), ("panel", "unresolved"), ("scene.c", "unresolved")])
        self.write("mix.json", {"duration": 6, "mode": "music-only", "music": {"file": "bed.wav"}, "cue_list": "sound_cues.json"})
        refused = run("mix.py", self.root / "mix.json", "--out", self.root / "mix.wav", "--no-normalize")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("panel at 3.0", refused.stderr)
        self.assertFalse((self.root / "mix.wav").exists())

    def test_answered_list_puts_each_onset_on_the_measured_picture_event(self):
        film = self.film()
        done, listed = self.cues(self.ANSWERS, "--video", film)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        rows = {r["event"]: r for r in listed["cues"]}
        self.assertEqual(len(rows), 4, "measured cuts and the panel's surge belong to planned events")
        self.assertEqual((rows["scene.c"]["planned"], rows["scene.c"]["time"]), (4, 4.033))
        self.assertEqual(rows["scene.a"]["status"], "silence")
        self.assertAlmostEqual(rows["scene.b"]["onset_in_file_s"], .12, delta=.002)
        self.write("mix.json", {"duration": 6, "mode": "music-only", "music": {"file": "bed.wav"}, "cue_list": "sound_cues.json"})
        mixed = run("mix.py", self.root / "mix.json", "--out", self.root / "mix.wav", "--ffmpeg", FFMPEG)
        self.assertEqual(mixed.returncode, 0, mixed.stderr)
        self.assertEqual([p["event"] for p in json.loads(mixed.stdout)["placements"]], ["scene.b", "panel", "scene.c"])
        final = self.root / "final.mp4"
        ffmpeg("-i", film, "-i", self.root / "mix.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", final)
        heard = load("film_measure.py")["measure"](final, ffmpeg=FFMPEG, ffprobe=FFPROBE)["audio"]["onsets"]
        for event in (2, 3, 4.033):
            self.assertLess(min(abs(t - event) for t in heard), .012, heard)

    def mix(self, spec, *args):
        self.write("mix.json", {"duration": 6, **spec})
        for old in (*self.root.glob("mix*.wav"), *self.root.glob("mix.receipt.json")):
            old.unlink()
        return run("mix.py", self.root / "mix.json", "--out", self.root / "mix.wav", "--ffmpeg", FFMPEG, *args)

    def test_effects_without_music_are_mixed_and_pass_qa_under_one_mode_name(self):
        self.cues(self.ANSWERS)
        mixed = self.mix({"mode": "effects", "cue_list": "sound_cues.json"})
        self.assertEqual(mixed.returncode, 0, mixed.stderr)
        self.assertEqual([p["event"] for p in json.loads(mixed.stdout)["placements"]], ["scene.b", "panel", "scene.c"])
        final = self.root / "final.mp4"
        ffmpeg("-i", self.film(), "-i", self.root / "mix.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", final)
        done = run("qa_check.py", final, "--audio-mode", "effects", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE)
        report = json.loads(done.stdout)
        self.assertEqual([c for c in report["checks"] if c["status"] != "PASS"], [], "rest before the first effect is authored")
        self.assertEqual(report["audio_mode"], "effects")

    def test_effects_mode_refuses_other_tracks_and_an_empty_request(self):
        hit = [{"file": "sfx/hit.wav", "at": 1}]
        for spec, said in (({"sfx": hit, "music": {"file": "bed.wav"}}, "contradicts"), ({"sfx": hit, "narration": {"file": "bed.wav"}}, "contradicts"), ({}, "requires")):
            refused = self.mix({"mode": "effects", **spec})
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn(said, refused.stderr)
        self.assertIn("requires music", self.mix({"mode": "music-only", "sfx": hit}).stderr)

    def test_an_sfx_row_lands_by_its_onset_unless_told_otherwise(self):
        row = {"file": "sfx/hit.wav", "at": 2}
        for extra, start in (({}, 1.88), ({"align": "start"}, 2.)):
            done = self.mix({"mode": "effects", "sfx": [{**row, **extra}]}, "--no-normalize")
            self.assertAlmostEqual(json.loads(done.stdout)["placements"][0]["file_start_s"], start, delta=.003)

    def test_a_list_from_another_timeline_is_refused(self):
        self.cues(self.ANSWERS)
        spec = {"mode": "effects", "cue_list": "sound_cues.json"}
        self.assertEqual(self.mix(spec, "--no-normalize").returncode, 0)
        self.write("timeline.json", {**self.TIMELINE, "cues": {**self.TIMELINE["cues"], "panel": 5.0}})
        refused = self.mix(spec, "--no-normalize")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("rerun sound_cues.py", refused.stderr)
        self.assertFalse((self.root / "mix.wav").exists())
        self.cues(self.ANSWERS)
        self.assertEqual(self.mix(spec, "--no-normalize").returncode, 0)

    def test_an_effect_in_both_the_list_and_sfx_is_refused(self):
        self.cues(self.ANSWERS)
        spec = {"mode": "effects", "cue_list": "sound_cues.json", "sfx": [{"file": "sfx/hit.wav", "at": 2.0}]}
        refused = self.mix(spec, "--no-normalize")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("sfx/hit.wav at 2.0", refused.stderr)
        for other in ({"file": "sfx/tick.wav", "at": 2.0}, {"file": "sfx/hit.wav", "at": 5.0}):
            done = self.mix({**spec, "sfx": [other]}, "--no-normalize")
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_two_answers_for_one_moment_keep_both_sounds(self):
        self.write("timeline.json", {"duration": 6, "fps": 30, "cues": {"impact": 3, "swipe": 3}})
        hit, tick = {"file": "sfx/hit.wav"}, {"file": "sfx/tick.wav"}
        for answers in ({"impact": hit, "swipe": tick}, {"swipe": tick, "impact": hit}):
            done, listed = self.cues(answers)
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertEqual([(r["event"], r["time"], r["file"]) for r in listed["cues"]], [("impact", 3, "sfx/hit.wav"), ("swipe", 3, "sfx/tick.wav")])
        _, listed = self.cues({"swipe": tick})
        self.assertEqual(len(listed["cues"]), 1, "one answer still covers the moment")

    def test_an_answer_keeps_the_sound_the_script_placed_there(self):
        done, listed = self.cues({**self.ANSWERS, "scene.b": {"file": "sfx/tick.wav"}})
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual([(r["event"], r["file"]) for r in listed["cues"] if r["time"] == 2], [("scene.b", "sfx/tick.wav"), ("sfx.hit", "sfx/hit.wav")])
        _, listed = self.cues({**self.ANSWERS, "sfx.hit": {"file": "sfx/tick.wav"}})
        self.assertEqual([r["file"] for r in listed["cues"] if r["time"] == 2], ["sfx/tick.wav"], "naming the placed sound replaces it")

    def test_a_silence_beside_a_placed_sound_is_a_problem(self):
        silent = {**self.ANSWERS, "scene.b": {"silence": "breath"}}
        done, listed = self.cues(silent)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertEqual([p["event"] for p in listed["problems"]], ["sfx.hit"])
        self.assertIn("PROBLEM sfx.hit: sfx/hit.wav: scene.b is marked silent", done.stdout)
        refused = self.mix({"mode": "effects", "cue_list": "sound_cues.json"}, "--no-normalize")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("sfx.hit", refused.stderr)
        for answer in ({"silence": "breath"}, None):
            answers = {**silent, "sfx.hit": answer} if answer else self.ANSWERS
            done, _ = self.cues(answers)
            self.assertEqual(done.returncode, 0, done.stdout)
        # Two declared moments close together are answered apart.
        self.write("timeline.json", {"duration": 6, "fps": 30, "cues": {"one": 3, "two": 3.05}})
        done, _ = self.cues({"one": {"silence": "breath"}, "two": {"file": "sfx/hit.wav"}})
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_muting_one_placed_sound_leaves_the_others_of_that_moment(self):
        hits = [{"name": n, "file": f"sfx/{n}.wav", "t": 3.0, "gain_db": -3, "align": "onset"} for n in ("hit", "tick")]
        muted = {"silence": "too busy"}
        # The first sound sits on the scene, the second has its own row; either may be the muted one.
        for scenes in ([{"id": "b", "start": 3, "end": 6}], []):
            self.write("timeline.json", {"duration": 6, "fps": 30, "scenes": scenes, "sfx": hits})
            for quiet, heard in (("sfx.tick", "sfx/hit.wav"), ("sfx.hit", "sfx/tick.wav")):
                with self.subTest(scenes=len(scenes), quiet=quiet):
                    done, _ = self.cues({quiet: muted})
                    self.assertEqual(done.returncode, 0, done.stdout)
                    mixed = self.mix({"mode": "effects", "cue_list": "sound_cues.json"}, "--no-normalize")
                    self.assertEqual([p["file"] for p in json.loads(mixed.stdout)["placements"]], [heard])
        self.write("timeline.json", {"duration": 6, "fps": 30, "scenes": [{"id": "b", "start": 3, "end": 6}], "sfx": hits})
        done, listed = self.cues({"scene.b": muted, "sfx.tick": muted})
        self.assertEqual((done.returncode, [p["event"] for p in listed["problems"]]), (1, ["sfx.hit"]), "the silent scene still objects")

    def finish(self, video, name="film", tool=FFMPEG):
        return run("finish.py", "--video", video, "--audio", self.root / "mix.wav", "--name", name, "--outdir", self.root / "out", "--ffmpeg", tool, "--ffprobe", FFPROBE)

    def snaps(self):
        """An effects mix whose noise AAC pushes over the peak limit."""
        noise = random.Random(7)
        snap = [noise.uniform(-.5, .5) * math.exp(-40 * i / 48000) for i in range(3840)]
        load("mix.py")["write_wav"](self.root / "sfx/snap.wav", stereo(snap), 48000)
        self.assertEqual(self.mix({"mode": "effects", "sfx": [{"file": "sfx/snap.wav", "at": t} for t in (2, 5)]}).returncode, 0)

    def tool(self, body):
        """FFmpeg behind a script that may change or refuse a call; ``args`` is the command line."""
        if os.name == "nt":
            self.skipTest("the stand-in is a script with an interpreter line")
        path = self.root / "ffmpeg-stand-in"
        path.write_text(f"#!{sys.executable}\nimport os, sys\nfrom pathlib import Path\nargs = sys.argv[1:]\n{body}\nos.execv({str(FFMPEG)!r}, [{str(FFMPEG)!r}, *args])\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_a_failed_encode_leaves_the_name_free(self):
        self.snaps()
        film, out = self.film(), self.root / "out"
        for name, call in (("master", '"320k" in args and "-af" not in args'), ("correction", '"320k" in args and "-af" in args'), ("share", '"libx264" in args'), ("poster", '"-frames:v" in args')):
            with self.subTest(encode=name):
                done = self.finish(film, tool=self.tool(f"if {call}:\n    Path(args[-1]).write_bytes(b'half')\n    sys.exit('disk full')"))
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("disk full", done.stderr)
                self.assertEqual(list(out.iterdir()), [])
        self.assertNotIn("delivery", json.loads((self.root / "mix.receipt.json").read_text(encoding="utf-8")))
        self.assertEqual(self.finish(film).returncode, 0, "the same name works again")

    def test_a_master_that_stays_over_the_peak_is_not_delivered(self):
        self.snaps()
        deaf = self.tool("if '320k' in args and '-af' in args:\n    i = args.index('-af')\n    del args[i:i + 2]")
        done = self.finish(self.film(), tool=deaf)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("HOLD: film.mp4 still peaks at", done.stderr)
        self.assertEqual(list((self.root / "out").iterdir()), [])

    @unittest.skipIf(getattr(os, "geteuid", lambda: 0)() == 0, "a read-only folder does not stop this user")
    def test_a_receipt_that_cannot_be_updated_is_only_a_warning(self):
        self.snaps()
        (self.root / "audio").mkdir()
        for name in ("mix.wav", "mix.receipt.json"):
            (self.root / name).rename(self.root / "audio" / name)
        film = self.film()
        (self.root / "audio").chmod(0o555)
        self.addCleanup((self.root / "audio").chmod, 0o755)
        done = run("finish.py", "--video", film, "--audio", self.root / "audio/mix.wav", "--name", "film", "--outdir", self.root / "out", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertRegex(done.stderr, r"WARNING: .*mix.receipt.json not updated .*audio_gain_db -\d")
        self.assertEqual(sorted(p.name for p in (self.root / "out").iterdir()), ["film.mp4", "film_poster.jpg", "film_share.mp4"])

    def test_a_master_that_encoding_pushed_over_the_peak_is_lowered(self):
        self.snaps()
        before = json.loads((self.root / "mix.receipt.json").read_text(encoding="utf-8"))
        film = self.film()
        done = self.finish(film)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        receipt = json.loads((self.root / "mix.receipt.json").read_text(encoding="utf-8"))
        gain = receipt.pop("delivery")["film.mp4"]["audio_gain_db"]
        self.assertTrue(-4 < gain < 0, gain)
        self.assertEqual(receipt, before)
        self.assertEqual(sorted(p.name for p in (self.root / "out").iterdir()), ["film.mp4", "film_poster.jpg", "film_share.mp4"])
        self.assertEqual(self.finish(film, "again").returncode, 0, "the updated receipt still belongs to the mix")

    def test_a_receipt_that_cannot_be_used_stops_before_any_output(self):
        self.mix({"mode": "effects", "sfx": [{"file": "sfx/hit.wav", "at": 2}]})
        film = self.film()
        for text in ("[]", "{", '{"mode": ', "[" * 200_000, "1" * 5_000):
            (self.root / "mix.receipt.json").write_text(text, encoding="utf-8")
            done = self.finish(film)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("mix.receipt.json is not a mix.py receipt", done.stderr)
            self.assertNotIn("Traceback", done.stderr)
            self.assertFalse((self.root / "out").exists())

    def test_effects_are_levelled_by_true_peak_through_delivery(self):
        api = load("mix.py")
        click = [.2 * math.exp(-400 * i / 48000) * math.sin(math.tau * 2500 * i / 48000) for i in range(2400)]
        api["write_wav"](self.root / "sfx/click.wav", stereo(click), 48000)
        clicks = [{"file": "sfx/click.wav", "at": t} for t in (2, 5)]
        mixed = self.mix({"mode": "effects", "sfx": clicks})
        self.assertEqual(mixed.returncode, 0, mixed.stderr)
        report = json.loads(mixed.stdout)
        self.assertAlmostEqual(report["loudness"]["input_tp"], -1.5, delta=.2)
        self.assertLess(report["loudness"]["input_i"], -16, "too short for the music target")
        film = self.film()
        def finish(name):
            return run("finish.py", "--video", film, "--audio", self.root / "mix.wav", "--name", name, "--outdir", self.root / "out", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE)
        done = finish("effects")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        inspect = load("qa_check.py")["inspect"]
        checked = lambda mode: inspect(self.root / "out/effects.mp4", audio_mode=mode, ffmpeg=FFMPEG, ffprobe=FFPROBE, policy={"lufs": -14, "true_peak": -.9})
        report = checked("effects")
        self.assertEqual([c for c in report["checks"] if c["status"] != "PASS"], [])
        self.assertTrue(any("lufs" in line for line in report["limitations"]), report["limitations"])
        self.assertIn("lufs outside +/-1", [c["name"] for c in checked("music-only")["checks"]])
        # The same quiet file without its effects receipt is held to the music target.
        (self.root / "mix.receipt.json").unlink()
        self.assertIn("FAIL loudness", finish("unknown").stdout)
        refused = self.mix({"mode": "effects", "sfx": clicks}, "--target-lufs", -20)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("--target-lufs", refused.stderr)

    def test_the_converted_wav_is_preferred_to_the_mp3_beside_it(self):
        (self.root / "audio/sfx").mkdir(parents=True)
        for name in ("paper.mp3", "paper.wav", "only.mp3"):
            (self.root / "audio/sfx" / name).write_bytes(b"x")
        self.write("script.json", {"duration": 6, "fps": 30, "lines": [], "scenes": [], "sfx": [{"name": n, "at": 1} for n in ("paper", "only", "none")]})
        done = run("timeline.py", self.root / "script.json")
        rows = json.loads((self.root / "timeline.json").read_text(encoding="utf-8"))["sfx"]
        self.assertEqual([r["file"] for r in rows], ["audio/sfx/paper.wav", "audio/sfx/only.mp3", "audio/sfx/none.mp3"], done.stdout + done.stderr)

    def undeclared(self, answers):
        """A one-scene timeline over a film with two cuts and a surge nobody declared; returns check and mix."""
        self.write("timeline.json", {"duration": 6, "fps": 30, "scenes": [{"id": "a", "start": 0, "end": 6}]})
        done, listed = self.cues(answers, "--video", self.film())
        self.write("mix.json", {"duration": 6, "mode": "music-only", "music": {"file": "bed.wav"}, "cue_list": "sound_cues.json"})
        for old in self.root.glob("mix*.wav"):
            old.unlink()
        (self.root / "mix.receipt.json").unlink(missing_ok=True)
        return done, {r["event"]: r for r in listed["cues"]}, run("mix.py", self.root / "mix.json", "--out", self.root / "mix.wav", "--no-normalize")

    def test_measured_points_are_suggestions_that_need_no_answer(self):
        done, rows, mixed = self.undeclared({"scene.a": {"silence": "open"}})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual({n for n, r in rows.items() if r["status"] == "suggested"}, {"cut@2.00", "motion@2.98", "cut@4.03"})
        self.assertIn("1 events, 0 unresolved, 3 suggested", done.stdout)
        self.assertEqual(mixed.returncode, 0, mixed.stderr)
        self.assertEqual(json.loads(mixed.stdout)["placements"], [])

    def test_a_declared_event_still_fails_beside_suggestions(self):
        done, rows, mixed = self.undeclared({})
        self.assertEqual(done.returncode, 1)
        self.assertEqual([n for n, r in rows.items() if r["status"] == "unresolved"], ["scene.a"])
        self.assertNotEqual(mixed.returncode, 0)
        self.assertIn("scene.a at 0", mixed.stderr)
        self.assertNotIn("cut@", mixed.stderr)

    def test_an_answer_adopts_a_suggestion(self):
        # The name is from the previous render; the cut has moved by a frame since.
        done, rows, mixed = self.undeclared({"scene.a": {"silence": "open"}, "cut@2.03": {"file": "sfx/hit.wav"}})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((rows["cut@2.00"]["status"], rows["cut@4.03"]["status"]), ("sound", "suggested"))
        self.assertEqual([(p["event"], p["at"]) for p in json.loads(mixed.stdout)["placements"]], [("cut@2.00", 2.0)])
        # An adopted cut that is gone is reported, not dropped.
        self.assertEqual(self.undeclared({"scene.a": {"silence": "open"}, "cut@3.40": {"file": "sfx/hit.wav"}})[0].returncode, 1)

    def test_bad_answers_files_and_films_fail(self):
        ffmpeg("-f", "lavfi", "-i", "sine=f=900:d=0.2:r=44100", self.root / "sfx/mono.wav")
        for answers, message in (({**self.ANSWERS, "scene.gone": {"silence": "x"}}, "no such event"),
                                 ({**self.ANSWERS, "panel": {"file": "sfx/absent.wav"}}, "missing file"),
                                 ({**self.ANSWERS, "panel": {"file": "sfx/mono.wav"}}, "convert it: ffmpeg"),
                                 ({**self.ANSWERS, "panel": {"silence": " "}}, "needs a reason"),
                                 ({**self.ANSWERS, "panel": {}}, "needs either file"),
                                 ({**self.ANSWERS, "panel": {"file": "../outside.wav"}}, "unsafe local audio path")):
            with self.subTest(message=message):
                done, _ = self.cues(answers)
                self.assertEqual(done.returncode, 1)
                self.assertIn(message, done.stdout + done.stderr)
        done, _ = self.cues(self.ANSWERS, "--video", self.solid("other.mp4", ["red"], 2))
        self.assertIn("render this timeline first", done.stderr)


class PictureShapeTests(FilmCase):
    def shape(self, path, aspect):
        report = load("qa_check.py")["inspect"](path, audio_mode="muted", ffmpeg=FFMPEG, ffprobe=FFPROBE, policy={"aspect": aspect})
        return report["verdict"], next((c for c in report["checks"] if c["name"] == "aspect"), report["checks"][-1])

    def test_shape_is_what_a_player_shows(self):
        source = "testsrc2=s={}:r=30:d=1"
        plain = self.clip("plain.mp4", source.format("640x360"))
        turned = self.root / "turned.mp4"
        ffmpeg("-display_rotation", "90", "-i", plain, "-c", "copy", turned)
        squeezed = self.clip("squeezed.mp4", source.format("480x360"), vf="setsar=4/3")
        stretched = self.clip("stretched.mp4", source.format("640x360"), vf="setsar=4/3")
        near = self.clip("near.mp4", source.format("854x480"))
        for path, aspect, verdict in ((plain, "16:9", "PASS"), (plain, "youtube", "PASS"), (plain, "reels", "REVISE"), (turned, "9:16", "PASS"), (turned, "16:9", "REVISE"),
                                      (squeezed, "16:9", "PASS"), (squeezed, "4:3", "REVISE"), (stretched, "16:9", "REVISE"), (near, "16:9", "PASS"),
                                      (self.clip("feed.mp4", source.format("432x540")), "4:5", "PASS"), (self.clip("square.mp4", source.format("360x360")), "4:5", "REVISE")):
            with self.subTest(path=path.name, aspect=aspect):
                self.assertEqual(self.shape(path, aspect)[0], verdict)
        fault = self.shape(turned, "16:9")[1]
        self.assertEqual((fault["shown"], fault["coded"], fault["status"]), ("360x640", "640x360", "REVISE"))
        self.assertEqual(self.shape(plain, "cinema")[0], "HOLD")

    def test_cli_takes_the_shape(self):
        path = self.clip("plain.mp4", "testsrc2=s=640x360:r=30:d=1")
        for aspect, code in (("16:9", 0), ("shorts", 1)):
            self.assertEqual(run("qa_check.py", path, "--audio-mode", "muted", "--aspect", aspect, "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE).returncode, code)


class HiddenHoleTests(FilmCase):
    BARS = "testsrc2=s=640x360:r=30:d=4"

    def check(self, path):
        report = load("qa_check.py")["inspect"](path, audio_mode="muted", ffmpeg=FFMPEG, ffprobe=FFPROBE)
        return report["verdict"], [c for c in report["checks"] if c["status"] != "PASS"]

    def test_holes_under_grain_and_near_black_holes_are_timed(self):
        for name, colour, last, chain in (("grain", "black", 74, ",noise=alls=25:allf=t"), ("near", "0x080808", 59, "")):
            with self.subTest(name=name):
                verdict, faults = self.check(self.clip(f"{name}.mp4", self.BARS, vf=f"drawbox=c={colour}:t=fill:enable='between(n,45,{last})'{chain}"))
                self.assertEqual(verdict, "REVISE")
                self.assertEqual([f["name"] for f in faults], ["black_stretch"])
                self.assertAlmostEqual(faults[0]["start"], 1.5, delta=.07)
                self.assertAlmostEqual(faults[0]["end"], (last + 1) / 30, delta=.07)

    def test_dark_moving_pictures_stay_clean(self):
        for name, stage, panel, size, x in (("panel", "0x0b0b0f", "0x18181c", "700x400", "300+200*t"), ("near", "0x080808", "0x101012", "700x400", "300+200*t"),
                                            ("still-line", "black", "0x505050", "900x2", "300"), ("small-mark", "black", "white", "12x12", "100+1700*mod(t,1)")):
            with self.subTest(name=name):
                path = self.root / f"{name}.mp4"
                ffmpeg("-f", "lavfi", "-i", f"color=c={stage}:s=1920x1080:r=30:d=2", "-f", "lavfi", "-i", f"color=c={panel}:s={size}:r=30:d=2",
                       "-filter_complex", f"[0][1]overlay=x='{x}':y=300:eval=frame", *X264, path)
                self.assertEqual(self.check(path), ("PASS", []))
        self.assertEqual(self.check(self.clip("stage.mp4", self.BARS, vf="drawbox=c=0x0a0a0a:t=fill:enable='between(n,45,74)'")), ("PASS", []))

    def test_a_still_star_field_is_a_picture(self):
        # Stars through a whole film, faint ones, then bright ones between two scenes.
        for level, scenes in ((220, ""), (110, ""), (220, "testsrc2=s=1920x1080:r=30:d=1,setsar=1,format=yuv420p")):
            with self.subTest(level=level):
                stars = self.root / f"stars{level}{len(scenes)}.mp4"
                field = f"nullsrc=s=1920x1080:r=30:d=2,geq=lum='if(lt(random(1),0.0002),{level},16)':cb=128:cr=128,select=eq(n\\,0),loop=59:1:0,setpts=N/30/TB,setsar=1,format=yuv420p"
                graph = f"{scenes}[a];{field}[b];{scenes}[c];[a][b][c]concat=n=3[v]" if scenes else f"{field}[v]"
                ffmpeg("-filter_complex", graph, "-map", "[v]", "-r", 30, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", stars)
                self.assertEqual(self.check(stars), ("PASS", []))

    def test_a_wholly_black_film_never_passes(self):
        for name, colour, grain in (("plain", "black", "null"), ("grain", "black", "noise=alls=20:allf=t"), ("near", "0x090909", "null")):
            with self.subTest(name=name):
                path = self.root / f"{name}.mp4"
                ffmpeg("-f", "lavfi", "-i", f"color=c={colour}:s=1920x1080:r=30:d=2", "-vf", grain, *X264, path)
                verdict, faults = self.check(path)
                self.assertEqual((verdict, [f["name"] for f in faults]), ("REVISE", ["all_black"]))


class SilenceTests(FilmCase):
    def test_short_sounds_apart_leave_separate_silences(self):
        film = self.film(audio="if(between(mod(t,1.5),0.6,0.66),0.7*sin(2*PI*700*t),0)")
        report = json.loads(run("qa_check.py", film, "--audio-mode", "music-only", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE).stdout)
        self.assertEqual([c["name"] for c in report["checks"] if "silence" in c["name"]], [])
        self.assertEqual([round(r["start"], 1) for r in report["measurements"]["silences"]], [0, .7, 2.2, 3.7, 5.2])


if __name__ == "__main__":
    unittest.main()
