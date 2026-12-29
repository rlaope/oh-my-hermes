"""The route hint's opening-name and cue patterns compile once per process, and read what they read before.

`_opens_with_a_report_on_a_name`, `_starts_with_direct_workflow_alias`, `_starts_with_invocation_alias` and
`domain_signals._contains_cue_phrase` built a regex per name, alias or cue on every call. One turn builds more
distinct patterns than the `re` module's own cache holds (`re._MAXCACHE` is 512; a turn wrote 541 to 643), so each
turn evicted the previous turn's patterns and compiled them all again -- on a 19-character message as much as on a
26,000-character one, in the `pre_llm_call` hook that holds the GIL. These pin that each pattern is compiled once
per process, and that the cached pattern reads exactly what the per-call one read.
"""

from __future__ import annotations

import re
import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import awareness, domain_signals  # noqa: E402

LONG_RELAYED = (
    "[ASYNC DELEGATION BATCH COMPLETE]\n"
    + "결과: 노드가 끝났고 보고서와 PDF 링크, 데이터셋 후보를 정리했습니다. Résumé naïve café.\n" * 300
    + "이거 보고 다음 단계 정리해줘"
)

MESSAGES = (
    LONG_RELAYED,
    "make a pdf report deck from these notes",
    "find datasets and the paper link, then make slides",
    "영수증 이미지 OCR 해서 텍스트 추출해줘",
    "이 사진 설명해줘",
    "what is a pptx file?",
    "read this 300 page pdf contract and summarize it",
    "we don't need a market sizing, just fix the bug",
    "weekly ops review with customer feedback and release risks",
    "xmarket sizing and market sizingx and market-sizing",
    "market’s sizing for the board",
)

OPENINGS = (
    "ultrawork broke my build",
    "code-review 결과가 이상해",
    "use omh ulw-loop to refactor",
    "run dag ulw",
    "ulw로 해줘",
    "ultrawork",
    "ulw-nonexistent 돌려줘",
    "ulwork 해줘",
    "ulw_work status",
    "/ulw-work stop",
    "$ralplan what does this do?",
    "@code-review this",
    "./ultrawork now",
    "/ultrawork",
    "  ultrawork  ",
    "ultraworkflow status",
    "ultrawork-work now",
    "",
    "we need a market sizing",
)

CUES = ("market sizing", "finance analysis", "ocr", "data analysis", "pdf report", "weekly ops review")


def _per_call_report_on_a_name(name: str) -> re.Pattern[str]:
    """The pattern `_opens_with_a_report_on_a_name` built on every call before it was cached."""
    return re.compile(rf"^{re.escape(name)}(?=\s)")


def _per_call_direct_workflow_alias(alias: str) -> re.Pattern[str]:
    """The pattern `_starts_with_direct_workflow_alias` built on every call before it was cached."""
    return re.compile(rf"^(?P<verb>use\s+(?:omh\s+)?|run\s+)?{re.escape(alias)}(?:\b|$)(?!-)")


def _per_call_invocation_alias(alias: str) -> re.Pattern[str]:
    """The pattern `_starts_with_invocation_alias` built on every call before it was cached."""
    return re.compile(rf"^(?P<verb>use\s+(?:omh\s+)?|run\s+)?{re.escape(alias)}\b(?!-)")


def _per_call_bounded_cue(phrase: str) -> re.Pattern[str]:
    """The pattern `_contains_cue_phrase` built on every call before it was cached."""
    pattern = re.escape(phrase).replace(r"\ ", r"[\s_-]+")
    return re.compile(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])")


def _per_call_report_on_a_name_read(name: str, text: str) -> bool:
    """One name's answer, read through the pattern built per call."""
    match = _per_call_report_on_a_name(name).match(text)
    if match is None:
        return False
    return name.replace(" ", "-") != "dag-ulw" and awareness.about_the_skill(name, text[match.end() :])


def _same_match(got: re.Match[str] | None, want: re.Match[str] | None) -> bool:
    if got is None or want is None:
        return got is None and want is None
    return got.span() == want.span() and got.groups() == want.groups()


