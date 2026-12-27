from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from _local_package import load_local_package
from _cli_harness import run_cli
from _platform_support import requires_domain_intelligence_store

load_local_package()
from omh.catalogs.skill_display_names import workflow_title  # noqa: E402
from omh.routing.route_plan import public_workflow_identifier  # noqa: E402
from omh.context_safety import CONTEXT_ARTIFACT_REF_SCHEMA_VERSION
from omh.ingress import CHAT_SOURCES
from omh.paths import OmhPaths, resolve_paths
from omh.routing.owner_preference import (
    empty_owner_preference_state,
    owner_preference_path,
    read_owner_preference,
    record_accepted_explicit_choice,
    write_owner_preference,
)
from omh.profiles.setup import write_setup_profile
from omh.runtime.records import build_wrapper_session_record
from omh.workflows.domain_routing_context import DomainRoutingResolution
from omh.wrapper_contract import (
    build_chat_interaction_payload,
    build_chat_response_from_delegation,
    build_chat_response_from_status,
    build_chat_status_interaction,
    build_status_card_from_status,
    messenger_rendering_contract,
    render_profile_for_source,
)
from omh.wrapper.briefing import build_coding_briefing
from omh.wrapper.continuity import build_continuity_briefing
from omh.wrapper.work_artifact_actions import build_work_artifact_copy_action
from omh.wrapper.localized_copy import detect_copy_locale
from omh.wrapper.native_commands import build_native_command_surface, render_native_command_response
from omh.wrapper.route_hints import build_chat_route_hint_payload
from omh.wrapper.orchestration_guidance import build_omh_orchestration_guidance
from omh.coding.pi_family_interop import RUNTIME_CONFIG_FILES, RUNTIME_HOME


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


_decode_wrapper_json: Callable[[str], object] = json.loads


class FiveIssueWrapperSurfaceTests(unittest.TestCase):
    """Wrapper integration uses real metadata producers, never native-success fixtures."""

    def record(self, value: object) -> dict[str, object]:
        from omh.coding.fanout_failure_diagnostics import is_string_map
        self.assertTrue(is_string_map(value))
        assert is_string_map(value)
        return value

    def rows(self, value: object) -> list[object]:
        from omh.coding.fanout_failure_diagnostics import is_object_list
        self.assertTrue(is_object_list(value))
        assert is_object_list(value)
        return value

    def actions(self, value: object) -> dict[str, dict[str, object]]:
        return {str(self.record(row)["id"]): self.record(row) for row in self.rows(value)}

    def test_k1_board_action_reaches_prepare_status_tool_without_authority(self) -> None:
        from test_agent_board_kanban import AgentBoardFoundation, request
        fixture = AgentBoardFoundation()
        with mock.patch("subprocess.Popen", side_effect=AssertionError("chat cannot launch")):
            payload = build_chat_interaction_payload("agent-board coordinate durable work", source="discord")
        response = self.record(payload["chat_response"])
        actions = self.actions(response["actions"])
        prepare = self.record(actions["prepare_agent_board_card"]["payload"])
        self.assertEqual(prepare.get("tool_name"), "omh_agent_board")
        self.assertEqual(prepare["execution_policy"], "prepare_only")
        self.assertEqual(prepare["arguments"], {"action": "prepare"})
        self.assertEqual(prepare["required_input"], ["request_id", "coordination", "operation", "board", "profile", "arguments"])
        choices = self.record(prepare["coordination_options"])
        self.assertEqual(choices, {"durable": "kanban", "bounded_research": "delegation"})
        for coordination, expected in choices.items():
            source = request() if coordination == "durable" else request(
                "research", "research-1", {"tasks": [{"goal": "bounded", "context": "parent"}]},
                coordination=coordination)
            result = fixture.prepare(fixture.board(), source, schemas={})
            self.assertEqual(result["route"], expected)
            self.assertEqual(result["state"], "unavailable")
            self.assertIsNone(result["native_action"])
        status = self.record(actions["refresh_status"]["payload"])
        self.assertEqual(status["tool_name"], "omh_agent_board")
        self.assertEqual(status["arguments"], {"action": "status"})
        self.assertEqual(status["required_input"], ["request_id"])
        self.assertEqual(self.record(response["state"])["phase"], "agent_board_prepared")

    def test_l6_lifecycle_action_uses_current_operation_registry_and_real_cli(self) -> None:
        from omh.workflows.workflow_artifact_operations import WORKFLOW_ARTIFACT_OPERATIONS
        from test_lifecycle_growth_upstream import audience, promotion
        payload = build_chat_interaction_payload("lifecycle-growth prepare an onboarding experiment", source="slack")
        response = self.record(payload["chat_response"])
        action = self.actions(response["actions"])["prepare_lifecycle_growth"]
        binding = self.record(action["payload"])
        self.assertEqual(binding.get("command_prefix"), ["omh", "runtime", "workflow-artifact", "lifecycle-growth"])
        self.assertEqual(binding["operations"], list(WORKFLOW_ARTIFACT_OPERATIONS["lifecycle-growth"]))
        self.assertEqual(binding["execution_policy"], "metadata_only")
        command = self.rows(binding["command_prefix"])
        samples = {"audience": audience(), "promote": promotion(), "graduate": {
            "lifecycle_growth_id": "launch-a", "rollout_observed_state": "complete",
            "evidence_refs": ["rollout-a"], "rollback_conditions_state": "satisfied"}}
        for operation, sample in samples.items():
            with TemporaryDirectory(prefix="wrapper-lifecycle-") as temporary:
                home = Path(temporary)
                code, output, error = run_cli([
                    "--omh-home", str(home / "omh"), "--hermes-home", str(home / "hermes"),
                    *[str(part) for part in command[1:]], operation, "--input", "-",
                ], stdin_text=json.dumps(sample))
                self.assertEqual(code, 0, error)
                result = self.record(self.record(_decode_wrapper_json(output))["result"])
                self.assertEqual(result["status"], "prepared_not_observed")
                self.assertFalse((home / "omh").exists())
            self.assertFalse(home.exists())
        self.assertEqual(self.record(response["state"])["artifact_schema"], "lifecycle_growth_card/v1")

    def test_k2_k6_board_status_reads_only_and_preserves_each_evidence_state(self) -> None:
        from omh.wrapper import contract
        from test_agent_board_kanban import AgentBoardFoundation, request
        self.assertTrue(hasattr(contract, "build_agent_board_status_interaction"), "missing native board wrapper status")
        fixture = AgentBoardFoundation()
        board = fixture.board()
        _ = fixture.prepare(board, schemas={})

        def check(expected: str, *, in_flight: bool = False) -> dict[str, object]:
            before = board.snapshot()
            with mock.patch("subprocess.Popen", side_effect=AssertionError("status cannot launch")):
                payload = contract.build_agent_board_status_interaction(board.status("qa-create-1"), source="discord")
            self.assertEqual(board.snapshot(), before)
            response = self.record(payload["chat_response"])
            state = self.record(response["state"])
            actual = self.record(state["agent_board"])
            self.assertEqual(actual, dict(board.status("qa-create-1")))
            self.assertEqual(actual["state"], expected)
            self.assertEqual(actual["in_flight"], in_flight)
            self.assertIsNone(actual["native_action"])
            self.assertFalse(state["execution_observed"])
            self.assertEqual((state["review_status"], state["ci_status"], state["merge_status"]), ("not_observed",) * 3)
            self.assertNotIn("PRIVATE_BOARD_BODY", json.dumps(payload))
            self.assertEqual(self.record(payload["status_card"])["steps"], self.record(response["status_card"])["steps"])
            for step in self.rows(self.record(payload["status_card"])["steps"]):
                self.assertEqual(set(self.record(step)), {"id", "label", "state", "detail"})
            return actual

        unavailable = check("unavailable")
        self.assertIn("kanban_create", self.rows(unavailable["missing_capabilities"]))
        prepared = fixture.prepare(board, request(arguments={"title": "PRIVATE_BOARD_BODY", "assignee": "qa-profile"}))
        # A changed create digest is denied; use a fresh board for the lifecycle.
        self.assertEqual(prepared["state"], "denied")
        board = fixture.board()
        prepared = fixture.prepare(board, request(arguments={"title": "PRIVATE_BOARD_BODY", "assignee": "qa-profile"}))
        _ = check("prepared")
        self.assertTrue(fixture.begin(board, prepared))
        _ = check("prepared", in_flight=True)
        _ = fixture.observe(board, prepared, {"ok": True, "task_id": "T-native", "status": "ready"})
        observed = check("observed")
        self.assertEqual(observed["observed_receipts"], board.status("qa-create-1")["observed_receipts"])
        for result, expected in (({"error": "PRIVATE_BOARD_BODY"}, "failed"),):
            board = fixture.board()
            prepared = fixture.prepare(board)
            self.assertTrue(fixture.begin(board, prepared))
            _ = fixture.observe(board, prepared, result)
            self.assertTrue(check(expected)["requires_reconciliation"])
        board = fixture.board()
        _ = fixture.prepare(board, request(expected_observation_ref="observation:9"))
        _ = check("denied")

    def test_k6_installed_bridge_status_is_directly_renderable_after_restart(self) -> None:
        from omh.wrapper import contract
        from test_agent_board_plugin import HOOKS, bridge_api, host, native_action
        from five_issue_cases.kanban import request, supplied_schemas
        with TemporaryDirectory(prefix="wrapper-board-bridge-") as temporary:
            home = Path(temporary)
            bridge = bridge_api().AgentBoardBridge(home, root_identity="fixture-root")
            prepared = bridge.prepare(request(), host=host(), schemas=supplied_schemas(), hooks=HOOKS)
            action = native_action(prepared)
            self.assertIsNone(bridge.pre(host=host("create"), schemas=supplied_schemas(), hooks=HOOKS, **action))
            receipt = bridge.post(host=host("create"), **action, result='{"ok":true,"task_id":"T1","status":"ready"}')
            self.assertIsNotNone(receipt)
            restarted = bridge_api().AgentBoardBridge(home, root_identity="fixture-root")
            status = restarted.status("qa-board", "qa-create-1")
            payload = contract.build_agent_board_status_interaction(status)
            self.assertEqual(self.record(payload["status"])["observed_receipts"], [receipt])
            before = json.dumps(prepared, sort_keys=True)
            preview = contract.build_agent_board_status_interaction(prepared)
            self.assertIsNone(self.record(preview["status"])["native_action"])
            self.assertEqual(json.dumps(prepared, sort_keys=True), before)
            self.assertNotIn("qa-task", json.dumps(preview))
        self.assertFalse(home.exists())

    def test_c5_d1_fanout_status_preserves_bound_capacity_diagnostic_and_legacy(self) -> None:
        from omh.wrapper import contract
        from omh.coding.fanout_capacity import AdmissionBinding, AdmissionReceipt, CapacityTrip, capacity_fields
        from omh.workflows.observation_journal import append_observation_event
        from test_fanout_diagnostic_views import ATTEMPT, FANOUT, RUN, UNIT, diagnostic, event
        self.assertTrue(hasattr(contract, "build_fanout_status_interaction"), "missing observed fanout wrapper status")
        with TemporaryDirectory(prefix="wrapper-fanout-") as temporary:
            paths = resolve_paths(Path(temporary) / "omh", Path(temporary) / "hermes")
            expected = diagnostic()
            _ = append_observation_event(paths, dict(event("worker_dispatch", status="observed")))
            _ = append_observation_event(paths, dict(event(diag=expected)))
            binding = AdmissionBinding("codex", FANOUT, UNIT, RUN, 1, "a" * 40, "worktree-core", "invocation-one", ATTEMPT)
            trip = CapacityTrip(AdmissionReceipt("fixture", "fixture/v1", binding, True, 3), 2)
            capacity = capacity_fields(binding, trip, status="executor_capacity_rejected", process_started=True)
            _ = append_observation_event(paths, dict(event("capacity_admission_observed"), capacity=capacity, invocation_id="invocation-one"))
            before = {path: path.read_bytes() for path in paths.omh_home.rglob("*") if path.is_file()}
            with mock.patch("subprocess.Popen", side_effect=AssertionError("legacy status cannot launch")):
                payload = contract.build_fanout_status_interaction(paths, fanout_id=FANOUT, unit_id=UNIT, source="slack")
            self.assertEqual(before, {path: path.read_bytes() for path in paths.omh_home.rglob("*") if path.is_file()})
            response = self.record(payload["chat_response"])
            roster = self.record(self.record(response["state"])["fanout_status"])
            units = self.rows(roster["units"])
            self.assertEqual(len(units), 1)
            unit = self.record(units[0])
            self.assertEqual(unit["capacity"], capacity)
            self.assertEqual(unit["failure_diagnostic"], expected)
            self.assertFalse(unit["process_succeeded"])
            self.assertFalse(self.record(unit["resume"])["available"])
            self.assertNotIn("copy_fanout_resume", self.actions(response["actions"]))
            steps = self.rows(self.record(payload["status_card"])["steps"])
            self.assertEqual(self.record(steps[0])["state"], unit["lifecycle_state"])
            self.assertEqual(set(self.record(steps[0])), {"id", "label", "state", "detail"})
            with self.assertRaises(ValueError):
                _ = contract.build_fanout_status_interaction(paths, fanout_id=FANOUT, unit_id="foreign")
        self.assertFalse(Path(temporary).exists())

    def test_s2_fanout_wrapper_uses_real_selected_resume_projection(self) -> None:
        from omh.wrapper import contract
        from omh.coding.fanout_status import project_fanout_status
        from five_issue_cases import sessions
        self.assertTrue(hasattr(contract, "build_fanout_status_interaction"), "missing observed fanout wrapper status")
        checked: list[str] = []

        def inspect_status(
            paths: OmhPaths, fanout_id: str, *, unit_id: str | None = None, allow_unconfined: bool = False,
        ) -> dict[str, object]:
            # The wrapper takes no `--allow-unconfined`, so it is compared with the
            # projection made without one; the fixture still gets what it asked for.
            projected: dict[str, object] = project_fanout_status(
                paths, fanout_id, unit_id=unit_id, allow_unconfined=allow_unconfined,
            )
            expected: dict[str, object] = project_fanout_status(paths, fanout_id, unit_id=unit_id)
            for item in self.rows(expected["units"]):
                unit = self.record(item)
                selected_id = str(unit["unit_id"])
                resume = self.record(unit["resume"])
                payload = contract.build_fanout_status_interaction(paths, fanout_id=fanout_id, unit_id=selected_id)
                response = self.record(payload["chat_response"])
                actions = self.actions(response["actions"])
                if resume["available"]:
                    action = self.record(actions["copy_fanout_resume"]["payload"])
                    self.assertEqual(action, {"fanout_id": fanout_id, "unit_id": selected_id, **resume})
                    self.assertEqual(action["execution_policy"], "copy_only")
                else:
                    self.assertNotIn("copy_fanout_resume", actions)
                checked.append(selected_id)
            return projected

        # The producer still executes its actual reader/CLI and real local protocol
        # processes. The observer adds wrapper assertions without replacing evidence.
        with mock.patch.object(sessions, "project_fanout_status", side_effect=inspect_status):
            result = sessions.run_case("S2")
        self.assertTrue(result["pass"], result["blocked_reason"])
        self.assertFalse(result["provenance"]["native_available"])
        self.assertTrue(result["cleanup"]["verified_absent"])
        self.assertEqual(set(checked), {"a", "b"})


class DomainContextAttachmentTests(unittest.TestCase):
    def test_auto_clarification_resolves_private_domain_context_once(self) -> None:
        binding = mock.Mock()
        binding_factory = mock.Mock(return_value=binding)
        with mock.patch(
            "omh.wrapper.contract.resolve_domain_routing_context_result",
            return_value=DomainRoutingResolution("absent", "no_match"),
        ) as resolver:
            payload = build_chat_interaction_payload(
                "something feels off",
                source="discord",
                source_metadata={},
                _host_project_binding_factory=binding_factory,
            )

        self.assertEqual(payload["mode"], "clarify")
        self.assertEqual(
            (binding_factory.call_count, resolver.call_count, binding.close.call_count),
            (1, 1, 1),
        )

    def test_explicit_non_clarification_modes_do_not_resolve_private_domain_context(self) -> None:
        message = "something feels off"

        for mode in ("delegate", "plan", "route"):
            with self.subTest(mode=mode):
                binding = mock.Mock()
                binding_factory = mock.Mock(return_value=binding)
                with mock.patch(
                    "omh.wrapper.contract.resolve_domain_routing_context_result",
                    return_value=DomainRoutingResolution("absent", "no_match"),
                ) as resolver:
                    payload = build_chat_interaction_payload(
                        message,
                        source="discord",
                        mode=mode,
                        source_metadata={},
                        _host_project_binding_factory=binding_factory,
                    )

                self.assertEqual(payload["mode"], mode)
                self.assertEqual(
                    (binding_factory.call_count, resolver.call_count, binding.close.call_count),
                    (0, 0, 0),
                )

    @requires_domain_intelligence_store
    def test_package_attachment_is_applied_only_and_byte_preserving(self) -> None:
        from test_domain_routing_context import _approve_profile, _binding, _repository

        message = "something feels off"
        with TemporaryDirectory() as tmp:
            root = _repository(Path(tmp) / "wrapper-project")
            _approve_profile(root, domain_id="sales", phrase="feels off")
            paths = resolve_paths(root / ".omh", root / ".hermes")
            baseline = build_chat_interaction_payload(
                message,
                source="discord",
                source_metadata={},
                paths=paths,
            )
            applied = build_chat_interaction_payload(
                message,
                source="discord",
                source_metadata={},
                paths=paths,
                _host_project_binding_factory=lambda: _binding(root),
            )

            self.assertNotIn("domain_routing_context", baseline)
            self.assertEqual(
                set(applied["domain_routing_context"]),
                {
                    "schema_version",
                    "workflow_hint",
                    "required_input",
                    "question",
                    "digest",
                    "claim_boundary",
                },
            )
            self.assertEqual(_canonical_bytes(applied["route"]), _canonical_bytes(baseline["route"]))
            self.assertEqual(
                _canonical_bytes(applied["route"].get("candidate_handoff")),
                _canonical_bytes(baseline["route"].get("candidate_handoff")),
            )
            self.assertEqual(
                _canonical_bytes(
                    {
                        key: value
                        for key, value in applied["chat_response"].items()
                        if key not in {"body", "messenger_rendering"}
                    }
                ),
                _canonical_bytes(
                    {
                        key: value
                        for key, value in baseline["chat_response"].items()
                        if key not in {"body", "messenger_rendering"}
                    }
                ),
            )
            self.assertEqual(
                applied["chat_response"]["body"],
                applied["domain_routing_context"]["question"]["text"],
            )
            # Messenger rendering is the body-derived presentation, so it must
            # carry the same selected question rather than stale generic copy.
            self.assertIn(
                applied["domain_routing_context"]["question"]["text"],
                applied["chat_response"]["messenger_rendering"]["fallback_body_text"],
            )

    @requires_domain_intelligence_store
    def test_protected_and_unhealthy_rows_omit_context(self) -> None:
        from test_domain_routing_context import _approve_profile, _binding, _repository

        with TemporaryDirectory() as tmp:
            root = _repository(Path(tmp) / "fail-closed-project")
            _approve_profile(root, domain_id="sales", phrase="feels off")
            paths = resolve_paths(root / ".omh", root / ".hermes")
            profile_path = next(
                (root / ".omh" / "memory" / "domain-intelligence" / "profiles").glob("*.json")
            )
            profile_path.write_bytes(b"\xff")
            unhealthy = build_chat_interaction_payload(
                "something feels off",
                source="discord",
                source_metadata={},
                paths=paths,
                _host_project_binding_factory=lambda: _binding(root),
            )
            with mock.patch(
                "omh.wrapper.contract.resolve_domain_routing_context_result"
            ) as resolver:
                protected = build_chat_interaction_payload(
                    "what's 2+2?",
                    source="discord",
                    source_metadata={},
                    paths=paths,
                    _host_project_binding_factory=lambda: _binding(root),
                )
            resolver.assert_not_called()

            self.assertNotIn("domain_routing_context", unhealthy)
            self.assertNotIn("domain_routing_context", protected)

            binding_factory = mock.Mock()
            protected_without_derivation = build_chat_interaction_payload(
                "what's 2+2?",
                source="discord",
                source_metadata={},
                paths=paths,
                _host_project_binding_factory=binding_factory,
            )
            binding_factory.assert_not_called()
            self.assertNotIn("domain_routing_context", protected_without_derivation)

    @requires_domain_intelligence_store
    def test_cli_mints_binding_from_invocation_cwd(self) -> None:
        from test_domain_routing_context import _approve_profile, _repository

        with TemporaryDirectory() as tmp:
            root = _repository(Path(tmp) / "cli-project")
            nested = root / "src" / "nested"
            nested.mkdir(parents=True)
            _approve_profile(root, domain_id="sales", phrase="feels off")
            base = [
                "--omh-home",
                str(root / ".omh"),
                "--hermes-home",
                str(root / ".hermes"),
            ]
            with mock.patch("omh.commands.chat.Path.cwd", return_value=nested):
                status, stdout, stderr = run_cli(
                    base
                    + [
                        "chat",
                        "interact",
                        "--source",
                        "discord",
                        "--json",
                        "something feels off",
                    ]
                )

            self.assertEqual(status, 0, stderr)
            payload = json.loads(stdout)
            self.assertIn("domain_routing_context", payload)
            self.assertEqual(
                set(payload["domain_routing_context"]),
                {
                    "schema_version",
                    "workflow_hint",
                    "required_input",
                    "question",
                    "digest",
                    "claim_boundary",
                },
            )

    @requires_domain_intelligence_store
    def test_cli_protected_clarifications_ignore_matching_domain_profiles(self) -> None:
        from test_domain_routing_context import _approve_profile, _repository

        messages = (
            "help",
            "show status",
            "operator actions",
            "maintenance status",
        )
        with TemporaryDirectory() as tmp:
            for index, message in enumerate(messages):
                with self.subTest(message=message):
                    root = _repository(Path(tmp) / f"protected-{index}")
                    _approve_profile(root, domain_id="protected", phrase=message)
                    paths = resolve_paths(root / ".omh", root / ".hermes")
                    baseline = build_chat_interaction_payload(
                        message,
                        source="discord",
                        source_metadata={},
                        paths=paths,
                    )
                    base = [
                        "--omh-home",
                        str(root / ".omh"),
                        "--hermes-home",
                        str(root / ".hermes"),
                    ]
                    with mock.patch("omh.commands.chat.Path.cwd", return_value=root):
                        status, stdout, stderr = run_cli(
                            base
                            + [
                                "chat",
                                "interact",
                                "--source",
                                "discord",
                                "--json",
                                message,
                            ]
                        )

                    self.assertEqual(status, 0, stderr)
                    payload = json.loads(stdout)
                    self.assertNotIn("domain_routing_context", payload)
                    self.assertEqual(
                        _canonical_bytes(payload["route"]),
                        _canonical_bytes(baseline["route"]),
                    )
                    self.assertEqual(
                        _canonical_bytes(payload["chat_response"]),
                        _canonical_bytes(baseline["chat_response"]),
                    )

    @requires_domain_intelligence_store
    def test_explicit_delegate_mode_omits_unused_domain_context(self) -> None:
        from test_domain_routing_context import _approve_profile, _binding, _repository

        message = "something feels off"
        with TemporaryDirectory() as tmp:
            root = _repository(Path(tmp) / "delegate-project")
            _approve_profile(root, domain_id="sales", phrase="feels off")
            paths = resolve_paths(root / ".omh", root / ".hermes")
            baseline = build_chat_interaction_payload(
                message,
                source="discord",
                mode="delegate",
                source_metadata={},
                paths=paths,
            )
            contextual = build_chat_interaction_payload(
                message,
                source="discord",
                mode="delegate",
                source_metadata={},
                paths=paths,
                _host_project_binding_factory=lambda: _binding(root),
            )

            self.assertEqual(contextual["mode"], "delegate")
            self.assertNotIn("domain_routing_context", contextual)
            self.assertEqual(
                _canonical_bytes(contextual["chat_response"]),
                _canonical_bytes(baseline["chat_response"]),
            )

            base = [
                "--omh-home",
                str(root / ".omh"),
                "--hermes-home",
                str(root / ".hermes"),
            ]
            with mock.patch("omh.commands.chat.Path.cwd", return_value=root):
                status, stdout, stderr = run_cli(
                    base
                    + [
                        "chat",
                        "interact",
                        "--source",
                        "discord",
                        "--mode",
                        "delegate",
                        "--json",
                        message,
                    ]
                )

            self.assertEqual(status, 0, stderr)
            self.assertNotIn("domain_routing_context", json.loads(stdout))


class MergeStatusCopyCitesReceiptsTests(unittest.TestCase):
    """AC2 for user-facing chat copy (issue #836).

    `safe_summary` already carried the receipt citations while this copy
    asserted "This has been merged." and "CI ... evidence are observed" with
    nothing naming who acted. A rendered success sentence now names the receipt
    and the acting surface, or does not assert the success.
    """

    def _copy(self, next_action: str, *, ci: dict[str, object], merge: dict[str, object]) -> tuple[str, str]:
        card = build_status_card_from_status(
            {
                "run_id": "run-1",
                "next_action": next_action,
                "ci": {"status": "passed", "receipt": ci},
                "merge": {"status": "merged", "receipt": merge},
            }
        )
        return str(card["headline"]), str(card["summary"])

    @staticmethod
    def _receipt(surface: str, *, observed_result: str = "succeeded") -> dict[str, object]:
        return {
            "observed": observed_result != "requested",
            "effect_id": f"{surface}:run-1",
            "receipt_id": f"receipt-{surface}-1",
            "acting_surface": surface,
            "observed_result": observed_result,
            "external_ref": "github-actions",
            "receipt_count": 1,
        }

    def test_merged_copy_names_the_receipt_and_the_acting_surface(self) -> None:
        headline, body = self._copy(
            "report_merged",
            ci=self._receipt("runtime_ci_record"),
            merge=self._receipt("runtime_merge_record"),
        )

        self.assertEqual(headline, "This has been merged.")
        self.assertIn("receipt-runtime_merge_record-1", body)
        self.assertIn("runtime_merge_record", body)
        self.assertIn("receipt-runtime_ci_record-1", body)
        self.assertIn("runtime_ci_record", body)

    def test_merged_copy_without_a_receipt_does_not_assert_the_merge(self) -> None:
        headline, body = self._copy(
            "report_merged",
            ci=self._receipt("runtime_ci_record"),
            merge={},
        )

        self.assertNotIn("has been merged", headline)
        self.assertNotIn("merge evidence are observed", body)
        self.assertIn("No external effect receipt names the surface that merged this", body)

    def test_merged_copy_with_an_unnamed_merge_receipt_does_not_assert_the_merge(self) -> None:
        headline, body = self._copy(
            "report_merged",
            ci=self._receipt("runtime_ci_record"),
            merge=self._receipt("runtime_merge_record", observed_result="unknown"),
        )

        self.assertNotIn("has been merged", headline)
        self.assertIn("No external effect receipt names the surface that merged this", body)

    def test_merge_ready_copy_does_not_claim_ci_passed_without_a_ci_receipt(self) -> None:
        headline, body = self._copy("report_merge_ready", ci={}, merge={})

        # Merge readiness is a local decision, so its own headline still stands.
        self.assertEqual(headline, "This is ready to merge.")
        self.assertNotIn("CI, and", body)
        self.assertIn("No external effect receipt names the surface that ran CI", body)

    def test_merge_ready_copy_cites_the_ci_receipt_when_one_exists(self) -> None:
        headline, body = self._copy(
            "report_merge_ready",
            ci=self._receipt("runtime_ci_record"),
            merge={},
        )

        self.assertEqual(headline, "This is ready to merge.")
        self.assertIn("CI receipt receipt-runtime_ci_record-1 via runtime_ci_record", body)
        self.assertNotIn("is not reported as passed", body)

    def test_localized_chat_copy_carries_no_parallel_merge_or_ci_success_string(self) -> None:
        """The localized copy surfaces have no merge/CI success sentence to keep
        consistent; this pins that, so a future translation cannot reintroduce an
        uncited one outside `_merge_status_copy`."""
        from omh.quality.localized_chat_copy import LOCALIZED_CHAT_COPY_CASES
        from omh.wrapper.localized_copy import _CARD_COPY

        localized_strings = [
            str(value)
            for by_locale in _CARD_COPY.values()
            for copy in by_locale.values()
            for value in (copy.headline, copy.body)
        ]
        localized_strings.extend(
            marker for case in LOCALIZED_CHAT_COPY_CASES for marker in (*case.body_markers, case.headline_marker)
        )

        for text in localized_strings:
            lowered = text.casefold()
            self.assertNotIn("has been merged", lowered)
            self.assertNotIn("ready to merge", lowered)
            self.assertNotIn("ci passed", lowered)


