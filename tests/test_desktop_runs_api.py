"""The Hermes Desktop DAG page's two backend routes: `/runs` (the run list) and `/run` (one run in full).

Driven the way `tests/test_desktop_half.py` drives `/hud`: the backend's pure functions without FastAPI, reading a
store a real `omh_dag` handler wrote, through the private package `plugin_api.load_reader` registers, so the code
under test is the bundle Hermes loads by path, not the `omh` package.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes, route  # noqa: E402
from _standalone_bundle import bundle_dir  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.plugin_bundle.omh.dashboard import plugin_api  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import ledger_key  # noqa: E402
from omh.plugin_bundle.omh.handoff_text import HANDOFF_BYTES, inert_links  # noqa: E402
from omh.plugin_bundle.omh.tools import dag_tool  # noqa: E402
from omh.tui import dag_evidence  # noqa: E402
from test_dag_tool import call, child_ended, child_started, handoff, node, slots_table  # noqa: E402

BUNDLE = bundle_dir()
OTHER = "20261020_150000_other"
KEY = ledger_key(PARENT)


def _runs_module():
    """The bundle's ``desktop_runs`` as the route reads it, loaded here so that a test stands without another one
    having called the route first."""
    module, _omh_home = plugin_api._omh_home(BUNDLE)
    return module


def define(run: str, *, at: float, session: str = PARENT, **extra: object) -> dict:
    """A small run defined at ``at``: one build node and a verify node after it."""
    nodes = extra.pop("nodes", [node("build", scope=("src/a.py",)), node("check", depends_on=("build",), role="verify")])
    arguments = {"action": "define", "run": run, "name": f"Run {run}", "nodes": nodes, **extra}
    with patch.object(dag_tool.time, "time", return_value=at):
        return json.loads(dag_tool.omh_dag_handler(arguments, session_id=session))


def touch(home, run: str, at: float, *, session: str = PARENT) -> None:
    """The record file's change time, which orders the scan, set to ``at``."""
    os.utime(dag_run.record_path(home.omh, session, run), (at, at))


