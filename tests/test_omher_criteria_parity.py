"""Goal criteria parity: one dag run record, the same status words in OMH and in omher.

Each run below is built through OMH's own engine (`dag_run.new_record`, `calls_for`, `settle`, `repair`, `extend`),
so the record is the one OMH writes. That same record goes to OMH's `criteria_view` (what the TUI, the status line and
the Hermes Desktop page show) and to the omher bridge's `dag_to_run` (what omher's plan cards and Plans tab show), and
every criterion's status and the met count must be the same on both sides. OMH's view names no node; the node and
attempt the bridge adds are checked against the record and OMH's derived states. The bridge's runs, with the words
OMH said for each, are written as `apps/omher/src/lib/__fixtures__/dag-criteria.json`; omher's `runs.test.ts` feeds
that same file to the page's own functions and asserts the same words. The fixture is pinned here byte for byte, so a
change on either side fails one of the two tests.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from test_dag_tool import node  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "apps" / "omher" / "src" / "lib" / "__fixtures__" / "dag-criteria.json"
BRIDGE = ROOT / "apps" / "omher" / "bridge" / "omher_bridge.py"

API = {"id": "api", "text": "The export API returns CSV"}
DOCS = {"id": "docs", "text": "The docs page names the API"}
PERF = {"id": "perf", "text": "An export of 10k rows takes under 2 s"}
BUILD = node("build", scope=("src/api.py",))
CHECK = node("check", depends_on=("build",), role="verify")
ALL_MET = ("CRITERION api #T: met - curl /export returned text/csv", "CRITERION docs #T: met - grep found it")
UNREAD = "unread"


def _bridge():
    spec = importlib.util.spec_from_file_location("omher_bridge_criteria_parity", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    sys.modules["omher_bridge_criteria_parity"] = module
    spec.loader.exec_module(module)
    return module


def _new(run: str, nodes: list[dict], criteria: list[dict] | None) -> dict:
    return dag_run.new_record(PARENT, run, "", "Ship the export API with docs", nodes, 1.0, criteria=criteria)


def _settle(record: dict, node_id: str, outcome: str, at: float, lines=(), *, observed=None) -> None:
    """Hand out what is ready at ``at`` and settle ``node_id`` a second later, through OMH's engine. ``lines`` is the
    verify node's handoff (`#T` stands for its attempt's token), or `UNREAD` for a handoff that could not be read."""
    dag_run.calls_for(record, dag_run.derive(record, [], at), free_slots=8, per_call=8, omh_home=Path("/h"), now=at)
    token = dag_run.attempt_token(next(item for item in record["nodes"] if item["id"] == node_id))
    read = (lambda: (False, "backend_unanswered", [])) if lines == UNREAD else (
        lambda: (True, "", [line.replace("#T", f"#{token}") for line in lines]))
    dag_run.settle(record, dag_run.derive(record, [], at + 1), node_id, outcome, "", False,
                   read_handoff=lambda: (True, ""), now=at + 1, read_criteria=read,
                   verify_observed_criteria=(lambda *_: ("", [], observed)) if observed else None)


def _checked(case: str) -> dict:
    """The same checked criterion, before a remote read or after a local verify reporting met."""
    command = "python3 -m unittest tests.test_gate"
    record = _new(f"checked-{case}", [BUILD, CHECK], [dict(API, check=command)])
    if case in ("docker", "ssh"):
        record["backend"] = case
    _settle(record, "build", "accepted", 10.0)
    if "backend" not in record:
        outcome = "accepted" if case == "legacy" else case
        observed = {"api": {"status": "passed", "check": command, "tree_digest": "a" * 64}}
        _settle(record, "check", outcome, 20.0, [ALL_MET[0]], observed=observed if outcome == "accepted" else None)
        if case == "legacy":  # simulate an older accepted attempt without the stored summary
            del record["nodes"][-1]["attempts"][-1]["observed_criteria"]
    return record


def _remote_read() -> dict:
    """The remote verify reports met and unmet; both keep their source but only unmet stands."""
    record = _new("remote-read", [BUILD, CHECK], [dict(API, check="make api"), dict(DOCS, check="make docs")])
    record["backend"] = "ssh"
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "check", "failed", 20.0, [ALL_MET[0], "CRITERION docs #T: unmet - 404"])
    return record


def _newer_failed() -> dict:
    """A newer failed verify cannot borrow an older accepted verify's pass for the same check."""
    command = "make api"
    other = node("earlier", depends_on=("build",), role="verify")
    record = _new("newer-failed", [BUILD, CHECK, other], [dict(API, check=command)])
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "earlier", "accepted", 20.0, [ALL_MET[0]],
            observed={"api": {"status": "passed", "check": command, "tree_digest": "a" * 64}})
    _settle(record, "check", "failed", 30.0, [ALL_MET[0]])
    return record


