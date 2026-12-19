from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "lib"))

from common import CONDITIONS, SCHEMA, artifact_is_safe  # noqa: E402
from common import append_jsonl, tree_digest, write_json  # noqa: E402
from runner import doctor, execute_one  # noqa: E402
from statistics import analyze, read_jsonl  # noqa: E402
from auditing import audit  # noqa: E402
from validation import validate  # noqa: E402


class OmhBenchmarkFrameworkTests(unittest.TestCase):
    def test_jsonl_keeps_unicode_separators_and_rejects_blank_records(self) -> None:
        row = {"schema_version": SCHEMA, "task_id": "a\u0085b\u2028c\u2029d"}
        with TemporaryDirectory() as root:
            path = Path(root) / "runs.jsonl"
            data = json.dumps(row, ensure_ascii=False).encode() + b"\r\n"
            path.write_bytes(data)
            self.assertEqual(read_jsonl(path), [row])
            path.write_bytes(data + b"\n")
            with self.assertRaises(json.JSONDecodeError):
                read_jsonl(path)

    def test_doctor_reports_omh_hermes_child_contract(self) -> None:
        result = doctor(BASE, BASE / "manifest.json")
        self.assertTrue(result["ok"])
        self.assertEqual(result["capabilities"]["live_harness"], "omh_hermes_child")
        self.assertEqual(result["capabilities"]["observation_schema"], "routing_observation/v1")

    def test_fake_smoke_is_offline_and_passes(self) -> None:
        manifest = json.loads((BASE / "manifest.json").read_text())
        with TemporaryDirectory() as root:
            output = Path(root) / "runs.jsonl"
            result = execute_one(
                BASE,
                manifest,
                "development",
                "D-RENAME",
                "edit",
                7919,
                "baseline",
                output,
            )
            self.assertTrue(result["grade"]["pass"])
            self.assertEqual(result["harness"], "fake")
            self.assertTrue(artifact_is_safe(result))

    def test_artifact_gate_rejects_prompt_secret_and_absolute_path(self) -> None:
        self.assertFalse(
            artifact_is_safe(
                {
                    "schema_version": "omh_live_model_tool_run/v1",
                    "prompt": "SECRET USER PROMPT BODY",
                    "api_key": "sk-abcdefghijklmnopqrst",
                    "workspace": "/Users/victim/private/repo",
                }
            )
        )

    def test_output_symlink_and_workspace_symlinks_are_rejected(self) -> None:
        with TemporaryDirectory() as root:
            root_path = Path(root)
            target = root_path / "target.jsonl"
            target.write_text("sentinel", encoding="utf-8")
            link = root_path / "runs.jsonl"
            link.symlink_to(target)
            with self.assertRaises(OSError):
                append_jsonl(link, {"safe": True})
            with self.assertRaises(OSError):
                write_json(link, {"safe": True})
            self.assertEqual(target.read_text(encoding="utf-8"), "sentinel")
            outside = root_path / "outside.txt"
            outside.write_text("private", encoding="utf-8")
            workspace = root_path / "workspace"
            workspace.mkdir()
            (workspace / "escape").symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "symlink"):
                tree_digest(workspace)

    def test_live_harness_is_blocked_without_explicit_flag(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(BASE / "bench.py"), "smoke", "--harness", "omh"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("requires --allow-paid-live", completed.stderr)

    def test_live_harness_requires_explicit_call_budget(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                str(BASE / "bench.py"),
                "smoke",
                "--harness",
                "omh",
                "--allow-paid-live",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("requires --max-paid-calls", completed.stderr)

    def test_offline_receipt_counts_zero_paid_calls(self) -> None:
        manifest = json.loads((BASE / "manifest.json").read_text())
        with TemporaryDirectory() as root:
            from runner import run_matrix

            receipt = run_matrix(
                BASE,
                manifest,
                "development",
                "baseline",
                Path(root) / "runs.jsonl",
            )
            self.assertEqual(receipt["paid_calls_launched"], 0)
            self.assertIs(type(receipt["paid_calls_launched"]), int)

    def test_help_names_omh_and_no_other_runtime(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(BASE / "bench.py"), "--help"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("OMH-native Hermes Agent", completed.stdout)
        # The other oh-my runtime, spelled in pieces so the repo text never names it.
        self.assertNotIn("O" + "MO", completed.stdout)

    def test_run_record_schema_matches_observation_summary(self) -> None:
        schema = json.loads((BASE / "schemas" / "run-record.schema.json").read_text())
        self.assertEqual(schema["$id"], "omh_live_model_tool_run/v1")
        self.assertEqual(
            set(schema["properties"]["observation"]["required"]),
            {"status", "tools", "tokens", "cost_usd"},
        )
        answer_schema = json.loads((BASE / "schemas" / "final-answer.schema.json").read_text())
        self.assertEqual(answer_schema["$id"], "omh_live_model_tool_answer/v1")
        self.assertTrue(answer_schema["additionalProperties"])

    def test_analysis_compares_equal_task_digests(self) -> None:
        manifest = json.loads((BASE / "manifest.json").read_text())
        with TemporaryDirectory() as root:
            root_path = Path(root)
            baseline = root_path / "baseline.jsonl"
            optimized = root_path / "optimized.jsonl"
            for condition, output in (("baseline", baseline), ("optimized", optimized)):
                execute_one(
                    BASE,
                    manifest,
                    "development",
                    "D-RENAME",
                    "edit",
                    7919,
                    condition,
                    output,
                )
            result = analyze(baseline, optimized, 100, 7, manifest)
            self.assertEqual(result["models"]["offline/fake-model"]["n"], 1)
            self.assertEqual(result["models"]["offline/fake-model"]["delta"], 0)
            report = root_path / "analysis.json"
            write_json(report, result)
            audited = audit(BASE / "manifest.json", report)
            self.assertTrue(audited["ok"])
            self.assertFalse(audited["claim_permitted"])

    def test_analysis_pairs_the_family_arm_against_the_override(self) -> None:
        manifest = json.loads((BASE / "manifest.json").read_text())
        with TemporaryDirectory() as root:
            root_path = Path(root)
            family = root_path / "family.jsonl"
            optimized = root_path / "optimized.jsonl"
            for condition, output in (("family", family), ("optimized", optimized)):
                record = execute_one(BASE, manifest, "development", "D-RENAME", "edit", 7919, condition, output)
                self.assertEqual(record["condition"], condition)
            result = analyze(family, optimized, 100, 7, manifest, baseline_condition="family")
            self.assertEqual(result["conditions"], {"baseline": "family", "optimized": "optimized"})
            self.assertEqual(result["models"]["offline/fake-model"]["n"], 1)
            with self.assertRaisesRegex(ValueError, "baseline file contains wrong condition"):
                analyze(family, optimized, 100, 7, manifest)
            default = analyze(optimized, optimized, 100, 7, manifest, baseline_condition="optimized")
            self.assertEqual(default["conditions"], {"baseline": "optimized", "optimized": "optimized"})

    def test_bench_cli_schedules_the_family_condition_offline(self) -> None:
        with TemporaryDirectory() as root:
            output = Path(root) / "family-runs.jsonl"
            completed = subprocess.run(
                [sys.executable, str(BASE / "bench.py"), "run", "--condition", "family", "--output", str(output)],
                capture_output=True,
                check=False,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            receipt = json.loads(completed.stdout)
            self.assertEqual((receipt["condition"], receipt["scheduled"], receipt["paid_calls_launched"]), ("family", 10, 0))
            conditions = {json.loads(line)["condition"] for line in output.read_text().splitlines()}
            self.assertEqual(conditions, {"family"})

    def test_every_condition_enumeration_matches_the_declared_arms(self) -> None:
        self.assertEqual(CONDITIONS, ("baseline", "optimized", "family", "unit", "unit_lean", "unit_search_kinds"))
        schema = json.loads((BASE / "schemas" / "run-record.schema.json").read_text())
        self.assertEqual(schema["properties"]["condition"]["enum"], list(CONDITIONS))
        self.assertIn("prompt_digest", schema["properties"])
        self.assertIn("head_omitted_blocks", schema["properties"])
        for script in ("bench.py", "analyze.py"):
            argv = [sys.executable, str(BASE / script)]
            argv += ["run", "--condition", "bogus"] if script == "bench.py" else [
                "--baseline", "a", "--optimized", "b", "--output", "c", "--baseline-condition", "bogus",
            ]
            completed = subprocess.run(argv, capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 2, script)
            # argparse quotes the choices before Python 3.12.8 and not after,
            # so read the list after "choose from" and compare names only.
            tail = completed.stderr.split("choose from", 1)[1]
            listed = tail.split(")", 1)[0]
            offered = {name.strip().strip("'") for name in listed.split(",")}
            self.assertEqual(offered, set(CONDITIONS), script)

    def test_bench_cli_runs_the_unit_arms_offline_and_records_their_prompts(self) -> None:
        manifest = json.loads((BASE / "manifest.json").read_text())
        with TemporaryDirectory() as root:
            root_path = Path(root)
            records = {}
            for condition in ("unit", "unit_lean"):
                output = root_path / f"{condition}-runs.jsonl"
                for command in ("smoke", "run"):
                    completed = subprocess.run(
                        [sys.executable, str(BASE / "bench.py"), command, "--harness", "fake",
                         "--condition", condition, "--output", str(output)],
                        capture_output=True,
                        check=False,
                        text=True,
                    )
                    self.assertEqual(completed.returncode, 0, completed.stderr)
                receipt = json.loads(completed.stdout)
                self.assertEqual(
                    (receipt["condition"], receipt["scheduled"], receipt["passed"], receipt["paid_calls_launched"]),
                    (condition, 10, 10, 0),
                )
                rows = [json.loads(line) for line in output.read_text().splitlines()]
                self.assertEqual(len(rows), 11)
                self.assertEqual({row["condition"] for row in rows}, {condition})
                for row in rows:
                    self.assertRegex(row["prompt_digest"], r"^[0-9a-f]{64}$")
                    self.assertTrue(artifact_is_safe(row))
                records[condition] = rows[1:]
            self.assertEqual([row["head_omitted_blocks"] for row in records["unit"]], [[]] * 10)
            self.assertEqual(
                [row["head_omitted_blocks"] for row in records["unit_lean"]], [["head.parent_clarification"]] * 10
            )
            for unit, lean in zip(records["unit"], records["unit_lean"], strict=True):
                self.assertEqual(unit["task_digest"], lean["task_digest"])
                self.assertNotEqual(unit["prompt_digest"], lean["prompt_digest"])
            baseline = execute_one(
                BASE, manifest, "development", "D-RENAME", "edit", 7919, "baseline", root_path / "baseline.jsonl",
            )
            self.assertIsNone(baseline["head_omitted_blocks"])
            self.assertNotIn(baseline["prompt_digest"], {row["prompt_digest"] for row in records["unit"]})
            unit_path, lean_path = root_path / "unit.jsonl", root_path / "lean.jsonl"
            for path, rows in ((unit_path, records["unit"]), (lean_path, records["unit_lean"])):
                path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = analyze(
                unit_path, lean_path, 100, 7, manifest, baseline_condition="unit", optimized_condition="unit_lean",
            )
            self.assertEqual(result["conditions"], {"baseline": "unit", "optimized": "unit_lean"})
            self.assertEqual(result["models"]["offline/fake-model"]["n"], 10)
            report = root_path / "analysis.json"
            write_json(report, result)
            audited = audit(BASE / "manifest.json", report)
            self.assertTrue(audited["ok"])
            self.assertTrue(audited["checks"]["conditions_declared"])
            write_json(report, {**result, "conditions": {"baseline": "unit", "optimized": "bogus"}})
            self.assertFalse(audit(BASE / "manifest.json", report)["checks"]["conditions_declared"])

    def test_unit_search_kinds_compares_only_explicit_search_templates(self) -> None:
        from omh_live import prompt_for_condition, task_digest
        from runner import run_matrix

        condition = "unit_search_kinds"
        route = {"selected_model": "deepseek/deepseek-v4.1-flash-1017", "model_family": "deepseek",
                 "selected_reasoning_effort": "high"}
        task = "Return exact JSON locations as path, line, kind."
        unit = prompt_for_condition(task, route, "unit")
        for prefix in ("D", "E"):
            for template, kinds in (("REFERENCES", "`definition` or `reference`"), ("PREDICATE", "`function`")):
                prompt = prompt_for_condition(task, route, condition, template_id=f"{prefix}-{template}")
                self.assertEqual(prompt, f"{unit}\n\nAllowed values for each location's `kind` field: {kinds}.")
                self.assertEqual(task_digest(prompt), task_digest(unit))
        for template_id in (None, "D-BUGFIX", "E-DEFINITION", "X-REFERENCES"):
            with self.assertRaisesRegex(ValueError, "unit_search_kinds"):
                prompt_for_condition(task, route, condition, template_id=template_id)

        manifest = json.loads((BASE / "manifest.json").read_text())
        with TemporaryDirectory() as root:
            path = Path(root)
            control, variant = path / "unit.jsonl", path / "kinds.jsonl"
            for templates in (None, ["D-REFERENCES"], ["E-REFERENCES", "E-RENAME"]):
                with self.assertRaisesRegex(ValueError, "unit_search_kinds"):
                    run_matrix(BASE, manifest, "evaluation", condition, variant, templates=templates)
                self.assertFalse(variant.exists())
            for arm, output in (("unit", control), (condition, variant)):
                completed = subprocess.run(
                    [sys.executable, str(BASE / "bench.py"), "run", "--split", "evaluation",
                     "--templates", "E-REFERENCES,E-PREDICATE", "--condition", arm, "--output", str(output)],
                    capture_output=True, check=False, text=True,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                receipt = json.loads(completed.stdout)
                self.assertEqual((receipt["scheduled"], receipt["passed"], receipt["paid_calls_launched"]), (6, 6, 0))
            pairs = analyze(control, variant, 10, 7, manifest, baseline_condition="unit", optimized_condition=condition)
            self.assertEqual(pairs["models"]["offline/fake-model"]["n"], 6)
            rows = [json.loads(line) for line in variant.read_text().splitlines()]
            for left, right in zip(control.read_text().splitlines(), rows, strict=True):
                self.assertNotEqual(json.loads(left)["prompt_digest"], right["prompt_digest"])
                self.assertEqual(right["head_omitted_blocks"], [])

            # Live analysis must still require every scheduled search instance per model.
            model = next(m for m in manifest["models"] if m.get("live"))
            manifest["models"] = [model]
            for count in (6, 5):
                for arm, output in (("unit", control), (condition, variant)):
                    output.write_text("".join(
                        json.dumps({**row, "harness": "omh", "condition": arm, "model": model}) + "\n"
                        for row in rows[:count]
                    ), encoding="utf-8")
                if count == 6:
                    result = analyze(control, variant, 10, 7, manifest, baseline_condition="unit", optimized_condition=condition)
                    self.assertEqual(next(iter(result["models"].values()))["n"], 6)
                else:
                    with self.assertRaisesRegex(ValueError, "incomplete evaluation matrix"):
                        analyze(control, variant, 10, 7, manifest, baseline_condition="unit", optimized_condition=condition)

    def test_analysis_rejects_unscheduled_model_claim_matrix(self) -> None:
        manifest = json.loads((BASE / "manifest.json").read_text())
        with TemporaryDirectory() as root:
            root_path = Path(root)
            baseline = root_path / "baseline.jsonl"
            optimized = root_path / "optimized.jsonl"
            row = {
                "schema_version": "omh_live_model_tool_run/v1",
                "created_at": "2026-08-13T00:00:00+00:00",
                "instance_id": "fabricated-1",
                "split": "development",
                "harness": "omh",
                "model": {"provider": "not-in-manifest", "id": "fabricated-model"},
                "task_digest": "0" * 64,
                "route": {},
                "observation": {
                    "status": "completed",
                    "tools": 1,
                    "tokens": 1,
                    "cost_usd": 0.0,
                },
                "grade": {"pass": True},
                "final_tree_digest": "1" * 64,
            }
            for condition, path in (("baseline", baseline), ("optimized", optimized)):
                current = {**row, "condition": condition}
                path.write_text(json.dumps(current) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "live manifest matrix"):
                analyze(baseline, optimized, 10, 7, manifest)

    def test_analysis_rejects_optimized_development_split(self) -> None:
        manifest = json.loads((BASE / "manifest.json").read_text())
        records = {}
        for model in manifest["models"]:
            if not model.get("live"):
                continue
            for template, _task_class in __import__("corpus").TEMPLATES:
                for seed in __import__("corpus").EVALUATION_SEEDS:
                    instance_id = f"E-{template}-{seed}"
                    records[(model["provider"], model["id"], instance_id)] = {
                        "schema_version": "omh_live_model_tool_run/v1",
                        "created_at": "2026-08-13T00:00:00+00:00",
                        "instance_id": instance_id,
                        "split": "evaluation",
                        "harness": "omh",
                        "model": model,
                        "task_digest": "0" * 64,
                        "route": {},
                        "observation": {
                            "status": "completed",
                            "tools": 1,
                            "tokens": 1,
                            "cost_usd": 0.0,
                        },
                        "grade": {"pass": True},
                        "final_tree_digest": "1" * 64,
                    }
        with TemporaryDirectory() as root:
            root_path = Path(root)
            baseline = root_path / "baseline.jsonl"
            optimized = root_path / "optimized.jsonl"
            baseline.write_text(
                "".join(
                    json.dumps({**row, "condition": "baseline"}) + "\n"
                    for row in records.values()
                ),
                encoding="utf-8",
            )
            optimized.write_text(
                "".join(
                    json.dumps(
                        {**row, "condition": "optimized", "split": "development"}
                    )
                    + "\n"
                    for row in records.values()
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "evaluation split"):
                analyze(baseline, optimized, 10, 7, manifest)


class OmhTargetedManifestAnalysisTests(unittest.TestCase):
    """Issue #1056 step-0: targeted family manifests must flow end-to-end.

    bench.py run accepts --manifest, but the analyze.py CLI used to reload the
    canonical manifest directly, so a targeted manifest (for example, one live
    solar family entry) could run but never pass the analysis coverage check.
    These tests pin the CLI contract: --manifest selects the manifest used for
    analysis coverage, defaults stay canonical, and mismatched manifests still
    fail loudly.
    """

    def _run_cli(self, args):
        return subprocess.run(
            [sys.executable, str(BASE / "analyze.py"), *args],
            capture_output=True,
            text=True,
        )

    def _live_manifest(self):
        manifest = json.loads((BASE / "manifest.json").read_text())
        manifest["models"] = [m for m in manifest["models"] if m.get("live")][:1]
        return manifest

    def _evaluation_rows(self, manifest, condition):
        import corpus

        model = next(m for m in manifest["models"] if m.get("live"))
        rows = []
        for template, _task_class in corpus.TEMPLATES:
            for seed in corpus.EVALUATION_SEEDS:
                rows.append(
                    {
                        "schema_version": "omh_live_model_tool_run/v1",
                        "created_at": "2026-08-13T00:00:00+00:00",
                        "instance_id": f"E-{template}-{seed}",
                        "split": "evaluation",
                        "harness": "omh",
                        "model": {"provider": model["provider"], "id": model["id"]},
                        "task_digest": "a" * 64,
                        "route": {},
                        "observation": {
                            "status": "completed",
                            "tools": 1,
                            "tokens": 1,
                            "cost_usd": 0.0,
                        },
                        "grade": {"pass": True},
                        "final_tree_digest": "b" * 64,
                        "condition": condition,
                    }
                )
        return rows

    def _write_conditions(self, root_path, manifest):
        """Write a baseline and an optimized run file for the manifest's live model.

        Both rejection tests need a real optimized file too: passing the
        baseline twice fails on "wrong condition" before the manifest check
        is ever reached, which would let any non-zero exit pass for the
        wrong reason.
        """
        paths = []
        for condition in ("baseline", "optimized"):
            output = root_path / f"{condition}.jsonl"
            output.write_text(
                "".join(json.dumps(row) + chr(10) for row in self._evaluation_rows(manifest, condition)),
                encoding="utf-8",
            )
            paths.append(output)
        return tuple(paths)

    def test_targeted_manifest_cli_analyze_end_to_end(self) -> None:
        manifest = self._live_manifest()
        with TemporaryDirectory() as root:
            root_path = Path(root)
            manifest_path = root_path / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            baseline, optimized = self._write_conditions(root_path, manifest)
            result = self._run_cli(
                [
                    "--baseline", str(baseline),
                    "--optimized", str(optimized),
                    "--manifest", str(manifest_path),
                    "--bootstrap-repetitions", "100",
                    "--seed", "7",
                    "--output", str(root_path / "report.json"),
                ]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((root_path / "report.json").read_text())
            model = next(m for m in manifest["models"] if m.get("live"))
            label = f"{model['provider']}/{model['id']}"
            self.assertIn(label, report["models"])
            self.assertEqual(
                report["models"][label]["n"],
                len(self._evaluation_rows(manifest, "baseline")),
            )

    def test_targeted_manifest_cli_rejects_mismatched_manifest(self) -> None:
        manifest = self._live_manifest()
        excluded = manifest["models"][0]
        # A populated matrix of a DIFFERENT live model, not an empty one:
        # the run rows name `excluded`, the manifest under analysis does not.
        other = json.loads((BASE / "manifest.json").read_text())
        other["models"] = [
            m
            for m in other["models"]
            if m.get("live") and (m["provider"], m["id"]) != (excluded["provider"], excluded["id"])
        ][:1]
        self.assertEqual(len(other["models"]), 1)
        with TemporaryDirectory() as root:
            root_path = Path(root)
            other_path = root_path / "other.json"
            other_path.write_text(json.dumps(other), encoding="utf-8")
            baseline, optimized = self._write_conditions(root_path, manifest)
            result = self._run_cli(
                [
                    "--baseline", str(baseline),
                    "--optimized", str(optimized),
                    "--manifest", str(other_path),
                    "--bootstrap-repetitions", "100",
                    "--output", str(root_path / "report.json"),
                ]
            )
            self.assertNotEqual(result.returncode, 0)
            # The analysis contract rejected it, not argparse.
            self.assertIn("does not match the live manifest matrix", result.stderr)

    def test_cli_analyze_defaults_to_canonical_manifest(self) -> None:
        manifest = self._live_manifest()
        with TemporaryDirectory() as root:
            root_path = Path(root)
            baseline, optimized = self._write_conditions(root_path, manifest)
            result = self._run_cli(
                [
                    "--baseline", str(baseline),
                    "--optimized", str(optimized),
                    "--bootstrap-repetitions", "100",
                    "--output", str(root_path / "report.json"),
                ]
            )
            # One targeted live model against the canonical manifest violates
            # the canonical matrix check: the old failure mode, still intact.
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("does not match the live manifest matrix", result.stderr)


DEFINITION = {"path": "routes.py", "line": 1, "kind": "definition"}
REFERENCE = {"path": "routes.py", "line": 3, "kind": "reference"}


class SearchDiagnosticsTests(unittest.TestCase):
    def _grade(self, answer: object, task_class: str = "search") -> dict:
        with TemporaryDirectory() as root:
            workspace = Path(root) / "workspace"
            workspace.mkdir()
            golden = Path(root) / "golden.json"
            golden.write_text(json.dumps({"locations": [DEFINITION, REFERENCE]}), encoding="utf-8")
            path = workspace / ".omh-benchmark-answer.json"
            path.write_text(json.dumps(answer), encoding="utf-8")
            return validate("E-REFERENCES", task_class, workspace, golden, path, [], {})

    def test_kind_only_mismatch_still_fails_exact_scoring(self) -> None:
        grade = self._grade({"locations": [DEFINITION, {**REFERENCE, "kind": "type_annotation"}]})
        self.assertFalse(grade["pass"])
        self.assertEqual(grade["failure_codes"], ["search_false_negative", "search_false_positive"])
        self.assertEqual((grade["location_recall"], grade["location_precision"]), (0.5, 0.5))
        self.assertEqual(grade["location_diagnostics"], {
            "matched_path_lines": 2, "missing_path_lines": 0, "extra_path_lines": 0,
            "kind_mismatches": 1, "malformed_entries": 0, "invalid_locations_shape": False,
        })

    def test_distinct_coordinates_and_kind_sets(self) -> None:
        grade = self._grade({"locations": [
            DEFINITION, DEFINITION, {**DEFINITION, "kind": "class"},
            {**DEFINITION, "kind": "class_definition"}, {**REFERENCE, "path": "other.py"},
        ]})
        self.assertEqual(grade["location_diagnostics"], {
            "matched_path_lines": 1, "missing_path_lines": 1, "extra_path_lines": 1,
            "kind_mismatches": 1, "malformed_entries": 0, "invalid_locations_shape": False,
        })

    def test_malformed_entries_do_not_change_existing_set_scoring(self) -> None:
        grade = self._grade({"locations": [
            DEFINITION, REFERENCE, REFERENCE, None, {**DEFINITION, "line": True}, {"path": "no-line"},
        ]})
        self.assertTrue(grade["pass"])
        self.assertEqual(grade["location_diagnostics"]["malformed_entries"], 3)
        self.assertEqual(grade["location_diagnostics"]["matched_path_lines"], 2)

    def test_malformed_kind_preserves_path_and_line_only(self) -> None:
        grade = self._grade({"locations": [
            {"path": "routes.py", "line": 1}, {**REFERENCE, "kind": []},
        ]})
        self.assertFalse(grade["pass"])
        self.assertEqual(grade["location_recall"], 0.0)
        self.assertEqual(grade["location_diagnostics"], {
            "matched_path_lines": 2, "missing_path_lines": 0, "extra_path_lines": 0,
            "kind_mismatches": 0, "malformed_entries": 2, "invalid_locations_shape": False,
        })

    def test_wrong_container_is_distinct_from_empty_search_results(self) -> None:
        for answer in ([], {"results": []}, {"locations": {}}):
            with self.subTest(answer=answer):
                grade = self._grade(answer)
                self.assertTrue(grade["location_diagnostics"]["invalid_locations_shape"])
                self.assertEqual(grade["location_diagnostics"]["malformed_entries"], 0)
                self.assertIn("search_false_negative", grade["failure_codes"])
        empty = self._grade({"locations": []})
        self.assertFalse(empty["location_diagnostics"]["invalid_locations_shape"])
        self.assertEqual(empty["location_diagnostics"]["missing_path_lines"], 2)

    def test_analysis_counts_only_observed_search_diagnostics(self) -> None:
        wrong = {**REFERENCE, "kind": "type_annotation"}
        kind_only = self._grade({"locations": [DEFINITION, wrong]})
        grades = [
            kind_only,
            self._grade({"locations": [wrong]}),
            self._grade({"locations": [DEFINITION, wrong, None]}),
            {**kind_only, "failure_codes": ["search_false_positive", "timeout"]},
            self._grade({"locations": [DEFINITION, REFERENCE]}),
            {"pass": False, "location_diagnostics": {}},
            {"pass": True},
        ]
        manifest = json.loads((BASE / "manifest.json").read_text())
        with TemporaryDirectory() as root:
            control, variant = Path(root) / "control.jsonl", Path(root) / "variant.jsonl"
            for path, arm in ((control, "baseline"), (variant, "optimized")):
                for index, grade in enumerate(grades):
                    append_jsonl(path, {
                        "schema_version": "omh_live_model_tool_run/v1", "instance_id": str(index),
                        "condition": arm, "task_digest": "a" * 64, "observation": {"status": "offline_fake"},
                        "grade": grade if arm == "baseline" else {"pass": grade["pass"]},
                    })
            model = analyze(control, variant, 10, 7, manifest)["models"]["offline/fake-model"]
            self.assertEqual(model["search_diagnostics"], {
                "baseline": {"n": 5, "kind_only_failures": 1, "coordinate_error_cases": 1,
                             "shape_error_cases": 1, "kind_mismatches": 4},
                "optimized": None,
            })
            self.assertEqual(model["n"], len(grades))
            legacy = analyze(variant, variant, 10, 7, manifest, baseline_condition="optimized")
            self.assertNotIn("search_diagnostics", legacy["models"]["offline/fake-model"])

    def test_lsp_grades_keep_their_existing_contract(self) -> None:
        grade = self._grade({"locations": [DEFINITION, REFERENCE]}, "lsp")
        self.assertTrue(grade["pass"])
        self.assertNotIn("location_diagnostics", grade)


if __name__ == "__main__":
    unittest.main()
