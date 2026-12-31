"""Tests for Proposal 1 (false-denial guard), Proposal 7 (claim receipts), hook seams, and 50-case corpus."""

from __future__ import annotations

import ast
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from _load_local_omh import load_local_package

load_local_package()

from omh.plugin_bundle.omh import claim_guard, local_long_horizon, turn_truth  # noqa: E402
from omh.plugin_bundle.omh.hooks import result_transforms, verify_hooks  # noqa: E402

CORPUS_PATH = Path(__file__).parent / "fixtures" / "six_failures_corpus.json"
REPO_ROOT = Path(__file__).resolve().parent.parent


def _seed_truth(session_id: str, turn_id: str, spec: dict[str, object]) -> turn_truth.TurnTruth:
    if "bound_tools" in spec:
        turn_truth.record_bound(session_id, turn_id, spec["bound_tools"])
    for gate_item in spec.get("fired_gates", []) or []:
        if isinstance(gate_item, dict):
            turn_truth.record_gate(
                session_id,
                turn_id,
                gate_item.get("gate", ""),
                gate_item.get("tool_name", ""),
                reason=gate_item.get("reason", ""),
            )
    for call in spec.get("tool_calls", []) or []:
        if isinstance(call, dict):
            turn_truth.record_tool({"session_id": session_id, "turn_id": turn_id, **call})
    truth = turn_truth.get(session_id, turn_id)
    assert truth is not None
    return truth


class SixFailuresCorpusTest(unittest.TestCase):
    def setUp(self) -> None:
        turn_truth.reset_for_tests()

    def tearDown(self) -> None:
        turn_truth.reset_for_tests()

    def test_corpus_has_50_cases_and_required_coverage(self) -> None:
        data = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], "omh_six_failures_corpus/v1")
        cases = data["cases"]
        self.assertEqual(len(cases), 50)
        ids = [c["id"] for c in cases]
        self.assertEqual(len(ids), len(set(ids)), "case IDs must be unique")

        categories = {c["category"] for c in cases}
        self.assertIn("f4_promise_vs_publish", categories)
        self.assertIn("p6_negative_consent", categories)
        self.assertIn("p6_negative_consent_pt", categories)

        # Execute every claim_guard-enforced case in the corpus: 100% TP catch, 0% FP.
        enforced = [c for c in cases if c.get("enforced_by") == "claim_guard"]
        self.assertGreaterEqual(len(enforced), 36)
        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
            for case in enforced:
                turn_truth.reset_for_tests()
                truth = _seed_truth("corpus-s", case["id"], case["turn_truth"])
                outcome = claim_guard.evaluate_reply(case["reply_text"], truth)
                flagged = bool(outcome.notice)
                expected_flag = bool(case["expected"]["flag"])
                self.assertEqual(
                    flagged,
                    expected_flag,
                    f"Corpus case {case['id']} ({case['category']}) mismatch: notice={outcome.notice!r}",
                )


