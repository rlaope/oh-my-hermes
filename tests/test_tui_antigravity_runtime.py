"""Exercise the common terminal controls at their editor, consent and wire boundaries."""
from __future__ import annotations

from contextlib import nullcontext
import os
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from omh.tui import antigravity
from omh.tui.agent_switch import Link
from omh.tui.antigravity_session import Session
from omh.tui.antigravity_view import View, choose_bridge
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, LEFT, TAB, Key, Paste
from test_tui_antigravity import recording, rendered
from test_tui_antigravity_input import Editor


class RuntimeTests(Editor, unittest.TestCase):
    def screen(self):
        frame = self.view.frame(110, 32)
        return '\n'.join(''.join(span.text for span in row) for row in frame.lines)

    def modern(self):
        self.sent.clear()
        paths = self.view.paths
        self.chat = Session(self.sent.append, paths, None, False)
        self.chat.transcript.cwd = str(self.root)
        self.view = View(self.chat, paths, self.view.theme, link=self.view.link)
        init, opened = recording('1-plain')[:2]
        init['result']['agentInfo']['version'] = '1.6.7'
        init['result']['agentCapabilities']['sessionCapabilities']['fork'] = {}
        self.chat.start()
        self.chat.receive(init)
        self.chat.receive(opened)

    def test_steer_is_live_and_does_not_advance_the_queue_at_the_first_reply(self):
        for turn_first in (True, False):
            self.modern()
            self.enter('investigate')
            self.enter('/queue after')
            self.enter('/steer check the build')
            self.assertEqual(self.prompts(), ['investigate', 'check the build'])
            self.assertFalse(self.chat.stopping)
            for i, request in enumerate((3, 4) if turn_first else (4, 3)):
                self.chat.receive({'jsonrpc': '2.0', 'id': request, 'result': {'stopReason': 'end_turn'}})
                self.assertEqual(self.prompts(), ['investigate', 'check the build'] + (['after'] if i else []))

    def test_refused_steer_pauses_the_queue_in_either_reply_order(self):
        for result in ({'error': {'code': -32000, 'message': 'refused'}}, {'result': None},
                       {'result': {'stopReason': 'cancelled'}}):
            for first in (3, 4):
                with self.subTest(result=result, first=first):
                    self.modern()
                    self.enter('inspect')
                    self.enter('/queue hold')
                    self.enter('/steer focus')
                    for request in (first, 7 - first):
                        reply = result if request == 4 else {'result': {'stopReason': 'end_turn'}}
                        self.chat.receive({'jsonrpc': '2.0', 'id': request, **reply})
                        self.assertEqual(self.prompts(), ['inspect', 'focus'])
                    self.assertTrue(self.view.paused)
                    self.enter('/queue resume')
                    self.assertEqual(self.prompts(), ['inspect', 'focus', 'hold'])

    def test_explicit_control_enter_steers_but_enter_keeps_an_ordinary_busy_draft(self):
        self.modern()
        self.enter('first')
        self.enter('focus here')
        self.assertEqual(self.prompts(), ['first'])
        self.view.key(Key(ENTER, ctrl=True))
        self.assertEqual(self.prompts(), ['first', 'focus here'])
        self.assertFalse(self.view.composer.text)

    def test_form_owns_input_not_the_busy_editor_and_requires_a_painted_review(self):
        self.enter('ask')
        self.view.key(Paste('do not answer this'))
        self.chat.receive({'jsonrpc': '2.0', 'id': 'form-1', 'method': 'elicitation/create', 'params': {
            'sessionId': self.chat.session_id, 'mode': 'form', 'message': 'Pick a color', 'requestedSchema': {
                'type': 'object', 'required': ['color'], 'properties': {'color': {
                    'type': 'string', 'enum': ['red', 'blue']}}}}})
        self.assertIn('Pick a color', self.screen())
        self.view.key(Key(DOWN))
        self.screen()
        self.view.key(Key(ENTER))
        self.view.key(Key(ENTER))
        self.assertEqual(len(self.sent), 3)
        self.assertIn('Review answers', self.screen())
        self.view.key(Key(ENTER))
        self.assertEqual(self.sent[-1], {'jsonrpc': '2.0', 'id': 'form-1',
                                         'result': {'action': 'accept', 'content': {'color': 'blue'}}})
        self.assertEqual(self.view.composer.text, 'do not answer this')
        self.assertEqual(self.prompts(), ['ask'])

    def test_an_unanswered_question_cannot_acknowledge_the_turn_or_advance_the_queue(self):
        self.enter('inspect')
        self.enter('/queue hold this')
        self.chat.receive({'jsonrpc': '2.0', 'id': 'form', 'method': 'elicitation/create', 'params': {
            'sessionId': self.chat.session_id, 'mode': 'form', 'message': 'Choose', 'requestedSchema': {
                'type': 'object', 'required': ['answer'], 'properties': {'answer': {'type': 'string'}}}}})
        self.assertIn('Choose', self.screen())
        completed = []
        self.chat.on_complete = completed.append
        self.reply(stopReason='end_turn')
        self.assertFalse(completed)
        self.assertIsNone(self.view.question)
        self.assertTrue(self.view.paused)
        self.assertEqual(self.prompts(), ['inspect'])

    def test_form_escape_only_cancels_the_question_while_ctrl_c_stops_the_turn(self):
        self.enter('inspect')
        for request_id, key in (('first', Key(ESCAPE)), ('second', Key(CHAR, 'c', ctrl=True))):
            self.chat.receive({'jsonrpc': '2.0', 'id': request_id, 'method': 'elicitation/create', 'params': {
                'sessionId': self.chat.session_id, 'mode': 'form', 'message': 'Choose', 'requestedSchema': {
                    'type': 'object', 'required': ['answer'], 'properties': {'answer': {'type': 'string'}}}}})
            self.assertIn('Choose', self.screen())
            self.view.key(key)
            self.assertEqual(self.chat.stopping, key != Key(ESCAPE))
            self.assertIn({'jsonrpc': '2.0', 'id': request_id, 'result': {'action': 'cancel'}}, self.sent)
        self.assertEqual(self.sent[-1]['method'], 'session/cancel')

    def test_stop_answers_both_the_pending_form_and_the_overlaid_permission(self):
        self.enter('inspect')
        self.chat.receive({'jsonrpc': '2.0', 'id': 'form', 'method': 'elicitation/create', 'params': {
            'sessionId': self.chat.session_id, 'mode': 'form', 'message': 'Choose', 'requestedSchema': {
                'type': 'object', 'required': ['answer'], 'properties': {'answer': {'type': 'string'}}}}})
        self.assertIn('Choose', self.screen())
        ask = next(f for f in recording('3-allow-once') if f.get('method') == 'session/request_permission')
        ask['params']['sessionId'] = self.chat.session_id
        self.chat.receive(ask)
        self.assertIn('Permission', self.screen())
        self.view.key(Key(CHAR, 'c', ctrl=True))
        self.assertEqual(self.sent[-1]['method'], 'session/cancel')
        self.assertEqual([f['result'] for f in self.sent if f.get('id') == 'form'], [{'action': 'cancel'}])
        self.assertIsNone(self.chat.permission)
        self.assertIsNone(self.view.question)

    def test_hook_environment_requires_owned_files_and_live_consent(self):
        from omh.tui.agent_sync import Sync

        link = self.view.link
        link.bind('owner', self.chat.session_id)
        link.hooks = link.sync = True
        grant = Sync(link, 'antigravity')
        self.addCleanup(grant.close)
        grant.open()
        with (patch.dict(os.environ, HOME=str(self.root), OMH_AGY_HOOKS='1', OMH_AGY_VISIT='stale'),
              patch.object(antigravity.subprocess, 'Popen', side_effect=OSError) as start):
            with self.assertRaises(antigravity.AgentError), antigravity.connected('/test/agy', self.root, hooks=grant):
                self.fail('no installation')
            start.assert_not_called()
            with self.assertRaises(OSError), antigravity.connected('/test/agy', self.root):
                self.fail('no process')
            self.assertFalse({'OMH_AGY_VISIT', 'OMH_AGY_HOOKS', 'OMH_HOME', 'HERMES_HOME'} &
                             start.call_args.kwargs['env'].keys())
            with (patch('omh.tui.antigravity_hooks.hooks_ready', return_value=True),
                  self.assertRaises(OSError), antigravity.connected('/test/agy', self.root, hooks=grant)):
                self.fail('no process')
            self.assertEqual(start.call_args.kwargs['env']['OMH_AGY_VISIT'], grant.visit.name)

    def test_hooks_are_not_offered_without_an_owned_installation(self):
        link = self.view.link
        link.bind('owner', self.chat.session_id)
        shown, keys = [], iter([b'h', b'\x1b[13u', b'n'])
        terminal = SimpleNamespace(write=shown.append, size=lambda: (112, 42),
                                   read=lambda timeout: next(keys) if timeout else b'')
        with patch.dict(os.environ, HOME=str(self.root)):
            self.assertIs(choose_bridge(terminal, link, '/usr/bin/agy'), False)
        self.assertNotIn('Hooks + Sync', ''.join(shown))
        self.assertFalse(link.sync or link.hooks)

    def test_hooks_need_a_separate_choice_even_when_the_user_chooses_sync(self):
        self.enterContext(patch('omh.tui.antigravity_hooks.hooks_ready', return_value=True))
        link = self.view.link
        link.bind('owner', self.chat.session_id)
        for choice, granted in ((b'h', True), (b's', False), (b'y', False)):
            shown, keys = [], iter([choice, b'\x1b[13u', b'n'])
            terminal = SimpleNamespace(write=shown.append, size=lambda: (112, 42),
                                       read=lambda timeout: next(keys) if timeout else b'')
            self.assertIs(choose_bridge(terminal, link, '/usr/bin/agy'), True)
            self.assertIn('Hooks', ''.join(shown))
            self.assertEqual(link.hooks, granted)
            self.assertEqual(link.sync, choice != b'y')

    def test_hooks_only_share_a_live_visit_and_revoke_it_on_exit(self):
        from omh.mcp.agent_work import connect

        link = self.view.link
        link.bind('owner', self.chat.session_id)
        names = []

        def offer(*args):
            link.hooks = link.sync = True
            return True

        def open_child(exe, cwd, *, hooks=None):
            self.assertIsNotNone(hooks)
            names.append(hooks.visit.name)
            self.assertEqual(connect(link.paths, names[0]).chat, self.chat.session_id)
            return nullcontext(object())

        with (patch.object(antigravity.shutil, 'which', return_value=str(self.root / 'agy.exe')),
              patch.object(antigravity, 'connected', open_child), patch('omh.tui.antigravity_view.choose_bridge', offer),
              patch('omh.tui.antigravity_view.interact') as interact):
            antigravity.visit(None, link)
            self.assertEqual(interact.call_args.kwargs['active_sync'].visit.name, names[0])
        with self.assertRaises((OSError, ValueError)):
            connect(link.paths, names[0])

    def test_unadvertised_usage_stays_local_and_cost_is_an_alias(self):
        self.modern()
        self.enter('/cost')
        self.assertIn('0 turns', rendered(self.chat.transcript))
        self.assertFalse(self.prompts())
        self.chat.receive({'jsonrpc': '2.0', 'method': 'session/update', 'params': {
            'sessionId': self.chat.session_id, 'update': {'sessionUpdate': 'available_commands_update',
                                                        'availableCommands': [{'name': 'usage'}]}}})
        self.enter('/usage')
        self.assertEqual(self.prompts(), ['/usage'])
        self.reply(stopReason='end_turn')
        self.assertIsNone(self.chat.copy_reply)
        self.assertIn('0 turns', self.chat.stats.report())

    def test_branch_and_new_require_another_offer_and_leave_the_original_pair_intact(self):
        self.modern()
        link = self.view.link
        link.bind('h-one', self.chat.session_id)
        link.sync = True
        offers = []

        def choose(terminal, target, exe, notice):
            offers.append((target.hermes, target.agy, target.sync))
            return False if len(offers) == 1 else None

        def switch(terminal, wire, target, tools):
            self.enter('/branch')
            self.assertTrue(self.view.done)

        with patch.object(antigravity.shutil, 'which', return_value=str(self.root / 'agy.exe')), \
                patch.object(antigravity, 'connected', return_value=nullcontext(object())) as connected, \
                patch('omh.tui.antigravity_view.choose_bridge', choose), patch('omh.tui.antigravity_view.interact', switch):
            antigravity.visit(None, link)
        self.assertEqual(offers, [('h-one', self.chat.session_id, True), (None, None, False)])
        self.assertEqual(link.fork_from, self.chat.session_id)
        self.assertEqual(link.pairs(), {'h-one': self.chat.session_id})
        connected.assert_called_once()
        self.assertFalse(self.prompts())

    def test_unsupported_branch_is_not_a_chat_command_and_resume_is_a_picker(self):
        self.chat.commands = ['fork']
        self.enter('/fork')
        self.assertFalse(self.prompts() or self.view.done)
        self.enter('/resume')
        self.assertEqual(self.sent[-1]['method'], 'session/list')

    def test_fast_resume_picker_pages_without_advertising_replay(self):
        self.sent.clear()
        self.chat = Session(self.sent.append, self.view.paths, None, False)
        self.chat.transcript.cwd = str(self.root)
        self.view = View(self.chat, self.view.paths, self.view.theme, link=self.view.link)
        init, opened = recording('1-plain')[:2]
        caps = init['result']['agentCapabilities']
        caps.update(loadSession=False, sessionCapabilities={'list': {}, 'resume': {}})
        self.chat.start()
        self.chat.receive(init)
        self.chat.receive(opened)
        self.enter('/sessions')
        self.assertEqual(len(self.sent), 2)
        self.enter('/resume')
        self.assertEqual(self.sent[-1]['method'], 'session/list')
        self.reply(sessions=[{'sessionId': 'one', 'cwd': str(self.root)}], nextCursor='more')
        self.screen()
        self.view.key(Key(DOWN))
        self.view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]['params']['cursor'], 'more')
        self.reply(sessions=[{'sessionId': 'two', 'cwd': str(self.root)}])
        self.screen()
        self.view.key(Key(ENTER))
        self.assertTrue(self.view.link.fast_resume)
        self.assertEqual(self.view.link.next_session, 'two')
        self.assertFalse(self.prompts())

    def test_fork_point_selection_uses_the_exact_displayed_message_id(self):
        self.modern()
        self.chat.fork_points = [('before', 'message-one'), ('after', 'message-two')]
        self.enter('/fork at')
        self.assertIn('before', self.screen())
        self.view.key(Key(DOWN))
        self.screen()
        self.view.key(Key(ENTER))
        self.assertTrue(self.view.done)
        self.assertEqual(self.view.link.fork_point, 'message-two')
        self.assertFalse(self.prompts())

    def test_disconnected_session_needs_a_fresh_choice_never_a_prompt_replay(self):
        self.enter('possibly delivered')
        self.enter('/queue unsent')
        self.view.key(Paste('local draft'))
        self.assertTrue(hasattr(self.view, 'disconnected'))
        self.view.disconnected()
        self.assertIn('Reconnect', self.screen())
        self.view.key(Key(DOWN))
        self.screen()
        self.view.key(Key(ENTER))
        self.assertTrue(self.view.done)
        self.assertEqual(self.view.link.next_session, self.chat.session_id)
        self.assertEqual(self.prompts(), ['possibly delivered'])
        self.assertEqual(self.view.link.recovery[0].text, 'local draft')
        self.assertEqual(self.view.link.recovery[1], ['unsent'])

    def test_reopening_before_first_message_keeps_the_inline_owner_but_does_not_pair_early(self):
        link = self.view.link
        link.hermes = 'owner'
        sid = self.chat.session_id
        offers = []

        def run(terminal, selected):
            offers.append(selected.agy)
            if len(offers) == 1:
                self.enter('/reconnect')
            else:
                self.assertEqual(selected.hermes, 'owner')
                self.assertFalse(selected.detached or selected.sync or selected.pairs())
                self.view = View(self.chat, selected.paths, self.view.theme, link=selected)
                self.enter('first message')
            return True

        with patch.object(antigravity, '_visit', run):
            antigravity.visit(None, link)
        self.assertEqual(offers, [None, sid])
        self.assertEqual(link.pairs(), {'owner': sid})
        self.assertEqual(self.prompts(), ['first message'])

    def test_reopen_replacement_moves_only_the_confirmed_pair_on_first_use(self):
        link = self.view.link
        link.bind('owner', 'previous')
        link.swap()
        sid = self.chat.session_id
        folder = self.root / 'second'
        folder.mkdir()
        attempts = []

        def run(terminal, selected):
            attempts.append(selected.agy)
            self.assertEqual(selected.pairs(), {'owner': 'previous'})
            self.assertEqual(selected.hermes, 'owner')
            self.assertFalse(selected.detached or selected.sync or selected.hooks)
            self.view = View(self.chat, selected.paths, self.view.theme, link=selected)
            if len(attempts) == 1:
                selected.sync = True
                self.enter('/reconnect')
            elif len(attempts) == 2:
                self.enter('/roots add ' + str(folder))
            else:
                self.assertEqual(selected.extra_dirs, (str(folder.resolve()),))
                self.enter('first message')
            return True

        with patch.object(antigravity, '_visit', run):
            antigravity.visit(None, link)
        self.assertEqual(attempts, [None, sid, sid])
        self.assertEqual(link.pairs(), {'owner': sid})
        self.assertEqual(self.prompts(), ['first message'])

    def test_reopen_never_takes_another_pairs_newly_claimed_session(self):
        link = self.view.link
        link.hermes = 'owner'
        sid = self.chat.session_id
        link.reopen_current(sid, fast=True)
        Link(link.paths, link.cwd).bind('other', sid)
        with patch.object(antigravity, '_visit', side_effect=[True, True]):
            self.assertTrue(antigravity.visit(None, link))
        self.assertTrue(link.detached)
        self.assertIsNone(link.hermes)
        self.assertEqual(link.pairs(), {'other': sid})

    def test_same_pair_reconnect_keeps_pair_and_roots_but_renews_no_grant(self):
        link = self.view.link
        link.bind('owner', self.chat.session_id)
        link.extra_dirs = (str(self.root / 'second'),)
        attempts = []

        def run(terminal, selected):
            attempts.append(selected.agy)
            if len(attempts) == 1:
                selected.sync = True
                self.enter('/reconnect')
            else:
                self.assertFalse(selected.sync or selected.detached)
                self.assertEqual(selected.hermes, 'owner')
                self.assertEqual(selected.extra_dirs, (str(self.root / 'second'),))
            return True

        with patch.object(antigravity, '_visit', run):
            antigravity.visit(None, link)
        self.assertEqual(attempts, [self.chat.session_id] * 2)

    def test_queue_entries_can_be_moved_withdrawn_and_edited_but_never_run_on_edit(self):
        self.enter('working')
        for word in ('a', 'b', 'c'):
            self.enter('/queue ' + word)
        self.enter('/queue move 3 1')
        self.enter('/queue cancel 2')
        self.assertEqual(self.view.queue, ['c', 'b'])
        self.enter('/queue edit 2')
        self.assertEqual(self.view.composer.expanded(), '/queue b')
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['working'])
        self.enter(' revised')
        self.enter('/queue resume')
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['working', 'c', 'b revised'])

    def test_file_completion_preserves_surrounding_text_and_waits_for_submit(self):
        (self.root / 'manual.txt').write_text('reviewed text')
        self.view.key(Paste('read @man!'))
        self.view.key(Key(LEFT))
        self.view.key(Key(TAB))
        self.assertIn('manual.txt', self.screen())
        self.view.key(Key(ENTER))
        self.assertFalse(self.prompts())
        self.assertIn('manual.txt', self.view.composer.shown())
        self.assertTrue(self.view.composer.shown().endswith('!'))
        (self.root / 'manual.txt').write_text('different')
        self.view.key(Key(ENTER))
        blocks = self.sent[-1]['params']['prompt']
        self.assertEqual(blocks[1]['resource']['text'], 'reviewed text')
        self.assertNotIn('reviewed text', rendered(self.chat.transcript))

    def test_file_commands_and_new_roots_are_explicit_and_scoped(self):
        self.enter('/file ../outside.txt')
        self.assertFalse(self.view.composer.images or self.prompts())
        folder = self.root / 'included'
        folder.mkdir()
        self.enter('/roots add included')
        self.assertTrue(self.view.done)
        self.assertEqual(self.view.link.extra_dirs, (str(folder.resolve()),))
        self.assertFalse(self.prompts())

    def test_named_recovery_cannot_switch_accounts_or_swap_the_chat_under_a_draft(self):
        link = self.view.link
        link.account, link.agy = 'work', self.chat.session_id
        self.view.key(Paste('unsubmitted'))
        link.recovery = self.view.composer, ['later']
        link.sync = link.hooks = True
        shown, keys = [], iter([b'l', b'o', b'f', b'h', b'\x1b[13u', b'n'])
        terminal = SimpleNamespace(write=shown.append, size=lambda: (120, 42),
                                   read=lambda timeout: next(keys) if timeout else b'')
        with patch('omh.tui.antigravity_view.root', return_value=self.root):
            self.assertIs(choose_bridge(terminal, link, '/usr/bin/agy'), False)
        for option in ('Sign in', 'Sign out', 'New chat instead', 'Hooks + Sync'):
            self.assertNotIn(option, ''.join(shown))
        self.assertFalse(link.sync or link.hooks or link.replaces)
        self.assertEqual(link.agy, self.chat.session_id)
        chat = Session(self.sent.append, link.paths, link.agy, False)
        reopened = View(chat, link.paths, self.view.theme, link=link)
        self.assertTrue(reopened.paused)
        self.assertEqual((reopened.composer.text, reopened.queue), ('unsubmitted', ['later']))
        self.assertIsNone(link.recovery)
        self.assertFalse(self.prompts())

    def test_invalid_queue_changes_leave_paused_work_intact_until_a_fresh_resume(self):
        self.enter('/queue pause')
        self.enter('/queue waiting')
        for op in ('move 1 0', 'cancel 2', 'edit -1', 'edit', 'move 1 1 1', 'cancel 0001'):
            self.enter('/queue ' + op)
            self.assertEqual(self.view.queue, ['waiting'], op)
            self.assertTrue(self.view.paused)
            self.assertFalse(self.view.composer.text or self.prompts())
        self.enter('/queue resume')
        self.assertEqual(self.prompts(), ['waiting'])
        self.assertFalse(self.view.queue or self.view.paused)

    def test_reasoning_uses_effort_choices_and_never_falls_through_to_a_prompt(self):
        self.enter('/reasoning')
        self.assertEqual(self.view.menu.key, 'thought_level')
        self.view.key(Key(ESCAPE))
        self.enter('/reasoning invalid-level')
        self.assertEqual(len(self.sent), 2)
        self.enter('/reasoning low')
        self.assertEqual(self.sent[-1]['method'], 'session/set_config_option')
        self.assertEqual(self.sent[-1]['params'], {'sessionId': self.chat.session_id,
                                                   'configId': 'thought_level', 'value': 'low'})
        self.assertFalse(self.prompts())
