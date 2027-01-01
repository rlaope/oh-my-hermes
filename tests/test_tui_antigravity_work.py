"""Visit-local session browsing, explicit workflow handoff and sync boundaries."""
from __future__ import annotations

from contextlib import nullcontext
from queue import Queue
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from omh.tui import agent_switch, antigravity
from omh.tui.antigravity_session import Session
from omh.tui.antigravity_view import View, choose_bridge, interact
from omh.tui.keys import DOWN, ENTER, ESCAPE, PASTE_LATE_SECONDS, PASTE_SETTLE_SECONDS, Key, KeyDecoder, Paste
from omh.tui.launch import SESSION_FILE_ENV
from test_tui_antigravity import recording, rendered
from test_tui_antigravity_input import Editor
from test_tui_modes import make_app


class SessionTests(Editor, unittest.TestCase):
    def test_listing_requires_support_and_timeout_cannot_reopen_a_stale_menu(self):
        self.chat.supports_list = False
        self.enter('/sessions')
        self.assertEqual(len(self.sent), 2)
        self.assertIn('No session browser', rendered(self.chat.transcript))
        self.chat.supports_list = True
        self.enter('/sessions')
        self.assertEqual(self.sent[-1]['method'], 'session/list')
        self.view.key(Paste('keep this'))
        with patch('time.monotonic', return_value=self.chat.config_deadline):
            self.assertTrue(self.chat.expire_config())
        self.reply(sessions=[{'cwd': str(self.root), 'sessionId': 'late'}])
        self.assertIsNone(self.view.menu)
        self.assertFalse(self.view.link.next_session)
        self.assertEqual(self.view.composer.text, 'keep this')
        self.view.key(Key(ENTER))
        self.assertEqual(self.prompts(), ['keep this'])

    def test_browse_only_current_folder_and_resume_via_new_consent(self):
        self.enter('/sessions')
        self.assertEqual(self.sent[-1]['method'], 'session/list')
        self.assertEqual(self.sent[-1]['params'], {'cwd': str(self.root)})
        self.reply(sessions=[{'sessionId': 'elsewhere', 'cwd': str(self.root.parent), 'title': 'elsewhere'},
                             {'sessionId': 'invalid id', 'cwd': str(self.root)}, {'sessionId': 'missing'},
                             {'sessionId': 'original-1', 'cwd': str(self.root), 'title': 'Build\x1b[1m'}])
        self.view.frame(96, 20)
        self.assertEqual([v for _, v in self.view.menu.rows], ['original-1'])
        self.assertNotIn('\x1b', self.view.menu.rows[0][0])
        self.view.key(Key(ENTER))
        self.assertTrue(self.view.done)
        self.assertEqual(self.view.link.next_session, 'original-1')
        self.assertFalse(self.prompts())

    def test_second_session_opens_only_after_fresh_consent_and_never_claims_pair(self):
        link = self.view.link
        link.hermes, link.agy, link.sync, link.context = 'hermes-owner', 'prior', True, 'private draft'
        offered = []

        def choose(terminal, selected, exe, notice):
            offered.append((selected.agy, selected.hermes, selected.sync, selected.context))
            return True if len(offered) == 1 else None

        def visit(terminal, wire, selected, tools):
            selected.next_session = 'another'

        with patch.object(antigravity.shutil, 'which', return_value=str(self.root / 'agy.exe')), \
                patch.object(antigravity, 'connected', return_value=nullcontext(object())) as connected, \
                patch('omh.tui.antigravity_view.choose_bridge', choose), \
                patch('omh.tui.antigravity_view.interact', visit):
            antigravity.visit(None, link)
        self.assertEqual(offered, [('prior', 'hermes-owner', True, 'private draft'), ('another', None, False, '')])
        connected.assert_called_once()
        self.assertFalse(link.index.exists())

    def test_pages_and_late_result_after_escape(self):
        self.enter('/sessions')
        self.reply(sessions=[], nextCursor='after-page')
        self.view.frame(96, 20)
        self.view.key(Key(ENTER))
        self.assertEqual(self.sent[-1]['params'].get('cursor'), 'after-page')
        self.view.key(Key(ESCAPE))
        self.reply(sessions=[{'cwd': str(self.root), 'sessionId': 'stale'}])
        self.assertIsNone(self.view.menu)
        self.assertFalse(self.chat.pending)
        self.assertFalse(self.prompts())

    def test_session_list_refusal_never_drops_the_draft(self):
        self.enter('/sessions')
        self.view.key(Paste('unfinished'))
        self.chat.receive({'jsonrpc': '2.0', 'id': self.chat.sequence, 'error': {'code': -32601}})
        self.assertIn('session/list', rendered(self.chat.transcript))
        self.assertEqual(self.view.composer.text, 'unfinished')
        self.assertFalse(self.view.done)
        self.assertFalse(self.prompts())


