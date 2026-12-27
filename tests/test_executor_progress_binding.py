from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _local_package import load_local_package

load_local_package()
from omh.codex_progress import summarize_codex_jsonl_text
from omh.executor_progress import (
    ExecutorProgressError,
    build_progress_binding,
    build_safe_progress_signal,
    latest_progress_event,
    latest_progress_report,
    normalize_executor_profile,
    observe_executor_progress,
    project_active_executor_status,
    read_progress_binding,
    validate_progress_binding,
    validate_progress_event,
    validate_progress_report,
    write_progress_binding,
)
from omh.paths import resolve_paths
from omh.wrapper.executor_sessions import attach_executor_session, open_executor_session
from omh.wrapper.sessions import (
    create_or_resume_wrapper_session,
    prepare_wrapper_session_handoff,
    record_plan_decision,
    select_wrapper_session_executor,
)


class ExecutorProgressBindingTests(unittest.TestCase):
    def test_profile_boundaries_normalize_coding_executors_without_promoting_hermes(self) -> None:
        self.assertEqual(normalize_executor_profile("codex"), "codex")
        self.assertEqual(normalize_executor_profile("claude-code"), "claude_code")
        self.assertEqual(normalize_executor_profile("claude_code"), "claude_code")

        with self.assertRaisesRegex(ExecutorProgressError, "Hermes orchestration is not an active executor"):
            normalize_executor_profile("hermes")
        with self.assertRaisesRegex(ExecutorProgressError, "hermes_local requires explicit observed local execution"):
            normalize_executor_profile("hermes-local")

        self.assertEqual(normalize_executor_profile("hermes", observed_hermes_execution=True), "hermes_local")
        self.assertEqual(normalize_executor_profile("hermes-local", observed_hermes_execution=True), "hermes_local")

    def test_target_ids_reject_absolute_and_traversal_paths(self) -> None:
        for target_id in ("../outside", "/tmp/outside", r"..\outside", r"C:\outside"):
            with self.subTest(target_id=target_id):
                with self.assertRaisesRegex(ExecutorProgressError, "safe path segment"):
                    build_progress_binding(
                        target_type="run",
                        target_id=target_id,
                        executor_profile="codex",
                    )

    def test_binding_records_metadata_only_correlation_and_rejects_gate_evidence(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            binding = build_progress_binding(
                target_type="run",
                target_id="run-1",
                executor_profile="claude-code",
                claude_session_ref="claude-session-1",
                branch="feature/live-progress",
                evidence_refs=["dispatch-card", "claude-session-card"],
                now="2026-06-24T00:00:00Z",
            )
            write_progress_binding(paths, binding)

            loaded = read_progress_binding(paths, "run", "run-1")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["binding_id"], "run:run-1:claude_code")
            self.assertTrue(loaded["instance_id"].startswith("run:run-1:claude_code:"))
            self.assertEqual(loaded["executor_profile"], "claude_code")
            self.assertEqual(loaded["correlation_root"], "claude_session:claude-session-1")
            self.assertIn({"kind": "claude_session_ref", "value": "claude-session-1"}, loaded["correlation_aliases"])
            self.assertEqual(validate_progress_binding(loaded), [])
            self.assertIn("not result", loaded["claim_boundary"])

            invalid = dict(loaded)
            invalid["result"] = "completed"
            self.assertIn(
                "progress binding must not store result, verification, review, CI, or merge evidence",
                validate_progress_binding(invalid),
            )

    def test_observe_progress_reports_once_for_duplicate_transition(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            binding = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id="run-1",
                    executor_profile="codex",
                    codex_session_ref="codex-session-1",
                    evidence_refs=["codex-jsonl"],
                    now="2026-06-24T00:00:00Z",
                ),
            )
            signal = build_safe_progress_signal(
                executor_profile="codex",
                explicit_event_type="diff_started",
                explicit_summary="Codex changed files in the executor progress tests.",
                evidence_refs=["codex-jsonl"],
            )

            first = observe_executor_progress(paths, binding, signal, observed_at="2026-06-24T00:01:00Z")
            second = observe_executor_progress(paths, first["binding"], signal, observed_at="2026-06-24T00:01:30Z")

            self.assertTrue(first["reported"])
            self.assertFalse(second["reported"])
            self.assertEqual(second["suppressed_reason"], "duplicate_transition")
            self.assertEqual(second["binding"]["report_count"], 1)
            self.assertEqual(second["binding"]["suppressed_duplicate_count"], 1)
            self.assertEqual(first["event"]["instance_id"], first["binding"]["instance_id"])
            self.assertEqual(first["report"]["instance_id"], first["binding"]["instance_id"])
            self.assertEqual(latest_progress_event(paths, first["binding"])["event_type"], "diff_started")
            self.assertEqual(latest_progress_report(paths, first["binding"])["event_type"], "diff_started")
            self.assertEqual(validate_progress_event(first["event"]), [])
            self.assertEqual(validate_progress_report(first["report"]), [])

    def test_projection_groups_run_and_wrapper_bindings_by_correlation_root(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run_binding = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id="run-1",
                    executor_profile="codex",
                    codex_session_ref="codex-session-1",
                    now="2026-06-24T00:00:00Z",
                ),
            )
            wrapper_binding = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="wrapper_session",
                    target_id="session-1",
                    executor_profile="codex",
                    codex_session_ref="codex-session-1",
                    now="2026-06-24T00:00:10Z",
                ),
            )

            signal = build_safe_progress_signal(
                executor_profile="codex",
                explicit_event_type="tests_started",
                explicit_summary="Codex started targeted tests.",
            )
            observe_executor_progress(paths, run_binding, signal, observed_at="2026-06-24T00:02:00Z")
            observe_executor_progress(paths, wrapper_binding, signal, observed_at="2026-06-24T00:02:05Z")

            projection = project_active_executor_status(paths, now="2026-06-24T00:03:00Z")

            self.assertEqual(projection["schema_version"], "omh_executor_progress_projection/v1")
            self.assertEqual(len(projection["active_executors"]), 1)
            row = projection["active_executors"][0]
            self.assertEqual(row["primary_binding_id"], "wrapper_session:session-1:codex")
            self.assertEqual(row["latest_event"]["event_type"], "tests_started")
            self.assertEqual(row["linked_bindings"][0]["binding_id"], "run:run-1:codex")
            self.assertEqual(len(projection["latest_progress_events"]), 1)
            self.assertNotIn("raw", json.dumps(projection))

    def test_rebinding_target_filters_old_executor_events_by_binding_id(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            codex = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id="run-1",
                    executor_profile="codex",
                    codex_session_ref="codex-session-1",
                    now="2026-06-24T00:00:00Z",
                ),
            )
            observe_executor_progress(
                paths,
                codex,
                build_safe_progress_signal(
                    executor_profile="codex",
                    explicit_event_type="diff_started",
                    explicit_summary="Codex changed files.",
                ),
                observed_at="2026-06-24T00:01:00Z",
            )
            claude = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id="run-1",
                    executor_profile="claude-code",
                    claude_session_ref="claude-session-1",
                    now="2026-06-24T00:02:00Z",
                ),
            )

            self.assertEqual(latest_progress_event(paths, claude), {})
            self.assertEqual(latest_progress_report(paths, claude), {})

            observe_executor_progress(
                paths,
                claude,
                build_safe_progress_signal(
                    executor_profile="claude-code",
                    explicit_event_type="repo_exploration",
                    explicit_summary="Claude Code inspected files.",
                ),
                observed_at="2026-06-24T00:03:00Z",
            )
            self.assertEqual(latest_progress_event(paths, claude)["binding_id"], "run:run-1:claude_code")

    def test_rebinding_same_target_profile_filters_old_events_by_instance_id(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            first = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id="run-1",
                    executor_profile="codex",
                    codex_session_ref="codex-session-1",
                    now="2026-06-24T00:00:00Z",
                ),
            )
            observe_executor_progress(
                paths,
                first,
                build_safe_progress_signal(
                    executor_profile="codex",
                    explicit_event_type="diff_started",
                    explicit_summary="First Codex executor changed files.",
                ),
                observed_at="2026-06-24T00:01:00Z",
            )
            rebound = write_progress_binding(
                paths,
                build_progress_binding(
                    target_type="run",
                    target_id="run-1",
                    executor_profile="codex",
                    codex_session_ref="codex-session-2",
                    now="2026-06-24T00:00:00Z",
                ),
            )

            self.assertEqual(rebound["binding_id"], first["binding_id"])
            self.assertNotEqual(rebound["instance_id"], first["instance_id"])
            self.assertEqual(latest_progress_event(paths, rebound), {})
            self.assertEqual(latest_progress_report(paths, rebound), {})
            projection_after_rebind = project_active_executor_status(paths, now="2026-06-24T00:02:00Z")
            self.assertEqual(projection_after_rebind["active_executors"], [])
            self.assertEqual(projection_after_rebind["latest_progress_events"], [])

            observe_executor_progress(
                paths,
                rebound,
                build_safe_progress_signal(
                    executor_profile="codex",
                    explicit_event_type="repo_exploration",
                    explicit_summary="Second Codex executor inspected files.",
                ),
                observed_at="2026-06-24T00:03:00Z",
            )

            latest = latest_progress_event(paths, rebound)
            self.assertEqual(latest["event_type"], "repo_exploration")
            self.assertEqual(latest["instance_id"], rebound["instance_id"])


