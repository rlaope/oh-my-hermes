"""`pre_tool_call` holds a dag-ulw node's child to the write scope its node declared.

The run is defined through `omh_dag` and the children start through the
delegation ledger's own `subagent_start` observer with the payload Hermes
sends, so the `[dag:run/node]` binding is the one a live run produces. The
write goes through the real hook entry with the child's session id.
"""

from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import time
import unittest
from unittest import mock

from _local_package import load_local_package

load_local_package()

import test_dag_tool as dag_tests  # noqa: E402  (helpers only; a module import keeps its tests out of this file)
from _delegation_state import PARENT, homes, start  # noqa: E402
import json  # noqa: E402

from omh.plugin_bundle.omh import dag_run, dag_scope_guard, toolcall_rules  # noqa: E402
from omh.plugin_bundle.omh.hooks import nudge_budget, session_attendance  # noqa: E402
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call  # noqa: E402

RUN = "feat"
NODES = [
    dag_tests.node("api", scope=("src/api.py", "src/api/")),
    dag_tests.node("ui", category="unspecified-low", scope=("src/ui.py",)),
    dag_tests.node("docs", category="writing", depends_on=("api",), scope=("docs/*.md",)),
    dag_tests.node("verify", category="unspecified-high", depends_on=("api", "ui", "docs"),
                   label="Verify the feature", role="verify"),
]


class _Run(unittest.TestCase):
    nodes = NODES
    started = ("api", "ui")

    def setUp(self) -> None:
        context = homes()
        self.home = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.workspace = (self.home.omh.parent / "repo").resolve()
        (self.workspace / "src" / "api").mkdir(parents=True)
        cwd = mock.patch.dict(os.environ, {"TERMINAL_CWD": str(self.workspace)})
        cwd.start()
        self.addCleanup(cwd.stop)
        session_attendance.reset_session_attendance()
        nudge_budget.reset_nudge_budget()
        self.addCleanup(session_attendance.reset_session_attendance)
        self.addCleanup(nudge_budget.reset_nudge_budget)
        dag_tests.slots_table(self.home)
        defined = dag_tests.call(action="define", run=RUN, goal="feature works", nodes=self.nodes)
        self.assertEqual(defined["status"], "ok", defined)
        for node_id in self.started:
            dag_tests.child_started(self.home, RUN, node_id)

    def write(self, session: str, path: str, *, tool: str = "write_file", args: dict | None = None) -> dict | None:
        return pre_tool_call(
            tool_name=tool,
            args=args if args is not None else {"path": path, "content": "x = 1\n"},
            session_id=session,
            task_id=session,
            turn_id="turn-1",
            **self.home.hooks(),
        )

    def assertBlocked(self, directive: dict | None, node_id: str) -> None:
        assert directive is not None
        self.assertEqual(directive["action"], "block")
        self.assertIn(f"DAG node {node_id} in run {RUN}", directive["message"])


