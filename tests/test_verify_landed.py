#!/usr/bin/env python3
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _platform_support import requires_posix

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src/skills/pr_watch_toolkit/scripts/verify_landed.py"
SPEC = importlib.util.spec_from_file_location("verify_landed", SCRIPT)
verify_landed = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify_landed)


@requires_posix  # the fake `gh` is a shebang script on a ':'-joined PATH
class VerifyLandedTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.remote = self.base / "remote.git"
        self.work = self.base / "work"
        self.git(self.base, "init", "--bare", str(self.remote))
        self.work.mkdir()
        self.git(self.work, "init")
        self.git(self.work, "config", "user.name", "Test")
        self.git(self.work, "config", "user.email", "test@example.com")
        (self.work / "tracked.txt").write_text("base\n", encoding="utf-8")
        self.git(self.work, "add", "tracked.txt")
        self.git(self.work, "commit", "-m", "base")
        self.git(self.work, "branch", "-M", "main")
        self.git(self.work, "remote", "add", "origin", str(self.remote))
        self.git(self.work, "push", "-u", "origin", "main")
        self.git(self.work, "checkout", "-b", "feature")
        (self.work / "feature.txt").write_text("feature\n", encoding="utf-8")
        self.git(self.work, "add", "feature.txt")
        self.git(self.work, "commit", "-m", "feature")
        self.git(self.work, "push", "-u", "origin", "feature")
        self.git(self.work, "remote", "set-url", "origin", "https://github.com/example/widgets.git")
        self.git(self.work, "remote", "set-url", "--push", "origin", str(self.remote))

    def git(self, cwd: Path, *args: str):
        return subprocess.run(
            ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
        )

    def head(self) -> str:
        return self.git(self.work, "rev-parse", "HEAD").stdout.strip()

    def verify(self, **kwargs):
        kwargs["claimed"] = kwargs.pop("claimed_sha", None)
        kwargs.setdefault("pr_number", None)
        kwargs.setdefault("base", None)
        kwargs.setdefault("pr_repo", None)
        return verify_landed.verify(self.work, kwargs.pop("branch", "feature"), **kwargs)

    def fake_gh(self, payload: dict | None):
        bin_dir = self.base / "bin"
        bin_dir.mkdir(exist_ok=True)
        gh = bin_dir / "gh"
        if payload is None:
            gh.write_text("#!/usr/bin/env python3\nraise SystemExit(1)\n", encoding="utf-8")
            env = {"PATH": f"{bin_dir}:{os.environ['PATH']}"}
        else:
            gh.write_text(
                "#!/usr/bin/env python3\nimport os\nprint(os.environ['GH_JSON'])\n",
                encoding="utf-8",
            )
            env = {
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "GH_JSON": json.dumps(payload),
            }
        gh.chmod(0o755)
        return patch.dict(os.environ, env)

    def test_slug_uses_the_remote_host_only(self):
        for url, expected in (
            ("https://notgithub.com/a/b.git", None),
            ("https://example.org/github.com/a/b", None),
            ("https://github.com/a/b.git", "a/b"),
            ("git@github.com:a/b.git", "a/b"),
            ("ssh://git@github.com:22/a/b", "a/b"),
        ):
            with self.subTest(url=url):
                self.git(self.work, "remote", "set-url", "origin", url)
                self.assertEqual(verify_landed.github_slug(self.work), expected)

    def test_clean_pushed_branch_verifies_and_digest_is_stable(self):
        code, report = self.verify()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["verdict"], "verified")
        self.assertTrue(report["facts"]["worktree_clean"])
        self.assertEqual(report["facts"]["local_head"], self.head())
        self.assertEqual(len(report["digest"]), 64)

    def test_hidden_untracked_file_prevents_clean_claim(self):
        self.git(self.work, "config", "status.showUntrackedFiles", "no")
        extra = self.work / "pending.txt"
        extra.touch()
        code, report = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("worktree_not_clean", report["mismatches"])
        extra.unlink()
        self.assertEqual(self.verify()[0], 0)

    def test_dirty_worktree_fails(self):
        (self.work / "untracked.txt").write_text("dirty\n", encoding="utf-8")
        code, report = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("worktree_not_clean", report["mismatches"])

    def test_unpushed_commit_fails(self):
        (self.work / "feature.txt").write_text("next\n", encoding="utf-8")
        self.git(self.work, "commit", "-am", "next")
        code, report = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("local_and_remote_heads_differ", report["mismatches"])

    def test_wrong_claimed_sha_fails(self):
        code, report = self.verify(claimed_sha="0" * 40)
        self.assertEqual(code, 1)
        self.assertIn("claimed_sha_mismatch", report["mismatches"])

    def test_never_pushed_branch_fails(self):
        self.git(self.work, "checkout", "-b", "local-only")
        code, report = self.verify(branch="local-only")
        self.assertEqual(code, 1)
        self.assertIn("branch_not_pushed", report["mismatches"])

    def test_open_pr_at_pushed_head_verifies(self):
        payload = {"state": "OPEN", "headRefOid": self.head(), "baseRefName": "main"}
        with self.fake_gh(payload):
            code, report = self.verify(pr_number=42)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["facts"]["pr"]["state"], "OPEN")

    def test_pr_head_mismatch_fails(self):
        payload = {"state": "OPEN", "headRefOid": "1" * 40, "baseRefName": "main"}
        with self.fake_gh(payload):
            code, report = self.verify(pr_number=42)
        self.assertEqual(code, 1)
        self.assertIn("pr_head_mismatch", report["mismatches"])

    def test_merged_pr_before_follow_up_sets_follow_up(self):
        old_head = self.head()
        (self.work / "feature.txt").write_text("follow-up\n", encoding="utf-8")
        self.git(self.work, "commit", "-am", "follow-up")
        self.git(self.work, "push", "origin", "feature")
        payload = {"state": "MERGED", "headRefOid": old_head, "baseRefName": "main"}
        with self.fake_gh(payload):
            code, report = self.verify(pr_number=42)
        self.assertEqual(code, 1)
        self.assertTrue(report["follow_up_needed"])
        self.assertIn("merged_pr_does_not_contain_latest_head", report["mismatches"])

    def test_unreadable_pr_is_not_checked_instead_of_failed(self):
        with self.fake_gh(None):
            code, report = self.verify(pr_number=42)
        self.assertEqual(code, 2)
        self.assertEqual(report["verdict"], "not_checked")
        self.assertIn("pr_read_failed", report["not_checked"])
        self.assertEqual(report["mismatches"], [])

    def test_merged_pr_with_deleted_head_branch_verifies(self):
        head = self.head()
        self.git(self.work, "update-ref", "-d", "refs/remotes/origin/feature")  # auto-delete, then fetch --prune
        payload = {"state": "MERGED", "headRefOid": head, "baseRefName": "main"}
        with self.fake_gh(payload):
            code, report = self.verify(pr_number=42)
        self.assertEqual(code, 0, report)
        self.assertNotIn("branch_not_pushed", report["mismatches"])

    def test_deleted_branch_without_merged_pr_is_not_pushed(self):
        self.git(self.work, "update-ref", "-d", "refs/remotes/origin/feature")
        code, report = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("branch_not_pushed", report["mismatches"])

    def test_pr_repo_overrides_origin_for_a_fork(self):
        log = self.base / "gh-argv.txt"
        bin_dir = self.base / "bin"
        bin_dir.mkdir(exist_ok=True)
        gh = bin_dir / "gh"
        gh.write_text(
            "#!/usr/bin/env python3\nimport json, os, sys\n"
            "open(os.environ['GH_LOG'], 'w').write(json.dumps(sys.argv[1:]))\n"
            "print(os.environ['GH_JSON'])\n",
            encoding="utf-8",
        )
        gh.chmod(0o755)
        payload = {"state": "OPEN", "headRefOid": self.head(), "baseRefName": "main"}
        env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "GH_JSON": json.dumps(payload), "GH_LOG": str(log)}
        with patch.dict(os.environ, env):
            code, report = self.verify(pr_number=7, pr_repo="upstream-owner/widgets")
        self.assertEqual(code, 0, report)
        argv = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual(argv[argv.index("--repo") + 1], "upstream-owner/widgets")

    def test_repository_fsmonitor_hook_is_not_run(self):
        marker = self.base / "hook-ran"
        hook = self.base / "hook.sh"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        self.git(self.work, "config", "core.fsmonitor", str(hook))
        self.verify()
        self.assertFalse(marker.exists())

    def test_missing_git_is_a_read_error_not_a_mismatch(self):
        with patch.dict(os.environ, {"PATH": str(self.base / "no-such-bin")}), patch("sys.stdout"):
            code = verify_landed.main([str(self.work), "feature"])
        self.assertEqual(code, 3)

    def test_uppercase_claimed_sha_is_accepted(self):
        with patch("sys.stdout"):
            code = verify_landed.main([str(self.work), "feature", "--claimed-sha", self.head().upper()])
        self.assertEqual(code, 0)

    def test_skill_projection_matches_canonical_script(self):
        rendered = (
            ROOT / "skills/omh-github-event-ops/toolkit/scripts/verify_landed.py"
        )
        self.assertEqual(rendered.read_bytes(), SCRIPT.read_bytes())


if __name__ == "__main__":
    unittest.main()
