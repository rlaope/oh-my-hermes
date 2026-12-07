"""Tests for the 2-pane TUI Model Explorer (`ModelPicker.explorer_lines` and `App._model_explorer`)."""

from __future__ import annotations

import unittest

from _tui_lines import lines_text
from test_tui_modes import SID, answer, drawn, make_app, notices, type_text
from test_tui_muscle_memory import send
from omh.tui.keys import BACKSPACE, CHAR, DOWN, ENTER, ESCAPE, LEFT, RIGHT, TAB, UP, Key
from omh.tui.model_picker import (
    CURRENT_MARK,
    EXPLORER_KEYS,
    EXPLORER_MIN_COLS,
    EXPLORER_MIN_ROWS,
    FEATURED_MARK,
    KEYS,
    KIND_ALL,
    KIND_FAST,
    KIND_FREE,
    KIND_LOCAL,
    KIND_REASONING,
    KIND_VISION,
    PANE_MODELS,
    PANE_PROVIDERS,
    PICK,
    UNCONFIGURED_MARK,
    ModelPicker,
    compact_context,
    compact_price,
    model_rows,
    provider_entries,
)
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import cell_width

RICH_OPTIONS = {
    "model": "claude-opus-5-5",
    "provider": "anthropic",
    "providers": [
        {
            "slug": "anthropic",
            "name": "Anthropic",
            "is_current": True,
            "authenticated": True,
            "models": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5"],
            "featured_models": ["claude-opus-5-5"],
            "capabilities": {
                "claude-opus-5-5": {
                    "fast": False,
                    "reasoning": True,
                    "vision": True,
                    "context_length": 1_000_000,
                    "max_output_tokens": 128_000,
                },
                "claude-sonnet-5-5": {
                    "fast": True,
                    "reasoning": True,
                    "vision": True,
                    "context_length": 1_000_000,
                },
                "claude-haiku-4-5": {
                    "fast": True,
                    "reasoning": False,
                    "context_length": 200_000,
                },
            },
            "pricing": {
                "claude-opus-5-5": {"input": "$4.00", "output": "$20.00", "cache": "$0.40", "free": False},
                "claude-sonnet-5-5": {"input": "$2.00", "output": "$10.00", "free": False},
                "claude-haiku-4-5": {"input": "$0.25", "output": "$1.25", "free": False},
            },
            "usage": {"windows": [{"label": "5h", "used_percent": 42.0, "scope": "account"}]},
        },
        {
            "slug": "ollama",
            "name": "Ollama",
            "authenticated": True,
            "api_url": "http://127.0.0.1:11434/v1",
            "models": ["qwen3-coder", "llama3.3"],
            "capabilities": {
                "qwen3-coder": {"fast": True, "reasoning": True},
                "llama3.3": {"fast": True, "reasoning": False},
            },
            "pricing": {
                "qwen3-coder": {"input": "free", "output": "free", "free": True},
                "llama3.3": {"input": "free", "output": "free", "free": True},
            },
        },
        {
            "slug": "nous",
            "name": "Nous Portal",
            "authenticated": True,
            "models": ["hermes-4-pro", "hermes-4-flash"],
            "unavailable_models": ["hermes-4-pro"],
            "capabilities": {
                "hermes-4-pro": {"fast": False, "reasoning": True},
                "hermes-4-flash": {"fast": True, "ultrafast": True, "reasoning": True},
            },
            "pricing": {
                "hermes-4-pro": {"input": "$3.00", "output": "$15.00", "free": False},
                "hermes-4-flash": {"input": "free", "output": "free", "free": True},
            },
        },
        {
            "slug": "deepseek",
            "name": "DeepSeek",
            "authenticated": False,
            "auth_type": "api_key",
            "key_env": "DEEPSEEK_API_KEY",
            "models": [],
        },
        {
            "slug": "google",
            "name": "Google Gemini",
            "authenticated": False,
            "auth_type": "oauth",
            "models": [],
        },
    ],
}


def make_explorer(options: dict = RICH_OPTIONS, recent: list[tuple[str, str]] | None = None) -> ModelPicker:
    rows = model_rows(options)
    return ModelPicker(
        rows,
        current=str(options.get("model") or ""),
        recent=list(recent or []),
        providers=provider_entries(options, rows),
    )


