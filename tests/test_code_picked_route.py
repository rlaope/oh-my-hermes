"""`delegation.backend: omh`: OMH picks each child's model from its own records, whatever the dispatching model says.

A task goes the way Hermes sends it: `pre_tool_call` first (`dispatch_route_directive`), then the backend's `route_task`,
then `subagent_start`. No task here names a model, role or tier unless the test is about that.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
import unittest
from unittest import mock

from _local_package import load_local_package

load_local_package()

import test_card_review as cards  # noqa: E402  (helpers only)
import test_dag_tool as dag_tests  # noqa: E402  (helpers only)
from _delegation_state import PARENT, start  # noqa: E402
from test_card_review import GEMINI, OPUS, run  # noqa: E402

from omh.plugin_bundle.omh import dag_run, runtime_paths  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import read_ledger  # noqa: E402
from omh.plugin_bundle.omh.delegation_provider import OmhDelegationProvider  # noqa: E402
from omh.plugin_bundle.omh.delegation_route_restore import dispatch_route_directive  # noqa: E402

GPT, LUNA = "gpt-6.2-sol", "gpt-6-luna"
CONFIG = """\
model:
  provider: house
  default: claude-opus-5-6
providers:
  house:
    base_url: http://127.0.0.1:1/v1
    models:
      claude-opus-5-6: {}
  other:
    base_url: http://127.0.0.1:2/v1
    models:
      gpt-6.2-sol: {}
delegation:
  backend: omh
