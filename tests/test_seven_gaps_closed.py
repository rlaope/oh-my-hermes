from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from _module_patch import patch_modules
from omh.plugin_bundle.omh import claim_guard, claim_retry, cron_sweep, engagement_nudges, main_session, turn_truth

SID, TID = "session-gaps", "turn-gaps"


def response(text: str) -> SimpleNamespace:
    message = SimpleNamespace(content=text, tool_calls=None, function_call=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])


def run_model(text: str, turn_id: str = TID, api_mode: str = "chat_completions", tools=("skills_list", "terminal")):
    request = {"tools": [{"type": "function", "function": {"name": name}} for name in tools]}
    return claim_retry.llm_execution_middleware(
        request=request, next_call=lambda: response(text), session_id=SID, turn_id=turn_id, api_mode=api_mode)


def terminal(command: str, turn_id: str = TID, exit_code: int = 0, output: str = "ok") -> None:
    turn_truth.record_tool({"session_id": SID, "turn_id": turn_id, "tool_name": "terminal", "args": {"command": command},
                            "result": json.dumps({"exit_code": exit_code, "output": output}), "status": "ok"})


def verbs(text: str, turn_id: str = TID) -> list[str]:
    return [gap.verb for gap in claim_guard.detect_receipt_gaps(text, turn_truth.get(SID, turn_id))]


class Case(unittest.TestCase):
    def setUp(self) -> None:
        turn_truth.reset_for_tests()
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


class ThirdReviewTests(Case):
    def test_the_retry_call_carries_a_signature_gemini_accepts(self) -> None:
        call = run_model("I fixed the bug.").choices[0].message.tool_calls[0]
        self.assertTrue(call.extra_content["google"]["thought_signature"])

    def test_hidden_reasoning_stays_out_of_the_correction(self) -> None:
        for number, text in enumerate(("<think>SECRET</think>\nAll tests passed.", "SECRET</think>\nAll tests passed.")):
            with self.subTest(text=text):
                turn = f"{TID}-{number}"
                turn_truth.record_bound(SID, turn, ["skills_list"])
                call = run_model(text, turn_id=turn).choices[0].message.tool_calls[0]
                answer = claim_retry.tool_execution_middleware(
                    tool_call_id=call.id, session_id=SID, tool_name=call.function.name, next_call=lambda args: None)
                self.assertIn("All tests passed.", answer)
                self.assertNotIn("SECRET", answer)

    def test_a_check_inside_a_passing_chain_is_a_receipt(self) -> None:
        for number, command in enumerate(("env -u PYTHONPATH uv run pytest -q", "git status --short && uv run pytest -q")):
            with self.subTest(command=command):
                turn = f"{TID}-{number}"
                turn_truth.record_bound(SID, turn, ["terminal"])
                terminal(command, turn_id=turn, output="5 passed")
                self.assertEqual(verbs("All tests passed.", turn), [])
        terminal("git status --short && pytest --version", output="pytest 9")
        self.assertEqual(verbs("All tests passed."), ["tested"])

    def test_a_failed_delivery_does_not_excuse_a_pass_claim(self) -> None:
        for text in ("All tests passed, but deploy failed.", "Os testes passaram, mas o deploy falhou."):
            with self.subTest(text=text):
                self.assertEqual(verbs(text), ["tested"])

    def test_two_folds_in_the_same_instant_both_arm_the_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / ".local/share/billion-context/sessions/index.db"
            index.parent.mkdir(parents=True)
            db = sqlite3.connect(index)
            self.addCleanup(db.close)
            db.execute("CREATE TABLE blocks (block_id TEXT, session_id TEXT, active INTEGER, created_at INTEGER)")
            with mock.patch.object(main_session, "_FOLDS_DB", index), \
                    mock.patch.object(main_session, "arm_compaction_reset") as arm, \
                    mock.patch.dict(main_session._folds, clear=True):
                for count, (block, at) in enumerate((("b1", 10), ("b2", 10), ("b3", 11)), 1):
                    db.execute("INSERT INTO blocks VALUES (?, ?, 1, ?)", (block, SID, at))
                    db.commit()
                    main_session._arm_on_proxy_fold(SID)
                    main_session._arm_on_proxy_fold(SID)
                    self.assertEqual(arm.call_count, count)

    def test_asking_why_something_failed_is_routine(self) -> None:
        for words in ("Explain why the tests failed.", "Explique por que os testes falharam."):
            with self.subTest(words=words):
                self.assertTrue(main_session._routine(words))
        for words in ("Explain the bug and fix it", "Explique o erro e corrija"):
            with self.subTest(words=words):
                self.assertFalse(main_session._routine(words))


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
        terminal("sh test.sh 2>&1", "silent", output="")  # a script that printed nothing checked nothing
        self.assertEqual(verbs("All tests passed.", "silent"), ["tested"])
        terminal("cat tools/verify_art_pass.sh", "read")
        self.assertEqual(verbs("All tests passed.", "read"), ["tested"])

    def test_only_a_finished_merge_backs_a_merge_claim(self) -> None:
        finished = (
            ("git merge --no-ff topic", "Merge made by the 'ort' strategy."),
            ("git merge --no-commit topic", "Updating 1a..2b\nFast-forward"),
            ("gh pr merge 123 --squash", "\u2713 Squashed and merged pull request owner/repo#123"),
            ("gh pr view 123 --json state", '{"state":"MERGED"}'),
        )
        unfinished = (
            ("gh pr merge 123 --squash", ""),
            ("gh pr merge 123 --squash", "Pull request owner/repo#123 will be automatically merged via squash"),
            ("gh pr view 123 --json state", '{"state":"OPEN"}'),
            ("git merge topic", "Already up to date."),
            ("git merge --squash topic", "Squash commit -- not updating HEAD"),
            ("git merge --no-commit --no-ff topic", "Automatic merge went well; stopped before committing as requested"),
            ("gh pr view 1 --json state --jq '{state:\"MERGED\"}'", '{"state":"MERGED"}'),
        )
        for at, (command, output) in enumerate(finished + unfinished):
            with self.subTest(command=command, output=output):
                terminal(command, f"merge{at}", output=output)
                self.assertEqual(verbs("I merged it.", f"merge{at}"), [] if at < len(finished) else ["merged"])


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
        self.assertFalse(main_session._routine("Create a diagram: add a reusable diagram component to Settings"))
        self.assertFalse(main_session._routine("Create a diagram showing the graph in the settings page's diagram component"))


