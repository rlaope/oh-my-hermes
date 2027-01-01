from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from omh.plugin_bundle.omh import claim_guard, claim_retry, cron_sweep, engagement_nudges, main_session, turn_truth

SID, TID = "session-gaps", "turn-gaps"


def response(text: str) -> SimpleNamespace:
    message = SimpleNamespace(content=text, tool_calls=None, function_call=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])


def run_model(text: str, turn_id: str = TID, api_mode: str = "chat_completions", tools=("skills_list", "terminal")):
    request = {"tools": [{"type": "function", "function": {"name": name}} for name in tools]}
    return claim_retry.llm_execution_middleware(
        request=request, next_call=lambda: response(text), session_id=SID, turn_id=turn_id, api_mode=api_mode)


def terminal(command: str, turn_id: str = TID, exit_code: int = 0) -> None:
    turn_truth.record_tool({"session_id": SID, "turn_id": turn_id, "tool_name": "terminal", "args": {"command": command},
                            "result": json.dumps({"exit_code": exit_code, "output": "ok"}), "status": "ok"})


def verbs(text: str, turn_id: str = TID) -> list[str]:
    return [gap.verb for gap in claim_guard.detect_receipt_gaps(text, turn_truth.get(SID, turn_id))]


class Case(unittest.TestCase):
    def setUp(self) -> None:
        turn_truth.reset_for_tests()
        claim_retry._pending.clear()
        turn_truth.record_bound(SID, TID, ["skills_list", "terminal"])


class OneRetryTests(Case):
    def test_a_false_claim_without_edits_is_retried_once(self) -> None:
        first = run_model("I ran the tests and they all passed.")
        call = first.choices[0].message.tool_calls[0]
        self.assertEqual((call.function.name, first.choices[0].finish_reason), ("skills_list", "tool_calls"))
        answered = claim_retry.tool_execution_middleware(
            tool_call_id=call.id, args={}, next_call=lambda args: self.fail("the carrier tool ran"))
        self.assertIn("not accepted as final", answered)
        self.assertIsNone(run_model("I ran the tests and they all passed.").choices[0].message.tool_calls)

    def test_a_false_denial_is_retried(self) -> None:
        self.assertIsNotNone(run_model("I don't have access to the terminal.").choices[0].message.tool_calls)

    def test_honest_replies_and_other_paths_are_left_alone(self) -> None:
        for text in ("Here is the summary you asked for.", "The live check is still unverified.", "I haven't tested it yet.",
                     "I fixed nothing; I only read the file."):
            with self.subTest(text=text):
                self.assertIsNone(run_model(text).choices[0].message.tool_calls)
        claim = "I ran the tests and they all passed."
        self.assertIsNone(run_model(claim, api_mode="codex_responses").choices[0].message.tool_calls)
        self.assertIsNone(run_model(claim, tools=("terminal",)).choices[0].message.tool_calls)
        with mock.patch.dict("os.environ", {claim_guard.ENV_VAR: "off"}):
            self.assertIsNone(run_model(claim).choices[0].message.tool_calls)
        self.assertEqual(claim_retry.tool_execution_middleware(tool_call_id="other", args=1, next_call=lambda a: a), 1)


class PhrasingTests(Case):
    def test_common_claims_are_caught(self) -> None:
        for text, verb in (("I ran the tests and they all passed.", "tested"), ("I fixed the regex.", "fixed"),
                           ("Pushed.", "pushed"), ("I merged it.", "merged"), ("It works now.", "works"),
                           ("Rodei os testes e passou tudo.", "tested"), ("Já subi.", "pushed"),
                           ("Testei e funcionou.", "tested")):
            with self.subTest(text=text):
                self.assertIn(verb, verbs(text))

    def test_a_verify_script_counts_as_a_test_receipt(self) -> None:
        for at, command in enumerate(("./tools/verify_art_pass.sh", "cd /repo && PYTHONDONTWRITEBYTECODE=1 ./tools/verify_art_pass.sh 2>&1",
                                      "bash scripts/test.sh", "python3 tools/run_tests.py")):
            with self.subTest(command=command):
                terminal(command, f"t{at}")
                self.assertEqual(verbs("All tests passed.", f"t{at}"), [])
        terminal("cat tools/verify_art_pass.sh", "read")
        self.assertEqual(verbs("All tests passed.", "read"), ["tested"])

    def test_a_merge_command_backs_a_merge_claim(self) -> None:
        terminal("git merge --no-ff topic")
        self.assertEqual(verbs("I merged it."), [])


