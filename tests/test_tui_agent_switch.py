"""Agent switching transfers only a reviewable draft, never an executable history."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from omh.paths import OmhPaths
from omh.tui import agent_switch as switch
from omh.tui.antigravity_session import AgentError, Session
from omh.tui.antigravity_view import View
from omh.tui.keys import ENTER, Key, Paste
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import Transcript
from test_tui_antigravity import recording, rendered


class Tty(io.StringIO):
    def isatty(self):
        return True


@contextlib.contextmanager
def on_a_terminal():
    from omh.commands import bare_launch

    with (patch.object(bare_launch, 'stdin_is_tty', return_value=True), patch('shutil.which', return_value='/bin/hermes'),
          contextlib.redirect_stdout(Tty()), contextlib.redirect_stderr(io.StringIO()) as err):
        yield err


class SwitchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.paths = OmhPaths(self.root / 'omh', self.root / 'hermes')
        self.cwd = self.root / 'project'
        self.cwd.mkdir()
        self.home = self.paths.hermes_home

    def store(self, home, sid='regular-1', cwd=''):
        home.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(home / 'state.db')
        with db:
            db.executescript('''
                CREATE TABLE sessions(id TEXT, source TEXT, hidden INTEGER, cwd TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT,
                    display_kind TEXT, display_metadata TEXT, active INTEGER DEFAULT 1, _compressed_summary INTEGER);
            ''')
            db.execute('INSERT INTO sessions VALUES (?, "cli", 0, ?)', (sid, str(cwd)))
            db.executemany('INSERT INTO messages(session_id,role,content,display_kind,display_metadata) '
                           'VALUES (?,?,?,?,?)', [(sid, *row) for row in [
                               ('user', 'Keep that edit', None, None), ('tool', 'raw-output', None, None),
                               ('system', 'system-prompt', None, None), ('assistant', 'private', 'hidden', None),
                               ('user', 'internal', None, '{"model_only":true}'),
                               ('assistant', 'Reviewed the diff', None, None),
                           ]])
        db.close()

    def test_exact_hermes_resume_creates_then_reuses_the_matching_agent_pair(self):
        self.store(self.home)
        before = (self.home / 'state.db').read_bytes()
        link = switch.resolve(self.paths, self.cwd, 'regular-1')
        self.assertEqual((link.hermes, link.agy), ('regular-1', None))
        self.assertIn('Keep that edit', link.context)
        self.assertIn('Reviewed the diff', link.context)
        for value in ('raw-output', 'system-prompt', 'internal', 'private'):
            self.assertNotIn(value, link.context)
        link.bind('regular-1', 'google-2')
        self.assertEqual(switch.resolve(self.paths, self.cwd, 'regular-1').agy, 'google-2')
        self.assertEqual(switch.resolve(self.paths, self.cwd, 'google-2').hermes, 'regular-1')
        self.assertIsNone(switch.resolve(self.paths, self.root, 'regular-1').agy)
        self.assertIsNone(switch.resolve(self.paths, self.cwd, 'regular').hermes)
        self.assertEqual(before, (self.home / 'state.db').read_bytes())
        for path in self.paths.omh_home.rglob('*.json'):
            self.assertNotIn('Keep that edit', path.read_text())
        with self.assertRaises(AgentError):
            link.bind('other', 'google-2')
        self.assertEqual(switch.resolve(self.paths, self.cwd, 'regular-1').agy, 'google-2')

    def sql(self, statement):
        db = sqlite3.connect(self.home / 'state.db')
        with db:
            db.execute(statement)
        db.close()

    def test_hermes_id_opens_its_own_folder_from_anywhere(self):
        self.store(self.home, cwd=self.cwd)
        inside = switch.for_hermes(self.paths, self.cwd, 'regular-1', Transcript())
        inside.bind('regular-1', 'google-2')
        link = switch.resolve(self.paths, self.root, 'regular-1')
        self.assertEqual((link.cwd, link.agy), (self.cwd, 'google-2'))
        self.assertEqual(link.scope, inside.scope)
        self.sql("UPDATE sessions SET cwd='/no/such/folder'")
        self.assertEqual(switch.resolve(self.paths, self.root, 'regular-1').cwd, self.root)

    def test_a_deleted_or_never_used_hermes_chat_does_not_strand_the_agy_one(self):
        self.store(self.home)
        link = switch.resolve(self.paths, self.cwd, 'regular-1')
        link.bind('regular-1', 'google-2')
        self.assertEqual(switch.resolve(self.paths, self.cwd, 'agy:google-2').hermes, 'regular-1')
        with self.assertRaises(AgentError):
            switch.Link(self.paths, self.cwd).bind('another', 'google-2')
        self.sql('DELETE FROM messages')
        for resume in ('google-2', 'agy:google-2'):
            again = switch.resolve(self.paths, self.cwd, resume)
            self.assertEqual((again.hermes, again.agy), (None, 'google-2'))
        with self.assertRaisesRegex(AgentError, '-p NAME'):
            switch.resolve(self.paths, self.cwd, 'hermes:regular-1')
        again.bind('new-h', 'google-2')
        self.assertEqual(again.pairs(), {'new-h': 'google-2'})

    def test_a_chat_compressed_under_a_new_id_keeps_its_link_and_newest_context(self):
        self.store(self.home)
        switch.resolve(self.paths, self.cwd, 'regular-1').bind('regular-1', 'google-1')
        for column in ('parent_session_id TEXT', 'model_config TEXT', 'ended_at REAL', 'end_reason TEXT'):
            self.sql(f'ALTER TABLE sessions ADD COLUMN {column}')
        self.sql("UPDATE sessions SET ended_at=1, end_reason='compression'")
        self.sql("INSERT INTO sessions(id, source, parent_session_id) VALUES ('regular-2', 'cli', 'regular-1')")
        self.sql("INSERT INTO messages(session_id, role, content) VALUES ('regular-2', 'user', 'After compression')")
        for resume in ('regular-1', 'regular-2', 'google-1'):
            link = switch.resolve(self.paths, self.cwd, resume)
            self.assertEqual((resume, link.hermes, link.agy), (resume, 'regular-2', 'google-1'))
        context = switch.resolve(self.paths, self.cwd, 'regular-1').context
        self.assertIn('After compression', context)
        self.assertNotIn('Keep that edit', context)
        live = switch.for_hermes(self.paths, self.cwd, 'regular-2', Transcript())
        self.assertEqual(live.agy, 'google-1')
        from omh.tui.antigravity import visit

        live.reopen_current('google-1', fast=True)
        live.sync = True
        with patch('omh.tui.antigravity._visit', side_effect=[True, True]):
            self.assertTrue(visit(None, live))
        self.assertEqual((live.hermes, live.agy), ('regular-2', 'google-1'))
        self.assertFalse(live.detached or live.sync)
        self.assertEqual(live.pairs(), {'regular-1': 'google-1'})
        live.swap()
        live.bind('regular-2', 'google-2')
        self.assertEqual(switch.resolve(self.paths, self.cwd, 'regular-1').agy, 'google-2')
        self.assertIsNone(switch.resolve(self.paths, self.cwd, 'google-1').hermes)

    @unittest.skipUnless(os.name == 'posix', 'needs symbolic links')
    def test_a_hermes_home_behind_a_symbolic_link_opens_the_same_chat(self):
        self.store(self.home)
        linked = self.root / 'linked'
        linked.symlink_to(self.home, target_is_directory=True)
        link = switch.resolve(OmhPaths(self.paths.omh_home, linked), self.cwd, 'regular-1')
        link.bind('regular-1', 'google-2')
        self.assertEqual(switch.resolve(self.paths, self.cwd, 'google-2').hermes, 'regular-1')

    def test_a_new_agy_chat_replaces_the_pair_only_by_choice_and_once_it_opens(self):
        self.store(self.home)
        switch.resolve(self.paths, self.cwd, 'regular-1').bind('regular-1', 'google-2')
        with self.assertRaises(AgentError):
            switch.Link(self.paths, self.cwd).bind('regular-1', 'google-3')
        link = switch.resolve(self.paths, self.cwd, 'regular-1')
        link.swap()
        self.assertEqual((link.agy, link.replaces), (None, 'google-2'))
        link.swap()
        self.assertEqual((link.agy, link.replaces), ('google-2', None))
        link.swap()
        self.assertEqual(link.pairs(), {'regular-1': 'google-2'})
        link.bind('regular-1', 'google-3')
        self.assertEqual(switch.resolve(self.paths, self.cwd, 'regular-1').agy, 'google-3')

    def test_a_full_index_drops_its_oldest_link_instead_of_refusing(self):
        link = switch.Link(self.paths, self.cwd)
        with patch.object(switch, '_MAX_LINKS', 2):
            for name in 'abc':
                switch.Link(self.paths, self.cwd).bind(f'h-{name}', f'g-{name}')
            self.assertEqual(link.pairs(), {'h-b': 'g-b', 'h-c': 'g-c'})

    def test_the_way_back_names_the_chat_that_finds_the_other_one(self):
        link = switch.Link(self.paths, self.cwd, 'regular-1', 'google-2', shell=('omh', '--hermes-home', '/a b', '--antigravity'))
        self.assertEqual(link.way_back, "omh --hermes-home '/a b' --antigravity --resume regular-1")
        link.hermes = None
        self.assertTrue(link.way_back.endswith('--resume google-2'))
        link.shell = ()
        self.assertEqual(link.way_back, '/antigravity in this Hermes chat')

    def test_does_not_guess_a_profile_or_forward_hidden_and_unknown_hermes_ids(self):
        self.store(self.home)
        own = self.home / 'profiles/omh-tui'
        self.store(own)
        with self.assertRaises(AgentError):
            switch.resolve(self.paths, self.cwd, 'regular-1', other=own)
        for value in ('hermes:absent', 'hermes:../outside', 'agy:bad/id'):
            with self.subTest(value=value), self.assertRaises(AgentError):
                switch.resolve(self.paths, self.cwd, value)
        self.assertEqual(switch.resolve(self.paths, self.cwd, 'agy:regular-1').agy, 'regular-1')
        conn = sqlite3.connect(self.home / 'state.db')
        with conn:
            conn.execute('UPDATE sessions SET hidden=1')
        conn.close()
        with self.assertRaises(AgentError):
            switch.resolve(self.paths, self.cwd, 'regular-1')

    def test_the_documented_limits_are_the_real_ones(self):
        docs = Path(__file__).resolve().parents[1] / 'docs'
        boundary, guide = (' '.join((docs / name).read_text(encoding='utf-8').split())
                           for name in ('OMH-TUI-BOUNDARY.md', 'INSTALLATION.md'))
        self.assertIn(f'at most {switch._MAX_LINKS} per file', boundary)
        for text in (boundary, guide):
            self.assertIn(f'at most {switch.MAX_CONTEXT:,} characters', text)

    def test_visible_text_is_bounded_and_prior_handoffs_do_not_nest(self):
        history = Transcript()
        history.add_user('old' * 7000)
        history.add_notice('not a chat message')
        history.add_assistant('Fix the regression\x1b[2J\u202e\n!do not run')
        text = switch.from_transcript(history, 'Hermes')
        self.assertIn('Fix the regression', text)
        self.assertNotIn('not a chat message', text)
        self.assertNotIn('\x1b', text)
        self.assertNotIn('\u202e', text)
        self.assertLessEqual(len(text), switch.MAX_CONTEXT)
        self.assertFalse(any(line.startswith(('!', '/')) for line in text.splitlines()))
        other = Transcript()
        other.add_user(text + 'Only explain this change')
        other.add_assistant('All done')
        reply = switch.from_transcript(other, 'Antigravity')
        self.assertNotIn('Fix the regression', reply)
        self.assertIn('Only explain this change', reply)
        self.assertIn('All done', reply)

    def test_switch_and_draft_are_local_never_an_implicit_prompt(self):
        self.store(self.home)
        link = switch.resolve(self.paths, self.cwd, 'regular-1')
        sent = []
        chat = Session(sent.append, self.paths, None, False)
        view = View(chat, self.paths, DEFAULT_THEME, link=link)
        chat.start()
        for frame in recording('1-plain')[:2]:
            chat.receive(frame)
        for name in ('/hermes fix this', '/hermes context'):
            view.key(Paste(name))
            view.key(Key(ENTER))
        self.assertEqual(len(sent), 2)
        self.assertIn('Keep that edit', view.composer.text)
        self.assertEqual(link.pairs(), {})  # agy may not keep a chat nothing was said in
        view.key(Key(ENTER))
        self.assertEqual(sent[-1]['method'], 'session/prompt')
        self.assertEqual(link.pairs(), {'regular-1': chat.session_id})
        for frame in recording('1-plain')[2:]:
            chat.receive(frame)
        view.key(Paste('/hermes'))
        view.key(Key(ENTER))
        self.assertTrue(view.done)
        self.assertTrue(link.returning)
        self.assertIn('pineapple', link.context)
        self.assertNotIn('Keep that edit', link.context)
        self.assertEqual(len(sent), 3)

    def test_a_link_that_cannot_be_saved_never_costs_the_message(self):
        self.store(self.home)
        link = switch.resolve(self.paths, self.cwd, 'regular-1')
        link.index.parent.mkdir(parents=True)
        link.index.write_text('not json')
        sent = []
        chat = Session(sent.append, self.paths, None, False)
        view = View(chat, self.paths, DEFAULT_THEME, link=link)
        chat.start()
        for frame in recording('1-plain')[:2]:
            chat.receive(frame)
        view.key(Paste('Fix it'))
        view.key(Key(ENTER))
        self.assertEqual(sent[-1]['params']['prompt'], [{'type': 'text', 'text': 'Fix it'}])
        self.assertIsNone(link.agy)
        self.assertEqual(link.index.read_text(), 'not json')
        # The Hermes ID cannot find this chat, so every way back names its own.
        self.assertIn(f'--resume agy:{chat.session_id}', ' '.join(rendered(chat.transcript).split()))
        for shell in ((), ('omh', '--antigravity')):
            link.shell = shell
            self.assertEqual(link.way_back, f'omh --antigravity --resume agy:{chat.session_id}')
        for frame in recording('1-plain')[2:]:
            chat.receive(frame)
        view.key(Paste('/session'))
        view.key(Key(ENTER))
        self.assertNotIn('Linked to Hermes', rendered(chat.transcript))
        self.assertEqual(switch.resolve(self.paths, self.cwd, f'agy:{chat.session_id}').agy, chat.session_id)

    def test_an_unused_agy_chat_is_not_linked_on_the_way_back(self):
        link = switch.Link(self.paths, self.cwd)
        chat = Session([].append, self.paths, None, False)
        view = View(chat, self.paths, DEFAULT_THEME, link=link)
        chat.start()
        for frame in recording('1-plain')[:2]:
            chat.receive(frame)
        view.key(Paste('/hermes'))
        view.key(Key(ENTER))
        self.assertTrue(link.returning)
        self.assertIsNone(link.agy)
        marker = self.root / 'session'
        link.stage(marker)
        arrived = switch.arrival(marker, self.paths, self.cwd, 'new-h')
        self.assertEqual((arrived.hermes, arrived.agy, arrived.pairs()), ('new-h', None, {}))

    def test_private_transition_is_one_shot_and_bound_to_home_directory_and_id(self):
        self.store(self.home)
        link = switch.resolve(self.paths, self.cwd, 'regular-1')
        link.bind('regular-1', 'agy-1')
        link.context = 'review me'
        marker = self.root / 'session'
        link.stage(marker)
        self.assertIsNone(switch.arrival(marker, self.paths, self.cwd, 'wrong'))
        self.assertIsNone(switch.arrival(marker, self.paths, self.cwd, 'regular-1'))
        link.stage(marker)
        self.assertIsNone(switch.arrival(marker, self.paths, self.root, 'regular-1'))
        link.stage(marker)
        arrived = switch.arrival(marker, self.paths, self.cwd, 'regular-1')
        self.assertEqual(arrived.context, 'review me')
        self.assertEqual(arrived.agy, 'agy-1')
        self.assertIsNone(switch.arrival(marker, self.paths, self.cwd, 'regular-1'))

    def test_exact_resume_modes_check_only_available_runtime_homes(self):
        from omh.cli import main
        from omh.tui.own_runtime import tui_home_path

        with patch('omh.tui.antigravity.run', return_value=0) as launch:
            for arg in ('hermes:local-id', 'agy:native-id', 'regular-1'):
                with self.subTest(arg=arg):
                    self.assertEqual(main(['--antigravity', '--resume', arg]), 0)
                    paths, resume = launch.call_args.args
                    self.assertEqual(resume, arg)
                    # The TUI's separate runtime is unavailable on Windows.
                    other = None if os.name == 'nt' else tui_home_path(paths.hermes_home)
                    self.assertEqual(launch.call_args.kwargs['other'], other)
            self.assertEqual(main(['--hermes-home', str(self.home), '--antigravity', '--resume', 'regular-1']), 0)
            self.assertIsNone(launch.call_args.kwargs['other'])

    def test_looks_in_the_home_that_hermes_itself_would_open(self):
        from omh.cli import main

        named = self.home / 'profiles/work'
        named.mkdir(parents=True)
        homes = ['--hermes-home', str(self.home), '--omh-home', str(self.paths.omh_home)]
        with patch('omh.tui.antigravity.run', return_value=0) as launch:
            self.assertEqual(main([*homes, '-p', 'work', '--antigravity', '--resume', 'regular-1']), 0)
            self.assertEqual(launch.call_args.args[0].hermes_home, named)
            self.assertEqual(launch.call_args.kwargs['shell'], (
                'omh', '--omh-home', str(self.paths.omh_home), '--hermes-home', str(self.home), '--profile', 'work',
                '--antigravity'))
            self.assertEqual(main([*homes, '--antigravity']), 0)
            self.assertEqual(launch.call_args.args[0].hermes_home, self.home)
            (self.home / 'active_profile').write_text('work')  # `hermes profile use work`
            self.assertEqual(main([*homes, '--antigravity']), 0)
            self.assertEqual(launch.call_args.args[0].hermes_home, named)

    def test_returning_to_a_profile_chat_asks_hermes_for_that_profile(self):
        from omh.cli import main
        from omh.commands import bare_launch

        named = self.home / 'profiles/work'
        link = switch.Link(OmhPaths(self.paths.omh_home, named), self.cwd, 'regular-1', 'google-2', returning=True)
        with (on_a_terminal(), patch('omh.tui.antigravity.run', return_value=link),
              patch.object(bare_launch, '_run_terminal', return_value=0) as opened):
            self.assertEqual(main(['--hermes-home', str(self.home), '-p', 'work', '--antigravity']), 0)
        args = opened.call_args.args[1]
        self.assertEqual(bare_launch._hermes_passthrough_argv(args, tui=True),
                         ['--profile', 'work', '--tui', '--resume', 'regular-1'])
        self.assertIs(args.tui_handoff, link)
        self.assertIsNone(opened.call_args.kwargs['hermes_home'])

    @unittest.skipIf(os.name == 'nt', 'the terminal has no home of its own on Windows')
    def test_a_chat_of_the_terminals_own_home_goes_back_there_or_nowhere(self):
        from omh.cli import main
        from omh.commands import bare_launch
        from omh.tui.own_runtime import tui_home_path

        own = tui_home_path(self.home)
        self.store(own)  # where plain `omh` keeps its chats
        link = switch.resolve(self.paths, self.cwd, 'regular-1', other=own)
        self.assertEqual(link.paths.hermes_home, own)
        env = {'HERMES_HOME': str(self.home), 'OMH_HOME': str(self.paths.omh_home)}
        for prepared, code in ((own, 0), (None, 1)):
            link.returning = True
            with (self.subTest(prepared=prepared), on_a_terminal() as err, patch.dict('os.environ', env),
                  patch('omh.tui.antigravity.run', return_value=link),
                  patch.object(bare_launch, '_prepared_own_home', return_value=prepared),
                  patch.object(bare_launch, '_run_terminal', return_value=0) as opened):
                self.assertEqual(main(['--antigravity', '--resume', 'regular-1']), code)
                if prepared:
                    self.assertEqual(opened.call_args.kwargs['hermes_home'], own)
                    self.assertEqual(opened.call_args.args[1].tui_resume, 'regular-1')
                else:
                    opened.assert_not_called()
                    self.assertIn('No handoff sent', err.getvalue())

    def test_no_plain_hermes_fallback_or_draft_disclosure_on_failed_return(self):
        from omh.cli import main
        from omh.commands import bare_launch

        self.store(self.home)
        link = switch.resolve(self.paths, self.cwd, 'regular-1')
        link.bind('regular-1', 'native-1')
        link.returning = True
        with (on_a_terminal() as err, patch('omh.tui.antigravity.run', return_value=link),
              patch.object(bare_launch, '_omh_tui_blocker', return_value='no Node'),
              patch.object(bare_launch, '_run_hermes_fallback') as fallback):
            code = main(['--hermes-home', str(self.home), '--omh-home', str(self.paths.omh_home),
                         '--antigravity', '--resume', 'regular-1'])
        self.assertEqual(code, 1)
        self.assertIn('no Node', err.getvalue())
        self.assertNotIn('Keep that edit', err.getvalue())
        fallback.assert_not_called()

    def test_busy_main_refuses_instead_of_deferring_the_switch(self):
        from test_tui_modes import make_app, submit_text

        app, _ = make_app(busy=True)
        with patch('omh.tui.antigravity.visit') as visit:
            submit_text(app, '/antigravity')
            visit.assert_not_called()
        self.assertFalse(app.queued)
        self.assertIn('idle main prompt', rendered(app.transcript))

    def test_switch_inherits_effective_effort_without_inheriting_approvals(self):
        from test_tui_modes import make_app, submit_text

        app, _ = make_app(busy=False)
        app.environ = {**app.environ, 'OMH_HOME': str(self.paths.omh_home), 'HERMES_HOME': str(self.home)}
        app.stored_id, app.session_cwd = 'regular-1', str(self.cwd)
        app._take_session_state({'reasoning_effort': 'ultra', 'reasoning_effort_wire': 'medium', 'yolo': True})
        with patch('omh.tui.antigravity.visit', return_value=False) as visit:
            submit_text(app, '/antigravity')
        sent = []
        chat = Session(sent.append, self.paths, None, False)
        View(chat, self.paths, DEFAULT_THEME, link=visit.call_args.args[1])
        chat.start()
        for frame in recording('1-plain')[:2]:
            chat.receive(frame)
        self.assertEqual(sent[-1]['method'], 'session/set_config_option')
        self.assertEqual(sent[-1]['params'], {'sessionId': chat.session_id, 'configId': 'thought_level', 'value': 'medium'})
        self.assertEqual(chat.selected['thought_level'], 'high')  # not yet confirmed
        self.assertFalse(chat.servers)

    def test_a_sandbox_or_remote_folder_is_refused_before_agy_opens(self):
        from test_tui_modes import make_app, submit_text

        app, _ = make_app(busy=False)
        app.environ = {**app.environ, 'OMH_HOME': str(self.paths.omh_home), 'HERMES_HOME': str(self.home)}
        app.stored_id, app.session_cwd = 'regular-1', '/workspace/only-in-the-sandbox'
        with patch('omh.tui.antigravity.visit') as visit:
            submit_text(app, '/antigravity')
            visit.assert_not_called()
            self.assertIn('not on this machine', ' '.join(rendered(app.transcript).split()))
            app.session_cwd = str(self.cwd)
            submit_text(app, '/antigravity')
            self.assertEqual(visit.call_args.args[1].cwd, self.cwd)

    def test_new_hermes_session_learns_the_reverse_link_only_after_adoption(self):
        link = switch.resolve(self.paths, self.cwd, None)
        link.agy = 'native-2'
        marker = self.root / 'session'
        link.stage(marker)
        arrived = switch.arrival(marker, self.paths, self.cwd, 'new-h')
        self.assertEqual((arrived.hermes, arrived.pairs()), ('new-h', {}))
        self.assertEqual(arrived.pair('new-h', 'native-2'), '')
        self.assertEqual(switch.for_hermes(self.paths, self.cwd, 'new-h', Transcript()).agy, 'native-2')
        self.assertIsNone(switch.for_hermes(self.paths, self.root, 'new-h', Transcript()).agy)
