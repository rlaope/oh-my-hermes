"""`omh_dag`: a dag-ulw run kept by OMH and run by the parent agent with Hermes' own `delegate_task`.

The handler is called the way Hermes calls a plugin tool: the model's
arguments, and the session id as a keyword. Children start and stop through
the delegation ledger's own observers with the payloads Hermes' hooks carry,
so the goal marker binding is exercised end to end.
"""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import itertools
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from _delegation_state import PARENT, dispatched, homes, start, stop  # noqa: E402
from omh.coding.fanout import build_fanout_contract  # noqa: E402
from omh.coding.fanout_contracts import FANOUT_SPAWN_PLAN_FIELDS, FANOUT_SPAWN_PLAN_THRESHOLD  # noqa: E402
from omh.coding.executors import EXTERNAL_CLI_PROFILES  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.plugin_bundle.omh import host_process  # noqa: E402
from omh.plugin_bundle.omh import runtime_paths  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import (  # noqa: E402
    dag_binding, ledger_path, observe_delegate_call, observe_subagent_stop, read_ledger,
)
from omh.plugin_bundle.omh.named_owner_choice import note_turn_owners  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from omh.routing import owner_preference  # noqa: E402
from omh.routing.coding_route_actions import OWNER_PREFERENCE_ROUTE_FAMILY  # noqa: E402

PROMPT = "TASK: do it\nDELIVERABLE: a change\nSCOPE: only its files\nVERIFY: run `make test`, exit 0\nSTOP WHEN: green"


def node(node_id: str, *, category: str = "quick", depends_on: tuple[str, ...] = (), scope: tuple[str, ...] = (),
         label: str = "", prompt: str = PROMPT, role: str = "", owner: str = "") -> dict:
    """A node as the parent sends it; ``role`` and ``owner`` only when given, as a parent that names none sends none."""
    raw = {"id": node_id, "label": label or f"Node {node_id}", "category": category, "prompt": prompt,
           "depends_on": list(depends_on), "write_scope": list(scope)}
    if role:
        raw["role"] = role
    if owner:
        raw["owner"] = owner
    return raw


FEATURE = [
    node("api", scope=("src/api.py",)),
    node("ui", category="unspecified-low", scope=("src/ui.py",)),
    node("docs", category="writing", depends_on=("api",), scope=("docs/api.md",)),
    node("verify", category="unspecified-high", depends_on=("api", "ui", "docs"), label="Verify the feature",
         role="verify"),
]


def call(**arguments: object) -> dict:
    return json.loads(dag_tool.omh_dag_handler(arguments, session_id=PARENT))


def handoff(home, run: str, node_id: str, text: str = "done") -> Path:
    """Write the report of the node's newest attempt, in the file its child is told."""
    path = dag_run.handoff_path(home.omh, PARENT, run, node_id)
    record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, run)) or {"nodes": []}
    path = path.with_name(next((dag_run.report_name(item) for item in record["nodes"] if item["id"] == node_id), path.name))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def child_started(home, run: str, node_id: str, *, now: float | None = None) -> None:
    start(home, f"child-{node_id}", f"sa-{node_id}", f"Node {node_id} [dag:{run}/{node_id}]",
          now=time.time() if now is None else now)


def child_ended(home, node_id: str, *, now: float | None = None) -> None:
    stop(home, f"child-{node_id}", now=time.time() if now is None else now)


# What Hermes answers a `delegate_task(action='stop')`: it interrupts the child, does not run it, or cannot tell.
STOPPING = {"action": "stop", "status": "interrupt_requested"}
NOT_LIVE = {"error": "No live subagent in this conversation's spawn tree. It may have already finished."}
NOT_CONFIRMED = {"error": "Could not confirm Stop in the session store. The child may still run."}


def ask_stop(home, subagent_id: str, answer: dict, *, session: str = PARENT, now: float | None = None) -> bool:
    return observe_delegate_call(
        {"tool_name": "delegate_task", "args": {"action": "stop", "subagent_id": subagent_id}, "session_id": session,
         "result": json.dumps(answer), "tool_call_id": "stop-1", "turn_id": "turn-3", **home.hooks()},
        now=time.time() if now is None else now)


def slots_table(home, *, running: list[tuple[str, int]] = ()) -> None:
    """Hermes' `async_delegations` rows with the owner pid the pool belongs to."""
    home.execute("DROP TABLE async_delegations")
    home.execute("CREATE TABLE async_delegations (delegation_id TEXT PRIMARY KEY, parent_session_id TEXT, "
                 "state TEXT, dispatched_at REAL, task_json TEXT, owner_pid INTEGER)")
    for delegation_id, pid in running:
        home.execute("INSERT INTO async_delegations VALUES (?, ?, 'running', 0, '{}', ?)",
                     (delegation_id, PARENT, pid))


# The fake Docker or SSH terminal (`Sandbox`) runs a real bash over POSIX paths.
SANDBOX_SHELL = sys.platform != "win32" and shutil.which("bash") is not None
SANDBOX_SKIP = "the fake Docker or SSH terminal runs bash over POSIX paths: needs a POSIX host with bash"


class Base:
    """Hermes' `BaseEnvironment` as `omh_dag` imports it: its `execute` runs ``run`` and records the call.

    A subclass's own `execute` stands for `DockerEnvironment.execute`, whose
    recovery restarts or recreates a container that went away; it counts
    every time it is entered, and `omh_dag` must never enter it.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.recovered = 0

    def execute(self, command: str, cwd: str = "", *, timeout: object = None) -> object:
        self.calls.append((command, cwd, timeout))
        return self.run(command)

    def run(self, command: str) -> object:
        raise NotImplementedError


class Terminal:
    """Hermes' terminal modules as `omh_dag` imports them at call time.

    `tools.terminal_tool._get_env_config` names the backend (or raises it);
    `tools.terminal_tool_lifecycle.get_active_env` returns ``environment`` for
    every task id it is asked about, as Hermes resolves a delegated child's to
    its parent's (or raises it). Without ``lifecycle`` that module cannot be
    imported. `tools.environments.base.BaseEnvironment` is `Base`.
    """

    def __init__(self, backend: object, environment: object = None, *, lifecycle: bool = True) -> None:
        self.backend, self.environment, self.lifecycle = backend, environment, lifecycle
        self.asked: list[str] = []

    def modules(self) -> patch_modules:
        terminal = SimpleNamespace(_get_env_config=self._config)
        lifecycle = SimpleNamespace(get_active_env=self._active) if self.lifecycle else None
        base = SimpleNamespace(BaseEnvironment=Base)
        environments = SimpleNamespace(base=base)
        return patch_modules({"tools": SimpleNamespace(terminal_tool=terminal, environments=environments),
                              "tools.terminal_tool": terminal, "tools.terminal_tool_lifecycle": lifecycle,
                              "tools.environments": environments, "tools.environments.base": base})

    def _config(self) -> dict:
        if isinstance(self.backend, Exception):
            raise self.backend
        return {"env_type": self.backend}

    def _active(self, task_id: str) -> object:
        self.asked.append(task_id)
        if isinstance(self.environment, Exception):
            raise self.environment
        return self.environment


class Sandbox(Base):
    """A Docker or SSH terminal's filesystem: each file at its own absolute path, kept under ``root`` here.

    The command runs in `bash`, as Hermes runs it, after ``prelude`` (what the
    login shell's snapshot carries, such as a function or an alias): the
    handoff path it names is moved under ``root``, and ``$HOME`` is ``home``
    (made with ``mode``, or as a link to ``target`` made so), moved likewise
    and read back as the backend sees it, so a real shell judges both.
    """

    def __init__(self, root: Path, home: str = "/sandbox-home/dev", mode: int = 0o700, target: str = "",
                 prelude: str = "") -> None:
        super().__init__()
        self.root, self.home, self.prelude = root, home, prelude
        made = self.path(Path(target or home))
        made.mkdir(parents=True)
        made.chmod(mode)
        if target:
            self.path(Path(home)).parent.mkdir(parents=True)
            self.path(Path(home)).symlink_to(made)

    def path(self, host: Path) -> Path:
        return self.root / os.path.realpath(host).lstrip("/")

    def execute(self, command: str, cwd: str = "", *, timeout: object = None) -> object:
        self.recovered += 1
        return super().execute(command, cwd, timeout=timeout)

    def run(self, command: str) -> dict:
        tokens = shlex.split(command)
        if "-L" in tokens:
            named = tokens[tokens.index("-L") + 1]
            command = command.replace(shlex.quote(named), shlex.quote(str(self.path(Path(named)))))
        done = subprocess.run(["bash", "-c", self.prelude + command], capture_output=True, text=True, timeout=30,
                              check=False, env={**os.environ, "HOME": str(self.path(Path(self.home)))})
        output = (done.stdout + done.stderr).replace(os.path.realpath(self.root), "").replace(str(self.root), "")
        return {"output": output, "returncode": done.returncode}


class Answers(Base):
    """An environment that answers every command with ``answer``, or raises it."""

    def __init__(self, answer: object) -> None:
        super().__init__()
        self.answer = answer

    def execute(self, command: str, cwd: str = "", *, timeout: object = None) -> object:
        self.recovered += 1
        return super().execute(command, cwd, timeout=timeout)

    def run(self, command: str) -> object:
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@contextmanager
def detector_module(source: str | None) -> Iterator[None]:
    """Import a real optional host package, restoring modules and path afterwards."""
    with TemporaryDirectory() as tmp, patch_modules({}):
        package = Path(tmp) / "agent"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        if source is not None:
            (package / "oneshot_footprint.py").write_text(source, encoding="utf-8")
        for name in list(sys.modules):
            if name == "agent" or name.startswith("agent."):
                del sys.modules[name]
        with patch.object(sys, "path", [tmp, *sys.path]):
            yield


@contextmanager
def terminal_env(value: str | None = None) -> Iterator[None]:
    """``TERMINAL_ENV`` as given, or unset: the variable `terminal_backend` falls back to."""
    with patch.dict(os.environ):
        os.environ.pop("TERMINAL_ENV", None)
        if value is not None:
            os.environ["TERMINAL_ENV"] = value
        yield


class DefineTests(unittest.TestCase):
    def test_saved_run_goal_reaches_every_native_builder_without_changing_its_assignment(self) -> None:
        goal = "Adapt the renderer: preserve motion, typography and audio; package tests alone are not parity."
        with homes() as home:
            slots_table(home)
            defined = call(action="define", run="feat", goal=goal, nodes=FEATURE)
            for call_row in defined["calls"]:
                for node_id, task in zip(call_row["nodes"], call_row["tasks"]):
                    with self.subTest(node=node_id):
                        self.assertIn(f"Run goal (saved):\n{goal}\n", task["context"])
                        self.assertTrue(task["context"].startswith(f"Run goal (saved):\n{goal}\n"))
                        self.assertIn(f"\n\n{PROMPT}\n", task["context"])
                        self.assertEqual(task["goal"], f"Node {node_id} [dag:feat/{node_id}]")
                        self.assertIn("The run goal is acceptance context, not permission to widen your SCOPE.",
                                      task["context"])
            handoff(home, "feat", "api")
            later = call(action="settle", run="feat", node="api", outcome="accepted")
            self.assertIn(f"Run goal (saved):\n{goal}\n", later["calls"][0]["tasks"][0]["context"])
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            self.assertEqual(stored["goal"], goal)
            self.assertEqual(stored["nodes"][0]["prompt"], PROMPT)

    def test_define_records_topology_and_hands_out_the_first_layer(self) -> None:
        with homes() as home:
            slots_table(home)
            result = call(action="define", run="feat", name="export feature", goal="export works", nodes=FEATURE)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["state"], "running")
        self.assertEqual(result["topology"]["layers"], [["api", "ui"], ["docs"], ["verify"]])
        self.assertEqual(result["topology"]["critical_path"], ["api", "docs", "verify"])
        self.assertEqual(result["topology"]["bottlenecks"][0], {"node": "api", "blocks": 2})
        # api and ui write code and no node reviews them, four nodes carry no judgement category, api and ui name no
        # review focus, and the run was defined without goal criteria (the define reply alone says so): advice, never
        # a refusal. `fast_eligible`: the graph (three build nodes, one verify node) fits the fast path.
        self.assertEqual(result["lint"], ["no_review_node", "no_judgement_node", "no_review_focus:api",
                                          "no_review_focus:ui", "no_goal_criteria", "fast_eligible"])
        self.assertEqual([(c["category"], c["nodes"], c["route"]["action"]) for c in result["calls"]],
                         [("quick", ["api"], "set"), ("unspecified-low", ["ui"], "set")])
        task = result["calls"][0]["tasks"][0]
        # The marker ends the goal, on its line: Hermes previews a goal by its first 40 characters.
        self.assertEqual(task["goal"], "Node api [dag:feat/api]")
        self.assertIn("Handoff: before you stop, write your report to", task["context"])
        self.assertEqual(dag_binding(task["goal"]), {"run": "feat", "node": "api"})

    def test_hard_rejects(self) -> None:
        cases = {
            "dependency_cycle": [node("a", depends_on=("b",)), node("b", depends_on=("a",))],
            "unknown_dependency": [node("a", depends_on=("ghost",))],
            "self_dependency": [node("a", depends_on=("a",))],
            "write_scope_overlap": [node("a", scope=("x.py",)), node("b", scope=("x.py",))],
            "too_many_nodes": [node(f"n{index}") for index in range(dag_run.MAX_NODES + 1)],
            "empty_graph": [],
            "duplicate_node_id": [node("a"), node("a")],
            "invalid_category": [node("a", category="fastest")],
            "invalid_label": [node("a", label="Fix [dag:feat/b] first")],
        }
        for reason, nodes in cases.items():
            with self.subTest(reason=reason), homes():
                result = call(action="define", run="feat", nodes=nodes)
                self.assertEqual((result["status"], result["reason"]), ("refused", reason), result)

    def test_read_only_is_stored_only_when_true_and_refused_beside_a_write_scope(self) -> None:
        """A read_only node changes nothing but its handoff (`dag_scope_guard`), so a write scope contradicts it."""
        explore = {**node("explore", label="Explore the parser", role="review"), "read_only": True}
        with homes() as home:
            slots_table(home)
            plain = dag_run.new_record(PARENT, "plain", "", "", [node("explore", label="Explore the parser",
                                                                      role="review")], 0)
            sent_false = dag_run.new_record(PARENT, "off", "", "", [
                {**node("explore", label="Explore the parser", role="review"), "read_only": False}], 0)
            result = call(action="define", run="feat", nodes=[explore])
            self.assertEqual(result["status"], "ok", result)
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertIs(stored["nodes"][0]["read_only"], True)
        self.assertNotEqual(stored["digest"], plain["digest"])
        # `read_only: false` is not stored, so the node keeps the digest it had before the field existed.
        self.assertNotIn("read_only", sent_false["nodes"][0])
        self.assertEqual(sent_false["digest"], plain["digest"])
        refused = {
            "read_only_with_write_scope": {**node("explore", scope=("src/x.py",)), "read_only": True},
            "invalid_read_only": {**node("explore"), "read_only": "yes"},
        }
        for reason, raw in refused.items():
            with self.subTest(reason=reason), homes():
                result = call(action="define", run="feat", nodes=[raw])
                self.assertEqual((result["status"], result["reason"]), ("refused", reason), result)
                self.assertIn("Node explore", result["say"])
        # A write scope with read_only false is an ordinary build node.
        with homes() as home:
            slots_table(home)
            ok = call(action="define", run="feat", nodes=[{**node("api", scope=("src/x.py",)), "read_only": False}])
        self.assertEqual(ok["status"], "ok", ok)

    def test_a_label_holding_either_lanes_marker_is_refused(self) -> None:
        """Mutation: refuse only `[dag:`; a leading team key would bind this node's child to a team part."""
        for label in ("[omh-team:t1/a/attempt-1] Fix the parser", "Fix the parser [dag:feat/b]"):
            with self.subTest(label=label), homes():
                result = call(action="define", run="feat", nodes=[node("a", label=label)])
                self.assertEqual((result["status"], result["reason"]), ("refused", "invalid_label"), result)

    def test_an_edge_lets_two_nodes_share_a_write_scope(self) -> None:
        with homes():
            result = call(action="define", run="feat",
                          nodes=[node("a", scope=("x.py",)), node("b", scope=("x.py",), depends_on=("a",))])
        self.assertEqual(result["status"], "ok", result)

    def test_scopes_written_differently_still_overlap(self) -> None:
        """Mutation: compare entries as written; a directory, `./` or a glob then lets two nodes write one file."""
        for first, second in (("src/", "src/x.py"), ("src/x.py", "./src/x.py"), ("src/*.py", "src/x.py"),
                              ("src/**/*.py", "src/x.py")):
            with self.subTest(first=first, second=second), homes():
                refused = call(action="define", run="feat", nodes=[node("a", scope=(first,)), node("b", scope=(second,))])
                # Through a third node is still no edge: only a direct one orders the two writers.
                chained = call(action="define", run="chain", nodes=[
                    node("a", scope=(first,)), node("m", depends_on=("a",)), node("b", depends_on=("m",), scope=(second,))])
                joined = call(action="define", run="joined", nodes=[
                    node("a", scope=(first,)), node("b", depends_on=("a",), scope=(second,))])
            self.assertEqual((refused["status"], refused["reason"]), ("refused", "write_scope_overlap"), refused)
            self.assertEqual(refused["say"],
                             f"These nodes write overlapping paths with no edge between them: a writes {first} and "
                             f"b writes {second}. Make one of each pair depend on the other, or split the scope.")
            self.assertEqual(chained["reason"], "write_scope_overlap", chained)
            self.assertEqual(joined["status"], "ok", joined)

    def test_absolute_scopes_are_checked_against_the_pinned_workspace(self) -> None:
        with homes() as home, TemporaryDirectory() as workspace, patch.dict(os.environ, {"TERMINAL_CWD": workspace}):
            slots_table(home)
            absolute = str(Path(workspace).resolve() / "src" / "api.py")
            for relative in ("src/api.py", "src/", "src/*.py"):
                with self.subTest(relative=relative):
                    result = call(action="define", run="conflict", nodes=[
                        node("api", scope=(relative,)), node("ui", scope=(absolute,))])
                    self.assertEqual(result.get("reason"), "write_scope_overlap", result)
                    self.assertIn(f"api writes {relative} and ui writes {absolute}", result["say"])
            ordered = call(action="define", run="ordered", nodes=[
                node("api", scope=("src/",)), node("ui", scope=(absolute,), depends_on=("api",))])
            self.assertEqual(ordered["status"], "ok", ordered)
            independent = call(action="define", run="feat", nodes=[
                node("api", scope=("src/api.py",)), node("ui", scope=("src/ui.py",))])
            self.assertEqual(independent["status"], "ok", independent)
            call(action="settle", run="feat", node="ui", outcome="failed")
            with patch.dict(os.environ, {"TERMINAL_CWD": str(home.omh)}):
                repair = call(action="repair", run="feat", node="ui", nodes=[node("fix", scope=(absolute,))])
            self.assertEqual(repair.get("reason"), "write_scope_overlap", repair)

    def test_neighbouring_names_do_not_overlap(self) -> None:
        for first, second in (("src/a", "src/ab"), ("docs/x.md", "docs/xy.md")):
            with self.subTest(first=first, second=second), homes():
                result = call(action="define", run="feat", nodes=[node("a", scope=(first,)), node("b", scope=(second,))])
            self.assertEqual(result["status"], "ok", result)

    def test_lint_is_advice_and_never_rejects(self) -> None:
        # A partial marker set is lint; a prompt with no marker at all is refused (see DefineTests.preflight).
        nodes = [node("a", category="deep", prompt="TASK: do the thing."), node("b", category="deep-work", scope=("b.py",)),
                 node("c", category="ultrabrain"), node("d", category="ultrabrain")]
        with homes():
            result = call(action="define", run="feat", nodes=nodes)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("missing_markers:a:DELIVERABLE,SCOPE,VERIFY,STOP_WHEN", result["lint"])
        self.assertIn("no_verification_node", result["lint"])
        self.assertIn("ultrabrain_more_than_once", result["lint"])
        with homes():
            deep = call(action="define", run="deep", nodes=[node("a", category="deep"), node("b", category="deep-work")])
        self.assertIn("all_nodes_deep", deep["lint"])
        with homes():
            miss = call(action="define", run="miss", nodes=[node("a", scope=("a.py",)), node("verify", role="verify")])
        self.assertIn("verification_misses:a", miss["lint"])

    def test_a_wide_graph_with_no_judgement_node_is_linted(self) -> None:
        """Four nodes all on the ladder name the missing judgement node; three nodes, or one judgement node, do not.

        Mutation: count `deep` or `unspecified-high` as a judgement node, drop the four-node floor, or let two
        `ultrabrain` nodes raise `no_judgement_node` beside `ultrabrain_more_than_once`.
        """
        def ladder(*categories: str) -> list[dict]:
            return [node(f"n{index}", category=category, scope=(f"n{index}.py",))
                    for index, category in enumerate(categories)]

        with homes():
            wide = call(action="define", run="wide", nodes=ladder("quick", "unspecified-low", "unspecified-high", "quick"))
        self.assertEqual(wide["status"], "ok", wide)
        self.assertIn("no_judgement_node", wide["lint"])
        for run, categories in (("three", ("quick", "unspecified-low", "unspecified-high")),
                                ("architect", ("quick", "unspecified-low", "architect", "quick")),
                                ("forensics", ("quick", "forensics", "unspecified-high", "quick")),
                                ("ultrabrain", ("quick", "unspecified-low", "ultrabrain", "quick"))):
            with self.subTest(run=run), homes():
                result = call(action="define", run=run, nodes=ladder(*categories))
            self.assertEqual(result["status"], "ok", result)
            self.assertNotIn("no_judgement_node", result["lint"])
        with homes():
            twice = call(action="define", run="twice", nodes=ladder("quick", "ultrabrain", "ultrabrain", "quick"))
        self.assertIn("ultrabrain_more_than_once", twice["lint"])
        self.assertNotIn("no_judgement_node", twice["lint"])

    def test_the_same_definition_is_reused_and_a_different_one_refused(self) -> None:
        with homes():
            call(action="define", run="feat", nodes=FEATURE)
            again = call(action="define", run="feat", nodes=FEATURE)
            other = call(action="define", run="feat", nodes=[node("solo")])
        self.assertTrue(again.get("reused"), again)
        self.assertEqual(other["reason"], "run_exists")

    def test_define_preserves_unreadable_run_until_restored(self) -> None:
        args = dict(action="define", run="feat", nodes=[node("api")])
        for damage in ("truncated", "empty", "unsupported", "invalid_id"):
            with self.subTest(damage=damage), homes() as home:
                slots_table(home)
                self.assertEqual(len(call(**args)["calls"]), 1)
                path = dag_run.record_path(home.omh, PARENT, "feat")
                original = path.read_bytes()
                report = handoff(home, "feat", "api", "prior work")
                self.assertTrue(call(**args)["reused"])
                damaged = {
                    "invalid_id": json.dumps(dict(json.loads(original), nodes=[{"id": []}])).encode(),
                    "truncated": original[:-12],
                    "empty": b"",
                    "unsupported": json.dumps(dict(json.loads(original), schema_version="unknown")).encode(),
                }[damage]
                path.write_bytes(damaged)
                with patch.object(dag_run, "make_room", wraps=dag_run.make_room) as make_room:
                    result = call(**args)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "dag_store_unreadable")
                self.assertFalse(result.get("calls"))
                self.assertNotIn(str(home.omh), json.dumps(result))
                for phrase in ("preserve", "restore", "prior work", "fresh run id"):
                    self.assertIn(phrase, result["say"].lower())
                make_room.assert_not_called()
                self.assertEqual(path.read_bytes(), damaged)
                self.assertEqual(report.read_text(), "prior work")
                path.write_bytes(original)
                self.assertTrue(call(**args)["reused"])
                self.assertEqual(path.read_bytes(), original)

    def test_define_refuses_a_foreign_session_before_deriving_handoffs(self) -> None:
        with homes() as home:
            slots_table(home)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            path.parent.mkdir(parents=True, exist_ok=True)
            record = dag_run.new_record("foreign", "feat", None, None, [node("api")], time.time())
            dag_run.write_run(path, record)
            saved = path.read_bytes()
            with patch.object(dag_tool, "derive_for_dispatch", wraps=dag_tool.derive_for_dispatch) as derive:
                result = call(action="define", run="feat", nodes=[node("api")])
            derive.assert_not_called()
            self.assertEqual(result["reason"], "dag_store_unreadable")
            self.assertEqual(path.read_bytes(), saved)
            self.assertFalse(path.with_suffix("").exists())

    def test_define_refuses_a_misplaced_run_in_any_segment(self) -> None:
        later = "20261020_150000_later"
        args = dict(action="define", run="feat", nodes=[node("api")])
        for session in (PARENT, later):
            with self.subTest(session=session), homes() as home, patch.object(
                    dag_tool._kanban_board_reader, "conversation_session_ids", return_value={PARENT, later}):
                slots_table(home)
                path = dag_run.record_path(home.omh, PARENT, "other")
                path.parent.mkdir(parents=True, exist_ok=True)
                dag_run.write_run(path, dag_run.new_record(PARENT, "feat", None, None, args["nodes"], time.time()))
                saved = path.read_bytes()
                destination = dag_run.record_path(home.omh, session, "feat")
                with patch.object(dag_run, "make_room", wraps=dag_run.make_room) as make_room:
                    result = json.loads(dag_tool.omh_dag_handler(args, session_id=session))
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "dag_store_unreadable")
                make_room.assert_not_called()
                self.assertEqual(path.read_bytes(), saved)
                self.assertFalse(destination.exists())
                self.assertFalse(destination.with_suffix("").exists())

    def test_define_checks_the_earlier_segment_before_creating_a_run(self) -> None:
        args = dict(action="define", run="feat", nodes=[node("api")])
        later = "20261020_150000_later"
        with homes() as home, patch.object(dag_tool._kanban_board_reader, "conversation_session_ids",
                                           return_value={PARENT, later}):
            slots_table(home)
            call(**args)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            destination = dag_run.record_path(home.omh, later, "feat")
            self.assertTrue(json.loads(dag_tool.omh_dag_handler(args, session_id=later))["reused"])
            path.write_bytes(b"{")
            result = json.loads(dag_tool.omh_dag_handler(args, session_id=later))
            self.assertEqual(result["reason"], "dag_store_unreadable")
            self.assertFalse(result.get("calls"))
            self.assertEqual(path.read_bytes(), b"{")
            self.assertFalse(destination.exists())
            self.assertFalse(destination.with_suffix("").exists())

    def test_define_preserves_a_dangling_record_link(self) -> None:
        with homes() as home:
            slots_table(home)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            path.parent.mkdir(parents=True, exist_ok=True)
            target = path.with_name("missing")
            try:
                path.symlink_to(target.name)
            except OSError:
                self.skipTest("this platform cannot make a symlink here")
            original_target = path.readlink()
            self.assertFalse(target.exists())
            result = call(action="define", run="feat", nodes=[node("api")])
            self.assertEqual(result["reason"], "dag_store_unreadable")
            self.assertEqual(path.readlink(), original_target)
            self.assertFalse(target.exists())
            self.assertFalse(path.with_suffix("").exists())

    def test_status_and_ready_report_unreadable_named_run(self) -> None:
        for damage in ("truncated", "empty", "wrong_schema", "invalid_id", "symlink"):
            for action in ("status", "ready"):
                with self.subTest(damage=damage, action=action), homes() as home:
                    slots_table(home)
                    self.assertEqual(len(call(action="define", run="feat", nodes=[node("api")])["calls"]), 1)
                    path = dag_run.record_path(home.omh, PARENT, "feat")
                    original = path.read_bytes()
                    if damage == "symlink":
                        path.unlink()
                        try:
                            path.symlink_to("missing")
                        except OSError:
                            self.skipTest("this platform cannot make a symlink here")
                        result = call(action=action, run="feat")
                        self.assertEqual(path.readlink(), Path("missing"))
                    else:
                        damaged = {
                            "truncated": original[: len(original) // 2],
                            "empty": b"",
                            "wrong_schema": json.dumps(dict(json.loads(original), schema_version="omh_dag/v2")).encode(),
                            "invalid_id": json.dumps(dict(json.loads(original), nodes=[{"id": []}])).encode(),
                        }[damage]
                        path.write_bytes(damaged)
                        result = call(action=action, run="feat")
                        self.assertEqual(path.read_bytes(), damaged)
                    self.assertEqual((result["status"], result["reason"]), ("refused", "dag_store_unreadable"))
                    self.assertNotIn(str(home.omh), json.dumps(result))
                    self.assertNotIn("define it first", result["say"].lower())
                    for phrase in ("preserve", "restore"):
                        self.assertIn(phrase, result["say"].lower())

    def test_status_and_ready_keep_missing_invalid_and_unnamed_behavior(self) -> None:
        with homes() as home:
            slots_table(home)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"{")
            for action in ("status", "ready"):
                with self.subTest(case="unnamed", action=action):
                    result = call(action=action)
                    self.assertEqual((result["status"], result["reason"]), ("refused", "run_not_found"))
                    self.assertEqual(result["say"], dag_tool.NO_RUN_YET_SAY)
                with self.subTest(case="missing", action=action):
                    result = call(action=action, run="missing")
                    self.assertEqual((result["status"], result["reason"]), ("refused", "run_not_found"))
                    self.assertIn("define it first", result["say"])
                for bad_id in ("../feat", "BAD_ID"):
                    with self.subTest(case="invalid_id", bad_id=bad_id, action=action):
                        with patch.object(dag_tool, "_definition_record", wraps=dag_tool._definition_record) as probe:
                            result = call(action=action, run=bad_id)
                        probe.assert_not_called()
                        self.assertEqual((result["status"], result["reason"]), ("refused", "run_not_found"))
                        self.assertIn("define it first", result["say"])

    def test_status_and_ready_scope_unreadable_check_to_conversation_segments(self) -> None:
        later = "20261020_150000_later"
        foreign = "20261020_160000_other"
        with homes() as home:
            slots_table(home)
            foreign_path = dag_run.record_path(home.omh, foreign, "feat")
            foreign_path.parent.mkdir(parents=True, exist_ok=True)
            foreign_path.write_bytes(b"{")
            for action in ("status", "ready"):
                with self.subTest(scope="foreign", action=action):
                    result = call(action=action, run="feat")
                    self.assertEqual((result["status"], result["reason"]), ("refused", "run_not_found"))
                    self.assertIn("define it first", result["say"])
            self.assertEqual(len(call(action="define", run="feat", nodes=[node("api")])["calls"]), 1)
            parent_path = dag_run.record_path(home.omh, PARENT, "feat")
            parent_path.write_bytes(b"{")
            with patch.object(dag_tool._kanban_board_reader, "conversation_session_ids", return_value={PARENT, later}):
                for action in ("status", "ready"):
                    with self.subTest(scope="earlier_segment", action=action):
                        result = json.loads(dag_tool.omh_dag_handler({"action": action, "run": "feat"}, session_id=later))
                        self.assertEqual((result["status"], result["reason"]), ("refused", "dag_store_unreadable"))
                        self.assertEqual(parent_path.read_bytes(), b"{")

    def test_define_rechecks_under_lock_before_pruning_or_creating_handoffs(self) -> None:
        for valid in (False, True):
            with self.subTest(valid=valid), homes() as home:
                slots_table(home)
                call(action="define", run="old", nodes=[node("api")])
                call(action="cancel", run="old")
                omh = home.omh.resolve()
                old = dag_run.record_path(omh, PARENT, "old")
                saved = old.read_bytes()
                report = handoff(home, "old", "api", "keep")
                path = dag_run.record_path(omh, PARENT, "feat")
                record = dag_run.new_record(PARENT, "feat", None, None, [node("api")], time.time())
                incoming = json.dumps(record).encode() if valid else b"{"
                locked = dag_run.locked

                @contextmanager
                def concurrent_write(destination):
                    with locked(destination) as mechanism:
                        if destination == path:
                            path.write_bytes(incoming)
                        yield mechanism

                with patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1), patch.object(
                        dag_run, "locked", concurrent_write):
                    result = call(action="define", run="feat", nodes=[node("api")])
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "run_exists" if valid else "dag_store_unreadable")
                self.assertFalse(result.get("calls"))
                self.assertEqual(path.read_bytes(), incoming)
                self.assertFalse(path.with_suffix("").exists())
                self.assertEqual(old.read_bytes(), saved)
                self.assertEqual(report.read_text(), "keep")

    def test_two_different_runs_cannot_claim_the_last_slot(self) -> None:
        with homes() as home, patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1), ThreadPoolExecutor(1) as pool:
            other = dict(action="define", run="other", nodes=[node("api")])

            def compete(task):
                # The first call has counted the runs but has not published its own record yet.
                with patch.object(dag_tool, "_workspace_root", return_value=""), patch.object(dag_run, "LOCK_SECONDS", 0):
                    blocked = pool.submit(call, **other).result(timeout=10)
                self.assertEqual(blocked.get("reason"), "dag_store_unavailable", blocked)
                return ""

            with patch.object(dag_tool, "_workspace_root", compete):
                first = call(action="define", run="first", nodes=[node("api")])
            self.assertEqual(first["status"], "ok", first)
            self.assertEqual(call(**other)["reason"], "too_many_runs")
            self.assertEqual([run["run"] for run, _ in dag_run.session_runs(home.omh, PARENT)], ["first"])

    def test_failed_define_keeps_the_finished_run_and_its_handoff(self) -> None:
        with homes() as home, patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1):
            call(action="define", run="old", nodes=[node("api")])
            call(action="cancel", run="old")
            old = dag_run.record_path(home.omh, PARENT, "old")
            report = handoff(home, "old", "api", "keep")
            saved = old.read_bytes()
            new = dag_run.record_path(home.omh, PARENT, "new")
            absolute = str(home.omh.resolve() / "src" / "api.py")
            with patch.dict(os.environ, {"TERMINAL_CWD": str(home.omh)}):
                overlap = call(action="define", run="new", nodes=[
                    node("api", scope=("src/api.py",)), node("ui", scope=(absolute,))])
            self.assertEqual(overlap.get("reason"), "write_scope_overlap", overlap)
            self.assertEqual(old.read_bytes(), saved)
            self.assertEqual(report.read_text(), "keep")
            self.assertFalse(new.exists())
            with patch.object(dag_run, "_with_windows_retry", side_effect=OSError("replace failed")):
                failed = call(action="define", run="new", nodes=[node("api")])
            self.assertEqual(failed.get("reason"), "dag_store_unavailable", failed)
            self.assertEqual(old.read_bytes(), saved)
            self.assertEqual(report.read_text(), "keep")
            self.assertFalse(new.exists())
            self.assertEqual(call(action="define", run="new", nodes=[node("api")])["status"], "ok")
            self.assertTrue(new.exists())
            self.assertFalse(old.exists())
            self.assertFalse(report.parent.exists())

    def test_define_withdraws_the_new_run_if_the_first_old_record_cannot_be_removed(self) -> None:
        with homes() as home, patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1):
            call(action="define", run="old", nodes=[node("api")])
            call(action="cancel", run="old")
            old = dag_run.record_path(home.omh.resolve(), PARENT, "old")
            report = handoff(home, "old", "api", "keep")
            saved = old.read_bytes()
            unlink = Path.unlink

            def busy(path, *args, **kwargs):
                if path == old:
                    raise PermissionError("record in use")
                return unlink(path, *args, **kwargs)

            with patch.object(Path, "unlink", busy):
                failed = call(action="define", run="new", nodes=[node("api")])
            self.assertEqual(failed.get("reason"), "dag_store_unavailable", failed)
            self.assertEqual(old.read_bytes(), saved)
            self.assertEqual(report.read_text(), "keep")
            self.assertFalse(dag_run.record_path(home.omh, PARENT, "new").exists())

    def test_overfull_session_requires_enough_finished_runs_before_pruning_any(self) -> None:
        with homes() as home:
            call(action="define", run="old", nodes=[node("api")])
            call(action="cancel", run="old")
            report = handoff(home, "old", "api", "keep")
            call(action="define", run="active", nodes=[node("api")])
            with patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1):
                new = dict(action="define", run="new", nodes=[node("api")])
                self.assertEqual(call(**new)["reason"], "too_many_runs")
                self.assertEqual(len(dag_run.session_runs(home.omh, PARENT)), 2)
                self.assertEqual(report.read_text(), "keep")
                call(action="cancel", run="active")
                self.assertEqual(call(**new)["status"], "ok")
                self.assertEqual([run["run"] for run, _ in dag_run.session_runs(home.omh, PARENT)], ["new"])
                self.assertFalse(report.parent.exists())

    def test_define_rechecks_the_retention_victim_and_keeps_cleanup_locked(self) -> None:
        for change in ("unreadable", "run", "session_id", "name", "unchanged"):
            with self.subTest(change=change), homes() as home:
                slots_table(home)
                call(action="define", run="old", nodes=[node("api")])
                call(action="cancel", run="old")
                omh = home.omh.resolve()
                old = dag_run.record_path(omh, PARENT, "old")
                report = handoff(home, "old", "api", "keep")
                replacement = json.loads(old.read_bytes())
                if change in ("run", "session_id", "name"):
                    replacement[change] = "other"
                incoming = b"{" if change == "unreadable" else json.dumps(replacement).encode()
                locked = dag_run.locked

                @contextmanager
                def interleave(path):
                    if path == old and change != "unchanged":
                        with locked(path):
                            old.write_bytes(incoming)
                    with locked(path) as mechanism:
                        yield mechanism
                        if path == old and change == "unchanged":
                            self.assertFalse(old.exists())
                            self.assertFalse(report.parent.exists())

                with patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1), patch.object(dag_run, "locked", interleave):
                    result = call(action="define", run="new", nodes=[node("api")])
                if change == "unchanged":
                    self.assertEqual(result["status"], "ok", result)
                    self.assertFalse(old.exists())
                else:
                    self.assertEqual(result["status"], "refused", result)
                    self.assertEqual(result["reason"], "too_many_runs" if change == "name" else "dag_store_unreadable")
                    self.assertEqual(old.read_bytes(), incoming)
                    self.assertEqual(report.read_text(), "keep")

    def test_define_preserves_a_record_restored_during_make_room(self) -> None:
        with homes() as home:
            slots_table(home)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            make_room = dag_run.make_room

            def restore(*args):
                room = make_room(*args)
                path.write_bytes(b"partial")
                return room

            with patch.object(dag_run, "make_room", restore), patch.object(dag_tool, "_workspace_root") as workspace:
                result = call(action="define", run="feat", nodes=[node("api")])
            workspace.assert_not_called()
            self.assertEqual(result["status"], "refused")
            self.assertEqual(result["reason"], "dag_store_unreadable")
            self.assertEqual(path.read_bytes(), b"partial")
            self.assertFalse(path.with_suffix("").exists())

    def test_define_rechecks_after_workspace_resolution(self) -> None:
        with homes() as home:
            slots_table(home)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            incoming = dag_run.new_record(PARENT, "feat", None, None, [node("other")], time.time())

            def resolve(task):
                dag_run.write_run(path, incoming)
                return ""

            with patch.object(dag_tool, "_workspace_root", resolve):
                result = call(action="define", run="feat", nodes=[node("api")])
            self.assertEqual(result["status"], "refused")
            self.assertEqual(result["reason"], "run_exists")
            self.assertEqual(dag_run.read_run(path), incoming)
            self.assertFalse(path.with_suffix("").exists())

    def test_a_delegated_child_cannot_keep_a_run(self) -> None:
        with homes(), patch.object(dag_tool._nudge_budget, "session_is_delegated", return_value=True):
            result = call(action="define", run="feat", nodes=FEATURE)
        self.assertEqual(result["reason"], "called_from_child")

    def test_no_session_no_run(self) -> None:
        with homes():
            result = json.loads(dag_tool.omh_dag_handler({"action": "status"}, session_id=""))
        self.assertEqual(result["reason"], "session_required")


