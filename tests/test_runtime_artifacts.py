from __future__ import annotations

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from copy import deepcopy
import errno
import io
import json
import os
import shutil
import stat
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _local_package import load_local_package
from _platform_support import requires_enforced_file_lock, requires_posix_permissions
from test_local_store_locking import disk_fails

load_local_package()
from omh.cli import main
from omh.commands import runtime as runtime_commands
from omh.paths import resolve_paths
from omh.chat_router import route_chat_message, routing_record_payload
from omh.coding_delegation import build_coding_delegation_payload, coding_delegation_record_payload
from omh.coding.executor_local_workflow import build_executor_local_workflow
from omh.executor_progress import build_progress_binding, build_safe_progress_signal, observe_executor_progress, write_progress_binding
from omh.runtime_artifacts import (
    DEFAULT_RUN_HISTORY_LIMIT,
    append_journal_observation,
    create_prepared_coding_delegation_run,
    create_run,
    export_runtime,
    list_runs,
    new_run_id,
    show_run,
    summarize_delegated_coding_status,
    summarize_runtime_observation_status,
    update_state,
    validate_coding_delegation_record,
    validate_ci_record,
    validate_delegation_record,
    validate_merge_record,
    validate_review_record,
    validate_routing_record,
    validate_runtime,
    validate_runtime_observation_record,
    validate_run_record,
    validate_wrapper_record,
    write_ci_record,
    write_coding_delegation,
    write_delegation,
    write_merge_record,
    write_review_record,
    write_routing_decision,
    write_runtime_observation,
    write_wrapper_contract,
)
from omh.plugin_bundle.omh.runtime_reader import read_omh_status
from omh.runtime import artifacts, records as runtime_records
from omh.wrapper import lifecycle
from omh.runtime.records import (
    OPTIONAL_RUNTIME_STORE_VALIDATORS,
    RUNTIME_OBSERVATION_EVENTS,
    build_coding_delegation_record,
    validate_coding_executor_handoff,
    validate_coding_prompt_handoff,
    validate_coding_runtime_handoff,
    validate_executor_prompting_contract,
    validate_isolation_plan,
)


def race(module, writer, held, other):
    """Stop ``held`` just before ``module.writer`` until ``other`` has ended, or for a second when a lock keeps it out.

    Returns what each call returned or raised. The lock is per open file, so two threads exclude each other as two
    processes do.
    """
    real, results = getattr(module, writer), {}
    at_the_write, other_ended = threading.Event(), threading.Event()

    def stop_once(*args, **kwargs):
        if threading.current_thread() is thread:
            at_the_write.set()
            other_ended.wait(1)
        return real(*args, **kwargs)

    def run(name, call, ended):
        try:
            results[name] = call()
        except Exception as exc:
            results[name] = exc
        finally:
            ended.set()

    thread = threading.Thread(target=run, args=("held", held, at_the_write))
    with mock.patch.object(module, writer, stop_once):
        thread.start()
        at_the_write.wait(20)
        run("other", other, other_ended)
        thread.join(20)
    return results["held"], results["other"]


