"""Vim NORMAL `:` command line (D4, D5, D6) and pending model/effort send ordering (D8)."""

from __future__ import annotations

from collections import deque
import unittest
from unittest import mock

from _tui_lines import line_text
from test_tui_modes import SID, make_app, notices as transcript_notices, type_text
from test_tui_rewind import Clock
from test_tui_subagents import FIRST

from omh.tui import app as app_module
from omh.tui.app import Attachment, Rewind
from omh.tui.gateway import Event, Response
from omh.tui.keys import (
    BACKSPACE,
    CHAR,
    DELETE,
    DOWN,
    END,
    ENTER,
    ESCAPE,
    HOME,
    LEFT,
    RIGHT,
    TAB,
    UP,
    Key,
    Paste,
)
from omh.tui.modes import PENDING_MARK
from omh.tui.screen import CURSOR_SHAPE_BEAM, CURSOR_SHAPE_BLOCK
from omh.tui.slash import SlashInvocation
from omh.tui.transcript import NoticeBlock


def _press(app: app_module.App, text: str) -> None:
    for ch in text:
        app._on_input(Key(CHAR, ch))


def _enter_normal(app: app_module.App, draft: str = "") -> None:
    app.composer.set_vim(True)
    if draft:
        type_text(app, draft)
    app._on_input(Key(ESCAPE))


def _rendered_lines(app: app_module.App, cols: int = 80, rows: int = 24) -> tuple[list[str], tuple[int, int] | None]:
    captured: list[tuple[list[str], tuple[int, int] | None]] = []
    real_render = app.region.render

    def spy(lines, cursor, *args, **kwargs):
        captured.append(([line_text(line) for line in lines], cursor))
        return real_render(lines, cursor, *args, **kwargs)

    app.size = (cols, rows)
    with mock.patch.object(app.region, "render", side_effect=spy):
        app._render()
    return captured[-1]


def _answer(app: app_module.App, req_id: int, result: dict) -> None:
    app._on_response(Response(req_id, result, None))


def _refuse(app: app_module.App, req_id: int, code: int, message: str) -> None:
    app._on_response(Response(req_id, None, {"code": code, "message": message}))


class ColonTriggerAndEditingTests(unittest.TestCase):
    """D4: separate `:` buffer, trigger gating, editing keys, completion, Esc/Ctrl+C, rendering."""

    def test_colon_opens_in_normal_without_mutating_draft_and_esc_cancels(self) -> None:
        app, client = make_app()
        _enter_normal(app, "keep this draft")
        caret_before = app.composer.caret
        undo_before = len(app.composer._undo)

        app._on_input(Key(CHAR, ":"))
        self.assertIsNotNone(app.colon)
        assert app.colon is not None
        self.assertEqual(app.composer.text, "keep this draft")
        self.assertEqual(app.composer.caret, caret_before)
        self.assertEqual(len(app.composer._undo), undo_before)
        self.assertTrue(app.composer.normal)

        _press(app, "help")
        self.assertEqual(app.colon.text, "help")
        self.assertEqual(app.composer.text, "keep this draft")

        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.colon)
        self.assertEqual(app.composer.text, "keep this draft")
        self.assertEqual(app.composer.caret, caret_before)
        self.assertTrue(app.composer.normal)
        self.assertEqual(client.calls, [])

    def test_ctrl_c_cancels_colon_without_exiting_or_mutating_draft(self) -> None:
        app, _client = make_app()
        _enter_normal(app, "draft")
        app._on_input(Key(CHAR, ":"))
        _press(app, "model")
        app._on_input(Key(CHAR, "c", ctrl=True))
        self.assertIsNone(app.colon)
        self.assertEqual(app.composer.text, "draft")
        self.assertTrue(app.composer.normal)

    def test_colon_does_not_open_in_insert_non_vim_visual_leader_pending_or_overlays(self) -> None:
        app, _client = make_app()
        # Non-vim mode
        app._on_input(Key(CHAR, ":"))
        self.assertIsNone(app.colon)
        self.assertEqual(app.composer.text, ":")

        # Vim INSERT mode
        app.composer.replace(0, len(app.composer.text), "")
        app.composer.set_vim(True)
        app._on_input(Key(CHAR, ":"))
        self.assertIsNone(app.colon)
        self.assertEqual(app.composer.text, ":")

        # Visual mode
        _enter_normal(app, "abc")
        app._on_input(Key(CHAR, "v"))
        app._on_input(Key(CHAR, ":"))
        self.assertIsNone(app.colon)
        app._on_input(Key(ESCAPE))

        # Pending count / operator / prefix / leader
        for seq in ("2", "d", "g", " "):
            app._on_input(Key(CHAR, seq))
            app._on_input(Key(CHAR, ":"))
            self.assertIsNone(app.colon, f"colon opened during pending {seq!r}")
            app._on_input(Key(ESCAPE))

        # List selected
        app.list_selected = FIRST
        app._on_input(Key(CHAR, ":"))
        self.assertIsNone(app.colon)
        app.list_selected = None

    def test_editing_keys_and_flattened_paste_in_colon(self) -> None:
        app, _client = make_app()
        _enter_normal(app, "draft")
        app._on_input(Key(CHAR, ":"))
        assert app.colon is not None
        _press(app, "hello world")
        app._on_input(Key(HOME))
        app._on_input(Key(DELETE))
        self.assertEqual(app.colon.text, "ello world")
        app._on_input(Key(END))
        app._on_input(Key(BACKSPACE))
        self.assertEqual(app.colon.text, "ello worl")
        app._on_input(Key(LEFT))
        app._on_input(Key(CHAR, "d"))
        app._on_input(Key(RIGHT))
        app._on_input(Key(CHAR, "u", ctrl=True))
        self.assertEqual(app.colon.text, "")
        app._on_input(Paste("plan\nfirst\nsecond"))
        self.assertEqual(app.colon.text, "plan first second")
        self.assertEqual(app.composer.text, "draft")

    def test_colon_completion_tab_navigation_and_enter_never_submits_composer(self) -> None:
        app, client = make_app()
        app.catalog = (("skill-alpha", "Alpha skill"), ("skill-beta", "Beta skill"))
        app.known_slash = app_module.known_names(app.catalog)
        _enter_normal(app, "do not submit me")

        app._on_input(Key(CHAR, ":"))
        assert app.colon is not None
        _press(app, "skill-")
        rows = app._menu_rows()
        self.assertEqual([name for name, _ in rows], ["/skill-alpha", "/skill-beta"])
        app._on_input(Key(DOWN))
        self.assertEqual(app.colon_menu_index, 1)
        app._on_input(Key(UP))
        self.assertEqual(app.colon_menu_index, 0)
        app._on_input(Key(CHAR, "n", ctrl=True))
        self.assertEqual(app.colon_menu_index, 1)
        app._on_input(Key(TAB))
        self.assertEqual(app.colon.text, "skill-beta ")

        # Enter dispatches the colon command, NEVER submitting composer draft
        app._on_input(Key(ENTER))
        self.assertIsNone(app.colon)
        self.assertEqual(app.composer.text, "do not submit me")
        self.assertEqual(client.named("slash.exec"), [{"command": "skill-beta", "session_id": SID}])
        self.assertEqual(client.named("prompt.submit"), [])

    def test_render_cursor_shape_and_position_across_widths(self) -> None:
        for cols, rows in ((80, 24), (120, 36), (60, 24)):
            app, _client = make_app(cols=cols, rows=rows)
            _enter_normal(app, "draft")
            app._render()
            self.assertEqual(app.terminal.cursor_shape, CURSOR_SHAPE_BLOCK)

            app._on_input(Key(CHAR, ":"))
            _press(app, "help")
            lines, cursor = _rendered_lines(app, cols=cols, rows=rows)
            self.assertEqual(app.terminal.cursor_shape, CURSOR_SHAPE_BEAM)
            self.assertIsNotNone(cursor)
            assert cursor is not None
            self.assertEqual(lines[cursor[0]][:5], ":help")
            self.assertEqual(cursor[1], 5)
            self.assertTrue(all(len(line) <= cols for line in lines))

        # Horizontal scroll when command exceeds narrow width
        app, _client = make_app(cols=60, rows=24)
        _enter_normal(app, "draft")
        app._on_input(Key(CHAR, ":"))
        _press(app, "help " + "x" * 80)
        lines, cursor = _rendered_lines(app, cols=60, rows=24)
        self.assertIsNotNone(cursor)
        assert cursor is not None
        self.assertTrue(lines[cursor[0]].startswith(":"))
        self.assertLess(cursor[1], 60)

        app._on_input(Key(ESCAPE))
        app._render()
        self.assertEqual(app.terminal.cursor_shape, CURSOR_SHAPE_BLOCK)


