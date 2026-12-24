"""`omh setup` ends with one message to the agent, and says it worked only when an answer came."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()

from omh.commands import setup as setup_cmd  # noqa: E402
from omh.commands.language import tr  # noqa: E402
from omh.paths import resolve_paths  # noqa: E402

TEXT = {"type": "text", "text": "OK"}
KEY = "demo-key-7f3a9c1e5b2d"
CONNECTED = "  Provider:     demo\n  Providers:    Demo\n"


def result(**fields: object) -> dict[str, object]:
    return {"type": "result", **fields}


@unittest.skipIf(os.name == "nt", "the scripted hermes is a script with a shebang")
class AskAgentTests(unittest.TestCase):
    """The real child process, with a scripted `hermes` on PATH."""

    def ask(self, *events: object, code: int = 0, stderr: str = "", sleep: float = 0, connected: str = CONNECTED, status: str = "sys.exit(0)") -> dict[str, str]:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = resolve_paths(omh_home=root / "omh", hermes_home=root / "hermes")
            paths.omh_home.mkdir()
            hermes = root / "bin" / "hermes"
            hermes.parent.mkdir()
            hermes.write_text(
                f"#!{sys.executable}\nimport json, os, sys, time\n"
                f"if sys.argv[1:] == ['status']:\n    print({connected!r}, flush=True)\n    {status}\n"
                f"open({str(root / 'seen')!r}, 'w').write(json.dumps([sys.argv[1:], os.environ['HERMES_HOME'], sys.stdin.read()]))\n"
                f"time.sleep({sleep})\nprint({chr(10).join(json.dumps(event) for event in events)!r})\n"
                f"sys.stderr.write({stderr!r})\nsys.exit({code})\n",
                encoding="utf-8",
            )
            hermes.chmod(0o755)
            with patch.dict(os.environ, {"PATH": str(hermes.parent)}):
                answer = setup_cmd._ask_agent(paths, "en", setup_cmd._HumanProgress(enabled=False, use_color=False))
            argv, home, stdin = json.loads((root / "seen").read_text(encoding="utf-8"))
            self.assertEqual(argv, ["chat", "--format", "stream-json", "-q", "Reply with exactly: OK"])
            self.assertEqual((home, stdin), (str(paths.hermes_home), ""))
            return answer

    def test_an_answer_is_an_answer(self) -> None:
        self.assertEqual(self.ask(TEXT, result(text="OK"))["status"], "answered")

    def test_the_text_of_the_answer_does_not_matter_once_it_streamed(self) -> None:
        self.assertEqual(self.ask({"type": "text", "text": "Sure, "}, {"type": "text", "text": "here"}, result(text="Sure, here"))["status"], "answered")

    def test_a_model_that_does_not_stream_answers_with_the_word_it_was_asked_for(self) -> None:
        for text in ("OK.", "**OK**", "OK, I am ready."):
            self.assertEqual(self.ask(result(text=text))["status"], "answered")

    def test_nothing_but_words_of_the_model_is_an_answer(self) -> None:
        empty = {"type": "text", "text": ""}
        for events in (
            [empty, result(text="The model returned no reply.")],
            [{"type": "text", "text": " \n"}, result(text="No reply")],
            [{"type": "text", "text": None}, result(text="No reply")],
            [result(text="HTTP 200 OK with empty response")],
            [result(text="Not OK")],
            [empty, result(text="")],
        ):
            with self.subTest(events=events):
                self.assertEqual(self.ask(*events)["status"], "no_answer")
        self.assertEqual(self.ask(TEXT, result(text="OK"), code=1)["status"], "no_answer")

    def test_a_turn_without_a_reply_is_no_answer_although_hermes_exits_0(self) -> None:
        for events in ([result(text="⚠️ The model returned no reply. Try /retry.")], []):
            with self.subTest(events=events):
                self.assertEqual(self.ask(*events), {"status": "no_answer", "message": tr("en", "agent_no_answer")})

    def test_the_reason_is_never_the_providers_text(self) -> None:
        for code, key in ((401, "agent_key_refused"), (403, "agent_key_refused"), (402, "agent_limit"), (429, "agent_limit"),
                          (404, "agent_model_unknown"), (422, "agent_provider_error"), (500, "agent_provider_error")):
            error = f"HTTP {code}: Payment required for {KEY}, Authorization: Bearer {KEY}"
            with self.subTest(code=code):
                answer = self.ask(result(text=f"Billing or credits exhausted: {error}\n\nAdd credits.", error=error), code=1, stderr=error)
                self.assertEqual(answer, {"status": "no_answer", "message": tr("en", key, code=code)})
                self.assertNotIn(KEY, str(answer))
        for events in ([result(error=f"Bad key {KEY}")], [result(text=f"⚠️ Bad key {KEY}")], []):
            answer = self.ask(*events, code=1, stderr=f"Error: Bad key {KEY}")
            self.assertEqual(answer, {"status": "no_answer", "message": tr("en", "agent_no_answer")})

    def test_without_a_connected_model_there_is_no_agent_to_test(self) -> None:
        none = CONNECTED.replace("Demo", "none connected")
        for event in (result(error="credentials or agent init failed", session_id=""), result(text="⚠️ No Codex credentials stored.", session_id="s-1")):
            self.assertEqual(self.ask(event, code=1, connected=none), {"status": "not_tested", "message": tr("en", "agent_no_model")})
        colored = "  Providers:    \x1b[33mnone connected\x1b[0m\n"
        self.assertEqual(self.ask(result(error="no credentials"), code=1, connected=colored)["status"], "not_tested")
        # A status command that fails or hangs says nothing, and hides nothing the message already told.
        refused = {"status": "no_answer", "message": tr("en", "agent_limit", code=429)}
        self.assertEqual(self.ask(result(error="HTTP 429: slow down"), code=1, connected=none, status="sys.exit(1)"), refused)
        with patch.object(setup_cmd, "AGENT_STATUS_LIMIT_SECONDS", 1):
            self.assertEqual(self.ask(result(error="HTTP 429: slow down"), code=1, connected=none, status="time.sleep(30)"), refused)
        # An answer is an answer, whatever the status screen says.
        self.assertEqual(self.ask(TEXT, result(text="OK"), connected=none)["status"], "answered")

    def test_a_hermes_that_cannot_send_the_message_was_not_tested(self) -> None:
        answer = self.ask(code=2, stderr="usage: hermes\nhermes: error: unrecognized arguments: --format\n")
        self.assertEqual(answer, {"status": "not_tested", "message": tr("en", "agent_old_hermes")})
        no_chat = "hermes: error: argument command: invalid choice: 'chat' (choose from 'run')\n"
        no_stream = "hermes chat: error: argument --format: invalid choice: 'stream-json' (choose from 'text')\n"
        for stderr in (no_chat, no_stream):
            self.assertEqual(self.ask(code=2, stderr=stderr)["message"], tr("en", "agent_old_hermes"))
        # A model that was reached and refused is no old Hermes, whatever its error text repeats.
        refused = self.ask(result(error="HTTP 401: unrecognized arguments: --format"), code=2, stderr="error: unrecognized arguments: --format")
        self.assertEqual(refused, {"status": "no_answer", "message": tr("en", "agent_key_refused", code=401)})

    def test_a_slow_model_is_not_called_broken(self) -> None:
        with patch.object(setup_cmd, "AGENT_ANSWER_LIMIT_SECONDS", 2):
            answer = self.ask(TEXT, result(text="OK"), sleep=30)
        self.assertEqual(answer["status"], "late")
        self.assertIn("may only be slow", answer["message"])

    def test_no_hermes_on_path(self) -> None:
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"PATH": tmp}):
            paths = resolve_paths(omh_home=Path(tmp) / "omh", hermes_home=Path(tmp) / "hermes")
            answer = setup_cmd._ask_agent(paths, "en", setup_cmd._HumanProgress(enabled=False, use_color=False))
        self.assertEqual(answer, {"status": "not_tested", "message": tr("en", "agent_no_hermes")})


class SetupEndsWithTheMessageTests(unittest.TestCase):
    def setUp(self) -> None:
        holder = TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.base = ["setup", "--no-menubar"]
        homes = {"HOME": str(self.root), "OMH_HOME": str(self.root / ".omh"), "HERMES_HOME": str(self.root / ".hermes")}
        environment = patch.dict(os.environ, homes)
        environment.start()
        self.addCleanup(environment.stop)

    def files(self) -> dict[str, bytes]:
        # state.json and targets.json are the log of the last setup, not settings.
        return {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file() and p.name not in ("state.json", "targets.json")}

    def last_setup(self) -> dict[str, object]:
        return json.loads((self.root / ".omh" / "runtime" / "state.json").read_text(encoding="utf-8"))["last_setup"]

    def test_no_answer_keeps_the_install_and_has_its_own_exit_code(self) -> None:
        for status, code in (("answered", 0), ("not_tested", 0), ("no_answer", 4), ("late", 4), ("stopped", 4)):
            with self.subTest(status=status):
                exit_code, stdout, stderr = run_cli(self.base, agent=status)
                payload = json.loads(stdout)
                self.assertEqual((exit_code, payload["ok"], payload["agent_answer"]["status"]), (code, code == 0, status), stderr)
                self.assertTrue((self.root / ".hermes" / "plugins" / "omh" / "plugin.yaml").exists())
                self.assertEqual(self.last_setup()["ok"], code == 0)
                self.assertIn(f"last setup ok: {code == 0}", run_cli(["memory", "inspect"])[1])

    def test_ctrl_c_during_the_test_is_a_verdict_too(self) -> None:
        def interrupted(*_: object) -> dict[str, str]:
            self.assertFalse(self.last_setup()["ok"], "a setup killed during the test did not end well")
            raise KeyboardInterrupt

        exit_code, stdout, stderr = run_cli(self.base, agent=interrupted)
        payload = json.loads(stdout)
        self.assertEqual((exit_code, payload["ok"], payload["agent_answer"]["status"], self.last_setup()["ok"]), (4, False, "stopped", False), stderr)

    def test_what_else_a_person_keeps_in_the_profile_stays_in_the_profile(self) -> None:
        self.assertEqual(run_cli(self.base)[0], 0)
        path = self.root / ".omh" / "setup-profile.json"
        secret = "sk-" + "CANARY" * 4
        profile = json.loads(path.read_text(encoding="utf-8"))
        profile.update(api_key=secret, notes={"token": secret})
        profile["parallelism"].update(default_concurrency=3, api_key=secret)
        profile["capability_policy"]["api_key"] = secret
        path.write_text(json.dumps(profile), encoding="utf-8")
        for flags in ([], ["--dry-run"], ["--default-executor", "codex"]):
            for as_json in (True, False):
                with self.subTest(flags=flags, json=as_json):
                    exit_code, stdout, stderr = run_cli([*self.base, *flags], output_json=as_json)
                    self.assertEqual(exit_code, 0, stderr)
                    self.assertNotIn("CANARY", stdout + stderr)
                    if as_json:
                        self.assertEqual(json.loads(stdout)["steps"]["profile"]["parallelism"]["default_concurrency"], 3)
        self.assertEqual({name for name, data in self.files().items() if b"CANARY" in data}, {str(path)})
        self.assertNotIn("CANARY", json.dumps(self.last_setup()))
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((kept["api_key"], kept["notes"], kept["parallelism"]["api_key"]), (secret, {"token": secret}, secret))

    def test_a_damaged_field_of_the_profile_is_neither_shown_nor_fatal(self) -> None:
        self.assertEqual(run_cli(self.base)[0], 0)
        path = self.root / ".omh" / "setup-profile.json"
        good = json.loads(path.read_text(encoding="utf-8"))
        family = good["capability_policy"]["enabled_families"][0]
        secret = {"token": "CANARY"}
        for damage, disabled in (
            ({"updated_at": secret}, []), ({"updated_at": "CANARY"}, []), ({"updated_at": "123456789012345678901234"}, []),
            ({"capability_policy": {**good["capability_policy"], "disabled_families": 1}}, []),
            ({"capability_policy": {**good["capability_policy"], "disabled_families": [secret, family]}}, [family]),
        ):
            for flags in (["--dry-run"], []):
                with self.subTest(damage=damage, flags=flags):
                    path.write_text(json.dumps({**good, **damage}), encoding="utf-8")
                    exit_code, stdout, stderr = run_cli([*self.base, *flags])
                    self.assertEqual(exit_code, 0, stderr)
                    shown = stdout + stderr + json.dumps(self.last_setup())
                    self.assertNotIn("CANARY", shown)
                    self.assertNotIn("123456789012345678901234", shown)
                    self.assertEqual(json.loads(stdout)["steps"]["profile"]["capability_policy"]["disabled_families"], disabled)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["capability_policy"]["disabled_families"], disabled)

    def test_a_dry_run_says_what_setup_would_do(self) -> None:
        self.assertEqual(run_cli([*self.base, "--default-executor", "codex"])[0], 0)
        before = self.files()
        for flags, executor in (([], "codex"), (["--default-executor", "claude-code"], "claude-code")):
            preview = json.loads(run_cli([*self.base, "--dry-run", *flags])[1])["steps"]["profile"]
            self.assertEqual((preview["default_executor"], preview["written"]), (executor, False))
        self.assertEqual(self.files(), before)

    def test_damaged_records_are_repaired(self) -> None:
        self.assertEqual(run_cli(self.base)[0], 0)
        targets = self.root / ".omh" / "targets.json"
        profile = self.root / ".omh" / "setup-profile.json"
        registry = json.loads(targets.read_text(encoding="utf-8"))
        registry["targets"] = dict.fromkeys(registry["targets"], "bad")
        targets.write_text(json.dumps(registry), encoding="utf-8")
        damaged = {**json.loads(profile.read_text(encoding="utf-8")), "default_executor": ["bad"], "selected_categories": "bad", "parallelism": "bad"}
        profile.write_text(json.dumps(damaged), encoding="utf-8")
        exit_code, stdout, stderr = run_cli(self.base)
        self.assertEqual(exit_code, 0, stderr)
        self.assertEqual({type(row) for row in json.loads(targets.read_text(encoding="utf-8"))["targets"].values()}, {dict})
        repaired = json.loads(profile.read_text(encoding="utf-8"))
        self.assertEqual((repaired["default_executor"], repaired["selected_categories"]), ("choose", ["safety-first"]))
        self.assertEqual(repaired["parallelism"]["default_concurrency"], 5)

    def test_a_machine_without_hermes_ends_with_0_with_and_without_a_terminal(self) -> None:
        ask = setup_cmd._ask_agent
        for flags in (["--yes"], ["--interactive"]):
            for as_json in (True, False):
                with self.subTest(flags=flags, json=as_json), patch.dict(os.environ, {"PATH": str(self.root)}), patch(
                    "omh.commands.setup._wizard_has_terminal", return_value=True):
                    exit_code, stdout, stderr = run_cli([*self.base, *flags], output_json=as_json, agent=ask)
                    self.assertEqual(exit_code, 0, stderr)
                    if as_json:
                        self.assertEqual(json.loads(stdout)["ok"], True)
                        self.assertEqual(json.loads(stdout)["agent_answer"], {"status": "not_tested", "message": tr("en", "agent_no_hermes")})
                    else:
                        self.assertIn(tr("en", "setup_not_tested"), stdout)
                        self.assertIn(tr("en", "agent_no_hermes"), stdout.split("\nNext\n")[1])
                        self.assertNotIn(tr("en", "setup_answered"), stdout)
                        self.assertIn(f"[skip] {tr('en', 'agent_no_hermes')}", stdout)
                        self.assertNotIn("[fail]", stdout)

    def test_what_sends_no_message(self) -> None:
        for flag in ("--skip-test", "--skip-apply", "--dry-run"):
            with self.subTest(flag=flag):
                exit_code, stdout, stderr = run_cli([*self.base, flag], agent="no_answer")
                self.assertEqual((exit_code, json.loads(stdout)["agent_answer"]), (0, {"status": "not_tested"}), stderr)

    def test_homes_named_on_the_command_line_are_not_tested(self) -> None:
        homes = ["--omh-home", str(self.root / "a"), "--hermes-home", str(self.root / "b")]
        exit_code, stdout, stderr = run_cli([*homes, *self.base], agent="no_answer")
        self.assertEqual((exit_code, json.loads(stdout)["agent_answer"]), (0, {"status": "not_tested"}), stderr)

    def test_a_second_setup_changes_no_file_and_keeps_what_the_person_set(self) -> None:
        self.assertEqual(run_cli(self.base)[0], 0)
        profile = self.root / ".omh" / "setup-profile.json"
        chosen = {**json.loads(profile.read_text(encoding="utf-8")), "default_executor": "codex", "update_check": {"mode": "notify"}}
        profile.write_text(json.dumps(chosen), encoding="utf-8")
        before = self.files()
        self.assertEqual(run_cli(self.base)[0], 0)
        self.assertEqual({name for name, data in self.files().items() if before.get(name) != data}, set())
        self.assertEqual(run_cli([*self.base, "--default-executor", "claude-code"])[0], 0)
        after = json.loads(profile.read_text(encoding="utf-8"))
        self.assertEqual((after["default_executor"], after["update_check"]), ("claude-code", {"mode": "notify"}))


class InstallerTests(unittest.TestCase):
    """`install.sh` and `install.ps1` go on after code 4, and a failure after it is still a failure."""

    ROOT = Path(__file__).resolve().parents[1]

    @unittest.skipIf(os.name == "nt", "a POSIX shell")
    def test_install_sh_goes_on_after_4_only(self) -> None:
        text = (self.ROOT / "install.sh").read_text(encoding="utf-8")
        start = text.index("  OMH_SETUP_STATUS=0\n")
        lines = text[start:text.index("esac\n", start) + 5]
        for code, ends in ((0, 7), (4, 7), (3, 3), (1, 1)):
            script = f"set -eu\nrun_omh() {{ return {code}; }}\n{lines}exit 7"
            self.assertEqual(subprocess.run(["sh", "-c", script], check=False).returncode, ends)

    def test_install_ps1_keeps_a_failure_code_for_what_comes_after(self) -> None:
        text = (self.ROOT / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("if ($script:OmhExitCode -ne 4) { throw }", text)
        self.assertNotIn("$script:OmhExitCode = 0", text)


if __name__ == "__main__":
    unittest.main()
