"""Vim NORMAL `:` command line (D4, D5, D6) and pending model/effort send ordering (D8)."""

from __future__ import annotations

import unittest
from unittest import mock

from _tui_lines import line_text
from test_tui_modes import SID, make_app, type_text
from test_tui_rewind import Clock
from test_tui_subagents import FIRST

from omh.tui import app as app_module
from omh.tui.app import Attachment, Rewind
from omh.tui.gateway import Response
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

        # Catalog not loaded yet
        app.catalog = ()
        app.known_slash = app_module.known_names(())
        app._on_input(Key(CHAR, ":"))
        _press(app, "mystery")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])
        self.assertIn("loading", self._notices(app)[-1].lower())

        # Catalog loaded, still unknown
        app.catalog = (("skills", "List skills"),)
        app.known_slash = app_module.known_names(app.catalog)
        app._on_input(Key(CHAR, ":"))
        _press(app, "mystery")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls, [])
        self.assertIn("Unknown command: /mystery", self._notices(app)[-1])
        self.assertEqual(app.composer.text, "draft")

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


if __name__ == "__main__":
    unittest.main()
