"""Tests for Phase 2 + Phase 3 of the TUI Model Explorer:

- Phase 2A: Integrated `Roles` sidebar view inside `/model` (read-only OMH chains, fuzzy filter,
  aligned columns, Enter launches `/omh-model`, compact-mode isolation).
- Phase 2B: Observed `TTFT` & `tok/s` telemetry (`omh.tui.model_speed`, live `App` recording on
  normal turn completion without fabrication, aligned speed columns & detail bar).
- Phase 3: Inline masked `model.save_key` connect (zero plaintext echo, live merge, error / `-32601`
  fallback), 2-press `Ctrl+D` `model.disconnect`, and extended `embedding` / `image` kind filters.
"""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from _test_temp_root import make_test_tempdir
from _tui_lines import lines_text
from test_tui_model_explorer import RICH_OPTIONS, make_explorer
from test_tui_modes import SID, answer, drawn, make_app, notices
from test_tui_muscle_memory import send
from omh.tui.gateway import Event
from omh.tui.keys import BACKSPACE, CHAR, DOWN, ENTER, ESCAPE, LEFT, RIGHT, TAB, UP, Key, Paste
from omh.tui.model_picker import (
    CURRENT_MARK,
    DISCONNECT_PROVIDER,
    KEY_ENTRY_KEYS,
    KIND_ALL,
    KIND_EMBEDDING,
    KIND_IMAGE,
    KIND_VISION,
    MASK_GLYPH,
    OPEN_ROLES,
    PANE_MODELS,
    PANE_PROVIDERS,
    ROLES_MARK,
    SAVE_KEY,
    UNCONFIGURED_MARK,
    ModelPicker,
    ProviderEntry,
    RoleRow,
    model_rows,
    provider_entries,
)
from omh.tui.model_speed import (
    EMA_ALPHA,
    MAX_ENTRIES,
    SCHEMA as SPEED_SCHEMA,
    SpeedStat,
    compact_tps,
    compact_ttft,
    read_speed_stats,
    record_speed_sample,
    speed_path,
)
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import cell_width

SAMPLE_ROLES = [
    RoleRow("deep", "Deep reasoning and architecture", "Claude Opus 4.6", "high", "■■■□", "customized", True),
    RoleRow("quick", "Fast edits and small lookups", "Claude Haiku 4.5", "low", "■□□□", "built-in", False),
    RoleRow("writing", "Docs and clear prose", "GPT-5.4", "medium", "■■□□", "built-in", False),
]


def ctrl(char: str) -> Key:
    return Key(CHAR, char, ctrl=True)


# ── Phase 2A: Roles view ──────────────────────────────────────────────────────────────────────────


