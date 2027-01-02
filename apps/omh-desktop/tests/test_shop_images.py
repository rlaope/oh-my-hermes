"""Catalog pictures come from allowed hosts, in known formats, without active content."""

import base64
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import shop_cache
import shop_images

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
SVG = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 8 8">{}</svg>'


class TestShopImages(unittest.TestCase):
    def test_only_plain_https_addresses_on_allowed_hosts_are_requested(self):
        hosts = shop_images.APP_HOSTS
        self.assertTrue(shop_images.allowed("https://logos.composio.dev/api/gmail", hosts))
        for url in ("http://logos.composio.dev/a", "https://logos.composio.dev.example.org/a",
                    "https://user@logos.composio.dev/a", "https://logos.composio.dev:8443/a",
                    "https://example.org/?https://logos.composio.dev", "file:///etc/hosts", "https://127.0.0.1/a",
                    "https://logos.composio.dev/a\nb", None, "https://github.com/a.png"):
            with self.subTest(url=url):
                self.assertFalse(shop_images.allowed(url, hosts))
        with patch("shop_images.build_opener") as opener:
            self.assertIsNone(shop_images.fetch("https://example.org/a.png", hosts))
            opener.assert_not_called()
        redirect = shop_images._SameHosts(hosts)
        with self.assertRaises(ValueError):
            redirect.redirect_request(None, None, 302, "", {}, "https://example.org/a.png")

    def test_the_type_comes_from_the_bytes_and_active_svg_is_refused(self):
        self.assertEqual(shop_images.kind(PNG), "image/png")
        doctype = (b'<?xml version="1.0"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
                   b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n')
        good = ('<defs><linearGradient id="a"><stop offset="0"/></linearGradient></defs><path fill="url(#a)" d="M0 0"/>'
                '<use xlink:href="#b"/>')
        for body in (SVG.format(good).encode(), doctype + SVG.format(good).encode()):
            self.assertEqual(shop_images.kind(body), "image/svg+xml")
        for content in ('<script>1</script>', '<path onload="x()"/>', '<foreignObject/>', '<a href="https://example.org"/>',
                        '<image href="https://example.org/a.png"/>', '<use href="data:image/svg+xml;base64,AAAA"/>',
                        '<style>@import url(https://example.org/a.css)</style>', '<path style="fill:url(https://example.org)"/>',
                        '<animate attributeName="href"/>'):
            with self.subTest(content=content):
                self.assertEqual(shop_images.kind(SVG.format(content).encode()), "")
        entity = b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "b">]>' + SVG.format("").encode()
        for body in (entity, b"<html></html>", b"", b"<svg", b"<svg " + b" " * shop_images.SVG_LIMIT + b"/>"):
            self.assertEqual(shop_images.kind(body), "")

    def test_pictures_are_kept_and_a_network_failure_is_asked_again(self):
        url = "https://logos.composio.dev/api/gmail"
        with tempfile.TemporaryDirectory() as home, patch("shop_images.fetch") as fetch:
            def ask():
                return shop_images.images({"HOME": home}, {"gmail": url}, shop_images.APP_HOSTS)["gmail"]

            fetch.return_value = None
            self.assertEqual((ask(), ask(), fetch.call_count), ("", "", 2))
            fetch.return_value = PNG
            shown = "data:image/png;base64," + base64.b64encode(PNG).decode()
            self.assertEqual((ask(), ask(), fetch.call_count), (shown, shown, 3))
            # Something that is not a picture is remembered, so it is not downloaded on every visit.
            fetch.return_value = b""
            other = {"other": url + "2"}
            for _ in range(2):
                self.assertEqual(shop_images.images({"HOME": home}, other, shop_images.APP_HOSTS), {"other": ""})
            self.assertEqual(fetch.call_count, 4)
            self.assertEqual(len(list((shop_cache.folder({"HOME": home}) / "images").iterdir())), 2)


if __name__ == "__main__":
    unittest.main()
