"""Net edit accounting and conservative JSON argument repair."""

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

from omh.plugin_bundle.omh import local_inventory as inventory  # noqa: E402


@requires_secure_dir_io
class NetInventoryTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = str(self.workspace)
        self.src = self.workspace / "source.py"
        self.src.write_bytes(b"value = 1\r\n")
        self.ledger = inventory.NetInventory()

    def write(self, path, data):
        self.ledger.before(self.root, str(path))
        path.write_bytes(data)
        self.ledger.after(self.root, "./" + path.name)

    def test_repeated_edits_keep_the_first_baseline_and_compare_bytes(self):
        self.assertIsNone(self.ledger.net_paths(self.root))
        self.write(self.src, b"value = 2\n")
        self.write(self.src, b"value = 1\n")
        self.assertEqual(self.ledger.net_paths(self.root), {"source.py"})
        self.write(self.src, b"value = 1\r\n")
        self.assertEqual(self.ledger.net_paths(self.root), frozenset())
        self.assertTrue(self.ledger.covers(self.root, ["source.py"]))
        self.write(self.src, b"value = 3\n")
        self.assertEqual(self.ledger.net_paths(self.root), {"source.py"})
        self.assertNotIn("value =", repr(vars(self.ledger)))

    def test_absence_is_distinct_from_empty_and_deletion_is_a_change(self):
        new = self.workspace / "new.py"
        self.write(new, b"")
        self.assertEqual(self.ledger.net_paths(self.root), {"new.py"})
        for path in (new, self.src):
            self.ledger.before(self.root, path.name)
            path.unlink()
            self.ledger.after(self.root, path.name)
        self.assertEqual(self.ledger.net_paths(self.root), {"source.py"})
        self.write(self.src, b"")
        self.assertEqual(self.ledger.net_paths(self.root), {"source.py"})

    def test_host_authority_preserves_unknown_paths_and_does_not_expand_reads(self):
        self.write(self.src, self.src.read_bytes())
        self.write(self.workspace / "tests.py", b"assert True")
        self.ledger.invalidate()
        self.assertIsNone(self.ledger.net_paths(self.root))
        self.assertFalse(self.ledger.covers(self.root, ["source.py"]))
        observed = [str(self.src), "./source.py", "moved.txt", "secret.json", "report.json"]
        with patch.object(inventory, "read_workspace_text", wraps=inventory.read_workspace_text) as read:
            self.assertEqual(self.ledger.net_paths(self.root, observed), {"moved.txt", "secret.json", "report.json"})
            read.assert_called_once_with(self.root, "source.py")
        for paths in (b"source.py", "source.py", ["./../bad"], ["source.py"] * 257, [None]):
            self.assertIsNone(self.ledger.net_paths(self.root, paths))

    def test_pending_and_failed_edits_do_not_contribute_a_write(self):
        self.write(self.src, b"value = 3")
        self.assertTrue(self.ledger.covers(self.root, []))
        self.assertTrue(self.ledger.before(self.root, "other.py"))
        self.assertIsNone(self.ledger.net_paths(self.root))
        self.assertFalse(self.ledger.covers(self.root, []))
        self.ledger.after(self.root, "other.py", success=False)
        self.assertFalse(self.ledger.covers(self.root, ["other.py"]))
        self.assertEqual(self.ledger.net_paths(self.root), {"source.py"})
        self.assertTrue(self.ledger.covers(self.root, ["other.py"]))
        for bad in (["unknown.py"], ["source.py", "unknown.py"], [[]], [None], "source.py", None):
            self.assertFalse(self.ledger.covers(self.root, bad))
        self.ledger.after(self.root, "unpaired.py")
        self.assertIsNone(self.ledger.net_paths(self.root))
        self.assertEqual(self.ledger.net_paths(self.root, ["unpaired.py"]), {"unpaired.py"})

    def test_unchanged_failure_and_omission_are_reconciled_in_one_pass(self):
        self.write(self.workspace / "test_math.py", b"assert True")
        self.ledger.before(self.root, "source.py")
        self.ledger.after(self.root, "source.py", success=False)
        with patch.object(inventory, "_digest", wraps=inventory._digest) as digest:
            paths = self.ledger.net_paths(self.root)
            repaired = inventory.repair_report(
                '{"changed_paths":["source.py"]}', paths,
                covers=lambda claimed: self.ledger.covers(self.root, claimed),
            )
            self.assertEqual(repaired, '{"changed_paths":["test_math.py"]}')
            self.assertFalse(self.ledger.covers(self.root, ["unknown.py"]))
            self.assertCountEqual([c.args[1] for c in digest.call_args_list], ["source.py", "test_math.py"])

    def test_failed_change_or_later_drift_prevents_repair_even_when_not_claimed(self):
        for during_edit in (True, False):
            with self.subTest(during_edit=during_edit):
                self.ledger = inventory.NetInventory()
                self.src.write_bytes(b"original")
                self.write(self.src, b"changed")
                other = self.workspace / "other.py"
                other.write_bytes(b"initial")
                self.ledger.before(self.root, other.name)
                if during_edit:
                    other.write_bytes(b"partial")
                self.ledger.after(self.root, other.name, success=False)
                if not during_edit:
                    self.assertEqual(self.ledger.net_paths(self.root), {"source.py"})
                    other.write_bytes(b"later")
                self.assertIsNone(self.ledger.net_paths(self.root))
                self.assertFalse(self.ledger.covers(self.root, []))
                self.assertFalse(self.ledger.covers(self.root, [other.name]))
                self.assertEqual(self.ledger.net_paths(self.root, ["source.py", other.name]),
                                 {"source.py", other.name})

    def test_repeated_failed_retries_retain_success_only_if_unchanged(self):
        self.write(self.src, b"value = 2")
        for _ in range(2):
            self.assertTrue(self.ledger.before(self.root, self.src.name))
            self.ledger.after(self.root, self.src.name, success=False)
            self.assertFalse(self.ledger.covers(self.root, [self.src.name]))
            self.assertEqual(self.ledger.net_paths(self.root), {self.src.name})
            self.assertTrue(self.ledger.covers(self.root, [self.src.name]))
        self.ledger.before(self.root, self.src.name)
        self.src.write_bytes(b"value = 3")
        self.ledger.after(self.root, self.src.name, success=False)
        self.assertIsNone(self.ledger.net_paths(self.root))

    def test_success_after_an_unchanged_failure_counts_as_an_edit(self):
        self.ledger.before(self.root, self.src.name)
        self.ledger.after(self.root, self.src.name, success=False)
        self.assertEqual(self.ledger.net_paths(self.root), frozenset())
        self.write(self.src, b"new")
        self.assertEqual(self.ledger.net_paths(self.root), {self.src.name})

    def test_overlapping_attempts_do_not_assume_a_dispatch_order(self):
        self.write(self.src, b"value = 2")
        self.assertTrue(self.ledger.before(self.root, "source.py"))
        self.assertFalse(self.ledger.before(self.root, str(self.src)))
        self.ledger.after(self.root, "source.py")
        self.assertIsNone(self.ledger.net_paths(self.root))

    def test_mismatched_workspace_cannot_reuse_a_previous_digest(self):
        self.write(self.src, self.src.read_bytes())
        other = self.workspace / "other"
        other.mkdir()
        (other / "source.py").write_bytes(self.src.read_bytes())
        self.assertFalse(self.ledger.covers(str(other), ["source.py"]))
        self.assertIsNone(self.ledger.net_paths(str(other)))
        self.assertEqual(self.ledger.net_paths(str(other), ["source.py"]), {"source.py"})

    def test_unsafe_or_oversize_reads_withhold_repairs_and_keep_host_observations(self):
        for name, data in (("secret.json", b"{}"), ("file.txt", b""), ("big.py", b"x" * 65_537),
                           ("binary.py", b"\xff")):
            with self.subTest(name=name):
                self.ledger = inventory.NetInventory()
                self.write(self.src, b"value = 4")
                target = self.workspace / name
                target.write_bytes(data)
                self.write(target, b"# other")
                self.assertIsNone(self.ledger.net_paths(self.root))
                self.assertEqual(self.ledger.net_paths(self.root, [name]), {name})

    def test_post_edit_link_swap_is_never_read(self):
        self.write(self.src, b"modified")
        target = self.workspace / "target.py"
        target.write_bytes(b"value = 1\r\n")
        for link in (lambda: self.src.symlink_to(target), lambda: os.link(target, self.src)):
            self.src.unlink()
            link()
            self.assertIsNone(self.ledger.net_paths(self.root))
            self.assertEqual(self.ledger.net_paths(self.root, [self.src.name]), {self.src.name})

    def test_bounded_tracking_does_not_repair_from_a_partial_inventory(self):
        with patch.object(inventory, "_MAX_FILES", 1):
            self.write(self.src, b"updated")
            self.write(self.workspace / "next.py", b"updated")
            self.assertIsNone(self.ledger.net_paths(self.root))
            names = {"source.py", "next.py"}
            self.assertEqual(self.ledger.net_paths(self.root, names), names)


