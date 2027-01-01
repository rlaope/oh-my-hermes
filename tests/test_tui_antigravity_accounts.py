"""Named Antigravity logins are opt-in on every visit, including a resume."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from omh.cli import main
from omh.commands import bare_launch
from omh.paths import OmhPaths
from omh.tui import agent_switch as switch
from omh.tui import antigravity
from omh.tui.antigravity_session import AgentError
from test_tui_antigravity import rendered


@unittest.skipUnless(sys.platform == 'linux', 'Linux account folders')
class AccountTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.paths = OmhPaths(self.home / 'omh', self.home / 'hermes')
        self.cwd = self.home / 'worktree'
        self.cwd.mkdir()
        self.enterContext(patch.dict(os.environ, {'HOME': str(self.home)}))

    def test_only_a_deliberate_choice_reaches_the_named_launch(self):
        with (patch.object(bare_launch, '_launch_hermes_tui', return_value=12) as hermes,
              patch.object(antigravity, 'run', return_value=17) as launch, contextlib.redirect_stderr(io.StringIO())):
            self.assertEqual(main(['--antigravity', '--agy-account', 'work', '--resume', 'hermes:local']), 17)
            self.assertEqual(launch.call_args.kwargs.get('account'), 'work')
            self.assertEqual(launch.call_args.args[1], 'hermes:local')
            for name in ('', 'Main', 'main ', '-x', 'a/b', '..', '.hidden', 'a' * 33, 'work two', 'context', 'accounts'):
                with self.subTest(name=name):
                    self.assertEqual(main(['--antigravity', '--agy-account=' + name]), 2)
            for args in (['--agy-account', 'work'], ['--agy-account', 'work', 'status'],
                         ['--antigravity', '--agy-account', 'work', '--agy-account', 'main']):
                with self.subTest(args=args):
                    self.assertEqual(main(args), 2)
            hermes.assert_not_called()
            launch.assert_called_once()
            self.assertEqual(main(['--antigravity']), 17)
            self.assertEqual(launch.call_args.kwargs.get('account'), 'main')

    def test_the_account_instructions_distinguish_folder_selection_from_sign_in(self):
        docs = Path(__file__).resolve().parents[1] / 'docs'
        for page in ('INSTALLATION.md', 'OMH-TUI-BOUNDARY.md'):
            text = ' '.join((docs / page).read_text(encoding='utf-8').split())
            with self.subTest(page=page):
                for term in ('--agy-account', '/antigravity accounts', '.omh-antigravity', '1.6.5', '1.6.6', 'keyring'):
                    self.assertIn(term, text, f'{term} missing in {page}')

    def test_an_inline_choice_and_its_return_command_are_scoped_to_one_account(self):
        from test_tui_modes import make_app, submit_text

        app, _ = make_app(busy=False)
        app.environ = {**app.environ, 'OMH_HOME': str(self.paths.omh_home), 'HERMES_HOME': str(self.paths.hermes_home)}
        app.stored_id, app.session_cwd = 'regular-1', str(self.cwd)
        with patch.object(antigravity, 'visit', return_value=False) as visit:
            submit_text(app, '/antigravity work')
            visit.assert_called_once()
            link = visit.call_args.args[1]
            self.assertEqual(link.account, 'work')
            self.assertEqual(link.way_back, '/antigravity work in this Hermes chat')
            visit.reset_mock()
            submit_text(app, '/antigravity ../unsafe')
            submit_text(app, '/antigravity accounts')
            visit.assert_not_called()
            self.assertIn('main', rendered(app.transcript))

    def test_alias_is_part_of_the_pair_in_both_directions_and_on_the_way_back(self):
        from test_tui_agent_switch import SwitchTests

        SwitchTests.store(self, self.paths.hermes_home, cwd=self.cwd)
        ordinary = switch.resolve(self.paths, self.cwd, 'regular-1')
        ordinary.bind('regular-1', 'google-main')
        work = switch.resolve(self.paths, self.cwd, 'regular-1', account='work')
        self.assertIsNone(work.agy)
        work.bind('regular-1', 'google-work')
        self.assertEqual(switch.resolve(self.paths, self.home, 'regular-1', account='work').agy, 'google-work')
        self.assertEqual(switch.resolve(self.paths, self.home, 'regular-1').agy, 'google-main')
        self.assertIsNone(switch.resolve(self.paths, self.cwd, 'agy:google-work').hermes)
        reverse = switch.resolve(self.paths, self.cwd, 'agy:google-work', account='work')
        self.assertEqual(reverse.hermes, 'regular-1')
        reverse.shell = ('omh', '--antigravity')
        self.assertEqual(reverse.way_back, 'omh --antigravity --agy-account work --resume regular-1')
        reverse.unlinked = 'google-new'
        self.assertEqual(reverse.way_back, 'omh --antigravity --agy-account work --resume agy:google-new')
        marker = self.home / 'session'
        work.stage(marker)
        arrived = switch.arrival(marker, self.paths, self.cwd, 'regular-1')
        self.assertEqual((arrived.account, arrived.agy, arrived.index), ('work', 'google-work', work.index))
        work.stage(marker)
        with patch.dict(os.environ, {'HOME': str(self.cwd)}):
            self.assertIsNone(switch.arrival(marker, self.paths, self.cwd, 'regular-1'))


# Only the child ever manages a simulated login. It records request metadata, not prompts or login data.
PEER = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

root = Path(__file__).parent
args = sys.argv[1:]
assert args[:2] == ['acp', '--process-per-session']
assert os.environ['AGY_CLI_FORCE_FILE_TOKEN_STORAGE'] == 'true'
assert not {'OMH_HOME', 'HERMES_HOME', 'GEMINI_API_KEY', 'PYTHONPATH'} & os.environ.keys()
gemini = Path(args[args.index('--gemini-dir') + 1])
checking = '--log-file' in args
if checking:
    assert Path.home() != root and Path.cwd() == Path.home()
    assert os.environ.get('DBUS_SESSION_BUS_ADDRESS') == 'unix:path=/dev/null'
else:
    assert Path.home() == root and gemini.parent.parent == root / '.omh-antigravity'
folder = gemini / 'antigravity-cli'
folder.mkdir(parents=True, exist_ok=True)
login = folder / 'antigravity-oauth-token'
for line in sys.stdin:
    request = json.loads(line)
    method, params = request['method'], request['params']
    label = 'probe' if checking else gemini.parent.name
    with (root / 'calls').open('a') as log:
        print(label, method, file=log)
    reply = {'jsonrpc': '2.0', 'id': request['id']}
    if method == 'initialize':
        version = 'unknown' if (root / 'changed').exists() and not checking else '1.6.5'
        if (root / 'versions').exists():
            version = (root / 'versions').read_text().split()[0 if checking else 1]
        reply['result'] = {'protocolVersion': 1, 'agentInfo': {'name': 'Antigravity ACP Server', 'version': version},
                           'authMethods': [{'id': 'oauth-personal'}], 'agentCapabilities': {'auth': {'logout': {}}}}
    elif checking:
        assert method == 'session/new' and params == {'cwd': str(Path.home()), 'mcpServers': []}
        if not (root / 'ignore').exists():
            Path(args[args.index('--log-file') + 1] + '.123').write_text(
                'Using file-based token storage because AGY_CLI_FORCE_FILE_TOKEN_STORAGE is set\n')
        if (root / 'leak').exists():
            reply['result'] = {'sessionId': 'unexpected'}
        else:
            reply['error'] = {'code': -32000, 'message': 'Authentication required'}
    elif method == 'authenticate':
        assert params == {'methodId': 'oauth-personal'}
        if not (root / 'no-save').exists():
            login.touch(mode=0o600, exist_ok=False)
        reply['result'] = {}
    elif method == 'logout':
        assert params == {}
        if not (root / 'no-save').exists():
            login.unlink()
        reply['result'] = {}
    elif method == 'session/new':
        assert Path.cwd() == root / 'worktree'
        assert params == {'cwd': str(Path.cwd()), 'mcpServers': []}
        if (root / 'expired').exists():
            reply['error'] = {'code': -32000, 'message': 'private error'}
        else:
            reply['result'] = {'sessionId': 'test-chat'}
    else:
        raise AssertionError(method)
    print(json.dumps(reply), flush=True)
"""