class ColonResolutionAndRejectionTests(unittest.TestCase):
    """D5: leading `/` normalization, static + catalog resolution, local unknown & loading notices."""

    def _notices(self, app: app_module.App) -> list[str]:
        return [item.text for item in app.transcript.blocks if isinstance(item, NoticeBlock)]

    def test_empty_colon_enter_closes_silently(self) -> None:
        app, client = make_app()
        _enter_normal(app, "draft")
        app._on_input(Key(CHAR, ":"))
        app._on_input(Key(ENTER))
        self.assertIsNone(app.colon)
        self.assertEqual(client.calls, [])
        self.assertEqual(self._notices(app), [])
        self.assertEqual(app.composer.text, "draft")

    def test_single_leading_slash_normalized_double_slash_rejected_locally(self) -> None:
        app, client = make_app()
        _enter_normal(app, "draft")

        # :help and :/help both run /help locally (adds help output to transcript)
        blocks_before = len(app.transcript.blocks)
        app._on_input(Key(CHAR, ":"))
        _press(app, "help")
        app._on_input(Key(ENTER))
        self.assertGreater(len(app.transcript.blocks), blocks_before)

        blocks_mid = len(app.transcript.blocks)
        app._on_input(Key(CHAR, ":"))
        _press(app, "/help")
        app._on_input(Key(ENTER))
        self.assertGreater(len(app.transcript.blocks), blocks_mid)
        self.assertEqual(client.calls, [])

        # ://help MUST NOT normalize to /help and MUST be rejected locally
        before = len(self._notices(app))
        app._on_input(Key(CHAR, ":"))
        _press(app, "//help")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])
        self.assertEqual(len(self._notices(app)), before + 1)
        self.assertIn("//help", self._notices(app)[-1])
        self.assertEqual(app.composer.text, "draft")

    def test_unknown_command_rejected_locally_and_distinguishes_unloaded_catalog(self) -> None:
        app, client = make_app()
        _enter_normal(app, "draft")

        app._refresh_catalog()
        app._on_input(Key(CHAR, ":"))
        _press(app, "mystery")
        app._on_input(Key(ENTER))
        self.assertIn("loading", self._notices(app)[-1].lower())

        # A successful but empty catalog has finished loading too.
        app._on_response(Response(1, {"pairs": []}, None))
        app._on_input(Key(CHAR, ":"))
        _press(app, "mystery")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [("commands.catalog", {"session_id": SID})])
        self.assertIn("Unknown command: /mystery", self._notices(app)[-1])
        self.assertEqual(app.composer.text, "draft")

    def test_a_refused_or_expired_catalog_is_no_longer_loading(self) -> None:
        for refused in (True, False):
            with self.subTest(refused=refused):
                app, client = make_app()
                _enter_normal(app, "draft")
                app._refresh_catalog()
                if refused:
                    app._on_response(Response(1, None, {"code": 5020, "message": "refused"}))
                else:
                    due = app.pending[1].expires_at
                    app.clock = lambda: due
                    app._expire_calls()
                    self.assertEqual(client.forgotten, [1])
                app._on_input(Key(CHAR, ":"))
                _press(app, "mystery")
                app._on_input(Key(ENTER))
                self.assertEqual(self._notices(app)[-1], "Command catalog unavailable.")

    def test_static_hermes_and_catalog_commands_resolve(self) -> None:
        app, client = make_app()
        app.catalog = (("deploy", "Deploy"),)
        app.known_slash = app_module.known_names(app.catalog)
        _enter_normal(app, "draft")

        # Static HERMES (/btw) -> local notice, no gateway call
        app._on_input(Key(CHAR, ":"))
        _press(app, "btw")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])

        # Catalog command (/deploy) -> slash.exec
        app._on_input(Key(CHAR, ":"))
        _press(app, "deploy prod")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("slash.exec"), [{"command": "deploy prod", "session_id": SID}])
        self.assertEqual(app.composer.text, "draft")


class ColonAdmissionAndIsolationTests(unittest.TestCase):
    """D6: shared slash-only admission, no draft/rewind/image leakage, no _give_back on refusal."""

    def test_restart_held_colon_command_never_gives_back_to_composer(self) -> None:
        app, client = make_app()
        _enter_normal(app, "draft stays")
        with mock.patch.object(app, "_restart_running", return_value=True):
            app._on_input(Key(CHAR, ":"))
            _press(app, "plan build it")
            app._on_input(Key(ENTER))
        self.assertEqual(app.composer.text, "draft stays")
        self.assertEqual(client.calls, [])

    def test_switch_held_colon_command_replays_isolated_and_settle_never_gives_back(self) -> None:
        app, client = make_app()
        app.catalog = (("plan", "Plan prompt"),)
        app.known_slash = app_module.known_names(app.catalog)
        _enter_normal(app, "draft stays")
        app._switch_session("other-session")
        self.assertTrue(app._switching())

        app._on_input(Key(CHAR, ":"))
        _press(app, "plan run")
        app._on_input(Key(ENTER))
        self.assertEqual(len(app.switch_held), 1)
        self.assertTrue(app.switch_held[0].from_colon)
        self.assertEqual(app.composer.text, "draft stays")

        # Settle (switch failed) must NOT give colon command back to composer
        _refuse(app, len(client.calls), 4000, "switch failed")
        self.assertFalse(app._switching())
        self.assertEqual(app.switch_held, [])
        self.assertEqual(app.composer.text, "draft stays")

        # Replay via _carry_switch_held must carry from_colon=True and rewind=None
        app.switch_held.append(app_module.SwitchHeld("/plan run", "/plan run", from_colon=True))
        app._carry_switch_held()
        self.assertEqual(client.named("slash.exec"), [{"command": "plan run", "session_id": SID}])
        self.assertEqual(app.composer.text, "draft stays")

    def test_colon_turn_starting_command_never_leaks_draft_images_or_rewind(self) -> None:
        app, client = make_app()
        app.catalog = (("plan", "Plan prompt"),)
        app.known_slash = app_module.known_names(app.catalog)
        _enter_normal(app, "secret draft")
        image = Attachment("/tmp/a.png", "a.png", "10x10", "[Image #1]", b"x")
        app.composer.insert_image(image.label, image)
        app.rewind = Rewind(row_id=1, ordinal=1, before=())

        app._on_input(Key(CHAR, ":"))
        _press(app, "plan only this")
        app._on_input(Key(ENTER))

        self.assertEqual(client.calls[-1], ("slash.exec", {"command": "plan only this", "session_id": SID}))
        _answer(app, len(client.calls), {"type": "send", "message": "only this", "display": "/plan only this"})
        for idx, (method, _params) in enumerate(client.calls, 1):
            if method == "config.get":
                _answer(app, idx, {"value": "claude-sonnet-4"})
        submits = client.named("prompt.submit")
        self.assertEqual(len(submits), 1)
        self.assertEqual(submits[0]["text"], "only this")
        self.assertNotIn("secret draft", submits[0]["text"])
        self.assertNotIn("image_paths", submits[0])
        self.assertIn("secret draf", app.composer.expanded())
        self.assertEqual([v[1] for v in app.composer.images.values()], [image])
        self.assertIsNotNone(app.rewind)

    def test_busy_queue_alias_and_steer_refusal_preserve_from_colon(self) -> None:
        app, client = make_app(busy=True)
        app.catalog = (("myalias", "Alias"),)
        app.known_slash = app_module.known_names(app.catalog)
        _enter_normal(app, "draft")

        # Queued during busy turn
        app._on_input(Key(CHAR, ":"))
        _press(app, "myalias arg")
        app._on_input(Key(ENTER))
        self.assertEqual(len(app.queued), 1)
        queued = app.queued[0]
        assert queued.command is not None
        self.assertTrue(queued.command.from_colon)

        # Steer refusal on colon-origin queued line must NOT give back to composer
        block = app.transcript.add_steer("/myalias arg")
        app._steer_refused(block, "late", queued=queued, turn=app.turns_ended + 1)
        self.assertEqual(app.composer.text, "draft")

        # Alias resolution via command.dispatch preserves from_colon
        inv = SlashInvocation("myalias", "arg", None, from_colon=True)
        app._on_dispatch(inv, {"type": "alias", "target": "renamed_target"}, depth=0, sid=SID)
        self.assertTrue(any(method == "slash.exec" and params["command"] == "renamed_target arg"
                            for method, params in client.calls))


