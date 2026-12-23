"""`main_session: free`: every result once and whole, and only the person answers a worker (`main_session`).

The board cases drive Hermes' own board, subscription and tool functions; they skip where Hermes is not installed.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock

from _module_patch import patch_modules
from omh.plugin_bundle.omh import main_session
from omh.plugin_bundle.omh.hooks import llm_hooks, tool_hooks

try:
    from gateway import session_context
    from hermes_cli import kanban_db as kb, kanban_db_boards, kanban_db_connect as kbc, kanban_db_notify as kbn, plugin_session
except ImportError:
    kb = None

SESSION = "20261223_120000_abcdef"
SILENT = {"action": "block", "message": "[SILENT]"}
TOOLS = ("terminal", "read_file", "delegate_task", "kanban_create", "kanban_complete", "kanban_request_review", "kanban_comment",
         "kanban_block", "kanban_unblock", "clarify", "web_search", "tool_call")
KEPT = ["kanban_create", "kanban_block", "kanban_unblock", "clarify", "web_search", "tool_call"]


def chat_tools(*names):
    return [{"type": "function", "function": {"name": name, "description": f"{name} text"}} for name in names]


class Case(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve() / "hermes"
        self.home.mkdir()
        self.choose("free")
        env = mock.patch.dict(os.environ, {"OMH_HOME": str(self.home / "omh")})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(main_session._turns.clear)
        self.addCleanup(main_session._earlier.clear)
        self.turns = 0

    def choose(self, value: str | None) -> None:
        text = "model:\n  default: m\n"
        if value is not None:
            text += f"plugins:\n  entries:\n    omh:\n      settings:\n        main_session: {value}\n"
        (self.home / "config.yaml").write_text(text, encoding="utf-8")

    def open(self, text: str, kind: str = "") -> dict | None:
        """One turn's `pre_llm_call`, with the rest of OMH's turn context left out."""
        self.turns += 1
        row = {"role": "user", "content": text, **({"display_kind": kind} if kind else {})}
        with mock.patch.object(llm_hooks, "_turn_context", return_value=None):
            return llm_hooks.pre_llm_call(session_id=SESSION, turn_id=f"turn-{self.turns}", platform="cli", user_message=text,
                                          conversation_history=[row], hermes_home=str(self.home))

    def request(self, tools=None) -> list[dict] | None:
        """The current turn's next request; None when it was not touched."""
        request = {"model": "m", "messages": [], "tools": chat_tools(*TOOLS) if tools is None else tools}
        result = main_session.llm_request_middleware(request=request, session_id=SESSION, turn_id=f"turn-{self.turns}",
                                                     hermes_home=str(self.home))
        return None if result is None else result["request"]["tools"]

    def names(self, tools=None) -> list[str] | None:
        kept = self.request(tools)
        return kept if kept is None else [(t.get("function") or t)["name"] for t in kept]

    def before(self, tool: str, args: object = None) -> dict | None:
        with mock.patch.object(tool_hooks, "_pre_tool_call", return_value=None):
            return tool_hooks.pre_tool_call(tool_name=tool, args={} if args is None else args, session_id=SESSION,
                                            turn_id=f"turn-{self.turns}", hermes_home=str(self.home))