class ReportRepairTests(unittest.TestCase):
    def test_only_top_level_array_changes_even_with_nested_or_escaped_keys(self):
        prefix = (
            ' \n{\n "nested":{"changed_paths": ["keep.py"]},'
            ' "note": "colon: , [ ] \\"changed_paths\\"",\n "changed\\u005fpaths" : \t'
        )
        suffix = ' , "number": 2.3000e+0, "value": ["verbatim"] }\n'
        expected = frozenset({"tests/test_math.py", "src/math.py"})
        self.assertEqual(
            inventory.repair_report(prefix + '[ "extra.py" ]' + suffix, expected),
            prefix + '["src/math.py", "tests/test_math.py"]' + suffix,
        )

    def test_empty_inventory_and_noop(self):
        repair = inventory.repair_report
        self.assertEqual(repair('{"changed_paths":["a.py"]}', frozenset()), '{"changed_paths":[]}')
        self.assertIsNone(repair('{"changed_paths": ["b.py", "a.py"]}', frozenset({"a.py", "b.py"})))
        self.assertIsNone(repair('{"changed_paths":[]}', frozenset()))

    def test_claim_coverage_cannot_silently_discard_an_unobserved_file(self):
        content = '{"changed_paths":["unobserved.py"]}'
        self.assertIsNone(inventory.repair_report(content, frozenset(), covers=lambda paths: not paths))
        self.assertEqual(inventory.repair_report(
            content, frozenset(), covers=lambda paths: paths == ["unobserved.py"],
        ), '{"changed_paths":[]}')

    def test_ambiguous_invalid_or_unrequested_reports_are_untouched(self):
        for raw in (
            None, "", "[]", '{"x": 1}', '{"nested":{"changed_paths":[]}}',
            '{"changed_paths":null}', '{"changed_paths":"a.py"}', '{"changed_paths":[null]}',
            '{"changed_paths":["x.py","x.py"]}', '{"changed_paths":[], "changed_paths":[]}',
            '{"changed_paths":[], "nested":{"x":1, "x":2}}', '{"changed_paths":[], "x":NaN}',
            '{"changed_paths":[]} trailing', '{"changed_paths":[]}' + " " * 65_536,
            '{"changed_paths":[],"x":' + "[" * 5000 + "]" * 5000 + "}",
        ):
            with self.subTest(raw=str(raw)[:30]):
                self.assertIsNone(inventory.repair_report(raw, frozenset({"src.py"})))

    def test_rejects_unsafe_new_and_existing_values(self):
        for bad in ("/tmp/a.py", "./a.py", "../a.py", "secret.json", ".git/file.py", "a\n.py",
                    "a$cmd.py", "a:task.py", "f\\x.py", "a%2fb.py", "a//b.py", "a.py "):
            with self.subTest(name=bad):
                body = json.dumps({"changed_paths": [bad]})
                self.assertIsNone(inventory.repair_report(body, frozenset({"src.py"})))
                self.assertIsNone(inventory.repair_report('{"changed_paths":[]}', frozenset({bad})))

    def test_repaired_content_cannot_exceed_the_read_limit(self):
        raw = '{"changed_paths":[]}'.ljust(65_535)
        self.assertIsNone(inventory.repair_report(raw, frozenset({"added.py"})))