class PendingModelEffortOrderingTests(unittest.TestCase):
    """D8: pending effort/model visibility, immediate send blocking, refusal revert, busy deferred."""

    def test_pending_effort_blocks_immediate_send_and_reverts_on_refusal_then_allows_fresh_send(self) -> None:
        clock = Clock()
        app, client = make_app(clock=clock)
        app.effort, app.effort_said = "medium", True
        _enter_normal(app, "send me")

        # Run :effort high
        app._on_input(Key(CHAR, ":"))
        _press(app, "effort high")
        app._on_input(Key(ENTER))
        self.assertEqual(app.effort_asked, "high")

        # Status shows pending effort with PENDING_MARK
        right = "".join(line_text(form) for form in app._info_right()[:1])
        self.assertIn(PENDING_MARK, right)

        # Immediate Enter in INSERT mode is blocked; draft stays intact
        app._on_input(Key(CHAR, "i"))
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertEqual(app.composer.text, "send me")

        # Refusal clears effort_asked and reverts status
        req_id = next(idx for idx, (m, p) in enumerate(client.calls, 1)
                      if m == "config.set" and p.get("key") == "reasoning")
        _refuse(app, req_id, -32000, "invalid effort")
        self.assertEqual(app.effort_asked, "")
        right_after = "".join(line_text(form) for form in app._info_right()[:1])
        self.assertNotIn(PENDING_MARK, right_after)

        # Fresh Enter now proceeds
        app._on_input(Key(ENTER))
        for idx, (method, _params) in enumerate(client.calls, 1):
            if method == "config.get":
                _answer(app, idx, {"value": "claude-sonnet-4"})
        self.assertEqual(len(client.named("prompt.submit")), 1)

    def test_pending_model_blocks_send_and_clears_when_confirmed(self) -> None:
        app, client = make_app()
        app._switch_model("claude-opus-4")
        self.assertEqual(app.model_asked, "claude-opus-4")
        right = "".join(line_text(form) for form in app._info_right()[:1])
        self.assertIn(f"claude-opus-4{PENDING_MARK}", right)

        # Direct send blocked while model_asked is in flight
        type_text(app, "hello")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertEqual(app.composer.text, "hello")

        # Confirm model switch -> clears model_asked
        req_id = next(idx for idx, (m, p) in enumerate(client.calls, 1)
                      if m == "config.set" and p.get("key") == "model")
        _answer(app, req_id, {"value": "claude-opus-4"})
        self.assertEqual(app.model_asked, "")

        # Now fresh Enter sends
        app._on_input(Key(ENTER))
        for idx, (method, _params) in enumerate(client.calls, 1):
            if method == "config.get":
                _answer(app, idx, {"value": "claude-opus-4"})
        self.assertEqual(len(client.named("prompt.submit")), 1)

    def test_confirm_model_slot_blocks_send_until_decided(self) -> None:
        app, client = make_app()
        app._confirm_model(
            {"confirm_message": "costs more"},
            "Switch",
            "expensive-model",
            "claude-sonnet-4",
            lambda: None,
            lambda: None,
        )
        self.assertTrue(app.model_confirm_id)
        self.assertIn("Finish confirming", app._pending_setting_block())
        app._send_typed("blocked draft")
        self.assertEqual(client.named("prompt.submit"), [])

    def test_busy_model_deferred_shows_pending_without_deadlocking_queue(self) -> None:
        app, client = make_app(busy=True)
        app._switch_model("claude-opus-4")
        req_id = next(idx for idx, (m, p) in enumerate(client.calls, 1)
                      if m == "config.set" and p.get("key") == "model")
        _answer(app, req_id, {"deferred": True, "value": "claude-opus-4"})
        self.assertEqual(app.model_asked, "")
        self.assertIsNotNone(app.model_deferred)
        self.assertEqual(app._pending_setting_block(), "")
        right = "".join(line_text(form) for form in app._info_right()[:1])
        self.assertIn(f"claude-opus-4{PENDING_MARK}", right)


