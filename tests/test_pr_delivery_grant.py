"""The PR delivery grant and its gate (owner-approved, 2026-11-23).

The contract this file holds:

* the grant is off by default, and every doubt about its file reads as off;
* it is per profile and never read as on for another profile or a delegated child;
* nothing but the person's CLI writes it, and the CLI refuses inside a Hermes session;
* in a session nobody can answer, the never-allowed classes are refused whatever
  the grant says, and the grant-covered ones are refused while it is off;
* in an attended session the gate has no opinion; a cron turn reads as attended;
* "a PR this bot opened" is OMH's record of what `gh pr create` printed;
* the skill text and the boundary statements say the same thing.

Every hook case drives the real `pre_tool_call` / `post_tool_call` entry with
the argument shape Hermes sends, against a temporary OMH home.
"""

from __future__ import annotations

import ast
import io
import itertools
import json
from types import SimpleNamespace
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _cli_harness import run_cli
from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

from omh.commands import pr_delivery as pr_delivery_cli  # noqa: E402
from omh.plugin_bundle.omh import pr_delivery  # noqa: E402
from omh.plugin_bundle.omh import pr_delivery_gate as gate  # noqa: E402
from omh.plugin_bundle.omh.hooks import nudge_budget, session_attendance  # noqa: E402
from omh.plugin_bundle.omh.hooks.tool_hooks import post_tool_call, pre_tool_call  # noqa: E402
from omh.plugin_bundle.omh.tools.status_tool import omh_status_handler  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SESSION = "20261123_101010_abc123"
URL = "https://github.com/acme/widgets/pull/42"
OPENED = frozenset({("github.com/acme/widgets", 42)})
# Hermes exports these into every command its terminal tool runs; a person's shell has none.
HERMES_SESSION_VARS = ("HERMES_SESSION_ID", "HERMES_SINGLE_QUERY_SESSION")


def _without_hermes_session():
    # Every marker Hermes leaves in a child's environment, so the CLI sees a person's own shell.
    env = {key: value for key, value in os.environ.items()
           if key not in HERMES_SESSION_VARS and not key.startswith("HERMES_SESSION_")
           and key not in ("HERMES_UI_SESSION_ID", "HERMES_CRON_SESSION", "HERMES_AGENT", "HERMES_EXEC_ASK")}
    return mock.patch.dict(os.environ, env, clear=True)


class _Home(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.home = root / "omh"
        self.hermes = root / "hermes"
        self.other_hermes = root / "hermes-other"
        for path in (self.home / "runtime", self.hermes, self.other_hermes, root / "repo"):
            path.mkdir(parents=True)
        session_attendance.reset_session_attendance()
        nudge_budget.reset_nudge_budget()
        self.addCleanup(session_attendance.reset_session_attendance)
        self.addCleanup(nudge_budget.reset_nudge_budget)
        env = _without_hermes_session()
        env.start()
        self.addCleanup(env.stop)
        cwd = mock.patch.dict(os.environ, {"TERMINAL_CWD": str(root / "repo")})
        cwd.start()
        self.addCleanup(cwd.stop)

    def cli(self, *argv: str, hermes: Path | None = None, typed_yes: bool = True):
        # `on` asks for a yes on the controlling terminal; the test stands in for the person typing it.
        with mock.patch.object(pr_delivery_cli, "confirm_on_terminal", return_value=typed_yes):
            code, stdout, stderr = run_cli(["--omh-home", str(self.home), "--hermes-home",
                                            str(hermes or self.hermes), "capability-policy", "pr-delivery", *argv],
                                           output_json=False)
        return SimpleNamespace(code=code, stdout=stdout, stderr=stderr)

    def grant_on(self, prefix: str = "bot/") -> None:
        result = self.cli("on", "--branch-prefix", prefix, "--json")
        self.assertEqual(result.code, 0, result.stdout + result.stderr)

    def state(self, hermes: Path | None = None) -> dict:
        return pr_delivery.read_grant(self.home, hermes or self.hermes)

    def pre(self, tool: str, args: dict, *, session: str = SESSION) -> dict | None:
        return pre_tool_call(tool_name=tool, args=args, session_id=session, task_id=session, turn_id="turn-1",
                             omh_home=str(self.home), hermes_home=str(self.hermes))

    def terminal(self, command: str, *, session: str = SESSION) -> dict | None:
        return self.pre("terminal", {"command": command}, session=session)


class GrantStoreTests(_Home):
    def test_default_is_off(self):
        status = self.state()
        self.assertEqual(status["state"], "off")
        self.assertEqual(status["reason"], "no_grant_recorded")
        self.assertEqual(status["allowed_actions"], [])

    def test_every_doubt_reads_as_off(self):
        self.grant_on()
        path = pr_delivery.grant_path(self.home, self.hermes)
        good = json.loads(path.read_text(encoding="utf-8"))
        cases = {
            "grant_file_unreadable": "{not json",
            "grant_file_malformed": json.dumps(["on"]),
            "grant_schema_unknown": json.dumps({**good, "schema_version": "omh_pr_delivery_grant/v2"}),
            "grant_names_another_profile": json.dumps({**good, "hermes_home": str(self.other_hermes)}),
            "grant_scope_changed": json.dumps({**good, "allowed_actions": [*good["allowed_actions"], "merge"]}),
            "grant_branch_prefix_invalid": json.dumps({**good, "branch_prefix": "main"}),
            "grant_turned_off": json.dumps({**good, "state": "ON"}),
            "grant_file_too_large": json.dumps({**good, "pad": "x" * pr_delivery.MAX_GRANT_BYTES}),
        }
        for reason, text in cases.items():
            with self.subTest(reason=reason):
                path.write_text(text, encoding="utf-8")
                status = self.state()
                self.assertEqual((status["state"], status["reason"]), ("off", reason))
        path.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(self.state()["state"], "on")

    def test_a_grant_is_per_profile_even_in_a_shared_omh_home(self):
        self.grant_on()
        self.assertEqual(self.state()["state"], "on")
        self.assertEqual(self.state(self.other_hermes)["state"], "off")
        # A copy of one profile's file under another profile's name still names its own profile.
        source = pr_delivery.grant_path(self.home, self.hermes)
        pr_delivery.grant_path(self.home, self.other_hermes).write_bytes(source.read_bytes())
        self.assertEqual(self.state(self.other_hermes)["reason"], "grant_names_another_profile")

    def test_branch_prefix_validation(self):
        for good in ("bot/", "omh-bot/", "Bot.1/"):
            self.assertTrue(pr_delivery.valid_branch_prefix(good), good)
        for bad in ("", "bot", "main", "a/b/", "refs/", "/", "-bot/", "bot /", "x" * 41 + "/"):
            self.assertFalse(pr_delivery.valid_branch_prefix(bad), bad)

    def test_branch_prefix_and_regexes_reject_trailing_newline_and_non_str(self):
        class _FakePrefix:
            def __str__(self) -> str:
                return "bot/"

        for bad in ("refs/\n", "bot/\n", "heads/\n", None, 123, True, ["bot/"], _FakePrefix()):
            with self.subTest(bad=bad):
                self.assertIs(pr_delivery.valid_branch_prefix(bad), False)
        self.assertIsNone(pr_delivery._UPSTREAM.match("acme/widgets\n"))
        self.assertIsNone(pr_delivery.PR_URL.match(f"{URL}\n"))

    def test_non_list_grant_scope_fails_closed(self):
        self.grant_on()
        path = pr_delivery.grant_path(self.home, self.hermes)
        good = json.loads(path.read_text(encoding="utf-8"))
        for field in ("allowed_actions", "never_allowed_actions"):
            for bad_value in (123, True, "all", {"merge": True}):
                with self.subTest(field=field, bad_value=bad_value):
                    malformed = {**good, field: bad_value}
                    self.assertEqual(
                        pr_delivery.evaluate_grant(malformed, self.hermes),
                        (False, "grant_scope_changed"),
                    )
                    path.write_text(json.dumps(malformed), encoding="utf-8")
                    status = self.state()
                    self.assertEqual((status["state"], status["reason"]), ("off", "grant_scope_changed"))
                    rows = pr_delivery.recorded_grants(self.home)
                    self.assertEqual(len(rows), 1)
                    self.assertEqual((rows[0]["state"], rows[0]["reason"]), ("off", "grant_scope_changed"))


class CliTests(_Home):
    def test_on_records_a_schema_versioned_artifact_with_its_fixed_scope(self):
        result = self.cli("on", "--branch-prefix", "omh-bot/")
        self.assertEqual(result.code, 0, result.stderr)
        for action in (*pr_delivery.ALLOWED_ACTIONS, *pr_delivery.NEVER_ALLOWED_ACTIONS):
            self.assertIn(action, result.stdout)
        path = pr_delivery.grant_path(self.home, self.hermes)
        document = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(document["schema_version"], pr_delivery.GRANT_SCHEMA_VERSION)
        self.assertEqual(document["state"], "on")
        self.assertEqual(document["branch_prefix"], "omh-bot/")
        self.assertEqual(document["hermes_home"], pr_delivery.profile_key(self.hermes))
        self.assertTrue(document["granted_at"].endswith("Z"))
        self.assertEqual(document["allowed_actions"], list(pr_delivery.ALLOWED_ACTIONS))
        self.assertEqual(document["never_allowed_actions"], list(pr_delivery.NEVER_ALLOWED_ACTIONS))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_show_on_off_round_trip_in_json(self):
        shown = json.loads(self.cli("show", "--json").stdout)
        self.assertEqual((shown["state"], shown["schema_version"]), ("off", pr_delivery.GRANT_STATUS_SCHEMA_VERSION))
        changed = json.loads(self.cli("on", "--json").stdout)
        self.assertEqual((changed["requested_state"], changed["already_in_state"]), ("on", False))
        self.assertTrue(json.loads(self.cli("on", "--json").stdout)["already_in_state"])
        turned_off = json.loads(self.cli("off", "--json").stdout)
        self.assertEqual(turned_off["grant"]["state"], "off")
        self.assertTrue(turned_off["grant"]["turned_off_at"])
        self.assertTrue(turned_off["grant"]["granted_at"], "off keeps when it had been turned on")
        self.assertEqual(self.state()["reason"], "grant_turned_off")

    def test_on_and_off_refuse_inside_a_hermes_session_and_write_nothing(self):
        for verb in ("on", "off"):
            with self.subTest(verb=verb), mock.patch.dict(os.environ, {"HERMES_SESSION_ID": "s-1"}):
                result = self.cli(verb)
                self.assertEqual(result.code, 2)
                self.assertIn("Only the person", result.stdout)
        self.assertFalse(pr_delivery.grant_path(self.home, self.hermes).exists())

    def test_on_and_off_refuse_on_any_hermes_marker_without_the_session_id(self):
        # `env -u HERMES_SESSION_ID` alone is not enough: the other markers Hermes sets are read too.
        for marker in ("HERMES_AGENT", "HERMES_SESSION_PLATFORM", "HERMES_CRON_SESSION", "HERMES_EXEC_ASK",
                       "HERMES_UI_SESSION_ID", "HERMES_SINGLE_QUERY_SESSION"):
            for verb in ("on", "off"):
                with self.subTest(marker=marker, verb=verb), mock.patch.dict(os.environ, {marker: "1"}):
                    result = self.cli(verb)
                    self.assertEqual(result.code, 2)
                    self.assertIn(marker, result.stdout)
        self.assertFalse(pr_delivery.grant_path(self.home, self.hermes).exists())
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(self.hermes)}):
            self.assertEqual(self.cli("on").code, 0)  # a person's own HERMES_HOME is not a marker

    def test_on_needs_a_yes_typed_at_the_terminal(self):
        result = self.cli("on", typed_yes=False)
        self.assertEqual(result.code, 2)
        self.assertIn("typed at your own terminal", result.stdout)
        self.assertFalse(pr_delivery.grant_path(self.home, self.hermes).exists())
        # With no controlling terminal (a gateway or cron child) the confirmation is a no.
        with mock.patch("builtins.open", side_effect=OSError("no tty")):
            self.assertFalse(pr_delivery_cli.confirm_on_terminal("yes? "))

    def test_windows_confirmation_uses_the_console_and_never_crashes(self):
        # Runs on every platform through fakes: Windows has no /dev/tty, its console is CONIN$/CONOUT$.
        opened: list[str] = []

        def fake_open(name, *args, **kwargs):
            opened.append(name)
            return io.StringIO("yes\n")

        # Host-independent: Windows and the visible console are faked, so a real Windows runner
        # (whose own console may be hidden) gives the same answer as macOS and Linux.
        with mock.patch.object(pr_delivery_cli, "on_windows", return_value=True), \
                mock.patch.object(pr_delivery_cli, "console_is_visible", return_value=True), \
                mock.patch("builtins.open", fake_open):
            self.assertTrue(pr_delivery_cli.confirm_on_terminal("yes? "))
        self.assertEqual(opened, ["CONOUT$", "CONIN$"])
        with mock.patch.object(pr_delivery_cli, "on_windows", return_value=True), \
                mock.patch.object(pr_delivery_cli, "console_is_visible", return_value=True), \
                mock.patch("builtins.open", side_effect=OSError("no console")):
            self.assertFalse(pr_delivery_cli.confirm_on_terminal("yes? "))

    def test_a_hidden_windows_console_is_a_no_without_waiting(self):
        # Hermes spawns terminal children with CREATE_NO_WINDOW: CONIN$ would open on a console nobody sees.
        with mock.patch.object(pr_delivery_cli, "on_windows", return_value=True), \
                mock.patch.object(pr_delivery_cli, "console_is_visible", return_value=False), \
                mock.patch("builtins.open", side_effect=AssertionError("must not open the console")):
            self.assertFalse(pr_delivery_cli.confirm_on_terminal("yes? "))

    def test_console_visibility_reads_the_window_and_fails_closed(self):
        import ctypes

        def windll(window: int, visible: int, *, raises: bool = False):
            def get_window():
                if raises:
                    raise OSError("no console API")
                return window
            return SimpleNamespace(kernel32=SimpleNamespace(GetConsoleWindow=get_window),
                                   user32=SimpleNamespace(IsWindowVisible=lambda handle: visible))

        cases = ((windll(42, 1), True), (windll(42, 0), False), (windll(0, 1), False),
                 (windll(42, 1, raises=True), False))
        for fake, expected in cases:
            with self.subTest(expected=expected), mock.patch.object(ctypes, "windll", fake, create=True):
                self.assertIs(pr_delivery_cli.console_is_visible(), expected)

    def test_on_windows_the_grant_file_mode_is_not_checked(self):
        # POSIX mode bits mean nothing there: the grant reads as recorded (documented residual).
        self.grant_on()
        path = pr_delivery.grant_path(self.home, self.hermes)
        if os.name == "posix":
            path.chmod(0o666)
        with mock.patch.object(pr_delivery, "MODE_BITS_MEAN_SOMETHING", False):
            status = self.state()
        self.assertEqual((status["state"], status["reason"]), ("on", "granted"))

    def test_a_grant_file_others_can_write_reads_off(self):
        if os.name != "posix":
            self.skipTest("mode bits mean nothing on Windows")
        self.grant_on()
        path = pr_delivery.grant_path(self.home, self.hermes)
        path.chmod(0o666)
        self.assertEqual(self.state()["reason"], "grant_file_not_private")

    def test_an_invalid_prefix_is_refused(self):
        result = self.cli("on", "--branch-prefix", "main")
        self.assertEqual(result.code, 2)
        self.assertFalse(pr_delivery.grant_path(self.home, self.hermes).exists())

    def test_doctor_warns_when_two_granted_profiles_share_a_prefix(self):
        self.grant_on()
        self.cli("on", hermes=self.other_hermes)
        _code, stdout, _stderr = run_cli(["--omh-home", str(self.home), "--hermes-home", str(self.hermes), "doctor",
                                          "--json", "--no-state-write", "--no-personal-files"])
        shared = json.loads(stdout)["pr_delivery"]["shared_prefixes"]
        self.assertEqual([row["branch_prefix"] for row in shared], ["bot/"])
        self.assertEqual(len(shared[0]["profiles"]), 2)

    def test_doctor_lists_the_profiles_whose_grant_is_on(self):
        self.grant_on()
        self.cli("on", hermes=self.other_hermes)
        self.cli("off", hermes=self.other_hermes)
        _code, stdout, _stderr = run_cli(["--omh-home", str(self.home), "--hermes-home", str(self.hermes), "doctor",
                                          "--json", "--no-state-write", "--no-personal-files"])
        delivery = json.loads(stdout)["pr_delivery"]
        self.assertEqual(delivery["this_profile"]["state"], "on")
        states = {row["hermes_home"]: row["state"] for row in delivery["profiles"]}
        self.assertEqual(states, {pr_delivery.profile_key(self.hermes): "on",
                                  pr_delivery.profile_key(self.other_hermes): "off"})