class SlotTests(unittest.TestCase):
    def test_ready_never_hands_out_more_calls_than_free_slots(self) -> None:
        with homes() as home:
            # Cap 3 with two units of one call and one other call running in this process: one slot left.
            home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 3\n")
            slots_table(home, running=[("deleg_a-1", os.getpid()), ("deleg_a-2", os.getpid()),
                                       ("deleg_b", os.getpid()), ("deleg_other", os.getpid() + 1)])
            result = call(action="define", run="feat", nodes=FEATURE)
        self.assertEqual(result["slots"], {"basis": "state_db", "cap": 3, "free": 1, "independent_completions": False,
                                           "running_calls": 2})
        self.assertEqual([c["nodes"] for c in result["calls"]], [["api"]])
        self.assertEqual(result["held_for_slots"], ["ui"])

    def test_an_unreadable_state_db_admits_one_call(self) -> None:
        with homes():
            result = call(action="define", run="feat", nodes=FEATURE)
        self.assertEqual(result["slots"]["basis"], "unread")
        self.assertEqual(len(result["calls"]), 1)

    def test_a_category_larger_than_the_cap_splits_into_calls(self) -> None:
        nodes = [node(f"n{index}", scope=(f"f{index}",)) for index in range(3)] + [
            node("verify", role="verify", depends_on=("n0", "n1", "n2"))]
        with homes() as home:
            home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 2\n")
            slots_table(home)
            result = call(action="define", run="feat", nodes=nodes)
        self.assertEqual([c["nodes"] for c in result["calls"]], [["n0", "n1"], ["n2"]])

    def test_the_cap_reads_config_then_environment_then_hermes_default(self) -> None:
        self.assertEqual(dag_tool._cap("4"), 4)
        with patch.dict(os.environ, {dag_tool.MAX_CONCURRENT_ENV: "6"}):
            self.assertEqual(dag_tool._cap(""), 6)
            self.assertEqual(dag_tool._cap("x"), 6)
        with patch.dict(os.environ, {dag_tool.MAX_CONCURRENT_ENV: ""}):
            self.assertEqual(dag_tool._cap(None), dag_tool.DEFAULT_MAX_CONCURRENT_CHILDREN)


class IdentityNodeTests(unittest.TestCase):
    """A node's optional ``identity`` rides the same dispatch machinery as categories."""

    @staticmethod
    def _identities(home, document: dict) -> None:
        routing = home.omh / "routing"
        routing.mkdir(parents=True, exist_ok=True)
        (routing / "identities.json").write_text(json.dumps(document), encoding="utf-8")

    DOCUMENT = {
        "schema_version": "omh_identity_profiles/v1",
        "identities": {
            "qa": {"prompt": "QA prompt body", "model_chain": [{"model_id": "m1"}, {"model_id": "m2"}]},
            "dev": {"prompt": "dev prompt", "model_chain": [{"model_id": "x"}]},
        },
    }

    def test_define_hands_out_both_origins_with_their_digests(self) -> None:
        with homes() as home:
            slots_table(home)
            self._identities(home, self.DOCUMENT)
            result = call(action="define", run="feat", nodes=[
                {**node("a", scope=("a.py",)), "identity": "custom:qa"},
                {**node("b", scope=("b.py",)), "identity": "builtin:builder"},
                node("c", scope=("c.py",)),
            ])
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            status = call(action="status", run="feat")
        self.assertEqual(result["status"], "ok", result)
        self.assertIsNotNone(record)
        calls = {row["nodes"][0]: row for row in result["calls"]}
        self.assertEqual(calls["a"]["identity"], "custom:qa")
        self.assertEqual(calls["a"]["route"]["identity"], "custom:qa")
        self.assertEqual(calls["a"]["route"]["attempt"], 0)
        self.assertEqual(calls["b"]["identity"], "builtin:builder")
        self.assertNotIn("identity", calls["c"])
        # Same category, different selection: grouped by identity as well.
        attempts = {item["id"]: item["attempts"][-1] for item in record["nodes"]}
        self.assertEqual(attempts["a"]["identity"], "custom:qa")
        self.assertTrue(attempts["a"]["identity_digest"])
        self.assertEqual(attempts["b"]["identity"], "builtin:builder")
        self.assertNotIn("identity", attempts["c"])
        rows = {row["id"]: row for row in status["nodes"]}
        self.assertEqual(rows["a"]["identity"], "custom:qa")
        self.assertNotIn("identity", rows["c"])

    def test_unqualified_or_unknown_selection_is_refused(self) -> None:
        for identity, reason in ((("qa", "invalid_identity"), ("custom:ghost", "identity_unavailable"),
                                 ("builtin:ghost", "identity_unavailable"), ("QA:LOUD", "invalid_identity"))):
            with self.subTest(identity=identity), homes() as home:
                slots_table(home)
                self._identities(home, self.DOCUMENT)
                result = call(action="define", run="feat", nodes=[{**node("a"), "identity": identity}])
            self.assertEqual((result["status"], result["reason"]), ("refused", reason), result)

    def test_each_node_retries_from_its_own_chain_position(self) -> None:
        with homes() as home:
            slots_table(home)
            self._identities(home, self.DOCUMENT)
            call(action="define", run="feat", nodes=[
                {**node("a", scope=("a.py",)), "identity": "custom:qa"},
                {**node("b", scope=("b.py",)), "identity": "custom:qa"},
                {**node("c", scope=("c.py",)), "identity": "custom:dev"},
            ])
            first = call(action="settle", run="feat", node="a", outcome="failed", provider_error=True)
            second = call(action="settle", run="feat", node="c", outcome="failed", provider_error=True)
        # a's retry continues its own chain at position 1 — never the position
        # another same-category node last used.
        (call_a,) = first["calls"]
        self.assertEqual((call_a["identity"], call_a["route"]["attempt"]), ("custom:qa", 1))
        # dev's chain has one entry: position 1 is exhausted, a typed refusal,
        # not a silent hop onto qa's lane or the category's. The node itself is
        # settled (`retry`) and the refusal is the next wave's, kept apart.
        self.assertEqual((second["status"], second["next_refused"]["reason"]),
                         ("ok", "identity_chain_exhausted"), second)
        self.assertEqual(second["settled"], {"node": "c", "outcome": "retry"})
        self.assertEqual(second.get("calls", []), [])

    def test_disabled_or_changed_selection_refuses_the_next_dispatch(self) -> None:
        for mutate, reason in (
            (lambda doc: doc["identities"]["qa"].update(enabled=False), "identity_unavailable"),
            (lambda doc: doc["identities"]["qa"].update(prompt="edited"), "identity_config_changed"),
        ):
            with self.subTest(reason=reason), homes() as home:
                slots_table(home)
                document = json.loads(json.dumps(self.DOCUMENT))
                self._identities(home, document)
                call(action="define", run="feat", nodes=[{**node("a"), "identity": "custom:qa"}])
                mutate(document)
                self._identities(home, document)
                result = call(action="settle", run="feat", node="a", outcome="failed", provider_error=True)
            # The settle itself is on disk; the next dispatch is refused beside it.
            self.assertEqual((result["status"], result["next_refused"]["reason"]), ("ok", reason), result)
            self.assertEqual(result.get("calls", []), [])

    def test_export_cannot_carry_a_selected_identity(self) -> None:
        nodes = [node("plan", category="unspecified-low", label="Plan the change"),
                 {**node("api", depends_on=("plan",), scope=("src/api.py",), owner="codex"),
                  "identity": "builtin:builder"}]
        with homes() as home:
            slots_table(home)
            choose(home, "codex")
            call(action="define", run="feat", nodes=nodes)
            handoff(home, "feat", "plan")
            call(action="settle", run="feat", node="plan", outcome="accepted")
            refused = call(action="export", run="feat", owner="codex")
        self.assertEqual((refused["status"], refused["reason"]),
                         ("refused", "identity_capability_unavailable"), refused)

    def test_a_spent_child_budget_cannot_substitute_the_parent(self) -> None:
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=True):
            oneshot_config(home, 3)
            document = json.loads(json.dumps(self.DOCUMENT))
            # Two chain entries so the provider-error retry has a position to take.
            document["identities"]["qa"]["model_chain"].append({"model_id": "m3"})
            self._identities(home, document)
            call(action="define", run="feat", nodes=[
                {**node("a", scope=("a.py",)), "identity": "custom:qa"},
                node("b", scope=("b.py",)), node("c", scope=("c.py",)),
            ])
            for node_id in ("a", "b", "c"):
                child_started(home, "feat", node_id)
            child_ended(home, "a")
            retried = call(action="settle", run="feat", node="a", outcome="failed", provider_error=True)
            for node_id in ("b", "c"):
                handoff(home, "feat", node_id)
                child_ended(home, node_id)
            call(action="settle", run="feat", node="b", outcome="accepted")
            left = call(action="settle", run="feat", node="c", outcome="accepted")
        # a's retry is held only while siblings run; once the child budget is
        # spent the parent cannot stand in for a selected prompt and policy.
        self.assertEqual(retried["held_for_slots"], ["a"])
        self.assertEqual((left["status"], left["next_refused"]["reason"]),
                         ("ok", "identity_capability_unavailable"), left)
        self.assertEqual(left.get("calls", []), [])

    def test_nodes_without_identity_keep_their_legacy_calls(self) -> None:
        # No identity configured at all: the same graph as before unifies.
        with homes() as home:
            slots_table(home)
            result = call(action="define", run="feat", nodes=FEATURE)
        self.assertEqual(result["status"], "ok", result)
        for row in result["calls"]:
            self.assertNotIn("identity", row)
            self.assertNotIn("attempt", row["route"])


class SettleTests(unittest.TestCase):
    def _run(self, home) -> None:
        slots_table(home)
        home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 10\n")
        call(action="define", run="feat", nodes=FEATURE)

    def test_accepted_needs_the_handoff_and_returns_what_is_ready_next(self) -> None:
        with homes() as home:
            self._run(home)
            child_started(home, "feat", "api")
            stop(home, "child-api", now=time.time())
            missing = call(action="settle", run="feat", node="api", outcome="accepted")
            handoff(home, "feat", "api")
            accepted = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(missing["reason"], "handoff_missing")
        self.assertEqual([c["nodes"] for c in accepted["calls"]], [["docs"]])
        self.assertEqual(accepted["counts"]["done"], 1)
        # Two nodes are out (ui, and docs just now) but no child of theirs runs yet: the line counts running children.
        self.assertEqual((accepted["counts"]["out"], accepted["counts"]["running"]), (2, 0))
        self.assertEqual(accepted["status_line"], "DAG feat · 1/4 done · 0 running")

    def test_a_child_hermes_reported_failed_is_never_accepted(self) -> None:
        with homes() as home:
            self._run(home)
            child_started(home, "feat", "api")
            handoff(home, "feat", "api")
            stop(home, "child-api", "failed", now=time.time())
            refused = call(action="settle", run="feat", node="api", outcome="accepted")
            blocked = call(action="settle", run="feat", node="api", outcome="blocked", reason="needs a key")
        self.assertEqual(refused["reason"], "child_reported_failure")
        self.assertEqual(blocked["status"], "ok")
        rows = {row["id"]: row for row in blocked["nodes"]}
        self.assertEqual(rows["api"]["state"], "blocked")
        self.assertEqual(rows["api"]["reason"], "needs a key")

    def test_a_failed_node_blocks_only_its_dependents(self) -> None:
        with homes() as home:
            self._run(home)
            result = call(action="settle", run="feat", node="api", outcome="failed", reason="tests red")
        rows = {row["id"]: row["state"] for row in result["nodes"]}
        self.assertEqual(rows, {"api": "failed", "ui": "handed_out", "docs": "held", "verify": "held"})
        self.assertEqual(result["calls"], [])

    def test_a_provider_error_gets_one_retry_on_the_fallback_route(self) -> None:
        with homes() as home:
            self._run(home)
            first = call(action="settle", run="feat", node="api", outcome="failed", provider_error=True)
            second = call(action="settle", run="feat", node="api", outcome="failed", provider_error=True)
        self.assertEqual(first["settled"], {"node": "api", "outcome": "retry"})
        self.assertEqual([(c["nodes"], c["route"]["action"]) for c in first["calls"]], [(["api"], "fallback")])
        self.assertEqual(second["settled"], {"node": "api", "outcome": "failed"})

    def test_a_node_not_out_is_not_settled(self) -> None:
        with homes() as home:
            self._run(home)
            result = call(action="settle", run="feat", node="docs", outcome="accepted")
        self.assertEqual(result["reason"], "node_not_out")


