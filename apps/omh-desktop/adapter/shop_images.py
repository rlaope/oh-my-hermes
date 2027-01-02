"""Fetch catalog pictures for the Apps & plugins screen and hand them over as data: URLs.

The window may not load remote images. Addresses come only from a catalog this
adapter read itself, never from the window, and every redirect has to stay on
the same allowed hosts.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
import struct
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
import xml.etree.ElementTree as ElementTree

import shop_cache

BATCH = 24
# A full banner can be 2 MB, and one answer has to stay under the window's 16 MB line.
BANNER_BATCH = 4
TIMEOUT = 8
RASTER_LIMIT = 2 * 1024 * 1024
SVG_LIMIT = 128 * 1024
# A small file can unpack to gigabytes. Banners in the catalog are up to 2400 wide.
SIDE_LIMIT = 8192
PIXEL_LIMIT = 16_000_000
KEEP_SECONDS = 30 * 24 * 3600
RETRY_SECONDS = 24 * 3600
KEEP_FILES = 600

APP_HOSTS = ("logos.composio.dev",)
PLUGIN_HOSTS = ("github.com", "raw.githubusercontent.com", "gist.githubusercontent.com",
                "user-images.githubusercontent.com", "avatars.githubusercontent.com",
                "private-user-images.githubusercontent.com", "camo.githubusercontent.com",
                "objects.githubusercontent.com", "media.githubusercontent.com")

_SVG = "{http://www.w3.org/2000/svg}"
_ELEMENTS = frozenset("""
svg g defs title desc metadata path rect circle ellipse line polyline polygon text tspan use symbol image style
clipPath mask pattern marker linearGradient radialGradient stop filter feBlend feColorMatrix feComponentTransfer
feComposite feDropShadow feFlood feFuncA feFuncB feFuncG feFuncR feGaussianBlur feMerge feMergeNode feMorphology
feOffset feTile feTurbulence
""".split())
_DOCTYPE = (b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
            b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">')
_EMBEDDED = re.compile(r"data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=\s]+")
_OUTSIDE = re.compile(r"@import|expression\s*\(|javascript:|url\(\s*(?!['\"]?#)", re.I)


def allowed(url, hosts):
    if not isinstance(url, str) or len(url) > 2000 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme == "https" and parts.hostname in hosts and parts.port in (None, 443)
                and parts.username is None and parts.password is None)
    except ValueError:
        return False


def _safe_svg(body):
    # <img> already runs no script and loads nothing from an SVG. Refuse one
    # that would try, so the same bytes stay harmless wherever they end up.
    # The standard SVG 1.1 doctype defines no entity of its own; no other is read.
    body = body.replace(_DOCTYPE, b"", 1)
    if len(body) > SVG_LIMIT or b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        return False
    try:
        root = ElementTree.fromstring(body)
    except (ElementTree.ParseError, ValueError, LookupError):
        return False
    if root.tag != _SVG + "svg":
        return False
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        # Editors leave private metadata elements behind. They draw nothing.
        if node.tag.startswith(_SVG) and node.tag[len(_SVG):] not in _ELEMENTS:
            return False
        if not node.tag.startswith("{"):
            return False
        if node.tag == _SVG + "style" and _OUTSIDE.search(node.text or ""):
            return False
        for name, value in node.attrib.items():
            local = name.rpartition("}")[2].lower()
            if local.startswith("on") or _OUTSIDE.search(value):
                return False
            if local in ("href", "src") and not value.startswith("#"):
                try:
                    if not _EMBEDDED.fullmatch(value) or not _raster(base64.b64decode(value.partition(",")[2])):
                        return False
                except ValueError:
                    return False
    return True


def _jpeg_size(body):
    at = 2
    while body[at:at + 1] == b"\xff":
        marker = body[at + 1]
        if marker == 0xFF:  # padding before a marker
            at += 1
        elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack_from(">HH", body, at + 5)
            return width, height
        else:
            at += 2 + struct.unpack_from(">H", body, at + 2)[0]
    return 0, 0


def _webp_size(body):
    if body[12:16] == b"VP8X":
        return int.from_bytes(body[24:27], "little") + 1, int.from_bytes(body[27:30], "little") + 1
    if body[12:16] == b"VP8L":
        bits = struct.unpack_from("<I", body, 21)[0]
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    if body[12:16] == b"VP8 ":
        width, height = struct.unpack_from("<HH", body, 26)
        return width & 0x3FFF, height & 0x3FFF
    return 0, 0


def _raster(body):
    """The type of a picture whose header names a size worth decoding."""
    try:
        if body.startswith(b"\x89PNG\r\n\x1a\n"):
            mime, size = "image/png", struct.unpack_from(">II", body, 16)
        elif body.startswith(b"\xff\xd8\xff"):
            mime, size = "image/jpeg", _jpeg_size(body)
        elif body[:4] == b"RIFF" and body[8:12] == b"WEBP":
            mime, size = "image/webp", _webp_size(body)
        elif body[:6] in (b"GIF87a", b"GIF89a"):
            mime, size = "image/gif", struct.unpack_from("<HH", body, 6)
        else:
            return ""
    except (struct.error, IndexError):
        return ""
    width, height = size
    return mime if 0 < width <= SIDE_LIMIT and 0 < height <= SIDE_LIMIT and width * height <= PIXEL_LIMIT else ""


def kind(body):
    """The type is read from the bytes. A server's own label is not trusted."""
    if mime := _raster(body):
        return mime
    if body.lstrip(b"\xef\xbb\xbf \t\r\n")[:5].lower() in (b"<svg ", b"<?xml", b"<svg\n", b"<svg>") and _safe_svg(body):
        return "image/svg+xml"
    return ""