"""


class _Routes(cards._Card):
    def setUp(self) -> None:
        super().setUp()
        Path(self.home.hermes, "config.yaml").write_text(CONFIG, encoding="utf-8")
        self.serve(GPT, LUNA, GEMINI)
        dag_tests.slots_table(self.home)

    def serve(self, *models: str) -> None:
        """The models of other makers this person can reach, besides Claude."""
        path = Path(self.home.omh, "routing", "model-providers.json")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"schema_version": "model_provider_routes/v1", "models": {
            OPUS: {"provider": "house", "model": OPUS},
            **{model: {"provider": "other", "model": model} for model in models}}}), encoding="utf-8")

    def routes(self, *tasks: dict, args: dict | None = None, session: str = PARENT, settings: dict | None = None) -> list[dict]:
        dispatch_route_directive(tool_name="delegate_task", tool_input=args or {"tasks": list(tasks)}, session_id=session,
                                 task_id="", **self.home.hooks())
        config = {"backend": "omh", "backends": {"omh": settings or {}}}
        return [OmhDelegationProvider().route_task(task, config) for task in tasks]

    def model(self, goal: str, **fields: str) -> str:
        return self.routes({"goal": goal, **fields})[0].get("model", "the caller's")

    def define(self, *nodes: dict) -> dict:
        result = dag_tests.call(action="define", run="feat", goal="works", nodes=list(nodes))
        self.assertEqual(result["status"], "ok", result)
        return result


class PickedRouteTest(_Routes):
    def test_a_dag_node_runs_on_its_categorys_model_when_the_task_names_none(self) -> None:
        self.define(dag_tests.node("a", category="unspecified-high", scope=("a.py",)),
                    dag_tests.node("b", category="quick", scope=("b.py",)),
                    dag_tests.node("c", category="writing", scope=("c.py",)))
        routes = self.routes(*({"goal": f"Node {name} [dag:feat/{name}]"} for name in "abc"))
        self.assertEqual([(route["provider"], route["model"], route["label"]) for route in routes], [
            ("other", GPT, "omh:unspecified-high"), ("other", LUNA, "omh:quick"), ("house", OPUS, "omh:writing")])

    def test_a_node_moves_one_place_on_after_a_provider_error(self) -> None:
        self.define(dag_tests.node("a", category="unspecified-high", scope=("a.py",)))
        self.assertEqual(self.model("Node a [dag:feat/a]"), GPT)
        dag_tests.child_started(self.home, "feat", "a")
        dag_tests.call(action="settle", run="feat", node="a", outcome="failed", provider_error=True)
        self.assertEqual(self.model("Node a [dag:feat/a]"), OPUS)

    def test_a_model_nobody_set_up_is_passed_over_and_an_empty_chain_says_so(self) -> None:
        self.define(dag_tests.node("a", category="quick", scope=("a.py",)))
        self.serve()
        (route,) = self.routes({"goal": "Node a [dag:feat/a]"})
        self.assertEqual(route, {"label": "omh:quick (caller's model: none of its own is set up)"})

    def test_work_without_a_record_runs_on_the_callers_model(self) -> None:
        self.assertEqual(self.routes({"goal": "Count the lines"}, {"goal": "Node a [dag:feat/a]"}), [{}, {}])

    def test_the_mark_of_another_conversations_run_picks_nothing(self) -> None:
        self.define(dag_tests.node("a", category="unspecified-high", scope=("a.py",)))
        self.worked("stranger", OPUS)
        self.assertEqual(self.routes({"goal": "Node a [dag:feat/a]"}, session="stranger"), [{}])

    def test_tasks_sent_as_text_are_read_as_hermes_reads_them(self) -> None:
        task = {"goal": cards.REVIEW}
        self.assertEqual(self.routes(task, args={"tasks": json.dumps([task])})[0]["model"], GPT)
        self.assertEqual(self.routes({"goal": "Review b"}, args={"tasks": "[not json"}), [{}])

    def test_a_tier_the_person_configured_comes_first(self) -> None:
        settings = {"tiers": {"balanced": {"provider": "house", "model": "claude-sonnet-5-6"}}}
        (named, silent) = self.routes({"goal": cards.REVIEW, "omh_tier": "balanced"}, {"goal": cards.REVIEW}, settings=settings)
        self.assertEqual((named["model"], silent["model"]), ("claude-sonnet-5-6", GPT))

    def test_a_record_that_cannot_be_read_is_logged_and_the_child_still_starts(self) -> None:
        self.home.execute("DROP TABLE session_model_usage")
        with self.assertLogs("omh.delegation_provider", "WARNING"):
            self.assertEqual(self.routes({"goal": cards.REVIEW}), [{}])


class ReviewerTest(_Routes):
    def test_a_review_runs_on_a_maker_that_wrote_nothing(self) -> None:
        self.assertEqual(self.model(cards.REVIEW), GPT)
        self.child("build", GPT, tools=("patch",))
        self.assertEqual(self.model(cards.REVIEW), GEMINI)
        self.assertEqual(self.model("Look at the diff", omh_role="reviewer"), GEMINI)

    def test_an_earlier_review_that_only_read_does_not_use_its_maker_up(self) -> None:
        self.child("review", GPT, goal=cards.REVIEW)
        self.assertEqual(self.model(cards.REVIEW), GPT)
        self.called("review", "patch")
        self.assertEqual(self.model(cards.REVIEW), GEMINI)

    def test_a_reviewer_falls_back_to_other_makers_only(self) -> None:
        (route,) = self.routes({"goal": cards.REVIEW})
        self.assertEqual(route["fallback_providers"], [{"provider": "other", "model": GEMINI}])

    def test_without_another_maker_the_route_and_the_card_both_say_so(self) -> None:
        self.serve()
        (route,) = self.routes({"goal": cards.REVIEW})
        self.assertEqual((route["model"], route["fallback_providers"]), (OPUS, []))
        self.assertIn("no other maker set up", route["label"])
        self.child("review", route["model"], goal=cards.REVIEW)
        self.assertNotIndependent()

    def test_the_picked_route_is_recorded_and_counts_as_asking_for_a_review(self) -> None:
        goal = "Look at the diff"
        self.assertEqual(self.model(goal, omh_role="reviewer"), GPT)
        self.child("look", GPT, goal=goal)
        ((entry,),) = (read_ledger(self.home.omh, PARENT)["children"],)
        self.assertEqual({key: entry["route"][key] for key in ("origin", "category", "wire_model")},
                         {"origin": "omh", "category": "review-deep", "wire_model": GPT})
        self.assertIndependent()

    def test_a_dag_reviewers_own_report_is_no_writing_and_any_other_file_is(self) -> None:
        given = self.define(dag_tests.node("check", category="review-deep", role="review"),
                            dag_tests.node("b", scope=("b.py",)))
        paths = {Path(path).stem: path for call in given["calls"] for task in call["tasks"]
                 for path in re.findall(r"write your report to (.+?\.md)", task["context"])}
        own, other = paths["check"], paths["b"]
        self.child("c-check", GPT, goal="Review the parser [dag:feat/check]", tools=("terminal",))
        self.child("review", GPT, goal=cards.REVIEW, tools=("terminal",))
        self.assertIndependent()
        self.wrote("c-check", own)
        self.assertIndependent()
        for child, path in (("c-check", other), ("c-check", f"{own}/../b.md"), ("c-check", Path(own).name), ("review", own)):
            with self.subTest(child=child, path=path):
                self.wrote(child, path)
                self.assertNotIndependent()
                self.home.execute("DELETE FROM messages WHERE session_id = ? AND tool_calls LIKE '%write_file%'", (child,))
                self.assertIndependent()

    def test_a_mark_no_run_knows_lets_no_file_through(self) -> None:
        self.define(dag_tests.node("check", category="review-deep", role="review"))
        self.child("c-ghost", GPT, goal="Review the parser [dag:feat/ghost]", tools=("terminal",))
        self.assertIndependent()
        self.wrote("c-ghost", str(dag_run.handoff_path(runtime_paths.plugin_home(), PARENT, "feat", "ghost")))
        self.assertNotIndependent()

    def wrote(self, session: str, path: str) -> None:
        self.arguments(session, "write_file", {"path": path, "content": "x"})

    def arguments(self, session: str, tool: str, given: dict) -> None:
        self.home.execute("INSERT INTO messages (session_id, role, tool_calls) VALUES (?, 'assistant', ?)", (session, json.dumps(
            [{"id": "c1", "type": "function", "function": {"name": tool, "arguments": json.dumps(given)}}])))

    def test_a_tool_loaded_on_demand_counts_as_the_tool_it_ran(self) -> None:
        self.child("review", GPT, goal=cards.REVIEW)
        self.arguments("review", "tool_call", {"calls": [{"name": "session_search", "arguments": {}}]})
        self.assertIndependent()
        self.arguments("review", "tool_call", {"calls": [{"name": "read_file", "arguments": {}}, {"name": "patch", "arguments": {}}]})
        self.assertNotIndependent()

    def test_the_card_says_it_without_a_second_switch(self) -> None:
        self.child("review", GPT, goal=cards.REVIEW)
        with mock.patch.object(Path, "write_text"):  # `finish` would write its own config over this one
            ((_card, _author, line),) = self.finish(None, run())
        self.assertEqual(line, f"Written by {OPUS} · reviewed by {GPT} · independent")


class TogetherTest(_Routes):
    NODES = (dag_tests.node("a", category="unspecified-high", scope=("a.py",)), dag_tests.node("b", scope=("b.py",)),
             dag_tests.node("check", category="review-deep", role="review", depends_on=("a", "b")))

    def calls(self, **environ: str) -> dict:
        with mock.patch.dict(os.environ, environ):
            return self.define(*self.NODES)

    def test_in_a_card_all_ready_parts_go_into_one_call_and_the_dependent_one_waits(self) -> None:
        result = self.calls(HERMES_KANBAN_TASK=cards.CARD)
        self.assertEqual([call["nodes"] for call in result["calls"]], [["a", "b"]])
        self.assertEqual(result["calls"][0]["route"], {"backend": "omh", "status": "picked_in_code"})
        self.assertFalse([item for item in result["lint"] if item.startswith("joined_batch_split")])
        for name in "ab":
            start(self.home, f"child-{name}", f"sa-{name}", f"Node {name} [dag:feat/{name}]", now=time.time())
            dag_tests.handoff(self.home, "feat", name)
        self.assertEqual(dag_tests.call(action="settle", run="feat", node="a", outcome="accepted")["calls"], [])
        after = dag_tests.call(action="settle", run="feat", node="b", outcome="accepted")
        self.assertEqual([call["nodes"] for call in after["calls"]], [["check"]])

    def test_outside_a_card_and_without_the_backend_nothing_changes(self) -> None:
        self.assertEqual([call["nodes"] for call in self.calls()["calls"]], [["a"], ["b"]])

    def test_a_card_without_the_backend_keeps_one_call_per_category(self) -> None:
        Path(self.home.hermes, "config.yaml").write_text(CONFIG.replace("backend: omh", "backend: default"), encoding="utf-8")
        result = self.calls(HERMES_KANBAN_TASK=cards.CARD)
        self.assertEqual([call["nodes"] for call in result["calls"]], [["a"], ["b"]])
        self.assertEqual(result["calls"][0]["route"]["tool"], "omh_delegate_route")


if __name__ == "__main__":
    unittest.main()