class DraftProtectionTests(unittest.TestCase):
    def _make_armed_app(self):
        clock = Clock()
        app, client = make_app(clock=clock)
        return app, client, clock

    def _seed_rich_draft(self, app: app_module.App) -> dict[str, object]:
        app.composer.set_vim(True)
        type_text(app, "line one\n")
        app._on_input(Paste("pasted\nchunk\nlines\nfour\nfive"))
        type_text(app, " ")
        app.composer.insert_image("img1", Attachment("img1", "image/png", b"png"))
        type_text(app, " tail")
        app._on_input(Key(ESCAPE))
        app._on_input(Key(CHAR, "h"))
        return {
            "text": app.composer.text,
            "pastes": dict(app.composer.pastes),
            "images": dict(app.composer.images),
            "caret": app.composer.caret,
            "undo_len": len(app.composer._undo),
        }

    def _assert_draft_intact(self, app: app_module.App, snap: dict[str, object]) -> None:
        draft = app._draft()
        self.assertEqual(draft.text, snap["text"])
        self.assertEqual(draft.pastes, snap["pastes"])
        self.assertEqual(draft.images, snap["images"])
        self.assertEqual(draft.caret, snap["caret"])
        self.assertEqual(len(draft._undo), snap["undo_len"])

    def _register(self, app: app_module.App, *names: str) -> None:
        app.catalog = tuple((name, name) for name in names)
        app.known_slash = app_module.known_names(app.catalog)

    def _run_colon(self, app: app_module.App, command: str) -> None:
        app._on_input(Key(CHAR, ":"))
        _press(app, command)
        app._on_input(Key(ENTER))

    def _answer_slot(self, app: app_module.App, clock: Clock, key: Key) -> None:
        clock.now += app_module.SLOT_ARM_SECONDS + 0.1
        app._on_input(key)

    def test_colon_new_confirms_and_cancel_preserves_rich_draft(self) -> None:
        app, client, clock = self._make_armed_app()
        snap = self._seed_rich_draft(app)
        self._run_colon(app, "new")
        self.assertEqual(client.named("session.create"), [])
        self.assertIsNotNone(app.slot)
        self._answer_slot(app, clock, Key(CHAR, "1"))
        self.assertIsNone(app.slot)
        self._assert_draft_intact(app, snap)
        self.assertEqual(client.named("session.create"), [])

        # Approve proceeds without double confirmation
        self._run_colon(app, "new")
        self.assertIsNotNone(app.slot)
        self._answer_slot(app, clock, Key(CHAR, "2"))
        self.assertEqual(len(client.named("session.create")), 1)

    def test_colon_resume_target_confirms_and_cancel_preserves_draft(self) -> None:
        app, client, clock = self._make_armed_app()
        snap = self._seed_rich_draft(app)
        self._run_colon(app, "resume s-b")
        self.assertEqual(client.named("session.resume"), [])
        self.assertIsNotNone(app.slot)
        self._answer_slot(app, clock, Key(CHAR, "1"))
        self._assert_draft_intact(app, snap)
        self.assertEqual(client.named("session.resume"), [])

        self._run_colon(app, "resume s-b")
        self._answer_slot(app, clock, Key(CHAR, "2"))
        self.assertEqual(len(client.named("session.resume")), 1)
        self.assertEqual(client.named("session.resume")[0]["session_id"], "s-b")

    def test_colon_branch_confirms_before_rpc_and_does_not_double_confirm(self) -> None:
        app, client, clock = self._make_armed_app()
        self._register(app, "branch")
        snap = self._seed_rich_draft(app)
        self._run_colon(app, "branch")
        self.assertEqual(client.named("slash.exec"), [])
        self.assertIsNotNone(app.slot)
        self._answer_slot(app, clock, Key(CHAR, "1"))
        self._assert_draft_intact(app, snap)
        self.assertEqual(client.named("slash.exec"), [])

        self._run_colon(app, "branch")
        self._answer_slot(app, clock, Key(CHAR, "2"))
        calls = client.named("slash.exec")
        self.assertEqual(len(calls), 1)
        req_id = next(idx for idx, (m, _p) in enumerate(client.calls, 1) if m == "slash.exec")
        _answer(app, req_id, {"type": "exec", "output": "Branched.", "branched_session_id": "s-child"})
        self.assertIsNone(app.slot)
        self.assertEqual(client.named("session.resume")[-1]["session_id"], "s-child")

    def test_colon_undo_and_retry_confirm_before_rpc_and_undo_prefill_no_double_confirm(self) -> None:
        app, client, clock = self._make_armed_app()
        self._register(app, "undo", "retry")
        snap = self._seed_rich_draft(app)
        self._run_colon(app, "retry")
        self.assertEqual(client.named("slash.exec"), [])
        self._answer_slot(app, clock, Key(CHAR, "1"))
        self._assert_draft_intact(app, snap)

        self._run_colon(app, "undo")
        self.assertEqual(client.named("slash.exec"), [])
        self._answer_slot(app, clock, Key(CHAR, "2"))
        self.assertEqual(len(client.named("slash.exec")), 1)
        req_id = next(idx for idx, (m, _p) in enumerate(client.calls, 1) if m == "slash.exec")
        _answer(app, req_id, {"type": "prefill", "message": "restored prompt"})
        self.assertIsNone(app.slot)
        self.assertEqual(app.composer.text, "restored prompt")

    def test_colon_async_prefill_and_alias_confirm_at_effect_boundary(self) -> None:
        app, client, clock = self._make_armed_app()
        self._register(app, "myalias", "fill")
        snap = self._seed_rich_draft(app)
        self._run_colon(app, "myalias")
        req_id = next(idx for idx, (m, _p) in enumerate(client.calls, 1) if m == "slash.exec")
        _answer(app, req_id, {"type": "alias", "target": "fill"})
        req_id2 = max(idx for idx, (m, _p) in enumerate(client.calls, 1) if m == "slash.exec")
        _answer(app, req_id2, {"type": "prefill", "message": "aliased prefill"})
        self.assertIsNotNone(app.slot)
        self._assert_draft_intact(app, snap)
        self._answer_slot(app, clock, Key(CHAR, "1"))
        self._assert_draft_intact(app, snap)

        # Now approve
        self._run_colon(app, "fill")
        req_id3 = max(idx for idx, (m, _p) in enumerate(client.calls, 1) if m == "slash.exec")
        _answer(app, req_id3, {"type": "prefill", "message": "direct prefill"})
        self.assertIsNotNone(app.slot)
        self._answer_slot(app, clock, Key(CHAR, "2"))
        self.assertEqual(app.composer.text, "direct prefill")

    def test_confirm_revalidates_draft_change_while_open(self) -> None:
        app, client, clock = self._make_armed_app()
        self._seed_rich_draft(app)
        self._run_colon(app, "new")
        self.assertIsNotNone(app.slot)
        assert app.slot_draft is not None
        app.slot_draft.replace(0, 0, "edited ")
        self._answer_slot(app, clock, Key(CHAR, "2"))
        self.assertEqual(client.named("session.create"), [])
        self.assertIn(app_module.DRAFT_CONFIRM_CHANGED_NOTICE, [e.text for e in app.transcript.blocks if isinstance(e, NoticeBlock)])

    def test_confirm_revalidates_session_switch_while_open(self) -> None:
        app, client, clock = self._make_armed_app()
        self._register(app, "branch")
        self._seed_rich_draft(app)
        self._run_colon(app, "branch")
        self.assertIsNotNone(app.slot)
        app._session_generation += 1
        self._answer_slot(app, clock, Key(CHAR, "2"))
        self.assertEqual(client.named("slash.exec"), [])


