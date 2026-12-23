from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _local_package import load_local_package
from _platform_support import requires_domain_intelligence_store

load_local_package()
from omh.coding_delegation import build_coding_delegation_payload
from omh.hermes_planning import build_hermes_plan_payload
from omh.ingress import extract_message_text, extract_source_metadata
from omh.skills.catalog import builtin_definitions, omh_skill_display_name
from omh.skills.render import workflow_reference_payload
from omh.paths import resolve_paths
from project_identity_fixture import project_identity
from omh.wrapper_contract import build_chat_interaction_payload
from omh.wrapper.route_hints import build_chat_route_hint_payload


_DOMAIN_WORKFLOW_NAMES = (
    "finance-analysis",
    "people-ops",
    "legal-compliance-review",
    "support-operations",
    "curriculum-design",
    "localization-review",
    "sales-development",
    "product-brief",
)
_DEFINITIONS_BY_NAME = {definition.name: definition for definition in builtin_definitions()}
DOMAIN_EXPERT_QUESTIONS = tuple(
    (
        name,
        _DEFINITIONS_BY_NAME[name].expert_questions[0].required_input,
        _DEFINITIONS_BY_NAME[name].expert_questions[0].en,
        _DEFINITIONS_BY_NAME[name].expert_questions[0].ko,
    )
    for name in _DOMAIN_WORKFLOW_NAMES
)


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class DomainExpertQuestionGoldenTests(unittest.TestCase):
    @requires_domain_intelligence_store
    def test_all_catalog_questions_render_with_exact_target_input_and_protected_fields(self) -> None:
        from test_domain_routing_context import _approve_profile, _binding, _repository

        with TemporaryDirectory() as tmp:
            root = _repository(Path(tmp) / "expert-question-project")
            paths = resolve_paths(root / ".omh", root / ".hermes")
            cases: list[tuple[str, str, str, str]] = []
            for index, (workflow, required_input, english, korean) in enumerate(DOMAIN_EXPERT_QUESTIONS):
                for locale, question in (("en", english), ("ko", korean)):
                    phrase = f"expert-marker-{index}-{locale}"
                    _approve_profile(
                        root,
                        domain_id=f"expert-{index}-{locale}",
                        phrase=phrase,
                        canonical=f"expert_{index}_{locale}",
                        workflow_hints=[workflow],
                    )
                    message = (
                        f"something {phrase} feels unresolved"
                        if locale == "en"
                        else f"뭔가 {phrase} 관련해서 애매해요"
                    )
                    cases.append((message, workflow, required_input, question))

            for message, workflow, required_input, question in cases:
                with self.subTest(workflow=workflow, question=question):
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
                    context = applied["domain_routing_context"]
                    expected_body = question

                    self.assertEqual(context["workflow_hint"], workflow)
                    self.assertEqual(context["required_input"], required_input)
                    self.assertEqual(context["question"]["text"], question)
                    self.assertEqual(applied["chat_response"]["body"], expected_body)
                    self.assertEqual(applied["chat_response"]["body"].count("?"), 1)
                    self.assertEqual(
                        applied["chat_response"]["claim_boundary"],
                        baseline["chat_response"]["claim_boundary"],
                    )
                    self.assertEqual(
                        [action["id"] for action in applied["chat_response"]["actions"]],
                        ["answer:clarify", "cancel"],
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
                                for key, value in applied.items()
                                if key not in {"domain_routing_context", "chat_response"}
                            }
                        ),
                        _canonical_bytes(
                            {
                                key: value
                                for key, value in baseline.items()
                                if key != "chat_response"
                            }
                        ),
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
                    self.assertIn(
                        question,
                        applied["chat_response"]["messenger_rendering"]["fallback_body_text"],
                    )
                    self.assertEqual(
                        applied["chat_response"]["messenger_rendering"]["fallback_body_text"].count("?"),
                        1,
                    )

    @requires_domain_intelligence_store
    def test_unsupported_script_uses_the_english_question(self) -> None:
        from test_domain_routing_context import _approve_profile, _binding, _repository

        with TemporaryDirectory() as tmp:
            root = _repository(Path(tmp) / "unsupported-script-project")
            _approve_profile(root, domain_id="arabic", phrase="طلب غامض")
            paths = resolve_paths(root / ".omh", root / ".hermes")
            payload = build_chat_interaction_payload(
                "هذا طلب غامض",
                source="discord",
                source_metadata={},
                paths=paths,
                _host_project_binding_factory=lambda: _binding(root),
            )

        context = payload["domain_routing_context"]
        self.assertEqual(context["question"]["locale"], "en")
        self.assertEqual(context["required_input"], "account or segment")
        self.assertEqual(
            payload["chat_response"]["body"],
            _DEFINITIONS_BY_NAME["sales-development"].expert_questions[0].en,
        )

    @requires_domain_intelligence_store
    def test_non_applied_and_protected_cases_keep_the_exact_existing_body(self) -> None:
        from omh.workflows.domain_intelligence import retire_domain_profile
        from test_domain_routing_context import _approve_profile, _repository

        cases = (
            ("empty", [], ()),
            ("unknown", ["not-a-workflow"], ()),
            ("conflict", ["sales-development"], ("finance-analysis",)),
        )
        with TemporaryDirectory() as tmp:
            for label, first_hints, extra_hints in cases:
                root = _repository(Path(tmp) / f"{label}-project")
                phrase = f"{label}-marker"
                _approve_profile(
                    root,
                    domain_id=f"{label}-first",
                    phrase=phrase,
                    workflow_hints=first_hints,
                )
                for index, workflow in enumerate(extra_hints):
                    _approve_profile(
                        root,
                        domain_id=f"{label}-extra-{index}",
                        phrase=phrase,
                        workflow_hints=[workflow],
                    )
                self._assert_non_applied_payload_is_unchanged(root, f"something {phrase} feels unresolved")

            retired_root = _repository(Path(tmp) / "retired-project")
            retired = _approve_profile(retired_root, domain_id="retired", phrase="retired-marker")
            retire_domain_profile(
                resolve_paths(retired_root / ".omh", retired_root / ".hermes"),
                scope_kind="project",
                scope_ref=project_identity(retired_root),
                domain_id=str(retired["domain_id"]),
                reason="superseded",
            )
            self._assert_non_applied_payload_is_unchanged(
                retired_root,
                "something retired-marker feels unresolved",
            )

            protected_root = _repository(Path(tmp) / "protected-project")
            _approve_profile(protected_root, domain_id="protected", phrase="README")
            self._assert_non_applied_payload_is_unchanged(protected_root, "README 파일 찾아줘")

    def _assert_non_applied_payload_is_unchanged(self, root: Path, message: str) -> None:
        from test_domain_routing_context import _binding

        paths = resolve_paths(root / ".omh", root / ".hermes")
        baseline = build_chat_interaction_payload(
            message,
            source="discord",
            source_metadata={},
            paths=paths,
        )
        actual = build_chat_interaction_payload(
            message,
            source="discord",
            source_metadata={},
            paths=paths,
            _host_project_binding_factory=lambda: _binding(root),
        )

        self.assertNotIn("domain_routing_context", actual)
        self.assertEqual(_canonical_bytes(actual), _canonical_bytes(baseline))


