"""Work bounds on repeated history, quoted requests and fresh long prompts."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from tempfile import TemporaryDirectory
import unicodedata
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import awareness, dag_ulw_cues, data_share_cues, skill_shortlist, text_fold  # noqa: E402
from omh.plugin_bundle.omh import local_change_scope, local_deliverable, test_expectation_check  # noqa: E402
from omh.plugin_bundle.omh.hooks import llm_hooks  # noqa: E402
from omh.routing import chat, localization  # noqa: E402


class RoutingTurnWorkTests(unittest.TestCase):
    def test_routed_turn_reads_replayed_context_once(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            history = [{"role": "assistant", "content": "ok"}] * 100
            with patch.object(llm_hooks, "_replayed_injections", wraps=llm_hooks._replayed_injections) as read:
                response = llm_hooks.pre_llm_call(
                    omh_home=str(home / "omh"), hermes_home=str(home / "hermes"), session_id="replay-once",
                    user_message="Refactor the frontend components and write the tests; review the diff before merging.",
                    conversation_history=history,
                )
            self.assertNotIn("[OMH Route Hint]", response["context"])
            self.assertNotIn("Boundary: OMH route hints", response["context"])
            self.assertEqual(read.call_count, 1)

    def test_replay_uses_newest_workflow_even_when_the_primer_and_boundary_are_older(self) -> None:
        head = llm_hooks.ACTIVE_WORKFLOW_HEAD
        old, new = head + " workflow=plan", head + " workflow=review"
        history = [
            {"role": "user", "content": "one", "api_content": "one\nprimer\n" + old},
            {"role": "user", "content": "two", "api_content": "two\nBoundary: limits"},
            {"role": "user", "content": "three", "api_content": "three\n" + new},
            {"role": "user", "content": old, "api_content": old},
        ]
        replay = llm_hooks._replayed_context(history, primer="primer", boundary="Boundary: limits")
        self.assertEqual((replay.workflow, replay.primer, replay.boundary), (new, True, True))
        compacted = llm_hooks._replayed_context(history[-1:], primer="primer", boundary="Boundary: limits")
        self.assertEqual((compacted.workflow, compacted.primer, compacted.boundary), ("", False, False))

    def test_repeated_fence_reconstructs_each_prompt_without_scanning_the_log(self) -> None:
        text = "Inspect the request handler and explain where it validates input.\n\n```log\n" + (
            "do not run /dag-ulw or /plan\n" * 128
        ) + "```"
        masked = chat.executable_routing_text(text)
        self.assertTrue(masked.strip())
        self.assertNotIn("dag-ulw", masked)
        chat._route_chat_message_cached.cache_clear()
        first = chat.route_chat_message(text)
        self.assertIn(text, first["routing_prompt"])
        self.assertTrue(any(row["suggested_prompt"].endswith(masked) for row in first["recommendations"]))
        with patch.object(chat, "executable_routing_text", wraps=chat.executable_routing_text) as project:
            self.assertEqual(first, chat.route_chat_message(text))
            project.assert_not_called()

    def test_repeat_projection_restores_unicode_padding_and_complex_masks(self) -> None:
        fence = "~~~log\n" + "例示 /plan\n" * 512 + "~~~"
        for message in (fence + "\n설명해 줘.", "Inspect\n" + fence + "\n끝", "a 「q」 b\n" + fence):
            with self.subTest(prefix=message[:12]):
                masked = chat.executable_routing_text(message)
                render = chat._repeat_route(message, {
                    "routing_prompt": message,
                    "recommendations": [{"suggested_prompt": "review " + masked}],
                })
                self.assertIsNotNone(render)
                self.assertEqual(render(message)["recommendations"], [{"suggested_prompt": "review " + masked}])

    def test_non_protective_korean_ask_skips_recipient_search(self) -> None:
        text = "다음 빌드 로그를 요약해 줘.\n" + "출력 파일과 작업 내용은 생략합니다.\n" * 100
        with patch.object(data_share_cues, "_korean_recipient", wraps=data_share_cues._korean_recipient) as recipients:
            self.assertFalse(data_share_cues.data_share_request_admitted(text))
            recipients.assert_not_called()
            self.assertTrue(data_share_cues.data_share_request_admitted("고객개인정보 지우고 협력업체에 공유해줘"))
            self.assertTrue(recipients.called)

    def test_unrelated_logs_do_not_build_a_visual_library_token_index(self) -> None:
        message = "inspect this file\n" + "log output without product design cues\n" * 128
        with patch.object(localization, "routing_tokens", wraps=localization.routing_tokens) as tokenize:
            self.assertEqual(localization.prepare_routing_text(message).scoring_text, message.strip())
            tokenize.assert_not_called()
            intent = localization.prepare_routing_text(message + " make Ａpple-style visuals with GSAP")
            self.assertIn("apple product visual", intent.scoring_text)

    def test_indexed_hint_matching_preserves_overlaps_short_cues_and_specialized_rules(self) -> None:
        text = "途中 다국어 출력\n" * 200 + " make an apple-style thumbnail. review this patch"
        prefixes = awareness._hint_phrase_prefixes(text)
        self.assertIsNotNone(prefixes)
        custom = {"id": "literal", "phrases": ["어", "me", "출력\nm", "vie", "review this", "patch", "missing"]}
        for rule in [custom, *awareness._ROUTE_HINT_RULES]:
            with self.subTest(rule=rule["id"]):
                self.assertEqual(
                    awareness._route_hint_phrase_matches(rule, text, prefixes),
                    awareness._route_hint_phrase_matches(rule, text),
                )

    def test_empty_hangul_ranking_needs_no_word_by_word_scan(self) -> None:
        message = "nothing requiring a Korean shortlist " * 300
        skill_shortlist.hangul_ranking.cache_clear()
        with patch.object(skill_shortlist, "hangul_terms", wraps=skill_shortlist.hangul_terms) as terms:
            self.assertEqual(skill_shortlist.hangul_skill_candidates(message), ())
            terms.assert_called_once_with(message)

    def test_folding_shares_only_identical_decompositions(self) -> None:
        with text_fold.routing_text_scope():
            for raw in ("Straße", "ＡБＣ", "Hangul 한글", "Σσς", "o\u0308\u034f", "ﬀ", "مرحبا", "K"):
                folded = unicodedata.normalize("NFKC", raw).casefold()
                for actual, original in ((text_fold.fold_for_match(raw), folded), (text_fold._cue_text(raw), raw.lower())):
                    expected = "".join(c for c in unicodedata.normalize("NFKD", original) if not unicodedata.combining(c))
                    self.assertEqual(expected, actual)

    def test_term_projection_preserves_hyphens_and_stopword_variants(self) -> None:
        text = "  WITH task-queue and queue-task / UI--a cached-item-01 " * 80
        expected = {"with", "task-queue", "task", "queue", "and", "queue-task", "ui", "a", "cached-item", "cached", "item", "01"}
        with text_fold.routing_text_scope():
            with patch.object(text_fold, "TOKEN_RE", wraps=text_fold.TOKEN_RE) as pattern:
                self.assertEqual(text_fold.routing_terms(text), expected)
                self.assertEqual(text_fold.routing_tokens(text.lower()), {x for x in expected if len(x) >= 3} - {"with", "and", "task"})
                self.assertEqual(text_fold.routing_tokens(text, stopwords={"queue"}), {x for x in expected if len(x) >= 3} - {"queue"})
                self.assertEqual(pattern.findall.call_count, 1)

    def test_compact_cues_retain_only_unicode_letters_and_numbers(self) -> None:
        for raw in ("\n\tx_y.:2", "섞인 Résumé!?９ⁿ\t", "字𐍈-123 \u0308\r\n", "x" * 5000 + "끝 /"):
            with self.subTest(prefix=raw[:8]):
                self.assertEqual(text_fold._compact_cue_text(raw), "".join(c for c in raw if c.isalnum()))

    def test_unrelated_identifiers_skip_expectation_and_local_instruction_scans(self) -> None:
        message = "Inspect this identifier. " + "x" * 2048
        check = test_expectation_check
        with patch.object(check, "_requests", OrderedDict()), \
                patch.object(check, "_TEST_TOKEN", wraps=check._TEST_TOKEN) as tokens:
            check.note_request("marker", message)
            self.assertEqual(check._requests["marker"].named, frozenset())
            self.assertFalse(tokens.mock_calls)
            check.note_request("marker", message + " tests/test_build.py")
            self.assertEqual(check._requests["marker"].named, {"tests/test_build.py"})
        for module, parse, instruction in (
            (local_change_scope, local_change_scope.parse_scope, "회귀 테스트 작성해 줘."),
            (local_deliverable, local_deliverable.parse_deliverable, "Write JSON to report.JSON."),
        ):
            with self.subTest(module=module.__name__):
                with patch.object(module, "instruction_lines", wraps=module.instruction_lines) as read:
                    self.assertIsNone(parse(message))
                    read.assert_not_called()
                    self.assertIsNotNone(parse(message + "\n" + instruction))

    def test_negated_test_edits_do_not_hide_an_adjacent_stale_test(self) -> None:
        check = test_expectation_check
        for text, asks in (
            ("do not change test/test_x is outdated", True),
            ("do not change test", False),
            ("never fix a test. never change the tests", False),
            ("never fix the test. new/test_api.py is stale", True),
            ("no tests/foo/test_x.py is stale", False),
            ("the latest version is outdated", False),
        ):
            with self.subTest(text=text):
                self.assertEqual(check._asks_test_edit(text), asks)

    def test_korean_breadth_scan_needs_an_offer_verb(self) -> None:
        log = "패키지 실행 중 디버그 줄을 생략합니다.\n" * 300
        with patch.object(dag_ulw_cues, "_korean_clauses", wraps=dag_ulw_cues._korean_clauses) as scan:
            self.assertFalse(dag_ulw_cues._work_over_many_targets(log, ()))
            scan.assert_not_called()
            for request in ("모든 모듈 수정해줘", "PR들 전부 rebase해줘", "모든 패키지 검토해줘"):
                with self.subTest(request=request):
                    self.assertTrue(dag_ulw_cues._work_over_many_targets(request, ()))