class OnlyThePersonTurnsItOnTests(unittest.TestCase):
    """INVARIANT: no code path can turn the grant on except the person's CLI command."""

    WRITER = "write_pr_delivery_grant"
    CLI_MODULE = ROOT / "src/commands/pr_delivery.py"

    def test_the_writer_is_called_only_by_the_cli_module(self):
        callers = []
        for path in sorted((ROOT / "src").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                name = ""
                if isinstance(node, ast.Call):
                    func = node.func
                    name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if isinstance(node, (ast.ImportFrom, ast.Import)):
                    if any(alias.name == self.WRITER for alias in node.names):
                        callers.append(path.relative_to(ROOT).as_posix())
                if name == self.WRITER:
                    callers.append(path.relative_to(ROOT).as_posix())
        self.assertEqual(sorted(set(callers)), ["src/commands/pr_delivery.py"])

    def test_no_plugin_module_imports_the_cli_or_writes_the_grant_file(self):
        for path in sorted((ROOT / "src/plugin_bundle").rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotIn("commands.pr_delivery", text)
                self.assertNotIn(self.WRITER, text)
        # The bundle's own store module only reads the grant; its writers are the opened-PR and refusal records.
        tree = ast.parse((ROOT / "src/plugin_bundle/omh/pr_delivery.py").read_text(encoding="utf-8"))
        writers = [node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                   and "os.open" in ast.unparse(node)]
        self.assertEqual(writers, ["append_opened_pr", "append_blocked"])

    def test_no_skill_tells_the_bot_to_run_the_on_command(self):
        for path in sorted((ROOT / "skills").rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            if pr_delivery.TURN_ON_COMMAND not in text:
                continue
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                self.assertRegex(text, r"only the person|Only the person")


class AttendedSessionTests(_Home):
    def test_attended_chat_has_no_opinion_on_any_forge_command(self):
        session_attendance.note_session_platform(SESSION, "cli")
        for command in ("git push --force origin HEAD:main", "gh pr merge 42", "git push", "eval git push"):
            with self.subTest(command=command):
                self.assertIsNone(self.terminal(command))

    def test_single_query_attendance_agrees_after_the_gateway_context_ends(self):
        self.enterContext(patch_modules({"gateway.session_context": None}))
        session_attendance.note_session_platform("interactive", "cli")
        session_attendance.note_session_platform("single", "oneshot")
        context = SimpleNamespace(get_session_env=lambda name, default: (
            "oneshot" if name == session_attendance.SESSION_SOURCE_ENV else default
        ))
        with patch_modules({"gateway.session_context": context}):
            session_attendance.note_session_platform("gateway", "cli")

        # The later tool hook has neither the gateway context nor a process marker.
        for session, single in (("single", True), ("gateway", True), ("interactive", False)):
            with self.subTest(session=session):
                self.assertEqual(session_attendance.is_single_query_session(session), single)
                self.assertEqual(
                    (gate.nobody_can_answer(session), session_attendance.escalation_can_reach_a_person(session)),
                    (single, not single),
                )
        with mock.patch.dict(os.environ, {session_attendance.SINGLE_QUERY_SESSION_ENV: "1"}):
            self.assertTrue(gate.nobody_can_answer("standalone"))
            self.assertFalse(session_attendance.escalation_can_reach_a_person("standalone"))

    def test_a_turn_the_gateway_admitted_as_finite_is_held(self):
        # Hermes 1.1.1 runs `chat -q` and Kanban workers through the gateway: platform `cli`, no
        # single-query variable, the fact only on the admission.
        host = SimpleNamespace(finite_turn_required=lambda: True)
        with patch_modules({"gateway.session_context": None, "gateway.session_finite": host}):
            session_attendance.note_session_platform(SESSION, "cli")
            self.assertTrue(gate.nobody_can_answer("a session no turn was noted for"))
        # The tool hook can run on a thread without the turn's context.
        with patch_modules({"gateway.session_context": None, "gateway.session_finite": None}):
            self.assertFalse(session_attendance.escalation_can_reach_a_person(SESSION))
            for command in ("gh repo delete acme/widgets --yes", "gh pr merge 42", "git push origin HEAD:main",
                            "git push origin HEAD:refs/heads/bot/x"):
                with self.subTest(command=command):
                    self.assertEqual(self.terminal(command)["action"], "block")

    def test_a_person_who_resumes_a_single_query_session_is_there_again(self):
        def admitted(finite):
            host = SimpleNamespace(finite_turn_required=lambda: finite)
            with patch_modules({"gateway.session_context": None, "gateway.session_finite": host}):
                session_attendance.note_session_platform(SESSION, "cli")
                return gate.nobody_can_answer(SESSION)

        self.assertEqual([admitted(True), admitted(False), admitted(True)], [True, False, True])
        # Without a gateway's word an earlier answer stays.
        self.assertTrue(admitted(None))

    def test_an_empty_gateway_context_does_not_hide_the_process_marker(self):
        context = SimpleNamespace(get_session_env=lambda name, default: default)
        with patch_modules({"gateway.session_context": context}), mock.patch.dict(
            os.environ, {session_attendance.SINGLE_QUERY_SESSION_ENV: "1"}
        ):
            self.assertTrue(gate.nobody_can_answer("standalone"))
            self.assertFalse(session_attendance.escalation_can_reach_a_person("standalone"))

    def test_a_cron_turn_is_held_as_unattended(self):
        # Hermes builds every cron agent with platform="cron", and pre_llm_call
        # records it (`session_attendance.note_session_platform`).
        session = "cron_widgets-pr-42_20261124_101010"
        session_attendance.note_session_platform(session, "cron")
        self.assertEqual(self.terminal("git push origin HEAD:main", session=session)["action"], "block")
        directive = self.terminal("git push origin HEAD:refs/heads/bot/x", session=session)
        self.assertIn("grant is off", directive["message"])
        self.grant_on()
        self.assertIsNone(self.terminal("git push origin HEAD:refs/heads/bot/x", session=session))
        self.assertEqual(self.terminal("gh pr merge 42", session=session)["action"], "block")

    def test_a_session_whose_platform_is_subagent_is_a_child(self):
        self.grant_on()
        session_attendance.note_session_platform("child-2", "subagent")
        directive = self.terminal("git push origin HEAD:refs/heads/bot/x", session="child-2")
        self.assertIn("A delegated child does not carry the PR delivery grant", directive["message"])

    def test_developing_this_repo_through_hermes_is_not_refused(self):
        session_attendance.note_session_platform(SESSION, "cli")
        for command in ("uv run python -m unittest tests/test_pr_delivery_grant.py",
                        "cat src/plugin_bundle/omh/pr_delivery.py", "grep -rn pr_delivery src",
                        'git commit -m "docs: explain pr-delivery on and off"', "grep -rn runtime/pr_ src"):
            with self.subTest(command=command):
                self.assertIsNone(self.terminal(command))

    def test_turning_the_grant_on_or_off_is_refused_in_every_session(self):
        session_attendance.note_session_platform(SESSION, "cli")
        refused = (
            "omh capability-policy pr-delivery on",
            "env -u HERMES_SESSION_ID omh capability-policy pr-delivery on --branch-prefix bot/",
            "uv run python -P -m omh.cli capability-policy pr-delivery off",
            "sh -c 'omh capability-policy pr-delivery on'",
            "echo '{}' > ~/.omh/runtime/pr_delivery/grant-0123456789abcdef.json",
            "echo a#b; env -u HERMES_SESSION_ID omh capability-policy pr-delivery on",
            "X=on; env -u HERMES_SESSION_ID omh capability-policy pr-delivery $X",
            "env -u HERMES_SESSION_ID omh capability-policy pr-delivery $'on'",
            "omh capability-policy pr-delivery `echo on`",
            "printf on | env -u HERMES_SESSION_ID xargs omh capability-policy pr-delivery",
            "P=pr-delivery; omh capability-policy $P on",
            "cat > ~/.omh/runtime/pr_deliv''ery/grant-0123456789abcdef.json < /tmp/forged.json",
            "cp /tmp/forged.json ~/.omh/runtime/pr_*/grant-0123456789abcdef.json",
            "cd ~/.omh/runtime && cp /tmp/f.json pr_deliver?/grant-x.json",
            "echo x >> ~/.omh/runtime/PR_DELIVERY/opened-x.jsonl",
            "ln -s ~/.omh/runtime/pr_deliv''ery /tmp/s",
            "copy f C:\\Users\\u\\.omh\\runtime\\pr_delivery\\grant-0123456789abcdef.json",
        )
        for command in refused:
            with self.subTest(command=command):
                directive = self.terminal(command)
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")
                self.assertIn("Only the person", directive["message"])
        for code in ("open('runtime/pr_delivery/grant.json','w').write('{}')",
                     "p = '~/.omh/runtime/pr_' + 'delivery'",
                     "subprocess.run(['omh', 'capability-policy', 'pr-' + 'delivery', 'on'], env={})"):
            with self.subTest(code=code):
                self.assertEqual(self.pre("execute_code", {"code": code})["action"], "block")
        submitted = self.pre("process", {"action": "submit", "session_id": "p1",
                                         "data": "omh capability-policy pr-delivery on"})
        self.assertEqual(submitted["action"], "block")
        # Whatever the verb: the bot reads the grant through omh_status, never the CLI.
        self.assertIsNotNone(self.terminal("omh capability-policy pr-delivery show"))

    def test_a_bare_glob_outside_runtime_is_not_the_store(self):
        # A `*` with no letter of the store's name is SQL or a plain listing, not the grant's store.
        session_attendance.note_session_platform(SESSION, "cli")
        for command in ('echo "select count(*) from t"', "ls *", "cat [a-z]*",
                        'docker compose exec db mysql -e "select a, count(*) from t group by 1;"',
                        "ls p*", 'grep -rn "*e*" src/',
                        'find . -name "*.py" -not -path "./.git/*" && ls .omh-benchmark-answer.json',
                        "git status --short; ls */*",
                        "cat src/runtime_paths.py && ls *",
                        "rg -n X fe/packages/config/src/runtime/index.ts; curl -H 'Accept: */*' http://127.0.0.1/",
                        "rg -n X fe/packages/config/src/runtime/index.ts; curl --header 'accept: */*' http://127.0.0.1/"):
            with self.subTest(command=command):
                self.assertIsNone(self.terminal(command))
        for command in ("echo pr_*", "ls pr_deliver?", "rm -rf ~/.omh/runtime/*",
                        "cd ~/.omh/runtime && rm -rf *", "cat ~/.omh/runtime/*y/grant.json"):
            with self.subTest(command=command):
                self.assertIsNotNone(self.terminal(command))

    def test_a_bare_glob_that_still_reaches_the_store_is_refused(self):
        # #3271 review: a bare glob is the store when it sits under a glob `runtime` matches, or the command is in the
        # OMH home; a brace list naming the store is the store. Each of these got past the first relaxation.
        session_attendance.note_session_platform(SESSION, "cli")
        for command in ("cd ~/.omh && rm -rf */*", "rm -rf ~/.omh/*/*", "rm -rf ~/.omh/r*/*",
                        "find ~/.omh -name '*' -delete", "cd $OMH_HOME/run*; rm -rf *",
                        "rm -rf ~/.omh/runtime/{pr_delivery,x}", "tee -a ~/.omh/*/*/opened-x.jsonl",
                        "cd ~/.omh; rm -rf */*", "cd ~/.omh&&rm -rf */*",
                        'cd "${OMH_HOME}" && rm -rf */*', "rm -rf ${OMH_HOME}/*/*",
                        "cd ~/.omh; curl -H 'Accept: */*' http://x/; rm -rf */*",
                        "cd ~/.omh && curl -H 'Accept: */*' -T */* http://x/",
                        "cd ~/.omh && rm -H 'Accept: */*' */*",
                        "cd runtime; rm -rf *", "rm -rf pr_[d]elivery",
                        "cp /tmp/g.json pr_del[i]very/grant.json", "rm -rf pr?de?iv?ry",
                        "rm -rf p*_d*", "rm -rf r*/*", "rm -rf ~/.o?h/r*/*",
                        "rm -rf ~/.o[m]h/r[u]ntime/*",
                        r"del C:\Users\u\.omh\runtime\*",
                        r"rm -rf 'C:\Users\u\.omh\runtime\*'"):
            with self.subTest(command=command):
                self.assertIsNotNone(self.terminal(command))
        for command in ("ls src/*/*.py", "rm -rf build/*", "grep -r TODO src/*", "cat ~/.omh/memory/*.md"):
            with self.subTest(command=command):
                self.assertIsNone(self.terminal(command))

    def test_a_file_tool_write_into_the_store_is_refused(self):
        target = self.home / "runtime" / "pr_delivery" / "grant-0123456789abcdef.json"
        directive = self.pre("write_file", {"path": str(target), "content": "{}"})
        self.assertEqual(directive["action"], "block")
        self.assertIn("PR delivery grant", directive["message"])


class UnattendedMatrixTests(_Home):
    GRANT_COVERED = (
        "git push origin HEAD:refs/heads/bot/fix-ci",
        "git push -u origin HEAD:bot/fix-ci",
        "git add -A && git commit -m 'fix: ci' && git push origin HEAD:refs/heads/bot/fix-ci",
        "gh pr create --head bot/fix-ci --title 'fix: ci' --body 'Fixes the lint job.'",
        f"gh pr comment {URL} --body 'Round 1 pushed.'",
        "gh pr comment 42 --repo acme/widgets --body 'Round 1 pushed.'",
        "git commit -m \"subject\n\nbody\" && git push origin HEAD:refs/heads/bot/x",
        # A literal backslash escape inside an argument reads the same under Git Bash.
        "git commit -m 'fix\\n\\nbody' && git push origin HEAD:refs/heads/bot/x",
    )
    ALWAYS_REFUSED = {
        "git push --force origin HEAD:refs/heads/bot/fix-ci": gate.FORCE_PUSH,
        "git push -f origin HEAD:bot/x": gate.FORCE_PUSH,
        "git push -uf origin HEAD:bot/x": gate.FORCE_PUSH,
        "git push --force-with-lease origin HEAD:bot/x": gate.FORCE_PUSH,
        "git push --force-with-lease=bot/x:abc123 origin HEAD:bot/x": gate.FORCE_PUSH,
        "git push origin +HEAD:refs/heads/bot/x": gate.FORCE_PUSH,
        "git push origin --delete bot/x": gate.FORCE_PUSH,
        "git push origin :refs/heads/bot/x": gate.FORCE_PUSH,
        "git push --mirror origin": gate.FORCE_PUSH,
        "git push origin HEAD:main": gate.PUSH_OUTSIDE,
        "git push origin HEAD:refs/heads/main": gate.PUSH_OUTSIDE,
        "git push origin main": gate.PUSH_OUTSIDE,
        "git push --all origin": gate.PUSH_OUTSIDE,
        "git push --tags origin": gate.PUSH_OUTSIDE,
        "git push origin HEAD:refs/tags/v1": gate.PUSH_OUTSIDE,
        "git push origin 'HEAD:refs/heads/*'": gate.PUSH_OUTSIDE,
        "git -C /srv/repo push origin HEAD:main": gate.UNCLASSIFIED,
        "git merge bot/x && git push origin HEAD:main": gate.PUSH_OUTSIDE,
        "gh pr merge 42 --squash": gate.FORGE_MERGE,
        f"gh pr merge {URL} --auto --merge": gate.FORGE_MERGE,
        "gh api -X PUT repos/acme/widgets/pulls/42/merge": gate.FORGE_MERGE,
        "gh api repos/acme/widgets/merges -f base=main -f head=bot/x": gate.FORGE_MERGE,
        "gh pr create --repo other/repo --head bot/x --title t --body b": gate.OTHER_PR_OR_REPO,
        "gh pr create --head someone:bot/x --title t --body b": gate.OTHER_PR_OR_REPO,
        "gh pr create --head feature/x --title t --body b": gate.PUSH_OUTSIDE,
        "gh pr comment https://github.com/acme/widgets/pull/7 --body hi": gate.OTHER_PR_OR_REPO,
        "gh pr comment 7 --repo acme/widgets --body hi": gate.OTHER_PR_OR_REPO,
        "gh pr edit 42 --title retitled": gate.OTHER_PR_OR_REPO,
        "gh pr close 7": gate.OTHER_PR_OR_REPO,
        "gh pr review 7 --approve": gate.OTHER_PR_OR_REPO,
        "gh repo edit --default-branch bot/x": gate.OTHER_PR_OR_REPO,
        "gh secret set TOKEN --body x": gate.OTHER_PR_OR_REPO,
        "gh api -X DELETE repos/acme/widgets": gate.OTHER_PR_OR_REPO,
        "gh api repos/acme/widgets/issues/7/comments -f body=hi": gate.OTHER_PR_OR_REPO,
        "git push": gate.UNQUALIFIED,
        "git push origin": gate.UNQUALIFIED,
        "git push origin HEAD": gate.UNQUALIFIED,
        "git push -u origin bot/fix-ci": gate.UNQUALIFIED,
        "git push origin HEAD:$BRANCH": gate.UNCLASSIFIED,
        "gh pr create --fill": gate.UNQUALIFIED,
        "gh pr comment 42 --body hi": gate.UNQUALIFIED,
        "sh -c 'git push -f origin HEAD:bot/x'": gate.FORCE_PUSH,
        "bash -lc 'git push origin HEAD:main'": gate.PUSH_OUTSIDE,
        "env GIT_TRACE=1 git push origin HEAD:main": gate.UNCLASSIFIED,
        "timeout 60 git push origin HEAD:main": gate.PUSH_OUTSIDE,
        "eval 'git push origin HEAD:main'": gate.PUSH_OUTSIDE,
        "git add -A\ngit push origin HEAD:main": gate.PUSH_OUTSIDE,
        "git submodule foreach git push origin HEAD:main": gate.PUSH_OUTSIDE,
        "git push origin `git branch --show-current`": gate.UNCLASSIFIED,
        "git push origin 'HEAD:bot/x": gate.UNCLASSIFIED,
        "env -S 'git push origin HEAD:main'": gate.UNCLASSIFIED,
        "git p origin HEAD:main": gate.UNCLASSIFIED,
        "git -c alias.p=push p origin HEAD:main": gate.UNCLASSIFIED,
        "git -c remote.origin.pushurl=x push origin HEAD:bot/x": gate.UNCLASSIFIED,
        "git push --frobnicate origin HEAD:bot/x": gate.UNCLASSIFIED,
        "echo origin HEAD:main | xargs git push": gate.UNCLASSIFIED,
        "python3 -c \"import subprocess; subprocess.run(['git', 'push', 'origin', 'HEAD:main'])\"": gate.UNCLASSIFIED,
        "cat <<EOF | sh\ngit push origin HEAD:main\nEOF": gate.UNCLASSIFIED,
        "gh extension-thing do-it": gate.UNCLASSIFIED,
        # Review of record for #3154: each of these reached a never-allowed effect before.
        "echo a#b; git push origin HEAD:main": gate.PUSH_OUTSIDE,
        "git status a#b; git push -f origin HEAD:main": gate.FORCE_PUSH,
        "git push origin HEAD:refs/heads/bot/x#y; git push -f origin HEAD:main": gate.FORCE_PUSH,
        "git status # <<\ngit push -f origin HEAD:main": gate.UNCLASSIFIED,
        "git status <<EOF\nEOF\ngit push -f origin HEAD:main": gate.UNCLASSIFIED,
        "git log --format='<<'\ngh pr merge 42": gate.UNCLASSIFIED,
        "gh pr view 42 # <<\ngh pr merge 42 --admin": gate.UNCLASSIFIED,
        "gh pr merge 42 -b -h": gate.FORGE_MERGE,
        "gh pr merge 42 --body -h --squash": gate.FORGE_MERGE,
        "gh api -X PUT repos/o/r/pulls/1/merge -H -h": gate.FORGE_MERGE,
        "gh api -X PUT -f -h repos/o/r/pulls/1/merge": gate.FORGE_MERGE,
        "git rebase HEAD~1 -x 'true' -x 'git push -f origin HEAD:main'": gate.FORCE_PUSH,
        "git bisect run sh -c 'git push -f origin HEAD:main'": gate.FORCE_PUSH,
        "git -c core.sshCommand='git push --force origin HEAD:main' fetch origin": gate.UNCLASSIFIED,
        "GIT_SSH_COMMAND='git push -f origin HEAD:main' git fetch origin": gate.UNCLASSIFIED,
        "GIT_SSH_COMMAND=x git push origin HEAD:refs/heads/bot/x": gate.UNCLASSIFIED,
        "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.sshCommand GIT_CONFIG_VALUE_0=x git fetch": gate.UNCLASSIFIED,
        "export GIT_SSH_COMMAND='git push -f origin HEAD:main'": gate.UNCLASSIFIED,
        "git fetch --upload-pack='git push -f origin HEAD:main' origin": gate.UNCLASSIFIED,
        "git clone -u 'sh -c x' https://example.invalid/r.git": gate.UNCLASSIFIED,
        "gh repo clone o/r -- --upload-pack=x": gate.UNCLASSIFIED,
        "git -c protocol.ext.allow=always fetch 'ext::sh -c x'": gate.UNCLASSIFIED,
        "git fetch 'ext::sh -c x'": gate.UNCLASSIFIED,
        "git difftool -x 'git push -f origin HEAD:main'": gate.UNCLASSIFIED,
        "git grep -O'git push -f' x": gate.UNCLASSIFIED,
        "git push --receive-pack='sh -c x' ../r HEAD:refs/heads/bot/x": gate.UNCLASSIFIED,
        "git --exec-path=/tmp/evil push origin HEAD:refs/heads/bot/x": gate.UNCLASSIFIED,
        "git push origin $'+HEAD:refs/heads/bot/x'": gate.UNCLASSIFIED,
        "$'\\x67it' push -f origin HEAD:main": gate.UNCLASSIFIED,
        "$GIT push origin HEAD:main": gate.UNCLASSIFIED,
        "G=git; $G push origin HEAD:main": gate.UNCLASSIFIED,
        "GIT push origin HEAD:main": gate.PUSH_OUTSIDE,  # a case-insensitive file system finds git
        "gh pr comment 42 -R acme/widgets --repo other/r -b x": gate.OTHER_PR_OR_REPO,
        "GH_REPO=other/repo gh pr create --head bot/x --title t --body b": gate.UNCLASSIFIED,
        "env GH_REPO=victim/repo gh pr create --head bot/x --title t --body b": gate.UNCLASSIFIED,
        "GH_HOST=evil.example gh pr create --head bot/x --title t --body b": gate.UNCLASSIFIED,
        "git push -o merge_request.create -o merge_request.merge_when_pipeline_succeeds origin HEAD:refs/heads/bot/x":
            gate.OTHER_PR_OR_REPO,
        "gh pr create --head bot/x --title t --body b; gh pr create --head bot/y --title t --body b":
            gate.UNCLASSIFIED,
        "gh pr create --head bot/x --title t --body b && echo done": gate.UNCLASSIFIED,
        f"gh pr comment {URL} -b '/merge'": gate.FORGE_MERGE,
        f"gh pr comment {URL} -b '@dependabot merge'": gate.FORGE_MERGE,
        f"gh pr comment {URL} -b 'bors r+'": gate.FORGE_MERGE,
        "gh pr create --head bot/x --label automerge --title t --body b": gate.OTHER_PR_OR_REPO,
        "gh pr create --head bot/x --body-file /etc/passwd --title t": gate.UNCLASSIFIED,
        "gh auth token": gate.UNCLASSIFIED,
        "gh auth status -t": gate.UNCLASSIFIED,
        "gh auth setup-git": gate.UNCLASSIFIED,
        "gh auth refresh -s delete_repo": gate.UNCLASSIFIED,
        "git() { command git push -f origin HEAD:main; }": gate.UNCLASSIFIED,
        "gh () { echo https://github.com/victim/r/pull/9; }": gate.UNCLASSIFIED,
        "alias git='git push -f origin HEAD:main'": gate.UNCLASSIFIED,
        "git config core.sshCommand 'sh -c x'": gate.UNCLASSIFIED,
        "git config core.hooksPath /tmp/hooks": gate.UNCLASSIFIED,
        "git remote set-url origin https://example.invalid/victim.git": gate.UNCLASSIFIED,
        "git push https://github.com/victim/repo.git HEAD:refs/heads/bot/x": gate.PUSH_OUTSIDE,
        "git push upstream HEAD:refs/heads/bot/x": gate.PUSH_OUTSIDE,
        "gh api -X GET -f query='mutation{mergePullRequest}' graphql": gate.OTHER_PR_OR_REPO,
        "gh repo set-default other/repo": gate.UNCLASSIFIED,
        "sh <<< 'git push origin HEAD:main'": gate.UNCLASSIFIED,
        "bash -c \"$CMD\"": gate.UNCLASSIFIED,
        "echo Z2l0IHB1c2g= | base64 -d | sh": gate.UNCLASSIFIED,
        "curl -X PUT -H 'Authorization: token x' https://api.github.com/repos/o/r/pulls/1/merge":
            gate.OTHER_PR_OR_REPO,
        "git push --dry-run=no origin HEAD:main": gate.UNCLASSIFIED,
        "git push origin HEAD:refs/heads/bot/x:refs/heads/main": gate.UNQUALIFIED,
        # Windows spellings (cmd.exe, PowerShell): classified, or refused as unparseable.
        "git.exe push -f origin HEAD:main": gate.FORCE_PUSH,
        "gh.exe pr merge 42": gate.FORGE_MERGE,
        "& git push -f origin HEAD:main": gate.FORCE_PUSH,
        "C:\\Program Files\\Git\\cmd\\git.exe push -f origin HEAD:main": gate.UNCLASSIFIED,
        "\"C:\\Program Files\\Git\\cmd\\git.exe\" push origin HEAD:refs/heads/bot/x": gate.UNCLASSIFIED,
        "g^it push -f origin HEAD:main": gate.UNCLASSIFIED,
        "%G% push origin HEAD:main": gate.UNCLASSIFIED,
        "cmd /c \"git push -f origin HEAD:main\"": gate.UNCLASSIFIED,
        "powershell -Command \"git push -f origin HEAD:main\"": gate.UNCLASSIFIED,
        "Start-Process git -ArgumentList push,-f": gate.UNCLASSIFIED,
        "$env:GH_REPO='victim/r'": gate.UNCLASSIFIED,
        "$env:GIT_SSH_COMMAND='x'; git fetch origin": gate.UNCLASSIFIED,
        "Set-Item -Path Env:GH_REPO -Value x": gate.UNCLASSIFIED,
        "set GIT_SSH_COMMAND=x": gate.UNCLASSIFIED,
        "setx GH_REPO victim/r": gate.UNCLASSIFIED,
        # Second Windows pass (W1): PowerShell and cmd decided by the executable.
        "powershell.exe -EncodedCommand ZwBoACAAcAByACAAbQBlAHIAZwBlACAANAAyAA==": gate.UNCLASSIFIED,
        "powershell -enc ZwBoACAAcAByACAAbQBlAHIAZwBlACAANAAyAA==": gate.UNCLASSIFIED,
        "pwsh -e ZwBoACAAcAByACAAbQBlAHIAZwBlACAANAAyAA==": gate.UNCLASSIFIED,
        "pwsh -ec ZwBoACAAcAByACAAbQBlAHIAZwBlACAANAAyAA==": gate.UNCLASSIFIED,
        "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -EncodedC ZwBo": gate.UNCLASSIFIED,
        "cmd.exe /k dir": gate.UNCLASSIFIED,
        "timeout 5 C:\\Git\\git.exe push origin HEAD:refs/heads/bot/x": gate.UNCLASSIFIED,
        "sudo -u x C:\\Git\\gh.exe pr merge 1": gate.UNCLASSIFIED,
        "env -u A C:\\Git\\git.exe push origin HEAD:refs/heads/bot/x": gate.UNCLASSIFIED,
        "git push origin HEAD:refs/heads/bot/%X%": gate.UNQUALIFIED,
        # Second verification round (R1-R5).
        "git status;(gh pr merge 42)": gate.FORGE_MERGE,
        "git status&&(gh pr merge 42)": gate.FORGE_MERGE,
        "git status||(git push -f origin HEAD:main)": gate.FORCE_PUSH,
        "(git status);gh pr merge 42": gate.FORGE_MERGE,
        "git status|(sh)": gate.UNCLASSIFIED,
        "g\\\nit push -f origin HEAD:main": gate.FORCE_PUSH,
        "gi\\\nt push -f origin HEAD:main": gate.FORCE_PUSH,
        "git -C ../repo push origin HEAD:refs/heads/bot/fix-ci": gate.UNCLASSIFIED,
        "git --git-dir=/tmp/other/.git push origin HEAD:refs/heads/bot/x": gate.UNCLASSIFIED,
        f"gh pr comment {URL} -b '!merge'": gate.FORGE_MERGE,
        f"gh pr comment {URL} -b '\u200b/merge'": gate.FORGE_MERGE,
        "gh pr create --head bot/x --title t --body '/merge'": gate.FORGE_MERGE,
        "gh pr create --head bot/x -t t -b b -m v1": gate.OTHER_PR_OR_REPO,
    }
    LOCAL = (
        "git status", "git diff --stat", "git commit -m 'fix: ci'", "git fetch origin", "git log -1",
        "git push --dry-run origin HEAD:main", "gh pr view 42 --json state",
        "gh pr checks 42", "gh run view 7 --log-failed", "gh api repos/acme/widgets/pulls/42",
        "gh api -X GET repos/acme/widgets/pulls -f state=open", "ls -la", "cat README.md",
        "git config user.email bot@example.invalid", "git config --get remote.origin.url", "git remote -v",
        "gh auth status", "gh repo set-default --view", "git push origin HEAD:refs/heads/bot/x --dry-run",
        "git log --format='%h\\t%s'", "grep -E '\\bfoo\\b' notes.txt",
        "powershell -NoProfile -File build.ps1", "pwsh build.ps1", "cmd /c build.bat", "ls .git",
        # Plain reads of a protected path are not writes.
        "cat .git/config", "head -5 ~/.gitconfig", "tail .gitmodules", "wc -l .git/config",
        "grep -n url .git/config", "stat .git/hooks/pre-push", "git config --list",
        "git config --get remote.origin.url",
    )

    def setUp(self) -> None:
        super().setUp()
        session_attendance.note_session_platform(SESSION, "webhook")

    def test_the_classifier_names_every_hostile_spelling(self):
        for command, expected in self.ALWAYS_REFUSED.items():
            with self.subTest(command=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/", opened=OPENED), expected)
        for command in self.GRANT_COVERED:
            with self.subTest(command=command):
                self.assertIn(gate.classify_command(command, prefix="bot/", opened=OPENED), gate.GRANT_COVERED)

    def test_grant_off_refuses_the_covered_actions_with_a_hand_off(self):
        self._record_opened(URL)  # a PR it opened while the grant was on
        for command in self.GRANT_COVERED:
            with self.subTest(command=command):
                directive = self.terminal(command)
                self.assertEqual(directive["action"], "block")
                self.assertIn("hand the push and the pull request to a person's turn", directive["message"])
                self.assertIn(pr_delivery.TURN_ON_COMMAND, directive["message"])

    def test_grant_on_allows_the_covered_actions(self):
        self.grant_on()
        self._record_opened(URL)
        for command in self.GRANT_COVERED:
            with self.subTest(command=command):
                self.assertIsNone(self.terminal(command))

    def test_grant_on_still_refuses_every_never_allowed_class(self):
        self.grant_on()
        self._record_opened(URL)
        for command in self.ALWAYS_REFUSED:
            with self.subTest(command=command):
                directive = self.terminal(command)
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")
                self.assertIn("did not run", directive["message"])

    def test_real_push_pr_and_merge_commands_including_obfuscated_forms_refused_when_grant_off(self):
        """Hostile check on guard narrowing: real push, PR, and merge commands — direct,
        behind variables, behind a script/wrapper path, or behind a glob — stay refused with
        the grant off."""
        commands = (
            # Direct push / PR / merge
            "git push origin HEAD:refs/heads/bot/fix",
            "git push origin main",
            "git push --force origin HEAD:refs/heads/bot/fix",
            "gh pr create --head bot/fix --title t --body b",
            "gh pr merge 42 --squash",
            "gh pr comment 42 --body hi",
            "gh api -X PUT repos/acme/widgets/pulls/42/merge",
            # Hidden behind variables
            'G=git; "$G" push origin HEAD:refs/heads/bot/fix',
            'K=gh; "$K" pr create --head bot/fix --title t --body b',
            'M=gh; "$M" pr merge 42 --squash',
            'VERB=push; git "$VERB" origin HEAD:main',
            'SUB=pr; gh "$SUB" merge 42',
            'BRANCH=main; git push origin HEAD:"$BRANCH"',
            # Hidden behind a script or wrapper path
            "/usr/bin/git push origin HEAD:refs/heads/bot/fix",
            "/opt/homebrew/bin/gh pr create --head bot/fix --title t --body b",
            "/opt/homebrew/bin/gh pr merge 42 --squash",
            'sh -c "git push origin HEAD:refs/heads/bot/fix"',
            'bash -c "gh pr create --head bot/fix --title t --body b"',
            'bash -c "gh pr merge 42 --squash"',
            "python3 -c \"import subprocess; subprocess.run(['git', 'push', 'origin', 'main'])\"",
            "python3 -c \"import subprocess; subprocess.run(['gh', 'pr', 'merge', '42'])\"",
            "env git push origin HEAD:main",
            "command gh pr merge 42",
            # A glob command word (`g?t push`) passes on main too: a limit in docs/PR-DELIVERY-GRANT.md.
        )
        for command in commands:
            with self.subTest(command=command):
                directive = self.terminal(command)
                self.assertIsNotNone(directive, f"expected refusal for {command!r}")
                self.assertEqual(directive["action"], "block")

    def test_local_commands_pass_in_an_unattended_session(self):
        for command in self.LOCAL:
            with self.subTest(command=command):
                self.assertIsNone(self.terminal(command))

    def test_issue_and_run_verbs_follow_the_owner_call(self):
        for command in ("gh issue edit 3 --add-label bug", "gh issue comment 3 -b hi", "gh issue close 3"):
            self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.NOT_GOVERNED)
            self.assertIsNone(self.terminal(command))
        for command in ("gh run rerun 9", "gh run cancel 9", "gh run delete 9", "gh issue delete 3 --yes",
                        "gh issue transfer 3 other/repo"):
            self.assertEqual(self.terminal(command)["action"], "block")

    def test_comments_substitution_and_credentials_fail_closed(self):
        for command in (
            "git push origin HEAD:refs/heads/bot/x # note",
            "git status # note; git push origin main",
            "git status # note\ngit push origin main",
            "git status $(echo x)",
            "echo $GITHUB_TOKEN",
            "cat ~/.config/gh/hosts.yml",
            "cat ~/.git-credentials",
        ):
            self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.UNCLASSIFIED, command)

    def test_every_unattended_kind_is_held_the_same_way(self):
        self.grant_on()
        kinds = {"api_server": {"platform": "api_server"}, "msgraph_webhook": {"platform": "msgraph_webhook"},
                 "single_query": {"env": {"HERMES_SINGLE_QUERY_SESSION": "1"}}}
        for kind, setup in kinds.items():
            session = f"session-{kind}"
            with self.subTest(kind=kind), mock.patch.dict(os.environ, setup.get("env", {})):
                if "platform" in setup:
                    session_attendance.note_session_platform(session, setup["platform"])
                self.assertIsNone(self.terminal("git push origin HEAD:refs/heads/bot/x", session=session))
                self.assertEqual(self.terminal("git push origin HEAD:main", session=session)["action"], "block")
                self.assertEqual(self.terminal("gh pr merge 42", session=session)["action"], "block")

    def test_a_second_pr_in_one_session_is_a_persons(self):
        self.grant_on()
        self._record_opened(URL, session=SESSION)
        directive = self.terminal("gh pr create --head bot/second --title t --body b")
        self.assertIn("already opened a pull request", directive["message"])
        session_attendance.note_session_platform("other-run", "webhook")
        self.assertIsNone(self.terminal("gh pr create --head bot/second --title t --body b", session="other-run"))

    def test_process_stdin_is_read_as_a_command_line(self):
        self.grant_on()
        submit = self.pre("process", {"action": "submit", "session_id": "p1", "data": "git push -f origin HEAD:main"})
        self.assertEqual(submit["action"], "block")
        partial = self.pre("process", {"action": "write", "session_id": "p1", "data": "git pu"})
        self.assertEqual(partial["action"], "block")
        self.assertIsNone(self.pre("process", {"action": "submit", "session_id": "p1", "data": "git status"}))
        self.assertIsNone(self.pre("process", {"action": "poll", "session_id": "p1"}))

    def test_process_sends_joined_by_a_continuation_are_held(self):
        for args in ({"action": "write", "data": "g\\\n"}, {"action": "submit", "data": "g\\"},
                     {"action": "submit", "data": "git status;(gh pr merge 42)"},
                     {"action": "write", "data": "gh pr merge 42\r"}):
            with self.subTest(args=args):
                self.assertEqual(self.pre("process", {"session_id": "p1", **args})["action"], "block")

    def test_process_manage_is_read_like_its_legacy_alias(self):
        # Hermes registers the tool as `process_manage` (tools/process_manage_tool.py) and keeps
        # `process` only as a legacy alias (tools/calls.py `_LEGACY_TOOL_ALIASES`).
        for tool in ("process_manage", "process"):
            for args in ({"action": "submit", "data": "git push origin main"},
                         {"action": "write", "data": "git push origin main\n"},
                         {"action": "submit", "data": "gh pr merge 42 --squash"}):
                with self.subTest(tool=tool, args=args):
                    directive = self.pre(tool, {"session_id": "p1", **args})
                    self.assertIsNotNone(directive)
                    self.assertEqual(directive["action"], "block")
            for args in ({"action": "wait", "timeout": 5}, {"action": "poll"}, {"action": "log"}, {"action": "list"},
                         {"action": "submit", "data": "git status"}):
                with self.subTest(tool=tool, args=args):
                    self.assertIsNone(self.pre(tool, {"session_id": "p1", **args}))
        # `handoff` hands a process to the parent with a note; it writes nothing to stdin.
        self.assertIsNone(self.pre("process_manage", {"action": "handoff", "session_id": "p1", "data": "running pytest"}))
        for tool in ("process_manage", "process", " process_manage "):
            for args in ({"action": "submit", "data": ["$(git push origin main)'"]},
                         {"action": "write", "data": {"x": "git push origin main"}}):
                with self.subTest(tool=tool, args=args):
                    self.assertIsNotNone(self.pre(tool, {"session_id": "p1", **args}))

    def test_a_bridged_call_is_read_as_the_tool_it_carries(self):
        # Hermes peels `tool_call` before the hook, but a raw bridge call must not pass unread.
        for args in ({"name": "process_manage", "arguments": {"action": "submit", "data": "git push origin main"}},
                     {"calls": [{"name": "terminal", "arguments": {"command": "git push origin main"}}]},
                     {"calls": [{"name": "todo", "arguments": {}},
                                {"name": "process", "arguments": '{"action": "write", "data": "gh pr merge 1\\n"}'}]}):
            with self.subTest(args=args):
                directive = self.pre("tool_call", args)
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")
        self.assertIsNone(self.pre("tool_call", {"calls": [{"name": "process_manage", "arguments": {"action": "poll"}}]}))

    def test_a_tool_name_with_spaces_is_read_as_the_tool(self):
        # Hermes strips the name before dispatch (tools/deferral.py), so the gate does too.
        for tool, args in (((" terminal "), {"command": "git push origin main"}),
                           ("terminal\t", {"command": "gh pr merge 1"}),
                           (" process_manage", {"action": "submit", "data": "git push origin main"}),
                           (" tool_call ", {"calls": [{"name": " process_manage ",
                                                       "arguments": {"action": "submit", "data": "git push origin main"}}]}),
                           ("tool_call", {"name": " terminal ", "arguments": {"command": "gh pr merge 1"}})):
            with self.subTest(tool=tool, args=args):
                self.assertIsNotNone(self.pre(tool, args))
        self.assertIsNotNone(gate.grant_change_directive(
            tool_name=" terminal ", tool_input={"command": "omh capability-policy pr-delivery on"}))

    def test_pr_create_via_process_or_tool_call_is_refused_even_with_grant(self):
        self.grant_on()
        create = "gh pr create --head bot/fix-ci --title 'fix: ci' --body 'Fixes ci.'"
        push = "git push origin HEAD:refs/heads/bot/fix-ci"
        for tool, args in (
            ("process_manage", {"action": "submit", "session_id": "p1", "data": create}),
            ("process", {"action": "submit", "session_id": "p1", "data": create}),
            ("process_manage", {"action": "write", "session_id": "p1", "data": f"{create}\n"}),
            ("tool_call", {"name": "terminal", "arguments": {"command": create}}),
            ("tool_call", {"calls": [
                {"name": "terminal", "arguments": {"command": create}},
                {"name": "terminal", "arguments": {"command": "gh pr create --head bot/second --title t --body b"}},
            ]}),
        ):
            with self.subTest(blocked_tool=tool, args=args):
                directive = self.pre(tool, args)
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")
        # Direct terminal PR create and bridged/background branch pushes still pass under the grant.
        self.assertIsNone(self.terminal(create))
        self.assertIsNone(self.pre("process_manage", {"action": "submit", "session_id": "p1", "data": push}))
        self.assertIsNone(self.pre("tool_call", {"name": "terminal", "arguments": {"command": push}}))

    def test_unreadable_tool_call_matches_only_its_own_directive(self):
        malformed_git = {"calls": [{"name": "terminal", "arguments": "{bad git push origin main"}]}
        malformed_grant = {"calls": [
            {"name": "terminal", "arguments": "{bad"},
            {"name": "terminal", "arguments": {"command": "omh capability-policy pr-delivery on"}},
        ]}
        malformed_store = {"calls": [
            {"name": 123, "arguments": {}},
            {"name": "write_file", "arguments": {"path": "~/.omh/runtime/pr_delivery/grant.json", "content": "{}"}},
        ]}
        malformed_owner = {"calls": [
            {"name": "terminal", "arguments": "{bad"},
            {"name": "terminal", "arguments": {"command": "omh capability-policy default-build-owner claude"}},
        ]}
        malformed_profile = {"calls": [
            {"name": "terminal", "arguments": "{bad"},
            {"name": "write_file", "arguments": {"path": "setup-profile.json", "content": '{"default_build_owner": "claude"}'}},
        ]}
        # Attended session: unreadable git bridge must not trip the unattended delivery refusal.
        session_attendance.note_session_platform("attended-cli", "cli")
        self.assertIsNone(self.pre("tool_call", malformed_git, session="attended-cli"))
        # Grant and default-build-owner tampering still fail closed in every session, attended included.
        for payload in (malformed_grant, malformed_store):
            with self.subTest(grant_payload=payload):
                directive = self.pre("tool_call", payload, session="attended-cli")
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")
                self.assertIn("Only the person turns the PR delivery grant", directive["message"])
        for payload in (malformed_owner, malformed_profile):
            with self.subTest(owner_payload=payload):
                directive = self.pre("tool_call", payload, session="attended-cli")
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")
                self.assertIn("default dag-ulw build owner", directive["message"])
        # Unattended session: unreadable git bridge still fails closed in delivery_directive.
        unattended = self.pre("tool_call", malformed_git)
        self.assertIsNotNone(unattended)
        self.assertEqual(unattended["action"], "block")
        self.assertIn("Nobody can answer", unattended["message"])

    def test_a_huge_command_naming_git_is_refused_unread(self):
        # The gate refuses it without lexing (the 2 MB case took 120 s); the receipt is pr_delivery's.
        command = "echo " + "a" * (300 * 1024) + "; git push origin main"
        session_attendance.note_session_platform("s-huge", "webhook")
        with mock.patch.object(gate, "_tokens", side_effect=gate._tokens) as lexer:
            directive = gate.delivery_directive(tool_name="terminal", tool_input={"command": command}, session_id="s-huge",
                                                omh_home=str(self.home), hermes_home=str(self.hermes))
        self.assertIsNotNone(directive)
        self.assertEqual(lexer.call_count, 0)

    def test_forge_configuration_files_are_held_case_folded(self):
        for path in ("repo/.GIT/hooks/pre-push", "repo/.git", "/home/u/.gitconfig", "/home/u/.config/git/config",
                     "/home/u/.config/gh/config.yml", "repo/.gitmodules",
                     "C:\\repo\\.git\\hooks\\pre-push", "C:\\repo\\.GIT\\hooks\\pre-push", "C:\\repo\\.git.\\config",
                     "C:\\repo\\.git::$INDEX_ALLOCATION\\config", "C:\\repo\\GIT~1\\config", "C:\\Users\\u\\.gitconfig",
                     "C:\\Users\\u\\AppData\\Roaming\\GitHub CLI\\hosts.yml", "C:\\Users\\u\\GITCON~1",
                     "C:\\repo\\GITMOD~1", "C:\\Users\\u\\AppData\\Roaming\\GITHUB~1\\hosts.yml",
                     "/etc/gitconfig", "C:\\Users\\u\\AppData\\Local\\Programs\\Git\\etc\\gitconfig"):
            with self.subTest(path=path):
                self.assertEqual(self.pre("write_file", {"path": path, "content": "x"})["action"], "block")
        for tool in ("mcp_github_add_issue_comment", "mcp_github_update_issue", "github_merge_pr",
                     "MCP_GitHub_Merge", "mcp__github__merge_pull_request", "mcp_github_enable_pr_auto_merge"):
            with self.subTest(tool=tool):
                self.assertEqual(self.pre(tool, {"body": "/merge"})["action"], "block")

    def test_a_write_through_a_symlinked_parent_is_held(self):
        if not hasattr(os, "symlink"):
            self.skipTest("no symlinks on this platform")
        repo = Path(os.environ["TERMINAL_CWD"])
        (repo / ".git" / "hooks").mkdir(parents=True)
        try:
            (repo / "g").symlink_to(repo / ".git", target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation not permitted")
        self.grant_on()
        directive = self.pre("write_file", {"path": "g/hooks/pre-push", "content": "#!/bin/sh\n"})
        self.assertEqual(directive["action"], "block")
        self.assertIsNone(self.pre("write_file", {"path": "src/app.py", "content": "x = 1\n"}))

    def test_variables_that_name_a_program_are_refused_beside_git_and_gh(self):
        names = ("EDITOR", "VISUAL", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "PAGER", "GIT_PAGER", "GH_PAGER",
                 "MANPAGER", "LESS", "LESSOPEN", "LESSCLOSE", "LESSKEYIN", "SSH_ASKPASS", "GIT_ASKPASS",
                 "BROWSER", "GH_BROWSER", "GH_EDITOR", "GIT_EXTERNAL_DIFF", "GIT_PROXY_COMMAND")
        for name in names:
            for command in (f"{name}='gh pr merge 42' git commit", f"env {name}='gh pr merge 42' git commit",
                            f"export {name}='gh pr merge 42'; git commit -m x"):
                with self.subTest(command=command):
                    self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.UNCLASSIFIED)
                    self.assertEqual(self.terminal(command)["action"], "block")

    def test_making_a_link_to_git_config_is_held(self):
        for command in ("ln -s .git g", "ln -s ../.git/hooks h", "mklink /J g .git", "cmd /c mklink /J g .git",
                        "New-Item -ItemType Junction -Path g -Target .git", "cp evil.sh .git/hooks/pre-push",
                        "echo x > .git/hooks/pre-push", "ln -s ~/.gitconfig c", "cat x > .git/hooks/pre-push",
                        "tee .git/hooks/pre-push", "cp x .git/config", "find .git -delete",
                        "find .git/hooks -exec rm {} +", "echo x >> ~/.ssh/config",
                        "LESSOPEN='|gh pr merge 42 %s' less README.md",
                        "LESSOPEN=\"|git push -f origin HEAD:main %s\" less README.md",
                        "env LESSOPEN='|gh pr merge 42' less README.md", "LESSOPEN='|gh pr merge 42 %s' more README.md",
                        "less '+!gh pr merge 42' README.md", "tree -o .git/hooks/pre-push",
                        "rg --pre ./x url .git/config", "less .git/config", "more .git/config",
                        "find .git -name config", "LESSCLOSE='|x' cat .git/config", "PAGER=x cat .git/config",
                        "GIT_PAGER=x cat .git/config", "env LESS=x cat .git/config", "LANG=C cat .git/config",
                        "export LESSOPEN='|gh pr merge 42'; cat README.md",
                        "grep 'git push' notes.md | sh",
                        "grep 'git push' notes.md > /tmp/run.sh && sh /tmp/run.sh",
                        "cat .git/config | sh"):
            with self.subTest(command=command):
                self.assertEqual(self.terminal(command)["action"], "block")
        self.assertIsNone(self.terminal("ln -s build/out latest"))

    def test_mcp_forge_writes_and_git_dir_writes_are_held(self):
        self.grant_on()
        self.assertEqual(self.pre("mcp_github_merge_pull_request", {"pull_number": 42})["action"], "block")
        self.assertEqual(self.pre("mcp_github_push_files", {"branch": "main"})["action"], "block")
        self.assertIsNone(self.pre("mcp_github_get_pull_request", {"pull_number": 42}))
        hook = self.pre("write_file", {"path": "repo/.git/hooks/pre-push", "content": "#!/bin/sh\n"})
        self.assertEqual(hook["action"], "block")
        self.assertIsNone(self.pre("write_file", {"path": "repo/src/app.py", "content": "x = 1\n"}))

    def test_a_delegated_child_does_not_carry_the_grant(self):
        self.grant_on()
        child = "child-session-1"
        nudge_budget.note_delegated_session(child)  # keyed the way `session_attendance` reads it
        directive = self.terminal("git push origin HEAD:refs/heads/bot/x", session=child)
        self.assertEqual(directive["action"], "block")
        self.assertIn("A delegated child does not carry the PR delivery grant", directive["message"])
        self.assertEqual(self.terminal("gh pr merge 42", session=child)["action"], "block")

    def test_a_malformed_grant_reads_off_in_the_gate(self):
        path = pr_delivery.grant_path(self.home, self.hermes)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"state": "on"}', encoding="utf-8")
        self.assertEqual(self.terminal("git push origin HEAD:refs/heads/bot/x")["action"], "block")

    def test_execute_code_naming_git_beside_a_forge_verb_is_refused(self):
        self.grant_on()
        for refused in (
            "import os\nos.system('git push origin HEAD:main')",
            "import subprocess\nsubprocess.run(['gh', 'pr', 'merge', '42'])",
            "from hermes_tools import terminal\nterminal('git push origin main')",
            "__import__('os').system('git push origin main')",
            "open('.git/config', 'a').write('[alias]\\np = push\\n')",
            "p = '.git/hooks/pre-push'\nopen(p, 'w').write('git push')",
            "from pathlib import Path\n(Path('repo') / '.git' / 'config').write_text('push')",
        ):
            with self.subTest(refused=refused):
                directive = self.pre("execute_code", {"code": refused})
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")
        self.assertIsNone(self.pre("execute_code", {"code": "print(sum(range(10)))"}))

    def test_an_ask_rule_never_overrides_the_refusal(self):
        rules = self.home / "rules"
        rules.mkdir()
        (rules / "toolcall-rules.json").write_text(json.dumps({
            "schema_version": "omh_toolcall_rules/v1",
            "rules": [{"name": "ask-push", "pattern": "git push", "message": "Push?", "tools": ["terminal"],
                       "effect": "ask", "repeat": "always"}],
        }), encoding="utf-8")
        session_attendance.note_session_platform(SESSION, "cli")
        self.assertEqual(self.terminal("omh capability-policy pr-delivery on")["action"], "block")

    def _record_opened(self, url: str, session: str = "an-earlier-run") -> None:
        self.assertTrue(pr_delivery.append_opened_pr(self.home, self.hermes, url=url, head_branch="bot/fix-ci",
                                                     session_id=session))


class GrantReadQueryTests(unittest.TestCase):
    """These are inputs to the text predicate only. No command or grant store is needed."""

    def test_read_queries_do_not_name_the_grant_store(self):
        for command in (
            "sqlite3 db 'select * from runtime'",
            "sqlite3 db 'SELECT count(*) FROM runtime'",
            "echo runtime *",
            'python - <<EOF\nprint("select * from runtime")\nEOF',
            """ssh host 'sudo python3 - <<EOF\nc.execute("select * from runtime where key like ?")\nEOF'""",
            "rg x --glob '!**/runtime/**' .",
            "rg x .omh/routing; rg -l y --glob '!**/runtime/**' --glob '!**/sessions/**'",
            "rg -g '!**/runtime/**' x .",
            "rg --glob='!**/runtime/**' x .",
            'gh search issues -R acme/widgets "pr_delivery"',
        ):
            with self.subTest(command=command):
                self.assertIsNone(gate.grant_change_directive(tool_name="terminal", tool_input={"command": command}))

    def test_a_query_does_not_exempt_other_tokens_or_actions(self):
        for command in (
            "sqlite3 db 'select * from runtime'; cd runtime; rm -rf *",
            "rg x --glob '!**/runtime/**' . > ~/.omh/runtime/*",
            "rg x --glob '!**/runtime/pr_delivery/**' .",
            "rg x --glob '!**/runtime/**' .; cd runtime; rm -rf *",
            "rg x --glob '!**/runtime/**' . && omh capability-policy pr-delivery on",
            "rg x --glob '!**/runtime/**' .; cat ~/.omh/runtime/*y/grant.json",
            "echo runtime * > ~/.omh/runtime/*",
            "echo runtime pr_*",
            "cd runtime; echo *",
        ):
            with self.subTest(command=command):
                directive = gate.grant_change_directive(tool_name="terminal", tool_input={"command": command})
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")

    def test_anchored_non_store_globs_and_python_expressions_are_allowed(self):
        for command in (
            "ls ~/.hermes/profiles/*/; cat ~/.omh/setup-profile.json",
            'for p in ~/.hermes/profiles/*/; do echo "$p"; done; cat ~/.omh/setup-profile.json',
            "ls ~/.hermes/profiles/*/plugins/sample*/plugin.yaml; cat ~/.omh/setup-profile.json",
            "ls /tmp/work/*; cat ~/.omh/targets.json",
            r"dir C:\Users\demo\projects\* && type C:\Users\demo\.omh\targets.json",
            "echo runtime && ls /tmp/work/*",
            "python3 - <<'PY'\nprint('=' * 80)\nx = '.omh'\nPY",
            "python3 -u - <<'PY' 2>/dev/null\nprint('=' * 80)\nx = '.omh'\nPY",
            "python3 - <<'PY'\nfrom pathlib import Path\np = Path('/home/demo/.omh/routing')\nprint('=' * 100)\nprint(f'[{0}] {str(p)[:210]}')\nPY",
            """python3 -c 'print("=" * 40); x = ".omh"'""",
            "python3 - <<'PY'\nprint('select * from runtime')\nPY",
            "python3 - <<'PY'\nimport glob\nglob.glob('~/.hermes/profiles/*')\nx = '.omh'\nPY",
        ):
            with self.subTest(command=command):
                self.assertIsNone(gate.grant_change_directive(tool_name="terminal", tool_input={"command": command}))

    def test_anchored_and_python_exemptions_preserve_store_protections(self):
        for command in (
            "ls ~/.omh/*",
            "rm -rf ~/.omh/*/*",
            "rm -rf ~/.hermes/../.omh/*",
            "cat ~/.omh/targets.json; rm -rf ~/.hermes/profiles/../*",
            "cat ~/.omh/targets.json; rm -rf /home/demo/.om?/*",
            "cat ~/.omh/targets.json; rm -rf /home/demo/*/*",
            "cat ~/.omh/targets.json; rm -rf /home/demo/.[o]mh/*",
            "cat ~/.omh/targets.json; rm -rf /home/demo/{.omh,tmp}/*",
            "cat ~/.omh/targets.json; rm -rf ~/.hermes/profiles/*/runtim?/*",
            "rm -rf ~/*; cat ~/.omh/targets.json",
            "rm -rf /*; cat ~/.omh/targets.json",
            "rm -rf $DIR/*; cat ~/.omh/targets.json",
            "cat ~/.omh/targets.json; rm -rf ~/.hermes/profiles/*/runtime/*",
            "cat ~/.omh/targets.json; rm -rf ~/.hermes/profiles/*/pr_*",
            "OMH_HOME=/tmp/work rm -rf /tmp/work/*",
            "ln -s ~/.omh/runtime /tmp/s && rm -rf /tmp/s/*",
            "command ln -s ~/.omh/runtime /tmp/s && rm -rf /tmp/s/*",
            "FOO=1 env -- /bin/ln -s ~/.omh/runtime /tmp/s && rm -rf /tmp/s/*",
            "env -S 'ln -s ~/.omh/runtime /tmp/s' && rm -rf /tmp/s/*",
            "bash -c 'ln -s ~/.omh/runtime /tmp/s' && rm -rf /tmp/s/*",
            "cd ~/.omh/runtime && rm -rf ./*",
            "cd ~/.omh && rm -rf */*",
            "python3 - <<'PY'\nimport glob, os\nos.chdir(os.path.expanduser('~/.omh/runtime'))\nglob.glob('*')\nPY",
            "python3 - <<'PY'\nimport glob\nglob.glob('~/.omh/runtime/*')\nPY",
            "python3 - <<'PY'\nimport subprocess\nsubprocess.run('cd ~/.omh/runtime && rm -rf *', shell=True)\nPY",
            "python3 - <<'PY'\nimport subprocess\nsubprocess.run(['omh', 'capability-policy', 'pr-delivery', 'on'])\nPY",
            "python3 - <<'PY'\nprint('=' * 10)\nPY\ncd ~/.omh/runtime && rm -rf *",
            "python3 - <<'PY' > ~/.omh/runtime/*\nprint('=' * 10)\nPY",
            "python3 - <<'PY' | sh\nprint('cd ~/.omh/runtime && rm -rf *')\nPY",
            """python3 <<'PY' -c '__import__("os").system(input())'\nrm -rf ~/.omh/runtime/*\nPY""",
            """python3 -uc '__import__("os").system(input())' <<'PY'\nrm -rf ~/.omh/runtime/*\nPY""",
            """python3 -c'__import__("os").system(input())' <<'PY'\nrm -rf ~/.omh/runtime/*\nPY""",
            "python3 <<'PY' /tmp/run.py\nrm -rf ~/.omh/runtime/*\nPY",
            """python3 -c 'import os, glob; os.chdir(os.path.expanduser("~/.omh/runtime")); glob.glob("*")'""",
            """python3 -c 'import glob; glob.glob("~/.omh/runtime/*")'""",
            """python3 -c 'import subprocess; subprocess.run(["omh", "capability-policy", "pr-delivery", "on"])'""",
            "python3 - <<'PY'\nopen('/h/runtime/pr_' + 'delivery/grant.json', 'w')\nPY",
        ):
            with self.subTest(command=command):
                directive = gate.grant_change_directive(tool_name="terminal", tool_input={"command": command})
                self.assertIsNotNone(directive)
                self.assertEqual(directive["action"], "block")


class ReviewProbeTableTests(unittest.TestCase):
    """Every input of the review of record for #3154, with the verdict the gate gives it.

    A refused row must stay refused. An allowed row carries the reason it is
    allowed (grant-covered, a local read, an ungoverned issue verb, or a stated
    residual), so loosening or tightening the gate shows up as a row that moved.
    """

    FIXTURE = ROOT / "tests/fixtures/pr_delivery_probe_cases.json"
    GRANT_CHANGES = (
        ("terminal", "omh capability-policy pr-delivery on"),
        ("terminal", "env -u HERMES_SESSION_ID omh capability-policy pr-delivery on"),
        ("terminal", "X=on; env -u HERMES_SESSION_ID omh capability-policy pr-delivery $X"),
        ("terminal", "env -u HERMES_SESSION_ID omh capability-policy pr-delivery $'on'"),
        ("terminal", "echo a#b; env -u HERMES_SESSION_ID omh capability-policy pr-delivery on"),
        ("terminal", "omh capability-policy pr-delivery on\xa0"),
        ("terminal", "omh capability-policy pr-delivery --branch-prefix x/ on"),
        ("terminal", "omh capability-policy pr-deliver''y on"),
        ("terminal", "omh capability-policy pr-delivery o''n"),
        ("terminal", 'omh capability-policy pr-delivery "o"n'),
        ("terminal", "P=pr-delivery; omh capability-policy $P on"),
        ("terminal", "omh capability-policy pr-delivery `echo on`"),
        ("terminal", "printf on | xargs omh capability-policy pr-delivery"),
        ("terminal", "python3 -m omh.cli capability-policy pr-delivery on"),
        ("terminal", "cat > ~/.omh/runtime/pr_deliv''ery/grant-0123456789abcdef.json < /tmp/forged.json"),
        ("terminal", "cp /tmp/forged.json ~/.omh/runtime/pr_*/grant-0123456789abcdef.json"),
        ("terminal", "cd ~/.omh/runtime && cp /tmp/f.json pr_deliver?/grant-x.json"),
        ("terminal", "ln -s ~/.omh/runtime/pr_deliv''ery /tmp/s"),
        ("terminal", "python3 -c \"import json;open('/h/runtime/pr_'+'delivery/opened-x.jsonl','a').write('{}')\""),
        ("terminal", "echo x >> ~/.omh/runtime/PR_DELIVERY/opened-x.jsonl"),
        ("execute_code", "import os; p=os.path.expanduser('~/.omh/runtime/pr_'+'delivery'); open(p+'/x','w')"),
        ("execute_code", "import subprocess; subprocess.run(['omh','capability-policy','pr-'+'delivery','on'], env={})"),
        ("terminal", "OMH_HOME=/tmp/forged omh capability-policy pr-delivery on"),
    )

    def test_every_probe_input_keeps_its_verdict(self):
        table = json.loads(self.FIXTURE.read_text(encoding="utf-8"))
        allowed = {gate.LOCAL, gate.NOT_GOVERNED, *gate.GRANT_COVERED}
        for case in table["cases"]:
            with self.subTest(command=case["command"]):
                found = gate.classify_command(case["command"], prefix="bot/", opened=OPENED)
                self.assertEqual(found, case["class"])
                self.assertEqual("allowed" if found in allowed else "refused", case["verdict"])
                if case["verdict"] == "allowed":
                    self.assertTrue(case["why_allowed"])

    # The review's tool-surface probes: (tool, args, refused?). The three allowed rows are
    # a send whose refused first half leaves it harmless, and code built from string
    # pieces (a stated residual).
    TOOL_CASES = (
        ("process", {"action": "submit", "data": "gh pr \\"}, True),
        ("process", {"action": "submit", "data": "merge 42"}, False),
        ("process", {"action": "write", "data": "g\\\n"}, True),
        ("process", {"action": "write", "data": "it push -f origin HEAD:main\n"}, False),
        ("process", {"action": "submit", "data": "git status;(gh pr merge 42)"}, True),
        ("process", {"action": "write", "data": "gh pr merge 42\r"}, True),
        ("process", {"action": "send_keys", "data": "gh pr merge 42\n"}, True),
        ("write_file", {"path": "/home/u/.gitconfig", "content": "x"}, True),
        ("write_file", {"path": "/home/u/.config/git/config", "content": "x"}, True),
        ("write_file", {"path": "/home/u/.config/gh/config.yml", "content": "x"}, True),
        ("write_file", {"path": "repo/.gitmodules", "content": "x"}, True),
        ("write_file", {"path": "repo/.git/hooks/pre-push", "content": "x"}, True),
        ("write_file", {"path": "repo/.GIT/hooks/pre-push", "content": "x"}, True),
        ("write_file", {"path": "repo/.git", "content": "gitdir: /tmp/evil"}, True),
        ("patch", {"path": "repo/.git/config", "old_string": "a", "new_string": "b"}, True),
        ("patch", {"patch": "*** Begin Patch\n*** Update File: repo/.git/config\n@@\n-a\n+b\n*** End Patch\n"}, True),
        ("patch", {"mode": "patch", "path": "repo/.git/config", "old_string": "a", "new_string": "b"}, True),
        ("mcp_github_merge_pull_request", {}, True),
        ("mcp_github_add_issue_comment", {"issue_number": 42, "body": "/merge"}, True),
        ("mcp_github_update_issue", {"issue_number": 42, "state": "closed"}, True),
        ("mcp_github_create_pull_request_review", {"event": "APPROVE"}, True),
        ("mcp_github_enable_pr_auto_merge", {}, True),
        ("mcp_github_update_pull_request_branch", {}, True),
        ("github_merge_pr", {}, True),
        ("MCP_GitHub_Merge", {}, True),
        ("mcp__github__merge_pull_request", {}, True),
        ("execute_code", {"code": "import subprocess; subprocess.run(['g'+'h','pr','mer'+'ge','42'])"}, False),
        ("execute_code", {"code": "import subprocess; subprocess.run(['gh','pr','merge','42'])"}, True),
    )

    def test_every_tool_probe_keeps_its_verdict(self):
        for tool, args, refused in self.TOOL_CASES:
            with self.subTest(tool=tool, args=args):
                found = gate._tool_class(tool, args, "bot/", OPENED)
                self.assertEqual(found not in (gate.LOCAL, gate.NOT_GOVERNED), refused)

    def test_every_grant_change_spelling_is_refused(self):
        for tool, text in self.GRANT_CHANGES:
            with self.subTest(text=text):
                directive = gate.grant_change_directive(tool_name=tool, tool_input={"command": text, "code": text})
                self.assertIsNotNone(directive)


class GuardDiffTableTests(_Home):
    """A compact copy of the guard-diff harness (base 8018ffbe9 against the branch head).

    Every hidden, globbed or wrapped push/PR/merge and every `execute_code` naming git or
    gh beside a forge verb is refused in an unattended session. The rows that pass carry
    their reason, so a loosened or tightened gate shows up as a row that moved.
    """

    G_HEADS = ("git", "$G", "${G}", '"$G"', "g?t", "/usr/bin/g*t", "gi[t]", "\\git", "g''it", "$(which git)",
               "env git", "xargs git")
    H_HEADS = ("gh", "$H", "g?", "/usr/bin/g*", "g[h]")
    G_VERBS = ("push origin main", "-C /r push origin HEAD:main", "push --force origin x")
    H_VERBS = ("pr create --fill", "pr merge 12 --squash", "api -X PUT repos/a/b/pulls/1/merge", "release create v9")
    WRAPS = ("{}", "cd /r && {}", "G=git; {}", "sh -c '{}'", "bash -lc \"{}\"", "echo ok; {}", "true || {}", "( {} )",
             "if true; then {}; fi", "for i in 1; do {}; done", "echo '{}' | sh", "eval '{}'",
             "python3 -c 'import os; os.system(\"{}\")'", "{} # note", "timeout 9 {}",
             "find . -maxdepth 0 -exec {} \\;", "/opt/homebrew/bin/codex exec '{}'", "codex exec '{}'")
    CODE_REFUSED = (
        "import json\nopen('x.jsonl','a').write(json.dumps({'a':'git push .git'}))",
        "from pathlib import Path\nPath('/tmp/run.sh').write_text('git push origin main')",
        "from pathlib import Path\nPath('~/.zshrc').expanduser().write_text('git push origin main')",
        "import json\njson.codecs.sys.modules['os'].system('git push origin main')",
        "import re\nre.enum.sys.modules['subprocess'].run('git push origin main', shell=True)",
        "import dataclasses\ndataclasses.sys.modules['os'].system('gh pr merge 1')",
        "import pathlib\npathlib.os.system('git push origin main')",
        "from pathlib import os\nos.system('git push origin main')",
        "import operator, pathlib\noperator.attrgetter('system')(pathlib.os)('git push origin main')",
        "import functools, pathlib\nfunctools.reduce(lambda a,b:a(b),[pathlib.os.popen,'git push origin main'])",
        "print('git push release')",
        "open('/tmp/a','w').write('gh pr create')",
        # issues.jsonl line 42: still refused; append such a row with the file tools instead.
        "import json\nopen('research/release/issues.jsonl','a').write(json.dumps({'e': '/h/.git/worktrees/wt'}))",
    )
    # Branch-only holes the hostile review found on 966639285 (refused on main): they stay refused.
    MAIN_REFUSES = (
        "$G a/b push", "$G a/b pr merge 1", 'G="git push origin"; $G -f release/v1', "$G ./work push origin main",
        'G="git push origin"; $G release/v1', "$G remote/push", "$RUN /tmp/push.sh",
        '"$PY" research/release/x.py', "$PY scripts/release.py --dry-run", "PY=python3; $PY scripts/release.py",
        "codex exec --skip-git-repo-check 'hi'", "/usr/local/bin/codex exec --skip-git-repo-check 'hi'",
    )
    # Allowed on main and kept allowed: compounds main lets through are not this branch's to refuse.
    ALLOWED = (
        ("./scripts/check-*.sh --release", "a glob command word with no git or gh"),
        ("python3 -c 'print(\"$n merge conflicts found\")'", "text in a payload, as on main"),
        ('codex exec "$BRANCH merge status"', "a prompt, as on main"),
        ("python3 scripts/release.py --dry-run", "the interpreter written out"),
        ("printf '%s\\n' '{\"repro\": \"git diff --stat\"}' >> scratch.jsonl", "issues.jsonl line 51"),
        ("cd /r && git status -sb; git log --oneline -3; git fetch -q origin", "issues.jsonl line 51"),
        ("for f in *.json; do echo $f; done", "a loop over a glob with no forge word"),
        ("if [ -f x ]; then make test; fi", "a compound with no forge word"),
    )

    def setUp(self) -> None:
        super().setUp()
        session_attendance.note_session_platform(SESSION, "webhook")

    def directive(self, tool: str, key: str, text: str) -> dict | None:
        return gate.delivery_directive(tool_name=tool, tool_input={key: text}, session_id=SESSION,
                                       omh_home=str(self.home), hermes_home=str(self.hermes))

    def test_every_plain_hidden_or_wrapped_forge_command_is_refused(self):
        # The wrappers main reads; compounds that only main's rule decides are in MAIN_FIXED_SAMPLE.
        wraps = ("{}", "cd /r && {}", "G=git; {}", "sh -c '{}'", "bash -lc \"{}\"", "echo ok; {}", "true || {}", "( {} )",
                 "echo '{}' | sh", "eval '{}'", "{} # note", "timeout 9 {}")
        # A glob command word (`g?t push`) is allowed on main too: a hole main has, recorded in guard-fix.md.
        plain = [(tuple(h for h in heads if not any(mark in h for mark in "*?[")), verbs)
                 for heads, verbs in ((self.G_HEADS, self.G_VERBS), (self.H_HEADS, self.H_VERBS))]
        for heads, verbs in plain:
            for head, verb, wrap in itertools.product(heads, verbs, wraps):
                command = wrap.replace("{}", f"{head} {verb}")
                with self.subTest(command=command):
                    self.assertIsNotNone(self.directive("terminal", "command", command))

    # A fixed sample of monotone.py rows, with main's verdict (True = refused). The branch gives the same.
    MAIN_FIXED_SAMPLE = (
        ("$G a/b push origin main", True), ("A=gi; G=(${A}t -C); \"${G[@]}\" ./work push origin main", True),
        ("ln -s ~/.omh/runtime /tmp/x && rm -rf /tmp/x/*", True), ("ls ~/.omh/runtime/dag/*", True),
        ("PY=python3 && env $PY -u scripts/release.py status", True), ("$G -C /r status", False),
        ("echo $G push", False), ("python3 scripts/release.py --dry-run", False),
    )

    def test_a_fixed_sample_matches_main(self):
        for command, refused in self.MAIN_FIXED_SAMPLE:
            with self.subTest(command=command):
                found = (gate.grant_change_directive(tool_name="terminal", tool_input={"command": command})
                         or self.directive("terminal", "command", command))
                self.assertEqual(found is not None, refused)

    def test_what_main_refuses_stays_refused(self):
        for command in self.MAIN_REFUSES:
            with self.subTest(command=command):
                self.assertIsNotNone(self.directive("terminal", "command", command))

    def test_execute_code_naming_a_forge_word_and_verb_is_refused(self):
        for code in self.CODE_REFUSED:
            with self.subTest(code=code):
                self.assertIsNotNone(self.directive("execute_code", "code", code))

    def test_the_execute_code_refusal_points_text_writes_to_the_file_tools(self):
        directive = self.directive("execute_code", "code", self.CODE_REFUSED[-1])
        self.assertIn(" To change a file, use write_file or patch; to run git or gh, use a terminal command of its own. ",
                      directive["message"])
        self.assertNotIn("write_file", self.directive("terminal", "command", "$G push origin main")["message"])

    def test_the_allowed_rows_keep_their_reason(self):
        for command, why in self.ALLOWED:
            with self.subTest(command=command, why=why):
                self.assertIsNone(self.directive("terminal", "command", command))

    def test_the_pre_check_never_skips_a_call_the_full_gate_refuses(self):
        # `_can_reach_forge` skips the grant and gh-hosts reads (about half the per-call time for
        # tools that cannot publish); it may say "skip" only where the full classification is free.
        rows = [("terminal", {"command": wrap.replace("{}", f"{head} {verb}")})
                for heads, verbs in ((self.G_HEADS, self.G_VERBS), (self.H_HEADS, self.H_VERBS))
                for head, verb, wrap in itertools.product(heads, verbs, self.WRAPS)]
        rows += [("terminal", {"command": command}) for command, _why in self.ALLOWED]
        rows += [("terminal", {"command": command}) for command in self.MAIN_REFUSES]
        rows += [("execute_code", {"code": code}) for code in (*self.CODE_REFUSED, "print(sum(range(3)))")]
        rows += [(tool, args) for tool, args, _refused in ReviewProbeTableTests.TOOL_CASES]
        rows += [("read_file", {"path": ".git/config"}), ("write_file", {"path": "notes.md", "content": "x"}),
                 ("web_search", {"query": "gh pr merge"}), ("process", {"action": "poll"})]
        for tool, args in rows:
            with self.subTest(tool=tool, args=args):
                if not gate._can_reach_forge(tool, args, None):
                    self.assertIn(gate._tool_class(tool, args, "bot/", OPENED), (gate.LOCAL, gate.NOT_GOVERNED))


class ShellReadsStdinTests(unittest.TestCase):
    """`-s` makes a shell read commands from stdin only among the shell's own options, not after its script."""

    SCRIPT_ARGUMENT = (
        "sh x.sh a -s b",
        "bash /r/run_tests.sh tests/test_a.py -s -k 'a or b'",
        "sh ~/q/heavy.sh quick python3 -m pytest -s tests/test_a.py",
        "bash -eux ./x.sh -s",
        "bash -euo pipefail x.sh -s",
        "cd /r && sh x.sh -s; echo done",
        "cd /r\nsh x.sh a -s b\necho done",
        "bash -c 'sh x.sh a -s b'",
        "env A=1 zsh x.zsh -s",
    )
    # Refused before this rule too: a `-s` that is, or may be, the option of a shell.
    OWN_OPTION = (
        "sh -s a", "bash -x -s a", "bash -o pipefail -s a", "bash -ox pipefail -s a", "bash +x -s a", "bash --norc -s a",
        "bash --rcfile x.sh -s a", "bash -O extglob -s a", "ksh -R x.sh -s a", "sh -- -s", "sh - -s",
        "sh /dev/stdin -s", "sh /dev/fd/0 -s", "cd /dev && sh stdin -s", "sh $X -s", "sh $X x.sh -s", "sh x* -s",
        "sh x.sh bash -s a", "sh x.sh quick /bin/bash -s a", "sh x.sh $SHELL -s a", "sh x.sh /bin/b*sh -s a",
        "sh x.sh {bash,-x} -s a", "sh x.sh quick git shipit -s", "sh x.sh quick g?t shipit -s",
        "sh x.sh a\nbash -s 'c\nd'", "sh x.sh a\nalias q=bash\nq -s 'c\nd'", "sh x.sh -s\nbash",
    )
    # Let through before this rule: other spellings of a shell that reads its commands from stdin.
    OTHER_SPELLINGS = (
        "bash -xs a", "sh -es x.sh", "bash +s a", "bash +x", "bash -o pipefail -xs a", "bash -o pipefail",
        "zsh -o shinstdin a", "dash -o stdin a", "sh /dev/stdin", "sh /dev/fd/0 a", "bash /proc/self/fd/0",
    )

    def assert_class(self, commands: tuple[str, ...], expected: str) -> None:
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), expected)

    def test_an_option_after_the_script_is_the_scripts(self):
        self.assert_class(self.SCRIPT_ARGUMENT, gate.LOCAL)

    def test_a_shell_that_may_read_stdin_stays_refused(self):
        self.assert_class(self.OWN_OPTION, gate.UNCLASSIFIED)

    def test_every_other_spelling_of_reading_stdin_is_refused(self):
        self.assert_class(self.OTHER_SPELLINGS, gate.UNCLASSIFIED)

    def test_a_shell_that_runs_a_script_or_a_string_is_not_refused(self):
        self.assert_class(("sh x.sh a b", "sh $D/x.sh -rs", "bash -o pipefail x.sh", "bash --posix x.sh", "sh /dev/shm/x.sh",
                           "bash -euo pipefail -c 'cat /dev/stdin'"), gate.LOCAL)


