"""A board worker sees what the chat that filed its card sees: a table over the origins Hermes stores, through `initialize`."""

from __future__ import annotations

from contextlib import closing
import json
import os
import sqlite3
import subprocess
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()
from omh.plugin_bundle.omh import kanban_lifecycle, persistent_background  # noqa: E402
from omh.plugin_bundle.omh.runtime_paths import resolve_homes  # noqa: E402
from omh.tui.kanban_actions import KanbanClient  # noqa: E402
from omh.tui.kanban_guards import CapabilityProbe, GuardedHermesClient  # noqa: E402
from omh.tui.kanban_ticket import create_ticket_integration  # noqa: E402
from _worker_card import created, delete_card, file_card, store_card, store_session  # noqa: E402
from test_memory_messenger import DISCORD_DM, DISCORD_OWNER, SLACK_DM, SLACK_OWNER, SLACK_TEAM, TELEGRAM_OWNER, _Messenger  # noqa: E402
from test_memory_prefetch_canonical import rendered_ids  # noqa: E402

CHANNEL, OTHER, THREAD = "1111111111111111111", "4444444444444444444", "2222222222222222222"
SLACK_CHAT = {"platform": "slack", "chat_type": "dm", "chat_id": SLACK_DM, "user_id": SLACK_OWNER, "chat_name": "ana"}


def discord(chat: str, kind: str = "group", **more: object) -> dict[str, object]:
    return {"platform": "discord", "chat_type": kind, "chat_id": chat, "user_id": DISCORD_OWNER, "chat_name": "shop", **more}


LOCAL = {"platform": "local", "chat_type": "dm", "chat_id": "local-1", "user_id": "uid:501"}

# (what filed the card, `sessions.source`, its origin, what the worker gets[, what created the session])
ORIGINS = (
    ("a Discord channel", "discord", discord(CHANNEL), "channel"),
    ("a thread Hermes opened there", "discord", discord(THREAD, "thread", parent_chat_id=CHANNEL, auto_thread_created=True), "channel"),
    ("another Discord channel", "discord", discord(OTHER), "nothing"),
    ("a thread somebody opened", "discord", discord(THREAD, "thread", parent_chat_id=CHANNEL), "nothing"),
    ("a Discord DM", "discord", discord(DISCORD_DM, "dm"), "dm"),
    ("a Slack channel", "slack", {**SLACK_CHAT, "chat_type": "group", "chat_id": SLACK_TEAM}, "slack"),
    ("the terminal", "cli", None, "owner"),
    ("the full-screen terminal", "tui", None, "owner"),
    ("a terminal through the gateway", "local", LOCAL, "owner", "cli"),
    ("the desktop app through the gateway", "local", LOCAL, "nothing", "desktop"),
    ("the desktop app", "desktop", None, "nothing"),
    ("an editor", "local", LOCAL, "nothing", "acp"),
    ("a relay that says local", "local", {**LOCAL, "chat_id": "room-7"}, "nothing", "local"),
    ("a gateway session nobody says who created", "local", LOCAL, "nothing"),
    ("a chat resumed in a terminal", "cli", LOCAL, "nothing", "discord"),
    ("a terminal's session that moved to a channel", "discord", discord(OTHER), "nothing", "cli"),
    ("the owner's Slack DM", "slack", SLACK_CHAT, "owner"),
    ("somebody else's Slack DM", "slack", {**SLACK_CHAT, "user_id": "U02OTHER"}, "nothing"),
    ("a Slack group DM", "slack", {**SLACK_CHAT, "chat_id": "G0MPIM123"}, "nothing"),
    ("a Telegram DM nobody is listed for", "telegram", {"platform": "telegram", "chat_type": "dm", "chat_id": TELEGRAM_OWNER, "user_id": TELEGRAM_OWNER}, "nothing"),
    ("a webhook", "webhook", {"platform": "webhook", "chat_type": "webhook", "chat_id": "webhook:shop:1"}, "nothing"),
    ("the API", "api_server", None, "nothing"),
    ("a cron job", "cron", {"platform": "local", "chat_type": "dm", "chat_id": "local-2"}, "nothing"),
    ("another agent", "a2a", {"platform": "local", "chat_type": "dm", "chat_id": "local-3"}, "nothing"),
    ("a worker's own session", "kanban", {"platform": "local", "chat_type": "dm", "chat_id": "local-4"}, "nothing"),
    ("a Matrix room", "matrix", {"platform": "matrix", "chat_type": "group", "chat_id": "!r:example.org", "user_id": "@ana:example.org"}, "nothing"),
    ("a chat that says it is a terminal", "cli", {"platform": "matrix", "chat_type": "dm", "chat_id": "!r:example.org"}, "nothing"),
    ("an origin that cannot be read", "discord", "{", "nothing"),
    ("a session without an origin", "discord", None, "nothing"),
)


