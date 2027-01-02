"""Terminal behavior should be shared; submissions and grants must not be."""
from __future__ import annotations

from contextlib import nullcontext
import os
from queue import Queue
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from omh.tui import antigravity, proofread
from omh.tui.antigravity_view import View
from omh.tui.keys import (BUTTON_LEFT, CHAR, DOWN, END, ENTER, ESCAPE, LEFT, TAB, UP,
                          WHEEL_DOWN, Key, Mouse, Paste)
from omh.tui.width import line_width
from test_tui_antigravity import recording, rendered
from test_tui_antigravity_input import Editor
from test_tui_modes import make_app


def ctrl(char):
    return Key(CHAR, char, ctrl=True)


class TerminalTests(Editor, unittest.TestCase):
    def frame(self, cols=110, rows=32):
        frame = self.view.frame(cols, rows)
        self.assertLessEqual(len(frame.lines), rows)
        self.assertTrue(all(line_width(line) <= cols for line in frame.lines))
        return frame

    def screen(self):
        return '\n'.join(''.join(span.text for span in line) for line in self.frame().lines)

    def test_usage_displays_separate_turns_including_cache_zeroes_and_running_turn(self):
        for text, count in (('first', 13), ('second', 0)):
            self.enter(text)
            self.reply(stopReason='end_turn', usage={'cachedReadTokens': count})
        for command in ('/usage local', '/usage'):
            self.enter(command)
            lines = self.chat.transcript.blocks[-1].text.splitlines()
            self.assertIn('Turn 1 · completed · 13 cache read', lines)
            self.assertIn('Turn 2 · completed · 0 cache read', lines)
        self.enter('third')
        self.enter('/usage local')
        self.assertIn('Turn 3 · running', self.screen())
        self.view.browser.close()
        self.assertEqual(self.prompts(), ['first', 'second', 'third'])

    def test_standalone_escalation_is_visible_without_changing_the_permission_choice(self):
        self.enter('edit')
        call = {'toolCallId': 'edit', 'name': 'write_file', 'args': {'path': 'notes'},
                '_meta': {'antigravity': {'autoReview': {'status': 'escalated', 'reason': 'PRIVATE'}}}}
        self.chat.receive({'jsonrpc': '2.0', 'method': 'session/request_permission', 'id': 'ask', 'params': {
            'sessionId': self.chat.session_id, 'toolCall': call,
            'options': [{'kind': 'allow_once', 'optionId': 'once'}]}})
        screen = self.screen()
        self.assertIn('auto-review: escalated', screen)
        self.assertNotIn('PRIVATE', screen)
        self.assertIn('notes', screen)
        self.assertFalse(self.view.allow)
        self.frame(32, 6)
        self.assertFalse(self.view.reviewable)
        self.view.key(Key(END))
        last = self.frame(32, 6)
        self.assertIn('auto-review: escalated', ''.join(s.text for line in last.lines for s in line))
        self.assertTrue(self.view.reviewable)
        self.assertFalse(self.view.allow)
        self.assertEqual(len(self.sent), 3)
        self.view.key(Key(ESCAPE))
        self.assertEqual(self.sent[-1]['result']['outcome'], {'outcome': 'cancelled'})
        self.assertNotIn('auto-review', self.screen())

    def test_refused_steer_keeps_the_draft_and_the_original_turn_can_finish(self):
        self.chat.supports_steer = True
        self.enter('first')
        original = self.chat.sequence
        wire = antigravity.Wire()
        self.chat.send = wire.send
        for _ in range(wire.outgoing.maxsize):
            wire.outgoing.put_nowait(b'pending')
        self.view.key(Paste('advice'))
        self.view.key(Key(ENTER, ctrl=True))
        self.assertEqual(self.view.composer.text, 'advice')
        self.assertEqual(self.chat.sequence, original)
        self.reply(stopReason='end_turn')
        self.assertFalse(self.chat.pending)
        self.assertEqual(self.prompts(), ['first'])
        self.assertNotIn('advice', repr(self.chat.transcript.blocks))

    def test_busy_readers_do_not_send_stop_or_end_the_stream(self):
        self.enter('work')
        request = self.chat.sequence
        for command in ('/status', '/history', '/help', '/todos', '/keys', '/usage local'):
            with self.subTest(command=command):
                self.enter(command)
                self.assertEqual(self.view.composer.text, '')
                self.assertTrue(self.view.browser.active)
                self.view.browser.close()
                self.assertEqual(self.chat.sequence, request)
                self.assertTrue(self.chat.pending)
                self.assertFalse(self.chat.stopping)
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['work'])

    def test_busy_turn_does_not_treat_mutations_as_dashboard_navigation(self):
        self.enter('work')
        for text in ('/dag run build', '/kanban add task', '/persistent stop', '/agents build',
                     '/goal new', '/workspace todos add write', '/memory capture example', '/usage', '/plan',
                     '/hermes', 'plain draft'):
            self.view.composer.replace(0, len(self.view.composer.text), text)
            self.view.key(Key(ENTER))
            self.assertEqual(self.view.composer.text, text)
            self.assertFalse(self.view.done or self.view.menu)
        self.assertEqual(self.prompts(), ['work'])

    def test_live_plan_folds_and_small_frames_stay_within_budget(self):
        self.enter('ongoing')
        self.chat.plan = ['[completed] finish first', '[in progress] investigate', '[pending] next']
        self.assertIn('1/3', self.screen())
        self.assertIn('investigate', self.screen())
        self.view.key(ctrl('p'))
        self.assertIn('1/3', self.screen())
        self.assertNotIn('investigate', self.screen())
        self.view.key(ctrl('p'))
        self.assertIn('investigate', self.screen())
        self.assertFalse(self.view.composer.text)
        for size in ((1, 1), (4, 2), (10, 4), (18, 7), (46, 14)):
            self.frame(*size)

    def test_queue_rows_and_aliases_reorder_recall_and_pause(self):
        self.enter('ongoing')
        self.enter('/q first deferred')
        self.enter('/queue second deferred')
        self.assertIn('first deferred', self.screen())
        self.view.key(Key(DOWN, alt=True))
        self.assertEqual(self.view.queue, ['second deferred', 'first deferred'])
        self.view.key(Key(UP))
        self.assertEqual(self.view.composer.expanded(), '/queue second deferred')
        self.assertTrue(self.view.paused)
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['ongoing'])

    def test_same_edit_keys_and_vim_preference_across_agents(self):
        app, client = make_app(environ={'OMH_HOME': str(self.view.paths.omh_home),
                                       'HERMES_HOME': str(self.view.paths.hermes_home)})
        app.stored_id, app.session_cwd = 'owner', str(self.root)
        app.composer.set_vim(True)
        with patch.object(antigravity, 'visit', return_value=False) as open_visit:
            app._on_input(Key(CHAR, 'g', alt=True))
        link = open_visit.call_args.args[1]
        self.view = View(self.chat, link.paths, self.view.theme, link=link)
        self.assertTrue(self.view.composer.vim)
        for event in (Paste('bright sky'), Key(LEFT), Key(ESCAPE), Key(CHAR, 'h'), Key(CHAR, 'i'), Key(CHAR, '!')):
            app._on_input(event)
            self.view.key(event)
            self.assertEqual((app.composer.text, app.composer.caret, app.composer.normal),
                             (self.view.composer.text, self.view.composer.caret, self.view.composer.normal))
        self.assertFalse(client.named('prompt.submit') or self.prompts())

    def test_question_mark_and_double_escape_recall_only_an_empty_editor(self):
        self.enter('original')
        self.reply(stopReason='end_turn')
        self.view.key(Key(CHAR, '?'))
        self.assertIn('/queue', self.screen())
        self.view.key(Key(ESCAPE))
        self.view.key(Key(ESCAPE))
        self.view.key(Key(ESCAPE))
        self.assertIn('original', self.screen())
        self.view.key(Key(ENTER))
        self.assertEqual(self.view.composer.text, 'original')
        self.view.key(Key(CHAR, '?'))
        self.assertEqual(self.view.composer.text, 'original?')
        self.assertEqual(self.prompts(), ['original'])

    def test_inline_suggestions_are_hints_not_an_implicit_attachment_or_submission(self):
        self.view.key(Paste('/mo'))
        self.assertIn('/model', self.screen())
        self.assertIsNone(self.view.menu)
        (self.root / 'guide.txt').write_text('private body', encoding='utf-8')
        self.view.composer.replace(0, 3, 'see @gui')
        screen = self.screen()
        self.assertIn('guide.txt', screen)
        self.assertNotIn('private body', screen)
        self.assertFalse(self.view.composer.images or self.prompts())

    def test_menu_click_uses_painted_origin_but_never_confirms_a_choice(self):
        self.view.key(Key(TAB))
        frame = self.frame()
        menu = self.view.menu
        self.view.mouse(Mouse(BUTTON_LEFT, 3, 6 + frame.budget.slot_top), frame, 2)
        self.assertEqual(menu.index, 1)
        self.view.mouse(Mouse(WHEEL_DOWN, 2, 3), frame, 2)
        self.assertEqual(menu.index, 2)
        self.view.mouse(Mouse(BUTTON_LEFT, 3, 4), frame, None)
        self.assertEqual(menu.index, 2)
        self.assertIs(self.view.menu, menu)
        self.assertFalse(self.view.composer.text or self.prompts())

    def test_native_plan_shortcut_opens_a_review_not_a_silent_mode_change(self):
        self.chat.choices['mode'] = {'default': 'Default', 'plan': 'Plan'}
        self.chat.selected['mode'] = 'default'
        self.view.key(Key(CHAR, 'm', alt=True))
        self.assertIsNotNone(self.view.mode)
        self.view.key(Key(ESCAPE))
        self.assertFalse(self.view.mode)
        self.assertEqual(len(self.sent), 2)

    def test_ctrl_s_cannot_open_a_private_dashboard_without_sync(self):
        self.view.key(ctrl('s'))
        self.assertIn('Sync', rendered(self.chat.transcript))
        self.assertFalse(self.prompts() or self.view.done)

    def test_alt_p_reuses_the_local_checker_only_on_request_and_invalidates_late_results(self):
        with patch.object(proofread.Worker, 'start', return_value=True) as start:
            self.view.key(Paste('some eligible words to check'))
            self.frame()
            start.assert_not_called()
            self.view.key(Key(CHAR, 'p', alt=True))
            job = start.call_args.args[0]
            self.assertIsInstance(job, proofread.Job)
            self.view.key(Paste(' changed'))
            issue = proofread.Issue(0, 4, 'some', 'Capitalization', ('Some',))
            with patch.object(proofread.Worker, 'take', return_value=proofread.Outcome(job, [issue])):
                self.view.poll_proofread()
            self.assertIsNone(self.view.menu)
            self.assertIn('changed', self.view.composer.text)
            self.assertFalse(self.prompts())

    def test_busy_recovery_preserves_queue_draft_and_never_replays_an_uncertain_turn(self):
        self.enter('already submitted')
        self.enter('/queue later')
        self.view.key(Paste('not submitted'))
        self.view.disconnected()
        self.assertIn('Inspect', self.screen())
        self.view.key(Key(DOWN))
        self.view.key(Key(DOWN))
        self.view.key(Key(ENTER))
        self.assertIn('not submitted', self.screen())
        self.assertIn('later', self.screen())
        self.view.key(Key(ESCAPE))
        self.assertIn('Reconnect', self.screen())
        self.assertEqual(self.prompts(), ['already submitted'])

    def test_inactivity_is_not_a_failure_and_never_cancels_or_retries(self):
        self.enter('busy for a while')
        self.assertTrue(self.view.tick(self.view.started_at + 121))
        self.assertIn('No ACP progress', self.screen())
        self.assertFalse(self.chat.stopping)
        self.assertEqual(self.prompts(), ['busy for a while'])

    def test_unsupported_extensions_stay_local(self):
        for command in ('/capabilities', '/activity', '/btw something', '/plan', '/pairs', '/timeline',
                        '/transfer', '/watches', '/conventions', '/goal', '/subgoal'):
            with self.subTest(command=command):
                self.chat.commands.append(command.split()[0][1:])
                self.enter(command)
                self.view.browser.close()
                self.assertFalse(self.prompts() or self.view.done)

    def test_side_question_crosses_one_fresh_offer_as_a_draft_and_compares_controls(self):
        link, sent, shown = self.view.link, [], []
        offers = []

        def choose(terminal, target, exe, notice):
            offers.append((target.sync, target.side_draft))
            return False

        def connection(exe, cwd):
            wire = SimpleNamespace(incoming=Queue(), send=sent.append)
            init, opened = recording('1-plain')[:2]
            caps = init['result']['agentCapabilities']['sessionCapabilities']
            caps['fork'] = {}
            caps.pop('close', None)
            if len(offers) == 2:
                caps['close'] = {}
                opened['result']['sessionId'] = 'side-chat'
            wire.incoming.put(init)
            wire.incoming.put(opened)
            return nullcontext(wire)

        keys = iter((b'/btw check the branch\x1b[13u', b'\x03', b'\x04'))
        terminal = SimpleNamespace(write=shown.append, size=lambda: (115, 36), resized=lambda: False,
                                   read=lambda timeout: next(keys) if timeout else b'')
        with (patch.object(antigravity.shutil, 'which', return_value=str(self.root / 'agy.exe')),
              patch.object(antigravity, 'connected', connection),
              patch('omh.tui.antigravity_view.choose_bridge', choose)):
            self.assertTrue(antigravity.visit(terminal, link))
        self.assertEqual(offers, [(False, ''), (False, 'check the branch')])
        self.assertEqual(link.agy, 'side-chat')
        self.assertFalse(link.side_draft)
        self.assertEqual([item['method'] for item in sent],
                         ['initialize', 'session/new', 'initialize', 'session/fork', 'session/close'])
        self.assertIn('Side question', ''.join(shown))
        self.assertIn('Available controls changed', ''.join(shown))

    def test_side_question_refusal_and_cancelled_offer_never_leave_a_future_draft(self):
        self.chat.supports_fork = True
        for question in ('/permissions', '!command'):
            self.enter('/btw ' + question)
            self.assertFalse(self.view.done or self.view.link.side_draft)
        self.enter('/btw private question')
        self.assertTrue(self.view.done)
        link = self.view.link
        link.open_new = False  # the outer visit loop consumed the request before the next offer
        with (patch.object(antigravity.shutil, 'which', return_value=str(self.root / 'agy.exe')),
              patch('omh.tui.antigravity_view.choose_bridge', return_value=None),
              patch.object(antigravity, 'connected') as connected):
            self.assertFalse(antigravity.visit(None, link))
        connected.assert_not_called()
        self.assertFalse(link.side_draft or self.prompts())

    def test_attachment_inspector_uses_only_the_selected_snapshot(self):
        self.chat.supports_embedded = True
        file = self.root / 'guide.md'
        file.write_text('first snapshot', encoding='utf-8')
        self.enter('/file guide.md')
        file.write_text('second revision', encoding='utf-8')
        self.view.key(Key(CHAR, 'i', alt=True))
        self.assertIn('first snapshot', self.screen())
        self.assertNotIn('second revision', self.screen())
        self.assertIn('14 bytes', self.screen())
        self.view.key(Key(ESCAPE))
        self.assertTrue(self.view.composer.images)
        self.assertFalse(self.prompts())

    def test_pending_events_are_counted_not_consumed_and_detach_removes_the_badge(self):
        self.view.link.hermes = 'owner'
        waiting = ['unread prompt', 'unread answer']
        self.view.link.pending_count = lambda: len(waiting)
        self.view.tick(10)
        self.assertIn('Hermes: 2 pending', self.screen())
        self.assertNotIn('unread', self.screen())
        self.assertEqual(len(waiting), 2)
        self.view.link.detached = True
        self.view.tick(11)
        self.assertNotIn('Hermes: 2', self.screen())

    def test_refused_enqueue_keeps_draft_or_pauses_queue_without_starting_a_turn(self):
        pipe = antigravity.Wire()
        self.chat.send = pipe.send
        for _ in range(pipe.outgoing.maxsize):
            pipe.outgoing.put_nowait(b'pending')
        self.enter('remember me')
        self.assertFalse(self.chat.pending or self.view.started_at)
        self.assertEqual(self.view.composer.text, 'remember me')
        self.view.composer.replace(0, len(self.view.composer.text), '')
        self.enter('/q queued text')
        self.assertTrue(self.view.paused)
        self.assertEqual(self.view.queue, ['queued text'])
        pipe.outgoing.get_nowait()
        self.enter('/q resume')
        self.assertTrue(self.chat.pending)
        self.assertFalse(self.view.queue)

    def test_leaving_a_stalled_connection_cancels_once_before_offline_review(self):
        self.enter('one prompt')
        self.enter('/q follow up')
        self.enter('/recover')
        self.screen()
        self.view.key(Key(DOWN))
        self.view.key(Key(DOWN))
        self.view.key(Key(ENTER))
        self.assertTrue(self.view.lost and self.view.paused)
        self.assertEqual(self.view.queue, ['follow up'])
        self.assertEqual([m.get('method') for m in self.sent].count('session/cancel'), 1)
        self.assertFalse(self.chat.pending)
        self.assertEqual(self.prompts(), ['one prompt'])

    def test_recovery_distinguishes_terminal_outcomes_and_holds_work(self):
        for status, expected in [('cancelled', 'cancelled'), ('max_tokens', 'interrupted'), ('error', 'failed')]:
            with self.subTest(status=status):
                self.enter('question')
                self.enter('/q later')
                if status == 'error':
                    self.chat.receive({'jsonrpc': '2.0', 'id': self.chat.sequence, 'error': {'code': -1}})
                else:
                    self.reply(stopReason=status)
                self.assertIn(expected, self.screen())
                self.assertTrue(self.view.paused)
                self.assertEqual(self.view.queue, ['later'])
                self.enter('/q clear')
        self.assertEqual(self.prompts(), ['question'] * 3)

    def test_unpaintable_correction_never_applies_then_repaint_allows_it(self):
        self.view.key(Paste('some eligible words to check'))
        issue = proofread.Issue(0, 4, 'some', 'Capitalization', ('Some',))
        with patch.object(proofread.Worker, 'start', return_value=True) as start:
            self.view.key(Key(CHAR, 'p', alt=True))
            job = start.call_args.args[0]
        with patch.object(proofread.Worker, 'take', return_value=proofread.Outcome(job, [issue])):
            self.assertTrue(self.view.poll_proofread())
        self.view.proof.armed_until = 0
        self.frame(10, 2)
        self.view.key(Key(ENTER))
        self.assertTrue(self.view.composer.text.startswith('some '))
        self.screen()
        self.view.key(Key(ENTER))
        self.assertTrue(self.view.composer.text.startswith('Some '))
        self.assertFalse(self.prompts())

    def test_stall_selection_expires_even_when_a_new_prompt_starts(self):
        self.enter('first')
        self.enter('/queue second')
        self.enter('/recover')
        self.assertIn('Keep waiting', self.screen())
        self.view.key(Key(DOWN))
        self.reply(stopReason='end_turn')
        self.assertIsNone(self.view.menu)
        self.view.key(Key(ENTER))
        self.assertFalse(self.chat.stopping)
        self.assertEqual(self.prompts(), ['first', 'second'])

    def test_edit_offline_and_discard_need_distinct_choices(self):
        self.enter('submitted')
        self.view.disconnected()
        for _ in range(3):
            self.view.key(Key(DOWN))
        self.view.key(Key(ENTER))
        self.view.key(Paste('offline'))
        self.view.key(Key(ENTER))
        self.assertEqual(self.view.composer.text, 'offline')
        self.view.key(Key(ESCAPE))
        self.view.key(Key(UP))
        self.view.key(Key(ENTER))
        self.assertIn('Discard the local draft', self.screen())
        self.view.key(Key(ENTER))
        self.assertEqual(self.view.composer.text, 'offline')
        self.view.key(Key(UP))
        self.view.key(Key(ENTER))
        self.view.key(Key(DOWN))
        self.view.key(Key(ENTER))
        self.assertFalse(self.view.has_draft)
        self.assertEqual(self.prompts(), ['submitted'])

    def test_proofreader_refuses_non_loopback(self):
        with patch.dict(os.environ, {proofread.URL_ENV: 'https://example.org/check'}), \
                patch.object(proofread.Worker, 'start') as start:
            self.view.key(Paste('draft text to check'))
            self.view.key(Key(CHAR, 'p', alt=True))
            start.assert_not_called()
            self.assertIn('loopback', rendered(self.chat.transcript))
