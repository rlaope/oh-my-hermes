"""Catalog pictures come from allowed hosts, in known formats, without active content."""

import base64
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import shop_cache
import shop_images



def png(width, height):
    return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", width, height) + b"\x08\x06\0\0\0"


PNG = png(8, 8)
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

    def test_a_small_file_that_unpacks_to_a_huge_picture_is_refused(self):
        def jpeg(width, height):
            return (b"\xff\xd8\xff\xe0\0\x04ab\xff\xff\xc4\0\x02\xff\xc2\0\x11\x08" + struct.pack(">HH", height, width) + b"\x03")

        def webp(chunk, body):
            return b"RIFF\0\0\0\0WEBP" + chunk + b"\0\0\0\0" + body

        kinds = {
            "image/png": png, "image/jpeg": jpeg,
            "image/gif": lambda width, height: b"GIF89a" + struct.pack("<HH", width, height),
        }
        for mime, make in kinds.items():
            with self.subTest(mime=mime):
                self.assertEqual(shop_images.kind(make(2400, 1260)), mime)
                for size in ((60000, 60000), (8000, 8000), (9000, 10), (10, 9000), (0, 10)):
                    self.assertEqual(shop_images.kind(make(*size)), "")
                self.assertEqual(shop_images.kind(make(8, 8)[:9]), "")
        for make in (
            lambda width, height: webp(b"VP8 ", b"\0" * 6 + struct.pack("<HH", width, height)),
            lambda width, height: webp(b"VP8L", b"\x2f" + struct.pack("<I", width - 1 | height - 1 << 14)),
            lambda width, height: webp(b"VP8X", b"\0" * 4 + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")),
        ):
            self.assertEqual(shop_images.kind(make(2400, 1260)), "image/webp")
            self.assertEqual(shop_images.kind(make(16000, 16000)), "")
        self.assertEqual(shop_images.kind(webp(b"ABCD", b"\0" * 20)), "")
        for inner, mime in ((png(8, 8), "image/svg+xml"), (png(60000, 60000), "")):
            tag = f'<image href="data:image/png;base64,{base64.b64encode(inner).decode()}"/>'
            self.assertEqual(shop_images.kind(SVG.format(tag).encode()), mime)
        self.assertEqual(shop_images.kind(SVG.format('<image href="data:image/png;base64,A"/>').encode()), "")

    def test_a_picture_that_is_gone_is_an_answer_and_a_server_fault_is_not(self):
        url = "https://logos.composio.dev/api/gmail"
        for code, body in ((404, b""), (410, b""), (500, None), (429, None)):
            with self.subTest(code=code), patch("shop_images.build_opener") as opener:
                opener.return_value.open.side_effect = HTTPError(url, code, "", {}, io.BytesIO())
                self.assertEqual(shop_images.fetch(url, shop_images.APP_HOSTS), body)

    def test_pictures_are_kept_and_a_network_failure_is_asked_again(self):
        url = "https://logos.composio.dev/api/gmail"
        with tempfile.TemporaryDirectory() as home, patch("shop_images.fetch") as fetch:
            def ask():
                return shop_images.images({"HOME": home}, ["gmail"], {"gmail": url}, shop_images.APP_HOSTS).get("gmail")

            fetch.return_value = None
            # Left out of the answer, so the window knows to ask again.
            self.assertEqual((ask(), ask(), fetch.call_count), (None, None, 2))
            fetch.return_value = PNG
            shown = "data:image/png;base64," + base64.b64encode(PNG).decode()
            self.assertEqual((ask(), ask(), fetch.call_count), (shown, shown, 3))
            # Something that is not a picture is remembered, so it is not downloaded on every visit.
            fetch.return_value = b""
            other = {"other": url + "2"}
            for _ in range(2):
                self.assertEqual(shop_images.images({"HOME": home}, ["other", "none"], other, shop_images.APP_HOSTS),
                                 {"other": "", "none": ""})
            self.assertEqual(fetch.call_count, 4)
            self.assertEqual(len(list((shop_cache.folder({"HOME": home}) / "images").iterdir())), 2)


if __name__ == "__main__":
    unittest.main()
