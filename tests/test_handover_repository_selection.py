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
        data = {**self.args, "body": self.args["body"].replace("invoice.py", evidence), **args}
        if scope is not None:
            data["body"] = data["body"].replace('["one", "tax calculation", "unused", "owner"]', json.dumps(scope))
        with patch.dict(chat._turns, {"turn": turn}), patch.object(chat, "_repositories", return_value=self.project):
            return chat.before_tool(dict(turn_id="turn", tool_name="kanban_create"), data)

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
                dict(words="Change atlas and nova", evidence="named"),
                dict(words="Change atlas"),
                dict(evidence="named"),
                dict(workspace_path=str(self.first)),
                dict(project="other"),
                dict(board="other"),
                dict(workspace_kind="scratch"),
                dict(body="Metric: `test -s x`\n" + CARD),
                dict(workspace_path="."),
                dict(words=""),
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
                result = self.choose(words=words, evidence="named", scope=["one", phrase, "context", "target"])
                self.assertEqual(result["args"]["workspace_path"], str(self.second))

    def test_invalid_scope_blocks_even_unique_file(self):
        with patch.object(chat.chat_card, "already_passes", return_value="") as check, patch.object(chat, "_baseline") as baseline:
            for words in (
                "atlas에서만 변경해", "atlas와 nova 모두 수정해", "atlas도 고치고 nova도 고쳐",
                "nova는 참고만 해", "nova를 제외하고 수정해", "nova를 수정하지 마",
                "atlas 또는 nova에서 수정해", "atlas와 nova를 비교해", "nova 얘기를 들었어",
                "‘nova 수정’이라고 했어", "어느 쪽인지 모르겠어. 알아서 고쳐", "두 저장소 모두 수정해",
                "화면과 서버를 모두 변경해", "문제를 고쳐줘", "다른 저장소에서만 수정해",
                "shop 프로젝트에서 문제가 좀 있는데 고쳐 주세요.", "고쳐 주세요", "로그인을 고치고 결제도 수정해",
                "atlas에서만 수정해 주세요. nova는 예시입니다", "nova에는 변경하지 마세요",
                "nova만 언급한 문서를 수정해", "nova라는 단어가 있는 문구를 수정해", "Edit /outside/nova",
                "nova에서 수정하지 말고 atlas에서 변경해", "외부 레포에서만 수정해",
                "omega에서만 수정해", "nova 파일 이름을 언급했어", "nova가 아니라 다른 곳에서 수정해",
                "청구 화면과 계산 로직을 함께 수정해", "nova에서는 수정하지 마", "이것 좀 봐줘",
            ):
                for evidence in ("named", "invoice.py"):
                    with self.subTest(words=words, evidence=evidence):
                        result = self.choose(words=words, evidence=evidence, workspace_path=str(self.second))
                        self.assertEqual(result["action"], "block")
            check.assert_not_called()
            baseline.assert_not_called()

    def test_exclusion_beats_unique_file_and_multiple_is_not_one(self):
        with patch.object(chat.chat_card, "already_passes") as check, patch.object(chat, "_baseline") as baseline:
            for words, decision in (
                ("Do not touch nova. Fix the tax calculation.", ["one", "tax calculation", "unused", "context"]),
                ("Never change nova. Fix the tax calculation.", ["one", "nova", "unused", "target"]),
                ("nova에는 손대지 말고 세율 오류를 고쳐줘", ["one", "세율 오류", "unused", "owner"]),
                ("No cambies nova; cambia atlas", ["one", "cambia atlas", "target", "context"]),
                ("Fix atlas and add tests in nova", ["one", "Fix atlas", "target", "target"]),
                ("Fix the tax calculation and change the display", ["multiple", "tax calculation", "unused", "owner"]),
                ("Fix it", ["unsure", "Fix it", "unused", "owner"]),
                ("Edit /outside/nova", ["one", "nova", "unused", "target"]),
            ):
                for evidence in ("named", "invoice.py"):
                    result = self.choose(words=words, scope=decision, workspace_path=str(self.second), evidence=evidence)
                    self.assertEqual(result["action"], "block", words)
                    self.assertIn("ask", result["message"])
            check.assert_not_called()
            baseline.assert_not_called()

    def test_scope_and_evidence_must_agree(self):
        words = "Ne modifiez pas nova. Corrigez la taxe dans atlas."
        scope = ["one", "Corrigez la taxe dans atlas", "target", "context"]
        with patch.object(chat.chat_card, "already_passes", return_value="") as check, patch.object(chat, "_baseline") as baseline:
            for bad in (scope, ["one", "nova", "context", "context"], ["one", "taxe", "unused", "owner"],
                        ["one", "nova", "target", "target"], ["one", "atlas", "target", "unused"],
                        ["one", "nova", "target", "context"], ["one", "fake atlas", "target", "context"],
                        ["multiple", "nova", "context", "target"], ["unsure", "nova", "context", "target"], [], ["one", "nova", "target"]):
                for evidence in ("invoice.py", "named"):
                    with self.subTest(bad=bad, evidence=evidence):
                        result = self.choose(words=words, scope=bad, evidence=evidence, workspace_path=str(self.second))
                        self.assertEqual(result["action"], "block")
            for evidence in ("invoice.py", "named"):
                self.assertEqual(self.choose(words=words, scope=scope, evidence=evidence)["action"],
                                 "modify" if evidence == "named" else "block")
            self.assertEqual(check.call_count, 1)
            self.assertEqual(check.call_args.args[1], str(self.first))
            baseline.assert_not_called()

    def test_tool_name_is_not_a_target(self):
        docker = self.home / "docker"
        _init_repo(docker)
        self.project = chat.handover_repository.Project("p_shop", "shop", (docker, self.second))
        words = "Usa docker para verificar el impuesto."
        scope = ["one", "impuesto", "context", "owner"]
        self.assertEqual(self.choose(words=words, scope=scope, evidence="named")["action"], "block")
        self.assertEqual(self.choose(words=words, scope=scope)["args"]["workspace_path"], str(self.second))
        explicit = self.choose(words="修正対象: docker リポジトリ", scope=["one", "docker リポジトリ", "target", "unused"], evidence="named")
        self.assertEqual(explicit["args"]["workspace_path"], str(docker))

    def test_stale_and_untracked_evidence(self):
        (self.second / "local.py").write_text("local", encoding="utf-8")
        self.assertEqual(self.choose(evidence="local.py")["action"], "block")
        self.assertEqual(self.choose(words="Edit /outside/nova", evidence="named")["action"], "block")
        with patch.object(chat, "_repositories", return_value=None):
            turn = chat._Turn(
                ("local", "", ""), "", frozenset(), "default", self.home, "", None, words=self.words, repositories=self.project
            )
            refused = chat._card(turn, "kanban_create", self.args, "call", *chat.chat_card.head(self.args["body"]))
            self.assertEqual(refused["action"], "block")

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
    assert not chat._repositories(home, 'default', request).roots, request
with patch.object(db, 'read_board_metadata', return_value={'project_profile': 'foreign', 'project_id': pid}):
    assert not chat._repositories(home, 'default').roots
for key in ('private', 'missing'):
    assert not chat._repositories(home, 'default', key, key).roots
assert not chat._repositories(home, 'default', 'shop other', 'shop', discover=True).roots
assert chat._repositories(home / 'profiles' / 'foreign', 'foreign') is None
for foreign in ('other', 'private', 'fake'):
    assert not scope.select('Change ' + foreign, dict(project=pid, workspace_kind='dir', workspace_path=str(home.parent / foreign)), 'Repository: named')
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
    for request in ('shop 프로젝트에서 문제가 좀 있는데 고쳐 주세요.', 'shop 프로젝트에서 제목과 계산을 모두 변경해 주세요.'):
        with patch.object(turn, 'words', request):
            rejected = tool_hooks.pre_tool_call(turn_id='turn', tool_name='kanban_create', args=args)
            assert rejected['action'] == 'block', rejected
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
