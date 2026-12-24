"""BOUNDARY rule 94: the official ACP registry, read through one pinned HTTPS host, checked, cached in omher's own
folder for a day and served from there while the network is away; agent icons rebuilt from an SVG allow-list."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from symlink_support import CAN_SYMLINK, NO_SYMLINK  # noqa: E402

FIXTURE = (HERE / "fixtures" / "acp_registry.json").read_bytes()


def agent(**over) -> dict:
    a = {"id": "stub-acp", "name": "Stub", "version": "1.0.0", "description": "A stub agent.", "license": "MIT",
         "distribution": {"npx": {"package": "stub-acp@1.0.0", "args": ["--acp"]}}}
    a.update(over)
    return a


def index(*agents: dict) -> bytes:
    return json.dumps({"version": "1.0.0", "agents": list(agents), "extensions": []}).encode()


class FakeConn:
    """http.client.HTTPSConnection stand-in: records where it was pointed, answers `status` with `body`."""
    made: list = []

    def __init__(self, host, port, timeout=None, status=200, body=b"{}"):
        FakeConn.made.append((host, port))
        self.status, self.body, self.sock, self.sent = status, body, None, []

    def connect(self):
        pass

    def request(self, method, path, body=None, headers=None):
        self.sent.append((method, path, headers))

    def getresponse(self):
        conn = self

        class R:
            status = conn.status
            data = memoryview(conn.body)
            at = 0

            def read(self, n):
                chunk = bytes(self.data[self.at:self.at + n])
                self.at += len(chunk)
                return chunk
        return R()

    def close(self):
        pass


def conn_with(status=200, body=b"{}"):
    return lambda host, port, timeout=None: FakeConn(host, port, timeout, status, body)


class RequestIsPinned(unittest.TestCase):
    def setUp(self):
        FakeConn.made = []

    def test_only_the_index_and_icon_paths_go_out(self):
        for path in ("/registry/v1/latest/../../x", "/other.json", "https://evil.example/registry.json",
                     "/registry/v1/latest/UPPER.svg", "/registry/v1/latest/a/b.svg", "//evil.example/x.svg", ""):
            with self.subTest(path=path), mock.patch("http.client.HTTPSConnection", conn_with()):
                with self.assertRaises(ob.BridgeError) as e:
                    ob.acp_registry_request(path)
                self.assertEqual(e.exception.code, "registry_refused")
        self.assertEqual(FakeConn.made, [])

    def test_the_host_is_fixed_whatever_the_path(self):
        with mock.patch("http.client.HTTPSConnection", conn_with(body=FIXTURE)):
            self.assertEqual(ob.acp_registry_request(ob.ACP_REGISTRY_INDEX), FIXTURE)
            ob.acp_registry_request("/registry/v1/latest/goose.svg")
        self.assertEqual(FakeConn.made, [("cdn.agentclientprotocol.com", 443)] * 2)

    def test_a_redirect_or_error_status_is_refused_not_followed(self):
        for status in (301, 302, 307, 404, 500):
            with self.subTest(status=status), mock.patch("http.client.HTTPSConnection", conn_with(status=status, body=b"x")):
                with self.assertRaises(ob.BridgeError) as e:
                    ob.acp_registry_request(ob.ACP_REGISTRY_INDEX)
                self.assertEqual(e.exception.code, "registry_failed")
        self.assertEqual(len(FakeConn.made), 5)

    def test_an_oversize_answer_is_refused(self):
        big = b" " * (ob.ACP_REGISTRY_INDEX_MAX + 10)
        with mock.patch("http.client.HTTPSConnection", conn_with(body=big)):
            with self.assertRaises(ob.BridgeError) as e:
                ob.acp_registry_request(ob.ACP_REGISTRY_INDEX)
        self.assertEqual(e.exception.code, "registry_too_big")
        icon = b"<svg/>" + b" " * ob.ACP_REGISTRY_ICON_MAX
        with mock.patch("http.client.HTTPSConnection", conn_with(body=icon)):
            with self.assertRaises(ob.BridgeError) as e:
                ob.acp_registry_request("/registry/v1/latest/goose.svg")
        self.assertEqual(e.exception.code, "registry_too_big")

    def test_offline_is_its_own_code(self):
        class Down(FakeConn):
            def connect(self):
                raise ConnectionRefusedError("refused")
        with mock.patch("http.client.HTTPSConnection", lambda h, p, timeout=None: Down(h, p)):
            with self.assertRaises(ob.BridgeError) as e:
                ob.acp_registry_request(ob.ACP_REGISTRY_INDEX)
        self.assertEqual(e.exception.code, "registry_unreachable")


class ParseChecksEveryAgent(unittest.TestCase):
    def test_the_real_index_parses_to_display_fields(self):
        agents = ob.parse_acp_registry(FIXTURE)
        self.assertEqual(len(agents), 17)
        goose = next(a for a in agents if a["id"] == "goose")
        self.assertEqual(set(goose), {"id", "name", "version", "description", "license", "website", "repository", "distribution"})
        self.assertEqual(goose["distribution"]["binary"]["darwin-aarch64"]["program"], "goose")
        self.assertEqual(goose["distribution"]["binary"]["darwin-aarch64"]["args"], ["acp"])
        gemini = next(a for a in agents if a["id"] == "gemini")
        self.assertEqual(gemini["distribution"]["npx"], {"package": gemini["distribution"]["npx"]["package"], "args": ["--acp"]})
        self.assertNotIn("icon", goose)  # the icon URL is never taken from the index: omher builds it from the id

    def test_a_bad_id_or_missing_field_drops_that_agent_only(self):
        bad = [agent(id="Upper"), agent(id="../x"), agent(id="-x"), agent(id="a b"), agent(id="x" * 65), agent(id=7),
               agent(name=""), agent(name="x" * 81), agent(version="1 0"), agent(version=None), "not an object"]
        got = ob.parse_acp_registry(index(*bad, agent(id="ok.agent_1")))
        self.assertEqual([a["id"] for a in got], ["ok.agent_1"])

    def test_a_duplicate_id_keeps_the_first(self):
        got = ob.parse_acp_registry(index(agent(name="One"), agent(name="Two")))
        self.assertEqual([a["name"] for a in got], ["One"])

    def test_strings_are_capped_and_links_https_only(self):
        a = ob.parse_acp_registry(index(agent(description="d " * 400, license="L" * 61, website="http://plain.example",
                                              repository="javascript:alert(1)")))[0]
        self.assertLessEqual(len(a["description"]), 300)
        self.assertTrue(a["description"].endswith("…"))
        self.assertEqual((a["license"], a["website"], a["repository"]), ("", "", ""))

    def test_a_shell_shaped_distribution_is_left_out(self):
        dist = {"npx": {"package": "x; rm -rf ~", "args": ["--acp"]},
                "uvx": {"package": "ok-agent==1.0", "args": ["$(id)"]},
                "binary": {"darwin-aarch64": {"cmd": "../../bin/sh", "args": ["acp"]},
                           "linux-x86_64": {"cmd": "./good", "args": ["acp"], "archive": "http://plain.example/a.tgz"},
                           "plan9-mips": {"cmd": "./odd"}}}
        a = ob.parse_acp_registry(index(agent(distribution=dist)))[0]
        self.assertEqual(a["distribution"], {"binary": {"linux-x86_64": {"program": "good", "args": ["acp"], "archive": ""}}})

    def test_malformed_json_or_shape_is_refused(self):
        for raw in (b"{", b"\xff\xfe", b"[]", b'{"agents": {}}', b'"x"'):
            with self.subTest(raw=raw), self.assertRaises(ob.BridgeError) as e:
                ob.parse_acp_registry(raw)
            self.assertEqual(e.exception.code, "registry_bad")


class CacheAndOffline(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.home = Path(self.tmp.name) / ".omher"
        self.calls: list[str] = []

    def tearDown(self):
        self.tmp.cleanup()

    def net(self, body=FIXTURE, fail: str | None = None):
        def fn(path):
            self.calls.append(path)
            if fail:
                raise ob.BridgeError(fail, "x")
            return body
        return fn

    def test_first_read_goes_out_and_is_kept(self):
        r = ob.read_acp_registry(self.home, request_fn=self.net(), now=1000.0)
        self.assertEqual((r["source"], r["stale"], len(r["agents"])), ("network", False, 17))
        self.assertEqual(self.calls, [ob.ACP_REGISTRY_INDEX])
        kept = self.home / "acp-registry" / "registry.json"
        self.assertEqual(kept.read_bytes(), FIXTURE)
        if os.name != "nt":  # Windows has no POSIX mode bits; the cache dir is per-user there already
            self.assertEqual(oct((self.home / "acp-registry").stat().st_mode & 0o777), "0o700")

    def test_a_fresh_cache_answers_without_the_network(self):
        first = ob.read_acp_registry(self.home, request_fn=self.net())
        # A write's filesystem timestamp can be a tick ahead of the wall clock on Windows.
        stamp = (self.home / "acp-registry" / "registry.json").stat().st_mtime
        for age in (0, ob.ACP_REGISTRY_TTL - 1):
            with self.subTest(age=age):
                r = ob.read_acp_registry(self.home, request_fn=self.net(fail="registry_unreachable"), now=stamp + age)
                self.assertEqual((r["source"], r["stale"], r["error"]), ("cache", False, ""))
                self.assertEqual(r["agents"], first["agents"])
                self.assertEqual(self.calls, [ob.ACP_REGISTRY_INDEX])

    def test_expired_and_future_cache_entries_try_the_network_before_offline_fallback(self):
        first = ob.read_acp_registry(self.home, request_fn=self.net())
        stamp = (self.home / "acp-registry" / "registry.json").stat().st_mtime
        for age in (ob.ACP_REGISTRY_TTL, -1):
            with self.subTest(age=age):
                self.calls.clear()
                r = ob.read_acp_registry(self.home, request_fn=self.net(fail="registry_unreachable"), now=stamp + age)
                self.assertEqual((r["source"], r["stale"], r["error"]), ("cache", True, "registry_unreachable"))
                self.assertEqual(r["agents"], first["agents"])
                self.assertEqual(self.calls, [ob.ACP_REGISTRY_INDEX])

    def test_refresh_or_an_old_cache_goes_out_and_offline_serves_the_cache(self):
        ob.read_acp_registry(self.home, request_fn=self.net())
        kept = self.home / "acp-registry" / "registry.json"
        old = kept.stat().st_mtime - ob.ACP_REGISTRY_TTL - 5
        os.utime(kept, (old, old))
        r = ob.read_acp_registry(self.home, request_fn=self.net(fail="registry_unreachable"))
        self.assertEqual((r["source"], r["stale"], r["error"], len(r["agents"])), ("cache", True, "registry_unreachable", 17))
        r = ob.read_acp_registry(self.home, refresh=True, request_fn=self.net(body=index(agent())))
        self.assertEqual([a["id"] for a in r["agents"]], ["stub-acp"])
        self.assertEqual(len(self.calls), 3)

    def test_a_bad_answer_never_replaces_a_good_cache(self):
        ob.read_acp_registry(self.home, request_fn=self.net())
        r = ob.read_acp_registry(self.home, refresh=True, request_fn=self.net(body=b"{not json"))
        self.assertEqual((r["stale"], r["error"], len(r["agents"])), (True, "registry_bad", 17))
        self.assertEqual((self.home / "acp-registry" / "registry.json").read_bytes(), FIXTURE)

    def test_offline_with_no_cache_is_an_error(self):
        with self.assertRaises(ob.BridgeError) as e:
            ob.read_acp_registry(self.home, request_fn=self.net(fail="registry_unreachable"))
        self.assertEqual(e.exception.code, "registry_unreachable")

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_a_symlinked_cache_folder_is_refused(self):
        self.home.mkdir()
        target = Path(self.tmp.name) / "elsewhere"
        target.mkdir()
        (self.home / "acp-registry").symlink_to(target)
        with self.assertRaises(ob.BridgeError) as e:
            ob.read_acp_registry(self.home, request_fn=self.net())
        self.assertEqual(e.exception.code, "unsafe_path")
        self.assertEqual(list(target.iterdir()), [])

    def test_icons_are_sanitized_cached_and_served_offline(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M0 0h24v24z" fill="#000"/></svg>'
        r = ob.read_acp_registry_icon(self.home, "goose", request_fn=self.net(body=svg))
        self.assertEqual(self.calls, ["/registry/v1/latest/goose.svg"])
        self.assertTrue(r["mono"])
        self.assertIn('fill="currentColor"', r["svg"])
        kept = self.home / "acp-registry" / "icons" / "goose.svg"
        old = kept.stat().st_mtime - ob.ACP_REGISTRY_TTL - 5
        os.utime(kept, (old, old))
        again = ob.read_acp_registry_icon(self.home, "goose", request_fn=self.net(fail="registry_unreachable"))
        self.assertEqual(again["svg"], r["svg"])
        none = ob.read_acp_registry_icon(self.home, "vtcode", request_fn=self.net(fail="registry_unreachable"))
        self.assertEqual(none, {"id": "vtcode", "svg": "", "mono": False})
        for bad in ("../x", "A", "", None, "x/y"):
            with self.subTest(bad=bad), self.assertRaises(ob.BridgeError):
                ob.read_acp_registry_icon(self.home, bad, request_fn=self.net())

    def test_the_ops_go_through_the_bridges_injected_request(self):
        b = ob.Bridge(token="t", omher_home=self.home)
        b._acp_registry_request = self.net()
        r = asyncio.run(b.op_acp_registry({}))
        self.assertEqual(len(r["agents"]), 17)
        self.assertIn("acp.registry", b.ops)
        self.assertIn("acp.icon", b.ops)


class SvgSanitizer(unittest.TestCase):
    def clean(self, body: str, attrs: str = 'viewBox="0 0 24 24"') -> dict | None:
        return ob.sanitize_registry_svg(f'<svg xmlns="http://www.w3.org/2000/svg" {attrs}>{body}</svg>'.encode())

    def test_scripts_handlers_and_foreign_content_are_dropped(self):
        r = self.clean('<script>alert(1)</script><foreignObject><div xmlns="http://www.w3.org/1999/xhtml">x</div>'
                       '</foreignObject><image href="https://evil.example/a.png"/><use href="#a"/><style>*{}</style>'
                       '<a href="javascript:x"><path d="M1 1"/></a><animate attributeName="x"/>'
                       '<path d="M0 0L1 1" onclick="alert(1)" style="fill:red" class="c" fill="#000"/>',
                       attrs='viewBox="0 0 24 24" onload="alert(1)"')
        svg = r["svg"]
        for word in ("script", "foreignObject", "image", "use", "style", "onload", "onclick", "href", "animate", "class", "<a"):
            self.assertNotIn(word, svg, word)
        self.assertEqual(svg, '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M0 0L1 1" fill="currentColor"></path></svg>')

    def test_external_references_are_dropped_local_ones_kept(self):
        r = self.clean('<defs><linearGradient id="g"><stop offset="0" stop-color="#f00"/></linearGradient></defs>'
                       '<path d="M0 0" fill="url(#g)"/><path d="M1 1" fill="url(https://evil.example/x.svg#g)"/>'
                       '<path d="M2 2" xlink:href="https://evil.example" xmlns:xlink="http://www.w3.org/1999/xlink"/>')
        self.assertIn('fill="url(#g)"', r["svg"])
        self.assertNotIn("evil", r["svg"])
        self.assertFalse(r["mono"])  # a coloured icon keeps its colours

    def test_entities_and_internal_doctypes_are_refused_a_plain_doctype_is_dropped(self):
        xxe = b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg xmlns="http://www.w3.org/2000/svg"><text>&x;</text></svg>'
        self.assertIsNone(ob.sanitize_registry_svg(xxe))
        bomb = b'<!DOCTYPE svg [<!ELEMENT svg ANY>]><svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>'
        self.assertIsNone(ob.sanitize_registry_svg(bomb))
        plain = (b'<?xml version="1.0" standalone="no"?><!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
                 b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd"><svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>')
        self.assertEqual(ob.sanitize_registry_svg(plain)["svg"], '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"></path></svg>')

    def test_not_svg_or_empty_is_none(self):
        for raw in (b"", b"not xml", b"<html><body/></html>", b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
                    b'<svg xmlns="http://www.w3.org/2000/svg"><script>x</script></svg>', b"\xff\xfe<svg/>",
                    b'<svg xmlns="http://www.w3.org/2000/svg">' + b'<g>' * 3000 + b'</g>' * 3000 + b'</svg>'):
            with self.subTest(raw=raw[:30]):
                self.assertIsNone(ob.sanitize_registry_svg(raw))

    def test_black_single_colour_becomes_current_color(self):
        r = self.clean('<path d="M0 0" fill="black"/><path d="M1 1" stroke="#000000" fill="none"/>')
        self.assertTrue(r["mono"])
        self.assertNotIn("#000", r["svg"])
        self.assertNotIn('"black"', r["svg"])
        self.assertEqual(r["svg"].count("currentColor"), 2)

    def test_every_real_icon_survives(self):
        icons = json.loads((HERE.parents[1] / "e2e" / "fixtures" / "acp-registry-icons.json").read_text(encoding="utf-8"))
        for aid, icon in icons.items():
            with self.subTest(aid=aid):
                again = ob.sanitize_registry_svg(icon["svg"].encode())
                self.assertEqual(again, icon)  # sanitizing a sanitized icon changes nothing


if __name__ == "__main__":
    unittest.main()