def files_under(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


class RunListTests(unittest.TestCase):
    def test_the_list_is_newest_first_and_bounded(self) -> None:
        """Mutation: sort oldest first, or ignore `limit`: the page shows stale runs or every run at once."""
        now = time.time()
        with homes() as home:
            slots_table(home)
            for offset, run in enumerate(("old", "mid", "new")):
                define(run, at=now + offset)
                touch(home, run, now + offset)
            full = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)
            two = plugin_api.runs_payload(home.hermes, limit="2", bundle_root=BUNDLE)
        self.assertEqual(full["schema_version"], "omh_desktop_runs/v1")
        self.assertEqual([entry["run"] for entry in full["runs"]], ["new", "mid", "old"])
        self.assertFalse(full["truncated"])
        self.assertEqual([entry["run"] for entry in two["runs"]], ["new", "mid"])
        self.assertTrue(two["truncated"], "the limit cut the list, and the page is told")
        entry = full["runs"][0]
        self.assertEqual(
            (entry["key"], entry["title"], entry["state"], entry["session"], entry["started"], entry["ended"]),
            (KEY, "Run new", "running", PARENT, now + 2, None))
        self.assertEqual(entry["counts"], {"total": 2, "done": 0, "running": 0, "out": 1, "failed": 0, "parked": 0,
                                           "waiting": 1})
        self.assertNotIn("verdict", entry, "a run without criteria has no verdict to show")
        self.assertNotIn(str(home.omh), json.dumps(full), "no host path leaves the backend")

    def test_the_scan_stops_at_its_file_cap_and_says_so(self) -> None:
        """Mutation: drop `MAX_FILES_EXAMINED`: a store full of runs is read whole on every poll."""
        now = time.time()
        with homes() as home:
            slots_table(home)
            for offset, run in enumerate(("one", "two", "three")):
                define(run, at=now + offset)
            loaded = _runs_module()
            with patch.object(loaded, "MAX_FILES_EXAMINED", 2):
                capped = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)
        self.assertEqual(len(capped["runs"]), 2)
        self.assertTrue(capped["truncated"])

    def test_the_limit_query_is_held_to_its_bounds(self) -> None:
        """Mutation: read `limit` with `int()`: a bad query raises instead of falling back to the default."""
        self.assertEqual([plugin_api.run_limit(text) for text in ("", "abc", "-3", "0", "7", "9999", "٣", "1e3")],
                         [50, 50, 50, 1, 7, 200, 50, 50])

    def test_a_session_filter_keeps_that_session_s_runs(self) -> None:
        """Mutation: ignore `session`: another chat's runs show under this one."""
        now = time.time()
        with homes() as home:
            slots_table(home)
            define("mine", at=now)
            define("theirs", at=now + 1, session=OTHER)
            mine = plugin_api.runs_payload(home.hermes, PARENT, bundle_root=BUNDLE)
            theirs = plugin_api.runs_payload(home.hermes, OTHER, bundle_root=BUNDLE)
            every = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)
            nobody = plugin_api.runs_payload(home.hermes, "20261020_160000_nobody", bundle_root=BUNDLE)
        self.assertEqual([(entry["run"], entry["session"]) for entry in mine["runs"]], [("mine", PARENT)])
        self.assertEqual([(entry["run"], entry["key"]) for entry in theirs["runs"]], [("theirs", ledger_key(OTHER))])
        self.assertEqual([entry["run"] for entry in every["runs"]], ["theirs", "mine"])
        self.assertEqual(nobody["runs"], [])

    def test_an_empty_home_lists_nothing_and_writes_nothing(self) -> None:
        """Mutation: create the dag root to scan it: a read leaves folders behind in a home that had none."""
        with homes() as home:
            before = files_under(home.omh) + files_under(home.hermes)
            empty = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)
            unknown = plugin_api.run_payload(home.hermes, KEY, "feat", bundle_root=BUNDLE)
            after = files_under(home.omh) + files_under(home.hermes)
        self.assertEqual(empty, {"runs": [], "truncated": False, "schema_version": "omh_desktop_runs/v1"})
        self.assertEqual(unknown, {"error": "unknown run", "schema_version": "omh_desktop_run/v1"})
        self.assertEqual(before, after)

    def test_a_reader_exception_becomes_an_error_record(self) -> None:
        """Mutation: let the exception escape: the route answers 500 and the page cannot say what failed."""
        with homes() as home:
            loaded = _runs_module()
            with patch.object(loaded, "list_runs", side_effect=RuntimeError("store gone")), \
                    patch.object(loaded, "run_detail", side_effect=OSError("disk gone")):
                listed = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)
                one = plugin_api.run_payload(home.hermes, KEY, "feat", bundle_root=BUNDLE)
        self.assertEqual(listed, {"error": "RuntimeError: store gone", "schema_version": "omh_desktop_runs/v1"})
        self.assertEqual(one, {"error": "OSError: disk gone", "schema_version": "omh_desktop_run/v1"})