class ScopeIsEnforcedTest(_Run):
    def test_a_write_inside_the_scope_passes(self) -> None:
        self.assertIsNone(self.write("child-api", "src/api.py"))
        self.assertIsNone(self.write("child-api", str(self.workspace / "src" / "api.py")))

    def test_a_write_outside_the_scope_is_blocked(self) -> None:
        self.assertBlocked(self.write("child-api", "src/other.py"), "api")

    def test_a_link_inside_a_scoped_directory_cannot_redirect_a_write_to_a_sibling(self) -> None:
        link = self.workspace / "src/api/link"
        try:
            link.symlink_to("../ui.py")
        except OSError:
            self.skipTest("cannot create symlinks here")
        self.assertBlocked(self.write("child-api", str(link)), "api")

    def test_a_write_into_a_sibling_nodes_scope_is_blocked(self) -> None:
        self.assertBlocked(self.write("child-api", "src/ui.py"), "api")
        self.assertBlocked(self.write("child-ui", "src/api.py"), "ui")

    def test_a_directory_entry_covers_what_is_under_it_and_nothing_beside_it(self) -> None:
        self.assertIsNone(self.write("child-api", "src/api/routes/v1.py"))
        self.assertBlocked(self.write("child-api", "src/apix.py"), "api")
        self.assertBlocked(self.write("child-api", "src/api2/x.py"), "api")

    def test_a_glob_entry_matches_the_workspace_relative_path(self) -> None:
        dag_tests.child_started(self.home, RUN, "docs")
        self.assertIsNone(self.write("child-docs", "docs/api.md"))
        self.assertBlocked(self.write("child-docs", "docs/api.py"), "docs")

    def test_a_v4a_patch_is_blocked_when_any_header_is_outside(self) -> None:
        body = "*** Begin Patch\n*** Update File: src/api.py\n@@\n-a\n+b\n*** Update File: src/ui.py\n@@\n-a\n+b\n"
        self.assertBlocked(self.write("child-api", "", tool="patch", args={"mode": "patch", "patch": body}), "api")
        self.assertBlocked(self.write("child-api", "", tool="patch", args={"patch": body}), "api")
        self.assertBlocked(
            self.write("child-api", "", tool="patch",
                       args={"mode": "patch", "path": "src/ui.py", "old_string": "a", "new_string": "b"}),
            "api",
        )

    def test_dot_dot_out_of_the_scope_is_blocked(self) -> None:
        self.assertBlocked(self.write("child-api", "src/api/../ui.py"), "api")

    def test_a_grandchild_follows_its_ancestors_node(self) -> None:
        start(self.home, "grandchild", "sa-g", "look something up", parent="child-api", parent_subagent="sa-api",
              now=time.time())
        self.assertIsNone(self.write("grandchild", "src/api/helper.py"))
        self.assertBlocked(self.write("grandchild", "src/ui.py"), "api")


class ReviewFindingsTest(_Run):
    """The four ways the first cut was wrong (independent review B1-B3, N1, N2), each driven through the hook."""

    def _set_scope(self, node_id: str, scope: list[str]) -> None:
        path = dag_run.record_path(self.home.omh, PARENT, RUN)
        record = dag_run.read_run(path)
        assert record is not None
        for node in record["nodes"]:
            if node["id"] == node_id:
                node["write_scope"] = scope
        dag_run.write_run(path, record)

    def test_define_pins_the_workspace_root(self) -> None:
        record = dag_run.read_run(dag_run.record_path(self.home.omh, PARENT, RUN))
        assert record is not None
        self.assertEqual(record["workspace_root"], os.path.realpath(self.workspace))

    def test_a_child_that_cd_s_is_judged_against_the_pinned_root(self) -> None:
        with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(self.workspace / "src")}):
            self.assertIsNone(self.write("child-api", str(self.workspace / "src" / "api.py")))
            self.assertIsNone(self.write("child-api", "api.py"))
            self.assertBlocked(self.write("child-api", "ui.py"), "api")
        with mock.patch.dict(os.environ, {"TERMINAL_CWD": "/tmp"}):
            self.assertBlocked(self.write("child-api", str(self.workspace / "src" / "ui.py")), "api")

    def test_a_remote_runs_handoff_under_its_handoff_root_passes(self) -> None:
        path = dag_run.record_path(self.home.omh, PARENT, RUN)
        record = dag_run.read_run(path)
        assert record is not None
        record["backend"], record["handoff_root"] = "docker", str(self.workspace / ".omh" / "dag")
        dag_run.write_run(path, record)
        self.assertIsNone(self.write("child-api", dag_run.node_handoff(record, self.home.omh, "api")))
        self.assertBlocked(self.write("child-api", dag_run.node_handoff(record, self.home.omh, "ui")), "api")

    def test_a_bracketed_literal_path_covers_itself_and_not_its_sibling(self) -> None:
        self._set_scope("ui", ["app/[slug]/page.tsx", "src/routes/[id]/", "web/[lang]/*.md"])
        self.assertIsNone(self.write("child-ui", "app/[slug]/page.tsx"))
        self.assertIsNone(self.write("child-ui", "src/routes/[id]/view.ts"))
        self.assertBlocked(self.write("child-ui", "app/s/page.tsx"), "ui")
        self.assertBlocked(self.write("child-ui", "app/x/page.tsx"), "ui")
        self.assertIsNone(self.write("child-ui", "web/[lang]/intro.md"))
        self.assertBlocked(self.write("child-ui", "web/l/intro.md"), "ui")

    def test_a_child_renamed_by_compaction_is_still_held(self) -> None:
        self.home.session(PARENT, "m")
        self.home.session("child-api", "m", parent=PARENT)
        self.home.rotate("child-api", "child-api-seg2")
        self.assertBlocked(self.write("child-api-seg2", "src/ui.py"), "api")
        self.assertIsNone(self.write("child-api-seg2", "src/api.py"))

    def test_a_descendants_own_marker_cannot_move_it_to_another_node(self) -> None:
        start(self.home, "gc-ui", "sa-gc1", "help [dag:feat/ui]", parent="child-api", parent_subagent="sa-api",
              now=time.time())
        start(self.home, "gc-none", "sa-gc2", "help [dag:nope/x]", parent="child-api", parent_subagent="sa-api",
              now=time.time())
        self.assertBlocked(self.write("gc-ui", "src/ui.py"), "api")
        self.assertBlocked(self.write("gc-none", "src/other.py"), "api")