def hermes_isolation(isolation: object, local: object = True) -> patch_modules:
    """Hermes' `tools.delegate_tool._get_worktree_isolation` and `tools.subagent_worktree.local_backend_active`.

    Each answers its value, or raises it when it is an exception.
    """
    def answer(value: object):
        def read() -> object:
            if isinstance(value, Exception):
                raise value
            return value
        return read

    delegate = SimpleNamespace(_get_worktree_isolation=answer(isolation))
    worktree = SimpleNamespace(local_backend_active=answer(local))
    return patch_modules({"tools": SimpleNamespace(delegate_tool=delegate, subagent_worktree=worktree),
                          "tools.delegate_tool": delegate, "tools.subagent_worktree": worktree})


def no_hermes_isolation() -> patch_modules:
    """Hermes' isolation getters cannot be imported: the config file is read."""
    return patch_modules({"tools.delegate_tool": None, "tools.subagent_worktree": None})


class WorktreeIsolationTests(unittest.TestCase):
    """Hermes' `delegation.worktree_isolation` gives each child a worktree of its own from the parent's HEAD.

    A dependent or the verify node would then start without the earlier nodes' edits, so a run is never defined
    with it on, and a run defined before it was turned on hands out no call while it is on.
    """

    def _config(self, home, text: bytes | str) -> None:
        path = home.hermes / "config.yaml"
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")

    def test_the_config_is_read_as_hermes_reads_it_with_bool(self) -> None:
        """Hermes does `bool(cfg.get("worktree_isolation", False))` over PyYAML: every value but a false one is on."""
        on = {
            "true": "  worktree_isolation: true\n", "True": "  worktree_isolation: True\n",
            "yes": "  worktree_isolation: yes\n", "ON": "  worktree_isolation: ON\n",
            "one": "  worktree_isolation: 1\n", "commented": "  worktree_isolation: true  # one tree each\n",
            "quoted false": "  worktree_isolation: 'false'\n", "quoted no": '  worktree_isolation: "no"\n',
            "quoted zero": "  worktree_isolation: '0'\n", "y": "  worktree_isolation: y\n",
            "enabled": "  worktree_isolation: enabled\n", "float one": "  worktree_isolation: 1.0\n",
            "quoted hash": "  worktree_isolation: 'tr#ue'\n", "env": "  worktree_isolation: ${DAG_ISOLATION}\n",
            "list": "  worktree_isolation: [true]\n", "anchor": "  worktree_isolation: &on true\n",
            "block scalar": "  worktree_isolation: |\n    false\n",
            "quoted key": '  "worktree_isolation": true\n',
        }
        off = {
            "false": "  worktree_isolation: false\n", "False": "  worktree_isolation: False\n",
            "NO": "  worktree_isolation: NO\n", "Off": "  worktree_isolation: Off\n",
            "zero": "  worktree_isolation: 0\n", "float zero": "  worktree_isolation: 0.0\n",
            "minus zero": "  worktree_isolation: -0\n", "hex zero": "  worktree_isolation: 0x0\n",
            "null": "  worktree_isolation: null\n", "tilde": "  worktree_isolation: ~\n",
            "empty": "  worktree_isolation:\n", "quoted empty": "  worktree_isolation: ''\n",
            "empty list": "  worktree_isolation: []\n", "absent": "  max_concurrent_children: 3\n",
        }
        with no_hermes_isolation():
            for expected, cases in ((True, on), (False, off)):
                for name, line in cases.items():
                    with self.subTest(value=name), homes() as home:
                        self._config(home, "delegation:\n" + line)
                        self.assertIs(dag_tool.worktree_isolation_on(home.hermes), expected)
            for name, text in (("inline mapping", "delegation: {worktree_isolation: true}\n"),
                               ("other section", "terminal:\n  worktree_isolation: true\n"),
                               ("no config", None)):
                with self.subTest(value=name), homes() as home:
                    if text is not None:
                        self._config(home, text)
                    self.assertIs(dag_tool.worktree_isolation_on(home.hermes), name == "inline mapping")

    def test_define_is_refused_while_isolation_is_on_and_keeps_no_record(self) -> None:
        with homes() as home, no_hermes_isolation():
            slots_table(home)
            self._config(home, "delegation:\n  max_concurrent_children: 3\n  worktree_isolation: 'false'\n")
            result = call(action="define", run="feat", nodes=FEATURE)
            self.assertIsNone(dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat")))
        self.assertEqual((result["status"], result["reason"]), ("refused", "worktree_isolation_on"), result)
        self.assertEqual(result["say"], dag_tool.WORKTREE_ISOLATION_REFUSED)
        self.assertIn("`hermes config set delegation.worktree_isolation false`", result["say"])

    def test_hermes_own_answer_is_preferred_over_the_config_file(self) -> None:
        cases = (
            ("hermes on, file off", True, True, "false", "refused"),
            ("hermes off, file on", False, True, "true", "ok"),
            ("hermes on, terminal not local", True, False, "true", "ok"),
            ("hermes getter raised, file on", RuntimeError("moved"), True, "true", "refused"),
            ("hermes getter raised, file off", RuntimeError("moved"), True, "false", "ok"),
        )
        for name, isolation, local, value, status in cases:
            with self.subTest(case=name), homes() as home, hermes_isolation(isolation, local):
                slots_table(home)
                self._config(home, f"delegation:\n  worktree_isolation: {value}\n")
                result = call(action="define", run="feat", nodes=FEATURE)
                self.assertEqual(result["status"], status, result)

    def test_isolation_off_or_absent_defines_as_before(self) -> None:
        configs: dict[str, str | None] = {
            "absent": None,
            "false": "delegation:\n  worktree_isolation: false\n",
            "off": "delegation:\n  worktree_isolation: off\n",
            "zero": "delegation:\n  worktree_isolation: 0\n",
            "other_section": "terminal:\n  worktree_isolation: true\n",
        }
        expected = None
        for name, text in configs.items():
            with self.subTest(config=name), homes() as home, no_hermes_isolation():
                slots_table(home)
                if text is not None:
                    self._config(home, text)
                result = call(action="define", run="feat", nodes=FEATURE)
                self.assertEqual(result["status"], "ok", result)
                self.assertNotIn("worktree_isolation", result.get("say", ""))
                shape = ([c["nodes"] for c in result["calls"]], result.get("say", ""), result["state"])
                expected = expected or shape
                self.assertEqual(shape, expected)

    def test_an_unreadable_config_counts_as_off_and_define_answers_as_before(self) -> None:
        """Fail-open only on a read failure: the guard says off, and define answers as it did without the guard."""
        for name in ("not_utf8", "directory"):
            answers = []
            for guarded in (True, False):
                with self.subTest(config=name, guarded=guarded), homes() as home, no_hermes_isolation():
                    slots_table(home)
                    if name == "directory":
                        (home.hermes / "config.yaml").mkdir()
                    else:
                        self._config(home, b"delegation:\n  worktree_isolation: true\n  note: \xff\xfe\n")
                    self.assertFalse(dag_tool.worktree_isolation_on(home.hermes))
                    with nullcontext() if guarded else patch.object(dag_tool, "worktree_isolation_on",
                                                                    return_value=False):
                        answers.append(call(action="define", run="feat", nodes=FEATURE))
            self.assertEqual(answers[0], answers[1])
            self.assertNotEqual(answers[0].get("reason"), "worktree_isolation_on")

    @unittest.skipUnless(SANDBOX_SHELL, SANDBOX_SKIP)
    def test_a_docker_or_ssh_terminal_skips_the_guard_and_says_only_the_terminal_step(self) -> None:
        """Hermes skips isolation on a terminal that is not local, so the run is defined and only TERMINAL_FIRST shows."""
        with homes() as home, Terminal("docker", None).modules():
            slots_table(home)
            self._config(home, "delegation:\n  worktree_isolation: true\n")
            result = call(action="define", run="feat", nodes=FEATURE)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["calls"], [])
        self.assertIn(dag_tool.TERMINAL_FIRST.format(backend="docker"), result["say"])
        self.assertNotIn("worktree_isolation", result["say"])

    def test_a_run_defined_before_isolation_hands_out_nothing_while_it_is_on(self) -> None:
        with homes() as home, no_hermes_isolation():
            slots_table(home)
            self._config(home, "delegation:\n  max_concurrent_children: 10\n")
            call(action="define", run="feat", nodes=FEATURE)
            child_started(home, "feat", "api")
            handoff(home, "feat", "api")
            stop(home, "child-api", now=time.time())
            quiet = call(action="status", run="feat")
            self._config(home, "delegation:\n  max_concurrent_children: 10\n  worktree_isolation: true\n")
            settled = call(action="settle", run="feat", node="api", outcome="accepted")
            ready = call(action="ready", run="feat")
            status = call(action="status", run="feat")
            self._config(home, "delegation:\n  max_concurrent_children: 10\n  worktree_isolation: false\n")
            after = call(action="ready", run="feat")
        # The outcome is still recorded; only the next node does not go out, and status names why.
        self.assertEqual(settled["settled"], {"node": "api", "outcome": "accepted"})
        self.assertEqual(settled["counts"]["done"], 1)
        self.assertEqual(settled["calls"], [])
        self.assertTrue(settled["say"].endswith(dag_tool.WORKTREE_ISOLATION_HELD), settled["say"])
        self.assertNotIn("held_for_slots", settled)
        self.assertEqual(ready["calls"], [])
        self.assertIn(dag_tool.WORKTREE_ISOLATION_HELD, ready["say"])
        self.assertEqual(status["say"], dag_tool.WORKTREE_ISOLATION_HELD)
        self.assertNotIn("worktree_isolation", quiet.get("say", ""))
        self.assertEqual([c["nodes"] for c in after["calls"]], [["docs"]])
        self.assertNotIn("worktree_isolation", after.get("say", ""))

    def test_the_setting_is_read_without_writing_the_config(self) -> None:
        text = "delegation:\n  worktree_isolation: yes\n"
        with homes() as home, no_hermes_isolation():
            self._config(home, text)
            before = (home.hermes / "config.yaml").stat()
            self.assertTrue(dag_tool.worktree_isolation_on(home.hermes))
            call(action="define", run="feat", nodes=FEATURE)
            after = (home.hermes / "config.yaml").stat()
            self.assertEqual((home.hermes / "config.yaml").read_text(encoding="utf-8"), text)
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))


FILE_ANSWER = {"output": "OMH_HANDOFF_FILE\n", "returncode": 0}
# A terminal whose home does not qualify: the run keeps this host's handoff path, as before the backend was read.
HOME_UNUSABLE = {"output": "OMH_BACKEND_HOME_UNUSABLE\n", "returncode": 0}
INTERRUPTED = {"output": "[Command interrupted]", "returncode": 130, "hermes_interrupted": True}


class RemoteBackendTests(unittest.TestCase):
    """On a Docker or SSH terminal a child's `write_file` lands in that backend, so `settle` reads its handoff there.

    Hermes' modules are the ones `omh_dag` imports at call time (`Terminal`),
    and the backend is a directory a real `sh` reads (`Sandbox`).
    """

    def _returned(self, home) -> None:
        """The run defined under whatever terminal is patched, and node api's child (`sa-api`) back."""
        slots_table(home)
        call(action="define", run="feat", nodes=FEATURE)
        child_started(home, "feat", "api")
        stop(home, "child-api", now=time.time())

    def _settle(self) -> dict:
        return call(action="settle", run="feat", node="api", outcome="accepted")

    def test_define_records_a_docker_or_ssh_backend_and_nothing_else(self) -> None:
        """Mutation: record every backend, skip `TERMINAL_ENV`, or let the variable beat Hermes' own resolver."""
        cases = [
            ("docker", None, "docker"), ("ssh", None, "ssh"), (" SSH ", None, "ssh"),
            ("local", "docker", None),  # Hermes' resolver, which reads the profile, wins over the variable
            ("modal", None, None), ("", None, None),
            (None, None, None),  # not Hermes, and the variable unset
            (None, "ssh", "ssh"), (None, "local", None),
            (ValueError("TERMINAL_DOCKER_VOLUMES is not valid JSON"), "docker", "docker"),
            (KeyError("env_type"), None, None),
        ]
        for backend, variable, recorded in cases:
            with self.subTest(backend=backend, variable=variable), homes() as home, terminal_env(variable), (
                    Terminal(backend).modules() if backend is not None else nullcontext()):
                call(action="define", run="feat", nodes=FEATURE)
                record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
                self.assertEqual(record.get("backend"), recorded, record)
                self.assertEqual("backend" in record, recorded is not None)

    @unittest.skipUnless(SANDBOX_SHELL, SANDBOX_SKIP)
    def test_a_handoff_inside_the_terminal_is_read_there_under_the_host_checks_rule(self) -> None:
        """Mutation: follow a link, take a directory, read the host, ask with the parent's task id, or hand out ~."""
        with homes() as home, terminal_env():
            self._returned(home)
            host_refusal = self._settle()  # the same run on a local terminal: the file missing on the host
        self.assertEqual(host_refusal["reason"], "handoff_missing")
        for backend in dag_tool.REMOTE_BACKENDS:
            with self.subTest(backend=backend), homes() as home, terminal_env(), TemporaryDirectory() as root:
                sandbox = Sandbox(Path(root))
                terminal = Terminal(backend, sandbox)
                with terminal.modules():
                    slots_table(home)
                    defined = call(action="define", run="feat", nodes=FEATURE)
                    child_started(home, "feat", "api")
                    stop(home, "child-api", now=time.time())
                    record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
                    told = dag_run.node_handoff(record, home.omh, "api")
                    inside = sandbox.path(Path(told))
                    missing = self._settle()
                    inside.mkdir(parents=True)
                    directory = self._settle()
                    inside.rmdir()
                    inside.with_name("elsewhere.md").write_text("done", encoding="utf-8")
                    inside.symlink_to(inside.with_name("elsewhere.md"))
                    link = self._settle()
                    inside.unlink()
                    inside.write_text("done", encoding="utf-8")
                    accepted = self._settle()
                    on_host = dag_run.handoff_path(home.omh, PARENT, "feat", "api").exists()
                # The root is the terminal user's own home, pinned on the run, and each child is told a path under it.
                self.assertEqual(record["handoff_root"], "/sandbox-home/dev/.omh/dag")
                self.assertTrue(told.startswith("/sandbox-home/dev/.omh/dag/"), told)
                self.assertIn(f"write your report to {told}:", defined["calls"][0]["tasks"][0]["context"])
                self.assertEqual([missing, directory, link], [host_refusal] * 3)
                self.assertEqual(accepted["status"], "ok", accepted)
                self.assertEqual(accepted["settled"], {"node": "api", "outcome": "accepted"})
                row = next(item for item in accepted["nodes"] if item["id"] == "api")
                self.assertEqual(row["state"], "accepted")
                self.assertNotIn("handoff_checked", row)
                self.assertIn("Workspace unobserved (remote_backend)", accepted["say"])
                self.assertFalse(on_host)  # read only inside the terminal
                # The home once through the parent's task id; then each read with the child's own task id, which
                # Hermes resolves to the environment it wrote in: one bounded command each, with no cwd (the shared
                # shell stays where it was), and never through the backend's own `execute`, which on Docker
                # restarts or recreates a container that went away.
                self.assertEqual(terminal.asked, ["default"] + ["sa-api"] * 4)
                self.assertEqual({(cwd, timeout) for _command, cwd, timeout in sandbox.calls},
                                 {("", dag_tool.BACKEND_READ_SECONDS)})
                self.assertEqual((len(sandbox.calls), sandbox.recovered), (5, 0))

    @unittest.skipUnless(SANDBOX_SHELL, SANDBOX_SKIP)
    def test_a_home_another_user_can_write_keeps_this_hosts_path(self) -> None:
        """Mutation: take any home, judge a linked home by the link, or let a `$HOME` with a space through."""
        cases = {"0777": {"mode": 0o777}, "0770": {"mode": 0o770}, "1777": {"mode": 0o1777},
                 "link to 1777": {"mode": 0o1777, "target": "/shared/scratch"},
                 "trailing space": {"home": "/sandbox-home/dev "},
                 # The login shell's snapshot can override `find`; a find that prints nothing must not pass a home.
                 "0775, find a function": {"mode": 0o775, "prelude": "find() { :; }\n"},
                 "0775, find an alias": {"mode": 0o775, "prelude": "shopt -s expand_aliases\nalias find=true\n"}}
        for name, made in cases.items():
            with self.subTest(home=name), homes() as home, terminal_env(), TemporaryDirectory() as root:
                sandbox = Sandbox(Path(root), **made)
                with Terminal("ssh", sandbox).modules():
                    self._returned(home)
                    record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
                    host = dag_run.handoff_path(home.omh, PARENT, "feat", "api")
                    sandbox.path(host).parent.mkdir(parents=True)
                    sandbox.path(host).write_text("done", encoding="utf-8")  # written in the terminal, at the host path
                    accepted = self._settle()
            self.assertEqual(record["handoff_root"], "")
            self.assertEqual(dag_run.node_handoff(record, home.omh, "api"), str(host))
            self.assertEqual(accepted["settled"], {"node": "api", "outcome": "accepted"})
        # The same overrides leave a home only its user can write qualifying: the check runs the real `find`.
        for prelude in ("find() { :; }\n", "shopt -s expand_aliases\nalias find=true\n"):
            with self.subTest(prelude=prelude), homes() as home, terminal_env(), TemporaryDirectory() as root, \
                    Terminal("ssh", Sandbox(Path(root), prelude=prelude)).modules():
                call(action="define", run="feat", nodes=FEATURE)
                pinned = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))["handoff_root"]
            self.assertEqual(pinned, "/sandbox-home/dev/.omh/dag")
        # A home that is a link to a directory only its user can write is pinned as that directory.
        with homes() as home, terminal_env(), TemporaryDirectory() as root, Terminal(
                "docker", Sandbox(Path(root), target="/data/users/dev")).modules():
            call(action="define", run="feat", nodes=FEATURE)
            pinned = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))["handoff_root"]
        self.assertEqual(pinned, "/data/users/dev/.omh/dag")

    def test_a_home_that_does_not_qualify_keeps_this_hosts_path(self) -> None:
        """Mutation: take a home in a shared temp directory, at a relative path, with odd characters, or `/`."""
        for line in ("OMH_BACKEND_HOME=/", "OMH_BACKEND_HOME=/tmp/dev", "OMH_BACKEND_HOME=/var/tmp",
                     "OMH_BACKEND_HOME=/home/a b", "OMH_BACKEND_HOME=/home/../etc", "OMH_BACKEND_HOME=home/dev",
                     "OMH_BACKEND_HOME=/home/dev/", "OMH_BACKEND_HOME=/home/$(id)", "OMH_BACKEND_HOME_UNUSABLE",
                     "OMH_BACKEND_HOME=", "OMH_BACKEND_HOME=/home/dev ", " OMH_BACKEND_HOME=/home/dev",
                     # Two home lines (a $HOME with a newline in it): neither is taken.
                     "OMH_BACKEND_HOME=/home/dev\nOMH_BACKEND_HOME=/home/other"):
            with self.subTest(line=line), homes() as home, terminal_env(), Terminal(
                    "docker", Answers({"output": line + "\n", "returncode": 0})).modules():
                defined = call(action="define", run="feat", nodes=FEATURE)
                record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
                # This host's path as the tool builds it: from the OMH home it resolves (on Windows, the long name).
                host = dag_run.handoff_path(runtime_paths.default_omh_home(), PARENT, "feat", "api")
            self.assertEqual(record["handoff_root"], "")
            self.assertIn(f"write your report to {host}:", defined["calls"][0]["tasks"][0]["context"])
        with homes() as home, terminal_env(), Terminal(
                "docker", Answers({"output": "\x1b]0;t\x07OMH_BACKEND_HOME=/home/dev.ops@corp.example\n", "returncode": 0})
        ).modules():
            call(action="define", run="feat", nodes=FEATURE)
            pinned = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))["handoff_root"]
        self.assertEqual(pinned, "/home/dev.ops@corp.example/.omh/dag")

    def test_with_no_terminal_up_nothing_goes_out_until_one_is(self) -> None:
        """Mutation: hand out the host path, start an environment, or say it again once the root is pinned.

        The instruction comes with every result that holds the calls for it,
        the same short text each time, and never once the root is pinned, even
        after the environment went away again.
        """
        answers = Answers({"output": "OMH_BACKEND_HOME=/home/dev\n", "returncode": 0})
        terminal = Terminal("ssh", None)
        instruction = dag_tool.TERMINAL_FIRST.format(backend="ssh")
        retry = dag_tool.TERMINAL_INTERRUPTED.format(backend="ssh")
        with homes() as home, terminal_env(), terminal.modules():
            slots_table(home)
            results = [call(action="define", run="feat", nodes=FEATURE)]
            results.append(call(action="ready", run="feat"))
            results.append(call(action="status", run="feat"))
            terminal.environment = Answers(INTERRUPTED)  # a read the parent's interrupt stopped
            results.append(call(action="ready", run="feat"))
            held_record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            terminal.environment = answers
            results.append(call(action="ready", run="feat"))
            terminal.environment = None  # reaped again: the pinned root stays
            results.append(call(action="ready", run="feat"))
            child_started(home, "feat", "api")
            stop(home, "child-api", now=time.time())
            results.append(self._settle())
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        define, ready, status, interrupted, resolved, later, settled = results
        for held in (define, ready):
            self.assertEqual((held["status"], held["calls"], held["say"]), ("ok", [], instruction))
        self.assertIn("In this same turn", instruction)
        # An interrupted read says so, not that no terminal is up.
        self.assertEqual((interrupted["calls"], interrupted["say"]), ([], retry))
        self.assertNotIn("say", status)
        self.assertNotIn("handoff_root", held_record)
        self.assertEqual([c["nodes"] for c in resolved["calls"]], [["api"], ["ui"]])
        self.assertIn("/home/dev/.omh/dag/", resolved["calls"][0]["tasks"][0]["context"])
        self.assertEqual(record["handoff_root"], "/home/dev/.omh/dag")
        self.assertEqual(sum(instruction in str(result.get("say", "")) for result in results), 2)
        self.assertEqual(later["calls"], [])
        # The pinned root no longer answers: the node is accepted with its handoff not checked, never refused.
        self.assertEqual(settled["settled"], {"node": "api", "outcome": "accepted"})
        row = next(item for item in settled["nodes"] if item["id"] == "api")
        self.assertEqual((row["handoff_checked"], row["handoff_unread"]), (False, "environment_gone"))
        self.assertEqual(terminal.asked, ["default"] * 4 + ["sa-api"])

    def test_an_unreadable_terminal_accepts_the_node_with_its_handoff_not_checked(self) -> None:
        """Mutation: refuse instead, treat a shell that printed no verdict as a missing file, or drop the reason."""
        cases = {
            "environment_gone": ("docker", None, True),
            "no_read_path": ("ssh", Answers(FILE_ANSWER), False),
            "no_read_path ": ("docker", RuntimeError("environment registry moved"), True),
            "backend_unanswered": ("ssh", Answers(ConnectionError("ssh: connect to host port 22")), True),
            "backend_unanswered ": ("docker", Answers({"output": "[Command timed out after 10s]", "returncode": 124}),
                                    True),
            "backend_unanswered  ": ("docker", Answers(None), True),
            # A gone container: the base `execute` gets Docker's error back, prints no verdict, and recovers nothing.
            "backend_unanswered   ": ("docker", Answers({"output": "Error response from daemon: No such container: 4f2a",
                                                         "returncode": 1}), True),
            # A line that only quotes a verdict is none.
            "backend_unanswered    ": ("ssh", Answers({"output": "echo OMH_HANDOFF_NONE; fi\n", "returncode": 0}), True),
            # An environment that is no `BaseEnvironment` (a backend Hermes adds later) is not read.
            "no_read_path  ": ("docker", SimpleNamespace(execute=lambda *args, **kwargs: FILE_ANSWER), True),
        }
        for reason, (backend, environment, lifecycle) in cases.items():
            # Defined while the terminal answers with a home that does not qualify: this host's path, read there first.
            terminal = Terminal(backend, Answers(HOME_UNUSABLE), lifecycle=lifecycle)
            with self.subTest(reason=reason), homes() as home, terminal_env(), terminal.modules():
                self._returned(home)
                terminal.environment = environment
                settled = self._settle()
                status = call(action="status", run="feat")
                attempt = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))["nodes"][0]["attempts"][-1]
            self.assertEqual(settled["status"], "ok", settled)
            self.assertEqual(settled["settled"], {"node": "api", "outcome": "accepted"})
            self.assertIn("its handoff was not checked", settled["say"])
            self.assertIn(f"({reason.strip()})", settled["say"])
            for result in (settled, status):
                row = next(item for item in result["nodes"] if item["id"] == "api")
                self.assertEqual((row["state"], row["handoff_checked"], row["handoff_unread"]),
                                 ("accepted", False, reason.strip()))
            self.assertEqual((attempt["handoff_checked"], attempt["handoff_unread"]), (False, reason.strip()))
            # Accepted counts: the node after it is handed out, and the run's status line counts the node too.
            self.assertEqual([c["nodes"] for c in settled["calls"]], [["docs"]])
            self.assertEqual(settled["status_line"], "DAG feat · 1/4 done · 0 running · 1 handoff not checked")
            if isinstance(environment, Base):
                self.assertEqual(environment.recovered, 0)

    def test_an_interrupted_read_settles_nothing(self) -> None:
        """Mutation: take an interrupted read for no answer, so the parent's stop becomes an unchecked accept."""
        terminal = Terminal("docker", Answers(HOME_UNUSABLE))
        with homes() as home, terminal_env(), terminal.modules():
            self._returned(home)
            before = dag_run.record_path(home.omh, PARENT, "feat").read_bytes()
            terminal.environment = Answers(INTERRUPTED)
            interrupted = self._settle()
            after = dag_run.record_path(home.omh, PARENT, "feat").read_bytes()
            terminal.environment = Answers(FILE_ANSWER)
            again = self._settle()
        self.assertEqual((interrupted["status"], interrupted["reason"]), ("refused", "settle_interrupted"))
        self.assertEqual(after, before)
        self.assertEqual(again["settled"], {"node": "api", "outcome": "accepted"})
        self.assertNotIn("handoff_checked", next(row for row in again["nodes"] if row["id"] == "api"))

    def test_a_verdict_a_terminal_escape_is_glued_to_is_still_read(self) -> None:
        """Mutation: compare lines as printed, so an OSC or a fence leak turns a missing file into an unchecked accept."""
        leaks = ["\x1b]133;D;0\x07OMH_HANDOFF_NONE\r\n", "OMH_HANDOFF_NONE\x1b]0;title\x1b\\\n",
                 "'\x07__HERMES_FENCE_a1b2__\x07'OMH_HANDOFF_LINK\n", "\x1b[0mOMH_HANDOFF_NONE\x1b[32m\x07\n"]
        for leak in leaks:
            with self.subTest(leak=leak), homes() as home, terminal_env(), \
                    Terminal("docker", Answers({"output": leak, "returncode": 0})).modules():
                self._returned(home)
                refused = self._settle()
            self.assertEqual(refused["reason"], "handoff_missing")
        with homes() as home, terminal_env(), Terminal("ssh", Answers(
                {"output": "\x1b]133;C\x07OMH_HANDOFF_FILE\x1b]133;D;0\x07\n", "returncode": 0})).modules():
            self._returned(home)
            accepted = self._settle()
        self.assertEqual(accepted["settled"], {"node": "api", "outcome": "accepted"})
        self.assertNotIn("handoff_checked", next(row for row in accepted["nodes"] if row["id"] == "api"))

    def test_a_settle_refused_for_any_other_reason_asks_no_terminal(self) -> None:
        """Mutation: read the backend before `settle`'s own checks, or the reason after it on a remote run."""
        refusals = {}
        answers = Answers(FILE_ANSWER)
        terminal = Terminal("docker", answers)
        with homes() as home, terminal_env(), terminal.modules():
            self._returned(home)
            asked, sent = list(terminal.asked), list(answers.calls)  # the home, read once at define
            refusals["unknown_node"] = call(action="settle", run="feat", node="ghost", outcome="accepted")
            refusals["node_not_out"] = call(action="settle", run="feat", node="docs", outcome="accepted")
            refusals["invalid_reason"] = call(action="settle", run="feat", node="api", outcome="accepted",
                                              reason="x" * (dag_run.MAX_REASON_CHARS + 1))
            start(home, "child-ui", "sa-ui", "Node ui [dag:feat/ui]", now=time.time())
            stop(home, "child-ui", "failed", now=time.time())
            refusals["child_reported_failure"] = call(action="settle", run="feat", node="ui", outcome="accepted")
            call(action="cancel", run="feat")
            refusals["run_cancelled"] = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual({reason: result.get("reason") for reason, result in refusals.items()},
                         {reason: reason for reason in refusals})
        self.assertEqual((asked, len(sent)), (["default"], 1))
        self.assertEqual((terminal.asked, len(answers.calls), answers.recovered), (asked, 1, 0))
        # A local run keeps main's order: a missing handoff is said before a bad reason.
        with homes() as home, terminal_env():
            self._returned(home)
            local = call(action="settle", run="feat", node="api", outcome="accepted",
                         reason="x" * (dag_run.MAX_REASON_CHARS + 1))
        self.assertEqual(local["reason"], "handoff_missing")

    def test_a_local_or_unread_backend_keeps_the_host_check_and_asks_no_terminal(self) -> None:
        """Mutation: read the backend for a run with no recorded backend, before the host, or for failed."""
        for terminal in (Terminal("local", Answers(FILE_ANSWER)), Terminal("modal", Answers(FILE_ANSWER)), None):
            with self.subTest(backend=terminal and terminal.backend), homes() as home, terminal_env(), (
                    terminal.modules() if terminal else nullcontext()):
                self._returned(home)
                refused = self._settle()
            self.assertEqual(refused["reason"], "handoff_missing")
            if terminal:
                self.assertEqual(terminal.asked, [])
        # Defined before Hermes could be read: the run keeps the host check after the terminal turns readable.
        answers = Answers(FILE_ANSWER)
        with homes() as home, terminal_env():
            self._returned(home)
            with Terminal("docker", answers).modules():
                refused = self._settle()
        self.assertEqual((refused["reason"], answers.calls), ("handoff_missing", []))
        # On this host's path a handoff the host has (a mounted OMH home) is enough, and a failed node asks nothing.
        docker = Terminal("docker", Answers(HOME_UNUSABLE))
        with homes() as home, terminal_env(), docker.modules():
            self._returned(home)
            failed = call(action="settle", run="feat", node="ui", outcome="failed", reason="tests red")
            handoff(home, "feat", "api")
            accepted = self._settle()
        self.assertEqual((failed["status"], accepted["status"], docker.asked), ("ok", "ok", ["default"]))

    def test_local_unset_and_unimportable_write_the_same_bytes(self) -> None:
        """Every way the host check stays: the same results and the same record, byte for byte."""
        def run(terminal: Terminal | None) -> tuple[list[str], bytes]:
            with homes() as home, terminal_env(), (terminal.modules() if terminal else nullcontext()), \
                    patch.object(dag_tool.time, "time", return_value=1_800_000_000.0):
                slots_table(home)
                said = [dag_tool.omh_dag_handler({"action": "define", "run": "feat", "nodes": FEATURE},
                                                 session_id=PARENT)]
                child_started(home, "feat", "api", now=1_800_000_000.0)
                stop(home, "child-api", now=1_800_000_000.0)
                said.append(dag_tool.omh_dag_handler(
                    {"action": "settle", "run": "feat", "node": "api", "outcome": "accepted"}, session_id=PARENT))
                handoff(home, "feat", "api")
                for arguments in ({"action": "settle", "run": "feat", "node": "api", "outcome": "accepted"},
                                  {"action": "settle", "run": "feat", "node": "ui", "outcome": "failed"},
                                  {"action": "status", "run": "feat"}):
                    said.append(dag_tool.omh_dag_handler(arguments, session_id=PARENT))
                record = dag_run.record_path(home.omh, PARENT, "feat").read_bytes()
                # Each run has its own temp home: the paths it names, as given, resolved (on Windows, the long name)
                # and JSON-escaped (a result is JSON), are written as one placeholder.
                roots = {str(home.omh.parent), os.path.realpath(home.omh.parent),
                         str(runtime_paths.default_omh_home().parent)}
            forms = sorted({form for root in roots for form in (json.dumps(root)[1:-1], root)}, key=len, reverse=True)
            for form in forms:
                said = [text.replace(form, "<home>") for text in said]
            return said, record

        unset = run(None)
        self.assertIn("handoff_missing", unset[0][1])
        for terminal in (Terminal("local", Answers(FILE_ANSWER)), Terminal(ValueError("bad config")),
                         Terminal(""), Terminal("modal", Answers(FILE_ANSWER))):
            with self.subTest(backend=terminal.backend):
                self.assertEqual(run(terminal), unset)


