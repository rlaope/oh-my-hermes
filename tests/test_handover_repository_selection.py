"""A chat chooses one registered repository before any check or board write."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from _kanban_stock import isolated_stock_command, isolated_stock_env
from test_card_contract import ON
from test_kanban_lifecycle_e2e import _commit_file, _git, _init_repo
from omh.plugin_bundle.omh import main_session as chat

import _run_temp  # noqa: F401  (private temp directory for this run)


CARD = """Goal: Apply the correct tax rate to invoices
Constraints: Leave the display alone
Done when: The invoice rate is two. `git grep -q "RATE = 2" -- invoice.py`
Evidence: the check's exit code
Known facts: invoice.py defines the printed invoice tax rate
"""


class RepositorySelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        (self.home / "config.yaml").write_text(ON, encoding="utf-8")
        self.first, self.second = self.home / "atlas", self.home / "nova"
        for root in (self.first, self.second):
            _init_repo(root)
        _commit_file(self.second, "invoice.py", "RATE = 1", "invoices")
        self.words = "Fix the tax calculation on printed invoices."
        self.args = dict(workspace_kind="worktree", assignee="default", project="p_shop",
                         body='Reply: Fixing it.\nScope: ["one", "tax calculation", "unused", "owner"]\nRepository: invoice.py\n' + CARD)
        self.project = chat.handover_repository.Project("p_shop", "shop", (self.first, self.second))

    def choose(self, *, words=None, evidence="invoice.py", scope=None, **args):
        if words is not None and "body" not in args:
            self.assertIsNotNone(scope, "A new request needs its own chat decision")
        turn = chat._Turn(
            ("local", "", ""),
            "",
            frozenset(),
            "default",
            self.home,
            "",
            None,
            words=self.words if words is None else words,
            repositories=self.project,
            persons=True,
            narrowed=True,
        )
        data = {**self.args, "body": self.args["body"].replace("Repository: invoice.py", f"Repository: {evidence}", 1), **args}
        if scope is not None:
            data["body"] = data["body"].replace('["one", "tax calculation", "unused", "owner"]', json.dumps(scope))
        with patch.dict(chat._turns, {"turn": turn}), patch.object(chat, "_repositories", return_value=self.project):
            return chat.before_tool(dict(turn_id="turn", tool_name="kanban_create"), data)

    def assert_refused(self, **proposal):
        with (patch.object(chat.chat_card, "already_passes", return_value="") as check,
              patch.object(chat, "_baseline") as baseline):
            result = self.choose(**proposal)
            self.assertEqual(result["action"], "block", result)
            self.assertIn("ask", result["message"].lower())
            check.assert_not_called()
            baseline.assert_not_called()

    def reject_scope(self, words, scope, evidence, **destination):
        # Observe the real selector at the hook boundary. A swallowed exception,
        # missing header or stale default citation must not count as a refusal.
        observed = []
        select = self.project.select

        def record(request, args, card):
            root = select(request, args, card)
            observed.append((request, args, card, root))
            return root

        with patch.object(type(self.project), "select", side_effect=record):
            self.assert_refused(words=words, scope=scope, evidence=evidence, **destination)
        self.assertEqual(len(observed), 1)
        request, args, card, root = observed[0]
        self.assertEqual(request, words)
        self.assertEqual(args["project"], "p_shop")
        self.assertEqual(args["workspace_kind"], "worktree")
        self.assertEqual(args.get("workspace_path"), destination.get("workspace_path"))
        header, repository, body = card.split("\n", 2)
        self.assertTrue(header.startswith("Scope:"))
        self.assertEqual(json.loads(header.removeprefix("Scope:")), scope)
        self.assertEqual(repository, f"Repository: {evidence}")
        self.assertEqual(body, CARD.rstrip())
        self.assertEqual(len(scope), 4)
        self.assertTrue(scope[1].strip())
        self.assertIn(scope[1], request)
        self.assertIsNone(root)

    def allow_scope(self, root, words, scope, evidence, **destination):
        with (patch.object(chat.chat_card, "already_passes", return_value="") as check,
              patch.object(chat, "_baseline") as baseline):
            result = self.choose(words=words, scope=scope, evidence=evidence, **destination)
            self.assertEqual(result["action"], "modify", result)
            self.assertEqual(result["args"]["workspace_path"], str(root))
            self.assertNotIn("Scope:", result["args"]["body"])
            check.assert_called_once_with(result["args"]["body"], str(root))
            baseline.assert_not_called()

    def test_invoice_change_without_a_repository_name(self):
        note = chat._hand_over(self.home, self.project)
        self.assertIn(json.dumps([str(root) for root in self.project.roots]), note)
        self.assertIn("read-only", note)
        self.assertIn("do not file", note)
        with patch.object(chat.chat_card, "already_passes", return_value="") as check:
            result = self.choose()
            self.assertEqual(check.call_args.args[1], str(self.second))
            self.assertEqual(result["args"]["project"], "p_shop")
            self.assertEqual(result["args"]["board"], "shop")
            self.assertEqual(result["args"]["workspace_path"], str(self.second))

    def test_fix_and_regression_share_one_repository(self):
        words = "청구서 세율 오류를 수정하고 회귀 테스트를 추가해 주세요."
        with patch.object(chat.chat_card, "already_passes", return_value="") as check:
            result = self.choose(words=words, body='Reply: Fixing it.\nScope: ["one", "청구서 세율", "unused", "owner"]\nRepository: invoice.py\n' + CARD)
            self.assertEqual(result["action"], "modify", result)
            self.assertEqual(check.call_args.args[1], str(self.second))
            self.assertNotIn("Scope:", result["args"]["body"])

    def test_named_primary_and_secondary(self):
        for root in self.project.roots:
            roles = ["target" if item == root else "unused" for item in self.project.roots]
            result = self.choose(words=f"Change {root.name} only", scope=["one", f"Change {root.name}", *roles],
                                 evidence="named", workspace_kind="dir", workspace_path=str(root))
            self.assertEqual(result["args"]["workspace_path"], str(root))

    def test_no_fallback_or_partial_card_before_checks(self):
        with patch.object(chat.chat_card, "already_passes") as check, patch.object(chat, "_baseline") as baseline:
            for args in (
                dict(evidence="app.py"),
                dict(evidence="missing"),
                dict(body="Repository: invoice.py\n" + CARD),
                dict(evidence="invoice.py\nScope: []"),
                dict(evidence="invoice.py\n  repository: app.py"),
                dict(evidence=str(self.second / "invoice.py")),
                dict(project=None),
                dict(evidence="../nova/invoice.py"),
                dict(evidence="invoice.py\nRepository: app.py"),
                dict(evidence="named"),
                dict(workspace_path=str(self.first)),
                dict(project="other"),
                dict(board="other"),
                dict(workspace_kind="scratch"),
                dict(body="Metric: `test -s x`\n" + CARD),
                dict(workspace_path="."),
                dict(words="", scope=["one", "", "unused", "owner"]),
            ):
                with self.subTest(args=args):
                    self.assertEqual(self.choose(**args)["action"], "block")
            check.assert_not_called()
            baseline.assert_not_called()

    def test_change_scope_is_not_a_mention(self):
        for words, phrase in (
            ("atlas는 참고만 하고 nova에서만 변경해 주세요", "nova에서만 변경해"),
            ("atlas를 제외하고 nova만 수정해", "nova만 수정해"),
            ("atlas 말고 nova를 고쳐줘", "nova를 고쳐줘"),
            ("atlas와 비교해서 nova에서 수정해주세요", "nova에서 수정"),
            ("‘atlas 수정’이라는 문구를 nova에서만 변경해", "nova에서만 변경해"),
            ("nova만 수정하고 atlas는 건드리지 마", "nova만 수정"),
        ):
            with self.subTest(words=words):
                self.allow_scope(self.second, words, ["one", phrase, "context", "target"], "named")

    def test_scope_rejection_requires_matching_citations(self):
        # Simulated chat judgments, not language rules. For multiple/unsure
        # we deliberately submit a proposal even though chat should ask first.
        cases = (
            # One explicit target: neither a conflicting destination nor a
            # unique file can redirect the request to nova.
            ("atlas에서만 변경해", ["one", "atlas에서만 변경해", "target", "unused"]),
            ("atlas에서만 수정해 주세요. nova는 예시입니다", ["one", "atlas에서만 수정", "target", "context"]),
            ("nova에서 수정하지 말고 atlas에서 변경해", ["one", "atlas에서 변경해", "target", "context"]),
            # Multiple changes judged to span repositories by the chat.
            ("atlas와 nova 모두 수정해", ["multiple", "atlas와 nova 모두 수정해", "target", "target"]),
            ("atlas도 고치고 nova도 고쳐", ["multiple", "atlas도 고치고 nova도 고쳐", "target", "target"]),
            ("두 저장소 모두 수정해", ["multiple", "두 저장소 모두 수정해", "owner", "owner"]),
            ("화면과 서버를 모두 변경해", ["multiple", "화면과 서버를 모두 변경해", "owner", "owner"]),
            ("로그인을 고치고 결제도 수정해", ["multiple", "로그인을 고치고 결제도 수정해", "owner", "owner"]),
            ("청구 화면과 계산 로직을 함께 수정해", ["multiple", "청구 화면과 계산 로직", "owner", "owner"]),
            # Context, exclusions and alternatives: no confirmed destination.
            ("nova는 참고만 해", ["unsure", "nova는 참고만 해", "unused", "context"]),
            ("nova를 제외하고 수정해", ["unsure", "nova를 제외하고 수정해", "unused", "context"]),
            ("nova를 수정하지 마", ["unsure", "nova를 수정하지 마", "unused", "context"]),
            ("atlas 또는 nova에서 수정해", ["unsure", "atlas 또는 nova", "context", "context"]),
            ("atlas와 nova를 비교해", ["unsure", "atlas와 nova를 비교해", "context", "context"]),
            ("nova 얘기를 들었어", ["unsure", "nova 얘기", "unused", "context"]),
            ("‘nova 수정’이라고 했어", ["unsure", "‘nova 수정’", "unused", "context"]),
            ("nova에는 변경하지 마세요", ["unsure", "nova에는 변경하지 마세요", "unused", "context"]),
            ("nova만 언급한 문서를 수정해", ["unsure", "문서를 수정해", "unused", "context"]),
            ("nova라는 단어가 있는 문구를 수정해", ["unsure", "문구를 수정해", "unused", "context"]),
            ("nova 파일 이름을 언급했어", ["unsure", "nova 파일 이름", "unused", "context"]),
            ("nova가 아니라 다른 곳에서 수정해", ["unsure", "다른 곳에서 수정해", "unused", "context"]),
            ("nova에서는 수정하지 마", ["unsure", "nova에서는 수정하지 마", "unused", "context"]),
            # Unresolved or outside both candidates.
            ("어느 쪽인지 모르겠어. 알아서 고쳐", ["unsure", "어느 쪽인지 모르겠어", "unused", "unused"]),
            ("문제를 고쳐줘", ["unsure", "문제를 고쳐줘", "unused", "unused"]),
            ("다른 저장소에서만 수정해", ["unsure", "다른 저장소에서만 수정해", "unused", "unused"]),
            ("shop 프로젝트에서 문제가 좀 있는데 고쳐 주세요.", ["unsure", "문제가 좀 있는데 고쳐 주세요", "unused", "unused"]),
            ("고쳐 주세요", ["unsure", "고쳐 주세요", "unused", "unused"]),
            ("Edit /outside/nova", ["unsure", "Edit /outside/nova", "unused", "unused"]),
            ("외부 레포에서만 수정해", ["unsure", "외부 레포에서만 수정해", "unused", "unused"]),
            ("omega에서만 수정해", ["unsure", "omega에서만 수정해", "unused", "unused"]),
            ("이것 좀 봐줘", ["unsure", "이것 좀 봐줘", "unused", "unused"]),
        )
        self.assertEqual(len(cases), 31)
        self.assertEqual(len({words for words, _ in cases}), 31)
        for words, decision in cases:
            for evidence in ("named", "invoice.py"):
                with self.subTest(words=words, evidence=evidence):
                    self.reject_scope(words, decision, evidence, workspace_path=str(self.second))
            if decision[0] == "one":
                self.allow_scope(self.first, words, decision, "named")
                self.reject_scope(words, decision, "invoice.py")

    def test_only_one_decision_can_proceed(self):
        # Keep a viable destination even for a non-one decision, so neither
        # role count nor a later evidence failure can mask a missing kind guard.
        for words, phrase, roles, evidence in (
            ("Fix the tax calculation and change the display", "tax calculation", ["unused", "owner"], "invoice.py"),
            ("Fix it", "Fix it", ["unused", "owner"], "invoice.py"),
            ("Fix nova", "Fix nova", ["unused", "target"], "named"),
        ):
            with self.subTest(words=words):
                self.allow_scope(self.second, words, ["one", phrase, *roles], evidence)
                for kind in ("multiple", "unsure"):
                    self.reject_scope(words, [kind, phrase, *roles], evidence)

    def test_exclusion_beats_unique_file_and_multiple_is_not_one(self):
        # Include inconsistent proposals: a mentioned candidate cannot be
        # inferred as owner, and a citation for atlas cannot name two targets.
        for words, decision in (
            ("Do not touch nova. Fix the tax calculation.", ["one", "tax calculation", "unused", "context"]),
            ("Never change nova. Fix the tax calculation.", ["one", "nova", "unused", "target"]),
            ("nova에는 손대지 말고 세율 오류를 고쳐줘", ["one", "세율 오류", "unused", "owner"]),
            ("No cambies nova; cambia atlas", ["one", "cambia atlas", "target", "context"]),
            ("Fix atlas and add tests in nova", ["one", "Fix atlas", "target", "target"]),
            ("Change atlas and nova", ["one", "Change atlas", "target", "target"]),
            ("Edit /outside/nova", ["one", "nova", "unused", "target"]),
        ):
            for evidence in ("named", "invoice.py"):
                with self.subTest(words=words, evidence=evidence):
                    self.reject_scope(words, decision, evidence, workspace_path=str(self.second))

    def test_role_count_and_mention_coverage(self):
        words = "Fix atlas and add tests in nova"
        # Counterfactual chat classifications, not permission to split a job.
        self.allow_scope(self.first, words, ["one", "Fix atlas", "target", "context"], "named")
        self.reject_scope(words, ["one", "Fix atlas", "target", "target"], "named")
        self.reject_scope(words, ["one", "Fix atlas", "target", "unused"], "named")
        self.reject_scope(words, ["one", "Fix atlas", "context", "context"], "named")
        self.reject_scope(words, ["one", words, "target", "context"], "named")
        self.allow_scope(self.first, "Change atlas", ["one", "Change atlas", "target", "unused"], "named")
        self.reject_scope("Change atlas", ["one", "Change atlas", "target", "unused"], "invoice.py")
        self.reject_scope("Change atlas", ["one", "Change atlas", "unused", "owner"], "invoice.py")
        self.reject_scope("Change atlas", ["one", "Change atlas", "target", "unknown"], "named")
        self.reject_scope("Change atlas", ["one", "Change atlas", "target", "owner"], "named")

        owner = ["one", "세율 오류", "unused", "owner"]
        self.allow_scope(self.second, "세율 오류를 고쳐줘", owner, "invoice.py")
        self.reject_scope("nova에는 손대지 말고 세율 오류를 고쳐줘", owner, "invoice.py")
        self.reject_scope("세율 오류를 고쳐줘", ["one", "세율 오류", "owner", "owner"], "invoice.py")
        self.reject_scope("세율 오류를 고쳐줘", ["one", "세율 오류", "owner", "unused"], "invoice.py")
        self.reject_scope("세율 오류를 고쳐줘", ["one", "세율 오류", "context", "owner"], "invoice.py")

    def test_identifier_alone_and_external_path_are_not_named_changes(self):
        words = "Never change nova. Fix the tax calculation."
        # Even a wrong chat judgment can be structurally consistent. Change
        # only the citation to isolate the bare-identifier rule.
        self.allow_scope(self.second, words, ["one", "Never change nova", "unused", "target"], "named")
        self.reject_scope(words, ["one", "nova", "unused", "target"], "named")
        decision = ["one", "Edit nova", "unused", "target"]
        self.allow_scope(self.second, "Edit nova", decision, "named")
        self.reject_scope("Edit /outside/nova", ["one", "Edit /outside/nova", "unused", "target"], "named")
        # The same valid atlas citation isolates mention coverage from the
        # independent check for the target name in the citation.
        path = "Compare /outside/nova. Edit atlas"
        self.allow_scope(self.first, path, ["one", "Edit atlas", "target", "unused"], "named")
        self.reject_scope(path, ["one", "Edit atlas", "target", "context"], "named")

    def test_scope_and_evidence_must_agree(self):
        words = "Ne modifiez pas nova. Corrigez la taxe dans atlas."
        scope = ["one", "Corrigez la taxe dans atlas", "target", "context"]
        self.allow_scope(self.first, words, scope, "named")
        self.reject_scope(words, scope, "named", workspace_path=str(self.second))
        self.reject_scope(words, scope, "invoice.py")
        self.reject_scope(words, scope, "invoice.py", workspace_path=str(self.second))
        for bad in (["one", "nova", "context", "context"], ["one", "taxe", "unused", "owner"],
                    ["one", "nova", "target", "target"], ["one", "atlas", "target", "unused"],
                    ["one", "nova", "target", "context"], ["multiple", "nova", "context", "target"],
                    ["unsure", "nova", "context", "target"]):
            for evidence in ("invoice.py", "named"):
                with self.subTest(bad=bad, evidence=evidence):
                    self.reject_scope(words, bad, evidence, workspace_path=str(self.second))
        self.reject_scope(words, ["one", "Ne modifiez pas nova", "target", "context"], "named")
        self.reject_scope(words, ["one", "Corrigez la taxe", "target", "context"], "named")

    def test_missing_or_forged_citations_and_malformed_scopes(self):
        words = "Ne modifiez pas nova. Corrigez la taxe dans atlas."
        for bad in ([], ["one", "nova", "target"], ["one", "fake atlas", "target", "context"],
                    ["one", "", "target", "context"]):
            for evidence in ("named", "invoice.py"):
                with self.subTest(scope=bad, evidence=evidence):
                    self.assert_refused(words=words, scope=bad, evidence=evidence)
                    self.assert_refused(words=words, scope=bad, evidence=evidence, workspace_path=str(self.second))
        self.allow_scope(self.second, self.words, ["one", "tax calculation", "unused", "owner"], "invoice.py")
        for phrase in ("", " ", "invented"):
            self.assert_refused(words=self.words, scope=["one", phrase, "unused", "owner"])

    def test_tool_name_is_not_a_target(self):
        docker = self.home / "docker"
        _init_repo(docker)
        self.project = chat.handover_repository.Project("p_shop", "shop", (docker, self.second))
        words = "Usa docker para verificar el impuesto."
        scope = ["one", "impuesto", "context", "owner"]
        self.reject_scope(words, scope, "named")
        self.allow_scope(self.second, words, scope, "invoice.py")
        self.allow_scope(docker, "修正対象: docker リポジトリ", ["one", "docker リポジトリ", "target", "unused"], "named")

    def test_stale_and_untracked_evidence(self):
        (self.second / "local.py").write_text("local", encoding="utf-8")
        owner = ["one", "tax calculation", "unused", "owner"]
        self.reject_scope(self.words, owner, "local.py")
        self.reject_scope(self.words, owner, "invoice.py", workspace_path=str(self.first))
        self.allow_scope(self.second, self.words, owner, "invoice.py", workspace_path=str(self.second))
        _git(self.second, "add", "local.py")
        self.allow_scope(self.second, self.words, owner, "local.py")
        with (patch.object(chat, "_repositories", return_value=None),
              patch.object(chat.chat_card, "already_passes") as check, patch.object(chat, "_baseline") as baseline):
            turn = chat._Turn(
                ("local", "", ""), "", frozenset(), "default", self.home, "", None, words=self.words, repositories=self.project
            )
            refused = chat._card(turn, "kanban_create", self.args, "call", *chat.chat_card.head(self.args["body"]))
            self.assertEqual(refused["action"], "block")
            self.assertIn("ask", refused["message"])
            check.assert_not_called()
            baseline.assert_not_called()

    def test_native_project_to_completion(self):
        self.exercise_project(explicit=False)

    def test_explicit_project_outside_cwd(self):
        # Exercise the ordinary hooks without requiring a stock installation.
        from types import SimpleNamespace
        from test_main_session import HostCase

        host = HostCase()
        self.addCleanup(host.doCleanups)
        host.setUp()
        import hermes_cli

        (host.home / "projects.db").touch()
        project = SimpleNamespace(id="p_shop", slug="shop", board_slug="default", archived=False,
                                  folders=[SimpleNamespace(path=str(root)) for root in self.project.roots])
        projects = SimpleNamespace(
            list_projects=lambda conn, profile, include_archived: [project],
            shared_projects_root=lambda home: (home, "default"),
            project_for_path=lambda conn, path, profile: project if Path(path) in self.project.roots else None,
            get_project=lambda conn, key, profile: project if profile == "default" and key in ("shop", "p_shop") else None,
        )
        boards = SimpleNamespace(read_board_metadata=lambda slug: {"project_id": project.id})
        with (patch.object(hermes_cli, "projects_db", projects, create=True),
              patch.object(hermes_cli, "kanban_db", boards, create=True),
              patch.object(chat.runtime_paths, "runtime_cwd", return_value=host.home),
              patch.object(chat.chat_card, "already_passes", return_value="") as check):
            host.open("shop 프로젝트에서 청구서 세율 계산을 수정해 주세요.")
            tools = host.request([{"name": "kanban_create"}])
            self.assertIn(json.dumps([str(self.first), str(self.second)]), tools[0]["description"])
            result = host.before("kanban_create", {**self.args, "project": "shop", "body": self.args["body"].replace("tax calculation", "청구서 세율")})
            self.assertEqual(result["args"]["project"], project.id)
            self.assertEqual(result["args"]["workspace_path"], str(self.second))
            self.assertEqual(check.call_args.args[1], str(self.second))

    def test_sibling_prefix_roots_comment_before_create_and_optional_nulls(self):
        app = self.home / "app"
        app_v2 = self.home / "app-v2"
        for root in (app, app_v2):
            _init_repo(root)
        project = chat.handover_repository.Project("p_shop", "shop", (app, app_v2), "shop")
        words = f"Fix bug in {app_v2}"
        body = f"Scope: {json.dumps(['one', words, 'unused', 'target'])}\nRepository: named\n" + CARD
        # Shared path prefix (/app vs /app-v2) must not cause /app to match /app-v2; explicit None for board/workspace_path is treated as omitted.
        self.assertEqual(
            project.select(words, {"project": "shop", "workspace_kind": "worktree", "board": None, "workspace_path": None}, body),
            app_v2,
        )
        # An earlier kanban_comment in the same turn must not block the first kanban_create.
        turn = chat._Turn(
            ("local", "", ""),
            "",
            frozenset(),
            "default",
            self.home,
            "",
            None,
            words=self.words,
            repositories=self.project,
            persons=True,
            narrowed=True,
            replies={"call-note": "Noted."},
        )
        with (patch.dict(chat._turns, {"turn": turn}),
              patch.object(chat, "_repositories", return_value=self.project),
              patch.object(chat.chat_card, "already_passes", return_value="")):
            first = chat.before_tool(dict(turn_id="turn", tool_name="kanban_create", tool_call_id="call-create-1"), self.args)
            self.assertEqual(first["action"], "modify", first)
            second = chat.before_tool(dict(turn_id="turn", tool_name="kanban_create", tool_call_id="call-create-2"), self.args)
            self.assertEqual(second["action"], "block", second)
            self.assertIn("One task per request", second["message"])

    def test_native_explicit_project_outside_cwd(self):
        self.words = "shop 프로젝트에서 청구서 세율 계산을 수정해 주세요."
        self.args["body"] = self.args["body"].replace("tax calculation", "청구서 세율")
        self.exercise_project(explicit=True)

    def exercise_project(self, explicit):
        stock = isolated_stock_command()
        if not stock:
            self.skipTest("no stock Hermes checkout")
        for name in ("other", "private"):
            _init_repo(self.home / name)
        (self.home / "fake" / ".git").mkdir(parents=True)
        for kind in ("worktree", "dir"):
            with self.subTest(kind=kind):
                self.exercise_assignment(stock, kind, explicit)

    def exercise_assignment(self, stock, kind, explicit):
        command, extra = stock
        home = self.home / kind
        home.mkdir()
        (home / "config.yaml").write_text(ON + "        main_session: free\n", encoding="utf-8")
        shutil.copytree(Path(chat.__file__).parent, home / "plugins" / "omh", ignore=shutil.ignore_patterns("__pycache__"))
        env = isolated_stock_env(home, {**extra, "OMH_HOME": str(home / "omh")})

        def run(*argv):
            result = subprocess.run(argv, cwd=home, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        before = _git(self.first, "rev-parse", "HEAD")
        run(command[0], "-P", "-c", NATIVE, self.words, self.args["body"], kind, str(int(explicit)))
        task, path = json.loads((home / "assignment.json").read_text(encoding="utf-8"))
        workspace = Path(path)
        self.assertEqual(workspace == self.second, kind == "dir")
        self.assertEqual(Path(_git(workspace, "rev-parse", "--path-format=absolute", "--git-common-dir")), self.second / ".git")
        self.assertTrue((workspace / "invoice.py").is_file())
        sha = _commit_file(workspace, "invoice.py", "RATE = 2\n", "two")
        args = dict(omh_home=home / "omh", hermes_home=home, board="default", task_id=task)
        with self.assertRaisesRegex(ValueError, "workspace_mismatch"):
            chat.kanban_lifecycle.verify_kanban_task(**args, workdir_override=self.first)
        receipt = chat.kanban_lifecycle.verify_kanban_task(**args)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["commit_sha"], sha)
        self.assertTrue(chat.kanban_lifecycle.evaluate_completion_gate(**args, tool_name="kanban_complete")[0])
        run(*command, "kanban", "complete", task, "--summary", "done")
        shown = run(*command, "kanban", "show", task, "--json")
        self.assertEqual(json.loads(shown[shown.index("{") :])["task"]["status"], "done")
        self.assertEqual(_git(self.first, "rev-parse", "HEAD"), before)
        self.assertEqual(_git(self.first, "status", "--porcelain"), "")
        self.assertFalse((self.first / ".worktrees").exists())


# Supply the chat's file evidence, not a repository or project. Replace only worker launch at dispatch.
NATIVE = """
import json, sys
from pathlib import Path
from hermes_cli import kanban_db as db, projects_db as projects
from hermes_cli.kanban_db_connect import connect
from hermes_cli.kanban_db_dispatch import dispatch_once
from tools.kanban_tools import _handle_create
home = Path.cwd()
sys.path.insert(0, str(home / 'plugins'))
from omh import main_session as chat
from omh.hooks import tool_hooks
first, second = home.parent / 'atlas', home.parent / 'nova'
chat.runtime_paths.runtime_cwd = lambda: first
with projects.connect_closing() as conn:
    pid = projects.create_project(conn, name='shop', folders=[str(first)], board_slug='default')
    assert chat._repositories(home, 'default') is None
    projects.add_folder(conn, pid, str(second))
    projects.add_folder(conn, pid, str(home / 'missing'))
    projects.add_folder(conn, pid, str(home / 'plugins'))
    projects.add_folder(conn, pid, str(home.parent / 'fake'))
    projects.create_project(conn, name='other', folders=[str(home.parent / 'other')])
    projects.create_project(conn, name='private', profile='foreign', folders=[str(home.parent / 'private')])