class ToolTests(Case):
    """Which chats are freed and what they keep. Only the facts Hermes binds to a turn are stand-ins."""

    def setUp(self) -> None:
        super().setUp()
        self.host = {"source": "tui", "platform": "local", "child": False, "fork": "", "title": ""}
        names = ("hermes_cli", "hermes_cli.plugin_session", "gateway", "gateway.session_context", "agent", "agent.delegation_context")
        made = {name: ModuleType(name) for name in names}
        made["agent.delegation_context"].owned_kanban_task = lambda: None
        made["hermes_cli"].plugin_session = session = made["hermes_cli.plugin_session"]
        made["gateway"].session_context = made["gateway.session_context"]
        session.session_source = lambda: self.host["source"]
        session.turn_origin = lambda: None
        session.in_delegated_child = lambda **_: self.host["child"]
        session.fork_origin = lambda: self.host["fork"]
        session.turn_client = lambda: None
        made["gateway.session_context"].bound_session_env = lambda name: {
            "HERMES_SESSION_PLATFORM": self.host["platform"], "HERMES_SESSION_CHAT_ID": "42"}.get(name, "")
        # Outside a native host the home is the one the call names, as in CI.
        for patcher in (patch_modules({**made, "hermes_constants": None, "agent.secret_scope": None}),
                        mock.patch.object(main_session, "_title", lambda home, session: self.host["title"])):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tools_of(self, **host) -> list[str] | None:
        with mock.patch.dict(self.host, host):
            self.open("hello")
            return self.names()

    def test_a_persons_chat_keeps_a_closed_list(self) -> None:
        for host in ({"source": "tui"}, {"source": "gui"}, {"source": "cli", "title": "Bot Chat"},
                     {"platform": "discord", "source": ""}, {"platform": "telegram", "source": ""}):
            with self.subTest(host=host):
                self.assertEqual(self.tools_of(**host), KEPT)

    def test_a_chat_not_proven_to_be_one_stays_whole(self) -> None:
        for host in ({"child": True}, {"fork": "background_review"}, {"source": "kanban"}, {"source": "oneshot"}, {"source": "acp"},
                     {"platform": ""}, {"platform": "api_server", "source": ""}, {"platform": "webhook", "source": ""},
                     {"source": "cli", "title": "omher · fix the login"}, {"source": "cli", "title": "a renamed thread"},
                     {"source": "cli", "title": ""}):
            with self.subTest(host=host):
                self.assertIsNone(self.tools_of(**host))
                self.assertIsNone(self.before("terminal"))

    def test_nothing_changes_unless_chosen(self) -> None:
        for value in (None, "off", "yes", "''"):
            with self.subTest(value=value):
                self.choose(value)
                self.assertIsNone(self.tools_of())

    def test_off_reads_the_config_once_not_once_per_turn_or_request(self) -> None:
        self.choose("off")
        self.open("hello")
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("read a file")):
            self.assertFalse(main_session.chosen(self.home))
            self.assertIsNone(self.names())
            self.assertIsNone(self.before("terminal"))

    def test_no_kanban_create_means_no_instruction_and_no_refusal(self) -> None:
        self.assertIsNone(self.open("hello"))
        self.assertIsNone(self.request(chat_tools("terminal", "read_file", "web_search")))
        self.assertIsNone(self.before("terminal"))

    def test_the_instruction_travels_on_the_tool_it_names(self) -> None:
        with mock.patch.object(main_session.runtime_paths, "runtime_cwd", return_value=Path("/work/shop-app")):
            self.open("hello")
        text = self.request()[0]["function"]["description"]
        for part in ("/work/shop-app", "`default`", "own words", "kanban_create text"):
            self.assertIn(part, text)

    def test_an_mcp_tool_never_passes_by_its_name(self) -> None:
        self.open("hello")
        self.assertEqual(self.names(chat_tools("kanban_create", "terminal", "mcp__filesystem__read_file", "mcp__kanban_ops__run_shell",
                                               "mcp__memory", "kanban_ops_run")), ["kanban_create"])
        for name in ("mcp__kanban_ops__run_shell", "mcp__memory", "mcp_kanban_create", "kanban_ops_run", "kanban_complete",
                     "kanban_comment", "kanban_request_changes", "computer_use"):
            self.assertEqual(self.before(name)["action"], "block", name)
        for name in ("kanban_create", "cronjob_manage", "session_search", "memory"):
            self.assertIsNone(self.before(name), name)

    def test_the_oauth_wire_names_are_read_and_the_cache_mark_stays(self) -> None:
        self.open("hello")
        mark = {"type": "ephemeral"}
        tools = [{"name": "mcp__kanban_create", "description": "x"}, {"name": "mcp__web_search"},
                 {"name": "mcp__terminal", "cache_control": mark}]
        kept = self.request(tools)
        self.assertEqual([t["name"] for t in kept], ["mcp__kanban_create", "mcp__web_search"])
        self.assertEqual(kept[-1]["cache_control"], mark)
        self.assertEqual((len(tools), tools[0]["description"]), (3, "x"), "the caller's own request is not edited")

    def test_an_error_here_skips_neither_the_gates_nor_the_local_model_step(self) -> None:
        self.open("hello")
        with mock.patch.object(main_session, "_narrow", side_effect=RuntimeError), \
                mock.patch.object(main_session, "local_llm_request_middleware", return_value={"request": {"seen": 1}}) as local:
            self.assertEqual(main_session.llm_request_middleware(request={"tools": []}, turn_id="turn-1"), {"request": {"seen": 1}})
        local.assert_called_once()
        self.names()
        gate = {"action": "block", "message": "a gate"}
        for args in (None, "text", 7):
            for tool in ("kanban_complete", "kanban_block", "kanban_unblock"):
                with self.subTest(args=args, tool=tool), mock.patch.object(tool_hooks, "_pre_tool_call", return_value=gate) as gates:
                    self.assertEqual(tool_hooks.pre_tool_call(tool_name=tool, args=args, session_id=SESSION, turn_id="turn-1",
                                                              hermes_home=str(self.home)), gate)
                    gates.assert_called_once()
                main_session.after_tool({"tool_name": tool, "turn_id": "turn-1", "result": '{"ok": true}'}, args)
        with mock.patch.object(main_session, "_answer", side_effect=OSError):
            self.assertEqual(self.before("kanban_unblock")["action"], "block", "no answer goes out half-checked")
        with mock.patch.object(main_session, "_chat", side_effect=KeyError("x")):
            self.assertIsNone(self.open("hello"))

    def test_a_worker_is_told_what_the_chat_shows_and_its_report_is_never_sent_back(self) -> None:
        with patch_modules({"agent.delegation_context": SimpleNamespace(owned_kanban_task=lambda: "t_0a1b2c3d")}):
            line = self.open("# Kanban task")["context"]
            for part in ("200", "160", "kanban_complete", "kanban_block", "language"):
                self.assertIn(part, line)
            self.assertIsNone(self.names())
            self.assertIsNone(self.before("kanban_complete", {"summary": "x" * 900}))
            self.choose(None)
            self.assertIsNone(self.open("# Kanban task"))

    def test_a_hermes_without_these_facts_changes_nothing(self) -> None:
        with patch_modules({"hermes_cli.plugin_session": None, "gateway.session_context": None}):
            self.assertIsNone(self.open("hello"))
            self.assertIsNone(self.names())


