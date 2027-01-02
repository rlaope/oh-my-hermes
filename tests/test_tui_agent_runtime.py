"""Common controls must reach the owning terminal, not the other agent's prompt."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from omh.tui import antigravity
from omh.tui.agent_preferences import load_preferences
from omh.tui.agent_switch import Link
from omh.tui.antigravity_session import Session
from omh.tui.antigravity_view import View
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, LEFT, UP, Key, Paste
from omh.tui.transcript import TurnSummaryBlock
from test_tui_antigravity import recording, rendered
from test_tui_antigravity_input import Editor
from test_tui_modes import make_app, submit_text

SWITCH = Key(CHAR, 'g', alt=True)


class AgentRuntimeTests(Editor, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch('omh.tui.agent_preferences.user_home', return_value=self.root))

    def app(self):
        paths = self.view.paths
        app, client = make_app(environ={'OMH_HOME': str(paths.omh_home), 'HERMES_HOME': str(paths.hermes_home)})
        app.stored_id, app.session_cwd = 'owner', str(self.root)
        return app, client

    def screen(self):
        frame = self.view.frame(110, 36)
        return '\n'.join(''.join(span.text for span in row) for row in frame.lines)

    def pair(self):
        link = self.view.link
        link.bind('owner', self.chat.session_id)
        link.sync = True
        self.chat = Session(self.sent.append, link.paths, link.agy, True)
        self.chat.transcript.cwd, self.chat.session_id = str(self.root), link.agy
        self.view = View(self.chat, link.paths, self.view.theme, link=link)
        self.addCleanup(self.view.close_sync)
        return link

    def test_shortcut_roundtrips_independent_drafts_and_carets_without_an_implicit_prompt(self):
        app, client = self.app()
        app._on_input(Paste('Hermes draft'))
        app._on_input(Key(LEFT))
        attempts = []

        def visit(terminal, link):
            self.assertEqual((app.composer.text, app.composer.caret), ('Hermes draft', 11))
            view = View(self.chat, link.paths, self.view.theme, link=link)
            attempts.append(view.composer.text)
            if len(attempts) == 1:
                view.key(Paste('Google draft'))
                view.key(Key(LEFT))
            self.assertEqual((view.composer.text, view.composer.caret), ('Google draft', 11))
            view.key(SWITCH)
            self.assertTrue(link.returning and view.done)
            return True

        with patch.object(antigravity, 'visit', visit):
            app._on_input(SWITCH)
            app._on_input(SWITCH)
        self.assertEqual(attempts, ['', 'Google draft'])
        self.assertEqual((app.composer.text, app.composer.caret), ('Hermes draft', 11))
        self.assertFalse(self.prompts() or client.named('prompt.submit'))

    def test_shortcut_cannot_cross_a_different_session_or_leave_queued_work(self):
        link = self.view.link
        link.hermes = 'owner'
        self.view.key(Paste('only here'))
        self.view.queue.append('queued')
        self.view.key(SWITCH)
        self.assertFalse(self.view.done)
        self.view.queue.clear()
        self.view.key(SWITCH)
        self.assertTrue(self.view.done)
        other = Link(link.paths, self.root, 'other', drafts=link.drafts)
        self.assertFalse(View(self.chat, link.paths, self.view.theme, link=other).composer.text)
        self.assertEqual(View(self.chat, link.paths, self.view.theme, link=link).composer.text, 'only here')
        self.assertFalse(link.drafts, 'the open editor must own the draft, not share it with a future visit')
        self.assertFalse(link.index.exists())

    def test_switch_keeps_the_draft_behind_an_empty_history_entry(self):
        link = self.view.link
        link.hermes = 'owner'
        (self.root / 'note.txt').write_text('attached snapshot')
        self.enter('/file note.txt')
        self.view.key(Paste('waiting'))
        self.view.key(Key(UP))
        self.view.key(Key(CHAR, 'u', ctrl=True))
        self.assertFalse(self.view.composer.text)
        self.assertIsNotNone(self.view.composer.history_index)
        self.view.key(SWITCH)
        self.assertTrue(self.view.done)
        view = View(self.chat, link.paths, self.view.theme, link=link)
        view.key(Key(DOWN))
        self.assertIn('waiting', view.composer.text)
        self.assertEqual(len(view.composer.images), 1)
        self.assertFalse(self.prompts())

    def test_occupied_hermes_editor_leaves_the_workflow_editable_in_antigravity(self):
        app, client = self.app()
        app._on_input(Paste('Hermes draft'))
        command = '/agents review changes'

        def visit(terminal, link):
            self.view = View(self.chat, link.paths, self.view.theme, link=link)
            self.enter(command)
            if self.view.menu:
                self.view.key(Key(DOWN))
                self.screen()
                self.view.key(Key(ENTER))
            if self.view.done:
                app._agent_left('Back in Hermes', link)
                self.view = View(self.chat, link.paths, self.view.theme, link=link)
            self.assertEqual(self.view.composer.expanded(), command)
            return False

        with patch.object(antigravity, 'visit', visit):
            app._on_input(SWITCH)
        self.assertEqual(app.composer.text, 'Hermes draft')
        self.assertFalse(self.prompts() or client.named('prompt.submit'))

    def test_disconnect_leave_never_offers_the_incoming_quote_as_antigravity(self):
        for key in (Key(ENTER), Key(ESCAPE)):
            with self.subTest(key=key):
                app, client = self.app()
                link = Link(self.view.paths, self.root, 'owner', context='from Hermes only')
                view = View(self.chat, link.paths, self.view.theme, link=link)
                view.disconnected()
                view.frame(100, 32)
                view.key(key)
                self.assertTrue(view.done)
                app._agent_left('Back in Hermes', link)
                submit_text(app, '/antigravity context')
                self.assertFalse(app.agent_context or app.composer.text or client.named('prompt.submit'))

    def test_hook_progress_is_visible_only_while_the_grant_is_live(self):
        link = self.pair()
        link.hooks = True
        self.view.sync.open()
        with patch('omh.tui.antigravity_hooks.hook_progress', return_value={
                'last_event': 'Stop', 'stops': 2, 'post_invocations': 3, 'stop_reason': 'USER_CANCELED', 'revision': 1
        }) as progress:
            self.enter('/hooks')
            self.assertIn('USER_CANCELED', self.screen())
            self.view.key(Key(ESCAPE))
            self.enter('/sync off')
            self.enter('/hooks')
            self.assertNotIn('USER_CANCELED', self.screen())
            progress.assert_called_once()

    def test_preferences_are_opt_in_per_runtime_and_apply_only_an_exact_native_setting(self):
        paths = self.view.paths
        self.enter('/timestamps on')
        self.enter('/wallpaper on')
        self.enter('/hud compact')
        self.assertEqual(load_preferences(paths, 'antigravity'), {})
        self.enter('/defaults save')
        self.enter('/defaults agent antigravity')
        saved = load_preferences(paths, 'antigravity')
        self.assertEqual(saved['hud'], 'compact')
        self.assertEqual(saved['timestamps'], 'on')
        self.assertEqual(saved['wallpaper'], 'on')
        self.assertEqual(saved['model'], self.chat.selected['model'])
        self.assertNotIn('mode', saved)
        self.assertEqual(load_preferences(paths, 'hermes'), {'default_agent': 'antigravity'})
        self.enter('/defaults clear')
        self.assertEqual(load_preferences(paths, 'antigravity'), {'default_agent': 'antigravity'})
        self.assertEqual(len(self.sent), 2)

    def test_saved_display_loads_but_model_change_waits_for_explicit_apply(self):
        from omh.tui.agent_preferences import save_preferences

        model = next(m for m in self.chat.choices['model'] if m != self.chat.selected['model'])
        paths = self.view.paths
        save_preferences(paths, 'antigravity', {'model': model, 'timestamps': 'on', 'hud': 'compact'})
        self.view = View(self.chat, paths, self.view.theme, link=self.view.link)
        self.assertEqual(self.view.hud, 'compact')
        self.assertEqual(len(self.sent), 2)
        self.enter('/defaults apply model')
        self.assertEqual(self.sent[-1]['method'], 'session/set_config_option')
        self.assertEqual(self.sent[-1]['params']['value'], model)
        self.reply(**recording('1-plain')[1]['result'])
        self.enter('check')
        self.reply(stopReason='end_turn')
        summaries = [b for b in self.chat.transcript.blocks if isinstance(b, TurnSummaryBlock)]
        self.assertEqual(len(summaries), 1)
        self.assertTrue(summaries[0].clock)

    def test_hermes_routes_shared_controls_locally_and_uses_its_native_model_handler(self):
        app, client = self.app()
        app.model = 'model-a'
        for cmd in ('/defaults save', '/workspace', '/sync status'):
            submit_text(app, cmd)
        self.assertEqual(load_preferences(self.view.paths, 'hermes').get('model'), 'model-a')
        self.assertIn('Sync off', rendered(app.transcript))
        with patch.object(app, '_switch_model') as switch:
            submit_text(app, '/defaults apply model')
            switch.assert_called_once_with('model-a')
        self.assertFalse(client.named('prompt.submit') or client.named('slash.exec'))

    def test_default_effort_does_not_prevent_saving_the_hermes_model(self):
        app, client = self.app()
        app.model, app.effort = 'model-a', 'default'
        submit_text(app, '/defaults save')
        self.assertEqual(load_preferences(self.view.paths, 'hermes'), {'model': 'model-a'})
        self.assertFalse(client.named('slash.exec'))

    def test_workspace_inspection_does_not_disarm_a_persistent_objective(self):
        link = self.pair()
        app, client = self.app()
        app._agent_left('Back', link)
        self.addCleanup(app._close_agent_sync)
        submit_text(app, '/persistent start')
        self.assertEqual(app.persistent.state, 'armed')
        for page in ('persistent', 'live', 'agents'):
            submit_text(app, '/workspace ' + page)
            self.assertEqual(app.persistent.state, 'armed', page)
        submit_text(app, '/help')
        self.assertEqual(app.persistent.state, 'paused')
        self.assertFalse(client.named('prompt.submit'))

    def test_live_reader_keeps_an_idle_wal_database_unchanged(self):
        from contextlib import closing
        import sqlite3

        link = self.pair()
        self.view.sync.open()
        home = link.paths.hermes_home
        home.mkdir(exist_ok=True)
        with closing(sqlite3.connect(home / 'state.db')) as db, db:
            self.assertEqual(db.execute('pragma journal_mode=WAL').fetchone()[0], 'wal')
            db.execute('create table sessions (id text, source text, cwd text)')
            db.execute('insert into sessions values (?,?,?)', ('owner', 'cli', str(self.root)))
        before = set(home.iterdir())
        reader = self.view.runtime.reader(self.view.sync, 'persistent')
        self.assertIn('Persistent', reader()[0])
        self.assertEqual(set(home.iterdir()), before)

    def test_first_foreground_live_command_leaves_idle_history_unchanged(self):
        from contextlib import closing
        import sqlite3

        link = self.pair()
        home = link.paths.hermes_home
        home.mkdir(exist_ok=True)
        path = home / 'state.db'
        with closing(sqlite3.connect(path)) as db, db:
            self.assertEqual(db.execute('pragma journal_mode=WAL').fetchone()[0], 'wal')
            db.execute('create table sessions (id text, source text, cwd text)')
            db.execute('insert into sessions values (?,?,?)', ('owner', 'cli', str(self.root)))
        before = path.read_bytes()
        self.assertEqual(set(home.iterdir()), {path})
        self.assertIsNone(self.view.sync.board)
        with patch.object(self.view.browser, 'live') as live:
            self.enter('/dag live runs')
            live.assert_called_once()
            self.assertIn('DAG · saved session runs', '\n'.join(live.call_args.args[1]()))
        self.assertFalse(self.prompts())
        self.assertEqual(set(home.iterdir()), {path})
        self.assertEqual(path.read_bytes(), before)

    def test_paused_pair_is_not_advertised_as_active_on_either_side(self):
        link = self.pair()
        self.view.sync.open()
        self.view.sync.pause()
        app, client = self.app()
        app._agent_left('Back', link)
        self.addCleanup(app._close_agent_sync)
        self.enter('/status')
        with self.subTest(owner='Hermes'):
            self.assertIn('Sync paused', rendered(app.transcript))
            self.assertNotIn('Sync active', rendered(app.transcript))
        with self.subTest(owner='Antigravity'):
            self.assertIn('sync paused', rendered(self.chat.transcript))
        self.assertFalse(client.named('prompt.submit') or self.prompts())

    def test_sync_pause_and_off_retire_a_busy_turn_before_completion(self):
        for command in ('pause', 'off', 'pause ', 'off '):
            with self.subTest(command=command):
                self.sent.clear()
                link = self.pair()
                sync = self.view.sync
                sync.open()
                if sync.paused:
                    sync.resume()
                self.enter('working')
                self.assertEqual(sync.request, 'working')
                first, = self.prompts()
                self.assertTrue(first.startswith('OMH handoff from hermes'))
                self.assertTrue(first.endswith('End of quoted context. My request: working'))
                self.enter('/queue later')
                self.enter('/sync ' + command)
                self.assertFalse(sync.request or sync.board)
                self.assertEqual(link.sync, command.strip() == 'pause')
                with patch.object(sync, '_save') as save:
                    self.reply(stopReason='end_turn')
                    save.assert_not_called()
                self.assertEqual(self.prompts(), [first, 'later'])

    def test_sync_pause_preview_off_and_todo_updates_are_local_and_revision_bound(self):
        link = self.pair()
        self.enter('/sync status')
        self.assertIn('Sync active', self.screen())
        self.view.key(Key(ESCAPE))
        board = self.view.sync.current()
        revision = board.call('omh_task_list', {})['revision']
        self.enter(f'/todos add {revision} Inspect output')
        self.assertIn('Inspect output', self.screen())
        self.view.key(Key(ESCAPE))
        self.enter(f'/todos add {revision} Should fail')
        self.assertIn('refused', self.screen())
        self.view.key(Key(ESCAPE))
        for command, marker in (('preview', 'nothing sent'), ('pause', 'paused'), ('resume', 'resumed'),
                                ('refresh', 'refreshed'), ('off', 'Sync off')):
            self.enter('/sync ' + command)
            self.assertIn(marker, self.screen())
            self.view.key(Key(ESCAPE))
        self.assertFalse(self.view.sync or link.sync or self.chat.on_complete)
        self.assertFalse(self.prompts())

    def test_live_pages_recheck_the_visit_instead_of_using_a_saved_pair(self):
        link = self.pair()
        with patch.object(self.view.browser, 'live') as live, patch('omh.tui.agent_observe.observe', return_value=['fresh']) as observe:
            for page in ('agents', 'dag', 'persistent', 'kanban', 'places', 'signals', 'inbox', 'artifacts', 'bots', 'workspace'):
                self.enter('/' + page + (' live' if page in ('kanban', 'workspace') else ''))
                self.assertTrue(live.called, page)
                reader = live.call_args.args[1]
                self.assertEqual(reader(), ['fresh'])
                observe.assert_called_with(link, page, '')
                live.reset_mock()
            observe.reset_mock()
            self.view.close_sync()
            self.assertNotIn('fresh', reader())
            observe.assert_not_called()
        self.assertFalse(self.prompts() or self.view.done)

    def test_skills_refresh_lists_only_names_and_hook_status_installs_nothing(self):
        path = self.root / '.agents/skills/manual'
        with patch.dict(os.environ, HOME=str(self.root)):
            self.enter('/skills')
            self.assertIn('OMH', self.screen())
            self.view.key(Key(ESCAPE))
            path.mkdir(parents=True)
            (path / 'SKILL.md').write_text('NOT A COMMAND')
            self.enter('/skills refresh')
            self.assertIn('manual', self.screen())
            self.assertNotIn('NOT A COMMAND', self.screen())
            self.view.key(Key(ESCAPE))
            self.enter('/hooks')
            self.assertIn('workspace:', self.screen())
            self.assertFalse((self.root / '.gemini').exists())
            self.assertFalse(self.prompts())

    def test_persistent_controls_require_a_reviewed_inline_handoff(self):
        self.enter('/persistent pause')
        self.assertIn('Keep editing here', self.screen())
        self.view.key(Key(DOWN))
        self.assertIn('Stage in Hermes: /persistent pause', self.screen())
        self.view.key(Key(ENTER))
        self.assertEqual(self.view.link.workflow, '/persistent pause')
        self.assertFalse(self.prompts())

    def test_wallpaper_respects_terminal_opt_out_and_small_frames(self):
        self.view.link.look = 'aurora'
        with patch.dict(os.environ, {'COLORTERM': 'truecolor'}, clear=True):
            self.enter('/wallpaper on')
            self.assertTrue(self.view.ambient(120, 44))
            self.assertFalse(self.view.ambient(4, 2))
            for setting, value in (('NO_COLOR', '1'), ('OMH_TUI_WALLPAPER', '0'), ('COLORTERM', '')):
                with patch.dict(os.environ, {setting: value}):
                    self.assertIsNone(self.view.ambient(120, 44))
            self.enter('/wallpaper off')
            self.assertIsNone(self.view.ambient(120, 44))
        self.assertFalse(self.prompts())

    def test_named_workspace_omits_personal_skills_and_hook_inspections(self):
        personal = self.root / '.gemini/config/skills/private-guide'
        personal.mkdir(parents=True)
        (personal / 'SKILL.md').write_text('not a command')
        with (patch.dict(os.environ, HOME=str(self.root)),
              patch('omh.tui.antigravity_hooks.inspect_hooks', return_value=['checked']) as inspect):
            for account in ('main', 'work'):
                link = Link(self.view.paths, self.root, account=account)
                self.view = View(self.chat, link.paths, self.view.theme, link=link)
                self.enter('/workspace skills private-guide')
                self.assertEqual('private-guide' in self.screen(), account == 'main')
                self.view.key(Key(ESCAPE))
                self.enter('/workspace hooks')
                inspect.assert_called_with(self.root, personal=account == 'main')
                self.view.key(Key(ESCAPE))
        self.assertFalse(self.prompts())