class RepairTests(unittest.TestCase):
    """The goal loop: repair nodes stand in for a failed node, at most two cycles for each."""

    def _failed_verify(self, home) -> None:
        slots_table(home)
        call(action="define", run="feat", nodes=[node("api", scope=("a.py",)), node("verify", role="verify", depends_on=("api",))])
        handoff(home, "feat", "api")
        call(action="settle", run="feat", node="api", outcome="accepted")
        call(action="settle", run="feat", node="verify", outcome="failed", reason="2 tests red")

    def test_repair_nodes_resolve_the_failed_node(self) -> None:
        with homes() as home:
            self._failed_verify(home)
            repaired = call(action="repair", run="feat", node="verify", nodes=[
                node("fix", scope=("a.py",), depends_on=("api",)), node("verify2", role="verify", depends_on=("fix",))])
            handoff(home, "feat", "fix")
            call(action="settle", run="feat", node="fix", outcome="accepted")
            handoff(home, "feat", "verify2")
            fixed = call(action="settle", run="feat", node="verify2", outcome="accepted")
            # A failed verification runs again once its repair is in; only that run satisfies it.
            handoff(home, "feat", "verify")
            done = call(action="settle", run="feat", node="verify", outcome="accepted")
        self.assertEqual([c["nodes"] for c in fixed["calls"]], [["verify"]])
        self.assertEqual(repaired["settled"]["repair_nodes"], ["fix", "verify2"])
        # No chat post was ever recorded (a TUI session): the line names no added node, the drawing shows them.
        self.assertNotIn("added", repaired["status_line"])
        self.assertEqual([c["nodes"] for c in repaired["calls"]], [["fix"]])
        self.assertEqual(done["state"], "done")
        self.assertEqual({row["id"]: row["state"] for row in done["nodes"]}["verify"], "accepted")

    def test_repair_takes_a_read_only_node_and_refuses_one_with_a_scope(self) -> None:
        with homes() as home:
            self._failed_verify(home)
            refused = call(action="repair", run="feat", node="verify", nodes=[
                {**node("look", role="review", depends_on=("api",), scope=("a.py",)), "read_only": True}])
            repaired = call(action="repair", run="feat", node="verify", nodes=[
                {**node("look", role="review", depends_on=("api",), label="Review the fix"), "read_only": True}])
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual((refused["status"], refused["reason"]), ("refused", "read_only_with_write_scope"), refused)
        self.assertEqual(repaired["status"], "ok", repaired)
        self.assertIs({n["id"]: n for n in record["nodes"]}["look"]["read_only"], True)

    def test_two_cycles_then_the_run_stops_and_reports(self) -> None:
        with homes() as home:
            self._failed_verify(home)
            call(action="repair", run="feat", node="verify", nodes=[node("v2", depends_on=("api",))])
            first = call(action="settle", run="feat", node="v2", outcome="failed")
            call(action="repair", run="feat", node="v2", nodes=[node("v3", depends_on=("api",))])
            second = call(action="settle", run="feat", node="v3", outcome="failed")
            third = call(action="repair", run="feat", node="v3", nodes=[node("v4", depends_on=("api",))])
        self.assertEqual(first["state"], "needs_repair")
        self.assertEqual(second["state"], "stopped")
        # The original node and its latest repair are both still open.
        self.assertEqual(second["open"], ["verify", "v3"])
        self.assertEqual(third["reason"], "repair_limit_reached")
        superseded = {row["id"]: row["state"] for row in second["nodes"]}
        self.assertEqual(superseded["v2"], "superseded")

    def test_new_repair_waits_for_a_running_sibling_and_cancel_still_names_it(self) -> None:
        for cancel in (True, False):
            with self.subTest(cancel=cancel), homes() as home:
                slots_table(home)
                call(action="define", run="feat", nodes=[
                    node("api", scope=("api.py",)), node("check", role="verify", depends_on=("api",))])
                call(action="settle", run="feat", node="api", outcome="failed")
                call(action="repair", run="feat", node="api", nodes=[
                    node("fix", scope=("api.py",)), node("slow", scope=("other.py",))])
                child_started(home, "feat", "slow")
                call(action="settle", run="feat", node="fix", outcome="failed")
                second = call(action="repair", run="feat", node="fix", nodes=[node("retry", scope=("api.py",))])
                states = {row["id"]: row["state"] for row in second["nodes"]}
                self.assertEqual(states["fix"], "superseded")
                self.assertEqual(states["slow"], "running")
                handoff(home, "feat", "retry")
                held = call(action="settle", run="feat", node="retry", outcome="accepted")
                self.assertEqual(held["state"], "running")
                self.assertFalse(held.get("calls"), held)
                if cancel:
                    result = call(action="cancel", run="feat")
                    self.assertEqual([row["subagent_id"] for row in result["still_running"]], ["sa-slow"])
                else:
                    stop(home, "child-slow", now=time.time())
                    ready = call(action="ready", run="feat")
                    self.assertEqual([item["nodes"] for item in ready["calls"]], [["check"]], ready)
                    self.assertEqual({row["id"]: row["state"] for row in ready["nodes"]}["slow"], "superseded")

    def test_a_repair_writing_a_runnable_nodes_file_under_another_spelling_is_refused(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[
                node("api", scope=("a.py",)), node("ui", scope=("src/ui.py",)),
                node("verify", role="verify", depends_on=("api", "ui"), label="Verify")])
            call(action="settle", run="feat", node="api", outcome="failed")
            refused = call(action="repair", run="feat", node="api", nodes=[node("fix", scope=("a.py", "src/"))])
            repaired = call(action="repair", run="feat", node="api", nodes=[node("fix", scope=("a.py", "lib/"))])
        self.assertEqual((refused["status"], refused["reason"]), ("refused", "write_scope_overlap"), refused)
        self.assertEqual(repaired["status"], "ok", repaired)

    def test_a_repair_is_not_refused_over_two_earlier_nodes(self) -> None:
        """Mutation: check every runnable pair at repair; the model cannot change a and b, and loops until cancel."""
        with homes() as home:
            slots_table(home)
            # A run recorded before scopes were compared as paths: a and b overlap with no edge.
            path = dag_run.record_path(home.omh, PARENT, "feat")
            call(action="define", run="feat", nodes=[node("a", scope=("a.py",)), node("b", scope=("src/x.py",)),
                                                     node("c", scope=("c.py",))])
            record = dag_run.read_run(path)
            record["nodes"][0]["write_scope"] = ["src/"]
            path.write_text(json.dumps(record), encoding="utf-8")
            call(action="settle", run="feat", node="c", outcome="failed")
            repaired = call(action="repair", run="feat", node="c", nodes=[node("fix", scope=("z.py",))])
        self.assertEqual(repaired["status"], "ok", repaired)

    def test_a_second_repair_is_not_refused_over_the_first_repairs_overlap(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[
                node("r1", scope=("a.py",)), node("d1", depends_on=("r1",), scope=("src/",)), node("r2", scope=("b.py",)),
                node("verify", role="verify", depends_on=("d1", "r2"), label="Verify")])
            call(action="settle", run="feat", node="r1", outcome="failed")
            first = call(action="repair", run="feat", node="r1", nodes=[node("fix1", scope=("src/x.py",))])
            call(action="settle", run="feat", node="r2", outcome="failed")
            second = call(action="repair", run="feat", node="r2", nodes=[node("fix2", scope=("z.py",))])
        self.assertEqual(first["status"], "ok", first)
        self.assertEqual(second["status"], "ok", second)

    def test_a_repair_node_may_not_wait_on_an_open_node(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            call(action="settle", run="feat", node="api", outcome="failed")
            result = call(action="repair", run="feat", node="api", nodes=[node("fix", depends_on=("ui",))])
        self.assertEqual(result["reason"], "repair_depends_on_open_node")

    def test_a_repair_label_holding_a_marker_is_refused(self) -> None:
        for label in ("[dag:feat/api] Fix", "Fix [omh-team:t1/a/attempt-1]"):
            with self.subTest(label=label), homes() as home:
                self._failed_verify(home)
                result = call(action="repair", run="feat", node="verify", nodes=[node("fix", label=label)])
                self.assertEqual((result["status"], result["reason"]), ("refused", "invalid_label"), result)

    def test_only_a_failed_node_is_repaired(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            result = call(action="repair", run="feat", node="docs", nodes=[node("fix")])
        self.assertEqual(result["reason"], "not_failed")


class PreflightTests(unittest.TestCase):
    """What define refuses before a node is ever handed out, and the serial-graph lint."""

    def test_define_refuses_over_oneshot_budget(self) -> None:
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=True):
            (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
            result = call(action="define", run="feat", nodes=[node("a"), node("b")])
        self.assertEqual((result["status"], result["reason"]), ("refused", "oneshot_budget_exceeded"), result)
        self.assertIn("1", result["say"])
        self.assertIn("2", result["say"])

    def test_define_allows_interactive_session(self) -> None:
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=False):
            (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
            result = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
        self.assertEqual(result["status"], "ok", result)

    def test_a_healthy_detector_saying_interactive_leaves_the_graph_uncapped(self) -> None:
        with homes() as home, detector_module("def is_single_query_session():\n    return False\n"):
            (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
            self.assertFalse(dag_tool._single_query_session())
            self.assertIsNone(dag_tool.oneshot_child_limit(home.hermes))
            result = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
            self.assertEqual(result["status"], "ok", result)
            self.assertTrue(dag_run.record_path(home.omh, PARENT, "feat").exists())

    def test_an_absent_optional_detector_is_not_one_shot_and_stays_uncapped(self) -> None:
        # `None` in sys.modules blocks the import the way an install without the
        # host package does; the absent path is the documented no-cap answer.
        with homes() as home, patch_modules({"agent": None, "agent.oneshot_footprint": None}):
            (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
            result = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
        self.assertEqual(result["status"], "ok", result)

    def _assert_detector_refuses_without_record_changes(self, source: str) -> None:
        for existing in (False, True):
            with self.subTest(existing=existing), homes() as home, detector_module(source):
                slots_table(home)
                (home.hermes / "config.yaml").write_text(
                    "delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
                if existing:
                    with patch.object(dag_tool, "_single_query_session", return_value=False):
                        self.assertEqual(call(action="define", run="feat", nodes=[node("a")])["status"], "ok")
                path = dag_run.record_path(home.omh, PARENT, "feat")
                before = path.read_bytes() if path.exists() else None
                for operation in (dag_tool._single_query_session, lambda: dag_tool.oneshot_child_limit(home.hermes)):
                    with self.assertRaises(dag_run.DagRefusal) as raised:
                        operation()
                    self.assertEqual(raised.exception.reason, "oneshot_detection_unavailable")
                result = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
                self.assertEqual((result["status"], result.get("reason")),
                                 ("refused", "oneshot_detection_unavailable"), result)
                self.assertIn("one-shot", result["say"])
                for secret in ("ModuleNotFoundError", "ImportError", "RuntimeError",
                               "omh_review_missing_detector_dependency", "private failure"):
                    self.assertNotIn(secret, json.dumps(result))
                self.assertEqual(path.exists(), existing)
                self.assertEqual(path.read_bytes() if path.exists() else None, before)

    def test_missing_dependency_during_detector_invocation_refuses_without_record_changes(self) -> None:
        sources = ["def is_single_query_session():\n    import omh_review_missing_detector_dependency\n"]
        # Even a permitted absence name (or no name) from the callable is a failure.
        for missing in ("agent", "agent.oneshot_footprint", None):
            sources.append("def is_single_query_session():\n"
                           f"    raise ModuleNotFoundError('private failure', name={missing!r})\n")
        for source in sources:
            with self.subTest(source=source):
                self._assert_detector_refuses_without_record_changes(source)

    def test_missing_dependency_during_detector_import_refuses_without_record_changes(self) -> None:
        sources = ["import omh_review_missing_detector_dependency\n"]
        # Prefix matches and unnamed ImportErrors do not establish optional absence.
        for missing in ("agent.other_dependency", "agent.oneshot_footprint.dependency", None):
            sources.append(f"raise ModuleNotFoundError('private failure', name={missing!r})\n")
        sources.extend(("raise ImportError('private failure')\n", "raise RuntimeError('private failure')\n", ""))
        for source in sources:
            with self.subTest(source=source):
                self._assert_detector_refuses_without_record_changes(source)

    def test_an_absent_agent_package_stays_uncapped(self) -> None:
        with homes() as home, patch_modules({"agent": None}):
            (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
            self.assertFalse(dag_tool._single_query_session())
            self.assertIsNone(dag_tool.oneshot_child_limit(home.hermes))
            result = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
            self.assertEqual(result["status"], "ok", result)
            self.assertTrue(dag_run.record_path(home.omh, PARENT, "feat").exists())

    def test_an_absent_detector_module_in_a_present_agent_stays_uncapped(self) -> None:
        with homes() as home, detector_module(None):
            (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
            self.assertFalse(dag_tool._single_query_session())
            self.assertIsNone(dag_tool.oneshot_child_limit(home.hermes))
            result = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
            self.assertEqual(result["status"], "ok", result)
            self.assertTrue(dag_run.record_path(home.omh, PARENT, "feat").exists())

    def test_a_healthy_imported_oneshot_detector_enforces_the_budget(self) -> None:
        with homes() as home, detector_module("def is_single_query_session():\n    return True\n"):
            (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
            self.assertTrue(dag_tool._single_query_session())
            self.assertEqual(dag_tool.oneshot_child_limit(home.hermes), 1)
            result = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
            self.assertEqual((result["status"], result.get("reason")),
                             ("refused", "oneshot_budget_exceeded"), result)
            self.assertFalse(dag_run.record_path(home.omh, PARENT, "feat").exists())

    def test_a_broken_installed_detector_refuses_by_name_and_writes_nothing(self) -> None:
        def broken() -> bool:
            raise RuntimeError("host one-shot state is unreadable")

        detector = SimpleNamespace(is_single_query_session=broken)
        with homes() as home, patch_modules({"agent": SimpleNamespace(oneshot_footprint=detector),
                                             "agent.oneshot_footprint": detector}):
            (home.hermes / "config.yaml").write_text("delegation:\n  oneshot_max_children: 1\n", encoding="utf-8")
            result = call(action="define", run="feat", nodes=[node("a"), node("b")])
            written = dag_run.record_path(home.omh, PARENT, "feat").exists()
        self.assertEqual((result["status"], result["reason"]), ("refused", "oneshot_detection_unavailable"), result)
        self.assertIn("one-shot", result["say"])
        self.assertNotIn("host one-shot state is unreadable", result["say"])
        self.assertNotIn("RuntimeError", result["say"])
        self.assertFalse(written, "a refused define must not leave a run record behind")

    def test_zero_limit_is_unlimited_but_invalid_values_follow_the_host_default(self) -> None:
        cases = (("0", "ok"), ("-1", "refused"), ("many", "refused"))
        for raw, status in cases:
            with self.subTest(raw=raw), homes() as home, \
                    patch.object(dag_tool, "_single_query_session", return_value=True):
                (home.hermes / "config.yaml").write_text(
                    f"delegation:\n  oneshot_max_children: {raw}\n", encoding="utf-8")
                result = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
            self.assertEqual((result["status"], result.get("reason")),
                             (status, None if status == "ok" else "oneshot_budget_exceeded"), result)
            if status == "refused":
                self.assertIn("at most 2 nodes", result["say"])

    def test_define_refuses_markerless_node(self) -> None:
        with homes():
            result = call(action="define", run="feat", nodes=[node("a", prompt="Do the thing.")])
        self.assertEqual((result["status"], result["reason"]), ("refused", "prompt_markers_missing"), result)
        self.assertIn("a", result["say"])
        self.assertIn("TASK", result["say"])

    def test_partial_markers_stay_lint(self) -> None:
        with homes():
            result = call(action="define", run="feat",
                          nodes=[node("a", prompt="TASK: do it\nDELIVERABLE: a change")])
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("missing_markers:a:SCOPE,VERIFY,STOP_WHEN", result["lint"])

    def test_lint_serial_graph(self) -> None:
        chain = [node("n0")] + [node(f"n{index}", depends_on=(f"n{index - 1}",)) for index in range(1, 5)]
        wide = [node("n0"), node("n1"), node("n2"), node("n3"),
                node("n4", depends_on=("n0", "n1", "n2", "n3"))]
        self.assertIn("serial_graph:5 build nodes, 5 of them in one chain; most of the build work is one chain, "
                      "so split it into parallel lanes where the work allows, or fold a small step that only follows "
                      "another into the node it follows.",
                      dag_run.lint([dag_run._validated_node(item) for item in chain]))
        self.assertFalse([finding for finding in dag_run.lint([dag_run._validated_node(item) for item in wide])
                          if finding.startswith("serial_graph")])

    def test_serial_graph_counts_the_chain_of_build_nodes_only(self) -> None:
        """Baseline, review and verify nodes are serial by design: a graph as parallel as its build work allows gets no
        advice, and a chain of build nodes still does. Mutations: count every node again, count every node on the
        path, move the 80% share, or let one build node make a chain."""
        def shape(*specs: tuple[str, str, tuple[str, ...]]) -> list[dict]:
            return [dag_run._validated_node(node(node_id, role=role, depends_on=after,
                                                 scope=(f"src/{node_id}.py",) if role == "build" else ()))
                    for node_id, role, after in specs]

        def serial(nodes: list[dict]) -> list[str]:
            return [finding for finding in dag_run.lint(nodes) if finding.startswith("serial_graph")]

        builds = lambda *ids, after=(): [(item, "build", after) for item in ids]  # noqa: E731
        quiet = {
            "(a) baseline, one build, verify": shape(("base", "baseline", ()), ("b1", "build", ("base",)),
                                                     ("check", "verify", ("b1",))),
            "(b) baseline, two builds side by side, review, verify": shape(
                ("base", "baseline", ()), *builds("api", "ui", after=("base",)), ("rev", "review", ("api", "ui")),
                ("check", "verify", ("rev",))),
            "(c) baseline, three builds side by side, verify": shape(
                ("base", "baseline", ()), *builds("b1", "b2", "b3", after=("base",)),
                ("check", "verify", ("b1", "b2", "b3"))),
            "(e) three chained builds and a verify: under five nodes": shape(
                ("b1", "build", ()), ("b2", "build", ("b1",)), ("b3", "build", ("b2",)), ("check", "verify", ("b3",))),
            "(f) four builds side by side, one after them, verify": shape(
                *builds("b1", "b2", "b3", "b4"), ("wire", "build", ("b1", "b2", "b3", "b4")),
                ("check", "verify", ("wire",))),
            "(h) baseline, one build, review, two verifies in a row": shape(
                ("base", "baseline", ()), ("b1", "build", ("base",)), ("rev", "review", ("b1",)),
                ("check", "verify", ("rev",)), ("check2", "verify", ("check",))),
            "(k) three of five builds in one chain: under 80%": shape(
                ("b1", "build", ()), ("b2", "build", ("b1",)), ("b3", "build", ("b2",)), *builds("b4", "b5"),
                ("check", "verify", ("b3", "b4", "b5"))),
            # On purpose: it fired on main only because the verify node was counted (critical path 4 of 5 nodes).
            "(l) a chain of three builds beside one other build, verify: 3 of 4": shape(
                ("b1", "build", ()), ("b2", "build", ("b1",)), ("b3", "build", ("b2",)), ("b4", "build", ()),
                ("check", "verify", ("b3", "b4"))),
        }
        for label, nodes in quiet.items():
            with self.subTest(label):
                self.assertEqual(serial(nodes), [])
        fires = {
            "(d) baseline, four chained builds, verify": (shape(
                ("base", "baseline", ()), ("b1", "build", ("base",)), ("b2", "build", ("b1",)),
                ("b3", "build", ("b2",)), ("b4", "build", ("b3",)), ("check", "verify", ("b4",))), 4, 4),
            "(i) baseline, two chained builds, review, verify": (shape(
                ("base", "baseline", ()), ("b1", "build", ("base",)), ("b2", "build", ("b1",)),
                ("rev", "review", ("b2",)), ("check", "verify", ("rev",))), 2, 2),
            "(j) four of five builds in one chain: exactly 80%": (shape(
                ("b1", "build", ()), ("b2", "build", ("b1",)), ("b3", "build", ("b2",)), ("b4", "build", ("b3",)),
                ("b5", "build", ()), ("check", "verify", ("b4", "b5"))), 5, 4),
            # A join takes its longest parent: b5 waits on the three-build chain and on b4.
            "(m) a join of a three-build chain and one build: 4 of 5": (shape(
                ("b1", "build", ()), ("b2", "build", ("b1",)), ("b3", "build", ("b2",)), ("b4", "build", ()),
                ("b5", "build", ("b3", "b4")), ("check", "verify", ("b5",))), 5, 4),
            # Ids that sort against the layer order: each child's id sorts before its parent's.
            "(n) a chain whose ids sort backwards": (shape(
                ("z4", "build", ()), ("y3", "build", ("z4",)), ("x2", "build", ("y3",)), ("w1", "build", ("x2",)),
                ("a-check", "verify", ("w1",))), 4, 4),
            # Nodes stored before nodes carried a role: `node_role` reads them by their label, so the verify-like
            # one is no build node and the others are.
            "(o) role-less nodes stored before roles existed": ([
                {key: value for key, value in item.items() if key != "role"}
                for item in shape(("b1", "build", ()), ("b2", "build", ("b1",)), ("b3", "build", ("b2",)),
                                  ("b4", "build", ("b3",)))
            ] + [{key: value for key, value in dag_run._validated_node(
                node("check", label="Verify the feature", depends_on=("b4",), role="verify")).items()
                if key != "role"}], 4, 4),
        }
        for label, (nodes, total, chain) in fires.items():
            with self.subTest(label):
                self.assertEqual(serial(nodes), [
                    f"serial_graph:{total} build nodes, {chain} of them in one chain; most of the build work is one "
                    "chain, so split it into parallel lanes where the work allows, or fold a small step that only "
                    "follows another into the node it follows."])
        # Through the tool, as the reviewer measured it: shape (b) defines with no serial_graph advice.
        with homes():
            defined = call(action="define", run="feat", nodes=[
                node("base", role="baseline"), node("api", depends_on=("base",), scope=("src/api.py",)),
                node("ui", depends_on=("base",), scope=("src/ui.py",)),
                node("rev", category="review", depends_on=("api", "ui"), role="review"),
                node("check", depends_on=("rev",), role="verify")])
        self.assertEqual(defined["status"], "ok", defined)
        self.assertFalse([finding for finding in defined["lint"] if finding.startswith("serial_graph")], defined["lint"])


def oneshot_config(home, limit: int, *, cap: int = 10) -> None:
    slots_table(home)
    (home.hermes / "config.yaml").write_text(
        f"delegation:\n  oneshot_max_children: {limit}\n  max_concurrent_children: {cap}\n", encoding="utf-8")


def tasks_in(result: dict) -> int:
    return sum(len(item["tasks"]) for item in result.get("calls", []))


class OneShotBudgetTests(unittest.TestCase):
    """The one-shot child budget across define, ready, settle, repair and extend: what this process already spent."""

    def test_define_counts_children_this_session_already_started(self) -> None:
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=True):
            oneshot_config(home, 3)
            start(home, "child-other", "sa-other", "Look something up", now=time.time())
            refused = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
            defined = call(action="define", run="feat", nodes=[node("a"), node("b")])
        self.assertEqual((refused["status"], refused["reason"]), ("refused", "oneshot_budget_exceeded"), refused)
        self.assertIn("at most 2 nodes", refused["say"])
        self.assertIn("delegation.oneshot_max_children is 3", refused["say"])
        self.assertIn("already started 1", refused["say"])
        self.assertEqual(defined["status"], "ok", defined)
        self.assertEqual(tasks_in(defined), 2)
        self.assertEqual(defined["slots"]["oneshot"], {"limit": 3, "spent": 1, "remaining": 2})

    def test_waves_never_carry_more_tasks_than_the_budget_left(self) -> None:
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=True):
            oneshot_config(home, 3)
            defined = call(action="define", run="feat", nodes=[node("a"), node("b"), node("c")])
            child_started(home, "feat", "a")
            child_started(home, "feat", "b")
            # a's child died on a provider error; c's call has not started its child yet, and will take the last one.
            child_ended(home, "a")
            retried = call(action="settle", run="feat", node="a", outcome="failed", provider_error=True)
            again = call(action="ready", run="feat")
            child_started(home, "feat", "c")
            for item in ("b", "c"):
                handoff(home, "feat", item)
                child_ended(home, item)
            call(action="settle", run="feat", node="b", outcome="accepted")
            left = call(action="settle", run="feat", node="c", outcome="accepted")
            handoff(home, "feat", "a")
            done = call(action="settle", run="feat", node="a", outcome="accepted")
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual(tasks_in(defined), 3)
        self.assertEqual(retried["settled"]["outcome"], "retry")
        for result in (retried, again):
            self.assertEqual(result["calls"], [], result)
            self.assertEqual(result["held_for_slots"], ["a"])
            self.assertIn("delegation.oneshot_max_children", result["say"])
            self.assertEqual(result["slots"]["oneshot"], {"limit": 3, "spent": 2, "remaining": 1})
        # Nothing else out and no child left: the parent does the node itself, with its handoff path, and settles it.
        self.assertEqual((left["calls"], left["for_parent"]), ([], ["a"]), left)
        self.assertNotIn("held_for_slots", left)
        self.assertIn("yourself", left["say"])
        self.assertIn("delegation.oneshot_max_children is 3", left["say"])
        # The tail only: Windows may spell the temp home in 8.3 short form on one side and long on the other.
        expected = Path(dag_run.node_handoff(record, home.omh, "a"))
        self.assertIn(str(Path(expected.parent.parent.name, expected.parent.name, expected.name)), left["say"])
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(record["nodes"][0]["attempts"][-1]["lane"], "parent")

    def test_a_reoffered_node_costs_a_child_too(self) -> None:
        with homes() as home, patch.object(dag_tool, "_single_query_session", return_value=True):
            oneshot_config(home, 2)
            moment = time.time()
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="define", run="feat", nodes=[node("a"), node("b")])
            start(home, "child-other", "sa-other", "Something else", now=moment)
            # No child ever took the call: both nodes come back once the hand-out is stale, with one child left.
            with patch.object(dag_tool.time, "time", return_value=moment + dag_run.HANDOUT_STALE_SECONDS + 1):
                reoffered = call(action="ready", run="feat")
        self.assertEqual(tasks_in(reoffered), 1, reoffered)
        self.assertEqual(reoffered["held_for_slots"], ["b"])

    def test_a_grandchild_and_a_repeated_start_do_not_count(self) -> None:
        from omh.plugin_bundle.omh import delegation_ledger

        with homes() as home:
            moment = time.time()
            start(home, "child-a", "sa-a", "Top-level", now=moment)
            start(home, "child-a", "sa-a", "Top-level", now=moment)
            start(home, "grand-a", "sa-grand", "Nested", parent="child-a", parent_subagent="sa-a", now=moment)
            self.assertEqual(delegation_ledger.oneshot_children_spawned([PARENT]), 1)
            # Hermes charged the child even when its record cannot be written.
            with patch.object(delegation_ledger, "_update", return_value=False):
                self.assertFalse(start(home, "child-b", "sa-b", "Top-level", now=moment))
            self.assertEqual(delegation_ledger.oneshot_children_spawned([PARENT, "other-session"]), 2)
            self.assertEqual(delegation_ledger.oneshot_children_spawned(["other-session"]), 0)

    def _failed_verify(self, home) -> None:
        call(action="define", run="feat", nodes=[node("api", scope=("a.py",)), node("verify", role="verify", depends_on=("api",))])
        child_started(home, "feat", "api")
        child_ended(home, "api")
        handoff(home, "feat", "api")
        call(action="settle", run="feat", node="api", outcome="accepted")
        child_started(home, "feat", "verify")
        child_ended(home, "verify")
        call(action="settle", run="feat", node="verify", outcome="failed", reason="2 tests red")

    def test_repair_and_extend_refuse_more_nodes_than_children_left(self) -> None:
        repair_nodes = [node("fix", scope=("a.py",), depends_on=("api",)), node("verify2", role="verify", depends_on=("fix",))]
        extend_nodes = [node("more", depends_on=("api",)), node("check", depends_on=("more",))]
        for oneshot in (True, False):
            with self.subTest(oneshot=oneshot), homes() as home, \
                    patch.object(dag_tool, "_single_query_session", return_value=oneshot):
                oneshot_config(home, 3)
                self._failed_verify(home)
                path = dag_run.record_path(home.omh, PARENT, "feat")
                before = path.read_bytes()
                repaired = call(action="repair", run="feat", node="verify", nodes=repair_nodes)
                if oneshot:
                    self.assertEqual((repaired["status"], repaired["reason"]), ("refused", "oneshot_budget_exceeded"))
                    self.assertIn("1 more child", repaired["say"])
                    self.assertEqual(path.read_bytes(), before)
                else:
                    self.assertEqual(repaired["settled"]["repair_nodes"], ["fix", "verify2"], repaired)
            with self.subTest(oneshot=oneshot, action="extend"), homes() as home, \
                    patch.object(dag_tool, "_single_query_session", return_value=oneshot):
                oneshot_config(home, 2)
                call(action="define", run="feat", nodes=[node("api", scope=("a.py",))])
                child_started(home, "feat", "api")
                child_ended(home, "api")
                handoff(home, "feat", "api")
                call(action="settle", run="feat", node="api", outcome="accepted")
                path = dag_run.record_path(home.omh, PARENT, "feat")
                before = path.read_bytes()
                extended = call(action="extend", run="feat", node="api", nodes=extend_nodes)
                if oneshot:
                    self.assertEqual((extended["status"], extended["reason"]), ("refused", "oneshot_budget_exceeded"))
                    self.assertEqual(path.read_bytes(), before)
                    one = call(action="extend", run="feat", node="api", nodes=extend_nodes[:1])
                    self.assertEqual((one["status"], tasks_in(one)), ("ok", 1), one)
                else:
                    self.assertEqual(extended["settled"]["extend_nodes"], ["more", "check"], extended)

    def test_interactive_and_unlimited_waves_are_unchanged(self) -> None:
        nodes = [node(f"n{index}", scope=(f"f{index}",)) for index in range(3)]
        for oneshot, limit in ((False, 1), (True, 0)):
            with self.subTest(oneshot=oneshot, limit=limit), homes() as home, \
                    patch.object(dag_tool, "_single_query_session", return_value=oneshot):
                oneshot_config(home, limit, cap=2)
                start(home, "child-other", "sa-other", "Something else", now=time.time())
                result = call(action="define", run="feat", nodes=nodes)
                self.assertEqual(result["status"], "ok", result)
                self.assertNotIn("oneshot", result["slots"])
                self.assertEqual([item["nodes"] for item in result["calls"]], [["n0", "n1"], ["n2"]])
                self.assertNotIn("held_for_slots", result)
                self.assertNotIn("say", result)


class ExtendTests(unittest.TestCase):
    """Work found missing after every node passed: an extend round on the same run, at most two per run."""

    def _done(self, home) -> dict:
        slots_table(home)
        call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                 node("verify", role="verify", depends_on=("api",), label="Verify the feature")])
        handoff(home, "feat", "api")
        call(action="settle", run="feat", node="api", outcome="accepted")
        handoff(home, "feat", "verify")
        return call(action="settle", run="feat", node="verify", outcome="accepted")

    def test_define_preserves_a_finished_run_extended_before_the_retention_lock(self) -> None:
        with homes() as home:
            self.assertEqual(self._done(home)["state"], "done")
            omh = home.omh.resolve()
            victim = dag_run.record_path(omh, PARENT, "feat")
            report = dag_run.handoff_path(omh, PARENT, "feat", "api")
            locked = dag_run.locked
            saved = []

            @contextmanager
            def extend_before_lock(path):
                if path == victim:
                    with patch.object(dag_run, "locked", locked):
                        extended = call(action="extend", run="feat", nodes=[node("csv", depends_on=("api",))])
                    self.assertEqual(extended["status"], "ok", extended)
                    saved.append(path.read_bytes())
                with locked(path) as mechanism:
                    yield mechanism

            with patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1), patch.object(dag_run, "locked", extend_before_lock):
                result = call(action="define", run="new", nodes=[node("api")])
            self.assertEqual(len(saved), 1)
            self.assertTrue(victim.exists())
            self.assertEqual(victim.read_bytes(), saved[0])
            self.assertEqual(report.read_text(), "done")
            self.assertEqual(result["reason"], "too_many_runs", result)
            self.assertFalse(dag_run.record_path(omh, PARENT, "new").exists())

    def test_extend_does_not_recreate_a_run_pruned_before_its_lock(self) -> None:
        with homes() as home:
            self.assertEqual(self._done(home)["state"], "done")
            omh = home.omh.resolve()
            victim = dag_run.record_path(omh, PARENT, "feat")
            report = dag_run.handoff_path(omh, PARENT, "feat", "api")
            locked = dag_run.locked

            def prune_before_lock(path):
                self.assertEqual(path, victim)
                with patch.object(dag_run, "locked", locked):
                    result = call(action="define", run="new", nodes=[node("api")])
                self.assertEqual(result["status"], "ok", result)
                self.assertFalse(victim.exists())
                self.assertFalse(report.exists())
                return locked(path)

            with patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1), patch.object(dag_run, "locked", prune_before_lock):
                result = call(action="extend", run="feat", nodes=[node("csv", depends_on=("api",))])
            self.assertFalse(victim.exists())
            self.assertFalse(report.exists())
            self.assertEqual((result["status"], result["reason"]), ("refused", "run_not_found"))

    def test_invalid_stored_identity_is_refused_without_writing(self) -> None:
        for field, value in (("session_id", None), ("defined_at", None), ("defined_at", True),
                             ("defined_at", "1"), ("defined_at", float("inf")), ("defined_at", 10**400)):
            with self.subTest(field=field, value=value), homes() as home:
                self._done(home)
                path = dag_run.record_path(home.omh, PARENT, "feat")
                record = json.loads(path.read_bytes())
                if value is None:
                    del record[field]
                else:
                    record[field] = value
                content = json.dumps(record).replace("Infinity", "1e400")
                path.write_text(content)
                for action in ("extend", "define"):
                    nodes = [node("api")] if action == "define" else [node("csv", depends_on=("api",))]
                    with self.subTest(action=action), patch.object(dag_run, "write_run") as write_run:
                        result = call(action=action, run="feat", nodes=nodes)
                        write_run.assert_not_called()
                        self.assertEqual((result["status"], result["reason"]), ("refused", "dag_store_unreadable"))
                        self.assertIn(field, result["say"])
                        self.assertEqual(path.read_text(), content)

    def test_extend_rechecks_identity_but_accepts_updates_before_its_lock(self) -> None:
        for field in ("defined_at", "session_id", "run", "unreadable", "updated_at"):
            with self.subTest(field=field), homes() as home:
                self._done(home)
                omh = home.omh.resolve()
                path = dag_run.record_path(omh, PARENT, "feat")
                record = dag_run.read_run(path)
                record[field] = record[field] + 1 if field.endswith("_at") else "other"
                record["name"] = "Updated name"
                content = "{" if field == "unreadable" else json.dumps(record)
                locked = dag_run.locked

                def replace_before_lock(target):
                    target.write_text(content)
                    return locked(target)

                with patch.object(dag_run, "locked", replace_before_lock):
                    result = call(action="extend", run="feat", nodes=[node("csv", depends_on=("api",))])
                if field == "updated_at":
                    self.assertEqual(result["status"], "ok", result)
                    self.assertEqual(dag_run.read_run(path)["name"], "Updated name")
                else:
                    self.assertEqual(result["status"], "refused")
                    self.assertEqual(path.read_text(), content)

    def test_extend_takes_a_read_only_node_and_refuses_one_with_a_scope(self) -> None:
        with homes() as home:
            self._done(home)
            refused = call(action="extend", run="feat", nodes=[
                {**node("audit", role="review", depends_on=("api",), scope=("a.py",)), "read_only": True}])
            extended = call(action="extend", run="feat", nodes=[
                {**node("audit", role="review", depends_on=("api",), label="Review the export"), "read_only": True}])
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual((refused["status"], refused["reason"]), ("refused", "read_only_with_write_scope"), refused)
        self.assertEqual(extended["status"], "ok", extended)
        self.assertIs({n["id"]: n for n in record["nodes"]}["audit"]["read_only"], True)

    def test_extend_adds_a_round_to_the_same_run_and_records_where_each_node_came_from(self) -> None:
        with homes() as home:
            done = self._done(home)
            extended = call(action="extend", run="feat", nodes=[
                node("csv", scope=("a.py",), depends_on=("api",)), node("verify2", role="verify", depends_on=("csv",),
                                                                        label="Verify CSV")])
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
        self.assertEqual((done["state"], done["extend_rounds_left"]), ("done", 2))
        self.assertIn("extend the run (2 rounds left)", done["say"])
        self.assertEqual(extended["status"], "ok", extended)
        self.assertEqual(extended["state"], "running")
        self.assertEqual(extended["settled"],
                         {"extend_round": 1, "extend_nodes": ["csv", "verify2"], "found_by": "verify"})
        self.assertEqual([c["nodes"] for c in extended["calls"]], [["csv"]])
        self.assertEqual(extended["topology"]["layers"], [["api"], ["verify", "csv"], ["verify2"]])
        self.assertEqual({n["id"]: n["origin"] for n in record["nodes"]},
                         {"api": "define", "verify": "define", "csv": "extend:1", "verify2": "extend:1"})
        self.assertEqual(record["extends"], [["csv", "verify2"]])
        rows = {row["id"]: row for row in extended["nodes"]}
        self.assertEqual((rows["csv"]["origin"], rows["csv"]["found_by"]), ("extend:1", "verify"))
        self.assertNotIn("origin", rows["api"])

    def test_the_whole_run_passes_the_hard_rejects_of_define(self) -> None:
        cases = {
            "unknown_dependency": [node("x", depends_on=("ghost",))],
            "self_dependency": [node("x", depends_on=("x",))],
            "dependency_cycle": [node("x", depends_on=("y",)), node("y", depends_on=("x",))],
            "duplicate_node_id": [node("api")],
            # A finished node's file still needs an edge: the new node then reads that node's handoff.
            "write_scope_overlap": [node("x", scope=("a.py",))],
            "too_many_nodes": [node(f"n{index}") for index in range(dag_run.MAX_NODES - 1)],
            "empty_graph": [],
            "unknown_node": None,
            "invalid_label": [node("x", label="[omh-team:t1/a/attempt-1] More")],
        }
        with homes() as home:
            self._done(home)
            results = {
                reason: call(action="extend", run="feat", nodes=nodes) if nodes is not None
                else call(action="extend", run="feat", node="ghost", nodes=[node("x")])
                for reason, nodes in cases.items()
            }
            unchanged = call(action="status", run="feat")
        for reason, result in results.items():
            self.assertEqual(result.get("reason"), reason, result)
        self.assertEqual((unchanged["state"], len(unchanged["nodes"])), ("done", 2))

    def test_an_earlier_nodes_file_under_another_spelling_is_refused(self) -> None:
        with homes() as home:
            self._done(home)
            refused = {entry: call(action="extend", run="feat", nodes=[node("x", scope=(entry,))])
                       for entry in ("./a.py", "*.py")}
            extended = call(action="extend", run="feat", nodes=[node("x", scope=("ab.py",))])
        for entry, result in refused.items():
            self.assertEqual((entry, result.get("reason")), (entry, "write_scope_overlap"), result)
        self.assertEqual(extended["status"], "ok", extended)

    def test_one_refusal_names_every_overlapping_pair(self) -> None:
        """Mutation: raise on the first pair; a directory entry then costs one refused round per node it covers."""
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node(name, scope=(f"src/{name}.py",)) for name in "abc"])
            for name in "abc":
                handoff(home, "feat", name)
                call(action="settle", run="feat", node=name, outcome="accepted")
            refused = call(action="extend", run="feat", nodes=[node("x", scope=("src/",))])
        self.assertEqual(refused.get("reason"), "write_scope_overlap", refused)
        self.assertEqual(refused["say"], "These nodes write overlapping paths with no edge between them: "
                                         "a writes src/a.py and x writes src/; b writes src/b.py and x writes src/; "
                                         "c writes src/c.py and x writes src/. "
                                         "Make one of each pair depend on the other, or split the scope.")

    def test_the_refusal_names_a_bounded_number_of_pairs(self) -> None:
        nodes = [node(f"n{index}", scope=(f"src/n{index}.py",)) for index in range(dag_run.OVERLAPS_NAMED + 3)]
        with homes():
            refused = call(action="define", run="feat", nodes=[*nodes, node("x", scope=("src/",))])
        self.assertEqual(refused.get("reason"), "write_scope_overlap", refused)
        self.assertEqual(refused["say"].count(" and x writes src/"), dag_run.OVERLAPS_NAMED)
        self.assertIn("src/ and 3 more pairs. Make one of each pair", refused["say"])

    def test_the_new_nodes_are_linted(self) -> None:
        with homes() as home:
            self._done(home)
            markerless = call(action="extend", run="feat", nodes=[node("csv", scope=("b.py",), prompt="just do it")])
            extended = call(action="extend", run="feat", nodes=[node("csv", scope=("b.py",), prompt="TASK: add CSV")])
        self.assertEqual((markerless["status"], markerless["reason"]), ("refused", "prompt_markers_missing"))
        self.assertIn("missing_markers:csv:DELIVERABLE,SCOPE,VERIFY,STOP_WHEN", extended["lint"])
        self.assertIn("verification_misses:csv", extended["lint"])

    def test_two_rounds_then_the_parent_reports_what_is_open(self) -> None:
        with homes() as home:
            self._done(home)
            for number in (1, 2):
                call(action="extend", run="feat", nodes=[node(f"more{number}")])
                handoff(home, "feat", f"more{number}")
                last = call(action="settle", run="feat", node=f"more{number}", outcome="accepted")
            third = call(action="extend", run="feat", nodes=[node("more3")])
        self.assertEqual((last["state"], last["extend_rounds_left"]), ("done", 0))
        self.assertIn("the extend rounds are spent", last["say"])
        self.assertEqual(third["reason"], "extend_limit_reached")
        self.assertIn("report what is still open", third["say"])

    def test_extend_waits_until_every_node_passed(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            running = call(action="extend", run="feat", nodes=[node("x")])
        self.assertEqual(running["reason"], "run_not_done")
        self.assertIn("repair the failed node", running["say"])

    def test_a_new_node_may_wait_only_on_accepted_nodes(self) -> None:
        with homes() as home:
            self._done_after_a_superseded_repair(home)
            refused = call(action="extend", run="feat", nodes=[node("x", depends_on=("v2",))])
            # A superseded repair node's file needs no edge: it never runs again.
            accepted = call(action="extend", run="feat", nodes=[node("y", scope=("b.py",), depends_on=("v3",))])
        self.assertEqual(refused["reason"], "extend_depends_on_open_node")
        self.assertEqual(accepted["status"], "ok", accepted)

    def _done_after_a_superseded_repair(self, home) -> None:
        slots_table(home)
        call(action="define", run="feat", nodes=[node("api", scope=("a.py",)), node("verify", role="verify", depends_on=("api",))])
        handoff(home, "feat", "api")
        call(action="settle", run="feat", node="api", outcome="accepted")
        call(action="settle", run="feat", node="verify", outcome="failed")
        call(action="repair", run="feat", node="verify", nodes=[node("v2", scope=("b.py",), depends_on=("api",))])
        call(action="settle", run="feat", node="v2", outcome="failed")
        call(action="repair", run="feat", node="v2", nodes=[node("v3", scope=("b.py",), depends_on=("api",))])
        handoff(home, "feat", "v3")
        call(action="settle", run="feat", node="v3", outcome="accepted")
        handoff(home, "feat", "verify")
        done = call(action="settle", run="feat", node="verify", outcome="accepted")
        self.assertEqual(done["state"], "done", done)
        self.assertEqual({row["id"]: row["state"] for row in done["nodes"]}["v2"], "superseded")


class ClosingUsageTests(unittest.TestCase):
    """#2684: a finished run carries what its children used, from Hermes' own rows; a running one carries nothing."""

    @staticmethod
    def _counted(home, session: str, uncached: int, read: int, write: int, output: int, *,
                 actual: float | None = None, estimated: float | None = None) -> None:
        home.session(session, "glm-5.3-flash", parent=PARENT, started=time.time())
        home.tokens(session, output)
        home.execute("UPDATE sessions SET input_tokens = ?, cache_read_tokens = ?, cache_write_tokens = ?, "
                     "actual_cost_usd = ?, estimated_cost_usd = ? WHERE id = ?",
                     (uncached, read, write, actual, estimated, session))

    def _run(self, home) -> None:
        slots_table(home)
        for column, kind in (("input_tokens", "INTEGER DEFAULT 0"), ("cache_read_tokens", "INTEGER DEFAULT 0"),
                             ("cache_write_tokens", "INTEGER DEFAULT 0"), ("actual_cost_usd", "REAL"),
                             ("estimated_cost_usd", "REAL")):
            home.execute(f"ALTER TABLE sessions ADD COLUMN {column} {kind}")
        call(action="define", run="feat", nodes=[node("api", scope=("a.py",)),
                                                 node("verify", role="verify", depends_on=("api",))])

    def _finish(self, home, node_id: str) -> dict:
        child_started(home, "feat", node_id)
        handoff(home, "feat", node_id)
        stop(home, f"child-{node_id}", now=time.time())
        return call(action="settle", run="feat", node=node_id, outcome="accepted")

    def test_a_done_run_adds_up_its_childrens_recorded_usage(self) -> None:
        """Mutation: leave out a child, count the output in the cache share, or price an unpriced child."""
        with homes() as home:
            self._run(home)
            self._counted(home, "child-api", 1_000, 8_000, 1_000, 500, actual=0.04)
            first = self._finish(home, "api")
            self._counted(home, "child-verify", 500, 2_000, 0, 200, estimated=0.01)
            done = self._finish(home, "verify")
            status = call(action="status", run="feat")
        self.assertEqual(first["state"], "running")
        self.assertNotIn("usage", first)
        self.assertNotIn("usage_line", first)
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(done["usage"], {"input": 1_500, "cache_read": 10_000, "cache_write": 1_000, "output": 700,
                                         "cost_usd": 0.05, "cost_estimated": True, "children": 2,
                                         "children_unrecorded": 0, "priced": 2})
        self.assertEqual(done["usage_line"], "DAG feat · 2 children · 13.2k tokens · cache 80.0% · ~$0.0500 (2/2 priced)")
        self.assertEqual(status["usage"], done["usage"])

    def test_an_unpriced_child_makes_the_cost_a_floor_and_an_uncounted_one_is_named(self) -> None:
        with homes() as home:
            self._run(home)
            self._counted(home, "child-api", 1_000, 0, 0, 100, actual=0.02)
            self._finish(home, "api")
            self._counted(home, "child-verify", 400, 0, 0, 50)
            partial = self._finish(home, "verify")
        self.assertEqual(partial["usage"]["cost_usd"], 0.02)
        self.assertTrue(partial["usage"]["cost_partial"])
        self.assertEqual(partial["usage_line"], "DAG feat · 2 children · 1.6k tokens · cache 0.0% · ≥$0.0200 (1/2 priced)")
        with homes() as home:
            self._run(home)
            self._counted(home, "child-api", 300, 0, 0, 20)
            self._finish(home, "api")
            home.session("child-verify", "glm-5.3-flash", parent=PARENT, started=time.time())  # no count at all
            unpriced = self._finish(home, "verify")
        self.assertEqual(unpriced["usage_line"], "DAG feat · 1 child · 320 tokens · cache 0.0% · cost not recorded · 1 with no record")
        self.assertNotIn("cost_usd", unpriced["usage"])

    def test_the_run_summary_closes_with_the_same_figures_before_the_goal_line(self) -> None:
        """Mutation: drop the usage line from the summary, or put it after the goal line."""
        from omh.plugin_bundle.omh.tools.run_summary_tool import omh_run_summary_handler

        with homes() as home:
            self._run(home)
            for column in ("reasoning_tokens", "api_call_count"):  # the summary's own row read needs them
                home.execute(f"ALTER TABLE sessions ADD COLUMN {column} INTEGER DEFAULT 0")
            home.session(PARENT, "claude-opus-5-5", started=time.time() - 60)
            self._counted(home, "child-api", 1_000, 8_000, 1_000, 500, actual=0.04)
            self._finish(home, "api")
            self._counted(home, "child-verify", 500, 2_000, 0, 200, actual=0.01)
            self._finish(home, "verify")
            summary = json.loads(omh_run_summary_handler({"language": "ko"}, session_id=PARENT))
        lines = summary["summary_text"].splitlines()
        self.assertEqual(lines[-2:], ["DAG 사용량 (feat): 2 children · 13.2k tokens · cache 80.0% · $0.0500 (2/2 priced)",
                                      "목표 검증 (DAG feat): verified"])
        self.assertEqual(summary["dag_goal"]["usage"]["children"], 2)

    def test_a_run_whose_children_counted_nothing_carries_no_usage(self) -> None:
        with homes() as home:
            self._run(home)
            self._finish(home, "api")
            done = self._finish(home, "verify")
        self.assertEqual(done["state"], "done")
        self.assertNotIn("usage", done)
        self.assertNotIn("usage_line", done)


class LifecycleTests(unittest.TestCase):
    def test_status_finds_the_run_from_a_later_segment(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            later = "20261020_150000_later"
            with patch.object(dag_tool._kanban_board_reader, "conversation_session_ids",
                              return_value={PARENT, later}):
                result = json.loads(dag_tool.omh_dag_handler({"action": "status", "run": "feat"}, session_id=later))
        self.assertEqual((result["status"], result["run"]), ("ok", "feat"), result)

    def test_cancel_ends_the_run(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            result = call(action="cancel", run="feat")
            settle = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(settle["reason"], "run_cancelled")

    def test_cancel_names_still_running_children(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api"), node("docs")])
            call(action="ready", run="feat")
            child_started(home, "feat", "api")
            result = call(action="cancel", run="feat")
        still = result.get("still_running", [])
        self.assertEqual([row["id"] for row in still], ["api"])
        self.assertEqual(still[0]["subagent_id"], "sa-api")
        self.assertIn("open_for_s", still[0])
        self.assertIn("api as subagent sa-api", result["say"])
        self.assertIn("delegate_task action=stop", result["say"])
        self.assertIn("never settles them", result["say"])

    def test_a_repeated_cancel_still_names_the_running_child(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("api"), node("docs")])
            call(action="ready", run="feat")
            child_started(home, "feat", "api")
            call(action="cancel", run="feat")
            again = call(action="cancel", run="feat")
        self.assertEqual([row["subagent_id"] for row in again.get("still_running", [])], ["sa-api"])
        self.assertNotIn("No child is still running", again["say"])

    def test_cancel_without_running_children_says_so(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            result = call(action="cancel", run="feat")
        self.assertNotIn("still_running", result)
        self.assertIn("No child is still running", result["say"])

    def test_the_record_holds_no_child_output(self) -> None:
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=FEATURE)
            child_started(home, "feat", "api")
            stop(home, "child-api", now=time.time())
            text = dag_run.record_path(home.omh, PARENT, "feat").read_text(encoding="utf-8")
        self.assertNotIn("SECRET SUMMARY TEXT", text)

    def test_the_ledger_binds_a_child_by_the_last_whole_marker_in_its_goal(self) -> None:
        """Mutation: read only the end or only the start of the goal, or bind on a marker that is not whole."""
        with homes() as home:
            child_started(home, "feat", "api")
            start(home, "child-old", "sa-old", "[dag:feat/ui] Node ui", now=time.time())  # before an update
            start(home, "child-x", "sa-x", "wrong case [dag:feat/API]", now=time.time())
            start(home, "child-c", "sa-c", "Node docs [dag:feat/docs", now=time.time())  # not a whole marker
            # A model that adds text after the marker leaves the binding as it was.
            start(home, "child-y", "sa-y", "Node docs [dag:feat/docs]. Please hurry", now=time.time())
            start(home, "child-z", "sa-z", "Node verify [dag:feat/verify]\n\nExtra instructions from the model",
                  now=time.time())
            children = {child["subagent_id"]: child for child in read_ledger(home.omh, PARENT)["children"]}
        self.assertEqual({subagent_id: children[subagent_id].get("dag") for subagent_id in children}, {
            "sa-api": {"run": "feat", "node": "api"},
            "sa-old": {"run": "feat", "node": "ui"},
            "sa-x": None,
            "sa-c": None,
            "sa-y": {"run": "feat", "node": "docs"},
            "sa-z": {"run": "feat", "node": "verify"},
        })

    def test_a_goal_with_more_than_one_marker_binds_to_the_last(self) -> None:
        """Mutation: take the first marker in `dag_binding`."""
        self.assertEqual(dag_binding("[dag:feat/ui] the button, after [dag:feat/docs] [dag:feat/api]"),
                         {"run": "feat", "node": "api"})
        # A goal from before an update whose label ended with a marker binds to that one, as the end marker did.
        self.assertEqual(dag_binding("[dag:feat/ui] Node ui [dag:feat/api]"), {"run": "feat", "node": "api"})
        self.assertEqual(dag_binding("Node api [dag:feat/api]\n"), {"run": "feat", "node": "api"})
        # Text before and after the marker: both were unbound while only an end or a leading marker counted.
        self.assertEqual(dag_binding("please [dag:feat/api] neither first nor last"), {"run": "feat", "node": "api"})
        self.assertEqual(dag_binding("Node docs [dag:feat/docs] and more"), {"run": "feat", "node": "docs"})
        self.assertEqual(dag_binding("Node api [dag:feat/api"), {})
        # Every line counts: the last marker of the goal, not of its first line.
        self.assertEqual(dag_binding("Node api [dag:feat/api]\nsecond line\nthen [dag:feat/ui]"),
                         {"run": "feat", "node": "ui"})

    def test_a_goal_whose_last_marker_is_a_team_key_binds_no_node(self) -> None:
        """Mutation: read dag markers only, so a team title from before an update that quoted one binds a node."""
        for goal in ("Fix the parser [dag:feat/api] [omh-team:t1/a/attempt-1]",
                     "Fix the parser [dag:feat/api] [omh-team:t1/a/attempt-1]. Please hurry"):
            with self.subTest(goal=goal):
                self.assertEqual(dag_binding(goal), {})
        # A team key before the node's own marker does not hide it, with or without text after the marker.
        self.assertEqual(dag_binding("[omh-team:t1/a/attempt-1] Fix [dag:feat/api]"), {"run": "feat", "node": "api"})
        self.assertEqual(dag_binding("[omh-team:t1/a/attempt-1] Label [dag:feat/x]. Please hurry"),
                         {"run": "feat", "node": "x"})
        # Title from before an update quoting a dag marker, then text after the team key: still the helper's.
        self.assertEqual(dag_binding("Title [dag:feat/api] [omh-team:t1/a/attempt-1]. Please hurry"), {})


NO_HERMES = {"gateway": None, "gateway.status": None}


def hermes_process(started: int) -> dict:
    """Hermes' `gateway.status` liveness probes in a Hermes process that started at ``started``.

    Every pid exists, so the test's own pid stands for each process; a recorded start time other than
    ``started`` is another process, as Hermes' own comparator reads a reused pid.
    """
    status = SimpleNamespace(_pid_exists=lambda pid: True, get_process_start_time=lambda pid: started,
                             start_time_fingerprints_match=lambda recorded, current: abs(current - recorded) <= 200)
    return {"gateway": SimpleNamespace(status=status), "gateway.status": status}


class RestartTests(unittest.TestCase):
    """A Hermes restart ends a node's child and fires no `subagent_stop`.

    Mutation: drop the `lost` mark in `dag_tool._children` or in `derive`, offer a lost node only once it is ten
    minutes stale, or offer it past `MAX_LOST_REOFFERS`.
    """

    def out(self, home, moment: float, *, probes: dict) -> None:
        """Define a one-node run at ``moment`` and start its child in the process ``probes`` stands for."""
        slots_table(home)
        with patch.object(dag_tool.time, "time", return_value=moment), patch_modules(probes):
            call(action="define", run="feat", nodes=[node("api")])
            child_started(home, "feat", "api", now=moment + 1)

    def test_restart_leaves_a_report_for_review_without_replaying_the_task(self) -> None:
        """A gateway crash can lose the stop event after a child has written a report (#3732)."""
        with homes() as home:
            slots_table(home)
            before = time.time() - 20
            with patch_modules(hermes_process(1200)), patch.object(time, "time", return_value=before):
                call(action="define", run="launch", nodes=[
                    node("draft"), node("check"), node("publish", depends_on=("draft",)),
                ])
                for name in ("draft", "check"):
                    child_started(home, "launch", name, now=before + 1)
            report = handoff(home, "launch", "draft", "Private draft text must stay in the report.").resolve()
            with patch_modules(hermes_process(9200)):
                status = call(action="status", run="launch")
                next_wave = call(action="ready", run="launch")
                self.assertEqual([task["nodes"] for task in next_wave["calls"]], [["check"]])
                for response in (status, next_wave):
                    states = {row["id"]: row["state"] for row in response["nodes"]}
                    self.assertEqual(states["draft"], "handed_out")
                    held = {row["id"]: row["lost_handoff"] for row in response["nodes"] if "lost_handoff" in row}
                    self.assertEqual(held, {"draft": str(report)})
                    self.assertEqual(states["publish"], "waiting")
                    self.assertIn(str(report), response["say"])
                    self.assertIn("settle", response["say"])
                    self.assertNotIn("Private draft text", str(response))
                run = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "launch"))
                draft = next(row for row in run["nodes"] if row["id"] == "draft")
                self.assertEqual(len(draft["attempts"]), 1)
                self.assertNotIn("reoffered", draft["attempts"][0])
                accepted = call(action="settle", run="launch", node="draft", outcome="accepted")
                self.assertEqual(accepted["settled"], {"node": "draft", "outcome": "accepted"})
                self.assertIn(["publish"], [task["nodes"] for task in accepted["calls"]])

    def test_recovery_checks_the_report_again_before_suppressing_a_retry(self) -> None:
        for kind in ("empty", "whitespace", "waiting", "old", "directory", "removed"):
            with self.subTest(kind=kind), homes() as home:
                before = time.time() - 10
                self.out(home, before, probes=hermes_process(1200))
                report = handoff(home, "feat", "api", "Initial report")
                with patch_modules(hermes_process(9200)):
                    call(action="status", run="feat")
                    if kind == "old":
                        os.utime(report, (before - 600, before - 600))
                    elif kind in ("directory", "removed"):
                        report.unlink()
                        if kind == "directory":
                            report.mkdir()
                    else:
                        contents = {"empty": "", "whitespace": "  \t\n", "waiting": "PARKED: awaiting approval"}
                        report.write_text(contents[kind], encoding="utf-8")
                    retry = call(action="ready", run="feat")
                    self.assertEqual([task["nodes"] for task in retry["calls"]], [["api"]])

    def test_report_timestamp_rounded_to_the_handout_second_is_current(self) -> None:
        with homes() as home:
            issued = int(time.time()) - 20 + 0.75
            self.out(home, issued, probes=hermes_process(1200))
            report = handoff(home, "feat", "api")
            os.utime(report, (int(issued), int(issued)))
            with patch_modules(hermes_process(9200)):
                result = call(action="ready", run="feat")
            self.assertEqual(result["calls"], [])
            self.assertIn("lost_handoff", result["nodes"][0])

    def test_restart_requires_a_readable_text_report_within_the_handoff_limit(self) -> None:
        for data in (b"\xff", b"started\x00", b"x" * (dag_run.MAX_HANDOFF_READ_BYTES + 1)):
            with self.subTest(size=len(data)), homes() as home:
                self.out(home, time.time() - 10, probes=hermes_process(1200))
                handoff(home, "feat", "api").write_bytes(data)
                with patch_modules(hermes_process(9200)):
                    retry = call(action="ready", run="feat")
                self.assertEqual([task["nodes"] for task in retry["calls"]], [["api"]])

    def test_restart_does_not_hold_a_task_for_a_linked_report(self) -> None:
        with homes() as home:
            self.out(home, time.time() - 10, probes=hermes_process(1200))
            path = dag_run.handoff_path(home.omh, PARENT, "feat", "api")
            unrelated = handoff(home, "feat", "copy", "Unrelated work")
            try:
                path.symlink_to(unrelated)
            except (OSError, NotImplementedError):
                self.skipTest("this platform cannot make a symlink here")
            with patch_modules(hermes_process(9200)):
                retry = call(action="ready", run="feat")
            self.assertEqual([task["nodes"] for task in retry["calls"]], [["api"]])

    def test_restart_does_not_treat_a_terminal_path_as_a_local_report(self) -> None:
        remote = Terminal("ssh", Answers({"output": "OMH_BACKEND_HOME=/home/runner\n", "returncode": 0}))
        with remote.modules(), homes() as home:
            self.out(home, time.time() - 10, probes=hermes_process(1200))
            record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            self.assertIn("handoff_root", record)
            handoff(home, "feat", "api", "A local file unrelated to the remote task")
            with patch_modules(hermes_process(9200)), patch.object(dag_tool, "backend_handoff") as probe:
                call(action="status", run="feat")
                retry = call(action="ready", run="feat")
                probe.assert_not_called()
                self.assertEqual([task["nodes"] for task in retry["calls"]], [["api"]])

    def test_a_node_whose_child_a_restart_ended_is_offered_again_at_once(self) -> None:
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            self.assertEqual(read_ledger(home.omh, PARENT)["children"][0]["host"],
                             {"pid": os.getpid(), "started": 1000, "machine": host_process.machine()})
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(5000)):
                status = call(action="status", run="feat")
                ready = call(action="ready", run="feat")
                start(home, "child-api-2", "sa-api-2", "Node api [dag:feat/api]", now=moment + 61)
                again = call(action="status", run="feat")
            attempts = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))["nodes"][0]["attempts"]
        self.assertEqual(status["nodes"][0]["state"], "handed_out")
        self.assertEqual([c["nodes"] for c in ready["calls"]], [["api"]])
        self.assertEqual(ready["calls"][0]["tasks"][0]["goal"], "Node api [dag:feat/api]")
        self.assertEqual(again["nodes"][0]["state"], "running")
        self.assertEqual([(attempt["n"], attempt["lost"]) for attempt in attempts], [(1, 1)])

    def test_a_child_that_came_back_before_the_restart_is_not_offered_again(self) -> None:
        """Mutation: drop the `"stop" in child` skip in `dag_tool._children`."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            stop(home, "child-api", now=moment + 30)
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(5000)):
                ready = call(action="ready", run="feat")
        self.assertEqual((ready["nodes"][0]["state"], ready["calls"]), ("returned", []))

    def test_a_child_that_came_back_under_a_rotated_parent_is_not_offered_again(self) -> None:
        """Hermes files the stop under the parent's current segment, which a rotating compaction made after the start.

        Mutation: drop the stop join in `dag_tool._children` (the node is offered, and its child runs twice).
        """
        from omh.plugin_bundle.omh.delegation_graph import build_delegation_graph

        moment = time.time()
        later = "20261020_160000_later"

        def call_in(session: str, **arguments: object) -> dict:
            return json.loads(dag_tool.omh_dag_handler(arguments, session_id=session))

        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            home.session(PARENT, "claude-opus-5-5")
            home.rotate(PARENT, later, at=moment + 10)
            stop(home, "child-api", parent=later, now=moment + 30)  # it came back before the restart
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(5000)):
                ready = call_in(later, action="ready", run="feat")
                status = call_in(later, action="status", run="feat")
            graph = build_delegation_graph(home.omh, home.hermes, later, now=moment + 60)
        self.assertEqual((ready["nodes"][0]["state"], ready["calls"]), ("returned", []))
        self.assertEqual(status["nodes"][0]["state"], "returned")
        self.assertEqual(next(node["status"] for node in graph["nodes"] if node.get("dag_node") == "api"), "returned",
                         "omh_dag and the graph read one stop")

    def test_a_child_that_came_back_in_its_own_continuation_is_not_offered_again(self) -> None:
        """Hermes rotated the child itself, so its stop names the continuation, not the session that started.

        Mutation: drop the continuation lookup in `dag_tool._children` (the node is offered, and its child runs twice).
        """
        from omh.plugin_bundle.omh.delegation_graph import build_delegation_graph

        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            home.session(PARENT, "claude-opus-5-5")
            home.session("child-api", "glm-5.3-flash", parent=PARENT)
            home.rotate("child-api", "child-api-b", at=moment + 10)
            stop(home, "child-api-b", now=moment + 30)  # it came back before the restart
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(5000)):
                ready = call(action="ready", run="feat")
                status = call(action="status", run="feat")
            graph = build_delegation_graph(home.omh, home.hermes, PARENT, now=moment + 60)
        self.assertEqual((ready["nodes"][0]["state"], ready["calls"]), ("returned", []))
        self.assertEqual(status["nodes"][0]["state"], "returned")
        self.assertEqual(next(node["status"] for node in graph["nodes"] if node.get("dag_node") == "api"), "returned",
                         "omh_dag and the graph read one stop")

    def test_a_child_that_came_back_in_its_own_continuation_settles_while_its_process_lives(self) -> None:
        """Mutation: read the lineage only for a child whose process is gone: the node reads running for good."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            home.session("child-api", "glm-5.3-flash", parent=PARENT)
            home.rotate("child-api", "child-api-b", at=moment + 10)
            stop(home, "child-api-b", now=moment + 30)
            handoff(home, "feat", "api")
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(1000)):
                accepted = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(accepted["status"], "ok", accepted)

    def test_a_childs_lineage_is_read_only_beside_an_unjoined_stop(self) -> None:
        """Mutation: read it for every child, or for every lost one (a state.db read on the common path)."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            with patch.object(dag_tool._kanban_board_reader, "conversation_session_ids", return_value=set()) as lineage:
                with patch_modules(hermes_process(1000)):  # still running
                    dag_tool._children(home.omh, [PARENT], home.hermes)
                with patch_modules(hermes_process(5000)):  # a restart ended it, and no stop is unjoined
                    dag_tool._children(home.omh, [PARENT], home.hermes)
                quiet = lineage.call_count
                stop(home, "child-elsewhere", now=moment + 30)  # a stop no start in this ledger names
                with patch_modules(hermes_process(5000)):
                    lost = dag_tool._children(home.omh, [PARENT], home.hermes)
        self.assertEqual((quiet, lineage.call_count), (0, 1))
        self.assertTrue(lost[0]["lost"])

    def test_two_children_under_one_pid_are_asked_about_apart_by_where_it_was_read(self) -> None:
        """Mutation: key the per-call answer by pid and start time only."""
        moment = time.time()
        with homes() as home:
            with patch_modules(hermes_process(1000)):
                with patch.object(host_process, "machine", return_value="linux:other-boot:pid:[4026532999]"):
                    start(home, "child-there", "sa-there", "There [dag:feat/api]", now=moment)
                start(home, "child-here", "sa-here", "Here [dag:feat/ui]", now=moment + 1)
            with patch_modules(hermes_process(5000)):
                lost = {child["child_session_id"]: bool(child.get("lost")) for child in dag_tool._children(home.omh, [PARENT])}
        self.assertEqual(lost, {"child-there": False, "child-here": True})

    def test_a_running_child_and_one_with_no_recorded_process_stay_running(self) -> None:
        moment = time.time()
        for name, started_in, later in (("still running", hermes_process(1000), hermes_process(1000)),
                                        ("started outside Hermes", NO_HERMES, hermes_process(5000))):
            with self.subTest(case=name), homes() as home:
                self.out(home, moment, probes=started_in)
                with patch.object(dag_tool.time, "time", return_value=moment + 6 * 3600), patch_modules(later):
                    ready = call(action="ready", run="feat")
                self.assertEqual((ready["nodes"][0]["state"], ready["calls"]), ("running", []))

    LINE = (f"Hermes restarted while node api ran, {dag_run.MAX_LOST_REOFFERS + 1} times, so it is not offered "
            "again: settle it failed or blocked.")

    def lose_until_spent(self, home, moment: float) -> None:
        """Hermes restarts while each child the node is offered to runs, until the node is not offered again."""
        self.out(home, moment, probes=hermes_process(1000))
        for n in range(dag_run.MAX_LOST_REOFFERS):
            at = moment + 1000 * (n + 1)
            with patch.object(dag_tool.time, "time", return_value=at), patch_modules(hermes_process(5000 * (n + 2))):
                self.assertEqual([c["nodes"] for c in call(action="ready", run="feat")["calls"]], [["api"]])
                start(home, f"child-api-{n}", f"sa-api-{n}", "Node api [dag:feat/api]", now=at + 1)

    def test_past_the_bound_the_parent_settles_a_node_that_keeps_losing_its_child(self) -> None:
        moment = time.time()
        with homes() as home:
            self.lose_until_spent(home, moment)
            with patch.object(dag_tool.time, "time", return_value=moment + 10_000), patch_modules(hermes_process(99_000)):
                spent = call(action="ready", run="feat")
                status = call(action="status", run="feat")
                settled = call(action="settle", run="feat", node="api", outcome="failed", reason="lost to restarts")
        self.assertEqual(spent["calls"], [])
        # Said on every action, `status` included, beside anything else the reply says.
        self.assertEqual((spent["say"], status["say"]), (self.LINE, self.LINE))
        self.assertEqual(settled["nodes"][0]["state"], "failed")
        self.assertNotIn(self.LINE, settled["say"])

    def test_the_settle_line_is_added_to_what_else_the_reply_says(self) -> None:
        """Mutation: let the settle line replace another say (a retry, an export, a full pool)."""
        moment = time.time()
        with homes() as home:
            self.lose_until_spent(home, moment)
            with patch.object(dag_tool.time, "time", return_value=moment + 10_000), patch_modules(hermes_process(99_000)):
                record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
                derived = dag_run.derive(record, dag_tool._children(home.omh, [PARENT]), moment + 10_000)
                said = json.loads(dag_tool._result("ready", record, derived, None, say="Another line."))["say"]
        self.assertEqual(said, f"Another line. {self.LINE}")

    def test_a_cancelled_run_does_not_ask_to_settle_its_lost_node(self) -> None:
        """Mutation: drop the `handed_out` state check from `lost_for_good`."""
        moment = time.time()
        with homes() as home:
            self.lose_until_spent(home, moment)
            with patch.object(dag_tool.time, "time", return_value=moment + 10_000), patch_modules(hermes_process(99_000)):
                cancelled = call(action="cancel", run="feat")
        self.assertEqual(cancelled["nodes"][0]["state"], "cancelled")
        self.assertNotIn(self.LINE, cancelled["say"])

    def test_a_lost_node_waiting_for_a_slot_is_told_to_wait_not_to_settle(self) -> None:
        """Mutation: say a node is not offered again before its losses reach the bound."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            slots_table(home, running=[("busy", os.getpid())])
            home.hermes.joinpath("config.yaml").write_text("delegation:\n  max_concurrent_children: 1\n")
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(5000)):
                ready = call(action="ready", run="feat")
        self.assertEqual((ready["calls"], ready["held_for_slots"]), ([], ["api"]))
        self.assertEqual(ready["say"], "No delegate_task slot is free; end the turn and call ready again after a "
                                       "completion.")


