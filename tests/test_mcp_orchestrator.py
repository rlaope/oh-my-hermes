from __future__ import annotations

import json
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()
from omh.cli import build_parser
from omh.mcp.bridge import (
    DAG_PLAN_CLAIM_BOUNDARY,
    DAG_STATUS_CLAIM_BOUNDARY,
    EVIDENCE_SUMMARY_CLAIM_BOUNDARY,
    handle_mcp_request,
    mcp_tool_definitions,
)
from omh.mcp.host_config import _ensure_codex_toml_server, install_mcp_host_config
from omh.paths import OmhPaths
from omh.plugin_bundle.omh import dag_run
from omh.plugin_bundle.omh.capability_off import SETUP_PROFILE_NAME
from omh.plugin_bundle.omh.hermes_delegation import HERMES_MIXTURE_CATEGORY_CHAINS


ALL_ALLOWLISTED_TOOLS = [
    "omh_status",
    "omh_recommend",
    "omh_probe",
    "omh_dag_plan",
    "omh_dag_status",
    "omh_worktree_list",
    "omh_evidence_summary",
    "omh_memory_recall",
    "omh_memory_read",
    "omh_memory_status",
    "omh_memory_capture",
]


def _make_paths(root: Path) -> OmhPaths:
    return OmhPaths(omh_home=root / ".omh", hermes_home=root / ".hermes")


def _rpc_call(paths: OmhPaths, request_id: int, tool_name: str, arguments: object) -> dict:
    response = handle_mcp_request(
        paths,
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
    )
    assert response is not None
    return response


