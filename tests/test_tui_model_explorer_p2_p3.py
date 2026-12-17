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
    KIND_FAST,
    KIND_IMAGE,
    KIND_REASONING,
    KIND_VISION,
    MASK_GLYPH,
    NON_INLINE_CONNECT_SLUGS,
    NON_INLINE_DISCONNECT_SLUGS,
    OPEN_ROLES,
    PANE_MODELS,
    PANE_PROVIDERS,
    ROLES_MARK,
    SAVE_KEY,
    UNCONFIGURED_MARK,
    ModelPicker,
    ModelRow,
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

    def test_unrepresentable_integers_are_invalid_measurements(self) -> None:
        huge = 10**400
        self.assertEqual(compact_ttft(huge), "")
        self.assertEqual(compact_tps(huge), "")
        self.assertEqual(compact_ttft(-huge), "")
        self.assertFalse(record_speed_sample(self.home, "claude-opus-5-5", "anthropic", huge, 50.0))
        self.assertFalse(record_speed_sample(self.home, "claude-opus-5-5", "anthropic", 1.0, huge))
        # Ordinary finite measurements keep their formatting.
        self.assertEqual(compact_ttft(2), "2.0s")
        self.assertEqual(compact_tps(66), "~66t/s")

    def test_reader_skips_an_oversized_entry_and_keeps_a_valid_one(self) -> None:
        path = speed_path(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        # json.dumps writes the oversized integer as plain digits and json.loads reads it back as an int.
        entries = [
            {"model": "bad-ttft", "provider": "acme", "ttft_s": 10**400, "tok_per_s": 50.0, "samples": 1},
            {"model": "bad-tps", "provider": "acme", "ttft_s": 1.0, "tok_per_s": 10**400, "samples": 1},
            {"model": "good", "provider": "acme", "ttft_s": 1.5, "tok_per_s": 40.0, "samples": 2},
        ]
        path.write_text(json.dumps({"schema_version": SPEED_SCHEMA, "entries": entries}), encoding="utf-8")
        stats = read_speed_stats(self.home)
        self.assertEqual(list(stats), [("good", "acme")])
        self.assertEqual(stats[("good", "acme")], SpeedStat(ttft_s=1.5, tok_per_s=40.0, samples=2))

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


# ── Connect / Disconnect Sync, Secret Safety, and Polish Regression Tests ────────────────────────


class ConnectSyncAndSecretSafetyTests(unittest.TestCase):
    def test_secret_never_leaks_on_respawn_success_during_masked_key_entry(self) -> None:
        from test_tui_respawn import RespawnClient, Spawner, crash, crashing

        secret = "sk-secret-do-not-leak"
        chunks: list[bytes] = []
        tc = self

        class TypingDuringStartClient(RespawnClient):
            def start(self, ready_timeout: float = 60.0, cancel=None) -> Event:
                # User types and pastes the API key while the gateway is respawning!
                chunks.append(f"\x1b[200~{secret}\x1b[201~".encode("utf-8"))
                if cancel is not None:
                    tc.assertFalse(cancel())
                chunks.append(b"extra-secret-tail\r")
                if cancel is not None:
                    tc.assertFalse(cancel())
                # Also feed an incomplete bracketed paste that must be discarded cleanly.
                chunks.append(b"\x1b[200~sk-partial-paste")
                if cancel is not None:
                    tc.assertFalse(cancel())
                return super().start(ready_timeout=ready_timeout, cancel=cancel)

        spawner = Spawner(TypingDuringStartClient())
        app, old, _spawner, _now = crashing(rows=36, cols=120, spawner=spawner)
        app.terminal.read = lambda timeout=0.0: chunks.pop(0) if chunks else b""  # type: ignore[method-assign]

        # Open `/model` and start masked API-key entry for deepseek.
        send(app, "/model")
        answer(app, old, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)
        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        self.assertEqual(app.model_picker.key_entry_slug, "deepseek")
        app._on_input(Paste("sk-already-buffered"))
        picker = app.model_picker

        crash(app, old)

        self.assertIsNone(app.exit_code)
        self.assertIsNone(app.model_picker)
        self.assertEqual(picker.key_entry_slug, "")
        self.assertEqual(picker.key_buffer, "")
        self.assertEqual(app.held_input, [])
        self.assertFalse(app._respawn_drop_input)
        self.assertFalse(app.decoder.holding)

        # Feeding the next loop tick must NEVER replay the secret into the composer!
        app._take_input(b"")
        self.assertEqual(app.composer.text, "")
        self.assertNotIn(secret, app.composer.text)
        self.assertNotIn("sk-partial-paste", app.composer.text)
        self.assertNotIn(secret, app._unsent_text())
        self.assertNotIn(secret, app.farewell)
        self.assertNotIn("extra-secret-tail", app.composer.text)
        said = notices(app)
        self.assertTrue(any("API key entry was cancelled for safety" in line for line in said), said)
        self.assertFalse(any(secret in line for line in said))

    def test_secret_never_leaks_in_farewell_when_respawn_aborted_or_lost(self) -> None:
        from omh.tui.gateway import GatewayCancelled
        from test_tui_respawn import RespawnClient, Spawner, crash, crashing

        secret = "sk-secret-do-not-leak"
        chunks: list[bytes] = []
        tc = self

        class PasteThenCtrlCClient(RespawnClient):
            def start(self, ready_timeout: float = 60.0, cancel=None) -> Event:
                chunks.append(f"\x1b[200~{secret}\x1b[201~".encode("utf-8"))
                if cancel is not None:
                    tc.assertFalse(cancel())
                # Ctrl+C must STILL abort the respawn!
                chunks.append(b"\x03")
                if cancel is not None and cancel():
                    raise GatewayCancelled("cancelled by user")
                return super().start(ready_timeout=ready_timeout, cancel=cancel)

        spawner = Spawner(PasteThenCtrlCClient())
        app, old, _spawner, _now = crashing(rows=36, cols=120, spawner=spawner)
        app.terminal.read = lambda timeout=0.0: chunks.pop(0) if chunks else b""  # type: ignore[method-assign]

        send(app, "/model")
        answer(app, old, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)
        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        self.assertEqual(app.model_picker.key_entry_slug, "deepseek")

        crash(app, old)

        self.assertEqual(app.exit_code, 1)
        self.assertEqual(app.held_input, [])
        self.assertNotIn(secret, app._unsent_text())
        self.assertNotIn(secret, app.farewell)
        self.assertTrue(any("API key entry was cancelled for safety" in line for line in notices(app)))

    def test_direct_lose_gateway_during_key_entry_clears_secret_and_held_input(self) -> None:
        secret = "sk-secret-do-not-leak"
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)
        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        app._on_input(Paste(secret))
        # Even if held_input somehow had captured events while key entry was active, _lose_gateway must drop them.
        app.held_input.append(Paste(secret))
        picker = app.model_picker

        app._lose_gateway("the Hermes gateway exited (code 0)")

        self.assertEqual(app.exit_code, 1)
        self.assertEqual(picker.key_entry_slug, "")
        self.assertEqual(picker.key_buffer, "")
        self.assertEqual(app.held_input, [])
        self.assertNotIn(secret, app._unsent_text())
        self.assertNotIn(secret, app.farewell)
        self.assertTrue(any("API key entry was cancelled for safety" in line for line in notices(app)))

    def test_disconnecting_active_provider_stays_unconfigured_rehydrates_and_allows_immediate_reconnect(self) -> None:
        app, client = make_app(rows=36, cols=120)
        app._adopt_session({"session_id": SID, "info": {"model": "claude-opus-5-5", "provider": "anthropic"}})
        send(app, "/model")
        # Connected anthropic initially omits key_env/auth_type (just like real Hermes connected rows).
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)

        # Disconnect active provider `anthropic` via 2-press Ctrl+D.
        app._on_input(Key(LEFT))
        app._on_input(Key(DOWN))
        self.assertEqual(app.model_picker.selected_provider, "anthropic")
        app._on_input(ctrl("d"))
        app._on_input(ctrl("d"))
        self.assertEqual(client.calls[-1], ("model.disconnect", {"slug": "anthropic", "session_id": SID}))

        # Disconnect succeeds -> immediate local flip with active-model notice + async model.options refresh!
        answer(app, client, {"slug": "anthropic", "name": "Anthropic", "disconnected": True})
        self.assertIn("active model", app.model_picker.notice)
        self.assertIn("pick another model or reconnect", app.model_picker.notice)
        self.assertEqual(
            client.calls[-1],
            ("model.options", {"session_id": SID, "include_unconfigured": True}),
        )

        # Hermes' follow-up model.options still reports session running claude-opus-5-5/anthropic,
        # with anthropic explicitly authenticated=False and now carrying key_env + auth_type!
        rehydrated = {
            "model": "claude-opus-5-5",
            "provider": "anthropic",
            "providers": [
                {
                    "slug": "anthropic",
                    "name": "Anthropic",
                    "authenticated": False,
                    "auth_type": "api_key",
                    "key_env": "ANTHROPIC_API_KEY",
                    "models": [],
                },
                *RICH_OPTIONS["providers"][1:],
            ],
        }
        answer(app, client, rehydrated)

        # Anthropic MUST remain ○ unconfigured (NOT resurrected as ● connected!) and preserve selection/pane/notice.
        anthropic = next(p for p in app.model_picker.providers if p.slug == "anthropic")
        self.assertFalse(anthropic.authenticated)
        self.assertEqual(anthropic.model_count, 0)
        self.assertEqual(anthropic.key_env, "ANTHROPIC_API_KEY")
        self.assertEqual(anthropic.auth_type, "api_key")
        self.assertNotIn("anthropic", {r.provider for r in app.model_picker.rows})
        self.assertEqual(app.model_picker.selected_provider, "anthropic")
        self.assertEqual(app.model_picker.pane, PANE_PROVIDERS)
        self.assertIn("active model", app.model_picker.notice)
        self.assertTrue(ModelPicker.can_inline_connect(anthropic))

        # Immediate reconnect works with Enter right now!
        app._on_input(Key(ENTER))
        self.assertEqual(app.model_picker.key_entry_slug, "anthropic")

    def test_provider_entries_never_overrides_explicit_authenticated_false_and_alias_not_synthesized(self) -> None:
        opts = {
            "model": "qwen-max",
            "provider": "dashscope",
            "providers": [
                {
                    "slug": "alibaba",
                    "aliases": ["dashscope"],
                    "name": "Alibaba",
                    "authenticated": False,
                    "auth_type": "api_key",
                    "key_env": "DASHSCOPE_API_KEY",
                    "models": [],
                },
            ],
        }
        rows = model_rows(opts)
        self.assertEqual(rows, [])
        # Even if a synthetic row were passed manually, explicit authenticated=False wins unconditionally.
        forced_entries = provider_entries(opts, [ModelRow("qwen-max", "alibaba", "Alibaba", True)])
        self.assertEqual(len(forced_entries), 1)
        self.assertFalse(forced_entries[0].authenticated)
        self.assertEqual(forced_entries[0].model_count, 0)
        self.assertFalse(forced_entries[0].is_current)

    def test_save_key_rehydrates_capabilities_siblings_current_mark_and_param_rejected_fallback(self) -> None:
        app, client = make_app(rows=36, cols=120)
        app._adopt_session({"session_id": SID, "info": {"model": "qwen-max", "provider": "alibaba"}})
        initial = {
            "model": "qwen-max",
            "provider": "alibaba",
            "providers": [
                {
                    "slug": "alibaba",
                    "name": "Alibaba",
                    "authenticated": False,
                    "auth_type": "api_key",
                    "key_env": "DASHSCOPE_API_KEY",
                    "models": [],
                },
                {
                    "slug": "alibaba-cn",
                    "name": "Alibaba CN",
                    "authenticated": False,
                    "auth_type": "api_key",
                    "key_env": "DASHSCOPE_API_KEY",
                    "models": [],
                },
            ],
        }
        send(app, "/model")
        answer(app, client, initial)
        assert app.model_picker is not None
        drawn(app)

        # Connect `alibaba`.
        app._on_input(Key(LEFT))
        app._on_input(Key(DOWN))
        self.assertEqual(app.model_picker.selected_provider, "alibaba")
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-dashscope-key"))
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls[-1][0], "model.save_key")

        # `model.save_key` returns bare models list without capabilities/pricing/featured or sibling update.
        answer(app, client, {
            "provider": {
                "slug": "alibaba",
                "name": "Alibaba",
                "authenticated": True,
                "models": ["qwen-max", "qwen-vl"],
            },
        })
        # Immediate local apply marks `qwen-max` current using `self.current_provider` ("alibaba")!
        qwen_max_local = next(r for r in app.model_picker.rows if r.model == "qwen-max")
        self.assertTrue(qwen_max_local.current)
        # Follow-up model.options was dispatched.
        self.assertEqual(
            client.calls[-1],
            ("model.options", {"session_id": SID, "include_unconfigured": True}),
        )

        # Simulate PARAM_REJECTED (4000) fallback -> retries once without include_unconfigured silently.
        answer(app, client, None, {"code": 4000, "message": "Extra inputs are not permitted: include_unconfigured"})
        self.assertEqual(client.calls[-1], ("model.options", {"session_id": SID}))
        self.assertEqual(notices(app), [])

        # Rehydrated options restore full capabilities, pricing, featured, AND shared-env sibling `alibaba-cn`!
        full_after = {
            "model": "qwen-max",
            "provider": "alibaba",
            "providers": [
                {
                    "slug": "alibaba",
                    "name": "Alibaba",
                    "authenticated": True,
                    "models": ["qwen-max", "qwen-vl"],
                    "featured_models": ["qwen-max"],
                    "capabilities": {
                        "qwen-max": {"reasoning": True, "fast": False},
                        "qwen-vl": {"vision": True, "fast": True},
                    },
                    "pricing": {"qwen-max": {"input": "$1.00", "output": "$4.00"}},
                },
                {
                    "slug": "alibaba-cn",
                    "name": "Alibaba CN",
                    "authenticated": True,
                    "models": ["qwen-max-cn"],
                    "capabilities": {"qwen-max-cn": {"reasoning": True}},
                },
            ],
        }
        answer(app, client, full_after)
        self.assertEqual(app.model_picker.selected_provider, "alibaba")
        self.assertEqual(app.model_picker.pane, PANE_MODELS)
        self.assertIn("Connected Alibaba", app.model_picker.notice)
        self.assertIn(KIND_VISION, app.model_picker.available_kinds())
        app.model_picker.kind = KIND_REASONING
        self.assertEqual([r.model for r in app.model_picker.visible()], ["qwen-max"])
        app.model_picker.kind = KIND_FAST
        self.assertEqual([r.model for r in app.model_picker.visible()], ["qwen-vl"])
        sibling = next(p for p in app.model_picker.providers if p.slug == "alibaba-cn")
        self.assertTrue(sibling.authenticated)
        self.assertEqual(sibling.model_count, 1)

    def test_refresh_from_options_does_not_stomp_active_key_entry(self) -> None:
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)

        # Disconnect `nous` (non-active), triggering follow-up `model.options`.
        app._on_input(Key(LEFT))
        for _ in range(3):  # All -> anthropic -> ollama -> nous
            app._on_input(Key(DOWN))
        self.assertEqual(app.model_picker.selected_provider, "nous")
        app._on_input(ctrl("d"))
        app._on_input(ctrl("d"))
        answer(app, client, {"slug": "nous", "name": "Nous Portal", "disconnected": True})
        self.assertEqual(app.model_picker.notice, "Disconnected Nous Portal")
        self.assertEqual(client.calls[-1][0], "model.options")

        # Before follow-up `model.options` lands, user moves to `deepseek` and starts typing a key!
        app._on_input(Key(DOWN))
        self.assertEqual(app.model_picker.selected_provider, "deepseek")
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-in-progress"))
        self.assertEqual(app.model_picker.key_entry_slug, "deepseek")
        self.assertEqual(app.model_picker.key_buffer, "sk-in-progress")

        # Follow-up `model.options` arrives: must NOT stomp key_entry_slug or key_buffer!
        answer(app, client, RICH_OPTIONS)
        self.assertEqual(app.model_picker.key_entry_slug, "deepseek")
        self.assertEqual(app.model_picker.key_buffer, "sk-in-progress")

    def test_esc_while_inflight_emits_transcript_feedback_and_prevents_duplicates(self) -> None:
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)

        # Start connecting `deepseek`, then press Esc to close `/model` while RPC is in flight.
        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-bg-key"))
        app._on_input(Key(ENTER))
        self.assertIn("deepseek", app._provider_ops_inflight)
        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.model_picker)

        # Re-opening `/model` while still in flight reflects busy state & blocks duplicate RPCs!
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        self.assertEqual(app.model_picker.busy_provider, "deepseek")
        calls_before = len(client.calls)
        app._model_save_key(app.model_picker, "deepseek", "sk-duplicate")
        self.assertEqual(len(client.calls), calls_before)
        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.model_picker)

        # Now `model.save_key` completes while picker is closed -> transcript aside notice emitted!
        save_key_id = next(req_id for req_id, call in app.pending.items() if call.method == "model.save_key")
        from omh.tui.gateway import Response

        app._on_response(Response(save_key_id, {
            "provider": {"slug": "deepseek", "name": "DeepSeek", "authenticated": True, "models": ["deepseek-chat"]},
        }, None))
        self.assertNotIn("deepseek", app._provider_ops_inflight)
        self.assertTrue(any("Connected DeepSeek (1 models)." in line for line in notices(app)), notices(app))

        # Test Esc while `model.disconnect` is in flight -> error & expiry emit transcript notices!
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)
        app._on_input(Key(LEFT))
        app._on_input(Key(DOWN))  # anthropic (active)
        app._on_input(ctrl("d"))
        app._on_input(ctrl("d"))
        self.assertIn("anthropic", app._provider_ops_inflight)
        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.model_picker)

        disc_id = next(req_id for req_id, call in app.pending.items() if call.method == "model.disconnect")
        app._on_response(Response(disc_id, None, {"code": 5000, "message": "vault locked"}))
        self.assertNotIn("anthropic", app._provider_ops_inflight)
        self.assertTrue(any("vault locked" in line.lower() for line in notices(app)), notices(app))

        # Test Esc while `model.disconnect` is in flight -> success emits active-model transcript notice!
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)
        app._on_input(Key(LEFT))
        app._on_input(Key(DOWN))  # anthropic (active)
        app._on_input(ctrl("d"))
        app._on_input(ctrl("d"))
        app._on_input(Key(ESCAPE))
        disc_id2 = next(req_id for req_id, call in app.pending.items() if call.method == "model.disconnect")
        app._on_response(Response(disc_id2, {"slug": "anthropic", "name": "Anthropic", "disconnected": True}, None))
        self.assertTrue(any("Disconnected Anthropic (active model)" in line for line in notices(app)), notices(app))

        # Test Esc while `model.save_key` is in flight -> timeout (`on_expiry`) emits transcript notice!
        now = [100.0]
        exp_app, exp_client = make_app(rows=36, cols=120, clock=lambda: now[0])
        send(exp_app, "/model")
        answer(exp_app, exp_client, RICH_OPTIONS)
        assert exp_app.model_picker is not None
        drawn(exp_app)
        exp_app._on_input(Key(LEFT))
        for _ in range(4):
            exp_app._on_input(Key(DOWN))
        exp_app._on_input(Key(ENTER))
        exp_app._on_input(Paste("sk-timeout-key"))
        exp_app._on_input(Key(ENTER))
        exp_app._on_input(Key(ESCAPE))
        self.assertIsNone(exp_app.model_picker)
        self.assertIn("deepseek", exp_app._provider_ops_inflight)
        from omh.tui.app import CALL_ANSWER_SECONDS

        now[0] += CALL_ANSWER_SECONDS + 1.0
        exp_app._expire_calls()
        self.assertNotIn("deepseek", exp_app._provider_ops_inflight)
        self.assertTrue(any("Connecting DeepSeek timed out" in line for line in notices(exp_app)), notices(exp_app))

        # `_settle_lost_calls` and `_adopt_session` clear `_provider_ops_inflight`.
        app._provider_ops_inflight["deepseek"] = (object(), "Connecting DeepSeek…")
        app._settle_lost_calls()
        self.assertEqual(app._provider_ops_inflight, {})
        app._provider_ops_inflight["deepseek"] = (object(), "Connecting DeepSeek…")
        app._adopt_session({"session_id": "live-99", "info": {"model": "m", "provider": "p"}})
        self.assertEqual(app._provider_ops_inflight, {})

    def test_tightened_inline_connect_disconnect_oauth_paste_and_compact_status(self) -> None:
        # `can_inline_connect` excludes user-defined and NON_INLINE_CONNECT_SLUGS (e.g. azure-foundry).
        self.assertFalse(ModelPicker.can_inline_connect(
            ProviderEntry(slug="my-custom", name="Custom", authenticated=False, is_user_defined=True, auth_type="api_key", key_env="MY_KEY")
        ))
        for slug in NON_INLINE_CONNECT_SLUGS:
            self.assertFalse(ModelPicker.can_inline_connect(
                ProviderEntry(slug=slug, name=slug, authenticated=False, auth_type="api_key", key_env="AZURE_KEY")
            ))

        # `can_inline_disconnect` excludes local=True and all NON_INLINE_DISCONNECT_SLUGS even with auth_type="".
        self.assertFalse(ModelPicker.can_inline_disconnect(
            ProviderEntry(slug="my-local-box", name="Box", authenticated=True, local=True, auth_type="")
        ))
        for slug in NON_INLINE_DISCONNECT_SLUGS:
            self.assertFalse(ModelPicker.can_inline_disconnect(
                ProviderEntry(slug=slug, name=slug, authenticated=True, auth_type="")
            ))

        # OAuth hint matches any `oauth*` auth_type (e.g. oauth_device, oauth_pkce, oauth).
        for oauth_kind in ("oauth", "oauth_device", "oauth_pkce"):
            hint = ModelPicker._unconfigured_hint(
                ProviderEntry(slug="google", name="Google", authenticated=False, auth_type=oauth_kind, key_env="")
            )
            self.assertIn("sign in to Google", hint)

        # Paste in `_handle_key_entry` strips ALL whitespace (tabs, internal spaces, newlines), matching CHAR entry.
        picker = make_explorer()
        picker.explorer_lines(116, DEFAULT_THEME, 22)
        picker.handle_key(Key(LEFT))
        for _ in range(4):  # deepseek
            picker.handle_key(Key(DOWN))
        picker.handle_key(Key(ENTER))
        picker.handle_key(Paste("  sk-part1 \t part2\r\n part3  "))
        action = picker.handle_key(Key(ENTER))
        assert action is not None
        self.assertEqual(action.kind, SAVE_KEY)
        self.assertEqual(action.secret, "sk-part1part2part3")

        # Compact-mode `lines()` renders `busy_message` / `notice` without exceeding width or max_rows.
        compact_picker = make_explorer()
        compact_picker.busy_provider = "deepseek"
        compact_picker.busy_message = "Connecting DeepSeek…"
        for max_rows in (1, 2, 3, 10):
            rendered = compact_picker.lines(76, DEFAULT_THEME, max_rows)
            self.assertLessEqual(len(rendered), max_rows)
            joined = "\n".join(lines_text(rendered))
            self.assertIn("Connecting DeepSeek", joined)
            self.assertIsNone(compact_picker.caret)
            for line in rendered:
                self.assertLessEqual(cell_width("".join(s.text for s in line)), 76)

        compact_picker.busy_provider = ""
        compact_picker.busy_message = ""
        compact_picker.notice = "Disconnected Anthropic (active model)"
        rendered_notice = compact_picker.lines(76, DEFAULT_THEME, 10)
        self.assertLessEqual(len(rendered_notice), 10)
        self.assertIn("Disconnected Anthropic", "\n".join(lines_text(rendered_notice)))
        self.assertIsNotNone(compact_picker.caret)

    def test_masked_prompt_slot_never_leaks_on_direct_lose_or_respawn(self) -> None:
        from omh.tui.gateway import ServerRequest
        from test_tui_respawn import RespawnClient, Spawner, crash, crashing

        secret = "sudo-secret-do-not-leak"

        # 1) Direct `_lose_gateway` while masked `sudo` slot is open over an existing non-masked draft.
        app, _client = make_app(rows=36, cols=120)
        app.composer.handle(Paste("keep my normal draft"))
        app._on_server_request(ServerRequest("srq-sudo", "sudo", {"prompt": "Password:"}))
        assert app.slot is not None and app.slot.masked
        self.assertTrue(app.composer.masked)
        app.composer.handle(Paste(secret))
        app.held_input.append(Paste("extra-masked-secret"))

        app._lose_gateway("the Hermes gateway exited (code 0)")

        self.assertEqual(app.exit_code, 1)
        self.assertEqual(app.composer.text, "")
        self.assertEqual(app.held_input, [])
        self.assertNotIn(secret, app._unsent_text())
        self.assertNotIn(secret, app.farewell)
        self.assertNotIn("extra-masked-secret", app.farewell)
        # Non-masked `slot_draft` is still safely preserved!
        self.assertIn("keep my normal draft", app.farewell)

        # 2) `_respawn_gateway` while masked `secret` slot is open and user keeps typing/pasting secret.
        chunks: list[bytes] = []
        tc = self

        class TypingDuringMaskedSlotRespawn(RespawnClient):
            def start(self, ready_timeout: float = 60.0, cancel=None) -> Event:
                chunks.append(f"\x1b[200~{secret}\x1b[201~".encode("utf-8"))
                if cancel is not None:
                    tc.assertFalse(cancel())
                chunks.append(b"more-secret\r")
                if cancel is not None:
                    tc.assertFalse(cancel())
                return super().start(ready_timeout=ready_timeout, cancel=cancel)

        spawner = Spawner(TypingDuringMaskedSlotRespawn())
        app2, old, _spawner, _now = crashing(rows=36, cols=120, spawner=spawner)
        app2.terminal.read = lambda timeout=0.0: chunks.pop(0) if chunks else b""  # type: ignore[method-assign]
        app2.composer.handle(Paste("pre-existing draft"))
        app2._on_server_request(ServerRequest("srq-secret", "secret", {"prompt": "Token:"}))
        assert app2.slot is not None and app2.slot.masked
        app2.composer.handle(Paste("half-secret"))

        crash(app2, old)

        self.assertIsNone(app2.exit_code)
        self.assertIsNone(app2.slot)
        self.assertFalse(app2._respawn_drop_input)
        self.assertEqual(app2.held_input, [])
        app2._take_input(b"")
        self.assertEqual(app2.composer.text, "pre-existing draft")
        self.assertNotIn(secret, app2.composer.text)
        self.assertNotIn("half-secret", app2.composer.text)
        self.assertNotIn("more-secret", app2.composer.text)
        self.assertNotIn(secret, app2._unsent_text())
        self.assertNotIn(secret, app2.farewell)
        # Must NOT emit the `/model` API-key-cancelled notice when it was a PromptSlot.
        self.assertFalse(any("API key entry was cancelled" in line for line in notices(app2)))

    def test_provider_op_tokens_prevent_cross_session_clobber_and_gap_tip_rollover_clears_busy(self) -> None:
        from omh.tui.gateway import Response

        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)

        # Start `model.save_key` for deepseek in session 1.
        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-s1"))
        app._on_input(Key(ENTER))
        s1_req_id = next(req_id for req_id, call in app.pending.items() if call.method == "model.save_key")

        # Switch to session 2 and start a NEW `model.save_key` for deepseek.
        app._adopt_session({"session_id": "live-2", "info": {"model": "claude-opus-5-5", "provider": "anthropic"}})
        self.assertEqual(app._provider_ops_inflight, {})
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)
        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-s2"))
        app._on_input(Key(ENTER))
        s2_token = app._provider_ops_inflight["deepseek"][0]

        # Late answer for session 1's call must NOT clobber session 2's in-flight op!
        app._on_response(Response(s1_req_id, {"provider": {"slug": "deepseek", "name": "DeepSeek", "models": ["m"]}}, None))
        self.assertIn("deepseek", app._provider_ops_inflight)
        self.assertIs(app._provider_ops_inflight["deepseek"][0], s2_token)

        # `_on_gap_resumed` tip rollover (`answered != self.sid`) clears `_provider_ops_inflight` and picker busy state!
        app._on_gap_resumed("live-2", app.lifecycle_seen, {"session_id": "live-3"}, app.pending_queue, app.pending_queue.rows)
        self.assertEqual(app.sid, "live-3")
        self.assertEqual(app._provider_ops_inflight, {})
        assert app.model_picker is not None
        self.assertEqual(app.model_picker.busy_provider, "")
        self.assertEqual(app.model_picker.busy_message, "")
        self.assertEqual(app.model_picker.notice, "")

    def test_refresh_model_picker_preserves_pane_switch_and_decoder_clear_pending_resets_all_state(self) -> None:
        # 1) Pressing `←` before follow-up `model.options` returns must NOT yank focus back to PANE_MODELS.
        app, client = make_app(rows=36, cols=120)
        send(app, "/model")
        answer(app, client, RICH_OPTIONS)
        assert app.model_picker is not None
        drawn(app)

        app._on_input(Key(LEFT))
        for _ in range(4):
            app._on_input(Key(DOWN))
        app._on_input(Key(ENTER))
        app._on_input(Paste("sk-pane-test"))
        app._on_input(Key(ENTER))
        answer(app, client, {
            "provider": {"slug": "deepseek", "name": "DeepSeek", "authenticated": True, "models": ["deepseek-chat"]},
        })
        self.assertEqual(app.model_picker.pane, PANE_MODELS)
        # User immediately presses `←` to go back to sidebar BEFORE follow-up `model.options` arrives!
        app._on_input(Key(LEFT))
        self.assertEqual(app.model_picker.pane, PANE_PROVIDERS)
        answer(app, client, RICH_OPTIONS)
        self.assertEqual(app.model_picker.pane, PANE_PROVIDERS)

        # 2) `KeyDecoder.clear_pending()` resets `_settled_start`, `_drop_until`, and `_late_paste_until`.
        from omh.tui.keys import KeyDecoder

        dec = KeyDecoder()
        dec._pending.extend(b"\x1b[")
        dec._paste = bytearray(b"secret")
        dec._burst = bytearray(b"burst")
        dec._burst_pasted = True
        dec._settled_start = b"\x1b[<"
        dec._drop_until = 999.0
        dec._late_paste_until = 999.0
        dec.clear_pending()
        self.assertFalse(dec.holding)
        self.assertEqual(dec._settled_start, b"")
        self.assertEqual(dec._drop_until, 0.0)
        self.assertEqual(dec._late_paste_until, float("-inf"))

        # 3) `refresh_from_options` infers `current_provider` when `provider` is omitted, and
        #    `apply_connected_provider` updates `current_provider` when `is_current=True`.
        picker = make_explorer()
        picker.current_provider = ""
        picker.refresh_from_options({
            "model": "claude-opus-5-5",
            "providers": [
                {"slug": "anthropic", "name": "Anthropic", "is_current": True, "authenticated": True, "models": ["claude-opus-5-5"]},
            ],
        })
        self.assertEqual(picker.current_provider, "anthropic")
        picker.apply_connected_provider({
            "slug": "deepseek",
            "name": "DeepSeek",
            "is_current": True,
            "authenticated": True,
            "models": ["deepseek-chat"],
        })
        self.assertEqual(picker.current_provider, "deepseek")


if __name__ == "__main__":
    unittest.main()