class WrapperContractTests(unittest.TestCase):
    def test_omh_orchestration_guidance_is_optional_for_first_use(self) -> None:
        route = {
            "selected_skill": "ralplan",
            "selected_harness": "planning",
            "native_skill_recommendations": ["native-browser"],
        }

        guidance = build_omh_orchestration_guidance(
            route,
            source_metadata={"user_ref": "u1"},
            paths=None,
        )

        self.assertEqual(guidance["mode"], "guided_first_use")
        self.assertFalse(guidance["confirmation"]["required"])
        self.assertEqual(guidance["native_skill_governance"]["candidate_skills"], ["native-browser"])
        self.assertFalse(guidance["native_skill_governance"]["can_override_omh"])

    def test_omh_orchestration_guidance_becomes_autonomous_after_repeated_acceptance(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            for index in range(2):
                session_path = paths.runtime_wrapper_sessions_dir / f"ws-{index}" / "session.json"
                session_path.parent.mkdir(parents=True)
                session_path.write_text(json.dumps(build_wrapper_session_record({
                    "session_id": f"ws-{index}",
                    "thread_key": f"discord:channel:{index}",
                    "source": "discord",
                    "source_metadata": {"user_ref": "u1"},
                    "message_sha256": "0" * 64,
                    "message_length": 1,
                    "status": "plan_accepted",
                    "decision": "plan_accepted",
                    "route": {"selected_skill": "ralplan", "selected_harness": "planning", "action": "dispatch", "confidence": "high", "score": 12},
                })), encoding="utf-8")

            guidance = build_omh_orchestration_guidance(
                {"selected_skill": "ralplan", "selected_harness": "planning"},
                source_metadata={"user_ref": "u1"},
                paths=paths,
            )

        self.assertEqual(guidance["mode"], "autonomous_pattern")
        self.assertEqual(guidance["next_action"], "continue_omh_orchestration")
        self.assertEqual(guidance["accepted_pattern_count"], 2)

    def test_omh_orchestration_guidance_rejects_forged_or_cancelled_session_records(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            for index, session in enumerate((
                {"status": "plan_accepted", "source_metadata": {"user_ref": "u1"}, "route": {"selected_skill": "ralplan"}},
                {"status": "cancelled", "decision": "plan_cancelled", "source_metadata": {"user_ref": "u1"}, "route": {"selected_skill": "ralplan"}},
            )):
                session_path = paths.runtime_wrapper_sessions_dir / f"forged-{index}" / "session.json"
                session_path.parent.mkdir(parents=True)
                session_path.write_text(json.dumps(session), encoding="utf-8")

            guidance = build_omh_orchestration_guidance(
                {"selected_skill": "ralplan", "selected_harness": "planning"},
                source_metadata={"user_ref": "u1"},
                paths=paths,
            )

        self.assertEqual(guidance["mode"], "guided_first_use")
        self.assertEqual(guidance["accepted_pattern_count"], 0)
    def test_chat_interaction_omits_raw_message_by_default(self) -> None:
        message = "risky refactor with private-token-123"

        payload = build_chat_interaction_payload(message, source="discord")

        serialized = json.dumps(payload)
        self.assertEqual(payload["schema_version"], "chat_interaction/v1")
        self.assertEqual(payload["mode"], "plan")
        self.assertEqual(payload["message_length"], len(message))
        self.assertNotIn(message, serialized)
        self.assertEqual(payload["plan"]["plan"]["task_statement"], "{message}")
        self.assertEqual(payload["chat_response"]["schema_version"], "chat_response/v1")
        self.assertNotIn("omh ", json.dumps(payload["chat_response"]).lower())

    def test_chat_interaction_include_message_is_explicit_stdout_policy(self) -> None:
        message = "risky refactor with private-token-123"

        payload = build_chat_interaction_payload(message, source="discord", include_message=True)

        self.assertEqual(payload["message"], message)
        self.assertEqual(payload["redaction_policy"], "stdout_includes_message")
        self.assertEqual(payload["plan"]["plan"]["task_statement"], message)

    def test_interaction_applies_omh_skill_policy_before_native_recommendations(self) -> None:
        policy = {
            "schema_version": "skill_governance_policy/v1",
            "project": {"skills": ["code-review"]},
            "native_hermes": {"skills": ["native-browser"]},
        }

        payload = build_chat_interaction_payload(
            "plan a product change",
            source="discord",
            skill_policy=policy,
        )

        self.assertEqual(payload["route"]["selected_skill"], "code-review")
        self.assertEqual(payload["route"]["native_skill_recommendations"], ["native-browser"])
        self.assertNotEqual(payload["route"]["selected_skill"], "native-browser")

    def test_event_metadata_is_canonical_and_thread_key_is_stable(self) -> None:
        event = {
            "event": {
                "id": "drop-me",
                "text": "diagnose installation health",
                "channel": "c1",
                "user": "u1",
                "ts": "123.4",
            },
            "unsupported": "nope",
        }

        payload = build_chat_interaction_payload(event, source="slack", source_metadata={"source_event_id": "m1", "raw": "drop"})

        self.assertEqual(payload["source_metadata"]["source_event_id"], "m1")
        self.assertEqual(payload["source_metadata"]["channel_ref"], "c1")
        self.assertEqual(payload["source_metadata"]["user_ref"], "u1")
        self.assertEqual(payload["source_metadata"]["timestamp"], "123.4")
        self.assertNotIn("raw", payload["source_metadata"])
        self.assertEqual(payload["thread_key"], "slack:c1:m1")

    def test_route_hint_payload_is_metadata_only_and_wrapper_renderable(self) -> None:
        message = "Users report a checkout bug"

        payload = build_chat_route_hint_payload(
            message,
            source="discord",
            source_metadata={"channel_ref": "c1", "user_ref": "u1"},
        )

        self.assertEqual(payload["schema_version"], "chat_route_hint/v1")
        self.assertEqual(payload["route_hint"]["schema_version"], "omh_route_hint/v1")
        self.assertEqual(payload["route_hint"]["primary_workflow"], "feedback-triage")
        self.assertEqual(payload["route_decision"]["schema_version"], "route_decision/v1")
        self.assertEqual(payload["route_decision"]["selected_skill"], "feedback-triage")
        self.assertEqual(payload["chat_response"]["state"]["selected_workflow"], "feedback-triage")
        self.assertEqual(payload["generic_tool_checkpoint"]["schema_version"], "omh_generic_tool_checkpoint/v1")
        self.assertIn("prep/status/learning", payload["generic_tool_checkpoint"]["body"])
        checkpoint_routes = {
            route["tool_family"]: route for route in payload["generic_tool_checkpoint"]["routes"]
        }
        self.assertEqual(checkpoint_routes["image_tools"]["primary_workflow"], "img-summary")
        self.assertEqual(checkpoint_routes["file_tools"]["primary_workflow"], "materials-package")
        # The checkpoint card names workflows the reader is told to prefer over
        # a generic tool, so it emits installed-skill identifiers (#1249).
        # Non-ULW entries like `source-finder` are unchanged.
        self.assertEqual(checkpoint_routes["search_tools"]["primary_workflow"], "ulw-research")
        self.assertIn("source-finder", checkpoint_routes["search_tools"]["preferred_workflows"])
        self.assertEqual(checkpoint_routes["coding_tools"]["primary_workflow"], "ulw-work")
        self.assertIn("prep/status/learning", payload["chat_response"]["body"])
        self.assertNotIn("generic_tool_checkpoint", payload["chat_response"]["state"])
        self.assertEqual(payload["chat_response"]["messenger_rendering"]["profile"], "discord")
        self.assertIn("prep/status/learning", payload["chat_response"]["messenger_rendering"]["checkpoint_text"])
        self.assertIn(
            "generic_tool_checkpoint_path",
            payload["wrapper_contract"],
        )
        self.assertTrue(payload["wrapper_contract"]["safe_to_render_without_shell_approval"])
        action_ids = {action["id"] for action in payload["chat_response"]["actions"]}
        self.assertIn("open_workflow", action_ids)
        self.assertIn("route_for_me", action_ids)
        self.assertIn("open_picker", action_ids)
        self.assertNotIn(message, json.dumps(payload))

    def test_route_hint_rendering_honors_explicit_limited_markdown_for_generic_sources(self) -> None:
        # Eleven of the fourteen Hermes-supported platforms reach OMH as
        # `generic`; `source_metadata={"render_profile": ...}` is their only
        # route to messenger-safe rendering. Parity with a natively limited
        # source is the contract.
        message = "please review my pull request diff"

        limited = build_chat_route_hint_payload(
            message,
            source="generic",
            source_metadata={"render_profile": "limited_markdown"},
        )["chat_response"]["messenger_rendering"]
        discord = build_chat_route_hint_payload(message, source="discord")["chat_response"][
            "messenger_rendering"
        ]

        # Non-emptiness before shape: comparing two empty dicts proves nothing.
        self.assertTrue(limited)
        self.assertTrue(discord)
        self.assertTrue(limited["body_text"].strip())
        self.assertTrue(limited["body_blocks"])
        self.assertEqual(limited["render_profile"], "limited_markdown")
        self.assertEqual(discord["render_profile"], "limited_markdown")
        # `profile` is the deprecated raw source echo, and `chunking` carries
        # a real per-platform character ceiling: `generic` has no known hard
        # cap even when it opts into the limited render profile, so it stays
        # on the generic ceiling while `discord` gets Discord's real one.
        # Those two fields are the only ones allowed to vary.
        self.assertEqual(limited["profile"], "generic")
        self.assertEqual(discord["profile"], "discord")
        self.assertEqual(limited["chunking"]["max_recommended_chars"], 1600)
        self.assertEqual(limited["chunking"]["hard_limit_chars"], 1800)
        self.assertEqual(discord["chunking"]["max_recommended_chars"], 1700)
        self.assertEqual(discord["chunking"]["hard_limit_chars"], 1900)
        self.assertEqual(
            {key: value for key, value in limited.items() if key not in ("profile", "chunking")},
            {key: value for key, value in discord.items() if key not in ("profile", "chunking")},
        )

    def test_route_hint_rendering_keeps_rich_markdown_for_generic_without_metadata(self) -> None:
        message = "please review my pull request diff"

        payload = build_chat_route_hint_payload(message, source="generic")
        response = payload["chat_response"]
        rendering = response["messenger_rendering"]

        self.assertTrue(rendering)
        self.assertTrue(response["body"].strip())
        self.assertEqual(rendering["render_profile"], "rich_markdown")
        # Regression pin: the rich path must render the untransformed body
        # exactly as it did before the route-hint rendering fix.
        self.assertEqual(rendering["body_text"], response["body"])
        self.assertEqual(rendering["transforms_applied"], [])

    def test_route_hint_rendering_runs_the_messenger_safe_body_under_the_limited_profile(self) -> None:
        # The generated route-hint prose never contains a table, so the safe-body
        # transform is proved through the one body fragment a wrapper can carry
        # arbitrary Markdown into: the generic-tool checkpoint.
        checkpoint_body = "\n".join(
            [
                "Route table follows.",
                "| Surface | Result |",
                "| --- | --- |",
                "| Discord | convert to bullets |",
            ]
        )
        message = "please review my pull request diff"

        with mock.patch(
            "omh.wrapper.route_hints.awareness_generic_tool_checkpoint_payload",
            return_value={"body": checkpoint_body},
        ):
            limited = build_chat_route_hint_payload(message, source="discord")["chat_response"]
            rich = build_chat_route_hint_payload(message, source="hermes")["chat_response"]

        limited_rendering = limited["messenger_rendering"]
        rich_rendering = rich["messenger_rendering"]
        self.assertTrue(limited_rendering["body_text"].strip())
        self.assertTrue(rich_rendering["body_text"].strip())
        self.assertIn("markdown_table_to_bullets", limited_rendering["transforms_applied"])
        self.assertNotIn("| --- |", limited_rendering["body_text"])
        self.assertIn("- Discord: Result: convert to bullets", limited_rendering["body_text"])
        self.assertIn("bullet", [block["type"] for block in limited_rendering["body_blocks"]])
        # The unsafe source body is preserved for rich surfaces and for wrappers
        # that read `body` directly.
        self.assertIn("| --- |", limited["body"])
        self.assertEqual(rich_rendering["transforms_applied"], [])
        self.assertIn("| --- |", rich_rendering["body_text"])
        self.assertIn("- Discord: Result: convert to bullets", rich_rendering["fallback_body_text"])

    def test_route_hint_rendering_extends_v1_without_dropping_existing_keys(self) -> None:
        rendering = build_chat_route_hint_payload("please review my pull request diff", source="discord")[
            "chat_response"
        ]["messenger_rendering"]

        self.assertTrue(rendering)
        self.assertEqual(rendering["schema_version"], "messenger_route_hint_rendering/v1")
        self.assertLessEqual(
            {
                "schema_version",
                "profile",
                "title",
                "body_text",
                "checkpoint_text",
                "primary_action",
                "secondary_actions",
            },
            set(rendering),
        )
        self.assertLessEqual(
            {"render_profile", "body_blocks", "fallback_body_text", "transforms_applied", "chunking"},
            set(rendering),
        )
        # Discord now gets its own real per-platform ceiling here, not the old
        # one-size-fits-all 1800 advisory number.
        self.assertEqual(rendering["chunking"]["max_recommended_chars"], 1700)
        self.assertEqual(rendering["chunking"]["hard_limit_chars"], 1900)

    def test_cached_interaction_copy_carries_chunked_body_texts_without_aliasing(self) -> None:
        # The cached interaction path hands each caller a copy built from a
        # fixed key set; a set that misses `chunked_body_texts` gives
        # cache-path consumers payloads without the field, and passing the
        # lru-cached list through uncopied would alias it across callers.
        message = "please review my pull request diff"
        first = build_chat_interaction_payload(message, source="discord")
        second = build_chat_interaction_payload(message, source="discord")

        first_chunks = first["chat_response"]["messenger_rendering"]["chunked_body_texts"]
        second_chunks = second["chat_response"]["messenger_rendering"]["chunked_body_texts"]
        self.assertTrue(first_chunks)
        self.assertEqual(first_chunks, second_chunks)
        self.assertIsNot(first_chunks, second_chunks)
        # Mutating one caller's copy must not leak into the shared cache.
        expected = list(second_chunks)
        first_chunks.append("mutated")
        third = build_chat_interaction_payload(message, source="discord")
        self.assertEqual(
            third["chat_response"]["messenger_rendering"]["chunked_body_texts"], expected
        )

    def test_route_hint_payload_rejects_sources_outside_the_chat_source_registry(self) -> None:
        with self.assertRaises(ValueError) as raised:
            build_chat_route_hint_payload("please review my pull request diff", source="whatsapp")
        self.assertIn("unsupported chat route hint source", str(raised.exception))

        for source in CHAT_SOURCES:
            with self.subTest(source=source):
                payload = build_chat_route_hint_payload("please review my pull request diff", source=source)
                self.assertEqual(payload["source"], source)
                self.assertIn(
                    payload["chat_response"]["messenger_rendering"]["render_profile"],
                    {"limited_markdown", "rich_markdown"},
                )

    def test_render_profile_for_source_coerces_an_explicit_unknown_profile_to_limited(self) -> None:
        # An adapter that sends the key at all has told us the surface is narrow.
        # A typo must not silently upgrade it to rich Markdown.
        self.assertEqual(
            render_profile_for_source("generic", {"render_profile": "limted_markdown"}),
            "limited_markdown",
        )
        self.assertEqual(
            render_profile_for_source("hermes", {"render_profile": "html"}),
            "limited_markdown",
        )
        # Absent, empty, or whitespace-only metadata keeps the source default in
        # both directions.
        self.assertEqual(render_profile_for_source("generic", None), "rich_markdown")
        self.assertEqual(render_profile_for_source("generic", {}), "rich_markdown")
        self.assertEqual(render_profile_for_source("generic", {"render_profile": "   "}), "rich_markdown")
        self.assertEqual(render_profile_for_source("discord", {}), "limited_markdown")
        self.assertEqual(
            render_profile_for_source("discord", {"render_profile": "rich_markdown"}),
            "rich_markdown",
        )

    def test_route_hint_payload_prioritizes_missed_route_feedback(self) -> None:
        message = "missed route: Hermes skipped OMH for my image request with secret-token-123"

        payload = build_chat_route_hint_payload(message, source="discord")

        self.assertEqual(payload["route_hint"]["primary_workflow"], "workflow-learning")
        self.assertEqual(payload["route_hint"]["primary_next_action"], "record_missed_route")
        self.assertEqual(payload["chat_response"]["state"]["selected_workflow"], "workflow-learning")
        self.assertEqual(payload["chat_response"]["state"]["next_action"], "record_missed_route")
        self.assertIn("workflow-learning", payload["chat_response"]["body"])
        self.assertIn("record_missed_route", json.dumps(payload["route_hint"]))
        self.assertNotIn(message, json.dumps(payload))
        self.assertNotIn("secret-token-123", json.dumps(payload))

    def test_retired_design_quality_phrase_opens_the_visual_qa_card(self) -> None:
        payload = build_chat_interaction_payload("ui ux pro max website design and layout validation", source="discord")

        response = payload["chat_response"]
        actions = {action["id"]: action for action in response["actions"]}
        self.assertEqual(response["kind"], "visual_qa")
        self.assertEqual(response["state"]["selected_workflow"], "visual-qa")
        self.assertEqual(response["state"]["next_action"], "prepare_visual_qa")
        self.assertIn("prepare_visual_qa", actions)
        self.assertNotIn("prepare_design_quality_gate", actions)
        self.assertNotIn("prepare_material_package", actions)

    def test_route_hint_payload_has_picker_fallback_when_no_hint_matches(self) -> None:
        payload = build_chat_route_hint_payload("zzzzzz", source="slack")

        self.assertEqual(payload["route_hint"]["status"], "no_hint")
        self.assertEqual(payload["chat_response"]["kind"], "no_route_hint")
        self.assertEqual(payload["chat_response"]["state"]["selected_workflow"], "")
        self.assertEqual(payload["generic_tool_checkpoint"]["schema_version"], "omh_generic_tool_checkpoint/v1")
        self.assertIn("Before generic tools", payload["generic_tool_checkpoint"]["body"])
        self.assertIn("Before generic tools", payload["chat_response"]["body"])
        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertIn("open_picker", actions)
        self.assertIn("clarify", actions)
        self.assertNotIn("zzzzzz", json.dumps(payload))

    def test_route_hint_payload_opens_picker_for_catalog_questions(self) -> None:
        message = "what OMH workflows are available?"

        payload = build_chat_route_hint_payload(message, source="discord")

        self.assertEqual(payload["route_hint"]["status"], "hinted")
        self.assertTrue(payload["route_hint"]["catalog_question"])
        self.assertEqual(payload["route_hint"]["primary_workflow"], "oh-my-hermes")
        self.assertEqual(payload["route_hint"]["primary_next_action"], "choose_skill")
        self.assertEqual(payload["chat_response"]["kind"], "workflow_route_hint")
        self.assertEqual(payload["chat_response"]["headline"], "[omh] workflow picker is ready.")
        self.assertTrue(payload["chat_response"]["state"]["route_hint"]["catalog_question"])
        self.assertIn("instead of asking for shell approval", payload["chat_response"]["body"])
        actions = payload["chat_response"]["actions"]
        self.assertEqual([action["id"] for action in actions], ["open_workflow", "route_for_me"])
        self.assertEqual(actions[0]["submit_text"], "./omh")
        backend_commands = payload["wrapper_contract"]["next_backend_commands"]
        self.assertEqual([command["id"] for command in backend_commands], ["open_workflow", "route_for_me"])
        self.assertEqual(backend_commands[0]["command"], "omh chat interact --source <source> --json ./omh")
        self.assertNotIn(message, json.dumps(payload))

    def test_chat_interaction_renders_task_abstraction_card_without_cli_copy(self) -> None:
        message = (
            "Reproduce this Hermes and Friren setup on another MacBook, backup the state to private GitHub, "
            "and transfer the Discord gateway without duplicate responders."
        )

        payload = build_chat_interaction_payload(message, source="discord")

        self.assertEqual(payload["schema_version"], "chat_interaction/v1")
        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["route"]["selected_skill"], "agent-ops-review")
        self.assertEqual(payload["route"]["task_card"]["schema_version"], "omh_task_card/v1")
        self.assertEqual(payload["route"]["task_card"]["task_type"], "runtime_portability")
        self.assertEqual(payload["chat_response"]["kind"], "task_card")
        self.assertEqual(payload["chat_response"]["state"]["task_card"]["route_level"], "task_abstraction")
        self.assertEqual(payload["next_action"], "prepare_agent_ops_review")
        self.assertIn("runtime portability", payload["chat_response"]["body"])
        self.assertIn("not a migration workflow", payload["chat_response"]["body"])
        self.assertIn("encrypt before private GitHub upload", payload["chat_response"]["body"])
        self.assertNotIn("omh migration", json.dumps(payload).lower())
        self.assertNotIn(message, json.dumps(payload))

    def test_chat_interaction_renders_omh_maintenance_card_without_coding_handoff(self) -> None:
        for command in ("update", "uninstall"):
            with self.subTest(command=command):
                payload = build_chat_interaction_payload(f"omh {command}", source="discord")

                self.assertEqual(payload["schema_version"], "chat_interaction/v1")
                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], "oh-my-hermes")
                self.assertEqual(payload["route"]["task_card"]["task_type"], "omh_cli_maintenance")
                self.assertEqual(payload["route"]["task_card"]["route_level"], "operator_maintenance_command")
                self.assertEqual(payload["chat_response"]["kind"], "task_card")
                self.assertEqual(payload["next_action"], f"run_omh_{command}")
                self.assertIn(f"maintenance {command} path", payload["chat_response"]["body"])
                self.assertIn("code changes require a separate request", payload["chat_response"]["body"])
                self.assertIn("run requested command", payload["chat_response"]["body"])
                self.assertIn("Hermes reload", payload["chat_response"]["claim_boundary"])
                self.assertIn("coding work", payload["chat_response"]["claim_boundary"])
                self.assertNotIn("prepare_coding_handoff", json.dumps(payload))

    def test_chat_interaction_surfaces_target_change_notice_without_overclaiming(self) -> None:
        notice = {
            "schema_version": "omh_target_change_notice/v1",
            "action": "ask_to_apply_target_change",
            "headline": "Hermes target setup changed.",
            "body": "I now see multiple Hermes agent targets for this workspace. Please confirm before I persist the target registry update.",
            "target_id": "hermes-123",
            "topology": {
                "schema_version": "omh_target_topology/v1",
                "mode": "multi_agent_targets",
                "transition": "single_to_multi",
                "active_agent_count": 2,
                "requires_skill_scope_awareness": True,
            },
            "apply_payload": {
                "schema_version": "omh_target_apply_payload/v1",
                "source": "chat:discord",
                "source_metadata": {
                    "agent_ref": "agent-b",
                    "hermes_home": "/tmp/hermes-b",
                    "agent_count": "2",
                },
                "persistence_contract": "Pass this source_metadata back to the OMH wrapper backend with target-change apply enabled; no raw chat prompt is required.",
            },
            "persistence": "pending_user_confirmation",
            "claim_boundary": "Target topology is setup evidence only; it does not prove another Hermes agent executed this workflow.",
        }

        payload = build_chat_interaction_payload("risky refactor", source="discord", target_notice=notice)

        actions = {action["id"] for action in payload["chat_response"]["actions"]}
        self.assertEqual(payload["target_notice"]["action"], "ask_to_apply_target_change")
        self.assertEqual(payload["target_topology"]["transition"], "single_to_multi")
        self.assertEqual(payload["chat_response"]["state"]["target_topology"]["active_agent_count"], 2)
        self.assertIn("show_target_status", actions)
        self.assertIn("apply_target_change", actions)
        apply_action = next(action for action in payload["chat_response"]["actions"] if action["id"] == "apply_target_change")
        self.assertEqual(apply_action["payload"]["target_observation"]["source_metadata"]["agent_ref"], "agent-b")
        self.assertNotIn("message", json.dumps(apply_action["payload"]))
        self.assertIn("Target topology is setup evidence only", payload["chat_response"]["claim_boundary"])
        rendering = payload["chat_response"]["messenger_rendering"]
        self.assertIn("multiple Hermes agent targets", rendering["body_preview"])
        self.assertIn("Target topology is setup evidence only", rendering["claim_boundary"])

    def test_delegate_mode_adds_continuity_briefing_to_chat_response(self) -> None:
        payload = build_chat_interaction_payload(
            "implement a focused parser fix in src/omh/parser.py and update tests",
            source="discord",
            mode="delegate",
        )

        briefing = payload["chat_response"]["continuity_briefing"]
        self.assertEqual(
            set(briefing),
            {
                "schema_version",
                "workspace",
                "resume",
                "memory",
                "headline",
                "lines",
                "next_action",
                "claim_boundary",
            },
        )
        self.assertEqual(briefing["schema_version"], "continuity_briefing/v1")
        self.assertEqual(
            set(briefing["workspace"]),
            {"reuse", "required", "current"},
        )
        self.assertIn(
            briefing["workspace"]["reuse"],
            {"allowed", "operator_choice", "blocked", "unknown"},
        )
        self.assertIn(
            briefing["workspace"]["required"],
            {"none", "worktree_recommended", "worktree_required", "unknown"},
        )
        self.assertIn(
            briefing["workspace"]["current"],
            {"same_workspace", "isolated_worktree", "unobserved", "unknown"},
        )
        self.assertEqual(briefing["resume"], {"status": "not_started"})
        self.assertEqual(
            set(briefing["memory"]),
            {
                "availability",
                "included_count",
                "excluded_count",
                "truncated",
                "freshness",
                "freshness_warning_count",
                "claim_boundary",
            },
        )
        self.assertEqual(briefing["memory"]["availability"], "not_included")
        self.assertLessEqual(len(briefing["lines"]), 3)
        self.assertEqual(
            {line["domain"] for line in briefing["lines"]},
            {"workspace", "resume", "memory"},
        )
        self.assertNotIn("continuity_briefing", payload)

    def test_retained_business_clarify_route_omits_continuity_briefing(self) -> None:
        payload = build_chat_interaction_payload(
            "prepare a meeting agenda and record template for leadership sync",
            source="discord",
            mode="delegate",
        )

        self.assertEqual(payload["delegation"]["delegation"]["action"], "clarify")
        self.assertNotIn("executor_handoff", payload["delegation"])
        self.assertNotIn("continuity_briefing", payload["chat_response"])
        self.assertNotIn("continuity_briefing", payload)

    def test_continuity_memory_summary_is_bounded_and_private(self) -> None:
        hostile_token = "raw-message-private-token-9f431"
        baseline = build_chat_interaction_payload(
            "implement a focused parser fix in src/omh/parser.py and update tests",
            source="discord",
            mode="delegate",
            executor_target="hermes",
        )
        delegation = baseline["delegation"]
        handoff_key = next(
            key
            for key in ("executor_handoff", "runtime_handoff", "prompt_handoff")
            if key in delegation
        )
        source_boundary = "Reviewed project-memory summaries are prepared context, not executor-use evidence."
        delegation[handoff_key]["memory_recall_pack"] = {
            "schema_version": "project_memory_recall_pack/v1",
            "record_count": 2,
            "excluded_count": 1,
            "freshness_warnings": [
                {"record_id": f"record-{hostile_token}", "summary": hostile_token}
            ],
            "claim_boundary": source_boundary,
            "record_id": f"record-{hostile_token}",
            "summary": hostile_token,
            "query": hostile_token,
            "path": f"/private/{hostile_token}",
            "branch": hostile_token,
            "session_id": hostile_token,
            "timestamp": hostile_token,
        }

        with mock.patch(
            "omh.wrapper.contract.build_coding_delegation_payload",
            return_value=delegation,
        ):
            payload = build_chat_interaction_payload(
                hostile_token,
                source="discord",
                mode="delegate",
                source_metadata={},
            )

        briefing = payload["chat_response"]["continuity_briefing"]
        memory = briefing["memory"]
        self.assertEqual(memory["availability"], "available")
        self.assertEqual(memory["included_count"], 2)
        self.assertEqual(memory["excluded_count"], 1)
        self.assertIsNone(memory["truncated"])
        self.assertEqual(memory["freshness"], "warnings_present")
        self.assertEqual(memory["freshness_warning_count"], 1)
        self.assertEqual(memory["claim_boundary"], source_boundary)
        serialized = json.dumps(briefing)
        self.assertNotIn(hostile_token, serialized)
        for forbidden_key in (
            "prompt",
            "query",
            "transcript",
            "body",
            "record_id",
            "summary",
            "path",
            "branch",
            "session_id",
            "timestamp",
        ):
            self.assertNotIn(f'"{forbidden_key}"', serialized)

        malformed = json.loads(json.dumps(delegation))
        malformed[handoff_key]["memory_recall_pack"] = {"record_count": "two"}
        with mock.patch(
            "omh.wrapper.contract.build_coding_delegation_payload",
            return_value=malformed,
        ):
            malformed_payload = build_chat_interaction_payload(
                "implement a focused parser fix in src/omh/parser.py and update tests",
                source="discord",
                mode="delegate",
                source_metadata={},
            )

        malformed_memory = malformed_payload["chat_response"]["continuity_briefing"]["memory"]
        self.assertEqual(malformed_memory["availability"], "unknown")
        self.assertIsNone(malformed_memory["included_count"])
        self.assertIsNone(malformed_memory["excluded_count"])
        self.assertIsNone(malformed_memory["truncated"])
        self.assertEqual(malformed_memory["freshness"], "unknown")
        self.assertIsNone(malformed_memory["freshness_warning_count"])

    def test_delegate_mode_uses_setup_default_codex_executor_when_available(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            write_setup_profile(paths, default_executor="codex")

            payload = build_chat_interaction_payload(
                "implement a focused parser fix in src/omh/parser.py and update tests",
                source="discord",
                mode="delegate",
                paths=paths,
            )

        self.assertEqual(payload["next_action"], "send_to_executor")
        self.assertEqual(payload["executor_resolution"]["source"], "setup_profile")
        self.assertEqual(payload["executor_resolution"]["default_executor"], "codex")
        self.assertEqual(payload["delegation"]["selected_executor_profile"], "codex")
        self.assertIn("executor_handoff", payload["delegation"])
        self.assertEqual(payload["chat_response"]["state"]["executor_target"], "codex")

    def test_delegate_mode_resolves_production_hermes_model_binding(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = resolve_paths(root / ".omh", root / ".hermes")
            runtime_config = root / RUNTIME_HOME / RUNTIME_CONFIG_FILES[0]
            runtime_config.parent.mkdir(parents=True)
            runtime_config.write_text(
                json.dumps(
                    {
                        "models": [
                            {
                                "provider": "apitopia",
                                "model_id": "kimi-k3.1-pro",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            payload = build_chat_interaction_payload(
                "implement a focused parser fix in src/omh/parser.py and update tests",
                source="discord",
                mode="delegate",
                executor_target="hermes",
                paths=paths,
            )

        binding = payload["delegation"]["runtime_handoff"]["hermes_native_model_binding"]
        self.assertEqual(binding["status"], "prepared_not_observed")
        self.assertEqual(binding["alias"], "unspecified-high")
        self.assertEqual(binding["binding"], "apitopia/kimi-k3.1-pro")
        self.assertEqual(
            binding["kanban_task_override"]["command"],
            "set-model apitopia/kimi-k3.1-pro",
        )
        self.assertEqual(binding["delegate_task_override"]["model"], "apitopia/kimi-k3.1-pro")
        self.assertNotIn("maestro", json.dumps(binding).casefold())

    def test_delegate_mode_keeps_owner_default_hermes_binding_unpinned(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = resolve_paths(root / ".omh", root / ".hermes")

            payload = build_chat_interaction_payload(
                "implement a focused parser fix in src/omh/parser.py and update tests",
                source="discord",
                mode="delegate",
                executor_target="hermes",
                paths=paths,
            )

        binding = payload["delegation"]["runtime_handoff"]["hermes_native_model_binding"]
        self.assertEqual(binding["status"], "owner_default")
        self.assertEqual(binding["next_action"], "use_hermes_default_model")
        self.assertNotIn("kanban_task_override", binding)
        self.assertNotIn("delegate_task_override", binding)

    def test_delegate_mode_preserves_explicit_executor_override_over_setup_default(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            write_setup_profile(paths, default_executor="codex")

            # The discovery call lives with the shared Hermes recommendation
            # producer now, so the guard patches it where it runs.
            with mock.patch(
                "omh.coding.hermes_model_recommendation.discover_local_models",
                side_effect=AssertionError("external handoffs must not run Hermes discovery"),
            ):
                payload = build_chat_interaction_payload(
                    "implement a focused parser fix in src/omh/parser.py and update tests",
                    source="discord",
                    mode="delegate",
                    executor_target="claude-code",
                    paths=paths,
                )

        self.assertEqual(payload["next_action"], "show_prompt_handoff")
        self.assertEqual(payload["executor_resolution"]["source"], "explicit")
        self.assertEqual(payload["executor_resolution"]["default_executor"], "codex")
        self.assertEqual(payload["executor_resolution"]["resolved_executor_target"], "claude-code")
        self.assertEqual(payload["delegation"]["selected_executor_profile"], "claude-code")
        self.assertNotIn("executor_handoff", payload["delegation"])
        self.assertIn("prompt_handoff", payload["delegation"])

    def test_auto_plan_coding_request_carries_setup_executor_owner(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            write_setup_profile(paths, default_executor="claude-code")

            payload = build_chat_interaction_payload(
                "risky refactor with tests",
                source="discord",
                paths=paths,
            )

        coding_delegate = payload["plan"]["wrapper_contract"]["coding_delegate"]
        state = payload["chat_response"]["state"]
        self.assertEqual(payload["mode"], "plan")
        self.assertTrue(coding_delegate["available"])
        self.assertEqual(coding_delegate["executor_target"], "claude-code")
        self.assertEqual(coding_delegate["selected_executor_profile"], "claude-code")
        self.assertEqual(coding_delegate["prepared_handoff_field"], "prompt_handoff")
        self.assertEqual(coding_delegate["executor_resolution"]["source"], "setup_profile")
        self.assertEqual(state["selected_executor_profile"], "claude-code")
        self.assertFalse(state["executor_choice_required"])
        self.assertIn("not dispatch", state["prepared_handoff_boundary"])

    def test_plan_mode_choose_executor_default_exposes_choice_requirement(self) -> None:
        payload = build_chat_interaction_payload(
            "risky refactor with tests",
            source="discord",
            mode="plan",
        )

        coding_delegate = payload["plan"]["wrapper_contract"]["coding_delegate"]
        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertEqual(payload["mode"], "plan")
        self.assertEqual(coding_delegate["executor_target"], "choose")
        self.assertTrue(coding_delegate["executor_choice_required"])
        self.assertEqual(coding_delegate["after_acceptance_next_action"], "choose_executor")
        self.assertTrue(payload["chat_response"]["state"]["executor_choice_required"])
        self.assertIn("choose_executor", actions)
        self.assertTrue(actions["choose_executor"]["enabled"])

    def test_route_coding_workflow_uses_setup_runtime_handoff_boundary(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            write_setup_profile(paths, default_executor="omx-runtime")

            payload = build_chat_interaction_payload(
                "research the repo, plan, implement, code-review, sync docs, and prepare a PR",
                source="discord",
                paths=paths,
            )

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["route"]["selected_skill"], "ultrawork")
        self.assertEqual(payload["next_action"], "show_runtime_handoff")
        self.assertEqual(payload["executor_resolution"]["source"], "setup_profile")
        self.assertEqual(payload["delegation"]["selected_executor_profile"], "omx-runtime")
        self.assertEqual(payload["delegation"]["runtime_handoff"]["status"], "prepared_not_observed")
        self.assertEqual(payload["chat_response"]["state"]["selected_executor_profile"], "omx-runtime")
        self.assertEqual(payload["chat_response"]["state"]["handoff_status"], "prepared_not_observed")
        self.assertIn("prepared only", payload["chat_response"]["claim_boundary"])
        self.assertIn("has not started", payload["chat_response"]["claim_boundary"])
        self.assertEqual(
            payload["chat_response"]["continuity_briefing"]["schema_version"],
            "continuity_briefing/v1",
        )
        self.assertNotIn("continuity_briefing", payload)

    def test_route_coding_workflow_resolves_production_hermes_model_binding(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = resolve_paths(root / ".omh", root / ".hermes")
            runtime_config = root / RUNTIME_HOME / RUNTIME_CONFIG_FILES[0]
            runtime_config.parent.mkdir(parents=True)
            runtime_config.write_text(
                json.dumps(
                    {
                        "models": [
                            {
                                "provider": "apitopia",
                                "model_id": "kimi-k3.1-pro",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            payload = build_chat_interaction_payload(
                "research the repo, plan, implement, code-review, sync docs, and prepare a PR",
                source="discord",
                executor_target="hermes",
                paths=paths,
            )

        binding = payload["delegation"]["runtime_handoff"]["hermes_native_model_binding"]
        self.assertEqual(binding["binding"], "apitopia/kimi-k3.1-pro")
        self.assertEqual(binding["status"], "prepared_not_observed")

    def test_route_coding_workflow_requires_executor_choice_without_default(self) -> None:
        payload = build_chat_interaction_payload(
            "research the repo, plan, implement, code-review, sync docs, and prepare a PR",
            source="discord",
        )

        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["route"]["selected_skill"], "ultrawork")
        self.assertEqual(payload["next_action"], "choose_executor")
        self.assertTrue(payload["delegation"]["executor_selection"]["choice_required"])
        self.assertTrue(payload["chat_response"]["state"]["executor_choice_required"])
        self.assertIn("choose_executor", actions)
        self.assertIn("not dispatch", payload["chat_response"]["claim_boundary"])

    def test_route_coding_workflow_never_picks_an_owner_from_earlier_choices(self) -> None:
        # Mutation: restore the learned default; the card then preselects codex from three earlier answers.
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            state = empty_owner_preference_state()
            for index in range(3):
                state = record_accepted_explicit_choice(
                    state,
                    route_family="ulw-coding-delivery",
                    selected_owner="codex",
                    occurred_at=f"2026-08-13T00:00:0{index + 1}Z",
                )
            write_owner_preference(paths, state)

            payload = build_chat_interaction_payload(
                "research the repo, plan, implement, code-review, sync docs, and prepare a PR",
                source="discord",
                paths=paths,
            )

        decision = payload["coding_route_decision"]
        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertEqual(payload["executor_resolution"]["source"], "caller_default")
        self.assertEqual(payload["next_action"], "choose_executor")
        self.assertTrue(payload["delegation"]["executor_selection"]["choice_required"])
        self.assertNotEqual(payload["delegation"].get("selected_executor_profile"), "codex")
        self.assertEqual(decision["owner_preference_action"], "ask_explicit_owner")
        self.assertEqual(decision["owner_preference_evidence_count"], 3)
        self.assertFalse(decision["owner_preference_override_available"])
        self.assertFalse(decision["owner_preference_reset_available"])
        self.assertIn("choose_executor", actions)
        self.assertNotIn("reset_coding_owner_preference", actions)
        from omh.wrapper.contract import VISIBLE_ACTIONS
        self.assertNotIn("reset_coding_owner_preference", VISIBLE_ACTIONS)

    def test_a_setup_profile_owner_still_stands_without_a_named_owner(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            write_setup_profile(paths, default_executor="claude-code")
            payload = build_chat_interaction_payload(
                "research the repo, plan, implement, code-review, sync docs, and prepare a PR",
                source="discord",
                paths=paths,
            )
        self.assertEqual(payload["executor_resolution"]["source"], "setup_profile")
        self.assertEqual(payload["executor_resolution"]["resolved_executor_target"], "claude-code")

    def test_three_explicit_owner_answers_then_a_fourth_request_still_asks(self) -> None:
        message = "research the repo, plan, implement, code-review, sync docs, and prepare a PR"
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            initial = build_chat_interaction_payload(message, source="discord", paths=paths)
            self.assertEqual(initial["next_action"], "choose_executor")
            self.assertFalse(owner_preference_path(paths).exists())

            for expected_count in range(1, 4):
                accepted = build_chat_interaction_payload(
                    message,
                    source="discord",
                    paths=paths,
                    executor_target="codex",
                )
                state = read_owner_preference(paths)
                self.assertEqual(accepted["executor_resolution"]["source"], "explicit")
                self.assertEqual(
                    state["routes"]["ulw-coding-delivery"][
                        "consecutive_accepted_explicit_choices"
                    ],
                    expected_count,
                )

            # A fourth request that names no owner asks again: the three answers count only for their own requests.
            fourth = build_chat_interaction_payload(message, source="discord", paths=paths)
            self.assertEqual(fourth["executor_resolution"]["source"], "caller_default")
            self.assertEqual(fourth["next_action"], "choose_executor")
            self.assertEqual(
                fourth["coding_route_decision"]["owner_preference_action"],
                "ask_explicit_owner",
            )

    def test_authority_gate_prevents_explicit_owner_acceptance_learning(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")

            payload = build_chat_interaction_payload(
                "research the repo, plan, implement, code-review, sync docs, deploy to production, and prepare a PR",
                source="discord",
                paths=paths,
                executor_target="codex",
            )

            self.assertEqual(payload["coding_route_decision"]["source"], "user_choice_required")
            self.assertFalse(owner_preference_path(paths).exists())

    def test_changed_explicit_owner_keeps_its_reset_reason_in_card_state(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            state = empty_owner_preference_state()
            for index in range(3):
                state = record_accepted_explicit_choice(
                    state,
                    route_family="ulw-coding-delivery",
                    selected_owner="codex",
                    occurred_at=f"2026-08-13T00:00:0{index + 1}Z",
                )
            state = record_accepted_explicit_choice(
                state,
                route_family="ulw-coding-delivery",
                selected_owner="claude-code",
                occurred_at="2026-08-13T00:00:04Z",
            )
            write_owner_preference(paths, state)

            payload = build_chat_interaction_payload(
                "research the repo, plan, implement, code-review, sync docs, and prepare a PR",
                source="discord",
                paths=paths,
            )

        decision = payload["coding_route_decision"]
        response = payload["chat_response"]
        self.assertEqual(payload["next_action"], "choose_executor")
        self.assertEqual(decision["owner_preference_action"], "ask_explicit_owner")
        self.assertEqual(decision["owner_preference_evidence_count"], 1)
        self.assertEqual(decision["owner_preference_reset_reason"], "explicit_owner_changed")
        # No streak selects an owner, so the card no longer narrates a streak reset.
        self.assertNotIn("streak", response["body"])
        self.assertEqual(
            response["state"]["owner_preference_reset_reason"],
            "explicit_owner_changed",
        )

    def test_executor_choice_card_offers_neutral_split_across_agents(self) -> None:
        payload = build_chat_interaction_payload(
            "research the repo, plan, implement, code-review, sync docs, and prepare a PR",
            source="discord",
        )
        response = payload["chat_response"]
        actions = {action["id"]: action for action in response["actions"]}

        # POSITIVE: the split option routes to the prepare-only agent-board
        # surface — a routing choice, never dispatch.
        self.assertIn("prepare_agent_board_card", actions)
        self.assertEqual(actions["prepare_agent_board_card"]["label"], "Split across agents")
        self.assertEqual(actions["prepare_agent_board_card"]["style"], "secondary")
        self.assertFalse(response["state"]["dispatchable"])

        # Executor-neutral body: Hermes named first, no owner presented as a
        # numbered default.
        body = response["body"]
        self.assertLess(body.index("Hermes"), body.index("Claude Code"))
        self.assertLess(body.index("Claude Code"), body.index("Codex"))
        self.assertIn("split it across several agents", body)

        # NEGATIVE: splitting must not surface team/dispatch-style actions or
        # an executor-specific alias from this card.
        for forbidden in ("start_team", "start_swarm", "dispatch", "prepare_handoff", "open_codex", "open_claude_code"):
            self.assertNotIn(forbidden, actions)

    def test_clarify_mode_has_no_handoff_actions(self) -> None:
        payload = build_chat_interaction_payload("fix maybe", mode="delegate")

        actions = {action["id"] for action in payload["chat_response"]["actions"]}
        self.assertEqual(payload["next_action"], "answer_clarification")
        self.assertNotIn("prepare_handoff", actions)
        self.assertNotIn("send_to_codex", actions)
        # Keyed, not substring: the task authority envelope names
        # `executor_handoff` as a *blocked* loop action with its exclusion
        # reason, so a bare substring check now matches the very text that
        # proves no handoff was prepared. The artifact is always a JSON object
        # key; the vocabulary only ever appears as a value.
        self.assertNotIn('"executor_handoff":', json.dumps(payload))
        self.assertNotIn("executor_handoff", payload["delegation"])

    def test_delegate_mode_exposes_executor_neutral_action_for_codex_handoff(self) -> None:
        payload = build_chat_interaction_payload("risky refactor", mode="delegate", source="discord", executor_target="codex")

        actions = {action["id"] for action in payload["chat_response"]["actions"] if action["enabled"]}
        readiness = payload["delegation"]["executor_readiness"]
        self.assertEqual(payload["next_action"], "send_to_executor")
        self.assertEqual(payload["delegation"]["executor_handoff"]["schema_version"], "coding_executor_handoff/v1")
        self.assertEqual(payload["delegation"]["executor_handoff"]["send_action"], "send_to_executor")
        self.assertTrue(payload["delegation"]["executor_handoff"]["codex_skill"].startswith("$"))
        self.assertEqual(readiness["schema_version"], "executor_readiness/v1")
        self.assertEqual(readiness["profile"], "codex")
        self.assertEqual(readiness["probe"]["command"], "codex")
        self.assertTrue(readiness["first_use_only"])
        self.assertTrue(readiness["fallback_policy"]["retry_after_state_change"])
        self.assertEqual(payload["delegation"]["executor_handoff"]["executor_readiness"]["profile"], "codex")
        self.assertEqual(payload["delegation"]["route_decision"]["schema_version"], "route_decision/v1")
        self.assertEqual(payload["delegation"]["route_decision"]["selected_skill"], "ralplan")
        self.assertEqual(payload["chat_response"]["state"]["executor_readiness"]["profile"], "codex")
        self.assertIn("send_to_executor", actions)
        self.assertIn("send_to_codex", actions)

    def test_delegate_mode_attaches_prepared_agentic_playbook_projection(self) -> None:
        payload = build_chat_interaction_payload("risky refactor", mode="delegate", source="discord", executor_target="codex")

        playbook = payload["agentic_playbook"]
        response = payload["chat_response"]
        response_playbook = response["state"]["agentic_playbook"]
        delegation_playbook = payload["delegation"]["agentic_playbook"]

        self.assertEqual(playbook["schema_version"], "agentic_playbook/v1")
        self.assertEqual(playbook["status"], "prepared_not_observed")
        self.assertEqual([step["id"] for step in playbook["steps"]], ["interviewer", "pre_build_reviewer", "builder", "post_build_reviewer"])
        self.assertEqual(playbook["builder"]["owner"], "codex")
        self.assertEqual(playbook["builder"]["owner_kind"], "selected_executor_runtime")
        self.assertEqual(response_playbook["schema_version"], "agentic_playbook/v1")
        self.assertEqual(delegation_playbook["schema_version"], "agentic_playbook/v1")
        self.assertIn("Interviewer", response["body"])
        self.assertIn("Builder", response["body"])
        self.assertIn("prepared_not_observed", response["claim_boundary"])
        self.assertNotIn("omh ", json.dumps(response).lower())

    def test_plan_mode_attaches_playbook_without_executor_choice_overclaiming(self) -> None:
        payload = build_chat_interaction_payload("risky refactor with tests", source="discord", mode="plan")

        playbook = payload["agentic_playbook"]
        response = payload["chat_response"]

        self.assertEqual(playbook["classification"]["decision"], "attach_playbook")
        self.assertEqual(playbook["builder"]["owner"], "executor_choice_required")
        self.assertEqual(playbook["builder"]["owner_kind"], "selected_executor_runtime")
        self.assertEqual(response["state"]["agentic_playbook"]["status"], "prepared_not_observed")
        self.assertIn("staged workflow", response["body"])
        self.assertIn("not execution", response["claim_boundary"])

    def test_plan_mode_attaches_playbook_for_executor_neutral_owners(self) -> None:
        for executor_target in ("claude-code", "hermes", "omx-runtime"):
            with self.subTest(executor_target=executor_target):
                payload = build_chat_interaction_payload(
                    "risky refactor with tests",
                    source="discord",
                    mode="plan",
                    executor_target=executor_target,
                )

                playbook = payload["agentic_playbook"]
                coding_delegate = payload["plan"]["wrapper_contract"]["coding_delegate"]

                self.assertTrue(coding_delegate["available"])
                self.assertEqual(playbook["classification"]["decision"], "attach_playbook")
                self.assertEqual(playbook["builder"]["owner"], executor_target)
                self.assertEqual(playbook["builder"]["owner_kind"], "selected_executor_runtime")
                self.assertEqual(payload["chat_response"]["state"]["agentic_playbook"]["status"], "prepared_not_observed")

    def test_light_path_trackpad_question_does_not_attach_agentic_playbook(self) -> None:
        payload = build_chat_interaction_payload("why does my trackpad scroll feel reversed?", source="discord")

        self.assertNotIn("agentic_playbook", payload)
        self.assertNotIn("agentic_playbook", payload["chat_response"]["state"])

    def test_explicit_delegate_trackpad_question_does_not_attach_agentic_playbook(self) -> None:
        payload = build_chat_interaction_payload("why does my trackpad scroll feel reversed?", mode="delegate", source="discord")

        self.assertNotIn("agentic_playbook", payload)
        self.assertNotIn("agentic_playbook", payload["delegation"])
        self.assertNotIn("agentic_playbook", payload["chat_response"]["state"])

    def test_delegate_mode_defaults_to_executor_choice(self) -> None:
        payload = build_chat_interaction_payload("risky refactor", mode="delegate", source="discord")

        actions = {action["id"] for action in payload["chat_response"]["actions"] if action["enabled"]}
        readiness = payload["delegation"]["executor_readiness"]
        option_profiles = {option["profile"]: option for option in payload["delegation"]["executor_selection"]["options"]}
        self.assertEqual(payload["next_action"], "choose_executor")
        self.assertEqual(payload["delegation"]["executor_selection"]["status"], "executor_choice_required")
        self.assertTrue(payload["delegation"]["executor_selection"]["choice_required"])
        self.assertEqual(readiness["schema_version"], "executor_readiness/v1")
        self.assertEqual(readiness["status"], "choice_required")
        self.assertTrue(readiness["first_use_only"])
        self.assertIn("profiles", readiness)
        self.assertEqual(option_profiles["codex"]["readiness_probe"]["probe"]["command"], "codex")
        self.assertEqual(option_profiles["claude-code"]["readiness_probe"]["probe"]["command"], "claude")
        self.assertTrue(option_profiles["codex"]["readiness_probe"]["fallback_policy"]["retry_after_state_change"])
        self.assertEqual(payload["chat_response"]["state"]["executor_readiness"]["status"], "choice_required")
        self.assertNotIn("executor_handoff", payload["delegation"])
        self.assertIn("choose_executor", actions)

    def test_delegate_mode_can_prepare_prompt_only_handoff(self) -> None:
        payload = build_chat_interaction_payload("risky refactor", mode="delegate", source="discord", executor_target="claude-code")

        actions = {action["id"] for action in payload["chat_response"]["actions"] if action["enabled"]}
        readiness = payload["delegation"]["executor_readiness"]
        self.assertEqual(payload["next_action"], "show_prompt_handoff")
        self.assertEqual(payload["delegation"]["work_owner_mode"], "prompt_only_handoff")
        self.assertFalse(payload["delegation"]["dispatchable"])
        self.assertEqual(payload["delegation"]["prompt_handoff"]["schema_version"], "coding_prompt_handoff/v1")
        self.assertEqual(readiness["profile"], "claude-code")
        self.assertEqual(readiness["probe"]["command"], "claude")
        self.assertEqual(payload["delegation"]["prompt_handoff"]["executor_readiness"]["profile"], "claude-code")
        self.assertNotIn("executor_handoff", payload["delegation"])
        self.assertIn("show_prompt_handoff", actions)
        self.assertIn("copy_prompt_handoff", actions)

    def test_prompt_handoff_body_shows_the_composed_prompt_in_a_fence(self) -> None:
        # DELEGATE_PROMPT_DISPLAY_RULE: the user must see WHAT was asked, not
        # just that something was, and a long prompt truncates with the
        # documented `... [truncated, N chars total]` marker inside the fence.
        payload = build_chat_interaction_payload("risky refactor", mode="delegate", source="discord", executor_target="claude-code")

        body = payload["chat_response"]["body"]
        self.assertIn("I prepared a copyable claude-code prompt.", body)
        self.assertIn("Prepared prompt for Claude Code:", body)
        self.assertIn("```", body)
        # Fence is balanced: opener plus closer.
        fence_lines = [line for line in body.splitlines() if set(line.strip()) == {"`"}]
        self.assertEqual(len(fence_lines), 2)
        self.assertRegex(body, r"\.\.\. \[truncated, \d+ chars total\]")

    def test_prompt_handoff_body_fence_outgrows_backticks_in_the_prompt(self) -> None:
        payload = build_chat_interaction_payload(
            "risky refactor with a ``` fence inside", mode="delegate", source="discord", executor_target="claude-code"
        )

        body = payload["chat_response"]["body"]
        fence_lines = [line for line in body.splitlines() if set(line.strip()) == {"`"}]
        self.assertEqual(len(fence_lines), 2)
        self.assertGreaterEqual(len(fence_lines[0]), 3)
        self.assertEqual(fence_lines[0], fence_lines[1])

    def test_delegate_mode_can_prepare_runtime_handoff(self) -> None:
        payload = build_chat_interaction_payload("risky refactor", mode="delegate", source="discord", executor_target="omx-runtime")

        actions = {action["id"] for action in payload["chat_response"]["actions"]}
        runtime = payload["delegation"]["runtime_handoff"]
        readiness = payload["delegation"]["executor_readiness"]
        self.assertEqual(payload["next_action"], "show_runtime_handoff")
        self.assertEqual(payload["delegation"]["work_owner_mode"], "runtime_handoff")
        self.assertFalse(payload["delegation"]["dispatchable"])
        self.assertEqual(runtime["schema_version"], "coding_runtime_handoff/v1")
        self.assertEqual(runtime["runtime_profile"]["runtime_family"], "omx")
        self.assertEqual(readiness["profile"], "omx-runtime")
        self.assertEqual(readiness["probe"]["command"], "omx")
        self.assertEqual(runtime["executor_readiness"]["profile"], "omx-runtime")
        self.assertTrue(runtime["runtime_profile"]["supports_team_swarm"])
        self.assertTrue(runtime["runtime_profile"]["supports_tmux_workers"])
        self.assertTrue(runtime["runtime_profile"]["supports_worker_protocol"])
        self.assertTrue(runtime["runtime_profile"]["supports_worktree_guidance"])
        self.assertIn("team", runtime["team_contract"]["modes"])
        self.assertIn("swarm", runtime["team_contract"]["modes"])
        self.assertTrue(any("tmux" in value for value in runtime["team_contract"]["worker_protocol"]))
        self.assertIn("show_runtime_handoff", actions)
        self.assertIn("start_runtime", actions)
        self.assertIn("prepare_worktree", actions)
        self.assertNotIn("prompt_handoff", payload["delegation"])

    def test_executor_local_workflow_projects_all_handoff_lanes(self) -> None:
        for executor, handoff_key in (("codex", "executor_handoff"), ("omx-runtime", "runtime_handoff")):
            with self.subTest(executor=executor):
                payload = build_chat_interaction_payload(
                    "$ultrawork implement a focused parser fix with tests",
                    mode="delegate",
                    source="discord",
                    executor_target=executor,
                )

                handoff = payload["delegation"][handoff_key]
                binding = handoff["executor_local_workflow"]
                state = payload["chat_response"]["state"]

                self.assertEqual(state["executor_local_workflow"], binding)
                self.assertEqual(binding["profile"], executor)
                self.assertEqual(binding["candidate"]["skill_id"], binding["routed_workflow"])
                self.assertEqual(binding["status"], "unknown")
                self.assertFalse(binding["dispatchability"]["candidate_invocation_dispatchable"])

        prompt_payload = build_chat_interaction_payload(
            "risky refactor",
            mode="delegate",
            source="discord",
            executor_target="claude-code",
        )
        self.assertNotIn("executor_local_workflow", prompt_payload["delegation"]["prompt_handoff"])
        self.assertNotIn("executor_local_workflow", prompt_payload["chat_response"]["state"])

    def test_legacy_handoff_omits_local_workflow_projection(self) -> None:
        payload = build_chat_interaction_payload(
            "risky refactor",
            mode="delegate",
            source="discord",
            executor_target="codex",
        )
        payload["delegation"]["executor_handoff"].pop("executor_local_workflow", None)

        response = build_chat_response_from_delegation(payload["delegation"], thread_key="discord:legacy")

        self.assertNotIn("executor_local_workflow", response["state"])

        unsafe_payload = build_chat_interaction_payload(
            "risky refactor",
            mode="delegate",
            source="discord",
            executor_target="codex",
        )
        unsafe_payload["delegation"]["executor_handoff"]["executor_local_workflow"]["raw_prompt"] = "private-token-123"
        unsafe_payload["delegation"]["executor_handoff"]["executor_local_workflow"]["local_path"] = "/private/secret/repository"
        unsafe_response = build_chat_response_from_delegation(unsafe_payload["delegation"], thread_key="discord:unsafe")
        serialized_response = json.dumps(unsafe_response)

        self.assertNotIn("executor_local_workflow", unsafe_response["state"])
        self.assertNotIn("private-token-123", serialized_response)
        self.assertNotIn("/private/secret/repository", serialized_response)

    def test_delegate_mode_can_prepare_hermes_coding_team_path(self) -> None:
        payload = build_chat_interaction_payload("coordinate a safe coding team for a risky refactor", mode="delegate", source="discord", executor_target="hermes")

        actions = {action["id"] for action in payload["chat_response"]["actions"]}
        runtime = payload["delegation"]["runtime_handoff"]
        team_path = runtime["hermes_coding_team_path"]
        modes = {mode["id"] for mode in team_path["start_modes"]}

        self.assertEqual(payload["next_action"], "show_runtime_handoff")
        self.assertEqual(runtime["runtime_profile"]["runtime_family"], "omh")
        self.assertTrue(runtime["runtime_profile"]["supports_hermes_coding_team_path"])
        self.assertEqual(team_path["schema_version"], "hermes_coding_team_path/v1")
        self.assertEqual(team_path["status"], "prepared_not_observed")
        self.assertEqual(runtime["hermes_coding_harness"]["schema_version"], "hermes_coding_harness/v1")
        self.assertEqual(runtime["hermes_coding_harness"]["status"], "prepared_not_observed")
        self.assertEqual(runtime["hermes_coding_harness"]["selected_owner"], "hermes")
        self.assertIn("runtime_observation:verification", runtime["hermes_coding_harness"]["verification_matrix"]["missing_evidence"])
        self.assertIn("GitHub PR creation", runtime["hermes_coding_harness"]["pr_preparation"]["not_observed"])
        self.assertIn("solo", modes)
        self.assertIn("team", modes)
        self.assertIn("swarm", modes)
        self.assertIn("runtime_start", team_path["status_ladder"])
        self.assertIn("worker_dispatch", team_path["status_ladder"])
        self.assertIn("show_coding_team_path", actions)
        self.assertIn("start_hermes_coding", actions)
        self.assertIn("record_runtime_observation", actions)
        self.assertIn("record_runtime_observation", team_path["wrapper_actions"])
        self.assertIn("prepared only", payload["chat_response"]["claim_boundary"].lower())

    def test_auto_mode_korean_hermes_coding_team_prepares_runtime_handoff(self) -> None:
        payload = build_chat_interaction_payload("Hermes만으로 코딩팀처럼 작업하고 싶어", source="discord")

        actions = {action["id"] for action in payload["chat_response"]["actions"]}
        runtime = payload["delegation"]["runtime_handoff"]
        team_path = runtime["hermes_coding_team_path"]

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "show_runtime_handoff")
        self.assertEqual(payload["route"]["selected_skill"], "ultrawork")
        self.assertEqual(payload["executor_resolution"]["source"], "message_mention")
        self.assertEqual(payload["delegation"]["selected_executor_profile"], "hermes")
        self.assertEqual(payload["chat_response"]["kind"], "handoff")
        self.assertEqual(payload["chat_response"]["state"]["selected_workflow"], "ultrawork")
        self.assertEqual(team_path["schema_version"], "hermes_coding_team_path/v1")
        self.assertIn("show_runtime_handoff", actions)
        self.assertIn("start_hermes_coding", actions)

    def test_route_mode_surfaces_recommendation_policy_actions(self) -> None:
        payload = build_chat_interaction_payload(
            "prepare weekly ops review from customer feedback and release risks",
            source="discord",
        )

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "prepare_ops_review")
        response = payload["chat_response"]
        actions = {str(action["id"]): action for action in response["actions"]}

        self.assertEqual(response["kind"], "ops_review")
        self.assertEqual(response["plain_headline"], "I can turn this into an operating review.")
        self.assertEqual(response["state"]["selected_workflow"], "ops-review")
        self.assertEqual(response["state"]["policy_next_action"], "prepare_ops_review")
        self.assertEqual(response["state"]["artifact_schema"], "ops_review_card/v1")
        self.assertIn("observed status", response["body"])
        self.assertIn("release risks", response["body"])
        self.assertIn("Unknowns stay visible", response["body"])
        self.assertTrue(actions["prepare_ops_review"]["enabled"])
        self.assertIn("prepare_report_package", actions)
        self.assertIn("source status review", response["state"]["evidence_not_observed"])
        self.assertIn("release decision", response["state"]["workflow_explanation"]["not_evidence_yet"])
        self.assertIn("not implementation", payload["chat_response"]["claim_boundary"])

    def test_workflow_learning_route_exposes_audit_card_actions(self) -> None:
        messages = (
            "learn from this workflow run",
            "I want Hermes to learn from this workflow and improve the skill next time",
        )

        for message in messages:
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                serialized = json.dumps(payload)
                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], "workflow-learning")
                self.assertEqual(payload["next_action"], "audit_learning_readiness")
                response = payload["chat_response"]
                self.assertEqual(response["kind"], "workflow_learning")
                self.assertEqual(response["state"]["learning_audit_card_schema"], "learning_audit_card/v1")
                self.assertEqual(response["state"]["learning_intent"], "readiness_audit")
                self.assertEqual(response["state"]["primary_learning_action"], "audit_learning_readiness")
                self.assertTrue(response["state"]["human_gate_required"])
                self.assertIn("workflow_learning_trace/v1", response["state"]["artifact_schemas"])
                self.assertIn("workflow_eval_result/v1", response["state"]["artifact_schemas"])
                self.assertIn("learning_missed_route_result/v1", response["state"]["artifact_schemas"])
                self.assertIn("improvement_candidate/v1", response["state"]["artifact_schemas"])
                self.assertIn("improvement_candidate_review_card/v1", response["state"]["artifact_schemas"])
                self.assertIn("improvement_patch_proposal/v1", response["state"]["artifact_schemas"])
                self.assertIn("workflow_learning_review_queue/v1", response["state"]["artifact_schemas"])
                self.assertIn("regression_case/v1", response["state"]["artifact_schemas"])
                self.assertIn("workflow_learning_export/v1", response["state"]["artifact_schemas"])
                self.assertEqual(
                    response["state"]["learning_review_queue_schema"],
                    "workflow_learning_review_queue/v1",
                )
                self.assertEqual(
                    response["state"]["improvement_candidate_review_card_schema"],
                    "improvement_candidate_review_card/v1",
                )
                actions = {action["id"]: action for action in response["actions"]}
                self.assertTrue(actions["audit_learning_readiness"]["enabled"])
                self.assertEqual(actions["audit_learning_readiness"]["style"], "primary")
                self.assertIn("record_workflow_learning_trace", actions)
                self.assertIn("record_missed_route", actions)
                self.assertIn("show_learning_review_queue", actions)
                self.assertIn("show_learning_eval", actions)
                self.assertIn("propose_skill_improvement", actions)
                self.assertIn("review_improvement", actions)
                self.assertIn("prepare_patch_proposal", actions)
                self.assertIn("show_patch_proposal", actions)
                self.assertIn("copy_patch_handoff", actions)
                self.assertIn("add_regression_case", actions)
                self.assertIn("export_learning_bundle", actions)
                self.assertIn("replay_regression_cases", actions)
                self.assertIn("check_learning_index", actions)
                self.assertIn("rebuild_learning_index", actions)
                self.assertIn("show_status", actions)
                self.assertIn("automatic skill patch", response["state"]["evidence_not_observed"])
                self.assertIn("not model training", response["claim_boundary"])
                self.assertIn("review_queue", response["state"]["learning_flow"])
                self.assertIn("record_missed_route", response["state"]["learning_flow"])
                self.assertIn("prepare_patch_proposal", response["state"]["learning_flow"])
                self.assertIn("human_review_improvement_candidate", response["state"]["learning_flow"])
                self.assertNotIn(message, serialized)

    def test_missed_route_feedback_makes_record_missed_route_primary(self) -> None:
        messages = (
            "OMH 안 썼어",
            "Hermes did not use OMH for my image request; record this as workflow learning",
            "내가 방금 부탁한 이미지 생성에 OMH를 안 쓴 것 같은데 다음엔 쓰게 해줘",
            "paper-learning 안 쓰고 그냥 답했어. 다음엔 논문 요약엔 OMH 쓰게 해줘",
            "방금 코딩 위임에 OMH 안 쓴 것 같아. 다음엔 ultraprocess로 보내줘",
            "missed route: Hermes skipped OMH for my image request",
            "missed route: OMH was not used",
        )

        for message in messages:
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                serialized = json.dumps(payload)
                response = payload["chat_response"]
                actions = {action["id"]: action for action in response["actions"]}
                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], "workflow-learning")
                self.assertEqual(payload["next_action"], "record_missed_route")
                self.assertEqual(response["kind"], "workflow_learning")
                self.assertEqual(response["state"]["learning_intent"], "missed_route")
                self.assertEqual(response["state"]["primary_learning_action"], "record_missed_route")
                self.assertEqual(actions["record_missed_route"]["style"], "primary")
                self.assertEqual(actions["audit_learning_readiness"]["style"], "secondary")
                if any("\uac00" <= char <= "\ud7a3" for char in message):
                    self.assertIn("missed-route 피드백", response["body"])
                    self.assertIn("사람 리뷰", response["body"])
                else:
                    self.assertIn("missed-route feedback", response["body"])
                    self.assertIn("human review", response["body"])
                self.assertIn("automatic skill patch", response["state"]["evidence_not_observed"])
                self.assertNotIn(message, serialized)

    def test_chat_interaction_renders_learning_candidate_card_with_learn_prompt(self) -> None:
        message = (
            "make a skill from this: for PR #123 on commit abcdef123456 and run_abc123def456, "
            "run git diff --check before gh pr create"
        )

        payload = build_chat_interaction_payload(
            message,
            source="discord",
            source_metadata={
                "project_ref": "omhm",
                "channel_ref": "C-learning",
                "thread_ref": "T-learning",
                "target_ref": "hermes-agent",
                "workflow_ref": "workflow-learning",
                "executor_ref": "codex",
            },
        )
        response = payload["chat_response"]
        card = payload["learning_candidate_card"]
        actions = {action["id"]: action for action in response["actions"]}
        serialized = json.dumps(payload)

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "copy_learn_prompt")
        self.assertEqual(response["kind"], "learning_candidate")
        self.assertEqual(card["schema_version"], "learning_candidate_card/v1")
        self.assertEqual(card["persistence_target"], "skill_candidate")
        self.assertEqual(card["scope"]["project_ref"], "omhm")
        self.assertEqual(card["scope"]["channel_ref"], "C-learning")
        self.assertEqual(card["scope"]["thread_ref"], "T-learning")
        self.assertEqual(card["scope"]["target_ref"], "hermes-agent")
        self.assertEqual(card["scope"]["workflow"], "workflow-learning")
        self.assertEqual(card["scope"]["executor_runtime"], "codex")
        self.assertEqual(response["state"]["learning_candidate_status"], "prepared_not_observed")
        self.assertIn("prepared_not_observed", response["claim_boundary"])
        self.assertIn("copy_learn_prompt", actions)
        self.assertEqual(actions["copy_learn_prompt"]["payload"]["command"], "/learn")
        self.assertIn("Use observed facts only", actions["copy_learn_prompt"]["payload"]["copy_text"])
        self.assertIn("reusable Hermes skill", actions["copy_learn_prompt"]["payload"]["copy_text"])
        self.assertNotIn("#123", serialized)
        self.assertNotIn("abcdef123456", serialized)
        self.assertNotIn("run_abc123def456", serialized)

    def test_chat_interaction_memory_candidate_uses_review_action_without_learn_prompt(self) -> None:
        payload = build_chat_interaction_payload(
            "다음부터 이렇게 답해줘: 짧게 한국어로 요약해",
            source="discord",
        )
        response = payload["chat_response"]
        actions = {action["id"]: action for action in response["actions"]}
        card = payload["learning_candidate_card"]

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "prepare_memory_new")
        self.assertEqual(response["kind"], "learning_candidate")
        self.assertEqual(card["persistence_target"], "memory_candidate")
        self.assertNotIn("learn_prompt", card)
        self.assertNotIn("copy_learn_prompt", actions)
        self.assertIn("prepare_memory_new", actions)
        self.assertIn("new memory candidate", response["body"])

    def test_learning_candidate_scope_does_not_treat_agent_ref_as_executor_runtime(self) -> None:
        payload = build_chat_interaction_payload(
            "learn this: when opening PRs, run git diff --check before gh pr create",
            source="discord",
            source_metadata={"agent_ref": "hermes-chat-target"},
        )

        card = payload["learning_candidate_card"]

        self.assertEqual(card["scope"]["executor_runtime"], "")

    def test_route_mode_exposes_visible_omh_usage_trace_for_web_research(self) -> None:
        payload = build_chat_interaction_payload(
            "research로 Hermes Agent와 Oh My Codex/OpenCode 계열을 비교해서 OMHM 포지셔닝 근거를 찾아줘.",
            source="discord",
        )

        response = payload["chat_response"]
        trace = response["usage_trace"]
        rendering = response["messenger_rendering"]
        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["route"]["selected_skill"], "research")
        self.assertEqual(trace["schema_version"], "omh_usage_trace/v1")
        # `route.selected_skill` above keeps the catalog key `research`; what a
        # reader is shown is `ulw-research`, the installed name. `selected_harness`
        # is a lookup key, not a name, so it does not move.
        self.assertEqual(trace["visible_prefix"], "[omh] ulw-research")
        self.assertEqual(trace["selected_harness"], "research")
        self.assertEqual(trace["evidence_state"], "prepared_not_observed")
        self.assertEqual(response["kind"], "web_research")
        explanation = response["state"]["workflow_explanation"]
        self.assertEqual(explanation["schema_version"], "omh_workflow_explanation/v1")
        self.assertEqual(explanation["selected_workflow"], "ulw-research")
        self.assertEqual(explanation["selected_harness"], "research")
        self.assertEqual(explanation["workflow_context_id"], "research_and_ops")
        self.assertEqual(explanation["workflow_context_card"]["id"], "research_and_ops")
        self.assertEqual(explanation["workflow_context_card"]["label"], "Research and ops")
        self.assertIn("research", explanation["workflow_context_card"]["representative_workflows"])
        self.assertIn("Payment failures keep coming up", explanation["workflow_context_card"]["user_examples"])
        self.assertIn("source/synthesis split", explanation["workflow_context_card"]["first_response_shape"])
        self.assertEqual(trace["workflow_context_id"], "research_and_ops")
        self.assertIn("why_this_workflow", explanation)
        self.assertEqual(explanation["next_action"], "run_hermes_research")
        self.assertIn("source retrieval", explanation["not_evidence_yet"])
        self.assertIn("citation verification", explanation["not_evidence_yet"])
        self.assertNotIn("implementation", explanation["not_evidence_yet"])
        self.assertTrue(response["headline"].startswith("[omh] ulw-research - "))
        self.assertEqual(response["plain_headline"], "출처 기반 리서치로 근거를 만들 수 있습니다.")
        self.assertIn("조사 범위", response["body"])
        # The card speaks for the whole research engine, so the Korean copy has
        # to carry the deep half too, not only the current-evidence half.
        self.assertIn("레퍼런스 구현", response["body"])
        self.assertIn("교차 검증", response["body"])
        actions = {action["id"]: action for action in response["actions"]}
        self.assertTrue(actions["run_hermes_research"]["enabled"])
        self.assertTrue(actions["record_source_observation"]["enabled"])
        self.assertTrue(actions["prepare_report_package"]["enabled"])
        self.assertEqual(rendering["schema_version"], "omh_messenger_rendering/v1")
        self.assertIn("markdown_table", rendering["avoid_blocks"])
        self.assertEqual(rendering["table_policy"], "narrow_tables_to_aligned_block_else_bullets")
        self.assertEqual(rendering["prefix_policy"]["default"], "once_per_response_first_line")
        self.assertEqual(rendering["prefix_policy"]["repeat_when"], "adapter_splits_response_across_separate_messages_or_chunks")
        self.assertIn("not execution evidence", trace["claim_boundary"])

    def test_messenger_rendering_converts_markdown_tables_to_bullets(self) -> None:
        body = "\n".join(
            [
                "비교는 이렇게 보면 됩니다.",
                "",
                "| 계열 | 강점 | OMH 포지션 |",
                "| --- | --- | --- |",
                "| Hermes Agent | Skills, memory, gateway | Workflow layer |",
                "| OpenCode | TUI coding loop | Handoff target |",
                "",
                "표 이후 문단입니다.",
            ]
        )

        rendering = messenger_rendering_contract(
            visible_prefix="[omh] research",
            first_line="[omh] research - 비교 결과입니다.",
            body=body,
            claim_boundary="Research summary is not execution evidence.",
        )

        # Three narrow columns, so this table keeps its columns inside a fence
        # rather than becoming bullets. Either way the markdown table itself is
        # gone, which is what a messenger requires; see
        # `tests/test_messenger_table_policy.py` for the full three-way split.
        self.assertIn("markdown_table_to_aligned_block", rendering["transforms_applied"])
        self.assertIn("Hermes Agent  Skills, memory, gateway  Workflow layer", rendering["body_text"])
        self.assertIn("OpenCode      TUI coding loop          Handoff target", rendering["body_text"])
        self.assertNotIn("| --- |", rendering["body_text"])
        self.assertIn("Hermes Agent", rendering["body_preview"])

    def test_messenger_rendering_preserves_tables_for_rich_markdown_profile(self) -> None:
        body = "\n".join(
            [
                "비교는 이렇게 보면 됩니다.",
                "",
                "| 계열 | 강점 |",
                "| --- | --- |",
                "| Hermes | Gateway |",
            ]
        )

        rendering = messenger_rendering_contract(
            visible_prefix="[omh] research",
            first_line="[omh] research - 비교 결과입니다.",
            body=body,
            claim_boundary="Research summary is not execution evidence.",
            render_profile="rich_markdown",
        )

        self.assertEqual(rendering["render_profile"], "rich_markdown")
        self.assertEqual(rendering["body_format"], "rich_markdown")
        self.assertEqual(rendering["body_text"], body)
        self.assertEqual(rendering["transforms_applied"], [])
        self.assertIn("| --- | --- |", rendering["body_text"])
        self.assertIn("markdown_table", rendering["preferred_blocks"])
        self.assertNotIn("markdown_table", rendering["avoid_blocks"])
        self.assertEqual(rendering["table_policy"], "preserve_markdown_tables_when_supported")
        self.assertTrue(any(block["type"] == "markdown_table" for block in rendering["body_blocks"]))
        self.assertIn("- Hermes: 강점: Gateway", rendering["fallback_body_text"])
        self.assertIn("markdown_table_to_bullets", rendering["fallback_transforms_applied"])

    def test_status_interaction_uses_source_rendering_profile(self) -> None:
        table_body = "\n".join(
            [
                "| Surface | Result |",
                "| --- | --- |",
                "| Hermes TUI | preserve table |",
            ]
        )
        status = {"next_action": "custom_table_status", "safe_summary": table_body}

        hermes_payload = build_chat_status_interaction(status, source="hermes")
        discord_payload = build_chat_status_interaction(status, source="discord")
        overridden_payload = build_chat_status_interaction(
            status,
            source="hermes",
            source_metadata={"render_profile": "limited_markdown"},
        )

        hermes_rendering = hermes_payload["chat_response"]["messenger_rendering"]
        discord_rendering = discord_payload["chat_response"]["messenger_rendering"]
        overridden_rendering = overridden_payload["chat_response"]["messenger_rendering"]
        self.assertEqual(hermes_rendering["render_profile"], "rich_markdown")
        self.assertIn("| --- | --- |", hermes_rendering["body_text"])
        self.assertIn("- Hermes TUI: Result: preserve table", hermes_rendering["fallback_body_text"])
        self.assertEqual(discord_rendering["render_profile"], "limited_markdown")
        self.assertNotIn("| --- | --- |", discord_rendering["body_text"])
        self.assertIn("- Hermes TUI: Result: preserve table", discord_rendering["body_text"])
        self.assertEqual(overridden_rendering["render_profile"], "limited_markdown")
        self.assertNotIn("| --- | --- |", overridden_rendering["body_text"])

    def test_messenger_rendering_converts_tables_without_outer_pipes(self) -> None:
        body = "\n".join(
            [
                "계열 | 강점",
                "--- | ---",
                "Hermes | Gateway",
            ]
        )

        rendering = messenger_rendering_contract(
            visible_prefix="[omh] research",
            first_line="[omh] research - 비교 결과입니다.",
            body=body,
            claim_boundary="Research summary is not execution evidence.",
        )

        self.assertEqual(rendering["body_text"], "- Hermes: 강점: Gateway")
        self.assertIn("markdown_table_to_bullets", rendering["transforms_applied"])

    def test_messenger_rendering_preserves_pipe_characters_inside_cells(self) -> None:
        body = "\n".join(
            [
                "| Case | Example | Notes |",
                "| --- | --- | --- |",
                "| Escaped | `a\\|b` | keeps escaped \\| text |",
                "| Code span | `x|y` | keeps inline code pipe |",
            ]
        )

        rendering = messenger_rendering_contract(
            visible_prefix="[omh] research",
            first_line="[omh] research - 비교 결과입니다.",
            body=body,
            claim_boundary="Research summary is not execution evidence.",
        )

        # The claim is about the cells, not the shape that carries them: an
        # escaped pipe and one inside a code span both survive the transform.
        self.assertIn("keeps escaped | text", rendering["body_text"])
        self.assertIn("keeps inline code pipe", rendering["body_text"])
        self.assertIn("`a|b`", rendering["body_text"])
        self.assertIn("`x|y`", rendering["body_text"])
        self.assertIn("markdown_table_to_aligned_block", rendering["transforms_applied"])

    def test_messenger_rendering_keeps_tables_inside_code_fences(self) -> None:
        body = "\n".join(
            [
                "예제는 그대로 보여줘야 합니다.",
                "",
                "```markdown",
                "| key | value |",
                "| --- | --- |",
                "| a | b |",
                "```",
            ]
        )

        rendering = messenger_rendering_contract(
            visible_prefix="[omh] research",
            first_line="[omh] research - 예제입니다.",
            body=body,
            claim_boundary="Research summary is not execution evidence.",
        )

        # The fenced table survives untouched; the only transform is the
        # limited-profile fence-language strip (blocks still carry the
        # language separately).
        self.assertEqual(rendering["transforms_applied"], ["fence_language_tags_stripped"])
        self.assertNotIn("markdown_table_to_bullets", rendering["transforms_applied"])
        self.assertIn("| --- | --- |", rendering["body_text"])
        self.assertNotIn("```markdown", rendering["body_text"])
        code_blocks = [block for block in rendering["body_blocks"] if block["type"] == "code_block"]
        self.assertEqual(code_blocks[0]["language"], "markdown")

    def test_native_render_uses_messenger_safe_body_for_tables(self) -> None:
        body = "\n".join(
            [
                "| 계열 | 강점 |",
                "| --- | --- |",
                "| Hermes | Gateway |",
            ]
        )
        rendering = messenger_rendering_contract(
            visible_prefix="[omh] research",
            first_line="[omh] research - 비교 결과입니다.",
            body=body,
            claim_boundary="Not execution evidence.",
        )
        rendered = render_native_command_response(
            {
                "thread_key": "discord:c1:m1",
                "chat_response": {
                    "kind": "plan",
                    "headline": "[omh] research - 비교 결과입니다.",
                    "body": body,
                    "state": {"phase": "planning"},
                    "messenger_rendering": rendering,
                    "actions": [],
                },
            },
            source="discord",
        )

        self.assertEqual(rendered["body"], body)
        self.assertEqual(rendered["body_text"], "- Hermes: 강점: Gateway")
        self.assertEqual(rendered["body_text_source"], "messenger_rendering.body_text")
        self.assertEqual(rendered["render_warnings"], [])

    def test_native_render_warns_when_messenger_safe_body_is_missing(self) -> None:
        body = "\n".join(
            [
                "| 계열 | 강점 |",
                "| --- | --- |",
                "| Hermes | Gateway |",
            ]
        )
        rendered = render_native_command_response(
            {
                "thread_key": "discord:c1:m1",
                "chat_response": {
                    "kind": "plan",
                    "headline": "[omh] research - 비교 결과입니다.",
                    "body": body,
                    "state": {"phase": "planning"},
                    "messenger_rendering": {"schema_version": "omh_messenger_rendering/v1"},
                    "actions": [],
                },
            },
            source="discord",
        )

        self.assertEqual(rendered["body"], body)
        self.assertEqual(rendered["body_text"], body)
        self.assertEqual(rendered["body_text_source"], "missing_messenger_rendering.body_text")
        self.assertIn("missing_messenger_safe_body", rendered["render_warnings"])

    def test_native_render_warns_on_producer_shape_without_a_resolved_render_profile(self) -> None:
        """The regression the old detector could not see.

        This hand-builds the exact route-hint rendering block from before the
        render-profile fix: seven keys, `profile` holding a raw source string,
        and no resolved `render_profile`. Back then `body_text` was present, so
        `missing_messenger_safe_body` stayed silent and the unsafe body shipped
        unannounced. Rebuilding that shape by hand keeps the tripwire honest
        even after the producer is fixed - it is the shape, not the current
        producer, that has to stay loud.
        """
        body = "\n".join(
            [
                "| 계열 | 강점 |",
                "| --- | --- |",
                "| Hermes | Gateway |",
            ]
        )
        legacy_rendering = {
            "schema_version": "messenger_route_hint_rendering/v1",
            "profile": "discord",
            "title": "[omh] hint:code-review",
            "body_text": body,
            "checkpoint_text": "체크포인트",
            "primary_action": {"id": "open_picker", "label": "Open omh"},
            "secondary_actions": [],
        }
        self.assertEqual(len(legacy_rendering), 7)
        self.assertNotIn("render_profile", legacy_rendering)

        rendered = render_native_command_response(
            {
                "thread_key": "discord:c1:m1",
                "chat_response": {
                    "kind": "hint",
                    "headline": "[omh] hint:code-review",
                    "body": body,
                    "messenger_rendering": legacy_rendering,
                    "actions": [],
                },
            },
            source="discord",
        )

        self.assertEqual(rendered["render_kind"], "chat_response")
        self.assertIn("missing_render_profile", rendered["render_warnings"])
        # The old code path stays intact: `body_text` was present, so the
        # absence-only warning correctly does not fire and the body is still
        # sourced from the rendering block.
        self.assertNotIn("missing_messenger_safe_body", rendered["render_warnings"])
        self.assertEqual(rendered["body_text_source"], "messenger_rendering.body_text")

    def test_native_render_warns_when_limited_profile_ships_an_untransformed_body(self) -> None:
        body = "\n".join(
            [
                "| 계열 | 강점 |",
                "| --- | --- |",
                "| Hermes | Gateway |",
            ]
        )

        rendered = render_native_command_response(
            {
                "thread_key": "discord:c1:m1",
                "chat_response": {
                    "kind": "plan",
                    "headline": "[omh] research - 비교 결과입니다.",
                    "body": body,
                    "messenger_rendering": {
                        "schema_version": "omh_messenger_rendering/v1",
                        "render_profile": "limited_markdown",
                        "body_text": body,
                        "transforms_applied": [],
                    },
                    "actions": [],
                },
            },
            source="discord",
        )

        self.assertIn("unsafe_limited_markdown_body", rendered["render_warnings"])
        # A resolved profile is present, so only the body-level code fires.
        self.assertNotIn("missing_render_profile", rendered["render_warnings"])

    def test_native_render_stays_silent_for_a_rich_profile_body_that_keeps_tables(self) -> None:
        body = "\n".join(
            [
                "| 계열 | 강점 |",
                "| --- | --- |",
                "| Hermes | Gateway |",
            ]
        )
        rendering = messenger_rendering_contract(
            visible_prefix="[omh] research",
            first_line="[omh] research - 비교 결과입니다.",
            body=body,
            claim_boundary="Not execution evidence.",
            render_profile="rich_markdown",
        )

        rendered = render_native_command_response(
            {
                "thread_key": "hermes:c1:m1",
                "chat_response": {
                    "kind": "plan",
                    "headline": "[omh] research - 비교 결과입니다.",
                    "body": body,
                    "messenger_rendering": rendering,
                    "actions": [],
                },
            },
            source="hermes",
        )

        # A rich-markdown body is *supposed* to keep its table, so the
        # untransformed-body check must not treat it as a defect.
        self.assertIn("| --- | --- |", rendered["body_text"])
        self.assertEqual(rendered["render_warnings"], [])

    def test_native_render_reports_no_warnings_for_healthy_producer_payloads(self) -> None:
        messages = ("코드 리뷰 해줘", "결제 실패 이슈가 자주 나와", "쿠버네티스 장애 상황에서 Cloudy가 적절히 진단하나?")
        checked = 0
        for source in ("discord", "slack", "telegram"):
            for message in messages:
                interaction = build_chat_interaction_payload(message, source=source)
                route_hint = build_chat_route_hint_payload(message, source=source)
                for path, payload in (("interaction", interaction), ("route_hint", route_hint)):
                    with self.subTest(source=source, message=message, path=path):
                        rendered = render_native_command_response(payload, source=source)
                        if rendered["render_kind"] != "chat_response":
                            continue
                        rendering = payload["chat_response"]["messenger_rendering"]
                        # Assert the payload is real before asserting it is
                        # clean, so an empty body could never make the
                        # no-warnings assertion pass vacuously.
                        self.assertEqual(rendering["render_profile"], "limited_markdown")
                        self.assertTrue(rendering["body_text"])
                        self.assertTrue(rendered["body_text"])
                        self.assertEqual(rendered["body_text_source"], "messenger_rendering.body_text")
                        self.assertEqual(rendered["render_warnings"], [])
                        checked += 1
        self.assertEqual(checked, 18)

    def test_route_mode_exposes_visible_omh_usage_trace_for_multiple_workflows(self) -> None:
        cases = (
            ("릴리즈 전에 README claim이 실제 코드와 맞는가 봐줘", "code-review"),
            # The displayed name, not the catalog key: `ultraqa` installs as
            # `ulw-qa` and is what a reader can type back (#1249).
            ("쿠버네티스 장애 상황에서 Cloudy가 적절히 진단하나?", "ulw-qa"),
            ("결제 실패 이슈가 자주 나와", "feedback-triage"),
        )

        for message, workflow in cases:
            with self.subTest(workflow=workflow):
                response = build_chat_interaction_payload(message, source="discord")["chat_response"]

                self.assertEqual(response["usage_trace"]["visible_prefix"], f"[omh] {workflow}")
                self.assertTrue(response["headline"].startswith(f"[omh] {workflow} - "))
                self.assertNotIn("[omh]", response["body"])

    def test_feedback_triage_interaction_shows_investigation_before_coding(self) -> None:
        payload = build_chat_interaction_payload("결제 실패 이슈가 자주 나와", source="discord")

        response = payload["chat_response"]
        trace = response["usage_trace"]
        explanation = response["state"]["workflow_explanation"]
        actions = {action["id"]: action for action in response["actions"]}

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["route"]["selected_skill"], "feedback-triage")
        self.assertEqual(payload["next_action"], "triage_feedback")
        self.assertEqual(response["kind"], "feedback_triage")
        self.assertEqual(trace["visible_prefix"], "[omh] feedback-triage")
        self.assertEqual(trace["evidence_state"], "prepared_not_observed")
        self.assertEqual(response["plain_headline"], "I can triage this signal before anyone codes.")
        self.assertIn("cluster reports", response["body"])
        self.assertIn("reproduction questions", response["body"])
        self.assertIn("coding handoff only follows", response["body"])
        self.assertTrue(actions["triage_feedback"]["enabled"])
        self.assertFalse(actions["prepare_coding_handoff"]["enabled"])
        self.assertIn("classified bug/request/question", actions["prepare_coding_handoff"]["payload"]["requires"])
        self.assertTrue(actions["prepare_report_package"]["enabled"])
        self.assertIn("completed feedback triage", explanation["not_evidence_yet"])
        self.assertIn("reproduction evidence", explanation["not_evidence_yet"])
        self.assertIn("coding handoff", explanation["not_evidence_yet"])
        self.assertIn("verification", explanation["not_evidence_yet"])
        self.assertIn("feedback-triage", explanation["recommended_reply"])
        self.assertIn("triage feedback", explanation["recommended_reply"])
        self.assertIn("not evidence of completed feedback triage", explanation["recommended_reply"])
        self.assertNotIn("not completed feedback triage evidence", explanation["recommended_reply"])
        self.assertEqual(explanation["primary_action_label"], "Open omh-feedback-triage")
        self.assertIn("do not claim completed feedback triage", explanation["primary_action_hint"])

    def test_plan_interaction_keeps_route_specific_reason_in_workflow_explanation(self) -> None:
        payload = build_chat_interaction_payload("I want to safely add a feature to this repo", source="discord")

        response = payload["chat_response"]
        explanation = response["state"]["workflow_explanation"]

        self.assertEqual(payload["mode"], "plan")
        self.assertEqual(payload["route"]["selected_skill"], "ralplan")
        self.assertEqual(response["kind"], "plan")
        # `route` keeps the catalog key it routes on; the explanation a
        # reader sees carries the invocable name.
        self.assertEqual(explanation["selected_workflow"], "ulw-plan")
        self.assertIn("safe feature-change language", explanation["why_this_workflow"])
        self.assertEqual(explanation["next_action"], "accept_or_revise_plan")
        self.assertEqual(explanation["route_next_action"], "present_plan")
        self.assertIn("accept or revise plan", explanation["recommended_reply"])
        self.assertIn("not evidence of plan acceptance", explanation["recommended_reply"])
        self.assertIn("preparing a reviewed plan", explanation["route_recommended_reply"])
        self.assertIn("not evidence of execution", explanation["route_recommended_reply"])
        self.assertIn("do not claim plan acceptance", explanation["primary_action_hint"])
        self.assertIn("do not claim execution", explanation["route_primary_action_hint"])

    def test_review_quality_cards_expose_verification_boundaries(self) -> None:
        cases = (
            (
                "쿠버네티스 장애 상황에서 Cloudy가 적절히 진단하나?",
                "ultraqa",
                "qa_review",
                "I can turn this into QA scenarios and observed checks.",
                "scenario execution",
                "dispatch_to_workflow",
            ),
            (
                "AI가 했다고 했는데 실제로 뭐 했는지 모르겠다",
                "code-review",
                "review_check",
                "I can review the claims before we call this done.",
                "completed review",
                "prepare_review_or_followup_handoff",
            ),
            (
                "run an incident postmortem SLO error budget service reliability review",
                "reliability-review",
                "reliability_review",
                "I can review reliability without declaring the system healthy.",
                "SLO pass",
                "prepare_reliability_review",
            ),
        )

        for message, workflow, kind, headline, not_evidence, primary_action in cases:
            with self.subTest(workflow=workflow):
                payload = build_chat_interaction_payload(message, source="discord")

                response = payload["chat_response"]
                explanation = response["state"]["workflow_explanation"]
                actions = {str(action["id"]): action for action in response["actions"]}

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], workflow)
                self.assertEqual(response["kind"], kind)
                self.assertEqual(response["plain_headline"], headline)
                self.assertEqual(response["state"]["selected_workflow"], workflow)
                expected_schema = (
                    "ops_service_quality_board/v1"
                    if workflow == "ops-observability-card"
                    else "harness_session_inventory/v1"
                    if workflow == "harness-session-inventory"
                    else f"{kind}_card/v1"
                )
                self.assertEqual(response["state"]["artifact_schema"], expected_schema)
                self.assertEqual(response["actions"][0]["id"], primary_action)
                self.assertIn(not_evidence, explanation["not_evidence_yet"])
                self.assertIn("verification", response["claim_boundary"].lower())
                if workflow in {"code-review", "reliability-review"}:
                    self.assertFalse(actions["prepare_coding_handoff"]["enabled"])
                if workflow == "ultraqa":
                    self.assertEqual(actions["dispatch_to_workflow"]["payload"]["claim_boundary"], "route_only_not_scenario_execution")

    def test_delivery_runtime_cards_expose_execution_boundaries(self) -> None:
        cases = (
            (
                "take this product idea from plan to deploy and monitor safely",
                "idea-to-deploy",
                "app_delivery_loop",
                "I can shape this into a product delivery loop.",
                "implementation",
                "present_app_delivery_loop",
            ),
            (
                "run a CTO loop for roadmap architecture tradeoffs delivery risk and release readiness",
                "cto-loop",
                "cto_loop",
                "I can run this as a leadership decision loop.",
                "architecture sign-off",
                "run_cto_loop",
            ),
            (
                "deploy and monitor this release with rollback and health checks",
                "deploy-and-monitor",
                "deploy_monitor_plan",
                "I can prepare the deploy and monitor plan.",
                "deploy execution",
                "prepare_deploy_monitor_plan",
            ),
            (
                "Claude Code로 넘길지 Codex로 넘길지 정해줘",
                "executor-runtime-readiness",
                "executor_runtime_readiness",
                "I can check which coding path is ready.",
                "executor dispatch",
                "prepare_executor_runtime_readiness",
            ),
        )

        for message, workflow, kind, headline, not_evidence, primary_action in cases:
            with self.subTest(workflow=workflow):
                payload = build_chat_interaction_payload(message, source="discord")

                response = payload["chat_response"]
                explanation = response["state"]["workflow_explanation"]
                actions = {str(action["id"]): action for action in response["actions"]}

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], workflow)
                self.assertEqual(response["kind"], kind)
                self.assertEqual(response["plain_headline"], headline)
                self.assertEqual(response["state"]["selected_workflow"], workflow)
                expected_schema = (
                    "ops_service_quality_board/v1"
                    if workflow == "ops-observability-card"
                    else "harness_session_inventory/v1"
                    if workflow == "harness-session-inventory"
                    else f"{kind}_card/v1"
                )
                self.assertEqual(response["state"]["artifact_schema"], expected_schema)
                self.assertEqual(response["actions"][0]["id"], primary_action)
                self.assertIn(not_evidence, explanation["not_evidence_yet"])
                self.assertIn("execution", response["claim_boundary"].lower())
                if workflow in {"idea-to-deploy", "cto-loop"}:
                    self.assertFalse(actions["prepare_coding_handoff"]["enabled"])
                if workflow == "executor-runtime-readiness":
                    self.assertTrue(actions["choose_executor"]["enabled"])

    def test_workflow_operations_cards_expose_observation_boundaries(self) -> None:
        cases = (
            (
                "매일 아침 릴리즈 위험을 확인하고 변화가 있으면 슬랙에 알려줘",
                "automation-blueprint",
                "automation_blueprint",
                "I can turn this into a scheduled ops blueprint.",
                "host cron creation",
                "prepare_scheduled_ops_blueprint",
            ),
            (
                "우리 팀 Hermes agent 여러 명이 같이 일할 때 역할과 보드를 잡아줘",
                "agent-board",
                "agent_board",
                "I can prepare a board for multiple Hermes agents.",
                "target acceptance",
                "prepare_agent_board_card",
            ),
            (
                "Hermes가 기억하고 있는 프로젝트 맥락이 오래된 것 같아 정리해줘",
                "memory-sync",
                "memory_curation",
                "I can review Hermes memory candidates and prepare a write diff for your approval.",
                "prepared guidance only: no OMH surface invokes, applies, or observes a MEMORY.md/USER.md write",
                "prepare_memory_sync",
            ),
            (
                "route Discord Slack Telegram threads with delivery policy",
                "gateway-intent-card",
                "gateway_intent",
                "I can normalize this gateway intent before platform work.",
                "platform login",
                "prepare_gateway_intent_card",
            ),
            (
                "이 보고서를 파일로 만들어서 첨부할 수 있게 준비해줘",
                "deliverable-package",
                "deliverable_package",
                "I can prepare the deliverable package and its delivery trail.",
                "binary generation",
                "prepare_deliverable_package",
            ),
            (
                "does OMH support voice commands?",
                "voice-operator",
                "voice_operator",
                "I can turn the short request into a safe operator card.",
                "speech recognition proof",
                "prepare_voice_operator_card",
            ),
            (
                "can OMH help with MCP setup?",
                "toolbelt-readiness",
                "toolbelt_readiness",
                "I can check the tools this workflow needs before claiming it can run.",
                "MCP installation",
                "prepare_toolbelt_readiness",
            ),
            (
                "inventory Codex Claude Code Hermes MCP configs and worktrees for drift",
                "harness-session-inventory",
                "harness_session_inventory",
                "I can inventory sessions, MCP configs, and worktrees without inventing runtime proof.",
                "host load",
                "prepare_harness_session_inventory",
            ),
            (
                "show token cost latency run history for this automation loop",
                "ops-observability-card",
                "ops_observability",
                "I can prepare observability without inventing provider truth.",
                "provider billing truth",
                "prepare_ops_observability_card",
            ),
            (
                "skill-scout find existing skill candidates before creating a release-note workflow",
                "skill-scout",
                "skill_scout",
                "I can scout existing skill candidates before creating a new one.",
                "external source trust",
                "prepare_skill_scout",
            ),
            (
                "skill-health show the skill portfolio dashboard with failure patterns",
                "skill-health",
                "skill_health",
                "I can prepare a skill portfolio health dashboard.",
                "automatic skill mutation",
                "prepare_skill_health",
            ),
            (
                "agent-debug capture why this agent is looping on tool calls",
                "agent-debug",
                "agent_debug",
                "I can debug a stuck agent run without pretending to reset it.",
                "hidden state mutation",
                "prepare_agent_debug",
            ),
            (
                "instinct-ledger turn repeated lessons into project-scoped instincts",
                "instinct-ledger",
                "instinct_ledger",
                "I can turn repeated lessons into scoped instinct candidates.",
                "global promotion",
                "prepare_instinct_ledger",
            ),
            (
                "회의록 히스토리 관리하고 스크럼 스프린트 회고 운영 리듬 정리해줘",
                "operating-rhythm",
                "operating_rhythm",
                "I can turn this into an operating rhythm record.",
                "meeting completion",
                "prepare_operating_record",
            ),
            (
                "첨부한 엑셀을 월간 보고서 PDF랑 PPT로 만들 수 있게 정리해줘",
                "materials-package",
                "materials_package",
                "I can prepare the material package without pretending files exist.",
                "binary export",
                "prepare_material_package",
            ),
            (
                "I need a weekly leadership brief from support tickets, competitor news, and release risks",
                "research-department",
                "research_department",
                "I can organize this into a research department flow.",
                "source retrieval",
                "prepare_research_department_plan",
            ),
            (
                "GitHub issue 들어온 걸 PR 만들 수 있게 정리해줘",
                "github-event-ops",
                "github_event_ops",
                "I can prepare this GitHub event without claiming webhook work happened.",
                "webhook receipt",
                "prepare_github_event_ops_card",
            ),
        )

        for message, workflow, kind, headline, not_evidence, primary_action in cases:
            with self.subTest(workflow=workflow):
                payload = build_chat_interaction_payload(message, source="discord")

                response = payload["chat_response"]
                explanation = response["state"]["workflow_explanation"]
                actions = {str(action["id"]): action for action in response["actions"]}

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], workflow)
                self.assertEqual(response["kind"], kind)
                self.assertEqual(response["plain_headline"], headline)
                self.assertEqual(response["state"]["selected_workflow"], workflow)
                expected_schema = (
                    "ops_service_quality_board/v1"
                    if workflow == "ops-observability-card"
                    else "skill_scout_recommendation/v1"
                    if workflow == "skill-scout"
                    else "skill_health_card/v1"
                    if workflow == "skill-health"
                    else "agent_debug_report/v1"
                    if workflow == "agent-debug"
                    else "instinct_ledger_plan/v1"
                    if workflow == "instinct-ledger"
                    else "harness_session_inventory/v1"
                    if workflow == "harness-session-inventory"
                    else f"{kind}_card/v1"
                )
                self.assertEqual(response["state"]["artifact_schema"], expected_schema)
                self.assertEqual(response["actions"][0]["id"], primary_action)
                self.assertIn(not_evidence, explanation["not_evidence_yet"])
                self.assertIn(not_evidence, response["claim_boundary"])
                if workflow == "github-event-ops":
                    self.assertFalse(actions["prepare_coding_handoff"]["enabled"])
                if workflow == "research-department":
                    self.assertTrue(actions["run_hermes_research"]["enabled"])
                if workflow == "memory-sync":
                    self.assertTrue(actions["show_memory_status"]["enabled"])
                    self.assertIn("no OMH surface invokes, applies, or observes a native MEMORY.md/USER.md write", response["claim_boundary"])
                if workflow in {"gateway-intent-card", "toolbelt-readiness", "automation-blueprint"}:
                    self.assertIn("prepare_toolbelt_readiness", actions)

    def test_blocker_status_uses_status_usage_trace_label(self) -> None:
        response = build_chat_response_from_status({"next_action": "surface_ci_blocker"})

        self.assertEqual(response["kind"], "blocker")
        self.assertTrue(response["headline"].startswith("[omh] status - "))
        self.assertEqual(response["usage_trace"]["visible_prefix"], "[omh] status")
        self.assertEqual(response["usage_trace"]["evidence_state"], "observed_partial")

    def test_omh_first_use_questions_render_quickstart_card_without_shell(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            for message in (
                "what should I do next with OMH setup?",
                "omh 상태랑 다음 액션 알려줘",
                "OMH 설치됐는데 이제 뭐해?",
                "OMH 설치했는데 Hermes에게 뭐라고 말하면 돼?",
                "설치 후 첫 실행이 헷갈려",
                "처음 설치한 사람이 뭘 해야 하는지 모르겠어",
                "is OMH installed correctly?",
            ):
                with self.subTest(message=message):
                    payload = build_chat_interaction_payload(message, source="discord", paths=paths)

                    self.assertEqual(payload["mode"], "status")
                    self.assertEqual(payload["next_action"], "show_quickstart")
                    self.assertEqual(payload["route"]["selected_skill"], "oh-my-hermes")
                    self.assertEqual(payload["route"]["recommendations"][0]["matched"], ["omh_quickstart_question"])
                    self.assertEqual(payload["chat_response"]["kind"], "quickstart")
                    self.assertTrue(payload["chat_response"]["headline"].startswith("[omh] quickstart - "))
                    self.assertIn("OMH quickstart is", payload["chat_response"]["body"])
                    self.assertIn("Local status:", payload["chat_response"]["body"])
                    self.assertIn("Next in Hermes:", payload["chat_response"]["body"])
                    self.assertIn("Use OMH request-to-handoff", payload["chat_response"]["body"])
                    self.assertIn("High-value things to try:", payload["chat_response"]["body"])
                    self.assertIn("Frontend Rescue", payload["chat_response"]["body"])
                    self.assertIn("Repo First-Win", payload["chat_response"]["body"])
                    self.assertIn("Failure-to-Fix", payload["chat_response"]["body"])
                    self.assertIn("Boundary:", payload["chat_response"]["body"])
                    rendering_blocks = payload["chat_response"]["messenger_rendering"]["body_blocks"]
                    self.assertGreaterEqual(
                        sum(1 for block in rendering_blocks if block["type"] == "bullet"),
                        5,
                    )
                    state = payload["chat_response"]["state"]
                    self.assertEqual(state["status_source"], "omh_quickstart")
                    self.assertEqual(state["quickstart_card"]["schema_version"], "omh_quickstart_card/v1")
                    self.assertEqual(state["quickstart_card"]["source"], "discord")
                    self.assertEqual(len(state["quickstart_card"]["first_value_packs"]), 6)
                    starters = state["quickstart_card"]["natural_language_starters"]
                    self.assertGreaterEqual(len(starters), 7)
                    self.assertEqual(starters[0]["selection_basis"], "common_request_coverage")
                    self.assertEqual(starters[0]["expected_route_action"], "dispatch")
                    self.assertEqual(starters[0]["expected_workflow"], "feedback-triage")
                    self.assertEqual(
                        state["quickstart_card"]["first_value_packs"][0]["label"],
                        "Frontend Rescue",
                    )
                    roadmap = state["capability_gap_roadmap"]
                    self.assertEqual(roadmap["schema_version"], "omh_capability_gap_roadmap/v1")
                    self.assertGreaterEqual(roadmap["summary"]["baseline_product_gaps"], 1)
                    self.assertEqual(state["roadmap_next_actions"][0]["id"], "run_setup")
                    self.assertEqual(state["workflow_explanation"]["label"], "quickstart")
                    self.assertNotIn(message, json.dumps(payload))

    def test_explicit_omh_status_questions_can_still_render_probe_roadmap(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            payload = build_chat_interaction_payload("show OMH status", source="discord", paths=paths)

            self.assertEqual(payload["mode"], "status")
            self.assertEqual(payload["next_action"], "show_status")
            self.assertEqual(payload["route"]["selected_skill"], "oh-my-hermes")
            self.assertEqual(payload["chat_response"]["kind"], "status")
            self.assertTrue(payload["chat_response"]["headline"].startswith("[omh] status - "))
            self.assertIn("Current status:", payload["chat_response"]["body"])
            self.assertIn("OMH setup gaps:", payload["chat_response"]["body"])
            self.assertIn("Next action:", payload["chat_response"]["body"])
            self.assertNotIn("- Next:", payload["chat_response"]["body"])
            self.assertIn("Boundary:", payload["chat_response"]["body"])
            rendering_blocks = payload["chat_response"]["messenger_rendering"]["body_blocks"]
            self.assertGreaterEqual(
                sum(1 for block in rendering_blocks if block["type"] == "bullet"),
                4,
            )
            state = payload["chat_response"]["state"]
            self.assertEqual(state["status_source"], "omh_probe")
            roadmap = state["capability_gap_roadmap"]
            self.assertEqual(roadmap["schema_version"], "omh_capability_gap_roadmap/v1")
            self.assertGreaterEqual(roadmap["summary"]["baseline_product_gaps"], 1)
            self.assertEqual(state["roadmap_next_actions"][0]["id"], "run_setup")
            self.assertEqual(state["workflow_explanation"]["label"], "status")

    def test_direct_omh_invocation_exposes_skill_picker(self) -> None:
        payload = build_chat_interaction_payload("./omh", source="discord")

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "choose_skill")
        self.assertEqual(payload["route"]["selected_skill"], "oh-my-hermes")
        self.assertEqual(payload["chat_response"]["kind"], "skill_picker")
        self.assertIn("Best default:", payload["chat_response"]["body"])
        self.assertIn("Families:", payload["chat_response"]["body"])
        self.assertIn("Route for me:", payload["chat_response"]["body"])
        rendering_blocks = payload["chat_response"]["messenger_rendering"]["body_blocks"]
        self.assertGreaterEqual(
            sum(1 for block in rendering_blocks if block["type"] == "bullet"),
            5,
        )
        picker = payload["chat_response"]["state"]["skill_picker"]
        self.assertEqual(picker["schema_version"], "omh_skill_picker/v1")
        self.assertEqual(picker["selection_mode"], "single_select")
        option_ids = {option["id"] for option in picker["options"]}
        self.assertTrue({"oh-my-hermes", "deep-interview", "ralplan", "loop", "ultrawork"} <= option_ids)
        self.assertIn("source-finder", option_ids)
        self.assertIn("paper-learning", option_ids)
        self.assertEqual(picker["featured_options"][0]["id"], "oh-my-hermes")
        picker_families = {family["id"]: family for family in picker["capability_families"]}
        self.assertEqual(picker_families["plan_and_decide"]["label"], "Plan and decide")
        self.assertIn("paper-learning", picker_families["learn_and_gather"]["primary_workflows"])
        self.assertIn("img-summary", picker_families["create_materials_and_visuals"]["primary_workflows"])
        self.assertIn("Claude Code", picker_families["delegate_coding_and_ship"]["executor_choices"])
        picker_family_workflows = [
            workflow
            for family in picker["capability_families"]
            for workflow in family["primary_workflows"]
        ]
        self.assertEqual(len(picker_family_workflows), len(set(picker_family_workflows)))
        picker_groups = {group["id"]: group for group in picker["groups"]}
        self.assertTrue({"intent_to_plan", "company_product_ops", "deliverables_and_visuals", "coding_and_runtime"} <= picker_groups.keys())
        self.assertIn("loop", picker_groups["intent_to_plan"]["option_ids"])
        self.assertIn("source-finder", picker_groups["company_product_ops"]["option_ids"])
        self.assertIn("paper-learning", picker_groups["company_product_ops"]["option_ids"])
        self.assertIn("img-summary", picker_groups["deliverables_and_visuals"]["option_ids"])
        self.assertIn("code-review", picker_groups["coding_and_runtime"]["option_ids"])
        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertIn("choose_skill", actions)
        self.assertIn("search_skills", actions)
        self.assertEqual(actions["choose_skill"]["payload"]["schema_version"], "omh_skill_picker/v1")
        self.assertEqual(actions["choose_skill"]["payload"]["featured_options"][0]["id"], "oh-my-hermes")
        action_families = {family["id"]: family for family in actions["choose_skill"]["payload"]["capability_families"]}
        self.assertIn("code-review", action_families["delegate_coding_and_ship"]["primary_workflows"])
        action_groups = {group["id"]: group for group in actions["choose_skill"]["payload"]["groups"]}
        self.assertIn("feedback-triage", action_groups["company_product_ops"]["option_ids"])
        self.assertIn("source-finder", action_groups["company_product_ops"]["option_ids"])
        self.assertIn("paper-learning", action_groups["company_product_ops"]["option_ids"])
        self.assertIn("routing intent only", payload["chat_response"]["claim_boundary"])

    def test_natural_catalog_questions_open_picker_without_shell(self) -> None:
        for message in (
            "what can OMH do?",
            "what can I do with OMH?",
            "what does OMH do?",
            "how can OMH help my team?",
            "Can OMH help with planning, research, and coding?",
            "what can OMH do for planning/research/coding?",
            "Can OMH help with planning/research/coding?",
            "OMH로 뭐 할 수 있어?",
            "OMH가 뭐 해줄 수 있어?",
            "OMH는 뭘 도와줘?",
            "OMH가 우리 팀에서 어떻게 쓰여?",
            "OMH로 계획/리서치/코딩까지 도와줄 수 있어?",
            "OMH에서 deep-interview/ralplan/loop는 뭐야?",
            "OMH 명령어 뭐 있어?",
            "OMH로 할 수 있는 workflow가 뭐야?",
            "skill들은 뭐 있어?",
            "what OMH workflows are available?",
            "¿Qué comandos de OMH están disponibles?",
            "Quelles commandes OMH sont disponibles ?",
            "Welche OMH Workflows gibt es?",
            "OMHで使えるスキルは？",
            "OMH 有哪些工作流？",
            "Quais workflows do OMH estão disponíveis?",
            "Какие команды OMH доступны?",
        ):
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["next_action"], "choose_skill")
                self.assertEqual(payload["chat_response"]["kind"], "skill_picker")
                self.assertTrue(payload["chat_response"]["state"]["catalog_question"])
                copy_locale = detect_copy_locale(message)
                localized_markers = {
                    "ko": ("shell 명령 승인을 받지 않아도", "먼저 이렇게 시작하세요:"),
                    "ja": ("shell command の承認なし", "まずここから:"),
                    "zh": ("不需要先批准 shell command", "从这里开始:"),
                    "es": ("No necesitas aprobar un shell command", "Empieza aquí:"),
                    "fr": ("Pas besoin d'approuver un shell command", "Commencez ici:"),
                    "de": ("Du musst keinen shell command freigeben", "Start hier:"),
                }
                if copy_locale in localized_markers:
                    intro_marker, start_marker = localized_markers[copy_locale]
                    self.assertIn(intro_marker, payload["chat_response"]["body"])
                    self.assertIn(start_marker, payload["chat_response"]["body"])
                else:
                    self.assertIn("shell command", payload["chat_response"]["body"])
                    self.assertIn("planning, ops, deliverables, coding handoffs, loops, and status", payload["chat_response"]["body"])
                    self.assertIn("Start here:", payload["chat_response"]["body"])
                self.assertIn("Capability families:", payload["chat_response"]["body"])
                self.assertIn("Route for me:", payload["chat_response"]["body"])
                rendering_blocks = payload["chat_response"]["messenger_rendering"]["body_blocks"]
                self.assertGreaterEqual(
                    sum(1 for block in rendering_blocks if block["type"] == "bullet"),
                    7,
                )
                picker = payload["chat_response"]["state"]["skill_picker"]
                option_ids = {option["id"] for option in picker["options"]}
                self.assertTrue({"oh-my-hermes", "loop", "ultrawork"} <= option_ids)
                self.assertIn("source-finder", option_ids)
                self.assertIn("paper-learning", option_ids)
                self.assertEqual(picker["featured_options"][0]["id"], "oh-my-hermes")
                picker_groups = {group["id"]: group for group in picker["groups"]}
                self.assertIn("ultrawork", picker_groups["intent_to_plan"]["option_ids"])
                self.assertIn("img-summary", picker_groups["deliverables_and_visuals"]["option_ids"])
                primer = payload["chat_response"]["state"]["context_primer"]
                self.assertEqual(primer["schema_version"], "omh_context_primer/v1")
                self.assertIn("Hermes workflow layer", primer["summary"])
                primer_families = {family["id"]: family for family in primer["capability_families"]}
                self.assertIn("ralplan", primer_families["plan_and_decide"]["primary_workflows"])
                self.assertIn("img-summary", primer_families["create_materials_and_visuals"]["primary_workflows"])
                self.assertIn("Codex", primer_families["delegate_coding_and_ship"]["executor_choices"])
                groups = {group["id"]: group for group in primer["workflow_groups"]}
                self.assertTrue({"intent_to_plan", "company_product_ops", "deliverables_and_visuals", "coding_and_runtime"} <= groups.keys())
                self.assertIn("img-summary", groups["deliverables_and_visuals"]["workflows"])
                self.assertIn("loop", groups["intent_to_plan"]["workflows"])
                self.assertIn("feedback-triage", groups["company_product_ops"]["workflows"])
                self.assertIn("source-finder", groups["company_product_ops"]["workflows"])
                self.assertIn("paper-learning", groups["company_product_ops"]["workflows"])
                self.assertIn("code-review", groups["coding_and_runtime"]["workflows"])
                primer_cards = {card["id"]: card for card in primer["workflow_context_cards"]}
                self.assertIn("source-finder", primer_cards["research_and_ops"]["representative_workflows"])
                self.assertIn("paper-learning", primer_cards["research_and_ops"]["representative_workflows"])
                self.assertIn("img-summary", primer_cards["materials_and_visuals"]["representative_workflows"])
                self.assertIn("ultrawork", primer_cards["coding_handoff"]["representative_workflows"])
                self.assertIn("Prepared plans", primer["evidence_rule"])
                capability_summary = payload["chat_response"]["state"]["capability_summary"]
                self.assertEqual(capability_summary["schema_version"], "omh_capability_summary/v1")
                summary_families = {family["id"]: family for family in capability_summary["capability_families"]}
                lanes = {lane["id"]: lane for lane in capability_summary["lanes"]}
                summary_cards = {card["id"]: card for card in capability_summary["workflow_context_cards"]}
                self.assertTrue({"intent_to_plan", "materials_and_visuals", "coding_handoff"} <= lanes.keys())
                self.assertIn("paper-learning", summary_families["learn_and_gather"]["primary_workflows"])
                self.assertIn("Claude Code", summary_families["delegate_coding_and_ship"]["executor_choices"])
                self.assertIn("img-summary", lanes["materials_and_visuals"]["primary_skills"])
                # ULW fold (issue #954, PR D): ultraprocess's awareness lane
                # moved to coding_handoff with the other folded contracts.
                self.assertIn("ultrawork", lanes["coding_handoff"]["primary_skills"])
                self.assertIn("feedback-triage", summary_cards["research_and_ops"]["representative_workflows"])
                self.assertIn("source-finder", summary_cards["research_and_ops"]["representative_workflows"])
                self.assertIn("paper-learning", summary_cards["research_and_ops"]["representative_workflows"])
                self.assertIn("code-review", lanes["coding_handoff"]["primary_skills"])
                intent_playbooks = {playbook["id"] for playbook in lanes["intent_to_plan"]["representative_playbooks"]}
                self.assertIn("request-to-handoff", intent_playbooks)
                self.assertTrue(
                    any("Prepared OMH capability" in boundary for boundary in capability_summary["evidence_boundary"])
                )
                self.assertNotIn("run_local_operator_check", json.dumps(payload))

    def test_omh_intro_questions_render_context_brief_before_picker(self) -> None:
        for message in (
            "explain OMH for a new Hermes user",
            "OMH가 뭐야? 어떻게 써?",
            "OMH 사용법 소개해줘",
        ):
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["next_action"], "show_context_brief")
                self.assertEqual(payload["route"]["selected_skill"], "oh-my-hermes")
                self.assertEqual(payload["route"]["recommendations"][0]["matched"], ["omh_intro_question"])
                response = payload["chat_response"]
                self.assertEqual(response["kind"], "context_brief")
                self.assertTrue(response["headline"].startswith("[omh] context - "))
                self.assertIn("Hermes workflow layer", response["body"])
                self.assertIn("install once", response["body"])
                self.assertIn("Use it for:", response["body"])
                self.assertIn("How to start:", response["body"])
                self.assertIn("workflow picker", response["body"])
                rendering_blocks = response["messenger_rendering"]["body_blocks"]
                self.assertGreaterEqual(len(rendering_blocks), 5)
                self.assertGreaterEqual(
                    sum(1 for block in rendering_blocks if block["type"] == "bullet"),
                    3,
                )
                state = response["state"]
                self.assertEqual(state["status_source"], "omh_context_brief")
                self.assertEqual(state["context_brief"]["schema_version"], "omh_context_brief/v1")
                self.assertEqual(state["context_brief"]["source"], "discord")
                self.assertEqual(state["workflow_explanation"]["label"], "context")
                actions = {action["id"]: action for action in response["actions"]}
                self.assertEqual(actions["show_context_brief"]["style"], "primary")
                self.assertEqual(actions["show_skill_picker"]["style"], "secondary")
                self.assertEqual(actions["show_quickstart"]["style"], "secondary")
                self.assertNotIn(message, json.dumps(payload))

    def test_non_catalog_command_and_skill_questions_do_not_open_picker(self) -> None:
        for message in (
            "show me the command to install OMH",
            "what command is available to install OMH?",
            "what command should I run to verify installation?",
            "what can OMH do to install itself?",
            "what skills are needed to debug this Python error?",
            "what does OMH do in src/omh/routing/catalog_questions.py?",
            "explain what OMH does in this README section",
            "search docs/WORKFLOWS.md for loop",
            "show img-summary in README.md",
            "how can Hermes help my team?",
            "list files that mention command injection",
            "¿Qué comando debería ejecutar para instalar OMH?",
            "Quel workflow dois-je utiliser pour ce bug Python?",
            "Welche Datei erwähnt command injection?",
        ):
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertNotEqual(payload["chat_response"]["kind"], "skill_picker")
                self.assertNotEqual(payload["next_action"], "choose_skill")
                self.assertNotIn("catalog_question", payload["chat_response"]["state"])
                self.assertNotIn("capability_summary", payload["chat_response"]["state"])

    def test_file_lookup_fallback_card_uses_lookup_copy(self) -> None:
        for message in ("search docs/WORKFLOWS.md for loop", "README 파일 찾아줘"):
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "clarify")
                self.assertEqual(payload["route"]["action"], "fallback")
                self.assertEqual(payload["next_action"], "answer_file_lookup")
                response = payload["chat_response"]
                self.assertEqual(response["kind"], "clarification")
                if any("\uac00" <= char <= "\ud7a3" for char in message):
                    self.assertIn("파일/텍스트 확인", response["body"])
                else:
                    self.assertIn("straight from the file or text in the request", response["body"])
                # The Hermes-facing instruction keeps its own field; the body is
                # the card copy in every locale.
                self.assertNotIn("Answer this as a file or text lookup", response["body"])
                self.assertIn("file or text lookup", response["state"]["routing_instruction"])
                self.assertEqual(response["state"]["lookup_kind"], "file_or_text")
                explanation = response["state"]["workflow_explanation"]
                self.assertIn("I will answer this as a file or text lookup", explanation["route_recommended_reply"])
                self.assertNotIn("target is clear", explanation["route_recommended_reply"])
                self.assertIn("file inspection", explanation["claim_boundary"])
                self.assertIn("file inspection", explanation["not_evidence_yet"])
                self.assertNotIn("review", explanation["not_evidence_yet"])
                self.assertNotIn("choose the right workflow", response["body"])
                actions = {action["id"]: action for action in response["actions"]}
                self.assertIn("answer:file_lookup", actions)
                self.assertTrue(actions["answer:file_lookup"]["enabled"])

    def test_plain_how_to_and_text_transform_use_direct_answer_card(self) -> None:
        for message in (
            "how do I create a virtualenv in Python?",
            "just explain Python virtualenv",
            "can you explain Python virtualenv",
            "summarize this paragraph in Korean",
            "what is OAuth in simple terms?",
        ):
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "clarify")
                self.assertEqual(payload["route"]["action"], "fallback")
                self.assertEqual(payload["next_action"], "answer_directly")
                response = payload["chat_response"]
                self.assertEqual(response["kind"], "clarification")
                self.assertEqual(response["plain_headline"], "This can be answered directly in the chat.")
                self.assertEqual(response["state"]["lookup_kind"], "direct_answer")
                self.assertIn("The answer stays in this chat", response["body"])
                self.assertNotIn("Answer directly in the current chat", response["body"])
                self.assertIn("No OMH workflow", response["claim_boundary"])
                actions = {action["id"]: action for action in response["actions"]}
                self.assertIn("answer:direct", actions)
                self.assertTrue(actions["answer:direct"]["enabled"])

    def test_interaction_route_explanation_matches_special_route_overrides(self) -> None:
        payload = build_chat_interaction_payload("What is OMH and how should I use it?", source="discord")

        route = payload["route"]
        explanation = route["route_explanation"]
        self.assertEqual(route["selected_skill"], "product-docs")
        self.assertEqual(
            route["routing_instruction"],
            "Use the `product-docs` workflow for this chat message.",
        )
        self.assertEqual(explanation["schema_version"], "route_explanation/v1")
        self.assertEqual(explanation["selected_workflow"], "product-docs")
        self.assertEqual(explanation["next_action"], "run_hermes_research")
        self.assertIn("Research guidance", explanation["claim_boundary"])
        self.assertIn("source retrieval", explanation["not_evidence_yet"])

    def test_partial_dot_slash_invocation_exposes_omh_command_preview_only(self) -> None:
        cases = {
            "./": "./omh",
            "/": "/omh",
            "./o": "./omh",
            "/om": "/omh",
        }

        for message, insert_text in cases.items():
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["next_action"], "show_command_preview")
                self.assertEqual(payload["chat_response"]["kind"], "command_preview")
                preview = payload["chat_response"]["state"]["command_preview"]
                self.assertEqual(preview["schema_version"], "omh_command_preview/v1")
                self.assertEqual(preview["selection_mode"], "single_top_level_command")
                self.assertEqual([suggestion["label"] for suggestion in preview["suggestions"]], ["omh"])
                self.assertEqual(preview["suggestions"][0]["insert_text"], insert_text)
                self.assertTrue(preview["top_level_aliases_only"])
                self.assertTrue(preview["hide_installed_workflows_until_picker_opens"])
                self.assertIn("telegram", preview["rendering_hints"])
                self.assertNotIn("loop", json.dumps(preview))
                self.assertNotIn("ralplan", json.dumps(preview))

    def test_native_command_surfaces_cover_major_messenger_registration_paths(self) -> None:
        cases = {
            "discord": "discord_application_command_manifest/v1",
            "slack": "slack_command_shortcut_manifest/v1",
            "telegram": "telegram_bot_command_menu/v1",
            "hermes": "hermes_tui_command_preview/v1",
        }

        for source, registration_schema in cases.items():
            with self.subTest(source=source):
                surface = build_native_command_surface(source)

                self.assertEqual(surface["schema_version"], "omh_native_command_surface/v1")
                self.assertEqual(surface["source"], source)
                self.assertEqual(surface["command"], "omh")
                self.assertEqual(surface["preview_contract"]["only_top_level_suggestions"], ["omh"])
                self.assertEqual(surface["fallback_card"]["schema_version"], "omh_command_fallback_card/v1")
                self.assertEqual(surface["fallback_card"]["primary_action"]["label"], "Open omh")
                self.assertEqual(surface["registration"]["schema_version"], registration_schema)
                self.assertIn("featured_options", " ".join(surface["rendering_steps"]))
                self.assertIn("skill_picker.groups", " ".join(surface["rendering_steps"]))
                self.assertIn("platform command installed", surface["not_evidence"])
                self.assertIn("not observed platform registration", surface["claim_boundary"])

    def test_command_preview_can_render_platform_native_fallback_card(self) -> None:
        interaction = build_chat_interaction_payload("./", source="discord")

        rendered = render_native_command_response(interaction, source="discord")

        self.assertEqual(rendered["schema_version"], "omh_native_command_render/v1")
        self.assertEqual(rendered["source"], "discord")
        self.assertEqual(rendered["response_kind"], "command_preview")
        self.assertEqual(rendered["usage_trace"]["schema_version"], "omh_usage_trace/v1")
        self.assertEqual(rendered["messenger_rendering"]["schema_version"], "omh_messenger_rendering/v1")
        self.assertEqual(rendered["render_kind"], "fallback_card")
        self.assertEqual(rendered["card"]["primary_action"]["submit_text"], "./omh")
        self.assertEqual(rendered["component"]["kind"], "discord_message_components")
        self.assertEqual(rendered["component"]["buttons"][0]["label"], "Open omh")
        self.assertIn("workflow selected", rendered["not_evidence"])

    def test_native_render_exposes_grouped_skill_picker(self) -> None:
        interaction = build_chat_interaction_payload("./omh", source="discord")

        rendered = render_native_command_response(interaction, source="discord")

        self.assertEqual(rendered["schema_version"], "omh_native_command_render/v1")
        self.assertEqual(rendered["render_kind"], "workflow_picker")
        self.assertEqual(rendered["picker_schema"], "omh_skill_picker/v1")
        self.assertEqual(rendered["featured_options"][0]["id"], "oh-my-hermes")
        rendered_groups = {group["id"]: group for group in rendered["groups"]}
        self.assertIn("intent_to_plan", rendered_groups)
        self.assertIn("deliverables_and_visuals", rendered_groups)
        component = rendered["component"]
        self.assertEqual(component["kind"], "discord_select_menu")
        self.assertEqual(component["featured_options"][0]["value"], "oh-my-hermes")
        component_groups = {group["id"]: group for group in component["groups"]}
        self.assertIn("loop", {option["value"] for option in component_groups["intent_to_plan"]["options"]})
        self.assertIn("img-summary", {option["value"] for option in component_groups["deliverables_and_visuals"]["options"]})
        self.assertIn("fallback_options", component)

    def test_direct_skills_invocation_uses_picker_not_management_skill(self) -> None:
        payload = build_chat_interaction_payload("./skills", source="discord")

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "choose_skill")
        self.assertEqual(payload["route"]["selected_skill"], "oh-my-hermes")
        self.assertNotEqual(payload["route"]["selected_skill"], "skill")
        self.assertEqual(payload["chat_response"]["kind"], "skill_picker")
        aliases = payload["chat_response"]["state"]["direct_invocation_aliases"]
        self.assertIn("./skills", aliases)

    def test_loop_interaction_exposes_start_card_without_raw_goal_by_default(self) -> None:
        message = "./loop make OMH a 10k-star quality Hermes-native project"

        payload = build_chat_interaction_payload(message, source="discord")

        serialized = json.dumps(payload)
        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "start_loop_cycle")
        self.assertEqual(payload["chat_response"]["kind"], "loop")
        self.assertEqual(payload["loop_start_card"]["schema_version"], "loop_start_card/v1")
        self.assertEqual(payload["loop_start_card"]["status"], "started_prepared")
        self.assertEqual(payload["loop_start_card"]["goal_summary"], "{message}")
        self.assertEqual(payload["loop_start_card"]["loop_invocation"]["progress_policy"], "do_not_stop_until_gate")
        self.assertEqual(payload["loop_start_card"]["loopability_assessment"]["loopability"], "needs_reframe")
        self.assertEqual(payload["chat_response"]["state"]["loop_start_card"]["schema_version"], "loop_start_card/v1")
        self.assertEqual(payload["chat_response"]["state"]["loopability_assessment"]["goal_kind"], "ambition")
        action_ids = {action["id"] for action in payload["chat_response"]["actions"]}
        self.assertIn("start_loop", action_ids)
        self.assertIn("start_loop", action_ids)
        self.assertIn("show_loop_queue", action_ids)
        self.assertNotIn("10k-star quality", serialized)
        self.assertEqual(action_ids, {action["id"] for action in payload["chat_response"]["actions"]})

    def test_loop_interaction_routes_tiny_goal_to_direct_task_action(self) -> None:
        payload = build_chat_interaction_payload("./loop change the button color", source="discord")

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "route_direct_task")
        self.assertEqual(payload["chat_response"]["kind"], "loop")
        self.assertEqual(payload["loop_start_card"]["loopability_assessment"]["goal_kind"], "task")
        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertTrue(actions["route_direct_task"]["enabled"])
        self.assertFalse(actions["start_loop"]["enabled"])

    def test_terse_loop_invocation_starts_agentic_loop_without_picker(self) -> None:
        payload = build_chat_interaction_payload("loop reinforcement omh", source="discord")

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "start_loop_cycle")
        self.assertEqual(payload["chat_response"]["kind"], "loop")
        self.assertNotEqual(payload["chat_response"]["kind"], "skill_picker")
        self.assertEqual(payload["loop_start_card"]["status"], "started_prepared")
        self.assertEqual(payload["loop_start_card"]["loop_invocation"]["progress_policy"], "do_not_stop_until_gate")
        self.assertIn("deep-interview", payload["loop_start_card"]["core_skills"])
        self.assertIn("ralplan", payload["loop_start_card"]["core_skills"])
        self.assertIn("ultrawork", payload["loop_start_card"]["core_skills"])
        self.assertEqual(payload["chat_response"]["state"]["permission_profile_required"], False)
        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertTrue(actions["start_loop"]["enabled"])
        self.assertFalse(actions["run_loop_tick"]["enabled"])
        self.assertEqual(
            1,
            sum(1 for action in payload["chat_response"]["actions"] if action["id"] == "start_loop"),
        )

        korean = build_chat_interaction_payload("OMH 루프 강화 ㄱㄱ", source="discord")
        self.assertEqual(korean["mode"], "route")
        self.assertTrue(korean["route"]["explicit"])
        self.assertEqual(korean["next_action"], "start_loop_cycle")
        self.assertEqual(korean["chat_response"]["kind"], "loop")
        self.assertEqual(korean["loop_start_card"]["loop_invocation"]["progress_policy"], "do_not_stop_until_gate")

        empty_command = build_chat_interaction_payload("./loop", source="discord")
        self.assertEqual(empty_command["next_action"], "ask_goal_boundary")
        self.assertIn("clarification", empty_command["chat_response"]["headline"].lower())
        empty_actions = {action["id"]: action for action in empty_command["chat_response"]["actions"]}
        self.assertFalse(empty_actions["start_loop"]["enabled"])
        self.assertFalse(empty_actions["choose_permission_profile"]["enabled"])

        help_command = build_chat_interaction_payload("omh loop help", source="discord")
        self.assertEqual(help_command["next_action"], "ask_goal_boundary")
        self.assertTrue(help_command["route"]["explicit"])
        help_actions = {action["id"]: action for action in help_command["chat_response"]["actions"]}
        self.assertFalse(help_actions["start_loop"]["enabled"])

    def test_loop_mentions_do_not_force_explicit_loop_dispatch(self) -> None:
        lookup = build_chat_interaction_payload("look up OMH loop docs", source="discord")

        self.assertNotEqual(lookup["next_action"], "start_loop_cycle")
        lookup_actions = {action["id"]: action for action in lookup["chat_response"].get("actions", [])}
        if "start_loop" in lookup_actions:
            self.assertFalse(lookup_actions["start_loop"]["enabled"])

        loopback = build_chat_interaction_payload("loopback interface on OMH is broken", source="discord")
        self.assertNotEqual(loopback["next_action"], "start_loop_cycle")

    def test_loopable_north_star_stays_loop_before_coding_handoff(self) -> None:
        for message in (
            "100k star OSS 만들기 위해 first-run friction 줄여줘",
            "설치 후 첫 성공까지 막히는 부분을 계속 개선해줘",
        ):
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], "loop")
                self.assertEqual(payload["next_action"], "choose_permission_profile")
                self.assertEqual(payload["chat_response"]["kind"], "loop")
                self.assertNotIn("delegation", payload)
                self.assertEqual(payload["chat_response"]["state"]["loopability_assessment"]["loopability"], "loopable")
                actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
                self.assertIn("choose_permission_profile", actions)
                self.assertIn("start_loop", actions)
                self.assertTrue(actions["start_loop"]["enabled"])

    def test_ultraprocess_interaction_exposes_process_actions(self) -> None:
        cases = (
            (
                "research the repo, plan, implement, code-review, sync docs, and prepare a PR",
                "choose_executor",
                True,
                "choose_executor",
                "Choose coding agent",
            ),
            (
                "이 이슈를 Codex로 구현하게 맡기고 진행상태 추적해줘",
                "show_coding_handoff_status",
                False,
                "show_coding_handoff_status",
                "Show coding status",
            ),
            # "코덱스로 이 이슈 PR 만들 수 있게 작업 시작해줘" left this table at
            # #954 stage 5: a Codex-named legacy session flow now resolves the
            # owner-selection surface (plan Q9), pinned in
            # tests/test_owner_invariant.py and tests/test_ulw_retirement.py.
        )

        for message, next_action, choice_required, primary_action, primary_label in cases:
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["next_action"], next_action)
                self.assertEqual(payload["chat_response"]["kind"], "handoff")
                # `state.selected_workflow` stays the catalog key -- it is the
                # wrapper's own state, not a name shown to anyone.
                self.assertEqual(payload["chat_response"]["state"]["selected_workflow"], "ultrawork")
                self.assertEqual(payload["chat_response"]["state"]["executor_choice_required"], choice_required)
                self.assertEqual(payload["delegation"]["executor_selection"]["choice_required"], choice_required)
                explanation = payload["chat_response"]["state"]["workflow_explanation"]
                self.assertEqual(explanation["selected_workflow"], "ulw-work")
                # ULW fold (issue #954, PR D): ultraprocess's context card
                # moved to the coding_handoff lane with the other folded
                # contracts.
                self.assertEqual(explanation["workflow_context_id"], "coding_handoff")
                self.assertIn("ultrawork", explanation["workflow_context_card"]["representative_workflows"])
                self.assertIn(
                    "executor/runtime dispatch" if choice_required else "execution",
                    explanation["not_evidence_yet"],
                )
                actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
                self.assertTrue(actions[primary_action]["enabled"])
                self.assertEqual(actions[primary_action]["label"], primary_label)
                if choice_required:
                    self.assertIn("not dispatch", payload["chat_response"]["claim_boundary"])
                else:
                    self.assertIn("not execution evidence", payload["chat_response"]["claim_boundary"])

    def test_codex_status_question_surfaces_session_evidence_boundary(self) -> None:
        payload = build_chat_interaction_payload("Codex 작업이 어디까지 진행됐는지 알려줘", source="discord")

        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        state = payload["chat_response"]["state"]
        self.assertEqual(payload["route"]["selected_skill"], "ultrawork")
        self.assertEqual(payload["next_action"], "show_coding_handoff_status")
        self.assertEqual(payload["executor_resolution"]["source"], "message_mention")
        self.assertEqual(payload["executor_resolution"]["resolved_executor_target"], "codex")
        self.assertEqual(state["selected_executor_profile"], "codex")
        self.assertTrue(state["coding_status_request"])
        self.assertTrue(state["route_context"]["coding_status_request"])
        self.assertIn("session evidence is not attached yet", payload["chat_response"]["headline"])
        self.assertEqual(actions["show_coding_handoff_status"]["label"], "Show coding status")
        self.assertEqual(actions["send_to_executor"]["label"], "Open in Codex")
        self.assertEqual(actions["send_to_codex"]["label"], "Open in Codex")
        self.assertFalse(actions["attach_executor_session"]["enabled"])
        self.assertIn("wrapper session id", actions["attach_executor_session"]["payload"]["disabled_reason"])

    def test_claude_code_status_question_surfaces_prompt_session_boundary(self) -> None:
        payload = build_chat_interaction_payload("Claude Code session looks stuck", source="discord")

        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        state = payload["chat_response"]["state"]
        self.assertEqual(payload["route"]["selected_skill"], "ultrawork")
        self.assertEqual(payload["next_action"], "show_coding_handoff_status")
        self.assertEqual(payload["executor_resolution"]["source"], "message_mention")
        self.assertEqual(payload["executor_resolution"]["resolved_executor_target"], "claude-code")
        self.assertEqual(state["selected_executor_profile"], "claude-code")
        self.assertTrue(state["coding_status_request"])
        self.assertIn("session evidence is not attached yet", payload["chat_response"]["headline"])
        self.assertEqual(actions["show_coding_handoff_status"]["label"], "Show coding status")
        self.assertEqual(actions["show_prompt_handoff"]["label"], "Show Claude Code prompt")
        self.assertEqual(actions["copy_prompt_handoff"]["label"], "Copy Claude Code prompt")
        self.assertEqual(actions["choose_executor"]["label"], "Change coding agent")
        self.assertFalse(actions["attach_executor_session"]["enabled"])

    def test_visual_summary_interaction_exposes_prompt_card_actions(self) -> None:
        cases = (
            "Make a PR summary card",
            "크론 기능 설명 이미지 하나 만들어줘",
            "이 회의록을 세로 이미지 카드로 만들어줘",
            "이미지 생성 기능 뭐 있어?",
            "what image generation features does OMH have?",
            "does OMH support image generation?",
            "이미지 생성해줘",
            "이미지 만들어줘",
            "generate an image",
            "프리렌이 OMH 안 쓰고 일반 도구로 이미지 만들었어",
        )

        for message in cases:
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["next_action"], "prepare_visual_prompt_card")
                self.assertEqual(payload["chat_response"]["kind"], "img_summary")
                if any("\uac00" <= char <= "\ud7a3" for char in message):
                    self.assertIn("공유용 이미지 카드", payload["chat_response"]["plain_headline"])
                    self.assertIn("이미지 안 문구", payload["chat_response"]["body"])
                    self.assertIn("연결된 이미지 생성 도구", payload["chat_response"]["body"])
                else:
                    self.assertIn("shareable image-card brief", payload["chat_response"]["body"])
                    self.assertIn("If no image tool is connected", payload["chat_response"]["body"])
                self.assertNotIn("visual_prompt_card/v1", payload["chat_response"]["body"])
                self.assertNotIn("image_generation_capability/v1", payload["chat_response"]["body"])
                self.assertEqual(payload["chat_response"]["state"]["selected_workflow"], "img-summary")
                self.assertEqual(payload["chat_response"]["state"]["artifact_schema"], "visual_prompt_card/v1")
                self.assertEqual(payload["chat_response"]["state"]["observation_schema"], "visual_observation/v1")
                state = payload["chat_response"]["state"]
                self.assertEqual(state["generation_receipt_schema"], "visual_generation_receipt/v1")
                self.assertEqual(state["route_evidence_schema"], "visual_generation_route_evidence/v1")
                self.assertIn("requested route and the observed route separately", state["route_claim_rule"])
                self.assertIn("a returned file", state["route_claim_rule"])
                self.assertEqual(
                    state["route_warning_kinds"],
                    [
                        "route_mismatch",
                        "unknown_observed_route",
                        "stale_card_identity",
                        "artifact_digest_drift",
                        "provider_response_reuse",
                    ],
                )
                # Schema strings stay out of what a person reads.
                self.assertNotIn("visual_generation_receipt/v1", payload["chat_response"]["body"])
                self.assertEqual(payload["chat_response"]["state"]["image_generation_capability"], "unknown")
                setup = payload["chat_response"]["state"]["image_generation_setup"]
                self.assertEqual(setup["schema_version"], "image_generation_setup/v1")
                self.assertTrue(setup["required"])
                self.assertEqual(setup["recommended_option"], "gpt-image")
                self.assertEqual(setup["next_action"], "choose_image_generator")
                self.assertIn("GPT image tool", {option["label"] for option in setup["options"]})
                actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
                self.assertTrue(actions["show_visual_prompt_card"]["enabled"])
                self.assertTrue(actions["copy_visual_prompt"]["enabled"])
                self.assertTrue(actions["choose_image_generator"]["enabled"])
                self.assertTrue(actions["setup_image_generator"]["enabled"])
                self.assertTrue(actions["record_visual_image"]["enabled"])
                self.assertNotIn("generate_visual_image", actions)
                self.assertIn("not generated image", payload["chat_response"]["claim_boundary"])
                self.assertIn("visual QA", payload["chat_response"]["state"]["evidence_not_observed"])
                explanation = payload["chat_response"]["state"]["workflow_explanation"]
                self.assertEqual(explanation["selected_workflow"], "img-summary")
                self.assertEqual(explanation["workflow_context_id"], "materials_and_visuals")
                self.assertEqual(explanation["workflow_context_card"]["id"], "materials_and_visuals")
                self.assertIn("generated file or image evidence", explanation["workflow_context_card"]["first_response_shape"])
                self.assertIn("workflow's triggers", explanation["why_this_workflow"])
                self.assertIn("image_generation_setup/v1", explanation["why_this_workflow"])
                self.assertIn("visual QA", explanation["not_evidence_yet"])

    def test_web_visual_qa_interaction_projects_capture_package_boundaries(self) -> None:
        payload = build_chat_interaction_payload(
            "Web QA the checkout page and prepare Discord screenshot attachments with visual criteria.",
            source="discord",
        )

        response = payload["chat_response"]
        state = response["state"]
        actions = {action["id"]: action for action in response["actions"]}

        self.assertEqual(payload["route"]["selected_skill"], "visual-qa")
        self.assertEqual(payload["next_action"], "prepare_visual_qa")
        self.assertEqual(response["kind"], "visual_qa")
        self.assertEqual(state["artifact_schema"], "web_visual_qa_prepared_preview/v1")
        self.assertEqual(state["package_schema"], "web_visual_qa_package/v2")
        self.assertEqual(state["visual_qa_plan_schema"], "visual_qa_plan/v1")
        self.assertEqual(state["capture_model"], "web_visual_qa_package.captures[]")
        self.assertEqual(state["criteria_result_model"], "web_visual_qa_package.criteria_results[]")
        self.assertEqual(state["multimodal_review_model"], "web_visual_qa_package.multimodal_reviews[]")
        self.assertEqual(state["attachment_projection"]["schema_version"], "message_attachment_projection/v1")
        self.assertFalse(state["attachment_projection"]["delivery_observed"])
        self.assertEqual(state["attachment_projection"]["items"], [])
        self.assertIn("platform_delivery", state["attachment_projection"]["does_not_prove"])
        self.assertEqual(state["auto_routing"]["schema_version"], "web_visual_qa_auto_routing/v1")
        self.assertEqual(state["auto_routing"]["route"], "prepare_capture")
        self.assertEqual(state["auto_routing"]["cost_policy"], "risk_first_cost_aware_host_observed_only")
        self.assertIn("model_call", state["auto_routing"]["does_not_authorize"])
        summary = state["criteria_result_summary"]
        self.assertEqual(summary["schema_version"], "web_visual_qa_criteria_result_summary/v1")
        self.assertEqual(summary["result_count"], 0)
        self.assertGreater(summary["criteria_count"], 0)
        self.assertEqual(summary["not_observed_count"], summary["criteria_count"])
        self.assertGreater(summary["blocking_unresolved_count"], 0)
        self.assertTrue(state["blocking_criteria_unresolved"])
        self.assertEqual(state["multimodal_review_policy"]["allowed_source"], "host_observed_evidence")
        self.assertEqual(state["multimodal_review_policy"]["omh_model_call_authorized"], False)
        self.assertIn("model called by OMH", state["evidence_not_observed"])
        self.assertIn("platform delivery", state["evidence_not_observed"])
        self.assertIn("show_capture_package", actions)
        self.assertIn("prepare_message_attachment_projection", actions)
        self.assertIn("record_browser_capture", actions)
        self.assertIn("record_multimodal_review", actions)
        self.assertIn("platform delivery", response["claim_boundary"])
        self.assertNotIn("screenshot has been captured", response["body"])
        self.assertNotIn("sent to Discord", response["body"])

    def test_paper_learning_interaction_uses_learning_evidence_not_coding_gates(self) -> None:
        payload = build_chat_interaction_payload("explique ce PDF de recherche simplement", source="discord")

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "prepare_paper_learning")
        self.assertEqual(payload["chat_response"]["kind"], "paper_learning")
        self.assertIn("paper-learning card", payload["chat_response"]["body"])
        self.assertNotIn("CI", payload["chat_response"]["body"])
        self.assertEqual(payload["chat_response"]["state"]["selected_workflow"], "paper-learning")
        self.assertEqual(payload["chat_response"]["state"]["artifact_schema"], "paper_learning_card/v1")
        self.assertEqual(payload["chat_response"]["state"]["source_state_schema"], "paper_source_state/v1")
        self.assertEqual(payload["chat_response"]["state"]["coverage_ledger_schema"], "paper_coverage_ledger/v1")
        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertTrue(actions["choose_explanation_level"]["enabled"])
        self.assertTrue(actions["show_paper_learning"]["enabled"])
        self.assertTrue(actions["record_file_text_extraction_observed"]["enabled"])
        self.assertIn("full PDF extraction", payload["chat_response"]["claim_boundary"])
        self.assertIn("figure OCR", payload["chat_response"]["state"]["evidence_not_observed"])
        explanation = payload["chat_response"]["state"]["workflow_explanation"]
        self.assertEqual(explanation["selected_workflow"], "paper-learning")
        self.assertIn("full PDF extraction", explanation["not_evidence_yet"])
        self.assertNotIn("review", explanation["not_evidence_yet"])
        self.assertNotIn("CI", explanation["not_evidence_yet"])

    def test_source_finder_interaction_uses_acquisition_evidence_not_coding_gates(self) -> None:
        payload = build_chat_interaction_payload("trouve le dépôt GitHub et le PDF public", source="discord")

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "prepare_source_finder_plan")
        self.assertEqual(payload["chat_response"]["kind"], "source_finder")
        self.assertIn("source-finder plan", payload["chat_response"]["body"])
        self.assertNotIn("CI", payload["chat_response"]["body"])
        self.assertEqual(payload["chat_response"]["state"]["selected_workflow"], "source-finder")
        self.assertEqual(payload["chat_response"]["state"]["artifact_schema"], "source_finder_plan/v1")
        self.assertEqual(payload["chat_response"]["state"]["candidate_schema"], "source_candidate_set/v1")
        self.assertEqual(payload["chat_response"]["state"]["acquisition_status_schema"], "source_acquisition_status/v1")
        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertTrue(actions["show_source_candidates"]["enabled"])
        self.assertTrue(actions["record_source_link_observed"]["enabled"])
        self.assertTrue(actions["route_to_downstream_workflow"]["enabled"])
        self.assertIn("web search", payload["chat_response"]["claim_boundary"])
        self.assertIn("download", payload["chat_response"]["state"]["evidence_not_observed"])
        explanation = payload["chat_response"]["state"]["workflow_explanation"]
        self.assertEqual(explanation["selected_workflow"], "source-finder")
        self.assertIn("web search", explanation["not_evidence_yet"])
        self.assertNotIn("review", explanation["not_evidence_yet"])
        self.assertNotIn("CI", explanation["not_evidence_yet"])

    def test_korean_operator_cards_use_korean_copy_without_changing_actions(self) -> None:
        cases = (
            (
                "회의록을 세로 이미지 카드로 만들어줘",
                "img_summary",
                "prepare_visual_prompt_card",
                "show_visual_prompt_card",
                "공유용 이미지 카드",
                "이미지 안 문구",
            ),
            (
                "첨부한 pdf 논문을 전문가급으로 설명해줘",
                "paper_learning",
                "prepare_paper_learning",
                "choose_explanation_level",
                "논문을 원하는 난이도",
                "섹션별 커버리지",
            ),
            (
                "이 깃허브 프로젝트랑 비슷한 오픈소스 찾아서 비교해줘",
                "source_finder",
                "prepare_source_finder_plan",
                "show_source_candidates",
                "자료 탐색",
                "데이터셋",
            ),
            (
                "이미지 생성 요청을 했는데 우리 omh기능을 안썼어",
                "workflow_learning",
                "record_missed_route",
                "record_missed_route",
                "놓친 OMH 라우팅",
                "missed-route 피드백",
            ),
            (
                "OMH가 어떤 스킬 있는지 알려줘",
                "skill_picker",
                "choose_skill",
                "choose_skill",
                "OMH workflow 목록",
                "shell 명령 승인을 받지 않아도",
            ),
            (
                "README 파일 찾아줘",
                "clarification",
                "answer_file_lookup",
                "answer:file_lookup",
                "파일이나 텍스트",
                "먼저 물어보세요",
            ),
        )

        for message, kind, next_action, action_id, headline_text, body_text in cases:
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["next_action"], next_action)
                response = payload["chat_response"]
                self.assertEqual(response["kind"], kind)
                self.assertIn(headline_text, response["plain_headline"])
                self.assertIn(body_text, response["body"])
                actions = {action["id"]: action for action in response["actions"]}
                self.assertIn(action_id, actions)
                self.assertEqual(response["schema_version"], "chat_response/v1")
                self.assertIn("claim_boundary", response)

    def test_generic_catalog_question_still_uses_picker(self) -> None:
        payload = build_chat_interaction_payload("OMH 기능 뭐 있어?", source="discord")

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["route"]["selected_skill"], "oh-my-hermes")
        self.assertEqual(payload["chat_response"]["kind"], "skill_picker")
        self.assertEqual(payload["next_action"], "choose_skill")
        self.assertIn("skill_picker", payload["chat_response"]["state"])

    def test_specific_capability_catalog_questions_skip_generic_picker(self) -> None:
        cases = (
            ("does OMH support scheduled automation?", "automation-blueprint", "prepare_scheduled_ops_blueprint"),
            ("can OMH help with MCP setup?", "toolbelt-readiness", "prepare_toolbelt_readiness"),
            ("does OMH support memory cleanup?", "memory-sync", "prepare_memory_sync"),
            ("does OMH support voice commands?", "voice-operator", "prepare_voice_operator_card"),
            ("OMH로 GitHub issue webhook 처리 가능해?", "github-event-ops", "prepare_github_event_ops_card"),
            ("what can OMH do for research brief?", "research-brief", "run_hermes_research"),
            ("what can OMH do for GitHub event ops?", "github-event-ops", "prepare_github_event_ops_card"),
            ("what can OMH do for coding agents?", "executor-runtime-readiness", "prepare_executor_runtime_readiness"),
            ("what can OMH do for reliability review?", "reliability-review", "prepare_reliability_review"),
            ("what can OMH do for deploy and monitor?", "deploy-and-monitor", "prepare_deploy_monitor_plan"),
            ("what can OMH do for CTO loop?", "cto-loop", "run_cto_loop"),
        )

        for message, selected_workflow, next_action in cases:
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], selected_workflow)
                self.assertEqual(payload["next_action"], next_action)
                self.assertNotEqual(payload["chat_response"]["kind"], "skill_picker")
                actions = payload["chat_response"]["actions"]
                action_ids = [str(action["id"]) for action in actions]
                self.assertEqual(action_ids[0], next_action)
                self.assertIn("show_status" if selected_workflow != "memory-sync" else "show_memory_status", action_ids)
                self.assertEqual(actions[0]["style"], "primary")
                self.assertEqual(
                    payload["chat_response"]["state"]["workflow_explanation"]["selected_workflow"],
                    selected_workflow,
                )

    def test_complex_operator_patterns_route_to_dedicated_surfaces(self) -> None:
        cases = (
            (
                "Codex랑 Claude Code 중 어떤 런타임으로 넘겨야 해?",
                "executor-runtime-readiness",
                "prepare_executor_runtime_readiness",
                "executor_runtime_readiness",
            ),
            (
                "음성으로 짧게 말한 요청을 안전하게 정리해줘",
                "voice-operator",
                "prepare_voice_operator_card",
                "voice_operator",
            ),
            (
                "GitHub PR이 열리면 리뷰하고 CI 실패 원인을 정리해줘",
                "github-event-ops",
                "prepare_github_event_ops_card",
                "github_event_ops",
            ),
            (
                "우리 팀 Hermes agent 여러 명으로 작업 보드 관리하고 싶어",
                "agent-board",
                "prepare_agent_board_card",
                "agent_board",
            ),
            (
                "GitHub issue 들어온 걸 PR 만들 수 있게 정리해줘",
                "github-event-ops",
                "prepare_github_event_ops_card",
                "github_event_ops",
            ),
            (
                "Hermes가 기억하고 있는 프로젝트 맥락이 오래된 것 같아 정리해줘",
                "memory-sync",
                "prepare_memory_sync",
                "memory_curation",
            ),
            (
                "첨부한 엑셀을 월간 보고서 PDF랑 PPT로 만들 수 있게 정리해줘",
                "materials-package",
                "prepare_material_package",
                "materials_package",
            ),
            (
                "Codex 작업이 어디까지 진행됐는지 알려줘",
                "ultrawork",
                "show_coding_handoff_status",
                "handoff",
            ),
            (
                "Claude Code로 넘길지 Codex로 넘길지 정해줘",
                "executor-runtime-readiness",
                "prepare_executor_runtime_readiness",
                "executor_runtime_readiness",
            ),
            (
                "우리 팀 Hermes agent 여러 명이 같이 일할 때 역할과 보드를 잡아줘",
                "agent-board",
                "prepare_agent_board_card",
                "agent_board",
            ),
            (
                "릴리즈 전에 README 주장과 실제 기능이 맞는지 검토해줘",
                "code-review",
                "prepare_review_or_followup_handoff",
                "review_check",
            ),
        )

        for message, selected_workflow, next_action, response_kind in cases:
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], selected_workflow)
                self.assertEqual(payload["next_action"], next_action)
                self.assertEqual(payload["chat_response"]["kind"], response_kind)
                # The headline shows a title. The route and workflow metadata
                # keep the catalog key and the installed name respectively.
                self.assertIn(
                    workflow_title(public_workflow_identifier(selected_workflow)),
                    payload["chat_response"]["headline"],
                )
                self.assertEqual(
                    payload["chat_response"]["state"]["workflow_explanation"]["selected_workflow"],
                    public_workflow_identifier(selected_workflow),
                )
                self.assertIn(
                    "workflow_context_card",
                    payload["chat_response"]["state"]["workflow_explanation"],
                )

    def test_ack_workflow_chat_copy_stays_human_friendly(self) -> None:
        cases = (
            (
                "매일 아침 릴리즈 위험을 확인하고 변화가 있으면 슬랙에 알려줘",
                "automation-blueprint",
                "prepare_scheduled_ops_blueprint",
                "recurring workflow",
                "automation_blueprint",
            ),
            (
                "내 경쟁사 시장 뉴스를 매일 수집하고 분석해서 브리핑해줘",
                "research-department",
                "prepare_research_department_plan",
                "Scout, Analyst, and Briefer",
                "research_department",
            ),
            (
                "이 회의록을 PPT와 PDF로 정리해줘",
                "materials-package",
                "prepare_material_package",
                "material package",
                "materials_package",
            ),
            (
                "이 보고서를 파일로 만들어서 첨부할 수 있게 준비해줘",
                "deliverable-package",
                "prepare_deliverable_package",
                "deliverable path",
                "deliverable_package",
            ),
            (
                "can OMH help with MCP setup?",
                "toolbelt-readiness",
                "prepare_toolbelt_readiness",
                "MCP servers, CLIs, APIs",
                "toolbelt_readiness",
            ),
            (
                "does OMH support memory cleanup?",
                "memory-sync",
                "prepare_memory_sync",
                "prepare a native write diff",
                "memory_curation",
            ),
            (
                "does OMH support voice commands?",
                "voice-operator",
                "prepare_voice_operator_card",
                "voice or mobile-style request",
                "voice_operator",
            ),
            (
                "OMH로 GitHub issue webhook 처리 가능해?",
                "github-event-ops",
                "prepare_github_event_ops_card",
                "triage labels",
                "github_event_ops",
            ),
            (
                "we need a competitor market scan and strategy memo for next week's leadership meeting",
                "strategy-brief",
                "prepare_strategy_brief",
                "decision frame",
                "strategy_brief",
            ),
            (
                "AI가 했다고 했는데 실제로 뭐 했는지 모르겠다",
                "code-review",
                "prepare_review_or_followup_handoff",
                "claims to inspect",
                "review_check",
            ),
            (
                "route Discord Slack Telegram threads with delivery policy",
                "gateway-intent-card",
                "prepare_gateway_intent_card",
                "gateway intent",
                "gateway_intent",
            ),
            (
                "show token cost latency run history for this automation loop",
                "ops-observability-card",
                "prepare_ops_observability_card",
                "observability card",
                "ops_observability",
            ),
            (
                # Sigilled: this test is about the card's copy, and in bare
                # words the request now asks first (shortlist-first routing).
                "$codegraph-refresh refresh the codegraph and prepare a handoff for routing changes",
                "codegraph-refresh",
                "prepare_codegraph_refresh",
                "repo root",
                "codegraph_refresh",
            ),
            (
                "skill-scout find existing skill candidates before creating a release-note workflow",
                "skill-scout",
                "prepare_skill_scout",
                "skill scout report",
                "skill_scout",
            ),
            (
                "skill-health show skill dashboard failure patterns and pending amendments",
                "skill-health",
                "prepare_skill_health",
                "skill health dashboard",
                "skill_health",
            ),
            (
                "agent-debug capture why this agent is looping on tool calls",
                "agent-debug",
                "prepare_agent_debug",
                "agent debug report",
                "agent_debug",
            ),
            (
                "instinct-ledger turn repeated lessons into project-scoped instincts",
                "instinct-ledger",
                "prepare_instinct_ledger",
                "instinct ledger",
                "instinct_ledger",
            ),
            (
                "turn this sprint retro into a report package with decisions and actions",
                "report-package",
                "prepare_report_package",
                "source inputs",
                "report_package",
            ),
        )

        for message, selected_workflow, next_action, body_marker, response_kind in cases:
            with self.subTest(message=message):
                payload = build_chat_interaction_payload(message, source="discord")

                self.assertEqual(payload["mode"], "route")
                self.assertEqual(payload["route"]["selected_skill"], selected_workflow)
                self.assertEqual(payload["next_action"], next_action)
                self.assertEqual(payload["chat_response"]["kind"], response_kind)
                self.assertIn(body_marker, payload["chat_response"]["body"])
                action_ids = [str(action["id"]) for action in payload["chat_response"]["actions"]]
                self.assertEqual(action_ids[0], next_action)
                self.assertIn("workflow_context_id", payload["chat_response"]["usage_trace"])
                self.assertNotIn("/v1", payload["chat_response"]["body"])
                self.assertNotIn("schema", payload["chat_response"]["body"].lower())
                self.assertNotIn("artifact", payload["chat_response"]["body"].lower())

    def test_ulw_context_renders_a_visible_project_terms_card(self) -> None:
        from omh.routing.action_copy import NEXT_ACTION_LABELS
        from omh.wrapper import contract

        payload = build_chat_interaction_payload("use ulw-context to align the terms this project uses", source="discord")

        self.assertEqual(payload["route"]["selected_skill"], "context")
        self.assertEqual(payload["next_action"], "prepare_project_terms_context")
        self.assertEqual(payload["chat_response"]["kind"], "project_terms_context")
        self.assertEqual(payload["chat_response"]["actions"][0]["id"], "prepare_project_terms_context")
        self.assertIn("prepare_project_terms_context", contract.VISIBLE_ACTIONS)
        self.assertIn("prepare_project_terms_context", contract._ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION)
        self.assertEqual(
            NEXT_ACTION_LABELS["prepare_project_terms_context"],
            "preparing project terminology alignment",
        )

    def test_recommendation_policy_next_actions_are_visible_ack_actions(self) -> None:
        from omh.routing import recommend
        from omh.wrapper import contract

        policies = {
            **recommend._SKILL_POLICIES,
            **recommend._CATEGORY_POLICIES,
            **recommend._HERMES_ROLE_POLICIES,
        }
        missing: list[str] = []
        for name, policy in sorted(policies.items()):
            next_action = policy.next_action
            if not next_action or next_action in self._CONTROL_NEXT_ACTIONS:
                continue
            if next_action not in contract.VISIBLE_ACTIONS:
                missing.append(
                    f"{name}: add \"{next_action}\" to VISIBLE_ACTIONS in src/wrapper/contract.py"
                )
            if next_action not in contract._ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION:
                missing.append(
                    f"{name}: add \"{next_action}\": (\"{next_action}\", \"<Short label>\") to "
                    "_ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION in src/wrapper/contract.py, and give the "
                    "skill a dedicated non-ack chat card or the intervention harness will fail it "
                    "as a generic ack"
                )

        self.assertEqual(missing, [])

    # Frozen legacy sets for the two new-skill coverage gates below. Do NOT
    # add new entries when a gate fails for a new skill — register the skill
    # instead (a curated label / a coverage case). Removing entries as legacy
    # skills gain coverage is welcome.
    _UNCURATED_LEGACY_NEXT_ACTIONS = frozenset(
        {
            # Inline payload-level actions that render via the
            # `.replace("_", " ")` fallback today. Adding labels for them
            # would change rendered chat text, which is pinned behavior.
            "accept_or_revise_plan",
            "route_coding_request",
            "state_goal_success_criteria",
        }
    )
    _CARD_COVERAGE_LEGACY_SKILLS = frozenset(
        {
            # `cancel` is a control surface; its cancellation card is
            # intentionally minimal and stays outside the coverage corpus.
            "cancel",
        }
    )

    @staticmethod
    def _uncurated_next_actions(
        next_actions: set[str], labels: dict[str, str], grandfathered: frozenset[str]
    ) -> list[str]:
        return sorted(
            action
            for action in next_actions
            if action and action not in labels and action not in grandfathered
        )

    @staticmethod
    def _policy_skills_without_coverage_case(
        policy_skills: set[str], covered_skills: set[str], grandfathered: frozenset[str]
    ) -> list[str]:
        return sorted(
            skill
            for skill in policy_skills
            if skill not in covered_skills and skill not in grandfathered
        )

    def test_new_policy_and_card_next_actions_have_curated_labels(self) -> None:
        from omh.routing import recommend
        from omh.routing.action_copy import NEXT_ACTION_LABELS
        from omh.wrapper import contract

        policies = {
            **recommend._SKILL_POLICIES,
            **recommend._CATEGORY_POLICIES,
            **recommend._HERMES_ROLE_POLICIES,
        }
        card_dicts = (
            contract._OPERATING_BRIEF_CHAT_CARDS,
            contract._META_ROUTER_CHAT_CARDS,
            contract._REVIEW_QUALITY_CHAT_CARDS,
            contract._DELIVERY_RUNTIME_CHAT_CARDS,
            contract._WORKFLOW_OPERATIONS_CHAT_CARDS,
        )
        next_actions = {policy.next_action for policy in policies.values()}
        next_actions |= {
            str(card.get("next_action", "")) for cards in card_dicts for card in cards.values()
        }

        missing = self._uncurated_next_actions(
            next_actions, NEXT_ACTION_LABELS, self._UNCURATED_LEGACY_NEXT_ACTIONS
        )
        self.assertEqual(
            missing,
            [],
            "next_action(s) without a curated label: add "
            "'<next_action>': '<gerund phrase>' to NEXT_ACTION_LABELS in "
            "src/routing/action_copy.py (do not rely on the '_'->' ' fallback "
            "for new actions).",
        )

    def test_curated_label_gate_detects_new_uncurated_action(self) -> None:
        detected = self._uncurated_next_actions(
            {"prepare_brand_new_surface"}, {}, self._UNCURATED_LEGACY_NEXT_ACTIONS
        )
        self.assertEqual(detected, ["prepare_brand_new_surface"])

    def test_new_policy_skills_register_a_chat_card_coverage_case(self) -> None:
        from omh.quality.chat_card_coverage import CHAT_CARD_COVERAGE_CASES
        from omh.quality.routing_precision import ROUTING_INTERVENTION_CASES
        from omh.routing import recommend

        covered = {case.expected_skill for case in CHAT_CARD_COVERAGE_CASES}
        covered |= {case.expected_workflow for case in ROUTING_INTERVENTION_CASES}
        missing = self._policy_skills_without_coverage_case(
            set(recommend._SKILL_POLICIES), covered, self._CARD_COVERAGE_LEGACY_SKILLS
        )
        self.assertEqual(
            missing,
            [],
            "Skill(s) with a _SKILL_POLICIES entry but no coverage case: add a "
            "ChatCardCoverageCase in src/quality/chat_card_coverage.py or a "
            "RoutingInterventionCase in src/quality/routing_precision.py so the "
            "harness proves the skill renders a dedicated card, not a generic "
            "ack. Remember: intervention cases move the exact-count fixtures "
            "in 4 test files.",
        )

    def test_card_coverage_gate_detects_new_unregistered_skill(self) -> None:
        detected = self._policy_skills_without_coverage_case(
            {"brand-new-skill"}, set(), self._CARD_COVERAGE_LEGACY_SKILLS
        )
        self.assertEqual(detected, ["brand-new-skill"])

    # --- next_action registration, derived from the producers (issue #1643) ---
    #
    # The gates above take their subject from a curated table and check the
    # entries that are already there, so an action registered in NO table has
    # nothing to fail against. The gate below takes its subject from the
    # producers instead and fails on absence.
    #
    # "Register it in all three tables" is not one rule, because the three
    # tables have three different readers:
    #
    #   NEXT_ACTION_LABELS (src/routing/action_copy.py) is read by
    #     next_action_label(). EVERY producer's primary next_action reaches it:
    #     the awareness route hints and generic-tool checkpoint routes render
    #     `next_action_label` / `primary_next_action_label` into Hermes-facing
    #     copy just as the chat cards do. Its "_" -> " " fallback is precisely
    #     how an unregistered id renders, which is the condition this gate
    #     exists to see, so a curated label is owed unconditionally.
    #   VISIBLE_ACTIONS (src/wrapper/contract.py) is read by _action(), which
    #     already raises on an unknown id. Only an id rendered as a chat button
    #     reaches it, and a route hint does not render buttons.
    #   _ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION (src/wrapper/contract.py) is read by
    #     _ack_actions_for_next_action(), and the generic ack card's next_action
    #     is a _SKILL_POLICIES next_action (see contract.build_chat_interaction_
    #     payload). Only a policy action can reach it.
    #
    # So a policy next_action owes all three; an awareness-only next_action owes
    # the label. Forcing all three everywhere would demand 14 registrations that
    # no reader would ever look up -- `record_missed_route` heading an ack card
    # whose skill already acks as `audit_learning_readiness`, for one.
    #
    # Descriptive ids owe none of the three and are checked by the inverse
    # assertion below: see _descriptive_action_ids().
    _CONTROL_NEXT_ACTIONS = frozenset(
        {
            # Router control surfaces, not workflow actions: they never head a
            # skill's ack card and never render as a workflow button.
            "answer_clarification",
            "ask_clarification",
            "cancel",
            "clarify_or_route",
            "dispatch_to_workflow",
            "show_workflow_guidance",
        }
    )

    @staticmethod
    def _producer_next_actions() -> dict[str, set[str]]:
        """Map every catalog-reachable primary next_action to its producers."""
        from omh.plugin_bundle.omh import awareness
        from omh.routing import recommend
        from omh.wrapper import contract

        producers: dict[str, set[str]] = {}

        def record(action: object, origin: str) -> None:
            name = str(action or "").strip()
            if name:
                producers.setdefault(name, set()).add(origin)

        for rule in awareness._ROUTE_HINT_RULES:
            record(rule.get("next_action"), f"awareness route hint {rule.get('id')!r}")
        for route in awareness.GENERIC_TOOL_CHECKPOINT_ROUTES:
            record(
                route.get("primary_next_action"),
                f"awareness checkpoint route {route.get('tool_family')!r}",
            )
        for workflow, action in awareness._DIRECT_WORKFLOW_NEXT_ACTIONS.items():
            record(action, f"awareness direct invocation of {workflow!r}")
        policies = {
            **recommend._SKILL_POLICIES,
            **recommend._CATEGORY_POLICIES,
            **recommend._HERMES_ROLE_POLICIES,
        }
        for name, policy in policies.items():
            record(policy.next_action, f"routing policy {name!r}")
        for cards in (
            contract._OPERATING_BRIEF_CHAT_CARDS,
            contract._META_ROUTER_CHAT_CARDS,
            contract._REVIEW_QUALITY_CHAT_CARDS,
            contract._DELIVERY_RUNTIME_CHAT_CARDS,
            contract._WORKFLOW_OPERATIONS_CHAT_CARDS,
        ):
            for key, card in cards.items():
                record(card.get("next_action"), f"chat card {key!r}")
        return producers

    @staticmethod
    def _descriptive_action_ids() -> dict[str, set[str]]:
        """Map every descriptive action id to its producers.

        A route hint's / checkpoint route's `fallback_action` and a capability
        family's `next_action` are snake_case sentences
        (`confirm_url_allowed_actions_and_auth_boundary`) authored for the
        "_" -> " " rendering, not action ids. They own no curated label on
        purpose; what they must never do is appear in a table whose reader
        treats them as a real action.
        """
        from omh.capabilities.families import capability_family_projection
        from omh.plugin_bundle.omh import awareness

        descriptive: dict[str, set[str]] = {}

        def record(action: object, origin: str) -> None:
            name = str(action or "").strip()
            if name:
                descriptive.setdefault(name, set()).add(origin)

        for rule in awareness._ROUTE_HINT_RULES:
            record(rule.get("fallback_action"), f"awareness route hint {rule.get('id')!r}")
        for route in awareness.GENERIC_TOOL_CHECKPOINT_ROUTES:
            record(
                route.get("fallback_action"),
                f"awareness checkpoint route {route.get('tool_family')!r}",
            )
        projection = capability_family_projection()
        for family in projection.get("families", []):
            record(family.get("next_action"), f"capability family {family.get('id')!r}")
        return descriptive

    @classmethod
    def _unregistered_producer_actions(
        cls,
        producers: dict[str, set[str]],
        *,
        labels: dict[str, str],
        visible: set[str],
        ack: set[str],
        policy_actions: set[str],
        grandfathered_labels: frozenset[str],
    ) -> list[str]:
        problems: list[str] = []
        for action, origins in sorted(producers.items()):
            produced_by = ", ".join(sorted(origins))
            if action not in labels and action not in grandfathered_labels:
                problems.append(
                    f"{action}: add '{action}': '<gerund phrase>' to NEXT_ACTION_LABELS "
                    f"in src/routing/action_copy.py (produced by {produced_by})"
                )
            if action not in policy_actions or action in cls._CONTROL_NEXT_ACTIONS:
                continue
            if action not in visible:
                problems.append(
                    f'{action}: add "{action}" to VISIBLE_ACTIONS in '
                    f"src/wrapper/contract.py (produced by {produced_by})"
                )
            if action not in ack:
                problems.append(
                    f'{action}: add "{action}": ("{action}", "<Short label>") to '
                    "_ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION in src/wrapper/contract.py "
                    f"(produced by {produced_by})"
                )
        return problems

    def test_every_producer_next_action_is_registered_for_its_reader(self) -> None:
        from omh.routing import recommend
        from omh.routing.action_copy import NEXT_ACTION_LABELS
        from omh.wrapper import contract

        producers = self._producer_next_actions()
        policy_actions = {
            policy.next_action
            for policy in (
                *recommend._SKILL_POLICIES.values(),
                *recommend._CATEGORY_POLICIES.values(),
                *recommend._HERMES_ROLE_POLICIES.values(),
            )
            if policy.next_action
        }

        problems = self._unregistered_producer_actions(
            producers,
            labels=NEXT_ACTION_LABELS,
            visible=set(contract.VISIBLE_ACTIONS),
            ack=set(contract._ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION),
            policy_actions=policy_actions,
            grandfathered_labels=self._UNCURATED_LEGACY_NEXT_ACTIONS,
        )
        self.assertEqual(
            problems,
            [],
            "next_action(s) reachable from the catalog but not registered where "
            "their reader looks them up. Each line names the action, the table, "
            "the file and the producer that reaches it.",
        )

    def test_registration_gate_detects_an_action_registered_nowhere(self) -> None:
        detected = self._unregistered_producer_actions(
            {"declare_plan_checklist": {"awareness route hint 'todo_checklist'"}},
            labels={},
            visible=set(),
            ack=set(),
            policy_actions={"declare_plan_checklist"},
            grandfathered_labels=frozenset(),
        )

        self.assertEqual(len(detected), 3)
        self.assertTrue(all("declare_plan_checklist" in line for line in detected))
        self.assertTrue(all("todo_checklist" in line for line in detected))
        self.assertIn("NEXT_ACTION_LABELS", detected[0])
        self.assertIn("src/routing/action_copy.py", detected[0])
        self.assertIn("VISIBLE_ACTIONS", detected[1])
        self.assertIn("src/wrapper/contract.py", detected[1])
        self.assertIn("_ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION", detected[2])
        self.assertIn("src/wrapper/contract.py", detected[2])

    def test_registration_gate_reports_each_missing_table_separately(self) -> None:
        producers = {"prepare_brand_new_surface": {"routing policy 'brand-new'"}}
        kwargs = {
            "labels": {"prepare_brand_new_surface": "preparing a brand new surface"},
            "visible": {"prepare_brand_new_surface"},
            "ack": {"prepare_brand_new_surface"},
            "policy_actions": {"prepare_brand_new_surface"},
            "grandfathered_labels": frozenset(),
        }
        self.assertEqual(self._unregistered_producer_actions(producers, **kwargs), [])

        for table, emptied in (
            ("NEXT_ACTION_LABELS", {"labels": {}}),
            ("VISIBLE_ACTIONS", {"visible": set()}),
            ("_ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION", {"ack": set()}),
        ):
            with self.subTest(table=table):
                detected = self._unregistered_producer_actions(
                    producers, **{**kwargs, **emptied}
                )
                self.assertEqual(len(detected), 1)
                self.assertIn(table, detected[0])

    def test_descriptive_action_ids_are_not_wired_as_chat_actions(self) -> None:
        from omh.wrapper import contract

        visible = set(contract.VISIBLE_ACTIONS)
        ack = set(contract._ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION)
        primary = set(self._producer_next_actions())

        wired: list[str] = []
        for action, origins in sorted(self._descriptive_action_ids().items()):
            if action in primary:
                continue
            produced_by = ", ".join(sorted(origins))
            if action in visible:
                wired.append(
                    f'{action}: remove "{action}" from VISIBLE_ACTIONS in '
                    f"src/wrapper/contract.py, or promote it to a real "
                    f"next_action (produced by {produced_by})"
                )
            if action in ack:
                wired.append(
                    f'{action}: remove "{action}" from '
                    "_ACK_PRIMARY_ACTIONS_BY_NEXT_ACTION in src/wrapper/contract.py, "
                    f"or promote it to a real next_action (produced by {produced_by})"
                )
        self.assertEqual(
            wired,
            [],
            "Clarification-shape fallback/family id(s) registered as a real "
            "chat action. A descriptive id renders through the '_' -> ' ' path "
            "by design and must not be reachable as a button or an ack head.",
        )

    def test_cancel_routes_to_control_action_without_plan_ui(self) -> None:
        payload = build_chat_interaction_payload("cancel", source="discord")

        self.assertEqual(payload["mode"], "route")
        self.assertEqual(payload["next_action"], "cancel")
        self.assertEqual(payload["chat_response"]["kind"], "cancellation")
        self.assertNotIn("plan", payload)
        actions = {action["id"] for action in payload["chat_response"]["actions"]}
        self.assertIn("cancel", actions)
        self.assertNotIn("accept_plan", actions)

    def test_plan_mode_disables_prepare_handoff_before_acceptance(self) -> None:
        payload = build_chat_interaction_payload("risky refactor", source="discord")

        actions = {action["id"]: action for action in payload["chat_response"]["actions"]}
        self.assertEqual(payload["chat_response"]["kind"], "plan")
        self.assertTrue(actions["accept_plan"]["enabled"])
        self.assertFalse(actions["prepare_handoff"]["enabled"])

    def test_status_copy_does_not_overclaim_missing_verification(self) -> None:
        response = build_chat_response_from_status(
            {
                "run_id": "run-1",
                "next_action": "record_verification_evidence",
                "execution": {"observed": True, "status": "completed"},
                "verification": {"observed": False},
                "review": {"required": False},
            }
        )

        text = json.dumps(response).lower()
        self.assertEqual(response["kind"], "status")
        self.assertIn("verification evidence", text)
        self.assertNotIn("this has been merged", text)
        self.assertNotIn("done", text)
        self.assertEqual(response["status_card"]["schema_version"], "status_card/v1")
        self.assertEqual(response["status_card"]["steps"][2]["id"], "verification")
        self.assertEqual(response["status_card"]["steps"][2]["state"], "pending")

    def test_status_copy_names_dispatched_coding_agent(self) -> None:
        response = build_chat_response_from_status(
            {
                "run_id": "run-1",
                "next_action": "wait_for_executor_evidence",
                "prepared": {"executor_target": "codex"},
                "execution": {"observed": False},
                "verification": {"observed": False},
                "review": {"required": False},
            }
        )

        self.assertEqual(response["plain_headline"], "The coding handoff (Codex) was dispatched.")
        self.assertEqual(response["status_card"]["headline"], "The coding handoff (Codex) was dispatched.")
        self.assertIn("waiting for Codex executor evidence", response["body"])

    def test_status_copy_names_the_routed_model_next_to_the_coding_agent(self) -> None:
        response = build_chat_response_from_status(
            {
                "run_id": "run-1",
                "next_action": "wait_for_executor_evidence",
                "prepared": {
                    "executor_target": "codex",
                    "model_route": {
                        "selected_model": "gpt-5.6-sol",
                        "selected_reasoning_effort": "xhigh",
                    },
                },
                "execution": {"observed": False},
                "verification": {"observed": False},
                "review": {"required": False},
            }
        )

        self.assertEqual(
            response["plain_headline"],
            "The coding handoff (Codex — gpt-5.6-sol xhigh) was dispatched.",
        )
        self.assertEqual(
            response["status_card"]["headline"],
            "The coding handoff (Codex — gpt-5.6-sol xhigh) was dispatched.",
        )
        # The status-board single-field convention: model and effort join with
        # a space, never nested parentheses.
        self.assertNotIn("Codex — (", response["plain_headline"])

    def test_status_copy_model_label_omits_missing_effort(self) -> None:
        response = build_chat_response_from_status(
            {
                "run_id": "run-1",
                "next_action": "dispatch_to_executor",
                "prepared": {
                    "executor_target": "codex",
                    "model_route": {"selected_model": "gpt-5.6-sol"},
                },
                "execution": {"observed": False},
                "verification": {"observed": False},
                "review": {"required": False},
            }
        )

        self.assertEqual(response["plain_headline"], "The coding handoff (Codex — gpt-5.6-sol) is ready.")

    def test_status_card_exposes_platform_neutral_progress_steps(self) -> None:
        card = build_status_card_from_status(
            {
                "run_id": "run-1",
                "next_action": "record_ci_evidence",
                "prepared": {"handoff_available": True},
                "execution": {"observed": True, "status": "completed"},
                "verification": {"observed": True, "status": "completed"},
                "review": {"required": True, "status": "passed"},
                "ci": {"status": "not_observed"},
                "merge_readiness": {"status": "not_observed"},
                "merge": {"status": "not_observed"},
            }
        )

        steps = {step["id"]: step["state"] for step in card["steps"]}
        self.assertEqual(card["schema_version"], "status_card/v1")
        self.assertEqual(card["severity"], "attention")
        self.assertEqual(card["primary_action"], "show_status")
        self.assertEqual(steps["handoff"], "complete")
        self.assertEqual(steps["execution"], "complete")
        self.assertEqual(steps["verification"], "complete")
        self.assertEqual(steps["review"], "complete")
        self.assertEqual(steps["ci"], "pending")
        self.assertEqual(steps["merge_ready"], "pending")

    def test_a_verified_run_that_needs_no_ci_or_merge_shows_both_as_not_required(self) -> None:
        from omh.wrapper.lifecycle import record_codex_dispatch, record_codex_result, record_codex_verification
        from omh.wrapper.lifecycle import start_codex_delegation_lifecycle

        with TemporaryDirectory() as tmp:
            paths = resolve_paths(Path(tmp) / ".omh", Path(tmp) / ".hermes")
            run_id = str(start_codex_delegation_lifecycle(paths, "diagnose installation health")["run"]["run_id"])
            record_codex_dispatch(paths, run_id)
            record_codex_result(paths, run_id, result="completed", evidence_refs=["codex-summary"])
            status = record_codex_verification(paths, run_id)["status"]

        self.assertEqual(status["next_action"], "report_completion_with_evidence")
        steps = {step["id"]: step["state"] for step in build_status_card_from_status(status)["steps"]}
        self.assertEqual(steps, {
            "handoff": "complete", "execution": "complete", "verification": "complete", "review": "not_required",
            "ci": "not_required", "merge_ready": "not_required", "merged": "not_required",
        })

    def test_a_gate_behind_an_owed_one_is_never_shown_as_not_required(self) -> None:
        # The runtime writes `not_required` on CI until the review passed, and
        # on the merge until CI passed. Both are still ahead of this run.
        later = {"required": False, "status": "not_required"}
        for review, ci in (
            ({"required": True, "status": "not_observed"}, later),
            ({"required": True, "status": "not_required"}, later),
            ({"required": False, "status": "not_required"}, {"required": True, "status": "pending"}),
        ):
            with self.subTest(review=review, ci=ci):
                card = build_status_card_from_status({"review": review, "ci": ci, "merge_readiness": later, "merge": later})
                steps = {step["id"]: step["state"] for step in card["steps"]}
                self.assertEqual([steps[key] for key in ("ci", "merge_ready", "merged")], ["pending"] * 3)

    def test_status_card_preserves_generic_event_progress_without_raw_payloads(self) -> None:
        raw_log = "workflow transcript " + ("W" * 5000)
        card = build_status_card_from_status(
            {
                "run_id": "research-goal-1",
                "next_action": "show_status",
                "safe_summary": "Research workflow is waiting on source evidence.",
                "progress_events": [
                    {
                        "event_type": "blocker_encountered",
                        "summary": "Blocker encountered: source evidence is missing.\n```log\n" + raw_log + "\n```",
                        "status": "blocked",
                        "severity": "blocked",
                        "file_refs": ["docs/DIRECTION.md", "x" * 1000],
                        "artifact_refs": [
                            {
                                "schema_version": CONTEXT_ARTIFACT_REF_SCHEMA_VERSION,
                                "source": "workflow-transcript.log",
                                "raw_content": raw_log,
                                "raw_content_included": True,
                                "byte_count": len(raw_log.encode("utf-8")),
                            }
                        ],
                    }
                ],
            }
        )

        rendered = json.dumps(card)
        event = card["latest_progress_event"]
        self.assertEqual(event["schema_version"], "omh_progress_event/v1")
        self.assertEqual(event["event_type"], "blocker_encountered")
        self.assertEqual(event["status"], "blocked")
        self.assertEqual(event["severity"], "blocked")
        self.assertLessEqual(len(event["summary"]), 220)
        self.assertLessEqual(max(len(ref) for ref in event["file_refs"]), 160)
        self.assertEqual(event["artifact_refs"][0]["schema_version"], CONTEXT_ARTIFACT_REF_SCHEMA_VERSION)
        self.assertFalse(event["artifact_refs"][0]["raw_content_included"])
        self.assertNotIn("W" * 1000, rendered)
        self.assertNotIn("```", rendered)
        self.assertIn("not execution", event["claim_boundary"])

    def test_status_card_preserves_harness_ladder_progress(self) -> None:
        card = build_status_card_from_status(
            {
                "run_id": "run-1",
                "next_action": "dispatch_to_executor",
                "prepared": {"handoff_available": True},
                "harness_progress": {
                    "schema_version": "harness_progress/v1",
                    "harness": "coding-handling",
                    "quality_tier": "handoff-gated",
                    "steps": [
                        {"id": "coding_delegation_prepared", "state": "complete"},
                        {"id": "executor_dispatch_observed", "state": "pending"},
                    ],
                    "completed": 1,
                    "total": 2,
                    "complete": False,
                    "next_step": "executor_dispatch_observed",
                },
            }
        )

        self.assertEqual(card["harness_progress"]["schema_version"], "harness_progress/v1")
        self.assertEqual(card["harness_progress"]["next_step"], "executor_dispatch_observed")