class Keyboard:
    def __init__(self, keys):
        self.keys = iter(keys)
        self.screen = ''
        self.deadline = time.monotonic() + 8

    def write(self, data):
        self.screen += data

    def read(self, timeout):
        if time.monotonic() > self.deadline:
            raise AssertionError(self.screen[-500:])
        if not timeout:
            return b''
        if 'Ready' in self.screen:
            return b'\x04'
        return next(self.keys, b'')

    def size(self):
        return (110, 35)

    def resized(self):
        return False


@unittest.skipUnless(sys.platform == 'linux', 'Linux account folders')
class VisitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.paths = OmhPaths(self.home / 'omh', self.home / 'hermes')
        self.cwd = self.home / 'worktree'
        self.cwd.mkdir()
        (self.home / 'python3').symlink_to(sys.executable)
        cli = self.home / 'agy'
        cli.write_text(PEER, encoding='utf-8')
        cli.chmod(0o700)
        self.enterContext(patch.dict(os.environ, {'HOME': str(self.home), 'PATH': str(self.home),
                                                 'GEMINI_API_KEY': 'not-for-agy'}, clear=True))
        self.store = self.home / '.omh-antigravity'
        self.log = self.home / 'calls'

    def visit(self, *keys, name='work'):
        self.terminal = Keyboard(keys)
        return antigravity.visit(self.terminal, switch.Link(self.paths, self.cwd, account=name))

    def existing(self, name='work'):
        folder = self.store
        for part in ('', name, '.gemini', 'antigravity-cli'):
            folder = folder / part
            folder.mkdir(mode=0o700, exist_ok=True)
        login = folder / 'antigravity-oauth-token'
        login.touch(mode=0o600)
        return login

    def test_cancel_or_buffered_consent_cannot_create_a_folder_or_start_a_process(self):
        with patch.object(antigravity, 'connected', side_effect=AssertionError('started before consent')) as launch:
            self.assertFalse(self.visit(b'l\r', b'\x03'))
            self.assertFalse(self.visit(b'l', b'\x03'))
            launch.assert_not_called()
        self.assertIn('Sign in', self.terminal.screen)
        self.assertFalse(self.store.exists())
        self.assertFalse(self.log.exists())

    def test_no_process_until_the_opening_choice_including_main(self):
        with patch.object(antigravity, 'connected', side_effect=AssertionError('started before consent')) as launch:
            self.assertFalse(self.visit(b'l', b'\r', b'\x03', name='main'))
            self.assertFalse(self.visit(b'o\r', b'\x03'))
            launch.assert_not_called()

    def test_enter_queued_in_a_second_read_before_the_confirmation_cannot_authorize_an_action(self):
        from omh.tui.antigravity_view import choose_bridge

        class Buffered(Keyboard):
            def read(self, timeout):
                # The terminal already has the second chunk before the new card is painted.
                if not timeout and 'Confirm' not in self.screen:
                    return b''
                return next(self.keys, b'\x03')

        for action in (b'l', b'o'):
            with self.subTest(action=action):
                term = Buffered([action, b'\r', b'\x03'])
                link = switch.Link(self.paths, self.cwd, account='work')
                self.assertIsNone(choose_bridge(term, link, '/usr/bin/agy'))
                self.assertIn('Confirm', term.screen)

    def test_cannot_replace_an_existing_login_or_run_a_buffered_logout(self):
        login = self.existing()
        self.assertFalse(self.visit(b'o\r', b'\x03'))
        self.assertFalse(self.visit(b'o', b'\x1b[200~\r\x1b[201~', b'\x03'))
        self.assertFalse(self.log.exists())
        with self.assertRaisesRegex(AgentError, 'already'):
            self.visit(b'l', b'\r')
        self.assertTrue(login.exists())
        self.assertNotIn('work ', self.log.read_text() if self.log.exists() else '')

    def test_named_chat_never_uses_the_keyring_or_changes_home_for_tools(self):
        self.existing()
        self.assertTrue(self.visit(b'n'))
        self.assertIn('Account: work', self.terminal.screen)
        self.assertIn('Ready', self.terminal.screen)
        self.assertEqual(self.log.read_text().splitlines(), ['probe initialize', 'probe session/new',
                                                            'work initialize', 'work session/new'])
        self.assertFalse((self.home / '.gemini').exists())

    def test_166_checks_file_storage_before_chat_and_both_account_actions(self):
        (self.home / 'versions').write_text('1.6.6 1.6.6')
        self.assertFalse(self.visit(b'l', b'\r', b'\x03'))
        self.assertTrue(self.visit(b'n'))
        self.assertFalse(self.visit(b'o', b'\r', b'\x03'))
        self.assertEqual(self.log.read_text().splitlines(), [
            line for method in ('authenticate', 'session/new', 'logout')
            for line in ('probe initialize', 'probe session/new', 'work initialize', 'work ' + method)
        ])

    def test_167_still_requires_the_private_storage_check(self):
        self.existing()
        (self.home / 'versions').write_text('1.6.7 1.6.7')
        self.assertTrue(self.visit(b'n'))
        self.assertEqual(self.log.read_text().splitlines(), ['probe initialize', 'probe session/new',
                                                            'work initialize', 'work session/new'])

    def test_switch_between_two_supported_versions_stops_before_chat_or_account_action(self):
        login = self.existing()
        for pair in ('1.6.5 1.6.6', '1.6.6 1.6.5', '1.6.7 1.6.6', '1.6.6 1.6.7'):
            (self.home / 'versions').write_text(pair)
            for name, keys in (('work', (b'n',)), ('work', (b'o', b'\r')), ('new', (b'l', b'\r'))):
                with self.subTest(pair=pair, name=name, keys=keys):
                    with self.assertRaisesRegex(AgentError, 'isolation'):
                        self.visit(*keys, name=name)
                    self.assertEqual(self.log.read_text().splitlines(), ['probe initialize', 'probe session/new',
                                                                        name + ' initialize'])
                    self.assertTrue(login.is_file())
                    self.log.unlink()

    def test_untested_version_stops_before_a_named_folder_is_created(self):
        (self.home / 'versions').write_text('1.6.8 1.6.8')
        with self.assertRaisesRegex(AgentError, 'isolation'):
            self.visit(b'l', b'\r')
        self.assertEqual(self.log.read_text().splitlines(), ['probe initialize'])
        self.assertFalse(self.store.exists())

    def test_a_different_agent_after_the_check_never_gets_a_session_or_login_request(self):
        self.existing()
        (self.home / 'changed').touch()
        for keys in ((b'n',), (b'o', b'\r')):
            with self.assertRaisesRegex(AgentError, 'isolation'):
                self.visit(*keys)
            self.assertEqual(self.log.read_text().splitlines(), ['probe initialize', 'probe session/new',
                                                                'work initialize'])
            self.log.unlink()

    def test_a_success_response_without_the_login_change_is_not_success(self):
        (self.home / 'no-save').touch()
        with self.assertRaisesRegex(AgentError, 'confirm'):
            self.visit(b'l', b'\r')
        self.assertNotIn('Signed in', self.terminal.screen)
        login = self.existing()
        with self.assertRaisesRegex(AgentError, 'confirm'):
            self.visit(b'o', b'\r')
        self.assertNotIn('Signed out', self.terminal.screen)
        self.assertTrue(login.is_file())

    def test_sign_in_and_sign_out_are_separate_explicit_actions_for_one_folder(self):
        other = self.existing('second')
        login = self.store / 'work/.gemini/antigravity-cli/antigravity-oauth-token'
        self.assertFalse(self.visit(b'l', b'\r', b'\x03'))
        self.assertTrue(login.is_file())
        self.assertIn('Signed in', self.terminal.screen)
        self.assertFalse(self.visit(b'o', b'\r', b'\x03'))
        self.assertFalse(login.exists())
        self.assertTrue(other.is_file())
        self.assertEqual([l for l in self.log.read_text().splitlines() if not l.startswith('probe ')],
                         ['work initialize', 'work authenticate', 'work initialize', 'work logout'])
        self.assertEqual((self.store / 'work').stat().st_mode & 0o777, 0o700)
        self.assertFalse((self.home / '.gemini').exists())

    def test_a_missing_setting_or_a_login_in_an_empty_folder_stops_before_the_named_process(self):
        for defect in ('ignore', 'leak'):
            with self.subTest(defect=defect):
                flag = self.home / defect
                flag.touch()
                with self.assertRaisesRegex(AgentError, 'isolation'):
                    self.visit(b'l', b'\r')
                flag.unlink()
                self.assertEqual(self.log.read_text().splitlines(), ['probe initialize', 'probe session/new'])
                self.log.unlink()
                self.assertFalse((self.store / 'work').exists())

    def test_missing_or_expired_account_never_suggests_signing_in_to_main(self):
        with self.assertRaisesRegex(AgentError, 'work'):
            self.visit(b'n')
        self.assertFalse(self.store.exists())
        self.existing()
        (self.home / 'expired').touch()
        with self.assertRaisesRegex(AgentError, 'work') as raised:
            self.visit(b'n')
        self.assertNotIn('agy login', str(raised.exception))
        self.assertNotIn('private error', str(raised.exception))
        self.assertEqual(self.log.read_text().count('work session/new'), 1)

    def test_named_usage_does_not_direct_you_to_the_default_login(self):
        from omh.tui.antigravity_session import Session
        from omh.tui.antigravity_view import View
        from omh.tui.keys import ENTER, Key, Paste
        from omh.tui.theme import DEFAULT_THEME

        sent = []
        chat = Session(sent.append, self.paths, None, False)
        chat.session_id = 'started'
        link = switch.Link(self.paths, self.cwd, account='work')
        view = View(chat, self.paths, DEFAULT_THEME, link=link)
        view.key(Paste('/usage'))
        view.key(Key(ENTER))
        self.assertIn('work', rendered(chat.transcript))
        self.assertNotIn('agy usage', rendered(chat.transcript))
        self.assertEqual(sent, [])

    def test_refuse_a_shared_folder_linked_parent_linked_file_or_second_owner(self):
        from omh.tui.live_sessions import _locked

        login = self.existing()
        slot = self.store / 'work'
        with _locked(slot) as held, patch('omh.tui.live_sessions.LOCK_WAIT_SECONDS', 0.03):
            self.assertTrue(held)
            with self.assertRaisesRegex(AgentError, 'busy'):
                self.visit(b'o', b'\r')
        slot.chmod(0o755)
        with self.assertRaisesRegex(AgentError, 'private'):
            self.visit(b'n')
        slot.chmod(0o700)
        login.unlink()
        login.symlink_to(self.home / 'elsewhere')
        with self.assertRaisesRegex(AgentError, 'private'):
            self.visit(b'n')
        target = self.home / 'moved'
        self.store.rename(target)
        self.store.symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(AgentError, 'private'):
            self.visit(b'l', b'\r')
        self.assertFalse(self.log.exists() and 'work ' in self.log.read_text())
