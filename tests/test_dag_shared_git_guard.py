"""Tests for #4097: shared-checkout git guard and overlapping-commit settle observation."""

from __future__ import annotations

import os
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from _local_package import load_local_package

load_local_package()

import test_dag_tool as dag_tests  # noqa: E402
from _delegation_state import PARENT, homes, start  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import observe_subagent_stop  # noqa: E402
from omh.plugin_bundle.omh.hooks import nudge_budget, session_attendance  # noqa: E402
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call  # noqa: E402

RUN = "feat"
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.org",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.org",
}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, env=GIT_ENV, capture_output=True, text=True, check=True,
    ).stdout


def _returned(home, name: str, tool: str = "terminal") -> None:
    dag_tests.handoff(home, RUN, name)
    observe_subagent_stop(
        {
            "parent_session_id": PARENT,
            "parent_turn_id": "turn-3",
            "child_session_id": f"child-{name}",
            "child_role": "leaf",
            "child_status": "completed",
            "duration_ms": 1,
            "tool_call_history": [{"tool": tool}],
            **home.hooks(),
        },
        now=time.time(),
    )


class _SharedGitFixture(unittest.TestCase):
    include_review = False
    include_unscoped = False

    def setUp(self) -> None:
        context = homes()
        self.home = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.repo = (self.home.omh.parent / "repo").resolve()
        (self.repo / "src" / "api").mkdir(parents=True)
        (self.repo / "src" / "api.py").write_text("api = 0\n", encoding="utf-8")
        (self.repo / "src" / "ui.py").write_text("ui = 0\n", encoding="utf-8")
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-qm", "base")
        cwd = mock.patch.dict(os.environ, {"TERMINAL_CWD": str(self.repo)})
        cwd.start()
        self.addCleanup(cwd.stop)
        session_attendance.reset_session_attendance()
        nudge_budget.reset_nudge_budget()
        self.addCleanup(session_attendance.reset_session_attendance)
        self.addCleanup(nudge_budget.reset_nudge_budget)
        dag_tests.slots_table(self.home)
        nodes = [
            dag_tests.node("api", scope=("src/api.py", "src/api/")),
            dag_tests.node("ui", category="unspecified-low", scope=("src/ui.py",)),
            dict(
                dag_tests.node("verify", category="unspecified-high", depends_on=("api", "ui"), role="verify"),
                read_only=True,
            ),
        ]
        if self.include_review:
            nodes.append(dict(dag_tests.node("review", category="unspecified-high", role="review"), read_only=True))
        if self.include_unscoped:
            nodes.append(dag_tests.node("free", category="unspecified-high"))
        defined = dag_tests.call(action="define", run=RUN, goal="feature works", nodes=nodes)
        self.assertEqual(defined["status"], "ok", defined)
        dag_tests.call(action="ready", run=RUN)
        dag_tests.child_started(self.home, RUN, "api")
        dag_tests.child_started(self.home, RUN, "ui")
        if self.include_review:
            dag_tests.child_started(self.home, RUN, "review")
        if self.include_unscoped:
            dag_tests.child_started(self.home, RUN, "free")
        (self.repo / "src" / "api.py").write_text("api = 1\n", encoding="utf-8")
        (self.repo / "src" / "ui.py").write_text("ui = 1\n", encoding="utf-8")

    def run_terminal(self, session: str, command: str, *, workdir: str | None = None) -> dict | None:
        args: dict[str, object] = {"command": command}
        if workdir is not None:
            args["workdir"] = workdir
        return pre_tool_call(
            tool_name="terminal",
            args=args,
            session_id=session,
            task_id=session,
            turn_id="turn-1",
            **self.home.hooks(),
        )

    def assertBlocked(self, directive: dict | None, node_id: str, sibling: str = "ui") -> None:
        self.assertIsNotNone(directive)
        assert directive is not None
        self.assertEqual(directive["action"], "block")
        self.assertIn(f"DAG node {node_id} in run {RUN}", directive["message"])
        self.assertIn(sibling, directive["message"])
        self.assertIn("git add -- <own paths>", directive["message"])