class AskRuleDoesNotOverrideTheScopeTest(_Run):
    """A toolcall rule with `"effect": "ask"` is held until this guard has judged the call.

    An `approve` lets the call run after a person's yes, so returning the rule's
    ask first would turn this guard's refusal into a prompt the person can pass.
    """

    def setUp(self) -> None:
        super().setUp()
        toolcall_rules._reset_state()
        self.addCleanup(toolcall_rules._reset_state)
        path = toolcall_rules.toolcall_rules_path(str(self.home.omh))
        path.parent.mkdir(parents=True, exist_ok=True)
        rule = {"name": "ask-before-write", "pattern": "write_file", "message": "Allow this file write?",
                "tools": ["write_file"], "effect": "ask", "repeat": "always"}
        path.write_text(json.dumps({"schema_version": toolcall_rules.TOOLCALL_RULES_SCHEMA_VERSION,
                                    "rules": [rule]}), encoding="utf-8")

    def test_a_write_outside_the_scope_is_still_blocked(self) -> None:
        self.assertBlocked(self.write("child-api", "src/other.py"), "api")

    def test_a_write_inside_the_scope_still_asks(self) -> None:
        directive = self.write("child-api", "src/api.py")
        assert directive is not None
        self.assertEqual(directive["action"], "approve")
        self.assertEqual(directive["rule_key"], "omh-toolcall-rule:ask-before-write")