class Lane4BlockerRegressionTests(unittest.TestCase):
    """Regression tests for Lane 4 blockers 1-7 and secondary polish."""

    def _make_armed_app(self, *, busy: bool = False):
        clock = Clock()
        app, client = make_app(busy=busy, clock=clock)
        app.size = (80, 24)
        app.composer.set_vim(True)
        return app, client, clock

    def _run_colon(self, app: app_module.App, command: str) -> None:
        app._on_input(Key(ESCAPE))
        app._on_input(Key(CHAR, ":"))
        _press(app, command)
        app._on_input(Key(ENTER))

    def _answer_slot(self, app: app_module.App, clock: Clock, key: Key) -> None:
        clock.now += app_module.SLOT_ARM_SECONDS + 0.1
        app._on_input(key)

    def _register(self, app: app_module.App, *names: str) -> None:
        app.catalog = tuple((name, name) for name in names)
        app.known_slash = app_module.known_names(app.catalog)

    def test_blocker1_queued_prompt_held_on_effort_refused_and_expired(self) -> None:
        for mode in ("refused", "expired"):
            with self.subTest(mode=mode):
                app, client, clock = self._make_armed_app()
                app.effort = "low"
                self._run_colon(app, "effort high")
                req_id = len(client.calls)
                app.queued.append(app_module.QueuedLine("queued prompt"))
                self.assertEqual(client.named("prompt.submit"), [])
                self.assertEqual(len(app.queued), 1)
                if mode == "refused":
                    _refuse(app, req_id, 4002, "bad effort")
                else:
                    clock.now += app_module.CALL_ANSWER_SECONDS + 1.0
                    app._expire_calls()
                self.assertEqual(client.named("prompt.submit"), [])
                self.assertTrue(app.queue_held)
                self.assertIn(app_module.QUEUE_HELD_SETTING_NOTICE, transcript_notices(app))
                # Fresh send afterward works normally
                app._on_input(Key(CHAR, "i"))
                type_text(app, "fresh send")
                app._on_input(Key(ENTER))
                self.assertEqual(
                    client.named("prompt.submit"),
                    [{"session_id": SID, "text": "fresh send"}],
                )

    def test_blocker1_queued_prompt_held_on_model_refused_expired_and_keep(self) -> None:
        for mode in ("refused", "expired", "keep"):
            with self.subTest(mode=mode):
                app, client, clock = self._make_armed_app()
                app.model = "current-model"
                self._run_colon(app, "model guarded-model")
                req_id = len(client.calls)
                app.queued.append(app_module.QueuedLine("queued prompt"))
                self.assertEqual(client.named("prompt.submit"), [])
                if mode == "refused":
                    _refuse(app, req_id, 4003, "model unavailable")
                elif mode == "expired":
                    clock.now += app_module.CALL_ANSWER_SECONDS + 1.0
                    app._expire_calls()
                else:
                    _answer(app, req_id, {"key": "model", "value": "", "confirm_required": True, "confirm_message": "Costly."})
                    self._answer_slot(app, clock, Key(CHAR, "1"))  # Keep current model
                self.assertEqual(client.named("prompt.submit"), [])
                self.assertTrue(app.queue_held)
                # Fresh send afterward works normally
                app._on_input(Key(CHAR, "i"))
                type_text(app, "fresh send")
                app._on_input(Key(ENTER))
                self.assertEqual(
                    client.named("prompt.submit"),
                    [{"session_id": SID, "text": "fresh send"}],
                )

        # Successful model switch still auto-drains queued prompt
        app, client, _clock = self._make_armed_app()
        self._run_colon(app, "model good-model")
        req_id = len(client.calls)
        app.queued.append(app_module.QueuedLine("queued prompt"))
        _answer(app, req_id, {"key": "model", "value": "good-model"})
        self.assertEqual(
            client.named("prompt.submit"),
            [{"session_id": SID, "text": "queued prompt", "queued": True}],
        )

    def test_blocker2_overlapping_model_and_effort_keep_pending_gate(self) -> None:
        app, client, _clock = self._make_armed_app()
        app.model = "base-model"
        self._run_colon(app, "model model-A")
        req_a = len(client.calls)
        self._run_colon(app, "model model-B")
        _answer(app, req_a, {"key": "model", "value": "model-A"})
        self.assertEqual(app.model_asked, "model-B")
        self.assertNotEqual(app.model, "model-A")
        self.assertTrue(app._pending_setting_block())
        app._on_input(Key(CHAR, "i"))
        type_text(app, "too early")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit"), [])

        app2, client2, _clock2 = self._make_armed_app()
        app2.effort = "low"
        self._run_colon(app2, "effort high")
        req_1 = len(client2.calls)
        self._run_colon(app2, "effort medium")
        self._run_colon(app2, "effort high")
        _answer(app2, req_1, {"key": "reasoning", "value": "high"})
        self.assertEqual(app2.effort_asked, "high")
        self.assertTrue(app2._pending_setting_block())
        app2._on_input(Key(CHAR, "i"))
        type_text(app2, "too early")
        app2._on_input(Key(ENTER))
        self.assertEqual(client2.named("prompt.submit"), [])

    def test_blocker3_stale_aba_session_replies_do_not_overwrite_revisited_session(self) -> None:
        app, client, _clock = self._make_armed_app()
        app.model = "orig-model"
        app.effort = "low"
        self._run_colon(app, "model stale-model")
        model_req = len(client.calls)
        self._run_colon(app, "effort high")
        effort_req = len(client.calls)

        # Adopt B (gen 1) then re-adopt A (gen 2)
        app._adopt_session({"session_id": "sess-b", "info": {"model": "model-b", "reasoning_effort": "medium"}})
        app._adopt_session({"session_id": SID, "info": {"model": "fresh-model", "reasoning_effort": ""}})
        self.assertEqual(app._session_generation, 2)
        revisited_effort = app.effort

        _answer(app, model_req, {"key": "model", "value": "stale-model"})
        _answer(app, effort_req, {"key": "reasoning", "value": "high"})
        self.assertEqual(app.model, "fresh-model")
        self.assertEqual(app.effort, revisited_effort)
        self.assertNotEqual(app.effort, "high")

    def test_blocker4_slash_driven_sends_and_busy_steer_blocked_by_pending_setting(self) -> None:
        app, client, _clock = self._make_armed_app()
        self._register(app, "plan", "skillcmd")
        self._run_colon(app, "model pending-m")

        # :plan returning "send"
        self._run_colon(app, "plan build it")
        plan_req = len(client.calls)
        _answer(app, plan_req, {"type": "send", "message": "plan prompt"})
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertEqual(app.composer.text, "")

        # :skillcmd returning "skill"
        self._run_colon(app, "skillcmd")
        skill_req = len(client.calls)
        _answer(app, skill_req, {"type": "skill", "message": "skill body"})
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertEqual(app.composer.text, "")

        # Non-colon plan mode typed prompt + Ctrl+T while setting pending
        app.plan_mode = True
        app._on_input(Key(CHAR, "i"))  # enter INSERT
        type_text(app, "user typed")
        app._on_input(Key(ENTER))
        pm_req = len(client.calls)
        _answer(app, pm_req, {"type": "send", "message": "wrapped plan"})
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertEqual(app.composer.text, "user typed")

        # Busy :steer while setting pending
        app2, client2, _clock2 = self._make_armed_app(busy=True)
        self._run_colon(app2, "model pending-m")
        self._run_colon(app2, "steer nudge")
        self.assertEqual(client2.named("session.steer"), [])
        self.assertEqual(app2.composer.text, "")

    def test_blocker5_colon_steer_idle_leaves_rewind_and_composer_intact(self) -> None:
        app, client, _clock = self._make_armed_app()
        rewind = Rewind("row-1", 1, ())
        _enter_normal(app, "my draft")

        # Blocked by pending setting: neither rewind nor composer touched
        self._run_colon(app, "model pending-m")
        model_req = len(client.calls)
        app.rewind = rewind
        app._on_input(Key(CHAR, ":"))
        _press(app, "steer side question")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit"), [])
        self.assertIs(app.rewind, rewind)
        self.assertEqual(app.composer.text, "my draft")

        # Unblocked: sends steer prompt without consuming rewind or draft
        _answer(app, model_req, {"key": "model", "value": "pending-m"})
        app._on_input(Key(CHAR, ":"))
        _press(app, "steer side question")
        app._on_input(Key(ENTER))
        self.assertEqual(client.named("prompt.submit"), [{"session_id": SID, "text": "side question"}])
        self.assertIs(app.rewind, rewind)
        self.assertEqual(app.composer.text, "my draft")

    def test_blocker6_rerouted_local_handlers_preserve_from_colon_for_prefill(self) -> None:
        for cmd in ("reasoning show", "model --global", "export"):
            with self.subTest(cmd=cmd):
                app, client, clock = self._make_armed_app()
                self._register(app, cmd.split()[0])
                app.export_said = True
                _enter_normal(app, "keep me")
                self._run_colon(app, cmd)
                req_id = len(client.calls)
                _answer(app, req_id, {"type": "prefill", "message": "wiped"})
                self.assertIsNotNone(app.slot)
                self.assertEqual(app._draft().text, "keep me")
                self._answer_slot(app, clock, Key(CHAR, "1"))  # Cancel
                self.assertEqual(app.composer.text, "keep me")

    def test_blocker7_branched_session_id_confirms_for_non_branch_and_after_draft_edit(self) -> None:
        # Non-"branch" command returning branched_session_id
        app, client, clock = self._make_armed_app()
        self._register(app, "fork")
        _enter_normal(app, "keep me")
        self._run_colon(app, "fork")
        req_id = len(client.calls)
        _answer(app, req_id, {"type": "exec", "output": "forked", "branched_session_id": "child-1"})
        self.assertIsNotNone(app.slot)
        self.assertEqual(app.sid, SID)
        self._answer_slot(app, clock, Key(CHAR, "1"))  # Cancel
        self.assertEqual(app.sid, SID)
        self.assertEqual(app.composer.text, "keep me")

        # :branch approved on draft v1, then draft edited to v2 before branched_session_id returns
        app2, client2, clock2 = self._make_armed_app()
        self._register(app2, "branch")
        _enter_normal(app2, "draft v1")
        self._run_colon(app2, "branch")
        self._answer_slot(app2, clock2, Key(CHAR, "2"))  # Approve branch on v1
        req_id2 = max(idx for idx, (m, _p) in enumerate(client2.calls, 1) if m == "slash.exec")
        app2.composer.replace(len(app2.composer.text), len(app2.composer.text), " v2")
        _answer(app2, req_id2, {"type": "exec", "output": "branched", "branched_session_id": "child-2"})
        self.assertIsNotNone(app2.slot)
        self.assertEqual(app2.sid, SID)

    def test_secondary_quit_with_draft_and_colon_queued_command_on_stop(self) -> None:
        # :quit with live draft confirms; cancel keeps session open
        app, _client, clock = self._make_armed_app()
        _enter_normal(app, "unsent draft")
        self._run_colon(app, "quit")
        self.assertIsNotNone(app.slot)
        self.assertIsNone(app.exit_code)
        self._answer_slot(app, clock, Key(CHAR, "1"))
        self.assertIsNone(app.exit_code)
        self.assertEqual(app.composer.text, "unsent draft")
        self._run_colon(app, "quit")
        self._answer_slot(app, clock, Key(CHAR, "2"))
        self.assertEqual(app.exit_code, 0)

        # Queued colon command on stop does not inject into empty composer
        app2, _client2, _clock2 = self._make_armed_app(busy=True)
        self._register(app2, "compact")
        self._run_colon(app2, "compact")
        self.assertEqual(len(app2.queued), 1)
        app2._hold_queue("Stopped")
        self.assertEqual(app2.composer.text, "")

    def test_overlapping_effort_both_orders_reject_stale_callback(self) -> None:
        # Order 1: old (high) answers first while newer (xhigh) is still pending
        app, client, _clock = self._make_armed_app()
        app.effort = "low"
        app.queued.append(app_module.QueuedLine("queued prompt"))
        self._run_colon(app, "effort high")
        req_old = len(client.calls)
        self._run_colon(app, "effort xhigh")
        req_new = len(client.calls)

        _answer(app, req_old, {"key": "reasoning", "value": "high"})
        self.assertEqual(app.effort, "low")
        self.assertEqual(app.effort_asked, "xhigh")
        self.assertEqual(client.named("prompt.submit"), [])

        _answer(app, req_new, {"key": "reasoning", "value": "xhigh"})
        self.assertEqual(app.effort, "xhigh")
        self.assertEqual(app.effort_asked, "")
        self.assertEqual(len(client.named("prompt.submit")), 1)

        # Order 2: new (xhigh) answers first, then stale old (high) arrives later
        app2, client2, _clock2 = self._make_armed_app()
        app2.effort = "low"
        self._run_colon(app2, "effort high")
        req_old2 = len(client2.calls)
        self._run_colon(app2, "effort xhigh")
        req_new2 = len(client2.calls)

        _answer(app2, req_new2, {"key": "reasoning", "value": "xhigh"})
        self.assertEqual(app2.effort, "xhigh")
        self.assertEqual(app2.effort_asked, "")
        app2.queued.append(app_module.QueuedLine("after xhigh"))
        _answer(app2, req_old2, {"key": "reasoning", "value": "high"})
        self.assertEqual(app2.effort, "xhigh")
        self.assertEqual(app2.effort_asked, "")
        self.assertEqual(client2.named("prompt.submit"), [])

    def test_model_non_applied_outcomes_hold_queue_even_on_busy_completion(self) -> None:
        for outcome in ("empty_value", "confirm_required_after_confirmed"):
            with self.subTest(outcome=outcome):
                app, client, clock = self._make_armed_app(busy=True)
                app.model = "old-model"
                if outcome == "empty_value":
                    self._run_colon(app, "model new-model")
                    req_id = len(client.calls)
                    app.queued.append(app_module.QueuedLine("queued under old"))
                    _answer(app, req_id, {"key": "model", "value": ""})
                else:
                    self._run_colon(app, "model guarded-model")
                    req1 = len(client.calls)
                    _answer(app, req1, {"key": "model", "value": "", "confirm_required": True, "confirm_message": "Costly."})
                    self._answer_slot(app, clock, Key(CHAR, "2"))  # Confirm switch
                    req2 = max(idx for idx, (m, _p) in enumerate(client.calls, 1) if m == "config.set")
                    app.queued.append(app_module.QueuedLine("queued under old"))
                    _answer(app, req2, {"key": "model", "value": "", "confirm_required": True, "confirm_message": "Still."})

                self.assertTrue(app.queue_held)
                self.assertEqual(client.named("prompt.submit"), [])
                # Turn finishes later: held queue must NOT auto-send under old-model
                app._on_event(Event("message.complete", SID, {"text": "done"}))
                self.assertEqual(client.named("prompt.submit"), [])
                self.assertTrue(app.queue_held)

    def test_busy_steer_colon_provenance_never_leaks_to_composer(self) -> None:
        # 1. Pending setting blocks busy :steer without touching composer
        app, client, _clock = self._make_armed_app(busy=True)
        _enter_normal(app, "keep draft")
        app.effort_asked = "high"
        self._run_colon(app, "steer colon steer")
        self.assertEqual(app.composer.text, "keep draft")
        self.assertEqual(client.named("session.steer"), [])

        # 2. Refused busy :steer when turn ended and another prompt is starting -> must NOT give back to composer
        app2, client2, _clock2 = self._make_armed_app(busy=True)
        _enter_normal(app2, "keep draft")
        self._run_colon(app2, "steer late colon steer")
        steer_req = max(idx for idx, (m, _p) in enumerate(client2.calls, 1) if m == "session.steer")
        # Simulate queued line + turn ended + starting
        app2.turns_ended += 1
        app2.starting = "other prompt"
        _refuse(app2, steer_req, 4010, "turn already ended")
        self.assertEqual(app2.composer.text, "keep draft")

        # 3. Expired busy :steer -> must NOT give back to composer
        app3, _client3, clock3 = self._make_armed_app(busy=True)
        _enter_normal(app3, "keep draft")
        self._run_colon(app3, "steer expired colon steer")
        clock3.now += app_module.CALL_ANSWER_SECONDS + 1.0
        app3._expire_calls()
        self.assertEqual(app3.composer.text, "keep draft")

        # 4. Session switch while busy :steer is in flight -> _steer_back must NOT give back to composer
        app4, client4, _clock4 = self._make_armed_app(busy=True)
        _enter_normal(app4, "keep draft")
        self._run_colon(app4, "steer switched colon steer")
        steer_req4 = max(idx for idx, (m, _p) in enumerate(client4.calls, 1) if m == "session.steer")
        app4.sid = "other-sid"
        _refuse(app4, steer_req4, 4010, "refused")
        self.assertEqual(app4.composer.text, "keep draft")

        # 5. Refused busy :steer re-queues with from_colon=True; stop/recall never put it into composer
        app5, client5, _clock5 = self._make_armed_app(busy=True)
        _enter_normal(app5, "keep draft")
        self._run_colon(app5, "steer requeued colon steer")
        steer_req5 = max(idx for idx, (m, _p) in enumerate(client5.calls, 1) if m == "session.steer")
        # While turn is still busy (transcript.running=True), refusal queues into app5.queued with from_colon=True
        _refuse(app5, steer_req5, 4010, "not steerable")
        self.assertEqual(len(app5.queued), 1)
        self.assertTrue(app5.queued[0].from_colon)
        # With live draft, stop holds queue without touching draft
        app5._hold_queue("Stopped")
        self.assertEqual(app5.composer.text, "keep draft")
        self.assertTrue(app5.queue_held)
        self.assertTrue(app5.queued[0].from_colon)
        # With empty draft, stop cancels colon-origin queued steer without giving it back to composer
        app5.composer.replace(0, len(app5.composer.text), "")
        app5.queue_held = False
        app5._hold_queue("Stopped")
        self.assertEqual(app5.composer.text, "")
        self.assertEqual(app5.queued, deque())
        self.assertFalse(app5.queue_held)

        # 5b. Refused busy :steer when turn ended and default-model check holds starting:
        # queued behind starting with from_colon=True (never given back to composer)
        app5b, client5b, _clock5b = self._make_armed_app(busy=True)
        app5b.default_route = ("old-model", "provider")
        _enter_normal(app5b, "keep draft")
        self._run_colon(app5b, "steer starting colon steer")
        steer_req5b = max(idx for idx, (m, _p) in enumerate(client5b.calls, 1) if m == "session.steer")
        app5b._on_event(Event("message.complete", SID, {"text": "done"}))
        _refuse(app5b, steer_req5b, 4010, "not steerable")
        self.assertIsNotNone(app5b.starting)
        self.assertTrue(app5b.starting_from_colon)
        self.assertEqual(app5b.composer.text, "keep draft")
        # If gateway drops/session adopts while starting is held, starting_from_colon prevents giving back to composer
        app5b._adopt_session({"session_id": "other-sid"})
        self.assertEqual(app5b.composer.text, "keep draft")
        self.assertIsNone(app5b.starting)
        self.assertFalse(app5b.starting_from_colon)

        # 6. Gateway lost with in-flight colon steer -> never gives back to composer
        app6, _client6, _clock6 = self._make_armed_app(busy=True)
        _enter_normal(app6, "keep draft")
        self._run_colon(app6, "steer lost colon steer")
        app6._settle_lost_calls()
        self.assertEqual(app6.composer.text, "keep draft")

    def test_expanded_colon_prompt_preserves_provenance_across_queue_stop_and_recall(self) -> None:
        app, client, _clock = self._make_armed_app(busy=True)
        self._register(app, "skill")
        _enter_normal(app, "keep draft")

        # :skill while busy queues the command, then on turn.ended runs slash.exec and expands into a prompt;
        # if another turn starts while slash.exec is in flight, its "send" expansion becomes a queued prompt.
        self._run_colon(app, "skill my-skill arg")
        self.assertEqual(len(app.queued), 1)
        self.assertTrue(app.queued[0].from_colon)
        app._on_event(Event("message.complete", SID, {"text": "done"}))
        slash_req = max(idx for idx, (m, _p) in enumerate(client.calls, 1) if m == "slash.exec")
        app.turn_pending = True
        _answer(app, slash_req, {"type": "send", "message": "/not-a-slash expanded prompt", "display": ":skill my-skill arg"})
        self.assertEqual(len(app.queued), 1)
        self.assertTrue(app.queued[0].from_colon)
        self.assertIsNone(app.queued[0].command)

        # Up recall with live draft does not touch draft; with empty draft cancels colon-origin prompt without restoring text
        app._on_input(Key(CHAR, "i"))
        app._on_input(Key(UP))
        self.assertEqual(app.composer.text, "keep draft")
        self.assertEqual(len(app.queued), 1)

        # Stop with empty draft cancels colon-origin prompt without giving it back to composer
        app.composer.replace(0, len(app.composer.text), "")
        app._hold_queue("Stopped")
        self.assertEqual(app.composer.text, "")
        self.assertEqual(len(app.queued), 0)

        # Up recall with empty draft also cancels colon-origin prompt without restoring into composer
        app_up, client_up, _clock_up = self._make_armed_app(busy=True)
        self._register(app_up, "skill")
        self._run_colon(app_up, "skill my-skill arg")
        app_up._on_event(Event("message.complete", SID, {"text": "done"}))
        slash_up = max(idx for idx, (m, _p) in enumerate(client_up.calls, 1) if m == "slash.exec")
        app_up.turn_pending = True
        _answer(app_up, slash_up, {"type": "send", "message": "/not-a-slash expanded prompt", "display": ":skill my-skill arg"})
        self.assertEqual(len(app_up.queued), 1)
        app_up._on_input(Key(CHAR, "i"))
        app_up._on_input(Key(UP))
        self.assertEqual(app_up.composer.text, "")
        self.assertEqual(len(app_up.queued), 0)

        # If drained while idle (e.g. from queue into _start_turn paused/held), never reruns as slash command or leaks to draft
        app2, client2, _clock2 = self._make_armed_app(busy=True)
        self._register(app2, "skill")
        _enter_normal(app2, "keep draft")
        self._run_colon(app2, "skill my-skill arg")
        app2._on_event(Event("message.complete", SID, {"text": "done"}))
        slash_req2 = max(idx for idx, (m, _p) in enumerate(client2.calls, 1) if m == "slash.exec")
        app2.turn_pending = True
        _answer(app2, slash_req2, {"type": "send", "message": "/quit", "display": ":skill my-skill arg"})
        self.assertEqual(len(app2.queued), 1)
        self.assertTrue(app2.queued[0].from_colon)
        app2._on_event(Event("message.complete", SID, {"text": "done"}))
        for idx, (method, _params) in enumerate(client2.calls, 1):
            if method == "config.get":
                _answer(app2, idx, {"value": "claude-sonnet-4"})
        self.assertIsNone(app2.exit_code)
        self.assertEqual(client2.named("prompt.submit"), [{"session_id": SID, "text": "/quit", "queued": True}])

    def test_superseded_model_switch_records_recent_without_overwriting_active_route(self) -> None:
        app, client, _clock = self._make_armed_app()
        app.model = "claude-sonnet-4"
        app.model_provider = "anthropic"
        app._switch_model("claude-opus-5-5@openrouter")
        first = len(client.calls)
        app._switch_model("claude-haiku-4@anthropic")
        second = len(client.calls)
        with mock.patch.object(app_module, "record_recent") as rec:
            with mock.patch.object(app, "_omh_home", return_value=mock.sentinel.home):
                app._on_response(
                    Response(first, {"key": "model", "value": "claude-opus-5-5", "provider": "openrouter", "scope": "session"}, None)
                )
                # Superseded response recorded in recents, but active model/provider stay untouched.
                self.assertEqual(rec.call_args_list, [mock.call(mock.sentinel.home, "claude-opus-5-5", "openrouter")])
                self.assertEqual(app.model, "claude-sonnet-4")
                self.assertEqual(app.model_provider, "anthropic")
                self.assertEqual(app.model_asked, "claude-haiku-4@anthropic")
                app._on_response(
                    Response(second, {"key": "model", "value": "claude-haiku-4", "provider": "anthropic", "scope": "session"}, None)
                )
                self.assertEqual(app.model, "claude-haiku-4")
                self.assertEqual(app.model_provider, "anthropic")
                self.assertEqual(app.model_asked, "")

    def test_enter_session_does_not_return_colon_origin_queued_prompt_to_composer(self) -> None:
        app, _client, _clock = self._make_armed_app(busy=True)
        app.queued.append(app_module.QueuedLine("expanded colon prompt", from_colon=True))
        app._enter_session({"session_id": "next-sid", "stored_id": "next-stored"})
        self.assertEqual(app.composer.text, "")
        self.assertEqual(len(app.queued), 0)

    def test_model_confirm_and_pending_setting_state_cleaned_on_session_and_gateway_reset(self) -> None:
        # 1. _adopt_session closes matching model_confirm_id slot and pops local_questions/waiting_requests
        app, _client, _clock = self._make_armed_app()
        app._confirm_model(
            {"confirm_message": "Guarded model"}, "", "opus-5-5", "sonnet-4",
            lambda: None, lambda: None, manage_queue=True,
        )
        confirm_id = app.model_confirm_id
        self.assertTrue(confirm_id)
        self.assertIsNotNone(app.slot)
        self.assertEqual(app.slot.request_id, confirm_id)
        self.assertIn(confirm_id, app.local_questions)
        app._adopt_session({"session_id": "next-sid"})
        self.assertEqual(app.model_confirm_id, "")
        self.assertNotIn(confirm_id, app.local_questions)
        self.assertIsNone(app.slot)

        # 2. _close_questions_unanswered clears model_confirm_id
        app2, _client2, _clock2 = self._make_armed_app()
        app2._confirm_model(
            {"confirm_message": "Guarded model"}, "", "opus-5-5", "sonnet-4",
            lambda: None, lambda: None, manage_queue=True,
        )
        self.assertTrue(app2.model_confirm_id)
        app2._close_questions_unanswered()
        self.assertEqual(app2.model_confirm_id, "")

        # 3. _settle_lost_calls clears in-flight model_asked and effort_asked
        app3, _client3, _clock3 = self._make_armed_app()
        app3._switch_model("opus-5-5")
        app3._set_effort("high")
        self.assertEqual(app3.model_asked, "opus-5-5")
        self.assertEqual(app3.effort_asked, "high")
        app3._settle_lost_calls()
        self.assertEqual(app3.model_asked, "")
        self.assertEqual(app3.effort_asked, "")
        self.assertEqual(app3._pending_setting_block(), "")

    def test_colon_mode_blocks_alt_p_and_closes_on_ctrl_o_pager(self) -> None:
        app, _client, _clock = self._make_armed_app()
        _enter_normal(app, "draft text")
        app._on_input(Key(CHAR, ":"))
        self.assertIsNotNone(app.colon)

        # Alt+P must not trigger proofread while colon mode is open
        with mock.patch.object(app, "_start_proofread") as start_pr, mock.patch.object(app, "_open_proofread_issue") as open_pr:
            app._on_input(Key(CHAR, "p", alt=True))
        start_pr.assert_not_called()
        open_pr.assert_not_called()
        self.assertIsNotNone(app.colon)

        # Ctrl+O opens details view and closes colon so it does not linger underneath
        app.transcript.add_user("hello")
        app._on_input(Key(CHAR, "o", ctrl=True))
        self.assertIsNone(app.colon)
        self.assertIsNotNone(app.pager)

    def test_default_model_drift_confirmation_does_not_hold_or_drain_user_queue(self) -> None:
        # Keep on default-model drift must NOT set queue_held or emit QUEUE_HELD_SETTING_NOTICE
        app, _client, _clock = self._make_armed_app()
        app.queued.append(app_module.QueuedLine("queued prompt"))
        app._on_default_switched(
            SID,
            ("opus-5-5", "anthropic"),
            {"model": "opus-5-5", "route": " (anthropic)", "current": "sonnet-4"},
            "opus-5-5@anthropic",
            confirmed=False,
            result={"confirm_required": True, "confirm_message": "Guarded default"},
        )
        self.assertIsNotNone(app.slot)
        app.slot.armed_at = -1.0
        app._on_input(Key(ENTER))  # Keep is choice 0
        self.assertFalse(app.queue_held)
        self.assertNotIn(app_module.QUEUE_HELD_SETTING_NOTICE, transcript_notices(app))

        # Switch on default-model drift must NOT prematurely drain app.queued while confirmed switch is in flight
        app2, client2, _clock2 = self._make_armed_app()
        app2.queued.append(app_module.QueuedLine("queued prompt"))
        app2._on_default_switched(
            SID,
            ("opus-5-5", "anthropic"),
            {"model": "opus-5-5", "route": " (anthropic)", "current": "sonnet-4"},
            "opus-5-5@anthropic",
            confirmed=False,
            result={"confirm_required": True, "confirm_message": "Guarded default"},
        )
        app2.slot.armed_at = -1.0
        app2._on_input(Key(DOWN))
        app2._on_input(Key(ENTER))  # Switch is choice 1
        self.assertEqual(client2.named("prompt.submit"), [])
        self.assertEqual(len(app2.queued), 1)

    def test_pending_setting_blocks_plan_mode_queue_cutin_and_respects_vim_prefix_and_subagent_view(self) -> None:
        # 1. Queued prompt (plain or plan-mode) cannot cut in via Ctrl+Enter or Space Enter while setting switch is pending
        app, client, _clock = self._make_armed_app(busy=True)
        app.queued.append(app_module.QueuedLine("do thing"))
        app.model_asked = "opus-5-5"
        app._on_input(Key(ENTER, ctrl=True))
        self.assertEqual(len(app.queued), 1)
        self.assertEqual(client.named("session.steer"), [])
        self.assertIn("Waiting for model switch to opus-5-5 to finish before sending.", transcript_notices(app))

        app.transcript.blocks.clear()
        _enter_normal(app)
        app._on_input(Key(CHAR, " "))
        app._on_input(Key(ENTER))
        self.assertEqual(len(app.queued), 1)
        self.assertEqual(client.named("session.steer"), [])
        self.assertIn("Waiting for model switch to opus-5-5 to finish before sending.", transcript_notices(app))

        # A plan-mode queued prompt also never cuts in via Ctrl+Enter or Space Enter
        app.queued.clear()
        plan_cmd = SlashInvocation("plan", "plan task", None, for_plan_mode=True)
        app.queued.append(app_module.QueuedLine("plan task", command=plan_cmd))
        app._on_input(Key(ENTER, ctrl=True))
        self.assertEqual(len(app.queued), 1)
        self.assertEqual(client.named("session.steer"), [])

        # 2. Pending Vim `g` prefix + Enter is consumed by Vim grammar, not blocked with a pending-setting notice
        app2, _client2, _clock2 = self._make_armed_app()
        _enter_normal(app2, "draft line")
        app2.model_asked = "opus-5-5"
        app2._on_input(Key(CHAR, "g"))
        self.assertEqual(app2.composer._prefix, "g")
        app2._on_input(Key(ENTER))
        self.assertEqual(app2.composer._prefix, "")
        self.assertFalse(any("Waiting for model switch" in n for n in transcript_notices(app2)))

        # 3. _block_pending_submit returns False while viewing a subagent
        app3, _client3, _clock3 = self._make_armed_app()
        type_text(app3, "subagent draft")
        app3.model_asked = "opus-5-5"
        app3.viewing = mock.MagicMock()
        self.assertFalse(app3._block_pending_submit(Key(ENTER)))


if __name__ == "__main__":
    unittest.main()
