"""Tests for deterministic DAG-to-Kanban compilation (DKC-1..DKC-5)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()

from omh.maintenance.drift import budget_metrics
from omh.maintenance.release import PLUGIN_TOOL_SCHEMA_CHAR_LIMIT
from omh.plugin_bundle.omh.tools import BUILTIN_TOOL_NAMES
from omh.plugin_bundle.omh.tools.agent_board_tool import OMH_AGENT_BOARD_SCHEMA
from omh.workflows.agent_board import (
    BODY_MAX_CHARS,
    CLAIM_BOUNDARY,
    LANE_ROLES,
    _REFERENCE,
    compile_dag_plan,
    compile_dag_to_kanban,
    resolve_compiled_actions,
    resolve_node_create_action,
)


class DagToKanbanCompileTests(unittest.TestCase):
    def test_dkc1_diamond_dag_deterministic_topo_and_link_order(self) -> None:
        dag_spec = {
            "dag_id": "auth-flow",
            "nodes": [
                {"node_id": "D", "title": "Verify auth", "depends_on": ["C", "B"]},
                {"node_id": "C", "title": "Build session", "depends_on": ["A"]},
                {"node_id": "B", "title": "Build token", "depends_on": ["A"]},
                {"node_id": "A", "title": "Init schema", "depends_on": []},
            ],
        }
        actions = compile_dag_to_kanban(dag_spec, board="default", profile="hermes")
        creates = [a for a in actions if a["tool_name"] == "kanban_create"]
        links = [a for a in actions if a["tool_name"] == "kanban_link"]

        self.assertEqual(len(actions), 8)
        self.assertEqual([a["tool_name"] for a in actions[:4]], ["kanban_create"] * 4)
        self.assertEqual([a["tool_name"] for a in actions[4:]], ["kanban_link"] * 4)
        self.assertEqual([c["arguments"]["title"] for c in creates], [
            "Init schema", "Build token", "Build session", "Verify auth",
        ])
        self.assertEqual(
            [(link["arguments"]["parent_id"], link["arguments"]["child_id"]) for link in links],
            [("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")],
        )
        for action in actions:
            self.assertEqual(action["arguments"]["board"], "default")

    def test_dkc1_dict_insertion_order_invariance_is_byte_identical(self) -> None:
        spec_a = {
            "dag_id": "auth-flow",
            "nodes": [
                {
                    "node_id": "A",
                    "title": "Init",
                    "depends_on": [],
                    "completion_contract": "local-only",
                    "body": "Done means: schema ready.",
                    "verify_required": True,
                    "verify_commands": [
                        {"check_id": "u1", "tier": "unit", "argv": ["pytest", "-q"], "env_keys": [], "timeout_s": 300},
                    ],
                },
                {"node_id": "B", "title": "Build", "depends_on": ["A"]},
            ],
        }
        spec_b = {
            "nodes": [
                {"depends_on": ["A"], "title": "Build", "node_id": "B"},
                {
                    "verify_commands": [
                        {"timeout_s": 300, "env_keys": [], "argv": ["pytest", "-q"], "tier": "unit", "check_id": "u1"},
                    ],
                    "verify_required": True,
                    "body": "Done means: schema ready.",
                    "completion_contract": "local-only",
                    "depends_on": [],
                    "title": "Init",
                    "node_id": "A",
                },
            ],
            "dag_id": "auth-flow",
        }
        out_a = compile_dag_to_kanban(spec_a, board="default", profile="hermes")
        out_b = compile_dag_to_kanban(spec_b, board="default", profile="hermes")
        self.assertEqual(json.dumps(out_a), json.dumps(out_b))

    def test_dkc1_zero_new_plugin_tools_and_schema_budget_preserved(self) -> None:
        self.assertEqual(OMH_AGENT_BOARD_SCHEMA["name"], "omh_agent_board")
        self.assertNotIn("omh_dag_compile", BUILTIN_TOOL_NAMES)
        self.assertNotIn("omh_kanban_verify", BUILTIN_TOOL_NAMES)
        schema_metric = next(m for m in budget_metrics() if m.name == "plugin_tool_schema_chars")
        self.assertLessEqual(schema_metric.live(), PLUGIN_TOOL_SCHEMA_CHAR_LIMIT)

    def test_dkc2_cycles_and_self_loops_fail_closed(self) -> None:
        cycle_specs = [
            {
                "dag_id": "self-loop",
                "nodes": [{"node_id": "A", "title": "Self", "depends_on": ["A"]}],
            },
            {
                "dag_id": "two-cycle",
                "nodes": [
                    {"node_id": "A", "title": "A", "depends_on": ["B"]},
                    {"node_id": "B", "title": "B", "depends_on": ["A"]},
                ],
            },
            {
                "dag_id": "three-cycle",
                "nodes": [
                    {"node_id": "A", "title": "A", "depends_on": ["C"]},
                    {"node_id": "B", "title": "B", "depends_on": ["A"]},
                    {"node_id": "C", "title": "C", "depends_on": ["B"]},
                ],
            },
        ]
        for spec in cycle_specs:
            with self.subTest(dag_id=spec["dag_id"]), self.assertRaises(ValueError) as caught:
                _ = compile_dag_to_kanban(spec, board="default", profile="hermes")
            self.assertEqual(str(caught.exception), "dag_cycle_detected")

    def test_dkc2_unknown_parent_duplicate_node_empty_and_bounds(self) -> None:
        with self.assertRaises(ValueError) as caught:
            _ = compile_dag_to_kanban(
                {"dag_id": "d1", "nodes": [{"node_id": "B", "title": "B", "depends_on": ["missing_node"]}]},
                board="default",
                profile="hermes",
            )
        self.assertIn("missing_node", str(caught.exception))

        with self.assertRaises(ValueError) as caught:
            _ = compile_dag_to_kanban(
                {
                    "dag_id": "d2",
                    "nodes": [
                        {"node_id": "dup_1", "title": "First"},
                        {"node_id": "dup_1", "title": "Second"},
                    ],
                },
                board="default",
                profile="hermes",
            )
        self.assertIn("dup_1", str(caught.exception))

        with self.assertRaises(ValueError) as caught:
            _ = compile_dag_to_kanban({"dag_id": "d3", "nodes": []}, board="default", profile="hermes")
        self.assertEqual(str(caught.exception), "empty_nodes")

        # Body > BODY_MAX_CHARS (16_000)
        with self.assertRaises(ValueError) as caught:
            _ = compile_dag_to_kanban(
                {"dag_id": "d4", "nodes": [{"node_id": "A", "title": "A", "body": "x" * (BODY_MAX_CHARS + 1)}]},
                board="default",
                profile="hermes",
            )
        self.assertEqual(str(caught.exception), "body_limit_exceeded")

        # Exact BODY_MAX_CHARS succeeds
        ok = compile_dag_to_kanban(
            {"dag_id": "d4", "nodes": [{"node_id": "A", "title": "A", "body": "x" * BODY_MAX_CHARS}]},
            board="default",
            profile="hermes",
        )
        self.assertEqual(len(ok), 1)

        # Invalid _REFERENCE and _INTEGER_BOUNDS
        for bad_spec, expected in [
            ({"dag_id": "bad id!", "nodes": [{"node_id": "A", "title": "A"}]}, "invalid_reference"),
            ({"dag_id": "d5", "nodes": [{"node_id": "bad id!", "title": "A"}]}, "invalid_reference"),
            ({"dag_id": "d5", "nodes": [{"node_id": "A", "title": "A", "priority": 101}]}, "invalid_integer"),
            ({"dag_id": "d5", "nodes": [{"node_id": "A", "title": "A", "max_runtime_seconds": 59}]}, "invalid_integer"),
            ({"dag_id": "d5", "nodes": [{"node_id": "A", "title": "A", "goal_max_turns": 101}]}, "invalid_integer"),
        ]:
            with self.subTest(expected=expected, spec=bad_spec), self.assertRaises(ValueError) as caught:
                _ = compile_dag_to_kanban(bad_spec, board="default", profile="hermes")
            self.assertEqual(str(caught.exception), expected)

    def test_dkc3_idempotency_key_replay_stability_and_spec_invalidation(self) -> None:
        base_spec = {
            "dag_id": "auth-flow",
            "nodes": [
                {
                    "node_id": "A",
                    "title": "Build auth",
                    "verify_commands": [{"check_id": "u1", "tier": "unit", "argv": ["pytest", "-q"]}],
                },
                {"node_id": "B", "title": "Verify auth", "depends_on": ["A"]},
            ],
        }
        first = compile_dag_to_kanban(base_spec, board="default", profile="hermes")
        replay = compile_dag_to_kanban(base_spec, board="default", profile="hermes")
        self.assertEqual(first, replay)

        key_a1 = first[0]["arguments"]["idempotency_key"]
        key_b1 = first[1]["arguments"]["idempotency_key"]
        self.assertIsInstance(key_a1, str)
        self.assertRegex(str(key_a1), _REFERENCE)
        self.assertRegex(str(key_b1), _REFERENCE)
        self.assertNotEqual(key_a1, key_b1)

        # Modify node A's verify_commands -> A's idempotency_key changes, B's stays identical
        modified_cmd = {
            "dag_id": "auth-flow",
            "nodes": [
                {
                    "node_id": "A",
                    "title": "Build auth",
                    "verify_commands": [{"check_id": "u1", "tier": "unit", "argv": ["pytest", "-v"]}],
                },
                {"node_id": "B", "title": "Verify auth", "depends_on": ["A"]},
            ],
        }
        second = compile_dag_to_kanban(modified_cmd, board="default", profile="hermes")
        self.assertNotEqual(second[0]["arguments"]["idempotency_key"], key_a1)
        self.assertEqual(second[1]["arguments"]["idempotency_key"], key_b1)

        # Modify node A's title -> A's idempotency_key changes
        modified_title = {
            "dag_id": "auth-flow",
            "nodes": [
                {
                    "node_id": "A",
                    "title": "Build auth v2",
                    "verify_commands": [{"check_id": "u1", "tier": "unit", "argv": ["pytest", "-q"]}],
                },
                {"node_id": "B", "title": "Verify auth", "depends_on": ["A"]},
            ],
        }
        third = compile_dag_to_kanban(modified_title, board="default", profile="hermes")
        self.assertNotEqual(third[0]["arguments"]["idempotency_key"], key_a1)

        # Long dag_id + node_id still conforms to _REFERENCE (<= 128 chars)
        long_spec = {
            "dag_id": "d" * 80,
            "nodes": [{"node_id": "n" * 80, "title": "Long"}],
        }
        long_out = compile_dag_to_kanban(long_spec, board="default", profile="hermes")
        long_key = str(long_out[0]["arguments"]["idempotency_key"])
        self.assertLessEqual(len(long_key), 128)
        self.assertRegex(long_key, _REFERENCE)

    def test_dkc4_lane_role_expansion_parent_enforcement_and_stripping(self) -> None:
        # Parentless verifier / reviewer rejected fail-closed
        for role, expected_err in [
            ("verifier", "verifier_requires_parents"),
            ("reviewer", "reviewer_requires_parents"),
        ]:
            with self.subTest(role=role), self.assertRaises(ValueError) as caught:
                _ = compile_dag_to_kanban(
                    {"dag_id": "d-role", "nodes": [{"node_id": "R1", "title": "Check", "lane_role": role}]},
                    board="default",
                    profile="hermes",
                )
            self.assertEqual(str(caught.exception), expected_err)

        # Skills mismatch rejected
        with self.assertRaises(ValueError) as caught:
            _ = compile_dag_to_kanban(
                {
                    "dag_id": "d-mismatch",
                    "nodes": [{"node_id": "B1", "title": "Build", "lane_role": "builder", "skills": ["other"]}],
                },
                board="default",
                profile="hermes",
            )
        self.assertEqual(str(caught.exception), "lane_role_skills_mismatch")

        # All 5 roles expand defaults and strip lane_role
        nodes: list[dict[str, object]] = [{"node_id": "root", "title": "Root", "lane_role": "builder"}]
        for role in LANE_ROLES:
            if role == "builder":
                continue
            node: dict[str, object] = {"node_id": f"n_{role}", "title": f"Role {role}", "lane_role": role}
            if LANE_ROLES[role]["requires_parents"]:
                node["depends_on"] = ["root"]
            nodes.append(node)

        actions = compile_dag_to_kanban({"dag_id": "all-roles", "nodes": nodes}, board="default", profile="hermes")
        by_title = {a["arguments"]["title"]: a["arguments"] for a in actions if a["tool_name"] == "kanban_create"}
        for role, contract in LANE_ROLES.items():
            title = "Root" if role == "builder" else f"Role {role}"
            args = by_title[title]
            self.assertNotIn("lane_role", args)
            self.assertEqual(args["skills"], [contract["skill"]])
            if contract["workspace_kind"] is not None:
                self.assertEqual(args["workspace_kind"], contract["workspace_kind"])
            else:
                self.assertNotIn("workspace_kind", args)

    def test_dkc5_acceptance_contract_and_verify_spec_propagation(self) -> None:
        verify_cmds = [
            {
                "check_id": "unit_tests",
                "tier": "unit",
                "argv": ["pytest", "-q"],
                "env_keys": [],
                "timeout_s": 300,
            },
            {
                "check_id": "ui_smoke",
                "tier": "ui_preview",
                "argv": ["npx", "playwright", "test"],
                "env_keys": ["CI"],
                "timeout_s": 600,
                "claim_scope": "checkout",
            },
        ]
        spec = {
            "dag_id": "verify-prop",
            "nodes": [
                {
                    "node_id": "N1",
                    "title": "Implement feature",
                    "completion_contract": "local-only",
                    "body": "Done means: unit tests pass.",
                    "verify_required": True,
                    "verify_commands": verify_cmds,
                },
            ],
        }
        plan = compile_dag_plan(spec, board="default", profile="hermes")
        actions = plan["actions"]
        assert isinstance(actions, list)
        self.assertEqual(len(actions), 1)
        args = actions[0]["arguments"]
        self.assertEqual(args["completion_contract"], "local-only")
        self.assertEqual(args["body"], "Done means: unit tests pass.")
        # Stock Hermes kanban_create rejects custom verification parameters;
        # OMH keeps them in node_bindings and registers them in its own ledger.
        self.assertNotIn("verify_required", args)
        self.assertNotIn("verify_commands", args)
        bindings = plan["node_bindings"]
        assert isinstance(bindings, dict)
        binding = bindings["N1"]
        self.assertIs(binding["verify_required"], True)
        self.assertEqual(len(binding["verify_commands"]), 2)
        self.assertEqual(binding["verify_commands"][0]["check_id"], "unit_tests")
        self.assertEqual(binding["verify_commands"][1]["tier"], "ui_preview")
        self.assertEqual(binding["verify_commands"][1]["claim_scope"], "checkout")

        # Invalid verify_commands fail closed
        for bad_cmd, expected in [
            ({"check_id": "c1", "tier": "unknown", "argv": ["pytest"]}, "invalid_verify_tier"),
            ({"check_id": "c1", "tier": "unit", "argv": []}, "invalid_verify_argv"),
            ({"check_id": "c1", "tier": "unit", "argv": ["pytest"], "env_keys": ["SECRET=123"]}, "invalid_env_key"),
            ({"check_id": "c1", "tier": "unit", "argv": ["pytest"], "timeout_s": 0}, "invalid_integer"),
        ]:
            with self.subTest(expected=expected), self.assertRaises(ValueError) as caught:
                _ = compile_dag_to_kanban(
                    {"dag_id": "bad-v", "nodes": [{"node_id": "N1", "title": "T", "verify_commands": [bad_cmd]}]},
                    board="default",
                    profile="hermes",
                )
            self.assertEqual(str(caught.exception), expected)

    def test_initial_status_and_triage_alignment_with_hermes(self) -> None:
        for valid_status in ("running", "blocked"):
            actions = compile_dag_to_kanban(
                {
                    "dag_id": "hermes-status",
                    "nodes": [{"node_id": "A", "title": "A", "initial_status": valid_status, "triage": True}],
                },
                board="default",
                profile="hermes",
            )
            self.assertEqual(actions[0]["arguments"]["initial_status"], valid_status)
            self.assertIs(actions[0]["arguments"]["triage"], True)

        for rejected_status in ("todo", "triage", "ready", "done"):
            with self.subTest(initial_status=rejected_status), self.assertRaises(ValueError) as caught:
                _ = compile_dag_to_kanban(
                    {"dag_id": "bad-status", "nodes": [{"node_id": "A", "title": "A", "initial_status": rejected_status}]},
                    board="default",
                    profile="hermes",
                )
            self.assertEqual(str(caught.exception), "invalid_initial_status")

        for bad_triage in ("yes", 1, None):
            with self.subTest(triage=bad_triage), self.assertRaises(ValueError) as caught:
                _ = compile_dag_to_kanban(
                    {"dag_id": "bad-triage", "nodes": [{"node_id": "A", "title": "A", "triage": bad_triage}]},
                    board="default",
                    profile="hermes",
                )
            self.assertEqual(str(caught.exception), "invalid_boolean")

    def test_compile_dag_plan_and_resolve_helpers(self) -> None:
        spec = {
            "dag_id": "plan-flow",
            "nodes": [
                {"node_id": "C", "title": "Verify", "depends_on": ["B", "A"]},
                {"node_id": "B", "title": "Build", "depends_on": ["A"]},
                {"node_id": "A", "title": "Init", "depends_on": []},
            ],
        }
        plan = compile_dag_plan(spec, board="default", profile="hermes")
        self.assertEqual(plan["dag_id"], "plan-flow")
        self.assertEqual(plan["board"], "default")
        self.assertEqual(plan["profile"], "hermes")
        self.assertEqual(plan["topo_order"], ["A", "B", "C"])
        self.assertEqual(plan["claim_boundary"], CLAIM_BOUNDARY)
        self.assertEqual(plan["actions"], compile_dag_to_kanban(spec, board="default", profile="hermes"))

        bindings = plan["node_bindings"]
        assert isinstance(bindings, dict)
        self.assertEqual(bindings["A"]["depends_on"], [])
        self.assertEqual(bindings["A"]["create_index"], 0)
        self.assertEqual(bindings["B"]["depends_on"], ["A"])
        self.assertEqual(bindings["B"]["create_index"], 1)
        self.assertEqual(bindings["C"]["depends_on"], ["A", "B"])
        self.assertEqual(bindings["C"]["create_index"], 2)

        created_ids = {"A": "t_aaa00001", "B": "t_bbb00002", "C": "t_ccc00003"}
        root_create = resolve_node_create_action(plan, "A", {})
        self.assertNotIn("parents", root_create["arguments"])
        child_create = resolve_node_create_action(plan, "C", {"A": "t_aaa00001", "B": "t_bbb00002"})
        self.assertEqual(child_create["arguments"]["parents"], ["t_aaa00001", "t_bbb00002"])

        with self.assertRaises(ValueError) as missing_parent:
            _ = resolve_node_create_action(plan, "C", {"A": "t_aaa00001"})
        self.assertEqual(str(missing_parent.exception), "unresolved_node_id:B")

        with self.assertRaises(ValueError) as missing_node:
            _ = resolve_node_create_action(plan, "UNKNOWN", created_ids)
        self.assertEqual(str(missing_node.exception), "unresolved_node_id:UNKNOWN")

        resolved = resolve_compiled_actions(plan["actions"], created_ids)  # type: ignore[arg-type]
        links = [a for a in resolved if a["tool_name"] == "kanban_link"]
        self.assertEqual(
            [(link["arguments"]["parent_id"], link["arguments"]["child_id"]) for link in links],
            [("t_aaa00001", "t_bbb00002"), ("t_aaa00001", "t_ccc00003"), ("t_bbb00002", "t_ccc00003")],
        )

        with self.assertRaises(ValueError) as unresolved_link:
            _ = resolve_compiled_actions(plan["actions"], {"A": "t_aaa00001", "B": "t_bbb00002"})  # type: ignore[arg-type]
        self.assertEqual(str(unresolved_link.exception), "unresolved_node_id:C")

    def test_omh_coding_compile_dag_cli(self) -> None:
        spec = {
            "dag_id": "cli-flow",
            "nodes": [
                {"node_id": "A", "title": "Root"},
                {"node_id": "B", "title": "Child", "depends_on": ["A"]},
            ],
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec_path = root / "dag.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            base = ["--omh-home", str(root / ".omh"), "--hermes-home", str(root / ".hermes")]

            status, stdout, stderr = run_cli(
                base + ["coding", "compile-dag", "--spec", str(spec_path), "--board", "default", "--profile", "hermes", "--json"],
                output_json=False,
            )
            self.assertEqual(status, 0, stderr)
            payload = json.loads(stdout)
            self.assertEqual(payload["dag_id"], "cli-flow")
            self.assertEqual(payload["topo_order"], ["A", "B"])
            self.assertEqual(payload["claim_boundary"], CLAIM_BOUNDARY)

            status_stdin, stdout_stdin, stderr_stdin = run_cli(
                base + ["coding", "compile-dag", "--spec", "-", "--board", "default", "--profile", "hermes"],
                output_json=False,
                stdin_text=json.dumps(spec),
            )
            self.assertEqual(status_stdin, 0, stderr_stdin)
            self.assertIn("DAG: cli-flow", stdout_stdin)
            self.assertIn(CLAIM_BOUNDARY, stdout_stdin)

            bad_spec = {"dag_id": "bad", "nodes": [{"node_id": "A", "title": "Self", "depends_on": ["A"]}]}
            status_err, _, stderr_err = run_cli(
                base + ["coding", "compile-dag", "--spec", "-", "--board", "default", "--profile", "hermes"],
                output_json=False,
                stdin_text=json.dumps(bad_spec),
            )
            self.assertNotEqual(status_err, 0)
            self.assertIn("dag_cycle_detected", stderr_err)


if __name__ == "__main__":
    unittest.main()
