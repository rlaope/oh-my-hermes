"""A card's own contract: no start without one, no close until its check passes (`card_contract: on`).

The board is a stock-schema SQLite file. ``_Host`` stands in for the two Hermes modules OMH calls to block or
reopen a card; the last class runs the same rules through an installed Hermes when there is one.
"""

from __future__ import annotations

from contextlib import closing, redirect_stderr
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock

from _delegation_state import SCHEMA
from _kanban_stock import isolated_stock_command, isolated_stock_env
from _local_package import load_local_package
from _platform_support import requires_posix
from _module_patch import patch_modules
from test_kanban_lifecycle_e2e import _STOCK_SCHEMA_SQL, _commit_file, _git, _init_repo

load_local_package()

from omh.plugin_bundle.omh import card_contract, check_command, kanban_lifecycle, persistent_objectives  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import observe_delegate_call  # noqa: E402
from omh.plugin_bundle.omh.hooks import ecosystem_hooks, llm_hooks, session_hooks  # noqa: E402
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call  # noqa: E402

TASK = "t_1111aaaa"
CARD = """**Goal:** the value is two
**Constraints:** standard library only
**Done when:** WHEN app.py is read THEN VALUE is 2. `git grep -q "VALUE = 2" -- app.py`
**Evidence:** the check's exit code
**Known facts:** app.py holds VALUE
"""
CHECK = "git grep -q 'VALUE = 2' -- app.py"
ON = "plugins:\n  load_timeout_seconds: 120\n  enabled: [omh]\n  entries:\n    omh:\n      settings:\n        card_contract: \"on\"\n"


def _read(body: object) -> tuple[str, list[str]]:
    problem, checks = card_contract.read(body)
    return problem, [check["check_id"] for check in checks]


def _remove(folder: Path) -> None:
    """Git's object files are read-only, and Windows deletes no such file."""
    for path in folder.rglob("*"):
        if path.is_file():
            path.chmod(0o600)
    shutil.rmtree(folder)


class CardTextTests(unittest.TestCase):
    def test_a_full_card_names_its_check(self) -> None:
        self.assertEqual(_read(CARD), ("", [CHECK]))

    def test_every_missing_field_is_named_in_one_line(self) -> None:
        problem, _ = _read("just do it")
        self.assertTrue(problem.startswith("missing goal, constraints, done when, evidence, known facts ("), problem)
        problem, _ = _read(CARD.replace("standard library only", "").replace("app.py holds VALUE", " - "))
        self.assertTrue(problem.startswith("missing constraints, known facts ("), problem)
        self.assertTrue(_read(CARD.replace("the check's exit code", "TBD"))[0].startswith("missing evidence ("))

    def test_done_when_needs_a_command_that_can_fail(self) -> None:
        for words in ("it looks good", "the `users` table has an `id`", "`true`", "`echo done`"):
            with self.subTest(words=words):
                problem, checks = _read(CARD.replace("`git grep -q \"VALUE = 2\" -- app.py`", words))
                self.assertIn("done when names no command", problem)
                self.assertEqual(checks, [])

    def test_a_command_omh_will_not_run_says_why(self) -> None:
        for command, why in (("git push", "forbidden_git_verb:push"), ("no-such-program --version", "not a test program OMH knows")):
            with self.subTest(command=command):
                self.assertIn(why, _read(CARD.replace("git grep -q \"VALUE = 2\" -- app.py", command))[0])

    def test_headings_lists_and_plain_labels_read_alike(self) -> None:
        plain = CARD.replace("**", "")
        fenced = CARD.replace("`git grep -q \"VALUE = 2\" -- app.py`", "\n```sh\ngit grep -q \"VALUE = 2\" -- app.py\n```")
        numbered = "\n".join(f"{n}. {line}" for n, line in enumerate(plain.splitlines(), 1))
        headings = plain.replace("Goal:", "## Goal\n").replace("Constraints:", "## Constraints\n").replace(
            "Done when:", "## Done when\n").replace("Evidence:", "## Evidence\n").replace("Known facts:", "## Known facts\n")
        for name, body in (("plain", plain), ("fenced", fenced), ("numbered", numbered), ("headings", headings)):
            with self.subTest(name=name):
                self.assertEqual(_read(body), ("", [CHECK]))


class _Host:
    """`hermes_cli.kanban_db` and `kanban_db_connect` as far as OMH calls them, on the stock schema."""

    def __init__(self, db: Path) -> None:
        connect, board = ModuleType("hermes_cli.kanban_db_connect"), ModuleType("hermes_cli.kanban_db")
        connect.connect_closing = lambda board=None: closing(sqlite3.connect(db))
        board.write_txn = lambda conn: conn
        board.block_task = self._block
        board.add_comment = self._comment
        board.invalidate_descendants_for_parent_reopen = lambda conn, task_id, author: None
        package = ModuleType("hermes_cli")
        package.kanban_db, package.kanban_db_connect = board, connect
        # A real Hermes on the path must not answer for its own half of these modules.
        self.modules = {"hermes_constants": None, "hermes_cli": package, "hermes_cli.kanban_db": board, "hermes_cli.kanban_db_connect": connect}
        self.board, self.reasons = board, []

    def _block(self, conn: sqlite3.Connection, task_id: str, *, reason: str, kind: str, expected_run_id: int | None) -> bool:
        with conn:
            changed = conn.execute(
                "UPDATE tasks SET status = 'blocked', block_kind = ?, current_run_id = NULL "
                "WHERE id = ? AND status IN ('running', 'ready') AND (? IS NULL OR current_run_id = ?)",
                (kind, task_id, expected_run_id, expected_run_id)).rowcount
        if changed:
            self.reasons.append(reason)
        return bool(changed)

    def _comment(self, conn: sqlite3.Connection, task_id: str, author: str, body: str) -> None:
        with conn:
            conn.execute("INSERT INTO task_comments (task_id, author, body) VALUES (?, ?, ?)", (task_id, author, body))


