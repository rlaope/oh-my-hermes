"""Exercise the operator command and the handlers agy would invoke, without running agy."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import unittest
from unittest.mock import patch
import venv


@unittest.skipUnless(os.name == 'posix', 'agy sh command hooks')
class HookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Exercise the package under test, whether imported from source or an installed wheel.
        import omh.cli

        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        env = Path(fixture.name).resolve() / "OMH's Python"
        # A symlink would inherit the CI tool cache's owner and writable bits.
        # Use venv's own executable copy, not an exception in the trust check.
        venv.EnvBuilder(symlinks=False).create(env)
        site = Path(sysconfig.get_path('purelib', scheme='venv', vars={'base': str(env)}))
        (site / 'omh').symlink_to(Path(omh.cli.__file__).resolve().parents[1], target_is_directory=True)
        cls.python = str(env / 'bin/python')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home, self.cwd = self.root / 'home', self.root / 'workspace'
        self.home.mkdir(mode=0o700)
        self.cwd.mkdir(mode=0o700)
        self.workspace = self.cwd / '.agents'
        self.personal = self.home / '.gemini/config'
        self.env = {'HOME': str(self.home), 'TMPDIR': str(self.root), 'PATH': os.defpath,
                    'OMH_HOME': str(self.home / 'omh'), 'HERMES_HOME': str(self.home / 'hermes')}
        self.enterContext(patch.dict(os.environ, self.env, clear=True))

    def cli(self, *args, ok=True):
        result = subprocess.run([self.python, '-B', '-I', '-m', 'omh.tui.antigravity_hooks', *args],
                                cwd=self.cwd, env=self.env, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0 if ok else 2, result.stderr + result.stdout)
        return result.stdout + result.stderr

    def test_preview_and_install_require_an_independently_trusted_interpreter(self):
        # A runner's tool-cache interpreter may be group writable. Change only a
        # disposable copy inside the fixture, never the interpreter running tests.
        original = Path(self.python)
        disposable = original.with_name('python-copy')
        shutil.copyfile(original, disposable)
        self.addCleanup(disposable.unlink)
        self.python = str(disposable)
        disposable.chmod(0o775)
        for args in [('preview',), ('install', '--confirm')]:
            self.assertIn('refused', self.cli(*args, ok=False))
            self.assertFalse(self.workspace.exists())
        disposable.chmod(0o755)
        self.assertIn('No writes', self.cli('preview'))
        self.cli('install', '--confirm')
        self.assertIn('workspace: installed', self.cli('inspect'))
        self.assertFalse(original.samefile(sys.executable), 'fixture inherits the runner interpreter permissions')

    def test_inspection_and_preview_show_scope_and_effects_without_writing(self):
        for scope, base in [('workspace', self.workspace), ('personal', self.personal)]:
            with self.subTest(scope=scope):
                preview = self.cli('preview', '--scope', scope)
                self.assertIn(str(base / 'hooks.json'), preview)
                self.assertIn('skills/omh-handoff/SKILL.md', preview)
                self.assertIn('rules/omh-handoff.md', preview)
                self.assertIn('PreInvocation', preview)
                self.assertIn('omh_handoff_write', preview)
                self.assertIn('--confirm', preview)
                self.assertIn('not installed', self.cli('inspect', '--scope', scope))
        from omh.tui.antigravity_hooks import inspect_hooks

        report = '\n'.join(inspect_hooks(self.cwd))
        self.assertIn('workspace', report)
        self.assertIn('personal', report)
        self.assertIn('preview', report)
        self.assertEqual(list(self.cwd.iterdir()), [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_only_an_intact_bundle_can_be_offered_to_the_terminal(self):
        from omh.tui.antigravity_hooks import hooks_ready

        self.assertFalse(hooks_ready(self.cwd))
        self.cli('install', '--scope', 'workspace', '--confirm')
        self.assertTrue(hooks_ready(self.cwd))
        (self.workspace / 'hooks.json').write_text('{}')
        self.assertFalse(hooks_ready(self.cwd))

    def test_confirmed_scopes_flat_handlers_manual_guidance_and_removal(self):
        for scope, base in [('workspace', self.workspace), ('personal', self.personal)]:
            with self.subTest(scope=scope):
                options = ['--scope', scope]
                self.assertIn('--confirm', self.cli('install', *options, ok=False))
                self.cli('install', *options, '--conf', ok=False)
                self.assertFalse(base.exists())
                self.cli('install', *options, '--confirm')
                self.assertIn(f'{scope}: installed', self.cli('inspect'))
                self.assertFalse((self.personal if scope == 'workspace' else self.workspace).joinpath('hooks.json').exists())
                skill = base / 'skills/omh-handoff/SKILL.md'
                rule = base / 'rules/omh-handoff.md'
                config = base / 'hooks.json'
                self.assertTrue(skill.read_text().startswith('---\nname: omh-handoff\ndescription:'))
                self.assertIn('omh_task_claim', skill.read_text())
                self.assertIn('omh_handoff_write', skill.read_text())
                self.assertTrue(rule.read_text().startswith('---\ntrigger: manual\n'))
                hooks = json.loads(config.read_text())
                self.assertEqual(list(hooks), ['omh-handoff'])
                self.assertEqual(set(hooks['omh-handoff']), {'SessionStart', 'PreInvocation', 'PostInvocation', 'Stop'})
                for event, rows in hooks['omh-handoff'].items():
                    handler, = rows
                    self.assertEqual(set(handler), {'type', 'command', 'timeout'})
                    self.assertEqual(handler['type'], 'command')
                    self.assertLessEqual(handler['timeout'], 10)
                    self.assertEqual(shlex.split(handler['command']), [
                        self.python, '-B', '-I', '-m', 'omh.tui.antigravity_hooks', 'handle', event, *options])
                original = {path: path.read_bytes() for path in (config, skill, rule)}
                self.cli('install', *options, '--confirm', ok=False)
                self.cli('uninstall', *options, ok=False)
                self.assertEqual({path: path.read_bytes() for path in original}, original)
                other = base / 'rules/other.md'
                other.write_text('unmanaged')
                self.cli('uninstall', *options, '--confirm')
                self.assertFalse(any(path.exists() for path in original))
                self.assertEqual(other.read_text(), 'unmanaged')
                self.assertIn(f'{scope}: not installed', self.cli('inspect'))

    def test_preflight_never_replaces_a_late_conflict_or_traverses_links(self):
        self.workspace.mkdir()
        config = self.workspace / 'hooks.json'
        config.write_text('private-other-handler')
        for action in ('install', 'uninstall'):
            self.assertIn('refus', self.cli(action, '--confirm', ok=False).lower())
            self.assertEqual(list(self.workspace.iterdir()), [config])
            self.assertEqual(config.read_text(), 'private-other-handler')
        self.assertNotIn('private-other-handler', self.cli('preview'))
        config.unlink()
        config.symlink_to(self.root / 'absent')
        self.cli('install', '--confirm', ok=False)
        self.assertTrue(config.is_symlink())
        self.assertFalse((self.root / 'absent').exists())
        config.unlink()
        (self.workspace / 'skills').symlink_to(self.home, target_is_directory=True)
        self.cli('install', '--confirm', ok=False)
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertFalse(config.exists())
        (self.home / '.gemini').symlink_to(self.cwd, target_is_directory=True)
        self.cli('install', '--scope', 'personal', '--confirm', ok=False)
        self.assertFalse((self.cwd / 'config').exists())

    def test_uninstall_needs_ownership_unchanged_bytes_and_original_file(self):
        self.cli('install', '--confirm')
        config = self.workspace / 'hooks.json'
        rule = self.workspace / 'rules/omh-handoff.md'
        rule.rename(self.root / 'owned')
        rule.write_bytes((self.root / 'owned').read_bytes())
        rule.chmod(0o600)
        self.cli('uninstall', '--confirm', ok=False)
        self.assertTrue(rule.exists())
        self.assertTrue(config.exists())
        self.cli('install', '--scope', 'personal', '--confirm')
        changed = self.personal / 'hooks.json'
        changed.write_text('user edit')
        self.cli('uninstall', '--scope', 'personal', '--confirm', ok=False)
        self.assertEqual(changed.read_text(), 'user edit')
        self.assertNotIn('personal: installed', self.cli('inspect'))

    def open_visit(self, actor='antigravity'):
        from omh.mcp.agent_work import Visit
        from omh.paths import OmhPaths
        from omh.tui.agent_switch import Link

        paths = OmhPaths(Path(self.env['OMH_HOME']), Path(self.env['HERMES_HOME']))
        link = Link(paths, self.cwd)
        link.bind('hermes-1', 'agy-1')
        visit = Visit(paths, self.cwd, actor)
        board = visit.open(link.scope, 'hermes-1', 'agy-1')
        self.addCleanup(visit.close)
        self.env.update(OMH_AGY_HOOKS='1', OMH_AGY_VISIT=visit.name)
        return visit, board

    def hook(self, event, *, base=None, env=None, raw=None, run_from=None, **fields):
        base = base or self.workspace
        config = json.loads((base / 'hooks.json').read_text())
        command = config['omh-handoff'][event][0]['command']
        payload = {'conversationId': 'agy-1', 'hookEventName': event, 'cwd': str(self.cwd),
                   'workspacePaths': [str(self.cwd)], 'invocationNum': 0,
                   'lastUserInput': 'not-for-storage', 'transcriptPath': str(self.root / 'never-open'),
                   'artifactDirectoryPath': str(self.root / 'never-create'), **fields}
        result = subprocess.run(['/bin/sh', '-c', command], cwd=run_from or base, env=env or self.env,
                                input=json.dumps(payload) if raw is None else raw,
                                text=True, capture_output=True, timeout=10)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        return json.loads(result.stdout)

    def injection(self, event, **kwargs):
        result = self.hook(event, **kwargs)
        self.assertEqual(set(result), {'injectSteps'})
        step, = result['injectSteps']
        self.assertEqual(set(step), {'systemMessage'})
        self.assertEqual(set(step['systemMessage']), {'systemMessage'})
        text = step['systemMessage']['systemMessage']
        self.assertIn('quoted', text.lower())
        self.assertLessEqual(len(text), 4000)
        return text

    def test_real_pair_only_sends_new_project_and_handoff_facts_across_resume(self):
        self.cli('install', '--confirm')
        visit, board = self.open_visit()
        peer = replace(board, actor='hermes')
        peer.checkpoint({'worktree': 'work', 'branch': 'topic', 'changed_files': ['a.py', '.env'],
                         'recent': [{'excerpt': 'private-dialogue'}], 'goal': 'private-request'})
        peer.call('omh_handoff_write', {'revision': 1, 'summary': 'Ready for review', 'next': 'Check fixture'})
        original = board.path.read_bytes()
        # Simulate hostile PATH and PYTHONPATH in the config folder. Only the installation may load.
        (self.workspace / 'omh.py').write_text('raise RuntimeError("wrong module")')
        self.env.update(PATH=str(self.workspace), PYTHONPATH=str(self.workspace))
        text = self.injection('SessionStart')
        for fact in ('Ready for review', 'Check fixture', 'topic', 'a.py'):
            self.assertIn(fact, text)
        for secret in ('private-dialogue', 'private-request', '.env', 'not-for-storage', visit.name, 'hermes-1'):
            self.assertNotIn(secret, text)
        self.assertEqual(self.hook('PreInvocation'), {})
        self.assertEqual(board.path.read_bytes(), original)
        visit.close()
        _, live = self.open_visit()
        self.assertEqual(self.hook('SessionStart'), {})
        peer = replace(live, actor='hermes')
        peer.call('omh_handoff_write', {'revision': 2, 'summary': 'Revised checkpoint'})
        self.assertEqual(self.hook('PreInvocation', invocationNum=1), {})
        self.assertEqual(self.hook('PreInvocation', invocationNum=False), {})
        text = self.injection('PreInvocation')
        self.assertIn('Revised checkpoint', text)
        self.assertNotIn('topic', text)
        self.assertEqual(self.hook('PreInvocation'), {})
        peer.checkpoint({'worktree': 'work', 'branch': 'topic', 'changed_files': ['a.py'], 'goal': 'not-shared'})
        self.assertEqual(self.hook('PreInvocation'), {})
        self.assertFalse((self.root / 'never-create').exists())

    def test_closed_wrong_actor_unscoped_and_malformed_handlers_are_inert(self):
        self.cli('install', '--scope', 'personal', '--confirm')
        visit, board = self.open_visit()
        replace(board, actor='hermes').call('omh_handoff_write', {'revision': 0, 'summary': 'Allowed'})
        before = {path: path.read_bytes() for path in board.path.parent.iterdir()}

        def start(**kwargs):
            return self.hook('SessionStart', base=self.personal, **kwargs)

        for kwargs in ({'conversationId': 'another'}, {'cwd': str(self.root)},
                       {'workspacePaths': [str(self.cwd), str(self.root)]}, {'hookEventName': 'Stop'},
                       {'run_from': self.cwd}, {'raw': '{'}, {'raw': '[]'}, {'raw': '[' * 2000},
                       {'raw': json.dumps({'x': 'z' * 100_000})}):
            self.assertEqual(start(**kwargs), {})
        for change in ({'OMH_AGY_HOOKS': ''}, {'OMH_AGY_VISIT': ''}, {'OMH_AGY_VISIT': '../wrong'},
                       {'OMH_HOME': '.'}, {'HERMES_HOME': str(self.root)}):
            self.assertEqual(start(env={**self.env, **change}, visit=visit.name, enabled=True), {})
        self.assertEqual({path: path.read_bytes() for path in board.path.parent.iterdir()}, before)
        self.assertIn('Allowed', self.injection('SessionStart', base=self.personal))
        replace(board, actor='hermes').call('omh_handoff_write', {'revision': 1, 'summary': 'Not for this visit'})
        visit.close()
        self.assertEqual(start(), {})
        self.open_visit('hermes')
        self.assertEqual(start(conversationId='hermes-1'), {})

    def test_post_and_stop_only_record_private_metadata_and_never_continue(self):
        self.cli('install', '--confirm')
        visit, board = self.open_visit()
        board.call('omh_task_create', {'revision': 0, 'title': 'Leave task active'})
        board.call('omh_task_claim', {'revision': 1, 'task': 1})
        original = board.path.read_bytes()
        path = board.path.with_suffix('.hooks.json')
        self.assertEqual(self.hook('PostInvocation', env={**self.env, 'OMH_AGY_HOOKS': '0'}), {})
        self.assertFalse(path.exists())
        self.assertEqual(self.hook('PostInvocation', invocationNum=3, error='raw-error'), {})
        self.assertTrue(path.is_file(), 'missing private PostInvocation record')
        from omh.tui.antigravity_hooks import hook_progress

        self.assertEqual(hook_progress(board)['last_event'], 'PostInvocation')
        self.assertEqual(self.hook('Stop', executionNum=0, fullyIdle=True, terminationReason='USER_CANCELED'),
                         {'decision': 'stop'})
        self.assertEqual(hook_progress(board)['stop_reason'], 'USER_CANCELED')
        self.assertEqual(self.hook('Stop', terminationReason='raw-reason', error='raw-error'), {'decision': 'stop'})
        status = hook_progress(board)
        self.assertEqual(status['last_event'], 'Stop')
        self.assertEqual(status['post_invocations'], 1)
        self.assertEqual(status['stops'], 2)
        self.assertEqual(status['stop_reason'], 'OTHER')
        self.assertEqual(board.path.read_bytes(), original)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        progress = path.read_bytes()
        self.assertLess(len(progress), 2048)
        for text in (visit.name, 'raw-reason', 'raw-error', 'not-for-storage', 'Leave task active',
                     str(self.root), 'agy-1', 'hermes-1', 'complete', 'success'):
            self.assertNotIn(text.encode(), progress)
        visit.close()
        self.assertEqual(hook_progress(board), {})
        self.assertEqual(self.hook('Stop'), {'decision': 'stop'})
        self.assertEqual(path.read_bytes(), progress)

    def test_hook_respects_native_delivery_and_only_projects_scoped_task_changes(self):
        self.cli('install', '--confirm')
        _, board = self.open_visit()
        peer = replace(board, actor='hermes')
        peer.call('omh_handoff_write', {'revision': 0, 'summary': 'Previously delivered'})
        board.checkpoint({}, delivered=1)
        self.assertEqual(self.hook('SessionStart'), {})
        peer.call('omh_task_create', {'revision': 2, 'title': 'Check fixture'})
        peer.call('omh_plan_upsert', {'revision': 3, 'goal': 'Fix parser', 'steps': ['Read spec']})
        # No duplicate injection over the native sync prefix. It alone owns its delivery watermark.
        self.assertEqual(self.hook('PreInvocation', lastUserInput='OMH handoff from hermes · shared work r4.'), {})
        text = self.injection('PreInvocation')
        self.assertNotIn('Previously delivered', text)
        self.assertIn('Check fixture', text)
        self.assertIn('Fix parser', text)
        self.assertEqual(self.hook('PreInvocation'), {})
        self.assertIn('tasks', board.delta())
        path = board.path.with_suffix('.hooks.json')
        prior = path.rename(self.root / 'prior')
        path.symlink_to(prior)
        peer.call('omh_handoff_write', {'revision': 4, 'summary': 'Not for a linked record'})
        self.assertEqual(self.hook('PreInvocation'), {})
        self.assertEqual(self.hook('PostInvocation'), {})
        self.assertTrue(path.is_symlink())

    def test_no_ambiguous_personal_install(self):
        self.cli('install', '--confirm', '--scope', 'workspace', '--scope', 'personal', ok=False)
        self.assertFalse(self.personal.exists())
        self.assertFalse(self.workspace.exists())

    def test_library_status_separates_bundle_grant_recorded_events_and_outcomes(self):
        from omh.tui.agent_library import report
        from omh.tui.agent_switch import Link

        self.cli('install', '--confirm')
        visit, board = self.open_visit()
        link = Link(board.paths, self.cwd, 'hermes-1', 'agy-1', sync=True)

        def status():
            board.guard()
            rows = report(link, '/hooks', 'status')
            board.guard()
            return '\n'.join(rows)

        self.assertIn('workspace: installed', status())
        self.assertIn('Enabled for this visit: no', status())
        link.hooks = True
        self.assertIn('Enabled for this visit: yes', status())
        self.assertIn('Invoked: unknown', status())
        self.assertEqual(self.hook('PostInvocation', error='private-error'), {})
        self.assertIn('PostInvocation', status())
        self.assertIn('success/failure: unknown', status())
        self.assertEqual(self.hook('Stop', terminationReason='ERROR'), {'decision': 'stop'})
        path = board.path.with_suffix('.hooks.json')
        original = path.read_bytes()
        view = status()
        for label in ('Invoked: yes', 'pair history', '1 post', '1 stop', 'ERROR', 'success/failure: unknown'):
            self.assertIn(label, view)
        for hidden in ('private-error', visit.name, 'hermes-1', 'agy-1', str(self.root)):
            self.assertNotIn(hidden, view)
        self.assertEqual(path.read_bytes(), original)
        link.hooks = False
        self.assertNotIn('ERROR', status())
        link.hooks = True
        path.write_bytes(original.replace(board.key.encode(), b'0' * 64))
        self.assertIn('Invoked: unknown', status())
        self.assertNotIn('ERROR', status())
        (self.workspace / 'hooks.json').write_text('private-command')
        self.assertIn('modified', status())
        self.assertNotIn('private-command', status())

    def test_no_duplicate_payload_scope(self):
        self.cli('install', '--confirm')
        _, board = self.open_visit()
        replace(board, actor='hermes').call('omh_handoff_write', {'revision': 0, 'summary': 'One session only'})
        raw = json.dumps({'conversationId': 'agy-1', 'hookEventName': 'SessionStart', 'cwd': str(self.cwd),
                          'workspacePaths': [str(self.cwd)]})
        self.assertEqual(self.hook('SessionStart', raw='{"conversationId":"other",' + raw[1:]), {})
        self.assertIn('One session only', self.injection('SessionStart', raw=raw))

    def test_large_shared_board_keeps_the_handoff_within_the_context_budget(self):
        self.cli('install', '--confirm')
        _, board = self.open_visit()
        peer = replace(board, actor='hermes')
        peer.checkpoint({'worktree': 'name ' * 40, 'branch': 'topic' * 40,
                         'changed_files': [f'{index}/' + 'abc-' * 39 for index in range(6)]})
        peer.call('omh_plan_upsert', {'revision': 1, 'goal': 'goal ' * 40, 'steps': ['check'] * 48})
        for n in range(4):
            peer.call('omh_task_create', {'revision': n + 2, 'title': 'Review fixture ' * 10})
        text = 'review requested ' * 34
        peer.call('omh_handoff_write', {'revision': 6, 'summary': text, 'decisions': text, 'blocker': text, 'next': text})
        self.assertIn('review requested', self.injection('SessionStart'))
        self.assertEqual(self.hook('PreInvocation'), {})

    def test_operator_help_explains_how_consent_differs_from_installation(self):
        help_text = self.cli('--help')
        for value in ('OMH_AGY_HOOKS', 'OMH_AGY_VISIT', 'HERMES_HOME', 'OMH_HOME', '.agents', '.gemini/config'):
            self.assertIn(value, help_text)
