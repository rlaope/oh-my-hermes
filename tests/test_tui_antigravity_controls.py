"""A native session mode is not a grant for a pending tool invocation."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, RIGHT, Key, Paste
from omh.tui.theme import theme_named
from test_tui_antigravity import recording, rendered
from test_tui_antigravity_input import Editor


class Controls(Editor, unittest.TestCase):
    def test_visit_usage_counts_refusals_and_successes_without_running_the_cli(self):
        with patch('omh.tui.antigravity_usage.read_bounded') as invoke:
            self.enter('one')
            self.reply(stopReason='end_turn', usage={'totalTokens': 43})
            self.enter('two')
            self.chat.receive({'jsonrpc': '2.0', 'id': self.chat.sequence, 'error': {'code': -32603}})
            self.enter('/usage')
            text = rendered(self.chat.transcript)
            self.assertIn('2 turns', text)
            self.assertIn('1 failed', text)
            self.assertIn('43 total (1/2 turns)', text)
            self.assertIn('/usage quota', text)
            self.view.link.account = 'other'
            self.enter('/usage quota')
            self.assertIn('No other account was queried', rendered(self.chat.transcript))
            invoke.assert_not_called()
        self.assertEqual(self.prompts(), ['one', 'two'])

    def test_quota_is_explicit_off_the_paint_path_and_uses_the_visit_binary(self):
        from threading import Event

        started, release, done = Event(), Event(), Event()

        def fake(account, executable):
            started.set()
            release.wait(2)
            done.set()
            return 'Account quota from the fake CLI'

        self.view.executable = '/test-bin/agy'
        with patch('omh.tui.antigravity_usage.quota', side_effect=fake) as invoke:
            try:
                self.enter('/usage quota')
                self.assertTrue(started.wait(1))
                self.assertFalse(done.is_set())
                self.enter('/usage quota')
                invoke.assert_called_once_with('main', '/test-bin/agy')
                self.view.key(Paste('still typing'))
            finally:
                release.set()
            self.assertTrue(done.wait(1))
            self.assertTrue(self.view.poll_usage(timeout=1))
        self.assertIn('Account quota from the fake CLI', rendered(self.chat.transcript))
        self.assertEqual(self.view.composer.text, 'still typing')
        self.assertFalse(self.prompts())

    def screen(self, width=100, height=24):
        frame = self.view.frame(width, height)
        return '\n'.join(''.join(s.text for s in row) for row in frame.lines)

    def test_native_permission_mode_requires_full_review_and_a_visible_choice(self):
        self.enter('/permissions')
        self.assertIn('accept-edits', self.screen())
        self.view.key(Key(DOWN))
        self.view.key(Key(ENTER))
        self.assertIn('without asking', self.screen())
        self.view.key(Key(RIGHT))
        self.view.key(Key(ENTER))  # selection not painted yet
        self.assertEqual(len(self.sent), 2)
        self.assertIn('Enlarge', self.screen(30, 5))
        self.view.key(Key(RIGHT))
        self.view.key(Key(ENTER))
        self.assertEqual(len(self.sent), 2)
        self.screen()
        self.view.key(Key(RIGHT))
        self.assertIn('Apply', self.screen())
        self.view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]['method'], 'session/set_config_option')
        self.assertEqual(self.sent[-1]['params'], {'sessionId': self.chat.session_id, 'configId': 'mode',
                                                   'value': 'accept-edits'})
        self.assertEqual(self.chat.selected['mode'], 'default')
        options = recording('1-plain')[1]['result']['configOptions']
        next(row for row in options if row['id'] == 'mode')['currentValue'] = 'accept-edits'
        self.reply(configOptions=options)
        self.assertIn('accept-edits', self.screen())
        self.assertFalse(self.prompts())

    def test_stale_mode_paste_and_unsupported_names_do_not_relax_permissions(self):
        self.enter('/permissions auto')
        self.assertIn('without asking', self.screen())
        self.view.key(Key(RIGHT))
        self.screen()
        self.view.key(Paste('yes'))
        self.view.key(Key(ENTER))
        self.assertEqual(len(self.sent), 2)
        self.view.key(Key(ESCAPE))
        self.enter('/permissions auto')
        self.screen()
        self.view.key(Key(RIGHT))
        self.screen()
        self.chat.choices['mode'].pop('auto')
        self.view.key(Key(ENTER))
        self.assertIn('changed', rendered(self.chat.transcript))
        self.enter('/permissions bypass')
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(self.chat.configure('mode', 'accept-edits'))

    def test_mode_refusal_and_expiry_never_show_a_requested_mode_as_active(self):
        for outcome in ('refused', 'expired'):
            with self.subTest(outcome=outcome):
                self.enter('/permissions auto')
                self.screen()
                self.view.key(Key(RIGHT))
                self.assertIn('› Apply', self.screen())
                self.view.key(Key(ENTER))
                self.assertEqual(self.sent[-1]['params']['value'], 'auto')
                if outcome == 'refused':
                    self.chat.receive({'jsonrpc': '2.0', 'id': self.chat.sequence, 'error': {'code': -32602}})
                else:
                    with patch('time.monotonic', return_value=self.chat.config_deadline):
                        self.assertTrue(self.chat.expire_config())
                    self.reply(configOptions=[])
                self.enter('/status')
                self.assertIn('mode default', rendered(self.chat.transcript))
                self.assertEqual(self.chat.selected['mode'], 'default')
                self.assertFalse(self.view.modal or self.chat.pending or self.prompts())

    def test_invalid_display_choices_leave_the_visit_and_draft_alone(self):
        initial = self.view.theme, self.view.hud
        self.enter('/theme nonexistent')
        self.enter('/hud invalid')
        for command in ('/theme', '/hud'):
            self.enter(command)
            self.assertIn('this visit only', self.screen())
            self.view.key(Key(DOWN))
            self.view.key(Key(ESCAPE))
        self.assertEqual((self.view.theme, self.view.hud), initial)
        self.assertFalse(self.view.menu or self.prompts())
        self.assertFalse(self.view.paths.omh_home.exists())

    def test_theme_hud_and_live_details_are_visit_local(self):
        with patch.dict('os.environ', {}, clear=True):
            self.enter('/theme amber')
            self.assertEqual(self.view.theme, theme_named('amber'))
        self.enter('/hud compact')
        self.assertNotIn('no extra tools', self.screen())
        self.enter('/hud full')
        self.assertIn('no extra tools', self.screen())
        self.enter('/details')
        self.assertTrue(self.chat.transcript.details_expanded)
        self.enter('working')
        self.view.key(Paste('untouched'))
        self.view.key(Key(CHAR, 'o', ctrl=True))
        self.assertFalse(self.chat.transcript.details_expanded)
        self.assertEqual(self.view.composer.text, 'untouched')
        self.assertEqual(self.prompts(), ['working'])
        self.assertFalse(self.view.paths.omh_home.exists())

    def test_history_rewind_and_copy_operate_on_settled_messages(self):
        self.enter('first request')
        self.chat.receive({'jsonrpc': '2.0', 'method': 'session/update', 'params': {
            'sessionId': self.chat.session_id, 'update': {'sessionUpdate': 'agent_message_chunk',
                                                        'content': {'type': 'text', 'text': 'closed reply'}}}})
        self.reply(stopReason='end_turn')
        self.chat.transcript.take_stable_lines(80, self.view.theme, live_rows=22)
        self.enter('/history closed')
        self.assertIn('History', self.screen())
        self.assertIn('closed reply', self.screen())
        self.view.key(Key(ESCAPE))
        self.enter('/copy')
        self.assertIn('Clipboard unavailable', rendered(self.chat.transcript))
        self.enter('/diff invalid')
        self.assertIn('/diff', rendered(self.chat.transcript))
        self.enter('/rewind')
        self.assertIn('Rewind', self.screen())
        self.view.key(Key(ENTER))
        self.assertEqual(self.view.composer.text, 'first request')
        self.assertEqual(self.prompts(), ['first request'])

    def test_command_excerpt_precedes_the_complete_request(self):
        self.enter('please run')
        ask = next(f for f in recording('3-allow-once') if f.get('method') == 'session/request_permission')
        ask['params']['sessionId'] = self.chat.session_id
        self.chat.receive(ask)
        screen = self.screen(112, 48)
        self.assertIn('Command:', screen)
        self.assertIn('Full request', screen)
        self.assertIn('"rawInput"', screen)
        self.assertLess(screen.index('Command:'), screen.index('"rawInput"'))
        self.assertEqual(len(self.sent), 3)
