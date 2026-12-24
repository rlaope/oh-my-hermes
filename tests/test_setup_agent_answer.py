"""`omh setup` ends with one message to the agent, and says it worked only when an answer came."""

from __future__ import annotations

import json
import os
from pathlib import Path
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


def result(**fields: object) -> dict[str, object]:
    return {"type": "result", **fields}


@unittest.skipIf(os.name == "nt", "the scripted hermes is a script with a shebang")
class AskAgentTests(unittest.TestCase):
    """The real child process, with a scripted `hermes` on PATH."""

    def ask(self, *events: object, code: int = 0, stderr: str = "", sleep: float = 0) -> tuple[dict[str, str], dict[str, object]]:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = resolve_paths(omh_home=root / "omh", hermes_home=root / "hermes")
            paths.omh_home.mkdir()
            hermes = root / "bin" / "hermes"
            hermes.parent.mkdir()
            hermes.write_text(
                f"#!{sys.executable}\nimport json, os, sys, time\n"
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
        self.assertEqual(self.ask(TEXT, result(text="Sure, here you go"))["status"], "answered")

    def test_a_turn_without_a_reply_is_no_answer_although_hermes_exits_0(self) -> None:
        answer = self.ask(result(text="⚠️ The model returned no reply. Try /retry."))
        self.assertEqual(answer, {"status": "no_answer", "message": "The model returned no reply."})
        self.assertEqual(self.ask()["status"], "no_answer")

    def test_a_failed_turn_gives_hermes_first_sentence(self) -> None:
        answer = self.ask(result(text="The key was refused (401). Run /login."), code=1)
        self.assertEqual(answer, {"status": "no_answer", "message": "The key was refused (401)."})
        answer = self.ask(code=2, stderr="usage: hermes\nhermes: error: unrecognized arguments\n")
        self.assertEqual(answer["message"], "hermes: error: unrecognized arguments")

    def test_a_home_with_no_model_is_told_in_plain_words(self) -> None:
        self.assertEqual(self.ask(result(error="no credentials for a provider"), code=1)["message"], tr("en", "agent_no_model"))

    def test_a_slow_model_is_not_called_broken(self) -> None:
        with patch.object(setup_cmd, "AGENT_ANSWER_LIMIT_SECONDS", 2):
            answer = self.ask(TEXT, result(text="OK"), sleep=30)
        self.assertEqual(answer["status"], "late")
        self.assertIn("may only be slow", answer["message"])

    def test_no_hermes_on_path(self) -> None:
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"PATH": tmp}):
            paths = resolve_paths(omh_home=Path(tmp) / "omh", hermes_home=Path(tmp) / "hermes")
            answer = setup_cmd._ask_agent(paths, "en", setup_cmd._HumanProgress(enabled=False, use_color=False))
        self.assertEqual(answer, {"status": "no_answer", "message": tr("en", "agent_no_hermes")})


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
        # state.json is the log of the last setup, not a setting.
        return {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file() and p.name != "state.json"}

    def test_no_answer_keeps_the_install_and_has_its_own_exit_code(self) -> None:
        for status, code in (("answered", 0), ("no_answer", 4), ("late", 4), ("stopped", 4)):
            with self.subTest(status=status):
                exit_code, stdout, stderr = run_cli(self.base, agent=status)
                payload = json.loads(stdout)
                self.assertEqual((exit_code, payload["ok"], payload["agent_answer"]["status"]), (code, code == 0, status), stderr)
                self.assertTrue((self.root / ".hermes" / "plugins" / "omh" / "plugin.yaml").exists())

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
        with patch("omh.system.targets.utc_now", return_value="2099-01-01T00:00:00Z"):
            self.assertEqual(run_cli(self.base)[0], 0)
        self.assertEqual({name for name, data in self.files().items() if before.get(name) != data}, set())
        self.assertEqual(run_cli([*self.base, "--default-executor", "claude-code"])[0], 0)
        after = json.loads(profile.read_text(encoding="utf-8"))
        self.assertEqual((after["default_executor"], after["update_check"]), ("claude-code", {"mode": "notify"}))


if __name__ == "__main__":
    unittest.main()
