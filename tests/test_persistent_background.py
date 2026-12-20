"""The local background command carries only a self-contained objective to Hermes Kanban."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import persistent_background as bg  # noqa: E402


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
                           ("--max-runtime", "7200"), ("--max-retries", "1"), ("--assignee", "default")):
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
        self.assertIn("hermes -p writer kanban --board docs show t_aaff4455", receipt)
        self.assertNotIn("PRIVATE", bg.describe(good, 0, profile="writer", board="x;PRIVATE"))
        self.assertIn("deleted on completion", receipt)
        self.assertNotIn("PRIVATE", receipt)
        for stdout, code in ((good, 1), (good, None), ("PRIVATE", 0), (good.replace("ready", "PRIVATE"), 0),
                             (good.replace("t_aaff4455", "t_abc;PRIVATE"), 0), ("[]", 0)):
            result = bg.describe(stdout, code, profile="writer", board="docs")
            self.assertIn("No confirmed task", result)
            self.assertNotIn("PRIVATE", result)