class SharedGitGuardTests(_SharedGitFixture):
    def test_whole_tree_git_commands_from_issue_table_are_blocked(self) -> None:
        commands = [
            "git stash",
            "git stash push -m 'wip'",
            "git stash pop",
            "git stash apply",
            "git stash drop",
            "git stash clear",
            "git reset --hard",
            "git reset --hard HEAD~1",
            "git clean -f",
            "git clean -fd",
            "git clean -fdx",
            "git clean --force -d",
            "git checkout -- .",
            "git checkout .",
            "git checkout main",
            "git checkout -- src/ui.py",
            "git checkout -b other-branch",
            "git restore .",
            "git restore --staged .",
            "git restore src/ui.py",
            "git switch other",
            "git add -A",
            "git add --all",
            "git add -u",
            "git add .",
            "git add -- .",
            "git add src/ui.py",
            "git add -A && git commit -qm 'api done'",
            "git commit -a -m 'api done'",
            "git commit --all -m 'api done'",
            "git commit -qam 'api done'",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertBlocked(self.run_terminal("child-api", command), "api", "ui")

    def test_plain_git_commit_blocks_when_index_holds_sibling_path_and_passes_when_clean_or_own(self) -> None:
        # Clean index: control command passes.
        self.assertIsNone(self.run_terminal("child-api", "git add -- src/api.py && git commit -qm 'api done'"))
        # Own-scope path staged: plain git commit passes.
        _git(self.repo, "add", "--", "src/api.py")
        self.assertIsNone(self.run_terminal("child-api", "git commit -qm 'api done'"))
        # Sibling path also staged: plain git commit is refused and names the staged path.
        _git(self.repo, "add", "--", "src/ui.py")
        directive = self.run_terminal("child-api", "git commit -qm 'api done'")
        self.assertBlocked(directive, "api", "ui")
        assert directive is not None
        self.assertIn("src/ui.py", directive["message"])
        # Path-limited commit of own scope only still passes even with sibling path staged.
        self.assertIsNone(self.run_terminal("child-api", "git commit -qm 'api done' -- src/api.py"))

    def test_read_only_git_and_own_scope_commands_pass(self) -> None:
        allowed = [
            "git status",
            "git diff",
            "git diff -- src/ui.py",
            "git log -n 5",
            "git show HEAD",
            "git stash list",
            "git stash show",
            "git clean -n -d",
            "git add -n -A",
            "git add -- src/api.py",
            "git add -- src/api/routes.py",
            "git checkout -- src/api.py",
            "git restore -- src/api.py",
            "git reset HEAD -- src/api.py",
            "git commit --dry-run -a -m 'check'",
            "git commit -qm 'api done' -m 'mentions -a inside message'",
            "git commit -qma",  # `-m` consumes `a` as its value, not `-a`
            "echo 'git stash && git reset --hard'",
            "git status # git stash",
        ]
        for command in allowed:
            with self.subTest(command=command):
                self.assertIsNone(self.run_terminal("child-api", command))

    def test_compound_commands_subshells_wrappers_and_dash_c(self) -> None:
        sub = self.repo / "src"
        self.assertBlocked(self.run_terminal("child-api", "cd src && git stash"), "api", "ui")
        self.assertBlocked(self.run_terminal("child-api", "echo hi; git reset --hard"), "api", "ui")
        self.assertBlocked(self.run_terminal("child-api", "echo hi\ngit clean -fd"), "api", "ui")
        self.assertBlocked(self.run_terminal("child-api", "env FOO=1 git stash"), "api", "ui")
        self.assertBlocked(self.run_terminal("child-api", "bash -c 'git stash'"), "api", "ui")
        self.assertBlocked(self.run_terminal("child-api", f"git -C {sub} stash"), "api", "ui")
        self.assertBlocked(self.run_terminal("child-api", "cd src && git add -- ui.py"), "api", "ui")
        self.assertBlocked(self.run_terminal("child-api", "git -C src add -- ui.py"), "api", "ui")
        # Path-limited own file from subdirectory via `cd` or `git -C` passes.
        self.assertIsNone(self.run_terminal("child-api", "cd src && git add -- api.py"))
        self.assertIsNone(self.run_terminal("child-api", "git -C src add -- api.py"))
        # Subshell `cd` into an unrelated directory does not hide a following git stash in the repo.
        other = (self.home.omh.parent / "unrelated-repo").resolve()
        other.mkdir()
        self.assertBlocked(self.run_terminal("child-api", f"(cd {other} && echo ok) && git stash"), "api", "ui")
        # Git targeting an unrelated checkout outside the workspace passes.
        self.assertIsNone(self.run_terminal("child-api", f"git -C {other} stash"))
        # Calling from `/tmp` with `git -C <workspace>` still blocks.
        with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(other)}):
            self.assertBlocked(self.run_terminal("child-api", f"git -C {self.repo} stash"), "api", "ui")

    def check(self, *, passes: tuple[str, ...], refused: tuple[str, ...]) -> None:
        for command in passes:
            with self.subTest(passes=command):
                self.assertIsNone(self.run_terminal("child-api", command))
        for command in refused:
            with self.subTest(refused=command):
                self.assertBlocked(self.run_terminal("child-api", command), "api", "ui")

    def test_add_all_clean_and_reset_pass_when_every_path_is_in_the_own_scope(self) -> None:
        self.check(
            passes=(
                "git add -A src/api",
                "git add --all -- src/api.py",
                "git add -u -- src/api.py",
                "git clean -f src/api",
                "git clean -fdx -e keep -- src/api/",
                "git reset src/api.py",
                "git reset -q HEAD~1 src/api.py src/api",
                "cd src && git reset HEAD api.py",
            ),
            refused=(
                "git add -A src",
                "git add -A -- src/api src/ui.py",
                "git add -u .",
                "git add -A -p src/api",
                "git add -A --pathspec-from-file=specs src/api",
                "git clean -fd src",
                "git clean -f -- src/api src/ui.py",
                "git clean -fi src/api",
                "git reset",
                "git reset HEAD~1",
                "git reset src/ui.py",
                "git reset HEAD src/ui.py",
                "git reset src/ui.py src/api.py",  # the first word is a path here, not a tree-ish
                "git reset 'src/*' src/api.py",
                "git reset -p src/api.py",
                "git reset --hard HEAD src/api.py",
            ),
        )

    def test_ambiguous_first_path_and_comments_do_not_hide_a_mutation(self) -> None:
        self.check(
            passes=(
                "git checkout src/api.py src/api",
                "git checkout HEAD src/api.py",
                "git checkout main -- src/api.py",
                "git checkout -- src/api/missing.py",
                "git reset -- src/api/missing.py",
                "git status # git stash\ngit diff",
                "echo '# git stash'",
                "git clean -f 'src/api/*.tmp'",
            ),
            refused=(
                "git checkout src/ui.py src/api.py",
                "git checkout 'src/*' src/api.py",
                "git checkout deleted.py src/api.py",
                "git checkout src/api/possible-branch",
                "git reset src/api/possible-branch",
                "git checkout --recurse-submodules src/ui.py src/api.py",
                "git restore --recurse-submodules src/ui.py src/api.py",
                "git reset --recurse-submodules src/ui.py src/api.py",
                "git reset deleted.py src/api.py",
                "git clean -f 'src/api*'",
                "git add -A src/ui.py -- src/api.py",
                "git restore src/ui.py -- src/api.py",
                "git commit src/ui.py -- src/api.py",
                "git rm src/ui.py -- src/api.py",
                "git mv src/ui.py -- src/api.py",
                "echo hi # note\ngit stash",
                "echo hi # don't strip this newline\ngit stash",
                "echo a#b && git stash",
                "echo hi # <<EOF\ngit stash\nEOF",
                "cat <<'EOF'\nquoted\nEOF\necho ok # done\ngit stash",
            ),
        )

    def test_heredoc_body_is_data(self) -> None:
        body = "git stash\ndon't \"git add -A\"\n"
        self.check(
            passes=(
                f"cat > /tmp/note <<EOF\n{body}EOF",
                f"cat > /tmp/note <<'END OF NOTE'\n{body}END OF NOTE\ngit status",
                f"cat > /tmp/note <<-\\EOF\n\t{body}\tEOF\n",
                f"cat <<A - <<'B' > /tmp/note\n{body}A\n{body}B\ngit add -- src/api.py",
                f"git commit -F- -- src/api.py <<'EOF'\n{body}EOF",
                f"git commit -m \"$(cat <<'EOF'\n{body}EOF\n)\" -- src/api.py",
                "cat > /tmp/note <<EOF\nnow $(date)\ngit stash\nEOF",
                "cat <<'EOF'\n`git stash`\nEOF",
            ),
            refused=(
                f"cat > /tmp/note <<'EOF' && git stash\n{body}EOF",
                f"cat > /tmp/note <<'EOF'\n{body}EOF\ngit stash",
                f"git commit -m \"$(cat <<'EOF'\n{body}EOF\n)\" -- src/api.py && git stash",
                "cat <<< EOF\ngit stash\nEOF",
                "cat <<EOF\n`git stash`\nEOF",
                "sh <<EOF\n# note\ngit stash\nEOF",
                "echo 'a <<EOF'\ngit stash\nEOF",
                "echo \"a <<EOF\"\ngit stash\nEOF",
                "echo a # <<EOF\ngit status\ngit stash\nEOF",
                "cat > /tmp/note <<EOF\ngit stash",  # never closed: every line is judged, as before
                "cat > /tmp/note <<EOF\n$(git stash)\nEOF",  # the shell runs this while it expands the body
            ),
        )

    def test_heredoc_run_by_a_shell_is_still_refused(self) -> None:
        self.check(
            passes=("bash <<'EOF'\ngit add -- src/api.py\nEOF",),
            refused=(
                "bash <<'EOF'\ngit stash\nEOF",
                "cat <<'A'\ndon't\nA\nbash <<'B'\ngit stash\nB",
                "sh -s <<EOF\ngit stash\nEOF",
                "env FOO=1 timeout 5 /bin/bash <<-EOF\n\tgit stash\n\tEOF",
                "docker exec -i box bash <<'EOF'\ngit stash\nEOF",
                "cat <<'EOF' | sh\ngit stash\nEOF",
                "$SHELL <<'EOF'\ngit stash\nEOF",
                "bash -c \"$(cat <<'EOF'\ngit stash\nEOF\n)\"",
                "eval \"$(cat <<'EOF'\ngit stash\nEOF\n)\"",
                "cat > /tmp/run.sh <<'EOF'\ngit stash\nEOF\nbash /tmp/run.sh",
            ),
        )

    def test_eval_and_shell_keywords_do_not_hide_git(self) -> None:
        self.check(
            passes=(
                "eval 'git status'",
                "if git diff --quiet; then git add -- src/api.py; else git status; fi",
                "{ git add -- src/api.py; }",
                "echo then git stash",
            ),
            refused=(
                'eval "git stash"',
                "eval git add -A",
                "! git stash",
                "{ git stash; }",
                "time { git stash; }",
                "if true; then git stash; fi",
                "if git stash; then echo ok; fi",
                "if a; then b; elif git stash; then c; else git add -A; fi",
                "if a; then b; else ! git stash; fi",
                "while git stash; do sleep 1; done",
                "until git stash; do sleep 1; done",
                "for i in 1; do git stash; done",
            ),
        )

    def test_windows_backslash_paths_survive_tokenization(self) -> None:
        from omh.plugin_bundle.omh.dag_shared_git import _tokenize

        self.assertEqual(
            _tokenize(r"git -C C:\Users\demo\AppData\Local\Temp\unrelated-repo stash", windows_paths=True),
            ["git", "-C", r"C:\Users\demo\AppData\Local\Temp\unrelated-repo", "stash"],
        )
        self.assertEqual(
            _tokenize(r'git -C "C:\Users\demo\my work\repo" stash', windows_paths=True),
            ["git", "-C", r"C:\Users\demo\my work\repo", "stash"],
        )
        self.assertEqual(
            _tokenize(r"git add .\src\api.py && git commit -m 'api done'", windows_paths=True),
            ["git", "add", r".\src\api.py", "&&", "git", "commit", "-m", "api done"],
        )
        self.assertEqual(
            _tokenize(r'git commit -m "say \"hi\""', windows_paths=True),
            ["git", "commit", "-m", 'say "hi"'],
        )

    def test_commit_optional_arg_flags_do_not_swallow_following_flags_or_paths(self) -> None:
        self.check(
            passes=(
                "git commit -Sdeadbeef -m 'api done' -- src/api.py",
                "git commit --gpg-sign=deadbeef -m 'api done' -- src/api.py",
                "git commit -uall -m 'api done' -- src/api.py",
                "git commit -quno -m 'api done' -- src/api.py",
                "git commit --untracked-files=all -m 'api done' -- src/api.py",
                "git commit -S -h",
                "git commit -u --help",
            ),
            refused=(
                "git commit -S -a -m 'api done'",
                "git commit -qS -a -m 'api done'",
                "git commit --gpg-sign -a -m 'api done'",
                "git commit -u -a -m 'api done'",
                "git commit -qu -a -m 'api done'",
                "git commit --untracked-files -a -m 'api done'",
                "git commit -S src/ui.py -m 'api done'",
                "git commit --gpg-sign src/ui.py -m 'api done'",
                "git commit -u src/ui.py -m 'api done'",
                "git commit --untracked-files src/ui.py -m 'api done'",
                "git commit -S -i src/api.py -m 'api done'",
                "git commit -u -p -m 'api done'",
                "git commit -aS -m 'api done'",
            ),
        )

    def test_stash_option_values_and_implicit_push_are_not_misread_as_readonly_or_help(self) -> None:
        self.check(
            passes=(
                "git stash list",
                "git stash list -n 5",
                "git stash show",
                "git stash show -p",
                "git stash -h",
                "git stash --help",
                "git stash push --help",
                "git stash -m msg -h",
            ),
            refused=(
                "git stash -m list",
                "git stash --message show",
                "git stash -m -h",
                "git stash -m --help",
                "git stash push -m -h",
                "git stash push -m --help",
                "git stash -m-h",
                "git stash -um list",
                "git stash -u list",
                "git stash -- list",
                "git stash store -m -h HEAD",
                "git stash push --pathspec-from-file -h",
            ),
        )

    def test_no_other_writer_parent_and_unbound_sessions_are_unchanged(self) -> None:
        # Parent session is unchanged even while writing children are out.
        self.assertIsNone(self.run_terminal(PARENT, "git stash"))
        self.assertIsNone(self.run_terminal(PARENT, "git reset --hard"))
        # Unbound child session is unchanged.
        start(self.home, "plain-child", "sa-plain", "unrelated task", now=time.time())
        self.assertIsNone(self.run_terminal("plain-child", "git stash"))
        # Once sibling `ui` settles, `api` is the sole writer and behavior is unchanged.
        _returned(self.home, "ui", "write_file")
        settled = dag_tests.call(action="settle", run=RUN, node="ui", outcome="accepted")
        self.assertEqual(settled["status"], "ok", settled)
        self.assertIsNone(self.run_terminal("child-api", "git stash"))
        self.assertIsNone(self.run_terminal("child-api", "git add -A && git commit -qm 'solo'"))

    def test_a_child_stages_and_commits_its_own_files_in_a_linked_worktree(self) -> None:
        """The scope counts from the worktree's root there, as it does for a file write (#4120)."""
        tree = self.repo / ".worktrees" / "api"
        _git(self.repo, "worktree", "add", "-q", "-b", "wt-api", str(tree))
        for command in ("git add -- src/api.py", "git add -- src/api.py && git commit -qm x", "git commit -qm x -- src/api.py",
                        "git restore -- src/api.py", "git add -- 'src/api/*.py'"):
            with self.subTest(allowed=command):
                self.assertIsNone(self.run_terminal("child-api", command, workdir=str(tree)))
        self.assertIsNone(self.run_terminal("child-api", "cd .worktrees/api && git add -- src/api.py"))
        for command in ("git add -- src/ui.py", "git add -A", "git reset --hard", "git stash", "git -C ../.. add -- src/ui.py"):
            with self.subTest(refused=command):
                self.assertBlocked(self.run_terminal("child-api", command, workdir=str(tree)), "api")
        # What is staged there is still read before a plain commit.
        (tree / "src" / "api.py").write_text("api = 2\n", encoding="utf-8")
        _git(tree, "add", "src/api.py")
        self.assertIsNone(self.run_terminal("child-api", "git commit -qm x", workdir=str(tree)))
        (tree / "src" / "ui.py").write_text("ui = 2\n", encoding="utf-8")
        _git(tree, "add", "src/ui.py")
        self.assertBlocked(self.run_terminal("child-api", "git commit -qm x", workdir=str(tree)), "api")
        # A folder that is no worktree of this repository shares the main checkout's index.
        (self.repo / ".worktrees" / "plain" / "src").mkdir(parents=True)
        self.assertBlocked(self.run_terminal("child-api", "git add -- src/api.py", workdir=".worktrees/plain"), "api")