class CardBoard(unittest.TestCase):
    """A board with one card and its workspace. It holds no tests; `test_card_first_look` uses it too."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.omh, self.hermes, self.repo = root / "omh", root / "hermes", root / "repo"
        self.omh.mkdir()
        self.hermes.mkdir()
        self.db = self.hermes / "kanban.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(_STOCK_SCHEMA_SQL)
        _init_repo(self.repo)
        self.switch(ON)
        self.host = _Host(self.db)
        env = {"OMH_HOME": str(self.omh), "HERMES_HOME": str(self.hermes), "HERMES_KANBAN_HOME": "", "HERMES_KANBAN_BOARD": "",
               "HERMES_KANBAN_TASK": "", "HERMES_KANBAN_RUN_ID": "", "HERMES_KANBAN_DB": ""}
        for patcher in (mock.patch.dict(os.environ, env), patch_modules(self.host.modules), redirect_stderr(io.StringIO())):
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)

    def switch(self, config: str) -> None:
        (self.hermes / "config.yaml").write_text(config, encoding="utf-8")

    def sql(self, statement: str, *values: object) -> list[tuple]:
        with closing(sqlite3.connect(self.db)) as conn, conn:
            return conn.execute(statement, values).fetchall()

    def status(self) -> str:
        return self.sql("SELECT status FROM tasks WHERE id = ?", TASK)[0][0]

    def claim(self, body: str = CARD, run: int = 1, key: str = "", source: str = "ready") -> None:
        """What Hermes' claim leaves behind, and the hook it then fires."""
        self.sql("INSERT OR REPLACE INTO tasks (id, title, body, status, assignee, workspace_kind, workspace_path, current_run_id, idempotency_key) "
                 "VALUES (?, 'card', ?, 'running', 'builder', 'dir', ?, ?, ?)", TASK, body, str(self.repo), run, key)
        self.sql("INSERT INTO task_runs (id, task_id, started_at) VALUES (?, ?, ?)", run, TASK, int(time.time()))
        self.sql("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES (?, ?, 'claimed', ?)", TASK, run,
                 json.dumps({"run_id": run, **({"source_status": source} if source == "review" else {})}))
        ecosystem_hooks.kanban_task_claimed(task_id=TASK, board="default", assignee="builder", run_id=run, profile_name="default")

    def worker_turn(self, run: int = 1) -> dict | None:
        """The dispatched worker's turn, up to its model call."""
        context = ModuleType("agent.delegation_context")
        context.owned_kanban_task = lambda: TASK
        agent = ModuleType("agent")
        agent.delegation_context = context
        with patch_modules({"agent": agent, "agent.delegation_context": context}), mock.patch.dict(
                os.environ, {"HERMES_KANBAN_TASK": TASK, "HERMES_KANBAN_RUN_ID": str(run)}):
            return llm_hooks.pre_llm_call(session_id="s", turn_id="t", user_message=f"work kanban task {TASK}",
                                          omh_home=str(self.omh), hermes_home=str(self.hermes))

    def close(self, run: int | None = 1) -> None:
        """A close OMH could not stop beforehand (a person's CLI, a script), and the hook Hermes fires after it."""
        self.sql("UPDATE tasks SET status = 'done', current_run_id = NULL WHERE id = ?", TASK)
        ecosystem_hooks.kanban_task_completed(task_id=TASK, board="default", assignee="builder", run_id=run, summary="done")

    def request_review(self, run: int = 1) -> None:
        self.sql("UPDATE tasks SET status = 'review', current_run_id = NULL WHERE id = ?", TASK)
        self.sql("INSERT INTO task_events (task_id, run_id, kind) VALUES (?, ?, 'review_requested')", TASK, run)

    def approve_by_hand(self, run: int, metadata: str | None = None) -> None:
        """Hermes opens a run for the approval and removes the scratch workspace before it fires the hook."""
        self.sql("INSERT INTO task_runs (id, task_id, status, metadata) VALUES (?, ?, 'completed', ?)", run, TASK, metadata)
        _remove(self.repo)
        self.close(run=run)

    def verify(self) -> bool:
        return kanban_lifecycle.verify_kanban_task(
            omh_home=self.omh, hermes_home=self.hermes, board="default", task_id=TASK)["ok"]

    def fix(self) -> None:
        _commit_file(self.repo, "app.py", "VALUE = 2\n", "two")

    def refusal(self, tool: str, args: dict) -> str:
        directive = pre_tool_call(tool_name=tool, args=args, session_id="s", task_id="s", turn_id="t",
                                  omh_home=str(self.omh), hermes_home=str(self.hermes))
        return directive["message"] if directive and directive.get("action") == "block" else ""