class ContinuityBriefingProjectionTests(unittest.TestCase):
    def test_observed_worktree_creation_alone_reports_isolated_workspace(self) -> None:
        briefing = build_continuity_briefing(
            {
                "isolation_plan": {"strategy": "worktree_required"},
                "runtime_observation": {"observed_events": ["worktree_creation"]},
                "session_status": "handoff_prepared",
            }
        )

        self.assertEqual(
            briefing["workspace"],
            {"reuse": "allowed", "required": "none", "current": "isolated_worktree"},
        )

    def test_failed_or_blocked_worktree_creation_overrides_observed_isolation(self) -> None:
        cases = (
            (
                "blocked_events",
                "worktree_required",
                {"reuse": "blocked", "required": "worktree_required", "current": "unobserved"},
            ),
            (
                "failed_events",
                "worktree_required",
                {"reuse": "blocked", "required": "worktree_required", "current": "unobserved"},
            ),
            (
                "blocked_events",
                "worktree_recommended",
                {
                    "reuse": "operator_choice",
                    "required": "worktree_recommended",
                    "current": "unobserved",
                },
            ),
            (
                "failed_events",
                "worktree_recommended",
                {
                    "reuse": "operator_choice",
                    "required": "worktree_recommended",
                    "current": "unobserved",
                },
            ),
        )

        for negative_key, strategy, expected_workspace in cases:
            with self.subTest(negative_key=negative_key, strategy=strategy):
                briefing = build_continuity_briefing(
                    {
                        "isolation_plan": {"strategy": strategy},
                        "runtime_observation": {
                            "observed_events": ["worktree_creation"],
                            negative_key: ["worktree_creation"],
                        },
                        "session_status": "handoff_prepared",
                    }
                )

                self.assertEqual(briefing["workspace"], expected_workspace)

    def test_negative_worktree_evidence_overrides_observed_isolation_status(self) -> None:
        briefing = build_continuity_briefing(
            {
                "isolation_plan": {"strategy": "worktree_required"},
                "workspace_isolation": {
                    "status": "observed",
                    "strategy": "worktree_required",
                    "current": "isolated_worktree",
                },
                "runtime_observation": {
                    "observed_events": ["worktree_creation"],
                    "failed_events": ["worktree_creation"],
                },
                "session_status": "handoff_prepared",
            }
        )

        self.assertEqual(
            briefing["workspace"],
            {"reuse": "blocked", "required": "worktree_required", "current": "unobserved"},
        )

    def test_resume_evidence_dominates_workspace_next_action(self) -> None:
        workspace_evidence: dict[str, object] = {
            "isolation_plan": {"strategy": "same_workspace_ok"},
            "workspace_isolation": {"status": "not_required", "strategy": "same_workspace_ok"},
            "session_status": "handoff_prepared",
        }
        cases = (
            ({"result": "blocked"}, "blocked", "review_runtime_evidence"),
            ({"dispatch": "observed", "result": "not_observed"}, "reattach", "reattach_runtime_evidence"),
            ({"result": "completed"}, "conversation_safe", "continue_prepared_handoff"),
            ({}, "not_started", "continue_prepared_handoff"),
        )

        for executor_status, expected_resume, expected_action in cases:
            with self.subTest(resume=expected_resume):
                briefing = build_continuity_briefing(
                    {**workspace_evidence, "executor_status": executor_status}
                )

                self.assertEqual(briefing["resume"]["status"], expected_resume)
                self.assertEqual(briefing["next_action"], expected_action)
                self.assertEqual(
                    briefing["workspace"],
                    {"reuse": "allowed", "required": "none", "current": "same_workspace"},
                )

    def test_workspace_next_actions_are_preserved_without_resume_evidence(self) -> None:
        cases = (
            ("worktree_recommended", "operator_choice", "choose_workspace_isolation"),
            ("worktree_required", "blocked", "prepare_isolated_workspace"),
            ("unrecognized_strategy", "unknown", "review_workspace_evidence"),
        )

        for strategy, expected_reuse, expected_action in cases:
            with self.subTest(strategy=strategy):
                briefing = build_continuity_briefing(
                    {
                        "isolation_plan": {"strategy": strategy},
                        "session_status": "handoff_prepared",
                    }
                )

                self.assertEqual(briefing["resume"]["status"], "not_started")
                self.assertEqual(briefing["workspace"]["reuse"], expected_reuse)
                self.assertEqual(briefing["next_action"], expected_action)

    def test_cancelled_or_terminal_events_fail_closed_to_blocked_resume(self) -> None:
        for negative_key in ("cancelled_events", "terminal_events"):
            with self.subTest(negative_key=negative_key):
                briefing = build_continuity_briefing(
                    {
                        "isolation_plan": {"strategy": "same_workspace_ok"},
                        "workspace_isolation": {
                            "status": "not_required",
                            "strategy": "same_workspace_ok",
                        },
                        "runtime_observation": {
                            "observed_events": ["worker_result"],
                            negative_key: ["worker_result"],
                        },
                        "executor_status": {"result": "completed"},
                        "session_status": "handoff_prepared",
                    }
                )

                self.assertEqual(briefing["resume"]["status"], "blocked")
                self.assertEqual(briefing["next_action"], "review_runtime_evidence")