class OtherCallsPassTest(_Run):
    def test_the_parent_writes_anywhere(self) -> None:
        self.assertIsNone(self.write(PARENT, "src/ui.py"))

    def test_the_nodes_own_handoff_report_passes_even_inside_the_workspace(self) -> None:
        handoff = dag_run.handoff_path(self.home.omh, PARENT, RUN, "api")
        path = dag_run.record_path(self.home.omh, PARENT, RUN)
        record = dag_run.read_run(path)
        assert record is not None
        record["workspace_root"] = str(self.home.omh.parent.resolve())
        dag_run.write_run(path, record)
        with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(self.home.omh.parent)}):
            self.assertIsNone(self.write("child-api", str(handoff)))
            self.assertBlocked(self.write("child-api", str(handoff.with_name("ui.md"))), "api")

    def test_a_helper_writes_the_report_of_its_own_attempt_and_no_other(self) -> None:
        """Mutation: let the node's newest attempt name the file: a helper given up writes the next one's report."""
        dag_tests.ask_stop(self.home, "sa-api", dag_tests.STOPPING)
        retried = dag_tests.call(action="settle", run=RUN, node="api", outcome="failed", provider_error=True)
        self.assertEqual(retried["settled"]["outcome"], "retry", retried)
        start(self.home, "child-new", "sa-new", f"Node api [dag:{RUN}/api]", now=time.time())
        path = dag_run.record_path(self.home.omh, PARENT, RUN)
        record = dag_run.read_run(path)
        assert record is not None
        record["workspace_root"] = str(self.home.omh.parent.resolve())
        remote = self.home.omh.parent.resolve() / "remote"
        for fields in ({}, {"backend": "docker", "handoff_root": str(remote)}):
            record.update(fields)
            dag_run.write_run(path, record)
            new = Path(dag_run.node_handoff(record, self.home.omh, "api"))
            with self.subTest(**fields), mock.patch.dict(os.environ, {"TERMINAL_CWD": str(self.home.omh.parent)}):
                self.assertEqual((new.name, remote in new.parents), ("api.2.md", bool(fields)))
                old = new.with_name("api.md")
                self.assertIsNone(self.write("child-api", str(old)))
                self.assertBlocked(self.write("child-api", str(new)), "api")
                self.assertIsNone(self.write("child-new", str(new)))
                self.assertBlocked(self.write("child-new", str(old)), "api")

    def test_a_target_outside_the_workspace_passes(self) -> None:
        scratch = self.home.omh.parent / "scratch" / "probe.txt"
        self.assertIsNone(self.write("child-api", str(scratch)))

    def test_an_ordinary_child_is_not_held_to_anything(self) -> None:
        start(self.home, "plain-child", "sa-plain", "summarize the docs", now=time.time())
        self.assertIsNone(self.write("plain-child", "src/ui.py"))

    def test_a_settled_node_or_a_cancelled_run_holds_nothing(self) -> None:
        dag_tests.child_ended(self.home, "api")
        dag_tests.handoff(self.home, RUN, "api")
        settled = dag_tests.call(action="settle", run=RUN, node="api", outcome="accepted")
        self.assertEqual(settled["status"], "ok", settled)
        self.assertIsNone(self.write("child-api", "src/ui.py"))
        path = dag_run.record_path(self.home.omh, PARENT, RUN)
        record = dag_run.read_run(path)
        assert record is not None
        record["cancelled_at"] = time.time()
        dag_run.write_run(path, record)
        self.assertIsNone(self.write("child-ui", "src/api.py"))

    def test_a_node_with_no_write_scope_holds_nothing(self) -> None:
        dag_tests.handoff(self.home, RUN, "api")
        dag_tests.call(action="settle", run=RUN, node="api", outcome="accepted")
        dag_tests.handoff(self.home, RUN, "ui")
        dag_tests.call(action="settle", run=RUN, node="ui", outcome="accepted")
        dag_tests.handoff(self.home, RUN, "docs")
        dag_tests.call(action="settle", run=RUN, node="docs", outcome="accepted")
        dag_tests.child_started(self.home, RUN, "verify")
        self.assertIsNone(self.write("child-verify", "src/ui.py"))

    def test_a_broken_ledger_passes_and_warns_once(self) -> None:
        dag_scope_guard._warned = False
        self.addCleanup(setattr, dag_scope_guard, "_warned", False)
        with mock.patch.object(dag_scope_guard, "read_ledger", side_effect=OSError("denied")), \
                self.assertLogs("omh.dag_scope_guard", level="WARNING") as logs:
            self.assertIsNone(self.write("child-api", "src/ui.py"))
            self.assertIsNone(self.write("child-api", "src/other.py"))
        self.assertEqual(len(logs.records), 1)

    def test_reads_and_shell_commands_are_not_judged(self) -> None:
        self.assertIsNone(self.write("child-api", "", tool="read_file", args={"path": "src/ui.py"}))
        self.assertIsNone(self.write("child-api", "", tool="terminal", args={"command": "echo x > src/ui.py"}))