class WrapperGoldenExampleTests(unittest.TestCase):
    def test_status_ladder_golden_examples_cover_required_scenarios(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/status-ladder.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], "wrapper_golden_examples/v1")
        scenarios = {item["scenario"]: item for item in payload["scenarios"]}

        required = {
            "clarify_needed",
            "plan_presented",
            "deep_interview_blocked_plan",
            "handoff_prepared",
            "dispatched_executor_not_observed",
            "review_pending",
            "status_card_review_pending",
            "ci_pending",
            "ci_failed",
            "merge_ready",
            "merged",
            "contradictory_merge_ready_without_ci",
        }
        self.assertEqual(set(scenarios), required)

        for item in payload["scenarios"]:
            response = item["expected_response"]
            self.assertEqual(response["schema_version"], "chat_response/v1")
            self.assertIn(item["source"], {"discord", "slack"})
            self.assertTrue(item["claim_boundary"])
            self.assertTrue(item["observed_evidence"])
            self.assertTrue(item["not_evidence"])
            self.assertTrue(response["headline"])
            self.assertTrue(response["body"])
            self.assertIsInstance(response["action_ids"], list)
            self.assertNotIn("omh ", json.dumps(item).lower())
            self.assertNotIn("token", json.dumps(item).lower())
            if "expected_status_card" in item:
                card = item["expected_status_card"]
                self.assertEqual(card["schema_version"], "status_card/v1")
                self.assertIsInstance(card["steps"], list)
                self.assertTrue(all({"id", "state"} <= set(step) for step in card["steps"]))
            if "expected_deep_interview" in item:
                interview = item["expected_deep_interview"]
                self.assertEqual(interview["schema_version"], "deep_interview_contract/v1")
                self.assertTrue(interview["required"])
                self.assertEqual(interview["question_style"], "one_question")

    def test_discord_and_slack_examples_share_platform_neutral_action_ids(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/status-ladder.json").read_text(encoding="utf-8"))
        action_ids = {action_id for item in payload["scenarios"] for action_id in item["expected_response"]["action_ids"]}

        self.assertLessEqual(
            action_ids,
            {
                "answer:clarify",
                "accept_plan",
                "revise_plan",
                "choose_executor",
                "show_prompt_handoff",
                "copy_prompt_handoff",
                "send_to_executor",
                "send_to_codex",
                "show_status",
                "cancel",
            },
        )
        self.assertIn("show_status", action_ids)

    def test_contradictory_fixture_names_upstream_blocker(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/status-ladder.json").read_text(encoding="utf-8"))
        item = next(item for item in payload["scenarios"] if item["scenario"] == "contradictory_merge_ready_without_ci")

        self.assertIn("CI evidence is still missing", item["expected_response"]["headline"])
        self.assertIn("cannot override", item["expected_response"]["body"])
        self.assertIn("upstream CI blocker", item["claim_boundary"])

    def test_status_card_fixture_keeps_review_pending_visible(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/status-ladder.json").read_text(encoding="utf-8"))
        item = next(item for item in payload["scenarios"] if item["scenario"] == "status_card_review_pending")
        steps = {step["id"]: step["state"] for step in item["expected_status_card"]["steps"]}

        self.assertEqual(item["expected_status_card"]["severity"], "attention")
        self.assertEqual(steps["execution"], "complete")
        self.assertEqual(steps["verification"], "complete")
        self.assertEqual(steps["review"], "pending")
        self.assertEqual(steps["merge_ready"], "pending")

    def test_deep_interview_fixture_is_one_question_before_plan(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/status-ladder.json").read_text(encoding="utf-8"))
        item = next(item for item in payload["scenarios"] if item["scenario"] == "deep_interview_blocked_plan")
        interview = item["expected_deep_interview"]

        self.assertEqual(item["expected_response"]["kind"], "clarification")
        self.assertEqual(interview["question_style"], "one_question")
        self.assertIn("target outcome", interview["missing_decisions"])
        self.assertEqual(interview["after_answer_next_action"], "rerun_hermes_plan")

    def test_harness_quality_examples_cover_wrapper_visible_quality_gates(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/harness-quality.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], "harness_quality_examples/v1")
        examples = {item["scenario"]: item for item in payload["examples"]}

        self.assertEqual(
            set(examples),
            {"coding_handoff_quality", "planning_quality", "research_quality", "clarification_quality"},
        )
        self.assertEqual(examples["coding_handoff_quality"]["expected_quality"]["schema_version"], "harness_quality/v1")
        self.assertIn("send_to_executor", examples["coding_handoff_quality"]["expected_quality"]["wrapper_actions"])
        self.assertIn("executor_result_observed", examples["coding_handoff_quality"]["expected_quality"]["evidence_ladder"])
        self.assertIn("accept_plan", examples["planning_quality"]["expected_quality"]["wrapper_actions"])
        self.assertIn("primary_sources_checked", examples["research_quality"]["expected_quality"]["evidence_ladder"])
        self.assertIn("answer:clarify", examples["clarification_quality"]["expected_quality"]["wrapper_actions"])

        for item in payload["examples"]:
            serialized = json.dumps(item).lower()
            self.assertTrue(item["user_visible_upgrade"])
            self.assertTrue(item["claim_boundary"])
            self.assertNotIn("token", serialized)
            self.assertNotIn("omh ", serialized)

    def test_harness_quality_golden_examples_match_live_contract_sources(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/harness-quality.json").read_text(encoding="utf-8"))

        for item in payload["examples"]:
            with self.subTest(item["scenario"]):
                source_quality = self._source_harness_quality(item)
                for key, value in item["expected_quality"].items():
                    self.assertEqual(source_quality[key], value)

    def test_hermes_agent_integration_examples_match_status_ladder(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/hermes-agent-integration.json").read_text(encoding="utf-8"))
        ladder = json.loads(Path("examples/wrapper-golden/status-ladder.json").read_text(encoding="utf-8"))
        ladder_scenarios = {item["scenario"]: item for item in ladder["scenarios"]}

        self.assertEqual(payload["schema_version"], "hermes_agent_integration_examples/v1")
        self.assertTrue(Path(payload["runbook"]).exists())
        self.assertIn("chat rendering", payload["hermes_surface_contract"]["hermes_surface_owns"])
        self.assertIn("Hermes core patching", payload["hermes_surface_contract"]["non_goals"])
        self.assertIn("hidden executor launch", payload["hermes_surface_contract"]["non_goals"])
        snapshot_contract = payload["executor_capability_snapshot_contract"]
        self.assertEqual(snapshot_contract["schema_version"], "executor_capability_snapshot/v1")
        self.assertEqual(snapshot_contract["privacy_default"], "metadata_only")
        self.assertIn("host_observed", snapshot_contract["statuses"])

        contracts = {item["schema_version"]: item for item in payload["consumed_contracts"]}
        self.assertEqual(
            set(contracts),
            {"chat_interaction/v1", "chat_response/v1", "coding_executor_handoff/v1", "status_card/v1"},
        )
        self.assertIn("chat_interaction/v1", contracts)
        self.assertIn("status_card/v1", contracts)
        self.assertIn("coding_executor_handoff/v1", contracts)
        self.assertIn("chat_response", contracts["chat_interaction/v1"]["required_fields"])
        self.assertIn("claim_boundary", contracts["status_card/v1"]["required_fields"])
        live_handoff = build_coding_delegation_payload("risky refactor", source="discord", executor_target="codex")[
            "executor_handoff"
        ]
        for field in contracts["coding_executor_handoff/v1"]["required_fields"]:
            self.assertIn(field, live_handoff)
        self.assertEqual(live_handoff["codex_skill"], "$ai-slop-cleaner")
        self.assertEqual(live_handoff["codex_invocation"]["syntax"], "$skill")
        self.assertIn("{message}", live_handoff["codex_invocation"]["dispatch_text_template"])
        self.assertNotIn("recommended_workflow", contracts["coding_executor_handoff/v1"]["required_fields"])
        self.assertNotIn("verification_expectations", contracts["coding_executor_handoff/v1"]["required_fields"])
        self.assertIn("executor_capability_snapshot.capabilities", contracts["coding_executor_handoff/v1"]["renderable_fields"])

        transitions = payload["state_transitions"]
        source_scenarios = {item["source_scenario"] for item in transitions}
        self.assertEqual(len(transitions), len(ladder_scenarios))
        self.assertEqual(source_scenarios, set(ladder_scenarios))
        self.assertIn("clarifying", {item["to_state"] for item in transitions})
        self.assertIn("awaiting_review", {item["to_state"] for item in transitions})
        self.assertIn("awaiting_ci", {item["to_state"] for item in transitions})
        self.assertIn("blocked", {item["to_state"] for item in transitions})
        self.assertIn("merge_ready", {item["to_state"] for item in transitions})
        self.assertIn("merged", {item["to_state"] for item in transitions})

        for item in transitions:
            with self.subTest(item["scenario"]):
                source = ladder_scenarios[item["source_scenario"]]
                self.assertEqual(item["claim_boundary"], source["claim_boundary"])
                self.assertEqual(item["observed_evidence"], source["observed_evidence"])
                self.assertEqual(item["not_evidence"], source["not_evidence"])
                self.assertIn(item["wrapper_action"], source["expected_response"]["action_ids"])
                self.assertNotIn("token", json.dumps(item).lower())

    def test_executor_local_workflow_contract(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/hermes-agent-integration.json").read_text(encoding="utf-8"))
        contracts = {item["schema_version"]: item for item in payload["consumed_contracts"]}
        live_handoff = build_coding_delegation_payload(
            "$ai-slop-cleaner clean delegation code",
            source="discord",
            executor_target="codex",
        )["executor_handoff"]
        binding = live_handoff["executor_local_workflow"]

        self.assertIn("executor_local_workflow", contracts["coding_executor_handoff/v1"]["renderable_fields"])
        self.assertEqual(payload["executor_local_workflow_example"], binding)
        self.assertEqual(binding["status"], "unknown")
        self.assertFalse(binding["dispatchability"]["candidate_invocation_dispatchable"])
        self.assertEqual(live_handoff["codex_invocation"]["dispatch_text_template"], "{message}")
        serialized = json.dumps(payload["executor_local_workflow_example"], sort_keys=True)
        for forbidden_key in ("raw_prompt", "local_path", "skill_body", "execution_result"):
            self.assertNotIn(forbidden_key, serialized)

    def test_hermes_surface_shims_render_fixture_events(self) -> None:
        cases = (
            (
                "examples/discord-adapter-shim.py",
                "examples/wrapper-events/discord-safe-feature.json",
                "discord",
                "I want to safely add a feature to this repo",
            ),
            (
                "examples/slack-adapter-shim.py",
                "examples/wrapper-events/slack-risky-refactor.json",
                "slack",
                "risky refactor with review",
            ),
        )

        for script, fixture, source, raw_message in cases:
            with self.subTest(script=script):
                result = subprocess.run(
                    [sys.executable, script, fixture],
                    cwd=Path.cwd(),
                    text=True,
                    capture_output=True,
                    check=False,
                )

                self.assertEqual(result.stderr, "")
                self.assertEqual(result.returncode, 0)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["schema_version"], "wrapper_adapter_shim/v1")
                self.assertEqual(payload["source"], source)
                self.assertEqual(payload["redaction_policy"], "metadata_only")
                self.assertEqual(payload["response"]["kind"], "plan")
                self.assertTrue(payload["response"]["headline"])
                self.assertTrue(payload["response"]["headline"].startswith("[omh] "))
                self.assertEqual(payload["usage_trace"]["schema_version"], "omh_usage_trace/v1")
                self.assertEqual(payload["messenger_rendering"]["schema_version"], "omh_messenger_rendering/v1")
                self.assertIn("markdown_table", payload["messenger_rendering"]["avoid_blocks"])
                self.assertIn("not execution evidence", payload["response"]["claim_boundary"])
                self.assertIn("accept_plan", {action["id"] for action in payload["actions"]})
                self.assertIn("executor_result", payload["not_evidence_until_observed"])
                self.assertNotIn(raw_message, result.stdout)

    def test_messenger_command_preview_shims_render_open_omh_cards(self) -> None:
        cases = (
            (
                "examples/discord-adapter-shim.py",
                "examples/wrapper-events/discord-command-preview.json",
                "discord",
                "discord_message_components",
            ),
            (
                "examples/slack-adapter-shim.py",
                "examples/wrapper-events/slack-command-preview.json",
                "slack",
                "slack_blocks",
            ),
            (
                "examples/telegram-adapter-shim.py",
                "examples/wrapper-events/telegram-command-preview.json",
                "telegram",
                "telegram_inline_keyboard",
            ),
        )

        for script, fixture, source, component_kind in cases:
            with self.subTest(source=source):
                result = subprocess.run(
                    [sys.executable, script, fixture],
                    cwd=Path.cwd(),
                    text=True,
                    capture_output=True,
                    check=False,
                )

                self.assertEqual(result.stderr, "")
                self.assertEqual(result.returncode, 0)
                payload = json.loads(result.stdout)
                native_render = payload["native_render"]
                registration = payload["native_command_registration"]
                self.assertEqual(payload["schema_version"], "wrapper_adapter_shim/v1")
                self.assertEqual(payload["source"], source)
                self.assertEqual(payload["response"]["kind"], "command_preview")
                self.assertEqual(native_render["schema_version"], "omh_native_command_render/v1")
                self.assertEqual(native_render["render_kind"], "fallback_card")
                self.assertEqual(native_render["card"]["primary_action"]["label"], "Open omh")
                self.assertEqual(native_render["component"]["kind"], component_kind)
                self.assertEqual(registration["schema_version"], "omh_native_command_surface/v1")
                self.assertEqual(registration["preview_contract"]["only_top_level_suggestions"], ["omh"])
                self.assertIn("workflow selected", native_render["not_evidence"])

    def test_route_hint_golden_examples_match_live_contract_sources(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/route-hints.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], "route_hint_golden_examples/v1")

        for item in payload["examples"]:
            with self.subTest(item["scenario"]):
                event = json.loads(Path(item["fixture"]).read_text(encoding="utf-8"))
                message = extract_message_text(event)
                live = build_chat_route_hint_payload(
                    message,
                    source=item["source"],
                    source_metadata=extract_source_metadata(event),
                )
                expected = item["expected_response"]
                response = live["chat_response"]

                self.assertEqual(response["schema_version"], expected["schema_version"])
                self.assertEqual(response["kind"], expected["kind"])
                self.assertEqual(live["route_decision"].get("reason_code", ""), expected["reason_code"])
                self.assertEqual(live["route_hint"]["primary_workflow"], expected["primary_workflow"])
                self.assertEqual(response["state"]["next_action"], expected["next_action"])
                self.assertEqual(
                    live["generic_tool_checkpoint"]["schema_version"],
                    expected["generic_tool_checkpoint"],
                )
                self.assertIn("prep/status/learning", live["generic_tool_checkpoint"]["body"])
                self.assertEqual(response["messenger_rendering"]["schema_version"], expected["messenger_rendering"])
                self.assertEqual(
                    [action["id"] for action in response["actions"]],
                    expected["action_ids"],
                )
                self.assertEqual(
                    live["wrapper_contract"]["safe_to_render_without_shell_approval"],
                    expected["safe_to_render_without_shell_approval"],
                )
                self.assertIn("not workflow execution", live["claim_boundary"].lower())
                self.assertNotIn(message, json.dumps(live))

    def test_route_hint_shims_render_workflow_hint_cards(self) -> None:
        cases = (
            (
                "examples/discord-adapter-shim.py",
                "examples/wrapper-events/discord-route-hint-visual.json",
                "discord",
                "img-summary",
                "prepare_visual_prompt_card",
                "make an image explaining the cron feature",
            ),
            (
                "examples/slack-adapter-shim.py",
                "examples/wrapper-events/slack-route-hint-missed-route.json",
                "slack",
                "workflow-learning",
                "record_missed_route",
                "missed route: OMH was not used",
            ),
        )

        for script, fixture, source, workflow, next_action, raw_message in cases:
            with self.subTest(source=source):
                result = subprocess.run(
                    [sys.executable, script, "--route-hint", fixture],
                    cwd=Path.cwd(),
                    text=True,
                    capture_output=True,
                    check=False,
                )

                self.assertEqual(result.stderr, "")
                self.assertEqual(result.returncode, 0)
                payload = json.loads(result.stdout)
                action_ids = {action["id"] for action in payload["actions"]}

                self.assertEqual(payload["schema_version"], "wrapper_adapter_shim/v1")
                self.assertEqual(payload["source"], source)
                self.assertEqual(payload["mode"], "route_hint")
                self.assertEqual(payload["redaction_policy"], "metadata_only")
                self.assertEqual(payload["response"]["kind"], "workflow_route_hint")
                self.assertEqual(payload["route_hint"]["primary_workflow"], workflow)
                self.assertEqual(payload["generic_tool_checkpoint"]["schema_version"], "omh_generic_tool_checkpoint/v1")
                self.assertIn("prep/status/learning", payload["generic_tool_checkpoint"]["body"])
                self.assertEqual(payload["next_action"], next_action)
                self.assertEqual(payload["usage_trace"]["schema_version"], "omh_usage_trace/v1")
                self.assertEqual(payload["usage_trace"]["visible_prefix"], f"[omh] {workflow}")
                self.assertEqual(payload["messenger_rendering"]["schema_version"], "messenger_route_hint_rendering/v1")
                self.assertEqual(payload["wrapper_contract"]["schema_version"], "omh_route_hint_wrapper_contract/v1")
                self.assertTrue(payload["wrapper_contract"]["safe_to_render_without_shell_approval"])
                self.assertTrue(payload["wrapper_contract"]["does_not_require_plugin_load"])
                self.assertIsNone(payload["native_render"])
                self.assertIn("workflow_selection", payload["not_evidence_until_observed"])
                self.assertIn("workflow_execution", payload["not_evidence_until_observed"])
                self.assertEqual(action_ids, {"open_workflow", "route_for_me", "open_picker"})
                self.assertIn(f"Open {omh_skill_display_name(workflow)}", {action["label"] for action in payload["actions"]})
                self.assertNotIn(raw_message, result.stdout)

    def test_route_hint_shims_render_direct_answer_cards(self) -> None:
        cases = (
            ("examples/telegram-adapter-shim.py", "examples/wrapper-events/telegram-route-hint-thanks.json", "telegram", "thanks!"),
            (
                "examples/discord-adapter-shim.py",
                "examples/wrapper-events/discord-route-hint-blueprint-seed.json",
                "discord",
                "Morning briefing",
            ),
        )

        for script, fixture, source, raw_message in cases:
            with self.subTest(source=source):
                result = subprocess.run(
                    [sys.executable, script, "--route-hint", fixture],
                    cwd=Path.cwd(),
                    text=True,
                    capture_output=True,
                    check=False,
                )

                self.assertEqual(result.stderr, "")
                self.assertEqual(result.returncode, 0)
                payload = json.loads(result.stdout)

                self.assertEqual(payload["mode"], "route_hint")
                self.assertEqual(payload["response"]["kind"], "direct_answer_route_hint")
                self.assertEqual(payload["response"]["headline"], "[omh] no workflow needed.")
                self.assertEqual(payload["next_action"], "answer_directly")
                self.assertEqual(payload["actions"], [])
                self.assertIsNone(payload["messenger_rendering"]["primary_action"])
                self.assertEqual(payload["usage_trace"]["visible_prefix"], "[omh] route_hint")
                self.assertNotIn(raw_message, result.stdout)

    def test_plugin_interact_golden_examples_render_plugin_tool_sessions(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/plugin-interact.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], "plugin_interact_golden_examples/v1")

        for item in payload["examples"]:
            source = str(item["source"])
            fixture = str(item["fixture"])
            expected = item["expected_response"]
            script = f"examples/{source}-adapter-shim.py"
            event = json.loads(Path(fixture).read_text(encoding="utf-8"))
            raw_message = extract_message_text(event)

            with self.subTest(item["scenario"]):
                result = subprocess.run(
                    [sys.executable, script, "--plugin-interact", fixture],
                    cwd=Path.cwd(),
                    text=True,
                    capture_output=True,
                    check=False,
                )

                self.assertEqual(result.stderr, "")
                self.assertEqual(result.returncode, 0)
                rendered = json.loads(result.stdout)
                plugin = rendered["plugin_interact"]
                response = rendered["response"]
                action_ids = [action["id"] for action in rendered["actions"]]

                self.assertEqual(rendered["schema_version"], expected["schema_version"])
                self.assertEqual(rendered["source"], source)
                self.assertEqual(rendered["mode"], expected["mode"])
                self.assertEqual(rendered["redaction_policy"], "metadata_only")
                self.assertEqual(response["kind"], expected["response_kind"])
                self.assertEqual(response["phase"], expected["response_phase"])
                self.assertEqual(action_ids, expected["action_ids"])
                self.assertEqual(plugin["schema_version"], "omh_plugin_interact_render/v1")
                self.assertEqual(plugin["tool"], expected["tool"])
                self.assertEqual(plugin["source_backend"], "package_backend")
                self.assertEqual(plugin["wrapper_session_recorded"], expected["wrapper_session_recorded"])
                self.assertEqual(plugin["wrapper_session_status"], expected["wrapper_session_status"])
                self.assertEqual(plugin["record_provenance"]["producer"], expected["record_provenance"])
                self.assertEqual(plugin["record_provenance"]["schema_version"], "wrapper_session_provenance/v1")
                self.assertEqual(
                    plugin["plugin_host_observation"]["status"],
                    expected["plugin_observation_status"],
                )
                self.assertEqual(plugin["plugin_host_observation"]["event"], expected["plugin_observation_event"])
                self.assertEqual(plugin["deprecated_alias_of"], "omh_interact")
                self.assertEqual(plugin["example_runtime"]["state_scope"], expected["state_scope"])
                self.assertEqual(
                    plugin["example_runtime"]["real_user_state_mutated"],
                    expected["real_user_state_mutated"],
                )
                self.assertEqual(rendered["not_evidence_until_observed"], expected["not_evidence_until_observed"])
                self.assertTrue(plugin["claim_boundary"])
                self.assertIn("not executor dispatch", plugin["claim_boundary"])
                self.assertNotIn(raw_message, result.stdout)

    def test_telegram_status_ladder_golden_examples_cover_required_scenarios(self) -> None:
        payload = json.loads(Path("examples/wrapper-golden/telegram-status-ladder.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], "wrapper_golden_examples/v1")
        scenarios = {item["scenario"]: item for item in payload["scenarios"]}

        telegram_required = {
            "clarify_needed",
            "plan_presented",
            "deep_interview_blocked_plan",
            "handoff_prepared",
            "dispatched_executor_not_observed",
            "review_pending",
            "status_card_review_pending",
            "ci_pending",
            "ci_failed",
            "merge_ready",
            "merged",
            "contradictory_merge_ready_without_ci",
        }
        self.assertEqual(set(scenarios), telegram_required)

        for item in payload["scenarios"]:
            response = item["expected_response"]
            self.assertEqual(item["source"], "telegram")
            self.assertEqual(response["schema_version"], "chat_response/v1")
            self.assertTrue(item["claim_boundary"])
            self.assertTrue(item["observed_evidence"])
            self.assertTrue(item["not_evidence"])
            self.assertTrue(response["headline"])
            self.assertTrue(response["body"])
            self.assertIsInstance(response["action_ids"], list)
            self.assertNotIn("omh ", json.dumps(item).lower())
            self.assertNotIn("token", json.dumps(item).lower())

            rendering = item["expected_messenger_rendering"]
            self.assertEqual(rendering["schema_version"], "omh_messenger_rendering/v1")
            self.assertIn("markdown_table", rendering["avoid_blocks"])
            self.assertEqual(rendering["chunking"]["max_recommended_chars"], 1800)
            self.assertTrue(rendering["platform_hints"]["telegram"])

            if "expected_status_card" in item:
                card = item["expected_status_card"]
                self.assertEqual(card["schema_version"], "status_card/v1")
                self.assertIsInstance(card["steps"], list)
                self.assertTrue(all({"id", "state"} <= set(step) for step in card["steps"]))
            if "expected_deep_interview" in item:
                interview = item["expected_deep_interview"]
                self.assertEqual(interview["schema_version"], "deep_interview_contract/v1")
                self.assertTrue(interview["required"])
                self.assertEqual(interview["question_style"], "one_question")

    def test_telegram_hermes_surface_shims_render_fixture_events(self) -> None:
        cases = (
            (
                "examples/wrapper-events/telegram-safe-feature.json",
                "I want to safely add a feature to this repo",
            ),
            (
                "examples/wrapper-events/telegram-risky-refactor.json",
                "risky refactor with review",
            ),
        )

        for fixture, raw_message in cases:
            with self.subTest(fixture=fixture):
                result = subprocess.run(
                    [sys.executable, "examples/telegram-adapter-shim.py", fixture],
                    cwd=Path.cwd(),
                    text=True,
                    capture_output=True,
                    check=False,
                )

                self.assertEqual(result.stderr, "")
                self.assertEqual(result.returncode, 0)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["schema_version"], "wrapper_adapter_shim/v1")
                self.assertEqual(payload["source"], "telegram")
                self.assertEqual(payload["redaction_policy"], "metadata_only")
                self.assertEqual(payload["response"]["kind"], "plan")
                self.assertTrue(payload["response"]["headline"])
                self.assertTrue(payload["response"]["headline"].startswith("[omh] "))
                self.assertEqual(payload["usage_trace"]["schema_version"], "omh_usage_trace/v1")
                self.assertEqual(payload["messenger_rendering"]["schema_version"], "omh_messenger_rendering/v1")
                self.assertIn("markdown_table", payload["messenger_rendering"]["avoid_blocks"])
                self.assertIn("not execution evidence", payload["response"]["claim_boundary"])
                self.assertIn("accept_plan", {action["id"] for action in payload["actions"]})
                self.assertIn("executor_result", payload["not_evidence_until_observed"])
                self.assertNotIn(raw_message, result.stdout)

    def test_telegram_route_hint_shim_renders_workflow_hint_card(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "examples/telegram-adapter-shim.py",
                "--route-hint",
                "examples/wrapper-events/telegram-route-hint.json",
            ],
            cwd=Path.cwd(),
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        raw_message = "make an image explaining the cron feature"

        self.assertEqual(payload["schema_version"], "wrapper_adapter_shim/v1")
        self.assertEqual(payload["source"], "telegram")
        self.assertEqual(payload["mode"], "route_hint")
        self.assertEqual(payload["redaction_policy"], "metadata_only")
        self.assertEqual(payload["response"]["kind"], "workflow_route_hint")
        self.assertEqual(payload["route_hint"]["primary_workflow"], "img-summary")
        self.assertEqual(payload["messenger_rendering"]["schema_version"], "messenger_route_hint_rendering/v1")
        self.assertIn("workflow_execution", payload["not_evidence_until_observed"])
        self.assertNotIn(raw_message, result.stdout)

    def test_unmapped_source_fails_loudly_instead_of_silently_loading_discord_fixture(self) -> None:
        examples_dir = str(Path("examples").resolve())
        added_to_path = examples_dir not in sys.path
        if added_to_path:
            sys.path.insert(0, examples_dir)
        try:
            import wrapper_shim_common

            with self.assertRaises(ValueError):
                wrapper_shim_common._default_fixture("whatsapp")
            with self.assertRaises(ValueError):
                wrapper_shim_common._default_fixture("signal")
            with self.assertRaises(ValueError):
                wrapper_shim_common.run_shim("whatsapp", [])
        finally:
            if added_to_path:
                sys.path.remove(examples_dir)

    def test_messenger_rendering_chunking_guidance_covers_long_telegram_bodies(self) -> None:
        from omh.wrapper.contract import messenger_rendering_contract

        long_body = " ".join(["Progress update paragraph with several evidence-bearing clauses."] * 30)
        self.assertGreater(len(long_body), 1800)

        rendering = messenger_rendering_contract(
            visible_prefix="[omh] status",
            first_line="Status update",
            body=long_body,
            claim_boundary="Execution evidence only; not review or CI evidence.",
        )

        self.assertEqual(rendering["schema_version"], "omh_messenger_rendering/v1")
        self.assertEqual(
            rendering["platform_hints"]["telegram"],
            "Start the response with the visible prefix, keep sections short, avoid table layouts, and "
            "post body_text as plain text WITHOUT parse_mode; if you opt into MarkdownV2 you must escape "
            "every reserved character yourself.",
        )
        self.assertLess(rendering["chunking"]["max_recommended_chars"], len(long_body))
        self.assertIn("paragraphs", rendering["chunking"]["split_on"])

    def _source_harness_quality(self, item: dict[str, object]) -> dict[str, object]:
        source = item["source_payload"]
        if source == "coding_delegation/v1.harness_quality":
            payload = build_coding_delegation_payload("risky refactor", source="discord", executor_target="codex")
            return payload["harness_quality"]
        if source == "hermes_plan/v1.wrapper_contract.harness_quality":
            payload = build_hermes_plan_payload("implementation plan with review", source="discord")
            return payload["wrapper_contract"]["harness_quality"]
        if source == "workflow_catalog/v1.harnesses[].harness_quality":
            workflow_catalog = workflow_reference_payload()
            catalog_harnesses = {harness["name"]: harness["harness_quality"] for harness in workflow_catalog["harnesses"]}
            return catalog_harnesses[item["harness"]]
        self.fail(f"unsupported golden source payload: {source}")


if __name__ == "__main__":
    unittest.main()
