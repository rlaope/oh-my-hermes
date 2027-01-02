"""Two real foreground clients on one PTY, with replay peers instead of signed-in agents."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

from _tui_gateway_replay import Scenario, client_frames, materialize, recorded_answer, replay_env, spans
from _tui_pty import terminal_session
from test_tui_antigravity import RECORDINGS, recording
from test_tui_antigravity_pty import REPLAY


@unittest.skipUnless(os.name == 'posix', 'needs a PTY')
class RoundTripTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = self.root = Path(temp.name).resolve()
        home = root / 'hermes-home'
        home.mkdir()
        db = sqlite3.connect(home / 'state.db')
        with db:
            db.executescript('''
                CREATE TABLE sessions(id TEXT PRIMARY KEY, source TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT);
                INSERT INTO sessions VALUES ('regular-1', 'cli');
                INSERT INTO messages VALUES (1, 'regular-1', 'user', 'Keep the original edit');
                INSERT INTO messages VALUES (2, 'regular-1', 'assistant', 'Original reply');
            ''')
        db.close()
        (root / 'python3').symlink_to(sys.executable)
        # Exercise OMH's Node entry when available, otherwise forward to its interpreter directly.
        (root / 'node').symlink_to(shutil.which('node') or sys.executable)
        (root / 'agy').write_text(REPLAY, encoding='utf-8')
        (root / 'agy').chmod(0o700)
        (root / 'recording').write_bytes((RECORDINGS / 'agy-1-plain.jsonl').read_bytes())
        # Stand in only for the Hermes CLI's forwarding of --tui and the explicit resume id.
        (root / 'hermes').write_text('''#!/usr/bin/env python3
import os, sys
assert sys.argv[1:] in (['--tui'], ['--tui', '--resume', 'regular-1']), sys.argv
if len(sys.argv) > 2:
    os.environ['HERMES_TUI_RESUME'] = sys.argv[-1]
node = os.path.join(os.environ['HOME'], 'node')
python = os.environ['OMH_TUI_PYTHON']
if not os.path.samefile(node, python):
    os.execv(node, [node, os.path.join(os.environ['HERMES_TUI_DIR'], 'dist', 'entry.js')])
os.execv(python, [python, '-c', 'import os; from omh.tui.app import main; raise SystemExit(main(os.environ))'])
''', encoding='utf-8')
        (root / 'hermes').chmod(0o700)

    def gateway(self, **info):
        root, home = self.root, self.root / 'hermes-home'
        materialize(root, Scenario('session', spans('session', 'startup'), answers=(
            ('config.get', {'result': {'config': {}}}),
            ('config.get', {'result': {'mtime': 100.0}}),
            ('commands.catalog', recorded_answer('session', 'commands_catalog')),
            ('session.list', recorded_answer('session', 'session_list')),
            ('model.options', recorded_answer('parity', 'model_options')),
            ('session.create', {'result': {
                'session_id': 'live-2', 'stored_session_id': 'new-1', 'message_count': 0, 'messages': [],
                'info': {'model': 'hermes-fixture', 'skills': {}, 'tools': {}, 'cwd': str(root), 'lazy': True},
            }}),
            ('session.resume', {'result': {
                'session_id': 'live-1', 'stored_session_id': 'regular-1', 'message_count': 2,
                'messages': [{'role': 'user', 'text': 'Keep the original edit'},
                             {'role': 'assistant', 'text': 'Original reply'}],
                'info': {'model': 'hermes-fixture', 'skills': {}, 'tools': {}, 'cwd': str(root), 'lazy': True, **info},
            }}),
        )))
        self.env = replay_env(root)
        self.env.update(PATH=str(root), HOME=str(root), TMPDIR=str(root), HERMES_HOME=str(home),
                        OMH_HOME=str(root / 'omh'), HERMES_TUI_CWD=str(root), TERM='xterm-256color',
                        OMH_TUI_KEYBOARD='legacy', OMH_TUI_MOUSE='0', OMH_TUI_UPDATE_CHECK='0', OMH_TUI_WALLPAPER='0')
        self.env.pop('OMH_NO_TUI', None)

    def launch(self, *, google=False, resume=('--resume', 'regular-1')):
        if not hasattr(self, 'env'):
            self.gateway()
        if google:
            main = ("import os; from omh.cli import main; os.chdir(os.environ['HOME']); "
                    f"raise SystemExit(main({['--antigravity', *resume]!r}))")
            return terminal_session(self.env, 112, 36, main=main)
        return terminal_session({**self.env, 'HERMES_TUI_RESUME': 'regular-1'}, 112, 36)

    def see(self, text, keys=b''):
        # A previous visit can leave the same notice in scrollback. A fresh
        # switch must paint its own response before the next editor gets input.
        start = len(self.term.raw)
        if keys:
            os.write(self.term.master, keys)
        def screen():
            return '\n'.join(self.term.screen.lines())
        if keys and text in screen():
            self.term.pump(8, until=lambda: text.encode() in self.term.raw[start:])
            self.assertIn(text.encode(), self.term.raw[start:])
        elif text not in screen():
            self.term.pump(8, until=lambda: text in screen())
        self.assertIn(text, screen())
        return screen()

    def sent(self):
        return [json.loads(line) for line in (self.root / 'received').read_text(encoding='utf-8').splitlines()]

    def check_hermes(self):
        calls = client_frames(self.root)
        self.assertEqual([r['params']['session_id'] for r in calls if r.get('method') == 'session.resume'], ['regular-1'])
        self.assertFalse([r for r in calls if r.get('method') in ('prompt.submit', 'session.create', 'slash.exec')])

    def test_inline_round_trip_reuses_both_ids_and_does_not_forward_buffered_enter(self):
        with self.launch() as (self.term, child):
            self.see('Original reply')
            self.see('Offer OMH tools', b'/antigravity\r')
            self.assertFalse((self.root / 'received').exists())
            self.see('Ready', b'n')
            # Two plain line breaks in a text read mean an unmarked paste. Use two decoded Enters.
            self.see('Draft only.', b'/hermes   context\x1b[13u\r')
            self.see('> User: Keep the original edit')
            self.term.pump(0.2)
            self.assertEqual(len(self.sent()), 2)
            self.assertEqual(self.sent()[1]['params']['cwd'], str(self.root))
            self.see('pineapple', b'New instruction\r')
            self.assertIn('My request: New instruction', self.sent()[-1]['params']['prompt'][0]['text'])
            self.see('Back in Hermes', b'/hermes\r')
            self.see('Review recent Antigravity')
            self.check_hermes()
            self.see('Offer OMH tools', b'/antigravity\r')
            self.see('Ready', b'n')
            loaded = self.sent()[-1]
            self.assertEqual(loaded['method'], 'session/load')
            self.assertEqual(loaded['params']['sessionId'], recording('1-plain')[1]['result']['sessionId'])
            self.see('Back in Hermes', b'/hermes\r')
            self.check_hermes()
            os.write(self.term.master, b'/exit\r')
            self.assertEqual(child.wait(timeout=8), 0)

    def test_stage_native_workflow_then_a_fresh_enter_in_hermes(self):
        with self.launch() as (self.term, child):
            self.see('Original reply')
            self.see('Offer OMH tools', b'/antigravity\r')
            self.see('Ready', b'n')
            self.see('Switch to Hermes?', b'/kanban hermes\r')
            self.see('› Stage in Hermes', b'\x1b[B')
            self.see('Workflow draft only', b'\x1b[13u\r')
            self.term.pump(0.2)
            self.assertIn('/kanban', '\n'.join(self.term.screen.lines()))
            self.assertEqual([r['method'] for r in self.sent()], ['initialize', 'session/new', 'session/close'])
            self.assertEqual(self.sent()[-1]['params'], {'sessionId': recording('1-plain')[1]['result']['sessionId']})
            self.check_hermes()
            os.write(self.term.master, b'\x03')
            self.term.pump(0.2)
            os.write(self.term.master, b'/exit\r')
            self.assertEqual(child.wait(timeout=8), 0)

    def test_workflow_from_shell_also_arrives_unsent(self):
        with self.launch(google=True) as (self.term, child):
            self.see('Offer OMH tools')
            self.see('Ready', b'n')
            self.see('Switch to Hermes?', b'/dag run package tomorrow\r')
            self.see('› Stage in Hermes', b'\x1b[B')
            self.see('Workflow draft only', b'\r')
            self.see('/dag package tomorrow')
            self.check_hermes()
            os.write(self.term.master, b'\x03')
            self.term.pump(0.2)
            os.write(self.term.master, b'/exit\r')
            self.assertEqual(child.wait(timeout=8), 0)

    def test_effort_switch_waits_for_confirmation_without_a_turn(self):
        self.gateway(reasoning_effort='max')
        with self.launch() as (self.term, child):
            self.see('Original reply')
            self.see('Offer OMH tools', b'/antigravity\r')
            self.see('xhigh', b'n')
            self.assertEqual([f['method'] for f in self.sent()], ['initialize', 'session/new', 'session/set_config_option'])
            self.assertEqual(self.sent()[-1]['params']['value'], 'xhigh')
            self.see('effort xhigh', b'/status\r')
            self.see('Back in Hermes', b'/hermes\r')
            self.check_hermes()
            os.write(self.term.master, b'/exit\r')
            self.assertEqual(child.wait(timeout=8), 0)

    def test_sync_has_separate_consent_and_never_starts_a_turn_on_either_side(self):
        with self.launch() as (self.term, child):
            self.see('Original reply')
            self.see('Offer OMH tools', b'/antigravity\r')
            self.see('Sync this pair', b's')
            self.assertFalse((self.root / 'received').exists())
            self.see('Ready', b'\r')
            self.assertEqual(len(self.sent()), 2)
            self.see('pineapple', b'Keep going\r')
            prompt = self.sent()[-1]['params']['prompt'][0]['text']
            self.assertIn('Keep the original edit', prompt)
            self.assertNotIn('regular-1', json.dumps(self.sent()))
            self.see('Back in Hermes', b'/hermes\r')
            self.see('Sync active')
            self.check_hermes()
            self.see('Sync off', b'/antigravity sync off\r')
            os.write(self.term.master, b'/exit\r')
            self.assertEqual(child.wait(timeout=8), 0)

    def test_regular_id_direct_to_google_then_explicit_back_to_original_hermes(self):
        with self.launch(google=True) as (self.term, child):
            self.see('Offer OMH tools')
            self.see('Ready', b'n')
            self.assertEqual(self.sent()[1]['method'], 'session/new')
            self.assertNotIn('regular-1', json.dumps(self.sent()))
            self.see('Keep the original edit', b'/hermes context\r')
            self.assertEqual(len(self.sent()), 2)
            self.see('pineapple', b'Continue here\r')
            self.see('Original reply', b'/hermes\r')
            self.see('Review recent Antigravity')
            self.see('> User: Continue here', b'/antigravity context\x1b[13u\r')
            self.term.pump(0.2)
            self.check_hermes()
            os.write(self.term.master, b'\x03')
            self.term.pump(0.2)
            os.write(self.term.master, b'/exit\r')
            self.assertEqual(child.wait(timeout=8), 0)
        with self.launch(google=True) as (self.term, child):
            self.see('Offer OMH tools')
            self.see('Ready', b'n')
            loaded = self.sent()[-1]
            self.assertEqual(loaded['method'], 'session/load')
            self.assertEqual(loaded['params']['sessionId'], recording('1-plain')[1]['result']['sessionId'])
            os.write(self.term.master, b'/exit\r')
            self.assertEqual(child.wait(timeout=8), 0)

    def test_a_new_agy_chat_opens_a_new_hermes_chat_and_each_finds_the_other(self):
        with self.launch(google=True, resume=()) as (self.term, child):
            self.see('Offer OMH tools')
            self.see('Ready', b'n')
            self.see('pineapple', b'Start here\r')
            self.see('Switched to Hermes', b'/hermes\r')
            self.see('Review recent Antigravity')
            calls = client_frames(self.root)
            self.assertEqual(len([r for r in calls if r.get('method') == 'session.create']), 1)
            self.assertFalse([r for r in calls if r.get('method') in ('prompt.submit', 'session.resume')])
            self.see('Linked to Hermes new-1', b'/antigravity\r')
            self.see('Ready', b'n')
            loaded = self.sent()[-1]
            self.assertEqual(loaded['method'], 'session/load')
            self.assertEqual(loaded['params']['sessionId'], recording('1-plain')[1]['result']['sessionId'])
            self.see('Back in Hermes', b'/hermes\r')
            os.write(self.term.master, b'/exit\r')
            self.assertEqual(child.wait(timeout=8), 0)
