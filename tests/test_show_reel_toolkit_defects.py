"""Faulty films, slow motion, page colours and mix loudness, measured with the host FFmpeg."""
from __future__ import annotations

import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

KIT = Path(__file__).resolve().parents[1] / "src/skills/show_reel_toolkit"
FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")


def load(name):
    path = KIT / "scripts" / name
    sys.path.insert(0, str(path.parent))
    try:
        return runpy.run_path(str(path))
    finally:
        sys.path.pop(0)


def ffmpeg(*args, stdin=None):
    return subprocess.run([str(FFMPEG), "-v", "error", "-nostdin", "-y", *map(str, args)] if stdin is None else
                          [str(FFMPEG), "-v", "error", "-y", *map(str, args)], input=stdin, capture_output=True, check=True, timeout=120).stdout


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg and ffprobe required")
class ToolCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()

    def clip(self, name, source, *, vf="null", audio=None):
        path = self.root / name
        sound = ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={audio}", "-c:a", "aac"] if audio else []
        ffmpeg("-f", "lavfi", "-i", source, *sound, "-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", path)
        return path


class PictureAndLengthTests(ToolCase):
    BARS = "testsrc2=s=320x180:r=30:d=6"

    def check(self, path, mode="muted", policy=None):
        report = load("qa_check.py")["inspect"](path, audio_mode=mode, ffmpeg=FFMPEG, ffprobe=FFPROBE, policy=policy)
        return report, {c["name"]: c for c in report["checks"] if c["status"] != "PASS"}

    def black(self, start, end, colour="black"):
        return f"drawbox=c={colour}:t=fill:enable='between(n,{start},{end - 1})'"

    def test_all_black_film_never_passes_even_when_declared(self):
        path = self.clip("black.mp4", "color=c=black:s=320x180:r=30:d=6")
        report, faults = self.check(path, policy={"black_beats": [{"start": 0, "end": 6, "reason": "mood"}]})
        self.assertEqual(report["verdict"], "REVISE")
        self.assertIn("all_black", faults)

    def test_black_stretch_inside_film_is_timed_and_can_be_declared(self):
        path = self.clip("hole.mp4", self.BARS, vf=self.black(90, 110))
        report, faults = self.check(path)
        self.assertEqual(report["verdict"], "REVISE")
        self.assertAlmostEqual(faults["black_stretch"]["start"], 3, places=2)
        self.assertAlmostEqual(faults["black_stretch"]["end"], 110 / 30, places=2)
        report, _ = self.check(path, policy={"black_beats": [{"start": 3, "end": 3.67, "reason": "held breath before the drop"}]})
        self.assertEqual(report["verdict"], "PASS", report["checks"])
        self.assertEqual(len(report["measurements"]["black_stretches"]), 1)
        report, _ = self.check(path, policy={"black_beats": [{"start": 3, "end": 3.67, "reason": " "}]})
        self.assertEqual(report["verdict"], "HOLD")

    def test_edge_fades_pass_until_they_are_dead_air(self):
        report, _ = self.check(self.clip("fade.mp4", self.BARS, vf="fade=in:0:20,fade=out:155:15"))
        self.assertEqual(report["verdict"], "PASS", report["checks"])
        report, faults = self.check(self.clip("dead.mp4", self.BARS, vf=self.black(120, 180)))
        self.assertAlmostEqual(faults["black_stretch"]["start"], 4, places=2)
        self.assertEqual(self.check(self.root / "dead.mp4", policy={"max_edge_black_s": 2})[0]["verdict"], "PASS")

    def test_single_frame_flash_is_timed_and_can_be_declared(self):
        for colour in ("black", "white"):
            with self.subTest(colour=colour):
                path = self.clip(f"{colour}.mp4", self.BARS, vf=self.black(75, 76, colour))
                report, faults = self.check(path)
                self.assertEqual(report["verdict"], "REVISE")
                self.assertAlmostEqual(faults[f"{colour}_flash"]["start"], 2.5, places=2)
                policy = {"flash_beats": [{"start": 2.5, "end": 2.54, "reason": "impact"}]}
                self.assertEqual(self.check(path, policy=policy)[0]["verdict"], "PASS")

    def test_text_on_black_and_an_empty_white_stage_are_not_faults(self):
        title = "drawbox=x=140:y=80:w=16:h=6:c=white:t=fill"
        self.assertEqual(self.check(self.clip("title.mp4", "color=c=black:s=320x180:r=30:d=6", vf=title))[0]["verdict"], "PASS")
        stage = "drawbox=x=140:y=80:w=40:h=20:c=black:t=fill:enable='not(eq(n,60))'"
        self.assertEqual(self.check(self.clip("stage.mp4", "color=c=white:s=320x180:r=30:d=6", vf=stage))[0]["verdict"], "PASS")

    def test_audio_length_must_match_the_picture(self):
        for seconds, verdict in ((2, "REVISE"), (6, "PASS"), (9, "REVISE")):
            with self.subTest(audio=seconds):
                report, faults = self.check(self.clip(f"a{seconds}.mp4", self.BARS, audio=seconds), "music-only")
                self.assertEqual(report["verdict"], verdict, report["checks"])
                if verdict == "REVISE":
                    self.assertAlmostEqual(faults["audio_length"]["audio_end"], seconds, delta=.1)
        self.assertEqual(self.check(self.root / "a2.mp4", "music-only", {"max_av_difference_s": 4.5})[0]["verdict"], "PASS")


    def test_dark_scenes_are_pictures_and_true_black_is_not(self):
        stage = "color=c={0}:s=1920x1080:r=30:d=2"
        panel = "drawbox=x='300+200*t':y=300:w=700:h=400:c=0x18181c:t=fill"
        self.assertEqual(self.check(self.clip("dark.mp4", stage.format("0x0b0b0f"), vf=panel))[0]["verdict"], "PASS")
        cursor = "drawbox=x=300:y=300:w=16:h=24:c=white:t=fill"
        self.assertEqual(self.check(self.clip("cursor.mp4", stage.format("0x101010"), vf=cursor))[0]["verdict"], "PASS")
        # The limit: code 7 is black, and a mark under 0.005% of the frame (10x10 px at 1080p) does not make a picture.
        self.assertIn("all_black", self.check(self.clip("seven.mp4", stage.format("0x070707")))[1])
        self.assertIn("all_black", self.check(self.clip("speck.mp4", stage.format("black"), vf="drawbox=x=300:y=300:w=8:h=8:c=white:t=fill"))[1])
        self.assertEqual(self.check(self.clip("mark.mp4", stage.format("black"), vf=cursor))[0]["verdict"], "PASS")

    def test_silence_at_either_end_is_timed_and_can_be_declared(self):
        for name, sound, fault in (("tail", "atrim=0:2,apad=whole_dur=6", "trailing_silence"), ("head", "adelay=4000:all=1,atrim=0:6", "leading_silence")):
            with self.subTest(name=name):
                path = self.root / f"{name}.mp4"
                ffmpeg("-f", "lavfi", "-i", self.BARS, "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6", "-af", sound, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", path)
                report, faults = self.check(path, "music-only")
                self.assertEqual(report["verdict"], "REVISE", report["checks"])
                start, end = (2, 6) if name == "tail" else (0, 4)
                self.assertAlmostEqual(faults[fault]["start"], start, delta=.1)
                self.assertAlmostEqual(faults[fault]["end"], end, delta=.1)
                policy = {"silent_beats": [{"start": start, "end": end, "reason": "the storyboard holds this in silence"}]}
                self.assertEqual(self.check(path, "music-only", policy)[0]["verdict"], "PASS")


    def film(self, name, sound, seconds=10):
        path = self.root / name
        ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d={seconds}", "-f", "lavfi", "-i", sound, "-t", seconds, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", path)
        return path

    def test_silence_around_a_voice_is_listed_not_failed(self):
        path = self.film("voice.mp4", "aevalsrc='if(between(t,1.2,8.3),0.4*sin(2*PI*180*t),0)':d=10:s=48000")
        report, _ = self.check(path, "narration")
        self.assertEqual(report["verdict"], "PASS", report["checks"])
        self.assertEqual(len(report["measurements"]["silences"]), 2)

    def test_fades_and_ringing_hits_are_sound_but_padding_is_not(self):
        noise = "anoisesrc=d=10:c=pink:a=0.5:seed=1:r=48000"
        for name, sound in (("exp", f"{noise},afade=t=in:d=2:curve=exp,afade=t=out:st=6:d=4:curve=exp"), ("cubic", f"{noise},afade=t=out:st=6:d=4:curve=cub"),
                            ("ring", "aevalsrc='if(lt(t,6),0.3*sin(2*PI*220*t),0.6*exp(-3*(t-6))*sin(2*PI*110*t))':d=10:s=48000"),
                            ("boom", "aevalsrc='if(lt(t,7),0.3*sin(2*PI*220*t),0.6*exp(-7*(t-7))*sin(2*PI*60*t))':d=10:s=48000")):
            with self.subTest(name=name):
                report, _ = self.check(self.film(f"{name}.mp4", sound), "music-only")
                self.assertEqual(report["verdict"], "PASS", report["checks"])
        for name, sound in (("cut", "sine=f=440:d=2:r=48000,apad=whole_dur=6"), ("faded", "sine=f=440:d=2:r=48000,afade=t=out:st=1:d=1:curve=exp,apad=whole_dur=6")):
            with self.subTest(name=name):
                self.assertIn("trailing_silence", self.check(self.film(f"{name}.mp4", sound, 6), "music-only")[1])

    def test_a_track_muxed_late_counts_as_leading_silence(self):
        path = self.root / "late.mp4"
        ffmpeg("-f", "lavfi", "-i", self.BARS, "-itsoffset", "4", "-f", "lavfi", "-i", "sine=f=440:d=2:r=48000", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", path)
        report, faults = self.check(path, "music-only")
        self.assertEqual(report["verdict"], "REVISE")
        self.assertEqual(faults["leading_silence"]["start"], 0)
        self.assertAlmostEqual(faults["leading_silence"]["end"], 4, delta=.1)
        policy = {"silent_beats": [{"start": 0, "end": 4, "reason": "cold open"}]}
        self.assertEqual(self.check(path, "music-only", policy)[0]["verdict"], "PASS")


class SlowMotionTests(ToolCase):
    STAGE = "color=c=0x101010:s=1920x1080:r=30:d=4"

    def measure(self, name, box, colour="0x303038"):
        size, x = box
        path = self.clip(name, f"color=c={colour}:s={size}:r=30:d=4[box];{self.STAGE}[bg];[bg][box]overlay=x='{x}':y=300:eval=frame:shortest=1")
        return load("motion_check.py")["inspect"](path, ffmpeg=FFMPEG, ffprobe=FFPROBE)

    def test_slow_panel_moves_while_cursor_and_frozen_picture_stay_still(self):
        panel = self.measure("panel.mp4", ("700x400", "300+40*t"))
        self.assertEqual(panel["verdict"], "PASS", panel["issues"])
        self.assertEqual(panel["metrics"]["still_share"], 0)
        cursor = self.measure("cursor.mp4", ("20x28", "300+200*t"), "white")
        self.assertEqual(cursor["verdict"], "REVISE")
        self.assertEqual(cursor["issues"][0]["at"], 0)
        self.assertEqual([r["kind"] for r in cursor["metrics"]["still_run_detail"]], ["small_motion_only"])
        frozen = self.measure("frozen.mp4", ("700x400", "300"))
        self.assertEqual(frozen["verdict"], "REVISE")
        self.assertEqual([r["kind"] for r in frozen["metrics"]["still_run_detail"]], ["frozen"])

    def motion(self, path):
        return load("motion_check.py")["inspect"](path, ffmpeg=FFMPEG, ffprobe=FFPROBE)

    def test_motion_that_repeats_every_quarter_second_is_not_frozen(self):
        for fps in (24, 60):
            with self.subTest(fps=fps):
                card = "format=gray,geq=lum='if(lt(max(abs(X-480),abs(Y-270)),125+25*cos(2*PI*4*T)),200,40)'"
                self.assertEqual(self.motion(self.clip(f"pulse{fps}.mp4", f"color=c=black:s=960x540:r={fps}:d=2", vf=card))["metrics"]["still_share"], 0)
        stripes = "format=gray,geq=lum='if(lt(mod(X+150*T,40),20),200,40)'"
        self.assertEqual(self.motion(self.clip("stripes.mp4", "color=c=black:s=960x540:r=30:d=2", vf=stripes))["metrics"]["still_share"], 0)

    def test_a_slow_push_in_is_motion(self):
        # A soft picture that grows 1% per second, the move craft-techniques.md recommends.
        zoom = "(1+0.01*T)"
        soft = f"format=gray,geq=lum='120+60*sin((X-960)/{zoom}/70)*sin((Y-540)/{zoom}/70)'"
        self.assertEqual(self.motion(self.clip("push.mp4", "color=c=black:s=1920x1080:r=12:d=3", vf=soft))["metrics"]["still_share"], 0)
        slow = self.measure("slow.mp4", ("700x400", "300+5*t"))
        self.assertEqual(slow["verdict"], "PASS", slow["issues"])

    def test_a_freeze_after_a_slow_move_is_still_found(self):
        report = self.measure("settle.mp4", ("700x400", "300+10*min(t,1.5)"))
        self.assertEqual([i["kind"] for i in report["issues"]], ["unannotated_stillness"])
        self.assertAlmostEqual(report["issues"][0]["at"], 1.5, delta=.6)

    def test_film_grain_does_not_hide_a_frozen_picture(self):
        for size in ("1920x1080", "1280x720"):
            with self.subTest(size=size):
                path = self.clip("grain.mp4", f"color=c=0x606060:s={size}:r=30:d=2", vf="noise=alls=25:allf=t")
                self.assertEqual(self.motion(path)["verdict"], "REVISE")

    def test_rounded_and_variable_timestamps_are_measured_at_the_right_times(self):
        ntsc = self.clip("ntsc.mkv", "testsrc2=s=320x180:r=30000/1001:d=60")
        self.assertEqual(self.motion(ntsc)["verdict"], "PASS")
        # Moves for 3 s (10 frames apart until 1.5 s), freezes for 2 s, then moves again.
        source = "testsrc2=s=320x180:r=30:d=3,tpad=stop_mode=clone:stop_duration=2[a];testsrc2=s=320x180:r=30:d=2[b];[a][b]concat=n=2:v=1"
        for name in ("sparse.mp4", "sparse.mkv"):
            with self.subTest(name=name):
                path = self.root / name
                ffmpeg("-f", "lavfi", "-i", source, "-vf", "select='gt(t,1.5)+not(mod(n,10))'", "-fps_mode", "vfr", "-c:v", "libx264", path)
                issues = self.motion(path)["issues"]
                self.assertEqual(len(issues), 1, issues)
                self.assertAlmostEqual(issues[0]["at"], 3, delta=.1)
                self.assertAlmostEqual(issues[0]["duration"], 2, delta=.1)

    def test_unmeasurable_files_return_a_json_hold(self):
        one = self.root / "one.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30", "-frames:v", "1", "-c:v", "libx264", one)
        (self.root / "junk.mp4").write_bytes(b"not a video")
        for path in (one, self.root / "junk.mp4", self.root / "absent.mp4"):
            with self.subTest(path=path.name):
                result = subprocess.run([sys.executable, str(KIT / "scripts/motion_check.py"), str(path), "--ffmpeg", str(FFMPEG)], capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 1)
                report = json.loads(result.stdout)
                self.assertEqual(report["verdict"], "HOLD")
                self.assertTrue(report["issues"][0]["reason"])

    def test_freeze_between_moves_keeps_its_exact_bounds(self):
        report = self.measure("stop.mp4", ("700x400", "300+40*min(t,1)+40*max(0,t-3)"))
        self.assertEqual(len(report["issues"]), 1, report["issues"])
        self.assertAlmostEqual(report["issues"][0]["at"], 1, delta=.15)
        self.assertAlmostEqual(report["issues"][0]["duration"], 2, delta=.25)