class ReadOnlyNodeTest(_Run):
    """A `read_only` node's child changes nothing in the workspace but its own handoff report."""

    nodes = [
        *NODES,
        {**dag_tests.node("explore", category="unspecified-high", label="Explore the parser", role="review"),
         "read_only": True},
        {**dag_tests.node("notes", category="writing", label="Take notes"), "read_only": False},
    ]
    started = ("api", "ui", "explore", "notes")

    def _pin_root(self, root: str) -> dict:
        path = dag_run.record_path(self.home.omh, PARENT, RUN)
        record = dag_run.read_run(path)
        assert record is not None
        record["workspace_root"] = root
        dag_run.write_run(path, record)
        return record

    def test_a_write_inside_the_workspace_is_blocked_naming_read_only(self) -> None:
        """Mutation: drop the read_only branch in `dag_scope_directive`; the empty scope lets this write through."""
        for path in ("src/parser.py", str(self.workspace / "README.md"), "src/api.py"):
            with self.subTest(path=path):
                directive = self.write("child-explore", path)
                self.assertBlocked(directive, "explore")
                assert directive is not None
                self.assertIn("is read-only", directive["message"])
                self.assertIn("write findings into your handoff report instead", directive["message"])

    def test_its_own_handoff_passes_and_a_siblings_is_blocked(self) -> None:
        handoff = dag_run.handoff_path(self.home.omh, PARENT, RUN, "explore")
        self._pin_root(str(self.home.omh.parent.resolve()))
        with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(self.home.omh.parent)}):
            self.assertIsNone(self.write("child-explore", str(handoff)))
            self.assertBlocked(self.write("child-explore", str(handoff.with_name("api.md"))), "explore")

    def test_a_remote_runs_handoff_under_its_handoff_root_passes(self) -> None:
        record = self._pin_root(str(self.workspace))
        record["backend"], record["handoff_root"] = "docker", str(self.workspace / ".omh" / "dag")
        dag_run.write_run(dag_run.record_path(self.home.omh, PARENT, RUN), record)
        self.assertIsNone(self.write("child-explore", dag_run.node_handoff(record, self.home.omh, "explore")))
        self.assertBlocked(self.write("child-explore", dag_run.node_handoff(record, self.home.omh, "api")), "explore")

    def test_a_v4a_patch_with_any_header_inside_is_blocked(self) -> None:
        scratch = self.home.omh.parent / "scratch" / "notes.md"
        body = f"*** Begin Patch\n*** Update File: {scratch}\n@@\n-a\n+b\n*** Update File: docs/x.md\n@@\n-a\n+b\n"
        self.assertBlocked(self.write("child-explore", "", tool="patch", args={"mode": "patch", "patch": body}),
                           "explore")

    def test_a_target_outside_the_workspace_passes(self) -> None:
        self.assertIsNone(self.write("child-explore", str(self.home.omh.parent / "scratch" / "probe.txt")))

    def test_a_node_sent_read_only_false_with_no_scope_holds_nothing(self) -> None:
        self.assertIsNone(self.write("child-notes", "src/ui.py"))
        self.assertIsNone(self.write("child-notes", "docs/anything.md"))

    def test_a_settled_read_only_node_holds_nothing(self) -> None:
        dag_tests.child_ended(self.home, "explore")
        dag_tests.handoff(self.home, RUN, "explore")
        settled = dag_tests.call(action="settle", run=RUN, node="explore", outcome="accepted")
        self.assertEqual(settled["status"], "ok", settled)
        self.assertIsNone(self.write("child-explore", "src/parser.py"))

    def test_reads_and_shell_commands_are_not_judged(self) -> None:
        self.assertIsNone(self.write("child-explore", "", tool="read_file", args={"path": "src/ui.py"}))
        self.assertIsNone(self.write("child-explore", "", tool="terminal", args={"command": "echo x > src/ui.py"}))


