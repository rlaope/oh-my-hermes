"""Exercise end-of-turn JSON reporting from explicit workspace observations."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _platform_support import requires_secure_dir_io

load_local_package()

from omh.plugin_bundle.omh import local_deliverable as report  # noqa: E402


class RequestTests(unittest.TestCase):
    def test_recognizes_an_explicit_inventory_and_keeps_only_two_fields(self):
        request = (
            "Fix the bug. Return JSON with changed_paths.\n\n"
            "Write the final machine answer as JSON to `.result.json` in the working directory. "
            "Do not include prose in that file."
        )
        spec = report.parse_deliverable(request)
        self.assertEqual(spec, report.Deliverable(".result.json", True))
        self.assertEqual(set(vars(spec)), {"path", "changed_paths"})

    def test_explicit_file_does_not_always_require_an_inventory(self):
        for text in (
            "Write JSON to `report.json`.",
            "Please save the result as JSON to report.json",
            "결과를 `report.json`에 JSON으로 저장해 주세요.",
            "JSON을 report.json에 저장해줘",
            "Do not include changed_paths. Write JSON to report.json.",
            "Do not return JSON with changed_paths. Write JSON to report.json.",
        ):
            with self.subTest(text=text):
                self.assertEqual(report.parse_deliverable(text), report.Deliverable("report.json", False))

    def test_relative_directory_and_korean_inventory(self):
        self.assertEqual(report.parse_deliverable(
            "changed_paths를 포함해 주세요. 결과를 JSON으로 `out/result.json`에 작성해 주세요."
        ), report.Deliverable("out/result.json", True))

    def test_mentions_ambiguity_and_unsafe_destinations_do_not_select_a_file(self):
        for text in (
            None, [], "Read report.json", "Should I write JSON to result.json?",
            "Don't write JSON to `report.json`.", "Write JSON to report.json.bak.",
            "Write JSON to `truncated.json", "Write JSON to 'mismatched.json`",
            "Write JSON to a.json. Save JSON to b.json.", "Write JSON to ../out.json",
            "Write JSON to /tmp/out.json", "Write JSON to .git/log.json",
            "Write JSON to credentials.json", "Write JSON to out//result.json",
            "Write JSON to report.json" + " " * 65_536,
        ):
            with self.subTest(text=str(text)[:45]):
                self.assertIsNone(report.parse_deliverable(text))

    def test_only_instructions_outside_examples_set_the_contract(self):
        for example in ("> Write JSON to example.json.", "    Write JSON to example.json.",
                        "```text\nWrite JSON to example.json.\n```",
                        "~~~~\n```\nWrite JSON to example.json.\n~~~~"):
            with self.subTest(example=example):
                self.assertIsNone(report.parse_deliverable(example))
                self.assertEqual(report.parse_deliverable(
                    example + "\n> Return JSON with changed_paths.\nWrite JSON to real.json."
                ), report.Deliverable("real.json", False))
        self.assertIsNone(report.parse_deliverable("```\nWrite JSON to example.json."))

    def test_static_reminders_do_not_echo_arbitrary_values(self):
        self.assertEqual(report.explain(()), "")
        self.assertIn("changed_paths", report.explain(("scope_mismatch",)))
        self.assertNotIn("private", report.explain(("private.json",)))


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.dest = self.root / "out" / "answer.json"
        self.dest.parent.mkdir()
        self.spec = report.Deliverable("out/answer.json", True)
        self.observed = [self.spec.path, "source.py"]

    def inspect(self, body, paths=None):
        self.dest.write_text(json.dumps(body), encoding="utf-8")
        return report.inspect_deliverable(self.spec, str(self.root), self.observed if paths is None else paths)

    def test_observation_is_required_even_if_a_valid_previous_report_exists(self):
        self.dest.write_text('{"changed_paths":["source.py"]}', encoding="utf-8")
        with patch.object(report, "read_workspace_text", side_effect=AssertionError):
            for root, paths, reason in (
                (None, self.observed, "scope_unchecked"),
                (".", self.observed, "scope_unchecked"),
                (str(self.root), [], "deliverable_unobserved"),
                (str(self.root), ["source.py"], "deliverable_unobserved"),
                (str(self.root), "out/answer.json", "scope_unchecked"),
                (str(self.root), [self.spec.path, None], "scope_unchecked"),
                (str(self.root), ["a.py"] * 257, "scope_unchecked"),
            ):
                with self.subTest(root=root, reason=reason):
                    self.assertEqual(report.inspect_deliverable(self.spec, root, paths), (reason,))

    @requires_secure_dir_io
    def test_equivalent_host_paths_are_deduplicated_but_inventory_is_exact(self):
        (self.root / "source.py").write_text("x = 1", encoding="utf-8")
        paths = ["./source.py", str(self.root / "source.py"), str(self.dest), "renamed.py"]
        self.assertEqual(self.inspect({"changed_paths": ["renamed.py", "source.py"]}, paths), ())
        for invalid in (
            None, [], "source.py", [12, "renamed.py"], ["source.py", "source.py"],
            ["source.py", "renamed.py", self.spec.path], [str(self.root / "source.py"), "renamed.py"],
            ["../source.py", "renamed.py"], ["./source.py", "renamed.py"], ["source.py", "extra.py"],
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.inspect({"changed_paths": invalid}, paths), ("scope_mismatch",))

    @requires_secure_dir_io
    def test_an_inventory_cannot_count_the_report_as_the_work(self):
        self.assertEqual(self.inspect({"changed_paths": []}, [self.spec.path]), ())
        self.assertEqual(self.inspect({"changed_paths": [self.spec.path]}, [self.spec.path]), ("scope_mismatch",))
        self.assertEqual(report.inspect_deliverable(
            report.Deliverable(self.spec.path, False), str(self.root), {self.spec.path},
        ), ())

    @requires_secure_dir_io
    def test_declared_but_missing_report(self):
        self.assertEqual(report.inspect_deliverable(
            self.spec, str(self.root), self.observed,
        ), ("deliverable_missing",))

    @requires_secure_dir_io
    def test_missing_field_and_nonstandard_json(self):
        self.assertEqual(self.inspect({"ok": True}), ("scope_mismatch",))
        for raw in (b"", b"{}", b"1", b"[]", b'{"x": Infinity}', b'{"x": NaN}',
                    b'{"changed_paths": [], "changed_paths": ["source.py"]}',
                    b'{"x":"\xff"}', b'{"x":1} trailing', b"[" * 5000 + b"]" * 5000):
            with self.subTest(raw=raw[:32]):
                self.dest.write_bytes(raw)
                self.assertEqual(report.inspect_deliverable(
                    self.spec, str(self.root), self.observed,
                ), ("deliverable_invalid",))

    @requires_secure_dir_io
    def test_workspace_reader_enforces_bound_and_strict_format(self):
        src = self.root / "example.py"
        src.write_bytes(b"a" * 65_536)
        self.assertEqual(len(report.read_workspace_text(str(self.root), src.name)), 65_536)
        src.write_bytes(b"a" * 65_537)
        with self.assertRaises(ValueError):
            report.read_workspace_text(str(self.root), src.name)
        self.assertEqual(self.inspect({"changed_paths": ["source.py"], "x": "a" * 65_536}),
                         ("scope_unchecked",))

    def test_untrusted_paths_and_aliases_cannot_trigger_a_report_read(self):
        with patch.object(report, "read_workspace_text", side_effect=AssertionError):
            for bad in ("../file.py", "/outside", "x//file.py", "a/./file.py", "C:\\file.py",
                        "x/../file.py", "file.py\0", "a%2fsource.py", "file.py."):
                with self.subTest(path=bad):
                    self.assertEqual(report.inspect_deliverable(
                        self.spec, str(self.root), [self.spec.path, bad],
                    ), ("scope_unchecked",))
            for bad in (".env.json", "secret.json", "auth.json", ".ssh/data.json", "foo.py", "../foo.json"):
                with self.subTest(report=bad):
                    self.assertEqual(report.inspect_deliverable(
                        report.Deliverable(bad, False), str(self.root), [bad],
                    ), ("scope_unchecked",))

    @requires_secure_dir_io
    def test_rejects_symlinks_hard_links_and_non_regular_files(self):
        target = self.root / "target.json"
        target.write_text('{"changed_paths": ["source.py"]}', encoding="utf-8")
        for create in (lambda: self.dest.symlink_to(target), lambda: os.link(target, self.dest),
                       lambda: os.mkfifo(self.dest)):
            create()
            self.assertEqual(report.inspect_deliverable(
                self.spec, str(self.root), self.observed,
            ), ("scope_unchecked",))
            self.dest.unlink()
        self.dest.parent.rmdir()
        self.dest.parent.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(report.inspect_deliverable(
            self.spec, str(self.root), self.observed,
        ), ("scope_unchecked",))

    @requires_secure_dir_io
    def test_a_host_path_cannot_use_a_symlink_alias(self):
        (self.root / "source.py").symlink_to(self.root / "target.py")
        self.assertEqual(self.inspect({"changed_paths": ["source.py"]}), ("scope_unchecked",))

    def test_missing_descriptor_support_stays_inconclusive(self):
        with patch.object(os, "supports_dir_fd", set()):
            self.assertEqual(self.inspect({"changed_paths": ["source.py"]}), ("scope_unchecked",))
