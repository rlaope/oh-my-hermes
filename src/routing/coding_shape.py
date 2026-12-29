"""Shared intent check for candidate selection and planning."""

import re


def is_coding_shaped_task(task: str) -> bool:
    lowered = task.lower()
    return bool(
        re.search(
            r"\b(code|coding|implement|implementation|fix|fixed|fixes|debug|debugging|test|tests|testing|refactor|refactoring|bug)\b",
            lowered,
        )
        or re.search(
            r"\b(add|change|modify)\s+(?:a\s+)?(?:new\s+)?(feature|code|test|tests|endpoint|api|command|cli|workflow|harness|module|function)\b",
            lowered,
        )
        or any(
            term in lowered
            for term in (
                "구현",
                "수정",
                "추가",
                "변경",
                "고쳐",
                "만들",
                "결제 실패",
                "버그",
                "장애",
                "재현",
                "리팩터링",
                "리팩토링",
                "기능 요청",
                "구현 handoff",
            )
        )
    )
