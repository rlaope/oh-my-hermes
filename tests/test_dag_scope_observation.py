"""Workspace windows on the native DAG lane, offline with real delegation hooks."""
import hashlib
import os
from pathlib import Path
import struct
import time
import unittest
from unittest.mock import Mock, patch
import zlib

from test_dag_tool import PARENT, call, child_started, dag_run, handoff, homes, node
from omh.plugin_bundle.omh.delegation_ledger import observe_subagent_stop


def checkout(root, content=b"original\n", *, gitlink=None, head_gitlink="1" * 40):
    """Tiny loose-object fixture. No Git write commands or user configuration."""
    git = root / ".git"
    (git / "refs").mkdir(parents=True, exist_ok=True)

    def obj(kind, data):
        raw = f"{kind} {len(data)}\0".encode() + data
        digest = hashlib.sha1(raw).hexdigest()
        path = git / "objects" / digest[:2] / digest[2:]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(zlib.compress(raw))
        return digest

    if gitlink is None:
        name, mode = b"outside.txt", 0o100644
        (root / name.decode()).write_bytes(content)
        blob = target = bytes.fromhex(obj("blob", content))
    else:
        name, mode = b"vendor", 0o160000
        (root / "vendor").mkdir(exist_ok=True)
        (git / "config").write_text("[diff]\n    ignoreSubmodules = all\n")
        blob, target = bytes.fromhex(head_gitlink), bytes.fromhex(gitlink)
    tree = obj("tree", f"{mode:o} ".encode() + name + b"\0" + blob)
    who = "Test <test@example.org> 1000000000 +0000"
    head = obj("commit", f"tree {tree}\nauthor {who}\ncommitter {who}\n\nfixture\n".encode())
    (git / "HEAD").write_text(head + "\n")
    entry = struct.pack(">10I20sH", *([0]*6), mode, 0, 0, len(content), target, len(name)) + name + b"\0"
    index = struct.pack(">4sII", b"DIRC", 2, 1) + entry + bytes(-len(entry) % 8)
    (git / "index").write_bytes(index + hashlib.sha1(index).digest())


def returned(home, name, tool="terminal"):
    child_started(home, "window", name)
    handoff(home, "window", name)
    observe_subagent_stop(
        {"parent_session_id": PARENT, "parent_turn_id": "turn-3", "child_session_id": "child-" + name,
         "child_role": "leaf", "child_status": "completed", "duration_ms": 1,
         "tool_call_history": [{"tool": tool}] if tool else [], **home.hooks()}, now=time.time())


