"""Standing default coding owner for dag-ulw build nodes (#3289).

The person can opt into a standing default coding owner via
``omh capability-policy default-build-owner <owner|off>``. When enabled,
``omh_dag define`` exports coding nodes (build with write_scope) to that
owner even when the request did not name it, while baseline/verify/review
nodes stay on ``delegate_task`` and per-request naming always wins.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from test_dag_tool import PARENT, call, child_ended, child_started, choose, handoff, homes, node, slots_table
from test_plugin_dag_owner_executors import DEVIN, owned, write_executors

from omh.capabilities.toggles import (
    DEFAULT_BUILD_OWNER_POLICY_SCHEMA_VERSION,
    build_default_build_owner_policy,
    default_build_owner_id,
    read_default_build_owner_policy,
    write_default_build_owner_policy,
)
from omh.cli import main as cli_main
from omh.commands import pr_delivery as pr_delivery_cli
from omh.paths import resolve_paths
from omh.plugin_bundle.omh import dag_run
from omh.plugin_bundle.omh import pr_delivery_gate as gate
from omh.plugin_bundle.omh.capability_off import default_build_owner
from omh.plugin_bundle.omh.hooks import session_attendance
from omh.plugin_bundle.omh.hooks.tool_hooks import pre_tool_call
from omh.plugin_bundle.omh.tools import dag_tool


def _person_shell(extra: dict[str, str] | None = None):
    """The environment of a person's own shell: no marker Hermes leaves in its children."""
    env = {key: value for key, value in os.environ.items() if not pr_delivery_cli.hermes_marker({key: value})}
    env.update(extra or {})
    return mock.patch.dict(os.environ, env, clear=True)


def _run_cli(home_omh: Path, home_hermes: Path, *argv: str, typed_yes: bool = True,
             env: dict[str, str] | None = None) -> tuple[int, str]:
    # Naming an owner asks for a yes on the controlling terminal; the test stands in for the person typing it.
    buf = io.StringIO()
    with _person_shell(env), mock.patch.object(pr_delivery_cli, "confirm_on_terminal", return_value=typed_yes), \
            redirect_stdout(buf):
        code = cli_main(["--omh-home", str(home_omh), "--hermes-home", str(home_hermes), *argv])
    return code, buf.getvalue()


class DefaultBuildOwnerPolicyStoreTests(unittest.TestCase):
    def test_absent_and_malformed_policy_read_as_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = resolve_paths(root / ".omh", root / ".hermes")
            paths.setup_profile_path.parent.mkdir(parents=True, exist_ok=True)
            self.assertEqual(default_build_owner_id(read_default_build_owner_policy(paths)), "")
            self.assertEqual(default_build_owner(paths.omh_home), "")

            paths.setup_profile_path.write_text(
                json.dumps({"default_build_owner_policy": "devin"}),
                encoding="utf-8",
            )
            self.assertEqual(default_build_owner_id(read_default_build_owner_policy(paths)), "")
            self.assertEqual(default_build_owner(paths.omh_home), "")

    def test_persisted_policy_uses_only_scalars_and_roundtrips(self) -> None:
        policy = build_default_build_owner_policy("devin")
        self.assertEqual(policy["schema_version"], DEFAULT_BUILD_OWNER_POLICY_SCHEMA_VERSION)
        for key, value in policy.items():
            with self.subTest(key=key):
                self.assertIsInstance(value, str)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = resolve_paths(root / ".omh", root / ".hermes")
            paths.setup_profile_path.parent.mkdir(parents=True, exist_ok=True)
            write_default_build_owner_policy(paths, "devin")
            self.assertEqual(default_build_owner_id(read_default_build_owner_policy(paths)), "devin")
            self.assertEqual(default_build_owner(paths.omh_home), "devin")

            write_default_build_owner_policy(paths, "")
            self.assertEqual(default_build_owner_id(read_default_build_owner_policy(paths)), "")
            self.assertEqual(default_build_owner(paths.omh_home), "")