@unittest.skipUnless(shutil.which("node"), "node required")
class PageColourTests(ToolCase):
    PATCHES = ("101010", "202020", "404040", "808080", "c0c0c0", "ffffff", "000000", "ff0000", "00ff00", "0000ff", "ff5c00", "7c3aed", "00c2a8", "112255")

    def filters(self):
        script = f"import({json.dumps((KIT / 'scripts/render.mjs').as_uri())}).then(m=>console.log(JSON.stringify(m.COLOR_FILTERS)))"
        return json.loads(subprocess.run([str(shutil.which("node")), "-e", script], capture_output=True, text=True, check=True, timeout=30).stdout)

    def worst(self, chain):
        size, colours = 64, [bytes.fromhex(p) for p in self.PATCHES]
        width = size * len(colours)
        encoded = self.root / "patches.mp4"
        ffmpeg("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{size}", "-r", "30", "-i", "-", "-vf", chain, "-c:v", "libx264", "-crf", "16",
               "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", encoded, stdin=b"".join(c * size for c in colours) * size * 4)
        raw = ffmpeg("-i", encoded, "-frames:v", "1", "-vf", "scale=flags=neighbor", "-f", "rawvideo", "-pix_fmt", "yuv444p", "-")
        worst = 0.
        for i, colour in enumerate(colours):
            at = size // 2 * width + i * size + size // 2
            y, u, v = (raw[at] - 16) / 219, (raw[width*size + at] - 128) / 224, (raw[2*width*size + at] - 128) / 224
            for value, want in zip((y + 1.5748*v, y - .1873*u - .4681*v, y + 1.8556*u), colour):
                worst = max(worst, abs(255 * min(1, max(0, value)) - want))
        return worst

    def test_default_path_keeps_page_colour_codes(self):
        self.assertLessEqual(self.worst(self.filters()["swscale"]), 2)
        self.assertIn("options.color??'swscale'", (KIT / "scripts/render.mjs").read_text(encoding="utf-8"))


