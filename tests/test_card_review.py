"""The line a finished card gets: who wrote it, who reviewed it, independent or not (`card_review`).

Every line is read off the comment the real hook posts. Sessions, calls and tool calls are rows of Hermes' own `state.db`
tables, children start and stop through the delegation ledger's own observers, and the DAG run is defined through
`omh_dag`. A case that must read "not independent" first shows the same card without the flaw reading "independent".
"""

from __future__ import annotations

from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import time
import types
import unittest
from unittest import mock

from _local_package import load_local_package

load_local_package()

import test_dag_tool as dag_tests  # noqa: E402  (helpers only)
from _delegation_state import PARENT, continued_before_the_update, homes, start  # noqa: E402
from _module_patch import patch_modules  # noqa: E402

from omh.plugin_bundle.omh.dag_run import handoff_path  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import ledger_path, observe_subagent_stop  # noqa: E402
from omh.plugin_bundle.omh.hermes_delegation import append_delegation_route_provenance  # noqa: E402
from omh.plugin_bundle.omh.hooks import ecosystem_hooks  # noqa: E402

CARD = "t_1"
OPUS, SONNET, GPT, GEMINI = "claude-opus-5-6", "claude-sonnet-5-5", "gpt-5.7-sol", "gemini-4-neon"
REVIEW = "Review the diff: is it right?"


def run(number: int = 1, session: str = PARENT, **fields: object) -> types.SimpleNamespace:
    return types.SimpleNamespace(**{
        "id": number, "profile": "default", "started_at": time.time(), "outcome": "completed", "worker_pid": 7,
        "metadata": {"worker_session_id": session} if session else None, **fields})


class _Card(unittest.TestCase):
    def setUp(self) -> None:
        context = homes()
        self.home = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.home.execute("ALTER TABLE session_model_usage ADD COLUMN task TEXT NOT NULL DEFAULT ''")
        self.home.execute("ALTER TABLE messages ADD COLUMN tool_calls TEXT")
        for column in ("title TEXT", "cwd TEXT", "api_call_count INTEGER", "tool_call_count INTEGER", "input_tokens INTEGER",
                       "actual_cost_usd REAL", "estimated_cost_usd REAL", "cost_status TEXT"):
            self.home.execute(f"ALTER TABLE sessions ADD COLUMN {column}")
        self.worked(PARENT, OPUS, tools=("patch", "delegate_task"))

    def worked(self, session: str, *models: str, parent: str = "", tools: tuple[str, ...] = ()) -> None:
        self.home.session(session, models[0] if models else "", parent=parent)
        for model in models:
            self.home.usage(session, model, last_seen=1.0)
        self.called(session, *tools)

    def called(self, session: str, *tools: str) -> None:
        for tool in tools:
            self.home.execute("INSERT INTO messages (session_id, role, tool_calls) VALUES (?, 'assistant', ?)",
                              (session, json.dumps([{"id": "c1", "type": "function", "function": {"name": tool}}])))

    def child(self, name: str, *models: str, goal: str = "work", status: str = "completed", parent: str = PARENT,
              tools: tuple[str, ...] = ("read_file", "terminal")) -> None:
        now = time.time()
        if goal == REVIEW:
            append_delegation_route_provenance({"origin": "exhausted_to_inherit", "category": "review-deep",
                                                "session_id": parent, "written_at": now}, self.home.omh)
        self.worked(name, *models, parent=parent, tools=tools)
        start(self.home, name, f"sa-{name}", goal, parent=parent, now=now + 0.01)
        if status:
            self.stopped(name, status, tools, parent)
        append_delegation_route_provenance({"origin": "cleared", "session_id": parent, "written_at": time.time()},
                                           self.home.omh)

    def stopped(self, name: str, status: str = "completed", tools: tuple[str, ...] = (), parent: str = PARENT) -> None:
        observe_subagent_stop({"parent_session_id": parent, "child_session_id": name, "child_status": status,
                               "tool_call_history": list(tools), **self.home.hooks()})

    def finish(self, setting: str | None, *runs: types.SimpleNamespace, reviews: tuple[int, ...] = (),
               status: str = "done") -> list[tuple]:
        text = "" if setting is None else f"plugins:\n  entries:\n    omh:\n      settings:\n        card_review: {setting}\n"
        Path(self.home.hermes, "config.yaml").write_text(text, encoding="utf-8")
        comments: list[tuple] = []
        events = [types.SimpleNamespace(kind="claimed", run_id=item.id,
                                        payload={"source_status": "review"} if item.id in reviews else None) for item in runs]
        board = types.SimpleNamespace(
            get_task=lambda connection, task: types.SimpleNamespace(status=status),
            list_events=lambda connection, task: events, list_runs=lambda connection, task: list(runs or (run(),)),
            add_comment=lambda connection, *comment: comments.append(comment))
        connect = types.SimpleNamespace(connect_closing=lambda board: nullcontext(board))
        # With a real Hermes on the path its other `hermes_cli` modules must stay importable under the stand-in.
        real = importlib.util.find_spec("hermes_cli")
        host = types.ModuleType("hermes_cli")
        host.__dict__.update(kanban_db=board, kanban_db_connect=connect,
                             __path__=list(real.submodule_search_locations or ()) if real else [])
        # The hook's own board event is not under test: a real Hermes would load its gateway for it, install into the
        # empty home and restart Python.
        with patch_modules({"hermes_cli": host, "hermes_cli.kanban_db": board, "hermes_cli.kanban_db_connect": connect}), \
                mock.patch.object(ecosystem_hooks, "_emit_kanban_event"):
            ecosystem_hooks.kanban_task_completed(task_id=CARD, board="default", run_id=1, assignee="default")
        return comments

    def line(self, *runs: types.SimpleNamespace, reviews: tuple[int, ...] = ()) -> str:
        ((card, author, line),) = self.finish("on", *runs, reviews=reviews)
        self.assertEqual((card, author), (CARD, "omh"))
        return line

    def assertIndependent(self, *runs: types.SimpleNamespace, reviews: tuple[int, ...] = ()) -> None:
        self.assertEqual(self.line(*runs, reviews=reviews).split(" · ")[2], "independent")

    def assertNotIndependent(self, *runs: types.SimpleNamespace, reviews: tuple[int, ...] = ()) -> None:
        self.assertEqual(self.line(*runs, reviews=reviews).split(" · ")[2], "not independent")