class DefaultBuildOwnerCliTests(unittest.TestCase):
    def test_cli_sets_reports_and_clears_configured_owner(self) -> None:
        with homes() as home:
            write_executors(home, "schema_version = 1\n" + DEVIN)

            code, out = _run_cli(home.omh, home.hermes, "capability-policy", "default-build-owner", "devin", "--json")
            self.assertEqual(code, 0, out)
            payload = json.loads(out)
            self.assertEqual(payload["owner_after"], "devin")
            self.assertFalse(payload["already_in_state"])
            self.assertEqual(default_build_owner(home.omh), "devin")

            code, status_out = _run_cli(home.omh, home.hermes, "capability-policy", "status", "--json")
            self.assertEqual(code, 0, status_out)
            status_payload = json.loads(status_out)
            self.assertEqual(status_payload["default_build_owner"], "devin")
            self.assertEqual(
                status_payload["default_build_owner_policy"]["schema_version"],
                DEFAULT_BUILD_OWNER_POLICY_SCHEMA_VERSION,
            )

            code, dry_out = _run_cli(
                home.omh, home.hermes, "capability-policy", "default-build-owner", "off", "--dry-run", "--json"
            )
            self.assertEqual(code, 0, dry_out)
            self.assertTrue(json.loads(dry_out)["dry_run"])
            self.assertEqual(default_build_owner(home.omh), "devin")

            code, off_out = _run_cli(home.omh, home.hermes, "capability-policy", "default-build-owner", "off", "--json")
            self.assertEqual(code, 0, off_out)
            self.assertEqual(json.loads(off_out)["owner_after"], "")
            self.assertEqual(default_build_owner(home.omh), "")

    def test_cli_refuses_unknown_unconfigured_owner(self) -> None:
        with homes() as home:
            code, out = _run_cli(home.omh, home.hermes, "capability-policy", "default-build-owner", "devin")
            self.assertEqual(code, 2, out)
            self.assertIn("devin", out)
            self.assertEqual(default_build_owner(home.omh), "")

    def test_cli_accepts_builtin_owner(self) -> None:
        with homes() as home:
            code, out = _run_cli(home.omh, home.hermes, "capability-policy", "default-build-owner", "codex", "--json")
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(out)["owner_after"], "codex")
            self.assertEqual(default_build_owner(home.omh), "codex")


