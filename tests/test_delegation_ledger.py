"""The delegation ledger: what Hermes' hooks said, kept as ids, order and status words, and nothing else."""

from __future__ import annotations

import json
import os
import time
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, dispatched, homes, route, start, stop  # noqa: E402
from omh.plugin_bundle.omh import delegation_ledger  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import (  # noqa: E402
    CLOSED_LIMIT,
    LEDGER_CHILD_LIMIT,
    LEDGER_MAX_AGE_SECONDS,
    child_title,
    ledger_path,
    note_posted,
    observe_delegate_call,
    posted_fingerprint,
    posted_record,
    prune_ledgers,
    read_ledger,
    title_from_goal,
    with_unjoined_stop,
)

from test_card_review import GPT, OPUS, REVIEW, _Card  # noqa: E402
from test_dag_tool import NOT_CONFIRMED, NOT_LIVE, STOPPING, ask_stop  # noqa: E402

NOW = 1_800_000_000.0
GOALS = ("Refresh HUD docs for the graph flag", "Polish HUD CLI output", "TASK: Update HUD tests\nVERIFY: ...")


class BindingTests(unittest.TestCase):
    def test_a_background_call_gives_each_child_its_call_task_index_and_delegation(self) -> None:
        with homes() as home:
            for index, goal in enumerate(GOALS):
                self.assertTrue(start(home, f"child-{index}", f"sa-{index}-0000000{index}", goal, now=NOW + index))
            self.assertTrue(dispatched(home, ["sa-0-00000000", "sa-1-00000001", "sa-2-00000002"], now=NOW + 3))
            self.assertTrue(stop(home, "child-1", now=NOW + 65))
            record = read_ledger(home.omh, PARENT)
            children = {child["subagent_id"]: child for child in record["children"]}
            self.assertEqual(
                [(child["task_index"], child["delegation_id"], child["call_id"]) for child in record["children"]],
                [(0, "deleg-1", "call-deleg-1"), (1, "deleg-1", "call-deleg-1"), (2, "deleg-1", "call-deleg-1")],
            )
            self.assertEqual(children["sa-1-00000001"]["stop"]["status"], "completed")
            self.assertEqual(children["sa-1-00000001"]["stop"]["duration_ms"], 62_000)
            self.assertNotIn("stop", children["sa-0-00000000"])
            self.assertEqual(record["calls"][0]["mode"], "background")

    def test_a_synchronous_call_binds_the_children_it_started_in_build_order(self) -> None:
        with homes() as home:
            for index in range(2):
                start(home, f"child-{index}", f"sa-{index}-x", "goal", now=NOW + index)
            result = {"results": [{"task_index": 0, "status": "completed"}, {"task_index": 1, "status": "failed"}]}
            self.assertTrue(observe_delegate_call(
                {"tool_name": "delegate_task", "result": json.dumps(result), "session_id": PARENT,
                 "tool_call_id": "sync-1", "turn_id": "turn-3", "duration_ms": 5_000, **home.hooks()},
                now=NOW + 3,
            ))
            record = read_ledger(home.omh, PARENT)
            self.assertEqual([child.get("task_index") for child in record["children"]], [0, 1])
            self.assertEqual(record["calls"][0]["mode"], "sync")

    def test_a_synchronous_call_whose_children_do_not_count_up_binds_none(self) -> None:
        with homes() as home:
            start(home, "child-0", "sa-0-x", "goal", now=NOW)
            result = {"results": [{"task_index": 0}, {"task_index": 1}]}
            observe_delegate_call(
                {"tool_name": "delegate_task", "result": json.dumps(result), "session_id": PARENT,
                 "tool_call_id": "sync-1", "turn_id": "turn-3", "duration_ms": 5_000, **home.hooks()},
                now=NOW + 1,
            )
            self.assertNotIn("task_index", read_ledger(home.omh, PARENT)["children"][0])

    def test_a_refused_or_unreadable_result_records_no_call(self) -> None:
        with homes() as home:
            start(home, "child-0", "sa-0-x", "goal", now=NOW)
            for result in ("not json", json.dumps({"error": "Delegation spawning is paused."})):
                self.assertFalse(observe_delegate_call(
                    {"tool_name": "delegate_task", "result": result, "session_id": PARENT, **home.hooks()},
                    now=NOW + 1,
                ))
            self.assertEqual(read_ledger(home.omh, PARENT)["calls"], [])

    def test_an_unjoined_stop_joins_a_child_that_has_none_and_the_newest_one_wins(self) -> None:
        """`with_unjoined_stop`. Mutations: let an unjoined stop replace a child's own; take the oldest stop."""
        own = {"status": "completed", "observed_at": NOW + 5, "duration_ms": 5_000}
        child = {"child_session_id": "child-0", "started_at": NOW, "stop": own}
        stops = [{"child_session_id": "child-0", "status": "failed", "observed_at": NOW + 9},
                 {"child_session_id": "child-0b", "status": "interrupted", "observed_at": NOW + 8}]
        self.assertIs(with_unjoined_stop(child, stops, ["child-0b"])["stop"], own, "a child's own stop is kept")
        open_child = {"child_session_id": "child-0", "started_at": NOW}
        self.assertEqual(with_unjoined_stop(open_child, stops, ["child-0b"])["stop"],
                         {"status": "failed", "observed_at": NOW + 9, "duration_ms": None})
        self.assertEqual(with_unjoined_stop(open_child, list(reversed(stops)), ["child-0b"])["stop"]["status"],
                         "failed", "the newest, whatever the order")
        self.assertNotIn("stop", with_unjoined_stop(open_child, stops[1:]), "a continuation is named only by `later`")

    def test_a_stop_the_ledger_cannot_join_is_kept_apart_not_guessed_onto_a_child(self) -> None:
        with homes() as home:
            start(home, "child-0", "sa-0-x", "goal", now=NOW)
            stop(home, "child-0-continued", now=NOW + 10)
            record = read_ledger(home.omh, PARENT)
            self.assertNotIn("stop", record["children"][0])
            self.assertEqual(record["unjoined_stops"][0]["child_session_id"], "child-0-continued")