class CardGateTests(CardBoard):
    def test_off_by_default_an_ordinary_card_is_left_alone(self) -> None:
        self.switch("plugins:\n  enabled: [omh]\n")
        self.assertEqual(self.refusal("kanban_create", {"title": "x", "body": "just do it", "assignee": "builder"}), "")
        self.claim("just do it")
        self.assertEqual(self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}), "")
        self.assertEqual(self.refusal("terminal", {"command": f"hermes kanban complete {TASK}"}), "")
        self.close()
        self.assertEqual(self.status(), "done")
        self.assertFalse((self.omh / "runtime" / "kanban_lifecycle").exists())

    def test_the_switch_belongs_to_the_profile_that_works_the_card(self) -> None:
        self.switch("plugins:\n  enabled: [omh]\n")
        profile = self.hermes / "profiles" / "worker"
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text(ON, encoding="utf-8")
        card = {"title": "x", "body": "just do it"}
        self.assertIn("missing goal", self.refusal("kanban_create", {**card, "assignee": "worker"}))
        self.assertEqual(self.refusal("kanban_create", {**card, "assignee": "builder"}), "")

    def test_a_name_that_is_no_profile_does_not_reach_another_profiles_switch(self) -> None:
        self.switch("plugins:\n  enabled: [omh]\n")
        caller = self.hermes / "profiles" / "worker"
        caller.mkdir(parents=True)
        (caller / "config.yaml").write_text(ON, encoding="utf-8")
        for assignee in ("..", ".", "../profiles/..", "no-such-profile"):
            with self.subTest(assignee=assignee):
                self.assertTrue(card_contract.enabled(caller, assignee))

    def test_a_card_without_a_contract_is_not_created(self) -> None:
        card = {"title": "x", "assignee": "builder"}
        self.assertIn("missing goal, constraints, done when, evidence, known facts", self.refusal("kanban_create", {**card, "body": "do it"}))
        self.assertEqual(self.refusal("kanban_create", {**card, "body": CARD}), "")
        self.assertEqual(self.refusal("kanban_create", {**card, "body": "an idea", "triage": True}), "")

    def test_a_claimed_card_without_a_contract_is_blocked_and_says_why(self) -> None:
        self.claim("just do it")
        self.assertEqual(self.status(), "blocked")
        self.assertEqual(len(self.host.reasons), 1)
        self.assertTrue(self.host.reasons[0].startswith(
            f"OMH did not start {TASK}: missing goal, constraints, done when, evidence, known facts ("), self.host.reasons)

    def test_only_a_card_omh_recorded_itself_is_exempt(self) -> None:
        goal = "omh-persistent-v2-" + "a" * 64
        self.claim("just do it", key=goal)
        self.assertEqual(self.status(), "blocked")
        path = self.hermes / "profiles" / "chat" / "omh-persistent" / f"{persistent_objectives.digest(f'default{chr(0)}{goal}')}.json"
        path.parent.mkdir(parents=True)
        path.write_text("{}", encoding="utf-8")
        self.claim("just do it", run=2, key=goal)
        self.assertEqual(self.status(), "running")

    def test_a_worker_whose_dispatcher_has_no_omh_stops_before_its_first_model_call(self) -> None:
        with mock.patch.object(ecosystem_hooks, "_judge_card"):
            self.claim("just do it")
        answer = self.worker_turn()
        self.assertEqual(answer["action"], "block")
        self.assertIn("missing goal", answer["message"])
        self.assertEqual(self.status(), "blocked")

    def test_a_close_waits_for_a_passing_check_on_the_final_commit(self) -> None:
        self.claim()
        self.assertEqual(self.status(), "running")
        done = {"task_id": TASK, "summary": "done"}
        self.assertIn("missing_receipt", self.refusal("kanban_complete", done))
        self.assertFalse(self.verify())
        self.assertIn(f"`{CHECK}` ended with exit code 1", self.refusal("kanban_complete", done))
        self.fix()
        self.assertIn("stale_receipt_commit", self.refusal("kanban_complete", done))
        self.assertTrue(self.verify())
        self.assertEqual(self.refusal("kanban_complete", done), "")
        self.close()
        self.assertEqual(self.status(), "done")

    def test_a_worker_that_changed_code_is_sent_to_a_second_reader_once(self) -> None:
        done, shell = {"task_id": TASK, "summary": "done"}, {"command": f"hermes kanban complete {TASK}"}
        self.claim()
        self.fix()
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK}):
            self.assertIn("missing_receipt", self.refusal("kanban_complete", done), "the check comes first")
            self.assertTrue(self.verify())
            self.assertIn(f"`Review {TASK}: read {shlex.join(['git', '-C', str(self.repo), 'log', '--no-relative'])} --since=@", self.refusal("kanban_complete", done))
            self.assertEqual(self.refusal("kanban_complete", done), "", "a worker that gets no helper is not stuck")
            self.claim(run=2)
            self.assertTrue(self.verify())
            self.assertIn(f"`Review {TASK}", self.refusal("terminal", shell), "the next run is sent again, also from a shell")
            self.assertEqual(self.refusal("terminal", shell), "")

    def attempt(self, run: int, body: str = CARD) -> str:
        """What a retried run hears when it closes its checked card."""
        self.claim(run=run, body=body)
        self.assertTrue(self.verify())
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK, "HERMES_SESSION_ID": f"worker-{run}"}):
            return self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"})

    def read_by(self, run: int, result: str) -> None:
        """The helper of that run, as Hermes and the ledger record it."""
        worker, reader = f"worker-{run}", f"reader-{run}"
        hooks = {"parent_session_id": worker, "child_session_id": reader, "omh_home": str(self.omh), "hermes_home": str(self.hermes)}
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_WORKSPACE": str(self.repo)}):
            session_hooks.subagent_start(**hooks, parent_turn_id="t", child_subagent_id=f"sa-{run}", child_role="leaf",
                                         child_goal=f"Review {TASK}: read the log")
        session_hooks.subagent_stop(**hooks, child_status="completed", tool_call_history=["terminal"])
        observe_delegate_call({**hooks, "tool_name": "delegate_task", "session_id": worker, "result": json.dumps(
            {"results": [{"task_index": 0, "status": "completed", "exit_reason": "completed", "subagent_id": f"sa-{run}"}]})})
        with closing(sqlite3.connect(self.hermes / "state.db")) as db, db:
            for name, model, config in ((worker, "claude-opus-5-6", {}), (reader, "gpt-6.2-sol", {"_delegate_from": worker})):
                db.execute("INSERT INTO sessions (id, model, model_config) VALUES (?, ?, ?)", (name, model, json.dumps(config)))
                db.execute("INSERT INTO session_model_usage (session_id, model, last_seen) VALUES (?, ?, 1)", (name, model))
            db.execute("INSERT INTO messages (session_id, role, tool_calls) VALUES (?, 'assistant', ?)",
                       (reader, json.dumps([{"id": "c", "function": {"name": "terminal", "arguments": "{}"}}])))
            db.execute("INSERT INTO messages (session_id, role, tool_call_id, content) VALUES (?, 'tool', 'c', ?)", (reader, result))

    def with_sessions(self) -> None:
        with closing(sqlite3.connect(self.hermes / "state.db")) as db:
            db.executescript(SCHEMA + "ALTER TABLE messages ADD COLUMN tool_calls TEXT; ALTER TABLE messages ADD COLUMN tool_call_id TEXT;"
                             "ALTER TABLE session_model_usage ADD COLUMN task TEXT NOT NULL DEFAULT '';")

    def test_a_change_read_in_this_session_before_the_close_goes_to_no_other_reader(self) -> None:
        self.with_sessions()
        self.claim()
        self.fix()
        self.read_by(2, '{"output": "+VALUE = 2", "exit_code": 0, "error": null}')
        self.assertEqual(self.attempt(2), "")
        self.assertEqual(self.attempt(3), "", "nor in a retry, though OMH never asked for that reader")
        _commit_file(self.repo, "more.py", "x = 1\n", "more")
        self.assertIn(f"`Review {TASK}", self.attempt(4))

    def test_the_line_goes_by_the_commit_this_close_was_verified_on(self) -> None:
        """A reader read the first commit, and Hermes did not take that close. Then more code is checked and the card is closed on every other way;
        Hermes removes the scratch workspace before the hook. Mutations: keep the state of the first close; take the last
        receipt whatever contract is in force."""
        self.with_sessions()
        self.host.board.get_task = lambda conn, task: SimpleNamespace(status=self.status(), workspace_path=str(self.repo))
        self.host.board.list_runs = lambda conn, task: [SimpleNamespace(id=run, profile="default", outcome="completed", claim_lock=None, worker_pid=None, started_at=1, ended_at=1)
                                                         for (run,) in self.sql("SELECT id FROM task_runs")]
        self.host.board.list_events = lambda conn, task: [SimpleNamespace(kind=kind, run_id=run, payload=json.loads(payload or "{}")) for kind, run, payload in self.sql(
            "SELECT kind, run_id, payload FROM task_events")]
        done, on = {"task_id": TASK, "summary": "done"}, (self.hermes / "config.yaml").read_text(encoding="utf-8")
        read, changed, unsure = "gpt-6.2-sol · independent", ", the code changed after that · not independent", ", OMH cannot tell whether the code changed since · not independent"

        def line(run: int, more: bool, ends: object) -> str:
            self.claim(run=run)
            self.sql("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES (?, ?, 'owner_admitted', ?)", TASK, run, json.dumps({"session_id": f"worker-{run}"}))
            with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK, "HERMES_SESSION_ID": f"worker-{run}"}):
                _commit_file(self.repo, "app.py", f"VALUE = 2  # {run}\n", "work")
                self.assertTrue(self.verify())
                self.assertIn(f"`Review {TASK}", self.refusal("kanban_complete", done))
                self.read_by(run, '{"output": "+VALUE = 2", "exit_code": 0, "error": null}')
                self.assertEqual(self.refusal("kanban_complete", done), "")  # and Hermes refuses it
                if more:
                    _commit_file(self.repo, "more.py", f"x = {run}\n", "nobody read this")
                    self.assertTrue(self.verify())
                kept = self.repo.rename(self.repo.with_name("kept"))
                try:
                    ends(run)
                finally:
                    kept.rename(self.repo)
            self.sql("DELETE FROM task_events")
            self.sql("DELETE FROM task_runs")
            return self.sql("SELECT body FROM task_comments ORDER BY id DESC LIMIT 1")[0][0]

        def approved(run: int) -> None:
            self.request_review(run)
            self.sql("INSERT INTO task_runs (id, task_id, status) VALUES (?, ?, 'completed')", run + 50, TASK)
            self.close(run=run + 50)

        def switched_off(run: int) -> None:
            self.switch("plugins:\n  enabled: [omh]\n")
            self.close(run)
            self.switch(on)

        ways = {"kanban_complete": self.close, "approved by a person": approved, "by hand": lambda run: self.close(run=None)}
        for number, (way, more, ends, said) in enumerate((*((way, more, ends, changed if more else read) for way, ends in ways.items() for more in (False, True)),
                                                          ("its check switched off since", False, switched_off, unsure)), 1):
            with self.subTest(way=way, more=more):
                self.assertTrue((found := line(number, more, ends)).startswith("Written by claude-opus-5-6 · reviewed by gpt-6.2-sol") and found.endswith(said), found)

    def close_hears(self) -> str:
        self.assertTrue(self.verify())
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK}):
            return self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"})

    def test_a_close_no_check_stands_behind_is_not_called_checked(self) -> None:
        """Every yes of the gate but one: the card may close, and nobody says that a check passed or asks for a reader on that ground."""
        def gate() -> tuple:
            return kanban_lifecycle.evaluate_completion_gate(
                omh_home=self.omh, hermes_home=self.hermes, board="default", task_id=TASK, tool_name="kanban_complete")

        self.claim()
        self.worker_turn()
        self.fix()
        done = {"task_id": TASK, "summary": "done"}
        on = (self.hermes / "config.yaml").read_text(encoding="utf-8")
        for passed_before in (False, True):
            if passed_before:
                self.switch(on)
                self.assertTrue(self.verify())
                self.assertEqual(gate(), (True, kanban_lifecycle.CHECKED, ""))
            self.switch("plugins:\n  enabled: [omh]\n")
            with self.subTest(passed_before=passed_before), mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK}):
                self.assertEqual(gate(), (True, "", ""))
                self.assertEqual(self.refusal("kanban_complete", done), "")
                with mock.patch.object(kanban_lifecycle, "_note_check") as noted, \
                        mock.patch.object(kanban_lifecycle, "load_task_contract", side_effect=[{"card": True}, None]):  # switched off in between
                    kanban_lifecycle.reopen_unverified_card(omh_home=self.omh, hermes_home=self.hermes, board="default", task_id=TASK, run_id=1)
                noted.assert_not_called()
        self.switch(on)
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK}):
            self.assertIn(f"The check of {TASK} passed.", self.refusal("kanban_complete", done))

    def test_older_commits_the_card_brought_in_are_read_from_where_its_work_started(self) -> None:
        start, branch = _git(self.repo, "rev-parse", "HEAD"), _git(self.repo, "branch", "--show-current")
        _git(self.repo, "checkout", "-q", "-b", "theirs")
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": f"@{int(time.time()) - 86400} +0000"}):
            self.fix()
        _git(self.repo, "checkout", "-q", branch)
        self.claim()
        self.worker_turn()
        _git(self.repo, "merge", "-q", "--ff-only", "theirs")
        self.worker_turn()  # a later turn does not move the start
        self.claim(run=2)
        self.worker_turn(run=2)  # nor does a later run
        self.assertIn(f"`Review {TASK}: read {shlex.join(['git', '-C', str(self.repo), 'diff', '--no-relative'])} {start} HEAD against the card", self.close_hears())

    def test_an_edit_the_card_took_back_needs_no_reader(self) -> None:
        self.fix()
        self.claim()
        self.worker_turn()
        _commit_file(self.repo, "more.py", "x = 1\n", "more")
        _git(self.repo, "revert", "--no-edit", "HEAD")
        _commit_file(self.repo, "docs/notes.md", "text\n", "notes")
        self.assertEqual(self.close_hears(), "")

    def test_build_files_and_source_below_docs_are_code_that_somebody_else_reads(self) -> None:
        self.fix()
        self.claim()
        self.worker_turn()
        for path in ("CMakeLists.txt", "src/docs/render.py"):
            with self.subTest(path=path):
                before = kanban_lifecycle.code_state(str(self.repo))
                _commit_file(self.repo, path, "x\n", "more")
                self.assertNotEqual(kanban_lifecycle.code_state(str(self.repo)), before)
        self.assertIn(f"`Review {TASK}", self.close_hears())

    @requires_posix
    def test_a_line_end_in_a_name_is_part_of_the_code(self) -> None:
        """Git's bytes differ, their text with line ends made alike does not. Mutation: ask with -z."""
        states = []
        for name in ("a\rb.py", "a\nb.py", "a\r\nb.py", "docs/a\rb.md", "docs/메모.md"):
            _commit_file(self.repo, name, "x\n", "more")
            states.append(kanban_lifecycle.code_state(str(self.repo)))
            _git(self.repo, "rm", "-q", name)
            _git(self.repo, "commit", "-qm", "away")
        self.assertEqual((len({*states[:3]}), {*states[3:]}), (3, {kanban_lifecycle.code_state(str(self.repo))}), "docs are no code under any name")

    def test_a_workspace_inside_the_repository_answers_for_all_of_it(self) -> None:
        """Also where the person's git shows only the folder it is asked in."""
        _commit_file(self.repo, "part/notes.md", "text\n", "a part")
        _git(self.repo, "config", "diff.relative", "true")
        self.fix()
        part, whole = str(self.repo / "part"), kanban_lifecycle.code_state(str(self.repo))
        self.assertEqual(kanban_lifecycle.code_state(part), whole)
        start = _git(self.repo, "rev-parse", "HEAD")
        _commit_file(self.repo, "more.py", "x = 1\n", "more")
        self.assertNotEqual(kanban_lifecycle.code_state(part), whole)
        note = kanban_lifecycle._binding_path(self.omh, "default", TASK, self.hermes)
        row = {"current_run_id": 1, "workspace_path": part, "first_started_at": time.time() - 3600, "body": CARD}
        for card, command in (({"card_start": start}, f"diff --no-relative {start} HEAD against"), ({}, "log --no-relative --since=")):
            with self.subTest(command=command), mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK}), \
                    mock.patch.object(kanban_lifecycle, "_read_hermes_task_snapshot", return_value=row):
                note.parent.mkdir(parents=True, exist_ok=True)
                note.write_text(json.dumps({"card": True, **card}), encoding="utf-8")
                asked = kanban_lifecycle._unread_change(str(self.omh), str(self.hermes), "default", TASK)
                self.assertIn(f"read git -C {shlex.quote(part)} {command}", asked)

    def test_without_a_known_start_the_commit_times_decide_as_before(self) -> None:
        self.claim()
        self.fix()
        self.claim(run=2)
        self.worker_turn(run=2)  # the first run's worker never told OMH where it began
        self.assertIn(" log --no-relative --since=@", self.close_hears())
        note = kanban_lifecycle._binding_path(self.omh, "default", TASK, self.hermes)
        self.claim(run=3)
        note.write_text(json.dumps({**json.loads(note.read_text(encoding="utf-8")), "card_start": "f" * 40}), encoding="utf-8")
        self.assertIn(" log --no-relative --since=@", self.close_hears(), "a commit this folder does not have, such as after a new scratch folder")

    def test_a_retry_pays_for_no_second_reading_of_the_same_patch(self) -> None:
        self.with_sessions()
        ask, read, longer = f"`Review {TASK}", '{"output": "+VALUE = 2", "exit_code": 0, "error": null}', CARD + "\nIt also logs the value.\n"
        self.claim()
        self.fix()
        self.assertIn(ask, self.attempt(2))
        self.read_by(2, '{"error": "no such file"}')
        self.assertIn(ask, self.attempt(3), "nobody read it yet")
        self.read_by(3, read)
        self.assertEqual(self.attempt(4), "", "read in run 3")
        self.assertEqual(self.attempt(5), "", "and still in the run after that")
        self.assertIn(ask, self.attempt(6, longer), "another card")
        self.read_by(6, read)
        self.assertEqual(self.attempt(7, longer), "")
        _commit_file(self.repo, "more.py", "x = 1\n", "more")
        self.assertIn(ask, self.attempt(8, longer), "another patch")

    def test_a_card_omh_cannot_judge_closes_and_is_noted_as_unread(self) -> None:
        self.claim()
        self.fix()
        note = kanban_lifecycle._binding_path(self.omh, "default", TASK, self.hermes)
        row, before = kanban_lifecycle._read_hermes_task_snapshot(self.hermes, "default", TASK), note.read_text(encoding="utf-8")
        for name, given, git, asked in (("no run id", {**row, "current_run_id": None}, None, [True, False]), ("no row", None, None, [False, False]),
                                        ("no workspace", {**row, "workspace_path": None}, None, [False, False]),
                                        ("no git", {**row, "workspace_path": str(self.hermes)}, None, [False, False]), ("git gives up", row, (None, ""), [False, False])):
            with self.subTest(name=name), mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK}), \
                    mock.patch.object(kanban_lifecycle, "_read_hermes_task_snapshot", return_value=given), \
                    mock.patch.object(kanban_lifecycle, "_git_read", **({"return_value": git} if git else {"wraps": kanban_lifecycle._git_read})):
                note.write_text(before, encoding="utf-8")
                self.assertEqual([bool(kanban_lifecycle._unread_change(str(self.omh), str(self.hermes), "default", TASK)) for _ in range(2)], asked)
                self.assertIn("card_read_asked", json.loads(note.read_text(encoding="utf-8")), "its line then says that nobody reviewed it")

    def test_nobody_is_sent_to_a_second_reader_without_new_code(self) -> None:
        self.fix()
        for run, (name, change, worker) in enumerate((("nothing new", "", TASK), ("only text, in a name git quotes", "docs/메모.md", TASK), ("closed by somebody else", "more.py", "")), 1):
            with self.subTest(name=name), mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": worker}):
                self.claim(run=run)
                self.sql("UPDATE task_runs SET started_at = started_at + 5")  # what was there before the card started is not its work
                if change:
                    with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": f"@{int(time.time()) + 60} +0000"}):
                        _commit_file(self.repo, change, "x = 1\n", "more")
                self.assertTrue(self.verify())
                self.assertEqual(self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}), "")
        self.request_review(run=3)
        self.claim(run=4, source="review")
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": TASK}):
            self.assertEqual(self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}), "", "this run is the review")

    def test_a_shell_command_that_closes_the_card_is_refused_first(self) -> None:
        self.claim()
        for command in (f"hermes kanban complete {TASK}", f"cd /x && hermes -p a kanban --board default complete {TASK} --summary 'all done'",
                        f"bash -c 'hermes kanban complete {TASK}'", f"env -u HERMES_X hermes kanban complete t_2222bbbb {TASK}"):
            with self.subTest(command=command):
                self.assertIn("missing_receipt", self.refusal("terminal", {"command": command}))
        self.assertEqual(self.refusal("terminal", {"command": f"hermes kanban show {TASK}"}), "")

    def test_a_close_without_a_passing_check_is_reopened(self) -> None:
        self.claim()
        self.close()
        self.assertEqual(self.status(), "blocked")
        self.assertIn(f"OMH reopened {TASK}: it was closed without a passing check (missing_receipt)", self.host.reasons[0])

    def test_a_card_closed_again_without_a_new_run_is_reopened_too(self) -> None:
        self.claim()
        self.close()
        self.close(run=None)
        self.assertEqual(self.status(), "blocked")

    def test_a_checked_card_closed_by_hand_stays_closed(self) -> None:
        self.claim()
        self.close()
        self.fix()
        self.assertTrue(self.verify())
        self.sql("INSERT INTO task_runs (id, task_id, status) VALUES (2, ?, 'done')", TASK)  # Hermes' own run for this close
        self.close(run=2)
        self.assertEqual(self.status(), "done")

    def test_a_checked_card_stays_closed_after_hermes_removed_its_scratch_workspace(self) -> None:
        self.claim()
        self.fix()
        self.assertTrue(self.verify())
        _remove(self.repo)  # Hermes does this before it fires the hook
        self.close()
        self.assertEqual(self.status(), "done")
        self.claim(run=2)
        self.close(run=2)
        self.assertEqual(self.status(), "blocked")

    def test_a_reviewed_scratch_card_stays_closed_after_a_manual_approval(self) -> None:
        self.claim()
        self.fix()
        self.assertTrue(self.verify())
        self.request_review()
        self.approve_by_hand(run=2, metadata='{"source_status": "review", "approval": "manual"}')
        self.assertEqual(self.status(), "done")

    def test_a_reviewed_scratch_card_stays_closed_after_an_approval_with_a_note(self) -> None:
        self.claim()
        self.fix()
        self.assertTrue(self.verify())
        self.request_review()
        self.approve_by_hand(run=2)  # with a summary, Hermes does not mark the run as a review
        self.assertEqual(self.status(), "done")

    def test_a_reviewed_scratch_card_stays_closed_after_a_reviewers_own_run(self) -> None:
        self.claim()
        self.fix()
        self.assertTrue(self.verify())
        self.request_review()
        self.claim(run=2, source="review")
        _remove(self.repo)
        self.close(run=2)
        self.assertEqual(self.status(), "done")

    def test_a_reviewed_scratch_card_without_a_passing_check_is_taken_back(self) -> None:
        self.claim()
        self.assertFalse(self.verify())
        self.request_review()
        self.approve_by_hand(run=2)
        self.assertEqual(self.status(), "blocked")

    def test_a_check_from_before_the_requested_changes_does_not_close_a_scratch_card(self) -> None:
        self.claim()
        self.fix()
        self.assertTrue(self.verify())
        self.request_review()
        self.claim(run=2, source="review")
        self.claim(run=3)  # the reviewer asked for changes
        self.request_review(run=3)
        self.approve_by_hand(run=4)
        self.assertEqual(self.status(), "blocked")

    @requires_posix  # Windows starts no `.sh` file: docs/AGENT-BOARD.md
    def test_a_script_of_the_check_must_be_in_the_commit(self) -> None:
        (self.repo / "check.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (self.repo / "check.sh").chmod(0o755)
        _commit_file(self.repo, ".gitignore", "check.sh\n", "ignore it")
        self.claim(CARD.replace("git grep -q \"VALUE = 2\" -- app.py", "./check.sh"))
        self.assertFalse(self.verify())
        self.assertIn("`./check.sh` ended with exit code -1", self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}))
        _git(self.repo, "add", "-f", "check.sh")
        _git(self.repo, "commit", "-q", "-m", "hold it")
        self.assertTrue(self.verify())

    def test_a_file_an_interpreter_runs_must_be_in_the_commit_too(self) -> None:
        (self.repo / "ignored.py").write_text("", encoding="utf-8")
        _commit_file(self.repo, ".gitignore", "ignored.py\n", "ignore it")
        self.claim(CARD.replace("git grep -q \"VALUE = 2\" -- app.py", "python3 ignored.py"))
        self.assertFalse(self.verify())
        self.claim(CARD.replace("git grep -q \"VALUE = 2\" -- app.py", "python3 app.py"), run=2)
        self.assertTrue(self.verify())

    def test_a_workspace_without_git_says_what_to_do(self) -> None:
        _remove(self.repo / ".git")
        self.claim()
        with self.assertRaisesRegex(ValueError, "git init"):
            self.verify()
        self.assertIn("git init", self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}))

    def test_editing_the_card_during_the_work_does_not_change_its_check(self) -> None:
        self.claim()
        self.sql("UPDATE tasks SET body = ? WHERE id = ?", CARD.replace("VALUE = 2", "VALUE = 1"), TASK)
        self.assertFalse(self.verify())
        self.assertIn(CHECK, self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}))

    def test_switching_it_off_frees_a_started_card(self) -> None:
        self.claim()
        self.switch("plugins:\n  enabled: [omh]\n")
        self.assertEqual(self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"}), "")
        self.close()
        self.assertEqual(self.status(), "done")


class OpenGoalTests(CardBoard):
    """A goal (`Stays open:`) whose check only reads: OMH runs it too, and only what no commit holds needs no commit."""

    def setUp(self) -> None:
        super().setUp()
        self.switch(ON.replace("card_contract: \"on\"", "main_session: free"))
        self.sql("INSERT INTO task_events (task_id, kind, payload) VALUES (?, 'omh_goal', ?)", TASK, json.dumps({"home": str(self.hermes)}))

    def goal(self, command: str, run: int = 1) -> None:
        self.claim("Stays open: 2027-01-08\n" + CARD.replace('git grep -q "VALUE = 2" -- app.py', command), run=run)

    def complete(self) -> str:
        return self.refusal("kanban_complete", {"task_id": TASK, "summary": "done"})

    def receipt(self) -> dict:
        return kanban_lifecycle.load_task_receipt(omh_home=self.omh, board="default", task_id=TASK, hermes_home=self.hermes) or {}

    def test_in_a_project_it_closes_like_any_card(self) -> None:
        self.goal('grep -q "VALUE = 2" app.py')
        self.assertIn("checks_failed", self.complete())
        (self.repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        self.assertIn("dirty_worktree", self.complete())
        self.fix()
        self.assertEqual((self.complete(), self.receipt()["commit_sha"]), ("", kanban_lifecycle._git_head_sha(self.repo)))

    @requires_posix  # a link needs a privilege on Windows
    def test_a_link_in_a_commit_is_followed_at_every_close(self) -> None:
        away = self.repo.parent / "june.csv"
        away.write_text("1\n", encoding="utf-8")
        (self.repo / "june.csv").symlink_to(away)
        for step in (("add", "june.csv"), ("commit", "-qm", "link")):
            _git(self.repo, *step)
        self.goal("test -s june.csv")
        self.assertTrue(self.verify())
        self.assertEqual(self.complete(), "")
        away.unlink()
        self.assertIn("checks_failed", self.complete())

    def test_a_goal_without_a_commit_lends_no_other_to_the_card_after_it(self) -> None:
        (self.repo / "june.csv").write_text("1\n", encoding="utf-8")
        self.goal("test -s june.csv")
        self.close()
        self.assertEqual((self.status(), self.receipt()["commit_sha"]), ("done", ""))
        where = {"omh_home": self.omh, "hermes_home": self.hermes, "board": "default"}
        self.assertEqual(kanban_lifecycle._resolve_parent_commit_sha(**where, parent_id=TASK), "")

    def test_a_change_that_is_not_committed_is_not_covered_by_a_file_from_outside(self) -> None:
        self.goal('grep -rq "VALUE = 2" .')
        (self.repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        (self.repo / "june.csv").write_text("1\n", encoding="utf-8")
        self.assertIn("dirty_worktree", self.complete())

    def test_a_file_no_commit_holds_is_looked_at_where_it_is(self) -> None:
        _commit_file(self.repo, ".gitignore", "ignored/\n", "ignore")
        plain, away = self.repo.parent / "plain", self.repo.parent / "away"
        plain.mkdir()
        project = self.repo
        for run, (folder, path) in enumerate(((project, "data/june.csv"), (project, "ignored/june.csv"), (plain, "june.csv"),
                                              (project, str(away / "june.csv"))), 1):
            with self.subTest(path=path, folder=folder.name), mock.patch.object(self, "repo", folder):
                (folder / "app.py").write_text("the person's own open work\n", encoding="utf-8")
                self.goal(f"test -s {path}", run=2 * run)
                self.assertNotEqual(self.complete(), "", "it is not there yet")
                file = folder / path
                file.parent.mkdir(exist_ok=True)
                file.write_text("2026-06-30,1204.50\n", encoding="utf-8")
                self.assertEqual(self.complete(), "")
                seen = self.receipt()
                self.assertEqual((seen["ok"], seen["commit_sha"], seen["checks"][0]["status"]), (True, "", "passed"))
                self.close(run=2 * run)
                self.assertEqual(self.status(), "done")
                self.goal(f"test -s {path}", run=2 * run + 1)
                file.unlink()
                self.assertNotEqual(self.complete(), "", "what was there a moment ago does not count")
                self.close(run=2 * run + 1)
                self.assertEqual(self.status(), "blocked", "closed past the gate, so it is open again")

    def test_a_windows_path_keeps_its_folders(self) -> None:
        for code, words in ((r"test -s C:\Users\demo\away\june.csv", ["test", "-s", "C:/Users/demo/away/june.csv"]),
                            (r'test -s "C:\My files\june.csv"', ["test", "-s", r"C:\My files\june.csv"]),
                            (r"grep -q a\.b app.py", ["grep", "-q", "a.b", "app.py"])):
            missing, checks = card_contract.read(CARD.replace('git grep -q "VALUE = 2" -- app.py', code))
            self.assertEqual((missing, [check["argv"] for check in checks]), ("", [words]))

    def test_a_card_that_is_no_goal_keeps_its_clean_commit(self) -> None:
        (self.repo / "june.csv").write_text("1\n", encoding="utf-8")
        self.claim(CARD.replace('git grep -q "VALUE = 2" -- app.py', "test -s june.csv"))
        self.assertFalse(self.verify())
        self.assertIn("dirty_worktree", self.complete())
        self.sql("DELETE FROM task_events WHERE kind = 'omh_goal'")
        self.goal("test -s june.csv", run=2)  # the line alone, on a card no person's chat wrote
        self.assertIn("dirty_worktree", self.complete())

    def test_a_check_that_takes_too_long_or_cannot_be_noted_closes_nothing(self) -> None:
        (self.repo / "june.csv").write_text("1\n", encoding="utf-8")
        self.goal("test -s june.csv")
        with mock.patch.object(kanban_lifecycle, "run_check", return_value={"outcome": "timeout", "exit_code": None, "output": ""}) as run:
            self.assertIn("missing_receipt", self.complete())
        # the limit is an end time less the time now, which may round to a hair over 20 where the clock has not moved between
        self.assertLess(run.call_args.kwargs["timeout"], 20.001, "Hermes gives the hook 30 seconds")
        with mock.patch.object(kanban_lifecycle, "_atomic_write_json", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.complete())

    def slow(self, committed: bool, seconds: float, code: int = 0) -> None:
        """A goal whose check only reads and takes its time. Both can change without a trace in the repository."""
        self.pace = self.repo.parent / "pace"
        self.pace.write_text(f"{seconds} {code}", encoding="utf-8")
        text = "import sys, time\nseconds, code = open('../pace').read().split()\ntime.sleep(float(seconds))\nsys.exit(int(code))\n"
        (self.repo / "look.py").write_text(text, encoding="utf-8")
        (self.repo / "june.csv").write_text("1\n", encoding="utf-8")
        for step in (("add", "look.py", *["june.csv"][:committed]), ("commit", "-qm", "look")):
            _git(self.repo, *step)
        for patcher in (mock.patch.object(kanban_lifecycle, "_CLOSE_LOOK_SECONDS", 1),
                        mock.patch.object(check_command, "READERS", check_command.READERS | {"python"})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.goal("python3 look.py june.csv")

    def test_a_look_that_runs_out_of_time_leaves_it_to_what_this_run_showed(self) -> None:
        for committed in (True, False):
            with self.subTest(committed=committed):
                self.setUp()
                self.slow(committed, 0)
                self.assertTrue(self.verify())
                before = self.receipt()
                self.assertEqual(bool(before["commit_sha"]), committed)
                self.pace.write_text("5 0", encoding="utf-8")
                self.assertEqual(self.complete(), "")
                self.close()
                self.assertEqual((self.status(), self.receipt()), ("done", before))
                self.sql("INSERT INTO task_runs (id, task_id, status) VALUES (2, ?, 'completed')", TASK)  # Hermes' own, for a close by hand
                self.close(run=2)
                self.assertEqual((self.status(), self.receipt()), ("done", before))
                self.pace.write_text("0 1", encoding="utf-8")
                self.assertIn("checks_failed", self.complete(), "it ended in time and failed")

    def test_a_look_that_runs_out_of_time_closes_nothing_on_its_own(self) -> None:
        for committed in (True, False):
            with self.subTest(committed=committed):
                self.setUp()
                self.slow(committed, 5)
                self.assertIn("missing_receipt", self.complete())
                self.assertEqual(self.receipt(), {})
                self.pace.write_text("0 0", encoding="utf-8")
                self.assertTrue(self.verify())
                self.pace.write_text("5 0", encoding="utf-8")
                self.claim(self.sql("SELECT body FROM tasks WHERE id = ?", TASK)[0][0], run=2)
                self.assertIn("stale_receipt_run", self.complete(), "what an earlier run showed is no longer known")
                self.close(run=2)
                self.assertEqual((self.status(), self.receipt()["run_id"]), ("blocked", 1))

    def test_all_checks_of_a_look_share_its_time(self) -> None:
        for name in ("june.csv", "july.csv"):
            (self.repo / name).write_text("1\n", encoding="utf-8")
        self.goal("test -s june.csv` and `test -s july.csv")
        with mock.patch.object(kanban_lifecycle, "run_check", side_effect=lambda *_, **__: time.sleep(0.2) or {"outcome": "exited", "exit_code": 0, "output": ""}) as run:
            self.complete()
        first, second = (call.kwargs["timeout"] for call in run.call_args_list)
        # Half the sleep: a coarse clock (about 16 ms a tick on Windows) reads it short, but two separate limits
        # would differ by next to nothing.
        self.assertLessEqual(second, first - 0.1, "Hermes gives the hook 30 seconds for all of them")

    def test_its_worker_is_not_told_to_commit_a_file_from_outside(self) -> None:
        self.goal("test -s june.csv")
        self.assertIn("a file from outside stays as it is", self.worker_turn()["context"])
        self.claim(run=2)
        self.assertIn("requires a clean commit", self.worker_turn(run=2)["context"])


class InstalledHermesTests(unittest.TestCase):
    """The same rules through Hermes' own CLI, board and plugin loader."""

    def test_the_cli_neither_starts_nor_closes_a_card_past_its_contract(self) -> None:
        stock = isolated_stock_command()
        if stock is None:
            self.skipTest("no stock Hermes checkout")
        command, extra = stock
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            repo = home / "repo"
            _init_repo(repo)
            (home / "config.yaml").write_text(ON, encoding="utf-8")
            shutil.copytree(Path(card_contract.__file__).parent, home / "plugins" / "omh", ignore=shutil.ignore_patterns("__pycache__"))
            env = isolated_stock_env(home, {**extra, "OMH_HOME": str(home / "omh")})

            def kanban(*args: str) -> str:
                run = subprocess.run([*command, "kanban", *args], env=env, capture_output=True, text=True, timeout=120)
                return run.stdout + run.stderr

            def create(body: str) -> str:
                out = kanban("create", "card", "--body", body, "--assignee", "default", "--workspace", f"dir:{repo}", "--json")
                task = json.loads(out[out.index("{"):])["id"]
                kanban("claim", task)
                return task

            def status(task: str) -> str:
                out = kanban("show", task, "--json")
                return json.loads(out[out.index("{"):])["task"]["status"]

            self.assertEqual(status(create("just do it")), "blocked")
            task = create(CARD)
            self.assertEqual(status(task), "running")
            kanban("complete", task, "--summary", "done", "--force")
            self.assertEqual(status(task), "blocked")
            _commit_file(repo, "app.py", "VALUE = 2\n", "two")
            self.assertTrue(kanban_lifecycle.verify_kanban_task(
                omh_home=home / "omh", hermes_home=home, board="default", task_id=task)["ok"])
            kanban("complete", task, "--summary", "done")
            self.assertEqual(status(task), "done")
            self.assertEqual(_git(repo, "status", "--porcelain"), "")

    def test_a_plain_chat_files_cards_for_a_worker_with_omh(self) -> None:
        """OMH only on the profile that works. The author's profile has none of it, and does not write English."""
        stock = isolated_stock_command()
        if stock is None:
            self.skipTest("no stock Hermes checkout")
        command, extra = stock
        words = {
            "Russian": ("Цель", "Ограничения", "Готово, когда", "Доказательства", "Известные факты"),
            "Korean": ("목표", "제약", "완료 조건", "증거", "알려진 사실"),
            "German": ("Ziel", "Grenzen", "Fertig, wenn", "Belege", "Bekannte Fakten"),
        }
        labels = ("Goal:", "Constraints:", "Done when:", "Evidence:", "Known facts:")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            builder, repo = root / "profiles" / "builder", root / "repo"
            builder.mkdir(parents=True)
            _init_repo(repo)
            (root / "config.yaml").write_text("model: {}\n", encoding="utf-8")
            (builder / "config.yaml").write_text(ON, encoding="utf-8")
            shutil.copytree(Path(card_contract.__file__).parent, builder / "plugins" / "omh", ignore=shutil.ignore_patterns("__pycache__"))

            def kanban(home: Path, *args: str) -> str:
                env = isolated_stock_env(root, {**extra, "HERMES_HOME": str(home), "OMH_HOME": str(root / "omh")})
                run = subprocess.run([*command, "kanban", *args], env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
                return run.stdout + run.stderr

            def filed(body: str) -> str:
                out = kanban(root, "create", "card", "--body", body, "--assignee", "builder", "--workspace", f"dir:{repo}", "--json")
                task = json.loads(out[out.index("{"):])["id"]
                kanban(builder, "claim", task)
                return task

            def card(task: str) -> tuple[str, str, bool]:
                out = kanban(root, "show", task, "--json")
                shown = json.loads(out[out.index("{"):])
                refusals = [event["payload"]["reason"] for event in shown["events"] if event["kind"] == "blocked"]
                closed = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(shown["task"]["completed_at"] or 0))
                checked = any(note["author"] == "omh" and note["body"].startswith(f"✓ OMH checked the close of {closed}: ") for note in shown["comments"])
                return shown["task"]["status"], refusals[-1] if refusals else "", checked

            for language, translated in words.items():
                with self.subTest(language=language):
                    body = CARD
                    for label, word in zip(labels, translated):
                        body = body.replace(label, f"{word}:")
                    status, refusal, _ = card(filed(body))
                    self.assertEqual(status, "blocked")
                    self.assertTrue(all(f"`{label}`" in refusal for label in labels), refusal)
                    for label, word in zip(labels, translated):  # what the refusal asks for, and nothing else
                        body = body.replace(f"{word}:", label)
                    self.assertEqual(card(filed(body))[0], "running")

            task = filed(CARD)
            kanban(builder, "complete", task, "--summary", "done", "--force")
            self.assertEqual(card(task)[::2], ("blocked", False))

            unchecked = filed(CARD)
            kanban(root, "complete", unchecked, "--summary", "done", "--force")
            self.assertEqual(card(unchecked)[::2], ("done", False))  # nothing of OMH runs there, so nothing vouches for it

            task = filed(CARD)
            _commit_file(repo, "app.py", "VALUE = 2\n", "two")
            self.assertTrue(kanban_lifecycle.verify_kanban_task(
                omh_home=root / "omh", hermes_home=builder, board="default", task_id=task)["ok"])
            kanban(builder, "complete", task, "--result", "verified")
            self.assertEqual(card(task)[::2], ("done", True))
            time.sleep(1.1)  # Hermes keeps whole seconds
            with closing(sqlite3.connect(root / "kanban.db")) as board, board:  # what the dashboard does to reopen a card
                board.execute("UPDATE tasks SET status = 'ready', completed_at = NULL WHERE id = ?", (task,))
            kanban(root, "complete", task)  # opens no new run
            self.assertEqual(card(task)[::2], ("done", False))  # the line of the first close does not vouch for this one


if __name__ == "__main__":
    unittest.main()