def _mixed() -> dict:
    """One failed check: a criterion it marked met, one unmet, and one it wrote no line for (unobserved)."""
    record = _new("mixed", [BUILD, CHECK], [API, DOCS, PERF])
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "check", "failed", 20.0, ("CRITERION api #T: met - 200 text/csv", "CRITERION docs #T: unmet - 404"))
    return record


def _rerun_met() -> dict:
    """The check ran twice: only its last attempt's read counts, and that one marked every criterion met."""
    record = _new("rerun-met", [BUILD, CHECK], [API, DOCS])
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "check", "failed", 20.0, ("CRITERION api #T: met - 200 text/csv", "CRITERION docs #T: unmet - 404"))
    dag_run.repair(record, dag_run.derive(record, [], 25.0), "check", [node("fix", scope=("docs/api.md",))], 25.0)
    _settle(record, "fix", "accepted", 30.0)
    _settle(record, "check", "accepted", 40.0, ALL_MET)
    return record


def _rerun_unread() -> dict:
    """Attempt 1 failed with every criterion met; the accepted re-run's handoff was not read: nothing is checked."""
    record = _new("rerun-unread", [BUILD, CHECK], [API, DOCS])
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "check", "failed", 20.0, ALL_MET)
    dag_run.repair(record, dag_run.derive(record, [], 25.0), "check", [node("fix", scope=("src/api.py",))], 25.0)
    _settle(record, "fix", "accepted", 30.0)
    _settle(record, "check", "accepted", 40.0, UNREAD)
    return record


def _superseded() -> dict:
    """A repair group's check marked everything met and failed; a newer group replaced it: its read counts for nothing."""
    record = _new("superseded", [BUILD, CHECK], [API, DOCS])
    _settle(record, "build", "failed", 10.0)
    dag_run.repair(record, dag_run.derive(record, [], 15.0), "build",
                   [node("fix", scope=("src/api.py",)), node("reverify", depends_on=("fix",), role="verify")], 15.0)
    _settle(record, "fix", "accepted", 20.0)
    _settle(record, "reverify", "failed", 30.0, ALL_MET)
    dag_run.repair(record, dag_run.derive(record, [], 35.0), "reverify", [node("fix2", scope=("src/api.py",))], 35.0)
    _settle(record, "fix2", "accepted", 40.0)
    return record


def _newest_check() -> dict:
    """Two checks: the one settled later wins, though it stands first in the record."""
    record = _new("newest-check", [BUILD, node("check-a", depends_on=("build",), role="verify"),
                                   node("check-b", depends_on=("build",), role="verify")], [API, DOCS])
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "check-b", "failed", 20.0, ("CRITERION api #T: unmet - 500", "CRITERION docs #T: unmet - 404"))
    _settle(record, "check-a", "failed", 40.0, ("CRITERION api #T: met - 200 text/csv",))
    return record


