"""Two views of one consented pair; no provider, gateway or live home."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from omh.mcp import bridge
from omh.paths import OmhPaths


class WorkTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.paths = OmhPaths(self.root / 'omh', self.root / 'hermes')

    def board(self, actor='hermes', key='a' * 64):
        from omh.mcp import agent_work
        return agent_work.Board(self.paths, key, actor)

    def test_explicit_pair_only_catalog(self):
        query = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}
        baseline = bridge.handle_mcp_message(self.paths, query)
        names = {row['name'] for row in baseline['result']['tools']}
        self.assertNotIn('omh_task_create', names)
        self.assertTrue(hasattr(bridge, 'work_tools'), 'no consent-scoped tools yet')
        self.assertEqual({row['name'] for row in bridge.work_tools()}, {
            'omh_plan_get', 'omh_plan_upsert', 'omh_plan_step_update', 'omh_task_list', 'omh_task_create',
            'omh_task_claim', 'omh_task_update', 'omh_handoff_read', 'omh_handoff_write'})
        self.assertFalse(self.paths.omh_home.exists())

    def test_both_agents_update_one_plan_and_checkpoint_with_deltas(self):
        left, right = self.board(), self.board('antigravity')
        self.assertEqual(left.call('omh_handoff_read', {})['revision'], 0)
        self.assertFalse(self.paths.omh_home.exists())
        plan = left.call('omh_plan_upsert', {'revision': 0, 'goal': 'Ship', 'steps': ['Check', 'Deliver']})
        self.assertEqual(plan['revision'], 1)
        self.assertEqual(right.call('omh_plan_get', {})['plan']['goal'], 'Ship')
        right.call('omh_plan_step_update', {'revision': 1, 'step': 1, 'status': 'done'})
        right.call('omh_handoff_write', {'revision': 2, 'summary': 'Checks passed', 'next': 'Deliver',
                                         'decisions': 'Wait for review', 'memory_ids': ['mem_1234567890abcdef']})
        delta = left.call('omh_handoff_read', {'since': 1})
        self.assertEqual(delta['plan']['steps'][0]['status'], 'done')
        self.assertEqual(delta['handoff']['next'], 'Deliver')
        self.assertEqual(delta['actor'], 'antigravity')
        self.assertNotIn('tasks', delta)
        self.assertNotIn('handoff', right.call('omh_handoff_read', {'since': 3}))
        self.assertEqual(self.board(key='b' * 64).call('omh_handoff_read', {})['revision'], 0)
        if os.name != 'nt':
            self.assertEqual(left.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(left.path.parent.stat().st_mode & 0o777, 0o700)

    def test_scoped_stdio_rechecks_live_visit_and_never_accepts_scope_from_model(self):
        import subprocess
        import sys
        from omh.mcp import agent_work

        self.assertTrue(hasattr(agent_work, 'Visit'), 'no scoped MCP visit')
        if subprocess.run([sys.executable, '-I', '-P', '-c', 'import omh.cli'], cwd=self.root,
                          capture_output=True, timeout=15).returncode:
            self.skipTest('needs an installed OMH')
        from omh.tui.agent_switch import Link

        link = Link(self.paths, self.root)
        link.bind('hermes-1', 'chat')
        visit = agent_work.Visit(self.paths, self.root, 'antigravity')
        board = visit.open(link.scope, 'hermes-1', 'chat')
        spec = bridge.build_mcp_manifest(self.paths, command=sys.executable)['server']
        command = [sys.executable, '-I', '-P', '-m', 'omh.cli', *spec['args'], '--agent-visit', visit.name]

        def rpc(method, name=None, **args):
            request = {'jsonrpc': '2.0', 'id': 1, 'method': method}
            if name:
                request['params'] = {'name': name, 'arguments': args}
            return json.dumps(request) + '\n'

        create = rpc('tools/call', 'omh_task_create', revision=0, title='Ready')
        frames = (rpc('initialize') + rpc('tools/list') + create + create +
                  rpc('tools/call', 'omh_memory_recall', repo_root=str(self.root.parent)))
        result = subprocess.run(command, cwd=self.root, text=True, input=frames, check=True,
                                capture_output=True, timeout=25)
        hello, listed, added, stale, foreign = [json.loads(line)['result'] for line in result.stdout.splitlines()]
        self.assertIn('omh_handoff_read', hello['instructions'])
        self.assertIn('omh_task_create', [t['name'] for t in listed['tools']])
        self.assertFalse(added['isError'])
        self.assertTrue(stale['isError'])
        self.assertTrue(foreign['isError'])
        self.assertEqual(board.call('omh_task_list', {})['tasks'][0]['title'], 'Ready')
        peer = agent_work.connect(self.paths, visit.name)
        visit.close()
        with self.assertRaises(ValueError):
            peer.call('omh_task_list', {})
        with self.assertRaises(ValueError):
            agent_work.connect(self.paths, '../other')

    def test_simultaneous_claim_has_one_owner_no_lost_update(self):
        boards = [self.board(), self.board('antigravity')]
        boards[0].call('omh_task_create', {'revision': 0, 'title': 'Check the build'})

        def claim(board):
            try:
                return board.call('omh_task_claim', {'revision': 1, 'task': 1})['actor']
            except ValueError as exc:
                self.assertIn('revision', str(exc))
                return None

        with ThreadPoolExecutor(2) as executor:
            winners = [name for name in executor.map(claim, boards) if name]
        self.assertEqual(len(winners), 1)
        winner, other = sorted(boards, key=lambda b: b.actor != winners[0])
        self.assertEqual(other.call('omh_task_list', {})['tasks'][0]['owner'], winner.actor)
        with self.assertRaises(ValueError):
            other.call('omh_task_update', {'revision': 2, 'task': 1, 'status': 'done'})
        winner.call('omh_task_update', {'revision': 2, 'task': 1, 'status': 'blocked', 'note': 'Needs review'})
        other.call('omh_task_claim', {'revision': 3, 'task': 1})
        other.call('omh_task_update', {'revision': 4, 'task': 1, 'status': 'done'})
        self.assertEqual(winner.call('omh_task_list', {})['tasks'][0]['status'], 'done')

    def test_rejects_spoofed_fields_unsafe_text_invalid_revision_and_corrupt_state(self):
        board = self.board()
        board.call('omh_task_create', {'revision': 0, 'title': 'Normal task'})
        before = board.path.read_bytes()
        for change in ({'revision': True}, {'revision': 0}, {'actor': 'antigravity'}, {'path': '/any'},
                       {'title': 'x' * 4096}, {'title': 'x\x1b[2J'}, {'title': 'password=secret12345'}):
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                board.call('omh_task_create', {'revision': 1, 'title': 'Normal', **change})
        self.assertEqual(board.path.read_bytes(), before)
        self.assertNotIn('secret12345', json.dumps(board.call('omh_handoff_read', {})))
        board.path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            board.call('omh_task_create', {'revision': 0, 'title': 'Do not reset'})
        self.assertEqual(board.path.read_bytes(), b'{}')

    @unittest.skipIf(os.name == 'nt', 'POSIX link and mode checks')
    def test_refuses_aliases_and_world_readable_files(self):
        board = self.board()
        board.call('omh_task_create', {'revision': 0, 'title': 'Private'})
        board.path.chmod(0o644)
        with self.assertRaises(ValueError):
            board.call('omh_handoff_read', {})
        board.path.chmod(0o600)
        target = board.path.rename(self.root / 'other')
        board.path.symlink_to(target)
        with self.assertRaises(ValueError):
            board.call('omh_task_create', {'revision': 1, 'title': 'Never'})
        self.assertTrue(board.path.is_symlink())
        self.assertNotIn('Never', target.read_text())