class LoudnessTests(ToolCase):
    def test_default_synth_mix_finish_chain_meets_its_own_spec(self):
        spec = {"duration": 6, "sample_rate": 48000, "seed": 3, "sections": [{"start": 0, "end": 6, "notes": [48, 55, 60], "energy": .6}], "events": [{"kind": "boom", "at": 3}]}
        (self.root / "music.json").write_text(json.dumps(spec), encoding="utf-8")
        (self.root / "mix.json").write_text(json.dumps({"duration": 6, "sample_rate": 48000, "mode": "music-only", "music": {"file": "score.wav"}}), encoding="utf-8")
        run = lambda script, *args: subprocess.run([sys.executable, str(KIT / "scripts" / script), *map(str, args)], capture_output=True, text=True, timeout=180)
        made = run("synth_music.py", self.root / "music.json", "--out", self.root / "score.wav")
        self.assertEqual(made.returncode, 0, made.stderr)
        mixed = run("mix.py", self.root / "mix.json", "--out", self.root / "mix.wav", "--ffmpeg", FFMPEG)
        self.assertEqual(mixed.returncode, 0, mixed.stderr)
        receipt = json.loads((self.root / "mix.receipt.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(receipt["loudness"]["input_i"], -14, delta=.5)
        self.assertLessEqual(receipt["loudness"]["input_tp"], -1.4)
        self.assertTrue((self.root / "mix_bed.wav").is_file())
        video = self.clip("v.mp4", "testsrc2=s=320x180:r=30:d=6")
        done = run("finish.py", "--video", video, "--audio", self.root / "mix.wav", "--name", "film", "--outdir", self.root / "out", "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_overfull_sum_is_scaled_not_clipped(self):
        api = load("mix.py")
        rate = 8000
        ramp = [i / 1000 * .9 for i in range(1000)] * 8
        samples = api["array"].array("f", (v for x in ramp for v in (x, x)))
        api["write_wav"](self.root / "a.wav", samples, rate)
        out, _, _ = api["mix"]({"duration": 1, "sample_rate": rate, "mode": "music-only", "music": {"file": "a.wav", "gain_db": 6}}, self.root)
        self.assertLess(sum(v > max(out) - 1e-4 for v in out), 40)
        self.assertLessEqual(max(out), 10**(-1 / 20) + 1e-6)

    def test_music_shorter_than_the_film_is_reported(self):
        api = load("mix.py")
        api["write_wav"](self.root / "a.wav", api["array"].array("f", [.2, -.2] * 16000), 8000)
        for start, gaps in ((0, [{"start": 2.0, "end": 6}]), (4, [{"start": 0, "end": 4}])):
            spec = {"duration": 6, "sample_rate": 8000, "mode": "music-only", "music": {"file": "a.wav", "start": start}}
            self.assertEqual(api["mix"](spec, self.root)[2]["uncovered_music"], gaps)

    def test_missing_ffmpeg_writes_no_unmeasured_mix(self):
        api = load("mix.py")
        api["write_wav"](self.root / "a.wav", api["array"].array("f", [.2, -.2] * 48000), 48000)
        (self.root / "mix.json").write_text(json.dumps({"duration": 1, "mode": "music-only", "music": {"file": "a.wav"}}), encoding="utf-8")
        command = [sys.executable, str(KIT / "scripts/mix.py"), str(self.root / "mix.json"), "--out", str(self.root / "mix.wav")]
        self.assertNotEqual(subprocess.run([*command, "--ffmpeg", "absent-ffmpeg"], capture_output=True, timeout=60).returncode, 0)
        self.assertEqual(sorted(p.name for p in self.root.glob("mix*")), ["mix.json"])
        self.assertEqual(subprocess.run([*command, "--no-normalize"], capture_output=True, timeout=60).returncode, 0)


if __name__ == "__main__":
    unittest.main()