class RunDetailTests(unittest.TestCase):
    def _mixed_run(self, home, now: float) -> dict:
        """a parked twice (now parked, an attempt history), c accepted by a routed child, b and v waiting."""
        slots_table(home)
        with patch.object(dag_tool.time, "time", return_value=now):
            call(action="define", run="feat", name="Feature", goal="Ship the feature", nodes=[
                node("a", scope=("src/a.py",)), node("c", scope=("src/c.py",), label="Write C"),
                node("b", depends_on=("a",), scope=("src/b.py",)),
                node("v", depends_on=("b", "c"), role="verify")])
            route(home, "quick", "gpt-x", "high", written_at=now)
            child_started(home, "feat", "c", now=now)
            child_ended(home, "c", now=now)
            handoff(home, "feat", "c", "Done. [the PR](https://github.com/acme/app/pull/43) and "
                                       "[docs](https://docs.example/page) \x1b[31mred\x1b[0m ‮evil")
            call(action="settle", run="feat", node="c", outcome="accepted",
                 reason="opened https://github.com/acme/app/pull/42, tracked in https://github.com/acme/app/issues/3")
            call(action="settle", run="feat", node="a", outcome="parked", handle="ci:run-1", wake_at=now + 60)
        with patch.object(dag_tool.time, "time", return_value=now + 10):
            call(action="ready", run="feat", node="a", handle="ci:run-1")
            call(action="settle", run="feat", node="a", outcome="parked", handle="ci:run-2", wake_at=now + 3600)
        return plugin_api.run_payload(home.hermes, KEY, "feat", bundle_root=BUNDLE)

    def test_a_run_with_mixed_states_a_parked_node_and_an_attempt_history(self) -> None:
        """Mutation: drop the park, the attempts, the layer or the child's route: the page loses what it draws."""
        now = time.time()
        with homes() as home:
            detail = self._mixed_run(home, now)
        self.assertEqual(detail["schema_version"], "omh_desktop_run/v1")
        nodes = {item["id"]: item for item in detail["nodes"]}
        self.assertEqual([item["id"] for item in detail["nodes"]], ["a", "c", "b", "v"])
        self.assertEqual({key: (item["state"], item["layer"], item["deps"]) for key, item in nodes.items()},
                         {"a": ("parked", 0, []), "c": ("accepted", 0, []), "b": ("waiting", 1, ["a"]),
                          "v": ("waiting", 2, ["b", "c"])})
        parked = nodes["a"]
        self.assertEqual(parked["parked"], {"handle": "ci:run-2", "wake_at": now + 3600, "wake_asked": None,
                                            "parks_left": dag_run.MAX_PARKS - 2})
        self.assertEqual(parked["attempts"], [
            {"n": 1, "state": "parked", "workspace": "Workspace unobserved (no_workspace).", "started": now, "ended": now, "summary": "",
             "parked": {"handle": "ci:run-1", "wake_at": now + 10, "wake_asked": now + 60}},
            {"n": 2, "state": "parked", "workspace": "Workspace unobserved (no_workspace).", "started": now + 10, "ended": now + 10, "summary": "",
             "parked": {"handle": "ci:run-2", "wake_at": now + 3600, "wake_asked": None}},
        ])
        routed = nodes["c"]
        self.assertEqual((routed["label"], routed["category"], routed["model"], routed["route"], routed["route_why"],
                          routed["child_session"], routed["role"]),
                         ("Write C", "quick", "gpt-x", "quick", "head", "child-c", "build"))
        self.assertIsNone(routed["provider"], "the ledger keeps no provider for a child OMH routed")
        self.assertEqual((nodes["b"]["child_session"], nodes["b"]["attempts"], nodes["b"]["handoff"]["present"]),
                         (None, [], False))
        self.assertNotIn("parked", nodes["c"])
        self.assertEqual((detail["run"]["state"], detail["run"]["counts"]["parked"], detail["run"]["counts"]["done"]),
                         ("running", 1, 1))

    def test_a_pull_request_url_becomes_a_link_and_nothing_else_does(self) -> None:
        """Mutation: link every URL, or read the handoff after its targets were dropped: an issue or a docs page
        becomes a PR link, or the PR named only as a link target is lost."""
        with homes() as home:
            nodes = {item["id"]: item for item in self._mixed_run(home, time.time())["nodes"]}
        self.assertEqual(nodes["c"]["links"], [{"url": "https://github.com/acme/app/pull/42", "kind": "pull_request"},
                                                {"url": "https://github.com/acme/app/pull/43", "kind": "pull_request"}])
        self.assertEqual([item["links"] for key, item in nodes.items() if key != "c"], [[], [], []])
        # The handoff shows link labels, never targets, and no escape or bidi control.
        self.assertEqual(nodes["c"]["handoff"], {"text": "Done. the PR and docs red evil", "truncated": False,
                                                 "present": True})

    def test_the_merge_request_form_is_a_link_too(self) -> None:
        from omh.plugin_bundle.omh.desktop_runs import pull_request_links

        self.assertEqual(pull_request_links(["see https://gitlab.com/group/sub/app/-/merge_requests/7.",
                                             "not https://gitlab.com/group/app/-/issues/7 or xhttps://github.com/a/b/pull/1"]),
                         [{"url": "https://gitlab.com/group/sub/app/-/merge_requests/7", "kind": "merge_request"}])

    def test_a_handoff_past_the_cap_is_cut_and_flagged(self) -> None:
        """Mutation: read the handoff whole, or drop `truncated`: a huge report rides every poll unannounced."""
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a", scope=("src/a.py",))])
            handoff(home, "feat", "a", "y" * (HANDOFF_BYTES + 500))
            call(action="settle", run="feat", node="a", outcome="accepted")
            long = plugin_api.run_payload(home.hermes, KEY, "feat", bundle_root=BUNDLE)["nodes"][0]["handoff"]
            handoff(home, "feat", "a", "y" * HANDOFF_BYTES)
            exact = plugin_api.run_payload(home.hermes, KEY, "feat", bundle_root=BUNDLE)["nodes"][0]["handoff"]
        self.assertEqual((len(long["text"]), long["truncated"], long["present"]), (HANDOFF_BYTES, True, True))
        self.assertEqual((len(exact["text"]), exact["truncated"]), (HANDOFF_BYTES, False))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no named pipes here")
    def test_a_named_pipe_where_a_handoff_goes_is_refused_without_waiting(self) -> None:
        """Mutation: open the handoff without O_NONBLOCK: the read waits for a writer and holds its worker thread."""
        import threading

        answers: list[dict[str, object]] = []
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a", scope=("src/a.py",))])
            path = handoff(home, "feat", "a")
            call(action="settle", run="feat", node="a", outcome="accepted")
            path.unlink()
            os.mkfifo(path)
            reader = threading.Thread(
                target=lambda: answers.append(plugin_api.run_payload(home.hermes, KEY, "feat", bundle_root=BUNDLE)),
                daemon=True)
            reader.start()
            reader.join(10)
            waiting = reader.is_alive()
            if waiting:  # let the stuck read go, so the home can be removed
                os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK))
                reader.join(5)
        self.assertFalse(waiting, "the read waited on the pipe")
        self.assertEqual(answers[0]["nodes"][0]["handoff"], {"text": "", "truncated": False, "present": False})

    def test_criteria_come_with_their_verdicts(self) -> None:
        """Mutation: leave out the criteria or the verdict: the page cannot say whether the goal was checked."""
        criteria = [{"id": "api", "text": "The export API returns CSV"}, {"id": "docs", "text": "The docs name it"}]
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", goal="Ship the export API", criteria=criteria,
                 nodes=[node("build", scope=("src/api.py",)), node("check", depends_on=("build",), role="verify")])
            handoff(home, "feat", "build")
            call(action="settle", run="feat", node="build", outcome="accepted")
            open_list = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)["runs"][0]
            record = json.loads(dag_run.record_path(home.omh, PARENT, "feat").read_text(encoding="utf-8"))
            check = next(item for item in record["nodes"] if item["id"] == "check")
            token = dag_run.attempt_token(check)
            handoff(home, "feat", "check", f"CRITERION api #{token}: met - curl returned text/csv\n"
                                           f"CRITERION docs #{token}: met - grep found it")
            call(action="settle", run="feat", node="check", outcome="accepted")
            judged = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)["runs"][0]
            detail = plugin_api.run_payload(home.hermes, KEY, "feat", bundle_root=BUNDLE)["run"]
        self.assertNotIn("verdict", open_list, "no verify read yet: nothing was judged")
        self.assertEqual((judged["state"], judged["verdict"]), ("done", "reported"), "no code ran a check")
        self.assertIsNotNone(judged["ended"])
        self.assertEqual(detail["criteria"], [{"id": "api", "text": "The export API returns CSV", "verdict": "met", "evidence": "reported"},
                                              {"id": "docs", "text": "The docs name it", "verdict": "met", "evidence": "reported"}])
        self.assertEqual((detail["verdict"], detail["verdict_reasons"]), ("reported", []))