class ResumeTests(unittest.TestCase):
    """Hermes 0.23.2 `delegation.auto_resume` (and `action='continue'`) starts a stopped child again under the same
    subagent id and session, and that run's own stop is the one that counts."""

    def test_a_resumed_child_drops_its_earlier_stop_and_takes_the_resumed_runs(self) -> None:
        """Mutation: keep refusing a repeated start, or keep the old stop on a resume."""
        goal = "Edit file 4 [dag:run1/n4]"
        with homes() as home:
            self.assertTrue(start(home, "child-a", "sa-0-aaaa", goal, now=NOW))
            self.assertTrue(stop(home, "child-a", "error", now=NOW + 60))
            self.assertTrue(start(home, "child-a", "sa-0-aaaa", goal, turn="", now=NOW + 3600))
            waiting = read_ledger(home.omh, PARENT)["children"]
            self.assertTrue(stop(home, "child-a", "completed", now=NOW + 3700))
            record = read_ledger(home.omh, PARENT)
        self.assertEqual(len(waiting), 1)
        self.assertNotIn("stop", waiting[0])
        self.assertEqual((waiting[0]["resumed_at"], waiting[0]["resumes"], waiting[0]["started_at"]),
                         (NOW + 3600, 1, NOW + 3600))
        self.assertEqual(record["children"][0]["stop"]["status"], "completed")
        self.assertEqual(record["unjoined_stops"], [])

    def test_a_continued_child_belongs_to_its_new_call_and_its_sibling_keeps_the_first(self) -> None:
        """Mutation: keep the first call on the continued child: the second call's result finds no child to bind."""
        for turn, delegation in (("turn-9", "deleg-2"), ("", "")):  # a continue, or Hermes' own resume: no call comes
            with self.subTest(turn=turn), homes() as home:
                for index in range(2):
                    start(home, f"child-{index}", f"sa-{index}", GOALS[index], now=NOW + index)
                dispatched(home, ["sa-0", "sa-1"], now=NOW + 2)
                stop(home, "child-0", "error", now=NOW + 50)
                start(home, "child-0", "sa-0", GOALS[0], turn=turn, now=NOW + 60)
                if delegation:
                    dispatched(home, ["sa-0"], delegation_id=delegation, turn=turn, now=NOW + 60)
                sibling, continued = read_ledger(home.omh, PARENT)["children"]
                self.assertEqual([continued.get(key) for key in ("call_id", "delegation_id", "task_index", "started_at")],
                                 ["call-deleg-2", "deleg-2", 0, NOW + 60] if delegation else [None, None, None, NOW + 60])
                self.assertEqual(continued["parent_turn_id"], turn)
                self.assertEqual([sibling[key] for key in ("call_id", "delegation_id", "task_index", "started_at")],
                                 ["call-deleg-1", "deleg-1", 1, NOW + 1])

    def test_a_continued_child_keeps_its_route_and_what_it_was_asked_for(self) -> None:
        """Mutation: take the route prepared since, or the goal the resume names: Hermes runs it on its own route."""
        with homes() as home:
            route(home, "quick", GPT, "low", written_at=NOW - 1)
            start(home, "child-0", "sa-0", REVIEW, now=NOW)
            route(home, "ultrabrain", OPUS, "high", written_at=NOW + 50)
            start(home, "child-0", "sa-0", "go on", now=NOW + 60)
            child, = read_ledger(home.omh, PARENT)["children"]
        self.assertEqual((child["route"]["category"], child["review"]), ("quick", True))

    def test_a_continued_child_keeps_the_worst_that_was_told_of_it(self) -> None:
        """Mutations: keep the newest; take OMH's own evidence tool, which only declared checks accept, for no check at all."""
        told = (("completed", ()), ("completed", ("terminal",)), ("completed", ("omh_gather_evidence",)), ("completed", ("read_file",)), ("error", ()))
        for (better, better_tools), (worse, worse_tools) in zip(told, told[1:]):
            for order in (1, -1):
                with self.subTest(worse=(worse, worse_tools), order=order), homes() as home:
                    start(home, "child-0", "sa-0", "goal", now=NOW)
                    start(home, "child-0", "sa-0", "go on", turn="turn-9", now=NOW + 60)
                    for number, (status, tools) in enumerate(((better, better_tools), (worse, worse_tools))[::order]):
                        stop(home, "child-0", status, tools=tools, now=NOW + 70 + number)
                    kept = read_ledger(home.omh, PARENT)["children"][0]["told"]
                    self.assertEqual((kept["status"], tuple(kept.get("tools", ()))), (worse, worse_tools))

    def test_a_child_continued_in_its_newest_segment_is_the_same_child(self) -> None:
        """Mutation: compare the first session id alone: the continued run is not recorded, its first end stays."""
        with homes() as home:
            home.session("child-0", GPT, parent=PARENT)
            start(home, "child-0", "sa-0", "goal", now=NOW)
            home.rotate("child-0", "child-0-later", at=NOW + 10)
            stop(home, "child-0-later", "error", now=NOW + 20)
            self.assertTrue(start(home, "child-0-later", "sa-0", "goal", now=NOW + 60))
            child, = read_ledger(home.omh, PARENT)["children"]
            stops = read_ledger(home.omh, PARENT)["unjoined_stops"]
        self.assertEqual((child["child_session_id"], child["resumes"]), ("child-0-later", 1))
        self.assertNotIn("stop", with_unjoined_stop(child, stops))

    def test_a_repeated_start_under_another_session_is_still_refused(self) -> None:
        """Mutation: take any repeated subagent id as a resume."""
        with homes() as home:
            start(home, "child-a", "sa-0-aaaa", "goal", now=NOW)
            self.assertFalse(start(home, "child-b", "sa-0-aaaa", "goal", now=NOW + 5))
            children = read_ledger(home.omh, PARENT)["children"]
        self.assertEqual([(c["child_session_id"], "resumed_at" in c) for c in children], [("child-a", False)])

    def test_a_clock_set_back_does_not_drop_the_stop_of_a_child_that_ran_once(self) -> None:
        """Mutation: want every stop to be later than the start: the failure is gone, and the child can be accepted."""
        stops = [{"child_session_id": "child-0", "status": "error", "observed_at": NOW - 50}]
        self.assertEqual(with_unjoined_stop({"child_session_id": "child-0", "started_at": NOW}, stops)["stop"]["status"], "error")

    def test_a_resumed_child_takes_only_a_stop_from_its_resumed_run(self) -> None:
        """Mutation: let an unjoined stop older than the resume answer for the resumed run."""
        child = {"child_session_id": "child-0", "started_at": NOW, "resumed_at": NOW + 100}
        old = [{"child_session_id": "child-0", "status": "error", "observed_at": NOW + 50}]
        self.assertNotIn("stop", with_unjoined_stop(child, old))
        new = old + [{"child_session_id": "child-0", "status": "completed", "observed_at": NOW + 150}]
        self.assertEqual(with_unjoined_stop(child, new)["stop"]["status"], "completed")

    def test_the_resume_marks_survive_a_read_back(self) -> None:
        with homes() as home:
            start(home, "child-a", "sa-0-aaaa", "goal", now=NOW)
            stop(home, "child-a", "error", now=NOW + 1)
            start(home, "child-a", "sa-0-aaaa", "goal", now=NOW + 2)
            start(home, "child-a", "sa-0-aaaa", "goal", now=NOW + 3)
            child = read_ledger(home.omh, PARENT)["children"][0]
        self.assertEqual((child["resumed_at"], child["resumes"]), (NOW + 3, 2))