class ReviewFindingTests(Case):
    def test_negations_are_honest_and_a_claim_beside_a_failure_is_not(self) -> None:
        for text in ("I haven\u2019t tested it.", "Ainda não foi testado."):
            with self.subTest(text=text):
                self.assertEqual(verbs(text), [])
        for text in ("I pushed the branch but the deployment failed.", "Não testei, mas já subi."):
            with self.subTest(text=text):
                self.assertEqual(verbs(text), ["pushed"])
        self.assertEqual(verbs("Pronto."), ["done"])

    def test_uppercase_stop_and_a_file_only_child_still_retry_and_drop_the_rejected_text(self) -> None:
        turn_truth.record_bound(SID, "child", ["read_file", "write_file"])
        reply = response("I ran the tests and they all passed.")
        reply.choices[0].finish_reason = "STOP"
        out = claim_retry.llm_execution_middleware(
            request={"tools": [{"function": {"name": "read_file"}}]}, next_call=lambda: reply,
            session_id=SID, turn_id="child", api_mode="chat_completions")
        message = out.choices[0].message
        self.assertEqual((message.tool_calls[0].function.name, message.content), ("read_file", ""))

    def test_a_change_beside_a_document_is_still_a_change(self) -> None:
        self.assertTrue(main_session._routine("Create a diagram of the app"))
        self.assertFalse(main_session._routine("Create a diagram and rename the login form"))


class ProxyFoldTests(Case):
    def test_a_new_proxy_block_arms_the_reset_once(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.db"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE blocks (session_id TEXT, active INTEGER, created_at INTEGER)")
            with mock.patch.object(main_session, "_FOLDS_DB", path):
                main_session.reset_compaction_resets()
                main_session._arm_on_proxy_fold(SID)
                self.assertNotIn(SID, main_session._compacted)
                for at in (10, 20):
                    with sqlite3.connect(path) as db:
                        db.execute("INSERT INTO blocks VALUES (?, 1, ?)", (SID, at))
                    main_session._arm_on_proxy_fold(SID)
                    self.assertIn(SID, main_session._compacted)
                    main_session._compacted.clear()
                    main_session._arm_on_proxy_fold(SID)
                    self.assertNotIn(SID, main_session._compacted)


class Jobs:
    def __init__(self, jobs):
        self.jobs, self.paused = jobs, []

    def load_jobs(self):
        return self.jobs

    def pause_job(self, job_id, reason=None):
        self.paused.append(job_id)
        return {"id": job_id}


def job(job_id: str, kind: str = "interval", times: int | None = None) -> dict:
    return {"id": job_id, "name": f"job {job_id}", "enabled": True, "state": "scheduled",
            "schedule": {"kind": kind}, "repeat": {"times": times}}


class EndlessJobTests(unittest.TestCase):
    def test_only_an_unallowlisted_endless_job_is_paused_once_and_reported_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            jobs = Jobs([job("keep"), job("loose"), job("capped", times=3), job("zero", times=0), job("single", kind="once")])
            self.assertEqual(cron_sweep.sweep(home, jobs, home), [])  # no allowlist, no pausing
            (home / "cron-allowlist.json").write_text(json.dumps({"jobs": [{"id": "keep", "reason": "mine"}]}), "utf-8")
            self.assertEqual(cron_sweep.sweep(home, jobs, home), ["loose", "zero"])
            self.assertEqual(cron_sweep.sweep(home, jobs, home), [])  # the person's resume wins
            self.assertEqual(cron_sweep.report(home, "cron"), "")
            self.assertIn("job loose (loose)", cron_sweep.report(home, "cli"))
            self.assertEqual(cron_sweep.report(home, "cli"), "")


class QuietNudgeTests(unittest.TestCase):
    def test_a_document_request_is_not_a_project_change(self) -> None:
        for words in ("Make a diagram explaining this work", "write me an email about the delay", "cria um resumo disso"):
            with self.subTest(words=words):
                self.assertTrue(main_session._routine(words))
        for words in ("create a diagram component in the app", "fix the header"):
            with self.subTest(words=words):
                self.assertFalse(main_session._routine(words))

    def test_a_document_outside_a_repository_is_no_file_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "page.html"
            self.assertTrue(engagement_nudges._document_outside_project({"path": str(page)}))
            self.assertFalse(engagement_nudges._document_outside_project({"path": str(Path(tmp) / "app.py")}))
            self.assertTrue(engagement_nudges._document_outside_project(
                {"path": "page.html"}, {"resolved_path": str(page)}))
            (Path(tmp) / ".git").mkdir()
            self.assertFalse(engagement_nudges._document_outside_project({"path": str(page)}))


if __name__ == "__main__":
    unittest.main()
