"""Profile-scoped and loopback probes for `omh local-setup` (a scoped network client bridge).

`omh local-setup` asks local LLM runtimes (Ollama, llama.cpp, LM Studio,
vLLM/MLX) on this machine which models they serve. This module is the only
place that does it, and only `commands/local_setup.py` imports it:

* default discovery uses plain `http` to a loopback host (`127.0.0.1`, `localhost`, `::1`) only;
  any other host or scheme raises `ValueError` before a connection opens;
* a separate explicit Tailscale option check allows one HTTP(S) model-list GET;
* proxies off (`ProxyHandler({})`), every 3xx refused, a short socket timeout;
* the reply is bounded to `MAX_RESPONSE_BYTES` and parsed as JSON.

Documented as a scoped exception in AGENTS.md.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ..plugin_bundle.omh.net_scope import is_tailscale_address, is_tailscale_hostname

MAX_RESPONSE_BYTES = 256 * 1024
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        raise ValueError(f"redirect refused ({code}) from runtime probe")


def _require_loopback(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "http":
        raise ValueError(f"loopback probe needs an http URL, got scheme {parts.scheme!r}")
    if (parts.hostname or "").casefold() not in LOOPBACK_HOSTS:
        raise ValueError(f"loopback probe refuses non-loopback host {parts.hostname!r}")


def probe_loopback_json(url: str, timeout_s: float, payload: dict[str, Any] | None = None) -> Any:
    """GET (or POST JSON when `payload` is given) a loopback URL and return parsed JSON; raises on failure."""
    _require_loopback(url)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(url, data=data, method="POST" if data is not None else "GET")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    opener = build_opener(ProxyHandler({}), _NoRedirectHandler())
    with opener.open(request, timeout=timeout_s) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError(f"loopback probe reply exceeds {MAX_RESPONSE_BYTES} bytes")
    return json.loads(body.decode("utf-8"))


def tailnet_models_url(base_url: str) -> str:
    """Accept only an explicit Tailscale provider root or OpenAI-compatible /v1 base."""
    if (not base_url.isascii() or not base_url.isprintable()
            or any(char in base_url for char in " @?#%\\")):
        raise ValueError("invalid Tailscale base URL")
    parts = urlsplit(base_url)
    host = parts.hostname or ""
    if (parts.scheme not in {"http", "https"} or parts.port == 0 or parts.netloc.endswith(":")
            or parts.path not in {"", "/", "/v1", "/v1/"}
            or not (is_tailscale_address(host) or is_tailscale_hostname(host))):
        raise ValueError("expected a Tailscale host and a runtime base URL")
    authority = f"[{host}]" if ":" in host else host
    if parts.port is not None:
        authority += f":{parts.port}"
    if parts.netloc.lower() != authority:
        raise ValueError("invalid Tailscale authority")
    return f"{parts.scheme}://{authority}{parts.path.rstrip('/')}/models"


def probe_tailnet_models(base_url: str, timeout_s: float) -> Any:
    """One anonymous model-list GET. No redirects, proxy, prompt, or config writes."""
    request = Request(tailnet_models_url(base_url), method="GET")
    opener = build_opener(ProxyHandler({}), _NoRedirectHandler())
    with opener.open(request, timeout=min(2.0, timeout_s)) as response:
        if response.status != 200:
            raise ValueError("unexpected model list status")
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("model list reply too large")
    return json.loads(body.decode("utf-8"))
