"""Focused unit and integration tests for Vertical 1: read-only `/diff` pager."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from _test_temp_root import make_test_tempdir
from omh.tui.app import App
from omh.tui.diff_pager import (
    DIFF_USAGE,
    DiffContext,
    DiffPager,
    DiffReader,
    DiffSnapshot,
    _RunResult,
    _run_git_bounded,
    _sanitized_git_env,
    parse_diff_arg,
    parse_unified_diff,
    read_git_diff,
)
from omh.tui.diff_view import DIFF_ADDED, DIFF_CONTEXT, DIFF_FILE, DIFF_NOTE, DiffLine
from omh.tui.gateway import Event, Response
from omh.tui.keys import CHAR, ENTER, ESCAPE, Key
from omh.tui.screen import strip_escapes
from omh.tui.slash import COMMANDS, LOCAL, RUNS_DURING_TURN, parse_slash
from omh.tui.style import Span
from omh.tui.theme import DEFAULT_THEME


def _git(cwd: Path, *args: str) -> str:
    env = _sanitized_git_env(os.environ)
    env["GIT_AUTHOR_NAME"] = "Test User"
    env["GIT_AUTHOR_EMAIL"] = "test@example.com"
    env["GIT_COMMITTER_NAME"] = "Test User"
    env["GIT_COMMITTER_EMAIL"] = "test@example.com"
    res = subprocess.run(
        ["git", "-C", str(cwd), *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    (path / "tracked.py").write_text("def hello():\n    return 'world'  \n", encoding="utf-8")
    _git(path, "add", "tracked.py")
    _git(path, "commit", "-m", "initial")


@dataclass
class _FakeTerminal:
    cols: int = 100
    rows: int = 30
    writes: list[str] = field(default_factory=list)
    mouse_reporting: bool = False

    def write(self, data: str) -> None:
        self.writes.append(data)

    def set_mouse(self, enabled: bool, drag: bool = False) -> None:
        self.mouse_reporting = enabled

    def size(self) -> tuple[int, int]:
        return (self.cols, self.rows)


class _FakePoller:
    def start(self, wake=None) -> None:
        pass

    def stop(self) -> None:
        pass

    def poll(self) -> None:
        return None


class _FakeClient:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.request_id = 0

    def request(self, method: str, params: dict) -> int:
        self.sent.append((method, dict(params)))
        self.request_id += 1
        return self.request_id

    def respond(self, request_id: int, frame: dict) -> None:
        self.sent.append(("respond", dict(frame)))

    def wake(self) -> None:
        pass


def _make_app(environ: dict[str, str] | None = None) -> tuple[App, _FakeTerminal, _FakeClient]:
    term = _FakeTerminal()
    client = _FakeClient()
    env = dict(environ or {})
    app = App(term, client, env, poller=_FakePoller(), theme=DEFAULT_THEME)
    return app, term, client


def _pager_text(pager: DiffPager, cols: int = 100, rows: int = 30) -> str:
    shown, _ = pager._page(cols, rows, DEFAULT_THEME)
    return "\n".join("".join(span.text for span in line) for line in shown)


class SlashDiffRoutingTests(unittest.TestCase):
    def test_diff_command_is_local_and_runs_during_turn(self) -> None:
        cmd = next((c for c in COMMANDS if c.name == "diff"), None)
        self.assertIsNotNone(cmd)
        assert cmd is not None
        self.assertEqual(cmd.route, LOCAL)
        self.assertFalse(cmd.echo_bare)
        self.assertIn("diff", RUNS_DURING_TURN)
        parsed = parse_slash("/diff staged")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.name, "diff")
        self.assertEqual(parsed.arg, "staged")

    def test_parse_diff_arg_accepts_only_unstaged_staged_and_bare(self) -> None:
        self.assertEqual(parse_diff_arg(""), "unstaged")
        self.assertEqual(parse_diff_arg("  "), "unstaged")
        self.assertEqual(parse_diff_arg("unstaged"), "unstaged")
        self.assertEqual(parse_diff_arg(" STAGED "), "staged")
        for bad in ("HEAD~1", "--cached", "foo.py", "staged extra", "-p"):
            self.assertIsNone(parse_diff_arg(bad))

    def test_invalid_diff_args_refused_locally_without_git_or_gateway(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)
            app, _term, client = _make_app({"HERMES_TUI_CWD": str(repo)})
            app._adopt_session({"session_id": "s1", "info": {"cwd": str(repo)}})
            client.sent.clear()
            with patch("omh.tui.diff_pager.subprocess.Popen") as popen_mock:
                app._diff("HEAD~1")
                app._diff("--cached")
                app._diff("tracked.py")
            popen_mock.assert_not_called()
            self.assertEqual(client.sent, [])
            self.assertIsNone(app.pager)
            notices = [
                getattr(block, "text", "")
                for block in app.transcript.blocks
            ]
            self.assertTrue(any(DIFF_USAGE in n for n in notices))


class WorkspaceProvenanceTests(unittest.TestCase):
    def test_unknown_workspace_never_launches_git_even_with_launcher_env(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)
            (repo / "tracked.py").write_text("dirty\n", encoding="utf-8")
            app, _term, _client = _make_app({"HERMES_TUI_CWD": str(repo), "HERMES_CWD": str(repo)})
            # Session adopted WITHOUT info.cwd: must stay unknown!
            app._adopt_session({"session_id": "s1", "info": {}})
            self.assertEqual(app.session_cwd, "")
            with patch("omh.tui.diff_pager.subprocess.Popen") as popen_mock:
                app._diff("")
            popen_mock.assert_not_called()
            self.assertIsNone(app.pager)

    def test_reported_cwd_differs_from_launcher_and_session_info_updates_and_invalidates(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            launcher_repo = Path(tmp) / "launcher"
            session_repo = Path(tmp) / "session"
            _init_repo(launcher_repo)
            _init_repo(session_repo)
            (session_repo / "tracked.py").write_text("session_change\n", encoding="utf-8")

            app, _term, _client = _make_app({"HERMES_TUI_CWD": str(launcher_repo)})
            # Omitted cwd on adoption -> unknown
            app._adopt_session({"session_id": "s1", "info": {}})
            self.assertEqual(app.session_cwd, "")

            # Matching session.info establishes session_cwd
            app._on_event(Event("session.info", "s1", {"cwd": str(session_repo)}))
            self.assertEqual(app.session_cwd, str(session_repo))

            # Subsequent session.info omitting cwd does NOT erase known cwd
            app._on_event(Event("session.info", "s1", {"model": "gpt-test"}))
            self.assertEqual(app.session_cwd, str(session_repo))

            # Open /diff
            app._diff("")
            self.assertIsInstance(app.pager, DiffPager)
            assert isinstance(app.pager, DiffPager)
            self.assertEqual(app.pager.cwd, str(session_repo))

            # Changing cwd in session.info invalidates open pager
            app._on_event(Event("session.info", "s1", {"cwd": str(launcher_repo)}))
            self.assertEqual(app.session_cwd, str(launcher_repo))
            self.assertIn("Diff unavailable", _pager_text(app.pager))

            # Explicitly invalidating cwd (empty/relative) clears session_cwd and invalidates pager
            app._on_event(Event("session.info", "s1", {"cwd": ""}))
            self.assertEqual(app.session_cwd, "")
            self.assertIn("Diff unavailable", _pager_text(app.pager))

    def test_gateway_loss_and_session_switch_invalidate_open_diff_pager(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            repo = Path(tmp) / "repo"
            repo2 = Path(tmp) / "repo2"
            _init_repo(repo)
            _init_repo(repo2)
            app, _term, _client = _make_app({})
            app._adopt_session({"session_id": "s1", "info": {"cwd": str(repo)}})
            app._diff("")
            self.assertIsInstance(app.pager, DiffPager)
            assert isinstance(app.pager, DiffPager)

            app._lose_gateway("lost")
            self.assertIn("gateway disconnected", _pager_text(app.pager))
            # Pressing s or r on an invalidated pager must not revive reads or clear invalidation.
            assert app.diff_reader is not None
            with patch.object(app.diff_reader, "select") as mock_select, patch.object(app.diff_reader, "refresh") as mock_refresh:
                self.assertTrue(app.pager.handle_key(Key(CHAR, "s"), 30))
                self.assertTrue(app.pager.handle_key(Key(CHAR, "r"), 30))
            mock_select.assert_not_called()
            mock_refresh.assert_not_called()
            self.assertEqual(app.pager.mode, "unstaged")
            self.assertIn("gateway disconnected", _pager_text(app.pager))

            # Reopen on s1, then switch session via _adopt_session -> invalidates and stops reader.
            app._leave_pager()
            app._adopt_session({"session_id": "s1", "info": {"cwd": str(repo)}})
            app._diff("")
            self.assertIsInstance(app.pager, DiffPager)
            assert isinstance(app.pager, DiffPager)
            app._adopt_session({"session_id": "s2", "info": {"cwd": str(repo2)}})
            self.assertIn("session changed", _pager_text(app.pager))
            self.assertEqual(app.session_cwd, str(repo2))
            with patch.object(app.diff_reader, "select") as mock_select:
                self.assertTrue(app.pager.handle_key(Key(CHAR, "s"), 30))
            mock_select.assert_not_called()
            self.assertIn("session changed", _pager_text(app.pager))
            app._leave_pager()
            if app.diff_reader is not None:
                app.diff_reader.close()

    def test_gap_resume_session_migration_and_cwd_change_invalidate_open_diff_pager(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            repo1 = Path(tmp) / "repo1"
            repo2 = Path(tmp) / "repo2"
            _init_repo(repo1)
            _init_repo(repo2)
            app, _term, _client = _make_app({})

            def resume_after_gap(result: dict[str, object]) -> None:
                app._on_event(Event("session.replay_gap", app.sid, {}))
                (request_id,) = (key for key, call in app.pending.items() if call.method == "session.resume")
                app._on_response(Response(request_id, result, None))

            app._adopt_session({"session_id": "s1", "subscription_id": "sub", "info": {"cwd": str(repo1)}})
            app._diff("")
            self.assertIsInstance(app.pager, DiffPager)
            assert isinstance(app.pager, DiffPager)

            # Gap resume migrates session_id without info.cwd -> fail-closed empty cwd + invalidated pager.
            resume_after_gap({"session_id": "s2", "running": False})
            self.assertEqual(app.sid, "s2")
            self.assertEqual(app.session_cwd, "")
            self.assertIn("session changed", _pager_text(app.pager))
            self.assertTrue(app.pager.handle_key(Key(CHAR, "s"), 30))
            self.assertIn("session changed", _pager_text(app.pager))

            # Gap resume with explicit info.cwd adopts it and invalidates open pager.
            app._leave_pager()
            app._adopt_session({"session_id": "s2", "subscription_id": "sub", "info": {"cwd": str(repo1)}})
            app._diff("")
            assert isinstance(app.pager, DiffPager)
            resume_after_gap({"session_id": "s3", "info": {"cwd": str(repo2)}, "running": False})
            self.assertEqual(app.sid, "s3")
            self.assertEqual(app.session_cwd, str(repo2))
            self.assertIn("session changed", _pager_text(app.pager))
            app._leave_pager()
            if app.diff_reader is not None:
                app.diff_reader.close()


class GitSafetyAndModesTests(unittest.TestCase):
    def test_unstaged_vs_staged_and_whitespace_preserved(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)
            (repo / "tracked.py").write_text("staged_line   \n", encoding="utf-8")
            _git(repo, "add", "tracked.py")
            (repo / "tracked.py").write_text("staged_line   \nunstaged_line  \n", encoding="utf-8")
            (repo / "untracked_secret.txt").write_text("SECRET_UNTRACKED_CONTENT\n", encoding="utf-8")

            unstaged = read_git_diff(DiffContext("s1", str(repo), "unstaged"), 1)
            self.assertEqual(unstaged.status, "ok")
            self.assertEqual(unstaged.branch, "main")
            u_text = "\n".join(line.text for line in unstaged.lines)
            self.assertIn("+unstaged_line  ", u_text)
            self.assertNotIn("SECRET_UNTRACKED_CONTENT", u_text)

            staged = read_git_diff(DiffContext("s1", str(repo), "staged"), 2)
            self.assertEqual(staged.status, "ok")
            s_text = "\n".join(line.text for line in staged.lines)
            self.assertIn("+staged_line   ", s_text)
            self.assertNotIn("+unstaged_line", s_text)

    def test_linked_worktree_uses_own_index_not_main_worktree(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            main_repo = Path(tmp) / "main"
            wt_repo = Path(tmp) / "linked_wt"
            _init_repo(main_repo)
            _git(main_repo, "worktree", "add", str(wt_repo), "-b", "wt-branch")

            # Dirty main_repo differently from wt_repo
            (main_repo / "tracked.py").write_text("MAIN_ONLY_CHANGE\n", encoding="utf-8")
            (wt_repo / "tracked.py").write_text("LINKED_WT_STAGED\n", encoding="utf-8")
            _git(wt_repo, "add", "tracked.py")
            (wt_repo / "tracked.py").write_text("LINKED_WT_STAGED\nLINKED_WT_UNSTAGED\n", encoding="utf-8")

            wt_staged = read_git_diff(DiffContext("s1", str(wt_repo), "staged"), 1)
            self.assertEqual(wt_staged.status, "ok")
            self.assertEqual(wt_staged.branch, "wt-branch")
            self.assertEqual(Path(wt_staged.root).resolve(), wt_repo.resolve())
            s_text = "\n".join(line.text for line in wt_staged.lines)
            self.assertIn("LINKED_WT_STAGED", s_text)
            self.assertNotIn("MAIN_ONLY_CHANGE", s_text)

            wt_unstaged = read_git_diff(DiffContext("s1", str(wt_repo), "unstaged"), 2)
            self.assertEqual(wt_unstaged.status, "ok")
            u_text = "\n".join(line.text for line in wt_unstaged.lines)
            self.assertIn("LINKED_WT_UNSTAGED", u_text)
            self.assertNotIn("MAIN_ONLY_CHANGE", u_text)

    def test_unborn_head_and_detached_head_and_clean_vs_non_git(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            unborn = Path(tmp) / "unborn"
            unborn.mkdir()
            _git(unborn, "init", "-b", "main")
            (unborn / "new.txt").write_text("hello\n", encoding="utf-8")
            _git(unborn, "add", "new.txt")
            snap = read_git_diff(DiffContext("s1", str(unborn), "staged"), 1)
            self.assertEqual(snap.status, "ok")
            self.assertEqual(snap.branch, "unborn HEAD")
            self.assertIn("+hello", "\n".join(line.text for line in snap.lines))

            repo = Path(tmp) / "repo"
            _init_repo(repo)
            clean_snap = read_git_diff(DiffContext("s1", str(repo), "unstaged"), 1)
            self.assertEqual(clean_snap.status, "clean")

            _git(repo, "checkout", "--detach", "HEAD")
            detached_snap = read_git_diff(DiffContext("s1", str(repo), "unstaged"), 2)
            self.assertEqual(detached_snap.status, "clean")
            self.assertTrue(len(detached_snap.branch) >= 7)

            non_git = Path(tmp) / "plain_dir"
            non_git.mkdir()
            unavail = read_git_diff(DiffContext("s1", str(non_git), "unstaged"), 1)
            self.assertEqual(unavail.status, "unavailable")
            self.assertIn("not a Git worktree", unavail.error)

    def test_a_configured_filter_no_path_binds_does_not_refuse_and_never_runs(self) -> None:
        """Git LFS configures `filter.lfs.clean`/`.process` globally; a repo that binds no path to it must still diff
        (CI runners ship LFS, so every unstaged read was `unavailable` there), and the driver must not run."""
        with make_test_tempdir("diff-pager-") as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)
            marker = Path(tmp) / "unbound_filter_ran.marker"
            script = f"import pathlib, sys; pathlib.Path({str(marker)!r}).write_text('ran'); sys.stdout.write(sys.stdin.read())"
            _git(repo, "config", "filter.unbound.clean", f"{sys.executable} -c \"{script}\"")
            _git(repo, "config", "filter.unbound.process", f"{sys.executable} -c \"{script}\"")
            (repo / "tracked.py").write_text("changed\n", encoding="utf-8")
            snap = read_git_diff(DiffContext("s1", str(repo), "unstaged"), 1)
            self.assertEqual(snap.status, "ok", snap.error)
            self.assertIn("+changed", "\n".join(line.text for line in snap.lines))
            self.assertFalse(marker.exists(), "an unbound filter must never execute")

            (repo / ".gitattributes").write_text("*.py filter=unbound\n", encoding="utf-8")
            _git(repo, "add", ".gitattributes")
            bound = read_git_diff(DiffContext("s1", str(repo), "unstaged"), 2)
            self.assertEqual(bound.status, "unavailable")
            self.assertIn("filter", bound.error.lower())
            self.assertFalse(marker.exists(), "a bound filter must be refused before it runs")

    def test_refuses_configured_clean_and_process_filters_before_unstaged_query_marker_fixture(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)
            marker = Path(tmp) / "filter_ran.marker"
            (repo / ".gitattributes").write_text("*.py filter=marker\n", encoding="utf-8")
            _git(repo, "add", ".gitattributes")
            _git(repo, "commit", "-m", "attrs")
            _git(
                repo,
                "config",
                "filter.marker.clean",
                f"{sys.executable} -c \"import pathlib, sys; pathlib.Path({str(marker)!r}).write_text('ran'); sys.stdout.write(sys.stdin.read())\"",
            )
            (repo / "tracked.py").write_text("modified\n", encoding="utf-8")

            snap = read_git_diff(DiffContext("s1", str(repo), "unstaged"), 1)
            self.assertEqual(snap.status, "unavailable")
            self.assertIn("filter", snap.error.lower())
            self.assertFalse(marker.exists(), "clean filter must never execute")

            proc_repo = Path(tmp) / "proc_repo"
            _init_repo(proc_repo)
            proc_marker = Path(tmp) / "proc_filter_ran.marker"
            (proc_repo / ".gitattributes").write_text("*.py filter=procmarker\n", encoding="utf-8")
            _git(proc_repo, "add", ".gitattributes")
            _git(proc_repo, "commit", "-m", "attrs")
            _git(
                proc_repo,
                "config",
                "filter.procmarker.process",
                f"{sys.executable} -c \"import pathlib; pathlib.Path({str(proc_marker)!r}).write_text('ran')\"",
            )
            (proc_repo / "tracked.py").write_text("modified\n", encoding="utf-8")

            proc_snap = read_git_diff(DiffContext("s1", str(proc_repo), "unstaged"), 2)
            self.assertEqual(proc_snap.status, "unavailable")
            self.assertIn("filter", proc_snap.error.lower())
            self.assertFalse(proc_marker.exists(), "process filter must never execute")

    def test_strips_git_env_vars_and_clips_at_byte_and_line_caps(self) -> None:
        env = _sanitized_git_env({
            "PATH": os.environ.get("PATH", ""),
            "GIT_EXTERNAL_DIFF": "false",
            "GIT_CONFIG_PARAMETERS": "'diff.external=false'",
            "GIT_DIR": "/bogus",
        })
        self.assertNotIn("GIT_EXTERNAL_DIFF", env)
        self.assertNotIn("GIT_CONFIG_PARAMETERS", env)
        self.assertEqual(env["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_NO_LAZY_FETCH"], "1")
        self.assertEqual(env["GIT_ATTR_NOSYSTEM"], "1")
        self.assertEqual(env["LC_ALL"], "C")

        with make_test_tempdir("diff-pager-") as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)
            (repo / "tracked.py").write_text("".join(f"line {i}\n" for i in range(200)), encoding="utf-8")
            clipped_lines = read_git_diff(
                DiffContext("s1", str(repo), "unstaged"),
                1,
                max_lines=20,
            )
            self.assertEqual(clipped_lines.status, "ok")
            self.assertTrue(clipped_lines.clipped)
            self.assertIn("20 lines", clipped_lines.clip_reason)

            clipped_bytes = read_git_diff(
                DiffContext("s1", str(repo), "unstaged"),
                2,
                max_bytes=200,
            )
            self.assertEqual(clipped_bytes.status, "ok")
            self.assertTrue(clipped_bytes.clipped)

    def test_expired_snapshot_budget_does_not_launch_git(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp, patch("omh.tui.diff_pager.subprocess.Popen") as popen:
            snap = read_git_diff(DiffContext("s1", str(tmp), "unstaged"), 1, timeout_seconds=0)
        self.assertEqual(snap.status, "unavailable")
        self.assertEqual(snap.error, "git timed out")
        popen.assert_not_called()

    def test_git_calls_share_the_remaining_snapshot_budget(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            root = os.fsencode(str(tmp))
            with (
                patch("omh.tui.diff_pager.time.monotonic", side_effect=[10.0, 10.1, 11.0]),
                patch("omh.tui.diff_pager._run_git_bounded", side_effect=[
                    _RunResult(0, root + b"\ntrue\n"),
                    _RunResult(None, b"", timed_out=True, error="git timed out"),
                ]) as run,
            ):
                snap = read_git_diff(DiffContext("s1", str(tmp), "staged"), 1, timeout_seconds=3)
        self.assertEqual(snap.status, "unavailable")
        self.assertEqual(snap.error, "git timed out")
        first, second = run.call_args_list
        self.assertAlmostEqual(first.kwargs["timeout_seconds"], 2.9)
        self.assertAlmostEqual(second.kwargs["timeout_seconds"], 2.0)

    def test_silent_child_timeout_kills_and_reaps(self) -> None:
        res = _run_git_bounded(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            cwd=os.getcwd(),
            env=_sanitized_git_env(os.environ),
            timeout_seconds=0.15,
        )
        self.assertTrue(res.timed_out)
        self.assertIn("timed out", res.error)

    def test_new_and_deleted_files_have_one_heading_per_file(self) -> None:
        raw = ("diff --git a/new b/new\nnew file mode 100644\n--- /dev/null\n+++ b/new\n"
               "@@ -0,0 +1 @@\n+text\n"
               "diff --git a/old b/old\ndeleted file mode 100644\n--- a/old\n+++ /dev/null\n"
               "@@ -1 +0,0 @@\n-text\n")
        lines, count, added, removed = parse_unified_diff(raw)
        self.assertEqual((count, added, removed), (2, 1, 1))
        self.assertEqual([line.text for line in lines if line.kind == DIFF_FILE], ["new", "old"])
        self.assertEqual(sum(line.kind == DIFF_NOTE for line in lines), 2)

    def test_binary_file_and_inert_ansi_osc_stripping(self) -> None:
        raw = (
            "diff --git a/img.png b/img.png\n"
            "Binary files a/img.png and b/img.png differ\n"
            "diff --git a/esc.py b/esc.py\n"
            "--- a/esc.py\n"
            "+++ b/esc.py\n"
            "@@ -1,1 +1,1 @@\n"
            "-\x1b[31mold\x1b[0m\n"
            "+\x1b]0;pwn\x07new\n"
        )
        lines, file_count, added, removed = parse_unified_diff(raw)
        self.assertEqual(file_count, 2)
        self.assertEqual(added, 1)
        self.assertEqual(removed, 1)
        self.assertTrue(any(l.kind == DIFF_NOTE and "Binary files" in l.text for l in lines))
        for l in lines:
            self.assertEqual(l.text, strip_escapes(l.text))
            self.assertNotIn("\x1b", l.text)
        self.assertTrue(any(l.kind == DIFF_ADDED and l.text == "+new" for l in lines))
        self.assertTrue(any(l.kind == DIFF_FILE and "img.png" in l.text for l in lines))
        self.assertTrue(any(l.kind == DIFF_CONTEXT or l.kind == DIFF_ADDED for l in lines))

        # Embedded CR or Unicode line separator must not split a diff line into a spurious note.
        embedded = (
            "diff --git a/cr.py b/cr.py\n"
            "--- a/cr.py\n"
            "+++ b/cr.py\n"
            "@@ -1,1 +1,1 @@\n"
            "+first\rsecond\u2028third\r\n"
        )
        emb_lines, _, emb_added, _ = parse_unified_diff(embedded)
        self.assertEqual(emb_added, 1)
        self.assertFalse(any(l.kind == DIFF_NOTE for l in emb_lines))
        self.assertEqual(sum(1 for l in emb_lines if l.kind == DIFF_ADDED), 1)

    def test_clean_snapshot_retained_as_stale_and_error_text_sanitized_and_clip_banner(self) -> None:
        ctx = DiffContext("s1", "/tmp/r", "unstaged")
        pager = DiffPager(
            "working tree diff",
            session_id="s1",
            cwd="/tmp/r",
            mode="unstaged",
            home="/tmp",
            clock=lambda: 100.0,
            on_mode_change=lambda _m: None,
            on_refresh=lambda: None,
        )
        clean_snap = DiffSnapshot(ctx, 1, "clean", 95.0, root="/tmp/r", branch="main")
        self.assertTrue(pager.apply_snapshot(clean_snap))
        fail_snap = DiffSnapshot(ctx, 2, "unavailable", 100.0, error="\x1b[31mboom\x1b]0;pwn\x07")
        self.assertTrue(pager.apply_snapshot(fail_snap))
        text = _pager_text(pager)
        self.assertIn("Last seen", text)
        self.assertIn("refresh failed: boom", text)
        self.assertNotIn("\x1b", text)
        self.assertIn("Clean · no unstaged changes", text)

        clipped_snap = DiffSnapshot(
            ctx,
            3,
            "ok",
            100.0,
            root="/tmp/r",
            branch="main",
            lines=(DiffLine(DIFF_ADDED, "+a"), DiffLine(DIFF_ADDED, "+b")),
            file_count=1,
            added=2,
            clipped=True,
            clip_reason="512 KiB",
        )
        self.assertTrue(pager.apply_snapshot(clipped_snap))
        clipped_text = _pager_text(pager)
        self.assertIn("Diff clipped at 512 KiB · showing first 2 lines", clipped_text)


class AsyncReaderAndInvariantTests(unittest.TestCase):
    def test_blocked_read_does_not_freeze_and_mode_switch_drops_stale_result(self) -> None:
        gate = threading.Event()
        calls: list[DiffModeCall] = []

        def fake_read(ctx: DiffContext, gen: int, **_kw) -> DiffSnapshot:
            calls.append((ctx.mode, gen))
            if ctx.mode == "unstaged":
                gate.wait(2.0)
                return DiffSnapshot(ctx, gen, "ok", 1.0, root=ctx.cwd, branch="main", added=1)
            return DiffSnapshot(ctx, gen, "clean", 2.0, root=ctx.cwd, branch="main")

        reader = DiffReader(read_fn=fake_read)
        try:
            ctx_u = DiffContext("s1", "/tmp/r", "unstaged")
            g1 = reader.start(ctx_u)
            time.sleep(0.05)
            # Switch to staged while unstaged is blocked
            ctx_s = DiffContext("s1", "/tmp/r", "staged")
            g2 = reader.select(ctx_s)
            gate.set()
            deadline = time.monotonic() + 2.0
            snap = None
            while time.monotonic() < deadline:
                snap = reader.take(ctx_s, min_generation=g2)
                if snap is not None:
                    break
                time.sleep(0.02)
            self.assertIsNotNone(snap)
            assert snap is not None
            self.assertEqual(snap.context.mode, "staged")
            self.assertEqual(snap.generation, g2)
            # Stale unstaged generation must never be returned for staged
            self.assertIsNone(reader.take(ctx_u, min_generation=g1))
        finally:
            gate.set()
            reader.close()

    def test_open_toggle_refresh_close_leave_composer_draft_and_turn_untouched(self) -> None:
        with make_test_tempdir("diff-pager-") as tmp:
            repo = Path(tmp) / "repo"
            _init_repo(repo)
            app, _term, client = _make_app({})
            app._adopt_session({"session_id": "s1", "info": {"cwd": str(repo)}})
            app.composer.replace(0, 0, "draft stays intact")
            app.turn_pending = True
            client.sent.clear()

            app._diff("")
            self.assertIsInstance(app.pager, DiffPager)
            assert isinstance(app.pager, DiffPager)
            self.assertEqual(app.pager.mode, "unstaged")

            # Toggle staged
            self.assertTrue(app.pager.handle_key(Key(CHAR, "s"), 30))
            self.assertEqual(app.pager.mode, "staged")
            # Refresh
            self.assertTrue(app.pager.handle_key(Key(CHAR, "r"), 30))
            # Close
            self.assertFalse(app.pager.handle_key(Key(ESCAPE), 30))
            app._leave_pager()
            if app.diff_reader is not None:
                app.diff_reader.close()

            self.assertEqual(app.composer.text, "draft stays intact")
            self.assertTrue(app.turn_pending)
            self.assertEqual(client.sent, [])

    def test_in_flight_invalidation_resize_close_and_pending_approval_untouched(self) -> None:
        gate = threading.Event()
        with make_test_tempdir("diff-pager-") as tmp:
            repo1 = Path(tmp) / "repo1"
            repo2 = Path(tmp) / "repo2"
            _init_repo(repo1)
            _init_repo(repo2)

            def slow_read(ctx: DiffContext, gen: int, **_kw) -> DiffSnapshot:
                gate.wait(2.0)
                return DiffSnapshot(ctx, gen, "ok", 1.0, root=ctx.cwd, branch="main", added=1)

            app, _term, client = _make_app({})
            app.make_diff_reader = lambda **kw: DiffReader(read_fn=slow_read, **kw)
            app._adopt_session({"session_id": "s1", "info": {"cwd": str(repo1)}})
            # Simulate a pending approval prompt already queued on the session.
            app.waiting_requests.append({"request_id": "req-1", "kind": "approval", "command": "rm -rf /tmp/x"})
            client.sent.clear()

            app._diff("")
            self.assertIsInstance(app.pager, DiffPager)
            assert isinstance(app.pager, DiffPager)
            # Terminal resize while read is blocked renders cleanly without freezing.
            self.assertIn("Reading", _pager_text(app.pager, 60, 15))
            self.assertIn("Reading", _pager_text(app.pager, 120, 40))

            # Workspace change during in-flight read invalidates pager and drops late snapshot.
            app._on_event(Event("session.info", "s1", {"cwd": str(repo2)}))
            gate.set()
            time.sleep(0.05)
            app._take_diff()
            self.assertIn("session workspace changed", _pager_text(app.pager))

            # Closing pager stops reader and leaves pending approval untouched.
            app._leave_pager()
            assert app.diff_reader is not None
            self.assertFalse(app.diff_reader._open)
            self.assertIsNone(app.diff_reader._context)
            self.assertEqual(len(app.waiting_requests), 1)
            self.assertEqual(app.waiting_requests[0]["request_id"], "req-1")
            self.assertEqual(client.sent, [])
            app.diff_reader.close()


class TestDiffPagerSearch(unittest.TestCase):
    def test_slash_search_accepts_s_and_r_and_esc_clears_before_closing(self) -> None:
        refreshes: list[str] = []
        pager = DiffPager(
            title="diff",
            mode="unstaged",
            cwd="/tmp/repo",
            on_mode_change=lambda m: refreshes.append(f"mode:{m}"),
            on_refresh=lambda: refreshes.append("refresh"),
        )
        pager.lines = [(Span("first line"),), (Span("src/alpha"),), (Span("rust_file"),), (Span("end"),)]
        self.assertTrue(pager.handle_key(Key(CHAR, "/"), 5))
        self.assertTrue(pager.search_active)
        # Typing 's' and 'r' during search must not switch mode or refresh
        self.assertTrue(pager.handle_key(Key(CHAR, "s"), 5))
        self.assertTrue(pager.handle_key(Key(CHAR, "r"), 5))
        self.assertEqual(refreshes, [])
        self.assertTrue(pager.handle_key(Key(ENTER), 5))
        self.assertFalse(pager.search_active)
        self.assertEqual(pager.top, 1)
        # First Esc clears search, second Esc closes
        self.assertTrue(pager.handle_key(Key(ESCAPE), 5))
        self.assertEqual(pager._search_query, "")
        self.assertFalse(pager.handle_key(Key(ESCAPE), 5))


DiffModeCall = tuple[str, int]