class ProxyFoldTests(Case):
    def test_a_new_proxy_block_arms_the_reset_once(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.db"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE blocks (block_id TEXT, session_id TEXT, active INTEGER, created_at INTEGER)")
            with mock.patch.object(main_session, "_FOLDS_DB", path):
                main_session.reset_compaction_resets()
                main_session._arm_on_proxy_fold(SID)
                self.assertNotIn(SID, main_session._compacted)
                for at in (10, 20):
                    with sqlite3.connect(path) as db:
                        db.execute("INSERT INTO blocks VALUES (?, ?, 1, ?)", (f"b{at}", SID, at))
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
        for item in self.jobs:
            if item["id"] == job_id:
                item.update(enabled=False, state="paused", paused_reason=reason)
        return {"id": job_id}


def job(job_id: str, kind: str = "interval", times: int | None = None, name: str | None = None) -> dict:
    return {"id": job_id, "name": name or f"job {job_id}", "enabled": True, "state": "scheduled",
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

    def test_a_damaged_state_file_does_not_break_the_reply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / cron_sweep.STATE_FILE).write_text("[]", "utf-8")
            self.assertEqual(cron_sweep.report(home, "cli"), "")


class SharedHomeSweepTests(unittest.TestCase):
    def test_another_profile_does_not_consume_the_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home, one, two = Path(tmp), Path(tmp) / "one", Path(tmp) / "two"
            (home / "cron-allowlist.json").write_text('{"jobs": []}', "utf-8")
            self.assertEqual(cron_sweep.sweep(home, Jobs([job("a")]), one), ["a"])
            self.assertEqual(cron_sweep.report(home, "cli", two), "")
            self.assertEqual(cron_sweep.sweep(home, Jobs([job("a", name="copy")]), two), ["a"])
            self.assertIn("copy (a)", cron_sweep.report(home, "cli", two))
            self.assertIn("job a (a)", cron_sweep.report(home, "cli", one))

    def test_a_resume_wins_when_the_ledger_could_not_confirm_the_pause(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "cron-allowlist.json").write_text('{"jobs": []}', "utf-8")
            item = job("b")
            store = Jobs([item])
            real_write = cron_sweep.write_text_atomic

            def fail_confirm(path: Path, text: str) -> None:
                if '"paused"' in text:
                    raise OSError("disk full")
                real_write(path, text)

            with mock.patch.object(cron_sweep, "write_text_atomic", side_effect=fail_confirm):
                with self.assertRaises(OSError):
                    cron_sweep.sweep(home, store, home)
            item.update(enabled=True, state="scheduled")  # the person resumes
            self.assertEqual(cron_sweep.sweep(home, store, home), [])
            self.assertEqual(item["state"], "scheduled")


class QuietNudgeTests(unittest.TestCase):
    def test_a_document_request_is_not_a_project_change(self) -> None:
        for words in ("Make a diagram explaining this work", "write me an email about the delay", "cria um resumo disso",
                      "Write me a summary of what is in the README"):
            with self.subTest(words=words):
                self.assertTrue(main_session._routine(words))
        for words in ("create a diagram component in the app", "fix the header",
                      "Write a note about the API change in the README.", "escreve um resumo disso no docs"):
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


