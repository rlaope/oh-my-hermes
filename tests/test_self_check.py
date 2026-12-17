"""Exercise the installed interface and the maintained regression corpus."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.cli import main  # noqa: E402
from omh.quality import self_check, self_check_scenarios  # noqa: E402
from tools.promote_self_check import CORPUS, promote  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class SelfCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.omh = self.root / "omh"
        self.host = self.root / "hermes"

    def run_cli(self, *args, status=0):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch.dict(os.environ, {"OMH_OUTPUT": "text"}):
            code = main(["--omh-home", str(self.omh), "--hermes-home", str(self.host),
                         "quality-evidence", "self-check", *args])
        self.assertEqual(code, status, (out.getvalue(), err.getvalue()))
        if code == 2:
            self.assertNotIn("PRIVATE", err.getvalue())
        return out.getvalue()

    def write(self, name, payload):
        file = self.root / name
        file.write_text(json.dumps(payload), encoding="utf-8")
        return str(file)

    def failure(self, *args):
        with patch.object(self_check_scenarios.work_resume, "_effective_surface", side_effect=lambda row: row["source"]):
            return json.loads(self.run_cli("--seed", "17", "--trials", "5", "--json", *args, status=1))

    def test_default_is_disposable_only_and_bounded(self):
        with patch.object(self_check, "collect_signals", side_effect=AssertionError):
            payload = json.loads(self.run_cli("--json"))
        self.assertEqual(payload["field_status"], "not_requested")
        self.assertEqual(payload["synthetic_status"], "passed")
        self.assertEqual(payload["signals"], [])
        self.assertEqual(payload["drafts"], [])
        self.assertFalse(list(self.root.iterdir()))
        for args in [("--seed", "-1"), ("--trials", "257"), ("--alerts-only",)]:
            self.run_cli(*args, status=2)

    def test_old_failure_replays_twice_without_running_input_commands(self):
        red = self.failure()
        draft = red["drafts"][0]
        self.assertEqual(draft["rule"], "resume-normalized")
        self.assertEqual(draft["status"], "prepared_not_observed")
        self.assertEqual(draft["evidence"], "reproduced")
        draft["reproduce"] = "PRIVATE"
        report = self.write("before.json", red)
        with patch.object(self_check, "run_scenarios", wraps=self_check.run_scenarios) as run:
            green = self.run_cli("--replay", report, "--json")
        self.assertEqual(run.call_count, 2)
        self.assertNotIn("PRIVATE", green)
        self.assertEqual([r["replay"] for r in json.loads(green)["scenarios"] if "replay" in r], ["passed_twice"])
        self.run_cli("--replay", report, "--seed", "0", status=2)
        self.run_cli("--replay", self.write("after.json", json.loads(green)), status=2)
        next(r for r in red["scenarios"] if r["status"] == "reproduced")["expected"] = "altered"
        self.assertIn("contract_changed", self.run_cli("--replay", self.write("changed.json", red), status=2))

    def test_preserves_instability_and_incomplete_coverage(self):
        good = self_check.run_scenarios(seed=0, trials=1)
        bad = [{**good[0], "status": "failed", "actual": "none"}, *good[1:]]
        with patch.object(self_check, "run_scenarios", side_effect=[bad, good]):
            payload = json.loads(self.run_cli("--json", status=2))
        self.assertEqual(payload["scenarios"][0]["status"], "unstable")
        self.assertNotIn("pr_summary", payload["drafts"][0])
        for rows in ([], good[1:], [*good, good[0]], [dict(good[0], actual="/PRIVATE")]):
            with patch.object(self_check, "run_scenarios", return_value=rows):
                text = self.run_cli("--json", status=2)
                self.assertNotIn("PRIVATE", text)
                self.assertEqual(json.loads(text)["synthetic_status"], "incomplete")

    def test_issue_snapshot_produces_hints_only(self):
        index = [
            dict(kind="issue", state="closed", number=3725, title="work_resume PRIVATE"),
            dict(kind="pr", state="open", number=3739, title="fix resume PRIVATE"),
        ]
        red = self.failure("--issue-index", self.write("index.json", index))
        self.assertNotIn("PRIVATE", json.dumps(red))
        self.assertEqual([m["number"] for m in red["drafts"][0]["related"]], [3739, 3725])
        self.assertTrue(red["drafts"][0]["requires_human_approval"])
        self.run_cli("--issue-index", self.write("bad.json", [dict(index[0], number=True)]), status=2)

    def test_record_alert_and_recurrence_are_profile_scoped(self):
        args = ("--record", "--local-signals", "--alerts-only", "--trials", "1")
        self.assertEqual(self.run_cli(*args), "")
        journal = self.omh / "runtime" / "plugin_host_observations.jsonl"
        journal.parent.mkdir()
        def add(status):
            journal.write_text(json.dumps(dict(schema_version="omh_plugin_host_observation/v1",
                                               event="hook_call", status=status, secret="PRIVATE")), encoding="utf-8")
        add("blocked")
        self.assertIn("hook_blocked / new", self.run_cli(*args))
        self.assertEqual(self.run_cli(*args), "")
        journal.unlink()
        self.assertIn("plugin_hooks / source_missing", self.run_cli(*args))
        add("blocked")
        self.assertEqual(self.run_cli(*args), "")
        add("observed")
        self.assertEqual(self.run_cli(*args), "")
        add("blocked")
        self.assertIn("hook_blocked / recurring", self.run_cli(*args))
        self.host = self.root / "other"
        self.assertIn("hook_blocked / new", self.run_cli(*args))
        paths = list((self.omh / "self-check").glob("*.json"))
        self.assertEqual(len(paths), 2)
        for path in paths:
            saved = path.read_text(encoding="utf-8")
            self.assertNotIn("PRIVATE", saved)
            self.assertNotIn(str(self.root), saved)
            if os.name != "nt":
                self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_recorded_failure_remains_replayable_after_green(self):
        report = self.failure("--record", "--local-signals")
        self.assertIn("commit_sha", report)
        failure, = (self.omh / "self-check").glob("*.last-failure.json")
        receipt = self_check.read_input(failure)
        self.assertNotIn("signals", receipt)
        self.assertNotIn("drafts", receipt)
        self.assertIn("passed_twice", self.run_cli("--record", "--replay", str(failure)))
        self.assertEqual(receipt, self_check.read_input(failure))

    def test_history_fails_closed_without_overwriting_damage(self):
        self.run_cli("--record")
        path, = (self.omh / "self-check").glob("*.json")
        path.write_text("PRIVATE", encoding="utf-8")
        self.run_cli("--record", status=2)
        self.assertEqual(path.read_text(encoding="utf-8"), "PRIVATE")

    def test_regression_corpus_replays_current_code(self):
        cases = list(CORPUS.glob("*.json"))
        self.assertTrue(cases)
        for file in cases:
            case = self_check.read_input(file)
            with self.subTest(name=file.name):
                payload = self_check.observe(seed=case["seed"], trials=case["trials"], replay=case["targets"])
                self.assertEqual(payload["synthetic_status"], "passed", payload)
                self.assertEqual({r["rule"]: r["expected"] for r in payload["scenarios"]
                                  if r.get("replay") == "passed_twice"}, case["targets"])

    def test_promote_only_matching_controlled_fixes_and_never_overwrite(self):
        red = self.failure()
        with patch.object(self_check_scenarios.work_resume, "_effective_surface", side_effect=lambda row: row["source"]):
            with self.assertRaises(ValueError):
                promote(red, self.root, write=True)
        case = promote(red, self.root, write=False)
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(case, promote(red, self.root, write=True))
        self.assertEqual(self_check.read_input(next(self.root.glob("*.json"))), case)
        with self.assertRaises(FileExistsError):
            promote(red, self.root, write=True)

    def test_ci_and_installed_guidance(self):
        workflow = (ROOT / ".github/workflows/self-check.yml").read_text()
        for token in ("pull_request:", "schedule:", "persist-credentials: false", "python -I -m omh.cli",
                      "self-check-index.sh", "if: always()", "windows-latest"):
            self.assertIn(token, workflow)
        self.assertNotIn("pull_request_target", workflow)
        self.assertNotIn("--local-signals", workflow)
        self.assertNotIn(": write", workflow)
        skill = (ROOT / "skills/omh-agent-debug/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("omh quality-evidence self-check --json", skill)