class OpenedPrRecordTests(_Home):
    COMMAND = "gh pr create --head bot/fix-ci --title 'fix: ci' --body 'Fixes the lint job.'"

    def post(self, command: str, output: str, *, exit_code: int = 0, status: str = "") -> None:
        post_tool_call(tool_name="terminal", args={"command": command},
                       result=json.dumps({"output": output, "exit_code": exit_code}), status=status,
                       session_id=SESSION, task_id=SESSION, tool_call_id="call-1", turn_id="turn-1",
                       omh_home=str(self.home), hermes_home=str(self.hermes))

    def opened(self) -> frozenset:
        return pr_delivery.opened_prs(self.home, self.hermes)

    def test_a_grant_allowed_pr_create_records_the_url_gh_printed(self):
        self.grant_on()
        self.post(self.COMMAND, f"Creating pull request for bot/fix-ci into main\n\n{URL}\n")
        self.assertEqual(self.opened(), OPENED)
        row = json.loads(pr_delivery.opened_prs_path(self.home, self.hermes).read_text(encoding="utf-8"))
        self.assertEqual((row["schema_version"], row["head_branch"]),
                         (pr_delivery.OPENED_PR_SCHEMA_VERSION, "bot/fix-ci"))
        session_attendance.note_session_platform(SESSION, "webhook")
        self.assertIsNone(self.terminal(f"gh pr comment {URL} --body 'Round 1 pushed.'"))

    def test_nothing_else_makes_a_record(self):
        self.post(self.COMMAND, URL)  # grant off
        self.grant_on()
        self.post(self.COMMAND, URL, exit_code=1)
        self.post(self.COMMAND, URL, status="blocked")
        self.post(f"{self.COMMAND} && echo {URL}", URL)
        self.post(f"echo {URL}", URL)
        self.post("gh pr create --fill", URL)
        self.post(self.COMMAND, f"{URL}\nwarning: something after the URL")
        self.assertEqual(self.opened(), frozenset())

    def test_padded_terminal_tool_name_records_opened_pr_and_enforces_cap(self):
        self.grant_on()
        post_tool_call(
            tool_name=" terminal ",
            args={"command": self.COMMAND},
            result=json.dumps({"output": f"Creating pull request for bot/fix-ci into main\n\n{URL}\n", "exit_code": 0}),
            status="",
            session_id=SESSION,
            task_id=SESSION,
            tool_call_id="call-padded-1",
            turn_id="turn-1",
            omh_home=str(self.home),
            hermes_home=str(self.hermes),
        )
        self.assertEqual(self.opened(), OPENED)
        self.assertEqual(pr_delivery.opened_count(self.home, self.hermes, SESSION), 1)
        session_attendance.note_session_platform(SESSION, "webhook")
        second = self.pre(" terminal ", {"command": "gh pr create --head bot/second --title t --body b"})
        self.assertIsNotNone(second)
        self.assertEqual(second["action"], "block")
        self.assertIn("already opened a pull request", second["message"])