class StopAnswerTests(unittest.TestCase):
    """What Hermes answers a call that stops a child is kept: always the ask, and the end when it no longer runs it."""

    def _child(self, home) -> dict:
        return read_ledger(home.omh, PARENT)["children"][0]

    def test_a_stop_answered_with_no_live_subagent_ends_the_child(self) -> None:
        for answer, over in ((NOT_LIVE, True), ({"action": "stop", "status": "dismissed"}, True), (STOPPING, False),
                             ({"action": "stop", "status": "stop_recorded"}, False),
                             (NOT_CONFIRMED, False)):
            with self.subTest(answer=answer), homes() as home:
                start(home, "child-a", "sa-0-aaaa", "goal", now=NOW)
                self.assertTrue(ask_stop(home, "sa-0-aaaa", answer, now=NOW + 5))
                child = self._child(home)
                self.assertEqual(child["stop_asked_at"], NOW + 5)
                self.assertEqual(child.get("stop"),
                                 {"status": "not_running", "observed_at": NOW + 5, "duration_ms": None} if over else None)

    def test_the_answer_of_another_process_records_only_the_ask(self) -> None:
        """Mutation: take the answer of any process: a second Hermes never knew the child, which still runs."""
        here, there = ({"pid": pid, "started": 1, "machine": "m"} for pid in (1, 2))
        for asker in (here, None):
            with self.subTest(asker=asker), homes() as home:
                with patch.object(delegation_ledger, "this_process", return_value=there):
                    start(home, "child-a", "sa-0-aaaa", "Edit it [dag:run1/n4]", now=NOW)
                with patch.object(delegation_ledger, "this_process", return_value=asker):
                    ask_stop(home, "sa-0-aaaa", NOT_LIVE, now=NOW + 5)
                child = self._child(home)
                self.assertEqual((child["stop_asked_at"], child["host"]), (NOW + 5, there))
                self.assertNotIn("stop", child)

    def test_only_the_childs_own_parent_is_told_its_end(self) -> None:
        """Hermes says `No live subagent` to a sibling about a child that works. Mutation: take that as its end."""
        later = "20261020_160000_later"
        for asker, over in ((PARENT, True), (later, True), ("child-b", False)):
            with self.subTest(asker=asker), homes() as home:
                home.session(PARENT, "claude-opus-5-5")
                home.session("child-b", "glm-5.3-flash", parent=PARENT)
                start(home, "child-a", "sa-0-aaaa", "goal", now=NOW)
                start(home, "child-b", "sa-1-bbbb", "goal", now=NOW)
                if asker == later:
                    home.rotate(PARENT, later, at=NOW + 1)
                self.assertTrue(ask_stop(home, "sa-0-aaaa", NOT_LIVE, session=asker, now=NOW + 5))
                child = self._child(home)
                self.assertEqual((child["stop_asked_at"], "stop" in child), (NOW + 5, over))

    def test_a_resume_clears_the_ask_and_the_end(self) -> None:
        with homes() as home:
            start(home, "child-a", "sa-0-aaaa", "goal", now=NOW)
            ask_stop(home, "sa-0-aaaa", NOT_LIVE, now=NOW + 5)
            start(home, "child-a", "sa-0-aaaa", "goal", now=NOW + 60)
            child = self._child(home)
        self.assertEqual(child["resumed_at"], NOW + 60)
        self.assertFalse({"stop", "stop_asked_at"} & set(child))

    def test_the_childs_own_end_replaces_the_inferred_one_and_is_never_replaced_by_it(self) -> None:
        for asked_first in (True, False):
            with self.subTest(asked_first=asked_first), homes() as home:
                start(home, "child-a", "sa-0-aaaa", "goal", now=NOW)
                if asked_first:
                    ask_stop(home, "sa-0-aaaa", NOT_LIVE, now=NOW + 5)
                stop(home, "child-a", "error", now=NOW + 6)
                if not asked_first:
                    ask_stop(home, "sa-0-aaaa", NOT_LIVE, now=NOW + 7)
                record = read_ledger(home.omh, PARENT)
                self.assertEqual((record["children"][0]["stop"]["status"], record["unjoined_stops"]), ("error", []))


