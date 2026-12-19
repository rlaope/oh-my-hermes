"""Large relay bodies can be reused during a turn without occupying the process LRUs."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextvars
import threading
import unittest
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import (  # noqa: E402
    awareness, dag_ulw_cues, domain_signals, reference_regions, show_reel_cues, text_fold, workflow_intent,
)
from omh.routing import catalog_questions, chat, recommend  # noqa: E402

_LOG = "Package runner omitted debug line. " * 100


class RoutingCacheTests(unittest.TestCase):
    def test_unrelated_log_does_not_scan_every_dag_exclusion(self) -> None:
        with mock.patch.object(dag_ulw_cues, "_hard_excluded", wraps=dag_ulw_cues._hard_excluded) as excluded:
            self.assertFalse(dag_ulw_cues.dispatches_dag_ulw(_LOG))
            excluded.assert_not_called()
            self.assertFalse(dag_ulw_cues.dispatches_dag_ulw("fix all tests, but wait"))
            self.assertTrue(excluded.called)

    def test_relay_without_the_literal_skips_regex_scans_but_tail_matches_still_count(self) -> None:
        with mock.patch.object(domain_signals, "_bounded_cue_phrase_pattern") as compile_cue:
            self.assertFalse(domain_signals._contains_cue_phrase(_LOG, "market sizing"))
            compile_cue.return_value.search.assert_not_called()
        for separator in ("-", "_", "\n"):
            phrase = "market" + separator + "sizing"
            self.assertTrue(domain_signals._contains_cue_phrase(_LOG + phrase, "market sizing"))
            self.assertTrue(workflow_intent._contains_bounded_english_cue(_LOG + phrase, "market sizing"))
            self.assertFalse(workflow_intent._contains_bounded_english_cue(_LOG + "super" + phrase, "market sizing"))

    def test_multi_sentence_log_needs_no_character_scan_for_a_closed_video_brief(self) -> None:
        with mock.patch.object(show_reel_cues, "_dropped_by_fold", wraps=show_reel_cues._dropped_by_fold) as dropped:
            self.assertFalse(show_reel_cues.show_reel_request_admitted(_LOG))
            dropped.assert_not_called()

    def test_large_hint_and_route_do_not_fill_the_process_message_caches(self) -> None:
        caches = (
            awareness._awareness_route_hint_cached, reference_regions.reference_regions,
            catalog_questions._contains_catalog_token, chat._route_chat_message_cached,
            chat._public_chat_route_payload_cached, recommend._recommend_skills_cached,
        )
        message = "Inspect the request handler and explain where it validates input.\n" + _LOG
        for function in caches:
            function.cache_clear()
        # Prime the catalog, including any short constant lookups, before comparing occupancy.
        awareness.awareness_route_hint(message)
        chat.public_chat_route_payload(message)
        before = [function.cache_info().currsize for function in caches]
        second = message + " Unique trailing details."
        awareness.awareness_route_hint(second)
        chat.public_chat_route_payload(second)
        self.assertEqual(before, [function.cache_info().currsize for function in caches])

    def test_short_request_still_bypasses_cache_for_a_long_quoted_original(self) -> None:
        chat._route_chat_message_cached.cache_clear()
        turn = f'[Replying to: "{_LOG}"]\n\nwhat is OMH?'
        result = chat.route_chat_message(turn, source="slack")
        self.assertTrue(result["action"])
        self.assertEqual(chat._route_chat_message_cached.cache_info().currsize, 0)

    def test_tail_cues_and_unicode_folds_survive_the_size_limit(self) -> None:
        self.assertEqual(text_fold.fold_for_match(_LOG + "Ｒésumé"), _LOG.lower() + "resume")
        self.assertIn("budget", text_fold.routing_terms(_LOG + " budget"))
        self.assertNotEqual(
            text_fold.fold_for_match(_LOG + "A"),
            text_fold.fold_for_match(_LOG + "B"),
        )

    def test_oversize_reuse_is_nested_bounded_and_exception_safe(self) -> None:
        @text_fold.message_cache(maxsize=2)
        def read(message: str) -> object:
            return object()

        short = read("hello")
        self.assertIs(short, read("hello"))
        self.assertEqual(read.cache_info().hits, 1)
        with self.assertRaisesRegex(ValueError, "stop"):
            with text_fold.routing_text_scope():
                first = read(message=_LOG)
                with text_fold.routing_text_scope():
                    self.assertIs(first, read(message=_LOG))
                read(_LOG + "1")
                read(_LOG + "2")
                self.assertIsNot(first, read(message=_LOG))
                copied = contextvars.copy_context()
                last = read(_LOG)
                read.cache_clear()
                self.assertIsNot(last, read(_LOG))
                short = read("hello")
                last = read(_LOG)
                raise ValueError("stop")
        self.assertIsNot(last, copied.run(read, _LOG))
        self.assertIsNot(read(_LOG), read(_LOG))
        self.assertIs(short, read("hello"))
        self.assertEqual(read.cache_info().currsize, 1)
        read.cache_clear()
        self.assertEqual(read.cache_info().currsize, 0)

    def test_identical_messages_in_concurrent_calls_are_independent(self) -> None:
        barrier = threading.Barrier(2, timeout=5)

        @text_fold.message_cache(maxsize=2)
        def read(message: str) -> object:
            return object()

        def request() -> object:
            with text_fold.routing_text_scope():
                value = read(_LOG)
                barrier.wait()
                self.assertIs(value, read(_LOG))
                return value

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = (executor.submit(request) for _ in range(2))
            self.assertIsNot(first.result(), second.result())
        self.assertEqual(read.cache_info().currsize, 0)
