"""Carry-forward on a dag-ulw re-run: nodes an earlier run of the same goal and base accepted are not run again.

Off unless `define` passes ``carry_forward`` (the base revision). A carried
node is recorded ``carried``, never handed out, and its dependents read the
earlier run's handoff. A verify node is never carried, so it runs over the
carried work, and the goal verdict still waits on it. Every view lists what
was carried and from which run.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
import os
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from unittest import mock

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from test_dag_tool import FEATURE, call, handoff, node, slots_table  # noqa: E402

GOAL = "Ship the export feature"
BASE = "a5649293b"
OTHER = "20261020_140200_other"


def other_session(**arguments: object) -> dict:
    return json.loads(dag_tool.omh_dag_handler(arguments, session_id=OTHER))


def finish(home, run: str, nodes: list, *, base: str | None = BASE, goal: str = GOAL,
           outcomes: dict | None = None) -> dict:
    """Define ``run`` (with ``carry_forward`` when ``base`` is given) and settle every node in order."""
    arguments = {"carry_forward": base} if base is not None else {}
    result = call(action="define", run=run, goal=goal, nodes=nodes, **arguments)
    for item in nodes:
        outcome = (outcomes or {}).get(item["id"], "accepted")
        handoff(home, run, item["id"], f"{run}/{item['id']} done")
        result = call(action="settle", run=run, node=item["id"], outcome=outcome)
    return result


def rows(result: dict) -> dict:
    return {row["id"]: row for row in result["nodes"]}


def not_carried(result: dict) -> dict:
    return {item["id"]: item["reason"] for item in result["carry_forward"]["not_carried"]}


def offered(result: dict) -> list:
    return sorted(node_id for call_row in result.get("calls", []) for node_id in call_row["nodes"])


class CarryForwardTests(unittest.TestCase):
    def setUp(self) -> None:
        # Carrying matches the run's resolved workspace root; every test works in one checkout unless it says not.
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        cwd = mock.patch.dict(os.environ, {"TERMINAL_CWD": workspace.name})
        cwd.start()
        self.addCleanup(cwd.stop)

    def test_a_new_run_does_not_carry_from_the_run_it_replaces(self) -> None:
        with homes() as home, mock.patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1):
            slots_table(home)
            self.assertEqual(finish(home, "feat1", FEATURE)["state"], "done")
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            self.assertEqual(again["carry_forward"]["carried"], [])
            self.assertEqual(offered(again), ["api", "ui"])
            self.assertFalse(dag_run.record_path(home.omh, PARENT, "feat1").exists())

    def test_later_verifier_still_reads_the_original_reports_after_retention(self) -> None:
        nodes = [*FEATURE[:-1], node("late"), dict(FEATURE[-1], depends_on=["api", "ui", "docs", "late"])]
        with homes() as home, mock.patch.object(dag_run, "MAX_RUNS_PER_SESSION", 3):
            slots_table(home)
            finish(home, "feat1", FEATURE)
            finish(home, "unrelated", [node("other")], base=None)
            again = call(action="define", run="feat2", goal=GOAL, nodes=nodes, carry_forward=BASE)
            self.assertEqual(offered(again), ["late"])
            self.assertEqual(call(action="define", run="next", nodes=[node("work")])["status"], "ok")
            self.assertFalse(dag_run.record_path(home.omh, PARENT, "unrelated").exists())
            reuse = call(action="define", run="feat1", nodes=[node("api")])
            self.assertEqual(reuse.get("reason"), "run_exists", reuse)
            handoff(home, "feat2", "late")
            ready = call(action="settle", run="feat2", node="late", outcome="accepted")
            self.assertEqual(offered(ready), ["verify"])
            self.assertEqual([item["id"] for item in ready["carried"]], ["api", "ui", "docs"])
            for item in ready["carried"]:
                self.assertIn(item["handoff"], ready["calls"][0]["tasks"][0]["context"])
                self.assertEqual(Path(item["handoff"]).read_text(encoding="utf-8"), f"feat1/{item['id']} done")

    def test_a_finished_reader_in_another_session_can_still_extend_until_cancelled(self) -> None:
        with homes() as home, mock.patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1):
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = other_session(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            report = Path(again["carried"][0]["handoff"])
            dag_run.handoff_path(home.omh, OTHER, "feat2", "verify").write_text("checked", encoding="utf-8")
            done = other_session(action="settle", run="feat2", node="verify", outcome="accepted")
            self.assertEqual(done["state"], "done", done)
            replacement = dict(action="define", run="next", nodes=[node("work")])
            self.assertEqual(call(**replacement).get("reason"), "too_many_runs")
            self.assertFalse(dag_run.record_path(home.omh, PARENT, "next").exists())
            extra = other_session(action="extend", run="feat2", nodes=[node("csv", depends_on=("api",))])
            self.assertIn(str(report), extra["calls"][0]["tasks"][0]["context"])
            self.assertEqual(report.read_text(encoding="utf-8"), "feat1/api done")
            other_session(action="cancel", run="feat2")
            self.assertEqual(call(**replacement)["status"], "ok")
            self.assertFalse(report.exists())

    def test_a_carry_and_retirement_in_different_sessions_serialize_in_either_order(self) -> None:
        reader = partial(other_session, action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
        replacement = partial(call, action="define", run="next", nodes=[node("work")])
        publish = dag_run.publish_run
        with mock.patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1), ThreadPoolExecutor(1) as pool:
            for reader_first in (True, False):
                with self.subTest(reader_first=reader_first), homes() as home:
                    slots_table(home)
                    finish(home, "feat1", FEATURE)
                    first, second = (reader, replacement) if reader_first else (replacement, reader)

                    def compete(path, record, retiring):
                        # The reader has picked its reports or the writer its victim. Neither is visible yet.
                        with mock.patch.object(dag_run, "publish_run", publish), mock.patch.object(
                                dag_run, "LOCK_SECONDS", 0):
                            blocked = pool.submit(second).result(timeout=10)
                        self.assertEqual(blocked.get("reason"), "dag_store_unavailable", blocked)
                        publish(path, record, retiring)

                    with mock.patch.object(dag_run, "publish_run", compete):
                        result = first()
                    self.assertEqual(result["status"], "ok", result)
                    retry = second()
                    if reader_first:
                        self.assertEqual(retry.get("reason"), "too_many_runs", retry)
                        self.assertEqual(offered(result), ["verify"])
                        self.assertTrue(all(Path(item["handoff"]).is_file() for item in result["carried"]))
                    else:
                        self.assertEqual(retry["carry_forward"]["carried"], [])
                        self.assertEqual(offered(retry), ["api", "ui"])

    def test_an_incomplete_search_does_not_release_a_report(self) -> None:
        with homes() as home, mock.patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1):
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = other_session(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            reader = dag_run.record_path(home.omh, OTHER, "feat2")
            original = Path.read_text

            def unreadable(path, *args, **kwargs):
                if path.name == reader.name:
                    raise PermissionError("reader busy")
                return original(path, *args, **kwargs)

            with mock.patch.object(Path, "read_text", unreadable):
                refused = call(action="define", run="next", nodes=[node("work")])
            self.assertEqual(refused.get("reason"), "dag_store_unreadable")
            self.assertTrue(all(Path(item["handoff"]).is_file() for item in again["carried"]))
            self.assertFalse(dag_run.record_path(home.omh, PARENT, "next").exists())
            with mock.patch.object(dag_run, "MAX_RUNS_PER_SESSION", 2):
                finish(home, "ordinary", [node("other")], base=None)
                with mock.patch.object(Path, "read_text", unreadable):
                    accepted = call(action="define", run="next", nodes=[node("work")])
                self.assertEqual(accepted["status"], "ok", accepted)
                self.assertFalse(dag_run.record_path(home.omh, PARENT, "ordinary").exists())

    def test_retiring_a_same_named_reader_releases_only_its_source(self) -> None:
        with homes() as home, mock.patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1):
            slots_table(home)
            finish(home, "same", FEATURE)
            again = other_session(action="define", run="same", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            self.assertEqual(offered(again), ["verify"])
            dag_run.handoff_path(home.omh, OTHER, "same", "verify").write_text("checked", encoding="utf-8")
            done = other_session(action="settle", run="same", node="verify", outcome="accepted")
            self.assertEqual(done["state"], "done", done)
            replacement = dict(action="define", run="next", nodes=[node("work")])
            self.assertEqual(call(**replacement).get("reason"), "too_many_runs")
            self.assertEqual(other_session(**replacement)["status"], "ok")
            self.assertEqual(call(**replacement)["status"], "ok")

    def test_only_possible_sources_need_a_home_scan_and_matching_reuses_it(self) -> None:
        with homes() as home, mock.patch.object(dag_run, "MAX_RUNS_PER_SESSION", 1):
            slots_table(home)
            other_session(action="define", run="outside", nodes=[node("work")])
            reads = []
            read = dag_run.read_run

            def counted(path):
                if path.name == "outside.json":
                    reads.append(path)
                return read(path)

            with mock.patch.object(dag_run, "read_run", counted):
                finish(home, "plain", [node("work")], base=None)
                finish(home, "another", [node("work")], base=None)
                self.assertEqual(len(reads), 0)
                finish(home, "feat1", FEATURE)
                self.assertEqual(len(reads), 1)
                call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
                self.assertEqual(len(reads), 2)

    def test_exact_match_carries_every_non_verify_node_and_hands_out_only_verify(self) -> None:
        with homes() as home:
            slots_table(home)
            first = finish(home, "feat1", FEATURE)
            self.assertEqual(first["state"], "done", first)
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            status = call(action="status", run="feat2")
        self.assertEqual(again["status"], "ok", again)
        self.assertEqual([item["id"] for item in again["carry_forward"]["carried"]], ["api", "ui", "docs"])
        self.assertEqual({item["from_run"] for item in again["carry_forward"]["carried"]}, {"feat1"})
        self.assertEqual(not_carried(again), {"verify": "verify_runs_again"})
        self.assertEqual(offered(again), ["verify"])
        self.assertIn("Carried 3 of 4 nodes from run feat1", again["say"])
        self.assertIn("The verify node (verify) still runs over every node", again["say"])
        for view in (again, status):
            self.assertEqual([row["id"] for row in view["carried"]], ["api", "ui", "docs"])
            self.assertTrue(all(row["from_run"] == "feat1" and "base " + BASE in row["reason"]
                                for row in view["carried"]))
            self.assertEqual({key: rows(view)[key]["state"] for key in ("api", "ui", "docs")},
                             dict.fromkeys(("api", "ui", "docs"), "carried"))
            self.assertIn("carried 3 of 4 nodes from feat1", view["status_line"])
            self.assertEqual(view["counts"]["carried"], 3)

    def test_dependents_read_the_prior_handoff_and_verify_is_told_what_was_carried(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            earlier = {key: str(dag_run.handoff_path(home.omh, PARENT, "feat1", key)) for key in ("api", "ui", "docs")}
            own = str(dag_run.handoff_path(home.omh, PARENT, "feat2", "verify"))
        task = again["calls"][0]["tasks"][0]["context"]
        read_first = next(line for line in task.splitlines() if line.startswith("Read first:"))
        # Compare resolved paths: on Windows the temp root can arrive as an 8.3 short name
        # (RUNNER~1) on one side and the long name on the other.
        listed = {os.path.normcase(os.path.realpath(part.strip().rstrip(".")))
                  for part in read_first.split(":", 1)[1].split(". ", 1)[0].split(",")}
        for path in earlier.values():
            self.assertIn(os.path.normcase(os.path.realpath(path)), listed)
        self.assertNotIn("/feat2/api.md", read_first)
        self.assertIn(os.path.normcase(os.path.realpath(own)), os.path.normcase(task))  # verify writes its own handoff
        self.assertIn("Carried from run feat1 without running again: api, ui, docs.", task)
        self.assertEqual({item["id"]: os.path.realpath(item["handoff"]) for item in again["carry_forward"]["carried"]},
                         {key: os.path.realpath(path) for key, path in earlier.items()})

    def test_changed_prompt_is_not_carried_and_its_dependents_run_again(self) -> None:
        changed = [dict(item) for item in FEATURE]
        changed[0]["prompt"] = changed[0]["prompt"] + "\nAlso export JSON."
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = call(action="define", run="feat2", goal=GOAL, nodes=changed, carry_forward=BASE)
        self.assertEqual([item["id"] for item in again["carry_forward"]["carried"]], ["ui"])
        self.assertEqual(not_carried(again), {"api": "prompt_changed", "docs": "parent_runs_again",
                                              "verify": "verify_runs_again"})
        self.assertEqual(offered(again), ["api"])

    def test_changed_write_scope_is_not_carried(self) -> None:
        changed = [dict(item) for item in FEATURE]
        changed[1]["write_scope"] = ["src/ui.py", "src/ui_theme.py"]
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = call(action="define", run="feat2", goal=GOAL, nodes=changed, carry_forward=BASE)
        self.assertEqual(not_carried(again)["ui"], "write_scope_changed")
        self.assertEqual([item["id"] for item in again["carry_forward"]["carried"]], ["api", "docs"])
        self.assertEqual(offered(again), ["ui"])

    def test_changed_base_carries_nothing(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward="b7c8d9e0f")
            record = json.loads(dag_run.record_path(home.omh, PARENT, "feat2").read_text(encoding="utf-8"))
        self.assertEqual(again["carry_forward"]["carried"], [])
        self.assertEqual(set(not_carried(again).values()), {"no_prior_run"})
        self.assertIn("carried nothing", again["say"])
        self.assertNotIn("carried", again)
        self.assertEqual(offered(again), ["api", "ui"])
        self.assertEqual(record["carry_base"], "b7c8d9e0f")  # a later run at this base can carry from it

    def test_a_prior_run_defined_without_a_base_is_never_carried_from(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE, base=None)
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
        self.assertEqual(again["carry_forward"]["carried"], [])
        self.assertEqual(offered(again), ["api", "ui"])

    def test_another_goal_carries_nothing(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = call(action="define", run="feat2", goal="Ship the import feature", nodes=FEATURE,
                         carry_forward=BASE)
        self.assertEqual(again["carry_forward"]["carried"], [])

    def test_a_prior_failed_or_blocked_node_is_not_carried(self) -> None:
        for outcome in ("failed", "blocked"):
            with self.subTest(outcome=outcome), homes() as home:
                slots_table(home)
                finish(home, "feat1", FEATURE[:2] + [node("verify", depends_on=("api", "ui"), role="verify")],
                       outcomes={"ui": outcome})
                again = call(action="define", run="feat2", goal=GOAL,
                             nodes=FEATURE[:2] + [node("verify", depends_on=("api", "ui"), role="verify")],
                             carry_forward=BASE)
            self.assertEqual(not_carried(again)["ui"], f"prior_{outcome}")
            self.assertEqual([item["id"] for item in again["carry_forward"]["carried"]], ["api"])
            self.assertEqual(offered(again), ["ui"])

    def test_a_prior_handoff_that_is_gone_is_not_carried(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            dag_run.handoff_path(home.omh, PARENT, "feat1", "ui").unlink()
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
        self.assertEqual(not_carried(again)["ui"], "prior_handoff_missing")
        self.assertEqual([item["id"] for item in again["carry_forward"]["carried"]], ["api", "docs"])

    def test_a_verify_node_is_never_carried_even_when_it_passed_unchanged(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
        self.assertEqual(rows(again)["verify"]["state"], "handed_out")
        self.assertEqual(not_carried(again)["verify"], "verify_runs_again")

    def test_flag_off_runs_every_node_and_keeps_the_record_as_before(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE)
            record = json.loads(dag_run.record_path(home.omh, PARENT, "feat2").read_text(encoding="utf-8"))
        self.assertEqual(offered(again), ["api", "ui"])
        for key in ("carry_forward", "carried"):
            self.assertNotIn(key, again)
        self.assertNotIn("carried", again["status_line"])
        self.assertNotIn("carry_base", record)
        self.assertNotIn("carried_from", record)

    def test_a_bad_base_is_refused_and_nothing_is_written(self) -> None:
        for bad in ("", "has space", "x" * 65, 7):
            with self.subTest(bad=bad), homes() as home:
                slots_table(home)
                refused = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=bad)
                self.assertEqual(refused["reason"], "invalid_carry_forward")
                self.assertFalse(dag_run.record_path(home.omh, PARENT, "feat2").exists())

    def test_carried_nodes_count_for_the_verdict_only_once_the_verify_node_passes(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            again = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            record = json.loads(dag_run.record_path(home.omh, PARENT, "feat2").read_text(encoding="utf-8"))
            derived = dag_run.derive(record, [], 0.0)
            open_verdict = dag_run.goal_verdict(record, derived)
            handoff(home, "feat2", "verify", "checked")
            failed = call(action="settle", run="feat2", node="verify", outcome="failed", reason="docs wrong")
        self.assertEqual(again["state"], "running")
        self.assertNotIn("verdict", again)
        self.assertEqual(open_verdict[0], "unverified")
        self.assertIn("verification_open:verify", open_verdict[1])
        self.assertEqual(failed["state"], "needs_repair")
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            handoff(home, "feat2", "verify", "checked")
            passed = call(action="settle", run="feat2", node="verify", outcome="accepted")
        self.assertEqual((passed["state"], passed["verdict"]), ("done", "verified"))
        self.assertIn("carried 3 of 4 nodes from feat1", passed["status_line"])

    def test_a_carried_node_cannot_be_settled(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            refused = call(action="settle", run="feat2", node="api", outcome="accepted")
        self.assertEqual(refused["reason"], "node_not_out")

    def test_a_graph_without_a_verify_node_is_refused_and_nothing_is_written(self) -> None:
        single = [node("api", scope=("src/api.py",))]
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", single + [node("verify", depends_on=("api",), role="verify")])
            refused = call(action="define", run="feat2", goal=GOAL, nodes=single, carry_forward=BASE)
            written = dag_run.record_path(home.omh, PARENT, "feat2").exists()
            plain = call(action="define", run="feat3", goal=GOAL, nodes=single)
        self.assertEqual(refused["reason"], "carry_forward_requires_verify", refused)
        self.assertFalse(written)
        self.assertEqual(offered(plain), ["api"])  # without carry_forward a graph needs no verify node, as before

    def test_with_a_verify_node_the_verify_node_is_handed_out(self) -> None:
        graph = [node("api", scope=("src/api.py",)), node("verify", depends_on=("api",), role="verify")]
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", graph)
            again = call(action="define", run="feat2", goal=GOAL, nodes=graph, carry_forward=BASE)
        self.assertEqual([item["id"] for item in again["carry_forward"]["carried"]], ["api"])
        self.assertEqual(offered(again), ["verify"])
        self.assertEqual(rows(again)["verify"]["state"], "handed_out")

    def test_another_workspace_root_carries_nothing(self) -> None:
        with homes() as home, TemporaryDirectory() as first, TemporaryDirectory() as second:
            slots_table(home)
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": first}):
                finish(home, "feat1", FEATURE)
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": second}):
                elsewhere = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
            with mock.patch.dict(os.environ, {"TERMINAL_CWD": first}):
                same = call(action="define", run="feat3", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
        self.assertEqual(elsewhere["carry_forward"]["carried"], [])
        self.assertEqual(set(not_carried(elsewhere).values()), {"no_prior_run"})
        self.assertEqual(offered(elsewhere), ["api", "ui"])
        self.assertEqual([item["id"] for item in same["carry_forward"]["carried"]], ["api", "ui", "docs"])

    def test_an_unknown_workspace_root_carries_nothing(self) -> None:
        with homes() as home:
            slots_table(home)
            finish(home, "feat1", FEATURE)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("TERMINAL_CWD")
                unknown = call(action="define", run="feat2", goal=GOAL, nodes=FEATURE, carry_forward=BASE)
        self.assertEqual(unknown["carry_forward"]["carried"], [])
        self.assertEqual(set(not_carried(unknown).values()), {"no_workspace_root"})

    def test_schema_adds_one_optional_string(self) -> None:
        from omh.plugin_bundle.omh.tools import dag_tool
        parameters = dag_tool.OMH_DAG_SCHEMA["parameters"]
        self.assertEqual(parameters["properties"]["carry_forward"]["type"], "string")
        self.assertNotIn("carry_forward", parameters["required"])


if __name__ == "__main__":
    unittest.main()