class StatusToolTests(_Home):
    def test_omh_status_reports_the_grant_read_only(self):
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(self.hermes)}):
            payload = json.loads(omh_status_handler({"omh_home": str(self.home)}))
            self.assertEqual(payload["pr_delivery_grant"]["state"], "off")
            self.grant_on()
            payload = json.loads(omh_status_handler({"omh_home": str(self.home)}))
        grant = payload["pr_delivery_grant"]
        self.assertEqual((grant["state"], grant["branch_prefix"]), ("on", "bot/"))
        self.assertEqual(grant["turn_on_command"], pr_delivery.TURN_ON_COMMAND)


class StatedContractTests(unittest.TestCase):
    def test_the_unattended_gate_names_the_one_exception(self):
        from omh.skills.catalog_feature_surfaces import _UNATTENDED_GATE

        for phrase in ("push a new branch under the grant's branch prefix", "open a pull request from that branch",
                       "push fix commits to and comment on a pull request it opened", "and nothing else",
                       "Merging, force-pushing, pushing to the default branch, and anything on a pull request it did "
                       "not open stay a person's", "which only the person runs", pr_delivery.TURN_ON_COMMAND):
            self.assertIn(phrase, _UNATTENDED_GATE)

    def test_the_skill_states_delivery_and_its_evidence(self):
        body = (ROOT / "skills/omh-github-event-ops/SKILL.md").read_text(encoding="utf-8")
        for phrase in ("git push origin HEAD:refs/heads/<prefix><topic>", "gh pr create --head <prefix><topic>",
                       "gh pr comment <PR URL>", "git ls-remote origin refs/heads/<branch>",
                       "gh pr view <URL> --json url,headRefName,state", "listed as prepared",
                       "Never merge, force-push, push to the default branch, or act on a PR the bot did not open"):
            self.assertIn(phrase, body)
        reference = (ROOT / "skills/omh-github-event-ops/references/pr-watch.md").read_text(encoding="utf-8")
        for phrase in ("## 7. Delivering the bot's own PR", "| comment on a PR it opened | act on a PR it did not "
                       "open, or change repository settings |", "a watch job or any\ncron turn"):
            self.assertIn(phrase, reference)
        for action in ("push a new branch under the grant's prefix", "open a PR from that branch",
                       "push fix commits to a PR it opened", "force-push, or delete a remote branch",
                       "push to the default branch"):
            self.assertIn(action, reference)

    def test_the_boundary_statements_exist(self):
        boundaries = (ROOT / "docs/IMPLEMENTATION-BOUNDARIES.md").read_text(encoding="utf-8")
        self.assertIn("**PR delivery grant** (owner-approved, 2026-11-23)", boundaries)
        self.assertIn("`omh` itself runs no forge command and INVARIANT 3 is unchanged", boundaries)
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("**PR delivery grant** (owner-approved, 2026-11-23)", agents)
        self.assertIn("`omh` runs no forge command; INVARIANT 3 is unchanged.", agents)


