"""Per-turn concept questions must not admit workflow preparation (base 1332acf7e)."""
from __future__ import annotations

import unittest

from omh.plugin_bundle.omh.awareness import awareness_route_hint
from omh.plugin_bundle.omh.skill_shortlist import skill_candidates_for_turn
from omh.plugin_bundle.omh.plain_question_cues import definition_question


WORK_REQUESTS = (
    "Explain threat modeling and write a mitigation plan",
    "Explain the design system and create a component inventory",
    "Explain the trust boundary and review the authentication code",
    "Explain the incident commander role and draft an incident report",
    "Explain the war room protocol and prepare a response checklist",
    "Define the design system and implement the missing buttons",
    "Explain the difference between threat models and audit this API",
    "What is broken in this PR and how should we fix it?",
    "Describe the meaning of this stack trace and patch the crash",
    "Explain this paper and write a detailed reading guide",
    "이 논문 설명하고 한계 분석해줘",
    "이 논문 실험 결과 분석해줘",
    "이 PR 설명하고 위험 분석해줘",
    "이 코드 설명하고 오류 수정해줘",
    "이 논문 요약하고 후속 실험 계획 작성해줘",
    "이 PR CI 실패 원인 분석해줘",
    "이 논문과 첨부 PDF 차이 분석해줘",
    "이 논문 설명하고 비교 표 작성해줘",
    "이 PR 리뷰하고 개선안 만들어줘",
    "이 코드의 trust boundary 설명하고 보안 분석해줘",
)


BASE_WORK_HINTS = (
    ('application-threat-model', 'paper-learning'),
    ('frontend', 'paper-learning'),
    ('application-threat-model', 'paper-learning'),
    ('live-incident-response', 'paper-learning'),
    ('live-incident-response', 'paper-learning'),
    ('frontend', 'ulw-work'),
    ('application-threat-model', 'paper-learning'),
    ('ulw-work',),
    (),
    ('paper-learning',),
    ('paper-learning',),
    ('ulw-research',),
    ('ulw-work',),
    (),
    ('ulw-research',),
    ('build-failure-triage', 'ulw-work'),
    ('paper-learning', 'ulw-research'),
    ('paper-learning',),
    ('ulw-work',),
    ('application-threat-model',),
)


