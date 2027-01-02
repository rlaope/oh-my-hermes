"""Run omher's Windows remote command locally; no sshd, credentials or live home."""
import base64
import hashlib
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import unittest


SRC = Path(__file__).resolve().parents[1] / 'apps/omher/src-tauri/src'
BRIDGE = b'''import os, sys
assert os.environ.pop('OMHER_BRIDGE_TOKEN') == 'a' * 32
assert sys.argv[1:] == ['--port', '54321', '--app', '--exit-on-stdin-eof']
print('started', flush=True)
assert not os.read(0, 1)
''' + b'#' + b'x' * 1300000
# A worker's first PowerShell start took 3-10 s in most Windows shards and just over 30 s in CI run 51115599685.
LAUNCH_LIMIT = 120


def run_to_end(args, data, limit=LAUNCH_LIMIT, **options):
    """Run a child to its end; past `limit` seconds, stop its whole tree and fail with what it had written.

    communicate(timeout=) cannot do this on Windows: it writes all of stdin before it looks at the clock, and killing
    cmd.exe leaves the PowerShell and Python below it holding the pipes."""
    expired = threading.Event()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=os.name != 'nt', **options) as child:
        def stop():
            expired.set()
            if os.name == 'nt':
                subprocess.run([os.path.expandvars(r'%SystemRoot%\System32\taskkill.exe'), '/T', '/F', '/PID', str(child.pid)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.killpg(child.pid, signal.SIGKILL)

        timer = threading.Timer(limit, stop)
        timer.start()
        try:
            out, err = child.communicate(data)
        finally:
            timer.cancel()
    if expired.is_set():
        raise AssertionError(f'still running after {limit} s; stdout so far: {out!r}; stderr so far: {err!r}')
    return child.returncode, out, err


class RunToEnd(unittest.TestCase):
    def test_a_hang_stops_the_whole_tree_and_shows_what_it_wrote(self):
        inner = ("import sys, time; print('started', flush=True); print('reason', file=sys.stderr, flush=True); "
                 "time.sleep(120); print('finished', flush=True)")
        outer = f'import subprocess, sys; subprocess.run([sys.executable, "-c", {inner!r}])'
        # The child never reads stdin. A loaded runner may need a longer limit before the child has written anything.
        for limit in (2, 15, 60):
            with self.assertRaises(AssertionError) as hang:
                run_to_end([sys.executable, '-c', outer], BRIDGE, limit)
            if 'started' in str(hang.exception) and 'reason' in str(hang.exception):
                break
        self.assertRegex(str(hang.exception), f'^still running after {limit} s; .*started.*reason')
        self.assertNotIn('finished', str(hang.exception))


@unittest.skipUnless(os.name == 'nt', 'requires native CMD and Windows PowerShell')
class WindowsPeer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='omher 테스트 & ')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.agent = self.home / 'local/hermes/hermes-agent/.hermes/bin'
        self.agent.mkdir(parents=True)
        self.env = dict(os.environ, USERPROFILE=temp.name, LOCALAPPDATA=str(self.home / 'local'),
                        PATH=os.path.expandvars(r'%SystemRoot%\System32;%SystemRoot%\System32\WindowsPowerShell\v1.0'))
        for key in ('HERMES_HOME', 'OMHER_HERMES_PYTHON', 'OMHER_BRIDGE_TOKEN'):
            self.env.pop(key, None)
        self.shim = self.agent / 'hermes.cmd'
        self.shim.write_bytes(f'\ufeff@echo off\r\n"{sys.executable}" -I -c never-run\r\n'.encode())

    def launch(self, shell, body, warm=False, token=b'a' * 32, loader_frame=None):
        ps = SRC / 'peer_windows.ps1'
        self.assertTrue(ps.is_file(), 'missing native entry point: sh -c cannot run on a stock Windows PATH')
        loader = (SRC / 'peer_windows.py').read_bytes()
        text = ps.read_text(encoding='utf-8').replace('BOOT_SIZE', str(len(loader))).replace(
            'BOOT_HASH', hashlib.sha256(loader).hexdigest()).replace('BRIDGE_SIZE', str(len(BRIDGE))).replace(
            'BRIDGE_HASH', hashlib.sha256(BRIDGE).hexdigest()).replace('BRIDGE_PORT', '54321')
        cmd = 'powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand ' + base64.b64encode(text.encode('utf-16le')).decode()
        self.assertLess(len(cmd), 7500)
        outer = ['cmd.exe', '/d', '/c'] if shell == 'cmd' else ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command']
        # No dependence on cmd.exe's automatic quoting of argv arrays on Windows.
        args = ' '.join([*outer, cmd])
        code, out, err = run_to_end(args, (loader if loader_frame is None else loader_frame) + token + (b'' if warm else body),
                                    env=self.env, cwd=self.home)
        return code, out.decode('utf-8').splitlines(), err[:250]

    def test_copy_reuse_and_repair_without_sh_or_global_python(self):
        for shell in ('cmd', 'powershell'):
            with self.subTest(shell=shell):
                for warm in (False, True):
                    code, lines, err = self.launch(shell, BRIDGE, warm)
                    self.assertEqual(code, 0, err)
                    self.assertIn('OMHER_PEER_HAVE' if warm else 'OMHER_PEER_NEED', lines)
                    self.assertEqual(lines[-1], 'started')
                path, = (self.home / '.omher/peer').glob('*.py')
                self.assertEqual(path.read_bytes(), BRIDGE)
                path.write_bytes(b'broken')

    def test_unverified_loader_stops_before_receiving_a_token_or_bridge(self):
        loader = (SRC / 'peer_windows.py').read_bytes()
        for shell in ('cmd', 'powershell'):
            for frame in (loader[:-1], b'!' + loader[1:]):
                with self.subTest(shell=shell, length=len(frame)):
                    code, lines, _ = self.launch(shell, b'', token=b'', loader_frame=frame)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(lines, ['OMHER_PEER_BOOT', 'OMHER_PEER_BAD_COPY'])
                    self.assertFalse((self.home / '.omher').exists())

    def test_rejects_a_short_or_corrupt_copy_and_short_token(self):
        for body, token in ((BRIDGE[:-1], b'a' * 32), (b'!' + BRIDGE[1:], b'a' * 32), (b'', b'a' * 31)):
            code, lines, _ = self.launch('cmd', body, token=token)
            self.assertNotEqual(code, 0)
            self.assertIn('OMHER_PEER_BAD_COPY', lines)
            self.assertNotIn('started', lines)
            self.assertFalse(list((self.home / '.omher/peer').glob('*')))

    def test_malformed_launchers_do_not_select_an_interpreter(self):
        self.shim.write_text(f'"{sys.executable}" -I -c unrelated\n', encoding='utf-8')
        (self.agent / 'hermes.exe').write_bytes(f'MZ\0#!{sys.executable} -I not-a-launcher'.encode())
        code, lines, _ = self.launch('cmd', BRIDGE)
        self.assertNotEqual(code, 0)
        self.assertEqual(lines, ['OMHER_PEER_PATH'])

    def test_explicit_venv_precedes_a_different_homes_launcher(self):
        import venv

        custom = self.home / 'custom'
        env = custom / 'hermes-agent/venv'
        venv.EnvBuilder(with_pip=False).create(env)
        expected = env / 'Scripts/python.exe'
        self.env['HERMES_HOME'] = str(custom)
        for shell in ('cmd', 'powershell'):
            with self.subTest(shell=shell):
                code, lines, err = self.launch(shell, BRIDGE, warm=shell == 'powershell')
                self.assertEqual(code, 0, err)
                python, = (s.removeprefix('OMHER_PEER_PYTHON ') for s in lines if s.startswith('OMHER_PEER_PYTHON '))
                self.assertEqual(Path(python), expected)
                self.assertEqual(lines[-1], 'started')

    def test_discovery_preserves_internal_spaces_and_trims_outer_whitespace(self):
        import venv

        root = self.home / '지정  & home'
        env = root / 'hermes-agent/venv'
        venv.EnvBuilder(with_pip=False).create(env)
        expected = env / 'Scripts/python.exe'
        launcher = self.home / 'shim/bin/hermes.cmd'
        launcher.parent.mkdir(parents=True)
        launcher.write_text(f"@echo off\n'{expected}' -I -c never-run\n", encoding='utf-8')
        for shell in ('cmd', 'powershell'):
            for key, value in [('HERMES_HOME', str(launcher.parent.parent)),
                               ('HERMES_HOME', f' {root} '),
                               ('HERMES_HOME', str(root / 'profiles/name') + '\\\\'),
                               ('OMHER_HERMES_PYTHON', f' {expected} ')]:
                with self.subTest(shell=shell, key=key, value=value):
                    self.env.pop('HERMES_HOME', None)
                    self.env.pop('OMHER_HERMES_PYTHON', None)
                    self.env[key] = value
                    code, lines, err = self.launch(shell, BRIDGE, warm=(self.home / '.omher/peer').exists())
                    self.assertEqual(code, 0, (lines, err))
                    self.assertIn(f'OMHER_PEER_PYTHON {expected}', lines)
                    self.assertEqual(lines[-1], 'started')

    def test_profile_does_not_require_root_config_or_hide_the_default_install(self):
        root = self.home / 'local/hermes'
        self.env['HERMES_HOME'] = str(root / 'profiles/second')
        self.env['LOCALAPPDATA'] = str(self.home / 'other')
        code, lines, err = self.launch('cmd', BRIDGE)
        self.assertEqual(code, 0, (lines, err))
        self.env['HERMES_HOME'] = str(self.home / 'custom')
        self.env['LOCALAPPDATA'] = str(root.parent)
        code, lines, err = self.launch('powershell', BRIDGE, warm=True)
        self.assertEqual(code, 0, (lines, err))
        self.assertIn('OMHER_PEER_HAVE', lines)

    def test_profile_finds_the_root_launcher_and_never_runs_the_shim(self):
        self.shim.unlink()
        root = self.home / 'local/hermes'
        (root / 'config.yaml').touch()
        self.env['HERMES_HOME'] = str(root / 'profiles/second')
        self.env['OMHER_HERMES_PYTHON'] = str(root / 'missing.exe')
        (self.agent / 'hermes.exe').write_bytes(f'MZ\0#!"{sys.executable}" -I\r\nPK\x03\x04'.encode())
        code, lines, err = self.launch('powershell', BRIDGE)
        self.assertEqual(code, 0, err)
        self.assertEqual(lines[-1], 'started')

    def test_cache_rejects_a_junction_at_either_directory(self):
        # mklink /J works without Developer Mode. Both targets are disposable.
        outside = self.home / 'redirected'
        outside.mkdir()
        for link in (self.home / '.omher', self.home / '.omher/peer'):
            with self.subTest(link=link.name):
                link.parent.mkdir(exist_ok=True)
                subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(outside)],
                               check=True, capture_output=True, cwd=self.home)
                try:
                    code, lines, _ = self.launch('cmd', BRIDGE)
                    self.assertEqual(list(outside.iterdir()), [])
                    self.assertNotEqual(code, 0)
                    self.assertIn('OMHER_PEER_BAD_COPY', lines)
                    self.assertNotIn('started', lines)
                finally:
                    link.rmdir()

    def test_concurrent_cold_starts_keep_the_first_valid_copy(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import ExitStack

        cache = self.home / '.omher/peer'
        digest = hashlib.sha256(BRIDGE).hexdigest()
        args = [sys.executable, '-I', '-B', '-u', str(SRC / 'peer_windows.py'), digest, str(len(BRIDGE)), '54321']
        with ExitStack() as stack, ThreadPoolExecutor(3) as pool:
            children = [stack.enter_context(subprocess.Popen(args, env=self.env, cwd=self.home,
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)) for _ in range(3)]
            try:
                for child in children:
                    child.stdin.write(b'a' * 32)
                    child.stdin.flush()
                    for marker in (b'OMHER_PEER_PYTHON', b'OMHER_PEER_PYVER', b'OMHER_PEER_NEED'):
                        self.assertTrue(pool.submit(child.stdout.readline).result(10).startswith(marker))
                # All clients saw NEED. A completed upload must not be replaced by a late writer.
                out, err = children[0].communicate(BRIDGE, timeout=10)
                self.assertEqual(children[0].returncode, 0, (out, err))
                target, = cache.iterdir()
                first = target.stat()
                pending = [pool.submit(child.communicate, BRIDGE, timeout=10) for child in children[1:]]
                for child, response in zip(children[1:], pending):
                    out, err = response.result(12)
                    self.assertEqual(child.returncode, 0, (out, err))
                    self.assertIn(b'started', out)
                self.assertEqual(list(cache.iterdir()), [target])
                self.assertTrue(os.path.samestat(first, target.stat()))
                self.assertEqual(target.read_bytes(), BRIDGE)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()

    def test_locked_concurrent_winner_must_match_the_entire_bridge(self):
        from concurrent.futures import ThreadPoolExecutor

        cache = self.home / '.omher/peer'
        digest = hashlib.sha256(BRIDGE).hexdigest()
        target = cache / f'omher_bridge-{digest[:12]}.py'
        args = [sys.executable, '-I', '-B', '-u', str(SRC / 'peer_windows.py'), digest, str(len(BRIDGE)), '54321']
        for winner in (BRIDGE, BRIDGE[:-1] + b'!', BRIDGE[:-1]):
            with self.subTest(valid=winner == BRIDGE, size=len(winner)), ThreadPoolExecutor(1) as pool, \
                    subprocess.Popen(args, env=self.env, cwd=self.home, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
                try:
                    child.stdin.write(b'a' * 32)
                    child.stdin.flush()
                    for marker in (b'OMHER_PEER_PYTHON', b'OMHER_PEER_PYVER', b'OMHER_PEER_NEED'):
                        self.assertTrue(pool.submit(child.stdout.readline).result(10).startswith(marker))
                    # A second process publishes after NEED and holds the file open without delete sharing.
                    target.write_bytes(winner)
                    with target.open('rb'):
                        out, err = child.communicate(BRIDGE, timeout=10)
                    self.assertEqual(child.returncode, 0 if winner == BRIDGE else 5, (out, err))
                    self.assertIn(b'started' if winner == BRIDGE else b'OMHER_PEER_BAD_COPY', out)
                    self.assertEqual(list(cache.iterdir()), [target])
                    self.assertEqual(target.read_bytes(), winner)
                finally:
                    if child.poll() is None:
                        child.kill()
                    target.unlink(missing_ok=True)

    def test_failed_replace_never_executes_or_leaves_a_partial_file(self):
        cache = self.home / '.omher/peer'
        target = cache / f'omher_bridge-{hashlib.sha256(BRIDGE).hexdigest()[:12]}.py'
        target.mkdir(parents=True)
        code, lines, _ = self.launch('cmd', BRIDGE)
        self.assertNotEqual(code, 0)
        self.assertIn('OMHER_PEER_BAD_COPY', lines)
        self.assertNotIn('started', lines)
        self.assertEqual(list(cache.iterdir()), [target])

    def test_stale_launcher_does_not_hide_a_working_fallback(self):
        missing = self.home / 'old path' / 'python.exe'
        (self.agent / 'hermes.exe').write_bytes(f'MZ\0#!{missing} -I\nPK\x03\x04'.encode())
        code, lines, err = self.launch('cmd', BRIDGE)
        self.assertEqual(code, 0, err)
        self.assertEqual(lines[-1], 'started')

    def test_moved_python_is_not_a_missing_install(self):
        missing = self.home / 'old path' / 'python.exe'
        self.shim.write_text(f'@echo off\n"{missing}" -I\n', encoding='utf-8')
        for shell in ('cmd', 'powershell'):
            with self.subTest(shell=shell):
                code, lines, _ = self.launch(shell, b'')
                self.assertNotEqual(code, 0)
                self.assertEqual(lines, ['OMHER_PEER_PATH'])
        self.env['OMHER_HERMES_PYTHON'] = sys.executable
        self.assertEqual(self.launch('cmd', BRIDGE)[0], 0)

    def test_bad_override_directory_and_truncated_launcher_are_path_errors(self):
        self.shim.unlink()
        directory = self.home / 'local/hermes/hermes-agent/venv/Scripts/python.exe'
        exe = self.agent / 'hermes.exe'
        self.env['OMHER_HERMES_PYTHON'] = str(self.home / 'missing.exe')
        for case in ('override', 'directory', 'truncated'):
            with self.subTest(case=case):
                if case == 'directory':
                    del self.env['OMHER_HERMES_PYTHON']
                    directory.mkdir(parents=True)
                elif case == 'truncated':
                    directory.rmdir()
                    exe.write_bytes(b'MZ')
                code, lines, _ = self.launch('cmd', b'')
                self.assertEqual(code, 3)
                self.assertEqual(lines, ['OMHER_PEER_PATH'])

    def git_discovery(self, env):
        import shutil

        bash = shutil.which('bash.exe', path=str(Path(os.environ['ProgramFiles']) / 'Git/bin'))
        if not bash:
            self.skipTest('requires Git Bash')
        script = (SRC / 'peers.rs').read_text(encoding='utf-8').split(
            'pub const DISCOVER_PYTHON: &str = r#"', 1)[1].split('"#;', 1)[0]
        return subprocess.run([bash, '-c', 'set -u\nPATH=/usr/bin:/bin\n' + script], env=env,
                              capture_output=True, timeout=LAUNCH_LIMIT)

    def test_git_bash_legacy_home_follows_user_profile_without_localappdata(self):
        env = dict(self.env, HOME=str(self.home))
        env.pop('LOCALAPPDATA', None)
        legacy = self.home / '.hermes/bin/hermes.cmd'
        legacy.parent.mkdir(parents=True)
        self.shim.replace(legacy)
        result = self.git_discovery(env)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.decode().splitlines()[0], f'OMHER_PEER_PYTHON {sys.executable}')
        preferred = self.home / 'AppData/Local/hermes/bin/hermes.cmd'
        preferred.parent.mkdir(parents=True)
        # The same real interpreter, spelled differently so the selected shim is observable.
        legacy.write_bytes(f'@echo off\n"{Path(sys.executable).as_posix()}" -I\n'.encode())
        preferred.write_bytes(f'@echo off\n"{sys.executable}" -I\n'.encode())
        result = self.git_discovery(env)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.decode().splitlines()[0], f'OMHER_PEER_PYTHON {sys.executable}')

    def test_windows_discovery_parity(self):
        python = Path(sys.executable)
        exe = self.agent / 'hermes.exe'
        self.shim.unlink()
        for case in ('single', 'utf16', 'utf32', 'cr-only', 'user-home', 'truncated', 'bad-prefix', 'oversize', 'valid',
                     'padded-home', 'padded-pin', 'profile', 'default'):
            with self.subTest(case=case):
                self.env.pop('OMHER_HERMES_PYTHON', None)
                self.env.pop('HERMES_HOME', None)
                exe.unlink(missing_ok=True)
                self.shim.unlink(missing_ok=True)
                home = self.home / 'local/hermes'
                if case in ('truncated', 'bad-prefix', 'oversize', 'valid', 'cr-only'):
                    prefix = b'#x' if case == 'bad-prefix' else b'#!'
                    suffix = b'' if case == 'truncated' else b'\r\nPK\x03\x04'
                    if case == 'cr-only':
                        suffix = b'\rPK\x03\x04'
                    exe.write_bytes(b'MZ\0' + prefix + f'"{python}" -I'.encode() + suffix)
                    if case == 'oversize':
                        with exe.open('ab') as stream:
                            stream.truncate(4194305)
                elif case == 'padded-pin':
                    self.env['OMHER_HERMES_PYTHON'] = f' {python} '
                else:
                    if case == 'padded-home':
                        self.env['HERMES_HOME'] = f' {home} '
                    elif case == 'profile':
                        self.env['HERMES_HOME'] = str(home / 'profiles/demo')
                    elif case == 'default':
                        self.env['HERMES_HOME'] = str(self.home / 'elsewhere')
                    quote = "'" if case == 'single' else '"'
                    self.shim.write_bytes(f'@echo off\r\n{quote}{python}{quote} -I\r\n'.encode(
                        {'utf16': 'utf-16', 'utf32': 'utf-32'}.get(case, 'utf-8')))
                env = self.env.copy()
                if case in ('profile', 'padded-home'):
                    env['LOCALAPPDATA'] = str(self.home / 'empty')
                if case == 'user-home':
                    env.update(LOCALAPPDATA='', HOME=str(self.home))
                    dest = self.home / 'AppData/Local/hermes/bin/hermes.cmd'
                    dest.parent.mkdir(parents=True)
                    self.shim.replace(dest)
                result = self.git_discovery(env)
                script = (SRC / 'peer_windows.ps1').read_text(encoding='utf-8').split('$start =', 1)[0]
                native = subprocess.run(['powershell.exe', '-NoProfile', '-Command', script + '\nWrite-Output $py'],
                                        env=env, capture_output=True, timeout=LAUNCH_LIMIT)
                if case in ('truncated', 'bad-prefix', 'oversize'):
                    for run in (native, result):
                        self.assertEqual(run.returncode, 3, run.stderr)
                        self.assertEqual(run.stdout.strip(), b'OMHER_PEER_PATH')
                else:
                    for run in (native, result):
                        self.assertEqual(run.returncode, 0, run.stderr)
                        selected = run.stdout.decode().splitlines()[0].removeprefix('OMHER_PEER_PYTHON ')
                        self.assertEqual(Path(selected), python)

    def test_git_bash_and_powershell_require_the_same_batch_header(self):
        warm = False
        for header, valid in [('', False), ('rem unrelated\n', False), ('\n@echo off\n', False),
                              ('@echo off\n', True), ('\ufeff@ECHO OFF\r\n\r\n', True)]:
            with self.subTest(header=header):
                self.shim.write_bytes(f'{header}"{sys.executable}" -I\r\n'.encode())
                result = self.git_discovery(self.env)
                code, lines, _ = self.launch('cmd', BRIDGE if valid else b'', warm=warm)
                warm = warm or valid
                self.assertEqual(code, 0 if valid else 3, lines)
                self.assertEqual(result.returncode, code, result.stderr)
                if valid:
                    self.assertTrue(result.stdout.startswith(b'OMHER_PEER_PYTHON '))
                else:
                    self.assertEqual(result.stdout.strip(), b'OMHER_PEER_PATH')
                    self.assertEqual(lines, ['OMHER_PEER_PATH'])

    def test_missing_interpreter_is_explicit(self):
        self.shim.unlink()
        code, lines, _ = self.launch('powershell', b'')
        self.assertNotEqual(code, 0)
        self.assertTrue(any(x.startswith('OMHER_PEER_NO_HERMES') for x in lines), lines)