class WorkerMemoryOriginTests(_Messenger):
    def setUp(self) -> None:
        super().setUp()
        # Many people may write to the Discord bot, one to Slack.
        self.write_env(DISCORD_ALLOW_ALL_USERS="true", SLACK_ALLOWED_USERS=SLACK_OWNER)
        self.facts = {"owner": self.owner_capture("The owner keeps a private release checklist.")}
        for name, platform, place in (
                ("channel", "discord", discord(CHANNEL)), ("dm", "discord", discord(DISCORD_DM, "dm")),
                ("slack", "slack", {**SLACK_CHAT, "chat_type": "group", "chat_id": SLACK_TEAM})):
            self.gateway(name, platform, **{field: value for field, value in place.items() if field != "platform"})
            self.facts[name] = str(self.capture(name, f"Reviews in {name} use the release checklist.")["record_id"])

    def chat(self, session: str, source: str, origin: object = None, created: str | None = None, **stored: object):
        """A session Hermes stored, with the memory provider of its last turn: that one says what the turn may read."""
        store_session(self.hermes, session, source, origin, created, **stored)
        place = {**origin} if isinstance(origin, dict) else {}
        said = place.pop("platform", source)
        return self.gateway(session, created or source if said == "local" else said if origin else source, **place)

    def worker(self, card: str, *, terminal: bool = False, session: str = "", board_db: object = ""):
        """The process Hermes' gateway starts for a card (`agent/managed_worker.py`): its own session is its `chat_id`, the account its `user_id`.

        Without a gateway it is a terminal session with the card in its environment."""
        self.workers = getattr(self, "workers", 0) + 1  # each run of a worker is a session of its own
        session = session or f"w-{card}-{self.workers}"
        with patch.dict(os.environ, {"HERMES_KANBAN_TASK": card, "HERMES_SESSION_SOURCE": "kanban", "HERMES_KANBAN_HOME": "", "HERMES_KANBAN_BOARD": "",
                                     "HERMES_KANBAN_DB": str(board_db)}):
            live = self.console(session) if terminal else self.gateway(
                session, "kanban", chat_id=session, user_id="uid:501", user_name=None, chat_name=None)
            return live, self.turn(live, 1, "release checklist", author_id="kanban:dispatcher", author_is_bot=True)

    def assert_gets(self, card: str, expected: str) -> None:
        wanted = [] if expected == "nothing" else [self.facts[expected]]
        for terminal in (False, True):
            with self.subTest(card=card, terminal=terminal):
                self.assertEqual(rendered_ids(self.worker(card, terminal=terminal)[1]), wanted)

    def test_a_worker_gets_what_the_chat_that_filed_its_card_sees(self) -> None:
        for number, (name, source, origin, expected, *creator) in enumerate(ORIGINS):
            with self.subTest(name=name):
                card, session = f"t_{number:08x}", f"filed-{number}"
                self.chat(session, source, origin, *creator)
                file_card(self.home, self.hermes, card, session)
                self.assert_gets(card, expected)

    def test_a_session_named_by_the_chat_decides_nothing(self) -> None:
        """Hermes stores the `session_id` a chat passes to `kanban_create`: filed from the channel in the name of the terminal, it is the channel's."""
        self.chat("console", "cli")
        self.chat("chat-b", "discord", discord(CHANNEL))
        store_card(self.hermes, "t_00000001", stamped="console")
        created(self.home, self.hermes, "t_00000001", "chat-b", session_id="console")
        self.assert_gets("t_00000001", "channel")

    def test_only_the_first_filing_counts(self) -> None:
        self.chat("console", "cli")
        self.chat("chat-b", "discord", discord(CHANNEL))
        file_card(self.home, self.hermes, "t_00000001", "chat-b")
        created(self.home, self.hermes, "t_00000001", "console", idempotency_key="k")
        self.assert_gets("t_00000001", "channel")

    def test_a_create_with_a_key_is_nobodys(self) -> None:
        """Hermes may answer it with the card another channel filed a moment ago, even in this chat's name, and does not say so."""
        self.chat("console", "cli")
        self.chat("chat-b", "discord", discord(CHANNEL))
        for card, session in (("t_00000001", "chat-b"), ("t_00000002", "console")):
            store_card(self.hermes, card, stamped=session, key="shared")
            created(self.home, self.hermes, card, session, idempotency_key="shared")
            self.assert_gets(card, "nothing")

    def test_a_card_without_a_key_is_noted_however_late_the_hook_runs(self) -> None:
        self.chat("console", "cli")
        store_card(self.hermes, "t_00000001", stamped="console", age=60)
        created(self.home, self.hermes, "t_00000001", "console")
        self.assert_gets("t_00000001", "owner")

    def test_a_bot_chat_hands_nothing_on(self) -> None:
        """A peer bot, a relay and a cron job write into it: by its name on any segment, or as it was made when somebody renamed it."""
        self.chat("named", "cli", title="Bot Chat")
        self.chat("segment", "local", LOCAL, "tui", parent="named")
        self.chat("before", "cli")
        self.chat("head", "cli", title="Bot Chat", parent="before")
        self.chat("renamed", "local", LOCAL, "cli", title="Plans", made_as_bot_chat=True)
        self.chat("aside", "cli", title="Bot Chat (cli aside)")
        self.chat("desktop", "local", LOCAL, "desktop", title="Bot Chat")
        self.chat("handed-off", "slack", SLACK_CHAT, "cli", title="Bot Chat")
        self.chat("plain", "local", LOCAL, "cli", title="Plans for the bot")
        for number, (session, expected) in enumerate((
                ("named", "nothing"), ("segment", "nothing"), ("before", "nothing"), ("renamed", "nothing"), ("aside", "nothing"),
                ("desktop", "nothing"), ("handed-off", "nothing"), ("plain", "owner"))):
            with self.subTest(session=session):
                file_card(self.home, self.hermes, f"t_{number:08x}", session)
                self.assert_gets(f"t_{number:08x}", expected)

    def test_a_title_that_cannot_be_read_is_nothing(self) -> None:
        self.chat("console", "cli")
        with closing(sqlite3.connect(self.hermes / "state.db")) as db, db:
            db.execute("ALTER TABLE sessions DROP COLUMN title")
        file_card(self.home, self.hermes, "t_00000001", "console")
        self.assert_gets("t_00000001", "nothing")

    def test_a_session_that_moves_later_changes_nothing(self) -> None:
        """`/resume` and `/handoff` rewrite the row of the session: here a channel's becomes the owner's, and a terminal's a channel's."""
        self.chat("chat-b", "discord", discord(CHANNEL))
        self.chat("console", "cli")
        file_card(self.home, self.hermes, "t_00000001", "chat-b")
        file_card(self.home, self.hermes, "t_00000002", "console")
        self.chat("chat-b", "slack", SLACK_CHAT)
        self.chat("console", "discord", discord(OTHER))
        self.assert_gets("t_00000001", "channel")
        self.assert_gets("t_00000002", "owner")

    def test_a_note_belongs_to_one_creation_of_a_card(self) -> None:
        """A deleted card's id comes back within the same second: filed elsewhere, or by nobody OMH saw."""
        self.chat("console", "cli")
        self.chat("chat-b", "discord", discord(CHANNEL))
        for session, expected in (("chat-b", "channel"), ("", "nothing")):
            file_card(self.home, self.hermes, "t_00000001", "console")
            self.assert_gets("t_00000001", "owner")
            delete_card(self.hermes, "t_00000001")
            self.assert_gets("t_00000001", "nothing")
            file_card(self.home, self.hermes, "t_00000001", session)
            self.assert_gets("t_00000001", expected)
            delete_card(self.hermes, "t_00000001")
        store_card(self.hermes, "t_00000002")
        with closing(sqlite3.connect(self.hermes / "kanban.db")) as board, board:
            board.execute("DELETE FROM task_events")
        created(self.home, self.hermes, "t_00000002", "console")
        self.assert_gets("t_00000002", "nothing")

    def test_a_note_belongs_to_one_board_file(self) -> None:
        self.chat("console", "cli")
        file_card(self.home, self.hermes, "t_00000001", "console")
        other = self.hermes.parent / "other-board.db"
        store_card(self.hermes, "t_00000001", board_db=other)
        self.assertEqual(rendered_ids(self.worker("t_00000001", board_db=other)[1]), [])
        # A pinned worker names another board, and Hermes files on the pinned one all the same.
        store_card(self.hermes, "t_00000002", stamped="console", board_db=other)
        created(self.home, self.hermes, "t_00000002", "console", board_db=other)
        store_card(self.hermes, "t_00000003", stamped="console", board_db=other)
        with patch_modules({"agent": NS(), "agent.delegation_context": NS(owned_kanban_task=lambda: os.environ["HERMES_KANBAN_TASK"])}):
            created(self.home, self.hermes, "t_00000003", "worker", worker_of="t_00000002", board_db=other, board="elsewhere")
        self.assertEqual(rendered_ids(self.worker("t_00000003", board_db=other)[1]), [self.facts["owner"]])
        self.assert_gets("t_00000003", "nothing")

    def test_another_profiles_session_is_nothing(self) -> None:
        """Two profiles share the board and one OMH home; the worker's profile is not the one that filed the card."""
        first = self.hermes / "profiles" / "first"
        first.mkdir(parents=True)
        store_session(first, "console", "cli")
        self.console("console")
        store_card(self.hermes, "t_00000001", stamped="console")
        created(self.home, first, "t_00000001", "console")
        self.assert_gets("t_00000001", "nothing")

    def test_the_terminals_board_writes_to_the_store_the_profile_names(self) -> None:
        (self.hermes / "config.yaml").write_text(f"plugins:\n  entries:\n    omh:\n      settings:\n        omh_home: {self.home}\n", encoding="utf-8")
        for environ in ({}, {"OMH_HOME": str(self.home.parent / "elsewhere")}):
            self.assertEqual(KanbanClient({"HERMES_HOME": str(self.hermes), "PATH": "", **environ}).omh_home, resolve_homes(hermes_home=self.hermes)[0])

    def test_no_note_or_no_such_session_here_is_nothing(self) -> None:
        self.chat("console", "cli")
        store_card(self.hermes, "t_00000001", stamped="console")  # `hermes kanban create` in a shell, or a profile without OMH
        file_card(self.home, self.hermes, "t_00000002", "a-session-of-another-profile")
        file_card(self.home, self.hermes, "t_00000003", "")
        for card in ("t_00000001", "t_00000002", "t_00000003", "t_00000009"):
            self.assert_gets(card, "nothing")

    def test_a_card_a_worker_files_is_the_first_chats(self) -> None:
        self.chat("chat-b", "discord", discord(CHANNEL))
        self.chat("worker", "kanban")
        self.chat("cron", "cron")
        file_card(self.home, self.hermes, "t_00000001", "chat-b")
        with patch_modules({"agent": NS(), "agent.delegation_context": NS(owned_kanban_task=lambda: os.environ["HERMES_KANBAN_TASK"])}):
            file_card(self.home, self.hermes, "t_00000002", "worker", stamped="chat-b", worker_of="t_00000001")
            file_card(self.home, self.hermes, "t_00000003", "worker", stamped="chat-b", worker_of="t_00000002")
            file_card(self.home, self.hermes, "t_00000004", "worker", worker_of="t_00000009")
        self.assert_gets("t_00000003", "channel")
        self.assert_gets("t_00000004", "nothing")
        with patch_modules({"agent": NS(), "agent.delegation_context": NS(owned_kanban_task=lambda: "")}):
            file_card(self.home, self.hermes, "t_00000005", "cron", worker_of="t_00000001")
        self.assert_gets("t_00000005", "nothing")

    def test_a_worker_gets_what_the_turn_that_filed_its_card_had(self) -> None:
        """The only one allowed to write is a bot, or somebody else wrote this turn: the chat withheld the owner's memory, so the worker gets none.
        Mutation: ask once more who may write there."""
        live = self.chat("own", "slack", SLACK_CHAT)
        for number, (author, bot, expected) in enumerate(((SLACK_OWNER, True, "nothing"), ("U02OTHER", False, "nothing"), (SLACK_OWNER, False, "owner"))):
            with self.subTest(author=author, bot=bot):
                self.turn(live, number + 1, "release checklist", author_id=author, author_is_bot=bot)
                file_card(self.home, self.hermes, f"t_0000000{number}", "own")
                self.assert_gets(f"t_0000000{number}", expected)
        self.write_pairing("slack", "U02OTHER")  # from the next turn on it is no longer the owner's alone
        self.turn(live, 4, "release checklist", author_id=SLACK_OWNER)
        file_card(self.home, self.hermes, "t_00000009", "own")
        self.assert_gets("t_00000009", "nothing")
        self.assert_gets("t_00000002", "owner")

    def test_a_turn_nobody_described_hands_nothing_on(self) -> None:
        """No memory provider says what the chat may read, or the note is from before OMH kept that. The terminal's board files between two turns too."""
        for number, (source, origin, expected) in enumerate((("slack", SLACK_CHAT, "nothing"), ("discord", discord(CHANNEL), "nothing"), ("cli", None, "owner"))):
            with self.subTest(source=source):
                self.chat(f"away-{number}", source, origin).shutdown()
                file_card(self.home, self.hermes, f"t_0000000{number}", f"away-{number}")
                self.assert_gets(f"t_0000000{number}", expected)
        (note,) = (self.home / "runtime" / "kanban_lifecycle" / "filed").rglob("t_00000002-*.json")
        note.write_text(json.dumps({"terminal": True, "platform": None, "hermes_home": json.loads(note.read_text(encoding="utf-8"))["hermes_home"]}), encoding="utf-8")
        self.assert_gets("t_00000002", "nothing")

    def from_the_terminal(self, cards: tuple[str, ...], *, there: str = "") -> None:
        """One card by each way the terminal has; with `there` somebody else files it under the same key, before OMH looks or while Hermes starts."""
        self.chat("console", "cli")
        env = {"HERMES_HOME": str(self.hermes), "OMH_HOME": str(self.home), "PATH": ""}

        def hermes(card: str, status: str):
            def run(*args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
                argv = args[0] if isinstance(args[0], list) else args
                if there != "before":
                    store_card(self.hermes, card)  # `hermes kanban create` names no session
                author = argv[argv.index("--created-by") + 1] if "--created-by" in argv and not there else "user"
                answer = {"id": card, "status": status, "assignee": "default", "workspace_kind": "worktree", "created_by": author}
                return subprocess.CompletedProcess([], 0, stdout=json.dumps(answer), stderr="")
            return run

        def key(card: str, value: str) -> None:
            if there == "before":
                store_card(self.hermes, card, key=value)

        with patch.dict(os.environ, {"HERMES_KANBAN_HOME": "", "HERMES_KANBAN_BOARD": ""}), \
                patch("omh.tui.kanban_actions.shutil.which", return_value="/bin/hermes"):
            guarded = GuardedHermesClient(env, kanban_home=str(self.hermes), hermes_cmd=["hermes-fake"])
            board, client = create_ticket_integration(env, root=self.hermes, guarded_client=guarded, session=lambda: "console").mutator, KanbanClient(env)
            objective = f"Check the docs {there}"
            key(cards[0], f"k0{there}")
            with patch.object(board.guarded, "probe_capabilities", return_value=CapabilityProbe(supported=True)), \
                    patch.object(board.guarded, "_run_raw", side_effect=hermes(cards[0], "triage")):
                self.assertTrue(board.capture_triage("default", "captured", idempotency_key=f"k0{there}").ok)
            key(cards[1], f"k1{there}")
            with patch.object(board.guarded, "_run_raw", side_effect=hermes(cards[1], "ready")):
                queued = board.queue_for_hermes(
                    "default", "queued", preview=board.preview_queue_for_hermes("default", "queued", idempotency_key=f"k1{there}"))
                self.assertTrue(queued.ok, queued)
            argv, _ = persistent_background.prepare(self.hermes, "default", "console", objective, board="default")
            key(cards[2], argv[argv.index("--idempotency-key") + 1])
            with patch("omh.tui.kanban_actions.subprocess.run", side_effect=hermes(cards[2], "ready")):
                said = client.create_persistent_task("default", "console", objective)
            self.assertTrue(said.startswith(persistent_background.RECEIPT), said)
            key(cards[3], f"k3{there}")
            with patch.object(client, "validate_worktree_board_and_project", return_value={"project_id": None, "repo_path": ""}), \
                    patch("omh.tui.kanban_actions.subprocess.run", side_effect=hermes(cards[3], "triage")):
                client.create_triage_worktree_ticket(board="default", title="x", body="y", idempotency_key=f"k3{there}", session="console")

    def test_a_card_from_the_terminals_board_or_persistent_is_its_sessions(self) -> None:
        cards = ("t_00000001", "t_00000002", "t_00000003", "t_00000004")
        self.from_the_terminal(cards)
        for card in cards:
            self.assert_gets(card, "owner")

    def test_a_card_the_terminal_was_only_handed_back_is_not_its_own(self) -> None:
        for number, there in enumerate(("before", "between")):
            with self.subTest(there=there):
                cards = tuple(f"t_{number}000000{way}" for way in range(4))
                self.from_the_terminal(cards, there=there)
                for card in cards:
                    self.assert_gets(card, "nothing")

    def test_a_note_is_no_contract(self) -> None:
        """A card that has only this note reads as one OMH knows nothing of, as before."""
        self.chat("console", "cli")
        file_card(self.home, self.hermes, "t_00000001", "console")
        self.assertIsNone(kanban_lifecycle.load_task_contract(
            omh_home=self.home, board="default", task_id="t_00000001", hermes_home=self.hermes))
        notes = [path for path in (self.home / "runtime" / "kanban_lifecycle").rglob("*.json")]
        self.assertEqual([path.parent.parent.name for path in notes], ["filed"])
        if os.name == "posix":
            self.assertEqual(notes[0].stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