class UnscopedChildSharedGitTests(_SharedGitFixture):
    include_unscoped = True

    def test_a_siblings_file_is_refused_in_a_linked_worktree_as_in_the_main_checkout(self) -> None:
        tree = self.repo / ".worktrees" / "free"
        _git(self.repo, "worktree", "add", "-q", "-b", "wt-free", str(tree))
        for folder in (self.repo, tree):
            for command in ("git add -- src/ui.py", "git commit -qm x -- src/ui.py", "git add -- 'src/api/*.py'"):
                with self.subTest(folder=folder.name, refused=command):
                    self.assertBlocked(self.run_terminal("child-free", command, workdir=str(folder)), "free")
            with self.subTest(folder=folder.name, allowed="its own file"):
                self.assertIsNone(self.run_terminal("child-free", "git add -- src/free.py", workdir=str(folder)))
                self.assertIsNone(self.run_terminal("child-free", "git commit -qm x", workdir=str(folder)))
            (folder / "src" / "ui.py").write_text("ui = 2\n", encoding="utf-8")
            _git(folder, "add", "src/ui.py")
            with self.subTest(folder=folder.name, refused="a plain commit with it staged"):
                self.assertBlocked(self.run_terminal("child-free", "git commit -qm x", workdir=str(folder)), "free")


