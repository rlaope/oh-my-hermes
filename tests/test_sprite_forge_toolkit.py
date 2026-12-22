"""Offline contracts plus separately opted-in Pillow-backed QA for the sprite-forge toolkit."""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules
from _toolkit_path_guard import assert_unsearchable_directory_is_refused

load_local_package()
ROOT = Path(__file__).resolve().parents[1]
TOOLKIT = ROOT / "src/skills/sprite_forge_toolkit"
SCRIPT = TOOLKIT / "scripts/forge.py"

HAS_PIL = importlib.util.find_spec("PIL") is not None


def helper_api():
    spec = importlib.util.spec_from_file_location("sprite_forge_helper", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ForgeFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.input = self.root / "sheet.png"
        self.output = self.root / "out"

    def run_main(self, api, argv, block_pil=False):
        stderr, self.stdout = io.StringIO(), io.StringIO()
        blocked = {"PIL": None, "PIL.Image": None} if block_pil else {}
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(self.stdout), patch_modules(blocked):
            code = api.main(list(argv))
        return code, stderr.getvalue()

    def refused(self, code, err, message):
        self.assertEqual(code, 2, err)
        self.assertIn(message, err)
        self.assertFalse(self.output.exists(), "a refused run created output")


class OfflineCliTests(ForgeFixture):
    def test_an_unsearchable_directory_is_refused(self):
        assert_unsearchable_directory_is_refused(self, helper_api().safe_path, self.root)

    def test_help_works_without_site_packages(self):
        result = subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), "--help"],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("process", result.stdout)
        self.assertIn("selftest", result.stdout)
        result = subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), "process", "--help"],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        for flag in ("--input", "--rows", "--cols", "--output", "--key",
                     "--tolerance", "--target-height"):
            self.assertIn(flag, result.stdout)

    def test_process_without_pillow_fails_closed(self):
        api = helper_api()
        self.input.write_bytes(b"\x89PNG\r\n\x1a\n-not-really-a-sheet")
        code, err = self.run_main(api, ["process", "--input", str(self.input),
                                        "--rows", "2", "--cols", "2",
                                        "--output", str(self.output)], block_pil=True)
        self.assertEqual(code, 2, err)
        self.assertIn("dependency missing", err)
        self.assertIn("Pillow", err)
        self.assertFalse(self.output.exists(), "a refused run created output")

    def test_existing_output_dir_refused_offline(self):
        api = helper_api()
        self.input.write_bytes(b"\x89PNG\r\n\x1a\n-not-really-a-sheet")
        self.output.mkdir()
        sentinel = self.output / "keep.txt"
        sentinel.write_text("keep")
        code, err = self.run_main(api, ["process", "--input", str(self.input),
                                        "--rows", "2", "--cols", "2",
                                        "--output", str(self.output)])
        self.assertEqual(code, 2, err)
        self.assertIn("must be new", err)
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertEqual(list(self.output.iterdir()), [sentinel])


class ProvenanceManifestTests(unittest.TestCase):
    def test_manifest_digests_match_bytes(self):
        manifest = json.loads((TOOLKIT / "upstream-manifest.json").read_text())
        self.assertEqual(manifest["schema"], "omh_sprite_forge_provenance/v1")
        self.assertEqual(set(manifest["files"]),
                         {"LICENSE.upstream", "README.md", "examples/layout.json",
                          "scripts/forge.py"})
        for name, entry in manifest["files"].items():
            digest = hashlib.sha256((TOOLKIT / name).read_bytes()).hexdigest()
            self.assertEqual(entry["local_sha256"], digest, name)
            self.assertEqual(entry["source_sha256"], digest, name)
            self.assertEqual(entry["source_path"], f"src/skills/sprite_forge_toolkit/{name}")
            self.assertEqual(entry["classification"], "original_omh", name)
            self.assertEqual(entry["upstream"], [], name)
            self.assertEqual(entry["license"], "MIT", name)