class MetadataParsingTests(unittest.TestCase):
    def test_parses_capabilities_pricing_featured_local_and_unavailable(self) -> None:
        rows = model_rows(RICH_OPTIONS)
        by_key = {(r.provider, r.model): r for r in rows}
        # Unconfigured providers are excluded from selectable rows.
        self.assertNotIn("deepseek", {r.provider for r in rows})
        self.assertNotIn("google", {r.provider for r in rows})

        opus = by_key[("anthropic", "claude-opus-5-5")]
        self.assertTrue(opus.current)
        self.assertTrue(opus.reasoning)
        self.assertTrue(opus.vision)
        self.assertTrue(opus.featured)
        self.assertEqual(compact_context(opus.context_length), "1m")
        self.assertEqual(compact_context(opus.max_output), "128k")
        self.assertEqual(compact_price(opus), "$4/20")

        haiku = by_key[("anthropic", "claude-haiku-4-5")]
        self.assertEqual(compact_price(haiku), "$0.25/1.25")
        self.assertEqual(compact_context(haiku.context_length), "200k")

        qwen = by_key[("ollama", "qwen3-coder")]
        self.assertTrue(qwen.local)
        self.assertTrue(qwen.free)
        self.assertEqual(compact_price(qwen), "free")

        pro = by_key[("nous", "hermes-4-pro")]
        self.assertTrue(pro.unavailable)
        flash = by_key[("nous", "hermes-4-flash")]
        self.assertTrue(flash.ultrafast)

    def test_provider_entries_put_connected_before_unconfigured(self) -> None:
        rows = model_rows(RICH_OPTIONS)
        entries = provider_entries(RICH_OPTIONS, rows)
        self.assertEqual([e.slug for e in entries], ["anthropic", "ollama", "nous", "deepseek", "google"])
        self.assertEqual([e.authenticated for e in entries], [True, True, True, False, False])
        self.assertEqual(entries[0].usage_summary, "5h 42%")
        self.assertEqual(entries[3].key_env, "DEEPSEEK_API_KEY")

    def test_missing_metadata_from_older_gateway_degrades_gracefully(self) -> None:
        legacy = {
            "model": "gpt-5",
            "provider": "openai",
            "providers": [{"slug": "openai", "name": "OpenAI", "models": ["gpt-5", "gpt-5-mini"]}],
        }
        picker = make_explorer(legacy)
        rendered = picker.explorer_lines(110, DEFAULT_THEME, 20)
        text = "\n".join(lines_text(rendered))
        self.assertIn("openai", text)
        self.assertIn("gpt-5", text)
        self.assertEqual(len(rendered), 20)
        for line in rendered:
            self.assertLessEqual(cell_width("".join(span.text for span in line)), 110)