class LinkedWorktreeScopeTest(_Run):
    """A write inside a verified linked git worktree of the workspace is judged against that worktree root (#4120)."""

    nodes = [
        *NODES,
        {**dag_tests.node("explore", category="unspecified-high", label="Explore the parser", role="review"),
         "read_only": True},
    ]
    started = ("api", "ui", "docs", "explore")

    def setUp(self) -> None:
        super().setUp()
        self.git = ["git", "-C", str(self.workspace), "-c", "user.name=x", "-c", "user.email=x@example.com"]
        subprocess.run([*self.git, "init", "-q"], check=True)
        subprocess.run([*self.git, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        self.wt_api = self.workspace / ".worktrees" / "api"
        self.wt_sibling = self.workspace.parent / "api-worktree"
        subprocess.run([*self.git, "worktree", "add", "-q", "--detach", str(self.wt_api)], check=True)
        subprocess.run([*self.git, "worktree", "add", "-q", "--detach", str(self.wt_sibling)], check=True)

    def _set_scope(self, node_id: str, scope: list[str]) -> None:
        path = dag_run.record_path(self.home.omh, PARENT, RUN)
        record = dag_run.read_run(path)
        assert record is not None
        for node in record["nodes"]:
            if node["id"] == node_id:
                node["write_scope"] = scope
        dag_run.write_run(path, record)

    def _pin_root(self, root: str) -> dict:
        path = dag_run.record_path(self.home.omh, PARENT, RUN)
        record = dag_run.read_run(path)
        assert record is not None
        record["workspace_root"] = root
        dag_run.write_run(path, record)
        return record

    def test_in_repo_and_sibling_worktrees_enforce_scope_relative_to_worktree(self) -> None:
        self.assertIsNone(self.write("child-api", str(self.wt_api / "src" / "api.py")))
        self.assertIsNone(self.write("child-api", str(self.wt_api / "src" / "api" / "new_sub" / "handler.py")))
        self.assertBlocked(self.write("child-api", str(self.wt_api / "src" / "ui.py")), "api")
        self.assertBlocked(self.write("child-api", str(self.wt_api / "src" / "other.py")), "api")
        self.assertBlocked(self.write("child-api", str(self.wt_api / ".git")), "api")
        self.assertIsNone(self.write("child-api", str(self.wt_sibling / "src" / "api.py")))

    def test_glob_scope_matches_worktree_relative_path(self) -> None:
        self.assertIsNone(self.write("child-docs", str(self.wt_api / "docs" / "guide.md")))
        self.assertBlocked(self.write("child-docs", str(self.wt_api / "docs" / "guide.py")), "docs")

    def test_cwd_inside_worktree_and_dot_dot_traversal(self) -> None:
        with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(self.wt_api)}):
            self.assertIsNone(self.write("child-api", "src/api.py"))
            self.assertBlocked(self.write("child-api", "src/ui.py"), "api")
            self.assertBlocked(self.write("child-api", "src/api/../../src/ui.py"), "api")

    def test_symlinks_inside_worktree_cannot_escape_scope(self) -> None:
        target_dir = self.wt_api / "src" / "api"
        target_dir.mkdir(parents=True, exist_ok=True)
        wt_link = target_dir / "link_wt"
        main_link = target_dir / "link_main"
        try:
            wt_link.symlink_to("../ui.py")
            main_link.symlink_to("../../../../src/ui.py")
        except OSError:
            self.skipTest("cannot create symlinks here")
        self.assertBlocked(self.write("child-api", str(wt_link)), "api")
        self.assertBlocked(self.write("child-api", str(main_link)), "api")

    def test_spoofed_directories_and_nested_clones_stay_blocked(self) -> None:
        plain = self.workspace / ".worktrees" / "fake"
        plain.mkdir(parents=True)
        self.assertBlocked(self.write("child-api", str(plain / "src" / "api.py")), "api")

        spoof_elsewhere = self.workspace / ".worktrees" / "spoof-elsewhere"
        spoof_elsewhere.mkdir(parents=True)
        (spoof_elsewhere / ".git").write_text(f"gitdir: {self.workspace.parent / 'elsewhere'}\n", encoding="utf-8")
        self.assertBlocked(self.write("child-api", str(spoof_elsewhere / "src" / "api.py")), "api")

        spoof_borrowed = self.workspace / ".worktrees" / "spoof-borrowed"
        spoof_borrowed.mkdir(parents=True)
        (spoof_borrowed / ".git").write_text(
            f"gitdir: {self.workspace / '.git' / 'worktrees' / 'api'}\n", encoding="utf-8"
        )
        self.assertBlocked(self.write("child-api", str(spoof_borrowed / "src" / "api.py")), "api")

        nested_repo = self.workspace / "vendor" / "other"
        nested_repo.mkdir(parents=True)
        subprocess.run(
            ["git", "-C", str(nested_repo), "-c", "user.name=x", "-c", "user.email=x@example.com", "init", "-q"],
            check=True,
        )
        self.assertBlocked(self.write("child-api", str(nested_repo / "src" / "api.py")), "api")

    def test_mixed_case_custom_location_and_relative_gitdir_pointer(self) -> None:
        wt_mixed = self.workspace / ".worktrees" / "API-Tree"
        wt_custom = self.workspace / "worktrees" / "nested" / "api"
        subprocess.run([*self.git, "worktree", "add", "-q", "--detach", str(wt_mixed)], check=True)
        subprocess.run([*self.git, "worktree", "add", "-q", "--detach", str(wt_custom)], check=True)
        self.assertIsNone(self.write("child-api", str(wt_mixed / "src" / "api.py")))
        self.assertBlocked(self.write("child-api", str(wt_mixed / "src" / "ui.py")), "api")
        self.assertIsNone(self.write("child-api", str(wt_custom / "src" / "api.py")))
        self.assertBlocked(self.write("child-api", str(wt_custom / "src" / "ui.py")), "api")

        dot_git = self.wt_api / ".git"
        rel_gitdir = os.path.relpath(self.workspace / ".git" / "worktrees" / "api", self.wt_api).replace(os.sep, "/")
        os.chmod(dot_git, stat.S_IWRITE | stat.S_IREAD)
        dot_git.unlink()
        dot_git.write_text(f"gitdir: {rel_gitdir}\n", encoding="utf-8")
        self.assertIsNone(self.write("child-api", str(self.wt_api / "src" / "api.py")))
        self.assertBlocked(self.write("child-api", str(self.wt_api / "src" / "ui.py")), "api")

    def test_explicit_worktree_scope_still_works(self) -> None:
        self._set_scope("api", [".worktrees/api/src/"])
        self.assertIsNone(self.write("child-api", str(self.wt_api / "src" / "api.py")))
        self.assertIsNone(self.write("child-api", str(self.wt_api / "src" / "ui.py")))
        self.assertBlocked(self.write("child-api", str(self.workspace / "src" / "api.py")), "api")

    def test_read_only_node_is_still_blocked_inside_worktree(self) -> None:
        directive = self.write("child-explore", str(self.wt_api / "src" / "api.py"))
        self.assertBlocked(directive, "explore")
        assert directive is not None
        self.assertIn("is read-only", directive["message"])

    def test_run_rooted_in_linked_worktree_accepts_nested_linked_worktree(self) -> None:
        wt_nested = self.wt_api / ".worktrees" / "sub"
        subprocess.run([*self.git, "worktree", "add", "-q", "--detach", str(wt_nested)], check=True)
        self._pin_root(os.path.realpath(self.wt_api))
        with mock.patch.dict(os.environ, {"TERMINAL_CWD": str(self.wt_api)}):
            self.assertIsNone(self.write("child-api", str(wt_nested / "src" / "api.py")))
            self.assertBlocked(self.write("child-api", str(wt_nested / "src" / "ui.py")), "api")


if __name__ == "__main__":
    unittest.main()