db.init_db()
conn = connect()
scope = chat._repositories(home, 'default')
assert scope and set(scope.roots) == {first, second}, scope
from unittest.mock import patch
with patch.object(db, 'read_board_metadata', return_value={'project_id': 'other'}):
    assert not chat._repositories(home, 'default').roots
assert not chat._repositories(home, 'foreign').roots
assert chat._repositories(home, 'default', f'{pid} 프로젝트에서 수정', pid) == scope
assert chat._repositories(home, 'default', 'Hermes 프로젝트 shop에서 수정', 'shop') == scope
for request in ('private 프로젝트에서 수정', 'missing 프로젝트에서 수정', 'shop 프로젝트와 other 프로젝트에서 수정',
                'shop 프로젝트와 other 프로젝트를 수정', '“shop 프로젝트에서 수정”이라는 인용', 'shop 프로젝트 말고 other 프로젝트', 'shop 프로젝트는 참고만 해'):
    # No project confirmation: even a literal key is insufficient.
    assert not chat._repositories(home, 'default', request).roots, request
for request in ('“shop 프로젝트에서 수정”이라는 인용', 'shop 프로젝트는 참고만 해'):
    assert chat._repositories(home, 'default', request, 'shop') == scope
for request in ('shop 프로젝트와 other 프로젝트에서 수정', 'shop 프로젝트와 other 프로젝트를 수정', 'shop 프로젝트 말고 other 프로젝트'):
    assert not chat._repositories(home, 'default', request, 'shop').roots
