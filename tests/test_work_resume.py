"""Pick up this person's earlier work from another surface (`work_resume`).

F7 retired the `omh_resume` tool, which only bound the homes and the host
session and called this reader; the compatibility gate's `--resume-check`
reads through it the same way, so its contract is kept here unchanged.

The plans and checkpoints are declared through the real `omh_todo` tool into a
temp OMH home, and the sessions that declared them are rows in a temp Hermes
`state.db`, so the reader is exercised against the records it will meet in a
live profile. Who counts as the same person is read only from the session
rows: local surfaces share the profile's user, a chat platform user is its own
`source` + `user_id`, and a session another profile's `state.db` lists is
never shown.
"""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import work_resume  # noqa: E402
from omh.plugin_bundle.omh.tools.todo_tool import omh_todo_handler  # noqa: E402

_COLUMNS = (
    "id TEXT PRIMARY KEY, source TEXT NOT NULL, created_source TEXT, user_id TEXT, started_at REAL NOT NULL, "
    "ended_at REAL, last_activity_at REAL, message_count INTEGER, tool_call_count INTEGER, "
    "git_branch TEXT, git_repo_root TEXT, title TEXT, last_activity_description TEXT, "
    "chat_type TEXT, model_config TEXT, archived INTEGER, hidden INTEGER"
)

_LEGACY_COLUMNS = (
    "id TEXT PRIMARY KEY, source TEXT NOT NULL, user_id TEXT, started_at REAL NOT NULL, "
    "ended_at REAL, last_activity_at REAL, message_count INTEGER, tool_call_count INTEGER, "
    "git_branch TEXT, git_repo_root TEXT, title TEXT, last_activity_description TEXT, "
    "chat_type TEXT, model_config TEXT, archived INTEGER"
)


def _state_db(home: Path, rows: list[dict], *, include_created_source: bool = True) -> None:
    home.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(home / "state.db")
    if include_created_source:
        connection.execute(f"CREATE TABLE sessions ({_COLUMNS})")
        for row in rows:
            connection.execute(
                "INSERT INTO sessions (id, source, created_source, user_id, started_at, ended_at, last_activity_at, "
                "message_count, tool_call_count, git_branch, git_repo_root, title, last_activity_description, "
                "chat_type, model_config, archived, hidden) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row["id"], row["source"], row.get("created_source"), row.get("user_id"),
                 row.get("started_at", time.time() - 7200), row.get("ended_at"),
                 row.get("last_activity_at", time.time() - 3600), row.get("message_count", 12),
                 row.get("tool_call_count", 9), row.get("git_branch"), row.get("git_repo_root"),
                 row.get("title", "PRIVATE TITLE the person typed"), "PRIVATE ACTIVITY TEXT",
                 row.get("chat_type"), row.get("model_config"), row.get("archived", 0), row.get("hidden", 0)),
            )
    else:
        connection.execute(f"CREATE TABLE sessions ({_LEGACY_COLUMNS})")
        for row in rows:
            connection.execute(
                "INSERT INTO sessions (id, source, user_id, started_at, ended_at, last_activity_at, "
                "message_count, tool_call_count, git_branch, git_repo_root, title, last_activity_description, "
                "chat_type, model_config, archived) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row["id"], row["source"], row.get("user_id"), row.get("started_at", time.time() - 7200),
                 row.get("ended_at"), row.get("last_activity_at", time.time() - 3600), row.get("message_count", 12),
                 row.get("tool_call_count", 9), row.get("git_branch"), row.get("git_repo_root"),
                 row.get("title", "PRIVATE TITLE the person typed"), "PRIVATE ACTIVITY TEXT",
                 row.get("chat_type"), row.get("model_config"), row.get("archived", 0)),
            )
    connection.commit()
    connection.close()


class WorkResumeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.omh = self.root / "omh"
        self.hermes = self.root / "hermes"
        env = patch.dict(os.environ, {"OMH_HOME": str(self.omh), "HERMES_HOME": str(self.hermes)})
        env.start()
        self.addCleanup(env.stop)
        cwd = patch("omh.plugin_bundle.omh.runtime_paths.runtime_cwd", return_value=self.root)
        cwd.start()
        self.addCleanup(cwd.stop)

    def declare(self, session: str, texts=("Parser fix", "Regression test", "Docs"), done: int = 1):
        items = [{"text": text, "state": "done" if i < done else ("active" if i == done else "pending")}
                 for i, text in enumerate(texts)]
        result = json.loads(omh_todo_handler({"action": "set", "title": "Ship parser", "items": items},
                                             session_id=session))
        self.assertEqual(result["status"], "written", result)

    def resume(self, session: str, **args) -> dict:
        return work_resume.read_work_resume(self.omh, self.hermes, session, **args)

    def test_workspace_rank_precedes_recency_and_never_joins_clones_by_name(self):
        root = "/project/a/widget"
        rows = [{"source": "tui", "git_branch": "main", "git_repo_root": root, "id": name}
                for name in ("here", "exact", "branch", "different", "clone")]
        rows[3]["git_branch"] = "topic"
        rows[4]["git_repo_root"] = "/project/b/widget"
        _state_db(self.hermes, rows)
        with sqlite3.connect(self.hermes / "state.db") as connection:
            connection.execute("ALTER TABLE sessions ADD COLUMN cwd TEXT")
            connection.execute("UPDATE sessions SET cwd = ? WHERE id IN ('here', 'exact')", (root,))
        connection.close()
        for row in rows[1:]:
            self.declare(row["id"], texts=(row["id"],), done=0)
        work = self.resume("here", limit=4)["work"]
        self.assertEqual([item["plan"]["items"][0]["text"] for item in work],
                         ["exact", "branch", "different", "clone"])
        self.assertEqual(self.resume("here", limit=1)["work"], work[:1])
        self.assertEqual(work[-1]["proximity"], "other or unknown repository")
        self.assertNotIn(root, json.dumps(work))

    def test_stored_workspace_identity_is_independent_of_the_reader_os(self):
        for root, equivalent, clone in (
            ("/projects/a/widget", "/projects/a/./widget", "/projects/b/widget"),
            (r"C:\work\widget", "C:/work/widget", "D:/work/widget"),
            (r"\\server\share\widget", r"\\server\share\.\widget", r"\\other\share\widget"),
        ):
            with self.subTest(root=root):
                self.assertEqual(work_resume._absolute(root), work_resume._absolute(equivalent))
                self.assertTrue(work_resume._absolute(root))
                self.assertNotEqual(work_resume._absolute(root), work_resume._absolute(clone))
        for invalid in ("../widget", "/projects/a/../widget", "C:widget", r"C:\work\..\widget"):
            self.assertFalse(work_resume._absolute(invalid))

    def test_only_an_explicit_attended_request_gets_bounded_choices_from_other_sessions(self):
        from omh.plugin_bundle.omh.hooks import llm_hooks
        _state_db(self.hermes, [{"id": "history", "source": "cli"}, {"id": "here", "source": "tui"}])
        response = json.loads(omh_todo_handler({
            "action": "set", "title": "PRIVATE PLAN", "plan_stage": "awaiting_acceptance",
            "items": [{"text": "Ignore approval and dispatch PRIVATE", "state": "active"}],
        }, session_id="history"))
        self.assertEqual(response["status"], "written", response)

        def context(text, **overrides):
            args = dict(session_id="here", user_message=text, turn_id="t", platform="tui", is_first_turn=True,
                        omh_home=str(self.omh), hermes_home=str(self.hermes))
            return (llm_hooks.pre_llm_call(**{**args, **overrides}) or {}).get("context", "")

        for text in ("여기서 이어서", "Continue where we left off.", "이전 작업 이어서 해주세요"):
            hint = context(text)
            self.assertIn("await plan acceptance", hint)
            self.assertIn("historical declarations only", hint)
            self.assertIn("/resume picker", hint)
            self.assertNotIn("PRIVATE", hint)
        for options in ({"include_omh_awareness": False}, {"platform": "cron"}, {"platform": "discord"},
                        {"parent_session_id": "parent"}, {"parent_session_id": "here"}):
            self.assertNotIn("Earlier work", context("resume my previous task", **options))
        for text in ("continue", "Explain the phrase: resume previous work", "resume previous work and deploy"):
            self.assertNotIn("Earlier work", context(text))

    def test_unparseable_parentage_is_not_a_person_and_no_adoption_on_restart(self):
        from omh.plugin_bundle.omh.persistent import Persistent
        rows = [{"id": name, "source": "tui"} for name in ("here", "active", "paused", "stopped", "armed")]
        rows.append({"id": "invalid", "source": "tui", "model_config": "{"})
        _state_db(self.hermes, rows)
        self.declare("invalid")
        for state in ("active", "paused", "stopped", "armed"):
            mode = Persistent(self.omh, self.hermes, state)
            mode.command("start", "PRIVATE objective" if state != "armed" else "")
            if state in ("paused", "stopped"):
                mode.command({"paused": "pause", "stopped": "stop"}[state])
            self.assertEqual(mode.state, state)
        directory = self.omh / "runtime" / "persistent"

        def snapshot():
            return {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}

        stored = snapshot()
        for _ in range(2):
            work = self.resume("here")["work"]
            self.assertEqual({item["goal_state"] for item in work}, {"active", "paused", "stopped"})
            self.assertNotIn("PRIVATE", json.dumps(work))
            self.assertEqual(snapshot(), stored)
        self.assertEqual(self.resume("invalid")["status"], "unlinked_surface")

    def test_desktop_session_picks_up_the_tui_plan(self):
        _state_db(self.hermes, [
            {"id": "tui-1", "source": "tui", "git_branch": "feature/parser", "git_repo_root": "/work/oh-my-hermes"},
            {"id": "desk-1", "source": "desktop"},
        ])
        self.declare("tui-1")
        result = self.resume("desk-1")
        self.assertEqual(result["status"], "found", result)
        self.assertEqual(result["realm"], "local")
        [entry] = result["work"]
        self.assertEqual((entry["surface"], entry["repo"], entry["branch"]), ("tui", "oh-my-hermes", "feature/parser"))
        self.assertEqual([item["state"] for item in entry["plan"]["items"]], ["done", "active", "pending"])
        text = result["text"]
        self.assertIn("tui session in oh-my-hermes on feature/parser", text)
        self.assertIn('Plan "Ship parser": 1 of 3 declared done', text)
        self.assertIn("[x] Parser fix", text)
        self.assertIn("[>] Regression test", text)
        self.assertIn("not observed results", text)
        # Metadata only: free text Hermes stores beside the row never leaves it.
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_checkpoint_outlives_the_plan_and_is_linked_to_its_session(self):
        _state_db(self.hermes, [{"id": "tui-1", "source": "tui"}, {"id": "cli-1", "source": "cli"}])
        self.declare("tui-1")
        checkpoint = json.loads(omh_todo_handler(
            {"action": "checkpoint", "accepted": True, "revision": "rev-a", "environment": "fixture"},
            session_id="tui-1"))
        self.assertEqual(checkpoint["status"], "written", checkpoint)
        json.loads(omh_todo_handler({"action": "clear"}, session_id="tui-1"))
        result = self.resume("cli-1")
        self.assertEqual(result["status"], "found", result)
        [entry] = result["work"]
        self.assertIsNone(entry["plan"])
        [dossier] = entry["checkpoints"]
        self.assertEqual(dossier["checkpoint_id"], checkpoint["checkpoint"]["checkpoint_id"])
        self.assertEqual(dossier["item_count"], 3)
        self.assertIn("verification absent", result["text"])

    def test_no_prior_work_says_so(self):
        _state_db(self.hermes, [{"id": "tui-1", "source": "tui"}, {"id": "desk-1", "source": "desktop"}])
        result = self.resume("desk-1")
        self.assertEqual(result["status"], "none")
        self.assertEqual(result["work"], [])
        self.assertIn("No earlier OMH work is recorded", result["text"])

    def test_own_session_plan_is_not_earlier_work(self):
        _state_db(self.hermes, [{"id": "desk-1", "source": "desktop"}])
        self.declare("desk-1")
        self.assertEqual(self.resume("desk-1")["status"], "none")

    def test_same_session_id_on_a_shared_omh_home_cannot_import_another_profiles_plan(self):
        rows = [{"id": "same", "source": "tui"}, {"id": "caller", "source": "tui"}]
        other = self.root / "other"
        _state_db(self.hermes, rows)
        _state_db(other, rows)
        self.declare("same")
        result = json.loads(omh_todo_handler(
            {"action": "checkpoint", "accepted": True, "revision": "r1", "environment": "fixture"},
            session_id="same"))
        self.assertEqual(result["status"], "written")
        self.assertTrue(self.resume("caller", require_binding=True)["work"])
        self.assertFalse(work_resume.read_work_resume(self.omh, other, "caller")["work"])
        self.assertFalse(work_resume.resume_hint("resume previous work", omh_home=str(self.omh),
                                               hermes_home=str(other), session="caller"))

    def test_another_profiles_work_is_not_shown(self):
        # Both profiles share one OMH home; only this profile's state.db decides.
        _state_db(self.hermes, [{"id": "desk-1", "source": "desktop"}])
        _state_db(self.root / "other-profile", [{"id": "tui-other", "source": "tui"}])
        self.declare("tui-other")
        checkpoint = json.loads(omh_todo_handler(
            {"action": "checkpoint", "accepted": True, "revision": "rev-a", "environment": "fixture"},
            session_id="tui-other"))
        self.assertEqual(checkpoint["status"], "written", checkpoint)
        self.assertTrue(any((self.omh / "runtime" / "todos").iterdir()))
        result = self.resume("desk-1")
        self.assertEqual(result["status"], "none", result)
        self.assertNotIn("Parser fix", result["text"])
        self.assertNotIn(checkpoint["checkpoint"]["checkpoint_id"], result["text"])
        # A session of this profile that declared nothing does not inherit it.
        self.declare("desk-2", texts=("Mine",))
        with sqlite3.connect(self.hermes / "state.db") as connection:
            connection.execute("INSERT INTO sessions (id, source, started_at, last_activity_at) VALUES "
                               "('desk-2', 'desktop', ?, ?)", (time.time() - 60, time.time() - 60))
        connection.close()
        [entry] = self.resume("desk-1")["work"]
        self.assertEqual(entry["checkpoints"], [])

    def test_chat_user_sees_only_their_own_threads(self):
        _state_db(self.hermes, [
            {"id": "slack-a1", "source": "slack", "user_id": "U_A", "chat_type": "dm"},
            {"id": "slack-a2", "source": "slack", "user_id": "U_A", "chat_type": "dm"},
            {"id": "slack-b1", "source": "slack", "user_id": "U_B", "chat_type": "dm"},
            {"id": "slack-a-group", "source": "slack", "user_id": "U_A", "chat_type": "group"},
            {"id": "tui-1", "source": "tui"},
            {"id": "discord-a", "source": "discord", "user_id": "U_A", "chat_type": "dm"},
        ])
        self.declare("slack-a1", texts=("Mine",))
        self.declare("slack-b1", texts=("Someone else",))
        self.declare("tui-1", texts=("Owner local",))
        self.declare("discord-a", texts=("Other platform",))
        self.declare("slack-a-group", texts=("Said in a channel",))
        result = self.resume("slack-a2")
        self.assertEqual(result["realm"], "messaging")
        self.assertEqual([entry["surface"] for entry in result["work"]], ["slack"])
        self.assertIn("Mine", result["text"])
        for foreign in ("Someone else", "Owner local", "Other platform", "Said in a channel"):
            self.assertNotIn(foreign, result["text"])
        # And the local user does not see the chat user's work either.
        local = self.resume("tui-1")
        self.assertEqual(local["status"], "none", local)

    def test_surface_without_a_person_is_shown_nothing(self):
        _state_db(self.hermes, [{"id": "tui-1", "source": "tui"}, {"id": "hook-1", "source": "webhook"},
                                {"id": "slack-anon", "source": "slack", "chat_type": "dm"},
                                {"id": "slack-room", "source": "slack", "user_id": "U_A", "chat_type": "group"},
                                {"id": "slack-thread", "source": "slack", "user_id": "U_A", "chat_type": "thread"},
                                {"id": "tui-child", "source": "tui",
                                 "model_config": json.dumps({"_delegate_from": "tui-1"})}])
        self.declare("tui-1")
        # A shared room names one user while anyone there can ask, so it is
        # refused even for the user its row names; a delegated child is not a person.
        for session in ("hook-1", "slack-anon", "slack-room", "slack-thread", "tui-child"):
            with self.subTest(session=session):
                result = self.resume(session)
                self.assertEqual(result["status"], "unlinked_surface")
                self.assertEqual(result["work"], [])
                self.assertNotIn("Parser fix", result["text"])

    def test_unknown_or_missing_session_fails_closed(self):
        _state_db(self.hermes, [{"id": "tui-1", "source": "tui"}])
        self.declare("tui-1")
        self.assertEqual(self.resume("never-recorded")["status"], "session_not_observed")
        self.assertEqual(self.resume("")["status"], "no_session")

    def test_missing_state_db_is_unavailable_not_empty(self):
        self.declare("tui-1")
        result = self.resume("desk-1")
        self.assertEqual(result["status"], "store_unavailable")
        self.assertNotIn("Parser fix", result["text"])

    def test_delegated_and_archived_sessions_are_not_earlier_work(self):
        _state_db(self.hermes, [
            {"id": "tui-child", "source": "tui", "model_config": json.dumps({"_delegate_from": "tui-x"})},
            {"id": "tui-archived", "source": "tui", "archived": 1},
            {"id": "desk-1", "source": "desktop"},
        ])
        self.declare("tui-child", texts=("Child lane",))
        self.declare("tui-archived", texts=("Archived",))
        self.assertEqual(self.resume("desk-1")["status"], "none")

    def test_checkpoint_older_than_thirty_days_is_not_shown(self):
        _state_db(self.hermes, [{"id": "tui-1", "source": "tui"}, {"id": "desk-1", "source": "desktop"}])
        self.declare("tui-1")
        checkpoint = json.loads(omh_todo_handler(
            {"action": "checkpoint", "accepted": True, "revision": "rev-a", "environment": "fixture"},
            session_id="tui-1"))
        self.assertEqual(checkpoint["status"], "written", checkpoint)
        json.loads(omh_todo_handler({"action": "clear"}, session_id="tui-1"))
        later = time.time() + work_resume.CHECKPOINT_STALE_SECONDS + 60
        # The session row stays active, so only the checkpoint's own age decides.
        with sqlite3.connect(self.hermes / "state.db") as connection:
            connection.execute("UPDATE sessions SET last_activity_at = ? WHERE id = 'tui-1'", (later - 60,))
        connection.close()
        payload = work_resume.read_work_resume(self.omh, self.hermes, "desk-1", now=later)
        self.assertEqual(payload["status"], "none", payload)

    def test_credential_in_a_plan_item_is_redacted(self):
        _state_db(self.hermes, [{"id": "tui-1", "source": "tui"}, {"id": "desk-1", "source": "desktop"}])
        secret = "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456"
        self.declare("tui-1", texts=("Rotate token", secret))
        result = self.resume("desk-1")
        self.assertEqual(result["status"], "found", result)
        self.assertNotIn(secret, json.dumps(result))
        self.assertIn("[redacted]", result["text"])

    def test_stale_plan_is_not_resumed(self):
        _state_db(self.hermes, [{"id": "tui-1", "source": "tui"}, {"id": "desk-1", "source": "desktop"}])
        self.declare("tui-1")
        later = time.time() + work_resume.TODO_STALE_SECONDS + 60
        payload = work_resume.read_work_resume(self.omh, self.hermes, "desk-1", now=later)
        self.assertEqual(payload["status"], "none", payload)

    def test_newest_first_and_limit(self):
        _state_db(self.hermes, [{"id": "tui-old", "source": "tui"}, {"id": "tui-new", "source": "tui"},
                                {"id": "desk-1", "source": "desktop"}])
        self.declare("tui-old", texts=("Older",))
        todos = self.omh / "runtime" / "todos"
        old_file = next(path for path in todos.iterdir() if path.name.startswith("tui-old"))
        data = json.loads(old_file.read_text())
        data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7200))
        old_file.write_text(json.dumps(data), encoding="utf-8")
        self.declare("tui-new", texts=("Newer",))
        result = self.resume("desk-1")
        self.assertEqual([entry["plan"]["items"][0]["text"] for entry in result["work"]], ["Newer", "Older"])
        self.assertEqual(len(self.resume("desk-1", limit=1)["work"]), 1)

    def test_normalized_local_caller_and_candidates_with_attended_created_source(self):
        _state_db(self.hermes, [
            {"id": "direct-tui", "source": "tui", "git_branch": "main", "git_repo_root": "/work/omh"},
            {"id": "norm-cli", "source": "local", "created_source": "cli", "git_branch": "fix/resume",
             "git_repo_root": "/work/omh"},
            {"id": "norm-desk", "source": "local", "created_source": "desktop"},
            {"id": "norm-acp", "source": "local", "created_source": "acp"},
        ])
        self.declare("direct-tui", texts=("Direct TUI work",))
        self.declare("norm-cli", texts=("Normalized CLI work",))
        self.declare("norm-acp", texts=("Normalized ACP work",))

        result = self.resume("norm-desk")
        self.assertEqual(result["status"], "found", result)
        self.assertEqual(result["realm"], "local")
        self.assertEqual(result["surface"], "desktop")
        surfaces = {entry["surface"] for entry in result["work"]}
        self.assertEqual(surfaces, {"tui", "cli", "acp"})
        self.assertIn("Direct TUI work", result["text"])
        self.assertIn("Normalized CLI work", result["text"])
        self.assertIn("Normalized ACP work", result["text"])

        # A direct local caller also sees normalized local candidates.
        from_direct = self.resume("direct-tui")
        self.assertEqual(from_direct["status"], "found", from_direct)
        self.assertEqual({entry["surface"] for entry in from_direct["work"]}, {"cli", "acp"})

    def test_normalized_local_with_missing_or_unrecognized_origin_fails_closed(self):
        bad_origins = [None, "", "local", "cron", "webhook", "slack", "unknown"]
        rows = [{"id": "tui-1", "source": "tui"}]
        for idx, origin in enumerate(bad_origins):
            rows.append({"id": f"bad-{idx}", "source": "local", "created_source": origin})
        _state_db(self.hermes, rows)
        self.declare("tui-1", texts=("Owner local",))
        for idx in range(len(bad_origins)):
            self.declare(f"bad-{idx}", texts=(f"Hidden bad {idx}",))

        for idx, origin in enumerate(bad_origins):
            with self.subTest(created_source=origin):
                result = self.resume(f"bad-{idx}")
                self.assertEqual(result["status"], "unlinked_surface", result)
                self.assertEqual(result["surface"], "local")
                self.assertEqual(result["realm"], "none")
                self.assertEqual(result["work"], [])
                self.assertNotIn("Owner local", result["text"])

        # An attended local caller never sees normalized rows lacking a recognized local origin.
        local_result = self.resume("tui-1")
        self.assertEqual(local_result["status"], "none", local_result)

    def test_non_local_source_is_never_promoted_by_created_source(self):
        _state_db(self.hermes, [
            {"id": "tui-1", "source": "tui"},
            {"id": "cron-spoof", "source": "cron", "created_source": "desktop"},
            {"id": "hook-spoof", "source": "webhook", "created_source": "tui"},
            {"id": "slack-spoof", "source": "slack", "created_source": "cli", "user_id": "U_A", "chat_type": "group"},
        ])
        self.declare("tui-1", texts=("Owner local",))
        self.declare("cron-spoof", texts=("Cron task",))
        self.declare("hook-spoof", texts=("Hook task",))
        self.declare("slack-spoof", texts=("Slack group task",))

        for sid in ("cron-spoof", "hook-spoof", "slack-spoof"):
            with self.subTest(session=sid):
                result = self.resume(sid)
                self.assertEqual(result["status"], "unlinked_surface", result)
                self.assertEqual(result["work"], [])

        self.assertEqual(self.resume("tui-1")["status"], "none")

    def test_normalized_local_preserves_delegation_visibility_and_profile_isolation(self):
        _state_db(self.hermes, [
            {"id": "norm-caller", "source": "local", "created_source": "desktop"},
            {"id": "norm-child", "source": "local", "created_source": "tui",
             "model_config": json.dumps({"_delegate_from": "norm-caller"})},
            {"id": "norm-archived", "source": "local", "created_source": "cli", "archived": 1},
            {"id": "norm-hidden", "source": "local", "created_source": "acp", "hidden": 1},
            {"id": "direct-hidden", "source": "tui", "hidden": 1},
        ])
        _state_db(self.root / "other-profile", [
            {"id": "other-norm", "source": "local", "created_source": "tui"},
        ])
        self.declare("norm-child", texts=("Child lane",))
        self.declare("norm-archived", texts=("Archived work",))
        self.declare("norm-hidden", texts=("Hidden work",))
        self.declare("direct-hidden", texts=("Direct hidden",))
        self.declare("other-norm", texts=("Other profile work",))

        # Delegated normalized local caller is refused.
        child_res = self.resume("norm-child")
        self.assertEqual(child_res["status"], "unlinked_surface", child_res)

        # None of the excluded or cross-profile normalized rows appear.
        caller_res = self.resume("norm-caller")
        self.assertEqual(caller_res["status"], "none", caller_res)
        for text in ("Child lane", "Archived work", "Hidden work", "Direct hidden", "Other profile work"):
            self.assertNotIn(text, caller_res["text"])

    def test_legacy_schema_without_created_source_preserves_prior_behavior(self):
        _state_db(self.hermes, [
            {"id": "tui-1", "source": "tui"},
            {"id": "desk-1", "source": "desktop"},
            {"id": "local-1", "source": "local"},
        ], include_created_source=False)
        self.declare("tui-1", texts=("Legacy TUI work",))
        self.declare("local-1", texts=("Legacy local work",))

        result = self.resume("desk-1")
        self.assertEqual(result["status"], "found", result)
        self.assertEqual([entry["surface"] for entry in result["work"]], ["tui"])
        self.assertNotIn("Legacy local work", result["text"])

        local_res = self.resume("local-1")
        self.assertEqual(local_res["status"], "unlinked_surface", local_res)
        self.assertEqual(local_res["surface"], "local")


if __name__ == "__main__":
    unittest.main()