class StoredResultTests(unittest.TestCase):
    def test_a_result_is_read_however_many_helpers_have_none(self) -> None:
        """Mutation: read a fixed number of them: a helper that ran out of its budget reads as done."""
        with homes() as home:
            home.execute("CREATE TABLE IF NOT EXISTS async_delegations (delegation_id TEXT, parent_session_id TEXT, state TEXT)")
            home.execute("ALTER TABLE async_delegations ADD COLUMN result_json TEXT")
            result = json.dumps({"results": [{"task_index": 0, "status": "completed", "exit_reason": "max_iterations"}]})
            home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state, result_json) VALUES (?, ?, ?, ?)",
                         ("deleg-99", PARENT, "completed", result))
            children = [{"subagent_id": f"sa-{n}", "child_session_id": f"child-{n}", "delegation_id": f"deleg-{n:02}", "started_at": NOW + n, "task_index": 0,
                         "dag": {"run": "feat", "node": "api"}, "stop": {"status": "completed", "observed_at": NOW + n}} for n in range(60, 100)]
            read = delegation_ledger.current_children(home.hermes / "state.db", children)
        self.assertEqual(read[-1]["exit"]["exit_reason"], "max_iterations")


class ReviewEndTests(_Card):
    def test_a_review_that_came_back_is_clean_though_a_stop_was_asked_first(self) -> None:
        """Mutation: count the inferred end beside the review's own: `card_review` reads two ends, not one clean one."""
        later = "20261020_160000_later"
        self.child("review", GPT, goal=REVIEW, status="")
        self.home.rotate(PARENT, later, at=time.time())
        self.home.usage(later, OPUS, last_seen=2.0)
        ask_stop(self.home, "sa-review", NOT_LIVE, session=later)
        self.assertNotIndependent()
        self.stopped("review", parent=later)
        self.assertIndependent()


    def test_a_review_continued_in_the_background_is_clean_once_its_delegation_says_so(self) -> None:
        """Mutation: read the ledger alone: the continued review never reads ended."""
        self.child("review", GPT, goal=REVIEW)
        start(self.home, "review", "sa-review", REVIEW, turn="turn-9", now=time.time())
        dispatched(self.home, ["sa-review"], delegation_id="deleg-9", turn="turn-9", now=time.time())
        self.stopped("review")
        self.assertNotIndependent()
        self.home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state) VALUES (?, ?, ?)",
                          ("deleg-9", PARENT, "completed"))
        self.assertIndependent()

    def test_a_review_continued_after_a_compaction_is_not_clean_while_it_runs(self) -> None:
        """Mutation: take each parent session's children alone: the end of the first run speaks for the second."""
        later = "20261020_160000_later"
        self.child("review", GPT, goal=REVIEW)
        self.assertIndependent()
        self.home.rotate(PARENT, later, at=time.time())
        self.home.usage(later, OPUS, last_seen=2.0)
        moment = time.time() + 1  # `child` starts the first run a moment ahead
        start(self.home, "review", "sa-review", REVIEW, parent=later, turn="turn-9", now=moment)
        dispatched(self.home, ["sa-review"], delegation_id="deleg-9", session=later, turn="turn-9", now=moment)
        self.assertNotIndependent()
        self.home.execute("INSERT INTO async_delegations (delegation_id, parent_session_id, state) VALUES (?, ?, ?)",
                          ("deleg-9", later, "completed"))
        self.assertIndependent()


