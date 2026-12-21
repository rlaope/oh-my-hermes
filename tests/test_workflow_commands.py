"""The new task names share the installed skills and the original authorization boundaries."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from _local_package import load_local_package
from _module_patch import patch_modules
from _standalone_bundle import _load_standalone_bundle_awareness

load_local_package()

from omh.plugin_bundle.omh import named_owner_choice, persistent_input  # noqa: E402
from omh.plugin_bundle.omh.awareness import awareness_route_hint  # noqa: E402
from omh.plugin_bundle.omh.hooks import gateway_hooks  # noqa: E402
from omh.plugin_bundle.omh.workflow_commands import expand_workflow_command  # noqa: E402
from omh.routing.chat import explicit_skill_invocation, route_chat_message  # noqa: E402


class WorkflowCommands(unittest.TestCase):
    def test_shortcuts_resolve_on_the_router_and_the_standalone_plugin(self):
        standalone = _load_standalone_bundle_awareness()
        for prefix, key, installed in (("/dag", "dag-ulw", "dag-ulw"), ("DAG:", "dag-ulw", "dag-ulw"),
                                       ("/agents", "ultrawork", "ulw-work"), ("Agents:", "ultrawork", "ulw-work"),
                                       ("/persistent start", "loop", "ulw-loop")):
            with self.subTest(prefix=prefix):
                request = prefix + " Implement the API and tests"
                self.assertEqual(explicit_skill_invocation(request), key)
                route = route_chat_message(request)
                self.assertEqual((route["action"], route["selected_skill"]), ("dispatch", key))
                self.assertEqual(awareness_route_hint(request)["primary_workflow"], installed)
                self.assertEqual(standalone.awareness_route_hint(request)["primary_workflow"], installed)
                off = route_chat_message(request, disabled_skills={key: "implementation"})
                self.assertNotEqual(off["action"], "dispatch")
                self.assertEqual(off["capability_family_off"]["workflow"], key)
                self.assertEqual(route["selected_skill"], route_chat_message("/" + installed + " Implement the API and tests")["selected_skill"])

    def test_declining_a_start_neither_suggests_the_workflow_nor_cancels_it(self):
        standalone = _load_standalone_bundle_awareness()
        for command, skill, task in (("/ulw-loop", "loop", "fix the tests"), ("code-review", "code-review", "the diff")):
            for rest in ("don't start", "please do not start", "Don’t start yet!", "bitte nicht starten",
                         "시작하지 마세요", "stop", "please stop"):
                text = f"{command} {rest}"
                with self.subTest(text=text):
                    self.assertEqual(awareness_route_hint(text)["hints"], [])
                    self.assertEqual(standalone.awareness_route_hint(text)["hints"], [])
                    self.assertNotEqual(route_chat_message(text, source="discord")["action"], "dispatch")
                    if command == "/ulw-loop" and rest not in ("stop", "please stop"):
                        self.assertEqual(persistent_input.parse(text), ("help", ""))
            for rest in ("please start", task, "do not start the server, review the diff"):
                text = f"{command} {rest}"
                with self.subTest(text=text):
                    self.assertEqual(awareness_route_hint(text)["primary_workflow"], command.lstrip("/"))
                    self.assertEqual(standalone.awareness_route_hint(text)["primary_workflow"], command.lstrip("/"))
                    self.assertEqual(route_chat_message(text, source="discord")["selected_skill"], skill)

    def test_only_the_command_marker_changes_and_the_owner_stays_turn_scoped(self):
        self.assertEqual(expand_workflow_command("  /DAG\tFix A\nVerify B  "), "  /dag-ulw\tFix A\nVerify B  ")
        self.assertEqual(expand_workflow_command("Agents:  로그인 버그 고쳐줘"), "/ulw-work  로그인 버그 고쳐줘")
        session = "workflow-commands-owner"
        self.addCleanup(named_owner_choice.clear_turn_owners, session)
        for prefix in ("DAG:", "/dag", "/dag-ulw"):
            self.assertEqual(named_owner_choice.note_turn_owners(session, prefix + " build it with codex"), ("codex",))
            self.assertFalse(named_owner_choice.note_turn_owners(session, "/dag status"))
            self.assertFalse(named_owner_choice.turn_owners(session))

    def test_controls_and_quoted_examples_never_invoke_the_task(self):
        for text in ("/agents", "/agents list", "/agents 20261212_120000_a12b", "/agents stop", "/dag", "/dag history",
                     "/dag status", "/dag pause", "/dag resume", "/dag cancel", "/dag help", "/dag 이게 뭐야?",
                     "/agents 실행 현황 알려줘", "Agents: what does this do?", "DAG: why is this here?",
                     "DAG: do not run", "/dag --help", "/agents\nfix the build", "/persistent status",
                     "/persistent background fix the build", "/persistent pause", "/persistent resume",
                     "What is a DAG?", "What are agents?", "`/dag fix the build`", "> /agents fix the build"):
            with self.subTest(text=text):
                self.assertEqual(expand_workflow_command(text), text)
                self.assertNotIn(route_chat_message(text)["selected_skill"], ("ultrawork", "dag-ulw", "loop"))
                self.assertFalse(awareness_route_hint(text)["primary_workflow"])

    def test_old_loop_command_is_local_foreground_only_and_respects_the_profile(self):
        for goal in ("Fix the tests", "테스트 고치고 검증해줘"):
            self.assertEqual(persistent_input.parse("/ulw-loop " + goal), ("start", goal))
            self.assertEqual(persistent_input.parse("/ULW-LOOP start " + goal), ("start", goal))
            self.assertEqual(persistent_input.parse("/ulw-loop " + goal, policy="off"), ("disabled", ""))
        for action in ("stop", "pause", "status", "resume", "help"):
            for policy in ("off", "explicit"):
                self.assertEqual(persistent_input.parse("/ulw-loop " + action, policy=policy),
                                 persistent_input.parse("/persistent " + action, policy=policy))
        for text in ("/ulw-loop", "/ulw-loop background fix the tests", "/ulw-loop\nstart fix the tests",
                     "/ulw-loop do not start", "/ulw-loop is this running?", "/ulw-loop how to use it",
                     "/ulw-loop stop the loop", "/ulw-loop `/persistent background fix the tests`",
                     "> /ulw-loop test", "Example: /ulw-loop test", "ulw-loop fix the tests"):
            with self.subTest(text=text):
                self.assertNotIn((persistent_input.parse(text) or ("",))[0], ("start", "background"))


class GatewayAliases(unittest.TestCase):
    def setUp(self):
        self.source = NS(platform=NS(value="telegram"), user_id="42", chat_id="42", chat_type="dm")
        self.raw = NS(from_user=NS(id=42, is_bot=False))
        self.event = NS(source=self.source, raw_message=self.raw, message_id="1", allow_gateway_control=True,
                        message_type=NS(value="command"))
        self.gateway = NS(_hm_quick_command=Mock(return_value=("unused", None)),
                          _is_user_authorized_for_source=Mock(return_value=True),
                          _check_slash_access=Mock(return_value=None),
                          _run_in_executor_with_context=AsyncMock(side_effect=lambda f, *args: f(*args)))
        self.plugin = Mock(return_value=None)
        self.bundle = Mock(return_value=None)
        self.skills = {"dag-ulw": "/dag-ulw", "ulw-work": "/ulw-work"}
        self.enterContext(patch_modules({
            "agent.skill_commands": NS(resolve_skill_command_key=self.skills.get),
            "agent.skill_bundles": NS(resolve_bundle_command_key=self.bundle),
            "hermes_cli.commands": NS(resolve_command=lambda key: key == "agents"),
            "hermes_cli.plugins": NS(registered_plugin_command=self.plugin),
        }))
        self.gate = self.enterContext(patch.object(gateway_hooks, "gate_event", return_value=(None, None)))

    def route(self, text, *, raw=None):
        self.raw.text = text if raw is None else raw
        self.event.text = text
        return asyncio.run(gateway_hooks.pre_gateway_dispatch(self.event, self.gateway))

    def test_only_direct_authorized_messaging_tasks_are_rewritten(self):
        for short, installed in (("agents", "ulw-work"), ("dag", "dag-ulw")):
            self.assertEqual(self.route(f"/{short} implement A"), {"action": "rewrite", "text": f"/{installed} implement A"})
        self.source.platform.value = "discord"
        self.event.raw_message = NS(user=NS(id=42, bot=False), data={"name": "dag", "options": [
            {"name": "args", "value": "implement A"}]})
        self.assertEqual(self.route("/dag implement A"), {"action": "rewrite", "text": "/dag-ulw implement A"})
        self.assertIsNone(self.route("/agents implement A"))  # mismatched native interaction name
        self.assertIsNone(self.route("/dag implement B"))  # mismatched objective

    def test_original_commands_and_platform_checks_keep_precedence(self):
        for text in ("/agents", "/agents list", "/dag status", "/dag help", "/ulw-loop fix the build",
                     "/ulw-loop background install the app", "DAG: how does this work?"):
            self.assertIsNone(self.route(text))
        self.assertIsNone(self.route("/dag fix A", raw="quoted text"))
        for field in ("internal", "reply_to_message_id", "edit_revision", "_hermes_startup_restore_replay"):
            with patch.object(self.event, field, True, create=True):
                self.assertIsNone(self.route("/dag fix A"))
        self.gateway._is_user_authorized_for_source.return_value = False
        self.assertIsNone(self.route("/dag fix A"))
        self.gateway._is_user_authorized_for_source.return_value = True
        for blocked in ("dag", "dag-ulw"):
            self.gateway._check_slash_access.side_effect = lambda source, key: "denied" if key == blocked else None
            self.assertIsNone(self.route("/dag fix A"))
        self.gate.return_value = ({"action": "skip"}, None)
        self.assertEqual(self.route("/dag fix A"), {"action": "skip"})

    def test_direct_messenger_work_uses_the_same_installed_skill_with_or_without_a_slash(self):
        for platform in ("telegram", "discord"):
            self.source.platform.value = platform
            self.event.message_type.value = "text"
            for marker, task, target in (
                ("agents", "이 PR들 병렬 리뷰해줘", "/ulw-work"),
                ("Agents:", "Review the changes", "/ulw-work"),
                ("DAG", "결제 시스템 전부 개선해줘", "/dag-ulw"),
                ("dag", "implement the API and verify it", "/dag-ulw"),
                ("DAG:", "fix the build", "/dag-ulw"),
            ):
                with self.subTest(platform=platform, marker=marker):
                    self.assertEqual(self.route(f"{marker} {task}"), {"action": "rewrite", "text": f"{target} {task}"})

    def test_workflow_discussion_never_becomes_a_gateway_action(self):
        self.event.message_type.value = "text"
        for text in ("dag persistent agents", "DAG", "dag is a graph", "agents review code by default",
                     "agents review every change automatically", "agents failed again", "agents run in parallel",
                     "agents please explain", "agents what do you do?", "agents 이거 하지마", "dag 쓰지 마",
                     "agents 실행 현황 알려줘", "DAG: show the status", "dag 테스트 어떻게 해?",
                     "dag 이거 고쳐줘?", "agents do not run", "agents 예시 알려줘", "dag ulw fix an issue",
                     "> dag build a parser", "agents `review my code`", "Example: agents review my code",
                     "dag build this\n/persistent start something", "persistent fix this issue", "persistent 모드가 뭐야?"):
            with self.subTest(text=text):
                self.assertIsNone(self.route(text))

    def test_a_bare_request_cannot_bypass_room_admission_or_command_permissions(self):
        self.event.message_type.value = "text"
        task = "agents review the change"
        self.assertIsNone(self.route(task, raw="Somebody said " + task))
        self.gateway._check_slash_access.side_effect = lambda source, key: "denied" if key == "ulw-work" else None
        self.assertIsNone(self.route(task))
        self.gateway._check_slash_access.side_effect = None
        self.gate.return_value = ({"action": "skip"}, None)
        self.assertEqual(self.route(task), {"action": "skip"})
        self.gate.return_value = (None, None)
        self.source.platform.value = "matrix"
        self.assertIsNone(self.route(task))

    def test_muted_workflow_commands_never_start_work_or_swallow_the_native_dashboard(self):
        self.source.platform.value = "discord"
        with patch.object(gateway_hooks, "workflow_muted", return_value=True):
            self.assertIsNone(self.route("/agents"))
            for task in ("/dag implement the API", "/agents review the docs"):
                self.assertEqual(self.route(task), {"action": "skip", "reason": "muted_workflow"})

    def test_a_shortcut_cannot_redirect_to_a_quick_command_or_shadow_an_installed_command(self):
        for blocked in ("dag", "dag-ulw"):
            with self.subTest(blocked=blocked):
                self.gateway._hm_quick_command.side_effect = lambda key: (key, {} if key == blocked else None)
                self.assertIsNone(self.route("/dag fix A"))
                self.gateway._hm_quick_command.side_effect = None
                for checker in (self.plugin, self.bundle):
                    checker.side_effect = lambda key: key if key == blocked else None
                    self.assertIsNone(self.route("/dag fix A"))
                    checker.side_effect = None
        self.skills["dag"] = "/dag"
        self.assertIsNone(self.route("/dag fix A"))
        self.skills.clear()
        self.assertIsNone(self.route("/dag fix A"))