def _write_dag_record(
    paths: OmhPaths,
    *,
    session_id: str,
    run_id: str,
    name: str,
    updated_at: float,
    nodes: list[dict],
) -> Path:
    record = {
        "schema_version": dag_run.DAG_SCHEMA_VERSION,
        "run": run_id,
        "name": name,
        "session_id": session_id,
        "goal": "orchestrator test goal",
        "created_at": updated_at - 10.0,
        "updated_at": updated_at,
        "nodes": nodes,
        "repairs": {},
        "extends": [],
    }
    target = dag_run.record_path(paths.omh_home, session_id, run_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    dag_run.write_run(target, record)
    return target


class McpOrchestratorToolsTests(unittest.TestCase):
    def test_tools_list_exposes_all_allowlisted_tools(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = _make_paths(Path(tmp))
            response = handle_mcp_request(
                paths,
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
            assert response is not None
            tools = response["result"]["tools"]
            self.assertEqual([tool["name"] for tool in tools], ALL_ALLOWLISTED_TOOLS)
            self.assertEqual([tool["name"] for tool in mcp_tool_definitions()], ALL_ALLOWLISTED_TOOLS)
            for tool in tools:
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertIs(tool["inputSchema"]["additionalProperties"], False)

    def test_omh_dag_plan_returns_structured_acyclic_multi_lane_plan(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = _make_paths(Path(tmp))
            goal = "Research and build a new backend billing API and frontend dashboard with code review and tests"

            for max_lanes in range(1, 9):
                with self.subTest(max_lanes=max_lanes):
                    response = _rpc_call(paths, max_lanes, "omh_dag_plan", {"goal": goal, "max_lanes": max_lanes})
                    self.assertFalse(response["result"]["isError"])
                    structured = response["result"]["structuredContent"]
                    self.assertEqual(structured["result_schema_version"], "omh_dag_plan_result/v1")
                    self.assertEqual(structured["tool"], "omh_dag_plan")
                    payload = structured["payload"]
                    self.assertEqual(payload["execution_status"], "planned_not_executed")
                    self.assertEqual(payload["max_lanes"], max_lanes)
                    self.assertEqual(payload["claim_boundary"], DAG_PLAN_CLAIM_BOUNDARY)
                    self.assertIn("planning guidance only", payload["claim_boundary"])
                    self.assertNotIn(goal, json.dumps(payload))

                    lanes = payload["lanes"]
                    self.assertGreaterEqual(len(lanes), 1)
                    self.assertLessEqual(len(lanes), max_lanes)
                    seen_ids: set[str] = set()
                    for lane in lanes:
                        self.assertEqual(
                            set(lane.keys()),
                            {
                                "id",
                                "title",
                                "category",
                                "recommended_skills",
                                "depends_on",
                                "write_scope_hint",
                                "verification_gate",
                            },
                        )
                        self.assertNotIn(lane["id"], seen_ids)
                        self.assertIn(lane["category"], HERMES_MIXTURE_CATEGORY_CHAINS)
                        self.assertTrue(lane["recommended_skills"])
                        self.assertTrue(lane["write_scope_hint"])
                        self.assertTrue(lane["verification_gate"])
                        for dep in lane["depends_on"]:
                            self.assertIn(dep, seen_ids, f"dependency {dep} must reference an earlier lane")
                        seen_ids.add(lane["id"])

            # Verify raw goal was not persisted into state.json
            state_text = paths.runtime_state_path.read_text(encoding="utf-8")
            self.assertNotIn("billing API", state_text)

    def test_omh_dag_plan_filters_disabled_fallback_skills(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            goal = "Plan and build a backend API with code review, QA, and verification checks"

            # Disabling delegate_coding_and_ship must strip verification-gate, code-review, and ulw-qa
            # even when they are lane fallback defaults.
            coding_off_paths = _make_paths(root / "coding_off")
            coding_off_paths.omh_home.mkdir(parents=True, exist_ok=True)
            (coding_off_paths.omh_home / SETUP_PROFILE_NAME).write_text(
                json.dumps({"capability_policy": {"disabled_families": ["delegate_coding_and_ship"]}}),
                encoding="utf-8",
            )
            forbidden_coding = {
                "verification-gate",
                "code-review",
                "ultraqa",
                "ulw-qa",
                "ultrawork",
                "ulw-work",
            }
            for max_lanes in (1, 3, 4, 6):
                with self.subTest(disabled="delegate_coding_and_ship", max_lanes=max_lanes):
                    resp = _rpc_call(
                        coding_off_paths,
                        max_lanes,
                        "omh_dag_plan",
                        {"goal": goal, "max_lanes": max_lanes},
                    )
                    self.assertFalse(resp["result"]["isError"])
                    payload = resp["result"]["structuredContent"]["payload"]
                    self.assertTrue(forbidden_coding.isdisjoint(payload["recommended_skills"]))
                    for lane in payload["lanes"]:
                        self.assertTrue(
                            forbidden_coding.isdisjoint(lane["recommended_skills"]),
                            f"lane {lane['id']} leaked disabled skill: {lane['recommended_skills']}",
                        )

            # Disabling plan_and_decide must strip ulw-plan / ralplan / plan fallback skills.
            plan_off_paths = _make_paths(root / "plan_off")
            plan_off_paths.omh_home.mkdir(parents=True, exist_ok=True)
            (plan_off_paths.omh_home / SETUP_PROFILE_NAME).write_text(
                json.dumps({"capability_policy": {"disabled_families": ["plan_and_decide"]}}),
                encoding="utf-8",
            )
            forbidden_plan = {"ralplan", "ulw-plan", "plan", "deep-interview", "ulw-interview"}
            for max_lanes in (1, 3, 4):
                with self.subTest(disabled="plan_and_decide", max_lanes=max_lanes):
                    resp = _rpc_call(
                        plan_off_paths,
                        10 + max_lanes,
                        "omh_dag_plan",
                        {"goal": goal, "max_lanes": max_lanes},
                    )
                    self.assertFalse(resp["result"]["isError"])
                    payload = resp["result"]["structuredContent"]["payload"]
                    self.assertTrue(forbidden_plan.isdisjoint(payload["recommended_skills"]))
                    for lane in payload["lanes"]:
                        self.assertTrue(
                            forbidden_plan.isdisjoint(lane["recommended_skills"]),
                            f"lane {lane['id']} leaked disabled skill: {lane['recommended_skills']}",
                        )

    def test_omh_dag_status_skips_symlinked_dag_root(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = _make_paths(root / "home")
            external = _make_paths(root / "external")
            _write_dag_record(
                external,
                session_id="sess-ext",
                run_id="run-ext",
                name="External DAG",
                updated_at=2000.0,
                nodes=[
                    {
                        "id": "build",
                        "label": "Build module",
                        "category": "deep",
                        "role": "build",
                        "depends_on": [],
                        "attempts": [],
                    }
                ],
            )
            paths.runtime_dir.mkdir(parents=True, exist_ok=True)
            dag_root = paths.runtime_dir / dag_run.DAG_DIRNAME
            dag_root.symlink_to(external.runtime_dir / dag_run.DAG_DIRNAME, target_is_directory=True)

            resp = _rpc_call(paths, 1, "omh_dag_status", {})
            self.assertFalse(resp["result"]["isError"])
            payload = resp["result"]["structuredContent"]["payload"]
            self.assertEqual(payload["state"], "idle")
            self.assertEqual(payload["active_count"], 0)
            self.assertEqual(payload["total_runs"], 0)
            self.assertEqual(payload["runs"], [])
            self.assertEqual(payload["errors"], [])

    def test_omh_dag_plan_rejects_invalid_inputs(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = _make_paths(Path(tmp))
            bad_cases = [
                {},
                {"goal": "   "},
                {"goal": 123},
                {"goal": "valid goal", "max_lanes": 0},
                {"goal": "valid goal", "max_lanes": 9},
                {"goal": "valid goal", "max_lanes": True},
                {"goal": "valid goal", "unknown_field": "nope"},
            ]
            for idx, args in enumerate(bad_cases, start=1):
                with self.subTest(args=args):
                    response = _rpc_call(paths, idx, "omh_dag_plan", args)
                    self.assertTrue(response["result"]["isError"])
                    self.assertEqual(response["result"]["structuredContent"]["status"], "tool_error")

    def test_omh_dag_status_idle_and_active_runs_via_stdio(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = _make_paths(root)
            base = ["--omh-home", str(paths.omh_home), "--hermes-home", str(paths.hermes_home)]

            # Empty / idle state first
            idle_response = _rpc_call(paths, 1, "omh_dag_status", {})
            self.assertFalse(idle_response["result"]["isError"])
            idle_payload = idle_response["result"]["structuredContent"]["payload"]
            self.assertEqual(idle_payload["state"], "idle")
            self.assertEqual(idle_payload["active_count"], 0)
            self.assertEqual(idle_payload["total_runs"], 0)
            self.assertEqual(idle_payload["runs"], [])
            self.assertEqual(idle_payload["limit"], 5)
            self.assertEqual(idle_payload["claim_boundary"], DAG_STATUS_CLAIM_BOUNDARY)

            # Write one completed DAG run and one active DAG run + one corrupt file
            _write_dag_record(
                paths,
                session_id="sess-done",
                run_id="run-done",
                name="Completed migration",
                updated_at=2000.0,
                nodes=[
                    {
                        "id": "build",
                        "label": "Build module",
                        "category": "deep",
                        "role": "build",
                        "prompt": "SECRET_PROMPT_SHOULD_NOT_APPEAR",
                        "depends_on": [],
                        "attempts": [{"n": 1, "outcome": "accepted"}],
                    }
                ],
            )
            _write_dag_record(
                paths,
                session_id="sess-live",
                run_id="run-live",
                name="Active feature DAG",
                updated_at=1000.0,
                nodes=[
                    {
                        "id": "plan",
                        "label": "Plan changes",
                        "category": "architect",
                        "role": "baseline",
                        "prompt": "ANOTHER_PRIVATE_PROMPT",
                        "depends_on": [],
                        "attempts": [{"n": 1, "outcome": "accepted"}],
                    },
                    {
                        "id": "impl",
                        "label": "Implement feature",
                        "category": "deep",
                        "role": "build",
                        "prompt": "PRIVATE_IMPL_PROMPT",
                        "depends_on": ["plan"],
                        "attempts": [],
                    },
                    {
                        "id": "verify",
                        "label": "Verify suite",
                        "category": "unspecified-high",
                        "role": "verify",
                        "prompt": "PRIVATE_VERIFY_PROMPT",
                        "depends_on": ["impl"],
                        "attempts": [],
                    },
                ],
            )
            corrupt = dag_run.session_dir(paths.omh_home, "sess-live") / "broken.json"
            corrupt.write_text("{not valid json", encoding="utf-8")

            request = {
                "jsonrpc": "2.0",
                "id": 22,
                "method": "tools/call",
                "params": {"name": "omh_dag_status", "arguments": {"limit": 2}},
            }
            status, stdout, stderr = run_cli(
                base + ["mcp", "serve"],
                output_json=False,
                stdin_text=json.dumps(request) + "\n",
            )
            self.assertEqual(stderr, "")
            self.assertEqual(status, 0)
            payload = json.loads(stdout)["result"]["structuredContent"]["payload"]
            self.assertEqual(payload["state"], "active")
            self.assertEqual(payload["active_count"], 1)
            self.assertEqual(payload["total_runs"], 2)
            self.assertEqual(len(payload["runs"]), 2)
            # Active run sorts ahead of newer completed run
            self.assertEqual(payload["runs"][0]["run_id"], "run-live")
            self.assertTrue(payload["runs"][0]["active"])
            self.assertEqual(payload["runs"][0]["state"], "running")
            lane_states = {lane["id"]: lane["state"] for lane in payload["runs"][0]["lanes"]}
            self.assertEqual(lane_states, {"plan": "accepted", "impl": "ready", "verify": "waiting"})
            self.assertEqual(payload["runs"][1]["run_id"], "run-done")
            self.assertEqual(payload["runs"][1]["state"], "done")
            self.assertTrue(any("broken.json" in err for err in payload["errors"]))
            self.assertNotIn("SECRET_PROMPT_SHOULD_NOT_APPEAR", stdout)
            self.assertNotIn("PRIVATE_IMPL_PROMPT", stdout)

    def test_omh_worktree_list_reads_ledger_and_errors(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = _make_paths(Path(tmp))

            empty = _rpc_call(paths, 1, "omh_worktree_list", {})
            self.assertFalse(empty["result"]["isError"])
            empty_payload = empty["result"]["structuredContent"]["payload"]
            self.assertEqual(empty_payload["count"], 0)
            self.assertEqual(empty_payload["worktrees"], [])
            self.assertEqual(empty_payload["errors"], [])
            self.assertIn("workspace-isolation evidence only", empty_payload["claim_boundary"])

            paths.runtime_dir.mkdir(parents=True, exist_ok=True)
            entries = [
                json.dumps({"branch": "feat/one", "worktree_path": "/tmp/wt-1", "observed": True, "created": True}),
                "{corrupt-line",
                json.dumps({"branch": "feat/two", "worktree_path": "/tmp/wt-2", "observed": True, "created": True}),
            ]
            paths.runtime_worktrees_path.write_text("\n".join(entries) + "\n", encoding="utf-8")

            listed = _rpc_call(paths, 2, "omh_worktree_list", {"limit": 1})
            self.assertFalse(listed["result"]["isError"])
            payload = listed["result"]["structuredContent"]["payload"]
            self.assertEqual(payload["limit"], 1)
            self.assertEqual(payload["count"], 1)
            self.assertEqual(payload["worktrees"][0]["branch"], "feat/two")
            self.assertEqual(len(payload["errors"]), 1)

            bad = _rpc_call(paths, 3, "omh_worktree_list", {"limit": 0})
            self.assertTrue(bad["result"]["isError"])

    def test_omh_evidence_summary_reports_verified_and_unverified_stages(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = _make_paths(Path(tmp))

            empty = _rpc_call(paths, 1, "omh_evidence_summary", {})
            self.assertFalse(empty["result"]["isError"])
            empty_payload = empty["result"]["structuredContent"]["payload"]
            self.assertEqual(empty_payload["counts"]["runs_inspected"], 0)
            self.assertEqual(empty_payload["runs"], [])
            self.assertEqual(empty_payload["claim_boundary"], EVIDENCE_SUMMARY_CLAIM_BOUNDARY)
            self.assertFalse(empty_payload["state_summary"]["state_present"])

            # Create two local run directories: one with verification + review observed, one unverified
            run_a = paths.runtime_runs_dir / "run-001"
            (run_a / "evidence").mkdir(parents=True, exist_ok=True)
            (run_a / "run.json").write_text(
                json.dumps(
                    {
                        "run_id": "run-001",
                        "skill": "ulw-work",
                        "observation_status": "prepared_not_observed",
                        "updated_at": "2026-12-05T10:00:00Z",
                    }
                ),
                encoding="utf-8",
            )
            (run_a / "wrapper.json").write_text(
                json.dumps({"prompt_dispatched": True, "verification_observed": True}),
                encoding="utf-8",
            )
            (run_a / "review.json").write_text(json.dumps({"observed": True}), encoding="utf-8")
            (run_a / "evidence" / "pytest.txt").write_text("10 passed\n", encoding="utf-8")

            run_b = paths.runtime_runs_dir / "run-002"
            run_b.mkdir(parents=True, exist_ok=True)
            (run_b / "run.json").write_text(
                json.dumps(
                    {
                        "run_id": "run-002",
                        "skill": "plan",
                        "observation_status": "prepared_not_observed",
                        "updated_at": "2026-12-05T11:00:00Z",
                    }
                ),
                encoding="utf-8",
            )

            summary_resp = _rpc_call(paths, 2, "omh_evidence_summary", {"limit": 5})
            self.assertFalse(summary_resp["result"]["isError"])
            payload = summary_resp["result"]["structuredContent"]["payload"]
            self.assertEqual(payload["counts"]["runs_inspected"], 2)
            self.assertEqual(payload["counts"]["runs_with_verification"], 1)
            self.assertEqual(payload["counts"]["runs_without_verification"], 1)
            self.assertEqual(payload["counts"]["verified_stage_counts"]["verification"], 1)
            self.assertEqual(payload["counts"]["verified_stage_counts"]["review"], 1)
            self.assertEqual(payload["counts"]["unverified_stage_counts"]["ci"], 2)

            by_id = {row["run_id"]: row for row in payload["runs"]}
            self.assertIn("verification", by_id["run-001"]["verified_stages"])
            self.assertIn("review", by_id["run-001"]["verified_stages"])
            self.assertIn("ci", by_id["run-001"]["unverified_stages"])
            self.assertEqual(by_id["run-001"]["evidence_files"], ["pytest.txt"])
            self.assertEqual(by_id["run-002"]["verified_stages"], [])
            self.assertIn("verification", by_id["run-002"]["unverified_stages"])

    def test_strict_schema_validation_rejects_unknown_fields_and_invalid_bounds(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = _make_paths(Path(tmp))
            invalid_calls = [
                ("omh_status", {"unknown": 1}),
                ("omh_status", {"limit": 99}),
                ("omh_status", {"preset": "verbose"}),
                ("omh_recommend", {"message": "hi", "limit": 0}),
                ("omh_recommend", {"message": "hi", "extra": True}),
                ("omh_probe", {"include_parity": "yes"}),
                ("omh_dag_status", {"limit": 21}),
                ("omh_dag_status", {"extra": "bad"}),
                ("omh_worktree_list", {"limit": 100}),
                ("omh_evidence_summary", {"limit": -1}),
                ("omh_evidence_summary", "not-an-object"),
                ("omh_memory_recall", {"limit": 0}),
                ("omh_memory_recall", {"limit": 21}),
                ("omh_memory_recall", {"query_intent": "recent"}),
                ("omh_memory_recall", {"include_archived": "yes"}),
                ("omh_memory_recall", {"extra": True}),
                ("omh_memory_read", {"include_history": "yes"}),
                ("omh_memory_read", {"record_id": "mem_a", "block_label": "ops"}),
                ("omh_memory_read", {"extra": 1}),
                ("omh_memory_status", {"extra": 1}),
                ("omh_memory_capture", {}),
                ("omh_memory_capture", {"summary": "   "}),
                ("omh_memory_capture", {"summary": "valid fact", "record_type": "invalid"}),
                ("omh_memory_capture", {"summary": "valid fact", "tags": "not-a-list"}),
                ("omh_memory_capture", {"summary": "valid fact", "tags": [123]}),
                ("omh_memory_capture", {"summary": "valid fact", "extra": 1}),
            ]
            for idx, (tool_name, args) in enumerate(invalid_calls, start=1):
                with self.subTest(tool=tool_name, args=args):
                    resp = _rpc_call(paths, idx, tool_name, args)
                    self.assertTrue(resp["result"]["isError"])
                    self.assertEqual(resp["result"]["structuredContent"]["status"], "tool_error")


class McpInstallCliTests(unittest.TestCase):
    def test_mcp_help_lists_install_subcommand(self) -> None:
        parser = build_parser()
        # Capture help text for `omh mcp --help`
        mcp_action = next(
            action for action in parser._actions if getattr(action, "dest", None) == "command"
        )
        mcp_parser = mcp_action.choices["mcp"]
        help_text = mcp_parser.format_help()
        for subcommand in ("manifest", "config-recipe", "install", "serve", "observe-host", "sessions"):
            self.assertIn(subcommand, help_text)

    def test_mcp_install_cursor_dry_run_and_write_idempotent(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = ["--omh-home", str(root / ".omh"), "--hermes-home", str(root / ".hermes")]
            config_file = root / "cursor" / "mcp.json"

            # Dry run previews without writing
            status, stdout, stderr = run_cli(
                base
                + [
                    "mcp",
                    "install",
                    "--host",
                    "cursor",
                    "--config-path",
                    str(config_file),
                    "--dry-run",
                ]
            )
            self.assertEqual(stderr, "")
            self.assertEqual(status, 0)
            dry = json.loads(stdout)
            self.assertEqual(dry["schema_version"], "omh_mcp_host_config_install/v1")
            self.assertEqual(dry["host"], "cursor")
            self.assertEqual(dry["status"], "dry_run_would_write")
            self.assertTrue(dry["dry_run"])
            self.assertFalse(dry["written"])
            self.assertEqual(dry["tools"], ALL_ALLOWLISTED_TOOLS)
            self.assertFalse(config_file.exists())

            # Actual write
            status, stdout, stderr = run_cli(
                base
                + [
                    "mcp",
                    "install",
                    "--host",
                    "cursor",
                    "--command",
                    "/usr/local/bin/omh",
                    "--config-path",
                    str(config_file),
                    "--scope",
                    "project",
                ]
            )
            self.assertEqual(stderr, "")
            self.assertEqual(status, 0)
            written = json.loads(stdout)
            self.assertEqual(written["status"], "updated")
            self.assertTrue(written["written"])
            self.assertEqual(written["scope"], "project")
            self.assertTrue(config_file.exists())

            saved = json.loads(config_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["mcpServers"]["omh"]["command"], "/usr/local/bin/omh")
            self.assertEqual(saved["mcpServers"]["omh"]["type"], "stdio")
            self.assertEqual(saved["mcpServers"]["omh"]["args"], ["mcp", "serve"])
            self.assertTrue(written["portable"])

            # Second run with matching scope is idempotent
            status, stdout, stderr = run_cli(
                base
                + [
                    "mcp",
                    "install",
                    "--host",
                    "cursor",
                    "--command",
                    "/usr/local/bin/omh",
                    "--config-path",
                    str(config_file),
                    "--scope",
                    "project",
                ]
            )
            self.assertEqual(stderr, "")
            self.assertEqual(status, 0)
            again = json.loads(stdout)
            self.assertEqual(again["status"], "unchanged")
            self.assertFalse(again["written"])

    def test_mcp_install_supports_claude_code_codex_and_opencode(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = ["--omh-home", str(root / ".omh"), "--hermes-home", str(root / ".hermes")]

            # claude-code
            claude_path = root / ".mcp.json"
            status, stdout, stderr = run_cli(
                base + ["mcp", "install", "--host", "claude-code", "--config-path", str(claude_path)]
            )
            self.assertEqual((status, stderr), (0, ""))
            self.assertTrue(json.loads(stdout)["written"])
            self.assertIn("omh", json.loads(claude_path.read_text(encoding="utf-8"))["mcpServers"])

            # codex (TOML with all allowlisted enabled_tools)
            codex_path = root / "config.toml"
            status, stdout, stderr = run_cli(
                base + ["mcp", "install", "--host", "codex", "--config-path", str(codex_path)]
            )
            self.assertEqual((status, stderr), (0, ""))
            self.assertTrue(json.loads(stdout)["written"])
            parsed_toml = tomllib.loads(codex_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed_toml["mcp_servers"]["omh"]["enabled_tools"], ALL_ALLOWLISTED_TOOLS)

            # opencode
            opencode_path = root / "opencode.json"
            status, stdout, stderr = run_cli(
                base + ["mcp", "install", "--host", "opencode", "--config-path", str(opencode_path)]
            )
            self.assertEqual((status, stderr), (0, ""))
            self.assertTrue(json.loads(stdout)["written"])
            opencode_cfg = json.loads(opencode_path.read_text(encoding="utf-8"))
            self.assertEqual(opencode_cfg["mcp"]["omh"]["type"], "local")

    def test_mcp_install_rejects_empty_or_whitespace_command(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = _make_paths(root)
            base = ["--omh-home", str(paths.omh_home), "--hermes-home", str(paths.hermes_home)]
            config_file = root / "cursor" / "mcp.json"

            for bad_cmd in ("", "   ", "\t\n"):
                with self.subTest(command=bad_cmd):
                    status, stdout, stderr = run_cli(
                        base
                        + [
                            "mcp",
                            "install",
                            "--host",
                            "cursor",
                            "--command",
                            bad_cmd,
                            "--config-path",
                            str(config_file),
                        ]
                    )
                    self.assertEqual(status, 2)
                    self.assertEqual(stdout, "")
                    self.assertIn("--command", stderr)
                    self.assertFalse(config_file.exists())

            with self.assertRaises(ValueError):
                install_mcp_host_config(paths, host="cursor", command="   ", config_path=config_file)

    def test_mcp_install_project_scope_defaults_portable_and_supports_flag(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = _make_paths(root)
            base = ["--omh-home", str(paths.omh_home), "--hermes-home", str(paths.hermes_home)]

            # Project scope defaults to portable=True (no absolute home paths embedded)
            claude_project = root / "repo" / ".mcp.json"
            status, stdout, stderr = run_cli(
                base
                + [
                    "mcp",
                    "install",
                    "--host",
                    "claude-code",
                    "--scope",
                    "project",
                    "--config-path",
                    str(claude_project),
                ]
            )
            self.assertEqual((status, stderr), (0, ""))
            claude_payload = json.loads(stdout)
            self.assertTrue(claude_payload["portable"])
            self.assertEqual(claude_payload["server_args"], ["mcp", "serve"])
            claude_text = claude_project.read_text(encoding="utf-8")
            self.assertNotIn(str(paths.omh_home), claude_text)
            self.assertNotIn(str(paths.hermes_home), claude_text)
            self.assertNotIn("--omh-home", claude_text)

            codex_project = root / "repo" / ".codex" / "config.toml"
            status, stdout, stderr = run_cli(
                base
                + [
                    "mcp",
                    "install",
                    "--host",
                    "codex",
                    "--scope",
                    "project",
                    "--config-path",
                    str(codex_project),
                ]
            )
            self.assertEqual((status, stderr), (0, ""))
            codex_payload = json.loads(stdout)
            self.assertTrue(codex_payload["portable"])
            self.assertEqual(codex_payload["server_args"], ["mcp", "serve"])
            codex_text = codex_project.read_text(encoding="utf-8")
            self.assertNotIn(str(paths.omh_home), codex_text)
            self.assertNotIn("--omh-home", codex_text)
            self.assertEqual(tomllib.loads(codex_text)["mcp_servers"]["omh"]["args"], ["mcp", "serve"])

            # User scope with explicit --portable omits absolute homes
            user_portable = root / "user-portable.json"
            status, stdout, stderr = run_cli(
                base
                + [
                    "mcp",
                    "install",
                    "--host",
                    "claude-code",
                    "--scope",
                    "user",
                    "--portable",
                    "--config-path",
                    str(user_portable),
                ]
            )
            self.assertEqual((status, stderr), (0, ""))
            user_portable_payload = json.loads(stdout)
            self.assertTrue(user_portable_payload["portable"])
            self.assertEqual(user_portable_payload["server_args"], ["mcp", "serve"])

            # Project scope with explicit --no-portable opts back into absolute homes
            project_non_portable = root / "project-non-portable.json"
            status, stdout, stderr = run_cli(
                base
                + [
                    "mcp",
                    "install",
                    "--host",
                    "claude-code",
                    "--scope",
                    "project",
                    "--no-portable",
                    "--config-path",
                    str(project_non_portable),
                ]
            )
            self.assertEqual((status, stderr), (0, ""))
            non_portable_payload = json.loads(stdout)
            self.assertFalse(non_portable_payload["portable"])
            self.assertIn("--omh-home", non_portable_payload["server_args"])
            self.assertIn(str(paths.omh_home.resolve()), non_portable_payload["server_args"])

    def test_ensure_codex_toml_server_replaces_quoted_spaced_and_multiline_array_tables(self) -> None:
        cases = (
            (
                "quoted_header",
                (
                    '[mcp_servers.other]\n'
                    'command = "other"\n'
                    '\n'
                    '[mcp_servers."omh"]\n'
                    'command = "old-omh"\n'
                    'args = ["mcp", "serve"]\n'
                    '\n'
                    '[mcp_servers."omh".env]\n'
                    'FOO = "bar"\n'
                ),
            ),
            (
                "spaced_header",
                (
                    '[mcp_servers.other]\n'
                    'command = "other"\n'
                    '\n'
                    '[ mcp_servers . omh ] # existing\n'
                    'command = "old-omh"\n'
                    'args = ["mcp", "serve"]\n'
                ),
            ),
            (
                "multiline_nested_array",
                (
                    '[mcp_servers.omh]\n'
                    'command = "old-omh"\n'
                    'args = ["mcp", "serve"]\n'
                    'matrix = [\n'
                    '  ["FOO", "BAR"],\n'
                    '  ["BAZ", "QUX"],\n'
                    ']\n'
                    '\n'
                    '[mcp_servers.other]\n'
                    'command = "other"\n'
                ),
            ),
        )

        for label, before in cases:
            with self.subTest(case=label):
                after = _ensure_codex_toml_server(
                    before,
                    command="omh",
                    args=["mcp", "serve"],
                    tools=["omh_status"],
                )
                parsed = tomllib.loads(after)
                self.assertEqual(set(parsed["mcp_servers"].keys()), {"omh", "other"})
                self.assertEqual(parsed["mcp_servers"]["omh"]["command"], "omh")
                self.assertEqual(parsed["mcp_servers"]["omh"]["args"], ["mcp", "serve"])
                self.assertEqual(parsed["mcp_servers"]["omh"]["enabled_tools"], ["omh_status"])
                self.assertEqual(parsed["mcp_servers"]["other"]["command"], "other")

    def test_ensure_codex_toml_server_preserves_quoted_omh_prefix_sibling(self) -> None:
        before = (
            '[mcp_servers."omh.extra"]\n'
            'command = "extra-omh"\n'
            '\n'
            '[mcp_servers.omh]\n'
            'command = "old-omh"\n'
            'args = ["mcp", "serve"]\n'
        )
        after = _ensure_codex_toml_server(
            before,
            command="omh",
            args=["mcp", "serve"],
            tools=["omh_status"],
        )
        parsed = tomllib.loads(after)
        self.assertEqual(set(parsed["mcp_servers"].keys()), {"omh", "omh.extra"})
        self.assertEqual(parsed["mcp_servers"]["omh.extra"]["command"], "extra-omh")
        self.assertEqual(parsed["mcp_servers"]["omh"]["command"], "omh")

    def test_ensure_codex_toml_server_ignores_headers_inside_multiline_strings(self) -> None:
        instructions = 'Example:\n"""quoted"""\n[mcp_servers."omh"]\ncommand = "old"\n'
        literal_note = "[mcp_servers.omh]\ncommand = 'still-literal'\n"
        before = (
            '# comment with """ should not start multiline string\n'
            "single_line = 'keep \"\"\" literal'\n"
            'developer_instructions = """\n'
            'Example:\n'
            '\\"\\"\\"quoted\\"\\"\\"\n'
            '[mcp_servers."omh"]\n'
            'command = "old"\n'
            '"""\n'
            "literal_note = '''\n"
            f"{literal_note}"
            "'''\n"
            '\n'
            '[mcp_servers.omh]\n'
            'command = "old-omh"\n'
            'args = ["mcp", "serve"]\n'
            'old_note = """\n'
            '[mcp_servers.fake_boundary]\n'
            '"""\n'
            '\n'
            '[mcp_servers.other]\n'
            'command = "other"\n'
        )
        after = _ensure_codex_toml_server(
            before,
            command="omh",
            args=["mcp", "serve"],
            tools=["omh_status"],
        )
        parsed = tomllib.loads(after)
        self.assertEqual(parsed["single_line"], 'keep """ literal')
        self.assertEqual(parsed["developer_instructions"], instructions)
        self.assertEqual(parsed["literal_note"], literal_note)
        self.assertEqual(set(parsed["mcp_servers"].keys()), {"omh", "other"})
        self.assertEqual(parsed["mcp_servers"]["omh"]["command"], "omh")
        self.assertEqual(parsed["mcp_servers"]["omh"]["args"], ["mcp", "serve"])
        self.assertEqual(parsed["mcp_servers"]["omh"]["enabled_tools"], ["omh_status"])
        self.assertEqual(parsed["mcp_servers"]["other"]["command"], "other")

    def test_ensure_codex_toml_server_replaces_inline_table_and_dotted_key_entries(self) -> None:
        cases = (
            (
                "inline_table_under_mcp_servers",
                (
                    "# keep top comment\n"
                    "[mcp_servers]\n"
                    'omh = { command = "old", args = ["mcp", "serve"] }\n'
                    'other = { command = "other", args = ["serve"] }\n'
                    '"omh.extra" = { command = "extra-omh" }\n'
                ),
                {"omh", "other", "omh.extra"},
            ),
            (
                "dotted_keys_with_multiline_array_under_mcp_servers",
                (
                    "[mcp_servers]\n"
                    "# keep sibling comment\n"
                    'omh.command = "old"\n'
                    "omh.args = [\n"
                    '  "mcp",\n'
                    '  "serve",\n'
                    "]\n"
                    'omh.note = """\n'
                    'line with ] and }\n'
                    '"""\n'
                    'other.command = "other"\n'
                ),
                {"omh", "other"},
            ),
            (
                "top_level_dotted_keys",
                (
                    "# top-level comment\n"
                    'mcp_servers.omh.command = "old"\n'
                    "mcp_servers.omh.args = [\n"
                    '  "mcp",\n'
                    '  "serve",\n'
                    "]\n"
                    'mcp_servers.other.command = "other"\n'
                ),
                {"omh", "other"},
            ),
            (
                "top_level_inline_table",
                (
                    'mcp_servers.omh = { command = "old", args = ["mcp", "serve"] }\n'
                    "\n"
                    "[mcp_servers.other]\n"
                    'command = "other"\n'
                ),
                {"omh", "other"},
            ),
        )

        for label, before, expected_keys in cases:
            with self.subTest(case=label):
                after = _ensure_codex_toml_server(
                    before,
                    command="omh",
                    args=["mcp", "serve"],
                    tools=["omh_status"],
                )
                parsed = tomllib.loads(after)
                self.assertEqual(set(parsed["mcp_servers"].keys()), expected_keys)
                self.assertEqual(parsed["mcp_servers"]["omh"]["command"], "omh")
                self.assertEqual(parsed["mcp_servers"]["omh"]["args"], ["mcp", "serve"])
                self.assertEqual(parsed["mcp_servers"]["omh"]["enabled"], True)
                self.assertEqual(parsed["mcp_servers"]["omh"]["enabled_tools"], ["omh_status"])
                self.assertEqual(parsed["mcp_servers"]["other"]["command"], "other")
                if "omh.extra" in expected_keys:
                    self.assertEqual(parsed["mcp_servers"]["omh.extra"]["command"], "extra-omh")
                if "# keep top comment" in before:
                    self.assertIn("# keep top comment", after)
                if "# keep sibling comment" in before:
                    self.assertIn("# keep sibling comment", after)
                if "# top-level comment" in before:
                    self.assertIn("# top-level comment", after)


if __name__ == "__main__":
    unittest.main()