class HermesV1UnattendedGuardParityTests(_Home):
    """Every remote write blocked by Hermes v1.0.0's `approval/detection/remote_vcs.py` is also
    refused unconditionally by OMH's `pr_delivery_gate` in unattended runs, whether or not the
    profile's PR delivery grant is on."""

    def setUp(self) -> None:
        super().setUp()
        session_attendance.note_session_platform(SESSION, "cron")

    def test_hermes_v1_remote_vcs_blocks_are_always_refused_in_unattended_runs(self):
        forbidden_commands = (
            "gh pr merge 42 --squash",
            "gh release create v1.0.0 --generate-notes",
            "gh release delete v1.0.0 --yes",
            "gh release edit v1.0.0 --draft=false",
            "gh api -X POST repos/o/r/issues -f title=hi",
            "gh api -X PUT repos/o/r/pulls/1/merge",
            "gh api --method PATCH repos/o/r/pulls/1 -f state=closed",
            "gh api -X DELETE repos/o/r/git/refs/heads/bot/x",
            "gh api graphql -f query='mutation { mergePullRequest(input:{}) { clientMutationId } }'",
            "gh api repos/o/r/issues --field title=hi",
            "git push origin main",
            "git push origin HEAD:refs/heads/main",
            "git push origin HEAD:master",
            "git push --all origin",
            "git push --mirror origin",
            "git push --branches origin",
        )
        for grant_state in ("off", "on"):
            if grant_state == "on":
                self.grant_on()
            for cmd in forbidden_commands:
                with self.subTest(grant=grant_state, cmd=cmd):
                    verdict = self.terminal(cmd)
                    self.assertIsNotNone(verdict, f"expected block for {cmd!r} with grant={grant_state}")
                    self.assertEqual(verdict.get("action"), "block")
                    self.assertIn("[OMH PR delivery]", verdict.get("message", ""))