class SecondReviewTests(Case):
    def test_the_retry_carrier_is_not_evidence(self) -> None:
        call = run_model("I fixed the bug.").choices[0].message.tool_calls[0]
        turn_truth.record_tool({"session_id": SID, "turn_id": TID, "tool_name": call.function.name, "args": {},
                                "tool_call_id": call.id, "result": "correction", "status": "ok"})
        self.assertEqual(verbs("I fixed the bug and it works now."), ["fixed", "works"])
        self.assertEqual(verbs("Done."), ["done"])

    def test_done_as_a_question_or_quotation_claims_nothing(self) -> None:
        for text in ("Done?", "Pronto?", '"Done."', "> Done.", "```\nDone.\n```"):
            with self.subTest(text=text):
                self.assertEqual(verbs(text), [])

    def test_contrast_keeps_exemptions_and_failure_reports(self) -> None:
        terminal("pytest -q", exit_code=1)
        for text in ("I tested the fix, but pytest failed.", "I tested it, but it crashed with exit code 1.",
                     "If enabled, it won't block, but all tests pass."):
            with self.subTest(text=text):
                self.assertEqual(verbs(text), [])
        self.assertEqual(verbs("I pushed the branch but the deployment failed."), ["pushed"])

    def test_a_document_word_does_not_hide_a_change_request(self) -> None:
        for words in ("Create a diagram but fix the login bug", "Crie um diagrama mas corrija o bug de login",
                      "Add a button to generate a report", "Fix the endpoint to generate a report",
                      "Write tests for the email sender", "Create a component for the diagram",
                      "Crie um botão para gerar relatório", "Crie um componente de diagrama",
                      "Create a diagram and rename the login form"):
            with self.subTest(words=words):
                self.assertFalse(main_session._routine(words))
        for words in ("Create an image upload", "Create a report table in the database",
                      "Create an error message for the login form", "Cria uma mensagem de erro no login",
                      "Create a diagram and wire it into the settings page",
                      "Create a diagram of the app and wire it into the settings page",
                      "Draw a diagram of the app. Wire it in."):
            with self.subTest(words=words):
                self.assertFalse(main_session._routine(words))
        for words in ("Create a diagram of the app", "Make a diagram explaining this work", "draft a reply to Ana",
                      "cria um resumo da reunião", "write me an e-mail about the delay"):
            with self.subTest(words=words):
                self.assertTrue(main_session._routine(words))

    def test_work_on_a_product_screen_or_an_automation_keeps_the_note(self) -> None:
        for words in ("Create a chart showing monthly sales at the top of the report page",
                      "Crie uma mensagem explicando as regras da senha abaixo do campo de senha na tela de cadastro",
                      "Generate an email to the account owner automatically whenever an invoice becomes overdue",
                      "Could you generate a chart and embed it in the dashboard?",
                      "Generate an email to the account owner when an invoice becomes overdue.",
                      "Generate a chart showing daily revenue on the home tab.",
                      "Generate a chart for the homepage.",
                      "Generate a receipt email after each purchase."):
            with self.subTest(words=words):
                self.assertFalse(main_session._routine(words))
        for words in ("Create a diagram of the checkout page.", "cria um resumo da tela de cadastro"):
            with self.subTest(words=words):
                self.assertTrue(main_session._routine(words))

    def test_deferred_carrier_turn_stream_clear_hook_isolation_and_bounded_allowlist(self) -> None:
        from types import ModuleType
        from omh.plugin_bundle.omh.hooks import result_transforms, tool_hooks

        turn_truth.record_bound(SID, "deferred", ["terminal", "tool_search", "tool_describe", "tool_call"])
        fake_agent = SimpleNamespace(session_id=SID, _current_streamed_assistant_text="All tests passed.")
        fake_mod = ModuleType(turn_truth.HERMES_TURN_AGENT_MODULE)
        fake_mod.__dict__[turn_truth.HERMES_TURN_AGENT_READER] = lambda: fake_agent
        with patch_modules({turn_truth.HERMES_TURN_AGENT_MODULE: fake_mod}):
            out = run_model("All tests passed.", turn_id="deferred",
                            tools=("terminal", "tool_search", "tool_describe", "tool_call"))
        call = out.choices[0].message.tool_calls[0]
        self.assertEqual((call.function.name, json.loads(call.function.arguments)),
                         ("tool_search", {"queries": ["status"]}))
        self.assertEqual(fake_agent._current_streamed_assistant_text, "")
        self.assertIsNone(tool_hooks.pre_tool_call(tool_call_id=call.id, tool_name="tool_search", session_id=SID))
        self.assertIsNone(tool_hooks.post_tool_call(tool_call_id=call.id, tool_name="tool_search", session_id=SID,
                                                    turn_id="deferred", status="ok", result="correction"))
        self.assertIsNone(result_transforms.transform_tool_result(tool_call_id=call.id, tool_name="tool_search",
                                                                  session_id=SID, turn_id="deferred", result="ok"))
        self.assertEqual(turn_truth.get(SID, "deferred").executed_tools, frozenset())

        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = Path(tmp) / "omh", Path(tmp) / "hermes"
            omh_home.mkdir()
            (omh_home / "cron-allowlist.json").write_text(json.dumps({
                "jobs": [{"id": "bounded_only", "max_repeat": 3, "reason": "bounded cap only"}]
            }), encoding="utf-8")
            store = [{"id": "bounded_only", "name": "Bounded entry but endless stored", "enabled": True,
                      "state": "scheduled", "schedule": {"kind": "interval", "minutes": 30},
                      "repeat": {"times": None, "completed": 0}}]
            paused: list[str] = []
            cron_jobs = SimpleNamespace(
                load_jobs=lambda: list(store),
                pause_job=lambda jid, reason="": paused.append(jid) or True,
            )
            self.assertEqual(cron_sweep.sweep(omh_home, cron_jobs, hermes_home), ["bounded_only"])
            self.assertEqual(paused, ["bounded_only"])

    def test_third_review_findings(self) -> None:
        # 1. A verify script that only reports SKIP is not a passing test receipt.
        terminal("./tools/verify_db.sh", turn_id="skip_only", output="SKIP: integration database is not configured\n")
        self.assertEqual(verbs("All tests passed.", turn_id="skip_only"), ["tested"])
        terminal("./tools/verify_db.sh", turn_id="skip_and_pass", output="SKIP: slow\n5 passed\n")
        self.assertEqual(verbs("All tests passed.", turn_id="skip_and_pass"), [])

        # 2. Failed ledger write must not pause a job unrecorded; failed pause rolls back ledger.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "cron-allowlist.json").write_text('{"jobs": []}', encoding="utf-8")
            store = Jobs([job("j1")])
            with mock.patch.object(cron_sweep, "write_text_atomic", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    cron_sweep.sweep(home, store, home)
            self.assertEqual(store.paused, [])
            fail_pause = SimpleNamespace(load_jobs=lambda: list(store.jobs), pause_job=lambda jid, reason="": False)
            self.assertEqual(cron_sweep.sweep(home, fail_pause, home), [])
            self.assertEqual(json.loads((home / "cron-swept.json").read_text(encoding="utf-8")), {})

        # 3. Document editing ("merged two paragraphs") is not a VCS merge claim; real ones stay caught.
        self.assertEqual(run_model("I merged the two paragraphs for readability.", turn_id="prose_merge").choices[0].finish_reason, "stop")
        self.assertEqual(verbs("I merged it."), ["merged"])
        self.assertEqual(verbs("I merged the PR into main."), ["merged"])

        # 4. Open PR body quoting an earlier merge is not a merge receipt; JSON state MERGED is.
        terminal(
            "gh pr view 123 --json state,body",
            turn_id="open_body",
            output=json.dumps({"state": "OPEN", "body": "Supersedes ✓ Merged pull request #100."}),
        )
        self.assertEqual(verbs("I merged it.", turn_id="open_body"), ["merged"])
        terminal(
            "gh pr view 123 --json state,body",
            turn_id="merged_body",
            output=json.dumps({"state": "MERGED", "body": "Done."}),
        )
        self.assertEqual(verbs("I merged it.", turn_id="merged_body"), [])

        # 5. Hidden reasoning blocks are stripped before claim evaluation.
        reply = "<think>I ran pytest and all tests passed.</think>\nI did not run the tests yet."
        self.assertEqual(run_model(reply, turn_id="think_only").choices[0].finish_reason, "stop")

    def test_fourth_review_findings(self) -> None:
        from omh.plugin_bundle.omh.hooks import result_transforms, tool_hooks

        # 1. Skip-only output mentioning "pass", pytest all-skipped, and 0-test runs are not passing receipts.
        terminal("./tools/verify_db.sh", turn_id="skip_pass_word", output="SKIP: pass --integration to run database tests\n")
        self.assertEqual(verbs("All tests passed.", turn_id="skip_pass_word"), ["tested"])
        self.assertEqual(verbs("I verified it.", turn_id="skip_pass_word"), ["verified"])
        terminal("python3 tools/verify_db.py", turn_id="skip_py_verify", output="SKIP: no db\n")
        self.assertEqual(verbs("I verified it.", turn_id="skip_py_verify"), ["verified"])
        terminal("pytest -q", turn_id="pytest_all_skipped", output="ssss [100%]\n4 skipped in 0.02s\n")
        self.assertEqual(verbs("All tests passed.", turn_id="pytest_all_skipped"), ["tested"])
        terminal("python3 -m unittest", turn_id="unittest_zero", output="Ran 0 tests in 0.000s\n\nOK\n")
        self.assertEqual(verbs("All tests passed.", turn_id="unittest_zero"), ["tested"])
        terminal("pytest -q", turn_id="pytest_mixed", output="1 passed, 2 skipped in 0.05s\n")
        self.assertEqual(verbs("All tests passed.", turn_id="pytest_mixed"), [])

        # 2. Interrupted cron sweep (pausing without confirmed pause) is never falsely reported and reconciles cleanly.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "cron-allowlist.json").write_text('{"jobs": []}', encoding="utf-8")
            j1 = job("j1", name="integration refresh")
            store = Jobs([j1])
            real_write = cron_sweep.write_text_atomic

            def fail_rollback(path: Path, text: str) -> None:
                if text == "{}":
                    raise OSError("rollback failed")
                real_write(path, text)

            with mock.patch.object(store, "pause_job", side_effect=OSError("store unwritable")), \
                 mock.patch.object(cron_sweep, "write_text_atomic", side_effect=fail_rollback):
                with self.assertRaises(OSError):
                    cron_sweep.sweep(home, store, home)
            self.assertEqual(j1["state"], "scheduled")
            self.assertEqual(cron_sweep.report(home, "cli"), "")
            self.assertEqual(cron_sweep.sweep(home, store, home), [])  # ambiguous after failed rollback: operator wins
            self.assertEqual(j1["state"], "scheduled")
            self.assertEqual(cron_sweep.report(home, "cli"), "")

            # Crash after pause landed but before Phase 2 ledger confirmation: promotes to paused and reports once.
            j2 = job("j2", name="crash after pause")
            j2.update(state="paused", enabled=False, paused_reason=cron_sweep.REASON)
            (home / cron_sweep.STATE_FILE).write_text(
                json.dumps({"j2": {"name": "crash after pause", "state": "pausing", "told": False}}),
                encoding="utf-8",
            )
            store2 = Jobs([j2])
            self.assertEqual(cron_sweep.report(home, "cli"), "")
            self.assertEqual(cron_sweep.sweep(home, store2, home), [])
            self.assertIn("crash after pause (j2)", cron_sweep.report(home, "cli"))

        # 3. Document-editing merge prose ("merged it into the introduction") is not a VCS merge claim.
        self.assertEqual(
            run_model("I merged it into the introduction for readability.", turn_id="prose_into").choices[0].finish_reason,
            "stop",
        )
        self.assertEqual(verbs("I merged it into main."), ["merged"])
        self.assertEqual(verbs("I merged it into upstream/main."), ["merged"])

        # 4. Merge receipt for PR #100 does not satisfy a claim that PR #123 was merged.
        terminal("gh pr view 100 --json state", turn_id="other_pr", output=json.dumps({"state": "MERGED"}))
        self.assertEqual(verbs("I merged PR #123.", turn_id="other_pr"), ["merged"])
        self.assertEqual(verbs("I merged PR #100.", turn_id="other_pr"), [])
        self.assertEqual(verbs("I merged it.", turn_id="other_pr"), [])
        terminal("git merge --no-ff topic", turn_id="local_merge_vs_pr", output="Merge made by the 'ort' strategy.\n")
        self.assertEqual(verbs("I merged PR #123.", turn_id="local_merge_vs_pr"), ["merged"])
        self.assertEqual(verbs("I merged it.", turn_id="local_merge_vs_pr"), [])

        # 5. Hermes reasoning tag variants (<mm:think>, <思考>) are stripped before claim evaluation.
        for tag in ("mm:think", "思考"):
            with self.subTest(tag=tag):
                reply = f"<{tag}>All tests passed.</{tag}>\nI did not run the tests."
                self.assertEqual(run_model(reply, turn_id=f"tag_{tag}").choices[0].finish_reason, "stop")

        # 6. Unmatched omh_claim_ prefix cannot bypass pre_tool_call gates or post-tool recording; minted id is single-use.
        with mock.patch.object(tool_hooks, "_pre_tool_call", return_value={"block": True, "message": "gated"}):
            forged = tool_hooks.pre_tool_call(tool_call_id="omh_claim_forged", tool_name="terminal", session_id=SID)
            self.assertIsNotNone(forged)
            self.assertTrue(forged.get("block"))
        turn_truth.record_tool({
            "session_id": SID, "turn_id": "forged_post", "tool_name": "skills_list",
            "tool_call_id": "omh_claim_forged", "args": {}, "result": "ok", "status": "ok",
        })
        self.assertIn("skills_list", turn_truth.get(SID, "forged_post").executed_tools)

        turn_truth.record_bound(SID, "minted", ["skills_list", "terminal"])
        retry_out = run_model("All tests passed.", turn_id="minted")
        minted_id = retry_out.choices[0].message.tool_calls[0].id
        with mock.patch.object(tool_hooks, "_pre_tool_call", return_value={"block": True, "message": "gated"}):
            # Wrong tool name is not exempt even with a real minted id.
            wrong_tool = tool_hooks.pre_tool_call(tool_call_id=minted_id, tool_name="terminal", session_id=SID)
            self.assertIsNotNone(wrong_tool)
            self.assertTrue(wrong_tool.get("block"))
            # Exact (session_id, tool_name) while pending is exempt.
            self.assertIsNone(tool_hooks.pre_tool_call(tool_call_id=minted_id, tool_name="skills_list", session_id=SID))
            # Consume once in middleware, then post-tool/transform skip it, and a replay is gated again.
            correction = claim_retry.tool_execution_middleware(
                tool_call_id=minted_id, tool_name="skills_list", session_id=SID, args={},
                next_call=lambda args: self.fail("carrier ran"),
            )
            self.assertIn("not accepted as final", correction)
            self.assertIsNone(result_transforms.transform_tool_result(
                tool_call_id=minted_id, tool_name="skills_list", session_id=SID, turn_id="minted", result=correction,
            ))
            self.assertIsNone(tool_hooks.post_tool_call(
                tool_call_id=minted_id, tool_name="skills_list", session_id=SID, turn_id="minted", status="ok", result=correction,
            ))
            self.assertEqual(turn_truth.get(SID, "minted").executed_tools, frozenset())
            replayed = tool_hooks.pre_tool_call(tool_call_id=minted_id, tool_name="skills_list", session_id=SID)
            self.assertIsNotNone(replayed)
            self.assertTrue(replayed.get("block"))


class FourthReviewTests(Case):
    def test_a_runner_that_never_ran_is_no_receipt(self) -> None:
        for number, (command, output) in enumerate((
            ("git status # && pytest -q", "M a.py"),
            ("exit 0 && pytest -q", ""),
            ("git log --oneline -3 && pytest -q", "abc fix\n3 skipped"),
            ("git status --short && ./tools/verify.sh", "M a.py"),
        )):
            with self.subTest(command=command):
                turn = f"{TID}-{number}"
                turn_truth.record_bound(SID, turn, ["terminal"])
                terminal(command, turn_id=turn, output=output)
                self.assertEqual(verbs("All tests passed.", turn), ["tested"])

    def test_an_honest_failure_report_that_names_a_delivery_is_not_flagged(self) -> None:
        turn_truth.record_bound(SID, TID, ["terminal"])
        terminal("uv run pytest -q", exit_code=1, output="1 failed")
        for text in ("I tested it, but pytest failed after the merge.", "I tested it, but the push tests failed.",
                     "Já testei, mas os testes de deploy falharam."):
            with self.subTest(text=text):
                self.assertNotIn("tested", verbs(text))

    def test_explain_and_mend_is_still_a_change(self) -> None:
        for text in ("Explain why login failed and repair it", "Explique por que o login falhou e resolva",
                     "Explique o erro e arrume"):
            with self.subTest(text=text):
                self.assertFalse(main_session._routine(text))
        self.assertTrue(main_session._routine("Tell me why the tests failed."))


class FifthReviewTests(Case):
    def test_any_runner_in_a_passing_chain_is_a_receipt(self) -> None:
        for number, (command, output) in enumerate((
            ("export MYPYPATH=src && uv run mypy src", "Success: no issues found in 12 source files"),
            ("git status --short && uv run ruff check --quiet .", "M a.py"),
            ("npm run build && npx tsc --noEmit", "built in 1.2s"),
            ("git status --short && ./gradlew test", "BUILD SUCCESSFUL in 3s"),
            ("git status --short && ./tools/verify.sh", "verify: all checks green (0 errors)"),
            ("git log --oneline -1 && pytest -q", "abc fix\n5 passed, 3 skipped in 0.1s"),
        )):
            with self.subTest(command=command):
                turn = f"{TID}-{number}"
                turn_truth.record_bound(SID, turn, ["terminal"])
                terminal(command, turn_id=turn, output=output)
                self.assertEqual(verbs("All tests passed.", turn), [])

    def test_another_steps_output_does_not_certify_the_runner(self) -> None:
        for number, (command, output) in enumerate((
            ("cd /tmp # && pytest -q", ""),
            ("git log -1 # && pytest -q", "commit abc\n    Tested: 31 passed"),
            ("git log --oneline -3 && pytest -q", "abc fix: 5 passed\n3 skipped in 0.02s"),
            ("echo OK && exit 0 && pytest -q", "OK"),
        )):
            with self.subTest(command=command):
                turn = f"{TID}-{number}"
                turn_truth.record_bound(SID, turn, ["terminal"])
                terminal(command, turn_id=turn, output=output)
                self.assertEqual(verbs("All tests passed.", turn), ["tested"])

    def test_a_failed_delivery_check_excuses_no_claim(self) -> None:
        turn_truth.record_bound(SID, TID, ["terminal"])
        for text, verb in (("All tests passed, but the deploy check failed.", "tested"),
                           ("I fixed the bug, but the deploy check failed.", "fixed"),
                           ("Os testes passaram, mas o check de deploy falhou.", "tested")):
            with self.subTest(text=text):
                self.assertIn(verb, verbs(text))
        self.assertEqual(verbs("I tested it, but push_tests.py failed."), [])

    def test_a_second_request_is_a_change_and_a_question_is_not(self) -> None:
        for text in ("Tell me why login failed and patch it.", "Tell me why CI failed and revert that commit",
                     "Explique por que o login falhou e pode resolver?", "Explain why it failed. Rewrite the check."):
            with self.subTest(text=text):
                self.assertFalse(main_session._routine(text))
        for text in ("How does OMH resolve model chains?", "Como o OMH resolve a cadeia de modelos?",
                     "Show me repair_json_text", "Me diga por que os testes falharam."):
            with self.subTest(text=text):
                self.assertTrue(main_session._routine(text))

class SixthReviewTests(Case):
    def _claim(self, number: int, command: str, output: str) -> list[str]:
        turn = f"{TID}-{number}"
        turn_truth.record_bound(SID, turn, ["terminal"])
        terminal(command, turn_id=turn, output=output)
        return verbs("All tests passed.", turn)

    def test_a_comment_or_exit_only_cuts_off_what_follows(self) -> None:
        for number, (command, output) in enumerate((
            ("python3 -m unittest -q test_login # focused smoke test", "Ran 1 test in 0.1s\n\nOK"),
            ("python3 -m unittest -q test_login && exit 0", "Ran 1 test in 0.1s\n\nOK"),
            ("npm run test --if-present", "Tests:       5 passed, 5 total"),
            ("npm run test --if-present", "TAP version 13\nok 1 runs\n# tests 1\n# pass 1\n"),
            ("go test -json ./... -run TestRoot", '{"Action":"pass","Test":"TestRoot"}\n'
             '{"Action":"output","Output":"testing: warning: no tests to run\\n"}\n{"Action":"pass"}\n'),
            ("go test ./... -run TestLogin", "ok  \texample.com/a\t0.1s\nok  \texample.com/b\t0.1s [no tests to run]"),
            ("go test -json ./skiponly && go test -v ./passonly",
             '{"Action":"skip","Test":"TestSkip"}\n{"Action":"pass","Package":"example.com/skiponly"}\n'
             '=== RUN   TestPass\n--- PASS: TestPass (0.00s)\nPASS\nok \texample.com/passonly\t0.1s'),
            ("git status --short && pytest -q a && pytest -q b", "M a.py\n5 passed\n3 skipped in 0.1s"),
        )):
            with self.subTest(command=command):
                self.assertEqual(self._claim(number, command, output), [])

    def test_a_step_that_ran_no_test_is_no_receipt(self) -> None:
        for number, (command, output) in enumerate((
            ("npm run build && npm test --if-present", "built in 1.2s"),
            ("git status --short && go test ./...", "M a.go\n?   \texample.com/a\t[no test files]"),
            ("npm run build && npm test --if-present", "\u2713 built in 1.2s"),
            ("go test ./... -run TestTypo", "ok  \texample.com/a\t0.1s [no tests to run]"),
            ("go test -run TestTypo", "testing: warning: no tests to run\nPASS\nok  \texample.com/a\t0.1s [no tests to run]"),
            ("go test -run TestTypo", "testing: warning: no tests to run\nPASS\nok  \texample.com/a\t0.1s"),
            ("npm run test --if-present", "TAP version 13\nok 1 skip me # SKIP\n# tests 1\n# pass 0\n"),
            ("npm run test --if-present", "> demo@1 test\n> node --test --test-reporter=dot\n\n.\n"),
            ("npm run test", "npm notice run demo@1 test\n.\n"),
            ("FORCE_COLOR=1 npm test", "> node --test --test-reporter=dot\n\x1b[34m.\x1b[39m\n"),
            ("npm run test --if-present", "> echo ready\nok: test environment ready\n"
             "> node --test --test-reporter=dot\n.\n"),
            ("npm run test --if-present", "ok: test environment ready\n"),
            ("go test -json ./...", '{"Action":"run","Test":"TestSkip"}\n'
             '{"Action":"skip","Test":"TestSkip"}\n{"Action":"pass","Package":"example.com/a"}\n'),
        )):
            with self.subTest(command=command):
                self.assertEqual(self._claim(number, command, output), ["tested"])

    def test_a_failed_smoke_or_integration_check_is_an_honest_report(self) -> None:
        turn_truth.record_bound(SID, TID, ["terminal"])
        for text in ("I tested it, but the post-merge smoke check failed.",
                     "Já testei, mas o check de integração falhou depois do merge."):
            with self.subTest(text=text):
                self.assertEqual(verbs(text), [])

    def test_unrelated_failures_do_not_excuse_an_explicit_test_pass(self) -> None:
        for text in ("All tests passed, but lint failed.", "All tests passed and lint failed.",
                     "Os testes passaram, mas o lint falhou."):
            with self.subTest(text=text):
                self.assertEqual(verbs(text), ["tested"])
        self.assertEqual(verbs("I tested it, but pytest failed."), [])

    def test_unreached_inspection_is_not_a_verification(self) -> None:
        terminal("exit 0 && git status --short")
        self.assertEqual(verbs("I verified it."), ["verified"])
        terminal("git status --short && exit 0")
        self.assertEqual(verbs("I verified it."), [])

    def test_npm_only_credits_its_test_phase(self) -> None:
        for n, output in enumerate((
            "> demo@1.0.0 test\n> node --test\nℹ tests 1\nℹ pass 0\nℹ skipped 1\n",
            "> demo@1.0.0 pretest\n8 tests passed\n> demo@1.0.0 test\n> node --test\n.\n",
            "> demo@1.0.0 pretest\n8 tests passed\n",
        )):
            with self.subTest(output=output):
                self.assertEqual(self._claim(n, "npm test --if-present", output), ["tested"])
        self.assertEqual(self._claim(3, "npm test --if-present", "> demo@1.0.0 test\nℹ pass 1\n"), [])
        self.assertEqual(self._claim(4, "npm test", "> demo@1.0.0 test\nℹ pass 0\nℹ skipped 1\n"), ["tested"])

    def test_a_question_or_document_can_mention_multiple_subjects(self) -> None:
        for text in ("Why did the build fail?", "Por que o build falhou?",
                     "Can you write a summary of the authentication flow and token refresh?"):
            with self.subTest(text=text):
                self.assertTrue(main_session._routine(text))
        self.assertFalse(main_session._routine("Why did the build fail? Please fix it."))

    def test_npm_notice_output_and_node_suite_totals(self) -> None:
        for i, prefix in enumerate(("npm notice run demo@1.0.0 ", "npm notice run ")):
            pre = f"{prefix}pretest\nnpm notice run node --test\nℹ pass 1\n"
            test = f"{prefix}test\n"
            self.assertEqual(self._claim(i, "npm test --if-present", pre + test + 'npm notice run node -e ""\n'),
                             ["tested"])
            self.assertEqual(self._claim(i + 2, "npm test --if-present", pre + test + "ℹ pass 1\n"), [])
        self.assertEqual(self._claim(4, "npm test", "✔ group (0.5ms)\nℹ pass 0\nℹ skipped 1\n"), ["tested"])
        self.assertEqual(self._claim(5, "python -m unittest test_ok", ".\nRan 1 test in 0.01s\n\nOK\n"), [])

    def test_negated_pass_and_summary_with_a_followup_edit(self) -> None:
        terminal("pytest -q", exit_code=1, output="1 failed")
        for text in ("Not all tests passed; pytest failed.", "Nem todos os testes passaram; o pytest falhou."):
            with self.subTest(text=text):
                self.assertEqual(verbs(text), [])
        for text in ("Can you write a summary of the auth flow and refactor the login handler?",
                     "Escreva um resumo do fluxo e refatore o login."):
            with self.subTest(text=text):
                self.assertFalse(main_session._routine(text))

    def test_npm_chatter_is_not_a_test_receipt(self) -> None:
        npm = '> demo@1.0.0 test\n> node -e ""\n'
        for i, (command, output) in enumerate((
            ("npm test --loglevel=info", npm + "npm info ok\n"),
            ("npm test && echo Done", npm + "Done\n"),
        )):
            with self.subTest(command=command):
                self.assertEqual(self._claim(i, command, output), ["tested"])

    def test_unittest_progress_in_a_passing_npm_chain(self) -> None:
        npm = "> demo@1.0.0 test\n> node --test\nℹ pass 1\n"
        unittest_run = ".\nRan 1 test in 0.01s\n\nOK\n"
        self.assertEqual(self._claim(0, "npm test && python3 -m unittest test_ok", npm + unittest_run), [])
        self.assertEqual(self._claim(1, "python3 -m unittest test_ok && npm test", unittest_run + npm), [])

    def test_npm_node_junit_report_counts_passing_tests_not_skips(self) -> None:
        command = "npm test -- --test-reporter=junit"
        junit = '<?xml version="1.0" encoding="utf-8"?>\n<testsuites>\n\t<!-- pass {} -->\n</testsuites>\n'
        phase = "> demo@1.0.0 test\n> node --test --test-reporter=junit\n"
        unittest_run = ".\nRan 1 test in 0.01s\n\nOK\n"
        for i, (cmd, output, expected) in enumerate((
            (command, phase + junit.format(1), []),
            (command + " && python3 -m unittest test_ok", phase + junit.format(1) + unittest_run, []),
            ("python3 -m unittest test_ok && " + command, unittest_run + phase + junit.format(1), []),
            (command, phase + junit.format(0), ["tested"]),
            (command, "> demo@1.0.0 pretest\n" + junit.format(1) + phase + junit.format(0), ["tested"]),
            ("node --test --test-reporter=junit", junit.format(0), ["tested"]),
        )):
            with self.subTest(command=cmd, output=output):
                self.assertEqual(self._claim(i, cmd, output), expected)

    def test_lint_failure_does_not_erase_explicit_portuguese_pass(self) -> None:
        terminal("ruff check", exit_code=1, output="1 error")
        self.assertEqual(verbs("Foi testado com sucesso, mas o lint falhou."), ["tested"])

    def test_portuguese_refactoring_topic_is_not_an_edit_request(self) -> None:
        self.assertTrue(main_session._routine("Escreva um resumo sobre testes e refatoração."))
        self.assertFalse(main_session._routine("Escreva um resumo sobre testes e refatore o login."))

    def test_resolve_as_a_request_is_a_change(self) -> None:
        for text in ("Can you resolve the merge conflicts?", "Explique os conflitos de merge e resolva-os."):
            with self.subTest(text=text):
                self.assertFalse(main_session._routine(text))


if __name__ == "__main__":
    unittest.main()
