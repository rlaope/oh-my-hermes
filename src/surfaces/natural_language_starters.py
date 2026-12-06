from __future__ import annotations

from ..commands.language import normalize_language
from ..quality.common_request_cases import COMMON_REQUEST_COVERAGE_CASES, CommonRequestCoverageCase

_KOREAN_STARTER_LABELS: dict[str, str] = {
    "feedback-triage": "제품 피드백 분류",
    "release-readiness-review": "릴리즈 준비 점검",
    "paper-learning": "논문 PDF 해설",
    "materials-package": "스프레드시트→PDF 패키지",
    "korean-screenshot-text-extraction": "스크린샷 텍스트 추출",
    "automation-blueprint": "정기 운영 자동화",
    "rules-distill": "규칙 후보 정리",
    "browser-operator": "브라우저 상태 확인",
    "file-lookup": "파일 조회",
}


def _is_korean_text(text: str) -> bool:
    return any("\uac00" <= ch <= "\ud7a3" for ch in text)


def natural_language_starters(language: str | None = None) -> list[dict[str, str]]:
    """Project one verified plain-language request from each covered family."""
    resolved = normalize_language(language) if language is not None else None
    selected: dict[str, CommonRequestCoverageCase] = {}
    if resolved is None:
        for case in COMMON_REQUEST_COVERAGE_CASES:
            selected.setdefault(case.family, case)
    else:
        want_korean = resolved == "ko"
        for case in COMMON_REQUEST_COVERAGE_CASES:
            if case.family in selected:
                continue
            is_korean = _is_korean_text(case.message)
            if is_korean == want_korean:
                selected[case.family] = case
        for case in COMMON_REQUEST_COVERAGE_CASES:
            selected.setdefault(case.family, case)
    return [_starter_payload(case, language=resolved) for case in selected.values()]


def _starter_payload(case: CommonRequestCoverageCase, *, language: str | None = None) -> dict[str, str]:
    label = _KOREAN_STARTER_LABELS.get(case.id, case.title) if language == "ko" else case.title
    return {
        "id": case.id,
        "family": case.family,
        "label": label,
        "prompt": case.message,
        "expected_route_action": case.expected_route_action,
        "expected_workflow": case.expected_workflow,
        "expected_kind": case.expected_kind,
        "next_action": case.expected_next_action,
        "selection_basis": "common_request_coverage",
        "claim_boundary": (
            "A starter is a local routing example, not evidence that Hermes, a connector, "
            "or a coding executor completed work."
        ),
    }