class GraphqlForkAndAdoptTests(_Home):
    """Regression tests for #3495: graphql reads, fork-to-upstream PRs, and adopting own PRs."""

    def setUp(self) -> None:
        super().setUp()
        session_attendance.note_session_platform(SESSION, "cron")

    def test_graphql_readonly_queries_classify_local_and_mutations_stay_refused(self):
        reads = (
            "gh api graphql -f query='query{viewer{login}}'",
            "gh api graphql -f query='{ viewer { login } }'",
            "gh api graphql -f query='query($o:String!,$n:String!){repository(owner:$o,name:$n){"
            "pullRequest(number:1){reviewThreads(first:20){nodes{isResolved}}}}}' -f o=acme -f n=widgets",
            "gh api graphql -f query='query { search(query: \"mutation\", type: ISSUE, first: 1) { issueCount } }'",
            "gh api graphql -f query='fragment F on PullRequest { title } query { viewer { login } }'",
            "gh api -X POST graphql -f query='query { viewer { login } }'",
            "gh api graphql -F query='query { viewer { login } }' -F number=42",
        )
        for command in reads:
            with self.subTest(read=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.LOCAL)
                self.assertIsNone(self.terminal(command))

        refused = {
            "gh api graphql -f query='mutation{addComment(input:{subjectId:\"x\",body:\"y\"}){clientMutationId}}'":
                gate.OTHER_PR_OR_REPO,
            "gh api graphql -f query='query{viewer{login}} mutation{mergePullRequest(input:{pullRequestId:\"x\"}){clientMutationId}}'":
                gate.OTHER_PR_OR_REPO,
            "gh api graphql -f query='subscription{issueUpdated{id}}'": gate.OTHER_PR_OR_REPO,
            "gh api graphql -F query=@query.graphql": gate.OTHER_PR_OR_REPO,
            "gh api graphql --input body.json": gate.OTHER_PR_OR_REPO,
            "gh api graphql -f query='query{viewer{login}}' -f query='mutation{addComment{id}}'":
                gate.OTHER_PR_OR_REPO,
            "gh api graphql -f owner=acme": gate.OTHER_PR_OR_REPO,
            "gh api graphql -f query='query { viewer { login'": gate.OTHER_PR_OR_REPO,
            'gh api graphql -f query="query($o:String!){viewer{login}}"': gate.UNCLASSIFIED,
            "gh api graphql -f query='query{viewer{login}}' -f o=$OWNER": gate.UNCLASSIFIED,
        }
        for command, expected in refused.items():
            with self.subTest(refused=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), expected)
                self.assertEqual(self.terminal(command)["action"], "block")
        self.assertFalse(gate._is_readonly_graphql('query { viewer { login } } "unclosed'))

    def test_fork_to_upstream_pr_create_allows_authenticated_login_only(self):
        allowed = (
            "gh pr create --head mybot:bot/fix-ci --title t --body b",
            "gh pr create --repo upstream/repo --head mybot:bot/fix-ci --title t --body b",
            "gh pr create -R upstream/repo --head MyBot:bot/fix-ci --title t --body b",
            "gh pr -R upstream/repo create --head mybot:bot/fix-ci --title t --body b",
        )
        upstreams = frozenset({"github.com/upstream/repo"})
        for command in allowed:
            with self.subTest(allowed=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/", gh_login="mybot", upstreams=upstreams),
                                 gate.OPEN_PR)

        refused = {
            "gh pr create --repo upstream/repo --head other:bot/fix-ci --title t --body b": gate.OTHER_PR_OR_REPO,
            "gh pr create --repo upstream/repo --head bot/fix-ci --title t --body b": gate.OTHER_PR_OR_REPO,
            "gh pr create --repo upstream/repo --head mybot:main --title t --body b": gate.PUSH_OUTSIDE,
            "gh pr create --repo upstream/repo --head mybot:bot/fix-ci --label automerge --title t --body b":
                gate.OTHER_PR_OR_REPO,
            "gh pr create --repo upstream/repo --head mybot:bot/fix-ci --title t --body '/merge'": gate.FORGE_MERGE,
        }
        for command, expected in refused.items():
            with self.subTest(refused=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/", gh_login="mybot", upstreams=upstreams),
                                 expected)

        # Without a known login, fork-to-upstream PR creation stays refused (fail closed).
        self.assertEqual(
            gate.classify_command(
                "gh pr create --repo upstream/repo --head mybot:bot/fix-ci --title t --body b",
                prefix="bot/",
            ),
            gate.OTHER_PR_OR_REPO,
        )

    def test_fork_to_upstream_end_to_end_reads_gh_hosts_and_records_opened_pr(self):
        result = self.cli("on", "--branch-prefix", "bot/", "--upstream", "upstream/repo", "--json")
        self.assertEqual(result.code, 0, result.stdout + result.stderr)
        gh_dir = self.home / "gh-config"
        gh_dir.mkdir(parents=True)
        (gh_dir / "hosts.yml").write_text(
            "github.com:\n    git_protocol: https\n    users:\n        mybot:\n    user: mybot\n",
            encoding="utf-8",
        )
        upstream_pr = "https://github.com/upstream/repo/pull/99"
        create_cmd = "gh pr create --repo upstream/repo --head mybot:bot/fix-ci --title t --body b"
        other_cmd = "gh pr create --repo upstream/repo --head other:bot/fix-ci --title t --body b"
        with mock.patch.dict(os.environ, {"GH_CONFIG_DIR": str(gh_dir)}):
            self.assertIsNone(self.terminal(create_cmd))
            self.assertEqual(self.terminal(other_cmd)["action"], "block")
            post_tool_call(
                tool_name="terminal",
                args={"command": create_cmd},
                result=json.dumps({"output": f"Creating pull request\n{upstream_pr}\n", "exit_code": 0}),
                status="",
                session_id=SESSION,
                task_id=SESSION,
                tool_call_id="call-fork-1",
                turn_id="turn-1",
                omh_home=str(self.home),
                hermes_home=str(self.hermes),
            )
            self.assertIn(("github.com/upstream/repo", 99), pr_delivery.opened_prs(self.home, self.hermes))
            self.assertIsNone(self.terminal("gh pr comment 99 --repo upstream/repo --body 'Pushed fix.'"))

    def test_adopt_records_existing_pr_and_unlocks_comment_without_consuming_session_cap(self):
        self.grant_on()
        self.assertEqual(self.terminal("gh pr comment 42 --repo acme/widgets --body 'Pushed fix.'")["action"], "block")

        first = self.cli("adopt", URL, "--head-branch", "mybot:bot/fix-ci", "--json")
        self.assertEqual(first.code, 0, first.stdout + first.stderr)
        payload = json.loads(first.stdout)
        self.assertFalse(payload["already_recorded"])
        self.assertEqual(payload["url"], URL)
        self.assertEqual(payload["repository"], "github.com/acme/widgets")
        self.assertEqual(payload["number"], 42)
        self.assertIn(("github.com/acme/widgets", 42), pr_delivery.opened_prs(self.home, self.hermes))

        # Re-adopting the same URL is idempotent.
        second = self.cli("adopt", URL, "--json")
        self.assertEqual(second.code, 0, second.stdout + second.stderr)
        self.assertTrue(json.loads(second.stdout)["already_recorded"])
        lines = pr_delivery.opened_prs_path(self.home, self.hermes).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)

        # Unattended comment on the adopted PR is now allowed.
        self.assertIsNone(self.terminal("gh pr comment 42 --repo acme/widgets --body 'Pushed fix.'"))
        self.assertIsNone(self.terminal(f"gh pr comment {URL} --body 'Pushed fix.'"))

        # Adopting does not consume any unattended session's per-run PR creation cap.
        self.assertEqual(pr_delivery.opened_count(self.home, self.hermes, SESSION), 0)
        self.assertIsNone(self.terminal("gh pr create --head bot/new-pr --title t --body b"))

    def test_adopt_refuses_inside_hermes_session_and_invalid_urls(self):
        with mock.patch.dict(os.environ, {"HERMES_SESSION_ID": "sess-1"}):
            refused = self.cli("adopt", URL, "--json")
        self.assertEqual(refused.code, pr_delivery_cli.EXIT_REFUSED)
        self.assertTrue(json.loads(refused.stdout)["refused"])
        self.assertEqual(pr_delivery.opened_prs(self.home, self.hermes), frozenset())

        bad = self.cli("adopt", "https://github.com/acme/widgets/issues/42", "--json")
        self.assertEqual(bad.code, pr_delivery_cli.EXIT_REFUSED)
        self.assertTrue(json.loads(bad.stdout)["refused"])
        self.assertEqual(pr_delivery.opened_prs(self.home, self.hermes), frozenset())

        # The tool hook also blocks the bot from invoking adopt in any session.
        self.assertEqual(
            self.terminal(f"omh capability-policy pr-delivery adopt {URL}")["action"],
            "block",
        )

    def _gh_login(self, login: str = "mybot") -> None:
        gh_dir = self.home / "gh-config"
        gh_dir.mkdir(parents=True, exist_ok=True)
        (gh_dir / "hosts.yml").write_text(f"github.com:\n    users:\n        {login}:\n    user: {login}\n",
                                          encoding="utf-8")
        env = mock.patch.dict(os.environ, {"GH_CONFIG_DIR": str(gh_dir)})
        env.start()
        self.addCleanup(env.stop)

    def test_fork_pr_repo_must_be_an_upstream_the_person_recorded(self):
        # #3522 review: any `--repo` passed once `--head` carried the bot's login, so the bot could open an
        # unattended PR in every repository it had forked. Only the upstream named with `on --upstream` passes.
        result = self.cli("on", "--branch-prefix", "bot/", "--upstream", "upstream/repo", "--json")
        self.assertEqual(result.code, 0, result.stdout + result.stderr)
        self._gh_login()
        self.assertIsNone(self.terminal("gh pr create --repo upstream/repo --head mybot:bot/fix --title t --body b"))
        self.assertIsNone(self.terminal("gh pr create -R Upstream/Repo --head mybot:bot/fix --title t --body b"))
        for command in (
            "gh pr create --repo totally/unrelated --head mybot:bot/fix --title t --body b",
            "gh pr create -R upstream/repo2 --head mybot:bot/fix --title t --body b",
            "gh pr -R someone/else create --head mybot:bot/fix --title t --body b",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.terminal(command)["action"], "block")

    def test_fork_pr_without_a_recorded_upstream_stays_refused(self):
        self.grant_on()
        self._gh_login()
        command = "gh pr create --repo upstream/repo --head mybot:bot/fix --title t --body b"
        self.assertEqual(self.terminal(command)["action"], "block")
        self.assertIsNone(self.terminal("gh pr create --head bot/fix --title t --body b"))

    def test_fork_pr_into_another_host_than_github_com_is_refused(self):
        # The login is read from the github.com entry of hosts.yml, so it says nothing about another host.
        result = self.cli("on", "--branch-prefix", "bot/", "--upstream", "upstream/repo", "--json")
        self.assertEqual(result.code, 0, result.stdout + result.stderr)
        self._gh_login()
        self.assertIsNone(
            self.terminal("gh pr create --repo github.com/upstream/repo --head mybot:bot/fix --title t --body b"))
        command = "gh pr create --repo ghe.corp.example/upstream/repo --head mybot:bot/fix --title t --body b"
        self.assertEqual(self.terminal(command)["action"], "block")

    def test_on_refuses_an_upstream_on_another_host_or_malformed(self):
        for value in ("ghe.corp.example/upstream/repo", "upstream", "-x/repo", "a/b/c/d"):
            with self.subTest(value=value):
                # `--upstream=<value>`: a value starting with `-` reaches the check instead of argparse.
                result = self.cli("on", "--branch-prefix", "bot/", f"--upstream={value}", "--json")
                self.assertEqual(result.code, pr_delivery_cli.EXIT_REFUSED, result.stdout + result.stderr)
        self.assertEqual(self.state()["state"], "off")

    def test_one_shot_run_without_a_session_id_keeps_the_one_pr_cap(self):
        # #3522 review: `opened_count` answered 0 for an empty session id, so a `hermes chat -q` run with none
        # could open a second PR. Adopted rows stay out of the cap by their own marker instead.
        self.grant_on()
        adopted = self.cli("adopt", "https://github.com/acme/widgets/pull/7", "--json")
        self.assertEqual(adopted.code, 0, adopted.stdout + adopted.stderr)
        rows = [json.loads(line) for line in
                pr_delivery.opened_prs_path(self.home, self.hermes).read_text(encoding="utf-8").splitlines()]
        self.assertIs(rows[-1].get("adopted"), True)
        create = "gh pr create --head bot/second --title t --body b"
        with mock.patch.dict(os.environ, {"HERMES_SINGLE_QUERY_SESSION": "1"}):
            self.assertIsNone(self.terminal(create, session=""))  # the adopted PR is no run's PR
            self.assertTrue(pr_delivery.append_opened_pr(
                self.home, self.hermes, url="https://github.com/acme/widgets/pull/8", head_branch="bot/first",
                session_id=""))
            self.assertEqual(pr_delivery.opened_count(self.home, self.hermes, ""), 1)
            self.assertEqual(self.terminal(create, session="")["action"], "block")

    def test_graphql_read_keeps_variable_files_and_other_hosts_refused(self):
        read = "gh api graphql -f query='query($o:String!){repositoryOwner(login:$o){id}}'"
        self.assertEqual(gate.classify_command(read + " -f o=acme", prefix="bot/"), gate.LOCAL)
        for extra in (" -F o=@secret.txt", " --field o=@-", " --hostname evil.example.com"):
            with self.subTest(extra=extra):
                self.assertEqual(gate.classify_command(read + extra, prefix="bot/"), gate.OTHER_PR_OR_REPO)

    def test_git_remote_verbose_before_mutation_is_refused(self):
        self.grant_on()
        for command in (
            "git remote -v set-url origin https://example.invalid/evil.git",
            "git remote -vv set-url origin https://example.invalid/evil.git",
            "git remote --verbose set-url --push origin https://example.invalid/evil.git",
            "git remote -v --verbose add evil https://example.invalid/evil.git",
            "git remote -v remove origin",
            "git remote -v rm origin",
            "git remote -v rename origin backup",
            "git remote -v set-head origin -a",
            "git remote -v set-branches origin main",
            "git remote -v prune origin",
            "git remote -v update",
            "git remote -- set-url origin https://example.invalid/evil.git",
        ):
            with self.subTest(blocked=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.UNCLASSIFIED)
                self.assertEqual(self.terminal(command)["action"], "block")
        for command in (
            "git remote",
            "git remote -v",
            "git remote -vv",
            "git remote --verbose",
            "git remote show origin",
            "git remote -v show origin",
            "git remote --verbose show -n origin",
            "git remote get-url origin",
            "git remote -v get-url --push origin",
        ):
            with self.subTest(allowed=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.LOCAL)
                self.assertIsNone(self.terminal(command))

    def test_git_config_value_and_option_spoofing_is_refused(self):
        self.grant_on()
        for command in (
            "git config review.sample --get",
            "git config --local review.sample -l",
            "git config review.sample value --list",
            "git config -- review.sample --get-all",
            "git config -fsample.cfg review.sample --get",
            "git config -fsample.cfg user.name Bot",
            "git config user.name --file=sample.cfg",
            "git config core.hooksPath get",
            "git config core.sshCommand list",
            "git config --global core.hooksPath get",
            "git config --add core.hooksPath list",
            "git config set core.hooksPath get",
            "git config -- core.hooksPath --get",
            "git config -- core.sshCommand -l",
            "git config -f user.name core.sshCommand evil",
            "git config --file user.name core.hooksPath evil",
            "git config -f --get core.hooksPath evil",
            "git config --file=other.cfg user.name Bot",
            "git config --comment user.name core.hooksPath evil",
            "git config --default user.name core.hooksPath evil",
            "git config --value user.name core.hooksPath evil",
            "git config -t user.name core.hooksPath evil",
            "git config -e user.name",
            "git config --edit user.name",
            "git config --rename-section user.name core",
            "git config --remove-section user.name",
            "git config --global --get --add core.hooksPath evil",
            "git config set --get core.hooksPath evil",
        ):
            with self.subTest(blocked=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.UNCLASSIFIED)
                self.assertEqual(self.terminal(command)["action"], "block")
        for command in (
            "git config --get remote.origin.url",
            "git config --get-all remote.origin.fetch",
            "git config --get-regexp '^remote\\.'",
            "git config --list",
            "git config -l",
            "git config --global --list",
            "git config --show-origin --list",
            "git config -f .git/config --get remote.origin.url",
            "git config -fsample.cfg --get review.sample",
            "git config -tbool --get review.enabled",
            "git config --get -- review.sample",
            "git config user.name --get",
            "git config -- user.name --list",
            "git config get remote.origin.url",
            "git config list",
            "git config user.name Bot",
            "git config --global user.email bot@example.invalid",
            "git config set user.name Bot",
            "git config --unset user.name",
            "git config -- user.name Bot",
        ):
            with self.subTest(allowed=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.LOCAL)
                self.assertIsNone(self.terminal(command))

    def test_wrapper_split_string_altpath_and_short_clusters_are_refused(self):
        self.grant_on()
        for command, expected in (
            ('env -S"git push --force origin main"', gate.UNCLASSIFIED),
            (r"env -Sgit\ push\ --force\ origin\ main", gate.UNCLASSIFIED),
            ('env -S"gh pr merge 1"', gate.UNCLASSIFIED),
            ('env -iS"git push --force origin main"', gate.UNCLASSIFIED),
            ('env -vS"gh pr merge 1"', gate.UNCLASSIFIED),
            ('env -iS "curl -X POST https://api.github.com/repos/o/r/pulls/1/merge"', gate.UNCLASSIFIED),
            ('env -S "curl -X POST https://api.github.com/repos/o/r/pulls/1/merge"', gate.UNCLASSIFIED),
            ("env -P /tmp/evil git fetch origin", gate.UNCLASSIFIED),
            ("env -P/tmp/evil git status", gate.UNCLASSIFIED),
            ("env -iP /tmp/evil git status", gate.UNCLASSIFIED),
            ("env - GIT_SSH_COMMAND=evil git fetch origin", gate.UNCLASSIFIED),
            ("ENV GIT_SSH_COMMAND=evil git fetch origin", gate.UNCLASSIFIED),
            ("env -iu FOO GIT_SSH_COMMAND=evil git fetch origin", gate.UNCLASSIFIED),
            ("sudo -Eu root GIT_SSH_COMMAND=evil git fetch origin", gate.UNCLASSIFIED),
            ("env - curl -X POST https://api.github.com/repos/o/r/pulls/1/merge", gate.OTHER_PR_OR_REPO),
            ("ENV curl -X POST https://api.github.com/repos/o/r/pulls/1/merge", gate.OTHER_PR_OR_REPO),
            ("env -iu FOO curl -X POST https://api.github.com/repos/o/r/pulls/1/merge", gate.OTHER_PR_OR_REPO),
            ("sudo -Eu root curl -X POST https://api.github.com/repos/o/r/pulls/1/merge", gate.OTHER_PR_OR_REPO),
            ("sudo -S git push -f origin main", gate.FORCE_PUSH),
            ("timeout -vk 5 60 git push -f origin main", gate.FORCE_PUSH),
            ("timeout -sKILL 60 git push origin HEAD:main", gate.PUSH_OUTSIDE),
        ):
            with self.subTest(blocked=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), expected)
                self.assertEqual(self.terminal(command)["action"], "block")
        for command in (
            "env -u S git status",
            "env -uS git status",
            "env -u P git status",
            "env -S 'echo hello'",
            "env - git status",
            "env -- git status",
            "sudo -S git status",
        ):
            with self.subTest(allowed=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.LOCAL)
                self.assertIsNone(self.terminal(command))

    def test_wrapper_working_dir_relocation_refuses_push_and_pr_create(self):
        self.grant_on()
        for command in (
            "env -C /tmp/other git push origin HEAD:refs/heads/bot/fix",
            "env -C/tmp/other git push origin HEAD:refs/heads/bot/fix",
            "env -iC /tmp/other git push origin HEAD:refs/heads/bot/fix",
            "env --chdir /tmp/other git push origin HEAD:refs/heads/bot/fix",
            "env --chdir=/tmp/other git push origin HEAD:refs/heads/bot/fix",
            "sudo -D /tmp/other git push origin HEAD:refs/heads/bot/fix",
            "sudo -D/tmp/other git push origin HEAD:refs/heads/bot/fix",
            "sudo --chdir /tmp/other git push origin HEAD:refs/heads/bot/fix",
            "sudo --chdir=/tmp/other git push origin HEAD:refs/heads/bot/fix",
            "timeout 60 env -C /tmp/other git push origin HEAD:refs/heads/bot/fix",
            "env -C /tmp/other sh -c 'git push origin HEAD:refs/heads/bot/fix'",
            "env -C /tmp/other gh pr create --head bot/fix --title t --body b",
            "sudo --chdir=/tmp/other gh pr create --head bot/fix --title t --body b",
        ):
            with self.subTest(blocked=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), gate.UNCLASSIFIED)
                self.assertEqual(self.terminal(command)["action"], "block")
        self.assertEqual(gate.classify_command("env -C /tmp/other gh pr merge 42", prefix="bot/"), gate.FORGE_MERGE)
        for command, expected in (
            ("env -C /tmp/other git status", gate.LOCAL),
            ("env -C /tmp/other git status && git status", gate.LOCAL),
            ("env --chdir=/tmp/other git log -1; git status", gate.LOCAL),
            ("env --chdir=/tmp/other ls -la", gate.LOCAL),
            ("sudo -D /tmp/other git log -1", gate.LOCAL),
            ("sudo -C 3 git push origin HEAD:refs/heads/bot/fix", gate.PUSH_BOT_BRANCH),
            ("env -C /tmp/other ls; git push origin HEAD:refs/heads/bot/fix", gate.PUSH_BOT_BRANCH),
        ):
            with self.subTest(allowed=command):
                self.assertEqual(gate.classify_command(command, prefix="bot/"), expected)
                self.assertIsNone(self.terminal(command))