class OnlyThePersonSetsTheOwnerTests(unittest.TestCase):
    """Like `pr-delivery on/off`: the bot can neither set nor clear the standing owner (#3532 review)."""

    def test_a_change_refuses_inside_a_hermes_session_and_writes_nothing(self) -> None:
        with homes() as home:
            write_default_build_owner_policy(resolve_paths(home.omh, home.hermes), "claude-code")
            for marker in ("HERMES_SESSION_ID", "HERMES_AGENT", "HERMES_CRON_SESSION"):
                for target in ("codex", "off"):
                    with self.subTest(marker=marker, target=target):
                        code, out = _run_cli(home.omh, home.hermes, "capability-policy", "default-build-owner",
                                             target, "--json", env={marker: "1"})
                        self.assertEqual(code, 2, out)
                        self.assertEqual(json.loads(out)["reason"], "inside_hermes_session")
                        self.assertEqual(default_build_owner(home.omh), "claude-code")
            # A dry run writes nothing, so the bot may still preview a change.
            code, out = _run_cli(home.omh, home.hermes, "capability-policy", "default-build-owner", "codex",
                                 "--dry-run", "--json", env={"HERMES_SESSION_ID": "s-1"})
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(out)["owner_after"], "codex")
            self.assertEqual(default_build_owner(home.omh), "claude-code")

    def test_naming_an_owner_needs_a_yes_typed_at_the_terminal(self) -> None:
        with homes() as home:
            code, out = _run_cli(home.omh, home.hermes, "capability-policy", "default-build-owner", "codex",
                                 typed_yes=False)
            self.assertEqual(code, 2, out)
            self.assertEqual(default_build_owner(home.omh), "")
            write_default_build_owner_policy(resolve_paths(home.omh, home.hermes), "codex")
            # Turning it off spends nothing, so it needs no yes.
            code, out = _run_cli(home.omh, home.hermes, "capability-policy", "default-build-owner", "off",
                                 typed_yes=False)
            self.assertEqual(code, 0, out)
            self.assertEqual(default_build_owner(home.omh), "")

    def test_the_gate_refuses_every_tool_call_that_would_change_it(self) -> None:
        refused = (
            ("terminal", {"command": "omh capability-policy default-build-owner codex"}),
            ("terminal", {"command": "env -u HERMES_SESSION_ID omh capability-policy default-build-owner off"}),
            ("terminal", {"command": "uv run python -m omh.cli capability-policy default-build-owner devin"}),
            ("terminal", {"command": "sh -c 'omh capability-policy default-build-owner codex'"}),
            ("terminal", {"command": "omh capability-policy default-build-own''er codex"}),
            ("terminal", {"command": "jq '.default_build_owner_policy.owner=\"codex\"' ~/.omh/setup-profile.json"}),
            ("process", {"action": "submit", "session_id": "p1",
                         "data": "omh capability-policy default-build-owner codex"}),
            ("execute_code", {"code": "subprocess.run(['omh', 'capability-policy', 'default-build-owner', 'x'])"}),
            ("execute_code", {"code": "from omh.capabilities.toggles import write_default_build_owner_policy"}),
            ("write_file", {"path": "/h/.omh/setup-profile.json",
                            "content": '{"default_build_owner_policy": {"owner": "codex"}}'}),
            ("patch", {"path": "/h/.omh/setup-profile.json", "old_string": '"owner": ""',
                       "new_string": '"default_build_owner_policy": {"owner": "codex"}'}),
            ("patch", {"patch": '*** Begin Patch\n*** Update File: /h/.omh/setup-profile.json\n@@\n-"owner": ""\n+"default_build_owner_policy": {"owner": "codex"}\n*** End Patch\n'}),
        )
        for tool, args in refused:
            with self.subTest(tool=tool, args=args):
                directive = gate.default_build_owner_change_directive(tool_name=tool, tool_input=args)
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")
                self.assertIn("Only the person", directive["message"])
        allowed = (
            ("terminal", {"command": "omh capability-policy status --json"}),
            ("terminal", {"command": "omh capability-policy default-build-owner codex --dry-run --json"}),
            ("terminal", {"command": "grep -rn default_build_owner src"}),
            ("terminal", {"command": "uv run python -m unittest tests/test_dag_default_build_owner.py"}),
            ("write_file", {"path": "/h/.omh/setup-profile.json", "content": '{"capability_policy": {}}'}),
            ("write_file", {"path": "/repo/src/dag.py", "content": "default_build_owner = 1"}),
        )
        for tool, args in allowed:
            with self.subTest(tool=tool, args=args):
                self.assertIsNone(gate.default_build_owner_change_directive(tool_name=tool, tool_input=args))

    def test_the_tool_hook_refuses_the_command_in_an_attended_session(self) -> None:
        # Through the real `pre_tool_call`, as Hermes calls it: the refusal holds in every session, a person's chat too.
        session = "20261211_101010_abc123"
        session_attendance.note_session_platform(session, "cli")
        self.addCleanup(session_attendance.reset_session_attendance)
        with homes() as home:
            directive = pre_tool_call(
                tool_name="terminal", args={"command": "omh capability-policy default-build-owner codex"},
                session_id=session, task_id=session, turn_id="turn-1", omh_home=str(home.omh),
                hermes_home=str(home.hermes))
            self.assertIsNotNone(directive)
            self.assertEqual(directive["action"], "block")
            self.assertIn("default dag-ulw build owner", directive["message"])


