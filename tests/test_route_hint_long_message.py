"""A long message is read once per route hint, not once per rule or cue.

`awareness._rule_suppressed_by_context` ran its message-level checks (office material, long document, media
extraction, ...) again for each of about 130 rules, and `domain_signals` folded and tokenized the whole message again
for each of about 190 cues. Neither depends on the rule or the cue, so a long relayed message (a subagent result, a
pasted log) took up to a second in the `pre_llm_call` hook, which holds the GIL and stalls the gateway. These pin
that the message-level reads happen once per hint, and that reading them once changes no decision.
"""

from __future__ import annotations

import time
import unittest
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import awareness, domain_signals  # noqa: E402
from omh.routing import policy  # noqa: E402
from omh.routing.chat import route_chat_message  # noqa: E402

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
    "make a thumbnail image card for the release",
    "we don't need a market sizing, just fix the bug",
    "weekly ops review with customer feedback and release risks",
)


class ContextFactsOncePerHintTest(unittest.TestCase):
    def setUp(self) -> None:
        awareness._awareness_route_hint_cached.cache_clear()

    def test_the_message_level_checks_run_once_per_hint(self) -> None:
        with mock.patch.object(
            awareness, "_context_suppression_facts", wraps=awareness._context_suppression_facts
        ) as facts:
            awareness.awareness_route_hint(LONG_RELAYED)
        self.assertEqual(facts.call_count, 1)

    def test_facts_read_once_give_every_rule_the_same_answer(self) -> None:
        for message in MESSAGES:
            text = message.casefold()
            facts = awareness._context_suppression_facts(text)
            for rule in awareness._ROUTE_HINT_RULES:
                for shielded in (False, True):
                    with self.subTest(message=message[:40], rule=rule["id"], shielded=shielded):
                        self.assertEqual(
                            awareness._rule_suppressed_by_context(rule, text, shielded=shielded, raw=message),
                            awareness._rule_suppressed_by_context(
                                rule, text, shielded=shielded, raw=message, facts=facts
                            ),
                        )


    def test_the_suppressed_rules_are_the_ones_read_per_rule_gave(self) -> None:
        # Taken from the per-rule reading on main (a5ee635a7) before the facts moved out.
        expected = {
            "make a pdf report deck from these notes": {
                "data_analysis", "long_document_reading", "paper_learning", "source_finder", "source_finder_candidates",
            },
            "find datasets and the paper link, then make slides": {
                "content_operator", "long_document_reading", "paper_learning", "source_research",
            },
            "영수증 이미지 OCR 해서 텍스트 추출해줘": {
                "content_operator", "github_event_ops_delivery", "long_document_reading", "loopability_goal",
                "visual_qa_gate", "visual_summary",
            },
            "read this 300 page pdf contract and summarize it": {
                "materials_package", "paper_learning", "workspace_file_operator",
            },
            "make a thumbnail image card for the release": {
                "content_operator", "github_event_ops_delivery", "loopability_goal", "media_input_operator",
            },
            "what is a pptx file?": set(),
        }
        for message, suppressed in expected.items():
            text = message.casefold()
            facts = awareness._context_suppression_facts(text)
            got = {
                str(rule["id"])
                for rule in awareness._ROUTE_HINT_RULES
                if awareness._rule_suppressed_by_context(rule, text, raw=message, facts=facts)
            } - {"data_share_review", "show_reel_production"}
            with self.subTest(message=message):
                self.assertEqual(got, suppressed)