with patch.object(db, 'read_board_metadata', return_value={'project_profile': 'foreign', 'project_id': pid}):
    assert not chat._repositories(home, 'default').roots
for key in ('private', 'missing'):
    assert not chat._repositories(home, 'default', key, key).roots
assert not chat._repositories(home, 'default', 'shop other', 'shop', discover=True).roots
assert chat._repositories(home / 'profiles' / 'foreign', 'foreign') is None
proposal = dict(project=pid, workspace_kind='dir')
named = 'Scope: ["one", "Change nova", "unused", "target"]\\nRepository: named'
assert scope.select('Change nova', proposal, named) == second
for foreign in ('other', 'private', 'fake'):
    wrong = dict(proposal, workspace_path=str(home.parent / foreign))
    assert scope.select('Change nova', wrong, named) is None
    assert scope.select('Change ' + foreign, proposal, named.replace('Change nova', 'Change ' + foreign)) is None
from hermes_cli import plugin_session
from gateway import session_context
explicit = sys.argv[4] == '1'
if explicit:
    chat.runtime_paths.runtime_cwd = lambda: home if sys.argv[3] == 'worktree' else home.parent / 'other'
session = {'HERMES_SESSION_PLATFORM': 'local', 'HERMES_SESSION_CHAT_ID': 'demo'}
with patch.object(plugin_session, 'session_source', return_value='tui'), patch.object(
    session_context, 'bound_session_env', side_effect=lambda key: session.get(key, '')
), patch.object(chat, '_nobody', return_value=''):
    chat.open_turn(turn_id='turn', user_message=sys.argv[1], hermes_home=home)
    turn = chat._turns['turn']
    assert turn.words == sys.argv[1], turn.words
    assert turn.repositories == scope, turn.repositories
    tool = {'name': 'kanban_create', 'parameters': {'properties': {'project': {'type': 'string'}}}}
    offered = chat._narrow({'tools': [tool]}, turn)['tools'][0]
    assert 'project' in offered['parameters']['properties']
    assert json.dumps([str(first), str(second)]) in offered['description']
