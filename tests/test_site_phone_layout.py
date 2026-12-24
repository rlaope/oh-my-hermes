"""Phone header, focus ring and glow regressions on the static site."""
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
STYLED_PAGES = [f"{locale}{page}index.html" for locale in ("", "ko/", "ja/", "zh/") for page in ("", "guide/")]


class SitePhoneLayoutTests(unittest.TestCase):
    def test_glow_is_drawn_round_the_app_window(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node is required to exercise the site JavaScript")
        result = subprocess.run(
            [node, "--test", str(ROOT / "tests/site_beam.test.cjs")],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_text_only_brand_is_never_collapsed(self):
        # font-size:0 hides the name beside a logo; without a logo it hides the only home link.
        styles = (SITE / "styles.css").read_text(encoding="utf-8")
        selectors = re.findall(r"([^{}]+)\{[^{}]*font-size:\s*0[;\s}]", re.sub(r"/\*.*?\*/", "", styles, flags=re.S))
        self.assertEqual([s.strip() for s in selectors if ".brand" in s], [".brand:has(img, .brand-mark)"])

    def test_buttons_reset_with_all_unset_get_their_focus_ring_back(self):
        for page in STYLED_PAGES:
            with self.subTest(page=page):
                source = (SITE / page).read_text(encoding="utf-8")
                styles = "\n".join(re.findall(r"<style>(.*?)</style>", source, flags=re.S))
                # Same specificity as ".x button{all:unset}", so only the later rule wins.
                ring = styles.rfind("\nbutton:focus-visible{outline:2px solid")
                self.assertGreater(ring, styles.rfind("all:unset"))


if __name__ == "__main__":
    unittest.main()
