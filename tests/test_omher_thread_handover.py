"""Local thread → Bot Chat. Never use a live profile or board."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import sqlite3
import sys
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from omh.plugin_bundle.omh import thread_handover as relay

import _run_temp  # noqa: F401  (private temp directory for this run)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        home = patch.object(Path, 'home', return_value=self.root)
        home.start()
        self.addCleanup(home.stop)

    def test_invalid_ticket_never_opens_storage(self):
        with self.assertRaises(ValueError):
            relay.Binding(self.root, 'bot', 'source', 'main', 'project', '../other').issue('test')
        self.assertFalse((self.root / '.omher').exists())

    @unittest.skipUnless(hasattr(os, 'O_NOFOLLOW'), 'requires secure directory descriptors')
    def test_binding_and_expiration(self):
        now = int(time.time())
        ticket = f'{now}-{uuid4().hex}'
        binding = relay.Binding(self.root, 'bot', 'source', 'main', 'project', ticket)
        self.assertTrue(binding.issue('test'))
        for field in ('home', 'bot', 'source', 'main', 'project'):
            with self.subTest(field=field), self.assertRaises(PermissionError):
                replace(binding, **{field: self.root / 'other' if field == 'home' else 'other'}).consume('test')
        with patch.object(time, 'time', return_value=now + 86401):
            self.assertFalse(binding.consume('test'))
        with patch.object(time, 'time', return_value=now + 8 * 86400):
            new = replace(binding, ticket=f'{int(time.time())}-{uuid4().hex}')
            self.assertTrue(new.issue('test'))
            self.assertFalse((self.root / '.omher' / 'thread-handover' / ticket).exists())
            self.assertTrue(new.consume('test'))

    @unittest.skipUnless(hasattr(os, 'O_NOFOLLOW'), 'requires secure directory descriptors')
    def test_links_are_not_receipts(self):
        binding = relay.Binding(self.root, 'bot', 'source', 'main', 'project', f'{int(time.time())}-{uuid4().hex}')
        self.assertTrue(binding.issue('test'))
        path = self.root / '.omher' / 'thread-handover' / binding.ticket
        target = self.root / 'outside'
        path.rename(target)
        before = target.read_bytes()
        path.symlink_to(target)
        with self.assertRaises(OSError):
            binding.consume('test')
        self.assertEqual(target.read_bytes(), before)

    @unittest.skipUnless(hasattr(os, 'O_NOFOLLOW'), 'requires secure directory descriptors')
    def test_one_consumer_and_no_plaintext(self):
        ticket = f'{int(time.time())}-{uuid4().hex}'
        binding = relay.Binding(self.root, 'bot', 'source', 'main', 'project', ticket)
        text = 'Keep the existing storage format'
        self.assertTrue(binding.issue(text))
        self.assertFalse(binding.issue(text))
        self.assertFalse(binding.consume(text + '!'))
        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(binding.consume, [text] * 16)), 1)
        self.assertFalse(binding.issue(text))
        for item in self.root.rglob('*'):
            if item.is_file():
                self.assertNotIn(text.encode(), item.read_bytes())
                self.assertFalse(item.stat().st_mode & 0o077)


class MainTests(unittest.TestCase):
    def test_replayed_marker_is_not_an_ordinary_request(self):
        import sys
        with patch.object(sys, 'path', [str(Path(__file__).parent), *sys.path]):
            from test_main_session import HostCase
        host = HostCase()
        self.addCleanup(host.doCleanups)
        host.setUp()
        host.host.update(source='cli', title='Bot Chat')
        result = host.open('[omher:thread] 1234567890-' + 'a' * 32)
        self.assertEqual((result or {}).get('action'), 'block')


@unittest.skipUnless(hasattr(os, 'O_NOFOLLOW'), 'private receipts')
class DesktopTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.enterContext(patch.object(Path, 'home', return_value=self.home))
        root = Path(__file__).resolve().parents[1]
        self.enterContext(patch.object(sys, 'path', [str(root / 'apps/omher/bridge'), str(root / 'tests'), *sys.path]))
        import omher_bridge as desktop
        from test_main_session import HostCase, SESSION
        self.host = HostCase()
        self.addCleanup(self.host.doCleanups)
        self.host.setUp()
        self.host.host.update(source='cli', title='Bot Chat')
        home = self.host.home
        self.enterContext(patch.object(relay.runtime_paths, 'plugin_home', return_value=home))
        self.bridge = desktop.Bridge(token='fixture', hermes_home=home, omher_home=self.home / '.omher')
        self.ws = object()
        self.bridge.local_desktop = True
        self.conn = conn = desktop.Conn(dict(name='default', path=str(home)))
        conn.main_id = conn.main_stored = SESSION
        conn.client = self
        self.bridge.conns['default'] = conn
        self.bridge.clients = {self.ws}
        self.sent = []
        self.projects = []
        self.db = sqlite3.connect(home / 'state.db')
        self.addCleanup(self.db.close)
        self.db.executescript('CREATE TABLE sessions(id, cwd, archived); CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id, role, content, timestamp);')
        for name in ('alpha', 'beta'):
            folder = home / name
            folder.mkdir()
            conn.folders[name] = desktop.FolderChat(name, str(folder), name, name, kind='thread')
            desktop.record_thread(self.bridge.omher_home, 'default', name)
            self.projects.append(dict(id='p_' + name, label=name, path=str(folder), sessionIds=[name]))
            self.db.execute('INSERT INTO sessions VALUES (?,?,0)', (name, str(folder)))
            for role, text in [('user', 'Consider A'), ('assistant', 'Proposal A'), ('tool', 'private tool output'),
                               ('user', f'Decision B for {name}: atomic save because writes race. Defer redesign. Test reload in save.py.')]:
                self.db.execute('INSERT INTO messages(session_id,role,content,timestamp) VALUES(?,?,?,1)', (name, role, text))
        self.db.commit()
        self.enterContext(patch.object(relay.handover_repository, 'current', side_effect=self.resolve))

    def resolve(self, home, bot, cwd, words, supplied, *, discover, space):
        return relay.handover_repository.Project(space, 'default', (cwd,), cwd.name)

    async def rpc(self, method, **params):
        if method == 'projects.tree':
            return {'projects': self.projects}
        if method == 'plugin.omh.stage_thread_handover':
            return relay.stage(params, session_id=params['session_id'])
        self.assertEqual(method, 'prompt.submit')
        self.sent.append(params)
        return {'status': 'queued'}

    def frame(self, name='alpha', text='/handover Use B for save and regression only.'):
        return dict(bot='default', thread=name, project='p_' + name, ticket=f'{int(time.time())}-{uuid4().hex}', text=text)

    def send(self, frame):
        self.assertIn('thread.handover', self.bridge.ops)
        return asyncio.run(self.bridge.op_thread_handover(frame, self.ws))

    def test_busy_and_concurrent(self):
        self.conn.in_turn = True
        requests = [self.frame(), self.frame('beta', '/handover Verify feasibility only; no edits.')]

        async def submit_both():
            return await asyncio.gather(*(self.bridge.op_thread_handover(x, self.ws) for x in requests))

        for answer in asyncio.run(submit_both()):
            self.assertEqual(answer['state'], 'queued', answer)
        self.assertEqual(len(self.sent), 2)
        self.db.execute("UPDATE messages SET content='Later change'")
        self.db.commit()
        for frame in requests:
            item, = [p for p in self.sent if p['input_id'] == frame['ticket']]
            self.assertTrue(item['queued'])
            self.assertNotIn('save', item['text'])
            opened = self.host.open(item['text'])
            self.assertNotIn(frame['text'][10:], opened['context'])
            from omh.plugin_bundle.omh import main_session as chat
            wire = {'messages': [{'role':'user','content':'other plan'}, {'role':'user','content':item['text']}],
                    'tools':[{'name':'kanban_create'}]}
            updated = chat._narrow(wire, chat._turns[f'turn-{self.host.turns}'])
            self.assertEqual(wire['messages'][-1]['content'], item['text'])
            self.assertNotIn('other plan', str(updated))
            prompt = updated['messages'][-1]['content']
            self.assertIn(frame['text'][10:], prompt)
            self.assertIn('Decision B for ' + frame['thread'], prompt)
            for absent in ('Later change', 'private tool output', 'beta' if frame['thread'] == 'alpha' else 'alpha'):
                self.assertNotIn(absent, prompt)
            self.assertEqual(self.host.open(item['text'])['action'], 'block')
            self.send(frame)
        self.assertEqual(len(self.sent), 2)

    def test_replayed_structured_ticket_is_blocked(self):
        frame = self.frame()
        self.assertEqual(self.send(frame)['state'], 'queued')
        marker = self.sent[0]['text']
        self.assertIn('context', self.host.open(marker))
        result = self.host.open([{'type': 'text', 'text': marker}])
        self.assertEqual((result or {}).get('action'), 'block')

    def test_ticket_does_not_accept_another_user_input_or_foreign_tool_session(self):
        self.assertEqual(self.send(self.frame())['state'], 'queued')
        self.host.open(self.sent[0]['text'])
        self.assertIsNotNone(self.host.names())
        self.assertIsNotNone(relay.main_session.held(dict(turn_id='turn-1', session_id='other', tool_name='kanban_create')))
        self.assertIsNone(self.host.names({'role': 'user', 'content': 'Another task'}))
        self.assertEqual(self.host.before('kanban_create', {})['action'], 'block')

    def test_do_not_submit_when_source_changes_during_staging(self):
        original = self.rpc

        async def stage(method, **params):
            result = await original(method, **params)
            if method == 'plugin.omh.stage_thread_handover':
                self.conn.folders['alpha'].stored_id = 'different'
            return result

        with patch.object(self, 'rpc', side_effect=stage):
            self.assertNotEqual(self.send(self.frame())['state'], 'queued')
        self.assertFalse(self.sent)

    def test_a_thread_reset_does_not_relay_the_old_source(self):
        self.conn.folders['alpha'].last_reset_target = 'new'
        self.assertEqual(self.send(self.frame())['state'], 'session')
        self.assertFalse(self.sent)

    def test_a_missing_snapshot_is_not_a_plan(self):
        self.db.execute('DELETE FROM messages')
        self.db.commit()
        self.assertEqual(self.send(self.frame())['state'], 'context')
        self.assertFalse(self.sent)

    def test_unknown_admission_is_not_a_queued_receipt(self):
        with patch.object(self.bridge, '_submit', return_value={'status': 'unknown'}):
            frame = self.frame()
            self.assertEqual(self.send(frame)['state'], 'checking')
            del frame['text']
            self.assertEqual(self.send(frame)['state'], 'checking')
        self.assertFalse(self.sent)

    def test_compaction_is_not_permission_to_guess(self):
        self.db.execute("INSERT INTO messages(session_id,role,content,timestamp) VALUES('alpha','user','[CONTEXT COMPACTION — REFERENCE ONLY]',2)")
        self.db.commit()
        self.assertEqual(self.send(self.frame())['state'], 'context')
        self.assertFalse(self.sent)

    def test_registry_change_between_queue_and_delivery(self):
        frame = self.frame()
        self.assertEqual(self.send(frame)['state'], 'queued')
        self.db.execute("UPDATE sessions SET cwd='/other' WHERE id='alpha'")
        self.db.commit()
        self.assertEqual(self.host.open(self.sent[0]['text'])['action'], 'block')
        self.assertEqual(self.send(frame)['state'], 'project')
        self.assertEqual(len(self.sent), 1)

    def test_refusals(self):
        for text in ('/handover', '/handoverX test', ' /handover test', '> /handover test', '```/handover test```', 'Discuss /handover now'):
            self.assertEqual(self.send(self.frame(text=text))['state'], 'context')
        for fields in ({'phone': True}, {'bot': 'elsewhere'}, {'thread': self.conn.main_id}, {'project': 'p_beta'}, {'queued': True}):
            self.assertIn(self.send({**self.frame(), **fields})['state'], ('session', 'project', 'context'))
        self.host.choose(None)
        self.assertEqual(self.send(self.frame())['state'], 'disabled')
        self.assertFalse(self.sent)

    def test_distinct_intent_and_lost_context(self):
        for _ in range(2):
            self.assertEqual(self.send(self.frame())['state'], 'queued')
        self.assertEqual(len({x['text'] for x in self.sent}), 2)
        self.db.execute("UPDATE messages SET content=?", ('x' * 1201,))
        self.db.commit()
        self.assertEqual(self.send(self.frame())['state'], 'context')
        self.assertEqual(len(self.sent), 2)


def native(frame):
    import subprocess
    with patch.object(sys, 'path', [str(Path(__file__).parent), *sys.path]):
        from _kanban_stock import isolated_stock_command, isolated_stock_env
        from test_card_contract import ON
        from test_kanban_lifecycle_e2e import _commit_file, _init_repo
    stock = isolated_stock_command()
    if not stock:
        raise unittest.SkipTest('needs a stock Hermes checkout')
    command, extra = stock
    with tempfile.TemporaryDirectory() as temporary:
        home = Path(temporary).resolve()
        (home / 'fixture-only').touch()
        (home / 'config.yaml').write_text(ON + '        main_session: free\n', encoding='utf-8')
        _init_repo(home / 'storage')
        _commit_file(home / 'storage', 'save.py', 'VALUE = 1', 'fixture')
        env = isolated_stock_env(home, {**extra, 'OMH_HOME': str(home / 'omh')})
        result = subprocess.run([command[0], '-P', str(Path(__file__).resolve().with_name('_thread_handover_native.py'))],
                                input=json.dumps(frame), text=True, cwd=home, env=env, capture_output=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stderr[-1600:])
        return json.loads(result.stdout.splitlines()[-1])


@unittest.skipUnless(hasattr(os, 'O_NOFOLLOW'), 'private receipts')
class StockTests(unittest.TestCase):
    def test_board_after_lost_reply(self):
        for words in ('Use B for save and regression only.', 'Verify feasibility only; no edits.', 'Proceed.'):
            result = native(dict(thread='alpha', bot='default', ticket=f'{int(time.time())}-{uuid4().hex}', text='/handover ' + words))
            self.assertEqual((result['submissions'], result['cards']), (1, 1))
            self.assertIn(words, result['body'])