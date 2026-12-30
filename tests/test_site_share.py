"""The unlisted snapshot reader ships independently of the localized site shell."""
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
SHARE = SITE / "share"


class SharedConversationTests(unittest.TestCase):
    def test_pages_copies_the_self_contained_reader_without_indexing_it(self) -> None:
        workflow = (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8")
        self.assertIn('"site/**"', workflow)
        self.assertIn("cp -R site/. _site/", workflow)
        self.assertNotIn("/share/", (SITE / "sitemap.xml").read_text(encoding="utf-8"))
        page = (SHARE / "index.html").read_text(encoding="utf-8")
        self.assertIn('name="robots" content="noindex', page)
        self.assertIn('name="referrer" content="no-referrer"', page)
        for rule in ("default-src 'none'", "connect-src 'none'", "form-action 'none'", "base-uri 'none'"):
            self.assertIn(rule, page)
        sources = re.findall(r'(?:src|href)="([^"]+)"', page)
        self.assertEqual(set(sources), {"./reader.css", "./reader.js", "../assets/omh-desktop.svg"})
        for name in sources:
            self.assertTrue((SHARE / name).is_file())
        self.assertTrue((SHARE / "snapshot.mjs").is_file())

    def test_reader_runtime(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node is required to exercise the site JavaScript")
        result = subprocess.run(
            [node, "--test", str(ROOT / "tests/site_share.test.mjs")],
            capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
