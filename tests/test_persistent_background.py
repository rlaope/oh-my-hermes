"""The local background command carries only a self-contained objective to Hermes Kanban."""
from __future__ import annotations

from contextlib import closing
import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import persistent_background as bg, persistent_input, persistent_objectives as obj  # noqa: E402


class BackgroundRequest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.config = self.home / "config.yaml"
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def prepare(self, objective="Check the build", profile="default", session="s"):
        return bg.prepare(self.home, profile, session, objective)

    def test_submission_has_private_stdin_and_is_bounded_and_idempotent(self):
        args, body = self.prepare()
        self.assertNotIn("Check the build", " ".join(args))
        self.assertTrue(body.endswith("Check the build"))
        self.assertIn("--goal", args)
        for key, value in (("--body-file", "-"), ("--workspace", "scratch"), ("--goal-max-turns", "50"),
                           ("--max-runtime", "7200"), ("--max-retries", "2"), ("--assignee", "default")):
            self.assertEqual(args[args.index(key) + 1], value)
        self.assertEqual(self.prepare("  Check the build ")[0], args)
        for pair in (self.prepare("Other"), self.prepare(profile="second"), self.prepare(session="next")):
            self.assertNotEqual(pair[0][-2], args[-2])

    def test_profile_limits_controls_and_unavailable_dispatchers(self):
        settings = "plugins:\n  entries:\n    omh:\n      settings:\n        "
        self.config.write_text(settings + "persistent_max_rounds: 4\n        persistent_max_minutes: 7\n")
        args, _ = self.prepare()
        self.assertEqual(args[args.index("--goal-max-turns") + 1], "4")
        self.assertEqual(args[args.index("--max-runtime") + 1], "420")
        for text in (settings + "persistent_max_rounds: 501", settings + "persistent_max_spend_usd: 2",
                     settings + "persistent_mode: off", "kanban:\n  dispatch_in_gateway: false"):
            self.config.write_text(text)
            with self.assertRaises(ValueError):
                self.prepare()
        self.config.unlink()
        for name, value in (("HERMES_KANBAN_DISPATCH_IN_GATEWAY", "off"), ("HERMES_KANBAN_TASK", "t_test"),
                            ("OMH_ISOLATED_HERMES_DEPTH", "1")):
            with patch.dict(os.environ, {name: value}), self.assertRaises(ValueError):
                self.prepare()

    def test_no_empty_oversized_or_unbound_requests(self):
        for kwargs in ({"objective": ""}, {"objective": "x" * 4001}, {"objective": "a\0b"},
                       {"profile": "../other"}, {"profile": "--test"}, {"session": " "}):
            with self.assertRaises(ValueError):
                self.prepare(**kwargs)

    def test_receipt_shows_only_validated_id_and_status_and_explains_the_workspace(self):
        good = json.dumps(dict(id="t_aaff4455", status="ready", body="PRIVATE"))
        receipt = bg.describe(good, 0, profile="writer", board="docs")
        self.assertIn("t_aaff4455", receipt)
        self.assertIn("ready", receipt)
        self.assertIn("/persistent status t_aaff4455 docs", receipt)
        self.assertIn("hermes -p writer kanban --board docs show t_aaff4455", receipt)
        self.assertNotIn("PRIVATE", bg.describe(good, 0, profile="writer", board="x;PRIVATE"))
        self.assertIn("deleted on completion", receipt)
        self.assertNotIn("PRIVATE", receipt)
        for stdout, code in ((good, 1), (good, None), ("PRIVATE", 0), (good.replace("ready", "PRIVATE"), 0),
                             (good.replace("t_aaff4455", "t_abc;PRIVATE"), 0), ("[]", 0)):
            result = bg.describe(stdout, code, profile="writer", board="docs")
            self.assertIn("No confirmed task", result)
            self.assertNotIn("PRIVATE", result)

    def create_card(self):
        board = "docs"
        db = self.home / "kanban" / "boards" / board / "kanban.db"
        db.parent.mkdir(parents=True)
        argv, body = bg.prepare(self.home, "default", "PRIVATE_SESSION", "PRIVATE_ASK", board=board)
        key = argv[argv.index("--idempotency-key") + 1]
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE tasks(id TEXT PRIMARY KEY, status, idempotency_key, body, assignee, "
                         "workspace_kind, goal_mode)")
            conn.execute("INSERT INTO tasks VALUES('t_0123abcd', 'ready', ?, ?, 'default', 'scratch', 1)", (key, body))
            conn.commit()
        return db, key

    def status(self, reference="t_0123abcd docs", profile="default"):
        return bg.task_status(self.home, profile, reference, board_root=self.home)

    def test_another_session_can_check_the_objective_without_creating_or_exposing_anything(self):
        db, key = self.create_card()
        self.config.write_text("plugins:\n  entries:\n    omh:\n      settings:\n        persistent_mode: off\n")
        value = "/persistent status t_0123abcd docs"
        self.assertEqual(persistent_input.parse(value, policy="off"), ("task", "t_0123abcd docs"))
        self.assertEqual(persistent_input.parse(value + " extra"), ("invalid", ""))
        self.assertIn("queued", self.status())
        self.assertEqual(obj.snapshot(self.home, "docs", key)["task_id"], "")
        with obj.checkpoint(self.home, "docs", key) as row:
            row.update(task_id="t_0123abcd", state="running", turns=3, attempts=1, strategy="isolate-regression",
                       sessions=["PRIVATE_WORKER", "PRIVATE_SECOND"],
                       runs=[{"session": "PRIVATE_WORKER", "run": "a", "successor": "b"},
                             {"session": "PRIVATE_SECOND", "run": "b", "unresolved": ["PRIVATE_CRITERION"]}])
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("UPDATE tasks SET status = 'running'")
            conn.commit()
        original = obj.snapshot(self.home, "docs", key)
        before = db.read_bytes()
        with patch.dict(os.environ, {"HERMES_KANBAN_BOARD": "docs"}):
            status = self.status("t_0123abcd")
        for fragment in ("running", "3/50 turns", "isolate-regression", "1/2 replans",
                         "DAG runs 2", "sessions 2", "criteria to recheck 1"):
            self.assertIn(fragment, status)
        self.assertNotIn("PRIVATE", status)
        self.assertNotIn(key, status)
        self.assertEqual(before, db.read_bytes())
        self.assertEqual(obj.snapshot(self.home, "docs", key), original)

    def test_mismatches_wrong_boards_and_duplicate_unbound_cards_never_disclose_progress(self):
        db, key = self.create_card()
        for unknown in ("t_0123abcd wrong", "t_0123abcd ../docs", "t_0123abcd", "t_1234 docs", "bad"):
            self.assertIn("No matching", self.status(unknown))
        self.assertFalse((self.home / "kanban.db").exists())
        self.assertIn("No matching", self.status(profile="other"))
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("INSERT INTO tasks SELECT 't_4567abcd',status,idempotency_key,body,assignee,workspace_kind,"
                         "goal_mode FROM tasks")
            conn.commit()
            self.assertIn("No matching", self.status())
            obj.bind(self.home, "docs", key, "t_0123abcd")
            self.assertIn("No matching", self.status("t_4567abcd docs"))
            conn.execute("UPDATE tasks SET body = 'changed'")
            conn.commit()
            self.assertIn("No matching", self.status())
        db.unlink()
        self.assertIn("No matching", self.status())
        self.assertFalse(db.exists())