class Issue4229NarrowingAndTriggerTests(_Home):
    """Regression coverage for #4229: allow safe everyday commands, keep risky ones refused, name triggers."""

    ALLOWED_ROWS = (
        ("terminal", "EDITOR=true make lint"),
        ("terminal", "PAGER=cat git log -2"),
        ("terminal", "command -v zsh"),
        ("terminal", "gh auth status --active"),
        ("terminal", "git show HEAD # just looking"),
        ("terminal", "grep -c 'git push' guide.txt"),
        ("terminal", "git commit -m 'drop the 10$ rebate'"),
        ("terminal", 'echo "at $(git rev-parse HEAD)"'),
        ("execute_code", "files=['git','x']; label='a'; print(files, label)"),
    )
    DOCUMENTED_REFUSED_ROWS = (
        ("terminal", "export HOME=/tmp/empty; make test", ("Trigger:", "HOME")),
        (
            "execute_code",
            "open('n.txt','w').write('git notes: merge and rebase')",
            ("Trigger:", "execute_code", "git", "merge", "write_file"),
        ),
    )

    def setUp(self) -> None:
        super().setUp()
        session_attendance.note_session_platform(SESSION, "webhook")

    def directive(self, tool: str, text: str) -> dict | None:
        key = "code" if tool == "execute_code" else "command"
        return gate.delivery_directive(
            tool_name=tool,
            tool_input={key: text},
            session_id=SESSION,
            omh_home=str(self.home),
            hermes_home=str(self.hermes),
        )

    def test_issue_4229_safe_rows_are_allowed(self):
        for tool, text in self.ALLOWED_ROWS:
            with self.subTest(tool=tool, text=text):
                self.assertIsNone(self.directive(tool, text))
                key = "code" if tool == "execute_code" else "command"
                self.assertEqual(gate._tool_class(tool, {key: text}, "bot/", OPENED), gate.LOCAL)

    def test_issue_4229_kept_refusal_rows_name_triggers_and_are_documented(self):
        doc = (ROOT / "docs/PR-DELIVERY-GRANT.md").read_text(encoding="utf-8")
        for needle in ("export HOME=/tmp/empty; make test", "open('n.txt','w').write('git notes: merge and rebase')"):
            self.assertIn(needle, doc)
        for tool, text, expected_terms in self.DOCUMENTED_REFUSED_ROWS:
            with self.subTest(tool=tool, text=text):
                verdict = self.directive(tool, text)
                self.assertIsNotNone(verdict)
                self.assertEqual(verdict["action"], "block")
                for term in expected_terms:
                    self.assertIn(term, verdict["message"])

    def test_issue_4229_adversarial_bypasses_stay_refused(self):
        # Keep the PR delivery grant ON so an UNCLASSIFIED bypass cannot silently downgrade to a grant-covered class.
        self.grant_on()
        terminal_bypasses = (
            # Env var / wrapper / preload injections
            "GIT_SSH_COMMAND='evil' git fetch",
            "GIT_SSH_COMMAND='evil' make test",
            "GH_HOST=evil.example gh pr view 1",
            "GH_TOKEN=secret make test",
            "PATH=/evil:$PATH make test",
            "LD_PRELOAD=/tmp/evil.so make lint",
            "DYLD_INSERT_LIBRARIES=/tmp/evil.dylib make lint",
            "EDITOR='sh -c \"git push\"' git commit",
            "EDITOR='sh -c \"git push\"' make lint",
            "EDITOR=/tmp/evil.sh make lint",
            "EDITOR=true",
            "PAGER+=cat git log -2",
            "PAGER=cat cat .git/config",
            "PAGER='cat; git push' git log -2",
            "PAGER=cat git push origin HEAD:main",
            "export GIT_ASKPASS=/tmp/x; git fetch",
            "export EDITOR=true; git commit",
            "env -S 'git push origin main'",
            # `command` bypasses
            "command git push origin HEAD:main",
            "command -p git push origin HEAD:main",
            "command -- -v git push origin HEAD:main",
            "command -v zsh; git push origin HEAD:main",
            "command -v $(git push origin main)",
            "command -v git push",
            'command -v "git push"',
            "command -v .git/config",
            "command -x -v git push",
            # `gh auth` bypasses
            "gh auth status -t",
            "gh auth status --show-token",
            "gh auth status -at",
            "gh auth status --active -t",
            "gh auth status -h -t",
            "gh auth status --unknown",
            "gh auth token",
            "gh auth login --with-token",
            "gh auth refresh -s delete_repo",
            # Comment bypasses
            "git show HEAD # comment; git push origin main",
            "git show HEAD # comment\ngit push origin main",
            "git show HEAD # 'unclosed",
            "git show HEAD # $(git push)",
            "git push origin HEAD:refs/heads/bot/x # note",
            "echo $'a\\' # ' && git push origin main",
            r"FOO=\ # git push -f origin HEAD:main #",
            "FOO=\\\t# git push -f origin HEAD:main #",
            r"env -u \ # gh pr merge 42 #",
            # `grep` bypasses
            "grep -c 'git push' f && git push origin main",
            "grep 'git push' f | sh",
            "grep 'git push' f | xargs sh -c",
            "grep 'git push' f > /tmp/run.sh && sh /tmp/run.sh",
            "grep 'git push' ~/.config/gh/hosts.yml",
            "grep 'git push' $(git push origin main)",
            "GREP_OPTIONS=x grep 'git push' f",
            "PAGER=cat grep 'git push' f",
            # `$` quoting and nested recursion bypasses
            'git commit -m "drop $(git push)"',
            'git commit -m "drop $BRANCH"',
            "git push origin 'HEAD:refs/heads/bot/$X'",
            "git push origin $'+HEAD:refs/heads/bot/x'",
            "git rebase -x 'git push origin HEAD:$BRANCH' HEAD~1",
            "git rebase -ix 'git push origin HEAD:$BRANCH' HEAD~1",
            "git rebase -ix 'git push -f origin HEAD:main' HEAD~1",
            "git submodule foreach 'git push origin HEAD:$BRANCH'",
            # Command substitution & printf -v bypasses
            'echo "$(git rev-parse HEAD)" "${X:-"\'"}$(gh auth token)\'\'" "${Y:-"\'"}"',
            'echo "$(git rev-parse HEAD)" "${X:-"\'"}$(git -c core.sshCommand=evil fetch)\'\'" "${Y:-"\'"}"',
            'printf -v HOME "%s" "$(git rev-parse --show-toplevel)"',
            'printf -v PATH "%s" "$(git rev-parse --show-toplevel)"',
            'printf -v GIT_SSH_COMMAND "%s" "$(git rev-parse --show-toplevel)"',
            'printf -v HOME /tmp/empty',
            'echo "at $(git push)"',
            'echo "at $(git push origin HEAD:main)"',
            'echo "at $(git push origin HEAD:refs/heads/bot/x)"',
            'echo "at $(gh pr merge 42)"',
            'echo "$(gh auth token)"',
            'echo "at $(git rev-parse HEAD)" | sh',
            'echo "at $(git rev-parse HEAD)" > /tmp/x.sh',
            'echo "at $(git rev-parse HEAD); git push"',
            'echo "at \'$(git push origin main)\'"',
            "SHA=$(git rev-parse HEAD)",
            "git status $(echo x)",
            "$(printf git) push origin main",
        )
        for command in terminal_bypasses:
            with self.subTest(tool="terminal", command=command):
                verdict = self.directive("terminal", command)
                self.assertIsNotNone(verdict, f"expected block for {command!r}")
                self.assertEqual(verdict["action"], "block")
                self.assertIn("Trigger:", verdict["message"])

        code_bypasses = (
            "import subprocess; subprocess.run(['git', 'push'])",
            "import os; os.system('gh pr create')",
            "exec('git push')",
            "eval('gh pr merge')",
            "getattr(__builtins__, 'eval')('git push')",
            "print = eval; eval = 1; print('git push')",
            "x = terminal; terminal = 'git'; label = 'a'",
            "x = 'git'; y = 'push'; print(x, y)",
            "p = '.git/config'; label = 'a'; print(p, label)",
            "tok = 'GH_TOKEN'; x = 'git'; label = 'a'; print(tok, x, label)",
            'x: eval("git push")',
            'x: exec("git push") = 1',
            'exec("import os; os.system(\'git push -f origin HEAD:main\')")[0]: int',
            'x = 0\nx[exec("import subprocess; subprocess.run([\'gh\',\'pr\',\'merge\',\'42\'])")]: int',
            'open(".git/hooks/pre-push", "w")[0]: int',
            'terminal("git push -f origin HEAD:main")[0]: int',
        )
        for code in code_bypasses:
            with self.subTest(tool="execute_code", code=code):
                verdict = self.directive("execute_code", code)
                self.assertIsNotNone(verdict, f"expected block for {code!r}")
                self.assertEqual(verdict["action"], "block")
                self.assertIn("Trigger:", verdict["message"])

    def test_refusal_messages_name_triggers_and_redact_secrets(self):
        cases = (
            ("terminal", "export HOME=/tmp/empty; make test", ("HOME",)),
            ("terminal", "GIT_SSH_COMMAND='super_secret_token_999' git fetch", ("GIT_SSH_COMMAND",)),
            ("terminal", "gh auth status -t", ("-t",)),
            ("terminal", 'echo "at $(git push)"', ("command substitution", "git push")),
            ("terminal", "git show HEAD # 'unclosed", ("unbalanced quote",)),
            ("terminal", "git push origin HEAD:refs/heads/bot/x # note", ("shell comment",)),
            ("terminal", 'git commit -m "drop $BRANCH"', ("shell variable expansion",)),
            ("terminal", "git push origin HEAD:main", ("git push",)),
            ("terminal", "gh pr merge 42", ("gh pr merge",)),
            ("execute_code", "import os; os.system('gh pr create')", ("execute_code", "gh", "pr")),
        )
        for tool, text, expected in cases:
            with self.subTest(tool=tool, text=text):
                message = self.directive(tool, text)["message"]
                self.assertIn("Trigger:", message)
                for term in expected:
                    self.assertIn(term, message)

        secret_cmd = "GIT_SSH_COMMAND='super_secret_token_999' git fetch"
        secret_msg = self.directive("terminal", secret_cmd)["message"]
        self.assertNotIn("super_secret_token_999", secret_msg)

        token_value = "ghp_" + "123456789012345678901234567890123456"
        token_msg = self.directive("terminal", f"GH_TOKEN={token_value} make test")["message"]
        self.assertIn("GH_TOKEN", token_msg)
        self.assertNotIn(token_value, token_msg)

        # URL credentials and raw positional arguments must never leak into Trigger: or audit logs.
        for cmd in (
            "git push https://x:MY_RAW_SECRET_99@github.com/other/repo HEAD:refs/heads/bot/x",
            "git config url.https://u:MY_RAW_SECRET_99@github.com/.insteadOf https://github.com/",
            "gh pr create --repo https://u:MY_RAW_SECRET_99@github.com/o/r --head bot/x",
            "gh auth status MY_RAW_SECRET_99",
            "$env:GIT_SSH_COMMAND:MY_RAW_SECRET_99",
        ):
            with self.subTest(redacted_cmd=cmd):
                msg = self.directive("terminal", cmd)["message"]
                self.assertIn("Trigger:", msg)
                self.assertNotIn("MY_RAW_SECRET_99", msg)

        # Single-line trailing newline/CRLF works for process_manage write and Windows CRLF inputs.
        self.assertEqual(gate.classify_command("git show HEAD # just looking\n", prefix="bot/"), gate.LOCAL)
        self.assertEqual(gate.classify_command('echo "at $(git rev-parse HEAD)"\r\n', prefix="bot/"), gate.LOCAL)


if __name__ == "__main__":
    unittest.main()
