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

    def test_repeated_long_route_reuses_only_the_decision_and_rechecks_policy(self) -> None:
        message = "/omh-plan implement the following change\n" + _LOG.strip()
        chat._route_chat_message_cached.cache_clear()
        with mock.patch.object(chat, "_classify_route", wraps=chat._classify_route) as classify:
            route = chat.route_chat_message(message)
            self.assertEqual((route["action"], route["selected_skill"]), ("dispatch", "plan"))
            route["recommendations"][0]["skill"] = "mutated"
            route["route_decision"].clear()
            blocked = chat.route_chat_message(message, disabled_skills={"plan": "planning"})
            self.assertEqual(blocked["action"], "clarify")
            self.assertIn("turned off", blocked["reason"])
            invalid = chat.route_chat_message(message, skill_policy={"invalid": True})
            self.assertEqual(invalid["action"], "clarify")
            again = chat.route_chat_message(message)
            self.assertEqual(again["recommendations"][0]["skill"], "plan")
            self.assertTrue(again["route_decision"])
            self.assertEqual(classify.call_count, 1)
            chat._route_chat_message_cached.cache_clear()
            self.assertEqual(chat.route_chat_message(message), again)
            self.assertEqual(classify.call_count, 2)

    def test_long_route_prompt_round_trips_after_quote_masking_and_a_tail_change(self) -> None:
        message = "Inspect the request handler. " + _LOG + 'Résumé\\output "🌱" 계정'
        chat._route_chat_message_cached.cache_clear()
        with mock.patch.object(chat, "_classify_route", wraps=chat._classify_route) as classify:
            first = chat.route_chat_message(message)
            self.assertIn(message, first["routing_prompt"])
            self.assertTrue(first["recommendations"])
            self.assertEqual(first, chat.route_chat_message(message))
            self.assertEqual(classify.call_count, 1)
            self.assertIn("새 버전", chat.route_chat_message(message + " 새 버전")["routing_prompt"])
            self.assertEqual(first, chat.route_chat_message(message))
            self.assertEqual(chat.route_chat_message(message, source="discord")["source"], "discord")
            self.assertEqual(classify.call_count, 4)

    def test_digest_slot_does_not_hold_the_raw_or_masked_prompt(self) -> None:
        message = "Inspect the request handler. " + _LOG + 'quoted "example" and final details'
        masked = chat.executable_routing_text(message)
        self.assertNotEqual(message, masked)
        route = {
            "routing_prompt": "request " + message,
            "recommendations": [{"suggested_prompt": "hint " + masked}, {"suggested_prompt": "hint " + masked}],
        }
        render = chat._repeat_route(message, route)
        self.assertIsNotNone(render)
        self.assertEqual(render(message), route)
        restored = render("other")
        self.assertNotIn("final details", str(restored))
        self.assertEqual(restored["recommendations"], [{"suggested_prompt": "hint other"}] * 2)
        self.assertIsNone(chat._repeat_route(message, {"other": message}))
        self.assertIsNone(chat._repeat_route(message, {"other": masked}))
        self.assertIsNone(chat._repeat_route(message, {"routing_prompt": "x" * 40000}))

    def test_repeated_awareness_hint_is_copied_and_binds_owner(self) -> None:
        awareness._awareness_route_hint_cached.cache_clear()
        message = "fix the bug in auth.py and run tests\n" + _LOG
        with mock.patch.object(awareness, "classify_workflow_intent", wraps=awareness.classify_workflow_intent) as classify:
            first = awareness.awareness_route_hint(message, profile_owner="codex")
            count = classify.call_count
            first["privacy"]["stored_fields"].clear()
            second = awareness.awareness_route_hint(message, profile_owner="codex")
            self.assertTrue(second["privacy"]["stored_fields"])
            self.assertEqual(classify.call_count, count)
            awareness.awareness_route_hint(message, profile_owner="hermes")
            self.assertGreater(classify.call_count, count)
            self.assertIsNone(awareness._repeat_route_hint(message, {"degradation": {"status": "error"}}))
            self.assertIsNone(awareness._repeat_awareness_match(message, (False, "ValueError")))

    def test_concurrent_clear_cannot_readmit_an_inflight_result(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def metadata(_message, value):
            return lambda _: value

        @text_fold.message_cache(maxsize=2, repeat=metadata)
        def read(message: str) -> object:
            started.set()
            self.assertTrue(release.wait(timeout=5))
            return object()

        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(read, _LOG)
            self.assertTrue(started.wait(timeout=5))
            read.cache_clear()
            release.set()
            self.assertIsNot(read(_LOG), pending.result())
        self.assertIs(read(_LOG), read(_LOG))
        huge = _LOG * 40
        self.assertIsNot(read(huge), read(huge))

    def test_unretained_degraded_answer_is_still_consistent_within_one_turn(self) -> None:
        @text_fold.message_cache(maxsize=1, repeat=lambda _text, _result: None)
        def scan(message: str) -> object:
            return object()

        with text_fold.routing_text_scope():
            first = scan(_LOG)
            self.assertIs(first, scan(_LOG))
        with text_fold.routing_text_scope():
            self.assertIsNot(first, scan(_LOG))

    def test_design_context_is_reevaluated_before_reusing_a_long_route(self) -> None:
        message = "Revise the design directions based on this feedback. " + _LOG
        first = chat.route_chat_message(message)
        context = {"iteration_id": "design-direction-iteration-next", "revision_digest": "a" * 64}
        contextual = chat.route_chat_message(message, active_design_direction_iteration=context)
        self.assertEqual(contextual["selected_skill"], "design-quality-gate")
        self.assertIn("Trusted active design iteration", contextual["reason"])
        self.assertNotEqual(first["reason"], contextual["reason"])
        self.assertEqual(first, chat.route_chat_message(message))