class NamePatternCompiledOnceTest(unittest.TestCase):
    def setUp(self) -> None:
        awareness._awareness_route_hint_cached.cache_clear()
        awareness._report_on_a_name_pattern.cache_clear()
        awareness._direct_workflow_alias_pattern.cache_clear()
        awareness._invocation_alias_pattern.cache_clear()

    def test_unrelated_openings_compile_no_name_or_alias_patterns(self) -> None:
        for message in (LONG_RELAYED, "fix the flaky test in tests/test_cli.py and open a PR",
                        "run tests and then use omh code-review on the patch"):
            awareness.awareness_route_hint(message)
        for pattern in (awareness._report_on_a_name_pattern, awareness._direct_workflow_alias_pattern,
                        awareness._invocation_alias_pattern):
            self.assertEqual(pattern.cache_info().misses, 0, pattern.__name__)

    def test_a_second_turn_builds_no_name_pattern_again(self) -> None:
        message = "code-review results are odd"
        awareness.awareness_route_hint(message)
        first = awareness._report_on_a_name_pattern.cache_info()
        self.assertEqual(first.misses, 1)
        awareness._awareness_route_hint_cached.cache_clear()
        awareness.awareness_route_hint(message)
        second = awareness._report_on_a_name_pattern.cache_info()
        self.assertEqual(second.misses, first.misses)
        self.assertGreater(second.hits, first.hits)

    def test_a_second_turn_builds_no_alias_pattern_again(self) -> None:
        awareness.awareness_route_hint("use omh ulw-loop to refactor this module")
        awareness.awareness_route_hint("run design-quality-gate now")
        first = (
            awareness._direct_workflow_alias_pattern.cache_info(),
            awareness._invocation_alias_pattern.cache_info(),
        )
        self.assertEqual((first[0].misses, first[1].misses), (1, 1))
        awareness._awareness_route_hint_cached.cache_clear()
        awareness.awareness_route_hint("use omh ulw-loop to refactor this module")
        awareness.awareness_route_hint("run design-quality-gate now")
        second = (
            awareness._direct_workflow_alias_pattern.cache_info(),
            awareness._invocation_alias_pattern.cache_info(),
        )
        self.assertEqual(second[0].misses, first[0].misses)
        self.assertEqual(second[1].misses, first[1].misses)
        self.assertGreater(second[0].hits, first[0].hits)
        self.assertGreater(second[1].hits, first[1].hits)

    def test_the_cached_name_pattern_reads_what_the_per_call_one_read(self) -> None:
        for name in awareness._workflow_names_a_message_may_open_with():
            for opening in OPENINGS:
                with self.subTest(name=name, opening=opening[:30]):
                    text = opening.strip()
                    self.assertTrue(
                        _same_match(
                            awareness._report_on_a_name_pattern(name).match(text),
                            _per_call_report_on_a_name(name).match(text),
                        )
                    )

    def test_the_cached_alias_patterns_read_what_the_per_call_ones_read(self) -> None:
        names = awareness._workflow_names_a_message_may_open_with()
        for alias in names:
            for opening in OPENINGS:
                with self.subTest(alias=alias, opening=opening[:30]):
                    self.assertTrue(
                        _same_match(
                            awareness._direct_workflow_alias_pattern(alias).match(opening),
                            _per_call_direct_workflow_alias(alias).match(opening),
                        )
                    )
                    self.assertTrue(
                        _same_match(
                            awareness._invocation_alias_pattern(alias).match(opening),
                            _per_call_invocation_alias(alias).match(opening),
                        )
                    )

    def test_the_sigil_pattern_reads_what_re_match_read(self) -> None:
        for opening in OPENINGS:
            with self.subTest(opening=opening[:30]):
                text = opening.strip()
                self.assertTrue(
                    _same_match(
                        awareness._SIGIL_INVOCATION_PATTERN.match(text),
                        re.match(r"^(?:\$|\./|/|@)([a-z0-9][a-z0-9_-]*)(?=\s)", text),
                    )
                )