def resumable_table(home, rows: list[tuple[str, str, dict]], *, expires_at: float | None = None) -> None:
    """Hermes 0.23.2's `resumable_subagents` rows: (subagent id, state, record)."""
    home.execute("CREATE TABLE IF NOT EXISTS resumable_subagents (subagent_id TEXT PRIMARY KEY, state TEXT NOT NULL, "
                 "pinned INTEGER NOT NULL DEFAULT 0, stop_cause TEXT, owner_pid INTEGER, owner_started_at INTEGER, "
                 "record_json TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL, expires_at REAL)")
    for sid, state, record in rows:
        home.execute("INSERT OR REPLACE INTO resumable_subagents (subagent_id, state, record_json, created_at, "
                     "updated_at, expires_at) VALUES (?, ?, ?, 0, 0, ?)", (sid, state, json.dumps(record), expires_at))


def promised(**extra) -> dict:
    return {"auto_promised": True, "resume_mode": "AUTO_AT", "next_attempt_at": 1_900_000_000.0, "auto_attempts": 0,
            **extra}


class AutoResumeTests(unittest.TestCase):
    """Hermes' `delegation.auto_resume` continues a child a usage limit or a restart stopped, under the same id.

    Mutation: drop the `waiting_resume` read in `dag_tool._children`, mark such a child lost, let settle accept
    over it, or name it stuck.
    """

    def out(self, home, moment: float, *, probes: dict, role: str = "") -> None:
        slots_table(home)
        with patch.object(dag_tool.time, "time", return_value=moment), patch_modules(probes):
            call(action="define", run="feat", nodes=[node("api", role=role)])
            child_started(home, "feat", "api", now=moment + 1)

    def test_a_limit_stopped_child_hermes_will_resume_keeps_its_node_running(self) -> None:
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            stop(home, "child-api", "error", now=moment + 30)
            resumable_table(home, [("sa-api", "resumable", promised())])
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(1000)):
                ready = call(action="ready", run="feat")
                refused = call(action="settle", run="feat", node="api", outcome="failed", reason="limit")
        self.assertEqual((ready["nodes"][0]["state"], ready["calls"]), ("running", []))
        self.assertEqual(ready["nodes"][0]["waiting_resume"], {"at": 1_900_000_000.0, "attempt": 1})
        self.assertIn("do not dispatch it again", ready["say"])
        self.assertEqual(refused["status"], "refused")
        self.assertEqual(refused["reason"], "child_resume_pending")

    def test_a_child_hermes_will_resume_can_be_given_up_once_it_was_asked_to_stop(self) -> None:
        """The promise can outlive the stop: Hermes had claimed the resume, or could not reach its store. Mutation:
        keep no ask for a child that already has an end: every settle is refused, and asks for the same stop again."""
        moment = time.time()
        for answer in (NOT_LIVE, NOT_CONFIRMED):
            for outcome in ("failed", "blocked"):
                with self.subTest(answer=answer, outcome=outcome), homes() as home:
                    self.out(home, moment, probes=hermes_process(1000))
                    stop(home, "child-api", "error", now=moment + 30)
                    resumable_table(home, [("sa-api", "claimed", promised(auto_attempts=1))])
                    handoff(home, "feat", "api", "half of it")
                    with patch.object(dag_tool.time, "time", return_value=moment + 60), \
                            patch_modules(hermes_process(1000)):
                        before = call(action="settle", run="feat", node="api", outcome=outcome, reason="limit")
                        ask_stop(home, "sa-api", answer, now=moment + 50)
                        refused = call(action="settle", run="feat", node="api", outcome="accepted")
                        # A provider error offers the node again at once, beside the helper Hermes is about to resume.
                        again = call(action="settle", run="feat", node="api", outcome="failed", provider_error=True, reason="limit")
                        given_up = call(action="settle", run="feat", node="api", outcome=outcome, reason="limit")
                    for reply in (before, refused, again):
                        self.assertEqual((reply["status"], reply.get("reason")), ("refused", "child_resume_pending"), reply)
                    self.assertEqual(given_up["status"], "ok", given_up)

    def test_a_resume_that_waits_is_seen_behind_a_newer_helper_of_the_same_step(self) -> None:
        """Mutation: let the newest of the helpers asked to stop speak: the step goes out beside the resumed one."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            with patch_modules(hermes_process(1000)):
                start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 2)
                stop(home, "child-b", "error", now=moment + 30)
                resumable_table(home, [("sa-b", "resumable", promised())])
                start(home, "child-api", "sa-api", "Node api [dag:feat/api]", turn="turn-9", now=moment + 40)
                for helper in ("sa-b", "sa-api"):
                    ask_stop(home, helper, NOT_CONFIRMED, now=moment + 50)
                with patch.object(dag_tool.time, "time", return_value=moment + 60):
                    again = call(action="settle", run="feat", node="api", outcome="failed", provider_error=True, reason="limit")
                    given_up = call(action="settle", run="feat", node="api", outcome="failed", reason="limit")
        self.assertEqual((again["status"], again.get("reason")), ("refused", "child_resume_pending"), again)
        self.assertEqual(given_up["status"], "ok", given_up)

    def test_the_helper_that_ended_last_answers_for_a_shared_report(self) -> None:
        """Mutation: let the helper that started last answer: a continued one hides that the other cut the report short. Or let the last to end hide that the newest failed."""
        moment = time.time()
        for last, reason in (("error", "child_reported_failure"), ("completed", "child_reported_failure"), ("max_iterations", "child_budget_exhausted"),
                             ("interrupted", "child_reported_failure")):
            with self.subTest(last=last), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                with patch_modules(hermes_process(1000)):
                    start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 2)
                    stop(home, "child-api", "error" if last == "completed" else "completed", now=moment + 10)
                    start(home, "child-api", "sa-api", "Node api [dag:feat/api]", turn="", now=moment + 20)
                    stop(home, "child-api", "error" if last == "completed" else "completed", now=moment + 30)
                    if last in ("max_iterations", "interrupted"):  # a call that was waited for, whose stop never came
                        observe_delegate_call({
                            "tool_name": "delegate_task", "session_id": PARENT, "turn_id": "turn-3", "tool_call_id": "call-b",
                            "result": json.dumps({"results": [{"task_index": 0, "exit_reason": last,
                                                               "status": "interrupted" if last == "interrupted" else "completed",
                                                               "subagent_id": "sa-b"}]}),
                            **home.hooks()}, now=moment + 40)
                    else:
                        stop(home, "child-b", last, now=moment + 40)
                    handoff(home, "feat", "api", "half of it")
                    with patch.object(dag_tool.time, "time", return_value=moment + 60):
                        reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), reason, reply)

    def test_a_retry_of_an_older_omh_does_not_take_the_report_left_before_it(self) -> None:
        """Mutation: drop the date: a retry that was out during the update is accepted on the stopped attempt's file."""
        moment = int(time.time()) + 0.7
        with homes() as home:
            self.out(home, moment - 100, probes=hermes_process(1000))
            path = dag_run.record_path(home.omh, PARENT, "feat")
            record = dag_run.read_run(path)
            record["nodes"][0]["attempts"] = [
                {**record["nodes"][0]["attempts"][0], "outcome": "failed", "settled_at": moment - 50},
                {**record["nodes"][0]["attempts"][0], "n": 2, "handed_out_at": moment - 40}]
            dag_run.write_run(path, record)
            with patch_modules(hermes_process(1000)):
                child_started(home, "feat", "api", now=moment - 39)
                child_ended(home, "api", now=moment - 10)
                report = handoff(home, "feat", "api", "half of it")
                os.utime(report, (moment - 60, moment - 60))
                left = call(action="settle", run="feat", node="api", outcome="accepted")
                os.utime(report, (int(moment - 40), int(moment - 40)))  # written since, by a file system of whole seconds
                own = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual((left.get("reason"), own["status"]), ("handoff_missing", "ok"), left)

    def test_not_live_ends_a_helper_only_as_far_as_hermes_store_agrees(self) -> None:
        """Mutation: take "No live subagent" for the end: of a helper that waits for its turn, or over the end that the
        batch has stored already while its slowest helper works."""
        moment = time.time()
        for first, second, reason in (("error", "completed", None), ("completed", "error", "child_reported_failure"),
                                      ("completed", None, "child_running")):
            with self.subTest(first=first, second=second), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
                told = [{"task_index": 0, "status": second, "exit_reason": second, "duration_seconds": 20.0}] if second else []
                home.execute("INSERT INTO async_delegations VALUES ('deleg-1', ?, 'running', 0, '{}', 1000, ?)",
                             (PARENT, json.dumps({"partial": True, "results": told})))
                with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                    start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 10)
                    dispatched(home, ["sa-b"], now=moment + 10)
                    stop(home, "child-api", first, duration_ms=19_000, now=moment + 20)
                    ask_stop(home, "sa-b", NOT_LIVE, now=moment + 50)
                    handoff(home, "feat", "api", "half of it")
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                    self.assertEqual(reply.get("reason"), reason, reply)
                    if second is None:  # it can still be given up, and the refusal does not send it to ask again
                        self.assertIn("asked to stop already", reply["say"])
                        self.assertNotIn("action='stop'", reply["say"])
                        self.assertEqual(call(action="settle", run="feat", node="api", outcome="failed", reason="stuck")["status"], "ok")

    def test_a_stored_end_counts_when_a_crash_took_its_notice(self) -> None:
        """Mutation: read Hermes' stored result only of a helper that has a stop: the one that ended last reads as lost."""
        moment = time.time()
        for first, second, reason in (("error", "completed", None), ("completed", "error", "child_reported_failure")):
            with self.subTest(first=first, second=second), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
                told = [{"task_index": 0, "status": second, "exit_reason": second, "duration_seconds": 20.0}]
                home.execute("INSERT INTO async_delegations VALUES ('deleg-1', ?, 'unknown', 0, '{}', 1000, ?)",
                             (PARENT, json.dumps({"partial": True, "results": told})))
                with patch_modules(hermes_process(1000)):
                    start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 10)
                    dispatched(home, ["sa-b"], now=moment + 10)
                    stop(home, "child-api", first, duration_ms=19_000, now=moment + 20)
                    handoff(home, "feat", "api", "half of it")
                with patch_modules(hermes_process(5000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), reason, reply)

    def test_a_late_notice_of_a_good_end_does_not_hide_a_newer_failure(self) -> None:
        """Hermes tells the ends of a batch when its slowest is done, may hold a helper back before it runs and may
        tell no length. Mutation: let any order of the ends speak for the older helper."""
        moment = time.time()
        for compacted in (False, True):
            for good_ran in (10, 50, None):
                with self.subTest(compacted=compacted, good_ran=good_ran), homes() as home:
                    self.out(home, moment, probes=hermes_process(1000))
                    with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                        start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 2)
                        stop(home, "child-b", "error", duration_ms=28_000, now=moment + 30)
                        parent = PARENT
                        if compacted:
                            parent = "20261228_010000_later"
                            home.session(PARENT, "claude-opus-5-5")
                            home.rotate(PARENT, parent, at=moment + 60)
                        stop(home, "child-api", "completed", parent=parent, duration_ms=good_ran and good_ran * 1000, now=moment + 80)
                        handoff(home, "feat", "api", "half of it")
                        reply = json.loads(dag_tool.omh_dag_handler(
                            {"action": "settle", "run": "feat", "node": "api", "outcome": "accepted"}, session_id=parent))
                    self.assertEqual(reply.get("reason"), "child_reported_failure", reply)

    def test_a_check_step_counts_only_a_helper_known_to_have_run_it(self) -> None:
        """Of the two, `child-api` ends last by its length. Mutation: let it hide what speaks against the newest one."""
        moment = time.time()
        for tools, newest, used, reason in (((), "completed", "read_file", "verify_never_ran"), ((), "error", "terminal", "child_reported_failure"),
                                            (("terminal",), "completed", "read_file", "verify_never_ran"), ((), "completed", "terminal", None)):
            with self.subTest(tools=tools, newest=newest, used=used), homes() as home:
                self.out(home, moment, probes=hermes_process(1000), role="verify")
                with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                    start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 1)
                    stop(home, "child-b", newest, duration_ms=8_000, now=moment + 9, tools=(used, "write_file"))
                    stop(home, "child-api", "completed", duration_ms=10_000, now=moment + 11, tools=tools)
                    handoff(home, "feat", "api", "looks fine")
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), reason, reply)

    def test_a_failure_of_the_helper_made_last_stands_when_the_other_is_continued(self) -> None:
        """Hermes held the one made last back before it ran, so by its length it seems to end first. Mutation: ask the last start alone."""
        for ended, turn in itertools.product(("error", "completed"), ("", "turn-9")):
            with self.subTest(ended=ended, turn=turn), homes() as home:
                now = time.time() - 100
                self.out(home, now, probes=hermes_process(1000))
                home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
                with patch_modules(hermes_process(1000)):
                    start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=now + 10)
                    stop(home, "child-api", duration_ms=1000, now=now + 11)
                    start(home, "child-api", "sa-api", "Node api [dag:feat/api]", turn=turn, now=now + 12)
                    if turn:
                        dispatched(home, ["sa-api"], delegation_id="deleg-9", turn=turn, now=now + 12)
                        home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state, dispatched_at, result_json) VALUES (?, ?, ?, 0, ?)", (
                            "deleg-9", PARENT, "completed", json.dumps({"results": [{"task_index": 0, "status": "completed", "subagent_id": "sa-api", "duration_seconds": 3}]})))
                    stop(home, "child-api", duration_ms=3000, now=now + 15)
                    stop(home, "child-b", ended, duration_ms=3000, now=now + 18)
                    handoff(home, "feat", "api", "x")
                    settled = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(settled.get("reason"), "child_reported_failure" if ended == "error" else None, settled)

    def test_a_failure_stands_unless_it_was_told_before_the_good_end(self) -> None:
        """Which of two ended last is only known when one was told of before the other can have ended.
        Mutations: order them by their guessed ends; ask only the newest and the last made for a failure; let every older failure stand."""
        api, second, third = ("child-api", "sa-api"), ("child-b", "sa-b"), ("child-c", "sa-c")
        for name, starts, ends, reason in (
                # (who, start), (who, how it ended, how long it ran, when it was told)
                ("told before", ((second, 10),), ((api, "error", 0, 15), (second, "completed", 20, 30)), None),
                ("told late", ((second, 10),), ((second, "completed", 20, 30), (api, "error", 0, 80)), "child_reported_failure"),
                ("told before the good one was, which may have ended first", ((second, 10),),
                 ((api, "error", 10, 20), (second, "completed", 8, 40)), "child_reported_failure"),
                ("both continued, one held back", ((second, 5), (api, 10), (second, 12)),
                 ((second, "completed", 8, 20), (api, "error", 9.95, 20.05)), "child_reported_failure"),
                ("the middle one of three", ((second, 5), (third, 6)),
                 ((api, "completed", 30, 31), (third, "completed", 34, 40), (second, "error", 34, 41)), "child_reported_failure")):
            with self.subTest(name), homes() as home:
                now = time.time() - 200
                self.out(home, now, probes=hermes_process(1000))
                with patch_modules(hermes_process(1000)):
                    for (child, helper), at in starts:
                        start(home, child, helper, "Node api [dag:feat/api]", turn="", now=now + at)
                    for (child, _), status, seconds, at in ends:
                        stop(home, child, status, duration_ms=int(seconds * 1000), now=now + at)
                    handoff(home, "feat", "api", "done")
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), reason, reply)

    def test_a_helper_hermes_cut_off_did_not_end_when_it_began(self) -> None:
        """Mutation: read Hermes' filler of 0 ms as a running time: the good end before the cut decides."""
        moment = time.time()
        for status in ("interrupted", "error"):
            for noticed in (True, False):  # or only stored so far, while its batch goes on
                with self.subTest(status=status, noticed=noticed), homes() as home:
                    self.out(home, moment, probes=hermes_process(1000))
                    home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
                    cut = {"task_index": 0, "status": status, "summary": None, "duration_seconds": 0}
                    home.execute("INSERT INTO async_delegations VALUES ('deleg-1', ?, 'running', 0, '{}', 1000, ?)",
                                 (PARENT, json.dumps({"partial": True, "results": [cut]})))
                    with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                        start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 2)
                        dispatched(home, ["sa-b"], now=moment + 2)
                        stop(home, "child-api", "completed", duration_ms=9_000, now=moment + 10)
                        if noticed:
                            stop(home, "child-b", status, duration_ms=0, now=moment + 20)
                        handoff(home, "feat", "api", "half of it")
                        reply = call(action="settle", run="feat", node="api", outcome="accepted")
                    self.assertEqual(reply.get("reason"), "child_reported_failure", reply)

    def test_a_refused_task_keeps_its_place_so_no_helper_gets_anothers_result(self) -> None:
        """Mutation: count the helpers that started from 0: the one that works reads as ended, by its sibling's result."""
        moment = time.time()
        refused = [{"task_index": 0, "status": "error"}]
        units = [{"delegation_id": "deleg-1", "task_indexes": [1, 2]}]
        for told in ({"refused": refused}, {"refused": refused, "units": units}):
            with self.subTest(told=sorted(told)), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
                results = [*refused, {"task_index": 1, "status": "completed", "exit_reason": "completed", "duration_seconds": 5.0}]
                home.execute("INSERT INTO async_delegations VALUES ('deleg-1', ?, 'running', 0, '{}', 1000, ?)",
                             (PARENT, json.dumps({"partial": True, "results": results})))
                with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                    observe_delegate_call({
                        "tool_name": "delegate_task", "session_id": PARENT, "turn_id": "turn-3", "tool_call_id": "call-1",
                        "result": json.dumps({"status": "dispatched", "delegation_id": "deleg-1",
                                              "subagent_ids": ["sa-other", "sa-api"], **told}), **home.hooks()}, now=moment + 2)
                    handoff(home, "feat", "api", "half of it")
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), "child_running", reply)

    def test_a_late_stop_does_not_end_the_run_hermes_resumed(self) -> None:
        """Mutation: attach every stop: the one of the first run ends the second."""
        moment = time.time()
        for state, record, timed_out, reason in (
                ("running", {"run_origin": "auto"}, False, "child_running"),
                ("claimed", {"auto_claim": PARENT}, False, "child_running"),
                ("running", {"run_origin": "auto"}, True, "child_reported_failure"),
                ("completed", {"run_origin": "auto"}, False, "child_reported_failure")):
            with self.subTest(state=state, timed_out=timed_out), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                    start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 2)
                    start(home, "child-api", "sa-api", "Node api [dag:feat/api]", turn="", now=moment + 30)
                    resumable_table(home, [("sa-api", state, {"session_id": "child-api", **record})])
                    stop(home, "child-api", "timeout" if timed_out else "error", duration_ms=5_000, now=moment + 50)
                    stop(home, "child-b", "completed", duration_ms=48_000, now=moment + 50)
                    handoff(home, "feat", "api", "done")
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), reason, reply)

    def test_a_place_an_older_omh_saved_proves_no_end(self) -> None:
        """Mutation: read a stored result by `task_index`, which left the refused task out: a sibling's end is taken."""
        moment = time.time()
        for name, reason in (({}, "child_running"), ({"subagent_id": "sa-api"}, None)):
            with self.subTest(named=bool(name)), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
                ended = {"task_index": 1, "status": "completed", "exit_reason": "completed", "duration_seconds": 5.0, **name}
                home.execute("INSERT INTO async_delegations VALUES ('deleg-1', ?, 'running', 0, '{}', 1000, ?)",
                             (PARENT, json.dumps({"partial": True, "results": [ended]})))
                path = ledger_path(home.omh, PARENT)
                record = json.loads(path.read_text(encoding="utf-8"))
                record["children"][0].update(call_id="call-1", delegation_id="deleg-1", task_index=1)
                path.write_text(json.dumps(record), encoding="utf-8")
                with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                    handoff(home, "feat", "api", "done")
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), reason, reply)

    def test_a_call_that_returned_keeps_how_long_each_helper_ran(self) -> None:
        """Mutation: keep only the exit: without its stop the first to end counts as the last, and hides a failure."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 1)
                stop(home, "child-b", "error", duration_ms=40_000, now=moment + 60)
                results = [{"task_index": 0, "status": "completed", "exit_reason": "completed", "duration_seconds": 5.0,
                            "subagent_id": "sa-api"},
                           {"task_index": 1, "status": "error", "exit_reason": "error", "duration_seconds": 40.0,
                            "subagent_id": "sa-b"}]
                observe_delegate_call({
                    "tool_name": "delegate_task", "session_id": PARENT, "turn_id": "turn-3", "tool_call_id": "call-1",
                    "duration_ms": 60_000, "result": json.dumps({"results": results}), **home.hooks()}, now=moment + 61)
                handoff(home, "feat", "api", "half of it")
                reply = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(reply.get("reason"), "child_reported_failure", reply)

    def test_an_end_without_a_running_time_counts_from_when_it_was_stored(self) -> None:
        """Mutation: read a missing running time as 0: a forced stall counts as an end at the start."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            home.execute("ALTER TABLE async_delegations ADD COLUMN completed_at REAL")
            home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
            home.execute("INSERT INTO async_delegations VALUES ('deleg-1', ?, 'error', 0, '{}', 1000, ?, ?)",
                         (PARENT, moment + 60, json.dumps({"results": [{"task_index": 0, "status": "error", "error": "stalled"}]})))
            with patch_modules(hermes_process(1000)), patch.object(dag_tool.time, "time", return_value=moment + 90):
                observe_delegate_call({
                    "tool_name": "delegate_task", "session_id": PARENT, "turn_id": "turn-3", "tool_call_id": "call-1",
                    "result": json.dumps({"status": "dispatched", "delegation_id": "deleg-1", "subagent_ids": ["sa-api"]}),
                    **home.hooks()}, now=moment + 2)
                start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 3)
                stop(home, "child-b", "completed", duration_ms=20_000, now=moment + 23)
                handoff(home, "feat", "api", "half of it")
                reply = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(reply.get("reason"), "child_reported_failure", reply)

    def test_a_restart_does_not_undo_the_end_a_call_reported(self) -> None:
        """Mutation: call a helper lost that has an exit and no stop: it hides the failure that came after it."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            with patch_modules(hermes_process(1000)):
                start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 2)
                observe_delegate_call({
                    "tool_name": "delegate_task", "session_id": PARENT, "turn_id": "turn-3", "tool_call_id": "call-b",
                    "result": json.dumps({"results": [{"task_index": 0, "status": "completed", "exit_reason": "completed",
                                                       "subagent_id": "sa-b"}]}), **home.hooks()}, now=moment + 10)
                stop(home, "child-api", "error", now=moment + 30)
                handoff(home, "feat", "api", "half of it")
            with patch_modules(hermes_process(5000)), patch.object(dag_tool.time, "time", return_value=moment + 60):
                reply = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(reply.get("reason"), "child_reported_failure", reply)

    def test_a_helper_a_restart_cut_off_does_not_hide_the_other_ones_failure(self) -> None:
        """Mutation: let the one cut off answer whatever the other did: a failure is accepted, finished work sent out again."""
        moment = time.time()
        for ended, reason in (("error", "child_reported_failure"), ("completed", None)):
            with self.subTest(ended=ended), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                with patch_modules(hermes_process(1000)):
                    start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 2)
                    stop(home, "child-b", ended, now=moment + 30)
                with patch_modules(hermes_process(5000)), patch.object(dag_tool.time, "time", return_value=moment + 60):
                    again = call(action="ready", run="feat")
                    handoff(home, "feat", "api", "half of it")
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual((again["calls"], again["nodes"][0]["state"], reply.get("reason")), ([], "returned", reason), reply)

    def test_a_restart_does_not_hide_that_the_check_never_ran(self) -> None:
        """Mutation: let the helper a restart cut off answer for a check step whose other helper only read and wrote."""
        moment = time.time()
        for used, reason in (("write_file", "verify_never_ran"), ("terminal", None)):
            with self.subTest(used=used), homes() as home:
                slots_table(home)
                with patch.object(dag_tool.time, "time", return_value=moment), patch_modules(hermes_process(1000)):
                    call(action="define", run="feat", nodes=[node("api", role="verify")])
                    child_started(home, "feat", "api", now=moment + 1)
                    start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=moment + 2)
                    observe_subagent_stop({
                        "parent_session_id": PARENT, "parent_turn_id": "turn-3", "child_session_id": "child-b",
                        "child_status": "completed", "duration_ms": 28_000,
                        "tool_call_history": [{"tool": "read_file"}, {"tool": used}], **home.hooks()}, now=moment + 30)
                    handoff(home, "feat", "api", "looks good")
                with patch_modules(hermes_process(5000)), patch.object(dag_tool.time, "time", return_value=moment + 60):
                    reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), reason, reply)

    def test_a_late_not_running_does_not_outrank_the_other_helpers_failure(self) -> None:
        """Mutation: take the time of that answer for the helper's end. One that began after the failure replaced it."""
        moment = time.time()
        for began, reason in ((moment + 2, "child_reported_failure"), (moment + 40, None)):
            with self.subTest(replaced=reason is None), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                with patch_modules(hermes_process(1000)):
                    if reason:
                        start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=began)
                    stop(home, "child-api", "error", now=moment + 30)
                    if not reason:
                        start(home, "child-b", "sa-b", "Node api [dag:feat/api]", now=began)
                    ask_stop(home, "sa-b", NOT_LIVE, now=moment + 50)
                    handoff(home, "feat", "api", "half of it")
                    with patch.object(dag_tool.time, "time", return_value=moment + 60):
                        reply = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(reply.get("reason"), reason, reply)

    def test_a_clock_set_back_does_not_hide_a_continued_helper(self) -> None:
        """Mutation: bind a numbered helper by its start: the step is accepted while it runs, or after it failed."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            with patch_modules(hermes_process(1000)):
                stop(home, "child-api", now=moment + 10)
                start(home, "child-api", "sa-api", "Node api [dag:feat/api]", turn="", now=moment - 60)
                handoff(home, "feat", "api", "half of it")
                with patch.object(dag_tool.time, "time", return_value=moment + 60):
                    running = call(action="settle", run="feat", node="api", outcome="accepted")
                    stop(home, "child-api", "error", now=moment - 30)
                    failed = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual((running.get("reason"), failed.get("reason")), ("child_running", "child_reported_failure"))

    def test_a_restart_ended_child_hermes_will_resume_is_not_lost_or_offered_again(self) -> None:
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            resumable_table(home, [("sa-api", "claimed", promised(resume_mode="AUTO_ON_BOOT", auto_attempts=1))])
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(5000)):
                ready = call(action="ready", run="feat")
            attempts = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))["nodes"][0]["attempts"]
        self.assertEqual((ready["nodes"][0]["state"], ready["calls"]), ("running", []))
        self.assertEqual(ready["nodes"][0]["waiting_resume"], {"at": None, "attempt": 1})
        self.assertNotIn("lost", attempts[0])

    def test_the_resumed_runs_success_settles_as_accepted(self) -> None:
        """The whole path: limit stop, resume under the same id, completed stop, accepted."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            stop(home, "child-api", "error", now=moment + 30)
            resumable_table(home, [("sa-api", "resumable", promised())])
            with patch_modules(hermes_process(1000)):
                start(home, "child-api", "sa-api", "Node api [dag:feat/api]", turn="", now=moment + 3600)
            resumable_table(home, [("sa-api", "running", {"auto_promised": False})])
            stop(home, "child-api", "completed", now=moment + 3700)
            handoff(home, "feat", "api")
            with patch.object(dag_tool.time, "time", return_value=moment + 3800), patch_modules(hermes_process(1000)):
                settled = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(settled["nodes"][0]["state"], "accepted")

    def test_a_run_hermes_resumed_by_itself_ends_as_its_own_result_says(self) -> None:
        """Its notice says `completed` of a spent budget and a wrong answer too. Mutation: read no unit from Hermes' record."""
        moment = time.time()
        for ended, state in (({"exit_reason": "max_iterations", "truncated": True}, "refused"), ({"schema_valid": False}, "refused"),
                             ({"exit_reason": "completed", "schema_valid": True}, "ok")):
            with self.subTest(ended=ended), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                for column in ("completed_at REAL", "result_json TEXT"):
                    home.execute(f"ALTER TABLE async_delegations ADD COLUMN {column}")
                dispatched(home, ["sa-api", "sa-other"], now=moment + 2)
                with patch_modules(hermes_process(1000)):
                    start(home, "child-api", "sa-api", "Node api [dag:feat/api]", turn="", now=moment + 40)
                record = {"session_id": "child-api", "run_origin": "auto", "unit_id": "deleg-resumed", "task_index": 0}
                resumable_table(home, [("sa-api", "running", record)])
                stop(home, "child-api", "error", now=moment + 50)  # the batch reports its first run late
                resumable_table(home, [("sa-api", "done", record)])
                home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state, completed_at, result_json) VALUES ('deleg-resumed', ?, 'completed', ?, ?)",
                             (PARENT, moment + 90, json.dumps({"results": [{"task_index": 0, "subagent_id": "sa-api", "status": "completed", **ended}]})))
                stop(home, "child-api", "completed", now=moment + 90)
                handoff(home, "feat", "api")
                with patch.object(dag_tool.time, "time", return_value=moment + 100), patch_modules(hermes_process(1000)):
                    settled = call(action="settle", run="feat", node="api", outcome="accepted")
                self.assertEqual(settled["status"], state, settled)

    def test_no_promise_keeps_the_old_rules(self) -> None:
        """A child Hermes gave up on, never promised, or whose record expired: lost after a restart, failed stop."""
        moment = time.time()
        cases = (("gave up", "resumable", promised(auto_gave_up="gave up after 2 automatic attempts"), None),
                 ("never promised", "resumable", promised(auto_promised=False), None),
                 ("stopped by the parent", "stopped", promised(), None),
                 ("expired", "resumable", promised(), moment - 1))
        for name, state, record, expires in cases:
            with self.subTest(case=name), homes() as home:
                self.out(home, moment, probes=hermes_process(1000))
                resumable_table(home, [("sa-api", state, record)], expires_at=expires)
                with patch.object(dag_tool.time, "time", return_value=moment + 60), \
                        patch_modules(hermes_process(5000)):
                    ready = call(action="ready", run="feat")
                self.assertEqual([c["nodes"] for c in ready["calls"]], [["api"]])
                self.assertNotIn("waiting_resume", ready["nodes"][0])

    def test_a_hermes_without_the_table_reads_nothing(self) -> None:
        """Hermes before 0.23.2: no `resumable_subagents`, the restart rule as it was."""
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            with patch.object(dag_tool.time, "time", return_value=moment + 60), patch_modules(hermes_process(5000)):
                ready = call(action="ready", run="feat")
        self.assertEqual([c["nodes"] for c in ready["calls"]], [["api"]])

    def test_a_waiting_node_is_not_named_stuck(self) -> None:
        moment = time.time()
        with homes() as home:
            self.out(home, moment, probes=hermes_process(1000))
            stop(home, "child-api", "error", now=moment + 30)
            resumable_table(home, [("sa-api", "resumable", promised())])
            with patch.object(dag_tool.time, "time", return_value=moment + 5 * 3600), \
                    patch_modules(hermes_process(1000)):
                status = call(action="status", run="feat")
        self.assertNotIn("stuck", status)