class HookEntryTests(unittest.TestCase):
    def test_the_registered_hooks_write_the_ledger(self) -> None:
        from omh.plugin_bundle.omh.hooks import session_hooks, tool_hooks

        with homes() as home:
            session_hooks.subagent_start(
                parent_session_id=PARENT, parent_turn_id="turn-3", parent_subagent_id=None,
                child_session_id="child-0", child_subagent_id="sa-0-1a2b3c4d", child_role="leaf",
                child_goal="Refresh docs", **home.hooks(),
            )
            blocked = json.dumps({"status": "dispatched", "delegation_id": "deleg-x", "subagent_ids": ["sa-0-1a2b3c4d"]})
            tool_hooks.post_tool_call(tool_name="delegate_task", args={}, result=blocked, session_id=PARENT,
                                      tool_call_id="call-0", turn_id="turn-3", status="blocked", **home.hooks())
            self.assertEqual(read_ledger(home.omh, PARENT)["calls"], [], "a blocked call is not Hermes' dispatch")
            handle = json.dumps({"status": "dispatched", "mode": "background", "count": 1,
                                 "delegation_id": "deleg-1", "goals": ["Refresh docs"],
                                 "subagent_ids": ["sa-0-1a2b3c4d"]})
            tool_hooks.post_tool_call(tool_name="delegate_task", args={}, result=handle, session_id=PARENT,
                                      tool_call_id="call-1", turn_id="turn-3", status="ok", **home.hooks())
            session_hooks.subagent_stop(
                parent_session_id=PARENT, parent_turn_id="turn-3", child_session_id="child-0", child_role="leaf",
                child_summary="done", child_status="completed", tool_call_history=[], duration_ms=1_000,
                **home.hooks(),
            )
            child = read_ledger(home.omh, PARENT)["children"][0]
            self.assertEqual((child["task_index"], child["delegation_id"], child["stop"]["status"]),
                             (0, "deleg-1", "completed"))