class CuePatternCompiledOnceTest(unittest.TestCase):
    def test_missing_literal_skips_pattern_construction(self) -> None:
        domain_signals._bounded_cue_phrase_pattern.cache_clear()
        self.assertFalse(domain_signals._contains_cue_phrase(LONG_RELAYED, "market sizing"))
        self.assertEqual(domain_signals._bounded_cue_phrase_pattern.cache_info().misses, 0)

    def test_a_second_message_builds_no_cue_pattern_again(self) -> None:
        domain_signals._bounded_cue_phrase_pattern.cache_clear()
        message = "market sizing forecast"
        domain_signals.specialist_domain_route_signals(message)
        first = domain_signals._bounded_cue_phrase_pattern.cache_info()
        self.assertGreater(first.misses, 0)
        domain_signals._clause_tokens.cache_clear()
        domain_signals.specialist_domain_route_signals(message)
        second = domain_signals._bounded_cue_phrase_pattern.cache_info()
        self.assertEqual(second.misses, first.misses)
        self.assertGreater(second.hits, first.hits)

    def test_the_cached_cue_pattern_reads_what_the_per_call_one_read(self) -> None:
        for cue in CUES:
            phrase = domain_signals._fold_for_match(cue)
            if not re.fullmatch(r"[a-z0-9 '’]+", phrase):
                continue
            for message in MESSAGES:
                with self.subTest(cue=cue, message=message[:40]):
                    text = domain_signals._fold_for_match(message)
                    self.assertTrue(
                        _same_match(
                            domain_signals._bounded_cue_phrase_pattern(phrase).search(text),
                            _per_call_bounded_cue(phrase).search(text),
                        )
                    )

    def test_the_word_shape_reads_what_re_fullmatch_read(self) -> None:
        for cue in (*CUES, "résumé", "pdf 보고서", "ＡＢＣ", "market-sizing", "market’s sizing"):
            with self.subTest(cue=cue):
                phrase = domain_signals._fold_for_match(cue)
                self.assertEqual(
                    domain_signals._CUE_PHRASE_WORD_SHAPE.fullmatch(phrase) is not None,
                    re.fullmatch(r"[a-z0-9 '’]+", phrase) is not None,
                )


class OpeningReadsUnchangedTest(unittest.TestCase):
    def test_verb_spacing_aliases_and_boundaries_keep_their_meaning(self) -> None:
        for opening, workflow in (
            ("use \tomh\ncode-review this", "code-review"),
            ("run  code review this", "code-review"),
            ("use\tcode-review this", "code-review"),
            ("run\tomh-design-orchestration now", "frontend"),
            ("use omh \u00a0design-quality-gate now", "visual-qa"),
            ("use omh\tcode-review-bogus now", ""),
            ("please code review this", ""),
            ("code-review 이게 뭔가요", ""),
        ):
            with self.subTest(opening=opening):
                self.assertEqual(awareness._direct_workflow_prefix(opening), workflow)

    def test_the_opening_reads_answer_what_they_answered_before(self) -> None:
        for opening in OPENINGS:
            with self.subTest(opening=opening[:30]):
                text = opening.strip()
                self.assertEqual(
                    awareness._opens_with_a_report_on_a_name(text),
                    awareness.reports_or_asks_after_the_name(text)
                    or any(
                        _per_call_report_on_a_name_read(name, text)
                        for name in awareness._workflow_names_a_message_may_open_with()
                    ),
                )

    def test_the_cue_phrase_read_answers_what_it_answered_before(self) -> None:
        for cue in CUES:
            for message in MESSAGES:
                with self.subTest(cue=cue, message=message[:40]):
                    text = domain_signals._fold_for_match(message)
                    phrase = domain_signals._fold_for_match(cue)
                    if re.fullmatch(r"[a-z0-9 '’]+", phrase):
                        expected = _per_call_bounded_cue(phrase).search(text) is not None
                    else:
                        expected = (
                            phrase in text or domain_signals._compact(phrase) in domain_signals._compact(text)
                        )
                    self.assertEqual(domain_signals._contains_cue_phrase(message, cue), expected)


if __name__ == "__main__":
    unittest.main()
