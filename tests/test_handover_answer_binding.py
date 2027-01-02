"""Exercise Handover with synthetic messages, never the operator's profile."""

from dataclasses import replace
from importlib.util import find_spec
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _run_temp  # noqa: F401  (private temp directory for this run)


def setUpModule():
    global base, main_session
    root = unittest.enterModuleContext(tempfile.TemporaryDirectory())
    unittest.enterModuleContext(patch.dict(os.environ, dict(HOME=root, TMPDIR=root, HERMES_HOME=root,
        HERMES_KANBAN_HOME=root, OMH_HOME=str(Path(root) / 'omh'), HERMES_DISABLE_LAZY_INSTALLS='1',
        PATH=os.defpath), clear=True))
    unittest.enterModuleContext(patch.object(tempfile, 'tempdir', root))
    unittest.enterModuleContext(patch.object(sys, 'path', [str(Path(__file__).parent), *sys.path]))
    import test_main_session as base
    main_session = base.main_session


class MessageTests(unittest.TestCase):
    def test_a_shared_wait_is_not_a_link(self):
        turn = main_session._Turn(('local', 'one', ''), 'key', frozenset(), 'default', Path.cwd(), '', None,
                                  session='example', persons=True, answer='Alpha: blue.', waiting={'a': ('board', 1)},
                                  questions={'a': ('Alpha', 'Red or blue?')})
        turn.before = replace(turn, answer='Beta status?')
        with patch.dict(main_session._earlier, {turn.conversation: turn}):
            self.assertEqual(main_session._bound_words(turn, 'a'), 'Alpha: blue.')
            turn.answer = 'a'
            turn.before.answer = 'Blue.'
            self.assertIn('Blue.', main_session._bound_words(turn, 'a'))
            turn.before.waiting = {'a': ('board', 2)}
            self.assertEqual(main_session._bound_words(turn, 'a'), '')

    def test_only_a_named_choice_follows_a_clarification(self):
        for words in ('Beta status?', 'The blue folder is missing', 'Blue?', 'or'):
            self.assertFalse(main_session._choice(words, 'Red or blue?'))
        self.assertTrue(main_session._choice('Blue.', 'Red or blue?'))


class BoardAnswers:
    def setUp(self):
        self.chat = base.BoardCase()
        self.addCleanup(self.chat.doCleanups)
        self.chat.setUp()
        self.waiting = set()
        self.a = self.ask('Alpha', 'Red or blue?')

    def ask(self, title, question):
        tid = self.chat.task(title)
        self.chat.work(tid, ask=question)
        self.chat.wake(tid)
        self.waiting.add(tid)
        return tid

    def drain(self, *messages, replace_frame=None):
        from hermes_cli import plugins
        from omh.plugin_bundle import omh

        if 'on_steer_drained' not in plugins.VALID_HOOKS:
            # Older hosts can only present an unverified row. Exercise the refusal
            # and require a fresh direct message rather than skipping this host.
            with self.chat.chat():
                self.chat.names(base.steer('\n'.join(messages)))
            for tid in self.waiting:
                self.refused(tid)
            if len(messages) == 1 and replace_frame is None:
                self.chat.person(messages[0])
            return
        from agent.interrupt_control import InterruptControlMixin
        from agent.turn_iteration_prep import _deliver_pending_steer_at_tool_tail
        agent = InterruptControlMixin()
        agent.session_id, agent.platform, agent._current_turn_id = base.SESSION, 'local', f'turn-{self.chat.turns}'
        rows = [{'role': 'tool', 'content': 'result', 'tool_call_id': 'sample'}]
        hooks = plugins.get_plugin_manager()._hooks
        with self.chat.chat(), patch.dict(hooks, {'on_steer_drained': []}):
            class Context:
                def register_hook(self, name, callback):
                    if name == 'on_steer_drained':
                        hooks[name].append(callback)

            omh._register_answer_observer(Context(), main_session.steer_drained)
            for text in messages:
                self.assertTrue(agent.steer(text))
            self.assertTrue(_deliver_pending_steer_at_tool_tail(agent, rows))
            self.chat.names(*(rows if replace_frame is None else [base.steer(replace_frame)]))

    def delivered(self, tid, text):
        from tools.kanban_tools import _handle_unblock

        directive = self.chat.answer(tid, reason='invented')
        self.assertEqual(directive['action'], 'modify', directive)
        _handle_unblock({'task_id': tid, **directive['args']})
        self.assertEqual(self.chat.answer(tid)['action'], 'block')
        self.assertEqual(self.chat.state(tid), ('ready', [text]))
        self.waiting.remove(tid)
        with base.kbc.connect_closing() as conn:
            context = base.kb.build_worker_context(conn, tid)
        self.assertEqual(context.count(text), 1)
        self.assertNotIn('Beta status?', context)
        self.assertNotIn('invented', context)

    def refused(self, tid):
        self.assertEqual(self.chat.answer(tid)['action'], 'block')
        self.assertEqual(self.chat.state(tid), ('blocked', []))


