from __future__ import annotations

from dataclasses import replace
import json
import unittest

from _cli_harness import run_cli
from omh.quality.routing_precision import build_routing_precision_demo, routing_precision_errors
from omh.routing import recommend as recommend_module
from omh.routing.localization import prepare_routing_text


class RoutingPrecisionTests(unittest.TestCase):
    def test_routing_precision_demo_checks_negative_controls(self) -> None:
        payload = build_routing_precision_demo(source="discord")

        self.assertEqual(payload["schema_version"], "routing_precision/v1")
        self.assertEqual(payload["source"], "discord")
        self.assertTrue(payload["summary"]["all_passing"])
        # The two reviewed pins for the routing corpus totals: these literals
        # and `expected=` in src/maintenance/drift.py. Every other count
        # assertion compares against this producer instead of a literal.
        self.assertEqual(payload["summary"]["case_count"], 1766)
        self.assertEqual(payload["summary"]["passing_count"], payload["summary"]["case_count"])
        self.assertEqual(payload["summary"]["negative_case_count"], payload["summary"]["case_count"])
        self.assertEqual(payload["summary"]["negative_passing_count"], payload["summary"]["case_count"])
        self.assertEqual(payload["summary"]["direct_answer_count"], 391)
        self.assertEqual(payload["summary"]["file_lookup_count"], 21)
        self.assertEqual(payload["summary"]["overroute_count"], 0)
        self.assertEqual(payload["summary"]["catalog_picker_count"], 0)
        self.assertEqual(payload["summary"]["generic_ack_count"], 0)
        self.assertEqual(payload["summary"]["intervention_case_count"], 1606)
        self.assertEqual(
            payload["summary"]["intervention_passing_count"], payload["summary"]["intervention_case_count"]
        )
        self.assertEqual(payload["summary"]["missed_intervention_count"], 0)
        self.assertEqual(payload["summary"]["intervention_generic_ack_count"], 0)
        self.assertEqual(
            payload["summary"]["total_case_count"],
            payload["summary"]["case_count"] + payload["summary"]["intervention_case_count"],
        )
        self.assertEqual(payload["summary"]["total_passing_count"], payload["summary"]["total_case_count"])
        self.assertEqual(routing_precision_errors(payload), [])
        self.assertIn("over-intervention and missed-intervention guards", payload["claim_boundary"])

        cases = {case["id"]: case for case in payload["cases"]}
        self.assertEqual(cases["repo-file-list"]["observed"]["next_action"], "answer_file_lookup")
        for case_id in (
            "general-python-help", "python-virtualenv-help", "soft-prefix-python-help", "paragraph-summary",
            "short-translation", "short-summary", "korean-sentence-translation", "korean-paragraph-summary",
            "short-thanks", "short-ok", "context-what-happened", "context-what-did-i-ask",
            "korean-error-troubleshooting", "korean-error-slang", "korean-log-review",
            "command-not-found-help", "spanish-thanks", "japanese-thanks", "spanish-concept", "french-concept",
            "japanese-concept", "chinese-concept", "hindi-thanks", "hindi-concept", "hindi-summary",
            "hindi-translation", "spanish-explanation", "japanese-summary", "spanish-translation",
            "localized-command-not-found", "python-loop-concept", "strategy-pattern-concept",
            "memory-leak-concept", "source-control-concept", "kubernetes-concept",
            "graphql-korean-explanation", "kubernetes-korean-concept", "korean-error-meaning",
            "korean-time-question-generic-noise", "quoted-sentence-translation-generic-noise",
            "regex-write-generic-noise", "exclamatory-thanks-direct", "owner-default-concept",
            "dependency-graph-concept", "markov-chain-models-work-concept",
        ):
            self.assertEqual(cases[case_id]["observed"]["next_action"], "answer_directly", case_id)
        for case in cases.values():
            self.assertFalse(case["observed"]["overrouted"])
            self.assertFalse(case["observed"]["catalog_picker_opened"])
            # Negative controls stay out of the way as a plain fallback.
            # `clarify` is accepted only for controls that expect the
            # clarification path (the unnamed-CLI paraphrase control), so a
            # fallback control drifting to clarify still fails here.
            if case["expected"]["next_action"] == "answer_clarification":
                self.assertIn(case["observed"]["route_action"], ("fallback", "clarify"))
            else:
                self.assertEqual(case["observed"]["route_action"], "fallback")
            self.assertEqual(case["observed"]["route_workflow"], "oh-my-hermes")

        interventions = {case["id"]: case for case in payload["intervention_cases"]}
        for case_id in (
            "context-canonical-explicit",
            "context-public-label-explicit",
            "context-fuzzy-project-language",
        ):
            with self.subTest(case_id=case_id):
                self.assertEqual(interventions[case_id]["observed"]["route_workflow"], "context")
                self.assertEqual(
                    interventions[case_id]["observed"]["next_action"],
                    "prepare_project_terms_context",
                )
        for case_id in (
            "project-glossary-definition-only",
            "project-glossary-say-instead-only",
            "project-glossary-localized-label-only",
            "project-glossary-distinct-from-only",
            "project-terms-file-lookup",
        ):
            with self.subTest(case_id=case_id):
                self.assertFalse(cases[case_id]["observed"]["overrouted"])
                self.assertNotEqual(cases[case_id]["observed"]["route_workflow"], "context")

        def check_intervention(case_id: str, **expected: str) -> None:
            observed = interventions[case_id]["observed"]
            for field, value in expected.items():
                self.assertEqual(observed[field], value, f"{case_id}.{field}")

        check_intervention("safe-feature-plan", route_workflow="ralplan")
        check_intervention("hindi-safe-feature-plan", route_workflow="ralplan")
        check_intervention(
            "korean-omh-response-slow", route_workflow="ops-observability-card",
            next_action="prepare_ops_observability_card",
        )
        check_intervention("korean-update-version-unchanged", route_workflow="doctor")
        check_intervention("korean-update-health-uncertain", route_workflow="doctor")
        check_intervention("korean-first-run-confusing", response_kind="quickstart")
        check_intervention("korean-agent-cannot-see-omh-context", next_action="record_missed_route")
        check_intervention("source-acquisition", route_workflow="source-finder")
        check_intervention("hindi-source-finder", route_workflow="source-finder")
        check_intervention("hindi-paper-learning", route_workflow="paper-learning")
        check_intervention("hindi-research", route_workflow="web-research")
        check_intervention("hindi-issue-to-pr", route_workflow="github-event-ops")
        check_intervention("korean-source-dataset-github", route_workflow="source-finder")
        check_intervention("visual-summary", route_workflow="img-summary")
        check_intervention(
            "korean-meeting-vertical-image-card", route_workflow="img-summary",
            next_action="prepare_visual_prompt_card",
        )
        check_intervention(
            "korean-photo-meeting-vertical-image-card", route_workflow="img-summary",
            next_action="prepare_visual_prompt_card",
        )
        check_intervention(
            "korean-pretty-meeting-image-card", route_workflow="img-summary",
            next_action="prepare_visual_prompt_card",
        )
        check_intervention(
            "korean-github-pr-reviewer-image-card", route_workflow="img-summary",
            next_action="prepare_visual_prompt_card",
        )
        check_intervention(
            "korean-release-announcement-card", route_workflow="img-summary",
            next_action="prepare_visual_prompt_card",
        )
        check_intervention(
            "korean-omh-loop-feature-image", route_workflow="img-summary", next_action="prepare_visual_prompt_card",
        )
        check_intervention(
            "korean-image-generator-connector-readiness", route_workflow="toolbelt-readiness",
            next_action="prepare_toolbelt_readiness",
        )
        check_intervention(
            "korean-hermes-coding-team-only", route_workflow="ultrawork", next_action="show_runtime_handoff",
        )
        check_intervention("feedback-triage", route_workflow="feedback-triage")
        check_intervention("catalog-picker", response_kind="skill_picker")
        check_intervention("omh-risky-refactor-context", response_kind="context_brief")
        check_intervention("exact-ops-review-capability", route_workflow="ops-review")
        check_intervention("exact-github-event-capability", route_workflow="github-event-ops")
        check_intervention("korean-pr-open-ci-failed", route_workflow="github-event-ops")
        check_intervention("exact-paper-learning-capability", route_workflow="paper-learning")
        check_intervention("short-korean-paper-learning", route_workflow="paper-learning")
        check_intervention(
            "korean-agent-status-slang", route_workflow="agent-ops-review", next_action="refresh_agent_ops_status",
        )
        check_intervention(
            "korean-agent-status-briefing", route_workflow="agent-ops-review",
            next_action="refresh_agent_ops_status",
        )
        check_intervention(
            "korean-agent-progress-question", route_workflow="agent-ops-review",
            next_action="refresh_agent_ops_status",
        )
        check_intervention(
            "english-agent-status-update", route_workflow="agent-ops-review",
            next_action="refresh_agent_ops_status",
        )
        check_intervention(
            "english-agent-current-work", route_workflow="agent-ops-review", next_action="refresh_agent_ops_status",
        )
        for case_id in (
            "korean-agent-status-now-slang",
            "korean-agent-status-doing-compact",
            "korean-agent-status-current-work",
            "korean-agent-status-work-report",
            "english-agent-current-work-now",
            "english-agent-going-on-rn",
        ):
            with self.subTest(case_id=case_id):
                self.assertEqual(interventions[case_id]["observed"]["route_workflow"], "agent-ops-review")
                self.assertEqual(interventions[case_id]["observed"]["next_action"], "refresh_agent_ops_status")
        for case_id in (
            "running-work-board-natural-request",
            "running-work-board-explicit-request",
            "running-work-board-models-request",
        ):
            with self.subTest(case_id=case_id):
                self.assertEqual(interventions[case_id]["observed"]["route_workflow"], "running-work-board")
                self.assertEqual(
                    interventions[case_id]["observed"]["next_action"],
                    "show_running_work_board",
                )
        check_intervention("loopable-project", route_workflow="loop")
        check_intervention("one-cycle-delivery", route_workflow="ultrawork")
        # Re-pinned by the dispatch-evidence gate: `parallel`, `integrate`, and
        # `then` lead by 1, so the route asked with ultrawork as its candidate.
        # Re-pinned again with dag-ulw (2026-10-21): the score is still weak,
        # but "parallel, then integrate" is the request's own phrase for parts
        # joined afterwards, so it dispatches dag-ulw.
        self.assertTrue(interventions["dependency-topology-parallel-then-integrate"]["passed"])
        check_intervention("dependency-topology-parallel-then-integrate", route_workflow="dag-ulw")
        check_intervention("owner-learning-ulw-delivery", next_action="choose_executor")
        check_intervention("scheduled-research-blueprint", route_workflow="automation-blueprint")
        check_intervention(
            "korean-morning-market-research", route_workflow="research-department",
            next_action="prepare_research_department_plan",
        )
        check_intervention(
            "korean-codex-start-current-task", route_workflow="executor-runtime-readiness",
            next_action="prepare_executor_runtime_readiness",
        )
        check_intervention(
            "claude-code-open-this-work-korean", route_workflow="executor-runtime-readiness",
            next_action="prepare_executor_runtime_readiness",
        )
        check_intervention(
            "hermes-direct-coding-owner-korean", route_workflow="executor-runtime-readiness",
            next_action="prepare_executor_runtime_readiness",
        )
        check_intervention("korean-memory-pile-cleanup", route_workflow="memory-sync", next_action="prepare_memory_sync")
        check_intervention(
            "korean-memory-stored-context", route_workflow="memory-sync", next_action="prepare_memory_sync",
        )
        check_intervention("korean-hermes-wrong-memory", route_workflow="memory-sync", next_action="prepare_memory_sync")
        check_intervention("workflow-learning", route_workflow="workflow-learning")
        check_intervention(
            "korean-workflow-trace-skill-improvement", route_workflow="workflow-learning",
            next_action="audit_learning_readiness",
        )
        check_intervention("korean-test-until-pass-coding", route_workflow="ultrawork", next_action="choose_executor")
        check_intervention(
            "korean-codex-current-activity-status", route_workflow="executor-runtime-readiness",
            next_action="prepare_executor_runtime_readiness",
        )
        check_intervention("korean-setup-output-improvement", route_workflow="ultrawork", next_action="choose_executor")
        check_intervention(
            "korean-hud-menubar-restart", route_workflow="agent-ops-review", next_action="show_agent_ops_review",
        )
        check_intervention(
            "korean-menubar-monitor-reopen", route_workflow="agent-ops-review", next_action="show_agent_ops_review",
        )
        check_intervention("korean-wrong-memory-review", route_workflow="memory-sync", next_action="prepare_memory_sync")
        check_intervention("korean-stored-profile-fix", route_workflow="memory-sync", next_action="prepare_memory_sync")
        check_intervention(
            "korean-explicit-codex-delegation-bugfix", route_workflow="executor-runtime-readiness",
            next_action="prepare_executor_runtime_readiness",
        )
        check_intervention("korean-keep-running-until-done", route_workflow="loop", next_action="ask_goal_boundary")
        check_intervention(
            "korean-idea-to-service-deploy", route_workflow="idea-to-deploy",
            next_action="present_app_delivery_loop",
        )
        check_intervention(
            "korean-agents-idle-status-freeform", route_workflow="agent-ops-review",
            next_action="refresh_agent_ops_status",
        )
        check_intervention(
            "english-anything-still-running-status", route_workflow="agent-ops-review",
            next_action="refresh_agent_ops_status",
        )
        check_intervention(
            "korean-update-broken-install-check", route_workflow="doctor", next_action="run_local_operator_check",
        )
        for case in interventions.values():
            self.assertTrue(case["passed"])
            self.assertNotEqual(case["observed"]["response_kind"], "ack")

    def test_apple_style_library_normalization_requires_exact_tokens(self) -> None:
        named = prepare_routing_text("Create an Apple-style product page with GSAP scroll motion.")
        self.assertIn("apple product visual", named.scoring_text)

        for query in (
            "Create an Apple-style product page with notgsap123 scroll motion.",
            "Create an Apple-style product page with xgsap scroll motion.",
            "Create an Apple-style product page with gsap123 scroll motion.",
        ):
            self.assertNotIn("apple product visual", prepare_routing_text(query).scoring_text)

    def test_memory_refusal_and_korean_curation_routes_stay_precise(self) -> None:
        refusal = recommend_module.recommend_skills("do not save this token", limit=1)[0]
        curation = recommend_module.recommend_skills("기억 정리", limit=1)[0]

        self.assertEqual(refusal["skill"], "memory-new")
        self.assertIn("refuse secrets", refusal["wrapper_guidance"])
        self.assertEqual(curation["skill"], "memory-sync")
        self.assertIn("Korean routes", curation["wrapper_guidance"])

    def test_running_work_board_requires_complete_english_trigger_phrases(self) -> None:
        recommendations = recommend_module.recommend_skills("explain how markov chain models work", limit=10)

        board = next(item for item in recommendations if item["skill"] == "running-work-board")
        self.assertLess(board["score"], 8)
        self.assertNotIn("trigger:models", board["matched"])
        self.assertNotIn("trigger:work", board["matched"])

    def test_routing_precision_cli_outputs_summary_and_json(self) -> None:
        status, stdout, stderr = run_cli(["demo", "routing-precision", "--summary"], output_json=False)

        self.assertEqual(status, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertIn("OMH routing precision", stdout)
        summary = build_routing_precision_demo(source="discord")["summary"]
        negatives, interventions = summary["case_count"], summary["intervention_case_count"]
        self.assertIn(f"{negatives}/{negatives} negative-control cases passing", stdout)
        self.assertIn(f"Interventions: {interventions}/{interventions} expected workflow cases passing", stdout)
        self.assertIn("overroutes: 0", stdout)
        self.assertIn("catalog pickers: 0", stdout)
        self.assertIn("generic ack: 0", stdout)
        self.assertIn("missed interventions: 0", stdout)
        self.assertIn(
            "Repo file lookup stays direct: ok; "
            "route=fallback -> answering as a file or text lookup",
            stdout,
        )
        self.assertIn(
            "Korean short status slang opens agent ops review: ok; "
            "agent-ops-review -> refreshing agent operations status",
            stdout,
        )
        self.assertNotIn("(`answer_file_lookup`)", stdout)
        self.assertNotIn("(`refresh_agent_ops_status`)", stdout)

        status, stdout, stderr = run_cli(["demo", "routing-precision", "--json"], output_json=False)

        self.assertEqual(status, 0, stderr)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        self.assertEqual(payload["schema_version"], "routing_precision/v1")
        self.assertTrue(payload["summary"]["all_passing"])
        self.assertEqual(payload["summary"]["missed_intervention_count"], 0)


class TrivialMessageGuardTests(unittest.TestCase):
    """A message with no routable content never reaches trigger scoring.

    Observed live on Slack, mid document-harness conversation: the user sent
    the bot a bare "?" and got an OMH catalog menu back, and "뭐" alone
    DISPATCHED agent-ops-review at score 18. Multi-word Korean triggers
    decompose into single-syllable scorer tokens, and the pre-existing
    direct-answer guard applied only at candidate_score <= 4 -- so the noise
    it exists to stop was exactly what disarmed it. The guard now runs before
    any scoring.
    """

    TRIVIAL = ("?", "??", "@mikument-harness?", "뭐", "응?", "그래서?", "네", "ok", "왜?", "뭐지?")

    def test_trivial_messages_fall_back_to_a_direct_answer(self) -> None:
        from omh.routing.chat import DIRECT_ANSWER_REASON, route_chat_message

        for message in self.TRIVIAL:
            with self.subTest(message=message):
                route = route_chat_message(message, source="slack")
                self.assertEqual(route["action"], "fallback")
                self.assertEqual(route["reason"], DIRECT_ANSWER_REASON)

    def test_a_bare_syllable_never_dispatches_a_workflow(self) -> None:
        # The exact live failure: one syllable, high-confidence dispatch.
        from omh.routing.chat import route_chat_message

        route = route_chat_message("뭐", source="slack")
        self.assertNotEqual(route["action"], "dispatch")
        self.assertNotEqual(route["selected_skill"], "agent-ops-review")

    def test_named_skills_stay_routable_as_one_word_messages(self) -> None:
        # `explicit_skill_invocation` knows every name and alias, and a named
        # skill is the one legitimate one-word message.
        from omh.routing.chat import DIRECT_ANSWER_REASON, route_chat_message

        for message, expected in (("wiki", "wiki"), ("/wiki", "wiki"), ("ask", "ask"), ("team", "ultrawork")):
            with self.subTest(message=message):
                route = route_chat_message(message, source="slack")
                self.assertEqual(route["action"], "dispatch")
                self.assertEqual(route["selected_skill"], expected)
                self.assertNotEqual(route["reason"], DIRECT_ANSWER_REASON)

    def test_short_imperatives_and_real_requests_keep_routing(self) -> None:
        # An imperative does not end in a question mark; a spaced request has
        # content. Neither belongs to this guard.
        from omh.routing.chat import DIRECT_ANSWER_REASON, route_chat_message

        for message in ("리뷰해", "배포해줘", "상태 보여줘", "왜 빌드가 깨졌어", "이거 기억해둬", "omh doctor"):
            with self.subTest(message=message):
                route = route_chat_message(message, source="slack")
                self.assertNotEqual(route["reason"], DIRECT_ANSWER_REASON)

    def test_github_issue_filing_requires_context_for_generic_english(self) -> None:
        # Given: generic issue wording outside GitHub
        from omh.routing.chat import route_chat_message

        # When: landlord and payroll requests are routed
        for message in ("file an issue about my landlord", "open an issue for payroll"):
            with self.subTest(message=message):
                route = route_chat_message(message, source="discord")
                # Then: ordinary issue language never enters the GitHub filing lane
                self.assertNotEqual(route["selected_skill"], "github-issue-intake")

    def test_github_issue_filing_keeps_explicit_and_korean_requests(self) -> None:
        # Given: explicit workflow, filing, and Korean GitHub requests
        from omh.routing.chat import route_chat_message

        # When/Then: each identifies the bounded intake lane
        for message in (
            "github-issue-intake: setup crashes",
            "file this as an issue: setup crashes",
            "이 버그를 깃허브 이슈로 올려줘",
        ):
            with self.subTest(message=message):
                self.assertEqual(route_chat_message(message, source="discord")["selected_skill"], "github-issue-intake")

    def test_cjk_pack_phrases_reach_their_skill_one_tier_below_english(self) -> None:
        # Given: the corpus can now assert a tier, not only an action
        payload = build_routing_precision_demo(source="discord")
        interventions = {case["id"]: case for case in payload["intervention_cases"]}

        # When/Then: a pack phrase inside a ja or zh sentence keeps its skill as
        # a named candidate but reaches it at medium, where English dispatches
        # at high. This is the recorded #1607 decision, not an aspiration: the
        # cases pass today and a scoring change has to move them on purpose.
        for case_id in (
            "japanese-pack-phrase-in-sentence-clarifies",
            "chinese-pack-phrase-in-sentence-clarifies",
        ):
            with self.subTest(case_id=case_id):
                case = interventions[case_id]
                self.assertTrue(case["passed"])
                self.assertEqual(case["observed"]["route_action"], "clarify")
                self.assertEqual(case["observed"]["route_confidence"], "medium")
                self.assertEqual(case["observed"]["route_workflow"], "oh-my-hermes")
                self.assertEqual(case["expected"]["confidence"], "medium")
        english = interventions["keep-monitoring-opens-automation-blueprint"]["observed"]
        self.assertEqual(english["route_action"], "dispatch")
        self.assertEqual(english["route_confidence"], "high")
        self.assertEqual(english["route_workflow"], "automation-blueprint")

        # And: the same zh phrase crosses the tier on segmentation alone --
        # bare it dispatches, inside a question it clarifies.
        bare = interventions["chinese-bare-pack-phrase-dispatches"]["observed"]
        embedded = interventions["chinese-pack-phrase-in-question-clarifies"]["observed"]
        self.assertEqual((bare["route_action"], bare["route_confidence"]), ("dispatch", "high"))
        self.assertEqual(
            (embedded["route_action"], embedded["route_confidence"]), ("clarify", "medium")
        )
        self.assertEqual(embedded["route_workflow"], "oh-my-hermes")

        # And: the tier assertion can fail the thing it names. Without this the
        # pinned tier would be a payload field nothing checks, which is the
        # shape of guard this repository keeps finding.
        from omh.quality.routing_precision import (
            ROUTING_INTERVENTION_CASES,
            _evaluate_intervention_case,
        )

        pinned = next(
            case
            for case in ROUTING_INTERVENTION_CASES
            if case.id == "japanese-pack-phrase-in-sentence-clarifies"
        )
        mispinned = _evaluate_intervention_case(
            replace(pinned, expected_confidence="high"), source="discord"
        )
        self.assertFalse(mispinned["passed"])
        self.assertIn("expected confidence high, observed medium", mispinned["issues"])


if __name__ == "__main__":
    unittest.main()