class ReadOnlyChildSharedGitTests(_SharedGitFixture):
    include_review = True

    def test_read_only_child_is_refused_mutating_git_while_writers_are_out(self) -> None:
        for command in (
            "git stash",
            "git reset --hard",
            "git clean -fd",
            "git checkout -- src/api.py",
            "git restore src/api.py",
            "git switch main",
            "git add -- src/api.py",
            "git commit -qm 'nope'",
        ):
            with self.subTest(command=command):
                directive = self.run_terminal("child-review", command)
                self.assertBlocked(directive, "review", "api")
                assert directive is not None
                self.assertIn("read-only", directive["message"])
        # Read-only git commands still pass for the read-only child.
        for command in ("git status", "git diff", "git log -n 1", "git stash list", "git stash show"):
            with self.subTest(allowed=command):
                self.assertIsNone(self.run_terminal("child-review", command))

    def test_read_only_child_gets_none_of_the_path_limited_forms(self) -> None:
        for command in ("git add -A src/api", "git clean -f src/api", "git reset src/api.py"):
            with self.subTest(command=command):
                self.assertBlocked(self.run_terminal("child-review", command), "review", "api")

    def test_only_read_only_sibling_does_not_trigger_guard_on_sole_writer(self) -> None:
        _returned(self.home, "ui", "write_file")
        self.assertEqual(dag_tests.call(action="settle", run=RUN, node="ui", outcome="accepted")["status"], "ok")
        # Only `review` (read_only=True) remains open beside `api`: no other *writing* node is out.
        self.assertIsNone(self.run_terminal("child-api", "git stash"))

    def test_read_only_child_alone_cannot_throw_away_uncommitted_work(self) -> None:
        for name in ("api", "ui"):
            _returned(self.home, name, "write_file")
            self.assertEqual(dag_tests.call(action="settle", run=RUN, node=name, outcome="accepted")["status"], "ok")
        for command in ("git stash", "git reset --hard", "git checkout -- .", "git clean -fd", "git add -A && git commit -qm x"):
            with self.subTest(command=command):
                directive = self.run_terminal("child-review", command)
                self.assertBlocked(directive, "review", "read-only")
                assert directive is not None
                self.assertNotIn("sibling", directive["message"])
        for command in ("git status", "git diff", "git stash list", "git fetch"):
            with self.subTest(allowed=command):
                self.assertIsNone(self.run_terminal("child-review", command))
        elsewhere = self.repo.parent / "copy"
        _git(self.repo, "clone", "-q", ".", str(elsewhere))
        self.assertIsNone(self.run_terminal("child-review", f"git -C {elsewhere} checkout -q HEAD"))