def _same_time() -> dict:
    """Two checks settled at the same moment: the later one in the record wins."""
    record = _new("same-time", [BUILD, node("check-a", depends_on=("build",), role="verify"),
                                node("check-b", depends_on=("build",), role="verify")], [API, DOCS])
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "check-a", "failed", 20.0, ("CRITERION api #T: met - 200 text/csv", "CRITERION docs #T: unmet - 404"))
    _settle(record, "check-b", "failed", 20.0, ("CRITERION api #T: unmet - 500", "CRITERION docs #T: met - grep found it"))
    return record


def _not_run() -> dict:
    """The check is out and has not come back: every criterion is unchecked."""
    record = _new("not-run", [BUILD, CHECK], [API, DOCS])
    _settle(record, "build", "accepted", 10.0)
    dag_run.calls_for(record, dag_run.derive(record, [], 20.0), free_slots=8, per_call=8, omh_home=Path("/h"), now=20.0)
    return record


def _extended() -> dict:
    """A passed run extended with a new criterion: the old ones keep their read, the new one waits for its own check."""
    record = _new("extended", [BUILD, CHECK], [API, DOCS])
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "check", "accepted", 20.0, ALL_MET)
    dag_run.extend(record, dag_run.derive(record, [], 30.0),
                   [node("tune", scope=("src/export.py",)), node("recheck", depends_on=("tune",), role="verify")],
                   "check", 30.0, criteria=[PERF])
    return record


def _before_roles() -> dict:
    """A record stored before nodes carried a role: a node is a check when its id and label read like one, and a
    baseline word comes first, so the baseline's newer read is not a check's read."""
    record = _new("before-roles", [BUILD, node("verify-export", depends_on=("build",), role="verify"),
                                   node("baseline-audit", depends_on=("build",), role="verify")], [API, DOCS])
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "verify-export", "failed", 20.0, ("CRITERION api #T: met - 200 text/csv", "CRITERION docs #T: unmet - 404"))
    _settle(record, "baseline-audit", "failed", 40.0, ("CRITERION api #T: unmet - 500", "CRITERION docs #T: unmet - 404"))
    for item in record["nodes"]:
        del item["role"]
    return record


def _no_criteria() -> dict:
    """A run defined without criteria: nothing is added to it."""
    record = _new("no-criteria", [BUILD, CHECK], None)
    _settle(record, "build", "accepted", 10.0)
    _settle(record, "check", "accepted", 20.0)
    return record


CASES = (_mixed, _rerun_met, _rerun_unread, _superseded, _newest_check, _same_time, _not_run, _extended, _before_roles,
         _no_criteria, lambda: _checked("failed"), lambda: _checked("blocked"), lambda: _checked("accepted"),
         lambda: _checked("legacy"), lambda: _checked("docker"), lambda: _checked("ssh"), _remote_read, _newer_failed)
