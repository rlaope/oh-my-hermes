"""Paired board controls, without a provider, native worker or personal home."""
from __future__ import annotations

from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from omh.mcp.agent_work import Board
from omh.paths import OmhPaths
from omh.tui import agent_sync
from omh.tui.agent_switch import Link, MAX_CONTEXT, _draft
from omh.tui.agent_workspace import Workspace
from omh.tui.transcript import AssistantBlock, Transcript


class ObjectiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        paths = OmhPaths(root / 'omh', root / 'hermes')
        self.link = Link(paths, root, sync=True, context=_draft('Hermes', [('user', 'Opening dialogue')]))
        self.link.bind('chat', 'paired')
        self.enterContext(patch.object(agent_sync, '_git', return_value={}))
        self.enterContext(patch.object(agent_sync.dag_block, 'read_graph', return_value=None))
        self.sync = self.visit('antigravity')
        self.peer = self.visit('hermes')
        self.board = self.sync.current()

    def visit(self, actor):
        sync = agent_sync.Sync(self.link, actor)
        self.addCleanup(sync.close)
        sync.open()
        return sync

    def report(self, command, sync=None):
        name, _, arg = command.partition(' ')
        # Each runtime command gets a new handler, not a new visit.
        return '\n'.join(Workspace().report(sync or self.sync, name, arg))

    def resolution(self, preview, action='apply'):
        match = re.search(r'/sync resolve \S+ ' + action, preview)
        self.assertIsNotNone(match, preview)
        return match[0]

    def test_goal_family_is_shared_work_and_preserves_plan_progress(self):
        self.report('/todos plan 1 Original | Inspect | Check')
        self.report('/todos step 2 1 done')
        self.assertIn('revision 4', self.report('/goal Release'))
        self.assertIn('Build', self.report('/subgoal Build'))
        self.report('/todos criterion 5 Boots offline')
        self.report('/todos milestone 6 First release candidate')
        self.report('/todos depends 7 4 2 3')
        work = self.peer.current().call('omh_handoff_read', {})
        self.assertEqual(work['revision'], 8)
        self.assertEqual(work['plan']['steps'][0]['status'], 'done')
        self.assertEqual(work['plan']['goal'], 'Original')
        self.assertEqual([t['kind'] for t in work['tasks']], ['goal', 'subgoal', 'criterion', 'milestone'])
        self.assertEqual([t['parent'] for t in work['tasks'][1:]], [1, 1, 1])
        self.assertEqual(work['tasks'][3]['depends_on'], [2, 3])
        before = self.board.path.read_bytes()
        for command in ('/goal', '/workspace goal', '/workspace', '/todos'):
            view = self.report(command, self.peer)
            for label in ('Release', 'Build', 'Acceptance', 'Boots offline', 'Milestone', 'depends on #2, #3'):
                self.assertIn(label, view)
        self.assertIn('Build', self.report('/workspace subgoal', self.peer))
        self.assertIn('depends_on', self.report('/sync preview', self.peer))
        self.assertEqual(self.board.path.read_bytes(), before)
        self.assertFalse(self.sync.request or self.peer.request)
        self.assertIn('Boots offline', self.report('/goal', self.visit('hermes')))

    def test_dependencies_are_acyclic_and_enforced_at_the_same_claim_boundary_for_both_agents(self):
        self.report('/todos add 1 A')
        self.report('/todos add 2 B')
        self.report('/todos add 3 C')
        self.report('/todos depends 4 2 1')
        self.assertIn('depends on #2', self.report('/todos depends 5 3 2'))
        before = self.board.path.read_bytes()
        for args in ('1 1', '1 3', '1 2 2', '1 4', '0 1', '1 0', '5 1', '1', '1 -1'):
            with self.subTest(args=args):
                self.assertIn('refused', self.report('/todos depends 6 ' + args))
                self.assertEqual(self.board.path.read_bytes(), before)
        with self.assertRaises(ValueError):
            self.peer.current().call('omh_task_claim', {'revision': 6, 'task': 2})
        self.assertIn('refused', self.report('/todos claim 6 3'))
        self.assertIn('revision 7', self.report('/todos claim 6 1'))
        self.assertIn('refused', self.report('/todos depends 7 1 3', self.peer))
        self.report('/todos done 7 1')
        self.assertIn('revision 9', self.report('/todos claim 8 2', self.peer))
        self.assertIn('refused', self.report('/todos depends 9 2 none'))
        self.assertIn('revision 10', self.report('/todos depends 9 3 none'))
        self.assertIn('revision 11', self.report('/todos claim 10 3'))

    def test_conflict_is_reviewable_without_writing_and_resolution_is_explicit_and_one_use(self):
        self.report('/todos plan 1 Deliver | Write')
        self.report('/todos step 2 1 blocked Missing fixture', self.peer)
        before = self.board.path.read_bytes()
        conflict = self.report('/todos step 2 1 done Built locally')
        for word in ('refused', 'Current', '│', 'Proposed', 'Write', 'Missing fixture', 'Built locally'):
            self.assertIn(word, conflict)
        apply = self.resolution(conflict)
        self.report(apply, self.peer)
        self.assertEqual(self.board.path.read_bytes(), before)
        self.assertIn('Kept', self.report(self.resolution(conflict, 'keep')))
        self.report(apply)
        self.assertEqual(self.board.path.read_bytes(), before)
        latest = self.resolution(self.report('/todos step 2 1 done Updated'))
        self.report(apply)
        self.assertEqual(self.board.path.read_bytes(), before)
        self.assertIn('revision 4', self.report(latest))
        self.report(latest)
        result = self.board.call('omh_handoff_read', {})
        self.assertEqual(result['revision'], 4)
        self.assertEqual(result['plan']['steps'][0]['note'], 'Updated')

    def test_resolution_cannot_overwrite_newer_work_take_ownership_or_survive_pause(self):
        self.report('/todos add 1 Task')
        apply = self.resolution(self.report('/todos claim 1 1'))
        self.report('/todos claim 2 1', self.peer)
        before = self.board.path.read_bytes()
        self.assertIn('refused', self.report(apply))
        finish = self.resolution(self.report('/todos done 2 1'))
        self.assertIn('refused', self.report(finish))
        add = self.resolution(self.report('/todos add 2 Deferred'))
        self.sync.pause()
        self.sync.resume()
        self.report(add)
        self.assertEqual(before, self.board.path.read_bytes())

    def test_implicit_subgoal_cannot_silently_move_to_an_unseen_parent(self):
        self.report('/goal Original')
        self.report('/goal New scope', self.peer)
        before = self.board.path.read_bytes()
        conflict = self.report('/subgoal Specific work')
        self.assertIn('New scope', conflict)
        self.assertIn('Specific work', conflict)
        self.assertEqual(self.board.path.read_bytes(), before)
        self.report(self.resolution(conflict))
        self.assertEqual(self.board.call('omh_task_list', {})['tasks'][-1]['parent'], 2)

    def test_diff_and_budget_follow_the_quote_not_an_estimated_token_count_or_a_delivery(self):
        before = self.board.path.read_bytes()
        budget = self.report('/sync budget')
        diff = self.report('/sync diff')
        self.assertIn('hermes', diff)
        self.assertNotIn('Opening dialogue', budget + diff)
        self.assertEqual(self.board.path.read_bytes(), before)
        sent = self.sync.prompt('Start')
        self.assertIn('Opening dialogue', sent)
        self.assertIn(f"{len(sent) - len('Start')}/{MAX_CONTEXT} characters", budget)
        transcript = Transcript()
        transcript.last_completed_assistant = AssistantBlock('Private reply', done=True)
        self.sync.complete(transcript)
        self.assertIn('No changes', self.report('/sync diff'))
        self.assertIn(f'0/{MAX_CONTEXT} characters', self.report('/sync budget'))
        self.peer.current().call('omh_plan_upsert', dict(revision=2, goal='New plan', steps=['大' * 200] * 48))
        before = self.board.path.read_bytes()
        budget = self.report('/sync budget')
        self.assertIn('partial', budget)
        self.assertIn('plan', budget)
        diff = self.report('/sync diff')
        for word in ('r1', 'r3', 'New plan'):
            self.assertIn(word, diff)
        self.assertNotIn('Private reply', diff + budget)
        self.assertNotIn('antigravity r2', diff)
        self.assertEqual((self.sync.request, self.sync.delivered), ('', 0))
        self.assertEqual(before, self.board.path.read_bytes())
        self.assertIn(f"{len(self.sync.prompt('Go')) - 2}/{MAX_CONTEXT} characters", budget)

    def test_handoff_and_timeline_distinguish_open_tasks_from_completed_tasks(self):
        self.report('/todos add 1 Build')
        self.report('/todos claim 2 1')
        self.report('/todos done 3 1')
        self.report('/todos add 4 Package')
        before = self.board.path.read_bytes()
        text = self.report('/sync handoff')
        self.assertIn('#1: Build', text)
        self.assertIn('Remaining', text)
        self.assertIn('#2: Package', text)
        self.assertEqual(before, self.board.path.read_bytes())

    def test_prepared_handoff_is_bounded_and_does_not_turn_reports_into_verification(self):
        self.assertIn('not observed', self.report('/sync handoff'))
        peer = self.peer.current()
        peer.checkpoint(dict(goal='Raw request', recent=[dict(role='agent', excerpt='Raw reply')],
                             dag=dict(run='run-a', verdict='verify_failed', lanes=[
                                 dict(role='verify', id='smoke', state='failed', handoff_checked=False, log='Raw log'),
                                 dict(role='work', id='unrelated', state='done')])))
        peer.call('omh_handoff_write', dict(revision=2, summary='Checkpoint', decisions='Use SQLite', next='Fix boot'))
        peer.call('omh_plan_upsert', dict(revision=3, goal='Release', steps=['Refactor', 'Pending work']))
        peer.call('omh_plan_step_update', dict(revision=4, step=1, status='done'))
        self.report('/todos add 5 Prepare artifact')
        self.report('/todos claim 6 1')
        self.report('/todos done 7 1')
        before = self.board.path.read_bytes()
        view = self.report('/sync handoff')
        self.assertEqual(view, self.report('/workspace handoff'))
        for word in ('Prepared', 'nothing sent', 'Refactor', 'Prepare artifact', 'Use SQLite', 'Fix boot',
                     'Verification', 'smoke', 'failed', 'not checked'):
            self.assertIn(word, view)
        for hidden in ('Raw', 'unrelated', 'Pending work', 'Opening dialogue'):
            self.assertNotIn(hidden, view)
        self.assertEqual(before, self.board.path.read_bytes())
        self.assertFalse(self.sync.request or self.sync.delivered)
        with self.board.edit() as row:
            row['data']['plan']['steps'] = [dict(title='w' * 200, status='done')] * 48
        view = self.report('/sync handoff')
        self.assertLessEqual(len(view), 2400)
        self.assertIn('failed', view)
        self.assertIn('more', view)

    def test_inactive_unsafe_or_revoked_commands_never_publish_or_reveal_data(self):
        self.report('/goal Safe objective')
        self.assertIn('Safe objective', self.report('/goal'))
        before = self.board.path.read_bytes()
        for command in ('/goal password=invalid-fixture', '/subgoal bad\nline', '/goal ' + 'x' * 201,
                        '/todos milestone 1 password=invalid-fixture', '/subgoal <omh-context>hidden'):
            text = self.report(command)
            self.assertNotIn('invalid-fixture', text)
            self.assertNotIn('/sync resolve', text)
            self.assertEqual(before, self.board.path.read_bytes())
        load = Board._load

        def revoked(board):
            result = load(board)
            self.sync.visit.close()
            return result

        with patch.object(Board, '_load', revoked):
            self.assertNotIn('Safe objective', self.report('/goal'))
        for command in ('/goal', '/subgoal X', '/sync diff', '/sync budget', '/sync handoff', '/sync refresh'):
            self.assertIn('No active sync', self.report(command))
        self.assertEqual(before, self.board.path.read_bytes())
