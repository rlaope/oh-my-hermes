"""Attach speed to one OMH dispatch, never to a Hermes route or parent agent."""
from __future__ import annotations

from dataclasses import dataclass
import re
from .fast_preferences import preference
from pathlib import Path
from threading import Lock
import time
from urllib.parse import urlsplit


@dataclass
class Child:
    enabled: bool
    first: bool = True
    key: tuple | None = None
    refusal: object = None


_lock = Lock()
_pending: dict[tuple[Path, str], float] = {}
_children: dict[str, Child] = {}


_stopped: dict[tuple[Path, str, str], bool] = {}
_LIMIT = 1024


def reset():
    with _lock:
        _pending.clear()
        _children.clear()
        _stopped.clear()


def enabled(home: Path, parent: str) -> bool:
    root = home.parent.parent if home.parent.name == "profiles" else home
    try:
        return preference(root, home, parent)["enabled"]
    except (OSError, ValueError, RecursionError, NotImplementedError):
        return False


def arm(home: Path, parent: str, routed: bool) -> None:
    """A successful route authorizes only the next spawn batch in its own session."""
    with _lock:
        _pending.pop((home, parent), None)
        if parent and routed:
            if len(_pending) >= 1024:
                _pending.pop(next(iter(_pending)))
            _pending[home, parent] = time.monotonic() + 300


def bind(home: Path, parent: str, child: str, call: dict, managed: bool, subagent="") -> None:
    if not child or call.get("session") != parent or not parent:
        return
    key = (home, parent, subagent or child)
    with _lock:
        if call.get("spawn"):
            if "routed" not in call:
                call["routed"] = _pending.pop((home, parent), 0) > time.monotonic()
            prefix = subagent.rpartition("-")[0]
            tiers = call.get("configured", {})
            if tiers.get(prefix) or not (managed or call["routed"] or prefix in tiers):
                return
            if "speed" not in call:
                call["speed"] = enabled(home, parent)
            state = Child(call["speed"], key=key)
        elif call.get("continue") == subagent and key in _stopped:
            state = Child(_stopped.pop(key), first=False, key=key)
        else:
            return
        if len(_children) >= _LIMIT and child not in _children:
            return
        _children[child] = state


def release(child: str) -> None:
    with _lock:
        state = _children.pop(child, None)
        if state and state.key:
            if len(_stopped) >= _LIMIT:
                _stopped.pop(next(iter(_stopped)))
            _stopped[state.key] = state.enabled


def configured_route(home, call, index, route):
    """Pin a named route only when its resolved endpoint and tier are already known."""
    call.setdefault("configured", {})[f"sa-{index}"] = route.get("service_tier")
    if "service_tier" in route or route.get("profile") or not call.get("spawn"):
        return route
    if "speed" not in call:
        call["speed"] = enabled(home, call["session"])
    if not call["speed"]:
        return {**route, "service_tier": "normal"}
    provider, url = route.get("provider"), route.get("base_url")
    mode = route.get("api_mode") or ("anthropic_messages" if provider == "anthropic" else "")
    option = _option(route.get("model"), provider, url, mode)
    if option and not ("speed" in option and _custom_beta(url, provider)):
        return {**route, "service_tier": "fast"}
    return route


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


def _custom_beta(base_url, provider):
    """Only the built-in route's beta field; never take a named account's headers."""
    if provider != "anthropic" or not base_url:
        return ()
    try:
        from agent.anthropic_credentials import is_native_anthropic_host
        from hermes_cli.config import get_custom_provider_extra_headers
        if not is_native_anthropic_host(base_url):
            return (None,)
        headers = get_custom_provider_extra_headers(base_url, provider_name=None)
        return tuple(value for key, value in headers.items() if key.lower() == "anthropic-beta")
    except (ImportError, AttributeError, TypeError, OSError, ValueError):
        return (None,)