class WorkArtifactCopyActionTests(unittest.TestCase):
    """The wrapper action lists or selects; it never dispatches or observes."""

    PROMPT_TEMPLATE = "Implement the export surface for {message}."

    def _status_payload(self) -> dict[str, object]:
        session = {
            "session_id": "wsession-copy",
            "thread_key": "discord:copy",
            "source": "discord",
            "status": "prompt_handoff_prepared",
            "selected_executor_profile": "claude-code",
            "plan": {"status": "accepted", "recommended_workflow": "ultrawork"},
            "prompt_handoff": {
                "schema_version": "coding_prompt_handoff/v1",
                "selected_executor_profile": "claude-code",
                "prompt_template": self.PROMPT_TEMPLATE,
                "acceptance_criteria": ["Stable ids"],
                "verification": ["unittest tests/test_wrapper_contract.py"],
            },
        }
        return {
            "schema_version": "wrapper_session_result/v1",
            "session_id": "wsession-copy",
            "session_status": "prompt_handoff_prepared",
            "prompt_handoff": session["prompt_handoff"],
            "coding_briefing": build_coding_briefing(session),
        }

    def test_list_action_returns_stable_ids_without_artifact_text(self) -> None:
        # Given a prepared wrapper session status payload.
        status = self._status_payload()

        # When the copy action lists the current work artifacts.
        listing = build_work_artifact_copy_action(status)

        # Then ids are stable, the prompt is available, and no body text leaks.
        self.assertEqual(listing["action"], "list_work_artifacts")
        self.assertEqual(
            [str(entry["artifact_id"]) for entry in listing["artifacts"]],
            [
                "handoff_prompt",
                "acceptance_and_verification",
                "status_brief",
                "evidence_gaps",
                "next_action",
                "issue_pr_followup",
            ],
        )
        prompt_entry = next(entry for entry in listing["artifacts"] if entry["artifact_id"] == "handoff_prompt")
        self.assertEqual(prompt_entry["availability"], "available")
        self.assertNotIn("text", prompt_entry)

    def test_select_action_returns_exact_source_text_with_boundary(self) -> None:
        # Given the same prepared status payload.
        status = self._status_payload()

        # When one artifact id is selected.
        selection = build_work_artifact_copy_action(status, artifact_id="handoff_prompt")

        # Then the exact prepared text comes back with its boundary intact.
        self.assertEqual(selection["action"], "select_work_artifact")
        self.assertEqual(selection["artifact"]["text"], self.PROMPT_TEMPLATE)
        self.assertEqual(selection["artifact"]["boundary"], "prepared_not_observed")
        self.assertEqual(selection["next_action"], "show_status")

    def test_action_on_a_session_without_a_briefing_reports_unavailable(self) -> None:
        # Given a status payload with no coding briefing recorded.
        status = {"schema_version": "wrapper_session_result/v1", "session_id": "wsession-empty"}

        # When the copy action selects the handoff prompt.
        selection = build_work_artifact_copy_action(status, artifact_id="handoff_prompt")

        # Then it reports unavailable instead of synthesizing a prompt.
        self.assertEqual(selection["artifact"]["availability"], "unavailable")
        self.assertEqual(selection["artifact"]["text"], "")


if __name__ == "__main__":
    unittest.main()