class RunGateTests(unittest.TestCase):
    """A gate is checked and written in one step, and a record keeps what a later call does not mention."""

    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.paths = resolve_paths(self.home / ".omh", self.home / ".hermes")

    def runtime(self, command: str, run_id: str, *args: str) -> int:
        return main(["--omh-home", str(self.paths.omh_home), "--hermes-home", str(self.home / ".hermes"),
                     "runtime", command, "--run", run_id, *args])

    def verified_run(self, *passed: str) -> str:
        run_id = lifecycle.start_codex_delegation_lifecycle(self.paths, "risky refactor")["run"]["run_id"]
        lifecycle.record_codex_dispatch(self.paths, run_id)
        lifecycle.record_codex_result(self.paths, run_id, result="completed", evidence_refs=["log:1"])
        lifecycle.record_codex_verification(self.paths, run_id)
        for gate in passed:
            self.assertEqual(self.gate(gate, run_id, "passed"), 0)
        return run_id

    def contract_run(self) -> str:
        """A run whose handoff declares a contract, verified by the exit status of its one check."""
        contract = {"postconditions": [{"id": "tests", "command": "python -m unittest"}],
                    "output_shape": {"format": "json", "required_fields": ["status"]}}
        run_id = lifecycle.start_codex_delegation_lifecycle(
            self.paths, "Fix the failing parser test in src/parser.py", handoff_contract=contract)["run"]["run_id"]
        lifecycle.record_codex_dispatch(self.paths, run_id)
        lifecycle.record_codex_result(self.paths, run_id, result="completed", evidence_refs=["log:1"])
        lifecycle.record_codex_verification(self.paths, run_id, postcondition_exit_statuses={"tests": 0})
        self.assertNotEqual(self.next_action(run_id), "record_verification_evidence")
        return run_id

    def gate(self, gate: str, run_id: str, status: str) -> int:
        more = ("--check", f"unit:{status}") if gate == "ci" else ("--merge-commit", "abc1234") if status == "merged" else ()
        return self.runtime(gate, run_id, "--status", status, *more)

    def wrapper(self, run_id: str) -> dict:
        return show_run(self.paths, run_id)["wrapper"]

    def next_action(self, run_id: str) -> str:
        return summarize_delegated_coding_status(self.paths, run_id)["next_action"]

    @requires_enforced_file_lock
    def test_a_pass_checked_before_a_failure_is_not_written_over_it(self) -> None:
        cases = (
            ((), "review", "passed", "review", "surface_review_blocker"),
            (("review",), "ci", "passed", "ci", "surface_ci_blocker"),
            (("review", "ci"), "merge", "ready", "ci", "surface_ci_blocker"),
        )
        for before, gate, status, failing, blocker in cases:
            with self.subTest(gate=gate), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                run_id = self.verified_run(*before)

                _, failed = race(
                    runtime_commands,
                    f"write_{gate}_record",
                    lambda: self.gate(gate, run_id, status),
                    lambda: self.gate(failing, run_id, "failed"),
                )

                shown = show_run(self.paths, run_id)
                self.assertEqual(failed, 0)
                self.assertEqual(shown[failing]["status"], "failed")
                self.assertEqual(shown["events"][-1]["message"], f"{failing} failed")
                self.assertEqual(self.next_action(run_id), blocker)

    def verify(self, run_id: str, *args: str) -> int:
        return main(["--omh-home", str(self.paths.omh_home), "--hermes-home", str(self.home / ".hermes"),
                     "coding", "lifecycle", "verify", "--run", run_id, *args])

    def waiting(self) -> list:
        """What is put in runs while the next command waits for the run's lock."""
        real, waiting = artifacts.file_lock, []

        @contextmanager
        def lock(path: Path, **options: object):
            if path.name == "run.json" and waiting:
                waiting.pop()()  # another command had the lock, and now it is free
            with real(path, **options) as held:
                yield held

        self.enterContext(mock.patch.object(artifacts, "file_lock", lock))
        return waiting

    def test_a_check_that_waited_behind_a_newer_word_on_the_same_result_is_refused(self) -> None:
        """Mutations: compare the result alone; refuse a failure too; refuse the same word said twice; let a note raise
        the number of either record."""
        waiting = self.waiting()
        passed, failed = ("--postcondition-exit", "tests=0"), ("--postcondition-exit", "tests=1")
        flag = "--verification-observed", "--completion-status", "completed"

        def gate(name: str, status: str):
            return lambda run_id: self.gate(name, run_id, status)

        def verify(*args: str):
            return lambda run_id: self.verify(run_id, *args)

        def wrapper(*args: str):
            return lambda run_id: self.runtime("wrapper", run_id, *args)

        def contract(run_id: str) -> bool:
            return summarize_delegated_coding_status(self.paths, run_id)["verification"]["observed"]

        def status(name: str):
            return lambda run_id: show_run(self.paths, run_id)[name]["status"]

        def ready() -> str:
            run_id = both()
            self.assertEqual(self.gate("merge", run_id, "ready"), 0)
            return run_id

        def note(command: str, *args: str):
            return lambda run_id: self.runtime(command, run_id, *(args or ("--message", "a note")))

        plain, both = self.verified_run, lambda: self.verified_run("review", "ci")
        reviewed = lambda: self.verified_run("review")  # noqa: E731

        def failing() -> str:  # its check failed before: a pass has something to change
            run_id = self.contract_run()
            self.assertEqual(self.verify(run_id, *failed), 0)
            return run_id

        cases = {  # the run, the check that waits, the word it finds, the exit code, what is stored then
            "exit 0 behind exit 1": (self.contract_run, verify(*passed), verify(*failed), 2, contract, False),
            "exit 0 behind started": (self.contract_run, verify(*passed), wrapper("--completion-status", "started"), 2, contract, False),
            "exit 0 twice": (self.contract_run, verify(*passed), verify(*passed), 0, contract, True),
            "exit 1 behind exit 0": (self.contract_run, verify(*failed), verify(*passed), 0, contract, False),
            "verify behind a gap": (plain, verify(), verify("--gap", "no tests"), 2, contract, False),
            "a gap behind verify": (plain, verify("--gap", "no tests"), verify(), 0, contract, False),
            "wrapper behind a failure": (plain, wrapper(*flag), wrapper("--completion-status", "failed"), 2, contract, False),
            "wrapper twice": (plain, wrapper(*flag), wrapper(*flag), 0, contract, True),
            "review behind failed": (plain, gate("review", "passed"), gate("review", "failed"), 2, status("review"), "failed"),
            "review pending behind failed": (plain, gate("review", "pending"), gate("review", "failed"), 2, status("review"), "failed"),
            "review failed behind passed": (plain, gate("review", "failed"), gate("review", "passed"), 0, status("review"), "failed"),
            "ci pending behind failed": (both, gate("ci", "pending"), gate("ci", "failed"), 2, status("ci"), "failed"),
            "merge ready behind blocked": (both, gate("merge", "ready"), gate("merge", "blocked"), 2, status("merge"), "blocked"),
            "merge ready behind merged": (ready, gate("merge", "ready"), gate("merge", "merged"), 2, status("merge"), "merged"),
            "merge ready twice": (both, gate("merge", "ready"), gate("merge", "ready"), 0, status("merge"), "ready"),
            "exit 1 behind a note": (self.contract_run, verify(*failed), note("delegate"), 0, contract, False),
            "review failed behind a note": (plain, gate("review", "failed"), note("delegate"), 0, status("review"), "failed"),
            "ci failed behind a note": (reviewed, gate("ci", "failed"), note("delegate"), 0, status("ci"), "failed"),
            "merge blocked behind a note": (both, gate("merge", "blocked"), note("delegate"), 0, status("merge"), "blocked"),
            "exit 0 behind a note": (failing, verify(*passed), note("wrapper"), 0, contract, True),
            "exit 0 behind a dispatch": (failing, verify(*passed), note("wrapper", "--prompt-dispatched"), 0, contract, True),
            "ci behind a note": (reviewed, gate("ci", "passed"), note("delegate"), 0, status("ci"), "passed"),
        }
        for name, (run, check, newer, code, read, stands) in cases.items():
            with self.subTest(case=name), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as said:
                run_id = run()
                waiting.append(lambda: self.assertEqual(newer(run_id), 0, said.getvalue()))
                with mock.patch.object(runtime_records, "utc_now", return_value="2099-01-01T00:00:00Z"):  # it waited a while
                    self.assertEqual((check(run_id), read(run_id)), (code, stands), said.getvalue())
                self.assertEqual(waiting, [])

    def test_every_two_writes_of_a_run_in_both_orders(self) -> None:
        """One write waits for the run's lock while another one lands, all in the same second. Mutations: compare what the
        records say; keep the number of a result taken back, of a failed check or of new work; hand one command in
        without `proof`; judge a late result as a failure that is always saved; let a note raise a number; take the flag
        for the check with exit statuses; let a start behind a check say only that work started."""
        waiting, case = self.waiting(), {}

        def runtime(command: str, *args: str):
            return lambda: self.runtime(command, case["run"], *args)

        def coding(step: str, *args: str):
            return lambda: main(["--omh-home", str(self.paths.omh_home), "--hermes-home", str(self.home / ".hermes"),
                                 "coding", "lifecycle", step, "--run", case["run"], *args])

        def steps(*names: str):
            return lambda: max([writes[name][0]() for name in names])

        def says(record: str, **fields: object):
            return lambda: fields.items() <= (show_run(self.paths, case["run"])[record] or {}).items()

        def checked(passed: bool):
            return lambda: summarize_delegated_coding_status(self.paths, case["run"])["verification"]["observed"] is passed

        def gate(name: str, status: str):
            return (lambda: self.gate(name, case["run"], status)), says(name, status=status)

        writes = {  # each command, and whether its word is the one that is stored
            "result": (runtime("delegate", "--observed", "--evidence-ref", "log:1"), says("delegation", result="completed", evidence_refs=["log:1"])),
            "failed result": (runtime("delegate", "--observed", "--result", "failed"), says("delegation", result="failed")),
            "coding result": (coding("result", "--result", "failed", "--evidence-ref", "log:2"), says("delegation", evidence_refs=["log:2"])),
            "taken back": (runtime("delegate", "--not-observed"), says("delegation", observed=False)),
            "dispatch": (coding("dispatch"), says("wrapper", completion_status="started")),
            "started": (runtime("wrapper", "--completion-status", "started"), says("wrapper", completion_status="started")),
            "exit 0": (coding("verify", "--postcondition-exit", "tests=0"), checked(True)),
            "exit 2": (coding("verify", "--postcondition-exit", "tests=2"), checked(False)),
            "failed": (runtime("wrapper", "--completion-status", "failed"), says("wrapper", completion_status="failed")),
            "no exits": (coding("verify"), checked(False)),
            "flag": (runtime("wrapper", "--verification-observed"), says("wrapper", verification_observed=True)),
            "note": (runtime("delegate", "--message", "a note"), says("delegation", message="a note")),
            "wrapper note": (runtime("wrapper", "--message", "a note", "--prompt-dispatched"), says("wrapper", message="a note")),
            "review": gate("review", "passed"), "review failed": gate("review", "failed"),
            "ci": gate("ci", "passed"), "ci failed": gate("ci", "failed"),
            "merge": gate("merge", "ready"), "merge blocked": gate("merge", "blocked"),
        }
        writes["sent again"] = steps("result", "taken back", "dispatch"), lambda: True
        writes["another result"] = steps("sent again", "coding result"), lambda: True
        writes["exit 2 and flag"] = steps("exit 2", "flag"), checked(False)
        starts = {"prepared": (), "sent": ("dispatch",)}
        starts["taken back"] = (*starts["sent"], "result", "taken back")
        starts["exit 1"] = (*starts["sent"], "result", "exit 2")
        starts["verified"] = (*starts["sent"], "result", "exit 0")
        starts["reviewed"] = (*starts["verified"], "review")
        starts["passed"] = (*starts["reviewed"], "ci")
        table = {  # who waits, on what run: behind whom it is refused, and whose word it takes the place of
            ("result", "prepared"): ("failed result, dispatch, started, sent again, another result",
                "taken back, failed, flag"),
            ("dispatch", "prepared"): ("result, failed result, failed, flag, sent again, another result, exit 2 and flag",
                ""),
            ("result", "sent"): ("failed result, coding result, sent again, another result",
                "taken back, dispatch, started, failed, flag"),
            ("failed result", "sent"): ("result, sent again, another result",
                "taken back, dispatch, started, failed, flag"),
            ("coding result", "sent"): ("result, failed result, coding result, sent again, another result",
                "taken back, dispatch, started, failed, flag"),
            ("taken back", "sent"): ("result, failed result, coding result, another result",
                ""),
            ("dispatch", "sent"): ("result, failed result, coding result, failed, flag, sent again, another result, exit 2 and flag",
                ""),
            ("started", "sent"): ("result, failed result, coding result, failed, flag, sent again, another result, exit 2 and flag",
                ""),
            ("result", "taken back"): ("failed result, coding result, dispatch, started, sent again, another result",
                "taken back, failed, flag"),
            ("failed result", "taken back"): ("result, dispatch, started, sent again, another result",
                "taken back, failed, flag"),
            ("coding result", "taken back"): ("result, failed result, coding result, dispatch, started, sent again, another result",
                "taken back, failed, flag"),
            ("dispatch", "taken back"): ("result, failed result, coding result, failed, flag, sent again, another result, exit 2 and flag",
                ""),
            ("taken back", "exit 1"): ("another result",
                "result, started, exit 0, failed, flag"),
            ("started", "exit 1"): ("taken back, exit 0, exit 2, failed, no exits, flag, sent again, another result, exit 2 and flag",
                ""),
            ("exit 0", "exit 1"): ("taken back, started, exit 2, failed, no exits, flag, sent again, another result, exit 2 and flag",
                ""),
            ("exit 2", "exit 1"): ("taken back, sent again, another result",
                "started, exit 0, failed, flag"),
            ("no exits", "exit 1"): ("taken back, started, exit 0, exit 2, failed, no exits, sent again, another result",
                "flag"),
            ("flag", "exit 1"): ("taken back, started, exit 2, failed, no exits, sent again, another result",
                ""),
            ("no exits", "verified"): ("taken back, started, exit 0, exit 2, failed, no exits, flag, sent again, another result",
                ""),
            ("flag", "verified"): ("taken back, started, exit 2, failed, no exits, sent again, another result",
                ""),
            ("note", "exit 1"): ("",
                ""),
            ("wrapper note", "exit 1"): ("",
                ""),
            ("exit 2", "verified"): ("taken back, sent again, another result",
                "started, exit 0, failed, flag"),
            ("failed", "verified"): ("taken back, sent again, another result",
                "started, exit 0, flag"),
            ("review", "verified"): ("taken back, started, exit 2, failed, no exits, review, review failed, ci, ci failed, merge blocked, sent again, another result, exit 2 and flag",
                ""),
            ("review failed", "verified"): ("taken back, sent again, another result",
                "review"),
            ("ci", "reviewed"): ("taken back, started, exit 2, failed, no exits, review failed, ci, ci failed, sent again, another result, exit 2 and flag",
                ""),
            ("ci failed", "reviewed"): ("taken back, sent again, another result",
                "ci"),
            ("merge", "passed"): ("taken back, started, exit 2, failed, no exits, review failed, ci failed, merge blocked, sent again, another result, exit 2 and flag",
                ""),
            ("merge blocked", "passed"): ("taken back, started, exit 2, failed, no exits, review failed, ci failed, merge blocked, sent again, another result, exit 2 and flag",
                "merge"),
        }
        seen = {}
        self.enterContext(mock.patch.object(runtime_records, "utc_now", return_value="2026-01-01T00:00:00Z"))
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as said:
            for start, before in starts.items():
                self.paths = resolve_paths(self.home / start / ".omh", self.home / ".hermes")
                case["run"] = lifecycle.start_codex_delegation_lifecycle(self.paths, "Fix the failing parser test in src/parser.py", handoff_contract={
                    "postconditions": [{"id": "tests", "command": "python -m unittest"}],
                    "output_shape": {"format": "json", "required_fields": ["status"]}})["run"]["run_id"]
                for name in before:
                    self.assertEqual(writes[name][0](), 0, said.getvalue())
                made = self.paths.omh_home
                for name in (name for name, at in table if at == start):
                    refused, replaced = [], []
                    for other in writes:
                        with self.subTest(waits=name, start=start, lands=other):
                            self.paths = resolve_paths(self.home / "pairs" / start / name / other, self.home / ".hermes")
                            shutil.copytree(made, self.paths.omh_home)
                            run_dir, landed = self.paths.runtime_runs_dir / case["run"], {}

                            def lands() -> None:
                                landed["code"] = writes[other][0]()
                                self.assertFalse(landed["code"] and other in ("sent again", "another result"), said.getvalue())
                                landed["files"] = {path: path.read_bytes() for path in run_dir.glob("*.json")}

                            waiting.append(lands)
                            if writes[name][0]():
                                refused.append(other)
                                self.assertEqual({path: path.read_bytes() for path in run_dir.glob("*.json")}, landed["files"])
                            else:
                                self.assertTrue(writes[name][1]())
                                if not landed["code"] and not writes[other][1]():
                                    replaced.append(other)
                    seen[name, start] = ", ".join(refused), ", ".join(replaced)
        self.maxDiff = None
        self.assertEqual(seen, table)

    def test_every_two_writes_around_the_first_result_in_both_orders(self) -> None:
        """A note costs no verification, whoever waits. Mutations: take every record for a result that came before; let a
        note raise the number; keep the verification behind a request, or behind a word that nothing was observed."""
        waiting = self.waiting()
        writes = {
            "answer": ("wrapper", "--verification-observed", "--completion-status", "completed"),
            "result": ("delegate", "--observed", "--evidence-ref", "log:1"),
            "note": ("delegate", "--message", "a note"),
            "wrapper note": ("wrapper", "--message", "a note"),
            "request": ("delegate", "--requested"),
            "taken back": ("delegate", "--not-observed"),
        }
        table = {  # who waits: behind whom it is refused, and behind whom the result still asks for a verification
            ("sent", "answer"): ("result", "result, request, taken back"),
            ("sent", "result"): ("", "result, note, wrapper note, request, taken back"),
            ("sent", "note"): ("", "result, note, wrapper note, request, taken back"),
            ("sent", "wrapper note"): ("", "result, note, wrapper note, request, taken back"),
            ("sent", "request"): ("", "answer, result, note, wrapper note, request, taken back"),
            ("sent", "taken back"): ("result", "answer, result, note, wrapper note, request, taken back"),
            ("answered", "answer"): ("result", "request, taken back"),
            ("answered", "result"): ("", "request, taken back"),
            ("answered", "note"): ("", "request, taken back"),
            ("answered", "wrapper note"): ("", "request, taken back"),
            ("answered", "request"): ("", "answer, note, wrapper note, request, taken back"),
            ("answered", "taken back"): ("result", "answer, note, wrapper note, request, taken back"),
        }
        seen = {}
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as said:
            for start in ("sent", "answered"):
                for name, (command, *flags) in writes.items():
                    refused, asked = [], []
                    for other in writes:
                        with self.subTest(start=start, waits=name, lands=other):
                            run_id = lifecycle.start_codex_delegation_lifecycle(self.paths, "risky refactor")["run"]["run_id"]
                            lifecycle.record_codex_dispatch(self.paths, run_id)

                            def write(which: str) -> int:
                                return self.runtime(writes[which][0], run_id, *writes[which][1:])

                            if start == "answered":
                                self.assertEqual(write("answer"), 0, said.getvalue())
                            waiting.append(lambda: self.assertEqual(write(other), 0, said.getvalue()))
                            if self.runtime(command, run_id, *flags):
                                refused.append(other)
                            self.assertEqual((waiting, write("result")), ([], 0), said.getvalue())
                            if self.next_action(run_id) == "record_verification_evidence":
                                asked.append(other)
                    seen[start, name] = ", ".join(refused), ", ".join(asked)
        self.maxDiff = None
        self.assertEqual(seen, table)

    def test_a_gate_that_failed_again_in_the_same_words_is_another_failure(self) -> None:
        """Mutation: compare what the record of a review or of CI says."""
        waiting = self.waiting()
        self.enterContext(mock.patch.object(runtime_records, "utc_now", return_value="2026-01-01T00:00:00Z"))
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            for gate, before in (("review", ()), ("ci", ("review",))):
                with self.subTest(gate=gate):
                    run_id = self.verified_run(*before)
                    self.assertEqual(self.gate(gate, run_id, "failed"), 0)
                    waiting.append(lambda: self.assertEqual(self.gate(gate, run_id, "failed"), 0))
                    self.assertEqual(self.gate(gate, run_id, "pending"), 2)
                    self.assertEqual(show_run(self.paths, run_id)[gate]["status"], "failed")

    def test_a_record_an_older_omh_wrote_has_no_number_and_is_still_told_apart(self) -> None:
        """Mutations: take a missing number for 0; count from 1 again after an older OMH dropped it; put the number into a
        review or CI, whose keys are closed for an older OMH."""
        waiting = self.waiting()

        def older(run_id: str, *names: str) -> None:
            for path in (self.paths.runtime_runs_dir / run_id / f"{name}.json" for name in names):
                record = json.loads(path.read_text(encoding="utf-8"))
                artifacts.atomic_write_json(path, {key: record[key] for key in record if key not in ("revision", "dispatch")})

        def take_back(run_id: str) -> None:
            self.assertEqual(self.runtime("delegate", run_id, "--not-observed"), 0)

        def another(run_id: str) -> None:
            self.assertEqual(self.runtime("delegate", run_id, "--observed", "--participants", "codex", "--evidence-ref", "log:1"), 0)
            self.assertEqual(self.verify(run_id, *passed), 0)

        def by_the_older(run_id: str) -> None:
            take_back(run_id), another(run_id), older(run_id, "delegation", "wrapper")

        def after_the_older(run_id: str) -> None:
            take_back(run_id), older(run_id, "delegation", "wrapper"), another(run_id)

        passed = "--postcondition-exit", "tests=0"
        self.enterContext(mock.patch.object(runtime_records, "utc_now", return_value="2026-01-01T00:00:00Z"))
        for old_before in (False, True):
            for meanwhile in (by_the_older, after_the_older):
                with self.subTest(old_before=old_before, meanwhile=meanwhile.__name__), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as said:
                    run_id = self.contract_run()
                    if old_before:
                        older(run_id, "delegation", "wrapper")
                    waiting.append(lambda: meanwhile(run_id))
                    self.assertEqual(self.gate("review", run_id, "passed"), 2)
                    self.assertIn("changed meanwhile", said.getvalue())
                    self.assertIsNone(show_run(self.paths, run_id)["review"])

                    older(run_id, "delegation", "wrapper")  # and each command goes on from there
                    self.assertEqual(self.verify(run_id, *passed), 0, said.getvalue())
                    self.assertEqual(self.gate("review", run_id, "passed"), 0)
                    self.assertEqual(self.gate("ci", run_id, "passed"), 0)
                    self.assertEqual((self.gate("ci", run_id, "failed"), self.gate("review", run_id, "failed")), (0, 0))
                    self.assertTrue(artifacts.validate_runtime(self.paths, run_id)["ok"])
                    take_back(run_id)
                    lifecycle.record_codex_dispatch(self.paths, run_id)
                    older(run_id, "delegation", "wrapper")
                    lifecycle.record_codex_result(self.paths, run_id, result="failed", evidence_refs=["log:3"])
                    self.assertEqual(show_run(self.paths, run_id)["delegation"]["result"], "failed")

    def test_a_pass_given_again_keeps_what_the_first_one_said(self) -> None:
        """Mutation: let review or CI be said again while the next gate is open: the reviewer and the checks are gone."""
        waiting = self.waiting()
        said = {"review": ((), ("--reviewer", "ann", "--summary", "read twice"), ()),
                "ci": (("review",), ("--check", "unit:passed"), ("--check", "lint:passed"))}
        for gate, (before, details, again) in said.items():
            for at_once in (False, True):
                with self.subTest(gate=gate, at_once=at_once), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    run_id = self.verified_run(*before)

                    def first() -> None:
                        self.assertEqual(self.runtime(gate, run_id, "--status", "passed", *details), 0)

                    waiting.append(first) if at_once else first()
                    self.assertEqual(self.runtime(gate, run_id, "--status", "passed", *again), 2)
                    kept = show_run(self.paths, run_id)[gate]
                    self.assertIn("ann" if gate == "review" else "unit", str(kept))

    def test_a_check_whose_result_cannot_be_asked_about_is_refused(self) -> None:
        """Mutation: take every error for a missing file: two unknown results are equal, and A's check passes B."""
        waiting, stat = self.waiting(), Path.stat
        for name in ("delegation.json", "wrapper.json"):
            with self.subTest(file=name), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as said:
                run_id = self.contract_run()
                run_dir = self.paths.runtime_runs_dir / run_id

                def another() -> None:
                    with mock.patch.object(Path, "stat", stat):
                        self.assertEqual(self.runtime("delegate", run_id, "--not-observed"), 0)
                        self.assertEqual(self.runtime("delegate", run_id, "--observed", "--evidence-ref", "log:2"), 0)
                        self.assertEqual(self.verify(run_id, "--postcondition-exit", "tests=1"), 0)

                def fails(path: Path, **options: bool) -> os.stat_result:
                    if path == run_dir / name:
                        raise OSError(errno.EIO, "Input/output error", str(path))
                    return stat(path, **options)

                waiting.append(another)
                with disk_fails(run_dir / name):
                    self.assertEqual(self.verify(run_id, "--postcondition-exit", "tests=0"), 2)
                    self.assertIn("Input/output error", said.getvalue())
                with mock.patch.object(Path, "stat", fails):
                    self.assertEqual(self.verify(run_id, "--postcondition-exit", "tests=0"), 2)
                    with self.assertRaises(OSError):  # a reader neither goes on for ever nor calls it missing
                        show_run(self.paths, run_id)
                    with self.assertRaises(OSError):
                        read_omh_status(self.paths.omh_home)
                waiting.clear()

    def test_a_word_that_nothing_was_observed_takes_the_result_back_by_itself(self) -> None:
        """Mutations: ask for `--not-observed` beside it; let it win over `--observed`."""
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            for word in ("not_observed", "not_available"):
                with self.subTest(word=word):
                    run_id = self.verified_run()
                    self.assertEqual(self.runtime("delegate", run_id, "--observed", "--result", word), 2)
                    self.assertTrue(self.wrapper(run_id)["verification_observed"])
                    self.assertEqual(self.runtime("delegate", run_id, "--result", word), 0)
                    delegation = show_run(self.paths, run_id)["delegation"]
                    self.assertEqual((delegation["observed"], delegation["result"], delegation["evidence_refs"]), (False, word, []))
                    self.assertFalse(self.wrapper(run_id)["verification_observed"])

    def test_a_check_that_waited_while_another_result_was_saved_is_refused(self) -> None:
        """Mutations: compare nothing under the lock; hand one of the five commands in without `proof`."""
        waiting = self.waiting()
        checks = {
            "verify": ((), self.verify),
            "wrapper": ((), lambda run_id: self.runtime("wrapper", run_id, "--verification-observed", "--completion-status", "completed")),
            "review": ((), lambda run_id: self.gate("review", run_id, "passed")),
            "ci": (("review",), lambda run_id: self.gate("ci", run_id, "passed")),
            "merge": (("review", "ci"), lambda run_id: self.gate("merge", run_id, "ready")),
        }
        with redirect_stdout(io.StringIO()):
            for name, (before, check) in checks.items():
                for taken_back, log in ((True, "log:2"), (False, "log:2"), (False, "log:1")):  # the last in the same words
                    with self.subTest(check=name, taken_back=taken_back, log=log), redirect_stderr(io.StringIO()) as said:
                        run_id = self.verified_run(*before)

                        def take_back() -> None:
                            self.assertEqual(self.runtime("delegate", run_id, "--not-observed"), 0)

                        def another() -> None:
                            if not taken_back:
                                take_back()
                            with mock.patch.object(runtime_records, "utc_now", return_value="2099-01-01T00:00:00Z"):
                                self.assertEqual(self.runtime("delegate", run_id, "--observed", "--participants", "codex", "--evidence-ref", log), 0)
                            if name not in ("verify", "wrapper"):
                                lifecycle.record_codex_verification(self.paths, run_id)
                            stored.update({path: path.read_bytes() for path in run_dir.glob("*.json")})

                        run_dir, stored = self.paths.runtime_runs_dir / run_id, {}
                        if taken_back:
                            take_back()
                        waiting.append(another)
                        self.assertEqual(check(run_id), 2)
                        self.assertIn("changed meanwhile", said.getvalue())
                        self.assertEqual({path: path.read_bytes() for path in run_dir.glob("*.json")}, stored)
                        self.assertEqual(check(run_id), 0, said.getvalue())  # a new look at the result it has now

            # What is no check still waits and is saved: the same result twice at once, a request, a note.
            for args, other in ((("delegate", "--observed"), ("delegate", "--observed")),
                                (("wrapper", "--verification-observed"), ("delegate", "--requested")),
                                (("wrapper", "--message", "note"), ("delegate", "--observed"))):
                with self.subTest(args=args, other=other):
                    run_id = lifecycle.start_codex_delegation_lifecycle(self.paths, "risky refactor")["run"]["run_id"]
                    waiting.append(lambda: self.assertEqual(self.runtime(other[0], run_id, *other[1:]), 0))
                    self.assertEqual(self.runtime(args[0], run_id, *args[1:]), 0)

    def test_a_handoff_that_cannot_be_read_is_not_one_without_a_contract(self) -> None:
        """Mutation: ask `exists()`, which says no when the disk fails: a check without exit statuses passes."""
        run_id = self.contract_run()
        path = self.paths.runtime_runs_dir / run_id / "coding_delegation.json"
        with disk_fails(path), self.assertRaises(OSError):
            artifacts.stored_handoff_contract(path.parent)

    def test_a_note_keeps_what_was_recorded_before(self) -> None:
        with redirect_stdout(io.StringIO()):
            run_id = self.verified_run()
            before, recorded = self.next_action(run_id), self.wrapper(run_id)
            self.assertEqual(self.runtime("wrapper", run_id, "--message", "note"), 0)

        after = self.wrapper(run_id)
        self.assertTrue(after["verification_observed"])
        self.assertEqual(self.next_action(run_id), before)
        self.assertEqual({**recorded, "message": "note", "updated_at": after["updated_at"]}, after)

    def test_a_gap_or_a_failure_takes_a_verification_back(self) -> None:
        for said in (
            ("--gap", "tests not run"),
            ("--completion-status", "failed"),
            ("--verification-observed", "--gap", "tests not run"),
        ):
            with self.subTest(said=said), redirect_stdout(io.StringIO()):
                run_id = self.verified_run()
                self.assertEqual(self.runtime("wrapper", run_id, *said), 0)
                self.assertFalse(self.wrapper(run_id)["verification_observed"])
                self.assertEqual(self.next_action(run_id), "record_verification_evidence")

                self.assertEqual(self.runtime("wrapper", run_id, "--verification-observed"), 0)
                self.assertTrue(self.wrapper(run_id)["verification_observed"])
                self.assertEqual(self.wrapper(run_id)["unobserved_gaps"], [])

    def test_a_pass_taken_back_needs_new_exit_statuses(self) -> None:
        """Mutation: end the verification without its exit-status receipt: the flag alone brings the old pass back."""
        for said in (*(("--completion-status", word) for word in ("failed", "blocked", "cancelled", "started", "unknown")),
                     ("--gap", "tests not run"), ("--verification-observed", "--gap", "tests not run")):
            with self.subTest(said=said), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                run_id = self.contract_run()
                self.assertEqual(self.runtime("wrapper", run_id, *said), 0)
                self.assertEqual(self.runtime("wrapper", run_id, "--verification-observed"), 0)
                self.assertEqual(self.next_action(run_id), "record_verification_evidence")
                self.assertEqual(self.gate("review", run_id, "passed"), 2)

                lifecycle.record_codex_verification(self.paths, run_id, postcondition_exit_statuses={"tests": 0})
                self.assertNotEqual(self.next_action(run_id), "record_verification_evidence")

    def test_a_later_verification_does_not_carry_a_failure(self) -> None:
        for failure in ("blocked", "failed", "cancelled"):
            for said, completion in (((), "unknown"), (("--completion-status", "completed"), "completed")):
                with self.subTest(failure=failure, said=said), redirect_stdout(io.StringIO()):
                    run_id = self.verified_run()
                    self.assertEqual(self.runtime("wrapper", run_id, "--completion-status", failure), 0)
                    self.assertEqual(self.runtime("wrapper", run_id, "--message", "note"), 0)
                    self.assertEqual(self.wrapper(run_id)["completion_status"], failure)

                    self.assertEqual(self.runtime("wrapper", run_id, "--verification-observed", *said), 0)
                    self.assertEqual(self.wrapper(run_id)["completion_status"], completion)

    @requires_enforced_file_lock
    def test_a_result_is_not_replaced_by_the_other_way_to_write_one(self) -> None:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            run_id = lifecycle.start_codex_delegation_lifecycle(self.paths, "risky refactor")["run"]["run_id"]
            lifecycle.record_codex_dispatch(self.paths, run_id)

            first, second = race(
                lifecycle,
                "write_delegation",
                lambda: lifecycle.record_codex_result(self.paths, run_id, result="completed", evidence_refs=["log:1"]),
                lambda: self.runtime("delegate", run_id, "--observed", "--result", "failed", "--evidence-ref", "log:2"),
            )

        kept = show_run(self.paths, run_id)["delegation"]
        accepted = (["completed"] if isinstance(first, dict) else []) + (["failed"] if second == 0 else [])
        self.assertEqual(accepted, [kept["result"]])
        self.assertEqual(kept["evidence_refs"], ["log:1"] if kept["result"] == "completed" else ["log:2"])

    def test_a_recorded_result_stays_until_it_is_taken_back(self) -> None:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            run_id = self.verified_run()
            shown = show_run(self.paths, run_id)

            self.assertEqual(self.runtime("delegate", run_id, "--observed", "--result", "failed"), 2)
            self.assertEqual(self.runtime("delegate", run_id, "--observed", "--evidence-ref", "log:2"), 2)
            self.assertEqual(self.runtime("delegate", run_id, "--observed", "--evidence-ref", "log:1"), 0)
            again = show_run(self.paths, run_id)
            self.assertEqual((again["delegation"], again["events"]), (shown["delegation"], shown["events"]))

            self.assertEqual(self.runtime("delegate", run_id, "--message", "note"), 0)
            noted = show_run(self.paths, run_id)["delegation"]
            self.assertEqual({**shown["delegation"], "message": "note", "updated_at": noted["updated_at"]}, noted)

            self.assertEqual(self.runtime("delegate", run_id, "--not-observed"), 0)
            taken_back = show_run(self.paths, run_id)["delegation"]
            self.assertEqual((taken_back["result"], taken_back["evidence_refs"]), ("not_observed", []))
            self.assertEqual(self.runtime("delegate", run_id, "--observed", "--result", "failed"), 0)
            self.assertEqual(show_run(self.paths, run_id)["delegation"]["result"], "failed")

    def test_a_verification_ends_with_the_result_it_was_made_for(self) -> None:
        """Mutation: keep the wrapper's verification, or the exit-status receipt, when the result is taken back or work starts."""
        contract = {"postconditions": [{"id": "tests", "command": "python -m unittest"}],
                    "output_shape": {"format": "json", "required_fields": ["status"]}}
        starts = {
            "taken back": lambda run_id: None,
            "not available": lambda run_id: None,
            "started": lambda run_id: self.runtime("wrapper", run_id, "--completion-status", "started"),
            "dispatched": lambda run_id: lifecycle.record_codex_dispatch(self.paths, run_id),
        }
        for declared in (None, contract):
            for name, start in starts.items():
                with self.subTest(start=name, contract=bool(declared)), redirect_stdout(io.StringIO()):
                    run_id = lifecycle.start_codex_delegation_lifecycle(
                        self.paths, "Fix the failing parser test in src/parser.py", handoff_contract=declared)["run"]["run_id"]
                    lifecycle.record_codex_dispatch(self.paths, run_id)
                    self.assertEqual(self.runtime("delegate", run_id, "--observed", "--evidence-ref", "log:1"), 0)
                    lifecycle.record_codex_verification(
                        self.paths, run_id, postcondition_exit_statuses={"tests": 0} if declared else None)
                    self.assertTrue(summarize_delegated_coding_status(self.paths, run_id)["verification"]["observed"])

                    word = ["--result", "not_available"] if name == "not available" else []
                    self.assertEqual(self.runtime("delegate", run_id, "--not-observed", *word), 0)
                    start(run_id)
                    self.assertEqual(self.runtime("delegate", run_id, "--observed", "--evidence-ref", "log:2"), 0)
                    self.assertEqual(self.next_action(run_id), "record_verification_evidence")
                    self.assertFalse(self.wrapper(run_id)["verification_observed"])

                    self.assertEqual(self.runtime("wrapper", run_id, "--verification-observed"), 0)
                    now = summarize_delegated_coding_status(self.paths, run_id)["verification"]["observed"]
                    self.assertEqual(now, not declared)  # a contract asks for the exit statuses of this result

    def test_the_first_result_of_a_run_ends_a_verification_given_before_it(self) -> None:
        """Mutation: end it only where a delegation record was there: the run reports completion nobody checked."""
        ways = {
            "delegate": lambda run_id: self.runtime("delegate", run_id, "--requested", "--observed"),
            "lifecycle": lambda run_id: lifecycle.record_codex_result(self.paths, run_id, result="completed"),
        }
        for name, record in ways.items():
            with self.subTest(way=name), redirect_stdout(io.StringIO()):
                run_id = lifecycle.start_codex_delegation_lifecycle(self.paths, "risky refactor")["run"]["run_id"]
                lifecycle.record_codex_dispatch(self.paths, run_id)
                self.assertEqual(self.runtime("wrapper", run_id, "--verification-observed"), 0)
                self.assertNotIn("delegation", [key for key, value in show_run(self.paths, run_id).items() if value])
                record(run_id)
                self.assertEqual(self.next_action(run_id), "record_verification_evidence")

                self.assertEqual(self.runtime("wrapper", run_id, "--verification-observed"), 0)
                self.assertNotEqual(self.next_action(run_id), "record_verification_evidence")

    def test_a_reader_takes_no_proof_of_the_result_that_came_after(self) -> None:
        """Mutation: read each file once: A, whose check failed, is shown as passed by the check of B."""
        read, left = artifacts.read_runtime_record, []

        def replaced_meanwhile(path: Path) -> dict | None:
            if path.name == "wrapper.json" and left:
                run_id = left.pop()
                artifacts.write_delegation(path.parent, {"observed": False, "result": "not_observed"})
                lifecycle.record_codex_result(self.paths, run_id, result="completed", evidence_refs=["log:2"])
                lifecycle.record_codex_verification(self.paths, run_id, postcondition_exit_statuses={"tests": 0})
            return read(path)

        for name, reader in (("show", lambda run_id: show_run(self.paths, run_id)["delegation"]["evidence_refs"]),
                             ("status", lambda run_id: summarize_delegated_coding_status(self.paths, run_id)["execution"]["evidence_refs"])):
            with self.subTest(reader=name):
                run_id = self.contract_run()
                lifecycle.record_codex_verification(self.paths, run_id, postcondition_exit_statuses={"tests": 1})
                self.assertEqual((self.next_action(run_id), reader(run_id)), ("record_verification_evidence", ["log:1"]))
                left.append(run_id)
                with mock.patch.object(artifacts, "read_runtime_record", replaced_meanwhile):
                    self.assertEqual(reader(run_id), ["log:2"])
                self.assertEqual(left, [])

    def test_a_status_takes_the_result_and_its_check_from_one_moment(self) -> None:
        """Mutations: read the result a second time beside the lifecycle; take two equal reads for one moment."""
        run_id = self.contract_run()
        run_dir, receipt = self.paths.runtime_runs_dir / run_id, artifacts.read_handoff_contract_receipt
        left = [True]

        def replaced_after(*args: object, **options: object) -> dict:
            found = show_run(*args, **options)
            if left and left.pop():
                artifacts.write_delegation(run_dir, {"observed": False, "result": "not_observed"})
                lifecycle.record_codex_result(self.paths, run_id, result="completed", evidence_refs=["log:2"])
            return found

        with mock.patch.object(artifacts, "show_run", replaced_after):
            status = summarize_delegated_coding_status(self.paths, run_id)
        self.assertEqual((status["execution"]["evidence_refs"], status["verification"]["observed"]), (["log:2"], False))

        lifecycle.record_codex_verification(self.paths, run_id, postcondition_exit_statuses={"tests": 0})
        passed = {path: path.read_bytes() for path in run_dir.glob("*.json")}
        lifecycle.record_codex_verification(self.paths, run_id, postcondition_exit_statuses={"tests": 1})
        failed = {path: path.read_bytes() for path in run_dir.glob("*.json")}
        record, rounds, swap = artifacts.read_runtime_record, [1, 2, 3, 4], [True]

        def put(files: dict[Path, bytes]) -> None:
            for path, content in files.items():
                new = path.with_suffix(".new")
                new.write_bytes(content)
                new.replace(path)

        def passed_meanwhile(path: Path) -> dict | None:
            if path.name == "wrapper.json" and rounds and swap:
                swap.clear()
                put(passed)
            return record(path)

        def failed_again(path: Path) -> dict | None:
            found = receipt(path)
            if rounds:
                rounds.pop()
                put(failed)
                swap.append(True)
            return found

        with mock.patch.object(artifacts, "read_runtime_record", passed_meanwhile), \
                mock.patch.object(artifacts, "read_handoff_contract_receipt", failed_again):
            self.assertFalse(summarize_delegated_coding_status(self.paths, run_id)["verification"]["observed"])
        self.assertEqual(rounds, [])

    def test_a_verification_given_with_the_completed_answer_counts_in_either_order(self) -> None:
        """Mutations: end it with the first result whatever was said; let a completed answer keep a verification from before."""
        answer, result = ("wrapper", "--completion-status", "completed"), ("delegate", "--requested", "--observed")
        verified = "wrapper", "--verification-observed"
        for steps, stands in (((answer + verified[1:], result), True), ((result, answer + verified[1:]), True), ((result, verified, answer), True),
                              ((verified, answer, result), False), ((verified, answer), False), ((answer, result, verified), True)):
            with self.subTest(steps=steps), redirect_stdout(io.StringIO()):
                run_id = lifecycle.start_codex_delegation_lifecycle(self.paths, "risky refactor")["run"]["run_id"]
                lifecycle.record_codex_dispatch(self.paths, run_id)
                for command, *flags in steps:
                    self.assertEqual(self.runtime(command, run_id, *flags), 0)
                self.assertEqual(summarize_delegated_coding_status(self.paths, run_id)["verification"]["observed"], stands)

    def test_a_failed_recheck_that_breaks_off_leaves_no_earlier_pass(self) -> None:
        contract = {"postconditions": [{"id": "tests", "command": "python -m unittest"}],
                    "output_shape": {"format": "json", "required_fields": ["status"]}}
        with redirect_stdout(io.StringIO()):
            run_id = lifecycle.start_codex_delegation_lifecycle(
                self.paths, "Fix the failing parser test in src/parser.py", handoff_contract=contract)["run"]["run_id"]
            lifecycle.record_codex_dispatch(self.paths, run_id)
            self.assertEqual(self.runtime("delegate", run_id, "--observed", "--evidence-ref", "log:1"), 0)
            lifecycle.record_codex_verification(self.paths, run_id, postcondition_exit_statuses={"tests": 0})
            with mock.patch.object(lifecycle, "write_handoff_contract_receipt", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                lifecycle.record_codex_verification(self.paths, run_id, postcondition_exit_statuses={"tests": 1})
            self.assertEqual(self.runtime("wrapper", run_id, "--verification-observed"), 0)
        self.assertFalse(summarize_delegated_coding_status(self.paths, run_id)["verification"]["observed"])

    def test_new_work_on_a_verified_run_is_not_verified(self) -> None:
        with redirect_stdout(io.StringIO()):
            run_id = self.verified_run()
            self.assertEqual(self.runtime("wrapper", run_id, "--completion-status", "started"), 0)
        self.assertEqual(self.next_action(run_id), "record_verification_evidence")

    def test_a_result_taken_back_by_an_older_omh_left_a_verification_that_does_not_count(self) -> None:
        """Mutations: end it for one of the two words of a result that was not observed; take a missing number for a note's."""
        for word in ("not_observed", "not_available"):
            for made in (self.verified_run, self.contract_run):
                with self.subTest(word=word, made=made.__name__), redirect_stdout(io.StringIO()):
                    run_id = made()
                    run_dir = self.paths.runtime_runs_dir / run_id
                    verified = {path: path.read_bytes() for path in (run_dir / "wrapper.json", *run_dir.glob("*receipt.json"))}
                    self.assertEqual(self.runtime("delegate", run_id, "--not-observed", "--result", word), 0)
                    for path, before in verified.items():
                        path.write_bytes(before)
                    delegation = json.loads((run_dir / "delegation.json").read_text(encoding="utf-8"))
                    del delegation["revision"]
                    artifacts.atomic_write_json(run_dir / "delegation.json", {**delegation, "requested": False})
                    self.assertEqual(self.runtime("delegate", run_id, "--observed", "--evidence-ref", "log:2"), 0)
                    self.assertEqual(self.next_action(run_id), "record_verification_evidence")
                    self.assertEqual([path for path in verified if path.name != "wrapper.json" and path.exists()], [])

    def test_a_delegation_without_a_result_is_not_available(self) -> None:
        with redirect_stdout(io.StringIO()):
            run_id = create_run(self.paths, {"skill": "plan"})["run_id"]
            self.assertEqual(self.runtime("delegate", run_id, "--requested"), 0)
        self.assertEqual(show_run(self.paths, run_id)["delegation"]["result"], "not_available")


class RuntimeArtifactTests(unittest.TestCase):
    def test_executor_local_workflow_round_trips_all_handoff_lanes(self) -> None:
        cases = (
            ("codex", "executor_handoff", True),
            ("omx-runtime", "runtime_handoff", False),
        )

        for profile, handoff_key, parent_dispatchable in cases:
            with self.subTest(profile=profile):
                payload = build_coding_delegation_payload(
                    "$ultrawork complete the goal",
                    executor_target=profile,
                )
                handoff = payload[handoff_key]
                binding = build_executor_local_workflow(
                    profile=profile,
                    routed_workflow="ultrawork",
                    parent_handoff_dispatchable=parent_dispatchable,
                )
                self.assertIsNotNone(binding)
                handoff["executor_local_workflow"] = binding

                record_input = coding_delegation_record_payload(
                    payload,
                    "$ultrawork complete the goal",
                )
                compacted = build_coding_delegation_record(record_input)
                replayed = json.loads(json.dumps(compacted))

                self.assertEqual(replayed[handoff_key]["executor_local_workflow"], binding)
                validator = validate_coding_executor_handoff if handoff_key == "executor_handoff" else validate_coding_runtime_handoff
                self.assertEqual(validator(replayed[handoff_key]), [])

        prompt = build_coding_delegation_payload(
            "$ultrawork complete the goal",
            executor_target="claude-code",
        )
        compacted_prompt = build_coding_delegation_record(
            coding_delegation_record_payload(prompt, "$ultrawork complete the goal")
        )["prompt_handoff"]
        self.assertNotIn("executor_local_workflow", compacted_prompt)
        self.assertEqual(validate_coding_prompt_handoff(compacted_prompt), [])

    def test_executor_local_workflow_compaction_is_idempotent(self) -> None:
        payload = build_coding_delegation_payload(
            "$ultrawork complete the goal",
            executor_target="codex",
        )
        binding = build_executor_local_workflow(
            profile="codex",
            routed_workflow="ultrawork",
            parent_handoff_dispatchable=True,
        )
        self.assertIsNotNone(binding)
        payload["executor_handoff"]["executor_local_workflow"] = binding

        first = build_coding_delegation_record(
            coding_delegation_record_payload(payload, "$ultrawork complete the goal")
        )
        second = build_coding_delegation_record(first)

        self.assertEqual(second["executor_handoff"], first["executor_handoff"])

    def test_legacy_handoffs_without_local_workflow_still_validate(self) -> None:
        cases = (
            ("codex", "executor_handoff", validate_coding_executor_handoff),
            ("claude-code", "prompt_handoff", validate_coding_prompt_handoff),
            ("omx-runtime", "runtime_handoff", validate_coding_runtime_handoff),
        )

        for profile, handoff_key, validator in cases:
            with self.subTest(profile=profile):
                handoff = build_coding_delegation_payload(
                    "risky refactor",
                    executor_target=profile,
                )[handoff_key]
                handoff.pop("executor_local_workflow", None)

                self.assertNotIn("executor_local_workflow", handoff)
                self.assertEqual(validator(handoff), [])

    def test_executor_local_workflow_rejects_cross_field_forgery(self) -> None:
        executor = build_coding_delegation_payload(
            "$ultrawork complete the goal",
            executor_target="codex",
        )["executor_handoff"]
        executor_binding = build_executor_local_workflow(
            profile="codex",
            routed_workflow="ultrawork",
            parent_handoff_dispatchable=True,
        )
        self.assertIsNotNone(executor_binding)
        executor["executor_local_workflow"] = executor_binding

        mutations = (
            ("profile", lambda value: value["executor_local_workflow"].__setitem__("profile", "hermes"), "executor_local_workflow.profile"),
            (
                "candidate",
                lambda value: value["executor_local_workflow"]["candidate"].__setitem__("skill_id", "ralph"),
                "executor_local_workflow.candidate.skill_id",
            ),
            (
                "availability",
                lambda value: value["executor_local_workflow"].__setitem__("status", "observed_available"),
                "executor_local_workflow.status",
            ),
            (
                "legacy_codex",
                lambda value: value.__setitem__("codex_skill", "$ralph"),
                "executor_local_workflow.routed_workflow",
            ),
            (
                "extra_key",
                lambda value: value["executor_local_workflow"]["candidate"].__setitem__("dispatch", True),
                "executor_local_workflow.candidate",
            ),
            (
                "malformed",
                lambda value: value["executor_local_workflow"].__setitem__("candidate", []),
                "executor_local_workflow.candidate",
            ),
        )
        for name, mutate, expected_path in mutations:
            with self.subTest(name=name):
                forged = deepcopy(executor)
                mutate(forged)
                self.assertIn(expected_path, json.dumps(validate_coding_executor_handoff(forged)))

        runtime = build_coding_delegation_payload(
            "$ultrawork complete the goal",
            executor_target="omx-runtime",
        )["runtime_handoff"]
        runtime_binding = build_executor_local_workflow(
            profile="omx-runtime",
            routed_workflow="ultrawork",
            parent_handoff_dispatchable=False,
        )
        self.assertIsNotNone(runtime_binding)
        runtime["executor_local_workflow"] = runtime_binding
        runtime["executor_local_workflow"]["dispatchability"]["candidate_invocation_dispatchable"] = True

        runtime_errors = json.dumps(validate_coding_runtime_handoff(runtime))
        self.assertIn("executor_local_workflow.dispatchability.candidate_invocation_dispatchable", runtime_errors)

        prompt = build_coding_delegation_payload(
            "$ultrawork complete the goal",
            executor_target="claude-code",
        )["prompt_handoff"]
        prompt["executor_local_workflow"] = deepcopy(executor_binding)
        self.assertIn(
            "executor_local_workflow.profile",
            json.dumps(validate_coding_prompt_handoff(prompt)),
        )

    def test_executor_handoff_rejects_dispatch_template_when_candidate_is_not_dispatchable(self) -> None:
        handoff = build_coding_delegation_payload(
            "$ultrawork complete the goal",
            executor_target="codex",
        )["executor_handoff"]
        self.assertFalse(
            handoff["executor_local_workflow"]["dispatchability"]["candidate_invocation_dispatchable"]
        )
        handoff["codex_invocation"]["dispatch_text_template"] = "$ai-slop-cleaner {message}"

        errors = validate_coding_executor_handoff(handoff)

        self.assertTrue(any("codex_invocation.dispatch_text_template" in error for error in errors), errors)

    def test_executor_handoff_rejects_observed_binding_without_matching_snapshot_evidence(self) -> None:
        handoff = build_coding_delegation_payload(
            "$ultrawork complete the goal",
            executor_target="codex",
        )["executor_handoff"]
        binding = build_executor_local_workflow(
            profile="codex",
            routed_workflow="ultrawork",
            parent_handoff_dispatchable=True,
            availability_evidence={
                "status": "host_observed",
                "scope": {
                    "profile": "codex",
                    "skill_id": "ultrawork",
                    "environment": "local",
                },
                "recorded_at": "2026-08-02T12:00:01+09:00",
                "observed_at": "2026-08-02T12:00:00+09:00",
                "evidence_ref": "operator:local-workflow-check",
            },
        )
        self.assertIsNotNone(binding)
        handoff["executor_local_workflow"] = binding
        handoff["codex_invocation"]["dispatch_text_template"] = "$ultrawork {message}"

        errors = validate_coding_executor_handoff(handoff)

        self.assertTrue(any("executor_capability_snapshot" in error for error in errors), errors)

    def test_executor_local_workflow_rejects_truthy_non_booleans(self) -> None:
        cases = (
            ("codex", "executor_handoff", True, validate_coding_executor_handoff),
            ("omx-runtime", "runtime_handoff", False, validate_coding_runtime_handoff),
        )
        mutations = (
            ("handoff_dispatchable", 1),
            ("candidate_invocation_dispatchable", "false"),
        )

        for profile, handoff_key, parent_dispatchable, validator in cases:
            for field, forged_value in mutations:
                with self.subTest(profile=profile, field=field):
                    handoff = build_coding_delegation_payload(
                        "$ultrawork complete the goal",
                        executor_target=profile,
                    )[handoff_key]
                    binding = build_executor_local_workflow(
                        profile=profile,
                        routed_workflow="ultrawork",
                        parent_handoff_dispatchable=parent_dispatchable,
                    )
                    self.assertIsNotNone(binding)
                    binding["dispatchability"][field] = forged_value
                    handoff["executor_local_workflow"] = binding

                    errors = json.dumps(validator(handoff))

                    self.assertIn(f"executor_local_workflow.dispatchability.{field}", errors)

    def test_descriptor_only_runtime_profiles_allow_no_executable_templates(self) -> None:
        for profile in ("pi-family-runtime", "omc-runtime"):
            with self.subTest(profile=profile):
                handoff = build_coding_delegation_payload(
                    "$ultrawork complete the goal",
                    executor_target=profile,
                )["runtime_handoff"]

                self.assertEqual(handoff["runtime_templates"], [])
                self.assertEqual(validate_coding_runtime_handoff(handoff), [])

        for profile in ("hermes", "omx-runtime"):
            with self.subTest(profile=profile):
                handoff = build_coding_delegation_payload(
                    "$ultrawork complete the goal",
                    executor_target=profile,
                )["runtime_handoff"]
                handoff["runtime_templates"] = []

                self.assertIn(
                    "runtime_templates",
                    json.dumps(validate_coding_runtime_handoff(handoff)),
                )

    def test_new_run_id_is_stable_and_slugged(self) -> None:
        now = datetime(2026, 6, 4, 12, 1, 2, tzinfo=timezone.utc)

        self.assertEqual(new_run_id(now, "Coding Handling!"), "20260604T120102000000Z-coding-handling")

    def test_create_run_writes_run_events_and_state(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})

            run_dir = paths.runtime_runs_dir / run["run_id"]
            self.assertTrue((run_dir / "run.json").exists())
            self.assertTrue((run_dir / "events.jsonl").exists())
            self.assertTrue((run_dir / "evidence").is_dir())
            self.assertEqual(json.loads(paths.runtime_state_path.read_text(encoding="utf-8"))["last_run_id"], run["run_id"])
            self.assertEqual(list_runs(paths)[0]["run_id"], run["run_id"])
            self.assertEqual(validate_run_record(run), [])

    def test_create_prepared_coding_delegation_run_has_explicit_boundary(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling", "trigger": "coding:discord:delegate"},
            )

            self.assertEqual(run["status"], "prepared")
            self.assertEqual(run["artifact_kind"], "prepared_coding_delegation")
            self.assertEqual(run["phase"], "prepared")
            self.assertEqual(run["observation_status"], "prepared_not_observed")
            self.assertEqual(validate_run_record(run), [])
            shown = show_run(paths, run["run_id"])
            self.assertTrue(shown["lifecycle"]["prepared_handoff"])
            self.assertEqual(shown["lifecycle"]["observation_status"], "prepared_not_observed")
            self.assertEqual(shown["lifecycle"]["latest_event"]["event"], "prepared_handoff_created")

    def test_create_run_does_not_collide_for_rapid_same_harness_records(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            first = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            second = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})

            self.assertNotEqual(first["run_id"], second["run_id"])
            self.assertEqual(len(list_runs(paths)), 2)

    def test_show_and_export_report_malformed_jsonl_without_crashing(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            events_path = paths.runtime_runs_dir / run["run_id"] / "events.jsonl"
            with events_path.open("a", encoding="utf-8") as handle:
                handle.write("{not json\n")

            shown = show_run(paths, run["run_id"])
            exported = export_runtime(paths, redacted=False)
            validation = validate_runtime(paths, run["run_id"])

            self.assertIn("event_errors", shown)
            self.assertTrue(any("Expecting property name" in error for error in shown["event_errors"]))
            self.assertEqual(exported["runs"][0]["event_errors"], shown["event_errors"])
            self.assertFalse(validation["ok"])
            self.assertTrue(any("Expecting property name" in error for error in validation["runs"][0]["errors"]))

    def _run_with_journal_history(self, paths, count: int) -> dict[str, object]:
        run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
        for index in range(count):
            append_journal_observation(
                paths,
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "run_id": run["run_id"],
                    "event": "executor_dispatch" if index == 0 else "runtime_start",
                    "status": "observed",
                    "summary": f"observation {index}",
                },
            )
        return run

    def test_show_run_tail_bounds_history_and_reports_totals(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = self._run_with_journal_history(paths, 25)

            shown = show_run(paths, run["run_id"])

            self.assertEqual(len(shown["journal_events"]), DEFAULT_RUN_HISTORY_LIMIT)
            self.assertTrue(shown["history"]["truncated"])
            self.assertEqual(shown["history"]["limit"], DEFAULT_RUN_HISTORY_LIMIT)
            self.assertEqual(shown["history"]["journal_events"], {"total": 25, "shown": 20, "omitted": 5})
            self.assertEqual(shown["journal_events"][-1]["summary"], "observation 24")
            self.assertTrue(shown["history"]["full_history_command"].endswith("--full"))
            self.assertIn("journal", shown["history"]["full_history_artifacts"]["journal_events"])

    def test_show_run_repeated_calls_cost_the_same_bounded_output(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = self._run_with_journal_history(paths, 40)
            first = len(json.dumps(show_run(paths, run["run_id"]), sort_keys=True))

            for index in range(40):
                append_journal_observation(
                    paths,
                    {
                        "target_type": "run",
                        "target_id": run["run_id"],
                        "run_id": run["run_id"],
                        "event": "runtime_start",
                        "status": "observed",
                        "summary": f"later observation {index}",
                    },
                )
            second_shown = show_run(paths, run["run_id"])

            self.assertEqual(second_shown["history"]["journal_events"]["total"], 80)
            self.assertEqual(len(second_shown["journal_events"]), DEFAULT_RUN_HISTORY_LIMIT)
            # Doubling history must not double emitted context.
            self.assertLess(len(json.dumps(second_shown, sort_keys=True)), first * 2)

    def test_show_run_full_history_is_available_through_explicit_opt_out(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = self._run_with_journal_history(paths, 25)

            shown = show_run(paths, run["run_id"], history_limit=None)

            self.assertEqual(len(shown["journal_events"]), 25)
            self.assertFalse(shown["history"]["truncated"])
            self.assertIsNone(shown["history"]["limit"])

    def test_bounded_show_run_never_changes_lifecycle_conclusions(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = self._run_with_journal_history(paths, 40)

            bounded = show_run(paths, run["run_id"])
            unbounded = show_run(paths, run["run_id"], history_limit=None)

            # The dispatch observation is older than the emitted tail; the
            # lifecycle projection must still see it.
            self.assertIn("executor_dispatch_observed", [event["event"] for event in unbounded["journal_events"]])
            self.assertNotIn("executor_dispatch_observed", [event["event"] for event in bounded["journal_events"]])
            self.assertTrue(bounded["lifecycle"]["prompt_dispatched"])
            self.assertEqual(bounded["lifecycle"], unbounded["lifecycle"])
            self.assertEqual(bounded["lifecycle"]["journal_event_count"], 40)

    def test_summary_surfaces_keep_reading_full_history(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = self._run_with_journal_history(paths, 40)

            exported = export_runtime(paths, redacted=False)

            exported_run = next(
                entry for entry in exported["runs"] if entry["run"]["run_id"] == run["run_id"]
            )
            self.assertEqual(len(exported_run["journal_events"]), 40)
            self.assertFalse(exported_run["history"]["truncated"])

    def test_runtime_listing_and_summary_export_can_be_bounded(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            runs = [
                create_run(paths, {"run_id": "20260604T000001000000Z-one", "skill": "oh-my-hermes", "harness": "coding-handling"}),
                create_run(paths, {"run_id": "20260604T000002000000Z-two", "skill": "oh-my-hermes", "harness": "coding-handling"}),
                create_run(paths, {"run_id": "20260604T000003000000Z-three", "skill": "oh-my-hermes", "harness": "coding-handling"}),
            ]

            self.assertEqual([run["run_id"] for run in list_runs(paths, limit=2)], [runs[1]["run_id"], runs[2]["run_id"]])

            exported = export_runtime(paths, redacted=False, limit=1, full=False)

            self.assertEqual(exported["export"]["limit"], 1)
            self.assertFalse(exported["export"]["full"])
            self.assertEqual([run["run_id"] for run in exported["runs"]], [runs[2]["run_id"]])
            self.assertNotIn("events", exported["runs"][0])

    @requires_posix_permissions
    def test_runtime_artifacts_are_private_even_with_permissive_umask(self) -> None:
        with TemporaryDirectory() as tmp:
            old_umask = os.umask(0o022)
            try:
                paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
                run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            finally:
                os.umask(old_umask)

            run_dir = paths.runtime_runs_dir / run["run_id"]
            self.assertEqual(stat.S_IMODE(paths.runtime_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(run_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((run_dir / "run.json").stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((run_dir / "events.jsonl").stat().st_mode), 0o600)

    def test_write_delegation_preserves_observed_boundary(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "critic", "status": "completed"})

            delegation = write_delegation(
                paths.runtime_runs_dir / run["run_id"],
                {"requested": True, "observed": False, "result": "not_observed", "evidence_refs": ["run.json"]},
            )

            self.assertTrue(delegation["requested"])
            self.assertFalse(delegation["observed"])
            shown = show_run(paths, run["run_id"])
            self.assertEqual(shown["delegation"]["result"], "not_observed")

    def test_write_delegation_rejects_contradictory_observation(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "critic", "status": "completed"})

            with self.assertRaises(ValueError):
                write_delegation(paths.runtime_runs_dir / run["run_id"], {"observed": True, "result": "not_observed"})
            with self.assertRaises(ValueError):
                write_delegation(paths.runtime_runs_dir / run["run_id"], {"observed": False, "result": "completed"})

    def test_write_wrapper_contract_records_observed_boundaries(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})

            wrapper = write_wrapper_contract(
                paths.runtime_runs_dir / run["run_id"],
                {
                    "prompt_dispatched": True,
                    "hermes_response_observed": True,
                    "verification_observed": False,
                    "completion_status": "blocked",
                    "unobserved_gaps": ["separate specialist lane not exposed"],
                },
            )

            self.assertTrue(wrapper["prompt_dispatched"])
            self.assertFalse(wrapper["verification_observed"])
            shown = show_run(paths, run["run_id"])
            self.assertEqual(shown["wrapper"]["completion_status"], "blocked")
            self.assertIn("wrapper_contract_recorded", {event["event"] for event in shown["events"]})

    def test_write_routing_decision_records_pre_dispatch_metadata(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "ai-slop-cleaner", "harness": "coding-handling", "status": "started"})
            message = "Research current install friction, make a reviewed plan, implement with Codex, and run code review."
            decision = route_chat_message(message, source="discord")

            routing = write_routing_decision(
                paths.runtime_runs_dir / run["run_id"],
                routing_record_payload(decision, message, source_event_id="m1"),
            )

            self.assertEqual(routing["selected_skill"], "ultrawork")
            self.assertEqual(routing["source_event_id"], "m1")
            self.assertEqual(routing["workflow_route_plan"]["schema_version"], "workflow_route_plan/v1")
            # The persisted plan records the canonical public labels (#1249);
            # `selected_skill` above stays the catalog key the router resolved.
            self.assertEqual(
                [(step["stage"], step["skill"]) for step in routing["workflow_route_plan"]["steps"]],
                [
                    ("research", "ulw-research"),
                    ("plan", "ulw-plan"),
                    ("deliver", "ulw-work"),
                    ("review", "code-review"),
                ],
            )
            self.assertNotIn(message, json.dumps(routing["workflow_route_plan"]))
            self.assertTrue(validate_runtime(paths, run["run_id"])["ok"])
            shown = show_run(paths, run["run_id"])
            self.assertEqual(shown["routing"]["action"], "dispatch")
            self.assertIn("routing_decision_recorded", {event["event"] for event in shown["events"]})

    def test_write_routing_decision_sanitizes_full_route_decision(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "ai-slop-cleaner", "harness": "coding-handling", "status": "started"})
            secret_message = "risky refactor with private-token-123"

            routing = write_routing_decision(
                paths.runtime_runs_dir / run["run_id"],
                route_chat_message(secret_message, source="discord"),
            )

            serialized = json.dumps(routing)
            self.assertNotIn(secret_message, serialized)
            self.assertNotIn("suggested_prompt", serialized)
            self.assertEqual(
                set(routing["recommendations"][0]),
                {"skill", "score", "confidence", "matched", "reasoning_demand"},
            )
            self.assertIn(routing["recommendations"][0]["reasoning_demand"], {"light", "standard", "heavy"})
            legacy_routing = deepcopy(routing)
            legacy_routing["recommendations"][0].pop("reasoning_demand")
            self.assertEqual(validate_routing_record(legacy_routing), [])

    def test_a_recorded_direct_answer_keeps_its_reason_code(self) -> None:
        # `route_decision` carries the fallback's `reason_code`; the record's
        # key whitelist has to admit it or the run stops validating.
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            message = "thanks!"

            routing = write_routing_decision(
                paths.runtime_runs_dir / run["run_id"],
                routing_record_payload(route_chat_message(message, source="discord"), message),
            )

            self.assertEqual(routing["route_decision"]["reason_code"], "direct_answer")
            self.assertEqual(validate_routing_record(routing), [])
            self.assertTrue(validate_runtime(paths, run["run_id"])["ok"])

    def test_write_coding_delegation_sanitizes_full_payload(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "ai-slop-cleaner", "harness": "coding-handling", "status": "started"})
            secret_message = "risky refactor with private-token-123"
            payload = build_coding_delegation_payload(
                secret_message,
                source="discord",
                include_message=True,
                source_metadata={"source_event_id": "m1", "unsupported": "drop-me"},
            )
            payload["suggested_prompt"] = "do not store"

            coding_delegation = write_coding_delegation(paths.runtime_runs_dir / run["run_id"], payload)

            serialized = json.dumps(coding_delegation)
            self.assertNotIn(secret_message, serialized)
            self.assertNotIn("delegation_prompt", serialized)
            self.assertNotIn("suggested_prompt", serialized)
            self.assertNotIn("drop-me", serialized)
            self.assertEqual(coding_delegation["message_length"], len(secret_message))
            self.assertEqual(coding_delegation["source_metadata"], {"source_event_id": "m1"})
            self.assertEqual(
                set(coding_delegation["recommendation_evidence"][0]),
                {"skill", "score", "confidence", "matched", "reasoning_demand"},
            )
            self.assertIn(
                coding_delegation["recommendation_evidence"][0]["reasoning_demand"],
                {"light", "standard", "heavy"},
            )
            legacy_delegation = deepcopy(coding_delegation)
            legacy_delegation["recommendation_evidence"][0].pop("reasoning_demand")
            self.assertEqual(validate_coding_delegation_record(legacy_delegation), [])
            self.assertEqual(coding_delegation["harness_quality"]["schema_version"], "harness_quality/v1")
            self.assertEqual(coding_delegation["harness_quality"]["harness"], "coding-handling")
            self.assertIn("coding_delegation_prepared", coding_delegation["harness_quality"]["evidence_ladder"])
            self.assertEqual(
                coding_delegation["harness_quality"]["wrapper_actions"],
                ["show_prompt_handoff", "copy_prompt_handoff", "choose_executor", "show_status"],
            )
            self.assertTrue(coding_delegation["acceptance_criteria"])
            self.assertTrue(coding_delegation["verification"])
            self.assertTrue(validate_runtime(paths, run["run_id"])["ok"])

    def test_write_coding_delegation_preserves_prompting_contract_across_profiles(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            cases = (
                ("codex", "executor_handoff"),
                ("claude-code", "prompt_handoff"),
                ("hermes", "runtime_handoff"),
                ("omx-runtime", "runtime_handoff"),
            )
            message = "Safely refactor src/example.py and add focused tests."

            for executor, handoff_key in cases:
                with self.subTest(executor=executor):
                    run = create_run(
                        paths,
                        {
                            "skill": "safe-feature-change",
                            "harness": "coding-handling",
                            "status": "started",
                        },
                    )
                    payload = build_coding_delegation_payload(
                        message,
                        executor_target=executor,
                    )

                    record = write_coding_delegation(
                        paths.runtime_runs_dir / run["run_id"],
                        coding_delegation_record_payload(payload, message),
                    )

                    prompting_contract = record[handoff_key]["executor_prompting_contract"]
                    self.assertEqual(prompting_contract["profile"], executor)
                    self.assertEqual(prompting_contract["strategy"], "risk_aware_change")
                    self.assertEqual(prompting_contract["status"], "prepared_not_observed")
                    self.assertIn(
                        "{required_action}",
                        prompting_contract["steering_delta_template"],
                    )

    def test_validate_coding_delegation_rejects_top_level_raw_prompt(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            record = write_coding_delegation(
                paths.runtime_runs_dir / run["run_id"],
                build_coding_delegation_payload("risky refactor", source="discord", executor_target="codex", include_message=True),
            )
            record["message"] = "risky refactor"

            errors = validate_coding_delegation_record(record)

            self.assertTrue(any("unsupported keys" in error and "message" in error for error in errors))

    def test_v1_handoff_validators_accept_legacy_records_without_new_optional_contracts(self) -> None:
        executor = build_coding_delegation_payload("risky refactor", executor_target="codex")["executor_handoff"]
        prompt = build_coding_delegation_payload("risky refactor", executor_target="claude-code")["prompt_handoff"]
        runtime = build_coding_delegation_payload("risky refactor", executor_target="omx-runtime")["runtime_handoff"]

        for handoff, validator in (
            (executor, validate_coding_executor_handoff),
            (prompt, validate_coding_prompt_handoff),
            (runtime, validate_coding_runtime_handoff),
        ):
            legacy = deepcopy(handoff)
            del legacy["executor_local_capability_strategy"]
            del legacy["executor_capability_snapshot"]
            del legacy["task_prompt_contract"]
            del legacy["executor_prompting_contract"]
            if "local_capability_report_contract" in legacy:
                del legacy["local_capability_report_contract"]
            if "session_observation_contract" in legacy:
                del legacy["session_observation_contract"]

            self.assertEqual(validator(legacy), [])

    def test_v1_handoff_validators_reject_invalid_capability_snapshots_when_present(self) -> None:
        executor = build_coding_delegation_payload("risky refactor", executor_target="codex")["executor_handoff"]
        prompt = build_coding_delegation_payload("risky refactor", executor_target="claude-code")["prompt_handoff"]
        runtime = build_coding_delegation_payload("risky refactor", executor_target="omx-runtime")["runtime_handoff"]

        for handoff, validator in (
            (executor, validate_coding_executor_handoff),
            (prompt, validate_coding_prompt_handoff),
            (runtime, validate_coding_runtime_handoff),
        ):
            invalid_shape = deepcopy(handoff)
            invalid_shape["executor_capability_snapshot"] = None
            self.assertIn("executor_capability_snapshot must be an object", json.dumps(validator(invalid_shape)))

            mismatched_executor = deepcopy(handoff)
            mismatched_executor["executor_capability_snapshot"]["executor"] = "wrong-profile"
            self.assertIn("executor must match selected executor profile", json.dumps(validator(mismatched_executor)))

            unobserved_claim = deepcopy(handoff)
            unobserved_claim["executor_capability_snapshot"]["capabilities"]["parallel_agents"] = {
                "status": "host_observed"
            }
            self.assertIn("host_observed capability requires", json.dumps(validator(unobserved_claim)))

    def test_write_coding_delegation_preserves_legacy_executor_handoff_without_local_capability_strategy(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            payload = build_coding_delegation_payload(
                "risky refactor",
                source="discord",
                executor_target="codex",
                include_message=True,
            )
            del payload["executor_handoff"]["executor_local_capability_strategy"]

            record = write_coding_delegation(paths.runtime_runs_dir / run["run_id"], payload)

            self.assertNotIn("executor_local_capability_strategy", record["executor_handoff"])
            self.assertEqual(validate_coding_delegation_record(record), [])
            self.assertTrue(validate_runtime(paths, run["run_id"])["ok"])

    def test_v1_handoff_validators_still_reject_invalid_local_capability_strategy_when_present(self) -> None:
        executor = build_coding_delegation_payload("risky refactor", executor_target="codex")["executor_handoff"]
        prompt = build_coding_delegation_payload("risky refactor", executor_target="claude-code")["prompt_handoff"]
        runtime = build_coding_delegation_payload("risky refactor", executor_target="omx-runtime")["runtime_handoff"]

        for handoff, validator in (
            (executor, validate_coding_executor_handoff),
            (prompt, validate_coding_prompt_handoff),
            (runtime, validate_coding_runtime_handoff),
        ):
            non_object = deepcopy(handoff)
            non_object["executor_local_capability_strategy"] = None
            self.assertIn("executor_local_capability_strategy must be an object", json.dumps(validator(non_object)))

            invalid_schema = deepcopy(handoff)
            invalid_schema["executor_local_capability_strategy"]["schema_version"] = "executor_local_capability_strategy/v0"
            self.assertIn("executor_local_capability_strategy schema_version is invalid", json.dumps(validator(invalid_schema)))

            invalid_boundary = deepcopy(handoff)
            invalid_boundary["executor_local_capability_strategy"]["claim_boundary"] = "Use local capability output as evidence."
            self.assertIn(
                "executor_local_capability_strategy claim_boundary must preserve evidence boundary",
                json.dumps(validator(invalid_boundary)),
            )

    def test_v1_handoff_validators_reject_invalid_local_capability_report_contract_when_present(self) -> None:
        executor = build_coding_delegation_payload("risky refactor", executor_target="codex")["executor_handoff"]
        prompt = build_coding_delegation_payload("risky refactor", executor_target="claude-code")["prompt_handoff"]
        runtime = build_coding_delegation_payload("risky refactor", executor_target="omx-runtime")["runtime_handoff"]

        for handoff, validator in (
            (executor, validate_coding_executor_handoff),
            (prompt, validate_coding_prompt_handoff),
            (runtime, validate_coding_runtime_handoff),
        ):
            non_object = deepcopy(handoff)
            non_object["local_capability_report_contract"] = None
            self.assertIn("local_capability_report_contract must be an object", json.dumps(validator(non_object)))

            invalid_schema = deepcopy(handoff)
            invalid_schema["local_capability_report_contract"]["schema_version"] = "executor_local_capability_report_contract/v0"
            self.assertIn("local_capability_report_contract schema_version is invalid", json.dumps(validator(invalid_schema)))

            missing_usage = deepcopy(handoff)
            missing_usage["local_capability_report_contract"]["required_fields"].remove("local_capabilities_used")
            self.assertIn("required_fields must include required values", json.dumps(validator(missing_usage)))

            invalid_boundary = deepcopy(handoff)
            invalid_boundary["local_capability_report_contract"]["claim_boundary"] = "Use reported capabilities as proof."
            self.assertIn(
                "local_capability_report_contract claim_boundary must preserve prepared-only evidence boundary",
                json.dumps(validator(invalid_boundary)),
            )

    def test_coding_handoff_contract_validators_accept_prompt_and_codex_observation_contracts(self) -> None:
        executor = build_coding_delegation_payload("risky refactor", executor_target="codex")["executor_handoff"]
        prompt = build_coding_delegation_payload("risky refactor", executor_target="claude-code")["prompt_handoff"]
        generic_prompt = build_coding_delegation_payload("risky refactor", executor_target="generic")["prompt_handoff"]
        runtime = build_coding_delegation_payload("risky refactor", executor_target="omx-runtime")["runtime_handoff"]

        self.assertEqual(validate_coding_executor_handoff(executor), [])
        self.assertEqual(validate_coding_prompt_handoff(prompt), [])
        self.assertEqual(validate_coding_prompt_handoff(generic_prompt), [])
        self.assertEqual(validate_coding_runtime_handoff(runtime), [])
        self.assertEqual(executor["task_prompt_contract"]["required_sections"], ["Goal", "Do", "Don't", "Expected result", "Test"])
        self.assertEqual(executor["executor_prompting_contract"]["profile"], "codex")
        self.assertEqual(prompt["executor_prompting_contract"]["profile"], "claude-code")
        self.assertEqual(runtime["executor_prompting_contract"]["profile"], "omx-runtime")
        self.assertIn("Known context", executor["executor_prompting_contract"]["required_sections"])
        self.assertIn("{required_action}", executor["executor_prompting_contract"]["steering_delta_template"])
        self.assertEqual(prompt["task_prompt_contract"]["profile"], "claude-code")
        self.assertEqual(runtime["task_prompt_contract"]["profile"], "omx-runtime")
        self.assertEqual(executor["local_capability_report_contract"]["profile"], "codex")
        self.assertEqual(prompt["local_capability_report_contract"]["profile"], "claude-code")
        self.assertEqual(generic_prompt["local_capability_report_contract"]["profile"], "generic")
        self.assertEqual(runtime["local_capability_report_contract"]["profile"], "omx-runtime")
        self.assertIn("local_capabilities_used", runtime["local_capability_report_contract"]["required_fields"])
        self.assertEqual(executor["session_observation_contract"]["completion_statuses"], ["completed"])
        self.assertIn("waitingOnApproval", executor["session_observation_contract"]["blocker_statuses"])
        self.assertIn("waitingOnUserInput", executor["session_observation_contract"]["blocker_statuses"])
        self.assertEqual(prompt["session_observation_contract"]["schema_version"], "claude_code_session_observation_contract/v1")
        self.assertEqual(prompt["session_observation_contract"]["profile"], "claude-code")
        self.assertIn("session_id", prompt["session_observation_contract"]["identity_fields"])
        self.assertIn("tool_use_status", prompt["session_observation_contract"]["status_fields"])
        self.assertNotIn("session_observation_contract", generic_prompt)
        self.assertNotIn("session_observation_contract", runtime)

        missing_section = deepcopy(executor)
        missing_section["task_prompt_contract"]["required_sections"].remove("Test")
        self.assertIn("required_sections must include required sections", json.dumps(validate_coding_executor_handoff(missing_section)))

        missing_prompt_section = deepcopy(executor["executor_prompting_contract"])
        missing_prompt_section["required_sections"].remove("Evidence boundary")
        self.assertIn(
            "required_sections must include required sections",
            json.dumps(validate_executor_prompting_contract(missing_prompt_section, "prompting", expected_profile="codex")),
        )

        mismatched_executor_source = deepcopy(executor)
        mismatched_executor_source["executor_prompting_contract"]["task_source"] = "accepted_plan_artifact"
        self.assertIn(
            "executor_prompting_contract.task_source must match execution_brief.task_source",
            json.dumps(validate_coding_executor_handoff(mismatched_executor_source)),
        )

        mismatched_runtime_source = deepcopy(runtime)
        mismatched_runtime_source["executor_prompting_contract"]["task_source"] = "accepted_plan_artifact"
        self.assertIn(
            "executor_prompting_contract.task_source must match runtime_brief.task_source",
            json.dumps(validate_coding_runtime_handoff(mismatched_runtime_source)),
        )

        leaked_prompt = deepcopy(generic_prompt)
        leaked_prompt["session_observation_contract"] = deepcopy(prompt["session_observation_contract"])
        leaked_prompt_errors = json.dumps(validate_coding_prompt_handoff(leaked_prompt))
        self.assertIn("session_observation_contract is only valid for claude-code", leaked_prompt_errors)

        wrong_claude_contract = deepcopy(prompt)
        wrong_claude_contract["session_observation_contract"] = deepcopy(executor["session_observation_contract"])
        wrong_claude_errors = json.dumps(validate_coding_prompt_handoff(wrong_claude_contract))
        self.assertIn("session_observation_contract schema_version is invalid", wrong_claude_errors)
        self.assertIn("session_observation_contract profile must be claude-code", wrong_claude_errors)

        leaked_runtime = deepcopy(runtime)
        leaked_runtime["session_observation_contract"] = deepcopy(executor["session_observation_contract"])
        leaked_runtime_errors = json.dumps(validate_coding_runtime_handoff(leaked_runtime))
        self.assertIn("unsupported keys", leaked_runtime_errors)
        self.assertIn("must not contain session_observation_contract", leaked_runtime_errors)

        missing_approval_blocker = deepcopy(executor)
        missing_approval_blocker["session_observation_contract"]["blocker_statuses"].remove("waitingOnApproval")
        self.assertIn("blocker_statuses must include required values", json.dumps(validate_coding_executor_handoff(missing_approval_blocker)))

        truncated_final = deepcopy(executor)
        truncated_final["session_observation_contract"]["final_answer_rule"] = "Use any preview text."
        self.assertIn("final_answer_rule must reject truncated previews", json.dumps(validate_coding_executor_handoff(truncated_final)))

    def test_validate_runtime_accepts_legacy_executor_handoff_without_local_capability_strategy(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            payload = build_coding_delegation_payload("risky refactor", source="discord", executor_target="codex")
            record = write_coding_delegation(
                run_dir,
                coding_delegation_record_payload(payload, "risky refactor"),
            )
            del record["executor_handoff"]["executor_local_capability_strategy"]
            (run_dir / "coding_delegation.json").write_text(json.dumps(record, sort_keys=True), encoding="utf-8")

            result = validate_runtime(paths, run["run_id"])

            self.assertTrue(result["ok"], result)
            self.assertEqual(summarize_delegated_coding_status(paths, run["run_id"])["prepared"]["status"], "prepared_not_observed")

    def test_validate_runtime_handoff_requires_boundary_evidence_contract(self) -> None:
        handoff = build_coding_delegation_payload("risky refactor", executor_target="omx-runtime")["runtime_handoff"]

        self.assertEqual(validate_coding_runtime_handoff(handoff), [])
        self.assertEqual(validate_isolation_plan(handoff["isolation_plan"], "isolation"), [])
        self.assertEqual(handoff["isolation_plan"]["strategy"], "worktree_recommended")
        self.assertIn("runtime_templates", handoff)
        self.assertIn("$ultrawork {message}", {template["command_template"] for template in handoff["runtime_templates"]})
        self.assertEqual(handoff["observation_contract"]["record_schema"], "runtime_observation/v1")
        self.assertIn("worker_result", handoff["observation_contract"]["status_ladder"])

        missing_key = deepcopy(handoff)
        del missing_key["evidence_contract"]["prepared_is_not"]
        self.assertIn("missing keys", json.dumps(validate_coding_runtime_handoff(missing_key)))

        unknown_key = deepcopy(handoff)
        unknown_key["evidence_contract"]["anything"] = ["runtime_start"]
        self.assertIn("unsupported keys", json.dumps(validate_coding_runtime_handoff(unknown_key)))

        empty_boundary = deepcopy(handoff)
        empty_boundary["evidence_contract"]["prepared_is_not"] = []
        self.assertIn("must not be empty", json.dumps(validate_coding_runtime_handoff(empty_boundary)))

        missing_required_boundary = deepcopy(handoff)
        missing_required_boundary["evidence_contract"]["observed_required_for"].remove("worker_dispatch")
        self.assertIn("must include required boundaries", json.dumps(validate_coding_runtime_handoff(missing_required_boundary)))

        missing_worktree_action = deepcopy(handoff["isolation_plan"])
        missing_worktree_action["wrapper_actions"].remove("prepare_worktree")
        self.assertIn("prepare_worktree", json.dumps(validate_isolation_plan(missing_worktree_action, "isolation")))

    def test_validate_hermes_team_path_requires_full_public_contract(self) -> None:
        handoff = build_coding_delegation_payload("coordinate a safe coding team", executor_target="hermes")["runtime_handoff"]

        self.assertEqual(validate_coding_runtime_handoff(handoff), [])
        self.assertEqual(handoff["hermes_coding_harness"]["schema_version"], "hermes_coding_harness/v1")
        self.assertEqual(
            [stage["id"] for stage in handoff["hermes_coding_harness"]["workflow_graph"]],
            ["intake", "scope", "plan", "workspace", "build", "verify", "review", "docs_sync", "pr_prep", "handover"],
        )
        self.assertEqual(
            [lane["id"] for lane in handoff["hermes_coding_harness"]["lanes"]],
            ["builder_lane", "verifier_lane", "reviewer_lane", "docs_lane", "pr_lane"],
        )
        self.assertIn("read-only projection", handoff["hermes_coding_harness"]["claim_boundary"])

        missing_harness_stage = deepcopy(handoff)
        missing_harness_stage["hermes_coding_harness"]["workflow_graph"] = [
            stage
            for stage in missing_harness_stage["hermes_coding_harness"]["workflow_graph"]
            if stage["id"] != "pr_prep"
        ]
        self.assertIn("canonical ordered stages", json.dumps(validate_coding_runtime_handoff(missing_harness_stage)))

        missing_harness_lane = deepcopy(handoff)
        missing_harness_lane["hermes_coding_harness"]["lanes"] = [
            lane
            for lane in missing_harness_lane["hermes_coding_harness"]["lanes"]
            if lane["id"] != "reviewer_lane"
        ]
        self.assertIn("builder/verifier/reviewer/docs/pr lanes", json.dumps(validate_coding_runtime_handoff(missing_harness_lane)))

        missing_durable_goal = deepcopy(handoff)
        missing_durable_goal["hermes_coding_team_path"]["start_modes"] = [
            mode
            for mode in missing_durable_goal["hermes_coding_team_path"]["start_modes"]
            if mode["id"] != "durable_goal"
        ]
        self.assertIn("durable_goal", json.dumps(validate_coding_runtime_handoff(missing_durable_goal)))

        for event_type in RUNTIME_OBSERVATION_EVENTS:
            missing_event = deepcopy(handoff)
            missing_event["hermes_coding_team_path"]["status_ladder"] = [
                event
                for event in missing_event["hermes_coding_team_path"]["status_ladder"]
                if event != event_type
            ]
            self.assertIn(
                "full Hermes coding team ladder",
                json.dumps(validate_coding_runtime_handoff(missing_event)),
                event_type,
            )

        invalid_start_event = deepcopy(handoff)
        invalid_start_event["hermes_coding_team_path"]["start_modes"][0]["first_observed_event"] = "not_a_runtime_event"
        self.assertIn(
            "first_observed_event is unsupported",
            json.dumps(validate_coding_runtime_handoff(invalid_start_event)),
        )

        invalid_action = deepcopy(handoff)
        invalid_action["hermes_coding_team_path"]["wrapper_actions"] = ["claim_done_without_evidence"]
        self.assertIn(
            "wrapper_actions must match the Hermes coding team action contract",
            json.dumps(validate_coding_runtime_handoff(invalid_action)),
        )

    def test_runtime_observation_records_status_ladder_without_claiming_missing_steps(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            run_dir = paths.runtime_runs_dir / run["run_id"]

            observation = write_runtime_observation(
                run_dir,
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "runtime_profile": "omx-runtime",
                    "event_type": "runtime_start",
                    "status": "observed",
                    "participants": ["leader"],
                    "summary": "operator started the selected runtime",
                },
            )

            self.assertEqual(validate_runtime_observation_record(observation), [])
            shown = show_run(paths, run["run_id"])
            self.assertEqual(shown["runtime_observations"][0]["event_type"], "runtime_start")
            summary = summarize_runtime_observation_status(shown["runtime_observations"])
            self.assertEqual(summary["observed_events"], ["runtime_start"])
            self.assertEqual(summary["next_action"], "record_runtime_observation:worktree_creation")
            self.assertIn("worktree_creation", summary["missing_events"])

            blocked_worktree = write_runtime_observation(
                run_dir,
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "runtime_profile": "omx-runtime",
                    "event_type": "worktree_creation",
                    "status": "blocked",
                    "summary": "worktree creation blocked before allocation",
                },
            )
            self.assertEqual(blocked_worktree["status"], "blocked")

            with self.assertRaises(ValueError):
                write_runtime_observation(
                    run_dir,
                    {
                        "target_type": "run",
                        "target_id": run["run_id"],
                        "runtime_profile": "omx-runtime",
                        "event_type": "worktree_creation",
                        "status": "observed",
                        "summary": "missing worktree ref",
                    },
                )

            all_not_observed = [
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "runtime_profile": "omx-runtime",
                    "event_type": event_type,
                    "status": "not_observed",
                    "summary": "",
                }
                for event_type in RUNTIME_OBSERVATION_EVENTS
            ]
            not_observed_summary = summarize_runtime_observation_status(all_not_observed)
            self.assertEqual(not_observed_summary["observed_events"], [])
            self.assertEqual(not_observed_summary["next_action"], "record_runtime_observation:runtime_start")
            self.assertIn("runtime_start", not_observed_summary["unsatisfied_events"])

    def test_journal_events_project_run_lifecycle_without_legacy_observation_file(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            message = "implement safe runtime feature in src/omh/runtime/artifacts.py without overclaiming"
            payload = build_coding_delegation_payload(
                message,
                source="discord",
                executor_target="codex",
            )
            write_coding_delegation(
                run_dir,
                coding_delegation_record_payload(payload, message),
            )

            append_journal_observation(
                paths,
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "run_id": run["run_id"],
                    "event": "executor_dispatch",
                    "status": "observed",
                    "summary": "wrapper dispatched the accepted handoff",
                    "evidence_refs": ["executor-session.json"],
                },
            )
            append_journal_observation(
                paths,
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "run_id": run["run_id"],
                    "event": "executor_result",
                    "status": "observed",
                    "summary": "executor reported completion",
                    "evidence_refs": ["executor-result.json"],
                },
            )

            shown = show_run(paths, run["run_id"])
            status = summarize_delegated_coding_status(paths, run["run_id"])
            exported = export_runtime(paths, redacted=False, run_id=run["run_id"])

            self.assertFalse((run_dir / "runtime_observations.jsonl").exists())
            self.assertEqual(shown["lifecycle"]["journal_event_count"], 3)
            self.assertTrue(shown["lifecycle"]["prompt_dispatched"])
            self.assertTrue(shown["lifecycle"]["execution_observed"])
            self.assertEqual(shown["lifecycle"]["observation_status"], "execution_observed")
            self.assertEqual(shown["lifecycle"]["latest_event"]["event"], "executor_result_observed")
            self.assertTrue(status["execution"]["observed"])
            self.assertTrue(status["wrapper"]["prompt_dispatched"])
            self.assertEqual(exported["export"]["journal_event_count"], 3)
            self.assertEqual({event["run_id"] for event in exported["journal"]["events"]}, {run["run_id"]})
            self.assertTrue(validate_runtime(paths, run["run_id"])["ok"])

    def test_delegated_status_uses_journal_lifecycle_for_runtime_observation_projection(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {
                    "skill": "coding",
                    "harness": "delegate",
                    "trigger": "test",
                    "privacy": "metadata_only",
                    "inputs_summary": "prepared handoff",
                    "outputs_summary": "prepared",
                    "verification_summary": "prepared_not_observed",
                },
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            message = "implement safe runtime feature in src/omh/runtime/artifacts.py without overclaiming"
            payload = build_coding_delegation_payload(message, source="discord", executor_target="codex")
            write_coding_delegation(run_dir, coding_delegation_record_payload(payload, message))

            for event, summary in (
                ("executor_dispatch", "wrapper dispatched the handoff"),
                ("executor_result", "executor reported completion"),
                ("verification", "verification passed"),
            ):
                append_journal_observation(
                    paths,
                    {
                        "target_type": "run",
                        "target_id": run["run_id"],
                        "run_id": run["run_id"],
                        "event": event,
                        "status": "observed",
                        "summary": summary,
                    },
                )

            status = summarize_delegated_coding_status(paths, run["run_id"])

            self.assertEqual(status["next_action"], "record_review_evidence")
            self.assertEqual(status["runtime_observation"]["source"], "lifecycle_projection")
            self.assertEqual(status["runtime_observation"]["next_action"], "record_review_evidence")
            self.assertEqual(
                status["runtime_observation"]["observed_events"],
                ["worker_dispatch", "worker_result", "verification"],
            )
            self.assertNotIn("runtime_start", status["runtime_observation"]["missing_events"])

    def test_validate_runtime_rejects_out_of_order_journal_lifecycle_events(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {
                    "skill": "coding",
                    "harness": "delegate",
                    "trigger": "test",
                    "privacy": "metadata_only",
                    "inputs_summary": "prepared handoff",
                    "outputs_summary": "prepared",
                    "verification_summary": "prepared_not_observed",
                },
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            message = "implement safe runtime feature in src/omh/runtime/artifacts.py without overclaiming"
            payload = build_coding_delegation_payload(message, source="discord", executor_target="codex")
            write_coding_delegation(run_dir, coding_delegation_record_payload(payload, message))

            append_journal_observation(
                paths,
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "run_id": run["run_id"],
                    "event": "executor_dispatch",
                    "status": "observed",
                    "summary": "dispatch observed",
                },
            )
            append_journal_observation(
                paths,
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "run_id": run["run_id"],
                    "event": "executor_result",
                    "status": "observed",
                    "summary": "executor result observed",
                },
            )
            with paths.runtime_journal_events_path.open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "schema_version": "omh_observation_event/v1",
                            "event_id": "bad-merge",
                            "target_type": "run",
                            "target_id": run["run_id"],
                            "run_id": run["run_id"],
                            "workflow": "coding",
                            "harness": "delegate",
                            "phase": "prepared",
                            "event": "merge_observed",
                            "status": "observed",
                            "observed_at": "2026-06-24T00:00:00Z",
                            "source": "test",
                            "actor": "",
                            "runtime_profile": "hermes",
                            "evidence_refs": [],
                            "summary": "merge without verification",
                            "privacy": "metadata_only",
                        },
                        sort_keys=True,
                    )
                    + "\n"
                )

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            self.assertFalse(result["journal"]["ok"])
            errors = "\n".join(result["journal"]["errors"])
            self.assertIn("merge_observed requires verification_result_observed", errors)

    def test_validate_runtime_rejects_malformed_journal_records(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            message = "implement safe runtime feature in src/omh/runtime/artifacts.py without overclaiming"
            payload = build_coding_delegation_payload(
                message,
                source="discord",
                executor_target="codex",
            )
            write_coding_delegation(
                paths.runtime_runs_dir / run["run_id"],
                coding_delegation_record_payload(payload, message),
            )
            with paths.runtime_journal_events_path.open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "schema_version": "omh_observation_event/v1",
                            "event_id": "bad-event",
                            "target_type": "run",
                            "target_id": run["run_id"],
                            "run_id": run["run_id"],
                            "event": "not-supported",
                            "status": "observed",
                            "observed_at": "2026-06-24T00:00:00Z",
                            "privacy": "metadata_only",
                            "evidence_refs": [],
                            "summary": "invalid event",
                        },
                        sort_keys=True,
                    )
                    + "\n"
                )

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            self.assertFalse(result["journal"]["ok"])
            self.assertIn("observation_event event is unsupported", "\n".join(result["journal"]["errors"]))

    def test_validate_runtime_requires_coding_delegation_for_prepared_runs(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            self.assertTrue(any("missing coding_delegation.json" in error for error in result["runs"][0]["errors"]))

    def test_validate_runtime_rejects_runtime_observations_on_plain_runs(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            write_runtime_observation(
                paths.runtime_runs_dir / run["run_id"],
                {
                    "target_type": "run",
                    "target_id": run["run_id"],
                    "runtime_profile": "omx-runtime",
                    "event_type": "runtime_start",
                    "status": "observed",
                    "summary": "manually injected observation",
                },
            )

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            errors = "\n".join(result["runs"][0]["errors"])
            self.assertIn("runtime observations are not valid for a non-runtime coding delegation run", errors)

    def test_validate_runtime_rejects_run_observation_target_mismatch(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            run_dir = paths.runtime_runs_dir / run["run_id"]
            write_runtime_observation(
                run_dir,
                {
                    "target_type": "wrapper_session",
                    "target_id": "not-this-run",
                    "runtime_profile": "omx-runtime",
                    "event_type": "runtime_start",
                    "status": "observed",
                    "summary": "misattached observation",
                },
            )

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            errors = "\n".join(result["runs"][0]["errors"])
            self.assertIn("target_type must match containing target 'run'", errors)
            self.assertIn(f"target_id must match containing target '{run['run_id']}'", errors)

    def test_validate_runtime_rejects_prompt_only_handoff_in_prepared_run(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            payload = build_coding_delegation_payload("risky refactor", source="discord", executor_target="claude-code")
            write_coding_delegation(
                run_dir,
                coding_delegation_record_payload(payload, "risky refactor"),
            )

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            self.assertIn("prompt-only handoff must not be stored as a prepared runtime run", "\n".join(result["runs"][0]["errors"]))

    def test_validate_runtime_rejects_choice_required_payload_in_prepared_run(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            payload = build_coding_delegation_payload("risky refactor", source="discord", executor_target="choose")
            write_coding_delegation(
                run_dir,
                coding_delegation_record_payload(payload, "risky refactor"),
            )

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            errors = "\n".join(result["runs"][0]["errors"])
            self.assertIn("executor choice must not be stored as a prepared runtime run", errors)
            self.assertIn(
                "prepared runtime run rejected because selected_executor_profile None "
                "has no run-backed executor handoff lifecycle",
                errors,
            )
            self.assertIn("selected_executor_profile in (codex)", errors)

    def test_validate_runtime_rejects_raw_top_level_coding_delegation_key(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            write_coding_delegation(
                run_dir,
                build_coding_delegation_payload("risky refactor", source="discord", executor_target="codex", include_message=True),
            )
            artifact_path = run_dir / "coding_delegation.json"
            artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
            artifact["message"] = "risky refactor"
            artifact_path.write_text(json.dumps(artifact), encoding="utf-8")

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            self.assertTrue(any("unsupported keys" in error and "message" in error for error in result["runs"][0]["errors"]))

    def test_validate_runtime_rejects_missing_and_invalid_artifacts(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            good = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})

            self.assertTrue(validate_runtime(paths, good["run_id"])["ok"])

            bad_dir = paths.runtime_runs_dir / "bad-run"
            bad_dir.mkdir(parents=True)
            (bad_dir / "run.json").write_text('{"schema_version": 1, "run_id": "bad-run", "status": "bogus"}', encoding="utf-8")
            (bad_dir / "events.jsonl").write_text('{"schema_version": 1, "timestamp": "now", "event": "x", "level": "bad", "message": ""}\n', encoding="utf-8")

            result = validate_runtime(paths)
            self.assertFalse(result["ok"])
            bad = next(item for item in result["runs"] if item["run_id"] == "bad-run")
            self.assertTrue(any("status is invalid" in error for error in bad["errors"]))
            self.assertTrue(any("event level is invalid" in error for error in bad["errors"]))

    def test_record_validators_remain_available_from_runtime_artifacts(self) -> None:
        delegation_errors = validate_delegation_record(
            {
                "schema_version": 1,
                "requested": True,
                "observed": False,
                "participants": [],
                "evidence_refs": [],
                "result": "completed",
            }
        )
        wrapper_errors = validate_wrapper_record(
            {
                "schema_version": 1,
                "prompt_dispatched": True,
                "hermes_response_observed": False,
                "verification_observed": False,
                "completion_status": "missing",
                "unobserved_gaps": [],
            }
        )
        routing_errors = validate_routing_record({"schema_version": 1, "action": "missing", "recommendations": []})
        coding_errors = validate_coding_delegation_record(
            {
                "schema_version": "coding_delegation/v1",
                "record_type": "coding_delegation",
                "updated_at": "now",
                "source": "discord",
                "action": "missing",
                "intent": "cleanup",
                "recommended_workflow": "ai-slop-cleaner",
                "recommended_harness": "coding-handling",
                "executor_profile": "coding-agent",
                "review_required": True,
                "review_workflow": "code-review",
                "message_sha256": "",
                "message_length": 13,
                "source_metadata": {"raw_message": "nope"},
                "recommendation_evidence": [],
                "status": "prepared_not_observed",
            }
        )

        self.assertIn("unobserved delegation requires result not_available or not_observed", delegation_errors)
        self.assertTrue(any("completion_status is invalid" in error for error in wrapper_errors))
        self.assertTrue(any("routing action is invalid" in error for error in routing_errors))
        self.assertTrue(any("coding_delegation action is invalid" in error for error in coding_errors))
        self.assertTrue(any("source_metadata has unsupported keys" in error for error in coding_errors))

    def test_review_ci_merge_records_validate_and_show_under_runtime_run(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            run_dir = paths.runtime_runs_dir / run["run_id"]

            review = write_review_record(
                run_dir,
                {"status": "pending", "reviewer": "code-review", "summary": "waiting for review"},
            )
            ci = write_ci_record(
                run_dir,
                {"status": "pending", "provider": "local", "checks": ["unit:pending"]},
            )
            merge = write_merge_record(
                run_dir,
                {"status": "not_observed", "target_branch": "main"},
            )

            self.assertEqual(validate_review_record(review), [])
            self.assertEqual(validate_ci_record(ci), [])
            self.assertEqual(validate_merge_record(merge), [])
            shown = show_run(paths, run["run_id"])
            self.assertEqual(shown["review"]["status"], "pending")
            self.assertEqual(shown["ci"]["checks"][0]["name"], "unit")
            self.assertEqual(shown["merge"]["status"], "not_observed")
            self.assertIn("review_recorded", {event["event"] for event in shown["events"]})
            self.assertIn("ci_recorded", {event["event"] for event in shown["events"]})
            self.assertIn("merge_recorded", {event["event"] for event in shown["events"]})

    def test_show_run_includes_executor_progress_without_gate_evidence(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            binding = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id=run["run_id"],
                    executor_profile="codex",
                    codex_session_ref="codex-session-1",
                    now="2026-06-24T00:00:00Z",
                ),
            )
            signal = build_safe_progress_signal(
                executor_profile="codex",
                explicit_event_type="diff_started",
                explicit_summary="Codex started editing files.",
            )
            observe_executor_progress(paths, binding, signal, observed_at="2026-06-24T00:01:00Z")

            shown = show_run(paths, run["run_id"])

            self.assertEqual(shown["executor_progress"]["binding"]["binding_id"], f"run:{run['run_id']}:codex")
            self.assertEqual(shown["executor_progress"]["latest_event"]["event_type"], "diff_started")
            self.assertEqual(shown["executor_progress"]["latest_report"]["event_type"], "diff_started")
            self.assertNotIn("verification", shown["executor_progress"]["binding"])
            self.assertIn("not result", shown["executor_progress"]["latest_event"]["claim_boundary"])

    def test_redacted_export_removes_executor_progress_refs_and_summaries(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            binding = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id=run["run_id"],
                    executor_profile="codex",
                    codex_session_ref="codex-secret-session",
                    codex_thread_ref="codex-secret-thread",
                    process_session_id="process-secret",
                    pid=4242,
                    worktree="/tmp/secret-worktree",
                    branch="secret-branch",
                    source="discord-secret-source",
                    channel_ref="secret-channel",
                    thread_ref="secret-thread",
                    delivery_target="secret-delivery",
                    evidence_refs=["secret-evidence"],
                ),
            )
            observe_executor_progress(
                paths,
                binding,
                build_safe_progress_signal(
                    executor_profile="codex",
                    explicit_event_type="diff_started",
                    explicit_summary="secret progress summary",
                    evidence_refs=["secret-evidence"],
                ),
            )

            exported = export_runtime(paths, redacted=True)
            rendered = json.dumps(exported)

            for leaked in (
                "codex-secret-session",
                "codex-secret-thread",
                "process-secret",
                "secret-worktree",
                "secret-branch",
                "discord-secret-source",
                "secret-channel",
                "secret-thread",
                "secret-delivery",
                "secret-evidence",
                "secret progress summary",
            ):
                self.assertNotIn(leaked, rendered)
            self.assertIn("[redacted]", rendered)

    def test_show_run_and_export_drop_invalid_executor_progress_payloads(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            binding = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id=run["run_id"],
                    executor_profile="codex",
                    codex_session_ref="codex-session-1",
                ),
            )
            progress_dir = paths.runtime_runs_dir / run["run_id"] / "executor_progress"
            (progress_dir / "events.jsonl").write_text(
                json.dumps(
                    {
                        "schema_version": "omh_progress_event/v1",
                        "binding_id": binding["binding_id"],
                        "executor_profile": "codex",
                        "event_type": "diff_started",
                        "status": "running",
                        "summary": "unsafe progress summary",
                        "observed_at": "2026-06-24T00:01:00Z",
                        "transition_fingerprint": "abc",
                        "raw_log": "secret raw executor output",
                        "claim_boundary": "Executor progress is not result evidence.",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            (progress_dir / "reports.jsonl").write_text(
                json.dumps(
                    {
                        "schema_version": "omh_progress_report/v1",
                        "binding_id": binding["binding_id"],
                        "executor_profile": "codex",
                        "event_type": "diff_started",
                        "status": "running",
                        "summary": "unsafe report summary",
                        "reported_at": "2026-06-24T00:01:00Z",
                        "hidden_reasoning": "secret hidden executor reasoning",
                        "claim_boundary": "Executor progress is not result evidence.",
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            shown = show_run(paths, run["run_id"])
            exported = export_runtime(paths, redacted=True)
            rendered = json.dumps({"shown": shown, "exported": exported})

            self.assertEqual(shown["executor_progress"]["latest_event"], {})
            self.assertEqual(shown["executor_progress"]["latest_report"], {})
            self.assertNotIn("secret raw executor output", rendered)
            self.assertNotIn("secret hidden executor reasoning", rendered)
            self.assertNotIn("unsafe progress summary", rendered)
            self.assertNotIn("unsafe report summary", rendered)

    def test_show_run_and_export_report_malformed_executor_progress_binding(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            progress_dir = paths.runtime_runs_dir / run["run_id"] / "executor_progress"
            progress_dir.mkdir(parents=True)
            (progress_dir / "binding.json").write_text("{not json", encoding="utf-8")

            shown = show_run(paths, run["run_id"])
            exported = export_runtime(paths, redacted=True, run_id=run["run_id"])
            rendered = json.dumps({"shown": shown, "exported": exported})

            self.assertEqual(shown["executor_progress"]["state"], "diagnostic_error")
            self.assertEqual(shown["executor_progress"]["binding"], {})
            self.assertIn("binding_errors", shown["executor_progress"])
            self.assertIn("binding_errors", rendered)
            self.assertNotIn("{not json", rendered)

    def test_status_artifact_validators_reject_contradictory_success_claims(self) -> None:
        self.assertIn(
            "review observed=false requires pending or not_observed",
            validate_review_record(
                {
                    "schema_version": 1,
                    "run_id": "run-1",
                    "updated_at": "now",
                    "required": True,
                    "observed": False,
                    "status": "passed",
                    "reviewer": "code-review",
                    "evidence_refs": [],
                    "summary": "",
                }
            ),
        )
        self.assertIn(
            "ci passed status requires all checks to be passed",
            validate_ci_record(
                {
                    "schema_version": 1,
                    "run_id": "run-1",
                    "updated_at": "now",
                    "required": True,
                    "observed": True,
                    "status": "passed",
                    "provider": "local",
                    "checks": [{"name": "unit", "status": "failed"}],
                    "evidence_refs": [],
                    "summary": "",
                }
            ),
        )
        self.assertIn(
            "ci not_required status requires checks to be empty or not_required",
            validate_ci_record(
                {
                    "schema_version": 1,
                    "run_id": "run-1",
                    "updated_at": "now",
                    "required": False,
                    "observed": True,
                    "status": "not_required",
                    "provider": "local",
                    "checks": [{"name": "unit", "status": "failed"}],
                    "evidence_refs": [],
                    "summary": "",
                }
            ),
        )
        self.assertIn(
            "merge merged status requires merge_commit or evidence_refs",
            validate_merge_record(
                {
                    "schema_version": 1,
                    "run_id": "run-1",
                    "updated_at": "now",
                    "observed": True,
                    "ready": True,
                    "merged": True,
                    "status": "merged",
                    "target_branch": "main",
                    "merge_commit": "",
                    "evidence_refs": [],
                    "summary": "",
                }
            ),
        )
        self.assertIn(
            "merge not_ready status requires ready=false",
            validate_merge_record(
                {
                    "schema_version": 1,
                    "run_id": "run-1",
                    "updated_at": "now",
                    "observed": False,
                    "ready": True,
                    "merged": False,
                    "status": "not_ready",
                    "target_branch": "main",
                    "merge_commit": "",
                    "evidence_refs": [],
                    "summary": "",
                }
            ),
        )
        self.assertIn(
            "merge blocked status requires merged=false",
            validate_merge_record(
                {
                    "schema_version": 1,
                    "run_id": "run-1",
                    "updated_at": "now",
                    "observed": True,
                    "ready": False,
                    "merged": True,
                    "status": "blocked",
                    "target_branch": "main",
                    "merge_commit": "",
                    "evidence_refs": [],
                    "summary": "",
                }
            ),
        )

    def test_runtime_validation_rejects_merge_ready_before_upstream_gates(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            run_dir = paths.runtime_runs_dir / run["run_id"]
            write_merge_record(run_dir, {"status": "ready", "target_branch": "main"})

            result = validate_runtime(paths, run["run_id"])

            self.assertFalse(result["ok"])
            errors = "\n".join(result["runs"][0]["errors"])
            self.assertIn("merge ready requires completed executor evidence", errors)
            self.assertIn("merge ready requires verification evidence", errors)

    def test_status_reader_does_not_overclaim_contradictory_merge_artifacts(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            write_coding_delegation(
                run_dir,
                build_coding_delegation_payload("risky refactor", source="discord", executor_target="codex", include_message=True),
            )
            write_wrapper_contract(
                run_dir,
                {
                    "prompt_dispatched": True,
                    "hermes_response_observed": True,
                    "verification_observed": True,
                    "completion_status": "completed",
                },
            )
            write_delegation(run_dir, {"requested": True, "observed": True, "result": "completed"})
            write_review_record(run_dir, {"status": "passed", "reviewer": "code-review", "evidence_refs": ["review"]})
            write_ci_record(run_dir, {"status": "passed", "provider": "local", "checks": ["unit:passed"]})

            for status, ready, merged in (("ready", False, False), ("merged", True, False)):
                (run_dir / "merge.json").write_text(
                    json.dumps(
                        {
                            "schema_version": 1,
                            "run_id": run["run_id"],
                            "updated_at": "now",
                            "observed": True,
                            "ready": ready,
                            "merged": merged,
                            "status": status,
                            "target_branch": "main",
                            "merge_commit": "abc123",
                            "evidence_refs": [],
                            "summary": "",
                        },
                        sort_keys=True,
                    ),
                    encoding="utf-8",
                )

                summary = summarize_delegated_coding_status(paths, run["run_id"])

                self.assertEqual(summary["next_action"], "record_merge_readiness")
                self.assertFalse(summary["merge"]["satisfied"])

    def test_status_reader_preserves_required_review_and_ci_gates(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            write_coding_delegation(
                run_dir,
                build_coding_delegation_payload("risky refactor", source="discord", executor_target="codex", include_message=True),
            )
            write_wrapper_contract(
                run_dir,
                {
                    "prompt_dispatched": True,
                    "hermes_response_observed": True,
                    "verification_observed": True,
                    "completion_status": "completed",
                },
            )
            write_delegation(run_dir, {"requested": True, "observed": True, "result": "completed"})
            (run_dir / "review.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "run_id": run["run_id"],
                        "updated_at": "now",
                        "required": False,
                        "observed": True,
                        "status": "not_required",
                        "reviewer": "code-review",
                        "evidence_refs": [],
                        "summary": "",
                    },
                    sort_keys=True,
                ),
                encoding="utf-8",
            )

            summary = summarize_delegated_coding_status(paths, run["run_id"])
            result = validate_runtime(paths, run["run_id"])

            self.assertTrue(summary["review"]["required"])
            self.assertFalse(summary["review"]["satisfied"])
            self.assertEqual(summary["next_action"], "record_review_evidence")
            self.assertFalse(result["ok"])
            self.assertIn("review not_required cannot downgrade required review evidence", "\n".join(result["runs"][0]["errors"]))

            write_review_record(run_dir, {"status": "passed", "reviewer": "code-review", "evidence_refs": ["review"]})
            (run_dir / "ci.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "run_id": run["run_id"],
                        "updated_at": "now",
                        "required": False,
                        "observed": True,
                        "status": "not_required",
                        "provider": "local",
                        "checks": [{"name": "unit", "status": "failed"}],
                        "evidence_refs": [],
                        "summary": "",
                    },
                    sort_keys=True,
                ),
                encoding="utf-8",
            )

            summary = summarize_delegated_coding_status(paths, run["run_id"])
            result = validate_runtime(paths, run["run_id"])
            errors = "\n".join(result["runs"][0]["errors"])

            self.assertTrue(summary["ci"]["required"])
            self.assertFalse(summary["ci"]["satisfied"])
            self.assertEqual(summary["next_action"], "record_ci_evidence")
            self.assertFalse(result["ok"])
            self.assertIn("ci not_required cannot downgrade required CI evidence", errors)
            self.assertIn("ci not_required status requires checks to be empty or not_required", errors)

    def test_status_reader_calculates_harness_quality_ladder_progress(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_prepared_coding_delegation_run(
                paths,
                {"skill": "ai-slop-cleaner", "harness": "coding-handling"},
            )
            run_dir = paths.runtime_runs_dir / run["run_id"]
            write_coding_delegation(
                run_dir,
                build_coding_delegation_payload("risky refactor", source="discord", executor_target="codex", include_message=True),
            )

            summary = summarize_delegated_coding_status(paths, run["run_id"])
            progress = summary["harness_progress"]
            states = {step["id"]: step["state"] for step in progress["steps"]}

            self.assertEqual(progress["schema_version"], "harness_progress/v1")
            self.assertEqual(progress["harness"], "coding-handling")
            self.assertEqual(progress["completed"], 1)
            self.assertFalse(progress["complete"])
            self.assertEqual(progress["next_step"], "executor_dispatch_observed")
            self.assertEqual(states["coding_delegation_prepared"], "complete")
            self.assertEqual(states["executor_dispatch_observed"], "pending")
            self.assertEqual(states["review_ci_merge_recorded_when_required"], "pending")

            write_wrapper_contract(
                run_dir,
                {
                    "prompt_dispatched": True,
                    "hermes_response_observed": True,
                    "verification_observed": True,
                    "completion_status": "completed",
                },
            )
            write_delegation(run_dir, {"requested": True, "observed": True, "result": "completed"})
            write_review_record(run_dir, {"status": "passed", "reviewer": "code-review", "evidence_refs": ["review"]})
            write_ci_record(run_dir, {"status": "passed", "provider": "local", "checks": ["unit:passed"]})
            write_merge_record(run_dir, {"status": "ready", "target_branch": "main", "evidence_refs": ["ci"], "summary": "ready"})

            summary = summarize_delegated_coding_status(paths, run["run_id"])
            progress = summary["harness_progress"]
            states = {step["id"]: step["state"] for step in progress["steps"]}

            self.assertTrue(progress["complete"])
            self.assertEqual(progress["completed"], progress["total"])
            self.assertEqual(progress["next_step"], "")
            self.assertEqual(states["executor_dispatch_observed"], "complete")
            self.assertEqual(states["executor_result_observed"], "complete")
            self.assertEqual(states["verification_recorded"], "complete")
            self.assertEqual(states["review_ci_merge_recorded_when_required"], "complete")

    def test_export_runtime_redacts_sensitive_text_and_preserves_evidence_booleans(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run = create_run(paths, {"skill": "oh-my-hermes", "harness": "coding-handling", "status": "started"})
            write_wrapper_contract(
                paths.runtime_runs_dir / run["run_id"],
                {
                    "prompt_dispatched": True,
                    "hermes_response_observed": True,
                    "verification_observed": False,
                    "completion_status": "completed",
                    "message": "private-token-123 raw prompt",
                    "prompt_body": "do not export",
                },
            )
            wrapper_path = paths.runtime_runs_dir / run["run_id"] / "wrapper.json"
            wrapper_record = json.loads(wrapper_path.read_text(encoding="utf-8"))
            wrapper_record["prompt_body"] = "do not export"
            wrapper_path.write_text(json.dumps(wrapper_record), encoding="utf-8")

            exported = export_runtime(paths, redacted=True)

            self.assertTrue(exported["redacted"])
            wrapper = exported["runs"][0]["wrapper"]
            self.assertEqual(wrapper["message"], "[redacted]")
            self.assertEqual(wrapper["prompt_body"], "[redacted]")
            self.assertTrue(wrapper["prompt_dispatched"])
            self.assertTrue(wrapper["hermes_response_observed"])
            self.assertFalse(wrapper["verification_observed"])
            self.assertEqual(wrapper["completion_status"], "completed")
            serialized = json.dumps(exported)
            self.assertNotIn("private-token-123", serialized)
            self.assertNotIn("do not export", serialized)

    def test_update_state_merges_patch(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            update_state(paths, {"installed_skills": 18})
            state = update_state(paths, {"last_run_id": "r1"})

            self.assertEqual(state["installed_skills"], 18)
            self.assertEqual(state["last_run_id"], "r1")


_STORE_SCHEMA_VERSIONS = {
    "approval_receipts.jsonl": "approval_receipt/v1",
    "blocked_work_records.jsonl": "blocked_work_record/v1",
    "decision_gates.jsonl": "decision_gate/v1",
    "external_effect_receipts.jsonl": "external_effect_receipt/v1",
    "run_lineage_checkpoints.jsonl": "run_lineage_checkpoint/v1",
    "workspace_bindings.jsonl": "workspace_binding_guard/v1",
}


class OptionalRuntimeStoreValidatorRegistryTests(unittest.TestCase):
    """#846: one registry keyed by store, one consumer that dispatches per store.

    The registry used to be an unkeyed tuple whose consumer read a single store
    and applied every entry to it. A second family could not join without
    validating the first family's records against its own schema, so each new
    store grew a sibling tuple and a near-duplicate reader instead.
    """

    def test_the_registry_names_each_store_once_and_left_no_sibling_tuples(self) -> None:
        names = [entry.store_name for entry in OPTIONAL_RUNTIME_STORE_VALIDATORS]
        self.assertEqual(sorted(names), sorted(set(names)))
        self.assertEqual(set(names), set(_STORE_SCHEMA_VERSIONS))
        forked = sorted(
            name
            for name in vars(runtime_records)
            if name.startswith("OPTIONAL_") and name.endswith("_STORE_VALIDATORS")
        )
        self.assertEqual(forked, ["OPTIONAL_RUNTIME_STORE_VALIDATORS"])

    def test_no_validator_accepts_a_sibling_stores_record(self) -> None:
        # Why the dispatch below has to be per store. If any validator were
        # indifferent to a sibling's records, one shared reader would be safe.
        for entry in OPTIONAL_RUNTIME_STORE_VALIDATORS:
            for sibling in OPTIONAL_RUNTIME_STORE_VALIDATORS:
                if sibling.store_name == entry.store_name:
                    continue
                record = {"schema_version": _STORE_SCHEMA_VERSIONS[sibling.store_name]}
                with self.subTest(validator=entry.store_name, record=sibling.store_name):
                    self.assertTrue(entry.validator(record))

    def test_a_malformed_record_faults_its_own_store_and_no_sibling(self) -> None:
        for entry in OPTIONAL_RUNTIME_STORE_VALIDATORS:
            with self.subTest(store=entry.store_name), TemporaryDirectory() as tmp:
                paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
                run_id = create_run(paths, {"skill": "plan"})["run_id"]
                store_path = paths.runtime_journal_dir / entry.store_name
                store_path.parent.mkdir(parents=True, exist_ok=True)
                store_path.write_text(
                    json.dumps({"schema_version": "nonsense", "run_id": run_id, entry.record_id_key: "x-1"})
                    + "\n",
                    encoding="utf-8",
                )

                errors = validate_runtime(paths, run_id)["runs"][0]["errors"]

                self.assertTrue(errors)
                for error in errors:
                    self.assertTrue(error.startswith(f"{store_path}[x-1]: "), error)
                for sibling in OPTIONAL_RUNTIME_STORE_VALIDATORS:
                    if sibling.store_name == entry.store_name:
                        continue
                    for error in errors:
                        self.assertNotIn(sibling.store_name, error)

    def test_a_malformed_record_in_one_store_leaves_an_unrelated_run_clean(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            faulted = create_run(paths, {"skill": "plan"})["run_id"]
            clean = create_run(paths, {"skill": "plan"})["run_id"]
            self.assertNotEqual(faulted, clean)
            store_path = paths.runtime_approval_receipts_path
            store_path.parent.mkdir(parents=True, exist_ok=True)
            store_path.write_text(
                json.dumps({"schema_version": "nonsense", "run_id": faulted, "receipt_id": "x-1"}) + "\n",
                encoding="utf-8",
            )

            by_run = {run["run_id"]: run for run in validate_runtime(paths)["runs"]}

            self.assertFalse(by_run[faulted]["ok"])
            self.assertTrue(by_run[clean]["ok"], by_run[clean]["errors"])


if __name__ == "__main__":
    unittest.main()
