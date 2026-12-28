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


def _option(model, provider, base_url, api_mode):
    if not model or not provider or not base_url:
        return {}
    try:
        from hermes_cli.models import resolve_fast_mode_overrides
        route = urlsplit(base_url)
        if (route.scheme != 'https' or not route.hostname or route.username is not None
                or route.port not in (None, 443)):
            return {}
        option = resolve_fast_mode_overrides(model, provider=provider, base_url=base_url, tier='priority')
        if option == {'service_tier': 'priority'} and api_mode in ('', 'chat_completions', 'codex_responses'):
            return option
        if (api_mode == 'anthropic_messages' and provider == 'anthropic'
                and option == {'speed': 'fast'}):
            return option
    except (ImportError, ValueError, TypeError, AttributeError):
        return {}
    return {}


def _messages_headers(wire, fast):
    """Remove inherited Fast betas and opt in without replacing client defaults."""
    headers = dict(wire.get('extra_headers') or {})
    explicit = False
    for key, value in list(headers.items()):
        if key.lower() != 'anthropic-beta':
            continue
        if not isinstance(value, str):
            fast = False  # SDK omission sentinel: do not override it.
            continue
        tokens = [part.strip() for part in value.split(',')]
        keep = [token for token in tokens if not token.lower().startswith('fast-mode-')]
        if not any(keep):
            del headers[key]
            continue
        if len(keep) != len(tokens):
            headers[key] = ','.join(keep)
        explicit = explicit or key == 'anthropic-beta'
    if 'extra_headers' in wire:
        wire['extra_headers'] = headers
    if not fast:
        return False
    try:
        from agent.anthropic_adapter import _FAST_MODE_BETA
        if explicit:
            # Hermes already built the complete auth-specific list for this request.
            headers['anthropic-beta'] += ',' + _FAST_MODE_BETA
        else:
            # Otherwise that list exists only on the client. Send an additional
            # list field. The SDK merges dicts before HTTP case normalization;
            # refuse Fast if it would clobber the lowercase client default.
            from anthropic._base_client import merge_headers
            key = 'Anthropic-Beta'
            if len(merge_headers({'anthropic-beta': 'a'}, {key: 'b'})) != 2:
                return False
            headers[key] = ','.join(filter(None, (headers.get(key), _FAST_MODE_BETA)))
    except (ImportError, TypeError, AttributeError):
        return False
    wire['extra_headers'] = headers
    return True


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
    actual = wire.get('model', model)
    if isinstance(wire.get('extra_body'), dict):
        wire['extra_body'] = clean(wire['extra_body'])
        actual = wire['extra_body'].get('model', actual)
    mode = kwargs.get('api_mode', '')
    option = _option(actual, provider, base_url, mode) if state.enabled and model else {}
    if actual != model and option and option != _option(model, provider, base_url, mode):
        option = {}
    if _messages_headers(wire, 'speed' in option):
        wire['extra_body'] = {**(wire.get('extra_body') or {}), **option}
    elif 'speed' in option:
        option = {}
    else:
        wire.update(option)
    try:
        return next_call(wire)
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
                and isinstance(body.get('param'), str) and body['param'] in option
                and set(body) <= {'type', 'param', 'code', 'message', 'request_id'}):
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
