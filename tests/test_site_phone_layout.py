"""Phone header and focus ring regressions on the static site."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
STYLED_PAGES = [f"{locale}guide/index.html" for locale in ("", "ko/", "ja/", "zh/")]


class SitePhoneLayoutTests(unittest.TestCase):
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

    def test_the_home_keeps_a_focus_ring_on_every_control(self):
        styles = (SITE / "home.css").read_text(encoding="utf-8")
        self.assertRegex(styles, r"(?m)^:focus-visible \{ outline: [23]px solid")
        self.assertNotIn("all:unset", styles)
        self.assertNotRegex(styles, r"outline:\s*(?:0|none)")


if __name__ == "__main__":
    unittest.main()
