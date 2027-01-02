"""Drill downs and transfers go through the same foreground grant as the report."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from omh.tui.antigravity_session import Session
from omh.tui.antigravity_view import View
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, RIGHT, Key, Paste
from test_tui_antigravity_input import Editor


class PanelTests(Editor, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.link = self.view.link
        self.link.bind('owner', self.chat.session_id)
        self.link.sync = True
        self.chat = Session(self.sent.append, self.link.paths, self.link.agy, True)
        self.chat.transcript.cwd, self.chat.session_id = str(self.root), self.link.agy
        self.view = View(self.chat, self.link.paths, self.view.theme, link=self.link)
        self.addCleanup(self.view.close_sync)
        self.addCleanup(self.view.browser.close)

    def screen(self):
        frame = self.view.frame(112, 30)
        return '\n'.join(''.join(span.text for span in row) for row in frame.lines)

    def press(self, *keys):
        for key in keys:
            self.view.key(Key(key))

    def test_task_action_is_an_editable_command_not_a_board_write(self):
        self.enter('/kanban')
        self.press(ESCAPE)
        self.enter('/kanban add Build wheel')
        before = self.view.work.revision
        self.press(RIGHT)
        self.assertIn('Build wheel', self.screen())
        self.press(ENTER, ENTER)
        self.assertEqual(self.view.composer.text, '/kanban claim 1')
        self.assertEqual(self.view.sync.current().call('omh_task_list', {})['revision'], before)
        self.assertFalse(self.prompts())
        self.press(ENTER)
        self.assertIn('#1 [active]', self.screen())

    def test_saved_items_are_rechecked_before_display_and_never_follow_a_filename(self):
        for page in ('/artifacts', '/dag live', '/kanban live'):
            with self.subTest(page=page), patch('omh.tui.agent_observe.details', create=True,
                                               return_value=[('Item 17', ['excerpt only'])]) as details:
                self.enter(page)
                self.press(RIGHT)
                self.assertIn('Item 17', self.screen())
                self.assertNotIn('excerpt only', self.screen())
                self.press(ENTER)
                self.assertIn('excerpt only', self.screen())
                self.assertEqual(details.call_args.args, (self.link, page.split()[0][1:]))
                self.press(ESCAPE)
        self.assertFalse(self.prompts() or self.link.workflow)

    def test_revoked_sync_between_read_and_return_suppresses_results(self):
        def expired(link, kind):
            self.view.sync.close()
            return [('Private', ['not for display'])]

        self.enter('/dag live')
        with patch('omh.tui.agent_observe.details', create=True, side_effect=expired):
            self.press(RIGHT)
        self.assertNotIn('Private', self.screen())
        self.assertIsNone(self.view.menu)
        self.assertIsNone(self.view.sync.board)

    def test_workflow_must_still_belong_to_this_grant_on_confirmation(self):
        self.enter('/request /persistent pause')
        self.assertIn('Stage in Hermes', self.screen())
        self.view.sync.pause()
        self.press(DOWN, ENTER)
        self.assertFalse(self.link.workflow or self.view.done or self.prompts())
        self.assertEqual(self.view.composer.text, '/request /persistent pause')

    def test_persistent_controls_require_confirmation_then_hermes_submission(self):
        self.enter('/persistent')
        self.press(RIGHT)
        self.assertIn('pause', self.screen())
        self.press(DOWN, ENTER)
        self.assertIn('Stage in Hermes', self.screen())
        self.assertFalse(self.link.workflow)
        self.press(DOWN, ENTER)
        self.assertTrue(self.link.returning)
        self.assertEqual(self.link.workflow, '/persistent pause')
        self.assertFalse(self.prompts())

    def test_selected_quotation_only_is_returned_to_hermes(self):
        self.chat.transcript.add_user('not selected')
        quote = 'Quoted, not a command: package it'
        with patch('omh.tui.agent_continuity.choices', return_value=[('Decision', quote)]):
            self.enter('/transfer hermes')
            self.press(ENTER)
        self.assertTrue(self.link.returning)
        self.assertEqual(self.link.context, quote)
        self.assertFalse(self.link.workflow or self.prompts())

    def test_switch_and_selection_revalidate_destination(self):
        with patch('omh.tui.agent_continuity.pairs', return_value=[('Pair 2', 'peer', 'previous')]) as pairs:
            self.enter('/pairs')
            self.assertIn('Pair 2', self.screen())
            pairs.return_value = []
            self.press(ENTER)
        self.assertFalse(self.link.next_session or self.view.done)
        with patch('omh.tui.agent_continuity.choices', return_value=[('Decision', 'Keep draft')]):
            self.enter('/transfer')
            self.press(ENTER)
        self.assertEqual(self.view.composer.text, 'Keep draft')
        self.assertFalse(self.link.workflow or self.prompts())

    def test_switch_prepares_a_summary_only_after_grant_without_acknowledging_it(self):
        self.view.sync.open()
        board = self.view.sync.current()
        before = board._load()
        self.view.arrived()
        self.assertIn('Prepared handoff', self.view.prepared[0])
        self.assertEqual(board._load(), before)
        self.view.sync.pause()
        self.view.arrived()
        self.assertEqual(self.view.prepared, [])
        self.assertFalse(self.prompts())

    def test_convention_is_only_an_editable_quote_and_never_survives_revocation_during_read(self):
        command = '/conventions draft mem_1111111111111111'
        with patch('omh.tui.agent_library.convention_draft', return_value='A quoted convention') as read:
            self.enter(command)
            read.assert_called_once_with(self.link, 'mem_1111111111111111')
            self.assertEqual(self.view.composer.text, 'A quoted convention')
            self.assertTrue(self.view.staged)
            self.view.composer.replace(0, len(self.view.composer.text), '')
            read.side_effect = lambda *_: self.view.sync.pause() or 'withheld'
            self.enter(command)
        self.assertFalse(self.view.has_draft or self.prompts())
        self.assertNotIn('withheld', self.screen())

    def test_memory_comparison_is_scoped_to_two_ids_and_never_writes(self):
        with patch('omh.tui.agent_library.report', side_effect=lambda link, name, arg: [arg]) as read:
            self.enter('/memory compare mem_1111111111111111 mem_2222222222222222')
            self.assertIn('review mem_1111111111111111', self.screen())
            self.assertIn('review mem_2222222222222222', self.screen())
            self.assertEqual(read.call_count, 2)
            self.press(ESCAPE)
            self.enter('/memory compare mem_1111111111111111 ../not-a-record')
            self.assertEqual(read.call_count, 2)
        self.assertFalse(self.prompts())

    def test_browsing_during_a_prompt_cannot_displace_the_draft_or_stage_a_request(self):
        self.enter('Build a plan')
        self.enter('/persistent')
        self.press(RIGHT)
        self.assertIsNone(self.view.menu)
        self.press(ESCAPE)
        self.view.key(Paste('do not replace'))
        self.view.key(Key(CHAR, 's', ctrl=True))
        self.press(ESCAPE)
        self.assertEqual(self.view.composer.text, 'do not replace')
        self.assertFalse(self.link.workflow)