class ExplorerRenderingTests(unittest.TestCase):
    def test_wide_terminal_draws_two_panes_specs_detail_bar_and_fits_width(self) -> None:
        picker = make_explorer()
        rendered = picker.explorer_lines(116, DEFAULT_THEME, 22)
        self.assertTrue(picker.explorer_active)
        self.assertEqual(picker.keys(), EXPLORER_KEYS)
        self.assertEqual(len(rendered), 22)
        text = lines_text(rendered)
        joined = "\n".join(text)
        # Outer frame and vertical split.
        self.assertTrue(text[0].startswith("╭─ Models "))
        self.assertIn("┬", text[0])
        self.assertTrue(text[-1].startswith("╰"))
        self.assertIn("┴", text[-1])
        # Left sidebar: All models, connected dots, unconfigured circles.
        self.assertIn("All models", joined)
        self.assertIn(f"{CURRENT_MARK} anthropic", joined)
        self.assertIn(f"{UNCONFIGURED_MARK} deepseek", joined)
        # Right pane: kind pills, pricing, context, detail bar.
        self.assertIn("Kind:", joined)
        self.assertIn("[all]", joined)
        self.assertIn("$4/20", joined)
        self.assertIn("1m", joined)
        self.assertIn("claude-opus-5-5 · Anthropic · 1m ctx · 128k out · $4/20 per M", text[-2])
        # Caret is placed inside the right-pane search row.
        self.assertIsNotNone(picker.caret)
        for line in rendered:
            self.assertLessEqual(cell_width("".join(span.text for span in line)), 116)

    def test_narrow_or_short_terminal_falls_back_to_compact_single_pane(self) -> None:
        picker = make_explorer()
        self.assertFalse(picker.fits_explorer(EXPLORER_MIN_COLS - 1, 30))
        self.assertFalse(picker.fits_explorer(120, EXPLORER_MIN_ROWS - 1))
        compact = picker.explorer_lines(80, DEFAULT_THEME, 18)
        self.assertFalse(picker.explorer_active)
        self.assertEqual(picker.keys(), KEYS)
        text = lines_text(compact)
        self.assertTrue(text[0].startswith(" Model ("))

    def test_provider_view_separates_featured_rows_with_hairline(self) -> None:
        picker = make_explorer()
        # Move to provider sidebar, pick anthropic (index 1), return to models pane.
        picker.handle_key(Key(LEFT))
        picker.handle_key(Key(DOWN))
        picker.handle_key(Key(RIGHT))
        self.assertEqual(picker.selected_provider, "anthropic")
        rendered = picker.explorer_lines(116, DEFAULT_THEME, 22)
        joined = "\n".join(lines_text(rendered))
        self.assertIn("anthropic · 3 models", joined)
        self.assertIn("5h 42%", joined)
        # Opus is current (●) and pinned; Sonnet & Haiku follow under hairline.
        self.assertEqual([r.model for r in picker.visible()], ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5"])
        # Switch to a provider where featured is not current so ★ shows.
        picker2 = make_explorer({**RICH_OPTIONS, "model": "claude-haiku-4-5"})
        picker2.handle_key(Key(LEFT))
        picker2.handle_key(Key(DOWN))
        picker2.handle_key(Key(RIGHT))
        joined2 = "\n".join(lines_text(picker2.explorer_lines(116, DEFAULT_THEME, 22)))
        self.assertIn(f"{FEATURED_MARK} claude-opus-5-5", joined2)


class ExplorerNavigationTests(unittest.TestCase):
    def test_left_right_switches_panes_and_typing_from_sidebar_filters_models(self) -> None:
        picker = make_explorer()
        self.assertEqual(picker.pane, PANE_MODELS)
        picker.handle_key(Key(LEFT))
        self.assertEqual(picker.pane, PANE_PROVIDERS)
        picker.handle_key(Key(DOWN))  # anthropic
        picker.handle_key(Key(DOWN))  # ollama
        picker.handle_key(Key(UP))  # back to anthropic
        self.assertEqual(picker.selected_provider, "anthropic")
        picker.handle_key(Key(DOWN))  # ollama
        self.assertEqual(picker.selected_provider, "ollama")
        self.assertEqual([r.model for r in picker.visible()], ["qwen3-coder", "llama3.3"])
        # Enter on sidebar focuses right pane without closing.
        self.assertIsNone(picker.handle_key(Key(ENTER)))
        self.assertEqual(picker.pane, PANE_MODELS)
        # Typing from sidebar jumps to models pane and filters immediately.
        picker.handle_key(Key(LEFT))
        picker.handle_key(Key(CHAR, "q"))
        self.assertEqual(picker.pane, PANE_MODELS)
        self.assertEqual([r.model for r in picker.visible()], ["qwen3-coder"])
        picker.handle_key(Key(BACKSPACE))
        self.assertEqual(len(picker.visible()), 2)

    def test_tab_and_alt_arrows_cycle_kind_filters(self) -> None:
        picker = make_explorer()
        self.assertEqual(picker.kind, KIND_ALL)
        expected_cycle = [KIND_REASONING, KIND_FAST, KIND_FREE, KIND_LOCAL, KIND_VISION, KIND_ALL]
        for expected in expected_cycle:
            picker.handle_key(Key(TAB))
            self.assertEqual(picker.kind, expected)
        # Shift+Tab and Alt+Left go backwards.
        picker.handle_key(Key(TAB, shift=True))
        self.assertEqual(picker.kind, KIND_VISION)
        self.assertEqual([r.model for r in picker.visible()], ["claude-opus-5-5", "claude-sonnet-5-5"])
        picker.handle_key(Key(LEFT, alt=True))
        self.assertEqual(picker.kind, KIND_LOCAL)
        self.assertEqual([r.model for r in picker.visible()], ["qwen3-coder", "llama3.3"])
        picker.handle_key(Key(RIGHT, alt=True))
        self.assertEqual(picker.kind, KIND_VISION)

    def test_unconfigured_provider_shows_setup_hint_and_enter_does_not_switch(self) -> None:
        picker = make_explorer()
        picker.handle_key(Key(LEFT))
        # All models (0) -> anthropic (1) -> ollama (2) -> nous (3) -> deepseek (4)
        for _ in range(4):
            picker.handle_key(Key(DOWN))
        self.assertEqual(picker.selected_provider, "deepseek")
        rendered = lines_text(picker.explorer_lines(116, DEFAULT_THEME, 22))
        joined = "\n".join(rendered)
        self.assertIn("DeepSeek", joined)
        self.assertIn("DEEPSEEK_API_KEY", joined)
        picker.handle_key(Key(RIGHT))
        self.assertIsNone(picker.handle_key(Key(ENTER)))
        self.assertIn("DEEPSEEK_API_KEY", picker.notice)

    def test_unavailable_model_is_refused_with_inline_notice(self) -> None:
        picker = make_explorer()
        picker.handle_key(Key(LEFT))
        for _ in range(3):  # nous
            picker.handle_key(Key(DOWN))
        picker.handle_key(Key(RIGHT))
        self.assertEqual(picker.visible()[0].model, "hermes-4-pro")
        self.assertIsNone(picker.handle_key(Key(ENTER)))
        self.assertIn("locked", picker.notice)
        # Moving down to hermes-4-flash clears notice and picks cleanly.
        picker.handle_key(Key(DOWN))
        self.assertEqual(picker.notice, "")
        action = picker.handle_key(Key(ENTER))
        assert action is not None and action.row is not None
        self.assertEqual((action.kind, action.row.model, action.row.provider), (PICK, "hermes-4-flash", "nous"))


class AppIntegrationTests(unittest.TestCase):
    def test_wide_app_renders_explorer_and_switches_model(self) -> None:
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        self.assertTrue(app._model_explorer())
        screen = drawn(app)
        joined = "\n".join(screen)
        self.assertIn("╭─ Models ", joined)
        self.assertIn("Kind:", joined)
        self.assertIn(f"{UNCONFIGURED_MARK} deepseek", joined)
        self.assertIn("←/→ pane", joined)
        # Pick ollama -> qwen3-coder via sidebar navigation.
        app._on_input(Key(LEFT))
        app._on_input(Key(DOWN))
        app._on_input(Key(DOWN))
        app._on_input(Key(RIGHT))
        app._on_input(Key(ENTER))
        self.assertIsNone(app.model_picker)
        self.assertEqual(
            client.calls[-1],
            ("config.set", {"key": "model", "value": "qwen3-coder --provider ollama --session", "session_id": SID}),
        )

    def test_older_hermes_rejecting_include_unconfigured_retries_silently(self) -> None:
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        self.assertEqual(client.calls, [("model.options", {"session_id": SID, "include_unconfigured": True})])
        type_text(app, "qwen")  # typed while loading: must survive the retry!
        answer(app, client, None, {"code": 4000, "message": "Extra inputs are not permitted: include_unconfigured"})
        # Retried once without include_unconfigured, keeping picker loading and emitting zero warning notice.
        self.assertEqual(
            client.calls,
            [
                ("model.options", {"session_id": SID, "include_unconfigured": True}),
                ("model.options", {"session_id": SID}),
            ],
        )
        self.assertIsNotNone(app.model_picker)
        self.assertTrue(app.model_picker.loading)
        self.assertEqual(app.model_picker.query, "qwen")
        self.assertEqual(notices(app), [])
        answer(app, client, RICH_OPTIONS)
        self.assertFalse(app.model_picker.loading)
        self.assertEqual([r.model for r in app.model_picker.visible()], ["qwen3-coder"])
        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.model_picker)

    def test_dismissing_loading_picker_suppresses_speculative_param_error_notice(self) -> None:
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.model_picker)
        answer(app, client, None, {"code": 4000, "message": "Extra inputs are not permitted: include_unconfigured"})
        self.assertEqual(notices(app), [])
        self.assertEqual(len(client.calls), 1)