class RecordTests(unittest.TestCase):
    def test_no_goal_summary_or_prompt_text_is_written(self) -> None:
        with homes() as home:
            for index, goal in enumerate(GOALS):
                start(home, f"child-{index}", f"sa-{index}-x", goal, now=NOW + index)
            stop(home, "child-0", now=NOW + 10)
            stored = ledger_path(home.omh, PARENT).read_text(encoding="utf-8")
            for text in (*GOALS, "Refresh HUD docs", "Update HUD tests", "SECRET SUMMARY TEXT", "VERIFY"):
                self.assertNotIn(text, stored)
            if os.name == "posix":  # Windows keeps no POSIX mode bits to check
                self.assertEqual(oct(os.stat(ledger_path(home.omh, PARENT)).st_mode & 0o777), "0o600")

    def test_titles_stay_in_this_process(self) -> None:
        with homes() as home:
            start(home, "child-2", "sa-2-x", GOALS[2], now=NOW)
            self.assertEqual(child_title("sa-2-x"), "Update HUD tests")
        self.assertEqual(title_from_goal("Refresh docs [omh-team:hud/docs/attempt-1]\nmore"), "Refresh docs")
        self.assertEqual(title_from_goal("Export API [dag:export/api]"), "Export API")
        self.assertEqual(title_from_goal("Export API [dag:export/api]. Please hurry"), "Export API. Please hurry")
        # Goals handed out before an update open with their marker.
        self.assertEqual(title_from_goal("[omh-team:hud/docs/attempt-1] Refresh docs\nmore"), "Refresh docs")
        self.assertEqual(title_from_goal("[dag:export/api] Export API"), "Export API")
        self.assertEqual(title_from_goal("\n\n  TASK:  Port   the module  "), "Port the module")
        self.assertEqual(title_from_goal(7), "")

    def test_the_route_is_the_one_this_session_recorded_before_the_child_started(self) -> None:
        with homes() as home:
            route(home, "deep", "claude-opus-5-5", "high", written_at=NOW - 10, session="another-session")
            route(home, "writing", "claude-opus-5-5", "medium", written_at=NOW - 20)
            route(home, "quick", "glm-5.3-flash", "low", written_at=NOW + 50)  # written after the start
            start(home, "child-0", "sa-0-x", "goal", now=NOW)
            snapshot = read_ledger(home.omh, PARENT)["children"][0]["route"]
            self.assertEqual((snapshot["category"], snapshot["wire_model"]), ("writing", "claude-opus-5-5"))

    def test_a_stale_route_is_no_route(self) -> None:
        with homes() as home:
            route(home, "writing", "claude-opus-5-5", "medium", written_at=NOW - 3_600)
            start(home, "child-0", "sa-0-x", "goal", now=NOW)
            self.assertEqual(read_ledger(home.omh, PARENT)["children"][0]["route"], {})

    def test_a_nested_child_lands_in_its_root_conversation(self) -> None:
        with homes() as home:
            start(home, "child-0", "sa-0-orch", "orchestrate", now=NOW)
            start(home, "grandchild-0", "sa-0-leaf", "leaf work", parent="child-0", parent_subagent="sa-0-orch",
                  now=NOW + 1)
            self.assertEqual(len(read_ledger(home.omh, PARENT)["children"]), 2)
            # A process that never saw the orchestrator start follows `_delegate_from` in state.db.
            delegation_ledger._roots.clear()
            home.session("child-0", "claude-opus-5-5", parent=PARENT)
            start(home, "grandchild-1", "sa-1-leaf", "leaf work", parent="child-0", parent_subagent="sa-0-orch",
                  now=NOW + 2)
            self.assertEqual(len(read_ledger(home.omh, PARENT)["children"]), 3)
            self.assertIsNone(read_ledger(home.omh, "child-0"))

    def test_the_record_is_bounded(self) -> None:
        with homes() as home:
            for index in range(LEDGER_CHILD_LIMIT + 5):
                start(home, f"child-{index}", f"sa-{index}", "goal", now=NOW + index)
            children = read_ledger(home.omh, PARENT)["children"]
            self.assertEqual(len(children), LEDGER_CHILD_LIMIT)
            self.assertEqual(children[0]["subagent_id"], "sa-5")
            start(home, "late", "sa-late", "goal", now=NOW + 2 * 24 * 3600)
            self.assertEqual([child["subagent_id"] for child in read_ledger(home.omh, PARENT)["children"]],
                             ["sa-late"])

    def test_a_malformed_record_reads_as_none_and_is_replaced_by_the_next_write(self) -> None:
        with homes() as home:
            path = ledger_path(home.omh, PARENT)
            path.parent.mkdir(parents=True)
            for garbage in ("{", "[]", json.dumps({"schema_version": "delegation_ledger/v0"}),
                            json.dumps({"schema_version": "delegation_ledger/v1", "session_id": "someone-else"})):
                path.write_text(garbage, encoding="utf-8")
                self.assertIsNone(read_ledger(home.omh, PARENT))
            self.assertTrue(start(home, "child-0", "sa-0-x", "goal", now=NOW))
            self.assertEqual(len(read_ledger(home.omh, PARENT)["children"]), 1)

    def test_a_record_behind_a_symlink_is_neither_read_nor_written(self) -> None:
        with homes() as home:
            elsewhere = home.omh / "elsewhere.json"
            elsewhere.write_text("{}", encoding="utf-8")
            path = ledger_path(home.omh, PARENT)
            path.parent.mkdir(parents=True)
            path.symlink_to(elsewhere)
            self.assertFalse(start(home, "child-0", "sa-0-x", "goal", now=NOW))
            self.assertEqual(elsewhere.read_text(encoding="utf-8"), "{}")

    def test_the_posted_fingerprint_round_trips(self) -> None:
        with homes() as home:
            self.assertTrue(note_posted(home.omh, PARENT, "e" * 64, now=NOW), "a team that has sent nothing yet")
            self.assertEqual(posted_fingerprint(home.omh, PARENT), "e" * 64)
            start(home, "child-0", "sa-0-x", "goal", now=NOW)
            self.assertTrue(note_posted(home.omh, PARENT, "f" * 64, now=NOW))
            self.assertEqual(posted_fingerprint(home.omh, PARENT), "f" * 64)

    def test_the_posted_moment_round_trips_and_a_tampered_one_is_dropped(self) -> None:
        with homes() as home:
            start(home, "child-0", "sa-0-x", "goal", now=NOW)
            self.assertTrue(note_posted(home.omh, PARENT, "f" * 64, moment_name="end", phase="closed",
                                        counts="1/1/0/0/", closed=["a" * 16, "b" * 16], now=NOW))
            posted = posted_record(home.omh, PARENT)
            self.assertEqual(
                {key: posted[key] for key in ("moment", "phase", "counts", "closed")},
                {"moment": "end", "phase": "closed", "counts": "1/1/0/0/", "closed": ["a" * 16, "b" * 16]},
            )
            path = ledger_path(home.omh, PARENT)
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["posted"].update(moment="boxes", phase="half", closed=["c" * 99, 7] * 300)
            path.write_text(json.dumps(raw), encoding="utf-8")
            posted = posted_record(home.omh, PARENT)
            self.assertEqual((posted["moment"], posted["phase"]), ("", ""))
            self.assertEqual(posted["closed"], ["c" * 16] * CLOSED_LIMIT)

    def test_only_two_bounded_progress_digests_can_survive_a_round_trip(self) -> None:
        with homes() as home:
            values = {"dag": "a" * 16, "agents": "b" * 16, "other": "unexpected"}
            self.assertTrue(note_posted(home.omh, PARENT, "e" * 64, open_counts=values, now=NOW))
            path = ledger_path(home.omh, PARENT)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["posted"]["open_counts"], {"dag": "a" * 16, "agents": "b" * 16})
            raw["posted"]["open_counts"].update(dag="x" * 16, other="d" * 16)
            path.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(posted_record(home.omh, PARENT)["open_counts"], {"agents": "b" * 16})

    def test_a_stored_dag_binding_keeps_only_ids_omh_mints(self) -> None:
        """Mutation: check a stored binding through the goal reader, by a prefix match, or not at all."""
        with homes() as home:
            for index, node in enumerate(("api", "ui", "docs")):
                start(home, f"child-{index}", f"sa-{index}-x", f"Node {node} [dag:feat/{node}]", now=NOW + index)
            path = ledger_path(home.omh, PARENT)
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["children"][1]["dag"] = {"run": "feat", "node": "api] x [dag:feat/ui"}
            raw["children"][2]["dag"] = {"run": "feat", "node": "Docs"}
            path.write_text(json.dumps(raw), encoding="utf-8")
            bound = [child.get("dag") for child in read_ledger(home.omh, PARENT)["children"]]
        self.assertEqual(bound, [{"run": "feat", "node": "api"}, None, None])

    def test_records_no_hook_wrote_for_a_day_are_removed_and_their_locks_stay(self) -> None:
        with homes() as home:
            start(home, "child-0", "sa-0-x", "goal", now=NOW)
            start(home, "child-9", "sa-9-x", "goal", parent="other-parent", now=NOW)
            old = ledger_path(home.omh, "other-parent")
            lock = old.with_name(f".{old.name}.lock")
            stale = time.time() - LEDGER_MAX_AGE_SECONDS - 60
            os.utime(old, (stale, stale))
            self.assertEqual(prune_ledgers(home.omh), 1)
            self.assertFalse(old.exists())
            self.assertTrue(lock.exists(), "a lock file stays: a waiter may hold it")
            self.assertIsNotNone(read_ledger(home.omh, PARENT), "a record written today stays")
            self.assertEqual(prune_ledgers(home.omh), 0)