class ReviewLineTest(_Card):
    def test_one_maker_writes_and_another_reviews(self) -> None:
        self.child("review", GEMINI, goal=REVIEW)
        self.assertEqual(self.line(), f"Written by {OPUS} · reviewed by {GEMINI} · independent")

    def test_a_review_by_the_authors_model_is_not_independent(self) -> None:
        self.child("review", OPUS, goal=REVIEW)
        self.assertEqual(self.line(), f"Written by {OPUS} · reviewed by {OPUS} · not independent")

    def test_one_maker_under_any_id_is_one_maker_and_an_unreadable_id_is_a_gap(self) -> None:
        self.child("review", GPT, goal=REVIEW)
        self.assertIndependent()
        for writer, reviewer in (
                ("gpt-5.4", "gpt-5.4-2026-03-05"), ("openai/gpt-5.4", "gpt-5.4-2026-03-05"), ("gpt-4o", "gpt-4o-2024-11-20"),
                ("o3", "o3-2025-04-16"), (OPUS, f"{OPUS}-latest"), (OPUS, f"{OPUS}[1m]"), (OPUS, "anthropic/claude-opus-5.6:free"),
                (OPUS, "us-east-1.anthropic.claude-opus-5-6-v1:0"), ("gemini-2.5-pro", "gemini-2.5-pro-001"),
                ("gemini-2.5-pro", "gemini-2.5-pro-preview-06-05"), (OPUS, SONNET),
                (OPUS, "house-model"), ("house-model", GPT), (OPUS, "deepseek-r1-distill-qwen-32b")):
            with self.subTest(writer=writer, reviewer=reviewer):
                self.home.execute("DELETE FROM session_model_usage")
                self.home.usage(PARENT, writer, last_seen=1.0)
                self.home.usage("review", reviewer, last_seen=1.0)
                self.assertNotIndependent()

    def test_a_segment_without_a_recorded_model_is_a_gap(self) -> None:
        self.child("review", GPT, goal=REVIEW)
        for session, model in ((PARENT, OPUS), ("review", GPT)):
            with self.subTest(session):
                self.home.rotate(session, f"{session}-2")
                self.assertNotIndependent()
                self.home.usage(f"{session}-2", model, last_seen=2.0)
                self.assertIndependent()

    def test_a_review_that_rotated_and_edited_or_never_returned_counts_as_writing(self) -> None:
        self.child("clean", GPT, goal=REVIEW)
        self.child("rotated", GPT, goal=REVIEW, status="")
        self.assertNotIndependent()
        self.home.rotate("rotated", "rotated-2")
        self.home.usage("rotated-2", GPT, last_seen=2.0)
        self.stopped("rotated-2")
        self.assertIndependent()
        self.called("rotated-2", "patch")
        self.assertNotIndependent()

    def test_a_failed_review_counts_as_writing(self) -> None:
        self.child("failed", GPT, goal=REVIEW, status="failed")
        self.assertEqual(self.line(), f"Written by {OPUS}, {GPT} · no clean review · not independent")

    def test_a_review_continued_before_the_update_is_clean_only_when_no_run_of_it_failed(self) -> None:
        """Up to 7.0.0 the late success of the run before was kept as its end. Mutation: ask that end alone."""
        for last in ("completed", "error"):
            with self.subTest(last=last):
                self.child("review", GEMINI, goal=REVIEW, status="")
                now = time.time()
                start(self.home, "review", "sa-review", REVIEW, turn="turn-9", now=now)
                self.stopped("review", last)
                continued_before_the_update(self.home, delegation_id="deleg-1", stop={
                    "status": "completed", "observed_at": now, "duration_ms": 10})
                (self.assertIndependent if last == "completed" else self.assertNotIndependent)()
                self.home.execute("DELETE FROM sessions WHERE id = 'review'")

    def test_a_failure_told_of_a_continued_review_counts_whatever_the_clock_said(self) -> None:
        """Until its present run's own end is known. Mutations: ask only for the stops since it was continued; or let the
        failure count after Hermes' result named this helper; or take a notice that names no run for its end."""
        from _delegation_state import dispatched, stop
        self.home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
        now = time.time() + 1
        for case, word, older, state, named, clean in (
                ("older OMH", "error", True, "", False, False), ("older OMH", "completed", True, "", False, True),
                ("result gone", "error", False, "completed", False, False), ("result names it", "error", False, "completed", True, True),
                ("still runs", "completed", False, "running", False, False)):
            with self.subTest(case=case, word=word):
                self.home.execute("DELETE FROM sessions WHERE id LIKE 'review%'")
                self.home.execute("DELETE FROM async_delegations")
                ledger_path(self.home.omh, PARENT).unlink(missing_ok=True)
                self.child("review", GEMINI, goal=REVIEW, status="")
                self.home.rotate("review", "review-2")
                self.home.usage("review-2", GEMINI, last_seen=2.0)
                start(self.home, "review", "sa-review", REVIEW, turn="turn-9", now=now + 20)
                dispatched(self.home, ["sa-review"], delegation_id="deleg-9", turn="turn-9", now=now + 20)
                stop(self.home, "review-2", word, now=now + 18)  # the clock was set back
                if older:
                    continued_before_the_update(self.home, delegation_id="deleg-1", stop={
                        "status": "completed", "observed_at": now + 21, "duration_ms": 10})
                else:
                    stop(self.home, "review", now=now + 21)
                    self.home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state, result_json) VALUES (?, ?, ?, ?)", (
                        "deleg-9", PARENT, state, json.dumps({"results": [{"status": "completed", "subagent_id": "sa-review"}]}) if named else None))
                (self.assertIndependent if clean else self.assertNotIndependent)()

    def test_a_review_that_ran_out_of_steps_is_no_clean_review(self) -> None:
        """Mutation: ask only for the word Hermes ended it with, which is "completed" for these too."""
        from _delegation_state import dispatched
        self.home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
        self.child("review", GPT, goal=REVIEW, status="")
        dispatched(self.home, ["sa-review"], now=time.time())
        self.home.delegation("deleg-1", [REVIEW])
        # First only Hermes' stored result says how it ended, then its notice came, then Hermes resumed it by itself: no call names that run.
        for told in ("", "notice", "resumed"):
            if told == "resumed":
                start(self.home, "review", "sa-review", REVIEW, turn="", now=time.time())
                dag_tests.resumable_table(self.home, [("sa-review", "done", {"unit_id": "deleg-1", "task_index": 0})])
            if told:
                self.stopped("review")
            for ended, clean in (({"exit_reason": "completed"}, True), ({"exit_reason": "max_iterations", "truncated": True}, False),
                                 ({"exit_reason": "completed", "schema_valid": False}, False)):
                with self.subTest(told=told, ended=ended):
                    self.home.execute("UPDATE async_delegations SET result_json = ?", (json.dumps(
                        {"results": [{"task_index": 0, "status": "completed", "duration_seconds": 3.0, **ended}]}),))
                    self.assertEqual("no clean review" not in self.line(), clean)

    def test_a_dag_check_that_edited_counts_as_writing_whatever_its_role(self) -> None:
        dag_tests.slots_table(self.home)
        nodes = [dag_tests.node("review", category="review-deep", role="review", scope=("b.py",)),
                 dag_tests.node("verify", category="unspecified-high", role="verify", scope=("c.py",))]
        self.assertEqual(dag_tests.call(action="define", run="feat", goal="works", nodes=nodes)["status"], "ok")
        self.child("c-review", GPT, goal="Review the parser [dag:feat/review]")
        self.assertIndependent()
        self.child("c-verify", GPT, goal="Verify the parser [dag:feat/verify]", tools=("patch",))
        self.assertNotIndependent()
        self.home.execute("UPDATE session_model_usage SET model = ? WHERE session_id = 'c-verify'", (OPUS,))
        self.assertIndependent()
        self.called("c-review", "write_file")
        self.stopped("c-review", tools=("write_file",))
        self.assertNotIndependent()

    def test_only_the_report_a_dag_review_was_given_is_no_edit(self) -> None:
        """Mutation: take the reports of the attempts before for its own too."""
        dag_tests.slots_table(self.home)
        nodes = [dag_tests.node("review", category="review-deep", role="review")]
        self.assertEqual(dag_tests.call(action="define", run="feat", goal="works", nodes=nodes)["status"], "ok")
        folder = handoff_path(self.home.omh.resolve(), PARENT, "feat", "review").parent
        for number, (own, others) in enumerate((("review.md", ("review.2.md",)), ("review.2.md", ("review.md", "review.1.md", "review.3.md"))), 1):
            if number > 1:
                failed = dag_tests.call(action="settle", run="feat", node="review", outcome="failed", provider_error=True)
                self.assertEqual(failed["status"], "ok")
            name = f"c-{number}"
            self.child(name, GPT, goal="Review the parser [dag:feat/review]")
            for file in (own, *others):
                with self.subTest(attempt=number, file=file):
                    self.home.execute("INSERT INTO messages (session_id, role, tool_calls) VALUES (?, 'assistant', ?)", (name, json.dumps(
                        [{"id": "c9", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": str(folder / file)})}}])))
                    (self.assertIndependent if file == own else self.assertNotIndependent)()
                    self.home.execute("DELETE FROM messages WHERE session_id = ? AND tool_calls LIKE '%write_file%'", (name,))
            self.home.execute("DELETE FROM session_model_usage WHERE session_id = ?", (name,))
            self.home.usage(name, OPUS, last_seen=1.0)

    def test_a_review_run_that_edited_counts_as_writing(self) -> None:
        self.worked("run-2", GPT, tools=("kanban_show", "terminal", "kanban_complete"))
        runs = run(1, outcome="review_requested"), run(2, "run-2")
        self.assertEqual(self.line(*runs, reviews=(2,)), f"Written by {OPUS} · reviewed by {GPT} · independent")
        self.called("run-2", "patch")
        self.assertEqual(self.line(*runs, reviews=(2,)), f"Written by {OPUS}, {GPT} · no clean review · not independent")

    def test_a_review_run_that_asked_for_changes_counts_as_writing(self) -> None:
        self.worked("run-2", GPT, tools=("read_file",))
        self.worked("run-3", OPUS, tools=("patch",))
        self.worked("run-4", GPT, tools=("read_file",))
        rest = run(3, "run-3", outcome="review_requested"), run(4, "run-4")
        self.assertIndependent(run(1, outcome="review_requested"), *rest, reviews=(4,))
        self.assertNotIndependent(run(1, outcome="review_requested"), run(2, "run-2", outcome="changes_requested"), *rest,
                                  reviews=(2, 4))

    def test_a_review_that_handed_work_on_is_no_clean_review(self) -> None:
        self.child("review", GPT, goal=REVIEW)
        self.assertIndependent()
        self.child("helper", OPUS, goal=REVIEW, parent="review", tools=("read_file",))
        self.assertNotIndependent()

    def test_only_tools_known_to_read_leave_a_review_clean(self) -> None:
        self.child("review", GPT, goal=REVIEW, tools=())
        self.assertNotIndependent()  # no tool record at all
        self.called("review", "read_file", "search_files", "terminal")
        self.assertIndependent()
        for tool in ("write_file", "execute_code", "tool_call", "a_tool_of_tomorrow"):
            with self.subTest(tool):
                self.called("review", tool)
                self.assertNotIndependent()
                self.home.execute("DELETE FROM messages WHERE session_id = 'review' AND tool_calls LIKE ?", (f'%"{tool}"%',))

    def test_every_other_child_counts_as_writing(self) -> None:
        self.child("review", GPT, goal=REVIEW)
        self.child("search", GEMINI, goal="Find the callers", tools=("read_file",))
        self.assertEqual(self.line(), f"Written by {OPUS}, {GEMINI} · reviewed by {GPT} · independent")
        self.worked("unknown", GPT, parent="search")  # the ledger never saw it start
        self.assertEqual(self.line(), f"Written by {OPUS}, {GEMINI}, {GPT} · reviewed by {GPT} · not independent")

    def test_a_child_whose_session_is_gone_is_a_gap(self) -> None:
        self.child("review", GPT, goal=REVIEW)
        self.child("build", SONNET)
        self.assertIndependent()
        self.home.execute("DELETE FROM sessions WHERE id = 'build'")
        self.assertNotIndependent()

    def test_a_run_without_a_session_is_a_gap(self) -> None:
        self.child("review", GPT, goal=REVIEW)
        self.assertIndependent(run(1), run(2, outcome="crashed"))
        for pid in (7, None):  # Hermes clears the pid of a worker that ended
            with self.subTest(pid=pid):
                self.assertNotIndependent(run(1), run(2, "", started_at=1.0, outcome="crashed", worker_pid=pid))
        self.assertNotIndependent(run(1), run(2, "a-session-that-is-gone"))


class FinishedCardTest(_Card):
    def test_the_line_is_a_comment_and_only_where_it_was_switched_on(self) -> None:
        self.assertEqual(self.finish("on"), [(CARD, "omh", f"Written by {OPUS} · no clean review · not independent")])
        for setting in (None, "off", "maybe"):
            self.assertEqual(self.finish(setting), [], setting)

    def test_a_card_reopened_by_another_check_gets_no_line(self) -> None:
        self.assertEqual(self.finish("on", status="blocked"), [])

    def test_a_failure_is_logged_and_never_raised(self) -> None:
        with self.assertLogs("omh.card_review", "WARNING"):
            self.assertEqual(self.finish("on", run(metadata=["not a mapping"])), [])
        self.home.execute("DROP TABLE session_model_usage")
        with self.assertLogs("omh.card_review", "WARNING"):
            self.assertEqual(self.finish("on"), [])


if __name__ == "__main__":
    unittest.main()