class DagStandingDefaultBuildOwnerTests(unittest.TestCase):
    @mock.patch("omh.plugin_bundle.omh.user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED", True)
    def test_policy_on_exports_explicitly_owned_build_node_without_request_naming(self) -> None:
        with homes() as home:
            slots_table(home)
            write_executors(home, "schema_version = 1\n" + DEVIN)
            write_default_build_owner_policy(resolve_paths(home.omh, home.hermes), "devin")

            defined = call(
                action="define",
                run="feat",
                nodes=[
                    owned("n1", "devin", scope=("src/app.py",)),
                    node("v1", role="verify", depends_on=("n1",)),
                    node("r1", role="review", depends_on=("v1",)),
                ],
            )
            self.assertEqual(defined.get("status"), "ok", defined)
            self.assertEqual(defined.get("calls"), [], defined)
            self.assertEqual([e["owner"] for e in defined.get("exports", [])], ["devin"])
            self.assertEqual(defined["exports"][0]["nodes"], ["n1"])
            self.assertIn("devin", defined.get("say", ""))
            self.assertNotIn("did not name", defined.get("say", ""))

            exported = call(action="export", run="feat", owner="devin")
            self.assertEqual(exported.get("status"), "ok", exported)
            self.assertIn("n1", json.dumps(exported))

    @mock.patch("omh.plugin_bundle.omh.user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED", True)
    def test_policy_on_defaults_unowned_build_nodes_and_keeps_verify_review_native(self) -> None:
        with homes() as home:
            slots_table(home)
            write_executors(home, "schema_version = 1\n" + DEVIN)
            write_default_build_owner_policy(resolve_paths(home.omh, home.hermes), "devin")

            nodes = [
                node("b1", role="baseline"),
                node("n1", scope=("src/app.py",), depends_on=("b1",)),
                node("v1", role="verify", depends_on=("n1",)),
                node("r1", role="review", depends_on=("v1",)),
            ]
            defined = call(action="define", run="feat", nodes=nodes)
            self.assertEqual(defined.get("status"), "ok", defined)
            # Baseline node runs on delegate_task, not devin.
            self.assertEqual([n for c in defined.get("calls", []) for n in c["nodes"]], ["b1"])
            self.assertEqual(defined.get("exports"), [])

            # Re-defining with the same args is still idempotent.
            reused = call(action="define", run="feat", nodes=nodes)
            self.assertEqual(reused.get("status"), "ok", reused)
            self.assertTrue(reused.get("reused"), reused)

            child_started(home, "feat", "b1")
            child_ended(home, "b1")
            handoff(home, "feat", "b1")
            settled_b1 = call(action="settle", run="feat", node="b1", outcome="accepted")
            self.assertEqual(settled_b1.get("calls"), [], settled_b1)
            self.assertEqual([e["owner"] for e in settled_b1.get("exports", [])], ["devin"])
            self.assertEqual(settled_b1["exports"][0]["nodes"], ["n1"])
            self.assertIn("devin", settled_b1.get("say", ""))

            exported = call(action="export", run="feat", owner="devin")
            self.assertEqual(exported.get("status"), "ok", exported)
            handoff(home, "feat", "n1")
            settled_n1 = call(action="settle", run="feat", node="n1", outcome="accepted")
            # Verify node runs on delegate_task.
            self.assertEqual([n for c in settled_n1.get("calls", []) for n in c["nodes"]], ["v1"])
            self.assertEqual(settled_n1.get("exports"), [])

    @mock.patch("omh.plugin_bundle.omh.user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED", True)
    def test_per_request_naming_wins_over_standing_default(self) -> None:
        with homes() as home:
            slots_table(home)
            write_executors(home, "schema_version = 1\n" + DEVIN)
            write_default_build_owner_policy(resolve_paths(home.omh, home.hermes), "devin")
            choose(home, "codex")

            defined = call(
                action="define",
                run="feat",
                nodes=[
                    owned("api", "codex", scope=("api.py",)),
                    node("other", scope=("other.py",)),
                ],
            )
            self.assertEqual(defined.get("status"), "ok", defined)
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            self.assertEqual(stored["owners"], ["codex"])
            self.assertNotIn("default_build_owner", stored)
            self.assertEqual([e["owner"] for e in defined.get("exports", [])], ["codex"])
            self.assertEqual(defined["exports"][0]["nodes"], ["api"])
            self.assertEqual([n for c in defined.get("calls", []) for n in c["nodes"]], ["other"])

    @mock.patch("omh.plugin_bundle.omh.user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED", True)
    def test_policy_on_does_not_override_explicit_different_owner_or_local_node(self) -> None:
        with homes() as home:
            slots_table(home)
            write_executors(home, "schema_version = 1\n" + DEVIN)
            write_default_build_owner_policy(resolve_paths(home.omh, home.hermes), "devin")

            defined = call(
                action="define",
                run="feat",
                nodes=[
                    owned("explicit-codex", "codex", scope=("a.py",)),
                    {**node("local-only", scope=("b.py",)), "local": True},
                    node("defaulted", scope=("c.py",)),
                ],
            )
            self.assertEqual(defined.get("status"), "ok", defined)
            self.assertEqual([e["owner"] for e in defined.get("exports", [])], ["devin"])
            self.assertEqual(defined["exports"][0]["nodes"], ["defaulted"])
            native_ids = {n for c in defined.get("calls", []) for n in c["nodes"]}
            self.assertIn("explicit-codex", native_ids)
            stored = dag_run.read_run(dag_run.record_path(home.omh, PARENT, "feat"))
            stored_by_id = {n["id"]: n for n in stored["nodes"]}
            self.assertNotIn("owner", stored_by_id["local-only"])
            self.assertEqual(stored_by_id["explicit-codex"]["owner"], "codex")
            self.assertEqual(stored_by_id["defaulted"]["owner"], "devin")

    @mock.patch("omh.plugin_bundle.omh.user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED", True)
    def test_policy_off_restores_request_only_behavior(self) -> None:
        with homes() as home:
            slots_table(home)
            write_executors(home, "schema_version = 1\n" + DEVIN)
            paths = resolve_paths(home.omh, home.hermes)
            write_default_build_owner_policy(paths, "devin")
            write_default_build_owner_policy(paths, "")

            defined = call(
                action="define",
                run="feat",
                nodes=[owned("n1", "devin", scope=("src/app.py",))],
            )
            self.assertEqual(defined.get("status"), "ok", defined)
            self.assertEqual(defined.get("exports"), [])
            self.assertIn("did not name", defined.get("say", ""))
            self.assertEqual(call(action="export", run="feat", owner="devin").get("reason"), "owner_not_chosen")

    @mock.patch("omh.plugin_bundle.omh.user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED", True)
    def test_repair_inherits_run_default_build_owner(self) -> None:
        with homes() as home:
            slots_table(home)
            write_executors(home, "schema_version = 1\n" + DEVIN)
            write_default_build_owner_policy(resolve_paths(home.omh, home.hermes), "devin")

            call(
                action="define",
                run="feat",
                nodes=[
                    node("api", scope=("api.py",)),
                    node("verify", role="verify", depends_on=("api",)),
                ],
            )
            call(action="export", run="feat", owner="devin")
            handoff(home, "feat", "api")
            call(action="settle", run="feat", node="api", outcome="accepted")
            child_started(home, "feat", "verify")
            child_ended(home, "verify")
            call(action="settle", run="feat", node="verify", outcome="failed", reason="test red")

            repaired = call(
                action="repair",
                run="feat",
                node="verify",
                nodes=[node("fix", scope=("api.py",), depends_on=("api",))],
            )
            self.assertEqual(repaired.get("status"), "ok", repaired)
            self.assertEqual([e["owner"] for e in repaired.get("exports", [])], ["devin"])
            self.assertEqual(repaired["exports"][0]["nodes"], ["fix"])

    @mock.patch("omh.plugin_bundle.omh.user_owner_ids.USER_EXECUTOR_LAUNCH_SUPPORTED", True)
    def test_removed_standing_owner_after_define_is_held_not_native(self) -> None:
        with homes() as home:
            slots_table(home)
            write_executors(home, "schema_version = 1\n" + DEVIN)
            write_default_build_owner_policy(resolve_paths(home.omh, home.hermes), "devin")

            call(action="define", run="feat", nodes=[node("api", scope=("api.py",))])
            write_executors(home, "schema_version = 1\n")

            ready = call(action="ready", run="feat")
            self.assertEqual(ready.get("calls"), [], ready)
            self.assertIn("owner_unavailable", json.dumps(ready), ready)
            self.assertEqual(call(action="export", run="feat", owner="devin").get("status"), "refused")

    def test_schema_and_dag_ulw_reference_document_configured_executors_and_default_policy(self) -> None:
        schema_text = json.dumps(dag_tool.OMH_DAG_SCHEMA)
        self.assertNotIn("devin", schema_text)
        node_owner_desc = dag_tool.OMH_DAG_SCHEMA["parameters"]["properties"]["nodes"]["items"]["properties"]["owner"]["description"]
        self.assertIn("configured", node_owner_desc)

        ref_path = Path(__file__).resolve().parents[1] / "skills" / "dag-ulw" / "references" / "run-loop.md"
        ref_text = ref_path.read_text(encoding="utf-8")
        self.assertIn("configured executor", ref_text)
        self.assertIn("omh capability-policy default-build-owner", ref_text)


if __name__ == "__main__":
    unittest.main()