class RefusedContinueTests(unittest.TestCase):
    """Hermes refuses a continue on a changed provider; the result then names the child's own recorded route."""

    REFUSAL = json.dumps({"error": (
        "Subagent 'sa-0-abc' ran on provider 'claude-proxy', and its route now resolves to provider 'openai-codex' "
        "or a different endpoint (the parent switched since), so its conversation cannot continue on the same "
        "backend. Spawn a new task instead.")})

    def child_row(self, home, subagent_id: str) -> None:
        home.execute("ALTER TABLE sessions ADD COLUMN billing_provider TEXT")  # Hermes' column; the fixture omits it
        config = {"reasoning_config": {"effort": "high", "enabled": True}, "_delegate_from": PARENT,
                  "_subagent_id": subagent_id}
        home.execute("INSERT INTO sessions (id, source, model, billing_provider, model_config, started_at)"
                     " VALUES ('child-1', 'subagent', 'claude-opus-5-5', 'claude-proxy', ?, 1.0)",
                     (json.dumps(config),))

    def annotate(self, home, args, result=None):
        from omh.plugin_bundle.omh.hooks.result_transforms import _transform_tool_result

        return _transform_tool_result(tool_name="delegate_task", args=args, result=result or self.REFUSAL,
                                      session_id=PARENT, hermes_home=str(home.hermes), omh_home=str(home.omh))

    def test_a_refused_continue_names_the_childs_model_provider_and_effort(self) -> None:
        with homes() as home:
            self.child_row(home, "sa-0-abc")
            out = self.annotate(home, {"action": "continue", "subagent_id": "sa-0-abc", "message": "go"})
            self.assertIsNotNone(out)
            self.assertTrue(out.startswith(self.REFUSAL))
            self.assertIn("model=claude-opus-5-5, provider=claude-proxy, reasoning_effort=high", out)
            self.assertIn("omh_delegate_route set", out)

    def test_nothing_is_added_without_a_refusal_a_record_or_a_continue(self) -> None:
        with homes() as home:
            continued = {"action": "continue", "subagent_id": "sa-0-abc", "message": "go"}
            self.assertIsNone(self.annotate(home, continued))  # no row for that child
            self.child_row(home, "sa-0-abc")
            self.assertIsNone(self.annotate(home, {**continued, "subagent_id": "sa-0-other"}))
            self.assertIsNone(self.annotate(home, continued, json.dumps({"status": "dispatched"})))
            self.assertIsNone(self.annotate(home, {"goal": "lane"}))

    def test_an_underscore_in_the_id_names_only_that_child(self) -> None:
        """`_` and `%` are LIKE wildcards: `sa_0` must not read the newer `sa-0` row."""
        with homes() as home:
            self.child_row(home, "sa_0")
            config = {"_subagent_id": "sa-0", "reasoning_config": {"effort": "low"}}
            home.execute("INSERT INTO sessions (id, source, model, billing_provider, model_config, started_at)"
                         " VALUES ('child-2', 'subagent', 'gpt-5.4', 'openai-codex', ?, 20.0)", (json.dumps(config),))
            out = self.annotate(home, {"action": "continue", "subagent_id": "sa_0", "message": "go"})
            self.assertIn("model=claude-opus-5-5, provider=claude-proxy", out)
            self.assertIsNone(self.annotate(home, {"action": "continue", "subagent_id": "sa%", "message": "go"}))


if __name__ == "__main__":
    unittest.main()