class DomainCueMessageReadOnceTest(unittest.TestCase):
    def test_clauses_are_tokenized_once_per_message(self) -> None:
        # Two cues that both match, so the clause read is reached twice for one message.
        message = LONG_RELAYED + "\nthen run a finance analysis of the budget variance"
        domain_signals._clause_tokens.cache_clear()
        with mock.patch.object(
            domain_signals, "_CLAUSE_SEPARATOR_PATTERN", wraps=domain_signals._CLAUSE_SEPARATOR_PATTERN
        ) as separator:
            signals = domain_signals.specialist_domain_route_signals(message)
        self.assertIn("finance-analysis", [signal.skill for signal in signals])
        separator.split.assert_called_once()
        self.assertEqual(domain_signals._clause_tokens.cache_info().currsize, 0)

    def test_the_cached_fold_matches_the_uncached_one(self) -> None:
        uncached = domain_signals._fold_for_match.__wrapped__
        for value in (*MESSAGES, "ＡＢＣ", "Ångström", "ｐｄｆ 보고서"):
            with self.subTest(value=value[:40]):
                self.assertEqual(domain_signals._fold_for_match(value), uncached(value))

    def test_negated_cues_still_read_per_clause(self) -> None:
        # The clause split is shared now; a negation must still only cover its own clause.
        self.assertFalse(
            domain_signals._contains_positive_cue_phrase("we don't need a market sizing", "market sizing")
        )
        self.assertTrue(
            domain_signals._contains_positive_cue_phrase(
                "no bug fix today. we need a market sizing", "market sizing"
            )
        )


class RepeatedCharacters(unittest.TestCase):
    def test_a_long_run_of_one_character_is_read_in_one_pass(self) -> None:
        # a pattern that tries each place of a run took 15 seconds and more on these; one pass takes a tenth of one
        for run in (" ", "\n", "\t", ",", ".", "。", "!", ":", "<", "(", "ㅋ", ". "):
            for message in ("x{}y", "영상 {} 만들어줘", "dag ulw로 결제 모듈{}고쳐줘", "dag ulw fix the bug{}and tell me about the results"):
                with self.subTest(run=run, message=message):
                    began = time.perf_counter()
                    awareness.awareness_route_hint_context(message.format(run * (60_000 // len(run))))
                    self.assertLess(time.perf_counter() - began, 5)

    def test_a_long_gap_changes_no_answer(self) -> None:
        for message in ("dag ulw fix the bug and tell me about the results", "dag ulw로 결제 모듈 고쳐줘", "결제 모듈 고쳐줘 ㅎㅎ"):
            head, tail = message.rsplit(" ", 1)
            short, long = (awareness.awareness_route_hint_context(f"{head}{gap}{tail}") for gap in ("  ", " " * 400))
            self.assertEqual(short, long)
            # with line breaks: the longest gap that is left as it is, and one character more
            for kept, folded in (("\n" + " " * 7, "\n" + " " * 8), ("\n" * 8, "\n" * 9)):
                with self.subTest(message=message, gap=folded):
                    self.assertEqual(*(awareness.awareness_route_hint_context(f"{head}{gap}{tail}") for gap in (kept, folded)))

    def test_the_router_reads_a_long_run_in_one_pass(self) -> None:
        # tried as a file path from each of its dots or hyphens, the run took more than 20 seconds; one pass takes about one
        for run in (".", "-", "...", ".-"):
            with self.subTest(run=run):
                began = time.perf_counter()
                route_chat_message("fix the login bug" + run * (150_000 // len(run)) + "x")
                self.assertLess(time.perf_counter() - began, 8)

    def test_only_paths_are_left_out_of_a_message(self) -> None:
        for message, left in (
            ("see src/memory/store.py now", "see   now"), ("files under context/", "files under  "), ("~/.config/memory/ is full", "  is full"),
            ("memory/context and and/or", "memory/context and and/or"), ("wait... well-known", "wait... well-known"),
            ("https://a.b/memory", "https://a.b/memory"), ("a//.b/ c", "a//.  c"),
        ):
            with self.subTest(message=message):
                self.assertEqual(policy._PATH_LIKE_RE.sub(lambda m: m[1] or " ", message), left)
        # each hyphen of a long path was a new start too
        began = time.perf_counter()
        policy._PATH_LIKE_RE.sub(lambda m: m[1] or " ", "well-known/" * 15_000 + "x")
        self.assertLess(time.perf_counter() - began, 2)


if __name__ == "__main__":
    unittest.main()