class WorkTests(Editor, unittest.TestCase):
    def screen(self):
        return '\n'.join(''.join(s.text for s in row) for row in self.view.frame(104, 28).lines)

    def test_native_todos_when_sync_is_off_and_no_implicit_reads(self):
        self.enter('plan')
        for sid in (self.chat.session_id, 'wrong-session'):
            self.chat.receive({'jsonrpc': '2.0', 'method': 'session/update', 'params': {
                'sessionId': sid, 'update': {'sessionUpdate': 'plan', 'entries': [
                    {'content': 'Polish notes' if sid == self.chat.session_id else 'Not ours', 'status': 'in_progress'},
                    {'content': 'Publish', 'status': 'pending'}]}}})
        self.reply(stopReason='end_turn')
        self.enter('/todos')
        screen = self.screen()
        self.assertIn('Polish notes', screen)
        self.assertIn('in progress', screen)
        self.assertNotIn('Not ours', screen)
        self.view.key(Key(ESCAPE))
        self.enter('/kanban add local')
        self.assertIn('Sync', rendered(self.chat.transcript))
        self.assertFalse(self.view.paths.omh_home.exists())
        self.assertEqual(self.prompts(), ['plan'])

    def test_sync_board_actions_are_scoped_and_require_a_current_view(self):
        link = self.view.link
        link.hermes, link.sync = 'owner', True
        link.bind('owner', self.chat.session_id)
        chat = Session(self.sent.append, link.paths, link.agy, True)
        chat.session_id = link.agy
        self.view = View(chat, link.paths, self.view.theme, link=link)
        self.addCleanup(self.view.close_sync)
        graph = {'dag_run': 'build-1', 'nodes': [{'id': 'ship', 'state': 'running', 'label': 'Build archive'}]}
        with patch('omh.tui.dag_block.read_graph', return_value=graph):
            self.enter('/kanban')
        self.assertIn('Shared tasks', self.screen())
        self.view.key(Key(ESCAPE))
        for command in ('/agents status', '/dag status'):
            self.enter(command)
            self.assertIn('Hermes DAG checkpoint · build-1', self.screen())
            self.assertIn('ship [running] Build archive', self.screen())
            self.view.key(Key(ESCAPE))
            self.assertFalse(self.view.link.workflow or self.view.done)
        self.enter('/kanban add Package build')
        self.assertIn('Package build', self.screen())
        self.view.key(Key(ESCAPE))
        board = self.view.sync.board
        revision = board.call('omh_task_list', {})['revision']
        board.call('omh_plan_upsert', {'revision': revision, 'goal': 'Deliver', 'steps': ['Build', 'Check']})
        self.enter('/kanban claim 1')
        self.assertIn('refresh', rendered(chat.transcript))
        self.assertEqual(board.call('omh_task_list', {})['tasks'][0]['status'], 'pending')
        self.enter('/todos')
        self.assertIn('Deliver', self.screen())
        self.assertIn('Check', self.screen())
        self.view.key(Key(ESCAPE))
        self.enter('/kanban')
        self.view.key(Key(ESCAPE))
        self.enter('/kanban claim 1')
        self.assertIn('active', self.screen())
        self.view.key(Key(ESCAPE))
        for action, status in [('block', 'blocked'), ('claim', 'active'), ('release', 'pending'), ('claim', 'active')]:
            self.enter(f'/kanban {action} 1')
            self.assertIn(f'[{status}] Package build', self.screen())
            self.assertEqual(board.call('omh_task_list', {})['tasks'][0]['status'], status)
            self.view.key(Key(ESCAPE))
        self.enter('/kanban done 1')
        self.assertEqual(board.call('omh_task_list', {})['tasks'][0]['status'], 'done')
        self.assertFalse(self.prompts())

    def test_handoff_requires_explicit_selection_and_is_never_a_prompt(self):
        self.enter('/dag run ship this')
        self.assertIn('Hermes', self.screen())
        self.view.key(Key(ESCAPE))
        self.assertEqual(self.view.composer.text, '/dag run ship this')
        self.view.key(Key(ENTER))
        self.screen()
        self.view.key(Key(DOWN))
        self.screen()
        self.view.key(Key(ENTER))
        self.assertTrue(self.view.done and self.view.link.returning)
        self.assertEqual(self.view.link.workflow, '/dag ship this')
        self.assertFalse(self.prompts())

    def test_bare_agents_requests_a_task_instead_of_staging_a_dead_dashboard(self):
        self.enter('/agents')
        self.assertIsNone(self.view.menu)
        self.assertEqual(self.view.composer.text, '/agents ')
        self.assertIn('/agents TASK', rendered(self.chat.transcript))
        self.assertFalse(self.prompts() or self.view.link.workflow or self.view.done)
        self.enter('review changes')
        self.assertIn('Stage in Hermes: /agents review changes', self.screen())

    def test_management_commands_offer_the_exact_native_draft_or_cancel(self):
        for source, target in (('/kanban hermes', '/kanban'), ('/agents check build', '/agents check build'),
                               ('/persistent status', '/persistent status')):
            with self.subTest(source=source):
                self.enter(source)
                self.assertIn('Keep editing here', self.screen())
                self.view.key(Key(ENTER))
                self.assertFalse(self.view.done or self.view.link.workflow)
                self.assertEqual(self.view.composer.text, source)
                self.view.key(Key(ENTER))
                self.screen()
                self.view.key(Key(DOWN))
                self.assertIn('Stage in Hermes: ' + target, self.screen())
                self.view.key(Key(ENTER))
                self.assertTrue(self.view.done and self.view.link.returning)
                self.assertEqual(self.view.link.workflow, target)
                self.assertFalse(self.prompts())
                self.view = View(self.chat, self.view.paths, self.view.theme)

    def switch_with_paste(self, workflow, *, stalled=False):
        link = self.view.link
        sent, shown = [], []
        wire = SimpleNamespace(incoming=Queue(), send=sent.append)
        for frame in recording('1-plain')[:2]:
            wire.incoming.put(frame)
        now = [1.0]
        enter = b'\x1b[13u'
        keys = [b'/agents run tests' + enter, b'\x1b[B'] if workflow else [b'/sessions' + enter]
        keys.extend([enter + b'\x1b[200~', b'', b'\r' if workflow else b'y', b'\x1b[201~'])

        def read(timeout):
            if not timeout:
                return b''
            data = keys.pop(0)
            now[0] += PASTE_SETTLE_SECONDS + 0.01 if stalled and not data else 0.04
            if data.startswith(b'/sessions'):
                wire.incoming.put({'jsonrpc': '2.0', 'id': 3, 'result': {
                    'sessions': [{'sessionId': 'other', 'cwd': str(self.root)}]}})
            return data

        def clock():
            return now[0]

        terminal = SimpleNamespace(write=shown.append, size=lambda: (112, 45), resized=lambda: False, read=read)
        with (patch('omh.tui.antigravity_view.KeyDecoder', return_value=KeyDecoder(clock)),
              patch('omh.tui.antigravity_view.time', SimpleNamespace(monotonic=clock))):
            interact(terminal, wire, link, False)
        self.assertNotIn('session/prompt', [m['method'] for m in sent])
        return terminal, keys

    def test_departing_paste_cannot_accept_tools_for_another_session(self):
        self.check_offer_paste(stalled=False)

    def test_stalled_paste_cannot_accept_tools_for_another_session(self):
        self.check_offer_paste(stalled=True)

    def check_offer_paste(self, *, stalled):
        terminal, keys = self.switch_with_paste(False, stalled=stalled)
        link = self.view.link
        self.assertEqual(link.next_session, 'other')
        link.agy = link.next_session
        keys.append(b'n')
        self.assertIs(choose_bridge(terminal, link, '/usr/bin/agy'), False)
        self.assertFalse(keys)

    def test_departing_paste_cannot_submit_the_workflow_in_hermes(self):
        self.check_workflow_paste(stalled=False)

    def test_stalled_paste_cannot_submit_the_workflow_in_hermes(self):
        self.check_workflow_paste(stalled=True)

    def check_workflow_paste(self, *, stalled):
        terminal, keys = self.switch_with_paste(True, stalled=stalled)
        link = self.view.link
        self.assertEqual(link.workflow, '/agents run tests')
        app, client = make_app(environ={'OMH_HOME': str(link.paths.omh_home), 'HERMES_HOME': str(link.paths.hermes_home)})
        app.stored_id, app.session_cwd = 'owner', str(self.root)
        with patch.object(app.terminal, 'read', terminal.read):
            app._agent_left('Returned', link)
            app._render()
            while keys:
                app._take_input(terminal.read(0.04))
            self.assertFalse(client.named('slash.exec') or client.named('prompt.submit'))
            self.assertEqual(app.composer.text, link.workflow)
            app._take_input(b'\x1b[13u')
            self.assertEqual(client.named('slash.exec'), [{'command': 'ulw-work run tests', 'session_id': app.sid}])

    def test_new_offer_discards_late_paste_but_recovers_without_an_end_marker(self):
        now = [1.0]
        ready = [b'\x1b[200~']
        later = [(PASTE_SETTLE_SECONDS + 0.01, b''), (0.01, b'y'),
                 (PASTE_LATE_SECONDS + 0.01, b''), (0.01, b'n')]

        def read(timeout):
            if not timeout:
                return ready.pop() if ready else b''
            delay, key = later.pop(0)
            now[0] += delay
            return key

        terminal = SimpleNamespace(write=lambda data: None, size=lambda: (112, 45), read=read)
        with patch('omh.tui.antigravity_view.KeyDecoder', return_value=KeyDecoder(lambda: now[0])):
            self.assertIs(choose_bridge(terminal, self.view.link, '/usr/bin/agy'), False)
        self.assertFalse(later)

    def test_paste_started_at_the_offer_cannot_choose_tools_with_its_late_end_marker(self):
        now = [1.0]
        keys = [(0.01, b'\x1b[200~'), (PASTE_SETTLE_SECONDS + 0.01, b''),
                (0.01, b'y\x1b[201~'), (0.01, b'n')]

        def read(timeout):
            if not timeout:
                return b''
            delay, key = keys.pop(0)
            now[0] += delay
            return key

        terminal = SimpleNamespace(write=lambda data: None, size=lambda: (112, 45), read=read)
        with patch('omh.tui.antigravity_view.KeyDecoder', return_value=KeyDecoder(lambda: now[0])):
            self.assertIs(choose_bridge(terminal, self.view.link, '/usr/bin/agy'), False)
        self.assertFalse(keys)

    def test_hermes_stays_with_the_old_paste_through_the_first_paint_and_timeout(self):
        link = self.view.link
        link.workflow = '/agents run tests'
        now = [1.0]
        app, client = make_app(clock=lambda: now[0], environ={'OMH_HOME': str(link.paths.omh_home),
                                                              'HERMES_HOME': str(link.paths.hermes_home)})
        app.stored_id, app.session_cwd = 'owner', str(self.root)
        with patch.object(app.terminal, 'read', side_effect=[b'\x1b[200~', b'', b'', b'']):
            app._agent_left('Returned', link)
            app._render()
            now[0] += PASTE_SETTLE_SECONDS + 0.01
            app._take_input(b'')
            app._render()
            app._take_input(b'\x1b[13u\x1b[201~')
            app._render()
            self.assertFalse(client.named('slash.exec') or client.named('prompt.submit'))
            self.assertEqual(app.composer.text, link.workflow)
            app._take_input(b'\x1b[13u')
            self.assertEqual(client.named('slash.exec'), [{'command': 'ulw-work run tests', 'session_id': app.sid}])

    def test_hermes_keeps_an_open_paste_out_of_the_agent_offer(self):
        link = self.view.link
        app, client = make_app(environ={'OMH_HOME': str(link.paths.omh_home), 'HERMES_HOME': str(link.paths.hermes_home)})
        app.stored_id, app.session_cwd = 'owner', str(self.root)
        with (patch.object(app.terminal, 'read', return_value=b''),
              patch.object(antigravity, 'visit', return_value=False) as visit):
            app._take_input(b'/antigravity\x1b[13u\x1b[200~')
            visit.assert_not_called()
            app._take_input(b'y\x1b[201~')
            app._render()
            self.assertIsNone(app.exit_code)
            self.assertEqual(app.composer.text, '')
            self.assertFalse(client.named('prompt.submit'))
            app._take_input(b'/antigravity\x1b[13u')
            visit.assert_called_once()

    def test_workflow_needs_enter_after_hermes_paints_even_on_separate_reads(self):
        for launch in (False, True):
            with self.subTest(launch=launch):
                link = self.view.link
                app, client = make_app(environ={'OMH_HOME': str(link.paths.omh_home),
                                                'HERMES_HOME': str(link.paths.hermes_home)})
                app.stored_id, app.session_cwd = 'owner', str(self.root)
                queued = []

                def transfer(_terminal, pair):
                    pair.workflow = '/agents run tests'
                    queued.extend([b'\r', b'\x1b[200~', b'\r\x1b[201~'])
                    return True

                def read(*_):
                    return queued.pop(0) if queued else b''

                with patch.object(app.terminal, 'read', read), patch.object(antigravity, 'visit', transfer):
                    if launch:
                        transfer(app.terminal, link)
                        app._agent_left('Switched to Hermes', link)
                    else:
                        app._take_input(b'/antigravity\x1b[13u')
                    app._render()
                    while queued:
                        app._take_input(read())
                    self.assertEqual(app.composer.text, '/agents run tests')
                    self.assertFalse(client.named('slash.exec') or client.named('prompt.submit'))
                    app._take_input(b'\x1b[13u')
                    # Hermes expands a task-bearing /agents only on submission.
                    self.assertEqual(client.named('slash.exec'), [{'command': 'ulw-work run tests', 'session_id': app.sid}])
                    self.assertFalse(client.named('prompt.submit'))

    def test_paste_started_during_the_launch_query_cannot_submit_a_workflow(self):
        link = self.view.link
        link.hermes, link.workflow = 'owner', '/agents run tests'
        marker = self.root / 'session'
        for split in (False, True):
            with self.subTest(split=split):
                link.stage(marker)
                now = [1.0]
                app, client = make_app(clock=lambda: now[0], environ={
                    'OMH_HOME': str(link.paths.omh_home), 'HERMES_HOME': str(link.paths.hermes_home),
                    SESSION_FILE_ENV: str(marker),
                })
                app.stored_id, app.session_cwd = link.hermes, str(self.root)
                app.agent_arrived = app._receive_agent_handoff()
                self.assertTrue(app.agent_arrived)
                self.assertEqual(app.composer.text, link.workflow)
                app.terminal.typed_during_query = b'\x1b[200~' if split else b'\x1b[200~\r\x1b[201~'

                def reads():
                    # The first paint sees no queued bytes. The paste stalls before its tail arrives.
                    now[0] += PASTE_SETTLE_SECONDS + 0.01
                    yield b''
                    if split:
                        yield b'\r'
                        yield b'\x1b[201~'
                    self.assertFalse(client.named('slash.exec') or client.named('prompt.submit'))
                    self.assertEqual(app.composer.text, link.workflow)
                    yield b'\x1b[13u'  # a fresh Enter after the marker
                    raise EOFError

                keys = reads()

                def read(timeout, wake=None):
                    return next(keys) if timeout else b''

                with patch.object(app.terminal, 'read', read):
                    _, typed, row = app.terminal.query_background()
                    app.clear_launch_screen(row)
                    self.assertEqual(app.run(typed), 0)
                self.assertEqual(client.named('slash.exec'), [{'command': 'ulw-work run tests', 'session_id': app.sid}])
                self.assertFalse(client.named('prompt.submit'))

    def test_workflow_draft_roundtrips_once_and_cannot_replace_a_hermes_draft(self):
        link = self.view.link
        link.hermes, link.workflow = 'owner', '/agents trace this'
        marker = self.root / 'session'
        link.stage(marker)
        arrived = agent_switch.arrival(marker, link.paths, self.root, 'owner')
        self.assertIsNone(agent_switch.arrival(marker, link.paths, self.root, 'owner'))
        app, client = make_app(environ={'OMH_HOME': str(link.paths.omh_home), 'HERMES_HOME': str(link.paths.hermes_home)})
        app.stored_id, app.session_cwd = 'owner', str(self.root)
        app._agent_left('Returned', arrived)
        self.assertEqual(app.composer.text, link.workflow)
        link.workflow = '/kanban'
        app._agent_left('Returned', link)
        self.assertEqual(app.composer.text, '/agents trace this')
        self.assertFalse(client.named('prompt.submit') or client.named('slash.exec'))

    def test_refuse_foreign_or_hidden_workflow_and_keep_queue(self):
        link = self.view.link
        for command in ('/exit', '/agents', '/agents   ', '/agents go\n/exit', '/persistent start do it', '/agents \x1b[0m'):
            link.workflow = command
            marker = self.root / 'session'
            link.stage(marker)
            arrived = agent_switch.arrival(marker, link.paths, self.root, 'owner')
            self.assertFalse(arrived and arrived.workflow)
        self.view.queue = ['still waiting']
        self.enter('/agents build release')
        self.assertIsNone(self.view.menu)
        self.assertFalse(self.view.done)
        self.assertIn('queue', rendered(self.chat.transcript))

    def test_lifecycle_bell_requires_opt_in_and_only_observed_events_ring(self):
        bells = []
        self.view.write = bells.append
        self.enter('silent')
        self.reply(stopReason='end_turn')
        self.assertFalse(bells)
        self.enter('/hooks bell')
        self.enter('audible')
        self.reply(stopReason='end_turn')
        self.assertEqual(bells, ['\a'])
        self.enter('/hooks off')
        self.enter('again')
        self.reply(stopReason='cancelled')
        self.assertEqual(bells, ['\a'])
        self.assertEqual(self.prompts(), ['silent', 'audible', 'again'])
