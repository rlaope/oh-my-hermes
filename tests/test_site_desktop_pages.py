"""The omher desktop app pages under site/desktop/.

Six static pages each answer one question about omher. Each opens with a
definition naming Hermes Agent, ends with a FAQ that its FAQPage JSON-LD
mirrors, and carries a BreadcrumbList ending at its canonical URL. The pages
live under /desktop/ because site/omher and site/omher.ps1 are the short
install scripts and must stay plain files.
"""

from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unittest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SITE = PROJECT_ROOT / "site"
ORIGIN = "https://omher.app"
PAGES = ("", "download", "multi-bot", "questions-phone-logins", "slack-discord", "subagents", "security")


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.canonical = ""
        self.jsonld: list[str] = []
        self.paragraphs: list[str] = []
        self.refs: list[str] = []
        self.scripts: list[str] = []
        self.faq_questions = 0
        self._in_jsonld = False
        self._in_p = False
        self._in_faq = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "link" and values.get("rel") == "canonical":
            self.canonical = values.get("href", "")
        elif tag == "script":
            if values.get("type") == "application/ld+json":
                self._in_jsonld = True
                self.jsonld.append("")
            elif values.get("src"):
                self.scripts.append(values["src"])
        elif tag == "p":
            self._in_p = True
            self.paragraphs.append("")
        elif tag == "section" and "desktop-faq" in values.get("class", "").split():
            self._in_faq = True
        elif tag == "h3" and self._in_faq:
            self.faq_questions += 1
        for key in ("href", "src"):
            if key in values and tag in {"a", "img"}:
                self.refs.append(values[key])

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_jsonld = False
        elif tag == "p":
            self._in_p = False
        elif tag == "section":
            self._in_faq = False

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self.jsonld[-1] += data
        if self._in_p:
            self.paragraphs[-1] += data


def _path(slug: str) -> Path:
    return SITE / "desktop" / slug / "index.html" if slug else SITE / "desktop" / "index.html"


def _parse(slug: str) -> _Page:
    page = _Page()
    page.feed(_path(slug).read_text(encoding="utf-8"))
    return page


def _graph(page: _Page) -> dict[str, dict]:
    nodes: dict[str, dict] = {}
    for block in page.jsonld:
        data = json.loads(block)
        for node in data.get("@graph", [data]):
            nodes[node["@type"]] = node
    return nodes


def _local(ref: str) -> Path:
    path = ref.split("#", 1)[0].split("?", 1)[0]
    target = SITE / path.lstrip("/")
    return target / "index.html" if path.endswith("/") else target


class DesktopPagesTest(unittest.TestCase):
    def test_every_page_exists_with_their_canonical_url(self) -> None:
        for slug in PAGES:
            with self.subTest(page=slug or "desktop"):
                self.assertTrue(_path(slug).is_file())
                expected = f"{ORIGIN}/desktop/{slug + '/' if slug else ''}"
                self.assertEqual(_parse(slug).canonical, expected)

    def test_faq_jsonld_matches_the_visible_questions(self) -> None:
        for slug in PAGES:
            with self.subTest(page=slug or "desktop"):
                page = _parse(slug)
                faq = _graph(page)["FAQPage"]
                questions = [q for q in faq["mainEntity"] if q["@type"] == "Question"]
                self.assertGreaterEqual(page.faq_questions, 2)
                self.assertEqual(len(questions), page.faq_questions)
                for question in questions:
                    self.assertTrue(question["acceptedAnswer"]["text"].strip())

    def test_breadcrumbs_start_at_home_and_end_at_the_page(self) -> None:
        for slug in PAGES:
            with self.subTest(page=slug or "desktop"):
                page = _parse(slug)
                items = _graph(page)["BreadcrumbList"]["itemListElement"]
                self.assertEqual([item["position"] for item in items], list(range(1, len(items) + 1)))
                self.assertEqual(items[0]["item"], f"{ORIGIN}/")
                self.assertEqual(items[-1]["item"], page.canonical)
                for item in items:
                    self.assertTrue(item["item"].startswith(f"{ORIGIN}/"))

    def test_overview_names_omher_as_software(self) -> None:
        software = _graph(_parse(""))["SoftwareApplication"]
        self.assertEqual(software["name"], "omher")
        self.assertEqual(software["applicationCategory"], "DeveloperApplication")
        self.assertEqual(software["operatingSystem"], "macOS, Windows, Linux")
        self.assertEqual(software["url"], f"{ORIGIN}/desktop/")
        self.assertEqual(software["downloadUrl"], f"{ORIGIN}/desktop/download/")
        self.assertIs(software["isAccessibleForFree"], True)
        self.assertEqual(software["offers"]["price"], "0")
        self.assertIn("https://github.com/rlaope/oh-my-hermes", software["sameAs"])

    def test_first_paragraph_is_a_definition_naming_hermes_agent(self) -> None:
        for slug in PAGES:
            with self.subTest(page=slug or "desktop"):
                first = _parse(slug).paragraphs[0]
                self.assertIn("Hermes Agent", first)
                self.assertTrue(first.lstrip().startswith("omher is"))

    def test_install_scripts_stay_plain_files(self) -> None:
        self.assertTrue((SITE / "omher").is_file())
        self.assertTrue((SITE / "omher.ps1").is_file())

    def test_download_page_loads_the_release_lookup(self) -> None:
        page = _parse("download")
        self.assertIn("/omher-dl.js", page.scripts)
        script = (SITE / "omher-dl.js").read_text(encoding="utf-8")
        self.assertIn("api.github.com/repos/rlaope/oh-my-hermes/releases", script)
        self.assertIn("!r.draft", script)
        self.assertIn("/^omher-v\\d/", script)
        html = _path("download").read_text(encoding="utf-8")
        self.assertIn('href="https://github.com/rlaope/oh-my-hermes/releases?q=omher"', html)
        self.assertIn("curl -fsSL https://omher.app/omher | sh", html)
        self.assertIn("irm https://omher.app/omher.ps1 | iex", html)

    def test_internal_links_resolve_to_files(self) -> None:
        for slug in PAGES:
            page = _parse(slug)
            for ref in page.refs + page.scripts:
                if ref.startswith(("http://", "https://", "#", "mailto:")):
                    continue
                with self.subTest(page=slug or "desktop", ref=ref):
                    self.assertTrue(ref.startswith("/"), "internal links are root-absolute")
                    self.assertTrue(_local(ref).is_file())

    def test_pages_carry_no_video(self) -> None:
        for slug in PAGES:
            with self.subTest(page=slug or "desktop"):
                self.assertNotIn("<video", _path(slug).read_text(encoding="utf-8"))
                self.assertFalse(re.search(r"[ \t]+$", _path(slug).read_text(encoding="utf-8"), re.M))


if __name__ == "__main__":
    unittest.main()
