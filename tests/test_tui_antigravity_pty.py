"""A real OMH terminal and stdio child. Only the Google side is a recording."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from _tui_pty import terminal_session
from test_tui_antigravity import RECORDINGS, recording


# This executable can only play the checked-in ACP frames; it executes no tool calls.
REPLAY = r'''#!/usr/bin/env python3
import json, os, pathlib, sys
assert sys.argv[1:] == ['acp', '--process-per-session']
assert not {'HERMES_HOME', 'OMH_HOME', 'PYTHONPATH', 'OMH_TEST_MARKER'} & os.environ.keys()
root = pathlib.Path.home()
frames = iter((root / 'recording').read_text(encoding='utf-8').splitlines())
for line in sys.stdin:
    request = json.loads(line)
    with (root / 'received').open('a', encoding='utf-8') as log:
        log.write(line)
    if request.get('method') in ('initialize', 'session/new', 'session/load'):
        print(next(frames), flush=True)
    elif request.get('method') == 'session/set_config_option' and request['params']['configId'] in ('thought_level', 'mode'):
        options = json.loads((root / 'recording').read_text(encoding='utf-8').splitlines()[1])['result']['configOptions']
        setting = next(row for row in options if row['id'] == request['params']['configId'])
        assert request['params']['value'] in [choice['value'] for choice in setting['options']]
        setting['currentValue'] = request['params']['value']
        print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': {'configOptions': options}}), flush=True)
    else:
        for frame in frames:
            print(frame, flush=True)
            if json.loads(frame).get('method') == 'session/request_permission':
                break
'''


@unittest.skipUnless(os.name == 'posix', 'needs a PTY')
class AntigravityTerminalTests(unittest.TestCase):
    @contextmanager
    def launch(self, name, *args, write=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'recording').write_bytes((RECORDINGS / f'agy-{name}.jsonl').read_bytes())
            if write:
                frames = [json.loads(line) for line in (root / 'recording').read_bytes().splitlines()]
                ask = next(f for f in frames if f.get('method') == 'session/request_permission')
                ask['params']['toolCall'] = {'toolCallId': 'edit', 'title': 'write_file notes.md', 'kind': 'edit',
                                              'rawInput': {'Path': 'notes.md', 'Content': 'x' * 72000 + 'FINISH'}}
                (root / 'recording').write_text('\n'.join(map(json.dumps, frames)), encoding='utf-8')
            cli = root / 'agy'
            cli.write_text(REPLAY, encoding='utf-8')
            cli.chmod(0o700)
            self.log = root / 'received'
            (root / 'python3').symlink_to(sys.executable)
            env = dict(PATH=tmp,
                       OMH_TEST_MARKER='parent', TERM='xterm-256color', HOME=tmp, TMPDIR=tmp,
                       OMH_HOME=str(root / 'omh'), HERMES_HOME=str(root / 'hermes'),
                       LANG='C.UTF-8', OMH_TUI_UPDATE_CHECK='0', OMH_TUI_KEYBOARD='legacy')
            main = ("import os; from omh.cli import main; os.chdir(os.environ['HOME']); "
                    f"raise SystemExit(main({['--antigravity', *args]!r}))")
            with terminal_session(env, 100, 32, main=main) as (terminal, child):
                self.terminal = terminal
                self.see('Offer OMH tools')
                self.assertFalse(self.log.exists())
                yield
                terminal.pump(6, until=lambda: child.poll() is not None)
                self.assertEqual(child.wait(timeout=6), 0, self.screen())

    def screen(self):
        return '\n'.join(self.terminal.screen.lines())

    def see(self, text):
        if text not in self.screen():
            self.terminal.pump(10, until=lambda: text in self.screen())
        self.assertIn(text, self.screen())

    def send(self, data):
        os.write(self.terminal.master, data)

    def requests(self):
        return [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]

    def test_escape_before_consent_never_starts_a_child(self):
        with self.launch('1-plain'):
            self.send(b'\x1b[200~y\x1b[201~')
            self.terminal.pump(0.2)
            self.send(b'\x1b')
            self.terminal.pump(0.3)
            self.assertFalse(self.log.exists())

    def test_explicit_consent_local_preview_then_agent_turn_and_resume_card(self):
        with self.launch('3-allow-once'):
            self.send(b'y')
            self.see('Ready')
            self.assertIn('OMH tools offered', self.screen())
            self.assertIn('Gemini 4 Neon', self.screen())
            self.send(b'/dag plan a release\r')
            self.see('not executed or sent')
            self.send(b'test\r')
            self.see('Antigravity · Permission')
            self.assertIn('echo hi > a.txt', self.screen())
            self.assertIn('› Deny', self.screen())
            self.terminal.pump(0.5, full_window=True)
            self.send(b'continue\r')
            self.see('Not sent')
            self.assertEqual(len(self.requests()), 3)
            self.send(b'\x1b[C')
            self.see('› Allow once')
            self.assertEqual(len(self.requests()), 3)
            self.send(b'\r')
            self.see('done')
            self.see('Ready')
            init, opened, prompt, reply = self.requests()
            self.assertEqual(init['method'], 'initialize')
            self.assertEqual(opened['params']['mcpServers'][0]['name'], 'omh')
            self.assertEqual(prompt['params']['prompt'], [{'type': 'text', 'text': 'test'}])
            self.assertEqual(reply['result']['outcome']['optionId'], 'allow')
            self.send(b'/exit\r')
            self.see('Resume: omh --antigravity --resume ' + prompt['params']['sessionId'])

    def test_large_write_review_and_explicit_one_time_grant(self):
        with self.launch('3-allow-once', write=True):
            self.send(b'n')
            self.see('Ready')
            self.send(b'write notes\r')
            self.see('write_file notes.md')
            self.see('PgDn')
            self.terminal.pump(0.5, full_window=True)
            self.send(b'\x1b[F')
            self.see('FINISH')
            self.send(b'\x1b[C')
            self.see('› Allow once')
            self.assertEqual(len(self.requests()), 3)
            self.send(b'\r')
            self.see('Ready')
            self.assertEqual(self.requests()[-1]['result']['outcome'], {'outcome': 'selected', 'optionId': 'allow'})
            self.send(b'/exit\r')

    def test_tab_inserts_only_and_model_selection_preserves_an_unsent_edit(self):
        with self.launch('7-lifecycle'):
            self.send(b'n')
            self.see('Ready')
            self.see('Tab commands')
            self.send(b'/mo\t')
            self.see('Filter: mo')
            self.send(b'\r\r')
            self.see('❯ /model')
            self.assertEqual(len(self.requests()), 2)
            self.send(b'\x03')
            self.see('Tab commands')
            self.send(b'unsent edit\x07')
            self.see('Filter:')
            self.send(b'4-carb')
            self.see('Filter: 4-carb')
            self.assertIn('gemini-4-carbon', self.screen())
            self.send(b'\r')
            self.see('Ready')
            self.see('❯ unsent edit')
            self.assertIn('Gemini 4 Carbon', self.screen())
            self.send(b'\x03')
            self.see('Tab commands')
            self.send(b'\x04')
            self.see('nothing to resume')
            init, opened, changed, closed = self.requests()
            self.assertEqual(closed['method'], 'session/close')
            self.assertEqual(closed['params'], {'sessionId': changed['params']['sessionId']})
            self.assertEqual(changed['method'], 'session/set_config_option')
            self.assertEqual(changed['params']['value'], 'gemini-4-carbon')

    def test_session_mode_needs_fresh_keys_after_both_transitions(self):
        with self.launch('1-plain'):
            self.send(b'n')
            self.see('Ready')
            self.send(b'/permissions accept-edits\r\x1b[C\r')
            self.see('› Cancel')
            self.send(b'\x1b[C\r')
            self.see('› Apply')
            self.terminal.pump(0.2, full_window=True)
            self.assertEqual(len(self.requests()), 2)
            self.send(b'\r')
            self.see('Ready  ·  accept-edits')
            init, opened, change = self.requests()
            self.assertEqual(change['method'], 'session/set_config_option')
            self.assertEqual(change['params']['configId'], 'mode')
            self.assertEqual(change['params']['value'], 'accept-edits')
            self.send(b'/exit\r')

    def test_inline_hint_local_controls_and_mouse_do_not_submit(self):
        with self.launch('1-plain'):
            self.send(b'n')
            self.see('Ready')
            self.send(b'/cap')
            self.see('/capabilities')
            self.send(b'abilities\r')
            self.see('Session options:')
            self.send(b'\x1b')
            self.see('Tab commands')
            self.send(b'\t')
            self.see('Commands')
            self.send(b'\x1b[<65;2;3M\r')
            self.terminal.pump(0.2, full_window=True)
            self.assertIn('Filter:', self.screen())
            self.send(b'\x1b')
            self.see('Tab commands')
            self.assertEqual([r['method'] for r in self.requests()], ['initialize', 'session/new'])
            self.send(b'\x04')

    def test_history_rewind_and_visit_stats_never_replay_a_prompt(self):
        with self.launch('1-plain'):
            self.send(b'n')
            self.see('Ready')
            self.send(b'check these changes\r')
            self.see('check these changes')
            self.see('Ready')
            self.send(b'/usage\r')
            self.see('This visit: 1 turn')
            self.send(b'\x12')
            self.see('Enter read')
            self.see('You: check these changes')
            self.send(b'\x1b')
            self.see('Tab commands')
            self.send(b'/rewind\r')
            self.see('Enter edit text')
            self.send(b'\x1b[13u\r')
            self.see('❯ check these changes')
            self.terminal.pump(0.2, full_window=True)
            self.assertEqual([r['method'] for r in self.requests()], ['initialize', 'session/new', 'session/prompt'])
            self.send(b'\x03')
            self.see('Tab commands')
            self.send(b'\x04')

    def test_file_menu_stages_a_snapshot_and_needs_another_enter(self):
        with self.launch('1-plain'):
            path = self.log.parent / 'manual.txt'
            path.write_text('snapshot')
            self.send(b'n')
            self.see('Ready')
            self.send(b'read @man\t')
            self.see('Workspace files')
            self.send(b'\x1b[13u\r')
            self.see('[File 1: manual.txt]')
            self.terminal.pump(0.2, full_window=True)
            self.assertEqual(len(self.requests()), 2)
            path.write_text('changed')
            self.send(b'\r')
            self.terminal.pump(5, until=lambda: len(self.requests()) == 3 and 'Ready' in self.screen())
            self.see('Ready')
            self.send(b'\x04')
            self.see('Resume: omh --antigravity --resume ')
            requests = self.requests()
            self.assertEqual([r['method'] for r in requests],
                             ['initialize', 'session/new', 'session/prompt', 'session/close'])
            self.assertEqual(requests[2]['params']['prompt'][1]['resource']['text'], 'snapshot')
            self.assertEqual(requests[3]['params'], {'sessionId': requests[2]['params']['sessionId']})

    def test_file_filter_keeps_batched_edits_but_discards_their_enter(self):
        with self.launch('1-plain'):
            (self.log.parent / 'manual.txt').write_text('manual')
            (self.log.parent / 'main.txt').write_text('main')
            self.send(b'n')
            self.see('Ready')
            self.send(b'/file\r')
            self.see('Workspace files')
            self.send(b'man\r')
            self.terminal.pump(0.5, full_window=True)
            self.assertIn('Filter: man', self.screen())
            self.assertNotIn('[File 1:', self.screen())
            self.send(b'\r')
            self.see('[File 1: manual.txt]')
            self.assertEqual(len(self.requests()), 2)
            self.send(b'\x03')
            self.see('Tab commands')
            self.send(b'\x04')

    def test_resume_without_extra_tools_or_replay(self):
        sid = recording('2-resume')[1]['result']['sessionId']
        with self.launch('2-resume', '--resume', sid):
            self.send(b'n')
            self.see('Ready')
            init, opened = self.requests()
            self.assertEqual(opened['method'], 'session/load')
            self.assertEqual(opened['params']['sessionId'], sid)
            self.assertEqual(opened['params']['mcpServers'], [])
            self.send(b'\x04')
            self.see('Resume: omh --antigravity --resume ' + sid)
            self.assertEqual(self.requests(), [init, opened, {'jsonrpc': '2.0', 'id': 3, 'method': 'session/close',
                                                            'params': {'sessionId': sid}}])