class SettleOverlappingCommitTests(_SharedGitFixture):
    def test_settling_node_that_committed_sibling_scope_reports_changed_not_clean(self) -> None:
        # Simulate a child bypassing the hook (e.g. via a script or git alias) and committing both files.
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "api accidentally committed ui")
        _returned(self.home, "api", "terminal")
        api = dag_tests.call(action="settle", run=RUN, node="api", outcome="accepted")
        self.assertEqual(api["status"], "ok", api)
        api_row = next(item for item in api["nodes"] if item["id"] == "api")
        self.assertEqual(api_row["workspace"]["state"], "changed")
        self.assertEqual(api_row["workspace"]["paths"], ["src/ui.py"])
        self.assertTrue(api_row["workspace"]["overlap"])
        self.assertIn("src/ui.py", api["say"])
        # Verdict cannot report verified before a later verify checks the reported change.
        record = dag_run.read_run(dag_run.record_path(self.home.omh, PARENT, RUN))
        assert record is not None
        self.assertIn("workspace_changes_unverified", dag_run.goal_verdict(record, dag_run.derive(record, [], 0))[1])
        # Handing out verify includes the flagged sibling path in its context brief.
        _returned(self.home, "ui", "write_file")
        ui = dag_tests.call(action="settle", run=RUN, node="ui", outcome="accepted")
        self.assertEqual(ui["status"], "ok", ui)
        self.assertIn("src/ui.py", ui["calls"][0]["tasks"][0]["context"])

    def test_settling_node_that_committed_only_own_scope_stays_clean_while_sibling_is_dirty(self) -> None:
        _git(self.repo, "add", "--", "src/api.py")
        _git(self.repo, "commit", "-qm", "api only")
        _returned(self.home, "api", "terminal")
        api = dag_tests.call(action="settle", run=RUN, node="api", outcome="accepted")
        self.assertEqual(api["status"], "ok", api)
        api_row = next(item for item in api["nodes"] if item["id"] == "api")
        self.assertEqual(api_row["workspace"]["state"], "clean")
        self.assertEqual(api_row["workspace"]["paths"], [])

    def settle_both(self) -> list[tuple[str, list[str]]]:
        for name in ("api", "ui"):
            _returned(self.home, name, "terminal")
            result = dag_tests.call(action="settle", run=RUN, node=name, outcome="accepted")
            self.assertEqual(result["status"], "ok", result)
        rows = {item["id"]: item["workspace"] for item in result["nodes"]}
        return [(rows[name]["state"], rows[name]["paths"]) for name in ("api", "ui")]

    def test_nodes_that_each_committed_only_their_own_scope_both_settle_clean(self) -> None:
        _git(self.repo, "commit", "-qm", "api", "--", "src/api.py")
        _git(self.repo, "commit", "-qm", "ui", "--", "src/ui.py")
        self.assertEqual(self.settle_both(), [("clean", []), ("clean", [])])

    def test_rewound_head_is_not_evidence_of_an_independent_commit(self) -> None:
        from omh.plugin_bundle.omh import dag_workspace, kanban_dag_evidence

        _git(self.repo, "commit", "-qm", "ui", "--", "src/ui.py")
        stale_head = _git(self.repo, "rev-parse", "HEAD").strip()
        _git(self.repo, "reset", "--hard", "HEAD~1")
        record = {"workspace_root": str(self.repo), "session_id": PARENT}
        observed = dag_workspace.reader(record, self.home.omh, kanban_dag_evidence)(stale_head)
        self.assertEqual(observed.get("committed"), ["src/ui.py"])
        self.assertEqual(dag_workspace._mixed(
            observed.get("commits", []), ["src/api.py"], ["src/ui.py"], str(self.repo), {"src/ui.py"},
        ), {"src/ui.py"})

    def test_history_walk_limit_applies_even_when_the_endpoint_diff_is_small(self) -> None:
        from omh.plugin_bundle.omh import dag_workspace, kanban_dag_evidence

        base = _git(self.repo, "rev-parse", "HEAD").strip()
        _git(self.repo, "commit", "-qam", "both")
        (self.repo / "src/api.py").write_text("api = 2\n", encoding="utf-8")
        _git(self.repo, "commit", "-qam", "api again")
        record = {"workspace_root": str(self.repo), "session_id": PARENT}
        with mock.patch.object(kanban_dag_evidence, "_MAX_WALK_FILES", 2):
            observed = dag_workspace.reader(record, self.home.omh, kanban_dag_evidence)(base)
        self.assertEqual(observed, {"reason": "walk_limit"})

    def test_one_mixed_commit_among_clean_ones_is_reported_to_both_nodes(self) -> None:
        _git(self.repo, "commit", "-qm", "api", "--", "src/api.py")
        (self.repo / "src" / "api.py").write_text("api = 2\n", encoding="utf-8")
        _git(self.repo, "commit", "-qam", "both")
        self.assertEqual(self.settle_both(), [("changed", ["src/ui.py"]), ("changed", ["src/api.py"])])

    def test_a_committed_path_outside_every_active_scope_is_still_reported(self) -> None:
        (self.repo / "notes.md").write_text("x\n", encoding="utf-8")
        _git(self.repo, "add", "--", "notes.md")
        _git(self.repo, "commit", "-qm", "notes", "--", "notes.md")
        _git(self.repo, "commit", "-qm", "api", "--", "src/api.py")
        self.assertEqual(self.settle_both(), [("changed", ["notes.md"]), ("changed", ["notes.md"])])


if __name__ == "__main__":
    unittest.main()