class RolesViewTests(unittest.TestCase):
    def _picker_with_roles(self) -> ModelPicker:
        rows = model_rows(RICH_OPTIONS)
        return ModelPicker(
            rows,
            current="claude-opus-5-5",
            providers=provider_entries(RICH_OPTIONS, rows),
            roles=list(SAMPLE_ROLES),
        )

    def test_sidebar_shows_roles_entry_above_all_models_and_defaults_to_all_models(self) -> None:
        picker = self._picker_with_roles()
        # Default selection is `All models` (index 1), not `Roles` (index 0).
        self.assertFalse(picker.roles_active)
        self.assertEqual(picker.provider_index, 1)
        rendered = picker.explorer_lines(120, DEFAULT_THEME, 22)
        joined = "\n".join(lines_text(rendered))
        self.assertIn(f"{ROLES_MARK} Roles", joined)
        self.assertIn("1/3", joined)
        self.assertLess(joined.index("Roles"), joined.index("All models"))
        for line in rendered:
            self.assertLessEqual(cell_width("".join(s.text for s in line)), 120)

    def test_selecting_roles_renders_columns_filters_fuzzy_and_enter_opens_omh_model(self) -> None:
        picker = self._picker_with_roles()
        picker.handle_key(Key(LEFT))
        picker.handle_key(Key(UP))  # All models (1) -> Roles (0)
        self.assertTrue(picker.roles_active)
        picker.handle_key(Key(RIGHT))  # Focus right pane
        self.assertEqual(picker.pane, PANE_MODELS)

        rendered = picker.explorer_lines(126, DEFAULT_THEME, 20)
        lines = lines_text(rendered)
        joined = "\n".join(lines)
        self.assertIn("Roles · 3 categories (1 customized)", joined)
        self.assertIn("deep", joined)
        self.assertIn("Claude Opus 4.6", joined)
        self.assertIn("■■■□", joined)
        self.assertIn("customized", joined)
        self.assertIn("built-in", joined)
        self.assertIn("deep · Deep reasoning and architecture · Enter opens /omh-model to edit", lines[-2])
        for line in rendered:
            self.assertLessEqual(cell_width("".join(s.text for s in line)), 126)

        # Fuzzy filter by purpose/model narrows role rows.
        for ch in "prose":
            picker.handle_key(Key(CHAR, ch))
        self.assertEqual([r.category for r in picker.visible_roles()], ["writing"])
        # Tab does not error or break Roles view.
        self.assertIsNone(picker.handle_key(Key(TAB)))
        self.assertTrue(picker.roles_active)
        # Enter opens `/omh-model`.
        action = picker.handle_key(Key(ENTER))
        assert action is not None
        self.assertEqual(action.kind, OPEN_ROLES)

    def test_compact_mode_ignores_roles_and_resets_roles_active_on_resize(self) -> None:
        picker = self._picker_with_roles()
        picker.explorer_lines(120, DEFAULT_THEME, 20)
        picker.handle_key(Key(LEFT))
        picker.handle_key(Key(UP))
        self.assertTrue(picker.roles_active)

        compact = lines_text(picker.lines(80, DEFAULT_THEME, 14))
        self.assertFalse(picker.roles_active)
        self.assertFalse(picker.explorer_active)
        self.assertTrue(compact[0].startswith(" Model ("))
        self.assertNotIn(f"{ROLES_MARK} Roles", "\n".join(compact))

    def test_app_loads_roles_readonly_and_enter_launches_omh_model(self) -> None:
        home = Path(self.enterContext(make_test_tempdir("omh-roles-view-"))) / ".omh"
        opened_chains: list[int] = []

        def fake_pick_chains(_environ, _theme, *, read_key, write, width):
            opened_chains.append(width)
            return "Cancelled; unchanged."

        app, client = make_app(
            rows=36,
            cols=124,
            environ={"OMH_HOME": str(home)},
            pick_model_chains=fake_pick_chains,
        )
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        # Read-only check: opening `/model` wrote nothing to OMH_HOME.
        self.assertFalse(home.exists())
        assert app.model_picker is not None
        self.assertTrue(app.model_picker.roles)

        screen = "\n".join(drawn(app))
        self.assertIn(f"{ROLES_MARK} Roles", screen)
        # Navigate left -> up to Roles -> right -> Enter launches `/omh-model`.
        app._on_input(Key(LEFT))
        app._on_input(Key(UP))
        self.assertTrue(app.model_picker.roles_active)
        app._on_input(Key(RIGHT))
        app._on_input(Key(ENTER))
        self.assertIsNone(app.model_picker)
        self.assertEqual(opened_chains, [124])


# ── Phase 2B: Observed TTFT & tok/s telemetry ─────────────────────────────────────────────────────


class ModelSpeedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(make_test_tempdir("omh-model-speed-"))) / ".omh"

    def test_formatters_and_invalid_inputs(self) -> None:
        self.assertEqual(compact_ttft(0.42), "420ms")
        self.assertEqual(compact_ttft(0.9999), "1.0s")
        self.assertEqual(compact_ttft(1.4), "1.4s")
        self.assertEqual(compact_ttft(12.3), "12s")
        self.assertEqual(compact_tps(66.2), "~66t/s")
        self.assertEqual(compact_tps(4.56), "~4.6t/s")
        for bad in (None, 0, -1.0, float("nan"), float("inf"), float("-inf"), True, False):
            self.assertEqual(compact_ttft(bad), "")  # type: ignore[arg-type]
            self.assertEqual(compact_tps(bad), "")  # type: ignore[arg-type]

    def test_ema_persistence_bounding_and_validation(self) -> None:
        self.assertTrue(record_speed_sample(self.home, "claude-opus-5-5", "anthropic", 1.0, 50.0))
        stats = read_speed_stats(self.home)
        first = stats[("claude-opus-5-5", "anthropic")]
        self.assertEqual((first.ttft_s, first.tok_per_s, first.samples), (1.0, 50.0, 1))

        self.assertTrue(record_speed_sample(self.home, "claude-opus-5-5", "anthropic", 2.0, 100.0))
        second = read_speed_stats(self.home)[("claude-opus-5-5", "anthropic")]
        self.assertAlmostEqual(second.ttft_s, EMA_ALPHA * 2.0 + (1 - EMA_ALPHA) * 1.0, places=3)
        self.assertAlmostEqual(second.tok_per_s, EMA_ALPHA * 100.0 + (1 - EMA_ALPHA) * 50.0, places=1)
        self.assertEqual(second.samples, 2)

        raw = json.loads(speed_path(self.home).read_text(encoding="utf-8"))
        self.assertEqual(raw["schema_version"], SPEED_SCHEMA)

        # Reject non-finite / negative / bool / unsafe names without corrupting existing store.
        self.assertFalse(record_speed_sample(self.home, "claude-opus-5-5", "anthropic", float("nan"), 50.0))
        self.assertFalse(record_speed_sample(self.home, "claude-opus-5-5", "anthropic", 1.0, float("inf")))
        self.assertFalse(record_speed_sample(self.home, "bad --flag", "anthropic", 1.0, 50.0))
        self.assertFalse(record_speed_sample(self.home, "claude-opus-5-5", "anthropic", True, 50.0))  # type: ignore[arg-type]

        # Bounded to MAX_ENTRIES (100), evicting oldest entries.
        for idx in range(MAX_ENTRIES + 5):
            self.assertTrue(record_speed_sample(self.home, f"model-{idx}", "acme", 0.5, 40.0))
        bounded = read_speed_stats(self.home)
        self.assertEqual(len(bounded), MAX_ENTRIES)
        self.assertIn((f"model-{MAX_ENTRIES + 4}", "acme"), bounded)
        self.assertNotIn(("claude-opus-5-5", "anthropic"), bounded)

    def test_explorer_renders_aligned_speed_columns_and_detail_bar(self) -> None:
        speed = {("claude-opus-5-5", "anthropic"): SpeedStat(ttft_s=1.4, tok_per_s=66.0, samples=3)}
        rows = model_rows(RICH_OPTIONS, speed_stats=speed)
        picker = ModelPicker(
            rows,
            current="claude-opus-5-5",
            providers=provider_entries(RICH_OPTIONS, rows),
            speed_stats=speed,
        )
        rendered = picker.explorer_lines(124, DEFAULT_THEME, 22)
        lines = lines_text(rendered)
        joined = "\n".join(lines)
        self.assertIn("1.4s", joined)
        self.assertIn("~66t/s", joined)
        self.assertIn("TTFT 1.4s · ~66t/s", lines[-2])
        for line in rendered:
            self.assertLessEqual(cell_width("".join(s.text for s in line)), 124)

    def test_app_records_observed_speed_on_normal_turn_and_never_fabricates(self) -> None:
        now = [100.0]
        app, client = make_app(
            rows=36,
            cols=124,
            clock=lambda: now[0],
            environ={"OMH_HOME": str(self.home)},
        )
        app._adopt_session({"session_id": SID, "info": {"model": "claude-opus-5-5", "provider": "anthropic"}})

        # Normal turn: start at 100.0, first token at 101.2 (TTFT 1.2s), finish at 103.2 (2.0s decode), 120 output tokens -> 60 tok/s.
        app._send_prompt("hello")
        app._on_event(Event("message.start", SID, {}))
        now[0] = 101.2
        app._on_event(Event("message.delta", SID, {"text": "Hi"}))
        now[0] = 103.2
        app._on_event(Event("message.complete", SID, {"status": "complete", "usage": {"output": 120, "calls": 1}}))

        recorded = read_speed_stats(self.home)
        stat = recorded[("claude-opus-5-5", "anthropic")]
        self.assertAlmostEqual(stat.ttft_s, 1.2, places=3)
        self.assertAlmostEqual(stat.tok_per_s, 60.0, places=1)
        self.assertEqual(stat.samples, 1)

        # Turn without usage output tokens must NOT fabricate or alter samples.
        now[0] = 200.0
        app._send_prompt("no usage")
        app._on_event(Event("message.start", SID, {}))
        now[0] = 201.0
        app._on_event(Event("message.delta", SID, {"text": "ok"}))
        now[0] = 202.0
        app._on_event(Event("message.complete", SID, {"status": "complete"}))
        self.assertEqual(read_speed_stats(self.home)[("claude-opus-5-5", "anthropic")].samples, 1)

        # Errored turn must NOT record speed even when usage is present.
        now[0] = 300.0
        app._send_prompt("error turn")
        app._on_event(Event("message.start", SID, {}))
        now[0] = 301.0
        app._on_event(Event("message.delta", SID, {"text": "err"}))
        now[0] = 302.0
        app._on_event(Event("message.complete", SID, {"status": "error", "usage": {"output": 200, "calls": 2}}))
        self.assertEqual(read_speed_stats(self.home)[("claude-opus-5-5", "anthropic")].samples, 1)

        # Opening `/model` surfaces the observed speed directly in the explorer!
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        screen = "\n".join(drawn(app))
        self.assertIn("1.2s", screen)
        self.assertIn("~60t/s", screen)