# What OMH's `criteria_view` must say for each run (None: no criteria), spelled out so a change in OMH shows here too.
WORDS = {
    "mixed": ("1/3 criteria met", {"api": "met", "docs": "unmet", "perf": "unobserved"}),
    "rerun-met": ("2/2 criteria met", {"api": "met", "docs": "met"}),
    "rerun-unread": ("0/2 criteria met", {"api": "unchecked", "docs": "unchecked"}),
    "superseded": ("0/2 criteria met", {"api": "unchecked", "docs": "unchecked"}),
    "newest-check": ("1/2 criteria met", {"api": "met", "docs": "unobserved"}),
    "same-time": ("1/2 criteria met", {"api": "unmet", "docs": "met"}),
    "not-run": ("0/2 criteria met", {"api": "unchecked", "docs": "unchecked"}),
    "extended": ("2/3 criteria met", {"api": "met", "docs": "met", "perf": "unchecked"}),
    "before-roles": ("1/2 criteria met", {"api": "met", "docs": "unmet"}),
    "no-criteria": None,
    "checked-failed": ("0/1 criteria met", {"api": "unobserved"}),
    "checked-blocked": ("0/1 criteria met", {"api": "unobserved"}),
    "checked-accepted": ("1/1 criteria met", {"api": "met"}),
    "checked-legacy": ("0/1 criteria met", {"api": "unobserved"}),
    "checked-docker": ("0/1 criteria met", {"api": "unobserved"}),
    "checked-ssh": ("0/1 criteria met", {"api": "unobserved"}),
    "remote-read": ("0/2 criteria met", {"api": "unobserved", "docs": "unmet"}),
    "newer-failed": ("0/1 criteria met", {"api": "unobserved"}),
}
# The verify node and attempt each status was read from, as the bridge names them (OMH's view names none).
READ_FROM = {
    "mixed": {"api": ("check", 1), "docs": ("check", 1), "perf": ("check", 1)},
    "rerun-met": {"api": ("check", 2), "docs": ("check", 2)},
    "newest-check": {"api": ("check-a", 1), "docs": ("check-a", 1)},
    "same-time": {"api": ("check-b", 1), "docs": ("check-b", 1)},
    "extended": {"api": ("check", 1), "docs": ("check", 1)},
    "before-roles": {"api": ("verify-export", 1), "docs": ("verify-export", 1)},
    "checked-failed": {"api": ("check", 1)},
    "checked-blocked": {"api": ("check", 1)},
    "checked-accepted": {"api": ("check", 1)},
    "checked-legacy": {"api": ("check", 1)},
    "remote-read": {"api": ("check", 1), "docs": ("check", 1)},
    "newer-failed": {"api": ("check", 1)},
}


class CriteriaStatusParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bridge = _bridge()
        cls.records = {str(record["run"]): record for record in (case() for case in CASES)}
        cls.runs = {name: cls.bridge.dag_to_run(record, "kami") for name, record in cls.records.items()}

    def view(self, name: str) -> dict | None:
        record = self.records[name]
        return dag_run.criteria_view(record, dag_run.derive(record, [], 100.0))

    def test_repaired_verify_waits_for_its_own_result(self) -> None:
        for result in ("accepted", "failed", "blocked"):
            with self.subTest(result=result):
                record = _new("rerun", [BUILD, CHECK], None)
                _settle(record, "build", "accepted", 10.0)
                _settle(record, "check", "failed", 20.0)
                dag_run.repair(record, dag_run.derive(record, [], 25.0), "check", [node("fix")], 25.0)
                _settle(record, "fix", "accepted", 30.0)
                for state in ("running", "done" if result == "accepted" else "needs_repair"):
                    derived = dag_run.derive(record, [], 50.0)
                    self.assertEqual(dag_run.run_state(record, derived), state)
                    run = self.bridge.dag_to_run(record, "kami")
                    expected = "failed" if state == "needs_repair" else state
                    self.assertEqual(run["state"], expected)
                    counts = self.bridge.run_summary(run)["counts"]
                    self.assertNotIn("repaired", counts)
                    self.assertEqual(counts["failed"], int(expected == "failed"))
                    if state == "running":
                        self.assertEqual(run["nodes"][1]["state"], "waiting")
                        self.assertNotIn("ended", run)
                        _settle(record, "check", result, 40.0)

    def test_omh_says_the_words_this_file_states(self) -> None:
        self.assertEqual(set(self.records), set(WORDS))
        for name, words in WORDS.items():
            view = self.view(name)
            # Rule 14 shares the count, not OMH's parenthesized observed/reported breakdown.
            said = None if view is None else (dag_run.criteria_count(view).partition(" (")[0],
                                              {i["id"]: i["status"] for i in view["items"]})
            self.assertEqual(said, words, name)
        # every status OMH knows is in the fixture
        self.assertEqual({status for words in WORDS.values() if words for status in words[1].values()},
                         {*dag_run.CRITERION_STATUSES, "unchecked"})

    def test_the_runs_are_the_cases_they_claim_to_be(self) -> None:
        def state(name: str, node_id: str) -> str:
            return dag_run.derive(self.records[name], [], 100.0)[node_id]["state"]

        attempts = {name: {item["id"]: item.get("attempts") or [] for item in record["nodes"]}
                    for name, record in self.records.items()}
        self.assertEqual([a["outcome"] for a in attempts["rerun-met"]["check"]], ["failed", "accepted"])
        self.assertNotIn("criteria", attempts["rerun-unread"]["check"][-1])
        self.assertEqual(attempts["rerun-unread"]["check"][0]["criteria"], {"api": "met", "docs": "met"})
        self.assertEqual(state("superseded", "reverify"), "superseded")
        self.assertEqual(attempts["superseded"]["reverify"][-1]["criteria"], {"api": "met", "docs": "met"})
        self.assertGreater(attempts["newest-check"]["check-a"][-1]["settled_at"],
                           attempts["newest-check"]["check-b"][-1]["settled_at"])
        self.assertEqual(attempts["same-time"]["check-a"][-1]["settled_at"],
                         attempts["same-time"]["check-b"][-1]["settled_at"])
        self.assertEqual(state("not-run", "check"), "handed_out")
        self.assertEqual([c["id"] for c in self.records["extended"]["criteria"]], ["api", "docs", "perf"])
        self.assertTrue(all("role" not in item for item in self.records["before-roles"]["nodes"]))
        self.assertNotIn("criteria", self.records["no-criteria"])
        for case in ("failed", "blocked", "accepted", "legacy"):
            attempt = attempts[f"checked-{case}"]["check"][-1]
            self.assertEqual(attempt["outcome"], "accepted" if case == "legacy" else case)
            self.assertEqual(attempt["criteria"], {"api": "met"})
            self.assertEqual("observed_criteria" in attempt, case == "accepted")

    def test_remote_and_newer_reads_preserve_the_reports_but_not_an_earlier_pass(self) -> None:
        remote = self.records["remote-read"]
        self.assertEqual(remote["backend"], "ssh")
        self.assertEqual(remote["nodes"][-1]["attempts"][-1]["criteria"], {"api": "met", "docs": "unmet"})
        nodes = {n["id"]: n["attempts"][-1] for n in self.records["newer-failed"]["nodes"]}
        earlier, later = nodes["earlier"], nodes["check"]
        self.assertLess(earlier["settled_at"], later["settled_at"])
        self.assertEqual((earlier["outcome"], later["outcome"]), ("accepted", "failed"))
        self.assertEqual(earlier["observed_criteria"]["api"]["status"], "passed")
        self.assertEqual(earlier["criteria"], later["criteria"])
        self.assertEqual(later["criteria"], {"api": "met"})
        self.assertNotIn("observed_criteria", later)

    def test_only_a_matching_pass_on_the_accepted_attempt_counts(self) -> None:
        for change in ({"status": "failed"}, {"check": "another command"}, {"tree_digest": ""}):
            with self.subTest(change=change):
                record = _checked("accepted")
                record["nodes"][-1]["attempts"][-1]["observed_criteria"]["api"].update(change)
                view = dag_run.criteria_view(record, dag_run.derive(record, [], 100.0))
                self.assertEqual(view["items"][0]["status"], "unobserved")
                run = self.bridge.dag_to_run(record, "kami")
                self.assertEqual(run["criteria"][0]["status"], view["items"][0]["status"])
                self.assertEqual(run["criteriaCount"], {"met": 0, "total": 1})

    def test_the_bridge_says_what_omh_says_for_the_same_record(self) -> None:
        for name, run in self.runs.items():
            view = self.view(name)
            with self.subTest(run=name):
                if view is None:
                    self.assertNotIn("criteria", run)
                    self.assertNotIn("criteriaCount", run)
                    self.assertTrue(all("criteria" not in a for n in run["nodes"] for a in n["attempts"]))
                    continue
                self.assertEqual([(c["id"], c["status"]) for c in run["criteria"]],
                                 [(i["id"], i["status"]) for i in view["items"]])
                self.assertEqual(run["criteriaCount"], {"met": view["met"], "total": view["total"]})
                self.assertEqual([c["id"] for c in run["criteria"] if c["status"] == "unmet"], view["unmet"])
                self.assertEqual([c["id"] for c in run["criteria"] if c["status"] == "unobserved"], view["unobserved"])
                # the run summary `runs.list` sends says the same (only the nodes are left out)
                summary = self.bridge.run_summary(run)
                self.assertEqual((summary["criteria"], summary["criteriaCount"]), (run["criteria"], run["criteriaCount"]))

    def test_each_status_names_its_source_only_when_there_was_a_read(self) -> None:
        for name, run in self.runs.items():
            record = self.records[name]
            derived = dag_run.derive(record, [], 100.0)
            nodes = {item["id"]: item for item in record["nodes"]}
            for c in run.get("criteria", []):
                with self.subTest(run=name, criterion=c["id"]):
                    if c["id"] not in READ_FROM.get(name, {}):
                        self.assertEqual(set(c), {"id", "text", "status"})
                        continue
                    self.assertEqual((c["node"], c["attempt"]), READ_FROM[name][c["id"]])
                    source = nodes[c["node"]]
                    # the node OMH would read: a verify node that is not superseded, by its last attempt
                    self.assertTrue(dag_run.is_verification(source))
                    self.assertNotEqual(derived[c["node"]]["state"], "superseded")
                    self.assertEqual(source["attempts"][-1]["n"], c["attempt"])
                    attempt = source["attempts"][-1]
                    item = next(i for i in record["criteria"] if i["id"] == c["id"])
                    self.assertEqual(dag_run.checked_status(item, attempt, attempt["criteria"][c["id"]]), c["status"])
            self.assertEqual({c["id"] for c in run.get("criteria", []) if "node" in c}, set(READ_FROM.get(name, {})), name)

    def test_a_verify_attempt_carries_the_status_words_it_read_and_nothing_else(self) -> None:
        for name, run in self.runs.items():
            raw = {item["id"]: item for item in self.records[name]["nodes"]}
            for n in run["nodes"]:
                for mapped, attempt in zip(n["attempts"], raw[n["id"]]["attempts"]):
                    with self.subTest(run=name, node=n["id"], attempt=mapped["n"]):
                        read = attempt.get("criteria") if dag_run.is_verification(raw[n["id"]]) else None
                        if not read or "criteria" not in run:
                            self.assertNotIn("criteria", mapped)
                            continue
                        self.assertEqual({c["id"]: c["status"] for c in mapped["criteria"]}, read)
                        self.assertTrue(all(set(c) == {"id", "status"} for c in mapped["criteria"]))
        # the superseded check's own attempt still says what it read, though the run's criteria take nothing from it
        reverify = next(n for n in self.runs["superseded"]["nodes"] if n["id"] == "reverify")
        self.assertEqual(reverify["attempts"][-1]["criteria"], [{"id": "api", "status": "met"}, {"id": "docs", "status": "met"}])
        # a handoff's evidence text never reaches the bridge's run: the record keeps the status words only
        self.assertNotIn("text/csv", json.dumps(self.runs))

    def test_the_omher_fixture_is_these_runs_through_the_bridge(self) -> None:
        words = {name: None if said is None else {"count": said[0], "criteria": said[1]} for name, said in WORDS.items()}
        fixture = json.dumps({"runs": list(self.runs.values()), "words": words}, indent=2, sort_keys=True) + "\n"
        if os.environ.get("OMH_WRITE_CRITERIA_FIXTURE") == "1":
            FIXTURE.write_text(fixture, encoding="utf-8")
        self.assertEqual(FIXTURE.read_text(encoding="utf-8"), fixture,
                         "re-derive with OMH_WRITE_CRITERIA_FIXTURE=1 and run runs.test.ts")


if __name__ == "__main__":
    unittest.main()
