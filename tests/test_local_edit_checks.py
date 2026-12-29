"""Observed diff evidence for focused Python repairs."""

from __future__ import annotations

from difflib import unified_diff
import json
import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh.local_edit_checks import patch_risk

_REQUEST = "Fix select_sample(records) in sampler.py. Do not modify the input list."
_BEFORE = "def select_sample(records):\n    pending = []\n    return pending\n"


def _batches(body: str, original: str = _BEFORE, path: str = "sampler.py"):
    return _change(path, original, [original.splitlines()[0], *("    " + row for row in body.splitlines())])


def _change(path: str, original: str, after: list[str]):
    lines = original.splitlines()
    reads = [(json.dumps({"path": path}), {
        "content": "\n".join(f"{i}|{row}" for i, row in enumerate(lines, 1)),
        "total_lines": len(lines), "file_size": len(original.encode()), "truncated": False,
    })]
    dest = "/work/project/" + path
    diff = unified_diff(lines, after, "a/" + dest, "b/" + dest, lineterm="")
    padded = [s.ljust(72) if s.startswith(("+ ", "- ")) else s for s in diff]
    patches = [({"path": "./" + path}, {
        "diff": "\n".join(padded) + "\n", "success": True, "files_modified": [dest],
    })]
    return reads, patches