# ── Phase 3: Inline API-Key Connect, 2-Press Ctrl+D Disconnect, Extended Kinds ────────────────────


class Phase3InlineConnectDisconnectTests(unittest.TestCase):
    def test_inline_masked_key_entry_never_echoes_plaintext_and_wipes_buffer(self) -> None:
        picker = make_explorer()
        picker.explorer_lines(116, DEFAULT_THEME, 22)
        picker.handle_key(Key(LEFT))
        for _ in range(4):  # deepseek (api_key, DEEPSEEK_API_KEY)
            picker.handle_key(Key(DOWN))
        self.assertEqual(picker.selected_provider, "deepseek")
        # Pressing Enter from sidebar opens inline key entry.
        self.assertIsNone(picker.handle_key(Key(ENTER)))
        self.assertEqual(picker.key_entry_slug, "deepseek")
        self.assertEqual(picker.keys(), KEY_ENTRY_KEYS)

        secret = "sk-super-secret-987654"
        picker.handle_key(Paste(secret + "\n"))
        picker.handle_key(Key(BACKSPACE))
        picker.handle_key(Key(CHAR, "4"))

        rendered = picker.explorer_lines(116, DEFAULT_THEME, 22)
        joined = "\n".join(lines_text(rendered))
        self.assertIn("DEEPSEEK_API_KEY", joined)
        self.assertIn(MASK_GLYPH * len(secret), joined)
        self.assertNotIn("sk-super", joined)
        self.assertNotIn("987654", joined)
        self.assertNotIn("sk-super", repr(picker))
        self.assertIsNotNone(picker.caret)

        # Esc cancels key entry back to browsing without closing picker, and wipes buffer.
        self.assertIsNone(picker.handle_key(Key(ESCAPE)))
        self.assertEqual(picker.key_entry_slug, "")
        self.assertEqual(picker.key_buffer, "")

        # `c` on right pane also opens key entry; Enter submits SAVE_KEY and wipes buffer immediately.
        picker.handle_key(Key(CHAR, "c"))
        self.assertEqual(picker.key_entry_slug, "deepseek")
        picker.handle_key(Paste(secret))
        action = picker.handle_key(Key(ENTER))
        assert action is not None
        self.assertEqual(action.kind, SAVE_KEY)
        self.assertEqual(action.provider_slug, "deepseek")
        self.assertEqual(action.secret, secret)
        self.assertNotIn("sk-super", repr(action))
        self.assertEqual(picker.key_buffer, "")
        self.assertEqual(picker.key_entry_slug, "")

    def test_app_inline_connect_merges_live_provider_and_handles_older_hermes_error(self) -> None:
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)  # activates explorer mode

        # Navigate to deepseek and submit masked API key.
        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-live-deepseek-key"))
        app._on_input(Key(ENTER))

        self.assertEqual(
            client.calls[-1],
            ("model.save_key", {"slug": "deepseek", "api_key": "sk-live-deepseek-key", "session_id": SID}),
        )
        # While in flight, picker stays open and shows Connecting DeepSeek…
        self.assertIsNotNone(app.model_picker)
        self.assertIn("Connecting DeepSeek", "\n".join(drawn(app)))

        # Older Hermes `-32601` error shows inline notice without ending session or closing picker!
        answer(app, client, None, {"code": -32601, "message": "Method not found: model.save_key"})
        self.assertIsNone(app.exit_code)
        self.assertIsNotNone(app.model_picker)
        self.assertIn("hermes model", app.model_picker.notice)
        self.assertEqual(notices(app), [])

        # Now test successful connect -> live merge into open picker!
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-live-deepseek-key-2"))
        app._on_input(Key(ENTER))
        answer(app, client, {
            "provider": {
                "slug": "deepseek",
                "name": "DeepSeek",
                "authenticated": True,
                "models": ["deepseek-chat", "deepseek-reasoner"],
                "capabilities": {
                    "deepseek-reasoner": {"reasoning": True, "fast": False},
                    "deepseek-chat": {"reasoning": False, "fast": True},
                },
                "pricing": {
                    "deepseek-chat": {"input": "$0.28", "output": "$0.42", "free": False},
                },
            },
        })
        self.assertIsNotNone(app.model_picker)
        self.assertEqual(app.model_picker.selected_provider, "deepseek")
        self.assertEqual(app.model_picker.pane, PANE_MODELS)
        self.assertEqual([r.model for r in app.model_picker.visible()], ["deepseek-chat", "deepseek-reasoner"])
        screen = "\n".join(drawn(app))
        self.assertIn(f"{CURRENT_MARK} deepseek", screen)
        self.assertIn("deepseek-reasoner", screen)
        self.assertNotIn("sk-live-deepseek", screen)

    def test_two_press_ctrl_d_disconnect_arm_cancel_and_live_flip(self) -> None:
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)

        # Select anthropic in sidebar (All models -> anthropic).
        app._on_input(Key(LEFT))
        self.assertEqual(app.model_picker.pane, PANE_PROVIDERS)
        app._on_input(Key(DOWN))
        self.assertEqual(app.model_picker.selected_provider, "anthropic")

        # First Ctrl+D arms with warning prompt; does not send RPC yet.
        app._on_input(ctrl("d"))
        self.assertEqual(app.model_picker.disconnect_armed, "anthropic")
        self.assertIn("Press Ctrl+D again to disconnect Anthropic", app.model_picker.notice)
        self.assertEqual(client.calls[-1][0], "model.options")

        # Any other key cancels the arm!
        app._on_input(Key(RIGHT))
        self.assertEqual(app.model_picker.disconnect_armed, "")
        app._on_input(Key(LEFT))

        # Two consecutive Ctrl+D presses send `model.disconnect`.
        app._on_input(ctrl("d"))
        app._on_input(ctrl("d"))
        self.assertEqual(client.calls[-1], ("model.disconnect", {"slug": "anthropic", "session_id": SID}))
        self.assertIn("Disconnecting Anthropic", app.model_picker.notice)

        # Older Hermes `-32601` error keeps session alive and reports cleanly on picker notice.
        answer(app, client, None, {"code": -32601, "message": "Method not found: model.disconnect"})
        self.assertIsNone(app.exit_code)
        self.assertIsNotNone(app.model_picker)
        self.assertIn("hermes model", app.model_picker.notice)

        # Retry disconnect: on success, provider flips from ● to ○ in the live open picker.
        app._on_input(ctrl("d"))
        app._on_input(ctrl("d"))
        answer(app, client, {"slug": "anthropic", "name": "Anthropic", "disconnected": True})
        self.assertIsNotNone(app.model_picker)
        anthropic_entry = next(p for p in app.model_picker.providers if p.slug == "anthropic")
        self.assertFalse(anthropic_entry.authenticated)
        self.assertEqual(anthropic_entry.model_count, 0)
        screen = "\n".join(drawn(app))
        self.assertIn(f"{UNCONFIGURED_MARK} anthropic", screen)

        # Direct picker unit check for DISCONNECT_PROVIDER action.
        picker = make_explorer()
        picker.explorer_lines(116, DEFAULT_THEME, 20)
        picker.handle_key(Key(LEFT))
        picker.handle_key(Key(DOWN))  # anthropic
        self.assertIsNone(picker.handle_key(ctrl("d")))
        action = picker.handle_key(ctrl("d"))
        assert action is not None
        self.assertEqual((action.kind, action.provider_slug), (DISCONNECT_PROVIDER, "anthropic"))

    def test_ctrl_d_refuses_user_defined_and_auth_none_providers(self) -> None:
        picker = ModelPicker(
            rows=[model_rows(RICH_OPTIONS)[0]],
            current="claude-opus-5-5",
            providers=[
                ProviderEntry(slug="custom-gw", name="Custom GW", authenticated=True, is_user_defined=True, model_count=1),
                ProviderEntry(slug="local-none", name="Local", authenticated=True, auth_type="none", model_count=1),
            ],
        )
        picker.explorer_lines(116, DEFAULT_THEME, 20)
        picker.handle_key(Key(LEFT))
        picker.handle_key(Key(DOWN))  # custom-gw
        self.assertIsNone(picker.handle_key(ctrl("d")))
        self.assertEqual(picker.disconnect_armed, "")
        self.assertIn("cannot be disconnected", picker.notice)

        picker.handle_key(Key(DOWN))  # local-none
        self.assertIsNone(picker.handle_key(ctrl("d")))
        self.assertEqual(picker.disconnect_armed, "")
        self.assertIn("cannot be disconnected", picker.notice)

    def test_extended_kind_filters_detect_embedding_and_image_only_when_offered(self) -> None:
        # RICH_OPTIONS has no embedding or image models -> neither pill is added.
        base = make_explorer()
        self.assertNotIn(KIND_EMBEDDING, base.available_kinds())
        self.assertNotIn(KIND_IMAGE, base.available_kinds())

        extended_opts = {
            "model": "text-chat",
            "provider": "openai",
            "providers": [{
                "slug": "openai",
                "name": "OpenAI",
                "authenticated": True,
                "models": ["text-chat", "text-embedding-3-large", "gpt-image-1"],
                "capabilities": {
                    "text-chat": {"vision": True, "reasoning": True},
                    "text-embedding-3-large": {"embedding": True},
                    "gpt-image-1": {"image_generation": True},
                },
            }],
        }
        picker = make_explorer(extended_opts)
        kinds = picker.available_kinds()
        self.assertIn(KIND_VISION, kinds)
        self.assertIn(KIND_EMBEDDING, kinds)
        self.assertIn(KIND_IMAGE, kinds)

        picker.kind = KIND_EMBEDDING
        self.assertEqual([r.model for r in picker.visible()], ["text-embedding-3-large"])
        picker.kind = KIND_IMAGE
        self.assertEqual([r.model for r in picker.visible()], ["gpt-image-1"])
        picker.kind = KIND_ALL
        self.assertEqual(len(picker.visible()), 3)