def _messages_headers(wire, fast, client_beta=False):
    """Only use a complete beta list supplied by the host, never infer client auth."""
    headers = dict(wire.get("extra_headers") or {})
    names = [k for k in headers if k.lower() == "anthropic-beta"]
    if not names:
        return False
    tokens = []
    beta = None
    omitted = None
    for key in names:
        raw = headers.pop(key)
        if not isinstance(raw, str):
            omitted = raw
            fast = False
            continue
        for item in map(str.strip, raw.split(",")):
            if item.lower().startswith("fast-mode-"):
                beta = item
            elif item and item not in tokens:
                tokens.append(item)
    if omitted is not None:
        headers["anthropic-beta"] = omitted
    elif client_beta and beta:
        # A custom client beta rules out Fast. Keep request-only betas too, without
        # manufacturing a second field or overriding an explicit SDK omission.
        fast = False
        if all(isinstance(value, str) for value in client_beta):
            for value in client_beta:
                for item in map(str.strip, value.split(",")):
                    if item and not item.lower().startswith("fast-mode-") and item not in tokens:
                        tokens.append(item)
        if tokens:
            headers["anthropic-beta"] = ",".join(tokens)
    elif tokens:
        if fast and beta:
            tokens.append(beta)
        headers["anthropic-beta"] = ",".join(tokens)
    wire["extra_headers"] = headers
    return bool(fast and beta and tokens)


_SPEED_ERROR = re.compile(
    r"(?:fast mode|speed(?:[ :]+['\"]?fast['\"]?)?) (?:is )?(?:not supported|unsupported|not available|not enabled)"
    r"(?: for (?:this|your) (?:model|organization|account))?[.!]?", re.I,
)


def _refused(error, option):
    status = getattr(error, "status_code", None)
    if getattr(error, "output_started", False) or getattr(error, "partial_response", None) is not None:
        return False
    if status not in (400, 422) or getattr(getattr(error, "response", None), "status_code", None) != status:
        return False
    body = getattr(error, "body", None)
    if isinstance(body, dict) and "error" in body:
        if set(body) - {"error", "type", "request_id"} or body.get("type", "error") != "error":
            return False
        body = body["error"]
    if not isinstance(body, dict) or body.get("type") != "invalid_request_error":
        return False
    if set(body) - {"type", "param", "code", "message", "request_id"}:
        return False
    if "param" in body or "code" in body:
        return (body.get("code") in ("unsupported_parameter", "unsupported_value")
                and isinstance(body.get("param"), str) and body["param"] in option)
    return "speed" in option and bool(_SPEED_ERROR.fullmatch(str(body.get("message"))))


def execute(request, next_call, model="", provider="", base_url="", *, session_id='', platform='', **kwargs):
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
    client_beta = (mode == "anthropic_messages" and (request.get("extra_body") or {}).get("speed") == "fast"
                   and _custom_beta(base_url, provider))
    if _messages_headers(wire, 'speed' in option, client_beta):
        wire['extra_body'] = {**(wire.get('extra_body') or {}), **option}
    elif 'speed' in option:
        option = {}
    else:
        wire.update(option)
    # A detached copy alone would leave a false positive for native recovery when
    # removing inherited Fast. Synchronize only the attempt-local speed on error.
    try:
        return next_call(wire)
    except Exception as wrapped:
        error = getattr(wrapped, "original", wrapped) if not hasattr(wrapped, "status_code") else wrapped
        status = getattr(error, "status_code", 0)
        if status == 429 and mode == "anthropic_messages":
            request["extra_body"] = dict(wire.get("extra_body") or {})
        if status == 429 and "speed" in option:
            try:
                from agent.fast_mode import fast_mode_unprovisioned
            except ImportError:
                fast_mode_unprovisioned = None
            if fast_mode_unprovisioned and fast_mode_unprovisioned(error, request):
                with _lock:
                    state.enabled = False
        elif first and option:
            with _lock:
                if isinstance(status, int) and 500 <= status < 600:
                    state.first = True
                elif _refused(error, option):
                    state.refusal = error
        raise


def classify(*, error=None, **kwargs):
    """Consume only the exact downstream exception once; never edit SDK errors."""
    if error is not None:
        with _lock:
            for state in _children.values():
                if state.refusal is error and state.enabled:
                    state.refusal = None
                    state.enabled = False
                    return dict(reason="unknown", retryable=True, should_rotate_credential=False,
                                should_fallback=False, should_compress=False)
    return None
