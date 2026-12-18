"""Regression checks for clipboard feedback without invoking an installer."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SiteCopyFeedbackTests(unittest.TestCase):
    def test_clipboard_runtime(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node is required to exercise the site JavaScript")
        result = subprocess.run(
            [node, "--test", str(ROOT / "tests/site_copy.test.cjs")],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_shared_runtime_does_not_claim_start_guide_buttons(self):
        # Use the site's HTML parser and the actual runtime selector. This is
        # a source-level ownership check, not a browser/CSS engine test.
        import re
        import sys
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            from render_site_locales import Document
        finally:
            sys.path.pop(0)

        app = (ROOT / "site/app.js").read_text(encoding="utf-8")
        copy_section = app.split("function initCopy()", 1)[1].split("function initDemo()", 1)[0]
        selector = re.search(r'document.querySelectorAll\("([^"]+)"\)', copy_section)
        self.assertIsNotNone(selector)
        chains = [item.strip().split() for item in selector.group(1).split(",")]

        def matches(node, token):
            if re.fullmatch(r"\[[\w-]+\]", token):
                return token[1:-1] in node.attrs
            if re.fullmatch(r"\.[\w-]+", token):
                return token[1:] in (node.attrs.get("class") or "").split()
            if re.fullmatch(r"#[\w-]+", token):
                return token[1:] == node.attrs.get("id")
            self.fail(f"Update selector ownership test for {token!r}")

        def matches_chain(node, chain):
            if not matches(node, chain[-1]):
                return False
            if len(chain) == 1:
                return True
            parent = node.parent
            while parent:
                if matches_chain(parent, chain[:-1]):
                    return True
                parent = parent.parent
            return False

        for locale in ("", "ko/", "ja/", "zh/"):
            for guide in (False, True):
                rel = f"{locale}{'guide/' if guide else ''}index.html"
                with self.subTest(page=rel):
                    doc = Document((ROOT / "site" / rel).read_text(encoding="utf-8"))
                    buttons = [
                        node for node in doc.nodes
                        if any(attr in node.attrs for attr in ("data-copy", "data-copy-text", "data-cbtn"))
                    ]
                    self.assertTrue(buttons)
                    selected = [
                        node for node in doc.nodes
                        if any(matches_chain(node, chain) for chain in chains)
                    ]
                    self.assertEqual(selected, [] if guide else buttons)
