"""Read-only workspace files, extended git diff/log, PR inspection, and pure-stdlib telemetry tests.

Also verifies excluded mutation/credential ops (`files.write`, `panel.pr_merge`, `OMHER_USAGE_ONLINE`) are absent.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    import fcntl
except ImportError:
    fcntl = None

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=str(cwd),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _other_ctime(lstat):
    """`lstat` as Windows with Python 3.12+ can answer it: not the ctime fstat gives for the same, unchanged file."""
    def wrapped(*a, **k):
        st = lstat(*a, **k)
        fields = {n: getattr(st, n) for n in dir(st) if n.startswith("st_")}
        return SimpleNamespace(**{**fields, "st_ctime_ns": st.st_ctime_ns - 1_000_000})
    return wrapped


class StableReadTests(unittest.TestCase):
    """An unchanged file is read although lstat and fstat disagree on its ctime; one that changes meanwhile is not."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "a.txt"
        self.file.write_bytes(b"one\n")
        for owner in (os, Path):
            p = mock.patch.object(owner, "lstat", _other_ctime(owner.lstat))
            p.start()
            self.addCleanup(p.stop)

    def _write_during_read(self):
        real = os.read

        def read(fd, n):
            data = real(fd, n)
            with open(self.file, "ab") as f:
                f.write(b"two\n")
            return data
        return mock.patch.object(os, "read", read)

    def test_files_read_on_windows(self) -> None:
        self.assertEqual(ob._files_snapshot_windows(self.root, "a.txt")[1], b"one\n")
        with self._write_during_read(), self.assertRaises(ob.BridgeError) as e:
            ob._files_snapshot_windows(self.root, "a.txt")
        self.assertEqual(e.exception.code, "changed")

    def test_untracked_file_preview(self) -> None:
        self.assertIn("+one", ob._read_untracked_preview(self.root, "a.txt")[0])
        with self._write_during_read():
            self.assertEqual(ob._read_untracked_preview(self.root, "a.txt"), ("", False, 0, ""))


class ReadOnlyFilesAndPrTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "hermes"
        self.omher_home = self.root / "omher"
        self.repo = self.root / "repo"
        self.home.mkdir()
        self.omher_home.mkdir(mode=0o700)
        os.chmod(self.omher_home, 0o700)
        self.repo.mkdir()
        (self.home / "config.yaml").write_text("model: x\n", encoding="utf-8")
        _git(self.repo, "init", "-b", "main")
        (self.repo / "hello.txt").write_text("hello world\n", encoding="utf-8")
        (self.repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
        (self.repo / ".env.example").write_text("SECRET=placeholder\n", encoding="utf-8")
        (self.repo / "private.pem").write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
        _git(self.repo, "add", "hello.txt")
        _git(self.repo, "commit", "-m", "initial commit")
        (self.repo / "hello.txt").write_text("hello world\nsecond line\n", encoding="utf-8")
        roots_file = self.omher_home / "active-roots.json"
        doc: dict = {"pid": os.getpid(), "updated_at": int(time.time()), "roots": [str(self.repo.resolve())]}
        if fcntl is not None:
            doc["lease"] = "flock"
        roots_file.write_text(json.dumps(doc), encoding="utf-8")
        if os.name != "nt":
            os.chmod(roots_file, 0o600)
        self._lease_fh = None
        if fcntl is not None:
            self._lease_fh = roots_file.open("r+b")
            fcntl.flock(self._lease_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.bridge = ob.Bridge(token="t", hermes_home=self.home, omher_home=self.omher_home)

    def tearDown(self) -> None:
        if self._lease_fh is not None:
            self._lease_fh.close()
        self.tmp.cleanup()

    def test_excluded_mutation_and_online_usage_ops_are_absent(self) -> None:
        self.assertNotIn("files.write", self.bridge.ops)
        self.assertNotIn("panel.pr_merge", self.bridge.ops)
        self.assertFalse(hasattr(ob, "files_write_text"))
        self.assertFalse(hasattr(ob, "run_pr_merge"))
        self.assertFalse(hasattr(ob, "_claude_live"))
        self.assertFalse(hasattr(ob, "_agy_live"))
        self.assertFalse(ob.is_quick_edit_enabled(self.omher_home))

    def test_files_tree_search_and_read_are_read_only_and_filter_secrets(self) -> None:
        tree = asyncio.run(self.bridge.op_files_tree({"cwd": str(self.repo)}))
        self.assertFalse(tree["quick_edit_enabled"])
        names = [e["name"] for e in tree["entries"]]
        self.assertIn("hello.txt", names)

        search = asyncio.run(self.bridge.op_files_search({"cwd": str(self.repo), "query": "hel"}))
        self.assertTrue(any(e["path"] == "hello.txt" for e in search["entries"]))

        read = asyncio.run(self.bridge.op_files_read({"cwd": str(self.repo), "path": "hello.txt"}))
        self.assertEqual(read["kind"], "text")
        self.assertIn("second line", read["text"])
        self.assertFalse(read["quick_edit_enabled"])

        # Secrets and traversal must be refused, while .env.example stays readable
        with self.assertRaises(ob.BridgeError):
            asyncio.run(self.bridge.op_files_read({"cwd": str(self.repo), "path": "../hermes/config.yaml"}))
        with self.assertRaises(ob.BridgeError):
            asyncio.run(self.bridge.op_files_read({"cwd": str(self.repo), "path": ".env"}))
        with self.assertRaises(ob.BridgeError):
            asyncio.run(self.bridge.op_files_read({"cwd": str(self.repo), "path": "private.pem"}))
        example = asyncio.run(self.bridge.op_files_read({"cwd": str(self.repo), "path": ".env.example"}))
        self.assertIn("placeholder", example["text"])

        # Without the flock lease on active-roots.json, the root must be refused
        if self._lease_fh is not None:
            self._lease_fh.close()
            self._lease_fh = None
            with self.assertRaises(ob.BridgeError):
                asyncio.run(self.bridge.op_files_tree({"cwd": str(self.repo)}))

    def test_session_diff_ext_and_git_log_read_cleanly(self) -> None:
        diff = asyncio.run(self.bridge.op_panel_session_diff_ext({"cwd": str(self.repo), "mode": "working"}))
        self.assertEqual(diff["mode"], "working")
        self.assertGreaterEqual(diff["total_adds"], 1)
        self.assertTrue(any(f["path"] == "hello.txt" for f in diff["files"]))

        log = asyncio.run(self.bridge.op_panel_session_git_log({"cwd": str(self.repo), "limit": 5}))
        self.assertEqual(len(log["commits"]), 1)
        self.assertEqual(log["commits"][0]["subject"], "initial commit")

    def test_system_telemetry_runs_without_subprocesses(self) -> None:
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("no subprocess allowed")), \
             mock.patch.object(subprocess, "Popen", side_effect=AssertionError("no subprocess allowed")):
            tel = asyncio.run(self.bridge.op_system_telemetry({}))
        self.assertIn("host", tel)
        self.assertIn("disk_total_bytes", tel)
        self.assertIsInstance(tel["ts"], int)

    def test_files_codegraph_is_read_only_and_enforces_workspace_root(self) -> None:
        (self.repo / "alpha.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
        (self.repo / "beta.py").write_text("import alpha\n\ndef run():\n    return alpha.greet()\n", encoding="utf-8")
        res = asyncio.run(self.bridge.op_files_codegraph({"cwd": str(self.repo), "max_nodes": 50}))
        self.assertEqual(res["schema_version"], "omh_codegraph_view/v1")
        self.assertEqual(res["truth_level"], "static_analysis_hint")
        by_path = {n["path"]: n for n in res["nodes"]}
        self.assertIn("alpha.py", by_path)
        self.assertEqual(by_path["alpha.py"]["imported_by_count"], 1)
        with self.assertRaises(ob.BridgeError):
            asyncio.run(self.bridge.op_files_codegraph({"cwd": str(self.repo), "max_nodes": 9999}))


if __name__ == "__main__":
    unittest.main()
