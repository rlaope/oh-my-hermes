"""Rule 93: the Diff tab's ship row (commit, push, open a pull request) against real repositories: a bare `origin`, a
clone, feature branches. The worktree list is the bot's own scan (patched to the clone); anything else is refused."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, **ENV}).stdout


@unittest.skipUnless(shutil.which("git"), "git not installed")
class ShipFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.origin = root / "origin.git"
        git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        seed = root / "seed"
        git(root, "clone", "-q", str(self.origin), str(seed))
        (seed / "a.txt").write_text("one\n", encoding="utf-8")
        git(seed, "add", "a.txt")
        git(seed, "commit", "-q", "-m", "first")
        git(seed, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.work = root / "work"
        git(root, "clone", "-q", str(self.origin), str(self.work))
        git(self.work, "checkout", "-q", "-b", "feature/ship")
        self.profile = root / "profile"
        self.profile.mkdir()
        self.trees = [{"path": str(self.work), "branch": "feature/ship", "head": "", "repo": "work", "dirty": 0,
                       "last": 1.0}]
        for p in (mock.patch.dict(os.environ, ENV),
                  mock.patch.object(ob, "read_worktrees", lambda *a, **k: self.trees),
                  mock.patch.object(ob, "cached_worktrees", lambda *a, **k: self.trees)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def refused(self, fn, *args, code="refused", **kw) -> str:
        with self.assertRaises(ob.BridgeError) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        return cm.exception.message

    def test_folder_and_extended_diffs_count_header_like_hunk_lines(self):
        counter = self.work / "counter.cpp"
        counter.write_bytes(b"--count;\n")
        git(self.work, "add", "counter.cpp")
        git(self.work, "commit", "-qm", "decrement")
        counter.write_bytes(b"++count;\n")
        # The next file's --- and +++ lines are headers again.
        (self.work / "new.txt").write_bytes(b"new\n")
        git(self.work, "add", "new.txt")

        expected = [("counter.cpp", 1, 1), ("new.txt", 1, 0)]
        with self.subTest(view="folder"):
            folder = ob.read_folder_diff(str(self.work), str(self.work))
            self.assertEqual([(f["path"], f["add"], f["del"]) for f in folder["files"]], expected)
        with self.subTest(view="extended"):
            diff = ob.read_diff_ext(self.trees[0])
            self.assertEqual([(f["path"], f["adds"], f["dels"]) for f in diff["files"]], expected)
            self.assertEqual((diff["total_adds"], diff["total_dels"]), (2, 1))

    def test_commit_takes_the_message_on_stdin_verbatim(self):
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        (self.work / "새 파일.md").write_text("new\n", encoding="utf-8")
        msg = 'Fix "keepalive" — 재시도 \'idle\' $(rm -rf ~) `x`\n\nBody line; && echo hi\n- 둘째 줄 ✓'
        out = ob.ship_commit(self.profile, str(self.work), msg, None)
        self.assertEqual(git(self.work, "log", "-1", "--format=%B").strip(), msg)
        self.assertEqual(out["sha"], git(self.work, "rev-parse", "--short", "HEAD").strip())
        self.assertEqual(out["subject"], msg.split("\n")[0])
        self.assertEqual(git(self.work, "status", "--porcelain"), "")  # all changes, untracked included

    def test_commit_of_picked_files_leaves_the_rest(self):
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        (self.work / "b.txt").write_text("b\n", encoding="utf-8")
        ob.ship_commit(self.profile, str(self.work), "only b", ["b.txt"])
        self.assertEqual(git(self.work, "show", "--name-only", "--format=", "HEAD").split(), ["b.txt"])
        self.assertEqual(git(self.work, "status", "--porcelain").strip(), "M a.txt")

    def test_a_file_written_after_the_diff_was_read_stays_out(self):
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        (self.work / "new" / "deep").mkdir(parents=True)
        (self.work / "new" / "x.py").write_text("x\n", encoding="utf-8")
        (self.work / "new" / "deep" / "y.py").write_text("y\n", encoding="utf-8")
        shown = [f["path"] for f in ob.read_diff(self.profile, str(self.work))["files"]]
        self.assertEqual(shown, ["a.txt", "new/deep/y.py", "new/x.py"])  # a new folder by its files, never as one name
        (self.work / "secrets.env").write_text("TOKEN=x\n", encoding="utf-8")
        (self.work / "new" / "secrets.env").write_text("TOKEN=x\n", encoding="utf-8")
        ob.ship_commit(self.profile, str(self.work), "what I saw", shown)
        self.assertEqual(sorted(git(self.work, "show", "--name-only", "--format=", "HEAD").split()), sorted(shown))
        self.assertEqual(git(self.work, "status", "--porcelain").splitlines(), ["?? new/secrets.env", "?? secrets.env"])
        self.refused(ob.ship_commit, self.profile, str(self.work), "m", ["new/"], code="bad_request")

    def test_a_commit_may_name_more_files_than_a_command_line_holds(self):
        folder = self.work / ("long-folder-name-" * 6)
        folder.mkdir()
        for n in range(450):
            (folder / f"{n:03}.txt").write_text("x\n", encoding="utf-8")
        names = [f"{folder.name}/{n:03}.txt" for n in range(450)]
        self.assertGreater(sum(map(len, names)), 32767)  # Windows' limit for one command line
        before = set(Path(tempfile.gettempdir()).glob("omher-ship-*"))
        ob.ship_commit(self.profile, str(self.work), "many", names)
        self.assertEqual(git(self.work, "show", "--name-only", "--format=", "HEAD").split(), names)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("omher-ship-*")) - before, set())  # the name file is gone

    def test_a_worktree_git_cannot_read_is_said_as_that(self):
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        with mock.patch.object(ob, "_git", lambda *a, **k: None):
            self.refused(ob.ship_commit, self.profile, str(self.work), "m", ["a.txt"], code="unavailable")

    def test_the_diff_still_names_new_folders_when_their_files_take_too_long(self):
        (self.work / "new").mkdir()
        (self.work / "new" / "x.py").write_text("x\n", encoding="utf-8")
        real = ob._git
        with mock.patch.object(ob, "_git", lambda args, *a, **k: None if args == ob.SHIP_STATUS else real(args, *a, **k)):
            self.assertEqual([f["path"] for f in ob.read_diff(self.profile, str(self.work))["files"]], ["new/"])

    def test_commit_refuses_a_file_git_does_not_list_as_changed(self):
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        for bad in (["../outside"], [":(glob)*"], ["--force"], ["a.txt", 3], []):
            self.refused(ob.ship_commit, self.profile, str(self.work), "m", bad, code="bad_request")
        self.assertEqual(git(self.work, "log", "--format=%s"), "first\n")

    def test_commit_refuses_an_empty_or_huge_message(self):
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        for bad in ("", "   \n", "x" * (ob.SHIP_MESSAGE_MAX + 1), None, "a\0b"):
            self.refused(ob.ship_commit, self.profile, str(self.work), bad, None, code="bad_request")

    def test_a_failed_commit_comes_back_as_gits_own_words(self):
        msg = self.refused(ob.ship_commit, self.profile, str(self.work), "nothing", None, code="git_failed")
        self.assertIn("nothing to commit", msg)

    def test_a_hook_runs_and_its_refusal_is_shown(self):
        hook = self.work / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho 'lint failed: a.txt' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        if os.name == "nt":
            self.skipTest("a sh hook needs Git for Windows' sh")
        self.assertIn("lint failed: a.txt",
                      self.refused(ob.ship_commit, self.profile, str(self.work), "m", None, code="git_failed"))

    def test_an_unknown_folder_is_refused_for_every_op(self):
        other = Path(self.tmp.name) / "seed"
        for fn, args in ((ob.ship_commit, ("m", None)), (ob.ship_push, ()), (ob.ship_pr, ("t", "")),
                         (ob.ship_state, ())):
            self.refused(fn, self.profile, str(other), *args, code="not_found")
            self.refused(fn, self.profile, str(self.work / "sub"), *args, code="not_found")
        self.refused(ob.ship_commit, self.profile, None, "m", None, code="bad_request")

    def test_push_sends_the_feature_branch_with_upstream(self):
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        ob.ship_commit(self.profile, str(self.work), "two", None)
        st = ob.ship_state(self.profile, str(self.work))
        self.assertEqual((st["branch"], st["remote"], st["default"], st["block"], st["upstream"]),
                         ("feature/ship", "origin", "main", None, None))
        out = ob.ship_push(self.profile, str(self.work))
        self.assertEqual((out["branch"], out["remote"]), ("feature/ship", "origin"))
        self.assertEqual(git(self.origin, "rev-parse", "refs/heads/feature/ship"), git(self.work, "rev-parse", "HEAD"))
        st = ob.ship_state(self.profile, str(self.work))
        self.assertEqual((st["upstream"], st["ahead"], st["behind"]), ("origin/feature/ship", 0, 0))

    def test_push_refuses_main_master_and_the_default_branch(self):
        for name, why in (("main", "never pushes main"), ("master", "never pushes master")):
            git(self.work, "checkout", "-q", "-B", name)
            self.assertIn(why, self.refused(ob.ship_push, self.profile, str(self.work)))
            self.assertEqual(ob.ship_state(self.profile, str(self.work))["block"], "protected")
        # a remote whose default branch is `trunk`
        git(self.origin, "symbolic-ref", "HEAD", "refs/heads/trunk")
        git(self.work, "checkout", "-q", "-b", "trunk")
        git(self.work, "push", "-q", "origin", "trunk")
        git(self.work, "remote", "set-head", "origin", "--auto")
        (self.work / "a.txt").write_text("three\n", encoding="utf-8")
        ob.ship_commit(self.profile, str(self.work), "three", None)
        before = git(self.origin, "rev-parse", "refs/heads/trunk")
        self.assertIn("default branch (trunk)", self.refused(ob.ship_push, self.profile, str(self.work)))
        self.assertEqual(git(self.origin, "rev-parse", "refs/heads/trunk"), before)

    def test_push_refuses_a_detached_head(self):
        git(self.work, "checkout", "-q", "--detach")
        self.assertIn("detached", self.refused(ob.ship_push, self.profile, str(self.work)))
        self.assertIn("detached", self.refused(ob.ship_pr, self.profile, str(self.work), "t", ""))

    def test_a_rejected_push_is_never_forced(self):
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        ob.ship_commit(self.profile, str(self.work), "two", None)
        ob.ship_push(self.profile, str(self.work))
        git(self.work, "reset", "-q", "--hard", "HEAD~1")
        (self.work / "a.txt").write_text("other\n", encoding="utf-8")
        ob.ship_commit(self.profile, str(self.work), "diverged", None)
        msg = self.refused(ob.ship_push, self.profile, str(self.work), code="git_failed")
        self.assertIn("rejected", msg)
        self.assertNotEqual(git(self.origin, "rev-parse", "refs/heads/feature/ship"), git(self.work, "rev-parse", "HEAD"))

    def test_inherited_git_redirection_does_not_reach_a_write(self):
        other = Path(self.tmp.name) / "seed"
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        planted = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other),
                   "GIT_INDEX_FILE": str(other / ".git" / "index")}
        seed_head = git(other, "rev-parse", "HEAD")
        with mock.patch.dict(os.environ, planted):
            ob.ship_commit(self.profile, str(self.work), "here", None)
        self.assertEqual(git(self.work, "log", "-1", "--format=%s").strip(), "here")
        self.assertEqual(git(other, "rev-parse", "HEAD"), seed_head)

    def test_open_pr_on_github_uses_gh_with_a_fixed_argv_and_the_body_on_stdin(self):
        git(self.work, "remote", "set-url", "origin", "https://x-access-token:SECRET@github.com/acme/widget.git")
        st = ob.ship_state(self.profile, str(self.work))
        self.assertEqual(st["github"], "acme/widget")
        self.assertNotIn("SECRET", repr(st))
        seen = []

        def fake(gh, argv, cwd, stdin_text, timeout):
            seen.append((gh, argv, stdin_text))
            if argv[:2] == ["pr", "create"]:
                return 0, "https://github.com/acme/widget/pull/12", ""
            return 0, "Logged in", ""

        body = 'Line "one"\n\n둘째 줄 `$(x)`'
        with mock.patch.object(ob, "_ship_gh", fake):
            out = ob.ship_pr(self.profile, str(self.work), "Fix keepalive — 재시도", body, gh_path=lambda: "/bin/gh")
        self.assertEqual(out, {"url": "https://github.com/acme/widget/pull/12", "via": "gh"})
        self.assertEqual(seen[0], ("/bin/gh", ["auth", "status", "--hostname", "github.com"], ""))
        self.assertEqual(seen[1], ("/bin/gh", ["pr", "create", "--repo=acme/widget", "--head=feature/ship",
                                               "--base=main", "--title=Fix keepalive — 재시도", "--body-file=-"], body))

    def test_open_pr_without_gh_or_its_login_is_the_compare_page(self):
        git(self.work, "remote", "set-url", "origin", "git@github.com:acme/widget.git")
        out = ob.ship_pr(self.profile, str(self.work), "t", "", gh_path=lambda: None)
        self.assertEqual(out, {"url": "https://github.com/acme/widget/compare/main...feature/ship?expand=1",
                               "via": "browser"})
        with mock.patch.object(ob, "_ship_gh", lambda *a: (1, "", "not logged in")):
            out = ob.ship_pr(self.profile, str(self.work), "t", "", gh_path=lambda: "/bin/gh")
        self.assertEqual(out["via"], "browser")

    def test_open_pr_is_refused_for_another_host(self):
        for url in ("https://gitlab.com/acme/widget.git", "https://github.com.evil.io/acme/widget.git",
                    "https://evil.io/github.com/acme/widget.git"):
            git(self.work, "remote", "set-url", "origin", url)
            self.assertIsNone(ob.ship_state(self.profile, str(self.work))["github"], url)
            self.assertIn("github.com", self.refused(ob.ship_pr, self.profile, str(self.work), "t", ""))

    def test_ship_lock_reports_busy_across_commit_push_and_pr(self):
        git(self.work, "remote", "set-url", "origin", "https://github.com/acme/widget.git")
        (self.work / "a.txt").write_text("two\n", encoding="utf-8")
        self.assertTrue(ob._SHIP_LOCK.acquire(blocking=False))
        try:
            self.refused(ob.ship_commit, self.profile, str(self.work), "m", None, code="busy")
            self.refused(ob.ship_push, self.profile, str(self.work), code="busy")
            self.refused(ob.ship_pr, self.profile, str(self.work), "t", "", gh_path=lambda: "/bin/gh", code="busy")
        finally:
            ob._SHIP_LOCK.release()

    def test_partial_commit_handles_staged_rename_delete_and_dash_filename(self):
        (self.work / "keep.txt").write_text("keep\n", encoding="utf-8")
        (self.work / "gone.txt").write_text("gone\n", encoding="utf-8")
        (self.work / "staged_del.txt").write_text("sd\n", encoding="utf-8")
        git(self.work, "add", "keep.txt", "gone.txt", "staged_del.txt")
        git(self.work, "commit", "-q", "-m", "seed extra")
        git(self.work, "mv", "keep.txt", "moved.txt")
        git(self.work, "rm", "-q", "staged_del.txt")
        (self.work / "gone.txt").unlink()
        (self.work / "-dash.txt").write_text("dash\n", encoding="utf-8")
        (self.work / "leave.txt").write_text("later\n", encoding="utf-8")
        ob.ship_commit(self.profile, str(self.work), "partial special",
                       ["moved.txt", "gone.txt", "staged_del.txt", "-dash.txt"])
        committed = set(git(self.work, "show", "--name-only", "--format=", "HEAD").split())
        self.assertEqual(committed, {"moved.txt", "gone.txt", "staged_del.txt", "-dash.txt"})
        self.assertEqual(git(self.work, "status", "--porcelain").strip(), "?? leave.txt")

    def test_open_pr_rejects_multiline_title_and_foreign_pr_url(self):
        git(self.work, "remote", "set-url", "origin", "https://github.com/acme/widget.git")
        for bad_title in ("line1\nline2", "line1\rline2", "bad\x1ftitle", "bad\x7ftitle"):
            self.refused(ob.ship_pr, self.profile, str(self.work), bad_title, "", code="bad_request")

        def fake_foreign(gh, argv, cwd, stdin_text, timeout):
            if argv[:2] == ["pr", "create"]:
                return 0, "", "https://github.com/other/repo/pull/99"
            return 0, "Logged in", ""

        with mock.patch.object(ob, "_ship_gh", fake_foreign):
            self.refused(ob.ship_pr, self.profile, str(self.work), "ok title", "",
                         gh_path=lambda: "/bin/gh", code="gh_failed")

        def fake_both(gh, argv, cwd, stdin_text, timeout):
            if argv[:2] == ["pr", "create"]:
                return 0, "https://github.com/acme/widget/pull/12345678", "warning: https://github.com/acme/widget/pull/1"
            return 0, "Logged in", ""

        with mock.patch.object(ob, "_ship_gh", fake_both):
            out = ob.ship_pr(self.profile, str(self.work), "ok title", "", gh_path=lambda: "/bin/gh")
        self.assertEqual(out, {"url": "https://github.com/acme/widget/pull/12345678", "via": "gh"})


class ParseDiffFiles(unittest.TestCase):
    def test_counts_hunk_lines_that_look_like_file_headers(self):
        patch = (
            "diff --git a/q.sql b/q.sql\nindex 1..2 100644\n--- a/q.sql\n+++ b/q.sql\n"
            "@@ -1,2 +1,2 @@\n--- old comment\n+++ new\n ctx\n"
            "diff --git a/b.txt b/b.txt\nindex 3..4 100644\n--- a/b.txt\n+++ b/b.txt\n"
            "@@ -1 +1,2 @@\n-x\n+y\n+z\n"
        )
        self.assertEqual(
            ob._parse_diff_files(patch),
            [{"path": "q.sql", "add": 1, "del": 1}, {"path": "b.txt", "add": 2, "del": 1}],
        )

    def test_ignores_header_lines_for_new_and_deleted_files(self):
        patch = "diff --git a/n b/n\nnew file mode 100644\n--- /dev/null\n+++ b/n\n@@ -0,0 +1 @@\n+hi\n"
        self.assertEqual(ob._parse_diff_files(patch), [{"path": "n", "add": 1, "del": 0}])


class ShipGuards(unittest.TestCase):
    def test_git_ship_runs_only_the_four_shapes_and_never_a_bypass(self):
        for bad in ([], ["push", "--force", "origin", "x"], ["push", "--force-with-lease", "origin", "x"],
                    ["push", "-f", "origin", "x"], ["push", "-d", "origin", "x"],
                    ["push", "origin", "+refs/heads/x:refs/heads/x"], ["push", "origin", ":refs/heads/x"],
                    ["commit", "--no-verify", "-F", "-"], ["commit", "-n", "-F", "-"],
                    ["push", "--mirror", "origin"], ["push", "--delete", "origin", "x"], ["push", "--all", "origin"],
                    ["reset", "--hard"], ["checkout", "main"], ["remote", "add", "x", "y"], ["config", "a", "b"]):
            with self.assertRaises(ValueError, msg=bad):
                ob._git_ship(bad, ".")

    def test_ship_gh_drops_git_redirect_env_and_handles_timeout(self):
        captured = {}

        def fake_run(argv, **kw):
            captured["env"] = kw["env"]
            return mock.Mock(returncode=0, stdout="ok", stderr="")

        with mock.patch.dict(os.environ, {"GIT_DIR": "/tmp/evil", "GIT_WORK_TREE": "/tmp/evil"}), \
             mock.patch.object(ob.subprocess, "run", side_effect=fake_run):
            code, stdout, stderr = ob._ship_gh("/bin/gh", ["auth", "status"], ".", "", 5.0)
        self.assertEqual((code, stdout, stderr), (0, "ok", ""))
        self.assertNotIn("GIT_DIR", captured["env"])
        self.assertNotIn("GIT_WORK_TREE", captured["env"])
        self.assertEqual(captured["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(captured["env"]["GH_PROMPT_DISABLED"], "1")

        with mock.patch.object(ob.subprocess, "run", side_effect=subprocess.TimeoutExpired(["gh"], 5.0)):
            code, stdout, stderr = ob._ship_gh("/bin/gh", ["pr", "create"], ".", "", 5.0)
        self.assertEqual(code, 124)
        self.assertEqual(stdout, "")
        self.assertIn("stopped after 5 seconds", stderr)

    def test_peer_bots_never_get_ship_ops(self):
        for op in ("panel.ship_state", "panel.commit", "panel.push", "panel.open_pr"):
            self.assertNotIn(op, ob.PEER_FORWARD, op)
        # dispatch refuses a peer bot key for every ship op without forwarding
        import asyncio
        srv = ob.Bridge.__new__(ob.Bridge)
        srv.peers = {"mac-mini": mock.Mock(label="Mac mini", names={"mini"}, threads={}, her={}, rows=[])}
        for op in ("panel.ship_state", "panel.commit", "panel.push", "panel.open_pr"):
            with self.assertRaises(ob.BridgeError) as cm:
                asyncio.run(srv._peer_op({"op": op, "bot": "mac-mini:mini", "path": "/tmp/r"}))
            self.assertEqual(cm.exception.code, "remote_bot")

    def test_refusals(self):
        self.assertEqual(ob.ship_refusal(None, "main"), "detached")
        self.assertEqual(ob.ship_refusal("main", None), "protected")
        self.assertEqual(ob.ship_refusal("master", "develop"), "protected")
        self.assertEqual(ob.ship_refusal("develop", "develop"), "default")
        self.assertEqual(ob.ship_refusal("-x", "main"), "branch")
        self.assertIsNone(ob.ship_refusal("feature/재시도", "main"))

    def test_remote_and_github_parsing(self):
        self.assertEqual(ob._ship_remote("upstream/feature/x"), "upstream")
        self.assertEqual(ob._ship_remote(None), "origin")
        self.assertEqual(ob._ship_remote("-x/y"), "origin")
        self.assertEqual(ob._ship_github("https://github.com/a-b/c.d.git"), "a-b/c.d")
        self.assertEqual(ob._ship_github("ssh://git@github.com/a/b"), "a/b")
        self.assertIsNone(ob._ship_github("https://github.com/a/.."))
        self.assertEqual(ob._SHIP_CRED.sub(r"\1", "To https://u:tok@github.com/a/b"), "To https://github.com/a/b")
        self.assertEqual(ob._SHIP_CRED.sub(r"\1", "To https://user:p@ssword@github.com/o/r"), "To https://github.com/o/r")


if __name__ == "__main__":
    unittest.main()