class ReviewerRegressionTests(unittest.TestCase):
    def test_compact_mode_ignores_invisible_sidebar_and_kind_keys(self) -> None:
        picker = make_explorer()
        picker.lines(80, DEFAULT_THEME, 14)
        self.assertTrue(picker.compact_mode)
        picker.handle_key(Key(LEFT))
        self.assertEqual(picker.pane, PANE_MODELS)
        picker.handle_key(Key(TAB))
        self.assertEqual(picker.kind, KIND_ALL)
        # Resizing from explorer down to compact clears hidden pane/provider/kind filters.
        picker.explorer_lines(116, DEFAULT_THEME, 22)
        picker.handle_key(Key(LEFT))
        picker.handle_key(Key(DOWN))
        picker.handle_key(Key(TAB))
        self.assertEqual((picker.pane, picker.selected_provider, picker.kind), (PANE_PROVIDERS, "anthropic", KIND_REASONING))
        picker.lines(80, DEFAULT_THEME, 14)
        self.assertEqual((picker.pane, picker.selected_provider, picker.kind), (PANE_MODELS, "", KIND_ALL))

    def test_all_models_header_count_does_not_double_count_recent_and_featured_order_is_stable(self) -> None:
        picker = make_explorer(recent=[("claude-opus-5-5", "anthropic"), ("qwen3-coder", "ollama")])
        rendered = lines_text(picker.explorer_lines(116, DEFAULT_THEME, 22))
        self.assertIn("All models · 7 models", rendered[1])
        # Featured-second provider: visible() order must match before and after explorer_lines().
        opts = {
            "model": "m-plain",
            "provider": "acme",
            "providers": [{
                "slug": "acme",
                "name": "Acme",
                "authenticated": True,
                "models": ["m-plain", "m-star"],
                "featured_models": ["m-star"],
            }],
        }
        p = make_explorer(opts)
        p.handle_key(Key(LEFT))
        p.handle_key(Key(DOWN))
        before = [r.model for r in p.visible()]
        p.explorer_lines(116, DEFAULT_THEME, 22)
        after = [r.model for r in p.visible()]
        self.assertEqual(before, ["m-star", "m-plain"])
        self.assertEqual(before, after)

    def test_running_model_on_unconfigured_provider_stays_unconfigured_and_reconnectable(self) -> None:
        opts = {
            "model": "deepseek-chat",
            "provider": "deepseek",
            "providers": [
                {
                    "slug": "deepseek",
                    "name": "DeepSeek",
                    "authenticated": False,
                    "auth_type": "api_key",
                    "key_env": "DEEPSEEK_API_KEY",
                    "models": [],
                },
            ],
        }
        picker = make_explorer(opts)
        entries = picker.providers
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0].authenticated)
        self.assertFalse(entries[0].is_current)
        self.assertEqual(entries[0].model_count, 0)
        self.assertEqual(picker.rows, [])
        self.assertTrue(ModelPicker.can_inline_connect(entries[0]))

    def test_running_model_on_unlisted_provider_still_synthesizes_current_row(self) -> None:
        opts = {
            "model": "custom-model",
            "provider": "custom-gw",
            "providers": [
                {"slug": "anthropic", "name": "Anthropic", "authenticated": True, "models": ["claude-opus-5-5"]},
            ],
        }
        picker = make_explorer(opts)
        self.assertEqual(picker.rows[0].model, "custom-model")
        self.assertEqual(picker.rows[0].provider, "custom-gw")
        self.assertTrue(picker.rows[0].current)
        entry = next(p for p in picker.providers if p.slug == "custom-gw")
        self.assertTrue(entry.authenticated)
        self.assertTrue(entry.is_current)
        self.assertEqual(entry.model_count, 1)

    def test_malformed_api_url_and_non_finite_numbers_do_not_crash(self) -> None:
        bad = {
            "model": "m1",
            "provider": "broken",
            "providers": [{
                "slug": "broken",
                "name": "Broken",
                "api_url": "http://[::1",
                "models": ["m1"],
                "capabilities": {"m1": {"context_length": float("inf"), "max_output_tokens": float("nan")}},
                "usage_multipliers": {"m1": float("inf")},
                "usage": {"windows": [{"label": "5h", "used_percent": float("nan")}]},
            }],
        }
        rows = model_rows(bad)
        entries = provider_entries(bad, rows)
        self.assertEqual(rows[0].context_length, 0)
        self.assertIsNone(rows[0].usage_multiplier)
        self.assertEqual(entries[0].usage_summary, "")

    def test_nfd_hangul_search_overflow_never_splits_grapheme_cluster(self) -> None:
        import unicodedata

        picker = make_explorer()
        picker.query = unicodedata.normalize("NFD", "테스트검색어" * 20)
        rendered = lines_text(picker.explorer_lines(96, DEFAULT_THEME, 18))
        search_line = rendered[3]
        self.assertIn("…", search_line)
        # NFC-normalized output has no stray decomposed Hangul jamo (U+1100..U+11FF).
        self.assertFalse(any(0x1100 <= ord(ch) <= 0x11FF for ch in search_line), search_line)


if __name__ == "__main__":
    unittest.main()
