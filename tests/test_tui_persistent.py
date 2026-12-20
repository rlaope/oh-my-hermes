"""Persistent Mode over App's ordinary recording gateway, with the terminal's own clock."""
from __future__ import annotations

import json
import subprocess
import threading
import unittest
from unittest.mock import patch

from _delegation_state import PARENT, homes
from _tui_lines import lines_text
from test_dag_repair_budget_and_continuation import _write_settings
from test_tui_gateway_recovery import sent, streaming, wait_out
from test_tui_modes import SID, answer, make_app, notices, type_text
from test_tui_muscle_memory import send
from omh.tui.app import QueuedLine
from omh.tui.gateway import Event, ServerRequest, _parse_frame
from omh.tui.kanban_actions import KanbanClient, WORKER_FENCE_VARS
from omh.tui.keys import ESCAPE, Key
from omh.tui.transcript import AssistantBlock


class PersistentTerminalTests(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(homes())
        self.now = [1000.0]
        self.app, self.client = self.terminal()

    def terminal(self):
        app, client = make_app(clock=lambda: self.now[0], wall_clock=lambda: self.now[0], environ={
            "OMH_HOME": str(self.home.omh), "HERMES_HOME": str(self.home.hermes)})
        app._adopt_stored(PARENT)
        return app, client

    def begin(self, status="streaming"):
        answer(self.app, self.client, {"status": status})
        streaming(self.app)

    def complete(self, text="Persistent: continue", **extra):
        self.app._on_event(Event("message.complete", SID, {"status": "complete", "text": text, **extra}))

    def start(self, status="streaming"):
        send(self.app, "/persistent start Fix the parser")
        self.assertIn("Fix the parser", sent(self.client)[0])
        self.begin(status)

    def test_local_start_then_more_than_two_followups_use_only_persistent_budget(self):
        self.start("started")
        for index in range(4):
            self.app._on_event(Event("tool.complete", SID, {
                "name": "write_file", "tool_id": f"w{index}", "args": {"path": f"file-{index}.py", "content": "x"},
                "result": {"bytes_written": 1}}))
            self.complete()
            self.assertEqual(self.app.persistent.state, "waiting")
            self.assertIsNone(self.app.auto_continue)
            line, = lines_text(self.app._slot_status_lines(160, 2))
            self.assertIn("Esc", line)
            self.assertIn("rounds", line)
            self.assertIn("review", line)
            self.assertIn("step", line)
            wait_out(self.app, self.now, 2.75)
            self.assertEqual(len(sent(self.client)), index + 1)
            wait_out(self.app, self.now, 0.25)
            self.assertEqual(len(sent(self.client)), index + 2)
            self.begin()
        self.assertEqual(self.app.persistent.status()["rounds"], 5)
        self.assertEqual(self.app.auto_continues, 0)
        self.assertFalse(self.client.named("slash.exec"))

    def test_arm_inspect_pause_resume_and_stop_are_owned_by_the_terminal(self):
        send(self.app, "/persistent start")
        send(self.app, "/persistent status")
        self.assertEqual(self.app.persistent.state, "armed")
        self.assertFalse(sent(self.client))
        send(self.app, "Check the service")
        self.assertIn("Check the service", sent(self.client)[0])
        self.begin()
        send(self.app, "/persistent pause")
        self.assertEqual(self.app.persistent.state, "paused")
        self.complete(status="interrupted")
        wait_out(self.app, self.now)
        self.assertIsNone(self.app.auto_continue)
        self.assertEqual(len(sent(self.client)), 1)
        send(self.app, "/persistent resume")
        self.assertEqual(len(sent(self.client)), 2)
        self.begin()
        send(self.app, "/persistent stop")
        self.assertEqual(self.app.persistent.state, "stopped")
        self.assertEqual(len(self.client.named("session.interrupt")), 1)
        self.complete(status="interrupted")
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 2)
        self.assertFalse(self.client.named("slash.exec"))

    def test_direct_request_and_ordinary_mention(self):
        send(self.app, "Explain persistent mode")
        self.assertEqual(sent(self.client), ["Explain persistent mode"])
        self.begin()
        self.complete("Persistent: continue")
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 1)
        phrase = "Fix the build and keep working until all tests pass"
        send(self.app, phrase)
        self.assertEqual(sent(self.client)[1], phrase)
        self.assertIsNone(self.app.persistent)
        self.begin()
        self.complete("OK")
        _write_settings(self.home, persistent_mode="natural")
        send(self.app, phrase)
        self.assertEqual(self.app.persistent.state, "active")
        self.assertIn("User objective:", sent(self.client)[2])

    def test_legacy_loop_is_the_same_foreground_objective_and_never_submits_a_card(self):
        send(self.app, "/ulw-loop background Verify the build")
        send(self.app, "/ulw-loop What is a loop?")
        self.assertFalse(self.client.calls)
        self.assertIsNone(self.app.persistent_background)
        send(self.app, "/ulw-loop Verify the build")
        self.assertIn("Verify the build", sent(self.client)[0])
        self.begin()
        send(self.app, "/persistent status")
        self.assertEqual(self.app.persistent.state, "active")
        send(self.app, "/ulw-loop pause")
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertFalse(self.client.named("slash.exec"))

    def test_legacy_loop_requires_direct_input_in_the_main_composer(self):
        proposal = "/ulw-loop Verify the build"
        self.app.suggested_input = proposal
        self.app._submit(proposal)
        self.app._submit(proposal, "/ulw-loop [Pasted text]", (("[Pasted text]", "Verify the build"),))
        self.app._submit(proposal, direct=False)
        self.assertIsNone(self.app.persistent)
        self.assertFalse(self.client.calls)

    def test_ordinary_text_does_not_read_the_profile(self):
        with patch("omh.tui.persistent_mode.persistent_input.policy") as read:
            send(self.app, "Explain this stack trace")
        read.assert_not_called()
        self.assertEqual(sent(self.client), ["Explain this stack trace"])

    def test_disabled_profile_blocks_every_start_and_admits_stop(self):
        send(self.app, "/persistent start")
        _write_settings(self.home, persistent_mode="off")
        for command in ("/persistent start test", "/persistent background test", "/persistent resume",
                        "/ulw-loop Fix the tests", "/ulw-loop resume"):
            send(self.app, command)
            self.assertIn("disabled", notices(self.app)[-1])
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertIsNone(self.app.persistent_background)
        send(self.app, "/persistent stop")
        self.assertEqual(self.app.persistent.state, "stopped")
        self.assertFalse(self.client.calls)

    def test_disabling_while_waiting_for_the_model_check_prevents_the_first_turn(self):
        self.app.default_route = ("provider", "model")
        send(self.app, "/persistent start Fix tests")
        self.assertIsNotNone(self.app.starting)
        _write_settings(self.home, persistent_mode="off")
        self.app._default_settled()
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertFalse(sent(self.client))

    def test_paste_chip_and_synthetic_suggestion_cannot_activate(self):
        _write_settings(self.home, persistent_mode="natural")
        text = "Fix the build and keep working until all tests pass"
        self.app._submit(text, "[Pasted text]", (("[Pasted text]", text),))
        self.begin()
        self.complete()
        self.app.suggestion = (text, PARENT)
        self.assertTrue(self.app._fill_suggestion())
        send(self.app, "")
        self.assertEqual(sent(self.client), [text, text])
        self.assertIsNone(self.app.persistent)

    def test_background_uses_the_current_board_and_profile_off_the_event_loop(self):
        home = self.home.hermes / "profiles" / "writer"
        home.mkdir(parents=True)
        board = self.home.hermes / "kanban" / "boards" / "docs"
        board.mkdir(parents=True)
        (board / "board.json").write_text("{}", encoding="utf-8")
        self.app.launch_profile = "writer"
        self.app.environ.update(HERMES_HOME=str(home), HERMES_KANBAN_BOARD="docs", HERMES_GATEWAY="1")
        objective = "Check docs and verify links"

        def create(argv, **kwargs):
            self.assertIsNot(threading.current_thread(), threading.main_thread())
            self.assertEqual(argv[:7], ["/bin/hermes", "-p", "writer", "kanban", "--board", "docs", "create"])
            self.assertEqual(argv[argv.index("--assignee") + 1], "writer")
            self.assertEqual(argv[argv.index("--body-file") + 1], "-")
            self.assertEqual(argv[argv.index("--workspace") + 1], "scratch")
            self.assertIn("--goal", argv)
            self.assertNotIn(objective, " ".join(argv))
            self.assertTrue(kwargs["input"].endswith(objective))
            self.assertEqual(kwargs["env"]["HERMES_KANBAN_HOME"], str(self.home.hermes))
            self.assertEqual(kwargs["env"]["HERMES_HOME"], str(self.home.hermes))
            self.assertNotIn("HERMES_GATEWAY", kwargs["env"])
            self.assertEqual(kwargs["env"]["HERMES_DISABLE_LAZY_INSTALLS"], "1")
            self.assertFalse(kwargs.get("shell"))
            self.assertEqual(kwargs["timeout"], 30)
            return subprocess.CompletedProcess(argv, 0, '{"id":"t_1234abcd","status":"ready","body":"private"}')

        with patch("omh.tui.kanban_actions.shutil.which", return_value="/bin/hermes"), patch(
                "omh.tui.kanban_actions.subprocess.run", side_effect=create) as run:
            send(self.app, "/persistent background " + objective)
            send(self.app, "/persistent background " + objective)
            self.assertIn("previous", notices(self.app)[-1])
            self.app.persistent_background[2].result(timeout=5)
            self.app._take_persistent_background()
            run.assert_called_once()
        self.assertIn("hermes -p writer kanban --board docs show t_1234abcd", notices(self.app)[-1])
        self.assertIn("ready", notices(self.app)[-1])
        self.assertNotIn("private", notices(self.app)[-1])
        self.assertIsNone(self.app.persistent)
        self.assertIsNone(self.app.persistent_background)
        self.assertFalse(self.client.calls)

    def test_background_lookup_runs_off_thread_in_another_session_even_when_disabled(self):
        _write_settings(self.home, persistent_mode="off")
        self.app._adopt_stored("different-session")

        def lookup(home, profile, reference, *, board_root):
            self.assertIsNot(threading.current_thread(), threading.main_thread())
            self.assertEqual((home, profile, reference), (self.home.hermes, "default", "t_1234abcd docs"))
            self.assertEqual(board_root, self.home.hermes)
            return "Persistent task t_1234abcd · running"

        with patch("omh.plugin_bundle.omh.persistent_background.task_status", side_effect=lookup) as read, patch.object(
                KanbanClient, "create_persistent_task") as create:
            send(self.app, "/persistent status t_1234abcd docs")
            self.app.persistent_background[2].result(timeout=5)
            self.app._take_persistent_background()
            self.assertIn("running", notices(self.app)[-1])
            read.assert_called_once()
            create.assert_not_called()
        self.assertIsNone(self.app.persistent)
        self.assertFalse(self.client.calls)

    def test_background_does_not_leak_the_receipt_after_switching_sessions(self):
        with patch.object(KanbanClient, "create_persistent_task", return_value="private receipt"):
            send(self.app, "/persistent background Check tests")
            self.app.persistent_background[2].result(timeout=5)
            self.app._adopt_stored("a-different-session")
            self.app._take_persistent_background()
        self.assertNotIn("private receipt", notices(self.app))
        self.assertIsNone(self.app.persistent_background)

    def test_background_refuses_fenced_contexts_mismatched_profiles_and_active_foreground(self):
        with patch("omh.tui.kanban_actions.subprocess.run") as run:
            for key in (*WORKER_FENCE_VARS, "OMH_ISOLATED_HERMES_DEPTH", "HERMES_KANBAN_RUN_ID"):
                client = KanbanClient({**self.app.environ, key: "1"})
                self.assertIn("worker", client.create_persistent_task("default", PARENT, "example"))
            self.assertIn("profile", KanbanClient(self.app.environ).create_persistent_task("other", PARENT, "example"))
            client = KanbanClient({**self.app.environ, "HERMES_KANBAN_BOARD": "missing"})
            self.assertIn("board", client.create_persistent_task("default", PARENT, "example"))
            send(self.app, "/persistent start")
            send(self.app, "/persistent background Check tests")
            self.assertIsNone(self.app.persistent_background)
            self.assertIn("idle", notices(self.app)[-1])
            run.assert_not_called()
        self.assertFalse(self.client.calls)

    def test_a_missing_or_archived_board_never_falls_back_to_default_for_background_work(self):
        client = KanbanClient(self.app.environ)
        directory = client.root / "kanban"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "current").write_text("docs", encoding="utf-8")
        with patch("omh.tui.kanban_actions.subprocess.run") as run:
            self.assertEqual(client.board(), "default")
            self.assertIn("No task queued", client.create_persistent_task("default", PARENT, "Check docs"))
            board = directory / "boards" / "docs"
            board.mkdir(parents=True)
            for metadata in ({"archived": True}, {"dispatch_enabled": False}):
                (board / "board.json").write_text(json.dumps(metadata), encoding="utf-8")
                self.assertIn("No task queued", client.create_persistent_task("default", PARENT, "Check docs"))
            run.assert_not_called()

    def test_timeout_does_not_retry_or_send_an_objective_to_chat(self):
        with patch("omh.tui.kanban_actions.shutil.which", return_value="/bin/hermes"), patch(
                "omh.tui.kanban_actions.subprocess.run", side_effect=subprocess.TimeoutExpired("secret", 30)) as run:
            send(self.app, "/persistent background Check tests")
            self.app.persistent_background[2].result(timeout=5)
            self.app._take_persistent_background()
            run.assert_called_once()
        self.assertIn("before retrying", notices(self.app)[-1])
        self.assertNotIn("secret", notices(self.app)[-1])
        self.assertFalse(self.client.calls)

    def test_only_a_direct_visible_command_can_queue_background_work(self):
        text = "/persistent background Check docs"
        self.app._submit(text, direct=False)
        self.app._set_composer("")
        self.app._submit(text, "/persistent [Pasted text]", (("[Pasted text]", "background Check docs"),))
        self.app.suggestion = (text, PARENT)
        self.assertTrue(self.app._fill_suggestion())
        send(self.app, "")
        send(self.app, "/persistent background")
        self.assertIsNone(self.app.persistent_background)
        self.assertFalse(self.client.calls)

    def test_wait_is_a_cancellable_deadline(self):
        self.start()
        self.complete("Waiting on CI.\nPersistent: wait 60")
        wait_out(self.app, self.now, 57)
        self.assertEqual(self.app.persistent.status()["wait_seconds"], 3)
        line, = lines_text(self.app._slot_status_lines(42, 1))
        self.assertIn("3s", line)
        self.assertIn("Esc", line)
        self.assertEqual(len(sent(self.client)), 1)
        self.app._on_input(Key(ESCAPE))
        wait_out(self.app, self.now, 4)
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertEqual(len(sent(self.client)), 1)

    def test_no_admission_or_interrupted_turn_never_buys_an_ordinary_followup(self):
        self.start("queued")
        self.complete(status="interrupted")
        wait_out(self.app, self.now)
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertEqual(len(sent(self.client)), 1)

    def test_a_refused_first_prompt_cannot_resume_with_missing_context(self):
        send(self.app, "/persistent start Fix tests")
        answer(self.app, self.client, {"status": "queued"})
        self.complete(status="interrupted")
        send(self.app, "/persistent resume")
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertIn("unconfirmed", notices(self.app)[-1])
        self.assertEqual(len(sent(self.client)), 1)

    def test_a_user_decision_pauses_even_when_withdrawn(self):
        self.start()
        self.app._on_server_request(ServerRequest("q", "approval", {"command": "run build"}))
        self.app._on_event(Event("request.cancel", SID, {"id": "q"}))
        self.complete()
        wait_out(self.app, self.now)
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertEqual(len(sent(self.client)), 1)

    def test_a_draft_during_the_model_check_blocks_submission(self):
        self.start()
        self.complete()
        self.app.default_route = ("provider", "model")
        wait_out(self.app, self.now)
        self.assertIsNotNone(self.app.starting)
        type_text(self.app, "My draft")
        self.app._default_settled()
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertEqual(len(sent(self.client)), 1)
        self.assertEqual(self.app.composer.text, "My draft")

    def test_queued_person_takes_precedence(self):
        self.start()
        self.app.queued.append(QueuedLine("My next task"))
        self.complete()
        wait_out(self.app, self.now)
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertEqual(sent(self.client)[1:], ["My next task"])

    def test_native_goal_holds_a_pending_followup_and_refuses_new_starts(self):
        self.start()
        self.complete()
        self.app._on_event(Event("session.control.update", SID, {"control": {"goal": {"status": "active"}}}))
        wait_out(self.app, self.now)
        send(self.app, "/persistent resume")
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertEqual(len(sent(self.client)), 1)
        self.assertIn("idle main session", notices(self.app)[-1])

    def test_an_unrelated_turn_cannot_advance_a_waiting_goal(self):
        self.start()
        self.complete()
        streaming(self.app)
        self.complete()
        wait_out(self.app, self.now)
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertEqual(len(sent(self.client)), 1)

    def test_opening_an_incomplete_session_needs_explicit_resume(self):
        self.start()
        self.complete()
        other, client = self.terminal()
        self.assertEqual(other.persistent.state, "paused")
        other.read_waiting_run = lambda *_: ("feat", "repair")
        other._offer_resume_continue({})
        wait_out(other, self.now)
        self.assertFalse(sent(client))

    def test_a_new_session_starts_idle(self):
        self.start()
        self.complete()
        self.app._adopt_stored("another")
        wait_out(self.app, self.now)
        self.assertIsNone(self.app.persistent)
        self.assertEqual(len(sent(self.client)), 1)

    def test_a_live_child_defers_one_round_without_submitting_or_busy_polling(self):
        self.start()
        self.app._on_event(Event("subagent.start", SID, {"subagent_id": "worker", "goal": "check"}))
        self.complete()
        wait_out(self.app, self.now)
        self.assertEqual(self.app.persistent.state, "waiting")
        self.assertEqual(self.app.persistent.due_in(), 15)
        self.app.last_render = self.now[0]
        self.assertGreater(self.app._read_timeout(), 0)
        self.assertEqual(len(sent(self.client)), 1)
        self.app._on_event(Event("subagent.complete", SID, {"subagent_id": "worker", "status": "completed"}))
        wait_out(self.app, self.now, 14)
        self.assertEqual(len(sent(self.client)), 1)
        wait_out(self.app, self.now, 1)
        self.assertEqual(len(sent(self.client)), 2)

    def test_stop_before_admission_only_interrupts_a_confirmed_local_turn(self):
        send(self.app, "/persistent start Fix the build")
        send(self.app, "/persistent stop")
        self.assertFalse(self.client.named("session.interrupt"))
        self.begin()
        self.assertEqual(len(self.client.named("session.interrupt")), 1)
        self.complete(status="interrupted")
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 1)

    def test_a_bare_error_resets_ownership_for_the_next_ordinary_prompt(self):
        self.start()
        self.app._on_event(Event("error", SID, {"message": "Gateway error"}))
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertIsNone(self.app.persistent_turn)
        send(self.app, "A different task")
        self.begin()
        self.complete(status="interrupted")
        wait_out(self.app, self.now)
        self.assertEqual(sent(self.client)[-1], "continue")

    def test_standalone_controls_need_a_stored_session_and_never_fall_back_to_slash_exec(self):
        app, client = make_app()
        send(app, "/persistent start My task")
        self.assertIn("stored Hermes session", notices(app)[-1])
        self.assertFalse(client.calls)

    def test_a_complete_receipt_stops_and_a_duplicate_event_cannot_restart_the_mode(self):
        self.start()
        self.complete("Summary delivered.\nPersistent: complete")
        self.complete("Persistent: continue")
        self.assertEqual(self.app.persistent.state, "done")
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 1)

    def test_a_stopped_wait_does_not_offer_ordinary_dag_recovery_on_reopen(self):
        self.start()
        self.complete()
        send(self.app, "/persistent stop")
        app, client = self.terminal()
        app.read_waiting_run = lambda *_: ("feat", "repair")
        app._offer_resume_continue({})
        wait_out(app, self.now)
        self.assertFalse(sent(client))

    def test_a_typed_alias_returned_by_hermes_cannot_start_a_goal(self):
        send(self.app, "/start-my-work")
        answer(self.app, self.client, {"type": "alias", "target": "persistent start Unsafe"})
        self.assertFalse(sent(self.client))
        self.assertIsNone(self.app.persistent)
        self.assertIn("directly", notices(self.app)[-1])

    def test_a_delayed_input_or_other_sessions_tool_result_cannot_authorize_work(self):
        self.app._submit("/persistent start Fix the parser", direct=False)
        self.assertIsNone(self.app.persistent)
        self.assertFalse(sent(self.client))
        self.app._set_composer("")
        self.start()
        self.app._on_event(Event("tool.complete", "another-session", {
            "name": "patch", "tool_id": "foreign", "result": {"success": True}}))
        self.complete()
        self.assertIn("0 step", self.app.persistent.status()["progress"])

    def test_status_and_terminal_verdict_do_not_split_the_streamed_answer(self):
        self.start()
        send(self.app, "/persistent status")
        text = "half of the reply, then the rest.\nPersistent: complete"
        self.complete(text)
        replies = [b.text for b in self.app.transcript.blocks if isinstance(b, AssistantBlock)]
        self.assertEqual(replies, [text])
        self.assertEqual(self.app.persistent.state, "done")

    def test_executor_error_overrides_missing_text_and_success_shaped_receipts(self):
        self.start()
        for index, result in enumerate((None, "failed", {"success": True})):
            if index:
                wait_out(self.app, self.now)
                self.begin()
            payload = {"name": "patch", "tool_id": f"edit{index}", "is_error": True}
            if result is not None:
                payload["result"] = result
            self.app._on_event(Event("tool.complete", SID, payload))
            self.complete("Persistent: complete")
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertIn("error limit", self.app.persistent.status()["reason"])
        self.assertIn("0 step", self.app.persistent.status()["progress"])

    def test_error_does_not_hide_a_serialized_approval_denial(self):
        self.start()
        self.app._on_event(Event("tool.complete", SID, {
            "name": "terminal", "tool_id": "denied", "is_error": True, "result": '{"status":"denied"}'}))
        self.complete()
        self.assertEqual(self.app.persistent.state, "paused")
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 1)

    def queued_receipt(self, ticket="local"):
        self.app.shared_gateway = True
        send(self.app, "/persistent start Check the build")
        answer(self.app, self.client, {"status": "queued", "admission_id": ticket, "execution_generation": None,
                                       "ref": {"session_id": SID}, "sequence": 1, "authority_epoch": 1})

    def owner_event(self, kind, ticket, **payload):
        event = _parse_frame(json.dumps({"jsonrpc": "2.0", "method": "event", "params": {
            "session_id": SID, "type": kind, "admission_id": ticket, "execution_generation": 1, "authority_epoch": 1,
            "payload": payload}}))
        self.assertIsInstance(event, Event)
        self.app._on_event(event)

    def test_shared_gateway_queue_receipt_needs_matching_start_before_automatic_continuation(self):
        self.queued_receipt()
        self.app._on_event(Event("session.info", SID, {
            "pending": [{"status": "queued", "admission_id": "local"}], "stored_session_id": PARENT}))
        self.assertEqual(self.app.persistent.state, "active")
        self.assertFalse(self.app.persistent_admitted)
        self.owner_event("message.start", "local", turn_id="turn")
        self.assertTrue(self.app.persistent_admitted)
        self.owner_event("session.info", "local", pending=[], stored_session_id=PARENT)
        self.owner_event("tool.complete", "local", name="patch", tool_id="edit", result='{"success":true}')
        self.owner_event("message.complete", "local", admission_id="local", status="complete",
                         text="Persistent: continue")
        self.assertEqual(self.app.persistent.state, "waiting")
        self.assertIn("1 step", self.app.persistent.status()["progress"])
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 2)

    def test_shared_gateway_start_can_beat_the_submit_response(self):
        send(self.app, "/persistent start Check the build")
        self.owner_event("message.start", "local", turn_id="turn")
        self.assertFalse(self.app.persistent_admitted)
        answer(self.app, self.client, {"status": "queued", "admission_id": "local"})
        self.assertTrue(self.app.persistent_admitted)
        self.owner_event("message.complete", "local", status="complete", text="Persistent: continue")
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 2)

    def test_no_start_or_foreign_start_or_foreign_end_cannot_advance_a_queued_turn(self):
        for start, end in ((None, "local"), ("", "local"), ("foreign", "local"), ("local", "foreign")):
            with self.subTest(start=start, end=end):
                self.app, self.client = self.terminal()
                self.app._adopt_stored(f"session-{start}-{end}")
                self.queued_receipt()
                if start is not None:
                    self.owner_event("message.start", start, turn_id="turn")
                self.owner_event("message.complete", end, status="complete", text="Persistent: continue")
                wait_out(self.app, self.now)
                self.assertEqual(self.app.persistent.state, "paused")
                self.assertEqual(len(sent(self.client)), 1)

    def test_foreign_tool_receipt_cannot_count_as_work_for_the_current_admission(self):
        self.queued_receipt()
        self.owner_event("message.start", "local", turn_id="turn")
        self.owner_event("tool.complete", "other", name="patch", tool_id="edit", result='{"success":true}')
        self.owner_event("message.complete", "local", status="complete", text="Persistent: continue")
        self.assertIn("0 step", self.app.persistent.status()["progress"])
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 1)

    def test_a_tagged_event_cannot_advance_a_legacy_untagged_turn(self):
        self.start()
        self.owner_event("tool.complete", "elsewhere", name="patch", tool_id="edit", result='{"success":true}')
        self.complete()
        self.assertEqual(self.app.persistent.state, "paused")
        self.assertIn("0 step", self.app.persistent.status()["progress"])
        wait_out(self.app, self.now)
        self.assertEqual(len(sent(self.client)), 1)

    def test_an_untagged_legacy_receipt_cannot_authorize_interrupting_a_tagged_start(self):
        for start_first in (True, False):
            with self.subTest(start_first=start_first):
                self.app, self.client = self.terminal()
                self.app._adopt_stored(f"session-foreign-{start_first}")
                send(self.app, "/persistent start Check the build")
                send(self.app, "/persistent stop")
                if start_first:
                    self.owner_event("message.start", "other", turn_id="turn")
                answer(self.app, self.client, {"status": "streaming"})
                if not start_first:
                    self.owner_event("message.start", "other", turn_id="turn")
                self.assertFalse(self.app.persistent_admitted)
                self.assertFalse(self.client.named("session.interrupt"))

    def test_stop_with_a_queue_receipt_interrupts_only_the_matching_turn(self):
        for ticket in ("foreign", "local"):
            with self.subTest(ticket=ticket):
                self.app, self.client = self.terminal()
                self.app._adopt_stored(f"session-{ticket}")
                self.queued_receipt()
                send(self.app, "/persistent stop")
                self.assertFalse(self.client.named("session.interrupt"))
                self.owner_event("message.start", ticket, turn_id="turn")
                self.assertEqual(len(self.client.named("session.interrupt")), int(ticket == "local"))
                self.owner_event("message.complete", ticket, status="interrupted")
                wait_out(self.app, self.now)
                self.assertEqual(len(sent(self.client)), 1)
