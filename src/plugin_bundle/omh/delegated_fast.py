"""Attach speed to one OMH dispatch, never to a Hermes route or parent agent."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from threading import Lock
import time
from urllib.parse import urlsplit


@dataclass
class Child:
    enabled: bool
    first: bool = True


_lock = Lock()
_pending: dict[tuple[Path, str], float] = {}
_children: dict[str, Child] = {}


def enabled(home: Path, parent: str) -> bool:
    root = home.parent.parent if home.parent.name == 'profiles' else home
    digest = hashlib.sha256(parent.encode()).hexdigest()
    for path in (home / f'omh-fast-{digest}.json', home / 'omh-fast-bot.json', root / 'omh-fast-global.json'):
        try:
            if path.is_symlink():
                return False
            if not path.exists():
                continue
            if not path.is_file() or path.stat().st_size > 128:
                return False
            data = json.loads(path.read_text(encoding='utf-8'))
            return isinstance(data, dict) and data.get('schema') == 'omh_fast/v1' and data.get('enabled') is True
        except (OSError, ValueError, RecursionError):
            return False
    return False


def arm(home: Path, parent: str, routed: bool) -> None:
    """A successful route authorizes only the next spawn batch in its own session."""
    with _lock:
        _pending.pop((home, parent), None)
        if parent and routed:
            if len(_pending) >= 1024:
                _pending.pop(next(iter(_pending)))
            _pending[home, parent] = time.monotonic() + 300


def bind(home: Path, parent: str, child: str, call: dict, managed: bool) -> None:
    if call.get('session') != parent or not call.get('spawn'):
        return
    with _lock:
        if 'routed' not in call:
            call['routed'] = _pending.pop((home, parent), 0) > time.monotonic()
        if not (managed or call['routed']):
            return
        if 'speed' not in call:
            call['speed'] = enabled(home, parent)
        _children[child] = Child(call['speed'])


def release(child: str) -> None:
    with _lock:
        _children.pop(child, None)


def _option(model, provider, base_url):
    if not model or not provider:
        return {}
    try:
        from hermes_cli.models import resolve_fast_mode_overrides
        if base_url and urlsplit(base_url).scheme != 'https':
            return {}
        option = resolve_fast_mode_overrides(model, provider=provider, base_url=base_url, tier='priority')
        # Only the priority wire shape is self-contained. Native Messages also
        # needs an account-specific beta header that this boundary cannot rebuild.
        if option == {'service_tier': 'priority'}:
            return option
    except (ImportError, ValueError, TypeError, AttributeError):
        return {}
    return {}


def execute(request, next_call, model, provider, base_url, *, session_id='', platform='', **kwargs):
    if platform != 'subagent' or not isinstance(request, dict):
        return next_call()
    with _lock:
        state = _children.get(session_id)
        if state is not None:
            first, state.first = state.first, False
    if state is None:
        return next_call()
    # Parent speed can arrive in either location. Do not mutate shared dictionaries.
    def clean(body):
        return {k: v for k, v in body.items() if k not in ('service_tier', 'speed')}

    wire = clean(request)
    if isinstance(wire.get('extra_body'), dict):
        wire['extra_body'] = clean(wire['extra_body'])
    option = _option(model, provider, base_url) if state.enabled else {}
    try:
        return next_call({**wire, **option})
    except Exception as wrapped:
        # Hermes unwraps downstream errors before classification. Mark only this exact
        # exception, never match another child's error by its model or message.
        error = wrapped.__cause__ or wrapped
        body = getattr(error, 'body', None)
        if isinstance(body, dict):
            body = body.get('error', body)
        if (first and option and getattr(error, 'status_code', None) in (400, 422)
                and getattr(getattr(error, 'response', None), 'status_code', None) == error.status_code
                and isinstance(body, dict) and body.get('type') == 'invalid_request_error'
                and body.get('code') in ('unsupported_parameter', 'unsupported_value')
                and body.get('param') in option):
            error._omh_fast_refusal = state
        raise


def classify(*, error=None, **kwargs):
    """The host owns the retry loop. Never call next_call twice or re-spawn a task."""
    state = getattr(error, '_omh_fast_refusal', None)
    if isinstance(state, Child) and state.enabled:
        state.enabled = False
        return dict(reason='unknown', retryable=True, should_rotate_credential=False,
                    should_fallback=False, should_compress=False)
    return None
