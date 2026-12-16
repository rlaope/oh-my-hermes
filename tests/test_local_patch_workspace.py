"""Task-scoped recovery for failed local patches through the result hook."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules
from _platform_support import requires_secure_dir_io, requires_symlinks

load_local_package()

from omh.plugin_bundle.omh import local_deliverable, local_patch_recovery as recovery  # noqa: E402
from omh.plugin_bundle.omh.hooks import result_transforms as hooks  # noqa: E402

_MISS = json.dumps({"success": False, "error": "Could not find a match for old_string"})
_OK = json.dumps({"success": True, "diff": "old_string not found in a comment"})
_SID = "patch-workspace"


class PatchWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.other = self.root / "other"
        self.other.mkdir()
        self.backend = SimpleNamespace(
            _resolve_base_dir=lambda task, container_paths: self.other if task == "other" else self.root,
            _terminal_env_type_for_task=lambda task: "local",
            _uses_container_paths=lambda task: False,
        )
        self.enterContext(patch_modules({"tools.file_tools_paths": self.backend}))
        self.enterContext(patch.object(hooks, "is_local_session_active", return_value=True))
        self.transform = self.enterContext(patch.object(hooks, "_transform_tool_result", return_value=None))
        self.guard = self.enterContext(patch.object(hooks, "record_local_tool_outcome"))
        self.enterContext(patch.object(recovery, "_path_key", side_effect=AssertionError("process cwd lookup")))
        self.addCleanup(recovery.reset_patch_recovery, _SID)

    def call(self, result=_MISS, *, path="calc.py", old="return val + 1", tool="patch", status="ok", **kwargs):
        return hooks.transform_tool_result(
            session_id=_SID, tool_name=tool, result=result, status=status,
            args={"path": path, "old_string": old, "new_string": "return 1"}, **kwargs,
        )

    def test_multiple_matches_need_scope_not_a_best_guess_or_global_replace(self):
        errors = (
            "Found 4 matches for old_string. Provide more context to make it unique, "
            "or use replace_all=True. Matches:\n  L1: # count=3\n  L2: default(count=3)",
            "Found 12 approximate matches via the 'trim' strategy",
        )
        with patch.object(local_deliverable, "read_workspace_text") as read:
            for error in errors:
                raw = json.dumps({"success": False, "error": error})
                self.assertTrue(recovery.is_patch_mismatch_error(raw))
                self.transform.return_value = raw + "\nHost note"
                out = self.call(raw)
                self.assertTrue(out.startswith(self.transform.return_value))
                self.assertIn("unique surrounding text", out)
                self.assertIn("only if every match is in scope", out)
                self.assertNotIn("Closest match", out)
                self.assertTrue(self.guard.call_args.kwargs["is_error"])
                self.transform.return_value = None
                self.assertIsNone(self.call(out))
                self.assertIsNone(self.call(json.dumps({"success": True, "diff": error})))
                self.assertIsNone(self.call(raw[:-2]))
            read.assert_not_called()

    @requires_secure_dir_io
    def test_task_root_only_and_streaks_follow_current_workspace(self):
        (self.root / "calc.py").write_text("return value + 1\n", encoding="utf-8")
        (self.other / "calc.py").write_text("return value + 2\n", encoding="utf-8")
        first = self.call(task_id="a")
        self.assertIn("1|return value + 1", first)
        self.assertNotIn("read_file(", first)
        separate = self.call(task_id="b")
        self.assertNotIn("read_file(", separate)
        another = self.call(task_id="other")
        self.assertIn("1|return value + 2", another)
        self.assertNotIn("1|return value + 1", another)
        self.assertIn("read_file(path='calc.py', offset=1, limit=1)", self.call(path="./calc.py", task_id="a"))
        self.assertIsNone(self.call(_OK, task_id="a"))
        self.assertNotIn("read_file(", self.call(task_id="a"))
        self.backend._resolve_base_dir = lambda task, container_paths: self.other
        switched = self.call(task_id="a")
        self.assertNotIn("read_file(", switched)
        self.assertIn("1|return value + 2", switched)

    @requires_secure_dir_io
    def test_no_task_id_uses_confirmed_default_and_keeps_existing_annotations(self):
        target = self.root / "calc.py"
        target.write_text("return val + 2\n", encoding="utf-8")
        self.backend._resolve_base_dir = lambda task, container_paths: self.root if task == "default" else None
        self.transform.return_value = _MISS + "\nannotation"
        with patch.object(local_deliverable, "read_workspace_text", wraps=local_deliverable.read_workspace_text) as read:
            result = self.call(path=str(target), status="error")
            read.assert_called_once_with(str(self.root), "calc.py")
        self.assertTrue(result.startswith(self.transform.return_value))
        self.assertIn("1|return val + 2", result)
        self.assertNotIn(str(self.root), result)

    def test_missing_remote_or_unconfirmed_workspace_never_falls_back_to_local_paths(self):
        (self.root / "calc.py").write_text("return val + 1\n", encoding="utf-8")
        with patch.object(local_deliverable, "read_workspace_text") as read:
            with patch_modules({"tools.file_tools_paths": None}):
                self.assertIsNone(self.call(path=str(self.root / "calc.py")))
            self.backend._terminal_env_type_for_task = lambda task: "ssh"
            self.assertIsNone(self.call(task_id="remote"))
            self.backend._terminal_env_type_for_task = lambda task: "local"
            self.backend._uses_container_paths = lambda task: True
            self.assertIsNone(self.call(task_id="container"))
            self.backend._uses_container_paths = lambda task: False
            self.backend._resolve_base_dir = lambda task, container_paths: "relative"
            self.assertIsNone(self.call())
            read.assert_not_called()

    def test_missing_file_unsafe_paths_and_non_text_have_no_recovery(self):
        (self.root / "binary.py").write_bytes(b"return val + 1\x00")
        (self.root / "invalid.py").write_bytes(b"return val + 1\xff")
        (self.root / "large.py").write_bytes(b"return val + 1\n" * 10_000)
        (self.root / "secret.py").write_text("return val + 1\n", encoding="utf-8")
        for path in ("missing.py", "../calc.py", ".private/code.py", "secret.py", str(self.root / "secret.py"),
                     "binary.py", "invalid.py", "large.py", str(self.root / "binary.py")):
            with self.subTest(path=path):
                self.assertIsNone(self.call(path=path))
        self.assertIsNone(self.call(path=str(self.root / "calc.py"), task_id="other"))

    @requires_secure_dir_io
    @requires_symlinks
    def test_refuses_linked_file_or_parent(self):
        (self.other / "calc.py").write_text("return val + 1\n", encoding="utf-8")
        (self.root / "calc.py").symlink_to(self.other / "calc.py")
        (self.root / "dir").symlink_to(self.other, target_is_directory=True)
        self.assertIsNone(self.call())
        self.assertIsNone(self.call(path="dir/calc.py"))

    def test_guard_sees_host_outcome_and_only_real_misses_probe_workspace(self):
        with patch.object(recovery.local_edit_guard, "_root") as root:
            for result, status, expected in (
                (_OK, "ok", False), (_OK, "error", True),
                ({"success": False}, "ok", True), ('{"success":false}', "ok", True),
                ('{"success":true,"no_change":true}', "ok", True),
                ('{"error":"permission denied"}', "ok", True),
                ('{"error":"file not found"}', "ok", True),
                ("", "error", True), ("{}", "ok", True), ("truncated", "ok", True),
                ('{"success": true, "error": "old_string not found"', "ok", True),
                ("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n", "ok", True),
            ):
                with self.subTest(result=result, status=status):
                    self.assertIsNone(self.call(result, status=status))
                    self.assertIs(self.guard.call_args.kwargs["is_error"], expected)
            self.assertIsNone(self.call(old="   "))
            self.assertIsNone(self.call(old="x" * (recovery.MAX_SNIPPET_CHARS + 1)))
            root.assert_not_called()

    def test_plain_mismatch_with_diff_never_confirms_an_edit(self):
        message = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\nold_string not found"
        self.assertEqual(recovery.classify_patch_result(message), (None, "mismatch"))

    def test_one_profile_lookup_per_file_result(self):
        status = hooks.local_session_status
        for tool in ("read_file", "write_file", "patch"):
            with self.subTest(tool=tool), patch.object(status, "_key", wraps=status._key) as key:
                self.call(_OK, tool=tool, hermes_home=str(self.root))
                key.assert_called_once()

    def test_local_status_and_recovery_share_one_patch_decode(self):
        with patch.object(recovery.json, "loads", wraps=json.loads) as decode:
            self.call(_OK)
            decode.assert_called_once_with(_OK)
        with patch.object(hooks, "classify_patch_result") as classify:
            self.call(tool="read_file")
            with patch.object(hooks, "is_local_session_active", return_value=False):
                self.call()
            classify.assert_not_called()
