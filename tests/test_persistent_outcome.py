"""Persistent Outcome v1 rules (stub model: the model never runs; decisions are code)."""
import json
import os
import re
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from src.plugin_bundle.omh import persistent_background as bg
from src.plugin_bundle.omh import persistent_outcome as po


class OutcomeRules(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.counter = self.root / "counter"
        self.counter.write_text("3")
        self.metric = self.root / "metric.sh"
        # POSIX path and LF: on Windows sh reads a backslash as an escape and a CR as part of the path
        self.metric.write_text(f"cat {self.counter.as_posix()}\n", newline="\n")

    def card(self, **kw):
        args = dict(target=10, direction="at_least", budget_usd=1.0, max_attempts=3, frozen=[str(self.counter)])
        args.update(kw)
        return po.propose("keep the counter at least 10", self.metric, **args)

    def test_plain_message_gives_one_card_with_measured_baseline(self):
        card = self.card()
        self.assertEqual((card["kind"], card["baseline"], card["target"]), ("outcome_approval", 3.0, 10.0))
        self.assertIn(str(self.metric.resolve()), card["frozen"])
        self.assertIsNone(po.propose("what is the counter", self.metric, target=10, direction="at_least",
                                     budget_usd=1, max_attempts=1, frozen=[]))

    def test_nothing_runs_before_approval_and_widening_needs_new_card(self):
        self.assertFalse((self.root / "runtime").exists())
        card = self.card()
        path = po.approve(card, self.root)
        with self.assertRaises(PermissionError):
            po.amend(path, budget_usd=5)
        with self.assertRaises(po.ApprovedBefore):  # the same card again (a new card is a new id)
            po.approve(card, self.root)

    def test_record_freezes_metric_with_goalgate(self):
        record = json.loads(po.approve(self.card(), self.root).read_text())
        self.assertEqual(record["gate"]["command"], "sh " + str(self.metric.resolve()))
        self.assertEqual(len(record["frozen_sha"]), 2)  # metric script and its data source

    def test_in_band_tick_has_no_model_wake(self):
        path = po.approve(self.card(frozen=[]), self.root)
        self.assertFalse(po.tick(path)["wakeAgent"])

    def test_recurring_job_does_not_fire_after_outcome_met(self):
        path = po.approve(self.card(frozen=[]), self.root)
        self.counter.write_text("12")
        self.assertEqual(po.tick(path)["state"], "met")
        self.counter.write_text("1")
        out = po.tick(path)
        self.assertTrue(out["stopJob"])
        self.assertEqual(json.loads(path.read_text())["ticks"], 1)

    def test_user_stop_ends_job(self):
        path = po.approve(self.card(frozen=[]), self.root)
        po.stop(path)
        self.assertTrue(po.tick(path)["stopJob"])

    def test_frozen_metric_edit_pauses(self):
        path = po.approve(self.card(frozen=[]), self.root)
        self.metric.write_text("echo 99\n")
        self.assertEqual(po.tick(path)["state"], "paused")

    def test_keep_or_worse_is_scripted_and_two_discards_wake(self):
        path = po.approve(self.card(frozen=[]), self.root)
        self.counter.write_text("5")
        self.assertEqual(po.settle(path, 3.0, 0.1), "keep")
        self.assertEqual(po.settle(path, 5.0, 0.1), "worse")
        self.assertEqual(po.settle(path, 5.0, 0.1), "worse")
        record = json.loads(path.read_text())
        self.assertEqual((record["state"], [w["event"] for w in record["wakes"]]), ("paused", ["two_discards"]))

    def test_budget_out_stops_and_unrecorded_spend_holds(self):
        path = po.approve(self.card(frozen=[], budget_usd=0.2), self.root)
        self.assertEqual(po.budget_hold(json.loads(path.read_text()), None), "Spend evidence incomplete")
        po.settle(path, 0.0, 0.25)
        self.assertEqual(json.loads(path.read_text())["state"], "budget_out")

    def test_wake_only_four_events_and_capped(self):
        record = {"wakes": []}
        self.assertFalse(po.wake(record, "progress"))
        sent = [po.wake(record, "permission") for _ in range(5)]
        self.assertEqual(sent.count(True), po.WAKE_CAP)

    def test_background_card_accepts_outcome_budget(self):
        self.assertTrue(hasattr(bg, "outcome_limits"), "persistent_background.outcome_limits is missing")
        caps = {"rounds": 5, "minutes": 10, "spend": 2.0}
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_DISPATCH_IN_GATEWAY": "1"}), \
                mock.patch.object(bg.persistent, "_limits", return_value=caps):
            with self.assertRaises(ValueError):
                bg.limits(self.root)
            self.assertEqual(bg.outcome_limits(self.root, 1.5)["spend"], 1.5)
            with self.assertRaises(ValueError):
                bg.outcome_limits(self.root, 0)


class OutcomeWiring(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.counter = self.home / "counter"
        self.counter.write_text("12")
        self.spec = {"metric": f"cat {self.counter.as_posix()}", "target": 10, "direction": "at_least", "hold": True,
                     "work": [str(self.counter)], "budget_usd": 0.5, "max_attempts": 2}

    def test_parse_routes_outcome_sentence_and_controls(self):
        from src.plugin_bundle.omh import persistent_input as pi
        self.assertEqual(pi.parse("keep the counter at least 10", policy="natural"),
                         ("outcome", "keep the counter at least 10"))
        self.assertIsNone(pi.parse("keep the counter at least 10", policy="explicit"))
        self.assertEqual(pi.parse("/persistent approve 0123456789abcdef"), ("approve", "0123456789abcdef"))
        self.assertEqual(pi.parse("/persistent unwatch 0123456789abcdef"), ("outcome_stop", "0123456789abcdef"))

    def test_reject_schedules_nothing_and_approve_registers_no_agent_job(self):
        card = po.card_for(self.home, "keep the counter at least 10", self.spec)
        self.assertIn("/persistent approve " + card["id"], po.render(card))
        with mock.patch.object(po, "_cron") as cron:
            self.assertIn("rejected", po.decide(self.home, card["id"], "reject", deliver="telegram:21"))
            cron.assert_not_called()
            card = po.card_for(self.home, "keep the counter at least 10", self.spec)
            cron.return_value = {"success": True, "job_id": "j1"}
            po.decide(self.home, card["id"], "approve", deliver="telegram:21")
        self.assertEqual((cron.call_args.kwargs["no_agent"], cron.call_args.kwargs["script"]),
                         (True, f"omh-outcome-{card['id']}.py"))

    def test_hold_ticks_in_band_then_drift_opens_one_card_and_a_worse_non_git_attempt_pauses(self):
        card = po.card_for(self.home, "keep the counter at least 10", self.spec)
        path = po.approve(card, self.home)
        self.assertTrue(po.cron_tick(path)["in_band"])
        self.counter.write_text("4")
        with mock.patch.object(po, "_open_card", return_value={"task": "t_1", "before": 4.0}) as opened:
            self.assertEqual(po.cron_tick(path)["card"], "t_1")
            self.counter.write_text("2")  # the bounded card made it worse
            with _kanban_host(changed=[str(self.counter)]):
                self.assertEqual(po.cron_tick(path)["settled"], "paused")
        self.assertEqual((opened.call_count, self.counter.read_text()), (1, "2"))  # no git: nothing touched


class OutcomeFixes(unittest.TestCase):
    """Part 3: spawn through the allowlisted runner, unrecorded cost, crash-blocked drift card."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.counter = self.home / "counter"
        self.counter.write_text("12")
        self.spec = {"metric": f"cat {self.counter.as_posix()}", "target": 10, "direction": "at_least", "hold": True,
                     "work": [str(self.counter)], "budget_usd": 0.5, "max_attempts": 2, "max_minutes": 30}

    def test_metric_and_draft_spawn_only_through_the_evidence_runner(self):
        from src.plugin_bundle.omh.tools import evidence_tool
        self.assertFalse(hasattr(po, "subprocess"), "persistent_outcome must not import subprocess")
        script = self.home / "m.sh"
        script.write_text("echo 7\n")
        ran = {"outcome": "exited", "exit_code": 0, "output": "7\n"}
        with mock.patch.object(evidence_tool, "run_verification_command", return_value=ran) as runner:
            self.assertEqual(po.measure(script), 7.0)
            runner.return_value = dict(ran, output='{"metric": "echo 1", "target": 1}')
            self.assertEqual(po.draft("keep x at least 1")["target"], 1)
        self.assertEqual([c.args[0][0] for c in runner.call_args_list], ["sh", "hermes"])

    def test_unrecorded_cost_is_not_spend_attempts_and_wall_time_bound_it(self):
        card = po.card_for(self.home, "keep the counter at least 10", self.spec)
        self.assertIsNone(card["budget_usd"])  # the model's number is not a budget the person set
        self.assertIn("does not record cost", po.render(card))
        path = po.approve(card, self.home)
        self.assertIsNone(po.budget_hold(json.loads(path.read_text()), None))
        self.counter.write_text("4")
        self.assertEqual(po.settle(path, 3.0, None), "keep")
        self.assertEqual(json.loads(path.read_text())["state"], "active")  # was budget_out after one attempt
        record = json.loads(path.read_text())
        record["spent_seconds"] = 30 * 60
        path.write_text(json.dumps(record))
        self.assertEqual(po.tick(path)["state"], "budget_out")  # wall time, not dollars

    def test_explicit_money_budget_still_holds_on_unrecorded_spend(self):
        card = po.card_for(self.home, "keep the counter at least 10, spend at most $0.5", self.spec)
        self.assertEqual(card["budget_usd"], 0.5)
        path = po.approve(card, self.home)
        po.settle(path, 3.0, None)
        self.assertEqual(json.loads(path.read_text())["state"], "budget_out")
        caps = {"rounds": 5, "minutes": 10, "spend": None}
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_DISPATCH_IN_GATEWAY": "1"}), \
                mock.patch.object(bg.persistent, "_limits", return_value=caps):
            self.assertIsNone(bg.outcome_limits(self.home, None)["spend"])
            with mock.patch.object(bg.persistent, "_limits", return_value=dict(caps, spend=2.0)):
                with self.assertRaises(ValueError):  # a profile money cap is an explicit budget: hold
                    bg.outcome_limits(self.home, None)

    def test_drift_card_keeps_the_hermes_crash_retry(self):
        card = po.card_for(self.home, "keep the counter at least 10", self.spec)
        path = po.approve(card, self.home)
        created = _open_with_host_stub(path, json.loads(path.read_text()), 4.0)
        # max_retries=0 trips the Hermes breaker on the first worker crash: t_2e864d76 ended blocked
        # after its edit had landed. The Outcome's own attempt budget bounds the work instead.
        self.assertNotEqual(created.get("max_retries"), 0)
        self.assertEqual(created["max_runtime_seconds"], 600)


def _sha(text):
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()


def _kanban_host(created=None, status="done", changed=None, ended=None, written=None, commit=None):
    """A stub Hermes Kanban host (create_task/get_task/latest_run) under the suite's sys.modules policy.

    ended = the card's completed_at (Hermes stores whole seconds; default just after now).
    written = the hashes the worker recorded at its end (completion metadata "written_sha256"); default: the
    declared files as they are now, i.e. every probe edit made before this call belongs to the attempt."""
    import contextlib
    import time
    import types
    from _module_patch import patch_module_stubs
    ended = int(time.time()) + 2 if ended is None else ended
    if written is None and changed is not None:
        written = {p: _sha(Path(p).read_text()) if Path(p).is_file() else None for p in changed}
    made = {}  # what create_task stored, so get_task returns the card OMH made (creator, body, creation time)

    def create_task(conn, **kw):
        if created is not None:
            created.update(kw)
        made.update(kw, created_at=int(time.time()))
        return "t_1"
    kanban_db = types.SimpleNamespace(
        create_task=create_task,
        get_task=lambda conn, task_id: types.SimpleNamespace(
            id=task_id, status=status, started_at=ended - 30, completed_at=ended, created_by=made.get("created_by"),
            body=made.get("body"), created_at=made.get("created_at"), idempotency_key=made.get("idempotency_key")),
        list_tasks=lambda conn, **kw: [],
        archive_task=lambda conn, task_id, **kw: True,
        latest_run=lambda conn, task_id: types.SimpleNamespace(
            metadata=None if changed is None else {"changed_files": list(changed), "written_sha256": written,
                                                   "commit": commit}))
    connect = types.SimpleNamespace(connect_closing=lambda: contextlib.nullcontext(None))
    host = types.ModuleType("hermes_cli")
    host.kanban_db, host.kanban_db_connect = kanban_db, connect
    stack = contextlib.ExitStack()
    stack.enter_context(patch_module_stubs({"hermes_cli": host, "hermes_cli.kanban_db": kanban_db,
                                            "hermes_cli.kanban_db_connect": connect}))
    stack.enter_context(mock.patch.object(bg, "outcome_limits", create=True, return_value={"minutes": 10}))
    return stack


def _open_with_host_stub(path, record, value):
    """Run the real _open_card against a stub Kanban host; return the create_task kwargs."""
    created = {}
    with _kanban_host(created):
        po._open_card(path, record, value)
    return created


class AstraReviewProbes(unittest.TestCase):
    """Each case is the input of the independent review's probe.sh attack/edges run (review.md §3)."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.counter = self.home / "counter"
        self.counter.write_text("4")
        self.spec = {"metric": f"cat {self.counter.as_posix()}", "target": 10, "direction": "at_least", "hold": True,
                     "work": [str(self.counter)], "max_attempts": 3, "max_minutes": 5}

    def outcome(self, text="keep the counter at least 10", **spec):
        card = po.card_for(self.home, text, dict(self.spec, **spec))
        return card, po.approve(card, self.home)

    def record(self, path):
        return json.loads(path.read_text())

    def open_then_settle(self, path, finish, changed=None, ended=None, written=None):
        """The real drift tick opens one card on a stub host, the probe edits land, then the settlement tick."""
        with _kanban_host() as _:
            self.assertEqual(po.cron_tick(path)["card"], "t_1")
        finish()
        with _kanban_host(changed=changed, ended=ended, written=written):
            return po.cron_tick(path)

    # attack.frozen 'mid': counter 4 -> 2 and metric -> `echo 99` while the card is open
    def test_frozen_metric_changed_while_a_card_is_open_pauses_before_settlement(self):
        card, path = self.outcome()
        metric = Path(card["metric"])

        def finish():
            self.counter.write_text("2")
            metric.write_text("echo 99\n")
        out = self.open_then_settle(path, finish, changed=[str(self.counter)])
        record = self.record(path)
        self.assertEqual(record["state"], "paused")
        self.assertNotEqual(out["settled"], "keep")
        self.assertIsNone(record["settled"][-1]["after"])  # was after=99 from the edited metric
        self.assertNotEqual(record.get("last"), 99.0)

    # edges: the rendered $0.50 card dict changed to $5 before approve
    def test_card_terms_changed_before_approve_are_refused(self):
        card = po.card_for(self.home, "Raise the counter until it reaches 10, spend at most $0.50",
                           dict(self.spec, hold=False))
        self.assertEqual(card["budget_usd"], 0.5)
        card["budget_usd"] = 5
        with self.assertRaises(ValueError):
            po.approve(card, self.home)
        work = po.card_for(self.home, "keep the counter at least 10", self.spec)
        work["work"] = ["/etc/hosts"]  # edit scope is an approved term too
        with self.assertRaises(ValueError):
            po.approve(work, self.home)

    # attack.budget 'budget2': same id, stored cap widened to $5 with $0.50 already spent
    def test_stored_budget_widened_under_the_same_id_opens_no_work(self):
        _, path = self.outcome("keep the counter at least 10, spend at most $0.50")
        record = self.record(path)
        record.update(spent_usd=0.5, budget_usd=5)
        path.write_text(json.dumps(record))
        created = {}
        with _kanban_host(created):
            out = po.cron_tick(path)
        self.assertEqual(created, {})  # no card was opened
        self.assertTrue(out["stopJob"])
        self.assertNotEqual(self.record(path)["state"], "active")

    # attack.budget 'seconds': max_minutes=1 with 59 s spent gets 1 s, not 60
    def test_remaining_wall_time_is_seconds_not_a_rounded_minute(self):
        _, path = self.outcome(max_minutes=1)
        record = self.record(path)
        record["spent_seconds"] = 59
        created = _open_with_host_stub(path, record, 4.0)
        self.assertLessEqual(created["max_runtime_seconds"], 1)

    # attack.dirty: worker 4 -> 2 on counter, the user edits note while the card runs
    def test_revert_never_overwrites_a_concurrent_edit_and_pauses(self):
        note = self.home / "note"
        note.write_text("dirty before")
        _, path = self.outcome(work=[str(self.counter), str(note)])

        def finish():
            self.counter.write_text("2")
            note.write_text("user edit while running")
        out = self.open_then_settle(path, finish, changed=[str(self.counter)])
        self.assertEqual(note.read_text(), "user edit while running")
        self.assertEqual(self.record(path)["state"], "paused")
        self.assertEqual(out["settled"], "paused")

    def test_a_worse_attempt_outside_git_touches_no_file(self):
        note = self.home / "note"
        note.write_text("dirty before")
        _, path = self.outcome(work=[str(self.counter), str(note)])
        out = self.open_then_settle(path, lambda: self.counter.write_text("2"), changed=[str(self.counter)])
        self.assertEqual((out["settled"], self.counter.read_text(), note.read_text()),
                         ("paused", "2", "dirty before"))
        # an undeclared change is not the attempt's diff: refuse rather than guess
        self.counter.write_text("4")
        _, path = self.outcome("keep the counter at least 10 please", work=[str(self.counter)])
        out = self.open_then_settle(path, lambda: self.counter.write_text("2"))
        self.assertEqual((out["settled"], self.counter.read_text()), ("paused", "2"))

    # edges 'reached via worker': a one-shot target met by the card, then counter 1 before the next tick
    def test_one_shot_target_met_at_settlement_ends_the_outcome(self):
        _, path = self.outcome("Raise the counter until it reaches 10", hold=False)
        out = self.open_then_settle(path, lambda: self.counter.write_text("10"), changed=[str(self.counter)])
        self.assertEqual((out["settled"], out["state"]), ("keep", "met"))
        self.counter.write_text("1")
        created = {}
        with _kanban_host(created):
            self.assertTrue(po.cron_tick(path).get("stopJob"))
        self.assertEqual(created, {})  # no second card

    # attack.spend / edges 'price': the first amount is a target, the spend cue names the budget
    def test_budget_is_the_spend_amount_not_the_first_amount(self):
        self.assertEqual(po.stated_budget("Keep unit price below $10, spend at most $0.50 on fixes."), 0.5)
        self.assertIsNone(po.stated_budget("Keep unit price below $10."))

    # attack.parse / api.py: one-turn instructions are not monitoring, an uptime level is
    def test_natural_parse_separates_one_turn_instructions_from_monitoring(self):
        from src.plugin_bundle.omh import persistent_input as pi
        for text in ("Keep the answer under 100 words.", "Keep 2 decimal places in your answer.",
                     "Keep the first 2 rows and drop the rest."):
            with self.subTest(text=text):
                self.assertIsNone(pi.parse(text, policy="natural"))
        for text in ("Maintain 99.9% uptime.", "Reduce p95 latency below 200 ms.", "keep the counter at least 10"):
            with self.subTest(text=text):
                self.assertEqual(pi.parse(text, policy="natural"), ("outcome", text))

    # final review: 'no more than' in a budget clause is a cap, not a negation that makes it an example
    def test_keep_below_with_a_no_more_than_budget_routes_to_an_outcome(self):
        from src.plugin_bundle.omh import persistent_input as pi
        for text in ("Keep unit price below $10, spend no more than $0.50 on fixes.",
                     "Keep uptime above 99.5%, spend no more than $2."):
            with self.subTest(text=text):
                self.assertEqual(pi.parse(text, policy="natural"), ("outcome", text))
        self.assertEqual(po.stated_budget("Keep unit price below $10, spend no more than $0.50 on fixes."), 0.5)
        self.assertIsNone(pi.parse("No, keep unit price below $10.", policy="natural"))


class AstraLastReviewProbes(unittest.TestCase):
    """The three blockers of the independent last review (#4043), each with the reviewer's exact input."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parent's tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    open_then_settle = AstraReviewProbes.open_then_settle

    # P1-1: the generated tick script imported `src.plugin_bundle.omh` from parents[3], which in an installed
    # layout is not the repository root: Hermes' cron ran it into `ModuleNotFoundError: No module named 'src'`.
    def test_installed_cron_script_imports_the_installed_bundle_not_src(self):
        import importlib.util
        import shutil
        import subprocess
        import sys
        source = Path(po.__file__).resolve().parent
        for layout in (("profile", "plugins", "omh"), ("lib", "site-packages", "omh", "plugin_bundle", "omh")):
            with self.subTest(layout="/".join(layout)):
                root = Path(tempfile.mkdtemp())
                bundle = root.joinpath(*layout)
                shutil.copytree(source, bundle, ignore=shutil.ignore_patterns("__pycache__"))
                name = "installed_omh_" + layout[0]
                spec = importlib.util.spec_from_file_location(name, bundle / "__init__.py",
                                                              submodule_search_locations=[str(bundle)])
                package = importlib.util.module_from_spec(spec)
                sys.modules[name] = package
                self.addCleanup(lambda n=name: [sys.modules.pop(k) for k in list(sys.modules)
                                                if k == n or k.startswith(n + ".")])
                spec.loader.exec_module(package)
                installed = importlib.import_module(name + ".persistent_outcome")
                home = root / "hermes-home"
                card = installed.card_for(home, "Keep unit price below $10, spend no more than $0.50 on fixes.",
                                          {"metric": "printf 7", "target": 10, "direction": "at_most",
                                           "hold": True, "work": [], "max_attempts": 3, "max_minutes": 5})
                with mock.patch.object(installed, "_cron", return_value={"success": True, "job_id": "j1"}) as cron:
                    self.assertIn("approved", installed.decide(home, card["id"], "approve", deliver="telegram:21"))
                script = home / "scripts" / cron.call_args.kwargs["script"]
                # -I -S: no checkout on sys.path, no PYTHONPATH, no site-packages (so neither `src` nor `omh`)
                ran = subprocess.run([sys.executable, "-I", "-S", str(script)], cwd=str(root),
                                     capture_output=True, text=True, timeout=120)
                self.assertEqual(ran.returncode, 0, ran.stderr)
                self.assertEqual(json.loads(ran.stdout.strip().splitlines()[-1]),
                                 {"wakeAgent": False, "in_band": True, "value": 7.0})

    # P1-2: README.txt in work and changed_files, metric stays 4 against target 10 (no better -> revert)
    def readme_outcome(self, start):
        readme = self.home / "README.txt"
        if start is not None:
            readme.write_text(start)
        _, path = self.outcome(work=[str(readme)])
        return readme, path

    def test_revert_never_overwrites_a_user_edit_made_after_the_attempt_ended(self):
        import time
        readme, path = self.readme_outcome("initial")

        def finish():
            readme.write_text("bad attempt")
            readme.write_text("subsequent user change")  # the attempt ended before this write
        out = self.open_then_settle(path, finish, changed=[str(readme)], ended=int(time.time()) - 5,
                                    written={str(readme): _sha("bad attempt")})
        self.assertEqual(readme.read_text(), "subsequent user change")
        self.assertEqual(out["settled"], "paused")
        self.assertEqual(self.record(path)["state"], "paused")

    def test_a_file_the_attempt_created_outside_git_is_kept_and_pauses(self):
        readme, path = self.readme_outcome(None)
        out = self.open_then_settle(path, lambda: readme.write_text("bad attempt"), changed=[str(readme)])
        self.assertEqual((out["settled"], readme.read_text()), ("paused", "bad attempt"))
        self.assertEqual(self.record(path)["state"], "paused")

    def test_revert_keeps_a_created_file_the_user_then_edited(self):
        import time
        readme, path = self.readme_outcome(None)

        def finish():
            readme.write_text("bad attempt")
            readme.write_text("subsequent user change")
        out = self.open_then_settle(path, finish, changed=[str(readme)], ended=int(time.time()) - 5,
                                    written={str(readme): _sha("bad attempt")})
        self.assertEqual(readme.read_text(), "subsequent user change")
        self.assertEqual((out["settled"], self.record(path)["state"]), ("paused", "paused"))

    def test_a_file_the_attempt_modified_outside_git_is_kept_and_pauses(self):
        readme, path = self.readme_outcome("initial")
        out = self.open_then_settle(path, lambda: readme.write_text("bad attempt"), changed=[str(readme)])
        self.assertEqual((out["settled"], readme.read_text()), ("paused", "bad attempt"))

    # P1-3: "no higher than" was admitted by the router but rendered "no $ cap"
    def test_no_higher_than_spend_is_a_cap(self):
        from src.plugin_bundle.omh import persistent_input as pi
        text = "Keep unit price below $10, spend no higher than $0.50 on fixes."
        self.assertEqual(pi.parse(text, policy="natural"), ("outcome", text))
        card = po.card_for(self.home, text, dict(self.spec, hold=False))
        self.assertEqual(card["budget_usd"], 0.5)
        self.assertNotIn("no $ cap", po.render(card))
        for bound in ("no higher than", "no greater than", "no more than", "no above than", "at most", "up to",
                      "max", "maximum"):
            with self.subTest(bound=bound):
                text = f"Keep unit price below $10, spend {bound} $0.50 on fixes."
                self.assertEqual(pi.parse(text, policy="natural"), ("outcome", text))
                self.assertEqual(po.stated_budget(text), 0.5)



class AstraReReviewProbes(unittest.TestCase):
    """The two blockers of the GPT-6.3 Astra re-review of fadbf95b4 (#4043), each with the reviewer's exact input."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    open_then_settle = AstraReviewProbes.open_then_settle
    readme_outcome = AstraLastReviewProbes.readme_outcome

    # P1-1: metric 4 vs 10, README.txt absent and in work and changed_files, the worker creates it. After completion
    # a pre-existing user-draft.txt is moved onto README.txt with Path.replace: the rename keeps the draft's older
    # mtime, so the mtime proof passed and unlink() deleted the user's only copy.
    def test_revert_keeps_a_user_file_renamed_onto_a_path_the_attempt_created(self):
        draft = self.home / "user-draft.txt"
        draft.write_text("subsequent user change")
        readme, path = self.readme_outcome(None)

        def finish():
            readme.write_text("bad attempt")
            draft.replace(readme)  # after the attempt ended; no timestamp is touched
        out = self.open_then_settle(path, finish, changed=[str(readme)], ended=int(draft.stat().st_mtime) + 1,
                                    written={str(readme): _sha("bad attempt")})
        self.assertEqual(readme.read_text(), "subsequent user change")
        self.assertEqual((out["settled"], self.record(path)["state"]), ("paused", "paused"))

    def test_revert_keeps_a_user_file_renamed_onto_a_path_the_attempt_modified(self):
        draft = self.home / "user-draft.txt"
        draft.write_text("subsequent user change")
        readme, path = self.readme_outcome("initial")

        def finish():
            readme.write_text("bad attempt")
            draft.replace(readme)
        out = self.open_then_settle(path, finish, changed=[str(readme)], ended=int(draft.stat().st_mtime) + 1,
                                    written={str(readme): _sha("bad attempt")})
        self.assertEqual(readme.read_text(), "subsequent user change")
        self.assertEqual((out["settled"], self.record(path)["state"]), ("paused", "paused"))

    def test_a_declared_file_without_an_end_hash_is_never_reverted(self):
        for written in ({}, {"other": _sha("bad attempt")}, "not a map"):
            with self.subTest(written=written):
                self.setUp()  # a fresh home: the same card id cannot be approved twice
                readme, path = self.readme_outcome(None)
                out = self.open_then_settle(path, lambda r=readme: r.write_text("bad attempt"),
                                            changed=[str(readme)], written=written)
                self.assertEqual(readme.read_text(), "bad attempt")
                self.assertEqual((out["settled"], self.record(path)["state"]), ("paused", "paused"))

    # P1-2: the exact sentence routed to an outcome, but `_AMOUNT` needed a digit before the point: "no $ cap"
    def test_a_half_dollar_cap_with_no_leading_digit_is_the_budget(self):
        from src.plugin_bundle.omh import persistent_input as pi
        text = "Keep unit price below $10, spend no higher than $.50 on fixes."
        self.assertEqual(pi.parse(text, policy="natural"), ("outcome", text))
        card = po.card_for(self.home, text, dict(self.spec, hold=False))
        self.assertEqual(card["budget_usd"], 0.5)
        self.assertIn("budget $0.50 ", po.render(card))
        self.assertNotIn("no $ cap", po.render(card))

    def test_every_written_amount_form_parses_as_the_spend_cap(self):
        for amount, usd in (("$.50", 0.5), ("$ .50", 0.5), (".5 dollars", 0.5), ("$0.5", 0.5), ("$1", 1.0),
                            ("$1,000.00", 1000.0), ("1,000 dollars", 1000.0), ("0.50 usd", 0.5), ("$12", 12.0)):
            with self.subTest(amount=amount):
                text = f"Keep unit price below $10, spend no higher than {amount} on fixes."
                self.assertEqual(po.stated_budget(text), usd)
        for text, usd in (("Keep unit price below $10 with a $1,000.00 budget.", 1000.0),
                          ("Keep unit price below $10, budget: $.75.", 0.75),
                          ("Keep unit price below $10, spend $1. Then stop.", 1.0),  # "$1." is a dollar
                          ("Keep unit price below $.50.", None)):  # a target is not a budget
            with self.subTest(text=text):
                self.assertEqual(po.stated_budget(text), usd)


def _bsha(data):
    import hashlib
    return None if data is None else hashlib.sha256(data).hexdigest()


def _bytes_or_none(path):
    return path.read_bytes() if path.is_file() else None


class AstraFinalReviewProbes(unittest.TestCase):
    """The two blockers of the final re-review of 2a83c0f98 (#4043), with the reviewer's exact inputs: metric 4
    against target 10, worker-end hashes declared before the user saves. Rollback is byte-exact and all-or-nothing;
    settlement is total and counts each attempt once."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    open_then_settle = AstraReviewProbes.open_then_settle

    def two_files(self, a, b):
        files = (self.home / "a.txt", self.home / "b.txt")
        for path, data in zip(files, (a, b)):
            if data is not None:
                path.write_bytes(data)
        _, path = self.outcome(work=[str(p) for p in files])
        return files, path

    def assert_settled_once(self, path, state):
        record = self.record(path)
        self.assertEqual((record["state"], record["attempts"], "card" in record, len(record["settled"])),
                         (state, 1, False, 1))
        return record

    # P1-1: B saved by the user as CRLF; a text read normalised it to the snapshot and A alone was reverted
    def test_crlf_user_save_refuses_the_whole_rollback(self):
        (a, b), path = self.two_files(b"original\n", b"draft\n")

        def finish():
            a.write_bytes(b"bad attempt\n")
            b.write_bytes(b"worker draft\n")
            b.write_bytes(b"draft\r\n")  # the user's save, after the worker declared its end hashes
        out = self.open_then_settle(path, finish, changed=[str(a), str(b)],
                                    written={str(a): _bsha(b"bad attempt\n"), str(b): _bsha(b"worker draft\n")})
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b"bad attempt\n", b"draft\r\n"))
        self.assertEqual((out["settled"], out["state"]), ("paused", "paused"))
        self.assertEqual(self.assert_settled_once(path, "paused")["paused_kind"], "worse")

    # P1-2: B created by the worker, then saved by the user as UTF-16; settlement crashed on byte 0xff after the
    # attempt was saved, so the next tick counted the same card again
    def test_utf16_user_save_settles_once_and_pauses(self):
        (a, b), path = self.two_files(b"original\n", None)
        user = "user".encode("utf-16")

        def finish():
            a.write_bytes(b"bad attempt\n")
            b.write_bytes(b"worker draft\n")
            b.write_bytes(user)
        written = {str(a): _bsha(b"bad attempt\n"), str(b): _bsha(b"worker draft\n")}
        out = self.open_then_settle(path, finish, changed=[str(a), str(b)], written=written)
        self.assertEqual((out["settled"], out["state"]), ("paused", "paused"))
        with _kanban_host(changed=[str(a), str(b)], written=written):
            self.assertTrue(po.cron_tick(path)["stopJob"])
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b"bad attempt\n", user))
        self.assertEqual(self.assert_settled_once(path, "paused")["paused_kind"], "worse")

    def test_an_error_while_settling_pauses_once_with_a_typed_reason(self):
        _, path = self.outcome()
        out = self.open_then_settle(path, lambda: self.counter.write_bytes(b"\xff\xfe4\x00"),
                                    changed=[str(self.counter)], written={str(self.counter): _bsha(b"\xff\xfe4\x00")})
        self.assertEqual((out["settled"], out["state"]), ("paused", "paused"))
        with _kanban_host():
            po.cron_tick(path)
        record = self.assert_settled_once(path, "paused")
        self.assertEqual((record["paused_kind"], record["settled"][0]["kind"]), ("settle_error", "settle_error"))
        self.assertEqual([w["event"] for w in record["wakes"]], ["permission"])
        self.assertEqual(self.counter.read_bytes(), b"\xff\xfe4\x00")  # nothing judged, nothing touched

    # test_a_card_already_settled_is_retired_without_a_second_count was removed with the code it pinned (fix 2,
    # review point 9): settlement drops the card and appends `settled` in one atomic save under the record lock,
    # so a record that holds both can only be made by hand.

    def test_property_outside_git_no_byte_is_touched_and_each_attempt_counts_once(self):
        import random
        rng = random.Random(4043)
        encodings = ("utf-8", "utf-16", "utf-16-be", "utf-32", "latin-1", "cp1252", "shift_jis")

        def blob():
            if rng.random() < 0.3:
                return bytes(rng.randrange(256) for _ in range(rng.randrange(0, 16)))
            text = rng.choice(("draft", "user", "worker draft", "ünïcödé", "")) + rng.choice(("\n", "\r\n", "\r", ""))
            return text.encode(rng.choice(encodings), errors="replace")

        def place(path, data):
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(data)
        outcomes = set()
        for case in range(40):
            with self.subTest(case=case):
                self.setUp()  # a fresh home: the same card id cannot be approved twice
                files = [self.home / f"w{i}.txt" for i in range(rng.randrange(1, 4))]
                original = {f: blob() if rng.random() < 0.7 else None for f in files}
                worker = {f: blob() if rng.random() < 0.85 else None for f in files}
                user = {f: worker[f] if rng.random() < 0.6 else (blob() if rng.random() < 0.9 else None)
                        for f in files}
                for f in files:
                    place(f, original[f])
                _, path = self.outcome(work=[str(f) for f in files])

                def finish():
                    for f in files:
                        place(f, worker[f])
                    for f in files:
                        place(f, user[f])
                written = {str(f): _bsha(worker[f]) for f in files}
                out = self.open_then_settle(path, finish, changed=[str(f) for f in files], written=written)
                final = {f: _bytes_or_none(f) for f in files}
                # a worse attempt is never undone: paused, every file exactly as the user left it
                self.assertEqual((out["settled"], out["state"], final), ("paused", "paused", user))
                outcomes.add(out["settled"])
                with _kanban_host():
                    po.cron_tick(path)  # a later tick never counts the settled attempt again
                self.assertEqual(self.record(path)["attempts"], 1)
        self.assertEqual(outcomes, {"paused"})


def _git(cwd, *args):
    import subprocess
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


_ARMED = []  # (victim, work dir): delete victim at the first in-process write inside the work dir, then disarm
_HOOKED = []


def _delete_on_first_write(event, args):
    """Delete the victim at the first in-process write inside the work dir.

    An outcome-record write does not count: the record lives under runtime/persistent/outcomes and is replaced
    atomically (a `.<name>.*.tmp` beside it, then os.replace), the same exemption as omh/outcome-parent-card
    3e529c35c. That rename is the product's own bookkeeping outside the work dir, not a write to the attempt's files."""
    if not _ARMED or event not in ("open", "os.replace", "os.rename", "os.remove"):
        return
    victim, workdir = _ARMED[0]
    if event in ("os.replace", "os.rename") and Path(os.fsdecode(args[1])).parent.name in ("outcomes", "pending"):
        return
    if event == "open":
        target, mode, flags = args
        writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            mode is None and isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR))
        if not (writes and isinstance(target, (str, bytes)) and Path(os.fsdecode(target)).parent == workdir):
            return
    _ARMED.clear()  # before unlink: unlink raises its own os.remove event
    victim.unlink(missing_ok=True)


class WorseAttemptTouchesNothing(unittest.TestCase):
    """#4043: a worse attempt is never undone automatically, in or out of git. It pauses, touches no file and no git
    state, and wakes the person once. The reviewer's symlink, mid-rollback deletion, moved-HEAD and dirty inputs."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    open_then_settle = AstraReviewProbes.open_then_settle
    two_files = AstraFinalReviewProbes.two_files
    assert_settled_once = AstraFinalReviewProbes.assert_settled_once

    def assert_asked(self, out, path, files):
        record = self.assert_settled_once(path, "paused")
        self.assertEqual((out["settled"], record["paused_kind"], out["wakeAgent"]), ("paused", "worse", True))
        self.assertRegex(out["message"], r"attempt 1 (made the value worse \(4 to |did not change the value \(still 4\))")
        for f in files:
            self.assertIn(str(f), out["message"])
        with _kanban_host():  # paused: the next tick is silent, so the person is woken once
            self.assertFalse(po.cron_tick(path)["wakeAgent"])

    # reviewer P1-1: B links to source.txt (B0); the worker writes B1 through the link; metric 4 vs 10
    def test_symlink_input_touches_nothing_and_pauses(self):
        source = self.home / "source.txt"
        source.write_bytes(b"B0\n")
        a, b = self.home / "a.txt", self.home / "b.txt"
        a.write_bytes(b"A0\n")
        b.symlink_to(source)
        _, path = self.outcome(work=[str(a), str(b)])

        def finish():
            a.write_bytes(b"A1\n")
            b.write_bytes(b"B1\n")
        out = self.open_then_settle(path, finish, changed=[str(a), str(b)])
        self.assertEqual((b.is_symlink(), source.read_bytes(), a.read_bytes()), (True, b"B1\n", b"A1\n"))
        self.assert_asked(out, path, [a, b])

    # reviewer P1-2: B is deleted at the first write of the settlement (B existing before, or created by the worker)
    def test_deletion_mid_settlement_input_touches_nothing_and_pauses(self):
        import sys
        if not _HOOKED:  # an audit hook cannot be removed; it stays inert while _ARMED is empty
            sys.addaudithook(_delete_on_first_write)
            _HOOKED.append(True)
        self.addCleanup(_ARMED.clear)
        for b0 in (b"B0\n", None):
            with self.subTest(existing=b0 is not None):
                self.setUp()
                (a, b), path = self.two_files(b"A0\n", b0)

                def finish(a=a, b=b):
                    a.write_bytes(b"A1\n")
                    b.write_bytes(b"B1\n")
                    _ARMED[:] = [(b, self.home)]
                out = self.open_then_settle(path, finish, changed=[str(a), str(b)])
                self.assertEqual(_ARMED, [(b, self.home)], "settlement wrote inside the work dir")
                _ARMED.clear()
                self.assertEqual((a.read_bytes(), b.read_bytes()), (b"A1\n", b"B1\n"))
                self.assert_asked(out, path, [a, b])

    def git_outcome(self):
        ws = self.home / "ws"
        ws.mkdir()
        _git(ws, "init", "-q")
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            _git(ws, "config", key, value)
        counter = ws / "counter"
        counter.write_text("4")
        _git(ws, "add", "counter")
        _git(ws, "commit", "-qm", "base")
        _, path = self.outcome(metric=f"cat {counter.as_posix()}", work=[str(counter)])
        return ws, counter, path

    def attempt(self, ws, counter, path, after=lambda: None):
        """The drift tick opens one card; the worker commits a worse counter; `after` runs; then settlement."""
        with _kanban_host():
            self.assertEqual(po.cron_tick(path)["card"], "t_1")
        counter.write_text("2")
        _git(ws, "commit", "-qam", "attempt")
        sha = _git(ws, "rev-parse", "HEAD")
        after()
        with _kanban_host(changed=[str(counter)], commit=sha):
            return sha, po.cron_tick(path)

    def test_moved_head_pauses_and_touches_nothing(self):
        ws, counter, path = self.git_outcome()

        def user_commit():
            (ws / "notes").write_text("user")
            _git(ws, "add", "notes")
            _git(ws, "commit", "-qm", "user")
        _, out = self.attempt(ws, counter, path, user_commit)
        head = _git(ws, "rev-parse", "HEAD")
        self.assertEqual((counter.read_text(), _git(ws, "log", "-1", "--format=%s")), ("2", "user"))
        self.assert_asked(out, path, [counter])
        self.assertEqual(_git(ws, "rev-parse", "HEAD"), head)

    def test_dirty_tree_pauses_and_touches_nothing(self):
        for name, dirty in (("tracked", lambda ws, c: c.write_text("3")),
                            ("untracked", lambda ws, c: (ws / "scratch.txt").write_text("user"))):
            with self.subTest(dirty=name):
                self.setUp()
                ws, counter, path = self.git_outcome()
                sha, out = self.attempt(ws, counter, path, lambda: dirty(ws, counter))
                self.assertEqual(_git(ws, "rev-parse", "HEAD"), sha)
                self.assertEqual(counter.read_text(), "3" if name == "tracked" else "2")
                self.assert_asked(out, path, [counter])


_AT_GIT_REVERT = []  # the person's change, run once when anything launches `git revert` (the reviewer's race window)
_SPAWN_HOOKED = []


def _race_at_git_revert(event, args):
    if event != "subprocess.Popen" or not _AT_GIT_REVERT:
        return
    argv = args[1] if isinstance(args[1], (list, tuple)) else [args[1]]
    if "revert" in [str(arg) for arg in argv]:
        _AT_GIT_REVERT.pop()()  # popped first: the change may spawn git itself


class NoAutoRevert(unittest.TestCase):
    """#4043 binding decision: any automatic revert of a live workspace races the person (check, then act), so there
    is none. A worse attempt touches no file and no git state: the outcome pauses (paused_kind "worse") and the person
    is woken once with before/after, `git revert <sha>` when the attempt recorded one, and the changed files. The
    reviewer's deletion-after-validation and HEAD-change inputs run at the moment `git revert` would launch."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    assert_settled_once = AstraFinalReviewProbes.assert_settled_once

    def repo(self, files):
        ws = self.home / "ws"
        ws.mkdir()
        _git(ws, "init", "-q")
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            _git(ws, "config", key, value)
        for name, data in files.items():
            (ws / name).write_bytes(data)
        _git(ws, "add", "-A")
        _git(ws, "commit", "-qm", "base")
        return ws

    def worse_attempt(self, ws, edits, race=None, commit=True):
        """Metric `cat a.txt` 4 against at least 10: drift opens one card, the worker writes `edits` and commits
        (a.txt -> 2), then settlement runs with `race` armed at any `git revert` launch. If nothing launched one,
        the person's change lands right after settlement instead: the final workspace is the person's either way."""
        import sys
        if not _SPAWN_HOOKED:  # an audit hook cannot be removed; it stays inert while _AT_GIT_REVERT is empty
            sys.addaudithook(_race_at_git_revert)
            _SPAWN_HOOKED.append(True)
        self.addCleanup(_AT_GIT_REVERT.clear)
        files = [str(ws / name) for name in edits]
        _, path = self.outcome(metric=f"cat {(ws / 'a.txt').as_posix()}", work=files)
        with _kanban_host():
            self.assertEqual(po.cron_tick(path)["card"], "t_1")
        for name, data in edits.items():
            (ws / name).write_bytes(data)
        _git(ws, "add", "-A")
        _git(ws, "commit", "-qm", "attempt")
        sha = _git(ws, "rev-parse", "HEAD")
        _AT_GIT_REVERT[:] = [race] if race else []
        with _kanban_host(changed=files, commit=sha if commit else None):
            out = po.cron_tick(path)
        if _AT_GIT_REVERT:
            _AT_GIT_REVERT.pop()()
        return path, sha, files, out

    def workspace(self, ws):
        """Every byte outside .git, HEAD, and git status: the whole state the person sees."""
        files = {str(p.relative_to(ws)): p.read_bytes() for p in sorted(ws.rglob("*"))
                 if p.is_file() and ".git" not in p.relative_to(ws).parts}
        return files, _git(ws, "rev-parse", "HEAD"), _git(ws, "status", "--porcelain", "--untracked-files=all")

    def assert_asked_once(self, out, path, sha, files):
        record = self.assert_settled_once(path, "paused")
        self.assertEqual((out["settled"], out["state"], record["paused_kind"], out["wakeAgent"]),
                         ("paused", "paused", "worse", True))
        undo = f" To undo that change: git revert {sha}." if sha else ""
        self.assertIn(f"is paused: attempt 1 made the value worse (4 to 2). Changed files: {', '.join(files)}.{undo} "
                      "No more attempts will start.", out["message"])
        self.assertEqual([w["event"] for w in record["wakes"]], ["permission"])
        with _kanban_host():  # paused: the next tick is silent, so the person is woken once
            later = po.cron_tick(path)
        self.assertEqual((later["wakeAgent"], "message" in later), (False, False))

    # reviewer P1: A 4 -> 2, B B0 -> B1 (or created B1); the person deletes B when `git revert` launches
    def test_deletion_after_validation_leaves_the_workspace_byte_identical_and_pauses(self):
        for existing in (True, False):
            with self.subTest(existing_b=existing):
                self.setUp()
                ws = self.repo({"a.txt": b"4", **({"b.txt": b"B0"} if existing else {})})
                path, sha, files, out = self.worse_attempt(ws, {"a.txt": b"2", "b.txt": b"B1"},
                                                           lambda: (ws / "b.txt").unlink())
                self.assertEqual(self.workspace(ws), ({"a.txt": b"2"}, sha, "D b.txt"))
                self.assert_asked_once(out, path, sha, files)

    # reviewer P1: the person commits an unrelated edit, or creates an untracked note, when `git revert` launches
    def test_head_change_at_revert_time_leaves_the_workspace_byte_identical_and_pauses(self):
        for kind in ("commit", "untracked"):
            with self.subTest(change=kind):
                self.setUp()
                ws = self.repo({"a.txt": b"4", "b.txt": b"B0"})
                heads = []

                def change(ws=ws, kind=kind, heads=heads):
                    (ws / "note.txt").write_bytes(b"user")
                    if kind == "commit":
                        _git(ws, "add", "note.txt")
                        _git(ws, "commit", "-qm", "user")
                        heads.append(_git(ws, "rev-parse", "HEAD"))
                path, sha, files, out = self.worse_attempt(ws, {"a.txt": b"2", "b.txt": b"B1"}, change)
                user_head = heads[0] if heads else sha
                self.assertEqual(self.workspace(ws), ({"a.txt": b"2", "b.txt": b"B1", "note.txt": b"user"},
                                                      user_head, "" if kind == "commit" else "?? note.txt"))
                self.assert_asked_once(out, path, sha, files)

    def test_clean_git_attempt_pauses_with_the_suggested_git_revert(self):
        for recorded in (True, False):
            with self.subTest(commit_recorded=recorded):
                self.setUp()
                ws = self.repo({"a.txt": b"4"})
                path, sha, files, out = self.worse_attempt(ws, {"a.txt": b"2"}, commit=recorded)
                self.assertEqual(self.workspace(ws), ({"a.txt": b"2"}, sha, ""))
                self.assert_asked_once(out, path, sha if recorded else None, files)
                if recorded:  # the suggested command is the real undo when the person runs it
                    _git(ws, "revert", "--no-edit", sha)
                    self.assertEqual((ws / "a.txt").read_bytes(), b"4")


class AstraFinalReviewFix(unittest.TestCase):
    """Final review of 73eacb85a (#4043): one pause is exactly one wake, and the metric script runs on Windows."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    open_then_settle = AstraReviewProbes.open_then_settle

    # reviewer P2: "spend no higher than $.50", unrecorded Kanban cost, one worse attempt 4 -> 2 recorded
    # [budget_out, permission]: two wake slots for one pause. Since stop-wins.md point 4 the money case starts no
    # attempt at all (the approval card says the money limit is held while cost is unrecorded): it pauses once.
    def test_a_capped_worse_attempt_records_exactly_one_wake(self):
        for text in ("Keep the counter at least 10, spend no higher than $.50 on fixes.",
                     "Keep the counter at least 10"):
            with self.subTest(text=text):
                self.setUp()
                _, path = self.outcome(text=text)
                if "$" in text:
                    created = {}
                    with _kanban_host(created):
                        out = po.cron_tick(path)
                    record = self.record(path)
                    self.assertEqual((created, record["state"], record["paused_kind"]),
                                     ({}, "paused", "money_unrecorded"))
                    self.assertEqual([w["event"] for w in record["wakes"]], ["permission"])
                    self.assertTrue(out["wakeAgent"])
                    continue
                out = self.open_then_settle(path, lambda: self.counter.write_text("2"), changed=[str(self.counter)])
                record = self.record(path)
                self.assertEqual((record["budget_usd"], record["state"], record["paused_kind"]),
                                 (None, "paused", "worse"))
                self.assertEqual([w["event"] for w in record["wakes"]], ["permission"])
                self.assertTrue(out["wakeAgent"] and "attempt 1 made the value worse (4 to " in out["message"])

    # test-windows (run 50850858222): text mode writes the drafted metric line as CRLF, so sh ran `cat <path>\r`
    def test_the_drafted_metric_script_is_lf_under_windows_text_mode(self):
        write_text = Path.write_text

        def windows_text_mode(self, data, encoding=None, errors=None, newline=None):
            return write_text(self, data, encoding=encoding, errors=errors,
                              newline="\r\n" if newline is None else newline)
        with mock.patch.object(Path, "write_text", windows_text_mode):
            card = po.card_for(self.home, "keep the counter at least 10", self.spec)
        self.assertEqual(card["baseline"], 4.0)
        self.assertNotIn(b"\r", Path(card["metric"]).read_bytes())


class StopNeverFails(unittest.TestCase):
    """A stop must never fail (stop-wins.md, owner rule): a damaged record, a locked board or a refused schedule
    removal still stops the outcome, and the reply says what was stopped and what could not be checked."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record

    def approved(self, text="keep the counter at least 10"):
        card = po.card_for(self.home, text, self.spec)
        with mock.patch.object(po, "_cron", return_value={"success": True, "job_id": "job1"}):
            po.decide(self.home, card["id"], "approve", deliver="local")
        return card["id"], po._dir(self.home) / (card["id"] + ".json")

    def damage(self, path, how):
        record = self.record(path)
        if how == "missing keys":
            for key in ("state", "metric", "attempts"):
                record.pop(key)
            path.write_text(json.dumps(record))
        elif how == "unreadable":
            path.write_bytes(b"\xff\xfe{not json")
        elif how == "deeply nested":
            path.write_text("[" * 100000 + "]" * 100000)
        elif how == "another card":
            record["id"] = "0123456789abcdef"
            path.write_text(json.dumps(record))
        elif how == "not a dict":
            path.write_text("[1, 2]")

    def test_a_damaged_record_still_stops_removes_the_schedule_and_every_later_check_honours_it(self):
        for how in ("missing keys", "unreadable", "deeply nested", "another card", "not a dict"):
            with self.subTest(damage=how):
                self.setUp()
                cid, path = self.approved()
                self.damage(path, how)
                with mock.patch.object(po, "_cron", return_value={"success": True}) as cron:
                    reply = po.stop_outcome(self.home, cid)
                self.assertEqual(cron.call_args.kwargs, {"action": "remove", "job_id": f"omh-outcome-{cid}"})
                self.assertIn(f"Outcome {cid} stopped", reply)
                self.assertIn("schedule removed", reply)
                if how == "missing keys":  # id kept: since fix 2 the record is read field by field and stopped
                    self.assertEqual(self.record(path)["state"], "stopped")
                else:
                    self.assertIn("could not be read", reply)
                created = {}
                self.counter.write_text("4")  # drift: a live check would open an attempt
                with _kanban_host(created):
                    out = po.cron_tick(str(path))
                self.assertEqual((created, out.get("wakeAgent"), out.get("stopJob")), ({}, False, True))
                self.assertNotIn("message", out)

    def test_a_locked_or_missing_board_still_stops_and_names_the_running_attempt(self):
        import sqlite3
        for error in (sqlite3.OperationalError("database is locked"), FileNotFoundError("kanban.db"),
                      RuntimeError("KanbanDbCorruptError")):
            with self.subTest(error=type(error).__name__):
                self.setUp()
                cid, path = self.approved()
                self.counter.write_text("4")
                with _kanban_host():
                    self.assertEqual(po.cron_tick(str(path))["card"], "t_1")
                # the board itself fails (since fix 2 _end_attempt catches board errors and words the reply)
                with mock.patch.object(po, "_cron", return_value={"success": True}), _kanban_host():
                    with mock.patch.object(sys.modules["hermes_cli"].kanban_db, "get_task", side_effect=error):
                        reply = po.stop_outcome(self.home, cid)
                self.assertEqual(self.record(path)["state"], "stopped")
                self.assertIn("schedule removed", reply)
                self.assertIn("Whether attempt 1 (card t_1) is running is unknown", reply)  # never guessed (fix 3)
                self.assertIn("its result will be ignored.", reply)

    def test_a_refused_schedule_removal_is_said_and_the_next_check_does_nothing(self):
        cid, path = self.approved()
        with mock.patch.object(po, "_cron", return_value={"success": False, "error": "cron store locked"}):
            reply = po.stop_outcome(self.home, cid)
        self.assertIn("could not remove its schedule (the scheduler refused)", reply)
        self.assertEqual(self.record(path)["state"], "stopped")
        self.counter.write_text("4")
        created = {}
        with _kanban_host(created):
            out = po.cron_tick(str(path))
        self.assertEqual((created, out["wakeAgent"], out["stopJob"]), ({}, False, True))
        # a cron tool that raises is the same refusal, never a failed stop
        cid, path = self.approved("keep the counter at least 10 again")
        with mock.patch.object(po, "_cron", side_effect=ImportError("no cron tool")):
            reply = po.stop_outcome(self.home, cid)
        self.assertIn("could not remove its schedule (the scheduler did not answer)", reply)
        self.assertEqual(self.record(path)["state"], "stopped")


class AttemptCardsAreOurs(unittest.TestCase):
    """stop-wins.md 2-5: a card someone else made with the attempt key is never adopted, a deleted attempt is one
    failed attempt, a money limit with no recorded cost starts nothing, and a clock step never bills past the run."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record

    def test_a_card_someone_else_made_with_the_attempt_key_is_not_adopted(self):
        _, path = self.outcome()
        stranger = types.SimpleNamespace(id="t_9", status="done", created_by="mallory", body="anything",
                                         created_at=int(time.time()), idempotency_key=None)
        with _kanban_host():
            with mock.patch.object(sys.modules["hermes_cli"].kanban_db, "create_task", return_value="t_9"), \
                    mock.patch.object(sys.modules["hermes_cli"].kanban_db, "get_task", return_value=stranger):
                out = po.cron_tick(str(path))
        record = self.record(path)
        self.assertEqual((record["state"], record["attempts"], "card" in record), ("paused", 0, False))
        self.assertEqual(record["paused_kind"], "key_taken")
        self.assertTrue(out["wakeAgent"])
        self.assertIn("t_9", out["message"])

    def test_the_attempt_key_is_not_guessable_from_the_card_id(self):
        _, path = self.outcome()
        created = {}
        with _kanban_host(created):
            po.cron_tick(str(path))
        record = self.record(path)
        self.assertNotEqual(created["idempotency_key"], f"omh-outcome-{record['id']}-1")
        self.assertTrue(created["idempotency_key"].startswith(f"omh-outcome-{record['id']}-1-"))
        self.assertEqual(created["created_by"], "omh-outcome")

    def test_a_deleted_attempt_card_counts_as_one_failed_attempt_after_one_check(self):
        _, path = self.outcome()
        with _kanban_host():
            po.cron_tick(str(path))
        with _kanban_host():
            with mock.patch.object(sys.modules["hermes_cli"].kanban_db, "get_task", return_value=None):
                out = po.cron_tick(str(path))
        record = self.record(path)
        self.assertEqual((out["settled"], record["attempts"], "card" in record), ("failed", 1, False))
        self.assertEqual(record["settled"][-1]["kind"], "deleted")
        self.assertIn("deleted", record["settled"][-1]["reason"])

    def test_a_money_limit_with_unrecorded_cost_starts_nothing_and_asks_once(self):
        _, path = self.outcome("keep the counter at least 10, spend at most $0.50")
        created = {}
        with _kanban_host(created):
            first = po.cron_tick(str(path))
            second = po.cron_tick(str(path))
        record = self.record(path)
        self.assertEqual((created, record["state"], record["paused_kind"]), ({}, "paused", "money_unrecorded"))
        self.assertTrue(first["wakeAgent"])
        self.assertIn("attempt or time limit", first["message"])
        self.assertNotIn("message", second)

    def test_a_clock_step_never_bills_below_zero_or_past_the_runtime_cap(self):
        for started, ended, billed in ((2000, 1970, 0.0), (2000, 2000 + 10 * 3600, 600.0)):
            with self.subTest(started=started, ended=ended):
                with _kanban_host():
                    host = sys.modules["hermes_cli"].kanban_db
                    task = types.SimpleNamespace(status="done", started_at=started, completed_at=ended)
                    with mock.patch.object(host, "get_task", return_value=task):
                        self.assertEqual(po._card_state("t_1", 1990.0, 600)[2], billed)

    def test_the_runs_own_duration_wins_over_the_cards_wall_clock(self):
        with _kanban_host():
            host = sys.modules["hermes_cli"].kanban_db
            task = types.SimpleNamespace(status="done", started_at=1000, completed_at=9000)
            run = types.SimpleNamespace(started_at=5000, ended_at=5045, metadata=None)
            with mock.patch.object(host, "get_task", return_value=task), \
                    mock.patch.object(host, "latest_run", return_value=run):
                self.assertEqual(po._card_state("t_1", 900.0, 600)[2], 45.0)


def _quiet(fn, *args):
    """Run fn in a thread body; keep its exception for the test instead of losing it on stderr."""
    box = {}

    def body():
        try:
            box["out"] = fn(*args)
        except BaseException as error:  # handed to the test, which asserts there is none
            box["error"] = error
    return body, box


class StopFixTwo(unittest.TestCase):
    """The independent review of 26e49b0ce (review-kits/outcome-stop-wins.md section 1), one test per finding."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    approved = StopNeverFails.approved

    def stop(self, cid, cron=None, host=None):
        cron = cron or mock.Mock(return_value={"success": True})
        with mock.patch.object(po, "_cron", cron), (host or _kanban_host()):
            return po.stop_outcome(self.home, cid), cron

    def assert_removed(self, cron, cid):
        self.assertIn(mock.call(action="remove", job_id=f"omh-outcome-{cid}"), cron.call_args_list)

    def assert_nothing_starts(self, path):
        self.counter.write_text("4")  # drift: a live check would open an attempt
        created = {}
        with _kanban_host(created):
            out = po.cron_tick(str(path))
        self.assertEqual((created, out.get("wakeAgent"), "message" in out), ({}, False, False))

    # point 1: the marker and the record cannot be written (full disk); the schedule is still removed
    def test_a_stop_that_can_write_nothing_still_removes_the_schedule_and_says_it_may_start_again(self):
        cid, path = self.approved()
        full = OSError(28, "No space left on device")
        with mock.patch.object(po, "write_text_atomic", side_effect=full):
            reply, cron = self.stop(cid)
        self.assert_removed(cron, cid)
        self.assertIn("may start again", reply)
        self.assertIn(f"/persistent unwatch {cid}", reply)
        self.assertIn("schedule removed", reply)

    # point 1: a read-only outcomes folder, and a directory where the marker goes
    def test_a_read_only_folder_or_a_marker_directory_never_makes_stop_raise(self):
        import stat
        for case in ("read-only folder", "marker is a directory"):
            with self.subTest(case=case):
                self.setUp()
                cid, path = self.approved()
                if case == "read-only folder":
                    path.parent.chmod(stat.S_IRUSR | stat.S_IXUSR)
                    self.addCleanup(path.parent.chmod, stat.S_IRWXU)
                else:
                    po._marker(path).mkdir()
                reply, cron = self.stop(cid)
                self.assert_removed(cron, cid)
                self.assertIn(f"Outcome {cid}", reply)
                path.parent.chmod(stat.S_IRWXU)
                if case == "marker is a directory":
                    self.assert_nothing_starts(path)

    # point 2: the review's two records that keep id and state but lost or garbled other fields
    def test_a_record_that_keeps_id_and_state_but_lost_other_fields_still_stops(self):
        for damage in ({"card": {"task": "t_1"}, "drop": "attempts"}, {"card": "corrupt"}):
            with self.subTest(damage=damage):
                self.setUp()
                cid, path = self.approved()
                record = self.record(path)
                record.pop(damage.pop("drop", "nothing"), None)
                record.update(damage)
                path.write_text(json.dumps(record))
                reply, cron = self.stop(cid)
                self.assertEqual(self.record(path)["state"], "stopped")
                self.assert_removed(cron, cid)
                self.assertIn(f"Outcome {cid} stopped", reply)

    # point 3: the approved terms or the metric script change while a check measures (same rev)
    def test_terms_or_the_metric_changed_while_measuring_are_caught_under_the_lock(self):
        for change in ("terms", "metric"):
            with self.subTest(change=change):
                self.setUp()
                card, path = self.outcome()

                def measure(script, timeout=60, change=change, path=path, metric=Path(card["metric"])):
                    if change == "terms":
                        record = json.loads(path.read_text())
                        record.update(target=100, max_attempts=99, work=["/etc/passwd"])
                        path.write_text(json.dumps(record))
                    else:
                        metric.write_text("echo 99\n")
                    return 4.0
                created = {}
                with mock.patch.object(po, "measure", measure), _kanban_host(created):
                    po.cron_tick(str(path))
                self.assertEqual((created, self.record(path)["state"]), ({}, "paused"))

    def test_terms_changed_while_settling_are_caught_under_the_lock(self):
        _, path = self.outcome()
        with _kanban_host():
            po.cron_tick(str(path))  # attempt 1 opens

        def measure(script, timeout=60):
            record = json.loads(path.read_text())
            record["target"] = 5.0
            path.write_text(json.dumps(record))
            return 6.0
        with mock.patch.object(po, "measure", measure), _kanban_host(changed=[str(self.counter)]):
            po.cron_tick(str(path))
        record = self.record(path)
        self.assertEqual((record["state"], record["paused_kind"]), ("paused", "tampered"))

    # point 4: a reserved attempt whose key a stranger's card holds
    def test_stop_never_archives_a_card_that_is_not_ours(self):
        cid, path = self.approved()
        record = self.record(path)
        record["card"] = {"n": 1, "nonce": "0123456789abcdef", "before": 4.0, "opened": time.time(), "task": None}
        path.write_text(json.dumps(record))
        stranger = types.SimpleNamespace(id="t_9", status="running", created_by="mallory", body="x",
                                         created_at=int(time.time()), idempotency_key=po._attempt_key(record, record["card"]))
        host = _kanban_host()
        with host:
            board = sys.modules["hermes_cli"].kanban_db
            with mock.patch.object(board, "list_tasks", return_value=[stranger]), \
                    mock.patch.object(board, "get_task", return_value=stranger), \
                    mock.patch.object(board, "archive_task") as archive, \
                    mock.patch.object(po, "_cron", return_value={"success": True}):
                reply = po.stop_outcome(self.home, cid)
        archive.assert_not_called()
        self.assertNotIn("t_9", reply)

    # point 5: the reply says what happened to the attempt and to the schedule
    def open_attempt(self):
        cid, path = self.approved()
        self.counter.write_text("4")
        with _kanban_host():
            self.assertEqual(po.cron_tick(str(path))["card"], "t_1")
        return cid, path

    def test_the_stop_reply_says_an_attempt_had_already_finished(self):
        cid, path = self.open_attempt()
        tasks = StopHasOneBoundaryPerStep.tasks(self, path)
        tasks["t_1"].status = "done"
        reply, _ = self.stop(cid, host=_board(tasks))
        self.assertIn("Attempt 1 (card t_1) had already ended (done)", reply)
        self.assertNotIn("was stopped", reply)

    def test_the_stop_reply_says_someone_else_archived_the_attempt_in_between(self):
        cid, path = self.open_attempt()
        card = StopHasOneBoundaryPerStep.tasks(self, path)["t_1"]
        statuses = iter(["running", "archived"])
        with _kanban_host():
            board = sys.modules["hermes_cli"].kanban_db
            task = lambda conn, task_id: types.SimpleNamespace(**{**vars(card), "status": next(statuses)})  # noqa: E731
            with mock.patch.object(board, "get_task", task), \
                    mock.patch.object(board, "archive_task", return_value=False), \
                    mock.patch.object(po, "_cron", return_value={"success": True}):
                reply = po.stop_outcome(self.home, cid)
        self.assertIn("Attempt 1 (card t_1) had already ended (archived)", reply)
        self.assertNotIn("still running", reply)

    def test_a_stop_during_approval_says_when_the_new_schedule_could_not_be_removed(self):
        card = po.card_for(self.home, "keep the counter at least 10", self.spec)
        path = po._dir(self.home) / (card["id"] + ".json")

        def cron(**kw):
            if kw["action"] == "create":
                po.stop(path)  # the person's stop lands while the job is being registered
                return {"success": True, "job_id": "job1"}
            return {"success": False, "error": "cron store locked"}
        with mock.patch.object(po, "_cron", cron):
            reply = po.decide(self.home, card["id"], "approve", deliver="local")
        self.assertIn("could not remove its schedule (the scheduler refused)", reply)
        self.assertNotIn("was removed", reply)

    # point 6: Windows denies os.replace while a reader has the file open; the bundle's retry helper handles it
    def test_the_record_replace_goes_through_the_windows_retry_and_writes_bytes(self):
        from src.plugin_bundle.omh import memory_state_files as msf
        calls, made = [], []
        real_mkstemp = msf.tempfile.mkstemp

        def mkstemp(*args, **kw):
            made.append(kw.get("text", False))
            return real_mkstemp(*args, **kw)
        with mock.patch.object(msf, "_with_windows_retry", side_effect=lambda op: (calls.append(op), op())), \
                mock.patch.object(msf.tempfile, "mkstemp", mkstemp):
            msf.write_text_atomic(self.home / "r.json", "a\nb")
        self.assertEqual((len(calls), made), (1, [False]))
        self.assertEqual((self.home / "r.json").read_bytes(), b"a\nb")

    # point 7: the lock. The interleaving scheduler runs a locked section as one step, so it cannot see a missing
    # lock; here a real second thread (its own lock file handle, as a second process has) reads and writes while the
    # first check is held between its read and its write. Two checks settle one worse attempt: one count, one message.
    def test_the_record_lock_lets_only_one_of_two_checks_settle_an_attempt(self):
        import threading
        _, path = self.outcome()
        with _kanban_host():
            self.assertEqual(po.cron_tick(str(path))["card"], "t_1")
        self.counter.write_text("2")  # worse
        held, go, real = threading.Event(), threading.Event(), po.write_text_atomic

        def hold_first_write(target, text):
            if threading.current_thread().name == "a" and not held.is_set():
                held.set()
                go.wait(5)
            return real(target, text)
        with mock.patch.object(po, "write_text_atomic", hold_first_write), _kanban_host(changed=[str(self.counter)]):
            body_a, box_a = _quiet(po.cron_tick, str(path))
            body_b, box_b = _quiet(po.cron_tick, str(path))
            a = threading.Thread(target=body_a, name="a")
            a.start()
            self.assertTrue(held.wait(5))
            b = threading.Thread(target=body_b, name="b")
            b.start()
            b.join(0.5)  # with the lock, b waits here for a's write
            go.set()
            a.join(5)
            b.join(5)
        self.assertEqual(("error" in box_a, "error" in box_b), (False, False), (box_a, box_b))
        messages = [box["out"].get("message") for box in (box_a, box_b) if box["out"].get("message")]
        record = self.record(path)
        self.assertEqual((len(messages), record["attempts"], len(record["settled"])), (1, 1, 1))

    # point 7: the rev. A check measured before another check wrote; its old value must not open an attempt
    def test_a_measurement_older_than_the_last_write_is_dropped(self):
        _, path = self.outcome()  # counter 4: drift
        calls = []

        def measure(script, timeout=60):
            calls.append(script)
            if len(calls) == 1:
                self.counter.write_text("12")
                self.assertTrue(po.tick(path)["in_band"])  # the other check, start to end
                return 4.0  # this check's value, taken before that write
            return float(self.counter.read_text())
        created = {}
        with mock.patch.object(po, "measure", measure), _kanban_host(created):
            po.cron_tick(str(path))
        self.assertEqual((created, "card" in self.record(path)), ({}, False))

    # point 8: an attempt card a person archived is not "metric got worse"; a metric timeout is a quiet result
    def test_an_attempt_archived_by_a_person_is_one_failed_attempt_not_worse(self):
        _, path = self.outcome()
        with _kanban_host():
            po.cron_tick(str(path))
        with _kanban_host(status="archived"):
            out = po.cron_tick(str(path))
        record = self.record(path)
        self.assertEqual((out["settled"], record["state"], record["attempts"]), ("failed", "active", 1))
        self.assertEqual(record["settled"][-1]["kind"], "archived")
        self.assertNotIn("message", out)

    def test_a_metric_timeout_is_a_quiet_result_not_a_traceback(self):
        _, path = self.outcome()
        with mock.patch.object(po, "measure", side_effect=ValueError("sh did not exit 0: timed_out")), _kanban_host():
            out = po.cron_tick(str(path))
        self.assertEqual((out["wakeAgent"], "message" in out), (False, False))
        self.assertIn("ValueError", out["error"])


class EachSafetyPartIsNeeded(unittest.TestCase):
    """Point 7 of stop-fix-2.md: a real order of events for each safety part that the mutants in
    evidence/F1-stop-race/mutants.py showed no other test needed."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record

    def board(self, created, status="done"):
        """The stub host, counting every create_task and archive_task call."""
        host = _kanban_host(status=status)
        host.__enter__()
        self.addCleanup(host.__exit__, None, None, None)
        board = sys.modules["hermes_cli"].kanban_db
        real_create = board.create_task

        def create(conn, **kw):
            created.append(kw["idempotency_key"])
            return real_create(conn, **kw)
        archived = mock.Mock(return_value=True)
        self.enterContext(mock.patch.object(board, "create_task", create))
        self.enterContext(mock.patch.object(board, "archive_task", archived))
        return archived

    # re-check before reserving: check A measured drift and saved; check B then ticked, reserved and opened attempt 1;
    # A must not reserve again (it would overwrite B's reservation and leave B's card running, unrecorded)
    def test_a_check_that_drifted_before_another_reserved_does_not_reserve_again(self):
        _, path = self.outcome()
        created = []
        self.board(created)
        drift = po.tick(path)  # check A, up to its drift result
        self.assertTrue(drift["drift"])
        self.assertEqual(po.cron_tick(str(path))["card"], "t_1")  # check B, start to end
        nonce = self.record(path)["card"]["nonce"]
        po._start_attempt(path, drift)  # check A goes on
        record = self.record(path)
        self.assertEqual((len(created), record["card"]["nonce"], record["card"]["task"]), (1, nonce, "t_1"))

    # marker check when storing the card: the person's stop wrote its marker but could not write the record (disk
    # full) while a check was creating attempt 1; the new card must be archived, not stored and left running
    def test_a_card_made_after_a_stop_whose_record_write_failed_is_archived(self):
        cid, path = StopNeverFails.approved(self)
        created = []
        archived = self.board(created, status="running")
        real_open, real_write = po._open_card, po.write_text_atomic

        def open_card(*args):
            made = real_open(*args)

            def write(target, text):
                if Path(target) == path:
                    raise OSError(28, "No space left on device")
                return real_write(target, text)
            with mock.patch.object(po, "write_text_atomic", write), \
                    mock.patch.object(po, "_cron", return_value={"success": True}):
                po.stop_outcome(self.home, cid)  # lands between create and store
            return made
        self.counter.write_text("4")
        with mock.patch.object(po, "_open_card", open_card):
            out = po.cron_tick(str(path))
        self.assertNotIn("card", out)
        archived.assert_called_once()
        self.assertIsNone((self.record(path).get("card") or {}).get("task"))

    # final-state rule in _save (binding design: enforced in the save function, not in each caller). No order of
    # events reaches it today: every writer re-reads under the lock and checks state or rev first. It is the guard
    # for the next writer, so it is pinned directly.
    def test_save_refuses_any_write_that_leaves_a_final_state(self):
        _, path = self.outcome()
        for final in sorted(po.TERMINAL):
            with self.subTest(state=final):
                record = self.record(path)
                record["state"] = final
                path.write_text(json.dumps(record))
                with po._locked(path), self.assertRaises(po.StaleRecord):
                    po._save(path, dict(record, state="active"))
                self.assertEqual(self.record(path)["state"], final)


def _board(tasks, fail=None):
    """A stub Hermes board holding `tasks` (id -> namespace); `fail` makes every connection raise it."""
    import contextlib
    from _module_patch import patch_module_stubs

    def connect():
        if fail is not None:
            raise fail
        return contextlib.nullcontext(None)

    def archive(conn, task_id, **kw):
        task = tasks.get(task_id)
        if task is None or task.status in po._ENDED:
            return False
        task.status = "archived"
        return True
    kanban_db = types.SimpleNamespace(get_task=lambda conn, task_id: tasks.get(task_id), archive_task=archive,
                                      list_tasks=lambda conn, **kw: list(tasks.values()))
    connect_module = types.SimpleNamespace(connect_closing=connect)
    host = types.ModuleType("hermes_cli")
    host.kanban_db, host.kanban_db_connect = kanban_db, connect_module
    return patch_module_stubs({"hermes_cli": host, "hermes_cli.kanban_db": kanban_db,
                               "hermes_cli.kanban_db_connect": connect_module})


_MISSING = object()


class StopHasOneBoundaryPerStep(unittest.TestCase):
    """Second review of 39b407667: stop never raises and never claims a step that failed, whatever is wrong with the
    record, the board or the scheduler. Each step (marker, record, schedule, attempt) has one boundary."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record
    board = EachSafetyPartIsNeeded.board

    def running(self, text="keep the counter at least 10"):
        """An approved outcome whose attempt 1 (card t_1) is running; returns the id, the path and the board."""
        cid, path = StopNeverFails.approved(self, text)
        self.counter.write_text("4")
        with _kanban_host():
            self.assertEqual(po.cron_tick(str(path))["card"], "t_1")
        return cid, path, self.tasks(path)

    def tasks(self, path):
        record = self.record(path)
        card = record["card"]
        return {"t_1": types.SimpleNamespace(
            id="t_1", status="running", created_by="omh-outcome", body=f"x (OMH outcome attempt {card['nonce']})",
            created_at=int(time.time()), idempotency_key=po._attempt_key(record, card))}

    def stop(self, cid, tasks, cron=None, fail=None, unwritable=()):
        cron = cron or mock.Mock(return_value={"success": True})
        real = po.write_text_atomic

        def write(target, text):
            if Path(target) in unwritable:
                raise OSError(28, "No space left on device")
            return real(target, text)
        with mock.patch.object(po, "_cron", cron), mock.patch.object(po, "write_text_atomic", write), \
                _board(tasks, fail):
            return po.stop_outcome(self.home, cid)

    # review 1: Infinity or NaN where the reservation's time goes, with a matching card on the board
    def test_infinity_or_nan_in_the_reservation_time_never_makes_stop_raise(self):
        for opened in (float("inf"), float("nan")):
            with self.subTest(opened=opened):
                self.setUp()
                cid, path, tasks = self.running()
                record = self.record(path)
                record["card"].update(task=None, opened=opened)
                path.write_text(json.dumps(record))
                reply = self.stop(cid, tasks)
                self.assertIn(f"Outcome {cid} stopped", reply)
                self.assertNotIn("had not started", reply)
                self.assertIn("unknown", reply)

    # review 2: the cron tool raises a sqlite error or returns something that is not a dict
    def test_a_cron_tool_that_raises_or_returns_a_non_dict_never_breaks_stop_or_approval(self):
        import sqlite3
        for bad in (sqlite3.OperationalError("cron db locked"), [], None):
            with self.subTest(bad=repr(bad)):
                self.setUp()
                cid, path, tasks = self.running()
                cron = mock.Mock(side_effect=bad) if isinstance(bad, Exception) else mock.Mock(return_value=bad)
                reply = self.stop(cid, tasks, cron)
                self.assertIn("could not remove its schedule", reply)
                self.assertEqual(tasks["t_1"].status, "archived")
                self.assertIn("was stopped", reply)
                card = po.card_for(self.home, "keep the counter at least 10 again", self.spec)

                def during_approval(bad=bad, card=card, **kw):
                    if kw["action"] == "create":
                        po.stop(po._dir(self.home) / (card["id"] + ".json"))
                        return {"success": True, "job_id": "job2"}
                    if isinstance(bad, Exception):
                        raise bad
                    return bad
                with mock.patch.object(po, "_cron", during_approval):
                    reply = po.decide(self.home, card["id"], "approve", deliver="local")
                self.assertIn("could not remove its schedule", reply)

    # review 3: the record is damaged and the stop lands while a check creates attempt 1
    def test_a_card_created_just_before_a_stop_is_archived_even_when_the_record_is_damaged(self):
        for damaged in ('{"id": "trunc', "[1, 2]"):
            with self.subTest(damaged=damaged):
                self.setUp()
                cid, path = StopNeverFails.approved(self)
                archived = self.board([], status="running")
                real_open = po._open_card

                def open_card(*args, path=path, damaged=damaged):
                    made = real_open(*args)
                    path.write_text(damaged)
                    po._marker(path).write_text("stopped\n")
                    return made
                self.counter.write_text("4")
                with mock.patch.object(po, "_open_card", open_card):
                    out = po.cron_tick(str(path))
                archived.assert_called_once()
                self.assertNotIn("card", out)

    # review 5a: a damaged nonce or card while t_1 runs is unknown, never "had not started"
    def test_a_damaged_card_in_the_record_is_said_as_unknown(self):
        for card in ({"task": None, "n": 1, "nonce": 12345}, "broken"):
            with self.subTest(card=card):
                self.setUp()
                cid, path, tasks = self.running()
                record = self.record(path)
                record["card"] = card
                path.write_text(json.dumps(record))
                reply = self.stop(cid, tasks)
                self.assertNotIn("had not started", reply)
                self.assertIn("unknown", reply)

    # review 5b: neither file can be written and the cron tool refuses: no claim that the stop holds
    def test_nothing_written_and_the_schedule_refused_never_says_the_stop_holds(self):
        cid, path, tasks = self.running()
        refused = mock.Mock(return_value={"success": False, "error": "busy"})
        reply = self.stop(cid, tasks, refused, unwritable=(path, po._marker(path)))
        self.assertIn("may start again", reply)
        self.assertIn("could not remove its schedule (the scheduler refused)", reply)
        self.assertNotIn("while the stop holds", reply)

    # stop-fix-3 point 1: the record can be read but not written; the running attempt still ends
    def test_a_record_that_can_be_read_but_not_written_still_ends_the_attempt(self):
        cid, path, tasks = self.running()
        reply = self.stop(cid, tasks, unwritable=(path,))
        self.assertEqual(tasks["t_1"].status, "archived")
        self.assertIn("Attempt 1 (card t_1) was stopped.", reply)
        self.assertIn("Its record could not be saved (the disk is full); the stop file holds the stop.", reply)
        self.assertNotIn("could not be read", reply)
        self.assertTrue(po._marker(path).exists())

    # generated: every JSON type, NaN, Infinity, a huge number and a missing value in every field, every step failing
    def test_generated_bad_values_with_each_step_failing_never_raise_or_claim_a_failed_step(self):
        import sqlite3
        cid, path, tasks = self.running()
        good = self.record(path)
        values = {"object": {}, "array": [1], "string": "x", "int": 7, "float": 2.5, "bool": True, "null": None,
                  "nan": float("nan"), "inf": float("inf"), "huge": 1e308, "negative": -1, "missing": _MISSING}
        texts = {"intact": json.dumps(good), "array record": "[1, 2]", "truncated": '{"id": "trunc', "null": "null"}
        for field in ("id", "state", "attempts", "rev", "card", "card.task", "card.n", "card.nonce", "card.opened"):
            for name, value in values.items():
                record = json.loads(json.dumps(good))
                holder, key = (record["card"], field[5:]) if field.startswith("card.") else (record, field)
                holder.pop(key) if value is _MISSING else holder.__setitem__(key, value)
                texts[f"{field}={name}"] = json.dumps(record)
        cron_failures = (mock.Mock(side_effect=sqlite3.OperationalError("locked")), mock.Mock(return_value=[]),
                         mock.Mock(return_value={"success": False, "error": "busy"}))
        bad, runs = [], 0
        for case, text in texts.items():
            for failing in (None, "marker", "record", "schedule", "board"):
                runs += 1
                path.write_text(text)
                po._marker(path).unlink(missing_ok=True)
                tasks = self.tasks_from(good)
                cron = cron_failures[runs % 3] if failing == "schedule" else None
                unwritable = {"marker": (po._marker(path),), "record": (path,)}.get(failing, ())
                fail = sqlite3.OperationalError("board locked") if failing == "board" else None
                try:
                    reply = self.stop(cid, tasks, cron, fail, unwritable)
                except Exception as error:  # the property under test: collected, then asserted empty
                    bad.append((case, failing, f"raised {type(error).__name__}: {error}"))
                    continue
                said = lambda phrase: phrase in reply  # noqa: E731
                ended = tasks["t_1"].status == "archived"
                checks = {
                    "names the outcome": reply.startswith(f"Outcome {cid}"),
                    "schedule claim matches": said("schedule removed") == (failing != "schedule"),
                    "attempt claim matches": said("was stopped.") == ended,
                    "never guesses not started": not said("had not started"),
                    "a running attempt is not left unsaid": ended or not ('"card": {' in text or '"card": "' in text
                                                                          or '"card": [' in text)
                    or any(map(said, ("unknown", "still running", "may be running", "no longer on the board"))),
                    "a failed marker is said": failing != "marker" or said("stop file"),
                    "a failed record write is said": failing != "record" or said("record could not be"),
                    "no exception names": not re.search(r"[A-Z][a-z]+(Error|Exception)", reply),
                    "no claim the stop holds when nothing was written":
                        not (failing == "marker" and said("could not be read")) or said("may start again"),
                }
                bad += [(case, failing, check, reply) for check, ok in checks.items() if not ok]
        self.assertEqual(runs, len(texts) * 5)
        self.assertEqual(bad[:5], [], f"{len(bad)} of {runs} runs broke a rule; rules broken: "
                         f"{sorted({(b[2] if len(b) == 4 else b[2][:40]) for b in bad})}")

    def tasks_from(self, record):
        card = record["card"]
        return {"t_1": types.SimpleNamespace(
            id="t_1", status="running", created_by="omh-outcome", body=f"x (OMH outcome attempt {card['nonce']})",
            created_at=int(time.time()), idempotency_key=po._attempt_key(record, card))}


class ThePersonIsTold(unittest.TestCase):
    """stop-fix-3 points 2 and 3: one plain message for goal met, budget used up, terms or metric changed, and
    settling failed, with the numbers the person needs; one wake slot per pause; silence while in band."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    name = "keep the counter at least 10"

    def test_the_goal_met_by_a_check_is_said_with_the_value_and_what_was_used(self):
        card, path = self.outcome(hold=False)
        self.counter.write_text("12")
        with _kanban_host():
            out = po.cron_tick(str(path))
        self.assertIn(f"Outcome {card['id']} ({self.name}) met its goal: the value is 12 (goal: at least 10) after "
                      "0 of 3 attempts.", out["message"])

    def test_the_goal_met_by_an_attempt_is_said_once(self):
        card, path = self.outcome(hold=False)
        with _kanban_host():
            po.cron_tick(str(path))
        self.counter.write_text("12")
        with _kanban_host(changed=[str(self.counter)]):
            out = po.cron_tick(str(path))
            later = po.cron_tick(str(path))
        self.assertIn(f"Outcome {card['id']} ({self.name}) met its goal: the value is 12 (goal: at least 10) after "
                      "1 of 3 attempts.", out["message"])
        self.assertNotIn("message", later)

    def test_a_budget_used_up_is_said(self):
        card, path = self.outcome(max_attempts=1)
        with _kanban_host():
            po.cron_tick(str(path))
        self.counter.write_text("6")
        with _kanban_host(changed=[str(self.counter)]):
            self.assertEqual(po.cron_tick(str(path))["settled"], "keep")
            out = po.cron_tick(str(path))
        self.assertIn(f"Outcome {card['id']} ({self.name}) did not meet its goal: it used its attempt limit (1 of 1 "
                      "attempts). The value is 6 (goal: at least 10).", out["message"])

    def test_terms_or_metric_changed_from_outside_is_said(self):
        card, path = self.outcome()
        Path(card["metric"]).write_text("echo 99\n")
        with _kanban_host():
            out = po.cron_tick(str(path))
        self.assertIn(f"Outcome {card['id']} ({self.name}) is paused: the measuring script or a file it reads was "
                      "changed after approval.", out["message"])

    def test_a_settlement_that_failed_is_said(self):
        card, path = self.outcome()
        with _kanban_host():
            po.cron_tick(str(path))
        with mock.patch.object(po, "measure", side_effect=ValueError("sh did not exit 0")), _kanban_host():
            out = po.cron_tick(str(path))
        self.assertIn(f"Outcome {card['id']} ({self.name}) is paused: the result of attempt 1 could not be "
                      "measured.", out["message"])

    def test_one_pause_takes_one_wake_slot(self):
        _, path = self.outcome()
        with _kanban_host():
            po.cron_tick(str(path))
        record = self.record(path)
        record["discards"] = 1  # one worse attempt already counted
        path.write_text(json.dumps(record))
        self.counter.write_text("2")
        with _kanban_host(changed=[str(self.counter)]):
            out = po.cron_tick(str(path))
        self.assertEqual(len(self.record(path)["wakes"]), 1)
        self.assertIn("attempt 1 made the value worse (4 to ", out["message"])

    def test_in_band_with_nothing_changed_stays_silent(self):
        _, path = self.outcome()
        self.counter.write_text("12")
        with _kanban_host():
            outs = [po.cron_tick(str(path)) for _ in range(3)]
        self.assertEqual([("message" in out, out["wakeAgent"]) for out in outs], [(False, False)] * 3)
        self.assertEqual(self.record(path)["wakes"], [])


class AMessageSurvivesACrash(unittest.TestCase):
    """stop-fix-3 point 4: the sentence stays in the record until the tick that printed it reports it handed over to
    Hermes (printed and flushed); a tick that died before that is followed by a resend, at least once."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record

    def met(self):
        card, path = self.outcome(hold=False)
        self.counter.write_text("12")
        return card, path

    def test_a_tick_that_died_before_printing_is_followed_by_a_resend(self):
        _, path = self.met()
        with _kanban_host():
            first = po.cron_tick(str(path))  # this process dies before it prints
            soon = po.cron_tick(str(path))  # another tick while the first may still be printing: no double
            with mock.patch.object(po.time, "time", return_value=time.time() + po._RECOVER_AFTER + 1):
                later = po.cron_tick(str(path))
        self.assertIn("met its goal", first["message"])
        self.assertNotIn("message", soon)
        self.assertEqual(later.get("message"), first["message"])

    def test_a_message_handed_over_is_not_sent_again(self):
        _, path = self.met()
        with _kanban_host():
            first = po.cron_tick(str(path), hand_back=True)
            po.handed_over(str(path), first["sent"])
            with mock.patch.object(po.time, "time", return_value=time.time() + po._RECOVER_AFTER + 1):
                later = po.cron_tick(str(path), hand_back=True)
        self.assertIn("message", first)
        self.assertNotIn("message", later)
        self.assertNotIn("outbox", self.record(path))

    def test_the_cron_script_prints_the_message_once_and_reports_it_handed_over(self):
        import subprocess
        card = po.card_for(self.home, "keep the counter at least 10", dict(self.spec, hold=False))
        with mock.patch.object(po, "_cron", return_value={"success": True, "job_id": "job1"}):
            po.decide(self.home, card["id"], "approve", deliver="local")
        self.counter.write_text("12")
        script = self.home / "scripts" / f"omh-outcome-{card['id']}.py"
        runs = [subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60)
                for _ in range(2)]
        self.assertEqual([run.returncode for run in runs], [0, 0], [run.stderr for run in runs])
        self.assertIn("met its goal", runs[0].stdout)
        self.assertNotIn("met its goal", runs[1].stdout)
        self.assertNotIn("outbox", self.record(po._dir(self.home) / (card["id"] + ".json")))

    def test_a_stopped_outcome_sends_nothing_afterwards(self):
        cid, path = StopNeverFails.approved(self)
        record = self.record(path)
        record["outbox"] = [{"id": "a" * 16, "text": "the goal was met", "claimed": None, "sends": 0}]
        path.write_text(json.dumps(record))
        with mock.patch.object(po, "_cron", return_value={"success": True}), _kanban_host():
            po.stop_outcome(self.home, cid)
            out = po.cron_tick(str(path))
        self.assertNotIn("message", out)



class OneApprovalPerCard(unittest.TestCase):
    """Final review must-fix 1: a stop is final for its outcome id. Each proposed card draws its own random part, so
    the same goal sent again is a new id, file, schedule and outbox; an id whose record or stop marker exists is
    never approved again, so approval never removes a record or a marker."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record
    goal = "keep the counter at least 10"

    def propose(self):
        card = po.card_for(self.home, self.goal, self.spec)
        return card, (po._dir(self.home) / "pending" / (card["id"] + ".json")).read_text()

    def approve(self, cid, cron=None):
        cron = cron or mock.Mock(return_value={"success": True, "job_id": "job1"})
        with mock.patch.object(po, "_cron", cron):
            return po.decide(self.home, cid, "approve", deliver="local"), cron

    def stop(self, cid):
        with mock.patch.object(po, "_cron", return_value={"success": True}), _kanban_host():
            return po.stop_outcome(self.home, cid)

    def test_the_same_goal_sent_twice_is_two_outcomes(self):
        first, _ = self.propose()
        second, _ = self.propose()
        self.assertNotEqual(first["id"], second["id"])
        self.approve(first["id"])
        self.approve(second["id"])
        self.stop(first["id"])
        states = [self.record(po._dir(self.home) / (c["id"] + ".json"))["state"] for c in (first, second)]
        self.assertEqual(states, ["stopped", "active"])

    def test_an_id_with_a_record_or_a_stop_marker_is_never_approved_again(self):
        for case in ("stopped", "running", "marker only"):
            with self.subTest(case=case):
                self.setUp()
                card, pending = self.propose()
                cid, path = card["id"], po._dir(self.home) / (card["id"] + ".json")
                self.approve(cid)
                if case != "running":
                    self.stop(cid)
                if case == "marker only":
                    path.unlink()
                before = path.read_bytes() if path.exists() else None
                (po._dir(self.home) / "pending" / (cid + ".json")).write_text(pending)
                reply, cron = self.approve(cid)
                self.assertEqual(reply, f"Outcome {cid} was approved before and cannot be approved again. To watch "
                                        "this goal again, send it again for a new card.")
                cron.assert_not_called()
                self.assertEqual(path.read_bytes() if path.exists() else None, before)
                self.assertEqual(po._marker(path).exists(), case != "running")

    # reviewer 3B: the stop has written its marker when a concurrent approval of the same id runs
    def test_an_approval_during_a_stop_never_undoes_it(self):
        card, pending = self.propose()
        cid, path = card["id"], po._dir(self.home) / (card["id"] + ".json")
        self.approve(cid)
        (po._dir(self.home) / "pending" / (cid + ".json")).write_text(pending)
        real, replies = po.write_text_atomic, []

        def write(target, text):
            real(target, text)
            if Path(target) == po._marker(path) and not replies:
                replies.append(self.approve(cid)[0])  # lands right after the marker
        with mock.patch.object(po, "write_text_atomic", write):
            reply = self.stop(cid)
        self.assertIn(f"Outcome {cid} stopped", reply)
        self.assertIn("cannot be approved again", replies[0])
        self.assertEqual((self.record(path)["state"], po._marker(path).exists()), ("stopped", True))
        self.counter.write_text("4")
        created = {}
        with _kanban_host(created):
            out = po.cron_tick(str(path))
        self.assertEqual((created, out.get("state")), ({}, "stopped"))

    # reviewer 2a: a late handed_over() from the first watch cannot drop the second watch's message
    def test_a_late_hand_over_touches_only_its_own_outcome(self):
        first, _ = self.propose()
        self.approve(first["id"])
        self.stop(first["id"])
        second, _ = self.propose()
        self.approve(second["id"])
        path2 = po._dir(self.home) / (second["id"] + ".json")
        record = self.record(path2)
        record["outbox"] = [{"id": "a" * 16, "text": "the second watch's message", "claimed": None, "sends": 0}]
        path2.write_text(json.dumps(record))
        po.handed_over(po._dir(self.home) / (first["id"] + ".json"), "a" * 16)
        self.assertEqual(self.record(path2)["outbox"][0]["text"], "the second watch's message")

    def test_the_runbook_says_a_stopped_goal_is_watched_again_through_a_new_card(self):
        runbook = (Path(__file__).resolve().parents[1] / "docs" / "HERMES_AGENT_INTEGRATION_RUNBOOK.md").read_text(encoding="utf-8")
        self.assertIn("cannot be approved again", runbook)
        self.assertIn("send the goal again", runbook)
        self.assertNotIn("Approving the same\n  terms again", runbook)



class AStopThatDidNotHoldPromisesNothing(unittest.TestCase):
    """Final review must-fix 2: when neither the stop marker nor the record could be written, the outcome may go on,
    so the reply never says an attempt's result will be ignored or that it will not start."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record
    running = StopHasOneBoundaryPerStep.running
    tasks = StopHasOneBoundaryPerStep.tasks
    stop = StopHasOneBoundaryPerStep.stop

    def test_nothing_written_never_promises_the_attempt_is_ignored_or_will_not_start(self):
        import sqlite3
        refused = mock.Mock(return_value={"success": False, "error": "busy"})
        for case in ("board down", "not started", "record unreadable"):
            with self.subTest(case=case):
                self.setUp()
                cid, path, tasks = self.running()
                record = self.record(path)
                if case == "not started":
                    record["card"]["task"] = None
                    tasks.clear()
                path.write_text("{not json" if case == "record unreadable" else json.dumps(record))
                fail = sqlite3.OperationalError("board locked") if case == "board down" else None
                reply = self.stop(cid, tasks, refused, fail, unwritable=(path, po._marker(path)))
                self.assertIn("may start again", reply)
                self.assertNotIn("will be ignored", reply)
                self.assertNotIn("will not start", reply)



_EXCEPTION_NAME = re.compile(r"\b[A-Z][A-Za-z]*(Error|Exception|Interrupt)\b")
_RAW_TOKENS = ("budget_out", "at_least", "at_most", "settle_error", "key_taken", "money_unrecorded", "frozen",
               "Checks have ended", "attempt key", "OMH did not")


class EverySentenceIsTrueAndPlain(unittest.TestCase):
    """Final review must-fix 4: a used-up budget names what ran out with its numbers; no exception names and no
    internal words in any message or reply; an attempt that changed nothing says so; every message carries the
    outcome's id and goal and says how to remove its schedule (Hermes keeps a no_agent job until it is removed)."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record
    goal = "keep the counter at least 10"

    def tail(self, cid):
        return f"No more attempts will start. To remove its schedule, send /persistent unwatch {cid}."

    def paused(self, cid, why, retry="send the goal again", goal=None):
        return (f"Outcome {cid} ({goal or self.goal}) is paused: {why} No more attempts will start. To try again, "
                f"{retry}. To remove its schedule, send /persistent unwatch {cid}.")

    def ended_by(self, **record_changes):
        card, path = self.outcome(**record_changes.pop("spec", {}))
        record = self.record(path)
        record.update(record_changes)
        path.write_text(json.dumps(record))
        with _kanban_host():
            return card["id"], po.cron_tick(str(path)).get("message")

    def test_a_used_up_budget_names_what_ran_out_with_its_numbers(self):
        cases = {
            "attempts": ({"attempts": 3}, "its attempt limit (3 of 3 attempts)"),
            "minutes": ({"spent_seconds": 300.0}, "its time limit (5 of 5 minutes)"),
            "money": ({"spent_usd": 0.5, "spec": {"text": "keep the counter at least 10, spend at most $0.50"}},
                      "its money limit ($0.50 of $0.50)"),
        }
        for name, (changes, ran_out) in cases.items():
            with self.subTest(ran_out=name):
                self.setUp()
                spec = changes.pop("spec", {})
                goal = spec.get("text", self.goal)
                card, path = self.outcome(goal) if spec else self.outcome()
                record = self.record(path)
                record.update(changes)
                path.write_text(json.dumps(record))
                with _kanban_host():
                    message = po.cron_tick(str(path)).get("message")
                self.assertEqual(message, f"Outcome {card['id']} ({goal}) did not meet its goal: it used {ran_out}. "
                                          f"The value is 4 (goal: at least 10). {self.tail(card['id'])}")

    def test_the_goal_met_says_the_value_and_how_to_remove_the_schedule(self):
        card, path = self.outcome(hold=False)
        self.counter.write_text("12")
        with _kanban_host():
            message = po.cron_tick(str(path))["message"]
        self.assertEqual(message, f"Outcome {card['id']} ({self.goal}) met its goal: the value is 12 (goal: at least "
                                  f"10) after 0 of 3 attempts. {self.tail(card['id'])}")

    def settle_to(self, after, commit=None):
        card, path = self.outcome()
        with _kanban_host():
            po.cron_tick(str(path))
        self.counter.write_text(after)
        with _kanban_host(changed=[str(self.counter)], commit=commit):
            return card["id"], po.cron_tick(str(path))["message"]

    def test_an_attempt_that_changed_nothing_says_did_not_change(self):
        cid, message = self.settle_to("4")
        self.assertEqual(message, self.paused(cid, f"attempt 1 did not change the value (still 4). Changed files: "
                                                   f"{self.counter}."))

    def test_a_worse_attempt_names_the_outcome_and_how_to_undo_it(self):
        sha = "a" * 40
        cid, message = self.settle_to("2", commit=sha)
        self.assertEqual(message, self.paused(cid, f"attempt 1 made the value worse (4 to 2). Changed files: "
                                                   f"{self.counter}. To undo that change: git revert {sha}."))

    def test_a_result_that_could_not_be_measured_is_said_in_plain_words(self):
        card, path = self.outcome()
        with _kanban_host():
            po.cron_tick(str(path))
        with mock.patch.object(po, "measure", side_effect=ValueError("sh did not exit 0: timed_out")), _kanban_host():
            message = po.cron_tick(str(path))["message"]
        self.assertEqual(message, self.paused(card["id"], "the result of attempt 1 could not be measured."))

    def test_changed_terms_or_measuring_files_are_said_in_plain_words(self):
        for change, why in (("metric", "the measuring script or a file it reads was changed after approval."),
                            ("terms", "the approved terms were changed after approval.")):
            with self.subTest(change=change):
                self.setUp()
                card, path = self.outcome()
                if change == "metric":
                    Path(card["metric"]).write_text("echo 99\n")
                else:
                    record = self.record(path)
                    record["target"] = 5.0
                    path.write_text(json.dumps(record))
                with _kanban_host():
                    message = po.cron_tick(str(path))["message"]
                self.assertEqual(message, self.paused(card["id"], why))

    def test_every_message_and_reply_is_free_of_exception_names_and_internal_words(self):
        import sqlite3
        said = []
        # messages from the cases above
        said += [self.settle_to("2")[1]]
        self.setUp()
        _, money = self.ended_by(spec={"text": "keep the counter at least 10, spend at most $0.50"})
        said.append(money)
        # stop and approval replies under each fault
        for fault in (None, sqlite3.OperationalError("locked"), [], {"success": False, "error": "Job 'x' not found."}):
            self.setUp()
            cid, path = StopNeverFails.approved(self)
            cron = mock.Mock(side_effect=fault) if isinstance(fault, Exception) else mock.Mock(
                return_value={"success": True} if fault is None else fault)
            with mock.patch.object(po, "_cron", cron), _kanban_host():
                said.append(po.stop_outcome(self.home, cid))
            path.write_text("{not json")
            with mock.patch.object(po, "_cron", cron), _kanban_host():
                said.append(po.stop_outcome(self.home, cid))
            card = po.card_for(self.home, self.goal, self.spec)
            with mock.patch.object(po, "_cron", cron):
                said.append(po.decide(self.home, card["id"], "approve", deliver="local"))
        for sentence in said:
            with self.subTest(sentence=sentence):
                self.assertIsNone(_EXCEPTION_NAME.search(sentence))
                self.assertEqual([token for token in _RAW_TOKENS if token in sentence], [])



class NothingIsLeftUnsaid(unittest.TestCase):
    """Final review notes: a card made just before a stop whose archive fails is tried again by a later tick, and
    a damaged reservation is unknown even when the attempt already finished."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record
    running = StopHasOneBoundaryPerStep.running
    tasks = StopHasOneBoundaryPerStep.tasks
    stop = StopHasOneBoundaryPerStep.stop

    def test_a_damaged_reservation_of_a_finished_attempt_is_unknown(self):
        for card in ({"task": None, "n": 1, "nonce": 12345}, "broken"):
            with self.subTest(card=card):
                self.setUp()
                cid, path, tasks = self.running()
                tasks["t_1"].status = "done"
                record = self.record(path)
                record["card"] = card
                path.write_text(json.dumps(record))
                reply = self.stop(cid, tasks)
                self.assertNotIn("had not started", reply)
                self.assertIn("unknown", reply)



class ACardLeftRunningIsFoundByItsOwnLookup(unittest.TestCase):
    """Short review of 505bdb151: no second list of cards. A card made just before a stop whose archive failed is
    ended by the lookup stop already uses (key prefix and ownership): when stop is sent again, or by a later tick.
    A card this outcome did not make is never touched, and nothing new is written beside the record."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record

    def leave_a_card_running(self):
        import sqlite3
        cid, path = StopNeverFails.approved(self)
        tasks, real_open = {}, po._open_card

        def open_card(*args):
            made = real_open(*args)
            key = po._attempt_key(self.record(path), made)
            tasks["t_1"] = types.SimpleNamespace(id="t_1", status="running", created_by="omh-outcome",
                                                 body=f"x (OMH outcome attempt {made['nonce']})",
                                                 created_at=int(time.time()), idempotency_key=key)
            tasks["t_human"] = types.SimpleNamespace(id="t_human", status="running", created_by="human", body="x",
                                                     created_at=int(time.time()), idempotency_key=key + "-forged")
            po._marker(path).write_text("stopped\n")  # the stop lands between create and store
            return made
        self.counter.write_text("4")
        with mock.patch.object(po, "_open_card", open_card), _kanban_host(status="running"), \
                mock.patch.object(sys.modules["hermes_cli"].kanban_db, "archive_task",
                                  side_effect=sqlite3.OperationalError("locked")):
            po.cron_tick(str(path))
        self.assertEqual(tasks["t_1"].status, "running")
        return cid, path, tasks

    def test_a_later_tick_touches_no_card_and_a_second_stop_ends_it(self):
        cid, path, tasks = self.leave_a_card_running()
        files = sorted(p.name for p in path.parent.iterdir())
        with _board(tasks):
            po.cron_tick(str(path))
        self.assertEqual((tasks["t_1"].status, tasks["t_human"].status), ("running", "running"))
        with _board(tasks), mock.patch.object(po, "_cron", return_value={"success": True}):
            reply = po.stop_outcome(self.home, cid)
        self.assertEqual((tasks["t_1"].status, tasks["t_human"].status), ("archived", "running"))
        self.assertIn("Attempt 1 (card t_1) was stopped.", reply)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), files)
        self.assertNotIn(f".{cid}.left", files)

    # reviewer input 1: a file beside the record that names other cards is never read
    def test_a_file_naming_other_cards_is_never_acted_on(self):
        cid, path = StopNeverFails.approved(self)
        tasks = {name: types.SimpleNamespace(id=name, status="running", created_by="human", body="x",
                                             created_at=int(time.time()), idempotency_key=None)
                 for name in ("t_human", "t_other")}
        path.with_name(f".{cid}.left").write_text("t_human\n!!!corrupt!!! t_other ???\n")
        po._marker(path).write_text("stopped\n")  # a stopped outcome: its ticks only clean up
        with _board(tasks):
            po.cron_tick(str(path))
        self.assertEqual({task.status for task in tasks.values()}, {"running"})

    def test_the_runbook_names_what_stays_uncovered(self):
        runbook = (Path(__file__).resolve().parents[1] / "docs" / "HERMES_AGENT_INTEGRATION_RUNBOOK.md").read_text(encoding="utf-8")
        self.assertIn("send /persistent unwatch <id> again", runbook)
        self.assertIn("until its time limit ends it", runbook)



class TheApprovalSaysWhatReallyHappens(unittest.TestCase):
    """Short review of 505bdb151, must-fix 3 and 4 and the wording notes: the approval reply promises only messages
    the tick really sends, for every kind of goal; a refused scheduler never says 'nothing will run' unless known."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record

    def approve(self, text, cron=None, **spec):
        card = po.card_for(self.home, text, dict(self.spec, **spec))
        cron = cron or mock.Mock(return_value={"success": True, "job_id": "j1"})
        with mock.patch.object(po, "_cron", cron):
            return card, po.decide(self.home, card["id"], "approve", deliver="local")

    def test_each_kind_of_goal_is_promised_only_the_messages_its_ticks_send(self):
        goals = (("keep", "keep the counter at least 10", {"hold": True}),
                 ("reach", "get the counter to at least 10", {"hold": False}),
                 ("reach, money", "get the counter to at least 10, spend at most $0.50", {"hold": False}),
                 ("keep, money", "keep the counter at least 10, spend at most $0.50", {"hold": True}))
        for kind, text, spec in goals:
            with self.subTest(goal=kind):
                self.setUp()
                card, reply = self.approve(text, **spec)
                path = po._dir(self.home) / (card["id"] + ".json")
                self.counter.write_text("12")  # in range: the goal is reached
                with _kanban_host():
                    sent = po.cron_tick(str(path)).get("message")
                said_met = "when the goal is met" in reply
                self.assertEqual(said_met, bool(sent and "met its goal" in sent), (reply, sent))
                if spec["hold"]:
                    self.assertIn("nothing is sent while the value stays in range", reply)

    def test_a_refused_scheduler_says_only_what_is_known(self):
        import sqlite3
        cases = {  # create answer, remove answer -> what the reply must and must not say
            "refused, never made": ({"success": False, "error": "busy"}, None, ["was not started", "Nothing will run"],
                                    ["already removed", "could not remove"]),
            "raised, removed": (sqlite3.OperationalError("x"), {"success": True},
                                ["was not started", "Nothing will run"], ["already removed"]),
            "raised, never made": (sqlite3.OperationalError("x"), {"success": False, "error": "Job 'x' Not Found."},
                                   ["Nothing will run"], ["already removed"]),
            "raised, removal failed": (sqlite3.OperationalError("x"), {"success": False, "error": "busy"},
                                       ["may have been left", "/persistent unwatch", "do nothing"],
                                       ["Nothing will run", "nothing will run"]),
        }
        for name, (create, remove, must, never) in cases.items():
            with self.subTest(case=name):
                self.setUp()
                calls = []

                def cron(create=create, remove=remove, **kw):
                    calls.append(kw["action"])
                    answer = create if kw["action"] == "create" else remove
                    if isinstance(answer, Exception):
                        raise answer
                    return answer
                card, reply = self.approve("keep the counter at least 10", cron)
                for phrase in must:
                    self.assertIn(phrase, reply)
                for phrase in never:
                    self.assertNotIn(phrase, reply)
                if name == "refused, never made":
                    self.assertEqual(calls, ["create"])
                path = po._dir(self.home) / (card["id"] + ".json")
                self.counter.write_text("4")
                created = {}
                with _kanban_host(created):  # a schedule left behind: its checks do nothing
                    out = po.cron_tick(str(path))
                self.assertEqual((created, "message" in out, out.get("state")), ({}, False, "stopped"))

    def test_the_card_shown_explains_itself(self):
        for text, spec in (("keep the counter at least 10, spend at most $0.50", {"hold": True}),
                           ("get the counter to at least 10", {"hold": False})):
            with self.subTest(text=text):
                card = po.card_for(self.home, text, dict(self.spec, **spec))
                shown = po.render(card)
                self.assertNotIn("(hold)", shown)
                self.assertNotIn("Kanban", shown)
                self.assertNotIn("$0.5 ", shown)
                if spec["hold"]:
                    self.assertIn("$0.50", shown)
                    self.assertIn("keeps checking", shown)

    def test_both_reasons_are_said_when_the_stop_file_and_the_record_fail_differently(self):
        cid, path = StopNeverFails.approved(self)
        po._marker(path).mkdir()
        real = po.write_text_atomic

        def write(target, text):
            if Path(target) == path:
                raise OSError(28, "No space left on device")
            return real(target, text)
        with mock.patch.object(po, "write_text_atomic", write), \
                mock.patch.object(po, "_cron", return_value={"success": True}), _kanban_host():
            reply = po.stop_outcome(self.home, cid)
        self.assertIn("the disk is full", reply)
        # The marker is a folder here: Windows answers that with "permission denied", other systems with "is a directory".
        self.assertIn("no permission to write there" if os.name == "nt" else "a file could not be used", reply)



class ABrokenCheckIsSaidOnce(unittest.TestCase):
    """A sibling's proof (broken_check_is_silent.py): silence means 'in range', so a measurement that keeps failing
    is said: once at the third failure in a row, not again while it stays broken, again only after it worked in
    between. A single failure stays quiet, and a stopped outcome says nothing."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record

    def said(self, cid, card):
        return (f"Outcome {cid} (keep the counter at least 10) cannot be measured: its measuring command gave no "
                f"number in the last 3 checks. Until it gives one, nothing is judged and no attempt starts. To stop "
                f"watching it, send /persistent unwatch {cid}.")

    def checks(self, path, n):
        sent = []
        for _ in range(n):
            with _kanban_host():
                out = po.cron_tick(str(path), hand_back=True)
            if out.get("message"):
                po.handed_over(path, out["sent"])
            sent.append(out.get("message"))
        return sent

    def test_the_third_failure_in_a_row_is_said_once_and_again_only_after_it_worked(self):
        card, path = self.outcome()
        self.counter.write_text("12")
        self.assertEqual(self.checks(path, 1), [None])
        self.counter.write_text("not a number")
        sent = self.checks(path, 20)
        self.assertEqual(sent[:2], [None, None])  # one or two failures stay quiet
        self.assertEqual(sent[2], self.said(card["id"], card))
        self.assertEqual(sent[3:], [None] * 17)  # no repeat while it stays broken
        record = self.record(path)
        self.assertEqual((record["state"], record["last"], record.get("card")), ("active", 12.0, None))
        self.counter.write_text("12")
        self.assertEqual(self.checks(path, 1), [None])  # it worked: the count starts again
        self.counter.write_text("not a number")
        self.assertEqual(self.checks(path, 3), [None, None, self.said(card["id"], card)])

    def test_failures_with_a_value_between_them_are_not_in_a_row(self):
        card, path = self.outcome()
        for _ in range(4):
            self.counter.write_text("not a number")
            self.assertEqual(self.checks(path, 2), [None, None])
            self.counter.write_text("12")
            self.assertEqual(self.checks(path, 1), [None])

    def test_a_stopped_outcome_whose_check_is_broken_says_nothing(self):
        card, path = self.outcome()
        self.counter.write_text("not a number")
        self.checks(path, 2)
        with mock.patch.object(po, "_cron", return_value={"success": True}), _kanban_host():
            po.stop_outcome(self.home, card["id"])
        self.assertEqual(self.checks(path, 5), [None] * 5)
        self.assertEqual(self.record(path)["state"], "stopped")

    def test_an_unsent_broken_check_message_is_not_replaced_by_a_later_one(self):
        card, path = self.outcome("get the counter to at least 10", hold=False)
        self.counter.write_text("not a number")
        self.checks(path, 2)
        with mock.patch.object(po, "_send", lambda path, out, *rest: out), _kanban_host():
            po.cron_tick(str(path))  # the third failure: its tick died before printing
        self.counter.write_text("12")  # then the goal is met
        sent = []
        with _kanban_host():
            for _ in range(2):
                out = po.cron_tick(str(path), hand_back=True)
                sent.append(out["message"])
                po.handed_over(path, out["sent"])
        self.assertIn("its measuring command gave no number", sent[0])
        self.assertIn("met its goal", sent[1])

    def test_the_broken_check_message_is_plain(self):
        card, path = self.outcome()
        self.counter.write_text("not a number")
        message = self.checks(path, 3)[2]
        self.assertNotRegex(message, _EXCEPTION_NAME)
        for token in _RAW_TOKENS:
            self.assertNotIn(token, message)



class AQueuedSentenceIsSentOnce(unittest.TestCase):
    """A sentence queued while an earlier one is being printed is sent after it, and the earlier one only once."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome

    def test_a_sentence_queued_during_a_print_follows_it_once(self):
        card, path = self.outcome()
        with po._locked(path):
            record = po._load(path)
            po._tell(record, "first")
            po._save(path, record)
        printed = po._send(path, {"wakeAgent": False}, True)  # claimed and printing
        with po._locked(path):
            record = po._load(path)
            po._tell(record, "second")  # queued while the first is printing
            po._save(path, record)
        self.assertNotIn("message", po._send(path, {"wakeAgent": False}, True))  # the claim holds: no second print
        po.handed_over(path, printed["sent"])
        self.assertEqual((printed["message"], po._send(path, {"wakeAgent": False}, True)["message"]),
                         ("first", "second"))



class OnlyCardsItCanProveAreEnded(unittest.TestCase):
    """Last short review of 18a576147, must-fix 3: a stored card id is proved with the same `_ours` rule as the
    lookup by key, and a reader that ends a card checks the record is this outcome's. A reused id, a damaged record,
    another outcome's or another profile's card is never touched; the reply says unknown, not stopped."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record
    running = StopHasOneBoundaryPerStep.running
    tasks = StopHasOneBoundaryPerStep.tasks
    stop = StopHasOneBoundaryPerStep.stop

    def stranger(self, owner):
        if owner == "human":
            return types.SimpleNamespace(id="t_1", status="running", created_by="human", body="x",
                                         created_at=int(time.time()), idempotency_key=None)
        return types.SimpleNamespace(id="t_1", status="running", created_by="omh-outcome",
                                     body="x (OMH outcome attempt 0123456789abcdef)", created_at=int(time.time()),
                                     idempotency_key="omh-outcome-ffffffffffffffff-1-0123456789abcdef")

    # (a) stop once, then t_1 on the board is a different card (reused id); a second stop or a tick
    def test_a_stored_id_that_now_names_another_card_is_never_ended(self):
        for owner in ("human", "another profile"):
            with self.subTest(owner=owner):
                self.setUp()
                cid, path, tasks = self.running()
                self.assertIn("(card t_1) was stopped.", self.stop(cid, tasks))
                tasks["t_1"] = self.stranger(owner)
                reply = self.stop(cid, tasks)
                with _board(tasks):
                    po.cron_tick(str(path))
                self.assertEqual(tasks["t_1"].status, "running")
                self.assertNotIn("was stopped.", reply)
                self.assertIn("unknown", reply)

    # (a) a damaged record whose card id points at a card this outcome did not make
    def test_a_damaged_card_id_pointing_at_another_card_is_never_ended(self):
        for owner in ("human", "another profile"):
            with self.subTest(owner=owner):
                self.setUp()
                cid, path, tasks = self.running()
                tasks = {"t_1": self.stranger(owner)}
                reply = self.stop(cid, tasks)
                self.assertEqual(tasks["t_1"].status, "running")
                self.assertIn("unknown", reply)

    # (a) main 013008dbb opened attempt cards without a nonce: the outcome did make this card, OMH only cannot prove it
    def test_a_card_from_before_nonces_is_left_alone_and_never_called_somebody_elses(self):
        cid, path, _ = self.running()
        path.write_text(json.dumps(dict(self.record(path), card={"task": "t_1", "before": 4.0, "opened": time.time()})))
        tasks = {"t_1": types.SimpleNamespace(id="t_1", status="running", created_by="user", body="x",
                                              created_at=int(time.time()), idempotency_key=f"omh-outcome-{cid}-1")}
        reply = self.stop(cid, tasks)
        self.assertEqual(tasks["t_1"].status, "running")
        self.assertIn("unknown (OMH cannot prove that this outcome made card t_1 on the task board, "
                      "so it did not touch it)", reply)

    # (b) a stopped record damaged into another outcome's JSON, with that outcome's card running
    def test_a_record_holding_another_outcomes_data_never_ends_that_outcomes_card(self):
        cid, path, _ = self.running()
        self.stop(cid, self.tasks(path))
        other = dict(self.record(path), id="b" * 16, card={"task": None, "n": 1, "nonce": "nonce_b",
                                                           "opened": time.time() - 5})
        path.write_text(json.dumps(other))
        tasks = {"t_b1": types.SimpleNamespace(
            id="t_b1", status="running", created_by="omh-outcome", body="x (OMH outcome attempt nonce_b)",
            created_at=int(time.time()), idempotency_key=po._attempt_key(other, other["card"]))}
        with _board(tasks):
            po.cron_tick(str(path))
        reply = self.stop(cid, tasks)
        self.assertEqual(tasks["t_b1"].status, "running")
        self.assertIn("unknown", reply)


class AMessageLeavesOnlyWhenPrinted(unittest.TestCase):
    """Last short review of 18a576147, must-fix 1 and 2: each waiting message is its own entry with its own id; the
    script hands back the id it printed and only that entry goes. A late or repeated hand-over changes nothing else;
    a script from before this change (no id) may send a message twice, never loses one and never sends endlessly."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    outcome = AstraReviewProbes.outcome
    record = AstraReviewProbes.record

    def queue(self, path, *texts):
        with po._locked(path):
            record = po._load(path)
            for text in texts:
                po._tell(record, text)
            po._save(path, record)

    def tick(self, path, later=0, **kw):
        with mock.patch.object(po.time, "time", return_value=time.time() + later), _kanban_host():
            return po.cron_tick(str(path), **kw)

    def quiet(self):
        card, path = self.outcome()
        self.counter.write_text("12")  # in range: every tick is quiet unless a message waits
        return card, path

    # must-fix 1: a slow tick's late hand-over after the message was sent again and a new one queued
    def test_a_late_hand_over_never_drops_or_cuts_a_newer_message(self):
        for first, second in (("M1_broken_check", "M2_goal_met"), ("Part1", "Part1\n\nPart2_important")):
            with self.subTest(second=second):
                self.setUp()
                _, path = self.quiet()
                self.queue(path, first)
                slow = self.tick(path, hand_back=True)  # tick 1 claims it, then stalls
                again = self.tick(path, po._RECOVER_AFTER + 1, hand_back=True)  # tick 2 sends it again
                po.handed_over(path, again["sent"])
                self.queue(path, second)
                po.handed_over(path, slow["sent"])  # tick 1, late
                po.handed_over(path, slow["sent"])  # and repeated
                self.assertEqual((slow["message"], again["message"]), (first, first))
                self.assertEqual(self.tick(path, hand_back=True)["message"], second)

    # must-fix 2: a script from before this change hands back no id (or the text), or nothing at all
    def test_a_script_without_ids_sends_each_message_once_or_twice_in_order_and_then_stops(self):
        for hand_over in ("no id", "the text", "nothing"):
            with self.subTest(hand_over=hand_over):
                self.setUp()
                _, path = self.quiet()
                self.queue(path, "M1")
                printed = []
                for n in range(8):
                    out = self.tick(path, n * (po._RECOVER_AFTER + 1))
                    if n == 0:
                        self.queue(path, "M2")  # arrives while M1 is being printed
                    if out.get("message"):
                        printed.append(out["message"])
                        if hand_over != "nothing":
                            po.handed_over(path, *([] if hand_over == "no id" else [out["message"]]))
                self.assertIn(printed, (["M1", "M2"], ["M1", "M1", "M2"], ["M1", "M2", "M2"],
                                        ["M1", "M1", "M2", "M2"]))
                self.assertNotIn("outbox", self.record(path))

    def test_the_current_script_resends_until_handed_back_in_order(self):
        _, path = self.quiet()
        self.queue(path, "A", "B", "C")
        printed = [self.tick(path, n * (po._RECOVER_AFTER + 1), hand_back=True)["message"] for n in range(3)]
        self.assertEqual(printed, ["A", "A", "A"])  # three ticks died before handing back: A is still not lost
        for _ in range(3):
            out = self.tick(path, 4 * (po._RECOVER_AFTER + 1), hand_back=True)
            printed.append(out["message"])
            po.handed_over(path, out["sent"])
        self.assertEqual(printed[3:], ["A", "B", "C"])
        self.assertNotIn("outbox", self.record(path))

    def test_an_unknown_id_changes_nothing(self):
        _, path = self.quiet()
        self.queue(path, "M1", "M2")
        before = path.read_text()
        po.handed_over(path, "0000000000000000")
        po.handed_over(path, "M1")
        self.assertEqual(path.read_text(), before)


class NoMessageRepeatsTheMeasuringCommand(unittest.TestCase):
    """Last short review of 18a576147, must-fix 4: the measuring command (which may hold a token) is shown on the
    approval card only, never in a message sent later; and the review's note on a job created without an id."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record
    secret = "API_TOKEN=s3cr3t-token"

    def outcome(self, **spec):
        card = po.card_for(self.home, "keep the counter at least 10",
                           dict(self.spec, metric=f"{self.secret} cat {self.counter.as_posix()}", **spec))
        return card, po.approve(card, self.home)

    def test_the_card_shows_the_command_and_no_later_message_does(self):
        said = []
        card, path = self.outcome()
        self.assertIn(self.secret, po.render(card))
        self.counter.write_text("not a number")
        for _ in range(3):
            with _kanban_host():
                said.append(po.cron_tick(str(path)).get("message"))
        self.setUp()
        card, path = self.outcome(hold=False)
        self.counter.write_text("12")
        with _kanban_host():
            said.append(po.cron_tick(str(path)).get("message"))
        self.setUp()
        card, path = self.outcome()
        record = self.record(path)
        record["attempts"] = 3
        path.write_text(json.dumps(record))
        with _kanban_host():
            said.append(po.cron_tick(str(path)).get("message"))
        said = [s for s in said if s]
        self.assertEqual(len(said), 3)
        for sentence in said:
            self.assertNotIn("s3cr3t", sentence)
            self.assertNotIn("cat ", sentence)

    # note: the scheduler answers success but no job id; then the removal by name is refused
    def test_a_success_without_a_job_id_is_not_nothing_will_run(self):
        calls = []

        def cron(**kw):
            calls.append(kw["action"])
            return {"success": True} if kw["action"] == "create" else {"success": False, "error": "busy"}
        card = po.card_for(self.home, "keep the counter at least 10", self.spec)
        with mock.patch.object(po, "_cron", cron):
            reply = po.decide(self.home, card["id"], "approve", deliver="local")
        self.assertEqual(calls, ["create", "remove"])
        self.assertNotIn("Nothing will run", reply)
        self.assertIn("may have been left", reply)



class ARecordThatIsNotThisOutcomesIsNotActedOn(unittest.TestCase):
    """Found by the mutant run of 60b6d4c42 (the record-id check in _cron_tick was killed by no test): an active
    record whose content is another outcome's is never settled, stored or acted on through that outcome's card."""

    setUp = AstraReviewProbes.setUp  # borrowed, not inherited: the parents' tests must not run twice
    record = AstraReviewProbes.record
    running = StopHasOneBoundaryPerStep.running
    tasks = StopHasOneBoundaryPerStep.tasks

    def test_an_active_record_holding_another_outcomes_data_is_left_alone(self):
        cid, path, _ = self.running()
        other = dict(self.record(path), id="b" * 16, card={"task": "t_b1", "n": 1, "nonce": "nonce_b",
                                                           "opened": time.time() - 5, "before": 4.0})
        path.write_text(json.dumps(other))
        before = path.read_text()
        tasks = {"t_b1": types.SimpleNamespace(
            id="t_b1", status="done", created_by="omh-outcome", body="x (OMH outcome attempt nonce_b)",
            created_at=int(time.time()), idempotency_key=po._attempt_key(other, other["card"]))}
        with _board(tasks):
            out = po.cron_tick(str(path))
        self.assertEqual(path.read_text(), before)
        self.assertEqual(tasks["t_b1"].status, "done")
        self.assertNotIn("message", out)


if __name__ == "__main__":
    unittest.main()