# ── Review regression tests (all 5 findings) ──────────────────────────────────────────────────────


class ReviewRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(make_test_tempdir("omh-p2-p3-review-"))) / ".omh"

    def test_stale_model_provider_cleared_when_session_info_changes_model_without_provider(self) -> None:
        now = [10.0]
        app, _client = make_app(clock=lambda: now[0], environ={"OMH_HOME": str(self.home)})
        app._adopt_session({"session_id": SID, "info": {"model": "claude-opus-5-5", "provider": "anthropic"}})
        self.assertEqual(app.model_provider, "anthropic")

        # Model changes without naming provider -> stale provider must be cleared so speed isn't misattributed.
        app._on_event(Event("session.info", SID, {"model": "gpt-5.4"}))
        self.assertEqual(app.model, "gpt-5.4")
        self.assertEqual(app.model_provider, "")

        app._send_prompt("hi")
        app._on_event(Event("message.start", SID, {}))
        now[0] = 11.0
        app._on_event(Event("message.delta", SID, {"text": "hello"}))
        now[0] = 12.0
        app._on_event(Event("message.complete", SID, {"status": "complete", "usage": {"output": 80, "calls": 1}}))
        self.assertEqual(read_speed_stats(self.home), {})

    def test_speed_skips_waited_tool_multicall_interrupted_and_stale_info_usage_turns(self) -> None:
        now = [100.0]
        app, _client = make_app(clock=lambda: now[0], environ={"OMH_HOME": str(self.home)})
        app._adopt_session({"session_id": SID, "info": {"model": "claude-opus-5-5", "provider": "anthropic"}})

        def run_turn(
            *,
            waited: float = 0.0,
            tool: bool = False,
            calls: int = 1,
            interrupting: bool = False,
            info_usage_only: bool = False,
        ) -> None:
            now[0] += 10.0
            app._send_prompt("go")
            app._on_event(Event("message.start", SID, {}))
            if waited:
                app.turn_waited = waited
            now[0] += 1.0
            app._on_event(Event("message.delta", SID, {"text": "hi"}))
            if tool:
                app._on_event(Event("tool.start", SID, {"id": "t1", "name": "read_file"}))
            if info_usage_only:
                app.usage_restarts = True
                app._on_event(Event("session.info", SID, {"model": "claude-opus-5-5", "usage": {"output": 50, "calls": 1}}))
            if interrupting:
                app.interrupting = True
            now[0] += 2.0
            payload: dict[str, object] = {"status": "complete"}
            if not info_usage_only:
                payload["usage"] = {"output": 100, "calls": calls}
            app._on_event(Event("message.complete", SID, payload))
            app.interrupting = False

        run_turn(waited=5.0)
        run_turn(tool=True)
        run_turn(calls=2)
        run_turn(interrupting=True)
        run_turn(info_usage_only=True)
        self.assertEqual(read_speed_stats(self.home), {})

    def test_respawn_session_switch_and_failed_send_clear_picker_lifecycle(self) -> None:
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)

        # Start an inline connect call, then simulate gateway respawn (`_settle_lost_calls`).
        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-respawn-key"))
        app._on_input(Key(ENTER))
        self.assertEqual(app.model_picker.busy_provider, "deepseek")

        app._settle_lost_calls()
        self.assertEqual(app.model_picker.busy_provider, "")
        self.assertEqual(app.model_picker.busy_message, "")
        self.assertEqual(app.model_picker.notice, "")

        # `_request` returning None clears busy_provider, busy_message, AND notice cleanly.
        orig_request = app._request
        app._request = lambda *args, **kwargs: None  # type: ignore[method-assign]
        try:
            app._model_save_key(app.model_picker, "deepseek", "sk-noop")
            self.assertEqual(app.model_picker.busy_provider, "")
            self.assertEqual(app.model_picker.busy_message, "")
            self.assertEqual(app.model_picker.notice, "")
            app._model_disconnect(app.model_picker, "anthropic")
            self.assertEqual(app.model_picker.busy_provider, "")
            self.assertEqual(app.model_picker.busy_message, "")
            self.assertEqual(app.model_picker.notice, "")
        finally:
            app._request = orig_request  # type: ignore[method-assign]

        # Switching sessions (`_adopt_session`) wipes any in-progress secret buffer and closes picker.
        picker = app.model_picker
        picker._start_key_entry(next(p for p in picker.providers if p.slug == "deepseek"))
        picker.handle_key(Paste("sk-half-typed"))
        self.assertTrue(picker.key_buffer)
        app._adopt_session({"session_id": "live-2", "info": {"model": "claude-opus-5-5", "provider": "anthropic"}})
        self.assertIsNone(app.model_picker)
        self.assertEqual(picker.key_buffer, "")
        self.assertEqual(picker.key_entry_slug, "")

    def test_speed_rounding_floor_and_compact_tps_bounds(self) -> None:
        self.assertEqual(compact_tps(0.01), "~<0.1t/s")
        self.assertEqual(compact_tps(0.09), "~<0.1t/s")
        self.assertEqual(compact_tps(9.96), "~10t/s")
        self.assertEqual(compact_tps(9.94), "~9.9t/s")

        # Sub-floor tiny values must return False and never erase an existing valid EMA.
        self.assertFalse(record_speed_sample(self.home, "m1", "p1", 1e-6, 50.0))
        self.assertFalse(record_speed_sample(self.home, "m1", "p1", 0.5, 0.001))
        self.assertEqual(read_speed_stats(self.home), {})
        self.assertTrue(record_speed_sample(self.home, "m1", "p1", 0.5, 50.0))
        before = read_speed_stats(self.home)[("m1", "p1")]
        self.assertEqual((before.ttft_s, before.tok_per_s, before.samples), (0.5, 50.0, 1))

    def test_hermes_contract_provider_edge_cases(self) -> None:
        # `can_inline_connect` requires auth_type in ("", "api_key") AND key_env set.
        self.assertTrue(ModelPicker.can_inline_connect(
            ProviderEntry(slug="ds", name="DS", authenticated=False, auth_type="api_key", key_env="DS_KEY")
        ))
        self.assertTrue(ModelPicker.can_inline_connect(
            ProviderEntry(slug="ds", name="DS", authenticated=False, auth_type="", key_env="DS_KEY")
        ))
        self.assertFalse(ModelPicker.can_inline_connect(
            ProviderEntry(slug="ds", name="DS", authenticated=False, auth_type="api_key", key_env="")
        ))
        self.assertFalse(ModelPicker.can_inline_connect(
            ProviderEntry(slug="gg", name="GG", authenticated=False, auth_type="oauth", key_env="GG_KEY")
        ))

        # `can_inline_disconnect` excludes none, local, and virtual auth types.
        for excluded in ("none", "local", "virtual"):
            self.assertFalse(ModelPicker.can_inline_disconnect(
                ProviderEntry(slug="p", name="P", authenticated=True, auth_type=excluded)
            ))

        # `apply_connected_provider` preserves key_env and auth_type when Hermes returns explicit None.
        picker = make_explorer()
        picker.apply_connected_provider({
            "slug": "deepseek",
            "name": "DeepSeek",
            "authenticated": True,
            "key_env": None,
            "auth_type": None,
            "models": ["deepseek-chat"],
        })
        ds = next(p for p in picker.providers if p.slug == "deepseek")
        self.assertEqual(ds.key_env, "DEEPSEEK_API_KEY")
        self.assertEqual(ds.auth_type, "api_key")


if __name__ == "__main__":
    unittest.main()
