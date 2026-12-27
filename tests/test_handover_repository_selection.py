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
        self.args = dict(workspace_kind="worktree", assignee="default", body="Reply: Fixing it.\nRepository: invoice.py\n" + CARD)

        self.project = chat.handover_repository.Project("p_shop", "shop", (self.first, self.second))

    def choose(self, *, words=None, evidence="invoice.py", **args):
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
        with patch.dict(chat._turns, {"turn": turn}), patch.object(chat, "_repositories", return_value=self.project):
            return chat.before_tool(dict(turn_id="turn", tool_name="kanban_create"), data)

    def test_invoice_change_without_a_repository_name(self):
        note = chat._hand_over(self.home, self.project)
        self.assertIn(str(self.second), note)
        self.assertIn("read-only", note)
        self.assertIn("do not file", note)
        with patch.object(chat.chat_card, "already_passes", return_value="") as check:
            result = self.choose()
            self.assertEqual(check.call_args.args[1], str(self.second))
            self.assertEqual(result["args"]["project"], "p_shop")
            self.assertEqual(result["args"]["board"], "shop")
            self.assertEqual(result["args"]["workspace_path"], str(self.second))

    def test_named_primary_and_secondary(self):
        for root in self.project.roots:
            result = self.choose(words=f"Change {root.name} only", evidence="named", workspace_kind="dir", workspace_path=str(root))
            self.assertEqual(result["args"]["workspace_path"], str(root))

    def test_no_fallback_or_partial_card_before_checks(self):
        with patch.object(chat.chat_card, "already_passes") as check, patch.object(chat, "_baseline") as baseline:
            for args in (
                dict(evidence="app.py"),
                dict(evidence="missing"),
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
        stock = isolated_stock_command()
        if not stock:
            self.skipTest("no stock Hermes checkout")
        for name in ("other", "private"):
            _init_repo(self.home / name)
        (self.home / "fake" / ".git").mkdir(parents=True)
        for kind in ("worktree", "dir"):
            with self.subTest(kind=kind):
                self.exercise_assignment(stock, kind)

    def exercise_assignment(self, stock, kind):
        command, extra = stock
        home = self.home / kind
        home.mkdir()
        (home / "config.yaml").write_text(ON, encoding="utf-8")
        shutil.copytree(Path(chat.__file__).parent, home / "plugins" / "omh", ignore=shutil.ignore_patterns("__pycache__"))
        env = isolated_stock_env(home, {**extra, "OMH_HOME": str(home / "omh")})

        def run(*argv):
            result = subprocess.run(argv, cwd=home, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        before = _git(self.first, "rev-parse", "HEAD")
        run(command[0], "-P", "-c", NATIVE, self.words, self.args["body"], kind)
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
assert chat._repositories(home / 'profiles' / 'foreign', 'foreign') is None
for foreign in ('other', 'private', 'fake'):
    assert not scope.select('Change ' + foreign, dict(workspace_kind='dir', workspace_path=str(home.parent / foreign)), 'Repository: named')
turn = chat._Turn(('local', '', ''), '', frozenset(), 'default', home, chat._hand_over(home, scope), None,
                  repositories=scope, words=sys.argv[1], persons=True, narrowed=True)
chat._turns['turn'] = turn
args = dict(title='invoice', body=sys.argv[2], assignee='default', workspace_kind=sys.argv[3])
change = tool_hooks.pre_tool_call(turn_id='turn', tool_name='kanban_create', args=args, tool_call_id='call')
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