def _codex_ran(command: str, code: int | None, output: str = "") -> dict[str, object]:
    return {"type": "command_execution", "command": command, "exit_code": code, "aggregated_output": output,
            "status": "in_progress" if code is None else "completed" if code == 0 else "failed"}


def _codex_items(*items: dict[str, object]) -> dict[str, object]:
    return summarize_codex_jsonl_text("\n".join(json.dumps({"type": "item.completed", "item": item}) for item in items))


def _codex_log(*messages: str) -> dict[str, object]:
    return summarize_codex_jsonl_text("\n".join(json.dumps({"type": "message", "message": text}) for text in messages))


class EndedBindingTests(unittest.TestCase):
    """An executor row ends when something recorded its end, and stays ended until a new dispatch."""

    DIRTY = {"git_status_short": " M a.py", "git_diff_stat": "a.py | 2 +"}

    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bind("run-1")

    def bind(self, run_id: str) -> None:
        self.run_id = run_id
        self.paths = resolve_paths(self.root / run_id / ".omh", self.root / run_id / ".hermes")
        write_progress_binding(
            self.paths, build_progress_binding(target_type="run", target_id=run_id, executor_profile="codex")
        )

    def look(self, **signal) -> dict:
        binding = read_progress_binding(self.paths, "run", self.run_id)
        return observe_executor_progress(
            self.paths, binding, build_safe_progress_signal(executor_profile="codex", **signal)
        )

    def active(self) -> int:
        return len(project_active_executor_status(self.paths)["active_executors"])

    def test_an_exit_closes_the_binding_whatever_else_was_seen(self) -> None:
        tests_ran = _codex_log("running tests now: pytest", "error: 3 failed")
        for index, (process_status, seen) in enumerate((
            ("completed", self.DIRTY),
            ("completed", {"codex_progress_summary": tests_ran}),
            ("failed", {"codex_progress_summary": tests_ran}),
        )):
            with self.subTest(process_status=process_status, seen=sorted(seen)):
                self.bind(f"exit-{index}")
                self.look(process_status="running", **self.DIRTY)
                self.assertEqual(self.active(), 1)
                self.assertEqual(self.look(process_status=process_status, **seen)["binding"]["state"], "closed")
                self.assertEqual(self.active(), 0)

    def test_a_cancelled_binding_reads_cancelled_and_stays_closed(self) -> None:
        for index, cancel in enumerate(({"process_status": "cancelled"}, {"explicit_event_type": "executor_cancelled"})):
            with self.subTest(cancel=cancel):
                self.bind(f"cancel-{index}")
                self.look(process_status="running")
                cancelled = self.look(**cancel)
                self.assertEqual(cancelled["event"]["status"], "cancelled")
                for late in (
                    {"process_status": "running"},
                    {"codex_progress_summary": _codex_log("editing the parser"), **self.DIRTY},
                    {"explicit_event_type": "repo_exploration"},
                ):
                    self.assertEqual(self.look(**late)["binding"]["state"], "closed")
                    # What the screens print last is still the cancel.
                    latest = project_active_executor_status(self.paths)["latest_progress_events"]
                    self.assertEqual([event["status"] for event in latest], ["cancelled"])
                self.assertEqual(self.active(), 0)

    def test_an_old_system_line_of_claude_code_is_no_new_dispatch(self) -> None:
        binding = write_progress_binding(
            self.paths, build_progress_binding(target_type="run", target_id="run-2", executor_profile="claude-code")
        )
        for signal in (
            {"process_status": "cancelled"},
            {"profile_progress_summary": {"latest_progress_event": {"event_type": "system"}}},
        ):
            signal = build_safe_progress_signal(executor_profile="claude-code", **signal)
            binding = observe_executor_progress(self.paths, binding, signal)["binding"]
            self.assertEqual(binding["state"], "closed")
        self.assertEqual(self.active(), 0)

    def test_a_sentence_in_the_log_does_not_end_a_running_process(self) -> None:
        sentences = ("My survey is complete. Now I start on the parser.", "error: build failed, trying again")
        for index, (sentence, process_status) in enumerate((s, p) for s in sentences for p in ("running", "started")):
            with self.subTest(sentence=sentence, process_status=process_status):
                self.bind(f"sentence-{index}")
                seen = self.look(process_status=process_status, codex_progress_summary=_codex_log(sentence))
                self.assertEqual((seen["event"]["status"], seen["binding"]["state"]), ("running", "active"))
                self.assertEqual(self.active(), 1)

    def test_a_clean_tree_contradicts_only_a_process_that_stopped(self) -> None:
        log = _codex_items({"type": "agent_message", "text": "apply_patch modified a.py"}, _codex_ran("pytest -q", 0, "4 passed in 0.1s"))
        clean = {"codex_progress_summary": log, "git_status_short": "", "git_diff_stat": ""}
        self.assertEqual(self.look(process_status="running", **clean)["event"]["event_type"], "tests_passed")
        self.assertEqual(self.active(), 1)
        ended = self.look(process_status="completed", **clean)
        self.assertEqual(ended["event"]["event_type"], "reported_change_not_observed")

    def test_a_running_process_still_reports_its_tests_and_its_blocker(self) -> None:
        for index, (log, status) in enumerate((
            (_codex_items(_codex_ran("pytest -q", 0, "4 passed in 0.1s")), "passed"),
            (_codex_items(_codex_ran("pytest -q", 1, "1 failed in 0.1s")), "failed"),
            (_codex_log("survey complete", "blocked: I need an API key"), "blocked"),
        )):
            with self.subTest(status=status):
                self.bind(f"report-{index}")
                seen = self.look(process_status="running", codex_progress_summary=log)
                self.assertTrue(seen["reported"])
                self.assertEqual(seen["event"]["status"], status)

    def test_a_command_shows_passed_tests_only_when_it_ran_them(self) -> None:
        """Mutation: read a file name, a status word or the output's text instead of the command and its exit code."""
        ran = _codex_ran
        said = {"type": "agent_message", "text": "all tests passed"}
        wrong = {"type": "agent_message", "text": "3 failed"}
        listing = ran("git ls-files --modified tests/", 0)
        green, red = ran("/bin/zsh -lc 'pytest -q'", 0, "4 passed in 0.1s"), ran("pytest -q", 1, "4 passed, 1 error in 0.1s")
        for index, (items, result) in enumerate((
            ((listing,), "none"),
            ((said,), "none"),
            ((wrong,), "none"),
            ((ran("grep -rn 'tests passed' tests", 0, "tests passed"),), "none"),
            ((listing, red), "failed"),
            ((red, said), "failed"),
            ((green, said, red), "failed"),
            ((red, listing), "failed"),
            ((red, green), "passed"),
            ((green,), "passed"),
            ((green, ran("pytest -q", None)), "started"),
            ((green, ran("cd app && pytest -q", 1, "1 failed in 0.1s")), "failed"),
            ((ran("pytest -q | tail -3", 0, "1 failed, 4 passed in 0.1s"),), "failed"),
            ((ran("pytest -q || true", 0, "4 passed in 0.1s"),), "started"),
            ((ran("pytest --version", 0, "pytest 8.4"),), "started"),
            ((green, ran("CI=1 pytest -q", 1, "1 failed in 0.1s"), ran("rg FAILED pytest.log", None)), "failed"),
            ((green, ran("""/bin/zsh -lc 'A="x y" .venv/bin/python -B -m pytest -q'""", 1)), "failed"),
            ((red, ran("env -i HOME=/tmp/x .venv/bin/python -B -m pytest -q", 0, "4 passed in 0.1s")), "passed"),
            ((green, ran("make test", 2)), "failed"),
            ((green, ran("$PY -m unittest", 1)), "failed"),
            ((green, ran("git add tests && git commit -m 'pytest passes'", 1)), "passed"),
        )):
            with self.subTest(items=items):
                self.bind(f"command-{index}")
                log = _codex_items(*items)
                self.assertEqual(log["test_result"], result)
                event = self.look(process_status="running", codex_progress_summary=log)["event"]
                seen = event["event_type"]
                if result != "none":
                    self.assertNotIn("all tests passed", event["summary"].casefold())
                    self.assertEqual(seen, f"tests_{result}")
                else:
                    self.assertNotIn(seen, ("tests_passed", "tests_failed", "executor_failed", "executor_completed"))

    def test_a_new_dispatch_opens_a_closed_binding(self) -> None:
        # Whatever the restart is seen doing, the row is back.
        ends = ({"process_status": "cancelled"}, {"process_status": "failed"}, {"process_status": "blocked"})
        dispatches = (
            {"explicit_event_type": "executor_dispatched"},
            {"process_status": "dispatched", **self.DIRTY},
            {"process_status": "dispatched", "codex_progress_summary": _codex_log("rg parser", "find a.py")},
            {"process_status": "dispatched", "codex_progress_summary": _codex_log("running tests now: pytest")},
        )
        for index, (end, dispatch) in enumerate((e, d) for e in ends for d in dispatches):
            with self.subTest(end=end, dispatch=dispatch):
                self.bind(f"again-{index}")
                self.assertEqual(self.look(**end)["binding"]["state"], "closed")
                self.assertEqual(self.look(**dispatch)["binding"]["state"], "active")
                self.assertEqual(self.active(), 1)
                self.assertEqual(self.look(process_status="running")["binding"]["state"], "active")

    def test_an_attach_with_a_log_opens_a_closed_wrapper_row(self) -> None:
        # The attach hands over the log it saw and not that it dispatched.
        paths = resolve_paths(self.root / "wrapper" / ".omh", self.root / "wrapper" / ".hermes")
        session_id = str(create_or_resume_wrapper_session(paths, "risky refactor", source="discord")["session"]["session_id"])
        record_plan_decision(paths, session_id, "accept")
        select_wrapper_session_executor(paths, session_id, "codex")
        prepare_wrapper_session_handoff(paths, session_id, "risky refactor")
        open_executor_session(paths, session_id, observed=True, external_session_ref="thread-1", evidence_refs=["button"])
        for end in ({"explicit_event_type": "executor_blocked"}, {"process_status": "failed"}, {"process_status": "cancelled"}):
            with self.subTest(end=end):
                binding = read_progress_binding(paths, "wrapper_session", session_id)
                closed = observe_executor_progress(
                    paths, binding, build_safe_progress_signal(executor_profile="codex", **end)
                )
                self.assertEqual(closed["binding"]["state"], "closed")
                attach_executor_session(
                    paths, session_id, external_session_ref="thread-2", codex_progress_summary=_codex_log("Running pytest now")
                )
                rows = project_active_executor_status(paths)["active_executors"]
                self.assertIn("wrapper_session", [row["target_type"] for row in rows])

    def test_a_block_or_a_sentence_is_no_end(self) -> None:
        """Both close the row, and work that goes on opens it again without a dispatch."""
        for index, (stop, on) in enumerate((
            ({"process_status": "blocked"}, {"process_status": "running"}),
            ({"codex_progress_summary": _codex_log("My survey is complete.")},
             {"codex_progress_summary": _codex_log("My survey is complete.", "running tests now: pytest")}),
        )):
            with self.subTest(stop=sorted(stop)):
                self.bind(f"on-{index}")
                self.assertEqual(self.look(**stop)["binding"]["state"], "closed")
                self.assertEqual(self.look(**on)["binding"]["state"], "active")
                self.assertEqual(self.active(), 1)

    def test_a_closed_record_of_the_released_version_loads_and_opens(self) -> None:
        self.look(process_status="blocked")
        path = self.paths.runtime_runs_dir / "run-1" / "executor_progress" / "binding.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        # The one key that version does not write.
        record.pop("ended", None)
        path.write_text(json.dumps(record), encoding="utf-8")

        self.assertEqual(read_progress_binding(self.paths, "run", "run-1")["state"], "closed")
        self.assertEqual(self.active(), 0)
        # It does not say whether a block or an end closed it, so work that goes on opens it, as that version does.
        self.assertEqual(self.look(process_status="running")["binding"]["state"], "active")
