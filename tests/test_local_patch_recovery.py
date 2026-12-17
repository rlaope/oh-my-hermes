"""Unit tests for local-model patch mismatch recovery."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

# `python -m unittest tests.test_local_patch_recovery` does not put tests/ on sys.path.
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from _local_package import load_local_package  # noqa: E402

load_local_package()

from omh.plugin_bundle.omh import local_patch_recovery as lpr  # noqa: E402

MISMATCH = json.dumps({"success": False, "error": "Could not find a match for old_string in the file"})
SUCCESS = json.dumps({"success": True, "diff": "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n", "files_modified": ["x"]})


def _source(count: int = 30) -> str:
    return "".join(f"def func_{i}(value):\n" if i % 3 == 0 else f"    return value * {i}  # step {i}\n" for i in range(1, count + 1))


class PatchMismatchDetectionTests(unittest.TestCase):
    def test_detects_error_shapes(self) -> None:
        self.assertTrue(lpr.is_patch_mismatch_error(MISMATCH))
        self.assertTrue(lpr.is_patch_mismatch_error(json.dumps({"success": False, "error": "Found 3 matches; old_string is ambiguous"})))
        self.assertTrue(lpr.is_patch_mismatch_error("Error: Could not find match for old_string in a.py"))
        self.assertTrue(lpr.is_patch_mismatch_error("multiple occurrences of old_string"))

    def test_ignores_success_and_unrelated(self) -> None:
        self.assertFalse(lpr.is_patch_mismatch_error(SUCCESS))
        self.assertFalse(lpr.is_patch_mismatch_error('{"success": true, "note": "old_string already applied"}'))
        self.assertFalse(lpr.is_patch_mismatch_error("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"))
        self.assertFalse(lpr.is_patch_mismatch_error(json.dumps({"success": False, "error": "Permission denied"})))
        self.assertFalse(lpr.is_patch_mismatch_error(""))


class ClosestSnippetTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_finds_numbered_region_with_context(self) -> None:
        path = self.dir / "mod.py"
        path.write_text(_source(30), encoding="utf-8")
        stale = "    return value * 10  # stp 10\n    return value * 11  # step eleven\ndef func_12(value):\n"
        found = lpr.find_closest_file_snippet(path, stale)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual((found["start_line"], found["end_line"]), (10, 12))
        self.assertGreaterEqual(found["score"], lpr.MIN_SIMILARITY)
        rows = found["snippet"].splitlines()
        self.assertEqual(rows[0], "7|    return value * 7  # step 7")
        self.assertIn("10|    return value * 10  # step 10", rows)
        self.assertEqual(rows[-1], "15|def func_15(value):")
        self.assertEqual((found["snippet_start_line"], found["snippet_end_line"]), (7, 15))

    def test_caps_lines_and_chars(self) -> None:
        path = self.dir / "long.py"
        path.write_text(_source(200), encoding="utf-8")
        stale = "".join(_source(200).splitlines(keepends=True)[49:99])
        found = lpr.find_closest_file_snippet(path, stale, max_lines=28)
        assert found is not None
        self.assertEqual(found["start_line"], 50)
        rows = found["snippet"].splitlines()
        self.assertLessEqual(len(rows), 28)
        self.assertTrue(rows[0].startswith("50|"))
        self.assertLessEqual(len(found["snippet"]), lpr.MAX_SNIPPET_CHARS)

        wide = self.dir / "wide.txt"
        wide.write_text("".join(f"row {i} " + "x" * 200 + "\n" for i in range(40)), encoding="utf-8")
        found = lpr.find_closest_file_snippet(wide, "row 5 " + "x" * 200)
        assert found is not None
        self.assertLessEqual(len(found["snippet"]), lpr.MAX_SNIPPET_CHARS)

    def test_large_text_file_uses_anchor_prefilter(self) -> None:
        path = self.dir / "big.py"
        body = _source(6000)
        path.write_text(body, encoding="utf-8")
        self.assertLess(path.stat().st_size, lpr.MAX_FILE_BYTES)
        stale = "    return value * 4321  # step 4321 extra\n    return value * 4322  # step 4322\n"
        started = time.perf_counter()
        found = lpr.find_closest_file_snippet(path, stale)
        elapsed = time.perf_counter() - started
        assert found is not None
        self.assertEqual(found["start_line"], 4321)
        self.assertLess(elapsed, 1.0)

    def test_safe_degradation(self) -> None:
        self.assertIsNone(lpr.find_closest_file_snippet(self.dir / "missing.py", "anything"))
        binary = self.dir / "blob.bin"
        binary.write_bytes(b"\x00\x01\x02abc\x00" * 100)
        self.assertIsNone(lpr.find_closest_file_snippet(binary, "abc"))
        huge = self.dir / "huge.txt"
        huge.write_text("line\n" * (lpr.MAX_FILE_BYTES // 5 + 10), encoding="utf-8")
        self.assertIsNone(lpr.find_closest_file_snippet(huge, "line"))
        unrelated = self.dir / "unrelated.txt"
        unrelated.write_text("aaaa\nbbbb\ncccc\n", encoding="utf-8")
        self.assertIsNone(lpr.find_closest_file_snippet(unrelated, "zebra quokka xylophone 12345 ###"))
        self.assertIsNone(lpr.find_closest_file_snippet(unrelated, "   \n"))
        self.assertIsNone(lpr.find_closest_file_snippet(self.dir, "aaaa"))


class AugmentPatchFailureTests(unittest.TestCase):
    def setUp(self) -> None:
        lpr.reset_patch_recovery()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "mod.py"
        self.path.write_text(_source(30), encoding="utf-8")
        self.args = {"path": str(self.path), "old_string": "    return value * 10  # stp 10\n", "new_string": "x"}

    def tearDown(self) -> None:
        lpr.reset_patch_recovery()

    def _fail(self, session: str = "s1", args: dict | None = None) -> str:
        out = lpr.augment_patch_failure(session, "patch", args or self.args, MISMATCH)
        assert out is not None
        return out

    def test_first_mismatch_keeps_error_and_adds_snippet(self) -> None:
        out = self._fail()
        self.assertTrue(out.startswith(MISMATCH + "\n\n"))
        self.assertIn(lpr.RECOVERY_MARKER, out)
        self.assertIn("lines 10-10", out)
        self.assertIn("10|    return value * 10  # step 10", out)
        self.assertNotIn("read_file(", out)

    def test_second_mismatch_adds_fallback_hint(self) -> None:
        self._fail()
        out = self._fail()
        self.assertIn("2 consecutive patch mismatches on this file", out)
        self.assertIn(f"read_file(path={str(self.path)!r}, offset=7, limit=7)", out)
        self.assertNotIn("write_file", out)

    def test_success_returns_none_and_clears_streak(self) -> None:
        self._fail()
        self.assertIsNone(lpr.augment_patch_failure("s1", "patch", self.args, SUCCESS))
        self.assertNotIn("read_file(", self._fail())

    def test_streak_is_per_session_and_file(self) -> None:
        self._fail("s1")
        self.assertNotIn("read_file(", self._fail("s2"))
        other = Path(self._tmp.name) / "other.py"
        other.write_text(_source(5), encoding="utf-8")
        self.assertNotIn("read_file(", self._fail("s1", {"path": str(other), "old_string": "def func_3(value):"}))
        self.assertIn("read_file(", self._fail("s1"))

    def test_reset_by_session(self) -> None:
        self._fail("s1")
        self._fail("s2")
        lpr.reset_patch_recovery("s1")
        self.assertNotIn("read_file(", self._fail("s1"))
        self.assertIn("read_file(", self._fail("s2"))

    def test_degrades_without_snippet(self) -> None:
        for args in (
            {"path": str(Path(self._tmp.name) / "missing.py"), "old_string": "foo"},
            {"path": str(self.path), "old_string": "zebra quokka xylophone ###"},
            {"path": str(self.path)},
        ):
            lpr.reset_patch_recovery()
            out = self._fail(args=args)
            self.assertTrue(out.startswith(MISMATCH))
            self.assertIn("No close match", out)
        out = self._fail(args={"path": str(self.path)})
        self.assertIn("offset=1, limit=200", out)

    def test_inactive_or_irrelevant_returns_none(self) -> None:
        self.assertIsNone(lpr.augment_patch_failure("s1", "patch", self.args, MISMATCH, active=False))
        self.assertIsNone(lpr.augment_patch_failure("s1", "write_file", self.args, MISMATCH))
        self.assertIsNone(lpr.augment_patch_failure("s1", "patch", None, MISMATCH))
        self.assertIsNone(lpr.augment_patch_failure("s1", "patch", {"old_string": "x"}, MISMATCH))
        self.assertIsNone(lpr.augment_patch_failure("s1", "patch", self.args, json.dumps({"success": False, "error": "Permission denied"})))
        self.assertIsNone(lpr.augment_patch_failure("s1", "patch", self.args, self._fail()))


if __name__ == "__main__":
    unittest.main()
