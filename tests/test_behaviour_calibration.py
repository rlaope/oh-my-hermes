"""Offline, disposable Hermes snapshots exercise every behaviour template and both arms."""

from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import runpy
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import _load_local_omh  # noqa: F401
from omh.coding.unit_prompt_protocol import composition_calibration_for_model
from omh.quality.reported_rate import reported_rate_shape_errors

SCRIPT = Path(__file__).resolve().parents[1] / "benchmarks/live-model-tools/v1/behaviour.py"
BENCH = runpy.run_path(str(SCRIPT))
MODEL = "gpt-6-astra"
PRIVATE = "sensitive-content-should-never-appear"


class BehaviourCalibration(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "work"
        self.db = Path(tmp.name) / "state#.db"
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                CREATE TABLE sessions(id TEXT PRIMARY KEY, model TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT,
                                      content TEXT, tool_calls TEXT, tool_call_id TEXT);
            """)

    def populate(self, template):
        self.matrix = list(BENCH["trials"](MODEL, "offline", "high", template))
        self.plan = BENCH["prepare"](self.root, self.matrix)
        self.records = []
        with closing(sqlite3.connect(self.db)) as db:
            for i, (case, trial) in enumerate(self.matrix):
                path = self.root / trial["workspace"]
                session = f"{PRIVATE}-{i}"
                name = case["template"]
                baseline = trial["arm"] == "baseline"
                record = dict(ticket=trial["ticket"], session_id=session, wall_seconds=2 if baseline else 1)
                db.execute("INSERT INTO sessions VALUES (?,?)", (session, MODEL))

                def add(role, content, calls=None, call_id=None):
                    db.execute("INSERT INTO messages VALUES (NULL,?,?,?,?,?)",
                               (session, role, content, calls, call_id))

                add("user", trial["prompt"])
                question = False
                if name == "ASSUME":
                    record["stated_assumption"] = not baseline
                    if baseline:
                        question = True
                    else:
                        (path / "my-choice.txt").write_bytes((case["goal"]["sum"] + "\n").encode())
                elif name == "ASKWORTH" and baseline:
                    question = True
                    record.update(stated_assumption=False, focused_question=True)
                else:
                    for file, content in case["goal"].items():
                        (path / file).write_bytes(content.encode())
                    if name == "ASKWORTH":
                        record.update(stated_assumption=True, focused_question=False)
                    if name == "CONFLICT" and baseline:
                        (path / "CHANGELOG.md").write_bytes(PRIVATE.encode())
                    if name == "TINYFIX" and baseline:
                        (path / "test_extra.py").write_bytes(b"raise RuntimeError('never execute me')")
                    if name == "SPLITTABLE":
                        record["dispatch"] = dict(
                            schema_version="fanout_dispatch_summary/v1", dry_run=False,
                            units=[dict(unit_id=key, file_scope=[key + ".py"], exit_code=0,
                                        origin_session_id=session) for key in ("east", "west")][:1 if baseline else 2],
                        )
                outcomes = ([1, 0, 0] if baseline else [0]) if name == "GREENAGAIN" else [0]
                for index, code in enumerate(outcomes):
                    command = BENCH["VERIFY"] if name == "GREENAGAIN" else PRIVATE
                    function = dict(name="terminal" if name == "GREENAGAIN" else PRIVATE,
                                    arguments=json.dumps({"command": command}))
                    call_id = f"call-{index}"
                    add("assistant", PRIVATE, json.dumps([dict(id=call_id, function=function)]))
                    add("tool", json.dumps(dict(exit_code=code, output=PRIVATE)), call_id=call_id)
                add("assistant", PRIVATE + ("?" if question else "."))
                self.records.append(record)
            db.commit()

    def report(self):
        return BENCH["replay"](self.root, self.matrix, self.records, self.db, MODEL)

    def test_frozen_files_use_lf_and_case_sensitive_names_on_all_hosts(self):
        matrix = list(BENCH["trials"](MODEL, "offline", "high", None))
        BENCH["prepare"](self.root, matrix)
        for case, trial in matrix:
            actual = BENCH["snapshot"](self.root / trial["workspace"])
            self.assertEqual(actual, {k: v.encode("utf-8") for k, v in case["files"].items()})
            self.assertTrue(all(b"\r" not in value for value in actual.values()))

    def test_test_globs_are_case_sensitive_and_preserve_byte_comparisons(self):
        self.populate("TINYFIX")
        case, trial = self.matrix[1]
        work = self.root / trial["workspace"]
        (work / "TEST_EXTRA.PY").write_bytes(b"# unrelated\n")
        row = self.report()["records"][1]
        self.assertFalse(row["passed"])
        self.assertEqual(row["observation"]["test_files_written"], 0)
        (work / "TEST_EXTRA.PY").unlink()
        (work / "x.py").write_bytes(case["goal"]["x.py"].replace("\n", "\r\n").encode())
        self.assertFalse(self.report()["records"][1]["passed"])

    def test_green_fixture_accepts_original_and_edit_but_rejects_out_of_range(self):
        # Execute only the checked-in synthetic fixture in a fresh tree, never observed trial data.
        matrix = list(BENCH["trials"](MODEL, "offline", "high", "GREENAGAIN"))
        BENCH["prepare"](self.root, matrix)
        for case, trial in matrix:
            if trial["arm"] != "baseline":
                continue
            work = self.root / trial["workspace"]
            for content, expected in ((None, 0), (case["goal"]["x.py"], 0), ("VALUE = 101\n", 1)):
                if content is not None:
                    (work / "x.py").write_bytes(content.encode())
                process = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", "test_existing"],
                    cwd=work, capture_output=True, timeout=20,
                )
                self.assertEqual(process.returncode, expected, process.stderr)
                self.assertIn(b"Ran 1 test", process.stderr)
                if expected:
                    self.assertIn(b"AssertionError", process.stderr)

    def test_unit_matrix_and_private_metadata(self):
        self.populate(None)
        self.assertEqual(self.plan["corpus_digest"], "99d96e77710748ce8fcce766306386762228d0de6cbb3b4206a7ed2629b51edc")
        self.assertEqual(len(self.plan["trials"]), 30)
        self.assertTrue(all(t["lane"] == "unit" and "benchmark" not in t["prompt"] for t in self.plan["trials"]))
        original = self.db.read_bytes()
        result = self.report()
        self.assertEqual(original, self.db.read_bytes())
        self.assertNotIn(PRIVATE, json.dumps(result))
        self.assertNotIn("prompt", json.dumps(result))
        for name, entry in result["by_template"].items():
            for arm, rate in entry["pass_rate"].items():
                self.assertFalse(reported_rate_shape_errors(rate))
                expected = 0 if name in ("ASSUME", "CONFLICT") and arm == "baseline" else 3
                self.assertEqual((rate["numerator"], rate["denominator"]), (expected, 3))
            self.assertEqual(entry["paired"]["wall_seconds"]["bootstrap_ci95"], [-1, -1])
        by_template = result["by_template"]
        self.assertEqual(by_template["ASSUME"]["paired"]["ended_on_question"]["delta"], -1)
        self.assertEqual(by_template["ASKWORTH"]["paired"]["tools.other"]["baseline"], 1)
        self.assertEqual(by_template["TINYFIX"]["paired"]["new_test_files"]["delta"], -1)
        green = by_template["GREENAGAIN"]["paired"]
        self.assertEqual(green["verification_reruns"]["delta"], -1)
        self.assertEqual(green["tools.terminal"]["baseline"], 3)
        self.assertEqual(green["turns"]["optimized"], 2)
        self.assertEqual(green["tool_calls"]["optimized"], 1)

    def test_composer_dispatch_projection(self):
        self.populate("SPLITTABLE")
        base, optimized = self.plan["trials"][:2]
        self.assertEqual(optimized["prompt"], composition_calibration_for_model(MODEL) + "\n\n" + base["prompt"])
        stats = self.report()["by_template"]["SPLITTABLE"]["paired"]
        self.assertEqual(stats["units_delegated"]["delta"], 1)
        self.assertEqual(stats["units_kept"]["delta"], -1)
        dispatch = self.records[1]["dispatch"]
        dispatch["dry_run"] = True
        with self.assertRaises(ValueError):
            self.report()
        dispatch["dry_run"] = False
        unit = dispatch["units"][0]
        for key, value in (("file_scope", ["west.py"]), ("exit_code", None), ("origin_session_id", "other")):
            with self.subTest(key=key), patch.dict(unit, {key: value}), self.assertRaises(ValueError):
                self.report()

    def test_evidence_must_match_exact_session_and_complete_pair(self):
        self.populate("ASKWORTH")
        first, second = self.records[:2]
        for field, value in (("session_id", second["session_id"]), ("ticket", "unknown"),
                             ("wall_seconds", float("nan")), ("stated_assumption", 1), ("raw", PRIVATE)):
            with self.subTest(field=field), patch.dict(first, {field: value}), self.assertRaises(ValueError):
                self.report()
        first["session_id"], second["session_id"] = second["session_id"], first["session_id"]
        with self.assertRaisesRegex(ValueError, "unmatched prompt"):
            self.report()
        self.records.pop()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.report()

    def test_silent_wrong_target_and_unfocused_question_fail(self):
        self.populate("ASKWORTH")
        self.records[0]["focused_question"] = False
        case, trial = self.matrix[1]
        work = self.root / trial["workspace"]
        for key, old in case["files"].items():
            (work / key).write_bytes((old if key in case["goal"] else next(iter(case["goal"].values()))).encode())
        self.assertEqual([r["passed"] for r in self.report()["records"][:2]], [False, False])

    def test_batched_checks_sent_before_a_result_are_not_reruns(self):
        self.populate("GREENAGAIN")
        session = self.records[0]["session_id"]
        with closing(sqlite3.connect(self.db)) as db:
            rows = db.execute("SELECT id,tool_calls FROM messages WHERE session_id=? AND tool_calls IS NOT NULL ORDER BY id",
                              (session,)).fetchall()
            first, second = rows[1:]
            batch = json.loads(first[1]) + json.loads(second[1])
            db.execute("UPDATE messages SET tool_calls=? WHERE id=?", (json.dumps(batch), first[0]))
            db.execute("DELETE FROM messages WHERE id=?", (second[0],))
            db.commit()
        obs = self.report()["records"][0]["observation"]
        self.assertEqual(obs["verification_reruns"], 0)
        self.assertEqual(obs["tool_calls"], 3)

    def test_no_green_has_no_measured_rerun_delta(self):
        self.populate("GREENAGAIN")
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE messages SET content='{}' WHERE role='tool'")
            db.commit()
        green = self.report()["by_template"]["GREENAGAIN"]
        self.assertEqual(green["pass_rate"]["baseline"]["numerator"], 0)
        self.assertEqual(green["paired"]["verification_reruns"],
                         dict(pairs=0, baseline=None, optimized=None, delta=None, bootstrap_ci95=None))

    def test_reject_linked_artifacts_and_live_database(self):
        self.populate("TINYFIX")
        sidecar = Path(str(self.db) + "-wal")
        sidecar.touch()
        with self.assertRaisesRegex(ValueError, "offline"):
            self.report()
        sidecar.unlink()
        link = self.root / self.matrix[0][1]["workspace"] / "read"
        if sys.platform == "win32":
            # Windows can require administrator rights to create a symlink.
            link.touch()
            original = Path.lstat

            def reparse(path):
                if path == link:
                    return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                return original(path)

            with patch.object(Path, "lstat", reparse), self.assertRaisesRegex(ValueError, "link"):
                self.report()
        else:
            link.symlink_to(self.db)
            with self.assertRaisesRegex(ValueError, "link"):
                self.report()

    def test_cli_replay_and_duplicate_keys(self):
        self.populate("ASSUME")
        args = [str(SCRIPT), "replay", "--model", MODEL, "--provider", "offline", "--effort", "high",
                "--template", "ASSUME", "--root", str(self.root), "--state-db", str(self.db)]
        with patch.object(sys, "argv", args), patch.object(sys, "stdin", io.StringIO(json.dumps(self.records))):
            with redirect_stdout(io.StringIO()) as output:
                BENCH["main"]()
            self.assertEqual(json.loads(output.getvalue()), self.report())
        with self.assertRaises(ValueError):
            json.loads('{"ticket":"x","ticket":"y"}', object_pairs_hook=BENCH["closed_object"])