args = dict(title='invoice', project=pid, body=sys.argv[2], assignee='default', workspace_kind=sys.argv[3])
if explicit:
    args['project'] = 'SHOP' if sys.argv[3] == 'worktree' else pid
with patch.object(chat.chat_card, 'already_passes') as check, patch.object(chat, '_baseline') as baseline:
    for key in ('private', 'missing', 'other'):
        rejected = tool_hooks.pre_tool_call(turn_id='turn', tool_name='kanban_create', args={**args, 'project': key})
        assert rejected['action'] == 'block', rejected
    for request, kind, phrase in (
        ('shop 프로젝트에서 문제가 좀 있는데 고쳐 주세요.', 'unsure', '문제가 좀 있는데 고쳐 주세요'),
        ('shop 프로젝트에서 제목과 계산을 모두 변경해 주세요.', 'multiple', '제목과 계산을 모두 변경해 주세요'),
    ):
        assert phrase in request
        def propose(decision):
            lines = args['body'].splitlines()
            lines[1] = 'Scope: ' + json.dumps([decision, phrase, 'unused', 'owner'])
            return dict(args, body='\\n'.join(lines))
        control = propose('one')
        assert scope.select(request, control, chat.chat_card.head(control['body'])[2]) == second
        with patch.object(turn, 'words', request):
            rejected = tool_hooks.pre_tool_call(turn_id='turn', tool_name='kanban_create', args=propose(kind))
            assert rejected['action'] == 'block' and 'ask' in rejected['message'], rejected
    check.assert_not_called()
    baseline.assert_not_called()
    assert not db.list_tasks(conn)
with patch.object(chat.chat_card, 'already_passes', wraps=chat.chat_card.already_passes) as check:
    change = tool_hooks.pre_tool_call(turn_id='turn', tool_name='kanban_create', args=args, tool_call_id='call')
    assert check.call_args.args[1] == str(second), check.call_args
assert change['action'] == 'modify', change
created = json.loads(_handle_create({**args, **change['args']}))
assert created.get('project_id') == pid and created['workspace_path'] == str(second), created
assert chat.before_tool(dict(turn_id='turn', tool_name='kanban_create'), args)['action'] == 'block'
assert len(db.list_tasks(conn)) == 1
result = dispatch_once(conn, spawn_fn=lambda *args, **kwargs: None)
assert result.spawned, result
card = db.get_task(conn, created['task_id'])
assert card.status == 'running' and card.workspace_path == result.spawned[0][2]
Path('assignment.json').write_text(json.dumps([card.id, card.workspace_path]), encoding='utf-8')
"""
