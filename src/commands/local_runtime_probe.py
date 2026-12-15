"""Loopback-only HTTP probe for `omh local-setup` (a scoped network client bridge).

`omh local-setup` asks local LLM runtimes (Ollama, llama.cpp, LM Studio,
vLLM/MLX) on this machine which models they serve. This module is the only
place that does it, and only `commands/local_setup.py` imports it:

* plain `http` to a loopback host (`127.0.0.1`, `localhost`, `::1`) only;
  any other host or scheme raises `ValueError` before a connection opens;
* proxies off (`ProxyHandler({})`), every 3xx refused, a short socket timeout;
* the reply is bounded to `MAX_RESPONSE_BYTES` and parsed as JSON.

Documented as a scoped exception in AGENTS.md.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_RESPONSE_BYTES = 256 * 1024
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        raise ValueError(f"redirect refused ({code}) from loopback probe")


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
