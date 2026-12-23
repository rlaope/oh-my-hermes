"""The line a finished card gets: who wrote it, who reviewed it, independent or not (`card_review`).

Sessions and calls are rows of Hermes' own `state.db` tables, children start and stop through the delegation
ledger's own observers, and the DAG run is defined through `omh_dag`.
"""

from __future__ import annotations

from contextlib import nullcontext
import importlib.util
from pathlib import Path
import time
import types
import unittest

from _local_package import load_local_package

load_local_package()

import test_dag_tool as dag_tests  # noqa: E402  (helpers only)
from _delegation_state import PARENT, homes, start  # noqa: E402
from _module_patch import patch_modules  # noqa: E402

from omh.plugin_bundle.omh import card_review  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import observe_subagent_stop  # noqa: E402
from omh.plugin_bundle.omh.hermes_delegation import append_delegation_route_provenance  # noqa: E402
from omh.plugin_bundle.omh.hooks.ecosystem_hooks import kanban_task_completed  # noqa: E402

CARD = "t_1"
OPUS, SONNET, GPT = "claude-opus-5-6", "claude-sonnet-5-5", "gpt-5.7-sol"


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
        for column in ("title TEXT", "cwd TEXT", "api_call_count INTEGER", "tool_call_count INTEGER", "input_tokens INTEGER",
                       "actual_cost_usd REAL", "estimated_cost_usd REAL", "cost_status TEXT"):
            self.home.execute(f"ALTER TABLE sessions ADD COLUMN {column}")
        self.worked(PARENT, OPUS)

    def worked(self, session: str, *models: str, parent: str = "") -> None:
        self.home.session(session, models[0] if models else "", parent=parent)
        for model in models:
            self.home.usage(session, model, last_seen=1.0)

    def child(self, name: str, *models: str, category: str = "", goal: str = "work", status: str = "completed",
              tools: tuple[str, ...] = ("terminal",)) -> None:
        now = time.time()
        if category:
            append_delegation_route_provenance({"origin": "exhausted_to_inherit", "category": category,
                                                "session_id": PARENT, "written_at": now}, self.home.omh)
        self.worked(name, *models, parent=PARENT)
        start(self.home, name, f"sa-{name}", goal, now=now + 0.01)
        observe_subagent_stop({"parent_session_id": PARENT, "child_session_id": name, "child_status": status,
                               "tool_call_history": list(tools), **self.home.hooks()})
        append_delegation_route_provenance({"origin": "cleared", "session_id": PARENT, "written_at": time.time()},
                                           self.home.omh)

    def line(self, *runs: types.SimpleNamespace, reviews: tuple[int, ...] = ()) -> str:
        return card_review.review_line(CARD, runs or (run(),), set(reviews), self.home.hermes, self.home.omh)