class HintNegativeAdmissionTest(unittest.TestCase):
    def test_definition_and_comparison_openers_are_not_tasks(self) -> None:
        for message in (
            "Define a design system",
            "Explain the difference between threat modeling and risk analysis",
            "Describe the meaning of a trust boundary",
            "디자인 시스템이 뭐야?",
            "보안 위협 모델 차이 설명해줘",
        ):
            with self.subTest(message=message):
                payload = awareness_route_hint(message)
                self.assertEqual(payload["hints"], [])
                self.assertEqual(skill_candidates_for_turn(message, route_hint_payload=payload), ())

    def test_task_openers_remain_work(self) -> None:
        for message, expected in zip(WORK_REQUESTS, BASE_WORK_HINTS, strict=True):
            with self.subTest(message=message):
                self.assertFalse(definition_question(message))
                self.assertEqual(tuple(h["workflow"] for h in awareness_route_hint(message)["hints"]), expected)

    def test_live_status_and_intentional_token_hints_survive(self) -> None:
        for message, workflow in (
            ("what's the current stock price of AAPL", "live-info-operator"),
            ("what is the weather forecast for Seoul tomorrow", "live-info-operator"),
            ("what time in tokyo", "live-info-operator"),
            ("what is going on rn", "agent-ops-review"),
            ("what is the coding handoff status?", "ulw-work"),
            ("what are you doing now", "agent-ops-review"),
            ("현재 작업 뭐야", "agent-ops-review"),
            ("지라 이슈가 나한테 배정되면 알려줘", "feedback-triage"),
            ("how long does it take to become a doctor", "doctor"),
        ):
            with self.subTest(message=message):
                self.assertFalse(definition_question(message))
                workflows = [h["workflow"] for h in awareness_route_hint(message)["hints"]]
                self.assertIn(workflow, workflows)

    def test_parent_probe_keeps_live_work_and_qualified_definition(self) -> None:
        # Base 1332acf7e carries these workflows. A noun-like remainder after
        # "what is" can still ask about work, and a qualified "define" can be design.
        for message, workflow in (
            ("What is next for code review?", "ulw-work"),
            ("What is pending in CI?", "ulw-work"),
            ("What is the deadline for code review?", "ulw-work"),
            ("What is the latest release of Claude Code?", "ulw-work"),
            ("Define a design system for the checkout page", "frontend"),
        ):
            with self.subTest(message=message):
                self.assertFalse(definition_question(message))
                self.assertIn(workflow, [h["workflow"] for h in awareness_route_hint(message)["hints"]])

    def test_independent_review_preserves_actual_work_and_live_values(self) -> None:
        for message, workflow in (
            ("What is failing in the CI pipeline?", "ulw-work"),
            ("What is the CI pipeline outcome?", "ulw-work"),
            ("What is the CI pipeline output?", "ulw-work"),
            ("What is queued for code review?", "ulw-work"),
            ("What is overdue in code review?", "ulw-work"),
            ("What is the USD KRW exchange rate?", "live-info-operator"),
            ("현재 환율은 뭐야?", "live-info-operator"),
            ("What is this application's trust boundary?", "application-threat-model"),
            ("What is the design system for this checkout application?", "frontend"),
            ("Define the design system for this appointment dashboard", "frontend"),
            ("첨부한 코드의 trust boundary가 뭐야?", "application-threat-model"),
            ("내코드의 trust boundary가 뭐야?", "application-threat-model"),
            ("진행중인 CI 파이프라인은 뭐야?", "ulw-work"),
        ):
            with self.subTest(message=message):
                self.assertFalse(definition_question(message))
                self.assertIn(workflow, [h["workflow"] for h in awareness_route_hint(message)["hints"]])
        for message in (
            "첨부한 서버 코드의 배포 파이프라인은 뭐예요?",
            "내코드의 배포 파이프라인은 뭔가요?",
            "진행중인 CI 파이프라인은 뭐야?",
        ):
            with self.subTest(message=message):
                candidates = skill_candidates_for_turn(message)
                self.assertIn("omh-build-failure-triage", [name for name, _ in candidates])

    def test_indefinite_article_does_not_make_a_state_query_a_definition(self) -> None:
        for message, workflow in (
            ("What is a CI worker waiting for when the release stalls?", "ulw-work"),
            ("What is a CI runner reporting about the failed deployment?", "ulw-work"),
            ("What is a code review missing before the payment release?", "ulw-work"),
            ("What is a code review using as the acceptance criterion for checkout?", "ulw-work"),
            ("What is an incident commander saying in the active outage war room?", "live-incident-response"),
            ("What is an exchange rate for USD KRW at market close?", "live-info-operator"),
        ):
            with self.subTest(message=message):
                self.assertFalse(definition_question(message))
                self.assertIn(workflow, [h["workflow"] for h in awareness_route_hint(message)["hints"]])

    def test_bare_named_concepts_are_not_setup_or_delivery_requests(self) -> None:
        for message in (
            "claude code가 뭐야",
            "codex가 뭐야",
            "CI가 뭐야?",
            "What is CI?",
            "What is a code review?",
            "Explain what a cron job does.",
        ):
            with self.subTest(message=message):
                payload = awareness_route_hint(message)
                self.assertEqual(payload["hints"], [])
                self.assertEqual(skill_candidates_for_turn(message, route_hint_payload=payload), ())

    def test_concept_phrase_is_not_workflow_intent(self) -> None:
        # Base selects specialist preparation even though plain_question is already true.
        for message in (
            "what is threat modeling?",
            "explain what a stride analysis is",
            "what is a trust boundary in domain-driven design?",
            "what does an incident commander do during a wildfire?",
            "what is a war room in project management?",
            "what is a design system?",
            "what is media input on an old VCR",
            "what is an empty catch in baseball",
        ):
            with self.subTest(message=message):
                payload = awareness_route_hint(message)
                self.assertEqual(payload["hints"], [])
                self.assertEqual(skill_candidates_for_turn(message, route_hint_payload=payload), ())