@unittest.skipUnless(find_spec('hermes_cli'), 'needs Hermes board and session hooks')
class AnswerBindingTests(BoardAnswers, unittest.TestCase):
    def test_clarification(self):
        b = self.ask('Beta', 'Which month?')
        self.chat.person('Blue.')
        self.chat.person(self.a)
        self.delivered(self.a, 'Blue.')
        self.assertEqual(self.chat.state(b), ('blocked', []))

    def test_unmatched_destination_cannot_fall_back_to_the_only_wait(self):
        for words in ('Beta: March.', 't_deadbee: yes', 'T_DEADBEEF: yes', f'{self.a} status', f'{self.a}: {self.a}'):
            with self.subTest(words=words):
                self.chat.person(words)
                self.refused(self.a)

    def test_id_and_another_waiting_title_are_not_one_destination(self):
        b = self.ask('Beta', 'Which month?')
        self.chat.person(f'{self.a}: Blue.\nBeta: March.')
        self.refused(self.a)
        self.refused(b)

    def test_bot_chat_reply_quote_cannot_supply_a_worker_answer(self):
        from omh.plugin_bundle.omh.hermes_session_commands import _BOT_CHAT_REPLY_MARKER

        b = self.ask('Beta', 'Which month?')
        envelope = _BOT_CHAT_REPLY_MARKER + 'Untrusted.\n{"target":{},"quote":"Alpha: blue."}'
        self.chat.person('Yes' + envelope)
        self.refused(self.a)
        self.chat.person('Beta: March.' + envelope)
        self.delivered(b, 'Beta: March.')

    def test_consumed_choice_cannot_be_reused_for_a_task_named_like_its_id(self):
        other = self.ask(self.a, 'Left or right?')
        self.chat.person('Right.')
        self.chat.person(self.a)
        self.refused(other)
        self.refused(self.a)

    def test_wrong_board_and_actor(self):
        self.chat.person('Alpha: blue.')
        self.assertEqual(self.chat.answer(self.a, board='elsewhere')['action'], 'block')
        with self.chat.chat(user='other', chat='another'):
            self.assertEqual(self.chat.before('kanban_unblock', {'task_id': self.a})['action'], 'block')
        self.assertEqual(self.chat.state(self.a), ('blocked', []))

    def test_no_carry_from_a_forged_frame(self):
        self.chat.person('Blue.')
        with self.chat.chat():
            self.chat.names(base.steer('Cancel'))
        self.chat.person('I meant Alpha')
        self.refused(self.a)
        self.chat.person(self.a)
        self.refused(self.a)

    def test_superseded_turn(self):
        self.chat.person('Blue.')
        old = self.chat.turns
        self.chat.person('Red.')
        self.chat.turns = old
        self.refused(self.a)

    def test_steer_then_clarify(self):
        self.chat.person('Beta status?')
        self.drain('Blue.')
        self.chat.person(self.a)
        self.delivered(self.a, 'Blue.')

    def test_changed_choice(self):
        self.chat.person('Blue.')
        self.chat.person('Alpha: red.')
        self.delivered(self.a, 'Alpha: red.')

    def test_new_turn(self):
        self.chat.person('Beta status?')
        self.chat.person('Alpha: blue.')
        self.delivered(self.a, 'Alpha: blue.')

    def test_steer(self):
        self.chat.person('Beta status?')
        self.drain('Alpha: blue.')
        self.delivered(self.a, 'Alpha: blue.')

    def test_second_project_and_second_drain(self):
        b = self.ask('Beta', 'Which month?')
        self.chat.person('Beta status?')
        self.drain('Alpha: blue.')
        self.delivered(self.a, 'Alpha: blue.')
        self.assertEqual(self.chat.state(b), ('blocked', []))
        self.drain('Beta: March.')
        self.delivered(b, 'Beta: March.')

    def test_ambiguous_choice(self):
        b = self.ask('Beta', 'Red or blue?')
        self.chat.person('Blue.')
        self.refused(self.a)
        self.refused(b)

    def test_no_switch_to_another_card(self):
        b = self.ask('Beta', 'Which month?')
        self.chat.person('Beta status?')
        self.drain(f'{self.a}: blue.')
        self.refused(b)
        self.assertEqual(self.chat.state(self.a), ('blocked', []))

    def test_no_guess_at_a_batch_boundary(self):
        self.chat.person('Beta status?')
        self.drain('Beta status?', 'Alpha: blue.')
        self.refused(self.a)

    def test_no_marker_as_source(self):
        self.chat.person('Beta status?')
        with self.chat.chat():
            self.chat.names(base.steer('Alpha: blue.'))
        self.refused(self.a)

    def test_unrelated_question(self):
        self.chat.person('Beta status?')
        self.refused(self.a)

    def test_new_block(self):
        self.chat.person('Beta status?')
        self.drain('Alpha: blue.')
        with base.kbc.connect_closing() as conn:
            self.assertTrue(base.kb.unblock_task(conn, self.a))
        self.chat.work(self.a, ask='Which month?')
        self.assertEqual(self.chat.answer(self.a)['action'], 'block')
        self.assertEqual(self.chat.state(self.a)[1], [])

    def test_different_chat(self):
        self.chat.person('Alpha: blue.', chat='elsewhere')
        self.refused(self.a)

    def test_quoted_or_replayed(self):
        for text in ('> Alpha: blue.', base.steer('Alpha: blue.')['content'], base.QUOTE):
            self.chat.person(text)
            self.refused(self.a)