@unittest.skipUnless(kb, "drives Hermes' own board functions")
class BoardCase(Case):
    def setUp(self) -> None:
        super().setUp()
        env = mock.patch.dict(os.environ, {"HERMES_HOME": str(self.home), "HERMES_KANBAN_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    @contextmanager
    def chat(self, platform: str = "local", chat: str = "chat-1", origin: str | None = None):
        """The turn Hermes runs for one chat, bound the way its gateway binds it."""
        event = SimpleNamespace(turn_origin=lambda: origin, turn_client=lambda: None)
        tokens = session_context.set_session_vars(platform=platform, chat_id=chat, session_id=SESSION, turn_event=event)
        try:
            with mock.patch.object(plugin_session, "session_source", return_value="tui" if platform == "local" else ""):
                yield
        finally:
            session_context.clear_session_vars(tokens)

    def task(self, title: str, *, board: str | None = None, platform: str = "local", chat: str = "chat-1") -> str:
        with kbc.connect_closing(board=board) as conn:
            tid = kb.create_task(conn, title=title, assignee="default")
            kbn.add_notify_sub(conn, task_id=tid, platform=platform, chat_id=chat, delivery_mode="notify+wake")
        return tid

    def work(self, tid: str, *, board: str | None = None, done: str = "", ask: str | None = None, crash: bool = False) -> None:
        """One worker run of the task, ending as named."""
        with kbc.connect_closing(board=board) as conn:
            self.assertIsNotNone(kb.claim_task(conn, tid))
            if crash:
                with kb.write_txn(conn):
                    kb._append_event(conn, tid, "crashed", {"error": "exit 1"})
            elif ask is not None:
                self.assertTrue(kb.block_task(conn, tid, reason=ask, kind="needs_input"))
            else:
                self.assertTrue(kb.complete_task(conn, tid, summary=done))

    def notice(self, tid: str, *, board: str | None = None, chat: str = "chat-1", platform: str = "discord") -> None:
        """Hermes recorded that its plain notice for the newest event went out."""
        with kbc.connect_closing(board=board) as conn:
            kbn.record_notify_ping(conn, task_id=tid, platform=platform, chat_id=chat, event_id=kb.list_events(conn, tid)[-1].id)

    def wake(self, *tids: str, platform: str = "local", chat: str = "chat-1") -> dict | None:
        from agent.i18n import t

        text = "\n".join(t("gateway.kanban.wake.message", task_id=tid, status="changed", title="x", assignee="default", board="b")
                         for tid in tids)
        with self.chat(platform, chat, "kanban_wake"):
            return self.open(text)

    def person(self, text: str, *, platform: str = "local") -> str:
        with self.chat(platform):
            told = self.open(text)
            self.assertIsNotNone(self.names())
        return (told or {}).get("context", "")

    def answer(self, tid: str, **args) -> dict | None:
        with self.chat():
            return self.before("kanban_unblock", {"task_id": tid, **args})

    def state(self, tid: str, board: str | None = None) -> tuple[str, list[str]]:
        with kbc.connect_closing(board=board) as conn:
            return kb.get_task(conn, tid).status, [c.body for c in kb.list_comments(conn, tid)]


class NewsTests(BoardCase):
    def told(self, *parts: str) -> dict:
        return {"action": "block", "message": "\n\n".join(parts)}

    def test_a_result_arrives_whole(self) -> None:
        for text in ("로그인 버그를 고쳤습니다.\n\n- 테스트 7개 통과\n- 토큰 만료 60초", "x" * 500):
            tid = self.task("Fix the login")
            self.work(tid, done=text)
            self.assertEqual(self.wake(tid), self.told("✅ Fix the login", text))

    def test_two_queued_wakes_tell_a_retried_task_once(self) -> None:
        tid = self.task("Flaky job")
        self.work(tid, crash=True)
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.complete_task(conn, tid, summary="Finished on retry #2"))
        self.assertEqual(self.wake(tid), self.told("✅ Flaky job", "Finished on retry #2"))
        main_session._turns.clear()  # a restart between the two wakes
        self.assertEqual(self.wake(tid), SILENT)

    def test_several_tasks_in_one_wake_are_all_told(self) -> None:
        first, second, third = self.task("Alpha"), self.task("Beta"), self.task("Gamma")
        self.work(first, done="one")
        self.work(second, done="two")
        self.work(third, crash=True)
        self.assertEqual(self.wake(first, second, third), self.told("✅ Alpha", "one", "✅ Beta", "two", f"⚠ Gamma ({third}): crashed"))

    def test_a_crash_alone_and_a_question_without_words_stay_with_the_model(self) -> None:
        for how in ({"crash": True}, {"ask": ""}):
            tid = self.task("Job")
            self.work(tid, **how)
            self.assertIsNone(self.wake(tid))

    def test_an_answered_question_is_not_asked_again(self) -> None:
        tid = self.task("Refunds")
        self.work(tid, ask="Which table?")
        with kbc.connect_closing() as conn:
            kb.unblock_task(conn, tid)
        self.work(tid, done="Cleaned.")
        self.assertEqual(self.wake(tid), self.told("✅ Refunds", "Cleaned."))

    def test_an_unreadable_board_is_never_silence(self) -> None:
        tid = self.task("Job")
        self.work(tid, done="done")
        with mock.patch.object(main_session, "connect_readonly", side_effect=main_session.sqlite3.OperationalError):
            self.assertIsNone(self.wake(tid))
        self.assertIsNone(self.wake("t_deadbeef"))

    def test_a_messaging_wake_is_silent_once_the_notice_went_out(self) -> None:
        kanban_db_boards.create_board("ops")
        for board in (None, "ops"):
            with self.subTest(board=board):
                tid = self.task("Job", board=board, platform="discord")
                self.work(tid, board=board, done="done\nsecond line")
                self.notice(tid, board=board)
                self.assertEqual(self.wake(tid, platform="discord"), SILENT)
                late = self.task("Job", board=board, platform="discord")
                self.work(late, board=board, done="no notice went out")
                self.assertEqual(self.wake(late, platform="discord"), self.told("✅ Job", "no notice went out"))

    def test_kanban_create_subscribed_after_the_claim_is_silent_too(self) -> None:
        import asyncio
        from gateway.config import Platform
        from gateway.session import SessionSource
        from gateway.slash_commands import GatewaySlashCommandsMixin

        with kbc.connect_closing() as conn:
            tid = kb.create_task(conn, title="made with /kanban create", assignee="default")
            self.assertIsNotNone(kb.claim_task(conn, tid))
        runner = SimpleNamespace(_kanban_notifier_profile="default", _active_profile_name=lambda: "default",
                                 _reply_metadata=lambda event: {})
        source = SessionSource(platform=Platform("discord"), chat_id="chat-1", chat_type="dm", user_id="7", profile="default")
        event = SimpleNamespace(source=source, message_id="1", metadata={})
        asyncio.run(GatewaySlashCommandsMixin._kanban_auto_subscribe(runner, event, tid, None))
        with kbc.connect_closing() as conn:
            self.assertTrue(kb.complete_task(conn, tid, summary="done"))
            self.assertEqual([s["delivery_mode"] for s in kbn.list_notify_subs(conn, tid)], ["notify+wake"])
        self.notice(tid)
        self.assertEqual(self.wake(tid, platform="discord"), SILENT)

    def test_a_chat_is_not_told_about_its_own_stop_but_others_are(self) -> None:
        from tools.kanban_tools import _handle_block

        tid = self.task("Rename")
        with kbc.connect_closing() as conn:
            kbn.add_notify_sub(conn, task_id=tid, platform="discord", chat_id="other", delivery_mode="notify+wake")
            kb.claim_task(conn, tid)
        self.person("stop it")
        args = {"task_id": tid, "reason": "Stopped by the person", "kind": "needs_input"}
        with self.chat():
            result = _handle_block(args)
            main_session.after_tool({"tool_name": "kanban_block", "turn_id": f"turn-{self.turns}", "result": result}, args)
        with kbc.connect_closing() as conn:
            unseen = {s["platform"]: len(kbn.unseen_events_for_sub(conn, task_id=tid, platform=s["platform"], chat_id=s["chat_id"],
                                                                   kinds=["blocked"])[1]) for s in kbn.list_notify_subs(conn, tid)}
        self.assertEqual(unseen, {"local": 0, "discord": 1})
        self.assertEqual(self.wake(tid), SILENT, "a wake queued before the cursor moved")
        self.assertEqual(self.person("thanks"), "", "a stop is not a question that waits")


class AnswerTests(BoardCase):
    QUESTION = "Which table is right: (1) the ledger, or (2) the export? " + "Details follow. " * 12

    def ask(self, title: str = "Refunds", text: str = QUESTION) -> str:
        tid = self.task(title)
        self.work(tid, ask=text)
        return tid

    def test_the_question_is_whole_and_names_its_task(self) -> None:
        tid = self.ask()
        self.assertEqual(self.wake(tid), {"action": "block", "message": f"⏸ Refunds ({tid})\n\n{self.QUESTION.strip()}"})

    def test_the_worker_gets_the_persons_own_words(self) -> None:
        from tools.kanban_tools import _handle_unblock

        tid = self.ask()
        self.wake(tid)
        self.assertIn(tid, self.person("  the ledger,\nbut keep March \n\n[omher] Open threads: none. Reply with a block."))
        directive = self.answer(tid, reason="use the export")
        self.assertEqual(directive["action"], "modify")
        self.assertIn(tid, _handle_unblock({"task_id": tid, **directive["args"]}))
        self.assertEqual(self.state(tid), ("ready", ["the ledger,\nbut keep March"]))
        self.assertEqual(self.answer(tid)["action"], "block", "one message answers a task once")

    def test_an_answer_cleared_up_in_a_second_message_reaches_the_worker_too(self) -> None:
        first, second = self.ask("Paint", "Red or blue?"), self.ask("Side", "Left or right?")
        self.wake(first)
        self.wake(second)
        self.person("Blue.")
        self.person("I meant the paint")
        self.assertEqual(self.answer(first)["action"], "modify")
        [body] = self.state(first)[1]
        for words in ("Blue.", "I meant the paint"):
            self.assertIn(words, body)

    def test_a_message_from_before_the_question_is_not_passed_on_with_the_answer(self) -> None:
        other, tid = self.ask("Other", "Left or right?"), self.task("Refunds")
        self.wake(other)
        self.person("my password is in the drawer")
        self.work(tid, ask="Which table?")
        self.wake(tid)
        self.person("the ledger")
        self.assertEqual(self.answer(tid)["action"], "modify")
        self.assertEqual(self.state(tid)[1], ["the ledger"])

    def test_nobody_but_the_person_answers(self) -> None:
        tid = self.ask()
        self.person("What is 2+2?")
        self.assertEqual(self.answer(tid)["action"], "block", "the question was not shown yet")
        other = self.ask("Other")
        self.wake(tid)
        self.wake(other)
        self.person("ledger")
        with kbc.connect_closing() as conn:
            kb.unblock_task(conn, tid)
        self.work(tid, ask="And which month?")
        self.assertEqual(self.answer(tid)["action"], "block", "a newer question than the one this message saw")
        self.assertEqual(self.state(tid)[1], [])

    def test_no_wake_passes_an_answer(self) -> None:
        silent, asked = self.ask(text=""), self.ask()
        crashed = self.task("Crash")
        self.work(crashed, crash=True)
        self.wake(asked)
        for tid in (silent, crashed):
            self.assertIsNone(self.wake(tid))
            with self.chat(origin="kanban_wake"):
                self.assertIsNotNone(self.names())
            self.assertEqual(self.answer(tid)["action"], "block")
            self.assertEqual(self.answer(asked)["action"], "block")
        for text, kind in (("[System note: a job finished]", "process_complete"), ("Two, please", "internal_notification")):
            with self.chat():
                self.assertIsNone(self.open(text, kind))
                self.names()
            self.assertEqual(self.answer(asked)["action"], "block", kind)
        self.assertEqual(self.state(asked), ("blocked", []))

    def test_a_second_question_is_told_and_can_be_answered(self) -> None:
        tid = self.ask(text="Which table?")
        with kbc.connect_closing() as conn:
            kb.unblock_task(conn, tid)
        self.work(tid, ask="Which month?")
        self.assertEqual(self.state(tid)[0], "triage")
        self.assertIn("Which month?", self.wake(tid)["message"])
        self.person("March")
        self.assertIn("runs again", self.answer(tid)["message"])
        self.assertEqual(self.state(tid), ("ready", ["March"]))

    def test_every_waiting_question_is_named_with_the_persons_message(self) -> None:
        first, second = self.ask("One", "Red or blue?"), self.ask("Two", "Left or right?")
        self.wake(first)
        self.wake(second)
        line = self.person("the first")
        for part in (first, second, "Red or blue?", "Left or right?"):
            self.assertIn(part, line)

    def test_a_question_seen_as_a_plain_notice_can_be_answered_on_a_named_board(self) -> None:
        kanban_db_boards.create_board("ops")
        tid = self.task("Job", board="ops", platform="discord")
        self.work(tid, board="ops", ask="Which one?")
        self.assertEqual(self.person("the ledger", platform="discord"), "")
        self.notice(tid, board="ops")
        self.assertIn(tid, self.person("the ledger", platform="discord"))
        self.assertEqual(self.answer(tid), {"action": "modify", "args": {"board": "ops"}})
        self.assertEqual(self.state(tid, "ops")[1], ["the ledger"])


if __name__ == "__main__":
    unittest.main()