class WorkspaceTests(unittest.TestCase):
    def test_shell_changes(self):
        for role in ("edit", "review", "verify"):
            with self.subTest(role=role), homes() as home:
                root = home.omh.parent / "repo"
                root.mkdir()
                checkout(root)
                nodes = [node("edit", scope=("allowed.txt",))] if role != "review" else []
                if role != "edit":
                    nodes.append(dict(node(role, role=role, depends_on=("edit",) if nodes else ()), read_only=True))
                with patch.dict(os.environ, TERMINAL_CWD=str(root)):
                    self.assertEqual(call(action="define", run="window", nodes=nodes)["status"], "ok")
                    call(action="ready", run="window")
                    if role == "verify":
                        (root / "allowed.txt").write_text("ok")
                        returned(home, "edit")
                        self.assertEqual(call(action="settle", run="window", node="edit", outcome="accepted")["status"], "ok")
                    (root / "outside.txt").write_text("SECRET CHANGE")
                    returned(home, role)
                    result = call(action="settle", run="window", node=role, outcome="accepted")
                    self.assertEqual(result["status"], "refused", result.get("verdict"))
                    self.assertIn("outside.txt", result["say"])
                    failed = call(action="settle", run="window", node=role, outcome="failed")
                    self.assertIn("outside.txt", failed["say"])
                    status = call(action="status", run="window")
                    self.assertEqual(status["nodes"][-1]["workspace"]["paths"], ["outside.txt"])
                    self.assertNotIn("SECRET CHANGE", dag_run.record_path(home.omh, PARENT, "window").read_text())

    def test_the_copy_of_a_worktree_card_hides_no_change(self):
        """Hermes keeps it in `.worktrees/<card>`; a project that has one is watched like any other."""
        for changed, seen in (("outside.txt", ["outside.txt"]), (".worktrees/note.txt", [".worktrees/note.txt"]), (".worktrees/t_1/outside.txt", [])):
            for copy in (False, True):
                with self.subTest(changed=changed, copy=copy), homes() as home:
                    root = home.omh.parent / "repo"
                    (root / ".worktrees" / "t_1").mkdir(parents=True)
                    checkout(root)
                    if copy:
                        checkout(root / ".worktrees" / "t_1")
                    elif not seen:
                        continue
                    with patch.dict(os.environ, TERMINAL_CWD=str(root)):
                        call(action="define", run="window", nodes=[node("edit", scope=("allowed.txt",))])
                        call(action="ready", run="window")
                        (root / changed).write_text("CHANGE")
                        returned(home, "edit")
                        result = call(action="settle", run="window", node="edit", outcome="accepted")
                        self.assertEqual(result["status"], "refused" if changed == "outside.txt" else "ok", result)
                        call(action="settle", run="window", node="edit", outcome="failed")
                        workspace = call(action="status", run="window")["nodes"][0]["workspace"]
                        self.assertEqual((workspace["state"], workspace["paths"]), ("changed" if seen else "clean", seen))

    def test_overlap_batch_and_later_verification(self):
        with homes() as home, patch.dict(os.environ, TERMINAL_CWD=str(home.omh.parent / "repo")):
            root = Path(os.environ["TERMINAL_CWD"])
            root.mkdir()
            nodes = [node("a", scope=("a/",)), node("b", scope=("b/*",)),
                     dict(node("check", role="verify", depends_on=("a", "b")), read_only=True)]
            call(action="define", run="window", nodes=nodes)
            for name in ("a", "b", "c"):
                (root / name).mkdir()
                (root / name / "y").write_text("data")
            for name in ("a", "b"):
                returned(home, name)
            result = call(action="settle", run="window",
                          settles=[dict(node=n, outcome="accepted") for n in ("a", "b")])
            self.assertEqual(result["status"], "ok", result)
            for row in result["nodes"][:2]:
                self.assertEqual(row["workspace"]["paths"], ["c/y"])
                self.assertTrue(row["workspace"]["overlap"])
            self.assertIn("c/y", result["calls"][0]["tasks"][0]["context"])
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "window"))
            self.assertIn("workspace_changes_unverified", dag_run.goal_verdict(record, dag_run.derive(record, [], 0))[1])
            returned(home, "check")
            done = call(action="settle", run="window", node="check", outcome="accepted")
            self.assertEqual(done["verdict"], "verified", done)
            self.assertEqual(done["verdict_reasons"], [])

    def test_repair_and_parent_verify(self):
        with homes() as home, patch.dict(os.environ, TERMINAL_CWD=str(home.omh.parent / "repo")):
            root = Path(os.environ["TERMINAL_CWD"])
            root.mkdir()
            checkout(root)
            nodes = [node("edit", scope=("file",)),
                     dict(node("check", role="verify", depends_on=("edit",)), read_only=True)]
            call(action="define", run="window", nodes=nodes, fast=True)
            call(action="settle", run="window", node="edit", outcome="failed")
            call(action="repair", run="window", node="edit", nodes=[node("fix", scope=("file",))])
            (root / "noise").write_text("new")
            returned(home, "fix", "execute_code")
            result = call(action="settle", run="window", node="fix", outcome="accepted")
            self.assertEqual(result["for_parent"], ["check"])
            self.assertIn("noise", result["say"])
            handoff(home, "window", "check")
            (root / "outside.txt").write_text("changed")
            done = call(action="settle", run="window", node="check", outcome="accepted")
            self.assertEqual(done["verdict"], "unverified")
            self.assertIn("workspace_changes_unverified", done["verdict_reasons"])
            self.assertIn("outside.txt", done["say"])
            from omh.plugin_bundle.omh.desktop_runs import run_detail
            from omh.tui.dag_evidence import read_step_evidence, evidence
            detail = run_detail(home.omh, home.hermes, dag_run.ledger_key(PARENT), "window")
            self.assertIn("outside.txt", detail["nodes"][1]["attempts"][0]["workspace"])
            step = read_step_evidence(home.omh.resolve(), PARENT, "d:window:check")
            self.assertIn("outside.txt", evidence({}, "", step)[1])

    def test_staged_gitlink_revision_uses_only_parent_index(self):
        from omh.plugin_bundle.omh import dag_workspace, kanban_dag_evidence
        with homes() as home:
            root = (home.omh.parent / "repo").resolve()
            root.mkdir()
            checkout(root, gitlink="1" * 40)
            (root / "vendor/private").write_text("nested")
            record = {"workspace_root": str(root), "session_id": PARENT}

            def read():
                return dag_workspace.reader(record, home.omh, kanban_dag_evidence)("")

            with patch.object(dag_workspace, "_digest", side_effect=AssertionError("nested read")):
                self.assertEqual(read()["files"], {})
                checkout(root, gitlink="2" * 40)
                staged = read()["files"]
                self.assertIn("vendor", staged)
                self.assertTrue(staged["vendor"].startswith("t"))
                (root / "vendor/private").write_text("changed")
                self.assertEqual(read()["files"], staged)
                checkout(root, gitlink="3" * 40)
                self.assertNotEqual(read()["files"], staged)

    def test_committed_gitlink_change_survives_ignore_submodules(self):
        from omh.plugin_bundle.omh import dag_workspace, kanban_dag_evidence
        with homes() as home:
            root = (home.omh.parent / "repo").resolve()
            root.mkdir()
            checkout(root, gitlink="1" * 40)
            record = {"workspace_root": str(root), "session_id": PARENT}
            read = dag_workspace.reader(record, home.omh, kanban_dag_evidence)
            before = read("")
            checkout(root, gitlink="2" * 40, head_gitlink="2" * 40)
            after = read(before["head"])
            self.assertEqual(after["files"], {})
            self.assertEqual(after["committed"], ["vendor"])

    def test_staged_gitlink_changes_verification_tree_despite_ignore_submodules(self):
        from omh.plugin_bundle.omh.kanban_dag_evidence import workspace_tree_digest
        with homes() as home:
            root = (home.omh.parent / "repo").resolve()
            root.mkdir()
            digests = []
            for revision in ("1", "2", "3", "1"):
                checkout(root, gitlink=revision * 40)
                digests.append(workspace_tree_digest(root))
            self.assertTrue(all(digests))
            self.assertEqual(len(set(digests)), 3)
            self.assertEqual(digests[0], digests[-1])

    def test_uncertain_cached_diff_is_unobserved(self):
        from omh.plugin_bundle.omh import dag_workspace, kanban_dag_evidence as bounds
        with homes() as home:
            root = (home.omh.parent / "repo").resolve()
            root.mkdir()
            checkout(root, gitlink="2" * 40)
            record = {"workspace_root": str(root), "session_id": PARENT}
            runner = bounds._evidence_tool.run_verification_command

            def run(argv, **kwargs):
                if "--cached" in argv:
                    return {"outcome": "exited", "exit_code": code, "output": output}
                return runner(argv, **kwargs)

            with patch.object(bounds._evidence_tool, "run_verification_command", side_effect=run):
                for code, output, reason in ((1, "", "git_failed"), (0, "partial\0", "git_output"),
                                             (0, "bad header\0vendor\0", "git_output")):
                    self.assertEqual(dag_workspace.reader(record, home.omh, bounds)(""), {"reason": reason})

    def test_second_repair_overlaps_only_running_child(self):
        for running in (False, True):
            with self.subTest(running=running), homes() as home:
                root = home.omh.parent / "repo"
                root.mkdir()
                checkout(root)
                with patch.dict(os.environ, TERMINAL_CWD=str(root)):
                    nodes = [node("build", scope=("file",)), node("check", role="verify", depends_on=("build",))]
                    call(action="define", run="window", nodes=nodes, fast=True)
                    returned(home, "build")
                    call(action="settle", run="window", node="build", outcome="accepted")
                    call(action="settle", run="window", node="check", outcome="failed")
                    group = [node("fix", scope=("file",)), dict(node("check2", role="verify"), read_only=True)]
                    if running:
                        group.append(node("peer", scope=("other",)))
                    first = call(action="repair", run="window", node="check", nodes=group)
                    self.assertEqual(first.get("for_parent"), ["check2"], first.get("reason"))
                    if running:
                        child_started(home, "window", "peer")
                    call(action="settle", run="window", node="fix", outcome="failed")
                    second = call(action="repair", run="window", node="fix", nodes=[node("fix2", scope=("file",))])
                    self.assertEqual({n["id"]: n["state"] for n in second["nodes"]}["check2"], "superseded")
                    (root / "outside.txt").write_text("changed")
                    returned(home, "fix2")
                    result = call(action="settle", run="window", node="fix2", outcome="accepted")
                    self.assertEqual(result["status"], "ok" if running else "refused")
                    self.assertIn("outside.txt", result["say"])
                    record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "window"))
                    attempt = record["nodes"][-1]["attempts"][-1]
                    self.assertEqual(attempt.get("overlap", []), ["peer"] if running else [])

    def test_git_dirty_index_commit_and_untracked(self):
        from omh.plugin_bundle.omh import dag_workspace, kanban_dag_evidence
        with homes() as home:
            root = (home.omh.parent / "repo").resolve()
            root.mkdir()
            record = {"workspace_root": str(root), "session_id": PARENT}

            def read(old=""):
                return dag_workspace.reader(record, home.omh, kanban_dag_evidence)(old)

            checkout(root)
            before = read()
            self.assertEqual(before["files"], {})
            (root / "outside.txt").write_text("dirty")
            dirty = read()["files"]
            self.assertTrue(dirty["outside.txt"].startswith("t"))
            (root / "outside.txt").write_text("dirt2")
            self.assertNotEqual(dirty, read()["files"])
            (root / "new file").write_text("new")
            self.assertTrue(read()["files"]["new file"].startswith("u"))
            checkout(root, b"staged")
            head = (root / ".git/HEAD").read_text()
            (root / ".git/HEAD").write_text(before["head"] + "\n")
            self.assertTrue(read()["files"]["outside.txt"].startswith("t"))
            (root / ".git/HEAD").write_text(head)
            self.assertEqual(read(before["head"])["committed"], ["outside.txt"])

    def test_unavailable(self):
        from omh.plugin_bundle.omh import dag_workspace, kanban_dag_evidence
        from omh.plugin_bundle.omh.tools import evidence_tool
        with homes() as home:
            root = (home.omh.parent / "repo").resolve()
            root.mkdir()
            record = {"workspace_root": str(root), "session_id": PARENT}
            for backend in ("docker", "ssh"):
                self.assertEqual(dag_workspace.reader(dict(record, backend=backend), home.omh, kanban_dag_evidence)("")["reason"], "remote_backend")
            (root / "file").write_text("one")
            with patch.object(kanban_dag_evidence, "_MAX_WALK_FILES", 0):
                self.assertEqual(dag_workspace.reader(record, home.omh, kanban_dag_evidence)("")["reason"], "walk_limit")
            checkout(root)
            for outcome, reason in (("timeout", "timeout"), ("exited", "git_failed")):
                with patch.object(evidence_tool, "run_verification_command", return_value={"outcome": outcome, "exit_code": 2}):
                    self.assertEqual(dag_workspace.reader(record, home.omh, kanban_dag_evidence)("")["reason"], reason)

    def test_injected_snapshots_and_tool_history(self):
        for tools, state in (({}, "changed"), ({"patch": 1}, "not_needed"), ({"process": 1}, "not_needed"), ({"terminal": 1}, "changed")):
            with self.subTest(tools=tools), homes() as home:
                record = dag_run.new_record(PARENT, "window", "", "", [node("edit", scope=("a/",))], 1)
                record["workspace_root"] = str(home.omh.parent)
                item = record["nodes"][0]
                read = Mock(side_effect=[{"head": "abc", "files": {}}, {"head": "abc", "files": {"b/x": "t1"}}])
                attempt = dag_run.hand_out(item, "ready", 2, record=record, read_workspace=read)
                dag_run.hand_out(item, "handed_out", 3, record=record, read_workspace=read)
                derived = {"edit": {"state": "returned", "child": {"stop": {"tools": tools}}}}
                def settle():
                    dag_run.settle(record, derived, "edit", "accepted", "", False, now=4,
                                   read_handoff=lambda: (True, ""), read_workspace=read)

                if "terminal" in tools:
                    with self.assertRaises(dag_run.DagRefusal) as refusal:
                        settle()
                    self.assertIn("b/x", refusal.exception.say)
                else:
                    settle()
                    self.assertEqual(attempt["workspace"]["state"], state)
                self.assertEqual(read.call_count, 1 if state == "not_needed" else 2)

    def test_sibling_already_settled_and_read_only_overlap(self):
        with homes() as home, patch.dict(os.environ, TERMINAL_CWD=str(home.omh.parent / "repo")):
            root = Path(os.environ["TERMINAL_CWD"])
            root.mkdir()
            checkout(root)
            a = node("a", scope=("outside.txt",))
            b = dict(node("b", role="review"), read_only=True)
            call(action="define", run="window", nodes=[a, b])
            (root / "outside.txt").write_text("new")
            for name in ("a", "b"):
                returned(home, name)
                result = call(action="settle", run="window", node=name, outcome="accepted")
                self.assertEqual(result["status"], "ok", result)
            self.assertEqual(result["nodes"][0]["workspace"]["count"], 0)
            self.assertEqual(result["nodes"][1]["workspace"]["paths"], ["outside.txt"])
            self.assertIn("workspace_changes_unverified", result["verdict_reasons"])

    def test_sole_non_git_write_in_a_future_scope_refuses_and_runtime_is_ignored(self):
        with homes() as home, patch.dict(os.environ, TERMINAL_CWD=str(home.omh / "runtime" / "dag")):
            root = Path(os.environ["TERMINAL_CWD"])
            root.mkdir(parents=True, exist_ok=True)
            nodes = [node("a", scope=("a",)), node("b", scope=("b",), depends_on=("a",))]
            call(action="define", run="window", nodes=nodes)
            (root / "b").write_text("new")
            returned(home, "a", "execute_code")
            refused = call(action="settle", run="window", node="a", outcome="accepted")
            self.assertEqual(refused["reason"], "workspace_scope_changed")
            result = call(action="settle", run="window", node="a", outcome="blocked")
            self.assertEqual(result["nodes"][0]["workspace"]["paths"], ["b"])

    def test_git_failure_at_settle_and_legacy_view(self):
        from omh.plugin_bundle.omh.tools import evidence_tool
        with homes() as home, patch.dict(os.environ, TERMINAL_CWD=str(home.omh.parent / "repo")):
            root = Path(os.environ["TERMINAL_CWD"])
            root.mkdir()
            checkout(root)
            call(action="define", run="window", nodes=[node("a", scope=("a",))])
            returned(home, "a")
            with patch.object(evidence_tool, "run_verification_command", return_value={"outcome": "timeout"}):
                result = call(action="settle", run="window", node="a", outcome="accepted")
            self.assertEqual(result["status"], "ok")
            self.assertIn("unobserved (timeout)", result["say"])
            status = call(action="status", run="window")
            self.assertEqual(status["nodes"][0]["workspace"], {"state": "unobserved", "reason": "timeout"})
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "window"))
            record["nodes"][0]["attempts"][0].pop("workspace")
            row = dag_run.node_rows(record, dag_run.derive(record, [], 0))[0]
            self.assertEqual(row["workspace"]["state"], "unobserved")

    def test_committed_change_refuses_and_does_not_restore_files(self):
        with homes() as home, patch.dict(os.environ, TERMINAL_CWD=str(home.omh.parent / "repo")):
            root = Path(os.environ["TERMINAL_CWD"])
            root.mkdir()
            checkout(root)
            call(action="define", run="window", nodes=[node("a", scope=("a",))])
            checkout(root, b"committed")
            returned(home, "a")
            refused = call(action="settle", run="window", node="a", outcome="accepted")
            self.assertIn("outside.txt", refused["say"])
            self.assertEqual(refused["status"], "refused")
            self.assertEqual((root / "outside.txt").read_bytes(), b"committed")

    def test_paths_capped_and_missing_history_does_not_refuse(self):
        with homes() as home, patch.dict(os.environ, TERMINAL_CWD=str(home.omh.parent / "repo")):
            root = Path(os.environ["TERMINAL_CWD"])
            root.mkdir()
            call(action="define", run="window", nodes=[dict(node("survey", role="review"), read_only=True)])
            for index in range(10):
                (root / str(index)).write_text("private")
            returned(home, "survey", "")
            done = call(action="settle", run="window", node="survey", outcome="accepted")
            observation = done["nodes"][0]["workspace"]
            self.assertEqual((observation["count"], len(observation["paths"])), (10, 8))
            self.assertNotIn("private", str(done))
            self.assertIn("workspace_changes_unverified", done["verdict_reasons"])

    def test_scoped_link_is_covered_but_its_target_is_not(self):
        for edit in (False, True):
            with self.subTest(edit=edit), homes() as home:
                root = home.omh.parent / "repo"
                root.mkdir()
                checkout(root)
                with patch.dict(os.environ, TERMINAL_CWD=str(root)):
                    call(action="define", run="window", nodes=[node("a", scope=("link",))])
                    try:
                        (root / "link").symlink_to("outside.txt")
                    except OSError:
                        self.skipTest("cannot create symlinks here")
                    if edit:
                        (root / "link").write_text("changed")
                    returned(home, "a")
                    result = call(action="settle", run="window", node="a", outcome="accepted")
                    if edit:
                        self.assertEqual(result.get("reason"), "workspace_scope_changed")
                        self.assertIn("outside.txt", result["say"])
                    else:
                        self.assertEqual(result["nodes"][0]["workspace"]["state"], "clean")

    def test_shared_baseline_cannot_block_failed_settle(self):
        from omh.plugin_bundle.omh import dag_workspace
        before = {"head": "", "files": {f"{i:035}": "u" * 23 for i in range(3790)}}
        paths = [("a" * 180 + "/") * 9 + str(i) for i in range(8)]
        after = {"head": "", "files": {**before["files"], **dict.fromkeys(paths, "u1")}}
        with homes() as home, patch.object(dag_workspace, "reader", return_value=lambda old: before):
            with patch.dict(os.environ, TERMINAL_CWD=str(home.omh.parent)):
                call(action="define", run="window", nodes=[node("a"), node("b")])
                path = dag_run.record_path(home.omh, PARENT, "window")
                self.assertGreater(path.stat().st_size, 248000)
                self.assertEqual(len(dag_run.read_run(path)["workspace_bases"]), 1)
                returned(home, "a")
                with patch.object(dag_workspace, "reader", return_value=lambda old: after):
                    result = call(action="settle", run="window", node="a", outcome="failed")
                self.assertEqual(result["status"], "ok", result.get("reason"))
                self.assertLessEqual(path.stat().st_size, 262144)
                a, b = dag_run.read_run(path)["nodes"]
                self.assertEqual(a["attempts"][0]["outcome"], "failed")
                self.assertEqual(a["attempts"][0]["workspace"]["count"], 8)
                self.assertTrue(dag_run.attempt_open(b["attempts"][0]))
                returned(home, "b")
                other = call(action="settle", run="window", node="b", outcome="failed")
                self.assertEqual(other["status"], "ok")
                self.assertNotIn("workspace_bases", dag_run.read_run(path))

    def test_bounded_runner_limits_both_streams_and_reaps(self):
        import subprocess
        import sys
        from omh.plugin_bundle.omh.tools import evidence_tool
        with homes() as home:
            popen = subprocess.Popen
            children = []

            def observe(*args, **kwargs):
                children.append(popen(*args, **kwargs))
                return children[-1]

            for fd in (1, 2, None):
                children.clear()  # the runner starts more: the listing of what the command started
                with self.subTest(fd=fd), patch.object(subprocess, "Popen", side_effect=observe) as spawn:
                    script = f"import os,time; os.write({fd}, b'x'*131072); time.sleep(10)" if fd else "import time; time.sleep(10)"
                    result = evidence_tool.run_verification_command(
                        [sys.executable, "-c", script], workdir=home.omh.parent, timeout=1, max_output_bytes=1024)
                    self.assertEqual(result["outcome"], "output_limit" if fd else "timeout")
                    self.assertEqual(result["output"], "")
                    child = children[0]
                    self.assertIsNotNone(child.returncode)
                    self.assertTrue(child.stdout.closed and child.stderr.closed)
                    self.assertFalse(spawn.call_args_list[0].kwargs["shell"])
                    self.assertEqual(spawn.call_args_list[0].kwargs["stdin"], subprocess.DEVNULL)

    def test_git_limit_at_runner(self):
        from omh.plugin_bundle.omh import dag_workspace, kanban_dag_evidence as bounds
        with homes() as home:
            root = (home.omh.parent / "repo").resolve()
            root.mkdir()
            checkout(root)
            record = {"workspace_root": str(root), "session_id": PARENT}
            runner = bounds._evidence_tool.run_verification_command
            with patch.object(dag_workspace, "_MAX_FILE_BYTES", 32), patch.object(
                    bounds._evidence_tool, "run_verification_command", wraps=runner) as run:
                self.assertEqual(dag_workspace.reader(record, home.omh, bounds)(""), {"reason": "git_limit"})
                self.assertEqual(run.call_args.kwargs["max_output_bytes"], 32)

    def test_exhausted_budget_parent_writers_overlap(self):
        from test_dag_tool import dag_tool, oneshot_config
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=True):
            oneshot_config(home, 3)
            root = home.omh.parent / "repo"
            root.mkdir()
            with patch.dict(os.environ, TERMINAL_CWD=str(root)):
                call(action="define", run="window", nodes=[
                    node("seed"), node("a", depends_on=("seed",), scope=("a",)),
                    node("b", depends_on=("seed",), scope=("b",))])
                oneshot_config(home, 1)
                returned(home, "seed")
                result = call(action="settle", run="window", node="seed", outcome="accepted")
                self.assertEqual(result.get("for_parent"), ["a", "b"], result)
                (root / "a").write_text("changed")
                handoff(home, "window", "b")
                done = call(action="settle", run="window", node="b", outcome="accepted")
                self.assertEqual(done["status"], "ok", done)
                workspace = next(n["workspace"] for n in done["nodes"] if n["id"] == "b")
                self.assertEqual(workspace["paths"], [])
                self.assertEqual(workspace["state"], "clean")
                self.assertTrue(workspace["overlap"])

    def test_exhausted_budget_parent_verify_brief(self):
        from test_dag_tool import dag_tool, oneshot_config
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=True):
            oneshot_config(home, 2)
            root = home.omh.parent / "repo"
            root.mkdir()
            with patch.dict(os.environ, TERMINAL_CWD=str(root)):
                call(action="define", run="window", nodes=[
                    node("edit", scope=("allowed",)), node("check", role="verify", depends_on=("edit",))])
                (root / "noise").write_text("new")
                oneshot_config(home, 1)
                returned(home, "edit")
                result = call(action="settle", run="window", node="edit", outcome="accepted")
                self.assertEqual(result.get("for_parent"), ["check"], result)
                self.assertIn('paths shown as data): "noise"', result["say"])

    def test_record_pressure_keeps_changed_verdict_and_plan(self):
        from omh.plugin_bundle.omh import dag_workspace
        with homes() as home:
            record = dag_run.new_record(PARENT, "window", "", "", [node("a")], 1)
            item = record["nodes"][0]
            attempt = dag_run.hand_out(item, "ready", 2)
            attempt.update(outcome="failed", settled_at=3, workspace_end=1,
                           workspace=dict(state="changed", count=8, paths=[str(i) + "界"*6000 for i in range(8)]))
            path = home.omh.parent / "run.json"
            dag_run.write_run(path, record)
            saved = dag_run.read_run(path)
            self.assertEqual(saved["nodes"][0]["prompt"], item["prompt"])
            self.assertEqual(dag_workspace.pending(saved)[0]["count"], 8)
            self.assertIn("omitted", dag_workspace.brief(saved))

    def test_exact_record_limit_includes_the_final_newline(self):
        import json
        with homes() as home:
            record = dag_run.new_record(PARENT, "window", "", "", [node("a")], 1)
            attempt = dag_run.hand_out(record["nodes"][0], "ready", 2)
            attempt.update(outcome="failed", settled_at=3, workspace_end=1,
                           workspace=dict(state="changed", count=1, paths=["a" * 120]))
            limit = len(json.dumps(record).encode())
            path = home.omh.parent / "run.json"
            with patch.object(dag_run, "MAX_RECORD_BYTES", limit):
                dag_run.write_run(path, record)
                self.assertLessEqual(path.stat().st_size, limit)
                self.assertEqual(dag_run.read_run(path)["nodes"][0]["id"], "a")

    def test_record_limit_needs_both_baseline_eviction_and_sample_trimming(self):
        from omh.plugin_bundle.omh import dag_workspace
        with homes() as home, patch.object(dag_run, "MAX_RECORD_BYTES", 24000):
            record = dag_run.new_record(PARENT, "window", "", "", [node(k) for k in "abc"], 1)
            baseline = {"head": "", "files": {f"{i:035}": "u" * 23 for i in range(100)}}
            for item in record["nodes"][:2]:
                dag_run.hand_out(item, "ready", 2, record=record, read_workspace=lambda old: baseline)
            self.assertEqual(len(record["workspace_bases"]), 1)
            attempt = dag_run.hand_out(record["nodes"][2], "ready", 2)
            attempt.update(outcome="failed", settled_at=3, workspace_end=1,
                           workspace=dict(state="changed", count=8, paths=[str(i) + "界" * 250 for i in range(8)]))
            record["nodes"][2]["prompt"] = "p" * 18000
            path = home.omh.parent / "run.json"
            dag_run.write_run(path, record)
            saved = dag_run.read_run(path)
            self.assertNotIn("workspace_bases", saved)
            self.assertEqual(dag_workspace.pending(saved)[0]["count"], 8)
            self.assertEqual(saved["nodes"][2]["attempts"][0]["outcome"], "failed")

    def test_record_limit_releases_all_shared_references(self):
        from omh.plugin_bundle.omh import dag_workspace
        with homes() as home:
            record = dag_run.new_record(PARENT, "window", "", "", [node("a"), node("b")], 1)
            baseline = {"head": "", "files": {f"{i:035}": "u" * 23 for i in range(3790)}}
            for item in record["nodes"]:
                dag_run.hand_out(item, "ready", 2, record=record, read_workspace=lambda old: baseline)
            self.assertEqual(len(record["workspace_bases"]), 1)
            previous = dict(record["nodes"][0]["attempts"][0], outcome="failed", settled_at=2,
                            workspace_end=1, workspace=dict(state="changed", count=1, paths=["x"]))
            previous.pop("workspace_base")
            record["nodes"][0]["attempts"].insert(0, previous)
            record["nodes"][0]["attempts"][-1]["n"] = 2
            record["nodes"][0]["prompt"] = "界" * 2800
            path = home.omh.parent / "run.json"
            dag_run.write_run(path, record)
            saved = dag_run.read_run(path)
            self.assertNotIn("workspace_bases", saved)
            self.assertEqual(saved["nodes"][0]["prompt"], "界" * 2800)
            self.assertEqual(dag_workspace.pending(saved)[0]["paths"], ["x"])
            for item in saved["nodes"]:
                attempt = item["attempts"][-1]
                self.assertNotIn("workspace_base", attempt)
                self.assertEqual(dag_workspace.view(attempt), {"state": "unobserved", "reason": "record_limit"})

    def test_runner_joint_byte_boundary(self):
        import sys
        from omh.plugin_bundle.omh.tools import evidence_tool
        with homes() as home:
            argv = [sys.executable, "-c", "import os; os.write(2, b'err'); os.write(1, b'out')"]
            for cap, outcome, output in ((6, "exited", "outerr"), (5, "output_limit", "")):
                result = evidence_tool.run_verification_command(
                    argv, workdir=home.omh.parent, timeout=3, max_output_bytes=cap)
                self.assertEqual((result["outcome"], result["output"]), (outcome, output))

    def test_covered_confines_glob_scope_to_workspace_and_handles_windows_paths(self):
        from omh.plugin_bundle.omh import dag_workspace
        with homes() as home:
            root = home.omh.parent / "workspace"
            base = dag_workspace._lexical(str(root))
            outside = dag_workspace._lexical(str(home.omh.parent / "outside.py"))
            inside = dag_workspace._lexical(str(root / "src" / "app.py"))
            other = dag_workspace._lexical(str(root / "other" / "app.py"))

            # Glob patterns must never match a target outside the workspace root via "../".
            self.assertFalse(dag_workspace._covered(outside, ["*.py"], base, resolve=False))
            self.assertTrue(dag_workspace._covered(inside, ["*.py"], base, resolve=False))

            # Cross-drive targets are outside base and must not call os.path.relpath (which raises ValueError on Windows).
            base_c = dag_workspace._lexical("C:\\workspace")
            target_d = dag_workspace._lexical("D:\\outside.py")
            with patch.object(os.path, "relpath", side_effect=ValueError("different drives")):
                self.assertFalse(dag_workspace._covered(target_d, ["*.py"], base_c, resolve=False))
            self.assertFalse(dag_workspace._covered(target_d, ["*.py"], base_c, resolve=False))

            # Windows-style leading .\ and backslash separators in glob entries must match workspace-relative paths.
            self.assertTrue(dag_workspace._covered(inside, [r".\src\*.py"], base, resolve=False))
            self.assertFalse(dag_workspace._covered(other, [r".\src\*.py"], base, resolve=False))

    def test_an_absolute_glob_through_a_link_covers_no_more_than_the_relative_one(self):
        """A link inside the workspace (`sub -> ..`) once turned `<workspace>/src/api/sub/*.py` into `src/*.py`."""
        from omh.plugin_bundle.omh import dag_workspace
        with homes() as home:
            real = (home.omh.parent / "ws").resolve()
            (real / "src" / "api").mkdir(parents=True)
            try:
                os.symlink("..", real / "src" / "api" / "sub", target_is_directory=True)
                os.symlink(".", real / "root", target_is_directory=True)
                os.symlink(home.omh.parent, real / "out", target_is_directory=True)
            except OSError as error:  # Windows without the symlink right
                self.skipTest(f"no symlinks here: {error}")
            for resolve, normalize in ((True, dag_workspace._comparable), (False, dag_workspace._lexical)):
                base = normalize(str(real))
                for relative, scope in (("src/ui.py", "src/api/sub/*.py"), ("secret/vault.rs", "root/*.rs"),
                                        ("vault.rs", "root/*.rs"), ("src/api/a.py", "src/*/"),
                                        ("src/ui.py", "src/api/../*.py"), ("vault.rs", "out/../*.rs"),
                                        ("src/ui.py", "../ws/src/*.py")):
                    with self.subTest(resolve=resolve, scope=scope):
                        target = normalize(str(real / relative))
                        self.assertFalse(dag_workspace._covered(target, [scope], base, resolve=resolve))
                        absolute = f"{real}/{scope}"
                        self.assertFalse(dag_workspace._covered(target, [absolute], base, resolve=resolve))

    def test_an_absolute_glob_inside_the_workspace_covers_the_nodes_own_files(self):
        """su-depth (2026-12-08): `<workspace>/src/ported_*.rs` matched nothing, so the guard refused its own files."""
        from omh.plugin_bundle.omh import dag_workspace
        with homes() as home:
            spelled = home.omh.parent / "ws"  # unresolved: /var/folders/... -> /private/var/... on macOS
            (spelled / "src").mkdir(parents=True)
            (spelled / "app" / "[id]").mkdir(parents=True)
            real = spelled.resolve()
            elsewhere = home.omh.parent.resolve() / "elsewhere"
            # The write guard resolves links (resolve=True); settle compares the resolved spelling (resolve=False).
            for resolve, root, normalize in ((True, spelled, dag_workspace._comparable),
                                             (False, real, dag_workspace._lexical)):
                with self.subTest(resolve=resolve):
                    base = normalize(str(real))

                    def covered(relative, scope):
                        target = normalize(os.path.join(str(real), relative))
                        return dag_workspace._covered(target, scope, base, resolve=resolve)

                    glob = str(root / "src" / "ported_*.rs")
                    self.assertTrue(covered("src/ported_lexer.rs", [glob]))
                    self.assertTrue(covered("src/ported_lexer.rs", [str(root / "SRC" / "Ported_*.rs")]))
                    self.assertFalse(covered("src/other.rs", [glob]))
                    self.assertFalse(covered("src/ported_lexer.rs", [str(elsewhere / "src" / "ported_*.rs")]))
                    self.assertFalse(covered("ported_lexer.rs", [glob]))
                    # Unchanged: an absolute plain file, a relative glob, bracketed literal paths.
                    self.assertTrue(covered("src/main.rs", [str(root / "src" / "main.rs")]))
                    self.assertFalse(covered("src/lib.rs", [str(root / "src" / "main.rs")]))
                    self.assertTrue(covered("src/ported_lexer.rs", ["src/ported_*.rs"]))
                    self.assertTrue(covered("app/[id]/page.tsx", ["app/[id]/page.tsx"]))
                    self.assertFalse(covered("app/i/page.tsx", ["app/[id]/page.tsx"]))
                    self.assertTrue(covered("app/[id]/view.tsx", ["app/[id]/*.tsx"]))
                    self.assertFalse(covered("app/d/view.tsx", ["app/[id]/*.tsx"]))
                    self.assertTrue(covered("app/[id]/view.tsx", [str(root / "app" / "[id]" / "*.tsx")]))
                    self.assertFalse(covered("app/d/view.tsx", [str(root / "app" / "[id]" / "*.tsx")]))