class RunReferenceTests(unittest.TestCase):
    def test_traversal_and_separators_in_key_or_run_are_refused(self) -> None:
        """Mutation: build the path before validating: `..` or a separator reaches outside the dag root."""
        refused = {"error": "invalid run reference", "schema_version": "omh_desktop_run/v1"}
        bad_keys = ["", "..", "../" + KEY, KEY + "/..", KEY + "\\x", "a/b", f"{KEY}/../{KEY}", "C:" + KEY,
                    KEY + ".json", "x" * 80 + "-" + "0" * 16, "/etc", "CON"]
        bad_runs = ["", "..", "../feat", "feat/..", "a\\b", "Feat", "feat.json", "-x", "x" * 33, "con", "nul", "\x00"]
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a")])
            for key in bad_keys:
                with self.subTest(key=key):
                    self.assertEqual(plugin_api.run_payload(home.hermes, key, "feat", bundle_root=BUNDLE), refused)
            for run in bad_runs:
                with self.subTest(run=run):
                    self.assertEqual(plugin_api.run_payload(home.hermes, KEY, run, bundle_root=BUNDLE), refused)
            good = plugin_api.run_payload(home.hermes, KEY, "feat", bundle_root=BUNDLE)
        self.assertNotIn("error", good)

    def test_a_linked_session_folder_or_record_is_refused(self) -> None:
        """Mutation: drop the root check, or `lstat` the resolved path: a link is read through to where it points,
        out of the dag root or onto another session's folder."""
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a")])
            root = dag_run.record_path(home.omh, PARENT, "feat").parent.parent
            outside = home.omh.parent / "outside"
            shutil.copytree(root / KEY, outside)
            out_key, in_key = ledger_key("20261020_170000_out"), ledger_key("20261020_170000_in")
            try:
                (root / out_key).symlink_to(outside, target_is_directory=True)
                (root / in_key).symlink_to(root / KEY, target_is_directory=True)
                (root / KEY / "copy.json").symlink_to(root / KEY / "feat.json")
            except OSError as error:  # Windows without the symlink privilege
                self.skipTest(f"no symlinks here: {error}")
            out_of_root = plugin_api.run_payload(home.hermes, out_key, "feat", bundle_root=BUNDLE)
            inside_root = plugin_api.run_payload(home.hermes, in_key, "feat", bundle_root=BUNDLE)
            through_file = plugin_api.run_payload(home.hermes, KEY, "copy", bundle_root=BUNDLE)
            listed = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)
        self.assertEqual(out_of_root["error"], "invalid run reference")
        self.assertEqual(inside_root["error"], "run record is a link or not a plain file")
        self.assertEqual(through_file["error"], "run record is a link or not a plain file")
        self.assertEqual([(entry["key"], entry["run"]) for entry in listed["runs"]], [(KEY, "feat")])

    def test_a_record_that_fails_authentication_is_an_error_record(self) -> None:
        """Mutation: skip `_authentic`: a record copied under another session's key is shown as that session's."""
        with homes() as home:
            slots_table(home)
            call(action="define", run="feat", nodes=[node("a")])
            source = dag_run.record_path(home.omh, PARENT, "feat")
            stranger = ledger_key(OTHER)
            (source.parent.parent / stranger).mkdir()
            shutil.copy(source, source.parent.parent / stranger / "feat.json")
            shutil.copy(source, source.parent / "renamed.json")
            (source.parent / "garbage.json").write_text("{not json", encoding="utf-8")
            moved = plugin_api.run_payload(home.hermes, stranger, "feat", bundle_root=BUNDLE)
            renamed = plugin_api.run_payload(home.hermes, KEY, "renamed", bundle_root=BUNDLE)
            garbage = plugin_api.run_payload(home.hermes, KEY, "garbage", bundle_root=BUNDLE)
            listed = plugin_api.runs_payload(home.hermes, bundle_root=BUNDLE)
        self.assertEqual(moved, {"error": "run record does not belong to this session key and run",
                                 "schema_version": "omh_desktop_run/v1"})
        self.assertEqual(renamed["error"], "run record does not belong to this session key and run")
        self.assertEqual(garbage["error"], "run record unreadable or not an omh_dag/v1 record")
        self.assertEqual([(entry["key"], entry["run"]) for entry in listed["runs"]], [(KEY, "feat")])