class LocalEditChecksTest(unittest.TestCase):
    def test_coverage_requires_exact_read_set_and_a_verified_diff_subset(self):
        a, first = _batches("return []")
        b, second = _batches("return records[:2]", path="lib/other.py")
        c, third = _batches("return records[:3]", path="third.py")
        instruction = "Repair sampler.py, lib/other.py and third.py."
        names = ["sampler.py", "lib/other.py", "third.py"]
        reads = b + a + c

        def check(edits, paths=names, sources=reads):
            return patch_risk(instruction, sources, edits, targets=paths)

        notice = check(first)
        self.assertTrue(notice)
        self.assertNotIn("sampler", notice)
        self.assertEqual(check(third + first, names[::-1]), notice)
        self.assertEqual(check(third + first + second), "")
        self.assertEqual(check(first + first), "")
        self.assertEqual(check(first, names[:2]), "")
        self.assertEqual(check(first, [*names[:2], "unrelated.py"]), "")
        self.assertEqual(check(first, names, b + a + b), "")
        self.assertEqual(check(first, names, a + b), "")
        self.assertEqual(check([]), "")
        self.assertEqual(check(first, None), "")
        rargs, rdata = c[0]
        self.assertEqual(check(first, sources=a + b + [(rargs, rdata | {"truncated": True})]), "")
        args, result = first[0]
        for fields in ({"diff": "-x\n+y"}, {"no_change": True}, {"success": False}, {"blocked": True},
                       {"files_modified": ["/work/project/other.py"]}, {"error": "refused"}):
            self.assertEqual(check(second + [(args, result | fields)]), "")

    def test_new_parameter_mutation_and_repeated_initializer_get_one_warning(self):
        for change in ("pending.append(records.pop())", "records[0] = 1", "del records[0]", "records.sort()"):
            with self.subTest(change=change):
                reads, patches = _batches("pending = []\npending = []\n" + change + "\nreturn pending")
                patches[0] = (json.dumps(patches[0][0]), patches[0][1])
                hint = patch_risk(_REQUEST, reads, patches)
                self.assertTrue(hint)
                mutation = patch_risk(_REQUEST, *_batches(change + "\nreturn []"))
                duplicate = patch_risk("Edit sampler.py.", reads, patches)
                self.assertTrue(mutation and duplicate)
                self.assertNotEqual(mutation, duplicate)
                self.assertEqual(hint, mutation + " " + duplicate)
                for text in ("sampler", "records", "pending", "select_sample", "[OMH]"):
                    self.assertNotIn(text, hint)

    def test_multiple_preserved_inputs(self):
        original = "def partition(entries, categories):\n    return []"
        hint = patch_risk("Correct sampler.py and preserve both input lists.",
                          *_batches("return [categories.pop()]", original))
        self.assertTrue(hint)

    def test_decline_unproven_or_unrequested_mutation(self):
        for body in ("records = records.copy()\nreturn records.pop()", "return records.copy().pop()",
                     "pending = []\npending.append(1)\nreturn pending", "return 'records.pop()'",
                     "return [records.pop() for records in []]", "def f(records):\n    return records.pop()"):
            with self.subTest(body=body):
                self.assertEqual(patch_risk(_REQUEST, *_batches(body)), "")
        for instruction in ("Change sampler.py in place.", "In sampler.py preserve input order.",
                            "Fix sampler.py. Do not preserve the input list.", "Never modify the input."):
            with self.subTest(instruction=instruction):
                self.assertEqual(patch_risk(instruction, *_batches("records.sort()")), "")
        original = "def sample(records):\n    records.sort()\n    return []"
        self.assertEqual(patch_risk(_REQUEST, *_batches("records.sort()\nreturn records[:1]", original)), "")
        original = "def sample(records, output):\n    return []"
        self.assertEqual(patch_risk(_REQUEST, *_batches("output.append(1)", original)), "")

    def test_duplicate_literal_only_at_adjacent_patch_boundary(self):
        batches = _batches("pending = []\npending = []\nreturn pending")
        self.assertTrue(patch_risk("Edit sampler.py.", *batches))
        for body in ("pending = []\npending = {}\nreturn pending", "x = []\nx = []\nreturn x",
                     "pending = []\nprint(pending)\npending = []"):
            self.assertEqual(patch_risk(_REQUEST, *_batches(body)), "")
        original = "def sample(records):\n    item = next(records)\n    return item"
        self.assertEqual(patch_risk(_REQUEST, *_batches("item = next(records)\nitem = next(records)", original)), "")

    def test_import_ban_requires_a_new_import_statement(self):
        request = "Fix sampler.py. No new imports."
        module = _change("sampler.py", _BEFORE, ["import math", *_BEFORE.splitlines()])
        first = patch_risk(request, *module)
        self.assertTrue(first)
        for ban in ("No imports.", "Do not add imports.", "Never import anything.", "Fix it without imports.",
                    "Use built-ins only, with no imports, helper files or extra tools."):
            for source in ("import itertools", "from itertools import groupby", "from itertools import groupby as group"):
                with self.subTest(ban=ban, source=source):
                    self.assertEqual(patch_risk("Fix sampler.py. " + ban, *_batches(source + "\nreturn []")), first)
        old = "from math import (\n    ceil,\n)\n"
        self.assertEqual(patch_risk(request, *_change("sampler.py", old, [
            "from math import (", "    ceil,", "    floor,", ")",
        ])), first)
        for expression in ("# import math", "name = 'from collections import deque'", "important = 1"):
            self.assertEqual(patch_risk(request, *_batches(expression + "\nreturn records")), "")
        pre = "def f(records):\n    import math\n    return records"
        for body in ("import math\nreturn []", "counts = []\nimport math\nreturn counts"):
            self.assertEqual(patch_risk(request, *_batches(body, pre)), "")

    def test_import_guidance_does_not_infer_a_blanket_ban(self):
        changes = _batches("import math\nreturn []")
        for other in ("Do not import secrets.", "No third-party imports.", "No imports in tests.",
                      "No imports from plugins.", "No imports, except math.", "No imports. You may import math.",
                      "No new dependencies.", "Preserve the imports.", "Use a library with no imports required.",
                      "The literal 'No imports.' must be preserved."):
            with self.subTest(other=other):
                self.assertEqual(patch_risk("Fix sampler.py. " + other, *changes), "")

    def test_import_ban_applies_to_a_complete_permutation_only(self):
        request = "Repair sampler.py, lib/x.py, lib/y.py, lib/z.py and lib/w.py. No imports."
        reads, patches = _batches("from math import ceil\nreturn []")
        expected = patch_risk(request, reads, patches)
        self.assertTrue(expected)
        for filename in ("lib/x.py", "lib/y.py", "lib/z.py"):
            read, patch = _batches("return records[:1]", path=filename)
            reads.extend(read)
            patches.extend(patch)
            self.assertEqual(patch_risk(request, reads, patches[::-1]), expected)
            self.assertEqual(patch_risk(request, reads[::-1], patches), expected)
        fifth_read, fifth_patch = _batches("return []", path="lib/w.py")
        self.assertEqual(patch_risk(request, reads + fifth_read, patches + fifth_patch), "")
        self.assertEqual(patch_risk(request, reads, patches[:-1]), "")
        self.assertEqual(patch_risk(request, reads[:-1], patches), "")
        self.assertEqual(patch_risk(request, reads, patches[:-1] + patches[:1]), "")
        self.assertEqual(patch_risk(request, reads[:-1] + reads[:1], patches), "")
        self.assertEqual(patch_risk(request, reads, patches[:-1] + fifth_patch), "")

    def test_failed_peer_or_unmatched_hunk_blocks_import_advice(self):
        request = "Repair sampler.py and other.py. No imports."
        reads, patches = _batches("import math\nreturn []")
        other, changes = _batches("return records[:1]", path="other.py")
        rargs, read = other[0]
        args, result = changes[0]
        self.assertTrue(patch_risk(request, reads + other, patches + changes))
        for fields in ({"success": False}, {"error": "read failed"}, {"truncated": True}, {"file_size": 2}):
            self.assertEqual(patch_risk(request, reads + [(rargs, read | fields)], patches + changes), "")
        for fields in ({"success": False}, {"error": "write failed"}, {"truncated": True}, {"no_change": True},
                       {"blocked": True}, {"approval_required": True}, {"lint": {"status": "failed"}},
                       {"files_modified": ["/elsewhere/other.py"]}, {"resolved_path": "/elsewhere/other.py"},
                       {"diff": result["diff"].replace("pending", "stale")},
                       {"files_modified": ["/tmp/other.py"], "diff": result["diff"].replace("/work/project", "/tmp")}):
            self.assertEqual(patch_risk(request, reads + other, patches + [(args, result | fields)]), "")
        self.assertEqual(patch_risk(request, reads + other, patches + [({"path": "sampler.py"}, result)]), "")
        self.assertEqual(patch_risk(request, reads + other, patches + [("{", result)]), "")

    def test_input_preservation_does_not_transfer_across_multiple_files(self):
        request = "Repair sampler.py and other.py. No imports. Preserve the input list."
        reads, patches = _batches("return records.pop()")
        other, changes = _batches("return []", path="other.py")
        self.assertTrue(patch_risk(request, reads, patches))
        self.assertEqual(patch_risk(request, reads + other, patches + changes), "")

    def test_mismatched_or_incomplete_evidence(self):
        reads, patches = _batches("return records.pop()")
        args, actual = patches[0]
        for bad in ({"files_modified": ["/work/elsewhere.py"]},
                    {"diff": actual["diff"].replace("-    pending", "-    different")},
                    {"diff": actual["diff"].replace("-1,3", "-1,2")},
                    {"diff": actual["diff"] + "\n@@ -8 +8 @@\n-1\n+2"},
                    {"diff": actual["diff"] + " " * 16384}):
            self.assertEqual(patch_risk(_REQUEST, reads, [(args, actual | bad)]), "")
        for bad_args in ({"path": "elsewhere.py"}, "{", None):
            self.assertEqual(patch_risk(_REQUEST, reads, [(bad_args, actual)]), "")
        for bad in ({"truncated": True}, {"total_lines": 4}, {"file_size": 0}):
            self.assertEqual(patch_risk(_REQUEST, [(reads[0][0], reads[0][1] | bad)], patches), "")
        self.assertEqual(patch_risk(_REQUEST, reads * 2, patches), "")
        self.assertEqual(patch_risk(_REQUEST, reads, patches * 2), "")
        self.assertEqual(patch_risk(_REQUEST, *_batches("records.sort(\nreturn records")), "")