@unittest.skipUnless(HAS_PIL, "optional Pillow backend")
class PillowCliTests(ForgeFixture):
    def magenta_sheet(self, name, *, rows, cols, heights=None, bleed_cell=None):
        from PIL import Image, ImageDraw
        sheet = Image.new("RGB", (cols * 256, rows * 256), (255, 0, 255))
        draw = ImageDraw.Draw(sheet)
        heights = heights or (170, 176, 164, 172, 168, 174)
        for index in range(rows * cols):
            row, col = divmod(index, cols)
            body_h = heights[index % len(heights)]
            x0 = col * 256 + 108
            bottom = row * 256 + 244
            if bleed_cell is not None and index == bleed_cell:
                x0 = col * 256
            draw.rectangle([x0, bottom - body_h, x0 + 40, bottom], fill=(230, 235, 240))
        path = self.root / name
        sheet.save(path, "PNG")
        return path

    def test_selftest_passes(self):
        out = self.root / "self"
        result = subprocess.run([sys.executable, str(SCRIPT), "selftest", "--output", str(out)],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        qc = json.loads((out / "qc.json").read_text())
        self.assertEqual(qc["verdict"], "PASS")
        self.assertEqual(qc["frame_count"], 4)
        self.assertEqual(qc["rows"], 2)
        self.assertEqual(qc["cols"], 2)

    def lifted_sheet(self, name, lifts, key=(255, 0, 255), body=(230, 235, 240), rows=2, cols=2):
        from PIL import Image, ImageDraw
        sheet = Image.new("RGB", (cols * 256, rows * 256), key)
        draw = ImageDraw.Draw(sheet)
        for index, lift in enumerate(lifts):
            row, col = divmod(index, cols)
            x0 = col * 256 + 108
            bottom = row * 256 + 244 - lift
            draw.rectangle([x0, bottom - 120, x0 + 40, bottom], fill=body)
        path = self.root / name
        sheet.save(path, "PNG")
        return path

    def process(self, path, *extra, rows=2, cols=2):
        api = helper_api()
        code, err = self.run_main(api, ["process", "--input", str(path), "--rows", str(rows),
                                        "--cols", str(cols), "--output", str(self.output), *extra])
        qc = json.loads((self.output / "qc.json").read_text()) if self.output.exists() else None
        return code, err, qc

    def test_misaligned_feet_in_source_fail_the_gate(self):
        # One pose stands 40 px above the others in its cell. The gate used to
        # read back the row the code had just pinned, so this exited 0.
        code, err, qc = self.process(self.lifted_sheet("lifted.png", (0, 0, 40, 0)))
        self.assertEqual(code, 3, err)
        self.assertEqual(qc["verdict"], "REGENERATE")
        self.assertGreater(qc["anchor_y_max_dev"], 0.05)

    def test_one_lifted_frame_among_many_still_fails(self):
        # Population std diluted this to 0.043; the largest deviation does not.
        lifts = (0,) * 11 + (40,)
        code, err, qc = self.process(
            self.lifted_sheet("many.png", lifts, rows=3, cols=4), rows=3, cols=4)
        self.assertEqual(code, 3, err)
        self.assertLess(qc["anchor_y_std"], 0.05)
        self.assertGreater(qc["anchor_y_max_dev"], 0.05)

    def test_aligned_feet_pass(self):
        code, err, qc = self.process(self.lifted_sheet("flat.png", (0, 0, 0, 0)))
        self.assertEqual(code, 0, err)
        self.assertEqual(qc["anchor_y_max_dev"], 0.0)
        self.assertEqual(qc["free_frames"], [])

    def test_free_frames_free_only_the_named_frames(self):
        from PIL import Image
        path = self.lifted_sheet("jump.png", (0, 0, 40, 0))
        code, err, qc = self.process(path, "--free-frames", "2")
        self.assertEqual(code, 0, err)
        self.assertEqual(qc["verdict"], "PASS_FREE_FRAMES")
        self.assertEqual(qc["free_frames"], [2])
        self.assertEqual(qc["gated_frames"], [0, 1, 3])
        boxes = [Image.open(self.output / f"frame_{i:03d}.png").convert("RGBA").getchannel("A").getbbox()
                 for i in (0, 2)]
        self.assertEqual(boxes[0][3] - boxes[1][3], 40)
        # A centred figure keeps its horizontal place next to the gated frames.
        self.assertEqual(boxes[0][0], boxes[1][0])

    def test_freed_frame_keeps_its_offset_not_its_raw_cell_x(self):
        from PIL import Image, ImageDraw
        sheet = Image.new("RGB", (512, 512), (255, 0, 255))
        draw = ImageDraw.Draw(sheet)
        for index in range(4):
            row, col = divmod(index, 2)
            x0 = col * 256 + (40 if index == 2 else 108)
            bottom = row * 256 + 244 - (40 if index == 2 else 0)
            draw.rectangle([x0, bottom - 120, x0 + 40, bottom], fill=(230, 235, 240))
        path = self.root / "offcentre.png"
        sheet.save(path, "PNG")
        code, err, qc = self.process(path, "--free-frames", "2")
        self.assertEqual(code, 0, err)
        lefts = [Image.open(self.output / f"frame_{i:03d}.png").convert("RGBA").getchannel("A").getbbox()[0]
                 for i in range(4)]
        # 68 px left of the gated pivot, not a free-standing source position.
        self.assertEqual(lefts[0] - lefts[2], 68)

    def test_free_frames_do_not_excuse_other_misaligned_frames(self):
        # Lifts 0/30/60/10: frames 1 and 3 stay off the baseline, and freeing two of
        # four frames is more than one in three.
        code, err, _ = self.process(self.lifted_sheet("drift.png", (0, 30, 60, 10)),
                                    "--free-frames", "1,2")
        self.refused(code, err, "at most one frame in 3")
        code, err, qc = self.process(self.lifted_sheet("drift2.png", (0, 30, 60, 10)),
                                     "--free-frames", "2")
        self.assertEqual(code, 3, err)
        self.assertEqual(qc["verdict"], "REGENERATE")

    def test_a_freed_frame_cannot_hide_a_scale_change(self):
        from PIL import Image, ImageDraw
        sheet = Image.new("RGB", (512, 512), (255, 0, 255))
        draw = ImageDraw.Draw(sheet)
        for index in range(4):
            row, col = divmod(index, 2)
            height = 230 if index == 2 else 120
            x0 = col * 256 + 108
            bottom = row * 256 + 244
            draw.rectangle([x0, bottom - height, x0 + 40, bottom], fill=(230, 235, 240))
        path = self.root / "double.png"
        sheet.save(path, "PNG")
        code, err, qc = self.process(path, "--free-frames", "2")
        self.assertEqual(code, 3, err)
        self.assertGreater(qc["free_height_ratio_dev"], 0.3)

    def test_free_frames_need_two_gated_frames_and_real_indices(self):
        path = self.lifted_sheet("all.png", (0, 0, 0, 0))
        code, err, _ = self.process(path, "--free-frames", "0,1,2")
        self.refused(code, err, "at most one frame in 3")
        code, err, _ = self.process(path, "--free-frames", "9")
        self.refused(code, err, "not a frame index")

    FOOT = (200, 40, 40)

    def block_sheet(self, name, extras):
        """2x2 sheet of one 41x161 body on red feet; extras adds one rectangle per frame."""
        from PIL import Image, ImageDraw
        sheet = Image.new("RGB", (512, 512), (255, 0, 255))
        draw = ImageDraw.Draw(sheet)
        for index, extra in enumerate(extras):
            row, col = divmod(index, 2)
            x, y = col * 256, row * 256
            draw.rectangle([x + 88, y + 84, x + 128, y + 244], fill=(230, 235, 240))
            draw.rectangle([x + 88, y + 235, x + 128, y + 244], fill=self.FOOT)
            if extra:
                draw.rectangle([x + extra[0], y + extra[1], x + extra[2], y + extra[3]],
                               fill=(120, 120, 130))
        path = self.root / name
        sheet.save(path, "PNG")
        return path

    def figure_sheet(self, name, poses, *, rows=2, cols=2, size=None):
        """Sheet of jointed figures, about 170 px tall, drawn in the model's own cells."""
        from PIL import Image, ImageDraw
        width, height = size or (cols * 256, rows * 256)
        sheet = Image.new("RGB", (width, height), (255, 0, 255))
        draw = ImageDraw.Draw(sheet)
        for index, pose in enumerate(poses):
            row, col = divmod(index, cols)
            scale, crouch = pose.get("scale", 1.0), pose.get("crouch", 0)
            left, top = round(col * width / cols), round(row * height / rows)
            ground = top + 244 - pose.get("lift", 0)

            def at(dx, up):
                return left + 128 + dx * scale, ground - up * scale

            hip = 80 - crouch
            neck = hip + 55
            if "cape" in pose:
                draw.polygon([at(0, neck), at(-pose["cape"], 30), at(10, 30)], fill=(90, 60, 160))
            for foot_x, foot_up in pose.get("feet", ((14, 0), (-14, 0))):
                draw.line([at(foot_x / 2, hip), at(foot_x, foot_up + 6)],
                          fill=(230, 235, 240), width=int(16 * scale))
                draw.rectangle([*at(foot_x - 9, foot_up + 9), *at(foot_x + 9, foot_up)],
                               fill=self.FOOT)
            draw.rectangle([*at(-20, neck), *at(20, hip - 4)], fill=(230, 235, 240))
            draw.ellipse([*at(-20, neck + 36), *at(20, neck - 4)], fill=(240, 200, 90))
            if "sword" in pose:
                draw.rectangle([*at(0, neck - 14), *at(34, neck - 22)], fill=(230, 235, 240))
                draw.rectangle([*at(26, neck + pose["sword"]), *at(34, neck - 22)], fill=(120, 120, 130))
        path = self.root / name
        sheet.save(path, "PNG")
        return path

    def feet_centres(self):
        """Centre column of the red feet in every output frame."""
        from PIL import Image
        centres = []
        for path in sorted(self.output.glob("frame_*.png")):
            image = Image.open(path).convert("RGBA")
            pixels = image.load()
            columns = [x for x in range(image.width) for y in range(image.height)
                       if pixels[x, y][:3] == self.FOOT]
            centres.append((min(columns) + max(columns)) / 2)
        return centres

    def test_a_one_sided_prop_does_not_slide_the_feet(self):
        # Centring by bounding box moved the feet 60 px in frame 2 and still passed.
        path = self.block_sheet("side.png", [None, None, (129, 120, 248, 130), None])
        code, err, qc = self.process(path)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(set(self.feet_centres())), 1)
        self.assertEqual([f["anchor_x_dev"] for f in qc["frames"]], [0.0] * 4)
        self.assertEqual(self.feet_centres()[0] + 0.5, qc["pivot_x"])

    def test_feet_off_the_body_axis_fail_the_gate(self):
        # The slab is thick and covers most rows, so the axis follows it and the
        # feet really do land elsewhere in the output frame.
        path = self.block_sheet("slab.png", [None, None, (129, 90, 248, 200), None])
        code, err, qc = self.process(path)
        self.assertEqual(code, 3, err)
        self.assertEqual(qc["verdict"], "REGENERATE")
        self.assertEqual(qc["body_scale_cv"], 0.0)
        self.assertEqual(qc["anchor_y_max_dev"], 0.0)
        self.assertGreater(qc["anchor_x_max_dev"], qc["thresholds"]["anchor_x_max_dev"])
        self.assertAlmostEqual(qc["frames"][2]["anchor_x_dev"], -60 / 161, places=2)
        feet = self.feet_centres()
        self.assertEqual(feet[0] - feet[2], 60)

    def test_a_body_standing_elsewhere_in_its_cell_is_aligned_and_reported(self):
        from PIL import Image, ImageDraw
        sheet = Image.new("RGB", (512, 512), (255, 0, 255))
        draw = ImageDraw.Draw(sheet)
        for index in range(4):
            row, col = divmod(index, 2)
            x0 = col * 256 + (128 if index == 2 else 88)
            draw.rectangle([x0, row * 256 + 84, x0 + 40, row * 256 + 244], fill=self.FOOT)
        path = self.root / "shifted.png"
        sheet.save(path, "PNG")
        code, err, qc = self.process(path)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(set(self.feet_centres())), 1)
        self.assertEqual([f["source_x_shift"] for f in qc["frames"]], [0, 0, 40 / 256, 0])
        self.assertEqual(qc["review"]["source_x_shift"],
                         [{"index": 2, "source_x_shift": 40 / 256}])
        self.assertEqual(qc["review"]["scale_disagreement"], [])
        self.assertEqual(json.loads(self.stdout.getvalue())["summary"], "PASS, review frames 2")

    def test_a_raised_weapon_is_not_a_scale_change(self):
        # Bounding-box heights gave body_scale_cv 0.174 for an identical body.
        path = self.block_sheet("raised.png", [None, None, (118, 12, 126, 84), None])
        code, err, qc = self.process(path)
        self.assertEqual(code, 0, err)
        self.assertEqual(qc["body_scale_cv"], 0.0)
        self.assertEqual(qc["frames"][2]["height"], 233)
        self.assertEqual(qc["frames"][2]["core_height"], 161)

    def test_a_rescaled_body_still_fails(self):
        # The last case passed on main: the blade made up for the lost height.
        for name, pose in (("small", {"scale": 0.8}), ("large", {"scale": 1.25}),
                           ("small_armed", {"scale": 0.75, "sword": 95}),
                           ("small_caped", {"scale": 0.75, "cape": 95})):
            with self.subTest(name):
                self.output = self.root / name
                code, err, qc = self.process(self.figure_sheet(f"{name}.png", [{}, {}, pose, {}]))
                self.assertEqual(code, 3, err)
                self.assertGreater(qc["body_scale_cv"], 0.08)
                if "cape" not in pose:
                    self.assertAlmostEqual(qc["frames"][2]["scale_ratio"], pose["scale"], delta=0.02)

    def test_ordinary_poses_pass(self):
        import math
        walk = []
        for step in range(6):
            swing, lift = 35 * math.cos(math.pi * step / 3), 25 * math.sin(math.pi * step / 3)
            walk.append({"feet": ((swing, max(0, lift)), (-swing, max(0, -lift)))})
        run = [{"feet": ((42, 30), (-42, 0))}, {"feet": ((-2, 20), (2, 0))},
               {"feet": ((42, 0), (-42, 34))}] * 2
        cases = {
            "walk": (walk, 3, 1), "run": (run, 3, 1),
            "crouch": ([{}, {}, {"crouch": 25}, {}], 2, 0),
            # A cape flaring from the shoulders still pulls the axis a little: 6 px on a
            # 170 px body, where bounding-box centring moved the feet 35 px.
            "cape": ([{"cape": 30}, {"cape": 70}, {"cape": 100}, {"cape": 60}], 2, 6),
        }
        for name, (poses, cols, slide) in cases.items():
            with self.subTest(name):
                self.output = self.root / name
                code, err, qc = self.process(
                    self.figure_sheet(f"{name}.png", poses, cols=cols), cols=cols)
                self.assertEqual(code, 0, (err, qc and qc["body_scale_cv"],
                                           qc and qc["anchor_x_max_dev"]))
                feet = self.feet_centres()
                self.assertLessEqual(max(feet) - min(feet), slide)

    def test_frames_whose_height_and_mass_disagree_are_named_for_review(self):
        # A shrunken body behind a cape and a crouch look alike to both measures, so
        # both pass and neither may read as a clean pass.
        for name, pose in (("shrunk_cape", {"scale": 0.75, "cape": 140}), ("crouch", {"crouch": 35})):
            with self.subTest(name):
                self.output = self.root / name
                code, err, qc = self.process(self.figure_sheet(f"{name}.png", [{}, {}, pose, {}]))
                self.assertEqual(code, 0, err)
                self.assertEqual(qc["verdict"], "PASS")
                self.assertEqual(qc["review"]["frames"], [2])
                entry, = qc["review"]["scale_disagreement"]
                self.assertEqual(entry["index"], 2)
                self.assertGreater(abs(entry["core_height_change"] - entry["core_mass_change"]), 0.08)
                printed = json.loads(self.stdout.getvalue())
                self.assertEqual(printed["summary"], "PASS, review frames 2")
                self.assertEqual(printed["status"], "ok_review")

    def test_a_clean_walk_has_nothing_to_review(self):
        # Legs that merge into one thick mass and part again must not count as a change
        # of mass: whole-body core area moved 12% here.
        for lift in (0, 12, 25):
            with self.subTest(lift=lift):
                self.output = self.root / f"stroll{lift}"
                walk = [{"feet": ((swing, up * lift), (-swing, down * lift))}
                        for swing, up, down in ((35, 0, 0), (17, 1, 0), (-1, 1, 0),
                                                (-35, 0, 0), (-17, 0, 1), (1, 0, 1))]
                path = self.figure_sheet(f"stroll{lift}.png", walk, cols=3)
                code, err, qc = self.process(path, cols=3)
                self.assertEqual(code, 0, err)
                self.assertEqual(qc["review"]["frames"], [])
                printed = json.loads(self.stdout.getvalue())
                self.assertEqual((printed["summary"], printed["status"]), ("PASS", "ok"))

    def test_a_jump_needs_to_be_named(self):
        path = self.figure_sheet("leap.png", [{}, {}, {"lift": 40, "sword": 60}, {}])
        code, err, qc = self.process(path)
        self.assertEqual(code, 3, err)
        self.assertGreater(qc["anchor_y_max_dev"], 0.05)
        self.output = self.root / "named"
        code, err, qc = self.process(path, "--free-frames", "2")
        self.assertEqual(code, 0, err)
        self.assertEqual(qc["verdict"], "PASS_FREE_FRAMES")
        self.assertEqual(len(set(self.feet_centres())), 1)

    def test_a_freed_frame_with_a_wide_prop_widens_the_canvas(self):
        path = self.block_sheet("wide.png", [None, None, (129, 120, 250, 130), None])
        code, err, qc = self.process(path, "--free-frames", "2")
        self.assertEqual(code, 0, err)
        self.assertGreater(qc["frame_size"][0], 256)
        self.assertEqual(len(set(self.feet_centres())), 1)

    def test_a_grid_that_does_not_divide_the_sheet_rounds_cell_edges(self):
        for size, rows in (((1024, 576), 2), ((1024, 1024), 3)):
            with self.subTest(size=size):
                self.output = self.root / f"grid{rows}"
                path = self.figure_sheet(f"grid{rows}.png", [{}] * (rows * 3),
                                         rows=rows, cols=3, size=size)
                code, err, qc = self.process(path, rows=rows, cols=3)
                self.assertEqual(code, 0, err)
                fit = qc["grid_fit"]
                self.assertEqual(fit["mode"], "rounded_edges")
                self.assertEqual(fit["sheet_size"], list(size))
                self.assertEqual(fit["col_edges"], [0, 341, 683, 1024])
                self.assertEqual((fit["row_edges"][0], fit["row_edges"][-1]), (0, size[1]))
                self.assertEqual(qc["scale"], 1.0)
                # Every sprite pixel survives: nothing was trimmed or resampled.
                from PIL import Image
                kept = sum(Image.open(p).getchannel("A").histogram()[255]
                           for p in self.output.glob("frame_*.png"))
                raw = Image.open(path).tobytes()
                drawn = sum(raw[i:i + 3] != b"\xff\x00\xff" for i in range(0, len(raw), 3))
                self.assertEqual(kept, drawn)

    def test_a_body_across_a_rounded_edge_is_refused(self):
        from PIL import Image, ImageDraw
        sheet = Image.new("RGB", (1024, 576), (255, 0, 255))
        draw = ImageDraw.Draw(sheet)
        for x, y in ((150, 60), (325, 60), (850, 60), (150, 350), (500, 350), (850, 350)):
            draw.rectangle([x, y, x + 40, y + 160], fill=(230, 235, 240))
        path = self.root / "across.png"
        sheet.save(path, "PNG")
        code, err, _ = self.process(path, rows=2, cols=3)
        self.refused(code, err, "bleed")

    def test_an_exact_grid_is_reported_as_exact(self):
        code, err, qc = self.process(self.lifted_sheet("exact.png", (0, 0, 0, 0)))
        self.assertEqual(code, 0, err)
        self.assertEqual(qc["grid_fit"]["mode"], "exact")
        self.assertEqual(qc["cell_size"], [256, 256])

    def test_more_cells_than_pixels_is_refused(self):
        from PIL import Image
        path = self.root / "dot.png"
        Image.new("RGB", (2, 2), (255, 0, 255)).save(path, "PNG")
        code, err, _ = self.process(path, rows=2, cols=3)
        self.refused(code, err, "more cells")

    def test_key_spill_is_reported(self):
        # A body colour inside twice the tolerance of the key but outside it.
        code, err, qc = self.process(self.lifted_sheet("spill.png", (0, 0, 0, 0), body=(255, 0, 210)))
        self.assertEqual(code, 0, err)
        self.assertGreater(qc["key_spill_pixels"], 0)

    def test_alpha_input_passthrough(self):
        api = helper_api()
        from PIL import Image, ImageDraw
        sheet = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        draw = ImageDraw.Draw(sheet)
        for index, body_h in enumerate((170, 176, 164, 172)):
            row, col = divmod(index, 2)
            x0 = col * 256 + 108
            bottom = row * 256 + 244
            draw.rectangle([x0, bottom - body_h, x0 + 40, bottom], fill=(240, 244, 248, 255))
        # An interior key-colored, fully opaque region must survive untouched:
        # the alpha channel, not the key color, decides the background.
        draw.rectangle([115, 60, 145, 90], fill=(255, 0, 255, 255))
        path = self.root / "alpha.png"
        sheet.save(path, "PNG")
        code, err = self.run_main(api, ["process", "--input", str(path),
                                        "--rows", "2", "--cols", "2",
                                        "--output", str(self.output)])
        self.assertEqual(code, 0, err)
        first = Image.open(self.output / "frame_000.png").convert("RGBA")
        magenta_kept = sum(1 for p in first.getdata() if p[:3] == (255, 0, 255))
        self.assertGreater(magenta_kept, 0,
                           "opaque key-colored pixel was dropped: key guessed on alpha input")
        self.assertGreater(sum(1 for p in first.getdata() if p[3] == 0), 0,
                           "transparent background was not preserved")

    def test_cell_bleed_rejected(self):
        api = helper_api()
        path = self.magenta_sheet("bleed.png", rows=2, cols=2, bleed_cell=0)
        code, err = self.run_main(api, ["process", "--input", str(path),
                                        "--rows", "2", "--cols", "2",
                                        "--output", str(self.output)])
        self.assertEqual(code, 2, err)
        self.assertIn("bleed", err)
        self.assertIn("cell 0", err)
        self.assertFalse(self.output.exists())

    def test_existing_output_refused(self):
        api = helper_api()
        path = self.magenta_sheet("grid.png", rows=2, cols=2)
        self.output.mkdir()
        sentinel = self.output / "keep.txt"
        sentinel.write_text("keep")
        code, err = self.run_main(api, ["process", "--input", str(path),
                                        "--rows", "2", "--cols", "2",
                                        "--output", str(self.output)])
        self.assertEqual(code, 2, err)
        self.assertIn("must be new", err)
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertEqual(list(self.output.iterdir()), [sentinel])

    def test_oversize_refused(self):
        api = helper_api()
        path = self.magenta_sheet("small.png", rows=2, cols=2)
        with patch.object(api, "MAX_SIDE_PX", 32):
            code, err = self.run_main(api, ["process", "--input", str(path),
                                            "--rows", "2", "--cols", "2",
                                            "--output", str(self.output)])
        self.assertEqual(code, 2, err)
        self.assertIn("side length", err)
        self.assertFalse(self.output.exists())
        path2 = self.root / "tiny.png"
        path2.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        with patch.object(api, "MAX_FILE_BYTES", 4):
            code, err = self.run_main(api, ["process", "--input", str(path2),
                                            "--rows", "2", "--cols", "2",
                                            "--output", str(self.output)])
        self.assertEqual(code, 2, err)
        self.assertIn("maximum size", err)
        self.assertFalse(self.output.exists())

    def test_strip_layout_refused(self):
        api = helper_api()
        path = self.magenta_sheet("strip.png", rows=1, cols=4)
        code, err = self.run_main(api, ["process", "--input", str(path),
                                        "--rows", "1", "--cols", "4",
                                        "--output", str(self.output)])
        self.refused(code, err, "grid")

    def test_regenerate_verdict_exit_3(self):
        api = helper_api()
        path = self.magenta_sheet("varied.png", rows=2, cols=2,
                                  heights=(120, 210, 90, 200))
        code, err = self.run_main(api, ["process", "--input", str(path),
                                        "--rows", "2", "--cols", "2",
                                        "--output", str(self.output)])
        self.assertEqual(code, 3, err)
        qc = json.loads((self.output / "qc.json").read_text())
        self.assertEqual(qc["verdict"], "REGENERATE")
        self.assertGreater(qc["body_scale_cv"], api.THRESHOLDS["body_scale_cv"])
        self.assertEqual(len(list(self.output.glob("frame_*.png"))), 4)
        self.assertTrue((self.output / "sheet.png").exists())


if __name__ == "__main__":
    unittest.main()