CODING = [
    node("plan", category="unspecified-low", label="Plan the change"),
    node("api", depends_on=("plan",), scope=("src/api.py",), owner="codex"),
    node("ui", depends_on=("plan",), scope=("src/ui.py",), owner="codex"),
    node("review", role="review", depends_on=("plan",), scope=("docs/review.md",), label="Review the plan"),
    node("verify", category="unspecified-high", depends_on=("api", "ui", "review"), label="Verify the feature"),
]


def choose(home, *owners: str) -> tuple[str, ...]:
    """This turn's dag-ulw request names ``owners``, as `pre_llm_call` records it for the session."""
    return note_turn_owners(PARENT, "/dag-ulw build it with " + " and ".join(owners))


def new_request(text: str = "/dag-ulw build it") -> None:
    """The person's next turn, which names no owner unless ``text`` does."""
    note_turn_owners(PARENT, text)


def router_record(owner: str, *, accepted: bool = False) -> dict:
    """A fresh, valid choice the router writes for `omh chat` or `omh coding`: another request's choice."""
    from datetime import datetime, timezone

    moment = datetime.now(timezone.utc).isoformat()
    if accepted:
        return owner_preference.record_accepted_explicit_choice(
            None, route_family=OWNER_PREFERENCE_ROUTE_FAMILY, selected_owner=owner, occurred_at=moment)
    return owner_preference.record_in_message_explicit_naming(
        None, route_family=OWNER_PREFERENCE_ROUTE_FAMILY, selected_owner=owner,
        naming_cue=f"named_executor:{owner}", occurred_at=moment)


