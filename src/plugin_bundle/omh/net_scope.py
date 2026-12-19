"""Tailscale address and MagicDNS name checks shared by the local-model and mobile-pair paths.

Standalone stdlib-only bundle module (no ``omh.*`` imports, no network calls).

Tailscale puts nodes on two address ranges, IPv4 ``100.64.0.0/10`` (shared with carrier-grade NAT,
so the range alone is not proof of Tailscale) and IPv6 ``fd7a:115c:a1e0::/48``, and gives each node a
MagicDNS name under ``ts.net``. One helper keeps the three copies of the IPv4-only range check from
drifting apart (``local_runtime.is_local_base_url``, ``delegation_backend_mode._local_host`` and
``surfaces.mobile_pair.host_candidates``).
"""

from __future__ import annotations

import ipaddress
import re

TAILSCALE_IPV4: ipaddress.IPv4Network = ipaddress.IPv4Network("100.64.0.0/10")
TAILSCALE_IPV6: ipaddress.IPv6Network = ipaddress.IPv6Network("fd7a:115c:a1e0::/48")
TAILSCALE_DOMAIN = ".ts.net"
_HOSTNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$")

_IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


def _parse_address(value: object) -> _IPAddress | None:
    if isinstance(value, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        return value
    text = str(value or "").strip().strip("[]").lower()
    if not text:
        return None
    if ":" in text:
        # An IPv6 literal may carry a scope id (`fe80::1%en0`); it never changes which range the address is in.
        text = text.split("%", 1)[0]
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def is_tailscale_address(value: object) -> bool:
    """True when ``value`` is a Tailscale IP: IPv4 ``100.64.0.0/10`` or IPv6 ``fd7a:115c:a1e0::/48``.

    Accepts an ``ipaddress`` object or a string literal (bracketed or not). Anything else is False.
    """
    address = _parse_address(value)
    if address is None:
        return False
    if isinstance(address, ipaddress.IPv4Address):
        return address in TAILSCALE_IPV4
    return address in TAILSCALE_IPV6


def is_tailscale_hostname(value: object) -> bool:
    """True when ``value`` is a Tailscale MagicDNS name: a host name ending in ``.ts.net``.

    Case and a trailing dot are ignored (``GPU.tail1234.ts.net.`` is a Tailscale name). A look-alike
    such as ``evil.ts.net.example.com`` is not.
    """
    name = str(value or "").strip().lower().rstrip(".")
    if not name.endswith(TAILSCALE_DOMAIN) or len(name) <= len(TAILSCALE_DOMAIN):
        return False
    label = name[: -len(TAILSCALE_DOMAIN)]
    return bool(label) and len(name) <= 253 and bool(_HOSTNAME_RE.match(name))
