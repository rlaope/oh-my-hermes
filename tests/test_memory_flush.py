from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from omh.plugin_bundle.omh import memory_flush
from omh.plugin_bundle.omh.memory_flush import FLUSH_PROMPT, flush_due, post_llm_call


def _signals(turns: int = 3, *, due: bool = False, enabled: bool = True) -> dict[str, object]:
    return {
        "user_turns_since_memory_review": turns,
        "memory_review_due": due,
        "background_review_enabled": enabled,
        "memory_nudge_interval": 10,
        "skill_review_due": False,
    }


class FakeCtx:
    def __init__(self, result: object = "handle", raises: BaseException | None = None) -> None:
        self.calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
        self.result = result
        self.raises = raises

    def fork_session(self, *args: object, **kwargs: object) -> object:
        self.calls.append((args, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.result


class FlushGateTests(unittest.TestCase):
    def test_no_signals_is_not_due(self) -> None:
        self.assertEqual(flush_due(None, None, platform="discord", context_ratio=None), (False, "no_review_signals"))

    def test_hermes_own_review_wins(self) -> None:
        self.assertEqual(
            flush_due(_signals(5, due=True), None, platform="discord", context_ratio=None),
            (False, "hermes_review_due"),
        )

    def test_background_review_disabled_is_not_due(self) -> None:
        self.assertEqual(
            flush_due(_signals(5, enabled=False), None, platform="discord", context_ratio=None),
            (False, "background_review_disabled"),
        )

    def test_one_turn_is_not_due_two_are(self) -> None:
        self.assertEqual(flush_due(_signals(1), None, platform="slack", context_ratio=None), (False, "too_few_turns"))
        self.assertEqual(flush_due(_signals(2), None, platform="slack", context_ratio=None), (True, "gateway_platform"))

    def test_gateway_vs_cli(self) -> None:
        self.assertTrue(flush_due(_signals(4), None, platform="Discord", context_ratio=None)[0])
        self.assertEqual(flush_due(_signals(4), None, platform="cli", context_ratio=None), (False, "no_boundary_risk"))
        self.assertEqual(flush_due(_signals(4), None, platform="cli", context_ratio=0.79), (False, "no_boundary_risk"))
        self.assertEqual(
            flush_due(_signals(4), None, platform="cli", context_ratio=0.8), (True, "context_near_compression")
        )

    def test_once_per_window_and_rearm(self) -> None:
        state = {"flushed_at": 3}
        self.assertEqual(
            flush_due(_signals(3), state, platform="discord", context_ratio=None), (False, "window_already_flushed")
        )
        self.assertEqual(
            flush_due(_signals(7), state, platform="discord", context_ratio=None), (False, "window_already_flushed")
        )
        # Hermes reviewed and reset its counter: a smaller count is a new window.
        self.assertTrue(flush_due(_signals(2), state, platform="discord", context_ratio=None)[0])


class FlushHookTests(unittest.TestCase):
    def setUp(self) -> None:
        memory_flush.reset_windows()
        self.addCleanup(memory_flush.reset_windows)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        patcher = mock.patch.object(memory_flush, "_hermes_home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _call(self, ctx: FakeCtx, *, token: object = "tok", turns: int = 3, session: str = "s1",
              message: str = "we decided to ship on Friday", platform: str = "discord") -> None:
        result = post_llm_call(
            ctx,
            session_id=session,
            user_message=message,
            platform=platform,
            side_question_token=token,
            review_signals=_signals(turns),
        )
        self.assertIsNone(result)

    def test_forks_with_only_omh_memory_and_bounded_iterations(self) -> None:
        ctx = FakeCtx()
        self._call(ctx)
        self.assertEqual(len(ctx.calls), 1)
        args, kwargs = ctx.calls[0]
        self.assertEqual(args, ("tok", FLUSH_PROMPT))
        self.assertEqual(kwargs, {"tools": ["omh_memory"], "max_iterations": 4})

    def test_prompt_is_short_and_names_no_reply(self) -> None:
        self.assertLessEqual(len(FLUSH_PROMPT), 1200)
        self.assertIn("NO_REPLY", FLUSH_PROMPT)
        self.assertIn("omh_memory", FLUSH_PROMPT)
        self.assertIn("action=capture", FLUSH_PROMPT)

    def test_no_token_no_fork(self) -> None:
        ctx = FakeCtx()
        self._call(ctx, token=None)
        self.assertEqual(ctx.calls, [])

    def test_fork_none_is_a_no_op_and_leaves_the_window_open(self) -> None:
        ctx = FakeCtx(result=None)
        self._call(ctx)
        self._call(ctx, turns=4)
        self.assertEqual(len(ctx.calls), 2)

    def test_fork_raising_runtime_error_does_not_raise(self) -> None:
        ctx = FakeCtx(raises=RuntimeError("PluginHostUnsupported"))
        with self.assertLogs(memory_flush._LOG, level="DEBUG") as logs:
            self._call(ctx)
            self._call(ctx, turns=4)
        self.assertEqual(len(ctx.calls), 2)
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn("Friday", logs.output[0])

    def test_host_without_fork_session_is_a_no_op(self) -> None:
        self._call(object())  # type: ignore[arg-type]

    def test_once_per_window_then_rearms_after_hermes_review(self) -> None:
        ctx = FakeCtx()
        self._call(ctx, turns=3)
        self._call(ctx, turns=4)
        self._call(ctx, turns=5)
        self.assertEqual(len(ctx.calls), 1)
        self._call(ctx, turns=2)  # counter reset by a Hermes review, then two new turns
        self.assertEqual(len(ctx.calls), 2)

    def test_reset_seen_on_tokenless_turns_still_rearms(self) -> None:
        # Hermes' own review turn and the turn after it carry no token; their
        # counter reset (0, then 1) must still re-arm the window for turn 2.
        ctx = FakeCtx()
        self._call(ctx, turns=2)
        self._call(ctx, token=None, turns=0)
        self._call(ctx, token=None, turns=1)
        self._call(ctx, turns=2)
        self.assertEqual(len(ctx.calls), 2)

    def test_windows_are_per_session(self) -> None:
        ctx = FakeCtx()
        self._call(ctx, session="a")
        self._call(ctx, session="b")
        self.assertEqual(len(ctx.calls), 2)

    def test_jev_request_keeps_the_token_for_jev(self) -> None:
        ctx = FakeCtx()
        self._call(ctx, message="ask jev whether this plan holds")
        self.assertEqual(ctx.calls, [])
        # Not consumed: the next ordinary turn in the same window still flushes.
        self._call(ctx, turns=4)
        self.assertEqual(len(ctx.calls), 1)

    def test_token_spent_by_another_plugin_is_a_no_op(self) -> None:
        # Hermes returns None for a token another plugin already redeemed this turn.
        ctx = FakeCtx(result=None)
        self._call(ctx)
        self.assertEqual(len(ctx.calls), 1)

    def test_cli_turn_without_context_reading_does_not_fork(self) -> None:
        ctx = FakeCtx()
        self._call(ctx, platform="cli")
        self.assertEqual(ctx.calls, [])

    def test_console_platforms_trigger_flush_at_or_above_context_ratio_threshold(self) -> None:
        for platform in ("cli", "tui", "desktop"):
            with self.subTest(platform=platform, source="kwargs_ratio"):
                memory_flush.reset_windows()
                ctx = FakeCtx()
                post_llm_call(
                    ctx,
                    session_id=f"sess-{platform}-kw",
                    user_message="we decided to ship on Friday",
                    platform=platform,
                    side_question_token="tok",
                    review_signals=_signals(3),
                    context_ratio=0.8,
                )
                self.assertEqual(len(ctx.calls), 1)

            with self.subTest(platform=platform, source="signals_ratio"):
                memory_flush.reset_windows()
                ctx = FakeCtx()
                signals = {**_signals(3), "context_usage_ratio": 0.91}
                post_llm_call(
                    ctx,
                    session_id=f"sess-{platform}-sig",
                    user_message="we decided to ship on Friday",
                    platform=platform,
                    side_question_token="tok",
                    review_signals=signals,
                )
                self.assertEqual(len(ctx.calls), 1)

    def test_console_platforms_do_not_trigger_below_threshold_or_when_ratio_invalid(self) -> None:
        for platform in ("cli", "tui", "desktop"):
            for extra_kwargs, extra_signals in (
                ({"context_ratio": 0.79}, {}),
                ({"context_fill_ratio": 0.0}, {}),
                ({"context_percent": 79.9}, {}),
                ({"context_tokens": 79_000, "max_context_tokens": 100_000}, {}),
                ({"prompt_tokens": 50_000, "context_window": 128_000}, {}),
                ({"context_ratio": None}, {}),
                ({"context_ratio": True}, {}),
                ({"context_ratio": "0.9"}, {}),
                ({"context_ratio": float("nan")}, {}),
                ({"context_ratio": float("inf")}, {}),
                ({"context_ratio": -0.2}, {}),
                ({"context_ratio": 85}, {}),
                ({}, {"context_tokens": 100_000, "max_context_tokens": 0}),
            ):
                with self.subTest(platform=platform, extra_kwargs=extra_kwargs, extra_signals=extra_signals):
                    memory_flush.reset_windows()
                    ctx = FakeCtx()
                    post_llm_call(
                        ctx,
                        session_id="sess-low",
                        user_message="we decided to ship on Friday",
                        platform=platform,
                        side_question_token="tok",
                        review_signals={**_signals(3), **extra_signals},
                        **extra_kwargs,
                    )
                    self.assertEqual(ctx.calls, [])

    def test_console_platforms_trigger_from_percent_and_token_count_pairs(self) -> None:
        cases = (
            ({"context_percent": 80}, {}),
            ({"context_percent": 92.5}, {}),
            ({"context_fill_ratio": 0.85}, {}),
            ({"context_tokens": 102_400, "max_context_tokens": 128_000}, {}),
            ({"prompt_tokens": 110_000, "context_window": 128_000}, {}),
            ({}, {"context_tokens": 140_000, "max_context_tokens": 128_000}),
        )
        for idx, (extra_kwargs, extra_signals) in enumerate(cases):
            with self.subTest(case=idx, extra_kwargs=extra_kwargs, extra_signals=extra_signals):
                memory_flush.reset_windows()
                ctx = FakeCtx()
                post_llm_call(
                    ctx,
                    session_id=f"sess-pair-{idx}",
                    user_message="we decided to ship on Friday",
                    platform="tui",
                    side_question_token="tok",
                    review_signals={**_signals(3), **extra_signals},
                    **extra_kwargs,
                )
                self.assertEqual(len(ctx.calls), 1)

    def test_extract_context_ratio_edge_cases(self) -> None:
        extract = memory_flush._extract_context_ratio
        self.assertIsNone(extract(None, None))
        self.assertIsNone(extract({}, {}))
        self.assertEqual(extract({}, {"context_ratio": 0.82}), 0.82)
        self.assertEqual(extract({"context_usage_ratio": 0.9}, {}), 0.9)
        self.assertEqual(extract({}, {"context_fill_ratio": 1.2}), 1.2)
        self.assertIsNone(extract({}, {"context_ratio": 85}))
        self.assertAlmostEqual(extract({}, {"context_percent": 85}) or 0.0, 0.85)
        self.assertIsNone(extract({}, {"context_percent": 101}))
        self.assertAlmostEqual(
            extract({}, {"context_tokens": 80_000, "max_context_tokens": 100_000}) or 0.0,
            0.8,
        )
        self.assertEqual(
            extract({}, {"prompt_tokens": 300_000, "context_window": 100_000}),
            1.5,
        )
        self.assertIsNone(extract({}, {"prompt_tokens": -1, "context_window": 100_000}))
        self.assertIsNone(extract({}, {"prompt_tokens": 100, "context_window": 0}))
        self.assertIsNone(extract({"context_ratio": float("nan")}, {}))
        self.assertIsNone(extract({"context_ratio": True}, {}))
        self.assertIsNone(extract({"context_ratio": 10**400}, {}))
        self.assertIsNone(extract({}, {"context_tokens": 10**400, "max_context_tokens": 100_000}))

    def test_off_switch_never_forks(self) -> None:
        (self.home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        memory_flush: off\n", encoding="utf-8"
        )
        ctx = FakeCtx()
        self._call(ctx)
        self.assertEqual(ctx.calls, [])
        self.assertEqual(memory_flush.configured_flush_mode(self.home), "off")

    def test_auto_and_unknown_values_keep_flushing(self) -> None:
        self.assertEqual(memory_flush.configured_flush_mode(self.home), "auto")
        (self.home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        memory_flush: sometimes\n", encoding="utf-8"
        )
        self.assertEqual(memory_flush.configured_flush_mode(self.home), "auto")

    def test_unresolved_home_is_a_no_op(self) -> None:
        ctx = FakeCtx()
        with mock.patch.object(memory_flush, "_hermes_home", side_effect=ValueError("no scope")):
            self._call(ctx)
        self.assertEqual(ctx.calls, [])


class FlushRegistrationTests(unittest.TestCase):
    def test_manifest_declares_hook_and_capability(self) -> None:
        manifest = Path(memory_flush.__file__).with_name("plugin.yaml").read_text(encoding="utf-8")
        self.assertIn("capabilities:\n  - llm.session_fork\n", manifest)
        self.assertIn("  - post_llm_call\n", manifest)


if __name__ == "__main__":
    unittest.main()
