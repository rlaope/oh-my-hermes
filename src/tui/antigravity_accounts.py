"""User-selected Antigravity account folders. Only agy may read or write a login."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import os
from pathlib import Path
from queue import Empty
import re
import stat
import sys
import time
from typing import TYPE_CHECKING

from ..version import __version__
from .antigravity_session import AgentError, Frame, require_isolated_agent
from .live_sessions import _locked, _read_regular

if TYPE_CHECKING:
    from .antigravity import Wire

MAIN = 'main'  # agy's own settings and normal login, never managed here


def valid_name(name: object) -> bool:
    return (isinstance(name, str) and name not in ('accounts', 'context')
            and re.fullmatch('[a-z][a-z0-9-]{0,31}', name) is not None)


def root() -> Path:
    # OMH_HOME can be in a repository or removed by uninstall. Neither is a place for a Google login.
    home = os.environ.get('HOME', '')
    if sys.platform != 'linux' or not os.path.isabs(home):
        raise AgentError('Named Antigravity accounts require Linux and an absolute HOME.')
    return Path(home).resolve() / '.omh-antigravity'


def _private(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700


def names() -> list[str]:
    directory = root()
    try:
        if not _private(directory):
            raise AgentError('Antigravity account storage must be a private directory (0700).')
        return [MAIN, *sorted(p.name for p in directory.iterdir()
                              if p.name != MAIN and valid_name(p.name) and _private(p))]
    except FileNotFoundError:
        return [MAIN]
    except OSError as error:
        raise AgentError('Could not list the Antigravity account folders.') from error


_PRIVATE = 'Refusing unsafe Antigravity storage. Use private directories (0700) and an unlinked login file (0600).'
_ISOLATION = 'Could not verify Antigravity account isolation. No named account opened. Use Linux agy 1.6.5, 1.6.6 or 1.6.7.'
_STORAGE = b'Using file-based token storage because AGY_CLI_FORCE_FILE_TOKEN_STORAGE is set'


def has_login(gemini: Path) -> bool:
    """Check only the directory entry. An alias isn't proof of a Google identity or a valid session."""
    try:
        info = (gemini / 'antigravity-cli' / 'antigravity-oauth-token').lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise AgentError(_PRIVATE)
    return True


@contextmanager
def claim(name: str, *, signing_in: bool) -> Iterator[Path]:
    """Only an explicit login creates a folder. Hold it until agy has finished, including any refresh."""
    if name == MAIN or not valid_name(name):
        raise AgentError('Choose a named account other than main.')
    base = root()
    slot = base / name
    gemini = slot / '.gemini'
    home = base.parent.stat()
    if home.st_uid != os.getuid() or home.st_mode & 0o022:
        raise AgentError(_PRIVATE)
    for directory in (base, slot, gemini, gemini / 'antigravity-cli'):
        if signing_in:
            directory.mkdir(mode=0o700, exist_ok=True)
        if not os.path.lexists(directory):
            raise AgentError(f'No account folder for {name}. Press L on the opening screen to sign in.')
        if not _private(directory):
            raise AgentError(_PRIVATE)
    with _locked(slot) as held:
        if not held:
            raise AgentError(f'Antigravity account {name} is busy or unavailable. Close its other visit first.')
        if has_login(gemini) == signing_in:
            if signing_in:
                raise AgentError(f'{name} already has a login. Sign out first or use a different name.')
            raise AgentError(f'No login for {name}. Press L on the opening screen to sign in.')
        yield gemini


def _call(wire: Wire, cancel: Callable[[], bool], method: str, **params: object) -> Frame:
    # Each check or account action uses its own connection: initialize, then exactly one request. No tools.
    number = 1 if method == 'initialize' else 2
    wire.send({'jsonrpc': '2.0', 'id': number, 'method': method, 'params': params})
    deadline = time.monotonic() + (180 if method == 'authenticate' else 20)
    while time.monotonic() < deadline:
        if cancel():
            raise AgentError('Stopped waiting for agy. No chat opened. Check the account before trying again.')
        try:
            reply = wire.incoming.get(timeout=0.05)
        except Empty:
            continue
        if isinstance(reply, AgentError):
            raise reply
        if 'method' in reply and 'id' not in reply:
            continue
        if 'method' in reply or type(reply.get('id')) is not int or reply['id'] != number:
            raise AgentError('Unexpected account response from agy. No chat opened.')
        return reply
    raise AgentError('Timed out waiting for agy. Check the account before trying again.')


def _hello(wire: Wire, cancel: Callable[[], bool]) -> tuple[Frame, str]:
    result = _call(wire, cancel, 'initialize', protocolVersion=1, clientCapabilities={},
                   clientInfo={'name': 'omh', 'version': __version__}).get('result')
    if not isinstance(result, dict) or result.get('protocolVersion') != 1:
        raise AgentError(_ISOLATION)
    return result, require_isolated_agent(result)


def verify(wire: Wire, empty: Path, cancel: Callable[[], bool]) -> str:
    """An empty keyring alone would also refuse the chat. Require positive evidence from the disposable worker."""
    _, version = _hello(wire, cancel)
    error = _call(wire, cancel, 'session/new', cwd=str(empty), mcpServers=[]).get('error')
    if not isinstance(error, dict) or error.get('code') != -32000 or not (empty / 'profile/antigravity-cli').is_dir():
        raise AgentError(_ISOLATION)
    # With --process-per-session it is the worker, not the parent, that selects storage.
    for path in empty.glob('check.log.*'):
        if path.name.removeprefix('check.log.').isdigit() and _STORAGE in (_read_regular(path, 256 * 1024) or b''):
            return version
    raise AgentError(_ISOLATION)


def manage(wire: Wire, signing_in: bool, cancel: Callable[[], bool], checked_version: str) -> None:
    hello, version = _hello(wire, cancel)
    if version != checked_version:
        raise AgentError('The agy version changed after the isolation check. No account action sent.')
    if signing_in:
        methods = hello.get('authMethods')
        if not isinstance(methods, list) or not any(isinstance(m, dict) and m.get('id') == 'oauth-personal' for m in methods):
            raise AgentError('This agy does not offer Google sign-in.')
        reply = _call(wire, cancel, 'authenticate', methodId='oauth-personal')
    else:
        caps = hello.get('agentCapabilities')
        auth = caps.get('auth') if isinstance(caps, dict) else None
        if not isinstance(auth, dict) or not isinstance(auth.get('logout'), dict):
            raise AgentError('This agy does not offer sign-out.')
        reply = _call(wire, cancel, 'logout')
    if not isinstance(reply.get('result'), dict):
        if signing_in:
            raise AgentError('agy could not finish Google sign-in. Use a desktop with a browser and try again.')
        raise AgentError('agy could not confirm sign-out. No chat opened.')