class _SameHosts(HTTPRedirectHandler):
    max_redirections = 3

    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, request, response, code, message, headers, url):
        if not allowed(url, self.hosts):
            raise ValueError("The picture moved to a host that is not allowed.")
        return super().redirect_request(request, response, code, message, headers, url)


def fetch(url, hosts):
    if not allowed(url, hosts):
        return None
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; desktop-client)", "Accept": "image/*"})
    try:
        with build_opener(_SameHosts(hosts), HTTPSHandler()).open(request, timeout=TIMEOUT) as response:
            body = response.read(RASTER_LIMIT + 1)
    except HTTPError as exc:
        # Gone is an answer. Anything else may work later.
        return b"" if exc.code in (404, 410) else None
    except (OSError, ValueError):
        return None
    return body if len(body) <= RASTER_LIMIT and kind(body) else b""


def _trim(root):
    try:
        files = sorted(root.iterdir(), key=lambda path: path.stat().st_mtime)
        for path in files[:-KEEP_FILES]:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def images(env, ids, addresses, hosts):
    """Return {id: data URL} for at most one batch of ids, looked up in {id: address}.

    An id without an address, or whose address has no usable picture, gives "". One that could
    not be reached is left out, so the window may ask for it again.
    """
    root = shop_cache.folder(env) / "images"

    def one(url):
        path = root / hashlib.sha256(url.encode()).hexdigest()
        body = None
        try:
            age = time.time() - path.stat().st_mtime
            if age < (KEEP_SECONDS if path.stat().st_size else RETRY_SECONDS):
                body = shop_cache.read(path, RASTER_LIMIT)
        except OSError:
            pass
        if body is None:
            body = fetch(url, hosts)
            # None means the network failed: ask again next time. An empty file
            # remembers an address that answered with something unusable.
            if body is None:
                return None
            shop_cache.write(path, body)
        mime = kind(body) if body else ""
        return f"data:{mime};base64,{base64.b64encode(body).decode()}" if mime else ""

    chosen = dict(list(addresses.items())[:BATCH])
    with ThreadPoolExecutor(max_workers=8) as pool:
        found = dict(zip(chosen, pool.map(one, chosen.values()), strict=True))
    _trim(root)
    none = {key: "" for key in ids if isinstance(key, str) and key not in addresses}
    return none | {key: picture for key, picture in found.items() if picture is not None}