def put_record(home, state: object) -> None:
    path = home.omh.joinpath(*owner_preference.OWNER_PREFERENCE_PATH_SEGMENTS)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


class ExportTests(unittest.TestCase):
    """The coding owner the defining request named takes its coding nodes; everything else stays on delegate_task."""

    def _planned(self, home) -> dict:
        slots_table(home)  # ten free slots: the pool has room, and the coding nodes still go to the owner
        call(action="define", run="feat", goal="ship the export feature", nodes=CODING)
        handoff(home, "feat", "plan")
        return call(action="settle", run="feat", node="plan", outcome="accepted")

    def test_with_a_chosen_owner_coding_nodes_go_to_export_and_the_rest_to_delegate_task(self) -> None:
        with homes() as home:
            choose(home, "codex")
            ready = self._planned(home)
            exported = call(action="export", run="feat", owner="codex")
            payload = json.loads(Path(exported["fanout"]["units_file"]).read_text(encoding="utf-8"))
        self.assertEqual([c["nodes"] for c in ready["calls"]], [["review"]])
        self.assertEqual(ready["export"], {"owner": "codex", "nodes": ["api", "ui"],
                                           "next": {"tool": "omh_dag", "action": "export", "owner": "codex"}})
        self.assertIn("omh_dag action=export owner=codex", ready["say"])
        self.assertEqual(exported["status"], "ok", exported)
        self.assertEqual([unit["unit_id"] for unit in payload["units"]], ["api", "ui"])
        rows = {row["id"]: row["state"] for row in exported["nodes"]}
        self.assertEqual((rows["api"], rows["ui"], rows["verify"]), ("handed_out", "handed_out", "waiting"))

    def test_export_keeps_the_restarted_review_pending_for_the_parent(self) -> None:
        with homes() as home:
            choose(home, "codex")
            before = time.time() - 10
            with patch_modules(hermes_process(1200)), patch.object(time, "time", return_value=before):
                self._planned(home)
                child_started(home, "feat", "review", now=before + 1)
            path = handoff(home, "feat", "review", "Checked the plan against the release criteria.").resolve()
            with patch_modules(hermes_process(9200)):
                result = call(action="export", run="feat", owner="codex")
            self.assertEqual(result["status"], "ok")
            self.assertIn(str(path), result["say"])
            self.assertIn("settle", result["say"])
            units = json.loads(Path(result["fanout"]["units_file"]).read_text(encoding="utf-8"))["units"]
            self.assertEqual({unit["unit_id"] for unit in units}, {"api", "ui"})

    def test_without_a_record_every_node_runs_on_delegate_task_and_nothing_spawns(self) -> None:
        with homes() as home, patch("subprocess.Popen") as popen, patch("subprocess.run") as run:
            ready = self._planned(home)
            refused = call(action="export", run="feat", owner="codex")
            folder = dag_run.handoff_path(home.omh, PARENT, "feat", "x").parent
            files = sorted(path.name for path in folder.iterdir())
        self.assertEqual(sorted(node_id for c in ready["calls"] for node_id in c["nodes"]), ["api", "review", "ui"])
        self.assertNotIn("export", ready)
        self.assertEqual(refused["reason"], "owner_not_chosen")
        self.assertEqual(files, ["plan.md"])
        popen.assert_not_called()
        run.assert_not_called()

    def test_export_round_trips_into_a_fanout_contract(self) -> None:
        nodes = [node("api", scope=("src/api.py",), owner="codex"), node("ui", scope=("src/ui.py",), owner="codex"),
                 node("docs", depends_on=("api",), scope=("docs/api.md",), owner="codex"),
                 node("verify", role="verify", depends_on=("api", "ui", "docs"))]
        with homes() as home:
            slots_table(home)
            choose(home, "codex")
            defined = call(action="define", run="feat", goal="ship the export feature", nodes=nodes)
            result = call(action="export", run="feat", owner="codex")
            payload = json.loads(Path(result["fanout"]["units_file"]).read_text(encoding="utf-8"))
            goal = Path(result["fanout"]["goal_file"]).read_text(encoding="utf-8")
        self.assertIn("ship the export feature", goal)
        self.assertEqual(defined["calls"], [])
        self.assertEqual(defined["export"]["nodes"], ["api", "ui"])
        self.assertEqual(result["status"], "ok", result)
        # docs waits only on api, which goes in the same batch: the contract keeps the order.
        self.assertEqual([unit["unit_id"] for unit in payload["units"]], ["api", "ui", "docs"])
        contract = build_fanout_contract(goal, payload["units"])
        self.assertEqual(contract["fanout_id"], result["fanout"]["fanout_id"])
        self.assertEqual(contract["merge_plan"]["merge_order"], ["api", "ui", "docs"])
        self.assertEqual({unit["unit_id"]: unit["depends_on"] for unit in contract["units"]},
                         {"api": [], "ui": [], "docs": ["api"]})
        rows = {row["id"]: row["state"] for row in result["nodes"]}
        self.assertEqual(rows["api"], "handed_out")
        self.assertEqual(rows["verify"], "waiting")

    def test_a_second_export_in_one_run_keeps_the_first_exports_files(self) -> None:
        # api goes first; ui waits on a native node, so it goes in a second export once that node passed. The first
        # export's prepare or dispatch may not have run yet: its goal file must still be the one its id was made from.
        nodes = [node("api", scope=("src/api.py",), owner="codex"),
                 node("notes", depends_on=("api",), label="Write the notes"),
                 node("ui", depends_on=("notes",), scope=("src/ui.py",), owner="codex"),
                 node("verify", role="verify", depends_on=("ui",))]
        with homes() as home:
            slots_table(home)
            choose(home, "codex")
            call(action="define", run="feat", goal="ship the export feature", nodes=nodes)
            first = call(action="export", run="feat", owner="codex")
            for node_id in ("api", "notes"):
                handoff(home, "feat", node_id)
                call(action="settle", run="feat", node=node_id, outcome="accepted")
            second = call(action="export", run="feat", owner="codex")
            exports = [
                (result["fanout"], json.loads(Path(result["fanout"]["units_file"]).read_text(encoding="utf-8"))["units"],
                 Path(result["fanout"]["goal_file"]).read_text(encoding="utf-8"))
                for result in (first, second)
            ]
        self.assertEqual([[unit["unit_id"] for unit in units] for _fanout, units, _goal in exports], [["api"], ["ui"]])
        self.assertNotEqual(exports[0][0]["units_file"], exports[1][0]["units_file"])
        self.assertNotEqual(exports[0][0]["goal_file"], exports[1][0]["goal_file"])
        for fanout, units, goal in exports:
            self.assertEqual(build_fanout_contract(goal, units)["fanout_id"], fanout["fanout_id"])
            self.assertIn(fanout["fanout_id"], fanout["units_file"])

    def test_an_export_after_an_escalation_names_the_report_that_settle_reads(self) -> None:
        """Mutation: write the goal before the attempt is handed out: it names the escalated attempt's report."""
        with homes() as home:
            slots_table(home)
            choose(home, "codex")
            call(action="define", run="feat", goal="ship it", nodes=[
                node("api", scope=("src/api.py",), owner="codex", prompt=f"{PROMPT}\nReport in {{{{handoff}}}}"),
                node("verify", role="verify", depends_on=("api",))])
            for number, name in enumerate(("api.md", "api.2.md")):
                exported = call(action="export", run="feat", owner="codex")
                self.assertEqual(exported["status"], "ok", exported)
                goal = Path(exported["fanout"]["goal_file"]).read_text(encoding="utf-8")
                self.assertRegex(goal, rf"Report in \S+[\\/]feat[\\/]{re.escape(name)}\n")
                if not number:
                    call(action="settle", run="feat", node="api", outcome="escalated", reason="which store?")
            self.assertEqual(handoff(home, "feat", "api").name, "api.2.md")
            accepted = call(action="settle", run="feat", node="api", outcome="accepted")
        self.assertEqual(accepted["status"], "ok", accepted)

    def test_an_accepted_retry_is_found_under_the_name_an_older_omh_reads(self) -> None:
        """Mutations: publish in one of the two ways to settle only; publish a verify step, whose old report must not count."""
        for batch, outcome in itertools.product((False, True), ("accepted", "failed")):
            with self.subTest(batch=batch, outcome=outcome), homes() as home:
                slots_table(home)
                call(action="define", run="feat", nodes=[node("api", scope=("src/api.py",)), node("check", role="verify", depends_on=("api",))])
                for name, end in (("api", outcome), ("check", "accepted")):
                    first = handoff(home, "feat", name)
                    call(action="settle", run="feat", node=name, outcome="escalated", reason="which store?")
                    own = handoff(home, "feat", name)
                    own.write_text("the retry", encoding="utf-8")
                    self.assertEqual((first.name, own.name, first.exists()), (f"{name}.md", f"{name}.2.md", False))
                    item = {"node": name, "outcome": end}
                    settled = call(action="settle", run="feat", **({"settles": [item]} if batch else item))
                    self.assertEqual(settled["status"], "ok", settled)
                    self.assertEqual(first.exists(), (name, end) == ("api", "accepted"))
                    if end == "failed":
                        break

    def test_a_remote_runs_reports_move_no_file_of_this_host(self) -> None:
        """Mutations: leave the terminal out of `own_name` or `publish_report`: its paths can name files here."""
        for fields in ({}, {"backend": "ssh"}, {"backend": "docker", "handoff_root": "root"}):
            with self.subTest(**fields), homes() as home:
                slots_table(home)
                call(action="define", run="feat", nodes=[node("api", scope=("src/api.py",)), node("check", role="verify", depends_on=("api",))])
                record = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
                record.update({key: str(home.omh / value) if key == "handoff_root" else value for key, value in fields.items()})
                api = record["nodes"][0]
                first = {"n": 1, "outcome": "interrupted"}
                api["attempts"] = [first, {"n": 2, "report": 2, "outcome": "accepted"}]
                old, new = (Path(dag_run.node_handoff(record, home.omh, "api", attempt)) for attempt in api["attempts"])
                old.parent.mkdir(parents=True, exist_ok=True)
                old.write_text("first", encoding="utf-8")
                new.write_text("second", encoding="utf-8")
                dag_run.own_name(record, api, first, home.omh)
                self.assertEqual((old.exists(), first.get("report")), (True, None) if fields else (False, 1))
                old.write_text("first", encoding="utf-8")
                dag_run.publish_report(record, api, home.omh)
                self.assertEqual((old.read_text(encoding="utf-8"), new.read_text(encoding="utf-8")), ("first" if fields else "second", "second"))

    def test_an_exported_node_is_never_handed_to_delegate_task(self) -> None:
        with homes() as home:
            choose(home, "codex")
            self._planned(home)
            moment = time.time()
            with patch.object(dag_tool.time, "time", return_value=moment):
                call(action="export", run="feat", owner="codex")
            # Past the ten minutes after which a node no child took is offered again: an exported node is not.
            with patch.object(dag_tool.time, "time", return_value=moment + dag_run.HANDOUT_STALE_SECONDS + 1):
                later = call(action="ready", run="feat")
        offered = {node_id for c in later["calls"] for node_id in c["nodes"]}
        self.assertFalse(offered & {"api", "ui"}, later["calls"])
        self.assertNotIn("export", later)

    def test_a_choice_counts_only_for_the_request_that_defined_the_run(self) -> None:
        # Mutation: read a router record again, or keep an earlier turn's naming; either case then exports.
        records = {"omh chat naming": router_record("codex"), "accepted answer": router_record("codex", accepted=True)}
        for label, state in records.items():
            with self.subTest(label), homes() as home:
                put_record(home, state)
                ready = self._planned(home)
                self.assertNotIn("export", ready)
                self.assertEqual(ready["exports"], [])
                self.assertIn("Node api names codex, which the request that defined this run did not name",
                              ready["say"])
                self.assertEqual(call(action="export", run="feat", owner="codex")["reason"], "owner_not_chosen")
        with self.subTest("an earlier request's naming"), homes() as home:
            choose(home, "codex")
            new_request()
            ready = self._planned(home)
            self.assertEqual(ready["exports"], [])
            self.assertEqual(call(action="export", run="feat", owner="codex")["reason"], "owner_not_chosen")

    def test_the_defining_requests_choice_holds_for_the_runs_later_turns_only(self) -> None:
        with homes() as home:
            choose(home, "codex")
            ready = self._planned(home)
            new_request("/dag-ulw build the next feature")
            self.assertEqual(call(action="status", run="feat")["export"]["nodes"], ["api", "ui"])
            self.assertEqual(call(action="export", run="feat", owner="codex")["status"], "ok")
            call(action="define", run="next", nodes=[node("db", scope=("src/db.py",), owner="codex")])
            later = call(action="export", run="next", owner="codex")
        self.assertEqual(ready["export"]["nodes"], ["api", "ui"])
        self.assertEqual(later["reason"], "owner_not_chosen")

    def test_a_cancelled_run_is_not_defined_again_and_a_new_id_takes_the_owner(self) -> None:
        # Mutation: let `define` reuse a cancelled run with the same nodes; it then answers "already defined" with
        # no owners, and every later call is refused as cancelled.
        with homes() as home:
            call(action="define", run="feat", nodes=CODING)
            call(action="cancel", run="feat")
            choose(home, "codex")
            again = call(action="define", run="feat", nodes=CODING)
            fresh = call(action="define", run="feat-codex", nodes=CODING)
            stored = json.loads(dag_run.record_path(home.omh, PARENT, "feat-codex").read_text(encoding="utf-8"))
        self.assertEqual((again["status"], again["reason"]), ("refused", "run_cancelled"), again)
        self.assertIn("new run id", again["say"])
        self.assertEqual(fresh["status"], "ok", fresh)
        self.assertEqual(stored["owners"], ["codex"])

    def test_a_run_record_keeps_only_known_owners(self) -> None:
        with homes() as home:
            choose(home, "codex")
            call(action="define", run="feat", nodes=CODING)
            path = dag_run.record_path(home.omh, PARENT, "feat")
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(stored["owners"], ["codex"])
            for owners in ("codex", ["gemini"], [1]):
                with self.subTest(owners=owners):
                    path.write_text(json.dumps({**stored, "owners": owners}), encoding="utf-8")
                    self.assertIsNone(dag_run.read_run(path))

    def test_the_opaque_reference_check_is_the_routers(self) -> None:
        from omh.plugin_bundle.omh import owner_preference_record as bundle
        from omh.system import metadata_safety as core

        self.assertEqual(bundle.OPAQUE_REFERENCE.pattern, core._OPAQUE_REFERENCE.pattern)
        self.assertEqual(bundle.SENSITIVE_MARKERS, core._SENSITIVE_MARKERS)
        self.assertEqual([(p.pattern, p.flags) for p in bundle.SECRET_VALUE_PATTERNS],
                         [(p.pattern, p.flags) for p in (core._COMMON_SECRET_PREFIX, core._PLATFORM_SECRET_PREFIX,
                                                         core._AWS_ACCESS_KEY, core._GOOGLE_API_KEY)])

    def test_more_than_four_units_need_a_spawn_plan(self) -> None:
        nodes = [node(f"part{index}", scope=(f"src/part{index}.py",), owner="codex") for index in range(5)]
        plan = {field: "five disjoint files" for field in dag_tool.SPAWN_PLAN_FIELDS}
        with homes() as home:
            slots_table(home)
            choose(home, "codex")
            call(action="define", run="feat", nodes=nodes)
            refused = call(action="export", run="feat", owner="codex")
            exported = call(action="export", run="feat", owner="codex", spawn_plan=plan)
        self.assertEqual(refused["reason"], "spawn_plan_required")
        self.assertEqual(exported["status"], "ok", exported)

    def test_constants_held_against_the_router_and_the_fanout_contract(self) -> None:
        self.assertEqual(set(dag_tool.EXTERNAL_OWNERS), set(EXTERNAL_CLI_PROFILES))
        self.assertEqual(dag_tool.SPAWN_PLAN_THRESHOLD, FANOUT_SPAWN_PLAN_THRESHOLD)
        self.assertEqual(dag_tool.SPAWN_PLAN_FIELDS, FANOUT_SPAWN_PLAN_FIELDS)


class StateDbTests(unittest.TestCase):
    def test_the_slot_read_is_read_only(self) -> None:
        with homes() as home:
            slots_table(home, running=[("deleg_a", os.getpid())])
            before = home.hermes.joinpath("state.db").read_bytes()
            dag_tool.free_slots(home.hermes)
            self.assertEqual(home.hermes.joinpath("state.db").read_bytes(), before)
            connection = sqlite3.connect(home.hermes / "state.db")
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM async_delegations").fetchone()[0], 1)
            connection.close()


if __name__ == "__main__":
    unittest.main()