class SharedHandoffTextTests(unittest.TestCase):
    def test_the_tui_uses_the_bundle_s_handoff_cap_and_inert_links(self) -> None:
        """The TUI's evidence and the Desktop page drop link targets with one function and cut at one cap."""
        self.assertIs(dag_evidence._inert_links, inert_links)
        self.assertEqual(dag_evidence.HANDOFF_BYTES, HANDOFF_BYTES)
        self.assertEqual(inert_links("[a](https://x.example) ![i](y.png) [b]"), "a i [b]")


class MultiProfileResolutionTests(unittest.TestCase):
    def test_resolve_hermes_home_routes_valid_profiles_and_rejects_traversal(self) -> None:
        with homes() as home:
            base = home.hermes
            kami = base / "profiles" / "kami"
            kami.mkdir(parents=True)
            with patch.dict(os.environ, {"HERMES_HOME": str(base)}, clear=False):
                self.assertEqual(plugin_api.resolve_hermes_home(), base)
                self.assertEqual(plugin_api.resolve_hermes_home("kami"), kami)
                self.assertEqual(plugin_api.resolve_hermes_home("default"), base)
                for invalid in ("../etc", "missing-profile", " kami ", " ", "..", "/etc", "kami/other"):
                    with self.subTest(profile=invalid):
                        self.assertIsNone(plugin_api.resolve_hermes_home(invalid))
            # Launch home inside `<root>/profiles/<name>` can also route to sibling profiles
            other = base / "profiles" / "friren"
            other.mkdir(parents=True)
            with patch.dict(os.environ, {"HERMES_HOME": str(kami)}, clear=False):
                self.assertEqual(plugin_api.resolve_hermes_home("friren"), other)
                self.assertEqual(plugin_api.resolve_hermes_home("default"), base)

    def test_a_linked_profile_or_profiles_directory_is_not_an_owner(self) -> None:
        with homes() as home:
            profiles = home.hermes / "profiles"
            candidate = profiles / "other"
            candidate.mkdir(parents=True)
            for linked in (profiles, candidate):
                with self.subTest(link=linked), patch.object(Path, "is_symlink", lambda path: path == linked):
                    self.assertIsNone(plugin_api.resolve_hermes_home("other"))

    def test_an_unbound_sibling_cannot_read_the_launch_store(self) -> None:
        with homes() as home:
            slots_table(home)
            define("private", at=time.time())
            other = home.hermes / "profiles" / "other"
            other.mkdir(parents=True)
            cfg = other / "config.yaml"
            for value in ("", f"unrelated:\n  omh_home: {home.omh}\n", "plugins: {entries: {omh: {settings: {omh_home: /bad}}}}"):
                cfg.write_text(value, encoding="utf-8")
                for response in (plugin_api.hud_payload(other, PARENT), plugin_api.runs_payload(other),
                                 plugin_api.run_payload(other, KEY, "private")):
                    self.assertIn("unavailable", response["error"])
                    self.assertNotIn("private", json.dumps(response))
                    self.assertNotIn(str(home.hermes), json.dumps(response))
            self.assertEqual(plugin_api.runs_payload(home.hermes)["runs"][0]["run"], "private")
            cfg.write_text("plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: $HERMES_HOME/store\n",
                           encoding="utf-8")
            self.assertEqual(plugin_api._omh_home(BUNDLE, other)[1], (other / "store").resolve())
            self.assertEqual(plugin_api.runs_payload(other)["runs"], [])
            self.assertEqual(plugin_api.run_payload(other, KEY, "private")["error"], "unknown run")


if __name__ == "__main__":
    unittest.main()