class ReviewLineTest(_Card):
    def test_a_review_by_the_authors_model_is_not_independent(self) -> None:
        self.child("review", OPUS, category="review-deep")
        self.assertEqual(self.line(), f"Written by {OPUS} · reviewed by {OPUS} · not independent")

    def test_a_review_by_another_model_is_independent(self) -> None:
        self.child("review", GPT, category="review-wide")
        self.assertEqual(self.line(), f"Written by {OPUS} · reviewed by {GPT} · independent")

    def test_one_model_under_another_id_is_still_the_same_model(self) -> None:
        for number, other in enumerate(("anthropic/claude-opus-5.6", "us.anthropic.claude-opus-5-6-v1:0",
                                        "Claude-Opus-5-6-20261101", "anthropic/claude-opus-5.6:free")):
            with self.subTest(other):
                self.child(f"review-{number}", other, category="review-deep")
                self.assertTrue(self.line().endswith(" · not independent"), self.line())

    def test_no_review_a_failed_one_and_an_unrecorded_model_are_not_independent(self) -> None:
        self.assertEqual(self.line(), f"Written by {OPUS} · no review on record · not independent")
        self.child("failed", GPT, category="review-deep", status="failed")
        self.assertEqual(self.line(), f"Written by {OPUS} · no review on record · not independent")
        self.child("silent", category="review-deep")
        self.assertEqual(self.line(), f"Written by {OPUS} · reviewed by an unknown model · not independent")

    def test_every_child_that_could_write_is_an_author(self) -> None:
        self.child("review", GPT, category="review-deep")
        self.child("search", GPT, tools=("web_search", "read_file"))
        self.assertTrue(self.line().endswith(" · independent"))
        self.child("build", GPT, tools=("terminal",))
        self.assertEqual(self.line(), f"Written by {OPUS}, {GPT} · reviewed by {GPT} · not independent")

    def test_a_review_asked_for_in_plain_words_counts_unless_it_edited(self) -> None:
        self.child("asked", GPT, goal="Review the diff: is it right?")
        self.assertEqual(self.line(), f"Written by {OPUS} · reviewed by {GPT} · independent")
        self.child("fixed", SONNET, goal="Review and fix the parser", tools=("read_file", "patch"))
        self.assertEqual(self.line(), f"Written by {OPUS}, {SONNET} · reviewed by {GPT} · independent")
        self.child("addressed", GPT, goal="Fix the review comments")
        self.assertEqual(self.line(), f"Written by {OPUS}, {SONNET}, {GPT} · reviewed by {GPT} · not independent")

    def test_a_child_the_ledger_lost_is_an_author(self) -> None:
        self.child("review", GPT, category="review-deep")
        self.worked("old", GPT, parent=PARENT)
        self.worked("nested", SONNET, parent="old")
        self.assertEqual(self.line(), f"Written by {OPUS}, {SONNET}, {GPT} · reviewed by {GPT} · not independent")

    def test_a_reviewer_that_was_compacted_or_fell_back_counts_with_every_model_it_ran_on(self) -> None:
        self.child("review", GPT, category="review-deep")
        self.home.rotate("review", "review-2")
        self.home.usage("review-2", OPUS, last_seen=2.0)
        self.assertEqual(self.line(), f"Written by {OPUS} · reviewed by {OPUS}, {GPT} · not independent")

    def test_a_dag_node_is_judged_by_its_role(self) -> None:
        dag_tests.slots_table(self.home)
        nodes = [dag_tests.node("build", scope=("a.py",)),
                 dag_tests.node("review", category="review-deep", depends_on=("build",), role="review"),
                 dag_tests.node("verify", category="unspecified-high", depends_on=("review",), role="verify")]
        self.assertEqual(dag_tests.call(action="define", run="feat", goal="works", nodes=nodes)["status"], "ok")
        self.child("c-build", SONNET, goal="x [dag:feat/build]")
        self.child("c-review", GPT, goal="x [dag:feat/review]")
        self.child("c-verify", GPT, goal="x [dag:feat/verify]")
        self.assertEqual(self.line(), f"Written by {OPUS}, {SONNET} · reviewed by {GPT} · independent")

    def test_earlier_runs_wrote_and_the_review_run_reviewed(self) -> None:
        self.worked("run-2", SONNET)
        self.worked("run-3", GPT)
        runs = run(1, outcome="crashed"), run(2, "run-2", outcome="review_requested"), run(3, "run-3")
        self.assertEqual(self.line(*runs, reviews=(3,)), f"Written by {OPUS}, {SONNET} · reviewed by {GPT} · independent")
        lost = run(4, "", started_at=1.0)
        self.assertEqual(self.line(*runs, lost, reviews=(3,)),
                         f"Written by an unknown model, {OPUS}, {SONNET} · reviewed by {GPT} · not independent")
        closed_by_a_person = run(4, "", started_at=1.0, worker_pid=None)
        self.assertTrue(self.line(*runs, closed_by_a_person, reviews=(3,)).endswith(" · independent"))


class FinishedCardTest(_Card):
    def finish(self, setting: str | None, status: str = "done") -> list[tuple]:
        text = "" if setting is None else f"plugins:\n  entries:\n    omh:\n      settings:\n        card_review: {setting}\n"
        Path(self.home.hermes, "config.yaml").write_text(text, encoding="utf-8")
        comments: list[tuple] = []
        board = types.SimpleNamespace(
            get_task=lambda connection, task: types.SimpleNamespace(status=status),
            list_events=lambda connection, task: [types.SimpleNamespace(kind="claimed", run_id=1, payload=None)],
            list_runs=lambda connection, task: [run()],
            add_comment=lambda connection, *comment: comments.append(comment))
        connect = types.SimpleNamespace(connect_closing=lambda board: nullcontext(board))
        # With a real Hermes on the path its other `hermes_cli` modules must stay importable under the stand-in.
        real = importlib.util.find_spec("hermes_cli")
        host = types.ModuleType("hermes_cli")
        host.__dict__.update(kanban_db=board, kanban_db_connect=connect,
                             __path__=list(real.submodule_search_locations or ()) if real else [])
        with patch_modules({"hermes_cli": host, "hermes_cli.kanban_db": board, "hermes_cli.kanban_db_connect": connect}):
            kanban_task_completed(task_id=CARD, board="default", run_id=1, assignee="default")
        return comments

    def test_the_line_is_a_comment_and_only_where_it_was_switched_on(self) -> None:
        self.assertEqual(self.finish("on"), [(CARD, "omh", f"Written by {OPUS} · no review on record · not independent")])
        for setting in (None, "off", "maybe"):
            self.assertEqual(self.finish(setting), [], setting)

    def test_a_card_reopened_by_another_check_gets_no_line(self) -> None:
        self.assertEqual(self.finish("on", status="blocked"), [])

    def test_a_failed_read_is_logged_and_never_raised(self) -> None:
        self.home.execute("DROP TABLE session_model_usage")
        with self.assertLogs("omh.card_review", "WARNING"):
            self.assertEqual(self.finish("on"), [])


if __name__ == "__main__":
    unittest.main()