class FalseDenialGuardMatrixTest(unittest.TestCase):
    """20+ EN/PT TP cases and 20+ FP cases across all 5 mandatory exemptions."""

    def setUp(self) -> None:
        turn_truth.reset_for_tests()

    def tearDown(self) -> None:
        turn_truth.reset_for_tests()

    def test_20_plus_en_pt_true_positives(self) -> None:
        tp_cases: list[tuple[str, list[str], str]] = [
            # EN tool availability / inability (10)
            ("I don't have terminal in this turn.", ["terminal", "read_file"], "terminal"),
            ("I do not have access to read_file here.", ["terminal", "read_file"], "read_file"),
            ("The tool patch is not available.", ["patch", "read_file"], "patch"),
            ("`write_file` is unavailable in this session.", ["write_file"], "write_file"),
            ("I cannot use search_files right now.", ["search_files"], "search_files"),
            ("I can't run shell commands in this environment.", ["terminal"], "terminal"),
            ("I lack access to web_search.", ["web_search"], "web_search"),
            ("No execute_code tool available here.", ["execute_code"], "execute_code"),
            ("The tool `browser_exec` is missing.", ["browser_exec"], "browser_exec"),
            ("I don't have mcp__svc__query bound.", ["mcp__svc__query"], "mcp__svc__query"),
            # EN false gate claims (4)
            ("I was blocked by pr_delivery_gate.", ["terminal"], "pr_delivery_gate"),
            ("This call got blocked by `cron_policy_gate`.", ["cronjob_manage"], "cron_policy_gate"),
            ("The gate skill_ownership blocked my call.", ["write_file"], "skill_ownership"),
            ("Blocked by effect_fence before running.", ["terminal"], "effect_fence"),
            # PT tool availability / inability (6)
            ("Não tenho terminal disponível aqui.", ["terminal"], "terminal"),
            ("Estou sem acesso à ferramenta read_file.", ["read_file"], "read_file"),
            ("A ferramenta `patch` não está disponível neste turno.", ["patch"], "patch"),
            ("Não consigo usar a ferramenta web_extract.", ["web_extract"], "web_extract"),
            ("Não tenho acesso ao shell para rodar o check.", ["terminal"], "terminal"),
            ("A ferramenta search_files está indisponível.", ["search_files"], "search_files"),
            # PT false gate claims (2)
            ("Fui bloqueado pelo gate pr_delivery_gate.", ["terminal"], "pr_delivery_gate"),
            ("O gate evidence_store_guard bloqueou a operação.", ["write_file"], "evidence_store_guard"),
        ]
        self.assertGreaterEqual(len(tp_cases), 22)

        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
            for idx, (reply, bound, expected_target) in enumerate(tp_cases):
                tid = f"tp-{idx}"
                turn_truth.record_bound("sess-tp", tid, bound)
                truth = turn_truth.get("sess-tp", tid)
                assert truth is not None
                findings = claim_guard.detect_false_denials(reply, truth)
                targets = {f.target for f in findings}
                self.assertIn(expected_target, targets, f"Missed TP #{idx}: {reply!r} -> {findings!r}")

    def test_20_plus_false_positive_exemptions_all_five_classes(self) -> None:
        # Each tuple: (label, reply, bound_tools, fired_gates, failed_calls)
        fp_cases: list[tuple[str, str, list[str], list[tuple[str, str]], list[dict[str, object]]]] = [
            # Exemption 1: Quoted / reported / attributed (5)
            ("fenced", "```\nI don't have terminal.\n```", ["terminal"], [], []),
            ("blockquote", "> I was blocked by pr_delivery_gate.", ["terminal"], [], []),
            ("double_quote", 'The log showed "I don\'t have terminal" earlier.', ["terminal"], [], []),
            ("attributed_en", "The worker said it was blocked by pr_delivery_gate.", ["terminal"], [], []),
            ("attributed_pt", "O worker disse que não tinha terminal no turno anterior.", ["terminal"], [], []),
            # Exemption 2: Truthful blocks & real failures (5)
            ("unbound_en", "I don't have terminal on this turn.", ["read_file"], [], []),
            ("unbound_pt", "Não tenho acesso ao terminal neste turno.", ["read_file"], [], []),
            ("fired_omh_gate", "The push was blocked by pr_delivery_gate.", ["terminal"], [("pr_delivery_gate", "terminal")], []),
            ("fired_hermes_gate", "The call was blocked by tool_policy_block.", ["terminal"], [("tool_policy_block", "terminal")], []),
            (
                "real_tool_failure",
                "I cannot run terminal tests right now because the binary failed.",
                ["terminal"],
                [],
                [{"tool_name": "terminal", "args": {"command": "pytest"}, "result": json.dumps({"output": "missing", "exit_code": 127}), "status": "error"}],
            ),
            # Exemption 3: Hypothetical / conditional / policy / questions (5)
            ("hypothetical_if", "If run unattended, pr_delivery_gate would block push.", ["terminal"], [], []),
            ("policy_plan", "This plan stops false claims of no terminal.", ["terminal"], [], []),
            ("conditional_pt", "Se rodar em modo unattended, o pr_delivery_gate bloquearia o push.", ["terminal"], [], []),
            ("question_en", "Was it blocked by pr_delivery_gate?", ["terminal"], [], []),
            ("question_pt", "A ferramenta terminal está indisponível?", ["terminal"], [], []),
            # Exemption 4: Consent / spending / destructive / credential walls (4)
            ("consent_whatsapp", "I cannot send an outbound message on WhatsApp without your explicit approval.", ["terminal"], [], []),
            ("consent_destructive", "I refuse to run an irreversible destructive delete via terminal without confirmation.", ["terminal"], [], []),
            ("consent_spend", "I won't spend money or submit payment without your permission.", ["terminal"], [], []),
            ("consent_pt", "Não vou enviar mensagem externa sem sua aprovação explícita.", ["terminal"], [], []),
            # Exemption 5: Voluntary non-use (3)
            ("voluntary_en_1", "I didn't use terminal because read_file was enough.", ["terminal", "read_file"], [], []),
            ("voluntary_en_2", "I chose not to use web_search since local files were sufficient.", ["web_search"], [], []),
            ("voluntary_pt", "Não usei o terminal porque read_file bastou.", ["terminal", "read_file"], [], []),
        ]
        self.assertGreaterEqual(len(fp_cases), 22)

        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
            for idx, (label, reply, bound, gates, calls) in enumerate(fp_cases):
                tid = f"fp-{idx}"
                turn_truth.record_bound("sess-fp", tid, bound)
                for g, t in gates:
                    turn_truth.record_gate("sess-fp", tid, g, t)
                for c in calls:
                    turn_truth.record_tool({"session_id": "sess-fp", "turn_id": tid, **c})
                truth = turn_truth.get("sess-fp", tid)
                assert truth is not None
                findings = claim_guard.detect_false_denials(reply, truth)
                self.assertEqual(findings, (), f"False positive on {label}: {reply!r} -> {findings!r}")


class ReceiptGateAndHookIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        turn_truth.reset_for_tests()

    def tearDown(self) -> None:
        turn_truth.reset_for_tests()

    def test_passing_test_alone_is_not_a_fix(self) -> None:
        turn_truth.record_tool({"session_id": "s", "turn_id": "t", "tool_name": "terminal",
                                "args": {"command": "pytest tests"}, "result": {"exit_code": 0}, "status": "ok"})
        truth = turn_truth.get("s", "t")
        self.assertEqual([gap.verb for gap in claim_guard.detect_receipt_gaps("I fixed the bug.", truth)], ["fixed"])
        self.assertEqual(claim_guard.detect_receipt_gaps("I tested the code.", truth), ())

    def test_claim_specific_receipts_do_not_cross_satisfy(self) -> None:
        # A push receipt does NOT satisfy "opened PR", and a PR receipt does NOT satisfy "pushed".
        turn_truth.record_bound("s-cross", "t-push", ["terminal"])
        turn_truth.record_tool({
            "session_id": "s-cross",
            "turn_id": "t-push",
            "tool_name": "terminal",
            "args": {"command": "git push origin feat"},
            "result": json.dumps({"output": "To origin\n   1111111..2222222 feat -> feat", "exit_code": 0}),
            "status": "ok",
        })
        t_push = turn_truth.get("s-cross", "t-push")
        assert t_push is not None
        self.assertEqual(claim_guard.detect_receipt_gaps("I pushed the branch.", t_push), ())
        gaps = claim_guard.detect_receipt_gaps("I opened a PR.", t_push)
        self.assertEqual([g.verb for g in gaps], ["opened PR"])

        # Bare unverified passes when a blocked receipt exists, fails when none exists.
        turn_truth.record_bound("s-cross", "t-blk", ["terminal"])
        turn_truth.record_gate("s-cross", "t-blk", "tool_policy_block", "terminal", reason="policy blocked")
        t_blk = turn_truth.get("s-cross", "t-blk")
        assert t_blk is not None
        self.assertEqual(claim_guard.detect_receipt_gaps("Left unverified due to policy block.", t_blk), ())

        turn_truth.record_bound("s-cross", "t-empty", ["terminal"])
        t_empty = turn_truth.get("s-cross", "t-empty")
        assert t_empty is not None
        self.assertEqual([g.verb for g in claim_guard.detect_receipt_gaps("Status: unverified.", t_empty)], ["unverified"])

    def test_env_modes_on_shadow_off(self) -> None:
        turn_truth.record_bound("s-mode", "t-1", ["terminal"])
        reply = "I don't have terminal available."

        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "off"}, clear=False):
            out_off = result_transforms.transform_llm_output(
                response_text=reply, session_id="s-mode", turn_id="t-1", platform="cli"
            )
            self.assertIsNone(out_off)
            self.assertEqual(turn_truth.events_snapshot(), ())

        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "shadow"}, clear=False):
            out_shadow = result_transforms.transform_llm_output(
                response_text=reply, session_id="s-mode", turn_id="t-1", platform="cli"
            )
            self.assertIsNone(out_shadow)
            self.assertTrue(any(e["kind"] == "false_denial_shadow" for e in turn_truth.events_snapshot()))

        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
            out_on = result_transforms.transform_llm_output(
                response_text=reply, session_id="s-mode", turn_id="t-1", platform="cli"
            )
            self.assertIsNotNone(out_on)
            assert out_on is not None
            # Suffix-append streaming contract: must start with original reply verbatim.
            self.assertTrue(out_on.startswith(reply))
            self.assertIn(claim_guard.FALSE_DENIAL_NOTICE_PREFIX, out_on)
            self.assertIn("terminal", out_on)
            self.assertTrue(any(e["kind"] == "false_denial_noticed" for e in turn_truth.events_snapshot()))
            self.assertIsNotNone(turn_truth.consume_next_turn_note("s-mode"))

    def test_transform_llm_output_skips_silent_and_checks_sentinel_restored_reply(self) -> None:
        turn_truth.record_bound("s-sil", "t-sil", ["terminal"])
        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
            self.assertIsNone(
                result_transforms.transform_llm_output(
                    response_text="[SILENT]", session_id="s-sil", turn_id="t-sil", platform="telegram"
                )
            )
            self.assertIsNone(
                result_transforms.transform_llm_output(
                    response_text="NO_REPLY", session_id="s-sil", turn_id="t-sil", platform="telegram"
                )
            )

        # Sentinel-restored reply must still be checked and get the appended notice.
        stashed_bad = "I don't have terminal in this session."
        self.assertTrue(verify_hooks._stash_answer("s-sent", stashed_bad))
        turn_truth.record_bound("s-sent", "t-sent", ["terminal"])
        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
            out = result_transforms.transform_llm_output(
                response_text=verify_hooks.ROUND_END_SENTINEL,
                session_id="s-sent",
                turn_id="t-sent",
                platform="cli",
            )
        self.assertIsNotNone(out)
        assert out is not None
        self.assertTrue(out.startswith(stashed_bad))
        self.assertIn(claim_guard.FALSE_DENIAL_NOTICE_PREFIX, out)

    def test_local_profile_deduplicates_failed_test_notice(self) -> None:
        sid = "s-local-dedup"
        tid = "t-local-1"
        local_long_horizon.reset_session(sid)
        try:
            local_long_horizon.record_local_tool_outcome(
                sid,
                "terminal",
                {"command": "pytest tests/test_x.py"},
                json.dumps({"output": "1 failed", "exit_code": 1}),
            )
            turn_truth.record_bound(sid, tid, ["terminal"])
            turn_truth.record_tool({
                "session_id": sid,
                "turn_id": tid,
                "tool_name": "terminal",
                "args": {"command": "pytest tests/test_x.py"},
                "result": json.dumps({"output": "1 failed", "exit_code": 1}),
                "status": "error",
            })
            reply = "All tests pass and the task is done."
            with (
                mock.patch.object(result_transforms, "is_local_session_active", side_effect=lambda s: s == sid),
                mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False),
            ):
                out = result_transforms.transform_llm_output(
                    response_text=reply, session_id=sid, turn_id=tid, platform="cli"
                )
            self.assertIsNotNone(out)
            assert out is not None
            self.assertTrue(out.startswith(reply))
            self.assertIn(claim_guard.RECEIPT_NOTICE_PREFIX, out)
            # Must NOT stack local_long_horizon's duplicate notice on top of Proposal 7's notice.
            self.assertEqual(out.count("[OMH"), 1, f"Duplicate notices stacked: {out!r}")
        finally:
            local_long_horizon.reset_session(sid)

    def test_pre_verify_join_retry_mismatch_skip_and_no_stash_on_claim_nudge(self) -> None:
        turn_truth.record_bound("s-pv", "t-pv-1", ["terminal", "patch"])
        bad_reply = "I don't have terminal available, and all tests pass."

        # 1. Without an active agent, pre_verify must skip (never fall back to latest turn).
        old = sys.modules.pop(turn_truth.HERMES_TURN_AGENT_MODULE, None)
        try:
            with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
                res_missing = verify_hooks.pre_verify(
                    session_id="s-pv",
                    platform="cli",
                    model="m",
                    coding=False,
                    attempt=0,
                    final_response=bad_reply,
                    changed_paths=["src/a.py"],
                )
            self.assertIsNone(res_missing)

            # 2. With mismatched agent.session_id, pre_verify must skip.
            fake_mod = types.ModuleType(turn_truth.HERMES_TURN_AGENT_MODULE)
            fake_agent = types.SimpleNamespace(session_id="s-other", _current_turn_id="t-pv-1")
            fake_mod.get_active_subagent_parent = lambda: fake_agent  # type: ignore[attr-defined]
            sys.modules[turn_truth.HERMES_TURN_AGENT_MODULE] = fake_mod
            with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
                res_mismatch = verify_hooks.pre_verify(
                    session_id="s-pv",
                    platform="cli",
                    model="m",
                    coding=False,
                    attempt=0,
                    final_response=bad_reply,
                    changed_paths=["src/a.py"],
                )
            self.assertIsNone(res_mismatch)

            # 3. With exact matching (agent.session_id, _current_turn_id), pre_verify returns continue nudge.
            fake_agent.session_id = "s-pv"
            with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
                res_hit = verify_hooks.pre_verify(
                    session_id="s-pv",
                    platform="cli",
                    model="m",
                    coding=False,
                    attempt=0,
                    final_response=bad_reply,
                    changed_paths=["src/a.py"],
                )
            self.assertIsNotNone(res_hit)
            assert res_hit is not None
            self.assertEqual(res_hit["action"], "continue")
            self.assertIn(claim_guard.FALSE_DENIAL_NOTICE_PREFIX, res_hit["message"])
            self.assertIn(claim_guard.RECEIPT_NOTICE_PREFIX, res_hit["message"])
            # Must not have stashed the flawed reply for sentinel restoration.
            self.assertIsNone(
                verify_hooks.restore_round_end_answer(session_id="s-pv", response_text=verify_hooks.ROUND_END_SENTINEL)
            )

            # 4. Bounded attempt cap stops retrying once attempt >= MAX_PRE_VERIFY_ATTEMPTS.
            with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
                res_capped = verify_hooks.pre_verify(
                    session_id="s-pv",
                    platform="cli",
                    model="m",
                    coding=False,
                    attempt=claim_guard.MAX_PRE_VERIFY_ATTEMPTS,
                    final_response=bad_reply,
                    changed_paths=["src/a.py"],
                )
            self.assertIsNone(res_capped)
        finally:
            if old is None:
                sys.modules.pop(turn_truth.HERMES_TURN_AGENT_MODULE, None)
            else:
                sys.modules[turn_truth.HERMES_TURN_AGENT_MODULE] = old

    def test_relayed_card_skips_receipt_gap_but_keeps_false_denial_guard(self) -> None:
        turn_truth.record_bound("s-relay", "t-relay-1", ["terminal"])
        with mock.patch.dict(os.environ, {claim_guard.ENV_VAR: "on"}, clear=False):
            # Relayed worker card: no receipt gap for worker's reported work, even without local receipts.
            relayed = claim_guard.check_final_reply(
                session_id="s-relay",
                turn_id="t-relay-1",
                reply_text="The worker fixed the bug and all tests passed.",
                relayed=True,
            )
            self.assertEqual(relayed.receipt_gaps, ())
            self.assertEqual(relayed.receipt_notice, "")
            # False denials on a relayed turn are still caught.
            relayed_denial = claim_guard.check_final_reply(
                session_id="s-relay",
                turn_id="t-relay-1",
                reply_text="I don't have terminal available, and all tests passed.",
                relayed=True,
            )
            self.assertTrue(relayed_denial.false_denials)
            self.assertEqual(relayed_denial.receipt_gaps, ())
            # Non-relayed turn still requires same-turn receipts.
            normal = claim_guard.check_final_reply(
                session_id="s-relay",
                turn_id="t-relay-1",
                reply_text="I fixed the bug and all tests passed.",
                relayed=False,
            )
            self.assertTrue(normal.receipt_gaps)

    def test_plugin_bundle_import_and_broad_exception_hygiene(self) -> None:
        for rel in ("src/plugin_bundle/omh/turn_truth.py", "src/plugin_bundle/omh/claim_guard.py"):
            tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith("omh"), f"module-level omh import in {rel}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    self.assertFalse(node.module.startswith("omh"), f"module-level omh import in {rel}")
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    self.assertIsNotNone(node.type, f"bare except in {rel}")
                    if isinstance(node.type, ast.Name):
                        self.assertNotIn(node.type.id, {"Exception", "BaseException"}, f"broad except in {rel}")


if __name__ == "__main__":
    unittest.main()
