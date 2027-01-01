"""Opt-in two-way checkpoints, without a provider, login or running gateway."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from omh.cli import main
from omh.paths import OmhPaths
from omh.plugin_bundle.omh.todo_store import build_todo_record, write_todo
from omh.tui import agent_switch
from omh.tui.antigravity_session import Session
from omh.tui.antigravity_view import View
from omh.tui.gateway import Event, Response
from omh.tui.keys import ENTER, Key, Paste
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import TOOL_OK, TOOL_RUNNING, AssistantBlock, ToolGroup, Transcript
from test_tui_antigravity import recording
from test_tui_modes import NO_REDIRECT, answer, call_id, make_app, submit_text, submit_with_ctrl_enter


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cwd = self.root / 'repo'
        self.cwd.mkdir()
        self.paths = OmhPaths(self.root / 'omh', self.root / 'hermes')
        self.transcript = Transcript()
        self.transcript.add_user('Keep this goal')
        self.transcript.blocks.append(AssistantBlock('First result', done=True))
        self.sent = []
        self.link = agent_switch.for_hermes(self.paths, self.cwd, 'original', self.transcript)
        self.frames = recording('1-plain')

    def visit(self, link, *, sync=True):
        link.sync = sync
        chat = Session(self.sent.append, self.paths, link.agy, True)
        chat.transcript.cwd = str(self.cwd)
        view = View(chat, self.paths, DEFAULT_THEME, link=link)
        self.assertTrue(hasattr(view, 'close_sync'), 'no visit-bound sync')
        self.addCleanup(view.close_sync)
        chat.start()
        for message in self.frames[:2]:
            chat.receive(message)
        return view

    def send(self, view, text='Continue here'):
        view.key(Paste(text))
        view.key(Key(ENTER))
        return self.sent[-1]['params']['prompt'][0]['text']

    def complete(self, view):
        for frame in self.frames[2:]:
            view.chat.receive(frame)
        view.close_sync()

    def hermes(self, link):
        app, client = make_app(environ={'OMH_HOME': str(self.paths.omh_home), 'HERMES_HOME': str(self.paths.hermes_home)})
        app.stored_id, app.session_cwd = 'original', str(self.cwd)
        app._agent_left('Back in Hermes', link)
        self.addCleanup(app._close_agent_sync)
        return app, client

    def test_consent_turn_and_return_only_append_to_the_persons_next_request(self):
        view = self.visit(self.link)
        self.assertEqual(len(self.sent), 2)
        self.assertIn('--agent-visit', self.sent[1]['params']['mcpServers'][0]['args'])
        self.assertNotIn('Keep this goal', json.dumps(self.sent))
        message = self.send(view)
        self.assertIn('Keep this goal', message)
        self.assertIn('First result', message)
        self.assertNotIn('original', message)
        self.assertTrue(message.endswith('My request: Continue here'))
        self.complete(view)
        app, client = self.hermes(self.link)
        self.assertFalse(client.named('prompt.submit'))
        submit_text(app, 'Check the result')
        sent, = client.named('prompt.submit')
        self.assertIn('pineapple', sent['text'])
        self.assertNotIn('Keep this goal', sent['text'])
        self.assertTrue(sent['text'].endswith('My request: Check the result'))
        app._on_event(Event('message.start', app.sid, {}))
        app._on_event(Event('message.complete', app.sid, {'text': 'Checked it'}))
        submit_text(app, 'Next request')
        self.assertEqual(client.named('prompt.submit')[-1]['text'], 'Next request')
        app._adopt_stored('some-other-chat')
        self.assertIsNone(app.agent_sync)

    def test_only_an_owned_finished_turn_can_publish_or_acknowledge(self):
        view = self.visit(self.link)
        self.send(view)
        self.complete(view)
        app, client = self.hermes(self.link)
        board = app.agent_sync.board
        before = board.path.read_bytes()
        app._on_event(Event('message.start', app.sid, {}))
        app._on_event(Event('message.complete', app.sid, {'text': 'Another client'}))
        self.assertEqual(board.path.read_bytes(), before)
        for flags in ({'partial': True}, {'paused': True}, {'error': 'bad'}, {'status': 'interrupted'},
                      {'failure_reason': 'failure'}, {'unsaved': True}):
            with self.subTest(flags=flags):
                submit_text(app, 'Local question')
                self.assertIn('pineapple', client.named('prompt.submit')[-1]['text'])
                app._on_event(Event('message.start', app.sid, {}))
                app._on_event(Event('message.complete', app.sid, {'text': 'Not final', **flags}))
                self.assertEqual(board.path.read_bytes(), before)
        submit_text(app, 'Try again')
        app._on_event(Event('message.start', app.sid, {}, admission_id='other'))
        app._on_event(Event('message.complete', app.sid, {'text': 'Not ours'}, admission_id='other'))
        self.assertEqual(board.path.read_bytes(), before)
        submit_text(app, 'Finish')
        self.assertIn('pineapple', client.named('prompt.submit')[-1]['text'])
        app._on_event(Event('message.start', app.sid, {}))
        app._on_event(Event('message.complete', app.sid, {'text': 'Confirmed'}))
        result = board.call('omh_handoff_read', {})['hermes']
        self.assertIn('Confirmed', str(result))
        self.assertNotIn('Not ours', str(result))

    def test_reopening_never_sweeps_rejected_turns_into_a_saved_checkpoint(self):
        view = self.visit(self.link)
        self.send(view)
        self.complete(view)
        app, _ = self.hermes(self.link)
        submit_text(app, 'Verified request')
        app._on_event(Event('message.start', app.sid, {}))
        app._on_event(Event('message.complete', app.sid, {'text': 'Verified reply'}))
        board = app.agent_sync.board
        good = board.call('omh_handoff_read', {})['hermes']
        self.assertIn('Verified reply', str(good))
        app._on_event(Event('message.start', app.sid, {}))
        app._on_event(Event('message.complete', app.sid, {'text': 'Foreign reply'}))
        submit_text(app, 'Failed request')
        app._on_event(Event('message.start', app.sid, {}))
        app._on_event(Event('message.complete', app.sid, {'text': 'Partial answer', 'status': 'interrupted'}))
        app._close_agent_sync()
        link = agent_switch.for_hermes(self.paths, self.cwd, 'original', app.transcript)
        self.assertIn('Failed request', link.context)  # still available for deliberate manual editing
        resumed = self.visit(link)
        sent = self.send(resumed)
        self.assertEqual(resumed.sync.board.call('omh_handoff_read', {})['hermes'], good)
        self.assertIn('Verified reply', sent)
        for text in ('Partial answer', 'Failed request', 'Foreign reply'):
            self.assertNotIn(text, sent)

    def test_redirect_cannot_acknowledge_the_original_request(self):
        self.check_steer('session.redirect')

    def test_inflight_steer_cannot_acknowledge_the_original_request(self):
        self.check_steer('session.steer')

    def check_steer(self, method):
        view = self.visit(self.link)
        self.send(view)
        self.complete(view)
        app, client = self.hermes(self.link)
        board = app.agent_sync.board
        before = board.path.read_bytes()
        submit_text(app, 'Original request')
        self.assertIn('pineapple', client.named('prompt.submit')[-1]['text'])
        app._on_event(Event('message.start', app.sid, {}))
        if method == 'session.redirect':
            submit_with_ctrl_enter(app, 'Do something different')
            answer(app, client, {'status': 'redirected'})
        else:
            submit_text(app, '/steer Do something different')
        self.assertEqual(client.named(method)[-1]['text'], 'Do something different')
        app._on_event(Event('message.complete', app.sid, {'text': 'After steering'}))
        self.assertEqual(board.path.read_bytes(), before)
        self.assertFalse(app.agent_sync.request)
        submit_text(app, 'Retry')
        self.assertIn('pineapple', client.named('prompt.submit')[-1]['text'])

    def next_turn_with_redirect_pending(self, *, fallback=False, queue_next=False):
        view = self.visit(self.link)
        self.send(view)
        self.complete(view)
        app, client = self.hermes(self.link)
        submit_text(app, 'First request')
        app._on_event(Event('message.start', app.sid, {}))
        submit_with_ctrl_enter(app, 'Guidance for first')
        request = call_id(client, 'session.redirect')
        if fallback:
            app._on_response(Response(request, None, NO_REDIRECT))
            request = call_id(client, 'session.steer')
        app._on_event(Event('message.complete', app.sid, {'text': 'First answer'}))
        submit_text(app, 'Second request')
        if queue_next:
            # After message.start plain Enter would redirect the second turn.
            submit_text(app, 'Third request')
            self.assertEqual([line.text for line in app.queued], ['Third request'])
        app._on_event(Event('message.start', app.sid, {}))
        return app, client, request

    def test_late_redirect_fallback_cannot_steer_or_disqualify_the_next_paired_turn(self):
        app, client, request = self.next_turn_with_redirect_pending()
        app._on_response(Response(request, None, NO_REDIRECT))
        self.assertFalse(client.named('session.steer'))
        self.assertEqual(app.composer.text, 'Guidance for first')
        app._on_event(Event('message.complete', app.sid, {'text': 'Second answer'}))
        self.assertEqual(len(client.named('prompt.submit')), 2)
        saved = str(app.agent_sync.board.call('omh_handoff_read', {})['hermes'])
        self.assertIn('Second answer', saved)
        self.assertNotIn('Guidance for first', saved)

    def test_late_redirect_refusal_does_not_interrupt_a_live_tool(self):
        app, client, request = self.next_turn_with_redirect_pending()
        tool = {'tool_id': 'read', 'name': 'read_file'}
        app._on_event(Event('tool.start', app.sid, tool))
        group = app.transcript.blocks[-1]
        self.assertIsInstance(group, ToolGroup)
        self.assertEqual(group.tools[0].status, TOOL_RUNNING)
        app._on_response(Response(request, None, NO_REDIRECT))
        self.assertEqual(group.tools[0].status, TOOL_RUNNING)
        app._on_event(Event('tool.complete', app.sid, {**tool, 'result': 'done'}))
        self.assertEqual([row.status for row in group.tools], [TOOL_OK])
        self.assertEqual(app.composer.text, 'Guidance for first')
        self.assertFalse(client.named('session.steer'))

    def test_late_refused_redirect_keeps_the_streamed_checkpoint(self):
        self.check_streamed_checkpoint(None, NO_REDIRECT)

    def test_late_accepted_redirect_keeps_the_streamed_checkpoint(self):
        self.check_streamed_checkpoint({'status': 'redirected'}, None)

    def check_streamed_checkpoint(self, result, error):
        app, client, request = self.next_turn_with_redirect_pending()
        app._on_event(Event('message.delta', app.sid, {'text': 'Streamed answer'}))
        app._on_response(Response(request, result, error))
        app._on_event(Event('message.complete', app.sid, {}))
        saved = str(app.agent_sync.board.call('omh_handoff_read', {})['hermes'])
        self.assertIn('Streamed answer', saved)
        self.assertNotIn('Guidance for first', saved)
        self.assertFalse(client.named('session.steer'))
        self.assertEqual(app.composer.text, 'Guidance for first' if error else '')

    def test_late_queued_fallback_cannot_hold_the_next_turn_queue(self):
        app, client, request = self.next_turn_with_redirect_pending(fallback=True, queue_next=True)
        app._on_response(Response(request, {'status': 'queued'}, None))
        app._on_event(Event('message.complete', app.sid, {'text': 'Second answer'}))
        self.assertEqual(len(client.named('prompt.submit')), 3)
        self.assertTrue(client.named('prompt.submit')[-1]['text'].endswith('Third request'))

    def test_steer_from_another_session_cannot_close_a_streaming_reply(self):
        app, client = make_app(busy=True)
        submit_with_ctrl_enter(app, 'Return to draft')
        request = call_id(client, 'session.redirect')
        app._on_new_session({'session_id': 'next', 'stored_session_id': 'next-stored'})
        app._on_event(Event('message.start', app.sid, {}))
        app._on_event(Event('message.delta', app.sid, {'text': 'Next session'}))
        reply = app.transcript.blocks[-1]
        self.assertIsInstance(reply, AssistantBlock)
        self.assertFalse(reply.done)
        app._on_response(Response(request, None, NO_REDIRECT))
        self.assertFalse(reply.done)
        app._on_event(Event('message.delta', app.sid, {'text': ' continued'}))
        app._on_event(Event('message.complete', app.sid, {}))
        self.assertTrue(reply.done)
        self.assertEqual(reply.text, 'Next session continued')
        self.assertEqual(app.composer.text, 'Return to draft')

    def test_initial_excerpt_never_becomes_a_replayed_board_checkpoint(self):
        view = self.visit(self.link)
        self.assertIn('First result', self.send(view))
        self.assertNotIn('First result', view.sync.board.path.read_text())
        self.complete(view)
        link = agent_switch.for_hermes(self.paths, self.cwd, 'original', self.transcript)
        self.assertEqual(self.send(self.visit(link), 'Resume'), 'Resume')

    def test_session_plan_git_and_dag_no_hidden_messages_secrets_or_unrelated_todos(self):
        subprocess.run(['git', 'init', '-q', '-b', 'demo'], cwd=self.cwd, check=True)
        (self.cwd / 'edited.py').touch()
        (self.cwd / '.env').touch()
        for sid in ('original', 'elsewhere'):
            record = build_todo_record('Build it', [{'text': 'Fix it' if sid == 'original' else 'Not ours',
                                                      'state': 'active'}], source='fixture', session_ref=sid)
            write_todo(self.paths.omh_home, record)
        self.transcript.add_user('password=secret12345')
        self.transcript.add_notice('Internal notice')
        self.link = agent_switch.for_hermes(self.paths, self.cwd, 'original', self.transcript)
        graph = {'dag_run': 'run-17', 'nodes': [{'id': 'work', 'state': 'running', 'output': 'raw log'}]}
        with patch('omh.tui.dag_block.read_graph', return_value=graph):
            view = self.visit(self.link)
            text = self.send(view)
        work = view.sync.board.call('omh_handoff_read', {})
        self.assertEqual(work['plan']['steps'][0], {'title': 'Fix it', 'status': 'active'})
        for expected in ('Fix it', 'edited.py', 'demo', 'run-17', 'running'):
            self.assertIn(expected, text)
        for secret in ('secret12345', 'Internal notice', 'Not ours', '.env', 'raw log'):
            self.assertNotIn(secret, text + json.dumps(work))

    def test_governed_project_memory_recalled_at_delivery_but_not_copied_into_the_board(self):
        from test_mcp_bridge import _tool_payload, seed_project_identity, write_setup_profile

        seed_project_identity(self.cwd)
        self.paths.hermes_home.mkdir()
        write_setup_profile(self.paths, memory_mode='auto-safe')
        summary = 'Deployments run blue-green on Tuesday mornings.'
        saved = _tool_payload(self.paths, 'omh_memory_capture', repo_root=str(self.cwd), summary=summary,
                              record_type='decision', scope='project')
        self.assertEqual(saved['capture_status'], 'remembered')
        write_setup_profile(self.paths, memory_mode='review-first')
        pending = _tool_payload(self.paths, 'omh_memory_capture', repo_root=str(self.cwd), scope='project',
                                summary='Canary deploys hold for 15 minutes before promotion.')
        self.assertEqual(pending['capture_status'], 'pending_review')
        self.transcript.add_user('Check blue-green deployments')
        self.link = agent_switch.for_hermes(self.paths, self.cwd, 'original', self.transcript)
        view = self.visit(self.link)
        text = self.send(view)
        self.assertIn(saved['record_id'], text)
        self.assertIn(summary, text)
        self.assertNotIn('15 minutes', text)
        self.assertNotIn(summary, view.sync.board.path.read_text())

    def test_scoped_memory_never_widens_to_user_global_or_history(self):
        from omh.mcp.bridge import handle_mcp_message
        from test_mcp_bridge import _tool_payload, seed_project_identity, write_setup_profile

        seed_project_identity(self.cwd)
        self.paths.hermes_home.mkdir()
        write_setup_profile(self.paths, memory_mode='auto-safe')
        note = 'Cobalt builds are deployed with blue-green cutovers.'
        saved = _tool_payload(self.paths, 'omh_memory_capture', repo_root=str(self.cwd), summary=note,
                              record_type='decision', scope='user-global')
        self.assertEqual(saved['capture_status'], 'remembered')
        view = self.visit(self.link)
        self.send(view)

        def call(name, **args):
            frame = dict(jsonrpc='2.0', id=1, method='tools/call', params={'name': name, 'arguments': args})
            return handle_mcp_message(self.paths, frame, visit=view.sync.visit.name)['result']

        self.assertTrue(call('omh_memory_recall', scope='user-global')['isError'])
        self.assertTrue(call('omh_memory_read', record_id=saved['record_id'])['isError'])
        self.assertTrue(call('omh_memory_recall', include_archived=True)['isError'])
        self.assertTrue(call('omh_memory_read', include_history=True)['isError'])
        self.assertTrue(call('omh_memory_read')['isError'])
        self.assertTrue(call('omh_memory_read', block_label='preferences')['isError'])
        self.assertNotIn(note, json.dumps(call('omh_memory_recall', query='Cobalt')))
        result = call('omh_memory_capture', summary='Fuchsia builds use staged rollouts.', record_type='decision')
        self.assertFalse(result['isError'])
        recall = call('omh_memory_recall', query='Fuchsia')
        self.assertIn('Fuchsia builds', json.dumps(recall))

    def test_replacing_a_pair_revokes_both_sides_but_not_another_workspace(self):
        from omh.tui.agent_sync import Sync

        view = self.visit(self.link)
        self.send(view)
        old = view.sync.board
        agy = self.link.agy
        self.assertTrue(agy and old, 'no paired visit to replace')
        peer = Sync(self.link, 'hermes')
        peer.open()
        self.addCleanup(peer.close)
        other = self.root / 'other'
        other.mkdir()
        link = agent_switch.Link(self.paths, other, sync=True)
        link.bind('other', agy)
        unrelated = Sync(link, 'antigravity')
        unrelated.open()
        self.addCleanup(unrelated.close)
        replacement = agent_switch.for_hermes(self.paths, self.cwd, 'original', self.transcript)
        replacement.swap()
        replacement.bind('original', 'another-agent-chat')
        with self.assertRaises(ValueError):
            old.call('omh_handoff_read', {})
        with self.assertRaises(ValueError):
            peer.board.call('omh_handoff_read', {})
        self.assertIn('revision', unrelated.board.call('omh_handoff_read', {}))

    def test_same_pair_delta_after_resume_and_fresh_choice_of_tools_only(self):
        view = self.visit(self.link)
        self.send(view)
        self.complete(view)
        link = agent_switch.for_hermes(self.paths, self.cwd, 'original', self.transcript)
        resumed = self.visit(link)
        self.assertEqual(self.sent[-1]['method'], 'session/load')
        self.assertEqual(self.send(resumed, 'Second'), 'Second')
        resumed.close_sync()
        self.transcript.add_user('A private change')
        plain = self.visit(agent_switch.for_hermes(self.paths, self.cwd, 'original', self.transcript), sync=False)
        self.assertNotIn('--agent-visit', self.sent[-1]['params']['mcpServers'][0]['args'])
        self.assertEqual(self.send(plain, 'No sync'), 'No sync')

    def test_no_cross_chat_or_account_access_and_no_writeback_for_cancelled_turn(self):
        view = self.visit(self.link)
        self.send(view)
        view.chat.receive({'jsonrpc': '2.0', 'id': 3, 'result': {'stopReason': 'cancelled'}})
        self.assertNotIn('antigravity', view.sync.board.call('omh_handoff_read', {}))
        self.assertFalse(view.sync.request)
        view.close_sync()
        app, client = self.hermes(self.link)
        app.session_cwd = str(self.root)
        submit_text(app, 'Elsewhere')
        self.assertEqual(client.named('prompt.submit')[-1]['text'], 'Elsewhere')
        self.assertIsNone(app.agent_sync)
        self.assertIsNone(agent_switch.for_hermes(self.paths, self.cwd, 'different', self.transcript).agy)
        # Exercise account scoping on every host without opening a Linux login directory.
        with patch.object(agent_switch, 'root', return_value=self.root / 'accounts'):
            other = agent_switch.for_hermes(self.paths, self.cwd, 'original', self.transcript, account='alternate')
            self.assertIsNone(other.agy)

    def test_hermes_command_reaches_only_its_live_visit_and_does_not_overwrite_peer_edits(self):
        view = self.visit(self.link)
        self.send(view)
        work = view.sync.board
        rev = work.call('omh_handoff_read', {})['revision']
        added = work.call('omh_task_create', {'revision': rev, 'title': 'Follow up'})
        self.complete(view)
        app, client = self.hermes(self.link)
        args = ['--omh-home', str(self.paths.omh_home), '--hermes-home', str(self.paths.hermes_home), 'mcp', 'work']
        with patch.dict(os.environ, HERMES_SESSION_ID='original'), patch('pathlib.Path.cwd', return_value=self.cwd):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main([*args, 'omh_task_list']), 0)
            result = json.loads(output.getvalue())
            self.assertGreater(result['revision'], added['revision'])
            claim = json.dumps({'revision': result['revision'], 'task': 1})
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main([*args, 'omh_task_claim', claim]), 0)
            self.assertEqual(app.agent_sync.board.call('omh_task_list', {})['tasks'][0]['owner'], 'hermes')
            submit_text(app, '/antigravity sync off')
            self.assertIsNone(app.agent_sync)
            self.assertFalse(client.named('prompt.submit'))
            with redirect_stdout(io.StringIO()):
                self.assertNotEqual(main([*args, 'omh_task_list']), 0)
